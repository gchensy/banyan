"""P3 Wave 2 dual-DB tests: account_credentials, MCP/API channel management & health checks,
X API & MCP publish lifecycle, high-risk publish guards, unknown reconciliation, due-time
auto_submit, and zero-DB-session-across-I/O guarantees (SQLite + PostgreSQL 18)."""

from __future__ import annotations

import asyncio
import contextlib
import http.server
import ipaddress
import json
import threading
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from test_extension import paired_channel
from test_identity import BASE, _client, actions, add_user, bearer, csrf, login, make_token
from test_publishing import account, approved_content, make_due, png, publish, run_jobs, target_of

from banyan import crypto, keys, webhooks_net
from banyan.channels import McpChannelConfig, McpClientChannel, McpSafetyError, TargetSnapshot, mcp_client
from banyan.clock import utcnow
from banyan.crypto import Cipher
from banyan.db.base import Database
from banyan.flows import channels as channel_flows
from banyan.flows import runtime as flow_runtime
from banyan.models import (
    Account,
    AccountChannel,
    AccountCredential,
    AuditLog,
    ContentVariant,
    Job,
    PublishTarget,
)
from banyan.worker import Worker

# -------------------------------------------------------------------------------------------------
# Local mock HTTP servers (X API v2 + Streamable HTTP MCP) & DB-session tracker
# -------------------------------------------------------------------------------------------------


class _SessionTracker:
    """Counts concurrently open DB sessions on ``db`` to prove ZERO sessions are held across I/O."""

    def __init__(self, db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
        self.active = 0
        self.observations: list[tuple[str, int]] = []
        orig_session = db.session
        orig_read = db.read_session

        @contextlib.contextmanager
        def tracked_session() -> Iterator[Any]:
            self.active += 1
            try:
                with orig_session() as s:
                    yield s
            finally:
                self.active -= 1

        @contextlib.contextmanager
        def tracked_read() -> Iterator[Any]:
            self.active += 1
            try:
                with orig_read() as s:
                    yield s
            finally:
                self.active -= 1

        monkeypatch.setattr(db, "session", tracked_session)
        monkeypatch.setattr(db, "read_session", tracked_read)

    def observe(self, label: str) -> None:
        self.observations.append((label, self.active))


class _MockXServer:
    """In-process HTTP server emulating X API v2 endpoints for real end-to-end tests."""

    def __init__(self, tracker: _SessionTracker | None = None) -> None:
        self.tracker = tracker
        self.me_status = 200
        self.me_user = {
            "id": "99001122",
            "username": "banyan_x",
            "name": "Banyan X",
            "profile_image_url": "https://pbs.twimg.com/profile.png",
        }
        self.tweet_mode = "ok"  # ok | 401 | 403 | 400 | 503 | unknown_503_but_landed
        self.posted_tweets: list[dict[str, Any]] = []
        self.uploaded_media: list[dict[str, Any]] = []
        self.timeline_tweets: list[dict[str, Any]] = []
        self.auth_headers: list[str] = []
        self.expired_tokens: set[str] = set()
        self._next_tweet_id = 5000

        state = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                del format, args

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                if state.tracker is not None:
                    state.tracker.observe(f"GET {self.path.split('?')[0]}")
                state.auth_headers.append(self.headers.get("Authorization", ""))
                path = self.path.split("?", 1)[0]
                if path == "/2/users/me":
                    auth = self.headers.get("Authorization", "")
                    if auth in state.expired_tokens:
                        self._send_json(401, {"detail": "Expired user token"})
                        return
                    if state.me_status == 200:
                        self._send_json(200, {"data": state.me_user})
                    else:
                        self._send_json(state.me_status, {"detail": f"mock status {state.me_status}"})
                    return
                if path.startswith("/2/users/") and path.endswith("/tweets"):
                    if state.timeline_tweets:
                        self._send_json(200, {"data": list(state.timeline_tweets)})
                    else:
                        self._send_json(200, {"meta": {"result_count": 0}})
                    return
                self._send_json(404, {"detail": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                if state.tracker is not None:
                    state.tracker.observe(f"POST {self.path.split('?')[0]}")
                state.auth_headers.append(self.headers.get("Authorization", ""))
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length)
                path = self.path.split("?", 1)[0]
                if path == "/2/media/upload":
                    media_id = f"med_{len(state.uploaded_media) + 1}"
                    state.uploaded_media.append({"id": media_id, "bytes": len(raw_body)})
                    self._send_json(200, {"data": {"id": media_id}})
                    return
                if path == "/2/tweets":
                    body = json.loads(raw_body.decode("utf-8"))
                    state.posted_tweets.append(body)
                    if state.tweet_mode == "401":
                        self._send_json(401, {"detail": "Unauthorized token"})
                        return
                    if state.tweet_mode == "400":
                        self._send_json(400, {"detail": "Bad request"})
                        return
                    if state.tweet_mode == "503":
                        self._send_json(503, {"detail": "Upstream overloaded"})
                        return
                    if state.tweet_mode == "unknown_503_but_landed":
                        state._next_tweet_id += 1
                        tid = str(state._next_tweet_id)
                        state.timeline_tweets.append(
                            {
                                "id": tid,
                                "text": body["text"],
                                "created_at": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                            }
                        )
                        self._send_json(503, {"detail": "Gateway timeout after write"})
                        return
                    state._next_tweet_id += 1
                    tid = str(state._next_tweet_id)
                    self._send_json(201, {"data": {"id": tid, "text": body["text"]}})
                    return
                self._send_json(404, {"detail": "not found"})

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class _MockMcpServer:
    """In-process Streamable HTTP MCP server for end-to-end discovery, health, and publish tests."""

    def __init__(self, tracker: _SessionTracker | None = None, *, platform: str = "bilibili") -> None:
        self.tracker = tracker
        self.platform = platform
        self.login_status = "active"
        self.publish_calls: list[dict[str, Any]] = []
        self.auth_headers: list[str] = []
        self.tools = [
            {"name": "check_login", "description": "Check login", "inputSchema": {"type": "object"}},
            {"name": "get_profile", "description": "Get profile", "inputSchema": {"type": "object"}},
            {"name": "publish_post", "description": "Publish content", "inputSchema": {"type": "object"}},
            {"name": "post_metrics", "description": "Fetch post metrics", "inputSchema": {"type": "object"}},
        ]
        state = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                del format, args

            def _send(self, code: int, payload: dict[str, Any] | None = None) -> None:
                raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "mock-mcp-sess-1")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if raw:
                    self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                if state.tracker is not None:
                    state.tracker.observe("POST /mcp")
                state.auth_headers.append(self.headers.get("Authorization", ""))
                length = int(self.headers.get("Content-Length", "0"))
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
                method = msg.get("method")
                req_id = msg.get("id")
                if req_id is None:
                    self._send(202)
                    return
                if method == "initialize":
                    self._send(
                        200,
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "protocolVersion": "2025-03-26",
                                "capabilities": {"tools": {}},
                                "serverInfo": {"name": "mock-mcp", "version": "1.0.0"},
                            },
                        },
                    )
                    return
                if method == "tools/list":
                    self._send(200, {"jsonrpc": "2.0", "id": req_id, "result": {"tools": state.tools}})
                    return
                if method == "tools/call":
                    params = msg.get("params") or {}
                    tool = params.get("name")
                    args = params.get("arguments") or {}
                    if tool == "check_login":
                        result_obj: dict[str, Any] = {
                            "status": state.login_status,
                            "platform": state.platform,
                            "remote_account_id": f"remote-{state.platform}-1",
                            "handle": f"{state.platform}_user",
                            "display_name": f"Demo {state.platform}",
                        }
                        if state.login_status == "expired":
                            result_obj["message"] = "Cookie expired"
                    elif tool == "get_profile":
                        result_obj = {
                            "platform": state.platform,
                            "remote_account_id": f"remote-{state.platform}-1",
                            "handle": f"{state.platform}_user",
                            "display_name": f"Demo {state.platform}",
                            "followers": 1234,
                        }
                    elif tool == "publish_post":
                        state.publish_calls.append(dict(args))
                        result_obj = {
                            "post_url": f"https://example.com/{state.platform}/post/777",
                            "external_id": "post-777",
                            "published_at": utcnow().isoformat(),
                        }
                    else:
                        self._send(
                            200,
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "result": {
                                    "isError": True,
                                    "content": [{"type": "text", "text": f"Unknown tool {tool}"}],
                                },
                            },
                        )
                        return
                    self._send(
                        200,
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "structuredContent": result_obj,
                                "content": [{"type": "text", "text": json.dumps(result_obj)}],
                            },
                        },
                    )
                    return
                self._send(404, {"error": "unknown method"})

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}/mcp"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def admin_client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "admin", role="admin")
    with _client(db, tmp_path) as c:
        login(c, "admin")
        yield c


