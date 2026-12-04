"""Calendar range queries and scheduling rules (docs/05 §6, docs/09 §2) — both databases."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from test_extension import claim as ext_claim
from test_extension import link as ext_link
from test_extension import paired_channel
from test_identity import BASE, _client, actions, add_user, bearer, csrf, login, make_token
from test_publishing import (
    FakeApi,
    account,
    approved_content,
    fake_api,  # noqa: F401 - pytest fixture
    link_api_channel,
    make_due,
    publish,
    run_jobs,
    target_of,
)

from banyan.clock import utcnow
from banyan.db.base import Database
from banyan.models import Channel, ExtensionTask, Job, PublishTarget, User

SHANGHAI = timezone(timedelta(hours=8))


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def two_platform_content(client: TestClient, title: str = "排期测试") -> str:
    h = csrf(client)
    cid: str = client.post(
        "/api/v1/contents",
        json={"content_type": "dynamic", "title": title, "platforms": ["x", "bilibili"]},
        headers=h,
    ).json()["id"]
    for platform in ("x", "bilibili"):
        written = client.put(
            f"/api/v1/contents/{cid}/variants/{platform}",
            json={"body": f"{title} {platform}"},
            headers={**h, "If-Match": "0"},
        )
        assert written.status_code == 200 and written.json()["status"] == "valid"
        approved = client.post(
            f"/api/v1/contents/{cid}/variants/{platform}/approve", headers={**h, "If-Match": "1"}
        )
        assert approved.status_code == 200
    return cid


# --- per-target scheduling overrides & job status ------------------------------------------------


def test_per_target_scheduled_at_override_and_idempotency(
    client: TestClient,
    db: Database,
    fake_api: FakeApi,  # noqa: F811
) -> None:
    x = account(client, "x", "ana")
    account(client, "bilibili", "ana-b")
    link_api_channel(db, x)
    cid = two_platform_content(client)

    t1 = (utcnow() + timedelta(hours=2)).replace(microsecond=0)
    t2 = (utcnow() + timedelta(hours=5)).replace(microsecond=0)
    t1_sh = t1.astimezone(SHANGHAI).isoformat()
    t2_sh = t2.astimezone(SHANGHAI).isoformat()

    # Job-level scheduled_at is default; bilibili overrides it; +08:00 is canonicalised to UTC.
    body = {
        "content_id": cid,
        "scheduled_at": t1_sh,
        "targets": [
            {"platform": "x", "auto_submit": True},
            {"platform": "bilibili", "scheduled_at": t2_sh},
        ],
    }
    created = publish(client, body, key="override-1")
    assert created.status_code == 201, created.text
    job = created.json()
    assert job["status"] == "scheduled"
    by_p = {t["platform_code"]: t for t in job["targets"]}
    assert datetime.fromisoformat(by_p["x"]["scheduled_at"]) == t1
    assert datetime.fromisoformat(by_p["bilibili"]["scheduled_at"]) == t2
    assert by_p["x"]["auto_submit"] is True and by_p["bilibili"]["auto_submit"] is False

    # Same instant in UTC matches the Idempotency-Key hash; different target time conflicts.
    replay = publish(
        client,
        {
            "content_id": cid,
            "scheduled_at": t1.isoformat(),
            "targets": [
                {"platform": "x", "auto_submit": True},
                {"platform": "bilibili", "scheduled_at": t2.isoformat()},
            ],
        },
        key="override-1",
    )
    assert replay.status_code == 200 and replay.json()["id"] == job["id"]
    conflict = publish(
        client,
        {
            "content_id": cid,
            "scheduled_at": t1.isoformat(),
            "targets": [
                {"platform": "x", "auto_submit": True},
                {"platform": "bilibili", "scheduled_at": (t2 + timedelta(hours=1)).isoformat()},
            ],
        },
        key="override-1",
    )
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    # Cancelling one target in a scheduled job keeps the job `scheduled` while the other is pending.
    cancel_bili = client.post(
        f"/api/v1/publish-targets/{by_p['bilibili']['id']}/cancel", headers=csrf(client)
    )
    assert cancel_bili.status_code == 200
    assert client.get(f"/api/v1/publish-jobs/{job['id']}").json()["status"] == "scheduled"

    # Per-target schedule in the past is refused with platform detail.
    past = (utcnow() - timedelta(minutes=10)).isoformat()
    bad = publish(
        client,
        {"content_id": cid, "targets": [{"platform": "x"}, {"platform": "bilibili", "scheduled_at": past}]},
        key="override-past",
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "SCHEDULE_IN_PAST"
    assert bad.json()["error"]["details"]["platform"] == "bilibili"

    # Target-only scheduled_at without job-level scheduled_at:
    # (a) mixed immediate + scheduled -> job starts active, immediate prefills now, scheduled waits.
    mixed = publish(
        client,
        {
            "content_id": cid,
            "targets": [{"platform": "x"}, {"platform": "bilibili", "scheduled_at": t2.isoformat()}],
        },
        key="override-mixed",
    ).json()
    assert mixed["status"] == "active" and mixed["scheduled_at"] is None
    assert run_jobs(db) == 1
    mixed_by_p = {
        t["platform_code"]: t for t in client.get(f"/api/v1/publish-jobs/{mixed['id']}").json()["targets"]
    }
    assert (mixed_by_p["x"]["state"], mixed_by_p["bilibili"]["state"]) == ("ready", "pending")

    # (b) all targets carry their own scheduled_at -> job.scheduled_at is the earliest, auto_submit allowed.
    all_sched = publish(
        client,
        {
            "content_id": cid,
            "targets": [
                {"platform": "x", "scheduled_at": t2.isoformat(), "auto_submit": True},
                {"platform": "bilibili", "scheduled_at": t1.isoformat()},
            ],
        },
        key="override-all",
    ).json()
    assert all_sched["status"] == "scheduled"
    assert datetime.fromisoformat(all_sched["scheduled_at"]) == t1
    all_by_p = {t["platform_code"]: t for t in all_sched["targets"]}
    assert all_by_p["x"]["auto_submit"] is True


# --- rescheduling, auto_submit toggle & human-in-the-loop gate -----------------------------------


def test_reschedule_target_and_job_validation_and_human_gate(
    client: TestClient,
    db: Database,
    fake_api: FakeApi,  # noqa: F811
) -> None:
    x = account(client, "x", "ana")
    account(client, "bilibili", "ana-b")
    link_api_channel(db, x)
    cid = two_platform_content(client)
    h = csrf(client)

    t1 = (utcnow() + timedelta(hours=3)).replace(microsecond=0)
    t2 = (utcnow() + timedelta(hours=6)).replace(microsecond=0)

    # Single-target scheduled job: rescheduling the target syncs job.scheduled_at.
    single = publish(
        client,
        {"content_id": cid, "targets": [{"platform": "x"}], "scheduled_at": t1.isoformat()},
        key="rs-single",
    ).json()
    tid = single["targets"][0]["id"]

    assert client.patch(f"/api/v1/publish-targets/{tid}", json={}, headers=h).status_code == 422
    assert (
        client.patch(f"/api/v1/publish-targets/{tid}", json={"auto_submit": None}, headers=h).status_code
        == 422
    )
    past = (utcnow() - timedelta(minutes=5)).isoformat()
    past_res = client.patch(f"/api/v1/publish-targets/{tid}", json={"scheduled_at": past}, headers=h)
    assert past_res.status_code == 422 and past_res.json()["error"]["code"] == "SCHEDULE_IN_PAST"

    # Human can turn on auto_submit on a pending scheduled low-risk API target.
    enabled = client.patch(f"/api/v1/publish-targets/{tid}", json={"auto_submit": True}, headers=h)
    assert enabled.status_code == 200 and enabled.json()["auto_submit"] is True
    assert enabled.json()["attempts"] == 0  # toggling auto_submit alone does not re-dispatch

    # Moving the single target syncs job.scheduled_at and keeps human auto_submit.
    moved = client.patch(
        f"/api/v1/publish-targets/{tid}",
        json={"scheduled_at": t2.astimezone(SHANGHAI).isoformat()},
        headers=h,
    )
    assert moved.status_code == 200 and moved.json()["auto_submit"] is True
    assert datetime.fromisoformat(moved.json()["scheduled_at"]) == t2
    refreshed_job = client.get(f"/api/v1/publish-jobs/{single['id']}").json()
    assert datetime.fromisoformat(refreshed_job["scheduled_at"]) == t2

    # Security gate: a token CANNOT turn auto_submit on/off, and rescheduling via token voids auto_submit!
    writer_token = make_token(client, ["read", "write"])
    with TestClient(client.app, base_url=BASE) as agent:
        refused = agent.patch(
            f"/api/v1/publish-targets/{tid}", json={"auto_submit": True}, headers=bearer(writer_token)
        )
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "HUMAN_ONLY"
        refused_off = agent.patch(
            f"/api/v1/publish-targets/{tid}", json={"auto_submit": False}, headers=bearer(writer_token)
        )
        assert refused_off.status_code == 403 and refused_off.json()["error"]["code"] == "HUMAN_ONLY"

        # Token pulls the schedule forward: auto_submit MUST be cleared so it cannot trigger a publish.
        soon = (utcnow() + timedelta(minutes=5)).isoformat()
        pulled = agent.patch(
            f"/api/v1/publish-targets/{tid}", json={"scheduled_at": soon}, headers=bearer(writer_token)
        )
        assert pulled.status_code == 200 and pulled.json()["auto_submit"] is False

    # Even when that target becomes due, it stops at `ready` and never auto-submits.
    make_due(db)
    run_jobs(db)
    assert target_of(client, single["id"])["state"] == "ready"
    assert fake_api.submitted == []

    # PATCH /publish-jobs/{id} on a job with NO pending targets returns 409 and leaves scheduled_at alone.
    before_at = client.get(f"/api/v1/publish-jobs/{single['id']}").json()["scheduled_at"]
    no_pending = client.patch(
        f"/api/v1/publish-jobs/{single['id']}", json={"scheduled_at": t2.isoformat()}, headers=h
    )
    assert no_pending.status_code == 409 and no_pending.json()["error"]["code"] == "INVALID_STATE"
    assert client.get(f"/api/v1/publish-jobs/{single['id']}").json()["scheduled_at"] == before_at

    # Token rescheduling a job also clears auto_submit on every pending target.
    job2 = publish(
        client,
        {
            "content_id": cid,
            "scheduled_at": t1.isoformat(),
            "targets": [{"platform": "x", "auto_submit": True}, {"platform": "bilibili"}],
        },
        key="rs-job2",
    ).json()
    with TestClient(client.app, base_url=BASE) as agent:
        moved_job = agent.patch(
            f"/api/v1/publish-jobs/{job2['id']}",
            json={"scheduled_at": t2.isoformat()},
            headers=bearer(writer_token),
        )
        assert moved_job.status_code == 200
        assert all(t["auto_submit"] is False for t in moved_job.json()["targets"])

    # Turning on auto_submit is refused on non-submitting channels or when the variant was edited.
    job2_by_p = {t["platform_code"]: t for t in job2["targets"]}
    bili_auto = client.patch(
        f"/api/v1/publish-targets/{job2_by_p['bilibili']['id']}", json={"auto_submit": True}, headers=h
    )
    assert bili_auto.status_code == 422 and bili_auto.json()["error"]["code"] == "AUTO_SUBMIT_NOT_ALLOWED"

    # Editing variant puts target into waiting-for-review; enabling auto_submit is refused until re-approved.
    client.put(f"/api/v1/contents/{cid}/variants/x", json={"body": "edited"}, headers={**h, "If-Match": "1"})
    unapproved_auto = client.patch(
        f"/api/v1/publish-targets/{job2_by_p['x']['id']}", json={"auto_submit": True}, headers=h
    )
    assert unapproved_auto.status_code == 422
    assert unapproved_auto.json()["error"]["code"] == "VALIDATION_FAILED"


# --- schedule.fire: missed schedules, defense in depth & extension scheduled_at ------------------


def test_missed_schedule_never_auto_submits_and_refreshes_overdue_job(
    client: TestClient,
    db: Database,
    fake_api: FakeApi,  # noqa: F811
) -> None:
    x = account(client, "x", "ana")
    link_api_channel(db, x)
    cid = approved_content(client)
    h = csrf(client)

    later = (utcnow() + timedelta(hours=1)).isoformat()
    job = publish(
        client,
        {"content_id": cid, "targets": [{"platform": "x", "auto_submit": True}], "scheduled_at": later},
        key="missed-1",
    ).json()
    tid = job["targets"][0]["id"]

    # Pretend the process was offline for 30 minutes past scheduled_at (> LATE_GRACE).
    overdue = utcnow() - timedelta(minutes=30)
    with db.session() as session:
        session.execute(
            update(PublishTarget).where(PublishTarget.id == uuid.UUID(tid)).values(scheduled_at=overdue)
        )
        for qj in session.scalars(select(Job).where(Job.state == "queued")):
            qj.run_after = qj.run_after - timedelta(hours=2)
        session.commit()

    run_jobs(db)
    after = target_of(client, job["id"])
    assert after["state"] == "ready"  # prefilled for the human, NEVER auto-submitted
    assert after["auto_submit"] is False  # authorization voided on miss
    assert "missed" in [e["event"] for e in after["logs"]]
    assert fake_api.submitted == []
    assert "publish.auto_submit" not in actions(db)

    # An overdue pending target (variant edited, awaiting review) moves its job out of `scheduled`.
    cid2 = approved_content(client, body="waiting review")
    job2 = publish(
        client, {"content_id": cid2, "targets": [{"platform": "x"}], "scheduled_at": later}, key="missed-2"
    ).json()
    tid2 = job2["targets"][0]["id"]
    client.put(f"/api/v1/contents/{cid2}/variants/x", json={"body": "v2"}, headers={**h, "If-Match": "1"})
    assert client.get(f"/api/v1/publish-jobs/{job2['id']}").json()["status"] == "scheduled"
    with db.session() as session:
        session.execute(
            update(PublishTarget).where(PublishTarget.id == uuid.UUID(tid2)).values(scheduled_at=overdue)
        )
        for qj in session.scalars(select(Job).where(Job.state == "queued")):
            qj.run_after = qj.run_after - timedelta(hours=2)
        session.commit()
    run_jobs(db)
    assert client.get(f"/api/v1/publish-jobs/{job2['id']}").json()["status"] == "active"


def test_auto_submit_checks_channel_and_user_state_at_fire_time(
    client: TestClient,
    db: Database,
    fake_api: FakeApi,  # noqa: F811
) -> None:
    x = account(client, "x", "ana")
    channel_id = link_api_channel(db, x)
    cid = approved_content(client)
    later = (utcnow() + timedelta(hours=1)).isoformat()

    job = publish(
        client,
        {"content_id": cid, "targets": [{"platform": "x", "auto_submit": True}], "scheduled_at": later},
        key="guard-1",
    ).json()
    # Run only publish.dispatch (10m before), leaving schedule.fire queued.
    with db.session() as session:
        session.execute(
            update(Job)
            .where(Job.type == "publish.dispatch")
            .values(run_after=utcnow() - timedelta(seconds=1))
        )
        session.commit()
    assert run_jobs(db) == 1
    assert target_of(client, job["id"])["state"] == "ready"

    # Disable the channel before schedule.fire runs -> must NOT auto-submit!
    with db.session() as session:
        session.execute(update(Channel).where(Channel.id == uuid.UUID(channel_id)).values(enabled=False))
        session.execute(
            update(Job).where(Job.type == "schedule.fire").values(run_after=utcnow() - timedelta(seconds=1))
        )
        session.commit()
    assert run_jobs(db) == 1
    assert target_of(client, job["id"])["state"] == "ready"
    assert fake_api.submitted == []

    # Same if the user is disabled before schedule.fire runs.
    with db.session() as session:
        session.execute(update(Channel).where(Channel.id == uuid.UUID(channel_id)).values(enabled=True))
        session.commit()
    cid2 = approved_content(client, body="user disabled")
    job2 = publish(
        client,
        {"content_id": cid2, "targets": [{"platform": "x", "auto_submit": True}], "scheduled_at": later},
        key="guard-2",
    ).json()
    with db.session() as session:
        session.execute(
            update(Job)
            .where(Job.type == "publish.dispatch")
            .values(run_after=utcnow() - timedelta(seconds=1))
        )
        session.commit()
    run_jobs(db)
    with db.session() as session:
        session.execute(update(User).where(User.username == "ana").values(status="disabled"))
        session.execute(
            update(Job).where(Job.type == "schedule.fire").values(run_after=utcnow() - timedelta(seconds=1))
        )
        session.commit()
    run_jobs(db)
    with db.read_session() as session:
        target = session.get_one(PublishTarget, uuid.UUID(job2["targets"][0]["id"]))
        assert target.state == "ready"
    assert fake_api.submitted == []


def test_extension_tasks_carry_scheduled_at_and_cancel_cleanly(client: TestClient, db: Database) -> None:
    channel_id, ext = paired_channel(client)
    x = account(client, "x", "ana")
    assert ext_link(client, channel_id, x).status_code == 200

    # Immediate publish -> scheduled is False and payload.scheduled_at is None
    cid1 = approved_content(client, body="immediate ext")
    publish(client, {"content_id": cid1, "targets": [{"platform": "x"}]}, key="ext-imm")
    run_jobs(db)
    (imm_task,) = ext_claim(client, ext)
    assert imm_task["scheduled"] is False
    assert imm_task["payload"]["scheduled_at"] is None
    client.post(f"/api/v1/extension/tasks/{imm_task['id']}/filled", json={}, headers=ext)

    # Scheduled publish -> scheduled is True and payload.scheduled_at is the UTC ISO timestamp
    cid2 = approved_content(client, body="scheduled ext")
    when = (utcnow() + timedelta(hours=2)).replace(microsecond=0)
    job = publish(
        client,
        {"content_id": cid2, "targets": [{"platform": "x"}], "scheduled_at": when.isoformat()},
        key="ext-sched",
    ).json()
    assert ext_claim(client, ext) == []  # not dispatched yet (2h away)
    make_due(db)
    run_jobs(db)
    (sched_task,) = ext_claim(client, ext)
    assert sched_task["scheduled"] is True
    assert datetime.fromisoformat(sched_task["payload"]["scheduled_at"]) == when

    # Cancelling the filling target withdraws the ExtensionTask (target locked before task).
    tid = job["targets"][0]["id"]
    assert client.post(f"/api/v1/publish-targets/{tid}/cancel", headers=csrf(client)).status_code == 200
    assert ext_claim(client, ext) == []
    with db.read_session() as session:
        row = session.get_one(ExtensionTask, uuid.UUID(sched_task["id"]))
        assert row.state == "cancelled"


# --- GET /api/v1/calendar ------------------------------------------------------------------------


def test_calendar_range_targets_ideas_deduplication_and_filters(client: TestClient, db: Database) -> None:
    x = account(client, "x", "ana")
    bili = account(client, "bilibili", "ana-b")
    h = csrf(client)

    # Anchor a clean 7-day range in Asia/Shanghai (+08:00), safely straddling now (past + future).
    now = utcnow().replace(microsecond=0)
    local_today = now.astimezone(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    range_start = local_today - timedelta(days=2)
    range_end = range_start + timedelta(days=7)

    # 1. Scheduled pending target (reschedulable=True, waiting_for_review=False)
    cid1 = two_platform_content(client, "排期内容一")
    sched_x = range_start + timedelta(days=3, hours=10)
    sched_bili = range_start + timedelta(days=4, hours=14)
    j1 = publish(
        client,
        {
            "content_id": cid1,
            "targets": [
                {"platform": "x", "scheduled_at": sched_x.isoformat()},
                {"platform": "bilibili", "scheduled_at": sched_bili.isoformat()},
            ],
        },
        key="cal-1",
    ).json()
    j1_by_p = {t["platform_code"]: t for t in j1["targets"]}

    # Edit bilibili variant -> its pending target becomes waiting_for_review=True
    client.put(
        f"/api/v1/contents/{cid1}/variants/bilibili", json={"body": "待重审"}, headers={**h, "If-Match": "1"}
    )

    # 2. Scheduled-then-prefilled (awaiting_manual, reschedulable=False) + scheduled_at on overview todo
    cid2 = approved_content(client, body="已预填待发")
    sched_soon = now + timedelta(minutes=5)
    j2 = publish(
        client,
        {"content_id": cid2, "targets": [{"platform": "x"}], "scheduled_at": sched_soon.isoformat()},
        key="cal-2",
    ).json()
    run_jobs(db)
    assert target_of(client, j2["id"])["state"] == "awaiting_manual"
    overview = client.get("/api/v1/analytics/overview").json()
    todo_manual = [t for t in overview["todo"]["publish_manually"] if t["job_id"] == j2["id"]]
    assert len(todo_manual) == 1 and datetime.fromisoformat(todo_manual[0]["scheduled_at"]) == sched_soon

    # 3. Scheduled for Day 0, actually published on Day 1 -> must appear ONCE at published_at (Day 1),
    # NOT duplicated at scheduled_at (Day 0)!
    cid3 = approved_content(client, body="已发布")
    j3 = publish(
        client,
        {
            "content_id": cid3,
            "targets": [{"platform": "x"}],
            "scheduled_at": (now + timedelta(minutes=5)).isoformat(),
        },
        key="cal-3",
    ).json()
    t3_id = j3["targets"][0]["id"]
    run_jobs(db)
    sched_day0 = (range_start + timedelta(hours=12)).astimezone(UTC)
    pub_day1 = (range_start + timedelta(days=1, hours=15)).astimezone(UTC)
    with db.session() as session:
        session.execute(
            update(PublishTarget).where(PublishTarget.id == uuid.UUID(t3_id)).values(scheduled_at=sched_day0)
        )
        session.commit()
    done3 = client.post(
        f"/api/v1/publish-targets/{t3_id}/manual-done",
        json={"post_url": "https://x.com/ana/status/100", "published_at": pub_day1.isoformat()},
        headers=h,
    )
    assert done3.status_code == 200

    # 4. Immediate (unscheduled) awaiting_manual target -> should NOT appear on calendar
    cid4 = approved_content(client, body="立即发布未完成")
    publish(client, {"content_id": cid4, "targets": [{"platform": "x"}]}, key="cal-4")
    run_jobs(db)

    # 5. Cancelled scheduled target -> excluded by default, shown with include_cancelled=true
    cid5 = approved_content(client, body="已取消排期")
    j5 = publish(
        client,
        {
            "content_id": cid5,
            "targets": [{"platform": "x"}],
            "scheduled_at": (range_start + timedelta(days=5, hours=9)).isoformat(),
        },
        key="cal-5",
    ).json()
    t5_id = j5["targets"][0]["id"]
    client.post(f"/api/v1/publish-targets/{t5_id}/cancel", headers=h)

    # 6. Boundary check: target at exact range_end is EXCLUDED (half-open [start, end))
    cid6 = approved_content(client, body="右边界")
    publish(
        client,
        {"content_id": cid6, "targets": [{"platform": "x"}], "scheduled_at": range_end.isoformat()},
        key="cal-6",
    )

    # 7. Ideas with scheduled_for: inside range, dropped (excluded), and on range_end local date (excluded)
    day_in = (range_start + timedelta(days=2)).date()
    day_last = (range_end - timedelta(days=1)).date()
    day_out = range_end.date()
    idea_in = client.post(
        "/api/v1/ideas",
        json={"title": "排期选题", "status": "scheduled", "scheduled_for": day_in.isoformat(), "score": 80},
        headers=h,
    ).json()
    idea_last = client.post(
        "/api/v1/ideas",
        json={"title": "最后一天选题", "status": "writing", "scheduled_for": day_last.isoformat()},
        headers=h,
    ).json()
    client.post(
        "/api/v1/ideas",
        json={"title": "已放弃选题", "status": "dropped", "scheduled_for": day_in.isoformat()},
        headers=h,
    )
    client.post(
        "/api/v1/ideas",
        json={"title": "超出范围选题", "status": "scheduled", "scheduled_for": day_out.isoformat()},
        headers=h,
    )

    # Full range query using +08:00 offsets
    res = client.get(
        "/api/v1/calendar",
        params={"start": range_start.isoformat(), "end": range_end.isoformat()},
    )
    assert res.status_code == 200, res.text
    cal = res.json()
    assert cal["timezone"] == "Asia/Shanghai"
    assert datetime.fromisoformat(cal["start"]) == range_start.astimezone(UTC)
    assert datetime.fromisoformat(cal["end"]) == range_end.astimezone(UTC)

    # Exactly 4 targets in range (t3 published, j2 awaiting_manual, j1 x pending, j1 bilibili pending)
    target_ids = [t["id"] for t in cal["targets"]]
    assert set(target_ids) == {
        t3_id,
        j2["targets"][0]["id"],
        j1_by_p["x"]["id"],
        j1_by_p["bilibili"]["id"],
    }
    # Chronologically ordered by `at`
    ats = [datetime.fromisoformat(t["at"]) for t in cal["targets"]]
    assert ats == sorted(ats)

    by_id = {t["id"]: t for t in cal["targets"]}
    assert by_id[j1_by_p["x"]["id"]]["reschedulable"] is True
    assert by_id[j1_by_p["x"]["id"]]["waiting_for_review"] is False
    assert by_id[j1_by_p["bilibili"]["id"]]["reschedulable"] is True
    assert by_id[j1_by_p["bilibili"]["id"]]["waiting_for_review"] is True
    assert by_id[j2["targets"][0]["id"]]["reschedulable"] is False
    assert datetime.fromisoformat(by_id[t3_id]["at"]) == pub_day1
    assert datetime.fromisoformat(by_id[t3_id]["scheduled_at"]) == sched_day0
    assert by_id[t3_id]["post_url"] == "https://x.com/ana/status/100"

    # Day 0 slice alone does NOT contain t3 (its published_at is on Day 1)
    day0 = client.get(
        "/api/v1/calendar",
        params={"start": range_start.isoformat(), "end": (range_start + timedelta(days=1)).isoformat()},
    ).json()
    assert t3_id not in [t["id"] for t in day0["targets"]]

    # Ideas: only the 2 non-dropped ideas within [start_date, end_date]
    assert [i["id"] for i in cal["ideas"]] == [idea_in["id"], idea_last["id"]]

    # Filters: include_cancelled, platform, account_id, state, include_ideas=false
    with_cancelled = client.get(
        "/api/v1/calendar",
        params={
            "start": range_start.isoformat(),
            "end": range_end.isoformat(),
            "include_cancelled": "true",
        },
    ).json()
    assert t5_id in [t["id"] for t in with_cancelled["targets"]]

    only_bili = client.get(
        "/api/v1/calendar",
        params={
            "start": range_start.isoformat(),
            "end": range_end.isoformat(),
            "platform": "bilibili",
            "include_ideas": "false",
        },
    ).json()
    assert [t["id"] for t in only_bili["targets"]] == [j1_by_p["bilibili"]["id"]]
    assert only_bili["ideas"] == []

    by_account = client.get(
        "/api/v1/calendar",
        params={"start": range_start.isoformat(), "end": range_end.isoformat(), "account_id": bili},
    ).json()
    assert [t["id"] for t in by_account["targets"]] == [j1_by_p["bilibili"]["id"]]

    only_cancelled = client.get(
        "/api/v1/calendar",
        params={"start": range_start.isoformat(), "end": range_end.isoformat(), "state": "cancelled"},
    ).json()
    assert [t["id"] for t in only_cancelled["targets"]] == [t5_id]

    assert x  # keep local reference clear


def test_calendar_validation_auth_and_privacy(client: TestClient, db: Database, tmp_path: Path) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    now = utcnow().replace(microsecond=0)
    when = now + timedelta(days=2)
    publish(client, {"content_id": cid, "targets": [{"platform": "x"}], "scheduled_at": when.isoformat()})
    client.post(
        "/api/v1/ideas",
        json={"title": "Ana's idea", "status": "scheduled", "scheduled_for": when.date().isoformat()},
        headers=csrf(client),
    )

    # Validation errors
    same = client.get("/api/v1/calendar", params={"start": now.isoformat(), "end": now.isoformat()})
    assert same.status_code == 422 and same.json()["error"]["code"] == "INVALID_RANGE"
    reversed_ = client.get("/api/v1/calendar", params={"start": when.isoformat(), "end": now.isoformat()})
    assert reversed_.status_code == 422 and reversed_.json()["error"]["code"] == "INVALID_RANGE"
    too_wide = client.get(
        "/api/v1/calendar",
        params={"start": now.isoformat(), "end": (now + timedelta(days=94)).isoformat()},
    )
    assert too_wide.status_code == 422 and too_wide.json()["error"]["code"] == "RANGE_TOO_LARGE"

    params = {"start": now.isoformat(), "end": (now + timedelta(days=7)).isoformat()}

    # Token scope checks
    read_token = make_token(client, ["read"])
    write_only = make_token(client, ["write"])
    with TestClient(client.app, base_url=BASE) as anon:
        assert anon.get("/api/v1/calendar", params=params).status_code == 401
        assert anon.get("/api/v1/calendar", params=params, headers=bearer(write_only)).status_code == 403
        ok = anon.get("/api/v1/calendar", params=params, headers=bearer(read_token))
        assert ok.status_code == 200 and len(ok.json()["targets"]) == 1 and len(ok.json()["ideas"]) == 1

    # Ownership isolation: another user sees none of Ana's scheduled targets or ideas
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        bob_cal = bob.get("/api/v1/calendar", params=params).json()
        assert bob_cal["targets"] == [] and bob_cal["ideas"] == []
        # Bob also cannot reschedule Ana's target or job
        ana_job = client.get("/api/v1/publish-jobs").json()["items"][0]["id"]
        ana_target = client.get(f"/api/v1/publish-jobs/{ana_job}").json()["targets"][0]["id"]
        assert (
            bob.patch(
                f"/api/v1/publish-jobs/{ana_job}",
                json={"scheduled_at": (when + timedelta(hours=1)).isoformat()},
                headers=csrf(bob),
            ).status_code
            == 404
        )
        assert (
            bob.patch(
                f"/api/v1/publish-targets/{ana_target}",
                json={"scheduled_at": (when + timedelta(hours=1)).isoformat()},
                headers=csrf(bob),
            ).status_code
            == 404
        )
