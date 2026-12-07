"""P4 Wave 1A dual-DB tests (SQLite + PostgreSQL 18):
- ``agent_runs`` model/migration 0018 (no FKs), sanitization, short-tx recording, query API
  (pagination, filters, INVALID_RANGE, owner-vs-admin isolation), and 90-day zero-write-lock
  retention cleanup tick
- ``GET /api/v1/ideas/topic-context`` completeness, user isolation, and zero credential leaks
- Per-token rate limiter (60/min total, 20/min write, DB-backed 50/day confirm persistence across
  limiter instances, 429 RATE_LIMITED details, thread safety)
- ``services.materials.list_tagsets`` / ``list_hooks`` / ``parse_tagset_items`` helpers.
"""

import hashlib
import json
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, inspect, select
from test_analytics import published, record
from test_identity import _client, add_user, csrf, login
from test_publishing import account

from banyan import jobs
from banyan.actors import Actor
from banyan.clock import utcnow
from banyan.db.base import Database
from banyan.errors import ApiError
from banyan.flows import agent_runs as agent_runs_flows
from banyan.flows import runtime as flows_runtime
from banyan.ids import new_id
from banyan.models import AgentRun, ApiToken, AuditLog
from banyan.ratelimit import TokenRateLimiter, count_daily_confirms
from banyan.services import agent_runs as agent_runs_service
from banyan.services import identity, materials


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana", role="admin")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def _issue_token(
    client: TestClient,
    *,
    name: str,
    scopes: list[str],
    allow_agent_submit: bool = False,
) -> tuple[str, str]:
    res = client.post(
        "/api/v1/api-tokens",
        json={"name": name, "scopes": scopes, "allow_agent_submit": allow_agent_submit},
        headers=csrf(client),
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return body["token"]["id"], body["secret"]


# --- 1. agent_runs schema, sanitization, recording, and no-FK preservation -----------------------


def test_agent_runs_has_no_foreign_keys_and_survives_token_deletion(db: Database) -> None:
    # Verify schema-level invariant (docs/03 §6): agent_runs has ZERO foreign keys on both dialects.
    inspector = inspect(db.engine)
    assert inspector.get_foreign_keys("agent_runs") == []
    index_names = {idx["name"] for idx in inspector.get_indexes("agent_runs")}
    assert {
        "ix_agent_runs_created_at",
        "ix_agent_runs_token_id_created_at",
        "ix_agent_runs_owner_id_created_at",
        "ix_agent_runs_tool_created_at",
    } <= index_names

    user = add_user(db, "alice", role="member")
    human = Actor.human(user.id, "member")
    with db.session() as session:
        created = identity.create_token(
            session,
            human,
            name="ephemeral-agent",
            scopes=["read"],
            expires_at=None,
            allow_agent_submit=False,
        )
        token_id = created.token.id
        session.commit()

    run = agent_runs_service.record_agent_run(
        db,
        tool="list_accounts",
        arguments={"limit": 20},
        status="ok",
        result_summary="Returned 2 accounts",
        duration_ms=14,
        token_id=token_id,
        owner_id=user.id,
        mcp_session_id="sess-preserve-1",
    )

    # Revoke AND physically remove the ApiToken row — agent_runs must remain untouched!
    with db.session() as session:
        identity.revoke_token(session, human, token_id)
        session.execute(delete(ApiToken).where(ApiToken.id == token_id))
        session.commit()

    with db.read_session() as session:
        kept = session.get(AgentRun, run.id)
        assert kept is not None
        assert kept.token_id == token_id
        assert kept.owner_id == user.id
        assert kept.tool == "list_accounts"


def test_sanitize_arguments_redacts_secrets_and_bounds_bodies() -> None:
    long_body = "长正文内容" * 60  # 300 chars (> 200)
    long_excerpt = "E" * 250  # 250 chars (> 200)
    long_note = "N" * 620  # 620 chars (> 500)
    long_tweet = "T" * 240
    raw_bytes = b"\x89PNG\r\n\x1a\nsecret-image-bytes"
    sample_id = new_id()
    raw_api_tok = "banyan_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-"
    raw_ext_tok = "banyan_ext_0123456789abcdefghijKLMNOPQRSTUV"
    raw_wh_sec = "whsec_9876543210zyxwvutsrqponmlkjihgfedcba"

    sanitized = agent_runs_service.sanitize_arguments(
        {
            "content_id": sample_id,
            "token_id": sample_id,
            "platform": "xiaohongshu",
            "handle": "@banyan_demo",
            "db_name": "banyan_test",
            "session_label": "banyan_session",
            "token": "banyan_plain_secret",
            "secret": "my-secret",
            "password": "my-password-123",
            "authorization": "Bearer top-secret-jwt",
            "api_key": "sk-live-123",
            "cookie": "banyan_session=xyz",
            "credentials": {"oauth_token": "x-token", "refresh": "r"},
            "secret_enc": "gAAAAABencrypted",
            "config_enc": "gAAAAABconfig",
            "encryption_key": "fernet-master-key-value",
            "BANYAN_ENCRYPTION_KEY": "fernet-env-key-value",
            "consumer_key": "x-oauth1-consumer-key-value",
            "nested": {
                "apiKey": "nested-camel-key",
                "X-Api-Key": "header-key",
                "header_val": "Bearer inline-bearer-token",
                "embedded_msg": (
                    f"Authorization: Bearer embedded-jwt-999; "
                    f"api={raw_api_tok}; ext={raw_ext_tok}; hook={raw_wh_sec}; handle=@banyan_demo"
                ),
                "list_items": [
                    {"password_hash": "argon2$...", "ok": True},
                ],
            },
            "body": long_body,
            "excerpt": long_excerpt,
            "extra": {"thread": ["short tweet", long_tweet]},
            "note": long_note,
            "short_body": "short ok body",
            "blob": raw_bytes,
        }
    )

    assert sanitized["content_id"] == str(sample_id)
    assert sanitized["token_id"] == str(sample_id)
    assert sanitized["platform"] == "xiaohongshu"
    assert sanitized["handle"] == "@banyan_demo"
    assert sanitized["db_name"] == "banyan_test"
    assert sanitized["session_label"] == "banyan_session"
    assert sanitized["short_body"] == "short ok body"

    for secret_key in (
        "token",
        "secret",
        "password",
        "authorization",
        "api_key",
        "cookie",
        "credentials",
        "secret_enc",
        "config_enc",
        "encryption_key",
        "BANYAN_ENCRYPTION_KEY",
        "consumer_key",
    ):
        assert sanitized[secret_key] == "[REDACTED]", f"{secret_key} was not redacted"

    assert sanitized["nested"]["apiKey"] == "[REDACTED]"
    assert sanitized["nested"]["X-Api-Key"] == "[REDACTED]"
    assert sanitized["nested"]["header_val"] == "[REDACTED]"
    assert sanitized["nested"]["embedded_msg"] == (
        "Authorization: Bearer [REDACTED]; "
        "api=[REDACTED]; ext=[REDACTED]; hook=[REDACTED]; handle=@banyan_demo"
    )
    assert sanitized["nested"]["list_items"][0] == {"password_hash": "[REDACTED]", "ok": True}

    # Long body/excerpt/thread items are hashed + measured (never logged verbatim)
    assert sanitized["body"] == {
        "length": len(long_body),
        "sha256": hashlib.sha256(long_body.encode("utf-8")).hexdigest(),
    }
    assert sanitized["excerpt"] == {
        "length": len(long_excerpt),
        "sha256": hashlib.sha256(long_excerpt.encode("utf-8")).hexdigest(),
    }
    assert sanitized["extra"]["thread"][0] == "short tweet"
    assert sanitized["extra"]["thread"][1] == {
        "length": len(long_tweet),
        "sha256": hashlib.sha256(long_tweet.encode("utf-8")).hexdigest(),
    }

    # Non-body long string is bounded/truncated
    assert isinstance(sanitized["note"], str)
    assert len(sanitized["note"]) < len(long_note)
    assert sanitized["note"].endswith(f"... [truncated, length={len(long_note)}]")

    # Bytes are never dumped raw
    assert sanitized["blob"] == {
        "type": "bytes",
        "length": len(raw_bytes),
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
    }

    # Ensure zero leaked secrets anywhere in serialized JSON
    dumped = json.dumps(sanitized, ensure_ascii=False)
    for forbidden_str in (
        "banyan_plain_secret",
        "my-secret",
        "my-password-123",
        "top-secret-jwt",
        "sk-live-123",
        "banyan_session=xyz",
        "x-token",
        "gAAAAABencrypted",
        "gAAAAABconfig",
        "fernet-master-key-value",
        "fernet-env-key-value",
        "x-oauth1-consumer-key-value",
        "nested-camel-key",
        "header-key",
        "inline-bearer-token",
        "embedded-jwt-999",
        raw_api_tok,
        raw_ext_tok,
        raw_wh_sec,
        "argon2$",
        "长正文内容",
    ):
        assert forbidden_str not in dumped

    # Verify result_summary inline secret scrubbing (Bearer, banyan_*, banyan_ext_*, whsec_*)
    # while keeping benign @banyan_demo / banyan_test untouched.
    built = agent_runs_service.build_agent_run(
        tool="check_channel_health",
        status="error",
        error_code="CHANNEL_DOWN",
        result_summary=(
            f"Upstream 401: Authorization: Bearer {raw_api_tok} "
            f"(ext={raw_ext_tok}, wh={raw_wh_sec}) for @banyan_demo on banyan_test"
        ),
    )
    assert raw_api_tok not in built.result_summary
    assert raw_ext_tok not in built.result_summary
    assert raw_wh_sec not in built.result_summary
    assert "Bearer [REDACTED]" in built.result_summary
    assert "@banyan_demo" in built.result_summary
    assert "banyan_test" in built.result_summary


def test_record_agent_run_survives_caller_transaction_rollback(db: Database) -> None:
    owner = add_user(db, "rollback_user", role="member")
    run_id: uuid.UUID | None = None
    with db.session() as caller_session:
        # Simulate caller writing inside a tx that later fails and rolls back.
        caller_session.add(
            ApiToken(
                user_id=owner.id,
                name="rolled-back",
                token_hash="z" * 64,
                scopes=["read"],
            )
        )
        run = agent_runs_service.record_agent_run(
            db,
            tool="write_variant",
            arguments={"platform": "x", "token": "should-redact"},
            status="error",
            error_code="VERSION_CONFLICT",
            result_summary="Stale version",
            duration_ms=9,
            owner_id=owner.id,
        )
        run_id = run.id
        caller_session.rollback()

    with db.read_session() as read:
        stored = read.get(AgentRun, run_id)
        assert stored is not None
        assert stored.status == "error"
        assert stored.error_code == "VERSION_CONFLICT"
        assert stored.arguments == {"platform": "x", "token": "[REDACTED]"}


# --- 2. GET /api/v1/agent-runs & GET /api/v1/agent-runs/{id} -------------------------------------


def test_agent_runs_api_filters_pagination_and_owner_vs_admin_isolation(
    client: TestClient, db: Database, tmp_path: Path
) -> None:
    with db.read_session() as s:
        ana = s.scalar(select(identity.User).where(identity.User.username == "ana"))
        assert ana is not None
        ana_id = ana.id
    bob = add_user(db, "bob", role="member")

    tok_ana = new_id()
    tok_bob = new_id()
    base = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)

    r1 = agent_runs_service.record_agent_run(
        db,
        tool="list_accounts",
        arguments={"limit": 10},
        status="ok",
        result_summary="ana ok",
        duration_ms=12,
        token_id=tok_ana,
        owner_id=ana_id,
        mcp_session_id="sess-a",
        created_at=base,
    )
    r2 = agent_runs_service.record_agent_run(
        db,
        tool="confirm_publish",
        arguments={"target_id": "t1", "password": "secret"},
        status="denied",
        error_code="HIGH_RISK_REQUIRES_UI",
        result_summary="bob denied",
        duration_ms=5,
        token_id=tok_bob,
        owner_id=bob.id,
        mcp_session_id="sess-b",
        created_at=base + timedelta(minutes=10),
    )
    r3 = agent_runs_service.record_agent_run(
        db,
        tool="write_variant",
        arguments={"platform": "x"},
        status="ok",
        result_summary="bob ok",
        duration_ms=33,
        token_id=tok_bob,
        owner_id=bob.id,
        mcp_session_id="sess-b",
        created_at=base + timedelta(minutes=20),
    )
    r4 = agent_runs_service.record_agent_run(
        db,
        tool="get_platform_capabilities",
        arguments={},
        status="error",
        error_code="RATE_LIMITED",
        result_summary="unowned run",
        duration_ms=1,
        token_id=None,
        owner_id=None,
        mcp_session_id=None,
        created_at=base + timedelta(minutes=30),
    )

    # Admin sees all 4 runs newest first and can filter by every parameter
    all_res = client.get("/api/v1/agent-runs")
    assert all_res.status_code == 200
    assert all_res.json()["total"] == 4
    assert [row["id"] for row in all_res.json()["items"]] == [str(r4.id), str(r3.id), str(r2.id), str(r1.id)]

    # Pagination
    page1 = client.get("/api/v1/agent-runs", params={"limit": 2, "offset": 0}).json()
    page2 = client.get("/api/v1/agent-runs", params={"limit": 2, "offset": 2}).json()
    assert page1["total"] == 4 and [r["id"] for r in page1["items"]] == [str(r4.id), str(r3.id)]
    assert page2["total"] == 4 and [r["id"] for r in page2["items"]] == [str(r2.id), str(r1.id)]

    # Filters: owner_id, token_id, mcp_session_id, tool, status, since/until
    assert [
        r["id"] for r in client.get("/api/v1/agent-runs", params={"owner_id": str(bob.id)}).json()["items"]
    ] == [str(r3.id), str(r2.id)]
    assert [
        r["id"] for r in client.get("/api/v1/agent-runs", params={"token_id": str(tok_ana)}).json()["items"]
    ] == [str(r1.id)]
    assert [
        r["id"] for r in client.get("/api/v1/agent-runs", params={"mcp_session_id": "sess-b"}).json()["items"]
    ] == [str(r3.id), str(r2.id)]
    assert [
        r["id"] for r in client.get("/api/v1/agent-runs", params={"tool": "confirm_publish"}).json()["items"]
    ] == [str(r2.id)]
    assert [
        r["id"] for r in client.get("/api/v1/agent-runs", params={"status": "denied"}).json()["items"]
    ] == [str(r2.id)]

    range_res = client.get(
        "/api/v1/agent-runs",
        params={
            "since": (base + timedelta(minutes=5)).isoformat(),
            "until": (base + timedelta(minutes=25)).isoformat(),
        },
    )
    assert range_res.status_code == 200
    assert [r["id"] for r in range_res.json()["items"]] == [str(r3.id), str(r2.id)]

    # since > until -> 422 INVALID_RANGE
    bad_range = client.get(
        "/api/v1/agent-runs",
        params={
            "since": (base + timedelta(minutes=25)).isoformat(),
            "until": (base + timedelta(minutes=5)).isoformat(),
        },
    )
    assert bad_range.status_code == 422
    assert bad_range.json()["error"]["code"] == "INVALID_RANGE"

    # Admin can inspect any run by id (including bob's and unowned)
    detail_r2 = client.get(f"/api/v1/agent-runs/{r2.id}")
    assert detail_r2.status_code == 200
    assert detail_r2.json()["arguments"]["password"] == "[REDACTED]"
    assert detail_r2.json()["error_code"] == "HIGH_RISK_REQUIRES_UI"
    assert client.get(f"/api/v1/agent-runs/{r4.id}").status_code == 200

    # Admin's read-only token (no admin scope) is scoped to ana's own runs only!
    _, ana_read_secret = _issue_token(client, name="ana-read-only", scopes=["read"])
    tok_list = client.get(
        "/api/v1/agent-runs",
        headers={"Authorization": f"Bearer {ana_read_secret}"},
    )
    assert tok_list.status_code == 200
    assert [r["id"] for r in tok_list.json()["items"]] == [str(r1.id)]
    assert (
        client.get(
            f"/api/v1/agent-runs/{r2.id}",
            headers={"Authorization": f"Bearer {ana_read_secret}"},
        ).status_code
        == 404
    )

    # Admin's write-only token (no read scope) is forbidden
    _, ana_write_secret = _issue_token(client, name="ana-write-only", scopes=["write"])
    assert (
        client.get(
            "/api/v1/agent-runs",
            headers={"Authorization": f"Bearer {ana_write_secret}"},
        ).status_code
        == 403
    )

    # Member bob sees ONLY bob's runs, cannot filter to ana, and gets 404 for ana's & unowned runs
    with _client(db, tmp_path) as bob_client:
        login(bob_client, "bob")
        bob_list = bob_client.get("/api/v1/agent-runs")
        assert bob_list.status_code == 200
        assert bob_list.json()["total"] == 2
        assert [r["id"] for r in bob_list.json()["items"]] == [str(r3.id), str(r2.id)]

        # Requesting ana's owner_id as member yields empty result (no leak)
        sneaky = bob_client.get("/api/v1/agent-runs", params={"owner_id": str(ana_id)})
        assert sneaky.status_code == 200
        assert sneaky.json()["total"] == 0 and sneaky.json()["items"] == []

        assert bob_client.get(f"/api/v1/agent-runs/{r2.id}").status_code == 200
        assert bob_client.get(f"/api/v1/agent-runs/{r1.id}").status_code == 404
        assert bob_client.get(f"/api/v1/agent-runs/{r4.id}").status_code == 404