def _force_jobs_due(db: Database, *job_types: str) -> None:
    with db.session() as session:
        stmt = select(Job).where(Job.state == "queued")
        if job_types:
            stmt = stmt.where(Job.type.in_(job_types))
        for job in session.scalars(stmt):
            job.run_after = utcnow() - timedelta(seconds=5)
        session.commit()


def _create_webhook(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, events: list[str]
) -> tuple[str, list[dict[str, Any]]]:
    monkeypatch.setattr(
        webhooks_net,
        "RESOLVER",
        lambda host, port: [ipaddress.ip_address("93.184.216.34")],
    )
    sent: list[dict[str, Any]] = []
    res = client.post(
        "/api/v1/webhooks",
        json={"name": "P3 Hook", "url": "https://hooks.example.com/p3", "events": events},
        headers=csrf(client),
    )
    assert res.status_code == 201, res.text
    secret = res.json()["secret"]

    def transport(
        _resolved: webhooks_net.ResolvedUrl, headers: dict[str, str], body: bytes, _timeout: float
    ) -> tuple[int, str]:
        assert webhooks_net.verify_signature(
            secret, headers["X-Banyan-Timestamp"], body, headers["X-Banyan-Signature"]
        )
        sent.append({"headers": dict(headers), "payload": json.loads(body.decode("utf-8"))})
        return 200, "ok"

    monkeypatch.setattr(webhooks_net, "TRANSPORT", transport)
    return secret, sent


# -------------------------------------------------------------------------------------------------
# 1. account_credentials CRUD + Fernet + key rotation + physical delete on soft-delete
# -------------------------------------------------------------------------------------------------


def test_account_credentials_crud_fernet_key_rotation_and_physical_delete(
    admin_client: TestClient, db: Database, tmp_path: Path
) -> None:
    h = csrf(admin_client)
    x_id = account(admin_client, "x", "@alice_x")
    initial = admin_client.get(f"/api/v1/accounts/{x_id}").json()
    assert initial["has_credentials"] is False
    assert initial["credential_kind"] is None
    assert initial["credential_meta"] is None
    assert initial["credential_expires_at"] is None
    assert initial["credential_rotated_at"] is None

    # Invalid X credentials rejected (partial OAuth 1.0a or secret placed in meta)
    bad1 = admin_client.post(
        f"/api/v1/accounts/{x_id}/credentials",
        json={"kind": "oauth", "secret": {"api_key": "k1"}},
        headers=h,
    )
    assert bad1.status_code == 422 and bad1.json()["error"]["code"] == "INVALID_CREDENTIALS"
    bad2 = admin_client.post(
        f"/api/v1/accounts/{x_id}/credentials",
        json={"kind": "oauth", "secret": {"bearer_token": "tok"}, "meta": {"access_token": "leak"}},
        headers=h,
    )
    assert bad2.status_code == 422 and bad2.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Set OAuth 2.0 credentials
    secret_v1 = "x-oauth2-plaintext-secret-v1-xyz"
    exp = (utcnow() + timedelta(days=30)).replace(microsecond=0)
    resp = admin_client.post(
        f"/api/v1/accounts/{x_id}/credentials",
        json={
            "kind": "oauth",
            "secret": {"bearer_token": secret_v1},
            "meta": {"label": "Primary X App"},
            "expires_at": exp.isoformat(),
        },
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["has_credentials"] is True
    assert body["credential_kind"] == "oauth"
    assert body["credential_meta"]["auth_mode"] == "oauth2"
    assert body["credential_meta"]["label"] == "Primary X App"
    assert body["credential_meta"]["secret_keys"] == ["bearer_token"]
    assert datetime.fromisoformat(body["credential_expires_at"]) == exp
    assert body["credential_rotated_at"] is None
    assert secret_v1 not in resp.text

    # Fernet-encrypted at rest in account_credentials; plaintext never in DB or audit logs
    app_keys = admin_client.app.state.keys  # type: ignore[attr-defined]
    cipher = Cipher.from_keys(app_keys)
    with db.read_session() as session:
        row = session.scalar(select(AccountCredential).where(AccountCredential.account_id == uuid.UUID(x_id)))
        assert row is not None
        assert secret_v1 not in row.secret_enc
        assert json.loads(cipher.decrypt(row.secret_enc)) == {"bearer_token": secret_v1}
        all_audit = str(list(session.scalars(select(AuditLog.meta))))
        assert secret_v1 not in all_audit

    # Replace/rotate to OAuth 1.0a credentials
    secret_v2 = "oauth1-secret-token-value-999"
    rotated = admin_client.post(
        f"/api/v1/accounts/{x_id}/credentials",
        json={
            "kind": "api_token",
            "secret": {
                "api_key": "ck_1",
                "api_secret": "cs_1",
                "access_token": "at_1",
                "access_token_secret": secret_v2,
            },
        },
        headers=h,
    )
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["credential_kind"] == "api_token"
    assert rotated.json()["credential_meta"]["auth_mode"] == "oauth1a"
    assert rotated.json()["credential_rotated_at"] is not None
    assert secret_v2 not in rotated.text

    # Key rotation rotates account_credentials.secret_enc cleanly
    new_key = keys.new_encryption_key()
    summary = crypto.rotate_encryption_key(db, old_key=app_keys.encryption_key, new_key=new_key)
    assert summary.counts["account_credentials.secret_enc"] == 1
    with db.read_session() as session:
        row = session.scalar(select(AccountCredential).where(AccountCredential.account_id == uuid.UUID(x_id)))
        assert row is not None
        assert json.loads(Cipher(new_key).decrypt(row.secret_enc))["access_token_secret"] == secret_v2
    # Rotate back so app_keys remains valid for the test client
    crypto.rotate_encryption_key(db, old_key=new_key, new_key=app_keys.encryption_key)

    # Another user gets 404 on credentials endpoints
    add_user(db, "member_bob")
    with _client(db, tmp_path) as bob:
        login(bob, "member_bob")
        assert (
            bob.post(
                f"/api/v1/accounts/{x_id}/credentials",
                json={"kind": "oauth", "secret": {"bearer_token": "nope"}},
                headers=csrf(bob),
            ).status_code
            == 404
        )
        assert bob.delete(f"/api/v1/accounts/{x_id}/credentials", headers=csrf(bob)).status_code == 404

    # Explicit DELETE /accounts/{id}/credentials physically deletes the row
    assert admin_client.delete(f"/api/v1/accounts/{x_id}/credentials", headers=h).status_code == 204
    assert admin_client.get(f"/api/v1/accounts/{x_id}").json()["has_credentials"] is False
    with db.read_session() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AccountCredential)
                .where(AccountCredential.account_id == uuid.UUID(x_id))
            )
            == 0
        )

    # Re-add credentials + channel link + publish record, then soft-delete account (docs/11 §4)
    assert (
        admin_client.post(
            f"/api/v1/accounts/{x_id}/credentials",
            json={"kind": "oauth", "secret": {"bearer_token": "to-be-wiped"}},
            headers=h,
        ).status_code
        == 200
    )
    api_ch = admin_client.post("/api/v1/channels", json={"kind": "api", "name": "X API"}, headers=h).json()[
        "channel"
    ]
    assert (
        admin_client.post(
            f"/api/v1/channels/{api_ch['id']}/accounts",
            json={"account_ids": [x_id]},
            headers=h,
        ).status_code
        == 200
    )
    cid = approved_content(admin_client, "x", body="History preserved after account delete")
    job_res = publish(admin_client, {"content_id": cid, "targets": [{"platform": "x"}]})
    assert job_res.status_code == 201
    job_id = job_res.json()["id"]

    # Soft-delete the account: credentials & account_channels physically deleted, publish_targets preserved!
    assert admin_client.delete(f"/api/v1/accounts/{x_id}", headers=h).status_code == 204
    with db.read_session() as session:
        acct_row = session.get(Account, uuid.UUID(x_id))
        assert acct_row is not None and acct_row.deleted_at is not None
        assert (
            session.scalar(
                select(func.count())
                .select_from(AccountCredential)
                .where(AccountCredential.account_id == uuid.UUID(x_id))
            )
            == 0
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(AccountChannel)
                .where(AccountChannel.account_id == uuid.UUID(x_id))
            )
            == 0
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(PublishTarget)
                .where(PublishTarget.job_id == uuid.UUID(job_id))
            )
            == 1
        )


# -------------------------------------------------------------------------------------------------
# 2. MCP & API channel management: admin-only, stdio HUMAN_ONLY, container guard, SSRF, secrets
# -------------------------------------------------------------------------------------------------


