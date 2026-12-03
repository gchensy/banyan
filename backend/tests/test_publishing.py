"""Publish jobs, the target state machine and the human gate (docs/05 §4–§7, docs/03 §5.3–§5.4,
docs/08 §4) — on both databases, with the real worker running the jobs.

Only the manual channel ships in P1; the confirm → submit path is exercised through a fake API
channel registered for the test (docs/11: adapters get contract tests with fake channels).
"""

import asyncio
import io
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, update
from test_identity import BASE, _client, actions, add_user, bearer, csrf, login, make_token

from banyan.channels import base as channel_base
from banyan.channels.base import ChannelHealth, FillResult, SubmitOutcomeUnknown, SubmitResult, TargetSnapshot
from banyan.clock import utcnow
from banyan.db.base import Database
from banyan.errors import ApiError
from banyan.models import Account, AccountChannel, Channel, Job, PublishTarget, User
from banyan.services import publishing
from banyan.worker import Worker


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


class FakeApi:
    """Fills to ``ready`` and submits, as an API channel would; ``mode`` picks the outcome."""

    kind = "api"
    timeout_s = 0.5

    def __init__(self) -> None:
        self.mode = "success"
        self.filled: list[TargetSnapshot] = []
        self.submitted: list[str | None] = []
        self.cancelled: list[str] = []

    async def health(self) -> ChannelHealth:
        return ChannelHealth("ok")

    async def fill(self, target: TargetSnapshot) -> FillResult:
        self.filled.append(target)
        return FillResult(
            "ready", handle=f"h-{target.target_id}-{len(self.filled)}", filled_url="https://x.com/c"
        )

    async def submit(self, target: TargetSnapshot, handle: str | None) -> SubmitResult:
        self.submitted.append(handle)
        if self.mode == "unknown":
            raise SubmitOutcomeUnknown("connection reset")
        if self.mode == "hang":
            await asyncio.sleep(5)
        if self.mode == "failed":
            return SubmitResult("failed", error="duplicate status")
        return SubmitResult("success", post_url="https://x.com/ana/status/42", external_id="42")

    async def cancel(self, handle: str) -> None:
        self.cancelled.append(handle)


@pytest.fixture
def fake_api() -> Iterator[FakeApi]:
    fake = FakeApi()
    channel_base.PUBLISHERS["api"] = fake
    yield fake
    channel_base.PUBLISHERS.pop("api", None)


# --- helpers -------------------------------------------------------------------------------------


def run_jobs(db: Database) -> int:
    async def go() -> int:
        worker = Worker(db, worker_id="test")
        done = 0
        while await worker.run_once():
            done += 1
        return done

    return asyncio.run(go())


def png(width: int = 300, height: int = 400) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "teal").save(buffer, "PNG")
    return buffer.getvalue()


def account(client: TestClient, platform: str, handle: str, **extra: Any) -> str:
    response = client.post(
        "/api/v1/accounts", json={"platform_code": platform, "handle": handle, **extra}, headers=csrf(client)
    )
    assert response.status_code == 201, response.text
    account_id: str = response.json()["id"]
    return account_id


def approved_content(client: TestClient, platform: str = "x", **variant: Any) -> str:
    h = csrf(client)
    content_type = "article" if platform == "zhihu" else "dynamic"
    cid: str = client.post(
        "/api/v1/contents",
        json={"content_type": content_type, "title": "开源周报", "platforms": [platform]},
        headers=h,
    ).json()["id"]
    variant.setdefault("body", "Banyan 0.1 发布")
    written = client.put(
        f"/api/v1/contents/{cid}/variants/{platform}", json=variant, headers={**h, "If-Match": "0"}
    )
    assert written.json()["status"] == "valid", written.text
    approved = client.post(
        f"/api/v1/contents/{cid}/variants/{platform}/approve", headers={**h, "If-Match": "1"}
    )
    assert approved.status_code == 200, approved.text
    return cid