# --- 3. 90-day retention cleanup tick (zero write locks when idle) -------------------------------


def test_agent_runs_retention_tick_zero_idle_write_locks_and_batched_prune(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert agent_runs_flows.prune_agent_runs in jobs.TICKS

    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(agent_runs_service, "utcnow", lambda: now)
    monkeypatch.setattr(flows_runtime, "agent_runs_retention_days", lambda: 90)

    write_calls = 0
    real_session = db.session

    def counted_session() -> Any:
        nonlocal write_calls
        write_calls += 1
        return real_session()

    # 1. Empty table -> ZERO write locks!
    monkeypatch.setattr(db, "session", counted_session)
    agent_runs_flows.prune_agent_runs(db)
    assert write_calls == 0

    # 2. Seed only recent rows (1 day old, 89 days old) -> ZERO write locks!
    monkeypatch.setattr(db, "session", real_session)
    kept_1 = agent_runs_service.record_agent_run(
        db, tool="list_ideas", status="ok", created_at=now - timedelta(days=1)
    )
    kept_89 = agent_runs_service.record_agent_run(
        db, tool="list_ideas", status="ok", created_at=now - timedelta(days=89)
    )

    write_calls = 0
    monkeypatch.setattr(db, "session", counted_session)
    agent_runs_flows.prune_agent_runs(db)
    assert write_calls == 0

    # 3. Seed 5 expired rows (> 90 days old) and prune in small batches!
    monkeypatch.setattr(db, "session", real_session)
    expired_ids = [
        agent_runs_service.record_agent_run(
            db,
            tool="old_tool",
            status="ok",
            created_at=now - timedelta(days=91 + idx),
        ).id
        for idx in range(5)
    ]

    deleted = agent_runs_service.prune_expired(db, retention_days=90, now=now, batch_size=2)
    assert deleted == 5

    with db.read_session() as read:
        remaining = {r.id for r in read.scalars(select(AgentRun)).all()}
    assert remaining == {kept_1.id, kept_89.id}
    assert not (remaining & set(expired_ids))

    # 4. Tick again after cleanup -> ZERO write locks!
    write_calls = 0
    monkeypatch.setattr(db, "session", counted_session)
    agent_runs_flows.prune_agent_runs(db)
    assert write_calls == 0

    # 5. Also verify tick itself deletes expired rows using configured retention days
    monkeypatch.setattr(db, "session", real_session)
    old_via_tick = agent_runs_service.record_agent_run(
        db, tool="very_old", status="ok", created_at=now - timedelta(days=95)
    )
    write_calls = 0
    monkeypatch.setattr(db, "session", counted_session)
    agent_runs_flows.prune_agent_runs(db)
    assert write_calls == 1

    with db.read_session() as read:
        assert read.get(AgentRun, old_via_tick.id) is None
        assert read.get(AgentRun, kept_1.id) is not None


# --- 4. GET /api/v1/ideas/topic-context ----------------------------------------------------------


def test_topic_context_completeness_user_isolation_and_no_secret_leaks(
    client: TestClient, db: Database, tmp_path: Path
) -> None:
    h = csrf(client)

    # Create active X account with profile + encrypted credential (must NEVER leak!),
    # plus a disabled account (must be excluded).
    x_acc_id = account(client, "x", "Banyan Tech")
    patch_x = client.patch(
        f"/api/v1/accounts/{x_acc_id}",
        json={
            "handle": "@banyan_tech",
            "positioning": "Open-source developer tools and AI workflows",
            "cadence": "3x per week",
            "notes": "Focus on practical benchmarks",
        },
        headers=h,
    )
    assert patch_x.status_code == 200

    disabled_acc_id = account(client, "zhihu", "Retired Account")
    assert (
        client.patch(
            f"/api/v1/accounts/{disabled_acc_id}", json={"status": "disabled"}, headers=h
        ).status_code
        == 200
    )

    secret_plaintext = "SUPER-SECRET-OAUTH-TOKEN-DO-NOT-LEAK-999"
    cred_res = client.post(
        f"/api/v1/accounts/{x_acc_id}/credentials",
        json={
            "kind": "oauth",
            "secret": {"access_token": secret_plaintext},
            "meta": {"note": "sensitive-meta"},
        },
        headers=h,
    )
    assert cred_res.status_code == 200, cred_res.text

    # Publish 7 posts over the last 40 days so Top 5 + Bottom 2 are disjoint!
    # Also publish 1 post with missing views (ER = None -> excluded from ranking)
    # and 1 old post (120 days ago -> included in high_performing_topics, excluded from 90d top/bottom).
    now = utcnow()
    er_specs = [
        ("Post Highest", ["rust", "cli"], 15, 1000, 300),  # ER 0.30
        ("Post High 2", ["rust"], 18, 1000, 250),  # ER 0.25
        ("Post Mid 3", ["mcp"], 20, 1000, 200),  # ER 0.20
        ("Post Mid 4", ["mcp"], 22, 1000, 150),  # ER 0.15
        ("Post Mid 5", ["sqlite"], 25, 1000, 100),  # ER 0.10
        ("Post Low 6", ["css"], 28, 1000, 50),  # ER 0.05
        ("Post Lowest 7", ["css"], 30, 1000, 20),  # ER 0.02
    ]
    for idx, (title, topics, days_ago, views, likes) in enumerate(er_specs):
        pub_at = now - timedelta(days=days_ago)
        cid = client.post(
            "/api/v1/contents",
            json={"content_type": "dynamic", "title": title, "topics": topics, "platforms": ["x"]},
            headers=h,
        ).json()["id"]
        assert (
            client.put(
                f"/api/v1/contents/{cid}/variants/x",
                json={"body": f"Body for {title}"},
                headers={**h, "If-Match": "0"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/contents/{cid}/variants/x/approve",
                headers={**h, "If-Match": "1"},
            ).status_code
            == 200
        )
        tid = published(client, db, cid, "x", f"ctx-post-{idx}", when=pub_at)
        assert (
            record(
                client, tid, captured_at=pub_at + timedelta(days=7, hours=2), views=views, likes=likes
            ).status_code
            == 201
        )

    # Post without views (missing views -> ER None -> never 0, never ranked)
    no_views_pub = now - timedelta(days=12)
    cid_nv = client.post(
        "/api/v1/contents",
        json={"content_type": "dynamic", "title": "No Views Post", "topics": ["noviews"], "platforms": ["x"]},
        headers=h,
    ).json()["id"]
    client.put(
        f"/api/v1/contents/{cid_nv}/variants/x",
        json={"body": "No views body"},
        headers={**h, "If-Match": "0"},
    )
    client.post(f"/api/v1/contents/{cid_nv}/variants/x/approve", headers={**h, "If-Match": "1"})
    tid_nv = published(client, db, cid_nv, "x", "ctx-post-nv", when=no_views_pub)
    assert (
        record(client, tid_nv, captured_at=no_views_pub + timedelta(days=7, hours=1), likes=42).status_code
        == 201
    )

    # Older high-ER post (120 days ago): outside 90d recent posts, present in high_performing_topics!
    old_pub = now - timedelta(days=120)
    cid_old = client.post(
        "/api/v1/contents",
        json={
            "content_type": "dynamic",
            "title": "Vintage Winner",
            "topics": ["postgres"],
            "platforms": ["x"],
        },
        headers=h,
    ).json()["id"]
    client.put(
        f"/api/v1/contents/{cid_old}/variants/x",
        json={"body": "Postgres body"},
        headers={**h, "If-Match": "0"},
    )
    client.post(f"/api/v1/contents/{cid_old}/variants/x/approve", headers={**h, "If-Match": "1"})
    tid_old = published(client, db, cid_old, "x", "ctx-post-old", when=old_pub)
    assert (
        record(
            client, tid_old, captured_at=old_pub + timedelta(days=7, hours=2), views=1000, likes=400
        ).status_code
        == 201
    )

    # Ideas across open + closed statuses (including one very long note to verify bounding)
    assert (
        client.post(
            "/api/v1/ideas",
            json={"title": "Open Inbox Idea", "status": "inbox", "topics": ["rust"], "note": "A" * 800},
            headers=h,
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/ideas",
            json={"title": "Scheduled Idea", "status": "scheduled", "topics": ["mcp"]},
            headers=h,
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/ideas",
            json={"title": "Done Idea", "status": "done", "topics": ["old"]},
            headers=h,
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/ideas",
            json={"title": "Dropped Idea", "status": "dropped"},
            headers=h,
        ).status_code
        == 201
    )

    # Bookmark with full breakdown
    assert (
        client.post(
            "/api/v1/bookmarks",
            json={
                "url": "https://x.com/bench/status/1001",
                "platform_code": "x",
                "author": "@bench",
                "title": "Viral MCP Thread",
                "excerpt": "Key excerpt from a great MCP walkthrough.",
                "hook": "Stop gluing 10 scripts together",
                "structure": "Hook -> Demo -> Takeaways",
                "takeaway": "Lead with the concrete demo gif",
                "topics": ["mcp"],
                "metrics": {"views": 80000, "likes": 2400},
            },
            headers=h,
        ).status_code
        == 201
    )

    # Call with a read-scoped token to verify Bearer read access works too
    _, read_secret = _issue_token(client, name="ctx-reader", scopes=["read"])
    res = client.get(
        "/api/v1/ideas/topic-context",
        headers={"Authorization": f"Bearer {read_secret}"},
    )
    assert res.status_code == 200, res.text
    ctx = res.json()

    # Accounts: only active account, NO disabled account, NO credentials/secrets!
    assert len(ctx["accounts"]) == 1
    acc = ctx["accounts"][0]
    assert acc == {
        "id": x_acc_id,
        "platform_code": "x",
        "display_name": "Banyan Tech",
        "handle": "@banyan_tech",
        "status": "active",
        "positioning": "Open-source developer tools and AI workflows",
        "cadence": "3x per week",
        "notes": "Focus on practical benchmarks",
    }
    raw_json = res.text
    assert secret_plaintext not in raw_json
    assert "secret_enc" not in raw_json
    assert "has_credentials" not in raw_json
    assert "credential_meta" not in raw_json
    assert "sensitive-meta" not in raw_json

    # Top 5 & Bottom 2 (disjoint, ranked by ER, no-views post excluded, 120d post outside 90d window)
    assert [p["content_title"] for p in ctx["top_posts"]] == [
        "Post Highest",
        "Post High 2",
        "Post Mid 3",
        "Post Mid 4",
        "Post Mid 5",
    ]
    assert [p["content_title"] for p in ctx["bottom_posts"]] == ["Post Lowest 7", "Post Low 6"]
    assert set(p["target_id"] for p in ctx["top_posts"]).isdisjoint(
        {p["target_id"] for p in ctx["bottom_posts"]}
    )
    assert ctx["top_posts"][0]["topics"] == ["rust", "cli"]
    assert ctx["top_posts"][0]["platform_code"] == "x"
    assert ctx["top_posts"][0]["metrics"]["er"] == pytest.approx(0.30)
    assert ctx["top_posts"][0]["metrics"]["window_kind"] == "d7"

    # Ideas pool: counts across all statuses + only open ideas + bounded note
    pool = ctx["ideas_pool"]
    assert pool["total"] == 4
    assert pool["open_count"] == 2
    assert pool["counts_by_status"] == {
        "inbox": 1,
        "researching": 0,
        "scheduled": 1,
        "writing": 0,
        "done": 1,
        "dropped": 1,
    }
    open_by_title = {i["title"]: i for i in pool["open_ideas"]}
    assert set(open_by_title) == {"Open Inbox Idea", "Scheduled Idea"}
    assert len(open_by_title["Open Inbox Idea"]["note"]) <= 501
    assert open_by_title["Open Inbox Idea"]["note"].endswith("…")

    # Recent bookmarks
    assert len(ctx["recent_bookmarks"]) == 1
    bm = ctx["recent_bookmarks"][0]
    assert bm["title"] == "Viral MCP Thread"
    assert bm["url"] == "https://x.com/bench/status/1001"
    assert bm["platform_code"] == "x"
    assert bm["topics"] == ["mcp"]
    assert bm["excerpt"] == "Key excerpt from a great MCP walkthrough."
    assert bm["hook"] == "Stop gluing 10 scripts together"
    assert bm["structure"] == "Hook -> Demo -> Takeaways"
    assert bm["takeaway"] == "Lead with the concrete demo gif"

    # High-performing topics include 120-day-old "postgres" topic at top with ~120 days since covered!
    topics = ctx["high_performing_topics"]
    assert topics[0]["topic"] == "postgres"
    assert topics[0]["post_count"] == 1
    assert topics[0]["median_er"] == pytest.approx(0.40)
    assert topics[0]["days_since_last_covered"] >= 119
    assert topics[1]["topic"] == "cli"
    assert topics[2]["topic"] == "rust"
    assert topics[2]["post_count"] == 2
    assert topics[2]["median_er"] == pytest.approx(0.275)
    assert all(t["topic"] != "noviews" for t in topics)

    # User isolation: bob sees completely empty context!
    add_user(db, "bob", role="member")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        bob_ctx = bob.get("/api/v1/ideas/topic-context").json()
        assert bob_ctx["accounts"] == []
        assert bob_ctx["top_posts"] == []
        assert bob_ctx["bottom_posts"] == []
        assert bob_ctx["ideas_pool"]["total"] == 0
        assert bob_ctx["ideas_pool"]["open_ideas"] == []
        assert bob_ctx["recent_bookmarks"] == []
        assert bob_ctx["high_performing_topics"] == []
        assert bob_ctx["baseline_median_er"] is None


# --- 5. Per-token rate limiter (60/min total, 20/min write, 50/day confirm DB-backed) ------------


def test_rate_limiter_per_minute_total_and_write_buckets() -> None:
    clock = [1000.0]
    limiter = TokenRateLimiter(
        rate_limit_per_min=60,
        write_limit_per_min=20,
        confirm_daily_limit=50,
        monotonic=lambda: clock[0],
    )
    token_a = new_id()
    token_b = new_id()

    # 20 write calls succeed (also consume 20 total slots)
    for _ in range(20):
        limiter.check(token_a, scope="write")

    # 21st write call fails with 429 RATE_LIMITED (bucket="write"), WITHOUT consuming a total slot
    with pytest.raises(ApiError) as exc_info:
        limiter.check(token_a, scope="write")
    err = exc_info.value
    assert err.status == 429
    assert err.code == "RATE_LIMITED"
    assert err.details["bucket"] == "write"
    assert err.details["limit"] == 20
    assert err.details["retry_after_s"] == 60

    # Because rejected write did not consume total quota, 40 more read calls still succeed (20 + 40 = 60)
    for _ in range(40):
        limiter.check(token_a, scope="read")

    # 61st call hits the total bucket
    with pytest.raises(ApiError) as exc_total:
        limiter.check(token_a, scope="read")
    assert exc_total.value.status == 429
    assert exc_total.value.code == "RATE_LIMITED"
    assert exc_total.value.details == {"bucket": "total", "limit": 60, "retry_after_s": 60}

    # Token B is completely independent
    limiter.check(token_b, scope="write")

    # Advance 30s -> still blocked, retry_after_s shrinks to 30
    clock[0] += 30.0
    with pytest.raises(ApiError) as exc_mid:
        limiter.check(token_a, scope="read")
    assert exc_mid.value.details["retry_after_s"] == 30

    # Advance another 30s (total +60s) -> sliding window expired, both read and write allowed again
    clock[0] += 30.0
    limiter.check(token_a, scope="write")
    limiter.check(token_a, scope="read")

    # Human actor bypasses token limits; token actor is checked
    human = Actor.human(new_id(), "admin")
    for _ in range(70):
        limiter.check_actor(human, scope="write")

    limiter.reset(token_a)
    for _ in range(60):
        limiter.check(token_a, scope="read")


def test_rate_limiter_confirm_daily_db_backed_persists_across_restarts(db: Database) -> None:
    day1 = datetime(2026, 12, 7, 15, 0, 0, tzinfo=UTC)
    clock_utc = [day1]
    token_id = new_id()
    other_token = new_id()
    owner_id = new_id()

    # Seed yesterday's confirms + today's denied/error confirms: NONE should count against today!
    for idx in range(5):
        agent_runs_service.record_agent_run(
            db,
            tool="confirm_publish",
            status="ok",
            token_id=token_id,
            owner_id=owner_id,
            created_at=day1 - timedelta(days=1, minutes=idx),
        )
    for status_val in ("denied", "error"):
        agent_runs_service.record_agent_run(
            db,
            tool="confirm_publish",
            status=status_val,
            error_code="CONFIRM_REQUIRED",
            token_id=token_id,
            owner_id=owner_id,
            created_at=day1 - timedelta(minutes=2),
        )
    # Seed 50 successful confirms for ANOTHER token today (must not affect token_id)
    with db.session() as session:
        for idx in range(50):
            session.add(
                AgentRun(
                    token_id=other_token,
                    owner_id=owner_id,
                    tool="confirm_publish",
                    arguments={},
                    status="ok",
                    result_summary="ok",
                    duration_ms=1,
                    created_at=day1 - timedelta(seconds=idx + 1),
                )
            )
        session.commit()

    # Seed 49 successful confirms for token_id today (and matching audit_logs to prove no double-count!)
    with db.session() as session:
        for idx in range(49):
            ts = day1 - timedelta(minutes=1, seconds=idx)
            session.add(
                AgentRun(
                    token_id=token_id,
                    owner_id=owner_id,
                    tool="confirm_publish",
                    arguments={},
                    status="ok",
                    result_summary="ok",
                    duration_ms=1,
                    created_at=ts,
                )
            )
            session.add(
                AuditLog(
                    actor_type="agent",
                    actor_id=token_id,
                    action="publish.confirm",
                    target_type="publish_target",
                    target_id=str(idx),
                    meta={"via": "mcp"},
                    created_at=ts,
                )
            )
        session.commit()

    with db.read_session() as read:
        assert count_daily_confirms(read, token_id, now=day1) == 49

    # 50th confirm succeeds on limiter instance #1
    limiter1 = TokenRateLimiter(now_utc=lambda: clock_utc[0])
    limiter1.check(token_id, scope="publish", is_confirm=True, db=db)

    # Persist the 50th confirm ONLY via AuditLog (simulating a direct REST confirm!)
    with db.session() as session:
        session.add(
            AuditLog(
                actor_type="agent",
                actor_id=token_id,
                action="publish.confirm",
                target_type="publish_target",
                target_id="rest-50",
                meta={"via": "api"},
                created_at=day1 - timedelta(seconds=1),
            )
        )
        session.commit()

    # Create a BRAND-NEW limiter instance (simulating process restart!)
    limiter2 = TokenRateLimiter(now_utc=lambda: clock_utc[0])
    with pytest.raises(ApiError) as exc_info:
        limiter2.check(token_id, scope="publish", is_confirm=True, db=db)
    err = exc_info.value
    assert err.status == 429
    assert err.code == "RATE_LIMITED"
    assert err.details["bucket"] == "confirm_daily"
    assert err.details["limit"] == 50
    assert err.details["retry_after_s"] == 9 * 3600  # 15:00Z -> 00:00Z next day = 9 hours

    # Advance past UTC midnight -> daily budget resets cleanly!
    clock_utc[0] = datetime(2026, 12, 8, 0, 0, 1, tzinfo=UTC)
    limiter2.check(token_id, scope="publish", is_confirm=True, db=db)


def test_rate_limiter_thread_safety() -> None:
    limiter = TokenRateLimiter(rate_limit_per_min=30, write_limit_per_min=15)
    token_id = new_id()
    ok_count = 0
    denied_count = 0
    lock = threading.Lock()

    def worker() -> None:
        nonlocal ok_count, denied_count
        for _ in range(10):
            try:
                limiter.check(token_id, scope="write")
                with lock:
                    ok_count += 1
            except ApiError as exc:
                assert exc.status == 429 and exc.code == "RATE_LIMITED"
                with lock:
                    denied_count += 1

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert ok_count == 15
    assert denied_count == 35


# --- 6. Material helpers: list_tagsets & list_hooks ----------------------------------------------


def test_material_list_tagsets_and_list_hooks_helpers(db: Database) -> None:
    alice = add_user(db, "alice", role="member")
    bob = add_user(db, "bob", role="member")
    alice_actor = Actor.human(alice.id, "member")
    bob_actor = Actor.human(bob.id, "member")

    with db.session() as session:
        ts1 = materials.create_text(
            session,
            alice_actor,
            kind="tagset",
            title="小红书-开源",
            body="#开源\n独立开发\n#开源\nAI工具",
            tags=["xiaohongshu", "oss"],
        )
        ts_deleted = materials.create_text(
            session,
            alice_actor,
            kind="tagset",
            title="Deleted Tagset",
            body="oldtag",
            tags=["oss"],
        )
        materials.delete_material(session, alice_actor, ts_deleted.id)

        hk1 = materials.create_text(
            session,
            alice_actor,
            kind="hook",
            title="反问式开头",
            body="为什么 90% 的自媒体创作者都在重复粘贴？",
            tags=["viral"],
        )
        hk2 = materials.create_text(
            session,
            alice_actor,
            kind="hook",
            title="Data Hook",
            body="We benchmarked 4 platforms across 100 posts.",
            tags=["data"],
        )
        # Other text kinds must not leak into tagsets/hooks
        materials.create_text(
            session, alice_actor, kind="note", title="Random Note", body="Just a note", tags=["oss"]
        )
        materials.create_text(
            session, alice_actor, kind="template", title="Template", body="{{title}}", tags=["viral"]
        )
        # Bob's items must stay isolated
        materials.create_text(
            session, bob_actor, kind="tagset", title="Bob Tags", body="bobtag", tags=["oss"]
        )
        materials.create_text(
            session, bob_actor, kind="hook", title="Bob Hook", body="Bob opening line", tags=["viral"]
        )
        session.commit()

    with db.read_session() as read:
        tagsets, ts_total = materials.list_tagsets(read, alice_actor)
        assert ts_total == 1
        assert [m.id for m in tagsets] == [ts1.id]
        assert materials.parse_tagset_items(tagsets[0]) == ["开源", "独立开发", "AI工具"]

        ts_filtered, _ = materials.list_tagsets(read, alice_actor, tag="oss", q="开源")
        assert [m.id for m in ts_filtered] == [ts1.id]

        hooks, hk_total = materials.list_hooks(read, alice_actor)
        assert hk_total == 2
        assert {m.id for m in hooks} == {hk1.id, hk2.id}

        hk_tag, _ = materials.list_hooks(read, alice_actor, tag="viral")
        assert [m.id for m in hk_tag] == [hk1.id]

        hk_q, _ = materials.list_hooks(read, alice_actor, q="benchmarked")
        assert [m.id for m in hk_q] == [hk2.id]

        # User isolation for Bob
        bob_ts, bob_ts_total = materials.list_tagsets(read, bob_actor)
        assert bob_ts_total == 1 and bob_ts[0].title == "Bob Tags"
        bob_hk, bob_hk_total = materials.list_hooks(read, bob_actor)
        assert bob_hk_total == 1 and bob_hk[0].title == "Bob Hook"