def test_mcp_and_api_channels_human_only_container_ssrf_and_secrets(
    admin_client: TestClient, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = csrf(admin_client)
    add_user(db, "member_m", role="member")

    # Non-admin member cannot create valid MCP or API channels (403 FORBIDDEN)
    with _client(db, tmp_path) as member:
        login(member, "member_m")
        mh = csrf(member)
        r_api = member.post("/api/v1/channels", json={"kind": "api", "name": "X"}, headers=mh)
        assert r_api.status_code == 403 and r_api.json()["error"]["code"] == "FORBIDDEN"
        r_mcp = member.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Bili",
                "config_public": {"transport": "http", "url": "https://mcp.example.com/mcp"},
            },
            headers=mh,
        )
        assert r_mcp.status_code == 403 and r_mcp.json()["error"]["code"] == "FORBIDDEN"

    # Admin API token (admin scope) CAN create API + HTTP MCP, CANNOT create/update stdio MCP (HUMAN_ONLY)
    admin_token = make_token(admin_client, ["read", "write", "publish", "admin"])
    monkeypatch.setattr(webhooks_net, "RESOLVER", lambda host, port: [ipaddress.ip_address("93.184.216.34")])
    with TestClient(admin_client.app, base_url=BASE) as tok_client:
        tok_api = tok_client.post(
            "/api/v1/channels",
            json={"kind": "api", "name": "Token API"},
            headers=bearer(admin_token),
        )
        assert tok_api.status_code == 201 and tok_api.json()["pairing"] is None

        tok_http = tok_client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Token HTTP MCP",
                "config_public": {"transport": "http", "url": "https://mcp.example.com/rpc"},
            },
            headers=bearer(admin_token),
        )
        assert tok_http.status_code == 201

        tok_stdio = tok_client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Token Stdio MCP",
                "config_public": {"transport": "stdio", "command": "/usr/bin/env"},
                "acknowledge_stdio_risk": True,
            },
            headers=bearer(admin_token),
        )
        assert tok_stdio.status_code == 403 and tok_stdio.json()["error"]["code"] == "HUMAN_ONLY"

    # Admin human: stdio MCP requires acknowledge_stdio_risk=True
    monkeypatch.setattr(mcp_client, "is_running_in_container", lambda: False)
    no_ack = admin_client.post(
        "/api/v1/channels",
        json={
            "kind": "mcp",
            "name": "Local Stdio",
            "config_public": {"transport": "stdio", "command": "/usr/bin/python3", "args": ["-V"]},
        },
        headers=h,
    )
    assert no_ack.status_code == 422
    assert no_ack.json()["error"]["code"] == "STDIO_RISK_ACKNOWLEDGEMENT_REQUIRED"

    # Container guard blocks stdio MCP unless Settings(allow_stdio_mcp_in_container=True)
    monkeypatch.setattr(mcp_client, "is_running_in_container", lambda: True)
    in_container = admin_client.post(
        "/api/v1/channels",
        json={
            "kind": "mcp",
            "name": "Container Stdio",
            "config_public": {"transport": "stdio", "command": "/usr/bin/python3"},
            "acknowledge_stdio_risk": True,
        },
        headers=h,
    )
    assert in_container.status_code == 422
    assert in_container.json()["error"]["code"] == "MCP_TRANSPORT_DISABLED"

    # Explicit opt-in allows stdio in container
    with _client(db, tmp_path, allow_stdio_mcp_in_container=True) as opt_in:
        login(opt_in, "admin")
        allowed = opt_in.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Opt-in Stdio",
                "config_public": {"transport": "stdio", "command": "/usr/bin/python3"},
                "acknowledge_stdio_risk": True,
            },
            headers=csrf(opt_in),
        )
        assert allowed.status_code == 201
    # Restore runtime config for admin_client
    flow_runtime.configure(admin_client.app.state.settings, keys=admin_client.app.state.keys)  # type: ignore[attr-defined]
    monkeypatch.setattr(mcp_client, "is_running_in_container", lambda: False)

    # Human creates stdio MCP with encrypted config_secrets -> never exposed in response/logs
    secret_env = "stdio-secret-cookie-abc123"
    created_stdio = admin_client.post(
        "/api/v1/channels",
        json={
            "kind": "mcp",
            "name": "Shared Stdio MCP",
            "is_shared": True,
            "config_public": {
                "transport": "stdio",
                "command": "/usr/bin/python3",
                "args": ["-m", "demo"],
                "platform": "bilibili",
                "tool_map": {"check_login": "check_login"},
            },
            "config_secrets": {"env": {"BILI_SESS": secret_env}},
            "acknowledge_stdio_risk": True,
        },
        headers=h,
    )
    assert created_stdio.status_code == 201, created_stdio.text
    stdio_ch = created_stdio.json()["channel"]
    assert stdio_ch["has_secrets"] is True
    assert stdio_ch["secret_keys"] == ["env.BILI_SESS"]
    assert secret_env not in created_stdio.text

    # Updating stdio MCP via API token is rejected with 403 HUMAN_ONLY
    with TestClient(admin_client.app, base_url=BASE) as tok_client:
        upd_tok = tok_client.patch(
            f"/api/v1/channels/{stdio_ch['id']}",
            json={"name": "Hijacked"},
            headers=bearer(admin_token),
        )
        assert upd_tok.status_code == 403 and upd_tok.json()["error"]["code"] == "HUMAN_ONLY"

    # Updating stdio MCP command/secrets without acknowledge_stdio_risk -> 422
    upd_no_ack = admin_client.patch(
        f"/api/v1/channels/{stdio_ch['id']}",
        json={"config_secrets": {"env": {"BILI_SESS": "new-secret"}}},
        headers=h,
    )
    assert upd_no_ack.status_code == 422
    assert upd_no_ack.json()["error"]["code"] == "STDIO_RISK_ACKNOWLEDGEMENT_REQUIRED"

    # Member sees shared MCP channel with secret_keys masked (empty) and manageable=False
    with _client(db, tmp_path) as member:
        login(member, "member_m")
        visible = member.get(f"/api/v1/channels/{stdio_ch['id']}").json()
        assert visible["has_secrets"] is True
        assert visible["secret_keys"] == []
        assert visible["manageable"] is False

    # HTTP MCP SSRF validation outside DB write transaction!
    tracker = _SessionTracker(db, monkeypatch)
    orig_validate = mcp_client.validate_mcp_url

    def tracked_validate(*args: Any, **kwargs: Any) -> Any:
        tracker.observe("validate_mcp_url")
        return orig_validate(*args, **kwargs)

    monkeypatch.setattr(mcp_client, "validate_mcp_url", tracked_validate)

    # Loopback blocked by default (allow_private_network=False)
    ssrf_loopback = admin_client.post(
        "/api/v1/channels",
        json={
            "kind": "mcp",
            "name": "Bad Loopback",
            "config_public": {"transport": "http", "url": "http://127.0.0.1:9999/mcp"},
        },
        headers=h,
    )
    assert ssrf_loopback.status_code == 422
    assert ssrf_loopback.json()["error"]["code"] == "MCP_URL_BLOCKED"

    # Cloud metadata ALWAYS blocked even when allow_private_network=True
    ssrf_meta = admin_client.post(
        "/api/v1/channels",
        json={
            "kind": "mcp",
            "name": "Bad Metadata",
            "config_public": {
                "transport": "http",
                "url": "http://169.254.169.254/latest/meta-data",
                "allow_private_network": True,
            },
        },
        headers=h,
    )
    assert ssrf_meta.status_code == 422
    assert ssrf_meta.json()["error"]["code"] == "MCP_URL_BLOCKED"

    # Local sidecar allowed when allow_private_network=True
    sidecar = admin_client.post(
        "/api/v1/channels",
        json={
            "kind": "mcp",
            "name": "Sidecar MCP",
            "config_public": {
                "transport": "http",
                "url": "http://127.0.0.1:18060/mcp",
                "allow_private_network": True,
            },
            "config_secrets": {"token": "sidecar-tok-123"},
        },
        headers=h,
    )
    assert sidecar.status_code == 201, sidecar.text
    sidecar_id = sidecar.json()["channel"]["id"]
    assert sidecar.json()["channel"]["secret_keys"] == ["token"]
    assert "sidecar-tok-123" not in sidecar.text

    # Every SSRF validation ran with ZERO active DB sessions!
    assert tracker.observations and all(active == 0 for _, active in tracker.observations)

    # Omitting config_secrets preserves secrets; empty dict clears config_enc
    keep = admin_client.patch(f"/api/v1/channels/{sidecar_id}", json={"name": "Sidecar 2"}, headers=h)
    assert keep.status_code == 200 and keep.json()["has_secrets"] is True
    cleared = admin_client.patch(f"/api/v1/channels/{sidecar_id}", json={"config_secrets": {}}, headers=h)
    assert cleared.status_code == 200 and cleared.json()["has_secrets"] is False
    assert cleared.json()["secret_keys"] == []