def publish(client: TestClient, body: dict[str, Any], key: str | None = "k1", **headers: str) -> Any:
    h = {**csrf(client), **headers}
    if key is not None:
        h["Idempotency-Key"] = key
    return client.post("/api/v1/publish-jobs", json=body, headers=h)


def target_of(client: TestClient, job_id: str, index: int = 0) -> dict[str, Any]:
    target: dict[str, Any] = client.get(f"/api/v1/publish-jobs/{job_id}").json()["targets"][index]
    return target


def link_api_channel(db: Database, account_id: str) -> str:
    with db.session() as session:
        user = session.scalars(select(User).where(User.username == "ana")).one()
        channel = Channel(owner_id=user.id, name="X API", kind="api", health_status="ok", config_public={})
        session.add(channel)
        session.flush()
        session.add(
            AccountChannel(
                account_id=uuid.UUID(account_id),
                channel_id=channel.id,
                remote_account_id="ana",
                is_default_publish=True,
            )
        )
        session.commit()
        return str(channel.id)


def make_due(db: Database) -> None:
    """Pretend two hours went by for everything queued (dispatch keeps running before fire)."""
    with db.session() as session:
        for job in session.scalars(select(Job).where(Job.state == "queued")):
            job.run_after = job.run_after - timedelta(hours=2)
        session.commit()


# --- the manual channel, end to end --------------------------------------------------------------


def test_manual_publishing_end_to_end(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client, tags=["开源"])
    body = {"content_id": cid, "targets": [{"platform": "x"}]}

    missing = publish(client, body, key=None)
    assert missing.status_code == 428 and missing.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    created = publish(client, body)
    assert created.status_code == 201, created.text
    job = created.json()
    (target,) = job["targets"]
    assert (job["status"], target["state"], target["channel"]["kind"], target["risk_level"]) == (
        "active",
        "pending",
        "manual",
        "low",
    )
    replay = publish(client, body)
    assert replay.status_code == 200 and replay.json()["id"] == job["id"]
    other = publish(client, {**body, "targets": [{"platform": "x", "auto_submit": False}, {"platform": "x"}]})
    assert other.status_code == 409 and other.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    assert run_jobs(db) == 1
    target = target_of(client, job["id"])
    assert target["state"] == "awaiting_manual"
    payload = target["payload"]
    assert (payload["body"], payload["tags"], payload["publish_url"]) == (
        "Banyan 0.1 发布\n\n#开源",
        [],
        "https://x.com/compose/post",
    )
    assert target["payload_sha256"] and [e["event"] for e in target["logs"]] == [
        "created",
        "filling",
        "awaiting_manual",
    ]

    secret = make_token(client, ["read", "write", "publish"])
    with TestClient(client.app, base_url=BASE) as agent:
        refused = agent.post(
            f"/api/v1/publish-targets/{target['id']}/manual-done",
            json={"post_url": "https://x.com/ana/status/1"},
            headers=bearer(secret),
        )
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "HUMAN_ONLY"
    done_url = f"/api/v1/publish-targets/{target['id']}/manual-done"
    bad = client.post(done_url, json={"post_url": "javascript:alert(1)"}, headers=csrf(client))
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "INVALID_POST_URL"
    future = (utcnow() + timedelta(days=1)).isoformat()
    later = client.post(
        done_url, json={"post_url": "https://x.com/a/1", "published_at": future}, headers=csrf(client)
    )
    assert later.json()["error"]["code"] == "PUBLISHED_IN_FUTURE"
    done = client.post(done_url, json={"post_url": " https://x.com/ana/status/1 "}, headers=csrf(client))
    assert done.status_code == 200, done.text
    assert (done.json()["state"], done.json()["post_url"], done.json()["confirmed_via"]) == (
        "success",
        "https://x.com/ana/status/1",
        "ui",
    )
    finished = client.get(f"/api/v1/publish-jobs/{job['id']}").json()
    assert finished["status"] == "done" and finished["completed_at"] is not None
    content = client.get(f"/api/v1/contents/{cid}").json()
    assert content["status"] == "published" and content["published_at"] is not None
    listed = client.get("/api/v1/publish-jobs", params={"content_id": cid}).json()
    assert listed["total"] == 1 and listed["items"][0]["states"] == {"success": 1}
    assert {"publish.created", "publish.manual_done"} <= set(actions(db))


