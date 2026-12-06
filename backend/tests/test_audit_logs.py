"""Audit log query filters and publish ``meta.job_id`` traceability — on both databases."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from test_extension import claim, link, paired_channel
from test_identity import BASE, _client, add_user, bearer, csrf, login, make_token
from test_publishing import (
    FakeApi,
    account,
    approved_content,
    make_due,
    publish,
    run_jobs,
    target_of,
)

from banyan.channels import base as channel_base
from banyan.clock import utcnow
from banyan.db.base import Database
from banyan.errors import ApiError
from banyan.models import AccountChannel, AuditLog, Channel, ExtensionTask
from banyan.services import audit_logs as audit_service
from banyan.services import extension, publishing


@pytest.fixture
def fake_api() -> Iterator[FakeApi]:
    api = FakeApi()
    channel_base.PUBLISHERS["api"] = api
    yield api
    channel_base.PUBLISHERS.pop("api", None)


def _link_api_channel(db: Database, owner_id: uuid.UUID, account_id: str) -> str:
    with db.session() as session:
        channel = Channel(owner_id=owner_id, name="X API", kind="api", health_status="ok", config_public={})
        session.add(channel)
        session.flush()
        session.add(
            AccountChannel(
                account_id=uuid.UUID(account_id),
                channel_id=channel.id,
                remote_account_id="root",
                is_default_publish=True,
            )
        )
        session.commit()
        return str(channel.id)


def _audit_rows_for_job(client: TestClient, job_id: str, **extra: Any) -> dict[str, Any]:
    response = client.get("/api/v1/audit-logs", params={"job_id": job_id, **extra})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


# --- authorization -------------------------------------------------------------------------------


def test_audit_logs_require_admin_role_and_scope(db: Database, tmp_path: Path) -> None:
    add_user(db, "root", role="admin")
    add_user(db, "member", role="member")
    with _client(db, tmp_path) as admin, _client(db, tmp_path) as member, _client(db, tmp_path) as anon:
        assert anon.get("/api/v1/audit-logs").status_code == 401

        login(member, "member")
        assert member.get("/api/v1/audit-logs").status_code == 403
        member_token = make_token(member, ["read", "write", "publish"])
        assert anon.get("/api/v1/audit-logs", headers=bearer(member_token)).status_code == 403

        login(admin, "root")
        assert admin.get("/api/v1/audit-logs").status_code == 200
        read_only_admin_token = make_token(admin, ["read", "write"])
        assert anon.get("/api/v1/audit-logs", headers=bearer(read_only_admin_token)).status_code == 403
        admin_token = make_token(admin, ["read", "admin"])
        ok = anon.get("/api/v1/audit-logs", headers=bearer(admin_token))
        assert ok.status_code == 200 and ok.json()["total"] >= 1


# --- filtering, time ranges, pagination, validation ----------------------------------------------


def test_audit_log_filters_time_range_and_pagination(db: Database, tmp_path: Path) -> None:
    admin_user = add_user(db, "root", role="admin")
    bob = add_user(db, "bob", role="member")
    token_id = uuid.uuid4()
    t0 = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)
    t3 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
    t4 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)

    target_a = str(uuid.uuid4())
    target_b = str(uuid.uuid4())

    with db.session() as session:
        session.add_all(
            [
                AuditLog(
                    actor_type="user",
                    actor_id=admin_user.id,
                    action="publish.created",
                    target_type="publish_job",
                    target_id=target_a,
                    meta={"job_id": target_a, "via": "ui"},
                    created_at=t0,
                ),
                AuditLog(
                    actor_type="agent",
                    actor_id=token_id,
                    action="publish.confirm",
                    target_type="publish_target",
                    target_id=target_b,
                    meta={"job_id": target_a, "user_id": str(bob.id), "via": "api"},
                    created_at=t1,
                ),
                AuditLog(
                    actor_type="system",
                    actor_id=None,
                    action="publish.success",
                    target_type="publish_target",
                    target_id=target_b,
                    meta={"job_id": target_a},
                    created_at=t2,
                ),
                AuditLog(
                    actor_type="user",
                    actor_id=bob.id,
                    action="webhook.created",
                    target_type="webhook",
                    target_id=str(uuid.uuid4()),
                    meta={"via": "ui"},
                    created_at=t3,
                ),
                AuditLog(
                    actor_type="system",
                    actor_id=None,
                    action="webhook.tested",
                    target_type="webhook",
                    target_id=str(uuid.uuid4()),
                    meta={"success": True},
                    created_at=t4,
                ),
            ]
        )
        session.commit()

    with _client(db, tmp_path) as client:
        login(client, "root")

        # actor_type filters (note: login() adds one system auth.login row at "now")
        sys_rows = client.get(
            "/api/v1/audit-logs",
            params={"actor_type": "system", "until": t4.isoformat()},
        ).json()
        assert [r["action"] for r in sys_rows["items"]] == ["webhook.tested", "publish.success"]
        assert sys_rows["total"] == 2

        agent_rows = client.get("/api/v1/audit-logs", params={"actor_type": "agent"}).json()
        assert [r["action"] for r in agent_rows["items"]] == ["publish.confirm"]
        assert agent_rows["items"][0]["actor_id"] == str(token_id)

        user_rows = client.get("/api/v1/audit-logs", params={"actor_type": "user"}).json()
        assert [r["action"] for r in user_rows["items"]] == ["webhook.created", "publish.created"]

        # actor_id filter
        bob_rows = client.get("/api/v1/audit-logs", params={"actor_id": str(bob.id)}).json()
        assert [r["action"] for r in bob_rows["items"]] == ["webhook.created"]

        # actor_type + actor_id conflict -> empty result
        impossible = client.get(
            "/api/v1/audit-logs", params={"actor_type": "system", "actor_id": str(bob.id)}
        ).json()
        assert impossible == {"items": [], "total": 0}

        # exact action filter
        exact = client.get("/api/v1/audit-logs", params={"action": "publish.confirm"}).json()
        assert exact["total"] == 1 and exact["items"][0]["action"] == "publish.confirm"

        # action_prefix filter (case-insensitive & LIKE-escaped across SQLite and PostgreSQL)
        pub_prefix = client.get("/api/v1/audit-logs", params={"action_prefix": "publish."}).json()
        assert [r["action"] for r in pub_prefix["items"]] == [
            "publish.success",
            "publish.confirm",
            "publish.created",
        ]
        upper_prefix = client.get("/api/v1/audit-logs", params={"action_prefix": "PUBLISH."}).json()
        assert upper_prefix["total"] == 3
        escaped_pct = client.get("/api/v1/audit-logs", params={"action_prefix": "%"}).json()
        assert escaped_pct["total"] == 0
        escaped_under = client.get("/api/v1/audit-logs", params={"action_prefix": "_"}).json()
        assert escaped_under["total"] == 0
        blank_prefix = client.get(
            "/api/v1/audit-logs", params={"action_prefix": "   ", "until": t4.isoformat()}
        ).json()
        assert blank_prefix["total"] == 5

        # target_type & target_id filters
        by_target = client.get(
            "/api/v1/audit-logs", params={"target_type": "publish_target", "target_id": target_b}
        ).json()
        assert [r["action"] for r in by_target["items"]] == ["publish.success", "publish.confirm"]

        # time range: since only, until only, closed interval [t1, t3], exact instant t2 == t2
        since_only = client.get(
            "/api/v1/audit-logs", params={"since": t2.isoformat(), "until": t4.isoformat()}
        ).json()
        assert [r["action"] for r in since_only["items"]] == [
            "webhook.tested",
            "webhook.created",
            "publish.success",
        ]
        until_only = client.get("/api/v1/audit-logs", params={"until": t1.isoformat()}).json()
        assert [r["action"] for r in until_only["items"]] == ["publish.confirm", "publish.created"]
        closed = client.get(
            "/api/v1/audit-logs", params={"since": t1.isoformat(), "until": t3.isoformat()}
        ).json()
        assert [r["action"] for r in closed["items"]] == [
            "webhook.created",
            "publish.success",
            "publish.confirm",
        ]
        exact_instant = client.get(
            "/api/v1/audit-logs", params={"since": t2.isoformat(), "until": t2.isoformat()}
        ).json()
        assert [r["action"] for r in exact_instant["items"]] == ["publish.success"]

        # non-UTC timezone offset (+08:00) and naive ISO timestamp (treated as UTC)
        tz8 = timezone(timedelta(hours=8))
        offset_match = client.get(
            "/api/v1/audit-logs",
            params={"since": t2.astimezone(tz8).isoformat(), "until": t2.astimezone(tz8).isoformat()},
        ).json()
        assert [r["action"] for r in offset_match["items"]] == ["publish.success"]
        naive_match = client.get(
            "/api/v1/audit-logs",
            params={"since": "2026-12-03T12:00:00", "until": "2026-12-03T12:00:00"},
        ).json()
        assert [r["action"] for r in naive_match["items"]] == ["publish.success"]

        # pagination with filters (newest first, total reflects filtered count)
        p1 = client.get(
            "/api/v1/audit-logs",
            params={"action_prefix": "publish.", "limit": 2, "offset": 0},
        ).json()
        p2 = client.get(
            "/api/v1/audit-logs",
            params={"action_prefix": "publish.", "limit": 2, "offset": 2},
        ).json()
        assert p1["total"] == 3 and p2["total"] == 3
        assert [r["action"] for r in p1["items"]] == ["publish.success", "publish.confirm"]
        assert [r["action"] for r in p2["items"]] == ["publish.created"]

        # invalid ranges & invalid query params
        bad_range = client.get(
            "/api/v1/audit-logs", params={"since": t3.isoformat(), "until": t2.isoformat()}
        )
        assert bad_range.status_code == 422 and bad_range.json()["error"]["code"] == "INVALID_RANGE"

        # cross-timezone invalid range: 2026-12-03T20:00:01+08:00 == 12:00:01Z > 12:00:00Z
        bad_tz_range = client.get(
            "/api/v1/audit-logs",
            params={
                "since": (t2 + timedelta(seconds=1)).astimezone(tz8).isoformat(),
                "until": t2.isoformat(),
            },
        )
        assert bad_tz_range.status_code == 422 and bad_tz_range.json()["error"]["code"] == "INVALID_RANGE"

        assert client.get("/api/v1/audit-logs", params={"actor_type": "robot"}).status_code == 422
        assert client.get("/api/v1/audit-logs", params={"since": "not-a-date"}).status_code == 422
        assert client.get("/api/v1/audit-logs", params={"actor_id": "not-a-uuid"}).status_code == 422
        assert client.get("/api/v1/audit-logs", params={"job_id": "not-a-uuid"}).status_code == 422

    # Service-layer validation for actor_type too
    with db.read_session() as session:
        with pytest.raises(ApiError) as exc:
            audit_service.list_audit_logs(session, actor_type="robot")
        assert exc.value.status == 422 and exc.value.code == "INVALID_ACTOR_TYPE"


# --- publish meta.job_id & job_id traceability ---------------------------------------------------


def test_manual_reschedule_retry_cancel_and_metrics_audit_meta_job_id(db: Database, tmp_path: Path) -> None:
    add_user(db, "root", role="admin")
    with _client(db, tmp_path) as client:
        login(client, "root")
        h = csrf(client)
        x_id = account(client, "x", "root")
        sentinel = "PRIVATE-BODY-SENTINEL-DO-NOT-LOG"
        cid = approved_content(client, body=sentinel)
        later = (utcnow() + timedelta(hours=2)).isoformat()
        later2 = (utcnow() + timedelta(hours=3)).isoformat()

        # 1. Create scheduled job, reschedule job & target, fail preflight, retry, manual-done, metrics
        job1 = publish(
            client,
            {"content_id": cid, "targets": [{"platform": "x"}], "scheduled_at": later},
            key="j1",
        ).json()
        job1_id = job1["id"]
        target1_id = job1["targets"][0]["id"]

        assert (
            client.patch(
                f"/api/v1/publish-jobs/{job1_id}", json={"scheduled_at": later2}, headers=h
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/v1/publish-targets/{target1_id}", json={"scheduled_at": None}, headers=h
            ).status_code
            == 200
        )

        # Preflight fails when account is disabled -> publish.failed with job_id
        assert (
            client.patch(f"/api/v1/accounts/{x_id}", json={"status": "disabled"}, headers=h).status_code
            == 200
        )
        run_jobs(db)
        assert target_of(client, job1_id)["state"] == "failed"

        # Re-enable account and retry -> publish.retry with job_id
        assert (
            client.patch(f"/api/v1/accounts/{x_id}", json={"status": "active"}, headers=h).status_code == 200
        )
        assert client.post(f"/api/v1/publish-targets/{target1_id}/retry", headers=h).status_code == 200
        run_jobs(db)
        assert target_of(client, job1_id)["state"] == "awaiting_manual"

        # Manual done -> publish.manual_done with job_id
        done = client.post(
            f"/api/v1/publish-targets/{target1_id}/manual-done",
            json={"post_url": "https://x.com/root/status/101"},
            headers=h,
        )
        assert done.status_code == 200

        # Record & delete metrics -> metrics.recorded & metrics.deleted with job_id
        snap = client.post(f"/api/v1/posts/{target1_id}/metrics", json={"views": 500, "likes": 42}, headers=h)
        assert snap.status_code == 201
        snap_id = snap.json()["id"]
        assert client.delete(f"/api/v1/posts/{target1_id}/metrics/{snap_id}", headers=h).status_code == 204

        # 2. Second job cancelled -> publish.cancel with job2_id (isolated from job1)
        cid2 = approved_content(client, body="another post")
        job2 = publish(client, {"content_id": cid2, "targets": [{"platform": "x"}]}, key="j2").json()
        job2_id = job2["id"]
        assert client.post(f"/api/v1/publish-jobs/{job2_id}/cancel", headers=h).status_code == 200

        # Verify ?job_id= returns the complete trail for job1 and nothing from job2
        trail1 = _audit_rows_for_job(client, job1_id)
        actions1 = [row["action"] for row in trail1["items"]]
        assert set(actions1) == {
            "publish.created",
            "publish.reschedule",
            "publish.failed",
            "publish.retry",
            "publish.manual_done",
            "metrics.recorded",
            "metrics.deleted",
        }
        assert actions1.count("publish.reschedule") == 2
        for row in trail1["items"]:
            assert row["meta"]["job_id"] == job1_id
            assert sentinel not in str(row["meta"])

        failed_row = next(r for r in trail1["items"] if r["action"] == "publish.failed")
        assert failed_row["meta"]["error_code"] == "ACCOUNT_INACTIVE"
        created_row = next(r for r in trail1["items"] if r["action"] == "publish.created")
        assert created_row["meta"]["content_id"] == cid and created_row["meta"]["platforms"] == ["x"]

        # Combined job_id + action_prefix
        publish_only = _audit_rows_for_job(client, job1_id, action_prefix="publish.")
        assert all(r["action"].startswith("publish.") for r in publish_only["items"])
        assert publish_only["total"] == trail1["total"] - 2

        # Job 2 trail
        trail2 = _audit_rows_for_job(client, job2_id)
        assert {r["action"] for r in trail2["items"]} == {"publish.created", "publish.cancel"}
        assert all(r["meta"]["job_id"] == job2_id for r in trail2["items"])

        # Unknown job_id returns empty page cleanly
        assert _audit_rows_for_job(client, str(uuid.uuid4())) == {"items": [], "total": 0}


def test_confirm_success_failed_unknown_resolve_and_auto_submit_meta_job_id(
    db: Database, tmp_path: Path, fake_api: FakeApi
) -> None:
    root = add_user(db, "root", role="admin")
    with _client(db, tmp_path) as client:
        login(client, "root")
        h = csrf(client)
        x_id = account(client, "x", "root")
        _link_api_channel(db, root.id, x_id)
        sentinel = "SECRET-SUBMIT-BODY-SENTINEL"

        def make_ready(key: str) -> tuple[str, str]:
            cid = approved_content(client, body=f"{sentinel} {key}")
            job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}, key=key).json()
            run_jobs(db)
            return job["id"], target_of(client, job["id"])["id"]

        # 1. Confirm -> success
        fake_api.mode = "success"
        j_ok, t_ok = make_ready("ok")
        assert client.post(f"/api/v1/publish-targets/{t_ok}/confirm", headers=h).status_code == 200
        run_jobs(db)
        trail_ok = _audit_rows_for_job(client, j_ok)
        assert {r["action"] for r in trail_ok["items"]} == {
            "publish.created",
            "publish.confirm",
            "publish.success",
        }
        assert all(r["meta"]["job_id"] == j_ok for r in trail_ok["items"])
        confirm_row = next(r for r in trail_ok["items"] if r["action"] == "publish.confirm")
        assert confirm_row["meta"]["platform"] == "x" and confirm_row["meta"]["agent_direct"] is False

        # 2. Confirm -> failed
        fake_api.mode = "failed"
        j_fail, t_fail = make_ready("fail")
        assert client.post(f"/api/v1/publish-targets/{t_fail}/confirm", headers=h).status_code == 200
        run_jobs(db)
        trail_fail = _audit_rows_for_job(client, j_fail)
        assert {r["action"] for r in trail_fail["items"]} == {
            "publish.created",
            "publish.confirm",
            "publish.failed",
        }
        assert all(r["meta"]["job_id"] == j_fail for r in trail_fail["items"])
        fail_row = next(r for r in trail_fail["items"] if r["action"] == "publish.failed")
        assert fail_row["meta"]["error_code"] == "CHANNEL_REFUSED"

        # 3. Confirm -> unknown -> resolve(outcome="failed") (no duplicate publish.failed!)
        fake_api.mode = "unknown"
        j_unk, t_unk = make_ready("unk")
        assert client.post(f"/api/v1/publish-targets/{t_unk}/confirm", headers=h).status_code == 200
        run_jobs(db)
        assert (
            client.post(
                f"/api/v1/publish-targets/{t_unk}/resolve",
                json={"outcome": "failed"},
                headers=h,
            ).status_code
            == 200
        )
        trail_unk = _audit_rows_for_job(client, j_unk)
        unk_actions = [r["action"] for r in trail_unk["items"]]
        assert set(unk_actions) == {
            "publish.created",
            "publish.confirm",
            "publish.unknown",
            "publish.resolve",
        }
        assert "publish.failed" not in unk_actions
        assert all(r["meta"]["job_id"] == j_unk for r in trail_unk["items"])
        unk_row = next(r for r in trail_unk["items"] if r["action"] == "publish.unknown")
        assert unk_row["meta"]["cause"] == "broken_off"
        res_row = next(r for r in trail_unk["items"] if r["action"] == "publish.resolve")
        assert res_row["meta"]["outcome"] == "failed"

        # 4. finish_submit non-terminal state -> unknown (cause="no_answer") with job_id
        j_async, t_async = make_ready("async")
        assert client.post(f"/api/v1/publish-targets/{t_async}/confirm", headers=h).status_code == 200
        publishing.finish_submit(db, uuid.UUID(t_async), 0, state="accepted")
        trail_async = _audit_rows_for_job(client, j_async, action="publish.unknown")
        assert trail_async["total"] == 1
        assert trail_async["items"][0]["meta"] == {"job_id": j_async, "cause": "no_answer"}

        # 5. Scheduled auto-submit -> success
        fake_api.mode = "success"
        cid_auto = approved_content(client, body=f"{sentinel} auto")
        later = (utcnow() + timedelta(hours=1)).isoformat()
        j_auto = publish(
            client,
            {
                "content_id": cid_auto,
                "targets": [{"platform": "x", "auto_submit": True}],
                "scheduled_at": later,
            },
            key="auto",
        ).json()["id"]
        make_due(db)
        run_jobs(db)
        trail_auto = _audit_rows_for_job(client, j_auto)
        assert {r["action"] for r in trail_auto["items"]} == {
            "publish.created",
            "publish.auto_submit",
            "publish.success",
        }
        assert all(r["meta"]["job_id"] == j_auto for r in trail_auto["items"])

        # Ensure no post body ever leaked into audit meta
        with db.read_session() as session:
            all_meta = list(session.scalars(select(AuditLog.meta)))
        assert sentinel not in str(all_meta)


def test_extension_fill_fail_offline_and_publish_audit_meta_job_id(db: Database, tmp_path: Path) -> None:
    add_user(db, "root", role="admin")
    with _client(db, tmp_path) as client:
        login(client, "root")
        h = csrf(client)
        channel_id, ext = paired_channel(client)
        x_id = account(client, "x", "root")
        assert link(client, channel_id, x_id).status_code == 200
        sentinel = "EXTENSION-BODY-SENTINEL-NO-LEAK"

        # Flow A: extension fill -> link_captured
        cid1 = approved_content(client, body=f"{sentinel} 1")
        j1 = publish(client, {"content_id": cid1, "targets": [{"platform": "x"}]}, key="ext-1").json()["id"]
        run_jobs(db)
        (task1,) = claim(client, ext)
        assert (
            client.post(
                f"/api/v1/extension/tasks/{task1['id']}/filled",
                json={"unfilled": ["tags"], "tab_url": "https://x.com/compose/post"},
                headers=ext,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/extension/tasks/{task1['id']}/published",
                json={"post_url": "https://x.com/root/status/501"},
                headers=ext,
            ).status_code
            == 200
        )
        trail1 = _audit_rows_for_job(client, j1)
        assert [r["action"] for r in trail1["items"]] == [
            "publish.link_captured",
            "publish.filled",
            "publish.created",
        ]
        assert all(r["meta"]["job_id"] == j1 for r in trail1["items"])
        filled_row = next(r for r in trail1["items"] if r["action"] == "publish.filled")
        assert filled_row["meta"]["via"] == "extension" and filled_row["meta"]["unfilled"] == ["tags"]
        captured_row = next(r for r in trail1["items"] if r["action"] == "publish.link_captured")
        assert captured_row["meta"]["via"] == "extension"

        # Flow B: extension fails prefill -> retry
        cid2 = approved_content(client, body=f"{sentinel} 2")
        j2_data = publish(client, {"content_id": cid2, "targets": [{"platform": "x"}]}, key="ext-2").json()
        j2 = j2_data["id"]
        t2 = j2_data["targets"][0]["id"]
        run_jobs(db)
        (task2,) = claim(client, ext)
        assert (
            client.post(
                f"/api/v1/extension/tasks/{task2['id']}/failed",
                json={"error": "composer box not found"},
                headers=ext,
            ).status_code
            == 200
        )
        assert client.post(f"/api/v1/publish-targets/{t2}/retry", headers=h).status_code == 200
        trail2 = _audit_rows_for_job(client, j2)
        assert {r["action"] for r in trail2["items"]} == {
            "publish.created",
            "publish.failed",
            "publish.retry",
        }
        assert all(r["meta"]["job_id"] == j2 for r in trail2["items"])
        ext_fail_row = next(r for r in trail2["items"] if r["action"] == "publish.failed")
        assert (
            ext_fail_row["meta"]["via"] == "extension"
            and ext_fail_row["meta"]["error_code"] == "PREFILL_FAILED"
        )

        # Flow C: extension goes offline -> sweep fails queued task with EXTENSION_OFFLINE
        run_jobs(db)  # queues new task for retried t2
        long_ago = utcnow() - timedelta(minutes=11)
        with db.session() as session:
            session.execute(
                update(Channel).where(Channel.kind == "extension").values(health_checked_at=long_ago)
            )
            session.execute(
                update(ExtensionTask).where(ExtensionTask.state == "queued").values(created_at=long_ago)
            )
            session.commit()
        extension.sweep(db)
        trail2_after = _audit_rows_for_job(client, j2, action="publish.failed")
        assert trail2_after["total"] == 2
        offline_row = trail2_after["items"][0]
        assert (
            offline_row["actor_type"] == "system"
            and offline_row["meta"]["job_id"] == j2
            and offline_row["meta"]["error_code"] == "EXTENSION_OFFLINE"
            and "via" not in offline_row["meta"]
        )

        # Confirm agent token with admin scope can read the same filtered trail
        admin_tok = make_token(client, ["read", "admin"])
        with TestClient(client.app, base_url=BASE) as tok_client:
            resp = tok_client.get(
                "/api/v1/audit-logs",
                params={"job_id": j1, "actor_type": "system"},
                headers=bearer(admin_tok),
            )
            assert resp.status_code == 200
            assert [r["action"] for r in resp.json()["items"]] == ["publish.link_captured", "publish.filled"]

        with db.read_session() as session:
            all_meta = list(session.scalars(select(AuditLog.meta)))
        assert sentinel not in str(all_meta)