# -------------------------------------------------------------------------------------------------
# 3. POST /channels/{id}/check discovery + zero DB session held during I/O
# -------------------------------------------------------------------------------------------------


def test_channel_check_mcp_discovery_and_zero_db_session(
    admin_client: TestClient, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracker = _SessionTracker(db, monkeypatch)
    server = _MockMcpServer(tracker=tracker, platform="bilibili")
    try:
        h = csrf(admin_client)
        created = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Bilibili MCP",
                "is_shared": True,
                "config_public": {
                    "transport": "http",
                    "url": server.url,
                    "allow_private_network": True,
                    "platform": "bilibili",
                    "content_types": ["dynamic", "video"],
                    "tool_map": {
                        "check_login": "check_login",
                        "account_profile": "get_profile",
                        "publish": "publish_post",
                        "post_metrics": "post_metrics",
                    },
                },
                "config_secrets": {"token": "mcp-auth-secret-77"},
            },
            headers=h,
        )
        assert created.status_code == 201, created.text
        channel_id = created.json()["channel"]["id"]

        bili_acct = account(admin_client, "bilibili", "bili_demo")
        assert (
            admin_client.post(
                f"/api/v1/channels/{channel_id}/accounts",
                json={"account_ids": [bili_acct], "remote_account_ids": {bili_acct: "remote-bilibili-1"}},
                headers=h,
            ).status_code
            == 200
        )

        # Non-admin cannot run channel health check
        add_user(db, "member_u")
        with _client(db, tmp_path) as mem:
            login(mem, "member_u")
            assert mem.post(f"/api/v1/channels/{channel_id}/check", headers=csrf(mem)).status_code == 403

        # Admin runs POST /channels/{id}/check
        checked = admin_client.post(f"/api/v1/channels/{channel_id}/check", headers=h)
        assert checked.status_code == 200, checked.text
        data = checked.json()
        assert data["health_status"] == "ok"
        assert data["channel"]["health_status"] == "ok"
        assert data["channel"]["health_checked_at"] is not None
        assert {t["name"] for t in data["tools"]} == {
            "check_login",
            "get_profile",
            "publish_post",
            "post_metrics",
        }
        assert len(data["remote_accounts"]) == 1
        assert data["remote_accounts"][0]["remote_account_id"] == "remote-bilibili-1"
        assert "publish:dynamic" in data["remote_accounts"][0]["capabilities"]
        assert "metrics:account" in data["remote_accounts"][0]["capabilities"]
        assert "Bearer mcp-auth-secret-77" in server.auth_headers
        assert "mcp-auth-secret-77" not in checked.text

        # Linked account_channels.capabilities refreshed
        links = admin_client.get(f"/api/v1/accounts/{bili_acct}/channels").json()
        assert len(links) == 1
        assert set(links[0]["capabilities"]) >= {"publish:dynamic", "publish:video", "metrics:account"}

        # Every MCP network call happened with ZERO active DB sessions!
        assert tracker.observations and all(active == 0 for _, active in tracker.observations)
        assert "channel.checked" in actions(db)
    finally:
        server.close()


# -------------------------------------------------------------------------------------------------
# 4. POST /accounts/{id}/check + 6h periodic account.health worker + account.expired webhook
# -------------------------------------------------------------------------------------------------


def test_account_check_manual_skip_periodic_worker_and_expired_webhook(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = csrf(admin_client)
    _, sent_webhooks = _create_webhook(admin_client, monkeypatch, ["account.expired"])

    # Manual-only and extension-only accounts are skipped (docs/04 §4)
    manual_x = account(admin_client, "x", "manual_only")
    chk_manual = admin_client.post(f"/api/v1/accounts/{manual_x}/check", headers=h)
    assert chk_manual.status_code == 200
    assert chk_manual.json()["checked"] is False
    assert chk_manual.json()["skipped_reason"] == "manual_or_extension_only"
    assert chk_manual.json()["status"] == "active"

    ext_ch_id, _ = paired_channel(admin_client)
    ext_x = account(admin_client, "x", "ext_only")
    assert (
        admin_client.post(
            f"/api/v1/channels/{ext_ch_id}/accounts", json={"account_ids": [ext_x]}, headers=h
        ).status_code
        == 200
    )
    chk_ext = admin_client.post(f"/api/v1/accounts/{ext_x}/check", headers=h)
    assert chk_ext.status_code == 200 and chk_ext.json()["checked"] is False

    # Idle 6h tick when no api/mcp accounts exist enqueues nothing
    channel_flows.schedule_account_health(db)
    with db.read_session() as session:
        assert session.scalar(select(func.count()).select_from(Job).where(Job.type == "account.health")) == 0

    # Real local mock X API server for API-linked account
    tracker = _SessionTracker(db, monkeypatch)
    x_server = _MockXServer(tracker=tracker)
    try:
        api_ch = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "api",
                "name": "X Official API",
                "config_public": {
                    "platform": "x",
                    "api_base_url": x_server.base_url,
                    "allow_private_network": True,
                },
            },
            headers=h,
        ).json()["channel"]
        x_id = account(admin_client, "x", "@banyan_x")
        x_token = "x-live-health-secret-token"
        assert (
            admin_client.post(
                f"/api/v1/accounts/{x_id}/credentials",
                json={"kind": "oauth", "secret": {"bearer_token": x_token}},
                headers=h,
            ).status_code
            == 200
        )
        assert (
            admin_client.post(
                f"/api/v1/channels/{api_ch['id']}/accounts", json={"account_ids": [x_id]}, headers=h
            ).status_code
            == 200
        )

        # Manual POST /accounts/{id}/check -> active, capabilities refreshed, remote_account_id populated
        ok_chk = admin_client.post(f"/api/v1/accounts/{x_id}/check", headers=h)
        assert ok_chk.status_code == 200, ok_chk.text
        ok_data = ok_chk.json()
        assert ok_data["checked"] is True
        assert ok_data["status"] == "active"
        assert ok_data["account"]["last_verified_at"] is not None
        assert "publish:dynamic" in ok_data["capabilities"]
        assert sent_webhooks == []
        links = admin_client.get(f"/api/v1/accounts/{x_id}/channels").json()
        assert links[0]["remote_account_id"] == "99001122"

        # Now expire the X token (401) and run the 6h periodic worker tick!
        x_server.me_status = 401
        asyncio.run(Worker(db, worker_id="test-health").run_ticks())
        with db.read_session() as session:
            health_jobs = list(session.scalars(select(Job).where(Job.type == "account.health")))
            assert len(health_jobs) == 1
        assert run_jobs(db) >= 2  # account.health + webhook.deliver

        expired_acct = admin_client.get(f"/api/v1/accounts/{x_id}").json()
        assert expired_acct["status"] == "expired"
        assert len(sent_webhooks) == 1
        evt = sent_webhooks[0]["payload"]
        assert evt["event"] == "account.expired"
        assert evt["data"]["account_id"] == x_id
        assert evt["data"]["previous_status"] == "active"
        assert evt["data"]["status"] == "expired"
        assert x_token not in json.dumps(evt)

        # Checking again while already expired does NOT emit a duplicate account.expired webhook
        again = admin_client.post(f"/api/v1/accounts/{x_id}/check", headers=h)
        assert again.status_code == 200 and again.json()["status"] == "expired"
        run_jobs(db)
        assert len(sent_webhooks) == 1

        # Recovering token (200) moves expired -> active
        x_server.me_status = 200
        recovered = admin_client.post(f"/api/v1/accounts/{x_id}/check", headers=h)
        assert recovered.status_code == 200 and recovered.json()["status"] == "active"

        # Zero DB sessions were held during every X API health request!
        assert tracker.observations and all(active == 0 for _, active in tracker.observations)
    finally:
        x_server.close()

    # Also verify MCP expiring -> expired transitions + webhook
    mcp_server = _MockMcpServer(platform="xiaohongshu")
    try:
        xhs_mcp = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "XHS Collector MCP",
                "config_public": {
                    "transport": "http",
                    "url": mcp_server.url,
                    "allow_private_network": True,
                    "platform": "xiaohongshu",
                    "tool_map": {"check_login": "check_login", "account_profile": "get_profile"},
                },
            },
            headers=h,
        ).json()["channel"]
        xhs_id = account(admin_client, "xiaohongshu", "xhs_demo")
        assert (
            admin_client.post(
                f"/api/v1/channels/{xhs_mcp['id']}/accounts", json={"account_ids": [xhs_id]}, headers=h
            ).status_code
            == 200
        )

        mcp_server.login_status = "expiring"
        r_expiring = admin_client.post(f"/api/v1/accounts/{xhs_id}/check", headers=h)
        assert r_expiring.status_code == 200 and r_expiring.json()["status"] == "expiring"
        assert not any(c.startswith("publish") for c in r_expiring.json()["capabilities"])

        mcp_server.login_status = "expired"
        r_expired = admin_client.post(f"/api/v1/accounts/{xhs_id}/check", headers=h)
        assert r_expired.status_code == 200 and r_expired.json()["status"] == "expired"
        run_jobs(db)
        assert len(sent_webhooks) == 2
        assert sent_webhooks[-1]["payload"]["data"]["account_id"] == xhs_id
    finally:
        mcp_server.close()