def test_creation_refusals(client: TestClient, db: Database) -> None:
    x = account(client, "x", "ana")
    zhihu = account(client, "zhihu", "ana-zh")
    h = csrf(client)
    cid = client.post(
        "/api/v1/contents", json={"content_type": "dynamic", "platforms": ["x"]}, headers=h
    ).json()["id"]

    def code(targets: list[dict[str, Any]], key: str, **extra: Any) -> str:
        response = publish(client, {"content_id": cid, "targets": targets, **extra}, key=key)
        assert response.status_code in (403, 409, 422), response.text
        result: str = response.json()["error"]["code"]
        return result

    assert code([{"platform": "x"}], "a") == "VALIDATION_FAILED"  # still an empty variant
    client.put(f"/api/v1/contents/{cid}/variants/x", json={"body": "hi"}, headers={**h, "If-Match": "0"})
    assert code([{"platform": "x"}], "b") == "VALIDATION_FAILED"  # valid, but not reviewed
    client.post(f"/api/v1/contents/{cid}/variants/x/approve", headers={**h, "If-Match": "1"})

    assert code([{"platform": "x", "account_id": zhihu}], "c") == "ACCOUNT_PLATFORM_MISMATCH"
    assert (
        code([{"platform": "x", "account_id": x}, {"platform": "x", "account_id": x}], "d")
        == "DUPLICATE_TARGET"
    )
    assert code([{"platform": "x", "auto_submit": True}], "e", scheduled_at=None) == "AUTO_SUBMIT_NOT_ALLOWED"
    past = (utcnow() - timedelta(hours=1)).isoformat()
    assert code([{"platform": "x"}], "f", scheduled_at=past) == "SCHEDULE_IN_PAST"
    client.patch(f"/api/v1/accounts/{x}", json={"status": "disabled"}, headers=h)
    assert code([{"platform": "x", "account_id": x}], "g") == "ACCOUNT_INACTIVE"
    client.delete(f"/api/v1/accounts/{x}", headers=h)
    assert code([{"platform": "x"}], "h") == "NO_DEFAULT_ACCOUNT"
    assert code([], "i") == "INVALID_REQUEST"

    secret = make_token(client, ["read", "write"])
    account(client, "x", "ana2")
    with TestClient(client.app, base_url=BASE) as agent:
        later = (utcnow() + timedelta(hours=1)).isoformat()
        refused = agent.post(
            "/api/v1/publish-jobs",
            json={
                "content_id": cid,
                "targets": [{"platform": "x", "auto_submit": True}],
                "scheduled_at": later,
            },
            headers={**bearer(secret), "Idempotency-Key": "j"},
        )
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "HUMAN_ONLY"
        # a token may still create jobs and see them prefilled; it cannot finish a manual one
        ok = agent.post(
            "/api/v1/publish-jobs",
            json={"content_id": cid, "targets": [{"platform": "x"}]},
            headers={**bearer(secret), "Idempotency-Key": "k"},
        )
        assert ok.status_code == 201


# --- edits, cancel, retry, duplicates ------------------------------------------------------------


def test_editing_the_variant_sends_targets_back_for_review(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    h = csrf(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    run_jobs(db)
    assert target_of(client, job["id"])["state"] == "awaiting_manual"

    client.put(
        f"/api/v1/contents/{cid}/variants/x", json={"body": "改过的正文"}, headers={**h, "If-Match": "1"}
    )
    waiting = target_of(client, job["id"])
    assert (waiting["state"], waiting["payload"], waiting["logs"][-1]["event"]) == (
        "pending",
        None,
        "variant_changed",
    )
    run_jobs(db)
    assert target_of(client, job["id"])["state"] == "pending"  # nothing happens until it is approved again

    client.post(f"/api/v1/contents/{cid}/variants/x/approve", headers={**h, "If-Match": "2"})
    run_jobs(db)
    again = target_of(client, job["id"])
    assert (again["state"], again["variant_version"], again["payload"]["body"]) == (
        "awaiting_manual",
        2,
        "改过的正文",
    )

    client.post(f"/api/v1/contents/{cid}/variants/x/unapprove", headers=h)
    assert target_of(client, job["id"])["state"] == "pending"
    in_use = client.delete(f"/api/v1/contents/{cid}/variants/x", headers={**h, "If-Match": "2"})
    assert in_use.status_code == 409 and in_use.json()["error"]["code"] == "VARIANT_IN_USE"


def test_cancel_retry_and_failures(client: TestClient, db: Database) -> None:
    x = account(client, "x", "ana")
    cid = approved_content(client)
    h = csrf(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    # the account is switched off before the worker gets to it: the preflight fails the target
    client.patch(f"/api/v1/accounts/{x}", json={"status": "disabled"}, headers=h)
    run_jobs(db)
    failed = target_of(client, job["id"])
    assert (failed["state"], failed["error"]) == ("failed", "The account is disabled")
    assert client.get(f"/api/v1/publish-jobs/{job['id']}").json()["status"] == "failed"

    client.patch(f"/api/v1/accounts/{x}", json={"status": "active"}, headers=h)
    retried = client.post(f"/api/v1/publish-targets/{failed['id']}/retry", headers=h).json()
    assert (retried["state"], retried["attempts"]) == ("pending", 1)
    run_jobs(db)
    assert target_of(client, job["id"])["state"] == "awaiting_manual"
    assert client.post(f"/api/v1/publish-targets/{failed['id']}/retry", headers=h).status_code == 409

    cancelled = client.post(f"/api/v1/publish-jobs/{job['id']}/cancel", headers=h).json()
    assert cancelled["status"] == "cancelled" and cancelled["targets"][0]["state"] == "cancelled"
    done = client.post(
        f"/api/v1/publish-targets/{failed['id']}/manual-done",
        json={"post_url": "https://x.com/a/1"},
        headers=h,
    )
    assert done.status_code == 409 and done.json()["error"]["code"] == "INVALID_STATE"

    with db.session() as session:
        target = session.get(PublishTarget, uuid.UUID(failed["id"]))
        assert target is not None
        target.state = "failed"
        target.logs = [*target.logs, *({"at": "x", "event": "retry"} for _ in range(3))]
        session.commit()
    limit = client.post(f"/api/v1/publish-targets/{failed['id']}/retry", headers=h)
    assert limit.status_code == 409 and limit.json()["error"]["code"] == "RETRY_LIMIT"


def test_the_same_post_to_the_same_account_is_refused(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    first = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}, key="one").json()
    run_jobs(db)
    tid = target_of(client, first["id"])["id"]
    client.post(
        f"/api/v1/publish-targets/{tid}/manual-done",
        json={"post_url": "https://x.com/a/1"},
        headers=csrf(client),
    )
    second = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}, key="two").json()
    run_jobs(db)
    repeat = target_of(client, second["id"])
    assert (repeat["state"], repeat["error"]) == (
        "failed",
        "Already published to this account in the last 30 days",
    )


def test_missing_media_files_block_the_prefill(client: TestClient, db: Database, tmp_path: Path) -> None:
    account(client, "xiaohongshu", "ana-xhs")
    h = csrf(client)
    material = client.post("/api/v1/materials", files={"file": ("a.png", png())}, headers=h).json()[
        "material"
    ]
    cid = approved_content(client, "xiaohongshu", title="标题", media=[{"material_id": material["id"]}])
    for path in (tmp_path / "media").rglob("orig.png"):
        path.unlink()
    job = publish(client, {"content_id": cid, "targets": [{"platform": "xiaohongshu"}]}).json()
    run_jobs(db)
    target = target_of(client, job["id"])
    assert target["state"] == "failed" and "Media file missing" in target["error"]