# -------------------------------------------------------------------------------------------------
# 5. Full X API publish lifecycle (media + thread + zero DB session + AUTH_EXPIRED handling)
# -------------------------------------------------------------------------------------------------


def test_x_api_full_publish_lifecycle_with_media_thread_and_zero_db_session(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracker = _SessionTracker(db, monkeypatch)
    x_server = _MockXServer(tracker=tracker)
    try:
        h = csrf(admin_client)
        api_ch = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "api",
                "name": "X Official API",
                "config_public": {
                    "platform": "x",
                    "api_base_url": x_server.base_url,
                    "upload_base_url": x_server.base_url,
                    "allow_private_network": True,
                },
            },
            headers=h,
        ).json()["channel"]
        x_id = account(admin_client, "x", "@banyan_x")
        assert (
            admin_client.post(
                f"/api/v1/accounts/{x_id}/credentials",
                json={"kind": "oauth", "secret": {"bearer_token": "x-pub-token-123"}},
                headers=h,
            ).status_code
            == 200
        )
        assert (
            admin_client.post(
                f"/api/v1/channels/{api_ch['id']}/accounts", json={"account_ids": [x_id]}, headers=h
            ).status_code
            == 200
        )

        # Upload media + create approved X thread variant
        mat = admin_client.post(
            "/api/v1/materials", files={"file": ("shot.png", png(400, 400))}, headers=h
        ).json()["material"]
        cid = approved_content(
            admin_client,
            "x",
            body="Launching Banyan P3!",
            extra={"thread": ["Reply 1 with details"]},
            media=[{"material_id": mat["id"], "role": "inline"}],
        )
        job = publish(admin_client, {"content_id": cid, "targets": [{"platform": "x"}]}, key="x-pub-1").json()

        # Dispatch -> fill() -> ready (no network mutation yet)
        assert run_jobs(db) == 1
        t_ready = target_of(admin_client, job["id"])
        assert t_ready["state"] == "ready"
        assert x_server.posted_tweets == []

        # Human confirm -> submitting -> submit() uploads media & chains thread -> success
        conf = admin_client.post(f"/api/v1/publish-targets/{t_ready['id']}/confirm", headers=h)
        assert conf.status_code == 200 and conf.json()["state"] == "submitting"
        assert run_jobs(db) == 1

        t_done = target_of(admin_client, job["id"])
        assert t_done["state"] == "success"
        assert t_done["post_url"] == "https://x.com/banyan_x/status/5001"
        assert t_done["external_id"] == "5001"
        assert t_done["published_at"] is not None
        assert len(x_server.uploaded_media) == 1
        assert len(x_server.posted_tweets) == 2
        assert x_server.posted_tweets[0]["media"] == {"media_ids": ["med_1"]}
        assert x_server.posted_tweets[1]["reply"] == {"in_reply_to_tweet_id": "5001"}
        assert "Bearer x-pub-token-123" in x_server.auth_headers
        assert admin_client.get(f"/api/v1/contents/{cid}").json()["status"] == "published"

        # Zero DB session held during media upload or tweet posting!
        assert tracker.observations and all(active == 0 for _, active in tracker.observations)

        # Auth failure (401) during submit -> target failed (AUTH_EXPIRED) & account moves to expiring
        x_server.tweet_mode = "401"
        cid2 = approved_content(admin_client, "x", body="Second tweet hits 401")
        job2 = publish(
            admin_client, {"content_id": cid2, "targets": [{"platform": "x"}]}, key="x-pub-401"
        ).json()
        run_jobs(db)
        tid2 = target_of(admin_client, job2["id"])["id"]
        assert admin_client.post(f"/api/v1/publish-targets/{tid2}/confirm", headers=h).status_code == 200
        run_jobs(db)
        failed = target_of(admin_client, job2["id"])
        assert failed["state"] == "failed" and failed["error_code"] == "AUTH_EXPIRED"
        assert admin_client.get(f"/api/v1/accounts/{x_id}").json()["status"] == "expiring"
    finally:
        x_server.close()


# -------------------------------------------------------------------------------------------------
# 6. Full MCP publish lifecycle + high-risk (xiaohongshu) MCP publish block at EVERY layer
# -------------------------------------------------------------------------------------------------


def test_mcp_publish_lifecycle_and_high_risk_xiaohongshu_block(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracker = _SessionTracker(db, monkeypatch)
    bili_server = _MockMcpServer(tracker=tracker, platform="bilibili")
    xhs_server = _MockMcpServer(tracker=tracker, platform="xiaohongshu")
    try:
        h = csrf(admin_client)
        # 1) Bilibili (medium risk) MCP publish end-to-end
        bili_ch = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Bili MCP",
                "config_public": {
                    "transport": "http",
                    "url": bili_server.url,
                    "allow_private_network": True,
                    "platform": "bilibili",
                    "content_types": ["dynamic"],
                    "tool_map": {"check_login": "check_login", "publish": "publish_post"},
                },
            },
            headers=h,
        ).json()["channel"]
        bili_acct = account(admin_client, "bilibili", "bili_creator")
        linked = admin_client.post(
            f"/api/v1/channels/{bili_ch['id']}/accounts",
            json={"account_ids": [bili_acct], "remote_account_ids": {bili_acct: "bili-uid-1"}},
            headers=h,
        )
        assert linked.status_code == 200 and linked.json()[0]["is_default_publish"] is True

        cid_b = approved_content(admin_client, "bilibili", body="B站动态走 MCP 发布")
        job_b = publish(
            admin_client, {"content_id": cid_b, "targets": [{"platform": "bilibili"}]}, key="bili-mcp-1"
        ).json()
        assert run_jobs(db) == 1
        t_b = target_of(admin_client, job_b["id"])
        assert t_b["state"] == "ready" and bili_server.publish_calls == []

        assert admin_client.post(f"/api/v1/publish-targets/{t_b['id']}/confirm", headers=h).status_code == 200
        assert run_jobs(db) == 1
        t_b_done = target_of(admin_client, job_b["id"])
        assert t_b_done["state"] == "success"
        assert t_b_done["post_url"] == "https://example.com/bilibili/post/777"
        assert t_b_done["external_id"] == "post-777"
        assert len(bili_server.publish_calls) == 1
        assert tracker.observations and all(active == 0 for _, active in tracker.observations)

        # 2) Xiaohongshu (high risk) MCP: health/collection allowed, publishing BLOCKED at every layer!
        xhs_ch = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "XHS MCP",
                "config_public": {
                    "transport": "http",
                    "url": xhs_server.url,
                    "allow_private_network": True,
                    "platform": "xiaohongshu",
                    "tool_map": {
                        "check_login": "check_login",
                        "account_profile": "get_profile",
                        "publish": "publish_post",
                    },
                },
            },
            headers=h,
        ).json()["channel"]
        xhs_acct = account(admin_client, "xiaohongshu", "xhs_creator")

        # (a) Explicit is_default_publish=True on link is rejected
        refused_link = admin_client.post(
            f"/api/v1/channels/{xhs_ch['id']}/accounts",
            json={"account_ids": [xhs_acct], "is_default_publish": True},
            headers=h,
        )
        assert refused_link.status_code == 422
        assert refused_link.json()["error"]["code"] == "CHANNEL_NOT_ALLOWED"

        # (b) Normal link succeeds for collection ONLY (is_default_publish=False, no publish capabilities)
        ok_link = admin_client.post(
            f"/api/v1/channels/{xhs_ch['id']}/accounts",
            json={"account_ids": [xhs_acct]},
            headers=h,
        )
        assert ok_link.status_code == 200
        assert ok_link.json()[0]["is_default_publish"] is False
        assert ok_link.json()[0]["is_default_collect"] is True
        assert not any(c.startswith("publish") for c in ok_link.json()[0]["capabilities"])

        # (c) PATCH account channel to is_default_publish=True is rejected
        refused_patch = admin_client.patch(
            f"/api/v1/accounts/{xhs_acct}/channels/{xhs_ch['id']}",
            json={"is_default_publish": True},
            headers=h,
        )
        assert refused_patch.status_code == 422
        assert refused_patch.json()["error"]["code"] == "CHANNEL_NOT_ALLOWED"

        # (d) Creating publish job routing xiaohongshu -> MCP channel is rejected in services/
        mat = admin_client.post(
            "/api/v1/materials", files={"file": ("xhs.png", png(400, 400))}, headers=h
        ).json()["material"]
        cid_xhs = approved_content(
            admin_client,
            "xiaohongshu",
            title="小红书笔记",
            body="高风险平台绝不能走 MCP 发帖",
            media=[{"material_id": mat["id"]}],
        )
        refused_job = publish(
            admin_client,
            {
                "content_id": cid_xhs,
                "targets": [{"platform": "xiaohongshu", "channel_id": xhs_ch["id"]}],
            },
            key="xhs-mcp-blocked",
        )
        assert refused_job.status_code == 422
        assert refused_job.json()["error"]["code"] == "CHANNEL_NOT_ALLOWED"

        # (e) Defense-in-depth in preflight/dispatch: forcing channel_id directly in DB still fails!
        manual_job = publish(
            admin_client,
            {"content_id": cid_xhs, "targets": [{"platform": "xiaohongshu"}]},
            key="xhs-defense-in-depth",
        ).json()
        tid_xhs = manual_job["targets"][0]["id"]
        with db.session() as session:
            session.execute(
                update(PublishTarget)
                .where(PublishTarget.id == uuid.UUID(tid_xhs))
                .values(channel_id=uuid.UUID(xhs_ch["id"]))
            )
            session.commit()
        run_jobs(db)
        failed_xhs = target_of(admin_client, manual_job["id"])
        assert failed_xhs["state"] == "failed" and failed_xhs["error_code"] == "CHANNEL_NOT_ALLOWED"
        assert xhs_server.publish_calls == []

        # (f) Adapter layer hard block: fill() raises McpSafetyError and submit() refuses with 0 calls
        cfg = McpChannelConfig.from_channel_dicts(
            xhs_ch["id"],
            {
                "transport": "http",
                "url": xhs_server.url,
                "allow_private_network": True,
                "platform": "xiaohongshu",
                "tool_map": {"publish": "publish_post"},
            },
        )
        adapter = McpClientChannel(cfg)
        snap = TargetSnapshot(
            target_id=uuid.uuid4(),
            platform="xiaohongshu",
            content_type="dynamic",
            payload={"title": "t", "body": "b", "tags": [], "media": []},
        )
        with pytest.raises(McpSafetyError):
            asyncio.run(adapter.fill(snap))
        sub_res = asyncio.run(adapter.submit(snap, None))
        assert sub_res.state == "failed" and sub_res.error_code == "HIGH_RISK_MCP_PUBLISH_FORBIDDEN"
        assert xhs_server.publish_calls == []
    finally:
        bili_server.close()
        xhs_server.close()