# --- channels that submit: the gate --------------------------------------------------------------


def test_confirm_submits_through_the_channel(client: TestClient, db: Database, fake_api: FakeApi) -> None:
    x = account(client, "x", "ana")
    link_api_channel(db, x)
    cid = approved_content(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    run_jobs(db)
    ready = target_of(client, job["id"])
    assert (ready["state"], ready["channel"]["kind"], ready["filled_url"]) == (
        "ready",
        "api",
        "https://x.com/c",
    )
    assert fake_api.filled[0].remote_account_id == "ana"

    confirmed = client.post(f"/api/v1/publish-targets/{ready['id']}/confirm", headers=csrf(client))
    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["state"], confirmed.json()["confirmed_via"]) == ("submitting", "ui")
    run_jobs(db)
    done = target_of(client, job["id"])
    assert (done["state"], done["post_url"], done["external_id"]) == (
        "success",
        "https://x.com/ana/status/42",
        "42",
    )
    assert fake_api.submitted == [ready["handle"]]
    assert "publish.confirm" in actions(db)


def test_tokens_submit_only_when_opted_in(client: TestClient, db: Database, fake_api: FakeApi) -> None:
    x = account(client, "x", "ana")
    link_api_channel(db, x)
    cid = approved_content(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    run_jobs(db)
    tid = target_of(client, job["id"])["id"]
    plain = make_token(client, ["read", "write", "publish"])
    opted = make_token(client, ["read", "write", "publish"], allow_agent_submit=True)
    no_scope = make_token(client, ["read", "write"], allow_agent_submit=True)
    with TestClient(client.app, base_url=BASE) as agent:
        url = f"/api/v1/publish-targets/{tid}/confirm"
        assert agent.post(url, headers=bearer(no_scope)).status_code == 403
        off = agent.post(url, json={"confirmed": True}, headers=bearer(plain))
        assert off.status_code == 403 and off.json()["error"]["code"] == "CONFIRM_REQUIRED"
        unsaid = agent.post(url, headers=bearer(opted))
        assert unsaid.status_code == 422 and unsaid.json()["error"]["code"] == "CONFIRM_REQUIRED"
        ok = agent.post(url, json={"confirmed": True}, headers=bearer(opted))
        assert ok.status_code == 200 and ok.json()["confirmed_via"] == "api"
    run_jobs(db)
    assert target_of(client, job["id"])["state"] == "success"


def test_high_risk_platforms_never_submit_for_a_token() -> None:
    agent = publishing.Actor.token(uuid.uuid4(), "member", uuid.uuid4(), ["publish"], allow_agent_submit=True)
    with pytest.raises(ApiError) as refused:
        publishing._check_gate(agent, "high", True)
    assert refused.value.code == "HIGH_RISK_REQUIRES_UI"
    publishing._check_gate(agent, "medium", True)  # allowed (and audited as agent_direct)
    person = publishing.Actor.human(uuid.uuid4(), "member")
    publishing._check_gate(person, "high", False)


def test_submit_outcomes(client: TestClient, db: Database, fake_api: FakeApi) -> None:
    x = account(client, "x", "ana")
    link_api_channel(db, x)
    h = csrf(client)

    def ready_target(key: str) -> tuple[str, str]:
        cid = approved_content(client, body=f"post {key}")
        job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}, key=key).json()
        run_jobs(db)
        return job["id"], target_of(client, job["id"])["id"]

    fake_api.mode = "unknown"
    job_id, tid = ready_target("u")
    client.post(f"/api/v1/publish-targets/{tid}/confirm", headers=h)
    run_jobs(db)
    unknown = target_of(client, job_id)
    assert unknown["state"] == "unknown" and "connection reset" in unknown["error"]
    assert client.get(f"/api/v1/publish-jobs/{job_id}").json()["status"] == "active"  # not terminal
    assert client.post(f"/api/v1/publish-targets/{tid}/cancel", headers=h).status_code == 409
    assert run_jobs(db) == 0  # never retried
    secret = make_token(client, ["read", "write", "publish"], allow_agent_submit=True)
    with TestClient(client.app, base_url=BASE) as agent:
        refused = agent.post(
            f"/api/v1/publish-targets/{tid}/resolve", json={"outcome": "failed"}, headers=bearer(secret)
        )
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "HUMAN_ONLY"
    resolved = client.post(
        f"/api/v1/publish-targets/{tid}/resolve",
        json={"outcome": "success", "post_url": "https://x.com/ana/status/7"},
        headers=h,
    ).json()
    assert (resolved["state"], resolved["post_url"]) == ("success", "https://x.com/ana/status/7")

    fake_api.mode = "hang"
    job_id, tid = ready_target("t")
    client.post(f"/api/v1/publish-targets/{tid}/confirm", headers=h)
    run_jobs(db)
    assert target_of(client, job_id)["state"] == "unknown"  # a timeout may have posted

    fake_api.mode = "failed"
    job_id, tid = ready_target("f")
    client.post(f"/api/v1/publish-targets/{tid}/confirm", headers=h)
    run_jobs(db)
    failed = target_of(client, job_id)
    assert (failed["state"], failed["error"]) == ("failed", "duplicate status")


def test_confirming_changed_content_is_refused(client: TestClient, db: Database, fake_api: FakeApi) -> None:
    x = account(client, "x", "ana")
    link_api_channel(db, x)
    cid = approved_content(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    run_jobs(db)
    target = target_of(client, job["id"])
    with db.session() as session:  # what the person looked at is no longer what would be sent
        session.execute(
            update(PublishTarget)
            .where(PublishTarget.id == uuid.UUID(target["id"]))
            .values(payload_sha256="0" * 64)
        )
        session.commit()
    stale = client.post(f"/api/v1/publish-targets/{target['id']}/confirm", headers=csrf(client))
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_PAYLOAD"
    after = target_of(client, job["id"])
    assert (after["state"], after["attempts"]) == ("pending", 1)
    run_jobs(db)
    assert target_of(client, job["id"])["state"] == "ready"
    assert fake_api.cancelled == [target["handle"]]  # the old prefill was withdrawn


def test_batch_confirm_is_for_low_and_medium_risk_only(
    client: TestClient, db: Database, fake_api: FakeApi
) -> None:
    x = account(client, "x", "ana")
    account(client, "xiaohongshu", "ana-xhs")
    link_api_channel(db, x)
    h = csrf(client)
    material = client.post("/api/v1/materials", files={"file": ("a.png", png())}, headers=h).json()[
        "material"
    ]
    cid = client.post(
        "/api/v1/contents", json={"content_type": "dynamic", "platforms": ["x", "xiaohongshu"]}, headers=h
    ).json()["id"]
    for platform, body in (
        ("x", {"body": "hi"}),
        ("xiaohongshu", {"title": "标题", "body": "正文", "media": [{"material_id": material["id"]}]}),
    ):
        client.put(f"/api/v1/contents/{cid}/variants/{platform}", json=body, headers={**h, "If-Match": "0"})
        client.post(f"/api/v1/contents/{cid}/variants/{platform}/approve", headers={**h, "If-Match": "1"})
    job = publish(
        client, {"content_id": cid, "targets": [{"platform": "x"}, {"platform": "xiaohongshu"}]}
    ).json()
    run_jobs(db)
    by_platform = {
        t["platform_code"]: t for t in client.get(f"/api/v1/publish-jobs/{job['id']}").json()["targets"]
    }
    assert (by_platform["x"]["state"], by_platform["xiaohongshu"]["state"]) == ("ready", "awaiting_manual")
    url = f"/api/v1/publish-jobs/{job['id']}/confirm"
    mixed = client.post(url, json={"target_ids": [t["id"] for t in by_platform.values()]}, headers=h)
    assert mixed.status_code == 422 and mixed.json()["error"]["code"] == "HIGH_RISK_REQUIRES_INDIVIDUAL"
    batch = client.post(url, json={"target_ids": [by_platform["x"]["id"]]}, headers=h)
    assert batch.status_code == 200 and batch.json()["stale_target_ids"] == []
    # a high-risk platform cannot even be routed through a channel that submits
    xhs_account = client.get("/api/v1/accounts", params={"platform": "xiaohongshu"}).json()["items"][0]["id"]
    api_channel = link_api_channel(db, xhs_account)
    routed = publish(
        client,
        {"content_id": cid, "targets": [{"platform": "xiaohongshu", "channel_id": api_channel}]},
        key="xhs-api",
    )
    assert routed.status_code == 422 and routed.json()["error"]["code"] == "CHANNEL_NOT_ALLOWED"


# --- scheduling ----------------------------------------------------------------------------------


def test_scheduled_jobs_and_rescheduling(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    later = (utcnow() + timedelta(hours=1)).isoformat()
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}], "scheduled_at": later}).json()
    assert job["status"] == "scheduled"
    assert run_jobs(db) == 0  # prefilled ten minutes before the time, not now
    now = client.patch(
        f"/api/v1/publish-jobs/{job['id']}", json={"scheduled_at": None}, headers=csrf(client)
    ).json()
    assert (now["status"], now["targets"][0]["attempts"]) == ("active", 1)
    run_jobs(db)
    assert target_of(client, job["id"])["state"] == "awaiting_manual"
    moved = client.patch(
        f"/api/v1/publish-targets/{now['targets'][0]['id']}",
        json={"scheduled_at": later},
        headers=csrf(client),
    )
    assert moved.status_code == 409  # already prefilled
    make_due(db)
    run_jobs(db)  # the stale dispatch and schedule jobs from the first attempt do nothing
    assert target_of(client, job["id"])["state"] == "awaiting_manual"