# -------------------------------------------------------------------------------------------------
# 7. unknown reconciliation: bounded background job + REST reconcile (confirmed vs not_found)
# -------------------------------------------------------------------------------------------------


def test_unknown_reconciliation_background_and_rest_never_auto_resubmits(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = csrf(admin_client)
    _, sent_webhooks = _create_webhook(
        admin_client, monkeypatch, ["publish.unknown", "publish.success", "publish.failed"]
    )
    tracker = _SessionTracker(db, monkeypatch)
    x_server = _MockXServer(tracker=tracker)
    try:
        api_ch = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "api",
                "name": "X Reconcile API",
                "config_public": {
                    "platform": "x",
                    "api_base_url": x_server.base_url,
                    "allow_private_network": True,
                },
            },
            headers=h,
        ).json()["channel"]
        x_id = account(admin_client, "x", "@banyan_x")
        assert (
            admin_client.post(
                f"/api/v1/accounts/{x_id}/credentials",
                json={"kind": "oauth", "secret": {"bearer_token": "x-rec-tok"}},
                headers=h,
            ).status_code
            == 200
        )
        assert (
            admin_client.post(
                f"/api/v1/channels/{api_ch['id']}/accounts",
                json={"account_ids": [x_id], "remote_account_ids": {x_id: "99001122"}},
                headers=h,
            ).status_code
            == 200
        )

        # Case A: submit returns 503 AFTER tweet landed -> unknown -> publish.reconcile confirms published!
        x_server.tweet_mode = "unknown_503_but_landed"
        cid_a = approved_content(admin_client, "x", body="Reconcile confirmed tweet alpha")
        job_a = publish(
            admin_client, {"content_id": cid_a, "targets": [{"platform": "x"}]}, key="rec-a"
        ).json()
        run_jobs(db)
        tid_a = target_of(admin_client, job_a["id"])["id"]
        assert admin_client.post(f"/api/v1/publish-targets/{tid_a}/confirm", headers=h).status_code == 200
        run_jobs(db)

        t_unk = target_of(admin_client, job_a["id"])
        assert t_unk["state"] == "unknown"
        assert len(x_server.posted_tweets) == 1  # submit called ONCE, never retried!
        assert any(s["payload"]["event"] == "publish.unknown" for s in sent_webhooks)

        # A publish.reconcile job was enqueued with ~60s delay
        with db.read_session() as session:
            rec_jobs = list(session.scalars(select(Job).where(Job.type == "publish.reconcile")))
            assert len(rec_jobs) == 1 and rec_jobs[0].state == "queued"
            assert rec_jobs[0].payload["round"] == 1
            assert rec_jobs[0].run_after > utcnow() + timedelta(seconds=30)

        # Make publish.reconcile due -> transitions unknown -> success!
        _force_jobs_due(db, "publish.reconcile")
        run_jobs(db)
        t_rec = target_of(admin_client, job_a["id"])
        assert t_rec["state"] == "success"
        assert t_rec["post_url"] == "https://x.com/banyan_x/status/5001"
        assert t_rec["external_id"] == "5001"
        assert t_rec["published_at"] is not None
        assert len(x_server.posted_tweets) == 1  # STILL only 1 POST /2/tweets!
        assert any(s["payload"]["event"] == "publish.success" for s in sent_webhooks)
        assert "publish.success" in actions(db)

        # Case B: submit 503 and tweet NOT found -> bounded rounds stay unknown; REST reconcile works!
        x_server.posted_tweets.clear()
        x_server.timeline_tweets.clear()
        x_server.tweet_mode = "503"
        cid_b = approved_content(admin_client, "x", body="Reconcile missing tweet beta")
        job_b = publish(
            admin_client, {"content_id": cid_b, "targets": [{"platform": "x"}]}, key="rec-b"
        ).json()
        run_jobs(db)
        tid_b = target_of(admin_client, job_b["id"])["id"]
        assert admin_client.post(f"/api/v1/publish-targets/{tid_b}/confirm", headers=h).status_code == 200
        run_jobs(db)
        assert target_of(admin_client, job_b["id"])["state"] == "unknown"
        assert len(x_server.posted_tweets) == 1

        # Drain all 3 bounded background reconcile rounds -> stops after round 3, never auto-fails/resubmits!
        for expected_round in (1, 2, 3):
            _force_jobs_due(db, "publish.reconcile")
            run_jobs(db)
            cur = target_of(admin_client, job_b["id"])
            assert cur["state"] == "unknown"
            rec_logs = [e for e in cur["logs"] if e["event"] == "reconcile"]
            assert len(rec_logs) == expected_round
            assert rec_logs[-1]["detail"]["state"] == "not_found"

        # No 4th round scheduled!
        with db.read_session() as session:
            queued_rec = session.scalar(
                select(func.count())
                .select_from(Job)
                .where(Job.type == "publish.reconcile", Job.state == "queued")
            )
            assert queued_rec == 0
        assert len(x_server.posted_tweets) == 1  # NEVER auto-resubmitted!

        # REST POST /publish-targets/{id}/reconcile when still not found -> keeps unknown & logs entry
        rest_miss = admin_client.post(f"/api/v1/publish-targets/{tid_b}/reconcile", headers=h)
        assert rest_miss.status_code == 200 and rest_miss.json()["state"] == "unknown"
        assert len([e for e in rest_miss.json()["logs"] if e["event"] == "reconcile"]) == 4

        # Now the tweet appears on X timeline -> REST reconcile immediately confirms success!
        x_server.timeline_tweets.append(
            {
                "id": "5999",
                "text": "Reconcile missing tweet beta",
                "created_at": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
        rest_hit = admin_client.post(f"/api/v1/publish-targets/{tid_b}/reconcile", headers=h)
        assert rest_hit.status_code == 200
        assert rest_hit.json()["state"] == "success"
        assert rest_hit.json()["post_url"] == "https://x.com/banyan_x/status/5999"
        assert rest_hit.json()["external_id"] == "5999"
        assert len(x_server.posted_tweets) == 1  # STILL never resubmitted!

        # Reconciling a non-unknown target returns 409 INVALID_STATE
        again = admin_client.post(f"/api/v1/publish-targets/{tid_b}/reconcile", headers=h)
        assert again.status_code == 409 and again.json()["error"]["code"] == "INVALID_STATE"

        # Every reconcile HTTP call happened with ZERO active DB sessions!
        assert tracker.observations and all(active == 0 for _, active in tracker.observations)
    finally:
        x_server.close()


# -------------------------------------------------------------------------------------------------
# 8. Due-time auto_submit: succeeds on clean low-risk target, blocked on unsafe/stale/agent/risk
# -------------------------------------------------------------------------------------------------


def test_due_time_auto_submit_clean_and_safety_gates(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    x_server = _MockXServer()
    bili_server = _MockMcpServer(platform="bilibili")
    try:
        h = csrf(admin_client)
        api_ch = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "api",
                "name": "X Auto API",
                "config_public": {
                    "platform": "x",
                    "api_base_url": x_server.base_url,
                    "allow_private_network": True,
                },
            },
            headers=h,
        ).json()["channel"]
        x_id = account(admin_client, "x", "@banyan_x")
        assert (
            admin_client.post(
                f"/api/v1/accounts/{x_id}/credentials",
                json={"kind": "oauth", "secret": {"bearer_token": "x-auto-tok"}},
                headers=h,
            ).status_code
            == 200
        )
        assert (
            admin_client.post(
                f"/api/v1/channels/{api_ch['id']}/accounts", json={"account_ids": [x_id]}, headers=h
            ).status_code
            == 200
        )

        # (a) Normal due-time auto_submit (fill -> ready -> schedule.fire -> submit -> success)
        cid1 = approved_content(admin_client, "x", body="Scheduled clean auto tweet 1")
        later = (utcnow() + timedelta(hours=1)).isoformat()
        job1 = publish(
            admin_client,
            {"content_id": cid1, "targets": [{"platform": "x", "auto_submit": True}], "scheduled_at": later},
            key="auto-clean-1",
        ).json()
        # Move target scheduled_at to 5s ago (on-time, within LATE_GRACE) and run dispatch then fire
        tid1 = job1["targets"][0]["id"]
        with db.session() as session:
            session.execute(
                update(PublishTarget)
                .where(PublishTarget.id == uuid.UUID(tid1))
                .values(scheduled_at=utcnow() + timedelta(seconds=30))
            )
            session.commit()
        _force_jobs_due(db, "publish.dispatch")
        assert run_jobs(db) == 1
        assert target_of(admin_client, job1["id"])["state"] == "ready"  # not due yet!
        assert len(x_server.posted_tweets) == 0

        with db.session() as session:
            session.execute(
                update(PublishTarget)
                .where(PublishTarget.id == uuid.UUID(tid1))
                .values(scheduled_at=utcnow() - timedelta(seconds=2))
            )
            session.commit()
        _force_jobs_due(db, "schedule.fire")
        assert run_jobs(db) == 2  # schedule.fire -> publish.submit
        done1 = target_of(admin_client, job1["id"])
        assert done1["state"] == "success" and done1["confirmed_via"] == "ui"
        assert len(x_server.posted_tweets) == 1
        with db.read_session() as session:
            auto_log = session.scalar(
                select(AuditLog).where(AuditLog.action == "publish.auto_submit", AuditLog.target_id == tid1)
            )
            assert auto_log is not None and auto_log.meta.get("trigger") == "schedule"

        # (b) Order race: schedule.fire arrives BEFORE publish.dispatch finishes fill() -> STILL auto-submits!
        cid2 = approved_content(admin_client, "x", body="Scheduled fill-at-due auto tweet 2")
        job2 = publish(
            admin_client,
            {"content_id": cid2, "targets": [{"platform": "x", "auto_submit": True}], "scheduled_at": later},
            key="auto-race-2",
        ).json()
        tid2 = job2["targets"][0]["id"]
        with db.session() as session:
            session.execute(
                update(PublishTarget)
                .where(PublishTarget.id == uuid.UUID(tid2))
                .values(scheduled_at=utcnow() - timedelta(seconds=2))
            )
            session.commit()
        # Fire schedule BEFORE dispatch runs!
        _force_jobs_due(db, "schedule.fire")
        assert run_jobs(db) == 1
        assert target_of(admin_client, job2["id"])["state"] == "pending"
        assert target_of(admin_client, job2["id"])["auto_submit"] is True
        # Now dispatch completes fill() at due time -> finish_dispatch verifies gates and submits!
        _force_jobs_due(db, "publish.dispatch")
        assert run_jobs(db) == 2  # publish.dispatch -> publish.submit
        assert target_of(admin_client, job2["id"])["state"] == "success"
        assert len(x_server.posted_tweets) == 2

        # (c) Blocked when variant has unreviewed agent_modified_at
        cid3 = approved_content(admin_client, "x", body="Agent-edited must block auto submit")
        job3 = publish(
            admin_client,
            {"content_id": cid3, "targets": [{"platform": "x", "auto_submit": True}], "scheduled_at": later},
            key="auto-agent-3",
        ).json()
        tid3 = job3["targets"][0]["id"]
        _force_jobs_due(db, "publish.dispatch")
        assert run_jobs(db) == 1
        assert target_of(admin_client, job3["id"])["state"] == "ready"
        with db.session() as session:
            t3 = session.get_one(PublishTarget, uuid.UUID(tid3))
            session.execute(
                update(ContentVariant)
                .where(ContentVariant.id == t3.variant_id)
                .values(agent_modified_at=utcnow())
            )
            t3.scheduled_at = utcnow() - timedelta(seconds=2)
            session.commit()
        _force_jobs_due(db, "schedule.fire")
        assert run_jobs(db) == 1
        blocked3 = target_of(admin_client, job3["id"])
        assert blocked3["state"] == "ready" and blocked3["auto_submit"] is False
        assert len(x_server.posted_tweets) == 2

        # (d) Blocked when payload_sha256 is stale (variant modified after prefill)
        cid4 = approved_content(admin_client, "x", body="Stale variant must block auto submit")
        job4 = publish(
            admin_client,
            {"content_id": cid4, "targets": [{"platform": "x", "auto_submit": True}], "scheduled_at": later},
            key="auto-stale-4",
        ).json()
        _force_jobs_due(db, "publish.dispatch")
        assert run_jobs(db) == 1
        assert target_of(admin_client, job4["id"])["state"] == "ready"
        assert (
            admin_client.put(
                f"/api/v1/contents/{cid4}/variants/x",
                json={"body": "Edited after prefill"},
                headers={**h, "If-Match": "1"},
            ).status_code
            == 200
        )
        make_due(db)
        run_jobs(db)
        blocked4 = target_of(admin_client, job4["id"])
        assert blocked4["state"] == "pending" and blocked4["auto_submit"] is False
        assert len(x_server.posted_tweets) == 2

        # (e) Blocked on medium-risk (bilibili MCP) even if auto_submit is forced in DB!
        bili_ch = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Bili MCP Gate",
                "config_public": {
                    "transport": "http",
                    "url": bili_server.url,
                    "allow_private_network": True,
                    "platform": "bilibili",
                    "tool_map": {"publish": "publish_post"},
                },
            },
            headers=h,
        ).json()["channel"]
        bili_id = account(admin_client, "bilibili", "bili_auto")
        assert (
            admin_client.post(
                f"/api/v1/channels/{bili_ch['id']}/accounts", json={"account_ids": [bili_id]}, headers=h
            ).status_code
            == 200
        )
        cid5 = approved_content(admin_client, "bilibili", body="Medium risk never auto-submits")
        # Rejected at API level
        refused_med = publish(
            admin_client,
            {
                "content_id": cid5,
                "targets": [{"platform": "bilibili", "auto_submit": True}],
                "scheduled_at": later,
            },
            key="auto-med-refused",
        )
        assert refused_med.status_code == 422
        assert refused_med.json()["error"]["code"] == "AUTO_SUBMIT_NOT_ALLOWED"

        # Even if auto_submit=True is tampered in DB directly, schedule.fire refuses to submit!
        job5 = publish(
            admin_client,
            {"content_id": cid5, "targets": [{"platform": "bilibili"}], "scheduled_at": later},
            key="auto-med-db",
        ).json()
        tid5 = job5["targets"][0]["id"]
        _force_jobs_due(db, "publish.dispatch")
        assert run_jobs(db) == 1
        assert target_of(admin_client, job5["id"])["state"] == "ready"
        with db.session() as session:
            session.execute(
                update(PublishTarget)
                .where(PublishTarget.id == uuid.UUID(tid5))
                .values(auto_submit=True, scheduled_at=utcnow() - timedelta(seconds=2))
            )
            session.commit()
        _force_jobs_due(db, "schedule.fire")
        assert run_jobs(db) == 1
        assert target_of(admin_client, job5["id"])["state"] == "ready"
        assert bili_server.publish_calls == []
    finally:
        x_server.close()
        bili_server.close()