def test_auto_submit_at_the_scheduled_time(client: TestClient, db: Database, fake_api: FakeApi) -> None:
    x = account(client, "x", "ana")
    link_api_channel(db, x)
    cid = approved_content(client)
    later = (utcnow() + timedelta(hours=1)).isoformat()
    job = publish(
        client,
        {"content_id": cid, "targets": [{"platform": "x", "auto_submit": True}], "scheduled_at": later},
    ).json()
    assert job["targets"][0]["auto_submit"] is True
    make_due(db)
    run_jobs(db)
    done = target_of(client, job["id"])
    assert (done["state"], done["confirmed_via"]) == ("success", "ui")
    assert "publish.auto_submit" in actions(db)


def test_jobs_are_private(client: TestClient, db: Database, tmp_path: Path) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        assert bob.get(f"/api/v1/publish-jobs/{job['id']}").status_code == 404
        assert bob.get(f"/api/v1/publish-targets/{job['targets'][0]['id']}").status_code == 404
        assert bob.get("/api/v1/publish-jobs").json()["total"] == 0
        assert publish(bob, {"content_id": cid, "targets": [{"platform": "x"}]}).status_code == 404


def test_review_fixes(client: TestClient, db: Database) -> None:
    x = account(client, "x", "ana")
    cid = approved_content(client)
    h = csrf(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    client.patch(f"/api/v1/accounts/{x}", json={"status": "disabled"}, headers=h)
    run_jobs(db)
    tid = target_of(client, job["id"])["id"]
    # the person fixes the post (v2, approved) and the account, then retries: v2 goes out
    client.put(f"/api/v1/contents/{cid}/variants/x", json={"body": "第二版"}, headers={**h, "If-Match": "1"})
    client.post(f"/api/v1/contents/{cid}/variants/x/approve", headers={**h, "If-Match": "2"})
    client.patch(f"/api/v1/accounts/{x}", json={"status": "active"}, headers=h)
    client.post(f"/api/v1/publish-targets/{tid}/retry", headers=h)
    run_jobs(db)
    retried = target_of(client, job["id"])
    assert (retried["state"], retried["variant_version"], retried["payload"]["body"]) == (
        "awaiting_manual",
        2,
        "第二版",
    )

    # an expiring login does not block, but leaves a warning on the target
    with db.session() as session:
        session.execute(update(Account).where(Account.id == uuid.UUID(x)).values(status="expiring"))
        session.commit()
    second = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}, key="again").json()
    run_jobs(db)
    events = [(e["event"], e.get("detail")) for e in target_of(client, second["id"])["logs"]]
    assert ("warning", "account_expiring") in events