# -------------------------------------------------------------------------------------------------
# 9. Security & isolation regressions (API SSRF, cross-user check, shared API channel DoS, polish)
# -------------------------------------------------------------------------------------------------


def test_api_channel_ssrf_cross_user_isolation_shared_channel_dos_and_tick_read_only(
    admin_client: TestClient, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = csrf(admin_client)
    _, sent_webhooks = _create_webhook(admin_client, monkeypatch, ["account.expired", "publish.ready"])
    tracker = _SessionTracker(db, monkeypatch)
    x_server = _MockXServer(tracker=tracker)
    try:
        # 1) API channel SSRF validation blocks default loopback and ALWAYS blocks cloud metadata!
        for bad_cfg in (
            {"platform": "x", "api_base_url": x_server.base_url},
            {"platform": "x", "upload_base_url": "http://127.0.0.1:9999"},
            {
                "platform": "x",
                "api_base_url": "http://169.254.169.254/latest/meta-data",
                "allow_private_network": True,
            },
            {
                "platform": "x",
                "api_base_url": "http://[fd00:ec2::254]/latest/meta-data",
                "allow_private_network": True,
            },
        ):
            r = admin_client.post(
                "/api/v1/channels",
                json={"kind": "api", "name": "Bad API", "config_public": bad_cfg},
                headers=h,
            )
            assert r.status_code == 422, r.text
            assert r.json()["error"]["code"] == "API_URL_BLOCKED"

        # Create shared API channel with explicit allow_private_network=True for local mock server
        shared_ch = admin_client.post(
            "/api/v1/channels",
            json={
                "kind": "api",
                "name": "Shared X API",
                "is_shared": True,
                "config_public": {
                    "platform": "x",
                    "api_base_url": x_server.base_url,
                    "allow_private_network": True,
                },
            },
            headers=h,
        ).json()["channel"]
        # Updating api_base_url to cloud metadata is also blocked
        bad_patch = admin_client.patch(
            f"/api/v1/channels/{shared_ch['id']}",
            json={
                "config_public": {
                    "platform": "x",
                    "api_base_url": "http://169.254.169.254/latest/meta-data",
                    "allow_private_network": True,
                }
            },
            headers=h,
        )
        assert bad_patch.status_code == 422
        assert bad_patch.json()["error"]["code"] == "API_URL_BLOCKED"

        # 2) Cross-user AccountCredential isolation on POST /channels/{id}/check:
        # Bob links his X account + personal credential; Admin has NO account linked on shared_ch.
        add_user(db, "bob_iso", role="member")
        add_user(db, "alice_iso", role="member")
        bob_token = "bob-private-secret-token-iso"
        alice_token = "alice-valid-secret-token-iso"
        x_server.expired_tokens.add(f"Bearer {bob_token}")

        with _client(db, tmp_path) as bob:
            login(bob, "bob_iso")
            bh = csrf(bob)
            bob_acct = account(bob, "x", "@bob_iso")
            assert (
                bob.post(
                    f"/api/v1/accounts/{bob_acct}/credentials",
                    json={"kind": "oauth", "secret": {"bearer_token": bob_token}},
                    headers=bh,
                ).status_code
                == 200
            )
            assert (
                bob.post(
                    f"/api/v1/channels/{shared_ch['id']}/accounts",
                    json={"account_ids": [bob_acct]},
                    headers=bh,
                ).status_code
                == 200
            )

            # Admin checks shared_ch -> MUST NOT borrow Bob's credential or expose Bob's profile!
            x_server.auth_headers.clear()
            admin_chk = admin_client.post(f"/api/v1/channels/{shared_ch['id']}/check", headers=h)
            assert admin_chk.status_code == 200, admin_chk.text
            assert admin_chk.json()["remote_accounts"] == []
            assert f"Bearer {bob_token}" not in x_server.auth_headers
            assert bob_token not in admin_chk.text

        # 3) Shared api channel DoS isolation: Bob's expired 401 token marks Bob expired WITHOUT
        # taking shared_ch `down`, so Alice can still publish cleanly on shared_ch!
        with _client(db, tmp_path) as alice, _client(db, tmp_path) as bob:
            login(alice, "alice_iso")
            login(bob, "bob_iso")
            ah = csrf(alice)
            bh = csrf(bob)
            alice_acct = account(alice, "x", "@alice_iso")
            assert (
                alice.post(
                    f"/api/v1/accounts/{alice_acct}/credentials",
                    json={"kind": "oauth", "secret": {"bearer_token": alice_token}},
                    headers=ah,
                ).status_code
                == 200
            )
            assert (
                alice.post(
                    f"/api/v1/channels/{shared_ch['id']}/accounts",
                    json={"account_ids": [alice_acct]},
                    headers=ah,
                ).status_code
                == 200
            )
            # Alice's health check succeeds -> shared_ch health_status == "ok"
            alice_chk = alice.post(f"/api/v1/accounts/{alice_acct}/check", headers=ah)
            assert alice_chk.status_code == 200 and alice_chk.json()["status"] == "active"
            assert admin_client.get(f"/api/v1/channels/{shared_ch['id']}").json()["health_status"] == "ok"

            # Bob's health check hits 401 -> Bob expires + account.expired emitted, shared_ch STAYS ok!
            bob_chk = bob.post(f"/api/v1/accounts/{bob_acct}/check", headers=bh)
            assert bob_chk.status_code == 200 and bob_chk.json()["status"] == "expired"
            run_jobs(db)
            assert any(s["payload"]["event"] == "account.expired" for s in sent_webhooks)
            assert admin_client.get(f"/api/v1/channels/{shared_ch['id']}").json()["health_status"] == "ok"

            # Alice publishes smoothly through shared_ch (not blocked by Bob's expired token!)
            cid_alice = approved_content(alice, "x", body="Alice posts while Bob token expired")
            job_alice = publish(
                alice, {"content_id": cid_alice, "targets": [{"platform": "x"}]}, key="alice-shared-1"
            ).json()
            assert run_jobs(db) >= 1
            t_alice = target_of(alice, job_alice["id"])
            assert t_alice["state"] == "ready"
            assert (
                alice.post(f"/api/v1/publish-targets/{t_alice['id']}/confirm", headers=ah).status_code == 200
            )
            assert run_jobs(db) == 1
            assert target_of(alice, job_alice["id"])["state"] == "success"

            # 4) Polish: immediate due-time auto_submit in finish_dispatch emits NO spurious publish.ready!
            sent_webhooks.clear()
            cid_due = approved_content(alice, "x", body="Immediate due auto-submit no spurious ready")
            later = (utcnow() + timedelta(hours=1)).isoformat()
            job_due = publish(
                alice,
                {
                    "content_id": cid_due,
                    "targets": [{"platform": "x", "auto_submit": True}],
                    "scheduled_at": later,
                },
                key="alice-due-no-ready",
            ).json()
            tid_due = job_due["targets"][0]["id"]
            with db.session() as session:
                session.execute(
                    update(PublishTarget)
                    .where(PublishTarget.id == uuid.UUID(tid_due))
                    .values(scheduled_at=utcnow() - timedelta(seconds=2))
                )
                session.commit()
            _force_jobs_due(db, "publish.dispatch")
            assert run_jobs(db) == 2  # dispatch -> submit (no publish.ready webhook!)
            assert target_of(alice, job_due["id"])["state"] == "success"
            assert not any(s["payload"]["event"] == "publish.ready" for s in sent_webhooks)

        # 5) Polish: schedule_account_health skips db.session() write lock when 6h bucket already exists!
        channel_flows.schedule_account_health(db)
        write_sessions_opened = 0
        orig_session = db.session

        @contextlib.contextmanager
        def counting_write_session() -> Iterator[Any]:
            nonlocal write_sessions_opened
            write_sessions_opened += 1
            with orig_session() as s:
                yield s

        monkeypatch.setattr(db, "session", counting_write_session)
        channel_flows.schedule_account_health(db)
        assert write_sessions_opened == 0
    finally:
        x_server.close()