# --- what the publish center needed (PR #18 notes) -----------------------------------------------


def test_failures_carry_a_code_the_ui_can_translate(
    client: TestClient, db: Database, fake_api: FakeApi
) -> None:
    x = account(client, "x", "ana")
    cid = approved_content(client)
    h = csrf(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    client.patch(f"/api/v1/accounts/{x}", json={"status": "disabled"}, headers=h)
    run_jobs(db)
    failed = target_of(client, job["id"])
    assert (failed["error_code"], failed["error_params"]) == ("ACCOUNT_INACTIVE", {"status": "disabled"})
    assert failed["error"] == "The account is disabled"  # the English fallback stays

    # a retry clears the old reason
    client.patch(f"/api/v1/accounts/{x}", json={"status": "active"}, headers=h)
    retried = client.post(f"/api/v1/publish-targets/{failed['id']}/retry", headers=h).json()
    assert (retried["error"], retried["error_code"], retried["error_params"]) == (None, None, None)

    # several reasons at once: the first is the code, all of them are listed
    with db.session() as session:
        target = session.get(PublishTarget, uuid.UUID(failed["id"]))
        assert target is not None
        publishing._fail(
            target,
            publishing.Problem("ACCOUNT_INACTIVE", "The account is expired", {"status": "expired"}),
            publishing.Problem("CHANNEL_DOWN", "The channel is down"),
        )
        session.commit()
    both = target_of(client, job["id"])
    assert both["error_code"] == "ACCOUNT_INACTIVE"
    assert [p["code"] for p in both["error_params"]["problems"]] == ["ACCOUNT_INACTIVE", "CHANNEL_DOWN"]


def test_unknown_outcomes_say_why(client: TestClient, db: Database, fake_api: FakeApi) -> None:
    x = account(client, "x", "ana")
    link_api_channel(db, x)
    cid = approved_content(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    run_jobs(db)
    tid = target_of(client, job["id"])["id"]
    fake_api.mode = "hang"
    client.post(f"/api/v1/publish-targets/{tid}/confirm", headers=csrf(client))
    run_jobs(db)
    unknown = target_of(client, job["id"])
    assert (unknown["error_code"], unknown["error_params"]) == ("OUTCOME_UNKNOWN", {"cause": "timeout"})
    resolved = client.post(
        f"/api/v1/publish-targets/{tid}/resolve", json={"outcome": "failed"}, headers=csrf(client)
    ).json()
    assert resolved["error_code"] == "NOT_PUBLISHED"


def test_variants_count_their_targets(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}, key="one")
    run_jobs(db)
    variant = client.get(f"/api/v1/contents/{cid}").json()["variants"][0]
    assert variant["targets"] == {"awaiting_manual": 1}
    single = client.get(f"/api/v1/contents/{cid}/variants/x").json()
    assert single["targets"] == {"awaiting_manual": 1}


def test_platforms_name_their_metrics(client: TestClient) -> None:
    by_code = {p["code"]: p for p in client.get("/api/v1/platforms").json()}
    assert by_code["x"]["metric_labels"]["shares"] == {"zh": "转帖", "en": "Reposts"}
    assert by_code["zhihu"]["metric_labels"]["likes"] == {"zh": "赞同", "en": "Upvotes"}
    assert set(by_code["xiaohongshu"]["metric_labels"]) == {"views", "likes", "comments", "shares", "saves"}
