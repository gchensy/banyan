"""Webhooks: admin-only API, encryption at rest, SSRF guard, HMAC signing, async delivery,
retries, publish lifecycle events, and zero-write-lock worker idle discipline — on SQLite & PG."""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import socket
import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, update
from test_identity import _client, actions, add_user, bearer, csrf, login, make_token
from test_publishing import FakeApi, account, approved_content, run_jobs

from banyan import demo, flows, jobs, webhooks_net
from banyan.actors import Actor
from banyan.channels import base as channel_base
from banyan.clock import utcnow
from banyan.db import queue
from banyan.db.base import Database
from banyan.errors import ApiError
from banyan.models import AccountChannel, AuditLog, Channel, Job, PublishTarget, Webhook, WebhookDelivery
from banyan.security import Cipher
from banyan.services import webhooks as webhook_service
from banyan.worker import Worker

PUBLIC_IP = ipaddress.ip_address("93.184.216.34")
HOOK_URL = "https://hooks.example.com/banyan"


def _public_resolver(_host: str, _port: int) -> list[webhooks_net.IPAddress]:
    return [PUBLIC_IP]


@pytest.fixture
def allow_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve test hostnames to a public IP without bypassing any SSRF IP/scheme check."""
    monkeypatch.setattr(webhooks_net, "RESOLVER", _public_resolver)


@pytest.fixture
def admin_client(db: Database, tmp_path: Path, allow_public_dns: None) -> Iterator[TestClient]:
    add_user(db, "admin", role="admin")
    add_user(db, "member", role="member")
    with _client(db, tmp_path) as client:
        login(client, "admin")
        yield client


@pytest.fixture
def fake_api() -> Iterator[FakeApi]:
    fake = FakeApi()
    channel_base.PUBLISHERS["api"] = fake
    yield fake
    channel_base.PUBLISHERS.pop("api", None)


def _create_webhook(
    client: TestClient,
    *,
    name: str = "Ops Hook",
    url: str = HOOK_URL,
    events: list[str] | None = None,
    secret: str | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name,
        "url": url,
        "events": events or ["publish.ready", "publish.success", "publish.failed", "publish.unknown"],
        "enabled": enabled,
    }
    if secret is not None:
        body["secret"] = secret
    response = client.post("/api/v1/webhooks", json=body, headers=csrf(client))
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


# --- admin-only permissions ---------------------------------------------------------------------


def test_webhook_endpoints_require_admin(db: Database, tmp_path: Path, allow_public_dns: None) -> None:
    add_user(db, "boss", role="admin")
    add_user(db, "alice", role="member")
    with _client(db, tmp_path) as client:
        # Unauthenticated
        assert client.get("/api/v1/webhooks").status_code == 401
        assert (
            client.post(
                "/api/v1/webhooks",
                json={"name": "A", "url": HOOK_URL, "events": ["publish.success"]},
            ).status_code
            == 401
        )

        # Admin creates one webhook and an admin token without admin scope
        login(client, "boss")
        created = _create_webhook(client)
        wid = created["webhook"]["id"]
        write_only_admin_token = make_token(client, ["read", "write", "publish"])
        full_admin_token = make_token(client, ["read", "write", "admin"])
        client.post("/api/v1/auth/logout", headers=csrf(client))

        # Admin token WITHOUT admin scope -> 403
        assert client.get("/api/v1/webhooks", headers=bearer(write_only_admin_token)).status_code == 403
        assert (
            client.post(f"/api/v1/webhooks/{wid}/test", headers=bearer(write_only_admin_token)).status_code
            == 403
        )

        # Admin token WITH admin scope -> allowed
        listed = client.get("/api/v1/webhooks", headers=bearer(full_admin_token))
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        # Member human session -> 403 on every endpoint
        login(client, "alice")
        h = csrf(client)
        assert client.get("/api/v1/webhooks").status_code == 403
        assert (
            client.post(
                "/api/v1/webhooks",
                json={"name": "M", "url": HOOK_URL, "events": ["publish.success"]},
                headers=h,
            ).status_code
            == 403
        )
        assert client.get(f"/api/v1/webhooks/{wid}").status_code == 403
        assert client.patch(f"/api/v1/webhooks/{wid}", json={"name": "X"}, headers=h).status_code == 403
        assert client.post(f"/api/v1/webhooks/{wid}/rotate-secret", headers=h).status_code == 403
        assert client.post(f"/api/v1/webhooks/{wid}/test", headers=h).status_code == 403
        assert client.get(f"/api/v1/webhooks/{wid}/deliveries").status_code == 403
        assert client.delete(f"/api/v1/webhooks/{wid}", headers=h).status_code == 403

        # Service-layer defense-in-depth rejects non-admin Actor directly
        member_actor = Actor.human(uuid.uuid4(), "member")
        with db.read_session() as session:
            with pytest.raises(ApiError) as err:
                webhook_service.list_webhooks(session, member_actor)
            assert err.value.status == 403


# --- CRUD, encryption at rest, secret masking, rotation, audit, cascade delete ------------------


def test_webhook_crud_encryption_masking_rotation_and_cascade(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = admin_client.app.state.keys  # type: ignore[attr-defined]
    cipher = Cipher(keys.encryption_key)

    # Create with omitted secret -> auto-generated whsec_…
    created = _create_webhook(
        admin_client,
        name="  Feishu Relay  ",
        events=["publish.success", "publish.failed", "publish.success"],  # deduplicated
    )
    secret1 = created["secret"]
    webhook = created["webhook"]
    wid = uuid.UUID(webhook["id"])
    assert secret1.startswith("whsec_") and len(secret1) >= 40
    assert webhook["name"] == "Feishu Relay"
    assert webhook["events"] == ["publish.success", "publish.failed"]
    assert webhook["enabled"] is True
    assert webhook["has_secret"] is True
    assert "secret" not in webhook and "secret_enc" not in webhook

    # Encrypted at rest: raw secret is NOT stored in DB, decrypts cleanly with app key
    with db.read_session() as session:
        row = session.get_one(Webhook, wid)
        assert secret1 not in row.secret_enc
        assert cipher.decrypt(row.secret_enc) == secret1

    # List & detail never expose raw secret or ciphertext
    listed = admin_client.get("/api/v1/webhooks").json()
    assert listed["total"] == 1
    assert secret1 not in json.dumps(listed)
    assert "secret_enc" not in listed["items"][0]
    assert "secret" not in listed["items"][0]

    detail = admin_client.get(f"/api/v1/webhooks/{wid}").json()
    assert detail["id"] == str(wid)
    assert detail["has_secret"] is True
    assert "secret" not in detail and "secret_enc" not in detail

    # Patch name, url, events, enabled
    updated = admin_client.patch(
        f"/api/v1/webhooks/{wid}",
        json={"name": "Feishu v2", "events": ["publish.ready"], "enabled": False},
        headers=csrf(admin_client),
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Feishu v2"
    assert updated.json()["events"] == ["publish.ready"]
    assert updated.json()["enabled"] is False
    assert "secret" not in updated.json()

    # Enabled filter on list
    assert admin_client.get("/api/v1/webhooks?enabled=true").json()["total"] == 0
    assert admin_client.get("/api/v1/webhooks?enabled=false").json()["total"] == 1

    # Rotate secret (auto-generated) and then with custom secret
    rotated = admin_client.post(f"/api/v1/webhooks/{wid}/rotate-secret", headers=csrf(admin_client))
    assert rotated.status_code == 200
    secret2 = rotated.json()["secret"]
    assert secret2 != secret1 and secret2.startswith("whsec_")
    with db.read_session() as session:
        row = session.get_one(Webhook, wid)
        assert secret2 not in row.secret_enc
        assert cipher.decrypt(row.secret_enc) == secret2

    custom_secret = "custom-signing-secret-12345"
    rotated_custom = admin_client.post(
        f"/api/v1/webhooks/{wid}/rotate-secret",
        json={"secret": custom_secret},
        headers=csrf(admin_client),
    )
    assert rotated_custom.status_code == 200
    assert rotated_custom.json()["secret"] == custom_secret
    with db.read_session() as session:
        assert cipher.decrypt(session.get_one(Webhook, wid).secret_enc) == custom_secret

    # Test delivery creates a WebhookDelivery row even while enabled=False
    monkeypatch.setattr(webhooks_net, "TRANSPORT", lambda _r, _h, _b, _t: (204, ""))
    tested = admin_client.post(f"/api/v1/webhooks/{wid}/test", headers=csrf(admin_client))
    assert tested.status_code == 200
    assert tested.json()["success"] is True
    assert tested.json()["status_code"] == 204
    assert tested.json()["event"] == "webhook.test"

    # Audit logs exist and NEVER contain any plaintext secret
    with db.read_session() as session:
        logs = list(session.scalars(select(AuditLog)))
        log_dump = json.dumps([entry.meta for entry in logs])
        assert secret1 not in log_dump
        assert secret2 not in log_dump
        assert custom_secret not in log_dump
    assert {
        "webhook.created",
        "webhook.updated",
        "webhook.secret_rotated",
        "webhook.tested",
    }.issubset(set(actions(db)))

    # Delete cascades webhook_deliveries
    deleted = admin_client.delete(f"/api/v1/webhooks/{wid}", headers=csrf(admin_client))
    assert deleted.status_code == 204
    assert admin_client.get(f"/api/v1/webhooks/{wid}").status_code == 404
    assert admin_client.get(f"/api/v1/webhooks/{wid}/deliveries").status_code == 404
    with db.read_session() as session:
        assert session.scalar(select(WebhookDelivery).where(WebhookDelivery.webhook_id == wid)) is None
    assert "webhook.deleted" in actions(db)


def test_webhook_validation_rejects_bad_events_and_secrets(admin_client: TestClient) -> None:
    h = csrf(admin_client)
    bad_event = admin_client.post(
        "/api/v1/webhooks",
        json={"name": "Bad", "url": HOOK_URL, "events": ["not.a.real.event"]},
        headers=h,
    )
    assert bad_event.status_code == 422

    short_secret = admin_client.post(
        "/api/v1/webhooks",
        json={"name": "Bad", "url": HOOK_URL, "events": ["publish.success"], "secret": "short"},
        headers=h,
    )
    assert short_secret.status_code == 422

    blank_secret = admin_client.post(
        "/api/v1/webhooks",
        json={"name": "Bad", "url": HOOK_URL, "events": ["publish.success"], "secret": " " * 24},
        headers=h,
    )
    assert blank_secret.status_code == 422
    assert blank_secret.json()["error"]["code"] == "INVALID_WEBHOOK_SECRET"


# --- strict SSRF protection ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "ftp://hooks.example.com/cb",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "javascript:alert(1)",
        "data:text/plain,hello",
        "https://user:pass@hooks.example.com/cb",
        "https://hooks.example.com:99999/cb",
        "https://hooks.example.com/has space",
        "https://[fe80::1%25eth0]/cb",
        "not-a-url",
    ],
)
def test_ssrf_rejects_invalid_schemes_and_malformed_urls(admin_client: TestClient, bad_url: str) -> None:
    response = admin_client.post(
        "/api/v1/webhooks",
        json={"name": "Bad URL", "url": bad_url, "events": ["publish.success"]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 422, (bad_url, response.text)
    assert response.json()["error"]["code"] == "INVALID_WEBHOOK_URL"


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://localhost/hook",
        "https://LOCALHOST:8010/hook",
        "http://api.localhost/hook",
        "http://127.0.0.1/hook",
        "http://127.0.0.1./hook",
        "http://127.255.255.254:8080/hook",
        "http://127.1/hook",
        "http://2130706433/hook",
        "http://0x7f000001/hook",
        "http://0177.0.0.1/hook",
        "http://0.0.0.0/hook",
        "http://10.0.0.1/hook",
        "http://172.16.0.1/hook",
        "http://172.31.255.254/hook",
        "http://192.168.1.10/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/hook",
        "http://224.0.0.1/hook",
        "http://240.0.0.1/hook",
        "http://[::1]/hook",
        "http://[::]/hook",
        "http://[fc00::1]/hook",
        "http://[fd12:3456:789a::1]/hook",
        "http://[fe80::1]/hook",
        "http://[ff02::1]/hook",
        "http://[64:ff9b::169.254.169.254]/hook",
        "http://[::ffff:127.0.0.1]/hook",
        "http://[::ffff:169.254.169.254]/hook",
        "http://[::ffff:10.0.0.5]/hook",
        "http://[::ffff:100.64.0.1]/hook",
    ],
)
def test_ssrf_blocks_private_loopback_metadata_and_ipv6_literals(
    admin_client: TestClient, blocked_url: str
) -> None:
    response = admin_client.post(
        "/api/v1/webhooks",
        json={"name": "Blocked", "url": blocked_url, "events": ["publish.success"]},
        headers=csrf(admin_client),
    )
    assert response.status_code == 422, (blocked_url, response.text)
    assert response.json()["error"]["code"] == "WEBHOOK_URL_BLOCKED"


def test_ssrf_blocks_dns_resolving_to_private_mixed_or_failing(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = csrf(admin_client)
    # Mixed public + private DNS answer must be rejected
    monkeypatch.setattr(
        webhooks_net,
        "RESOLVER",
        lambda _h, _p: [PUBLIC_IP, ipaddress.ip_address("10.0.0.5")],
    )
    mixed = admin_client.post(
        "/api/v1/webhooks",
        json={"name": "Mixed", "url": HOOK_URL, "events": ["publish.success"]},
        headers=h,
    )
    assert mixed.status_code == 422
    assert mixed.json()["error"]["code"] == "WEBHOOK_URL_BLOCKED"

    # DNS resolution failure fails closed
    def failing_dns(_h: str, _p: int) -> list[webhooks_net.IPAddress]:
        raise socket.gaierror("NXDOMAIN")

    monkeypatch.setattr(webhooks_net, "RESOLVER", failing_dns)
    nx = admin_client.post(
        "/api/v1/webhooks",
        json={"name": "NX", "url": "https://nonexistent.invalid/hook", "events": ["publish.success"]},
        headers=h,
    )
    assert nx.status_code == 422
    assert nx.json()["error"]["code"] == "WEBHOOK_URL_BLOCKED"

    # PATCH also enforces SSRF on new URL, while missing ID returns 404 without DNS
    monkeypatch.setattr(webhooks_net, "RESOLVER", _public_resolver)
    wid = _create_webhook(admin_client)["webhook"]["id"]
    bad_patch = admin_client.patch(
        f"/api/v1/webhooks/{wid}",
        json={"url": "http://169.254.169.254/latest/meta-data/"},
        headers=h,
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["error"]["code"] == "WEBHOOK_URL_BLOCKED"

    dns_calls = 0

    def counting_dns(host: str, port: int) -> list[webhooks_net.IPAddress]:
        nonlocal dns_calls
        dns_calls += 1
        return [PUBLIC_IP]

    monkeypatch.setattr(webhooks_net, "RESOLVER", counting_dns)
    missing = admin_client.patch(
        f"/api/v1/webhooks/{uuid.uuid4()}",
        json={"url": HOOK_URL},
        headers=h,
    )
    assert missing.status_code == 404
    assert dns_calls == 0


def test_ssrf_blocks_dns_rebinding_at_delivery_time_without_retrying(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _create_webhook(admin_client, events=["publish.success"])
    wid = uuid.UUID(created["webhook"]["id"])

    with db.session() as session:
        webhook_service.emit_event(session, "publish.success", {"target_id": str(uuid.uuid4())})
        session.commit()

    # After creation, attacker flips DNS to cloud metadata IP
    monkeypatch.setattr(
        webhooks_net,
        "RESOLVER",
        lambda _h, _p: [ipaddress.ip_address("169.254.169.254")],
    )
    transport_calls = 0

    def never_called(
        _resolved: webhooks_net.ResolvedUrl, _headers: dict[str, str], _body: bytes, _timeout: float
    ) -> tuple[int, str]:
        nonlocal transport_calls
        transport_calls += 1
        return 200, "ok"

    monkeypatch.setattr(webhooks_net, "TRANSPORT", never_called)
    assert run_jobs(db) == 1
    assert transport_calls == 0

    # Recorded as failed delivery and job ends immediately in `failed` (not retried)
    with db.read_session() as session:
        job = session.scalars(select(Job).where(Job.type == "webhook.deliver")).one()
        assert job.state == "failed"
        assert job.attempts == 1
        delivery = session.scalars(select(WebhookDelivery).where(WebhookDelivery.webhook_id == wid)).one()
        assert delivery.success is False
        assert delivery.status_code is None
        assert delivery.error is not None and "WEBHOOK_URL_BLOCKED" in delivery.error


def test_http_transport_blocks_redirects_and_signs_real_tcp_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the real stdlib pinned-IP HTTP transport against a local test HTTP server."""
    received: list[dict[str, Any]] = []
    trap_hits = 0

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            nonlocal trap_hits
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/trap")
                self.end_headers()
                return
            if self.path == "/trap":
                trap_hits += 1
                self.send_response(200)
                self.end_headers()
                return
            received.append(
                {
                    "path": self.path,
                    "host": self.headers.get("Host"),
                    "event": self.headers.get("X-Banyan-Event"),
                    "delivery": self.headers.get("X-Banyan-Delivery"),
                    "timestamp": self.headers.get("X-Banyan-Timestamp"),
                    "signature": self.headers.get("X-Banyan-Signature"),
                    "body": raw_body,
                }
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"x" * 10000)  # larger than MAX_RESPONSE_BYTES

        def do_GET(self) -> None:
            nonlocal trap_hits
            trap_hits += 1
            self.send_response(200)
            self.end_headers()

        def log_message(self, _format: str, *_args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Real _http_transport connects to the pinned address while sending original Host header
        resolved_ok = webhooks_net.ResolvedUrl(
            url=f"http://hooks.example.test:{port}/ok",
            scheme="http",
            hostname="hooks.example.test",
            port=port,
            path="/ok",
            host_header=f"hooks.example.test:{port}",
            addresses=(ipaddress.ip_address("127.0.0.1"),),
        )
        secret = "whsec_real_tcp_test_secret_123456"
        delivery_id = str(uuid.uuid4())
        payload = {
            "id": delivery_id,
            "event": "webhook.test",
            "occurred_at": utcnow().isoformat(),
            "data": {},
        }
        monkeypatch.setattr(webhooks_net, "validate_url", lambda _url, resolver=None: resolved_ok)
        ok_result = webhooks_net.deliver_http(
            resolved_ok.url, secret=secret, event="webhook.test", delivery_id=delivery_id, payload=payload
        )
        assert ok_result.success is True
        assert ok_result.status_code == 200
        assert len(received) == 1
        req = received[0]
        assert req["host"] == f"hooks.example.test:{port}"
        assert req["event"] == "webhook.test"
        assert req["delivery"] == delivery_id
        assert webhooks_net.verify_signature(secret, req["timestamp"], req["body"], req["signature"])
        assert not webhooks_net.verify_signature(
            "wrong-secret", req["timestamp"], req["body"], req["signature"]
        )

        # 302 redirect MUST NOT be followed and MUST NOT hit /trap
        resolved_redir = webhooks_net.ResolvedUrl(
            url=f"http://hooks.example.test:{port}/redirect",
            scheme="http",
            hostname="hooks.example.test",
            port=port,
            path="/redirect",
            host_header=f"hooks.example.test:{port}",
            addresses=(ipaddress.ip_address("127.0.0.1"),),
        )
        monkeypatch.setattr(webhooks_net, "validate_url", lambda _url, resolver=None: resolved_redir)
        redir_result = webhooks_net.deliver_http(
            resolved_redir.url, secret=secret, event="webhook.test", delivery_id=delivery_id, payload=payload
        )
        assert redir_result.success is False
        assert redir_result.status_code == 302
        assert redir_result.retryable is False
        assert redir_result.error is not None and "Redirects are not followed" in redir_result.error
        assert trap_hits == 0
    finally:
        server.shutdown()
        server.server_close()


# --- HMAC-SHA256 verification & no DB lock held during HTTP -------------------------------------


def test_test_endpoint_signs_payload_and_holds_no_db_transaction_during_http(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _create_webhook(admin_client, name="Signer Check")
    wid = created["webhook"]["id"]
    secret = created["secret"]

    captured: list[tuple[webhooks_net.ResolvedUrl, dict[str, str], bytes]] = []

    def inspecting_transport(
        resolved: webhooks_net.ResolvedUrl, headers: dict[str, str], body: bytes, _timeout: float
    ) -> tuple[int, str]:
        # Prove no SQLite write lock (or outer DB transaction) is held across outbound HTTP:
        # opening a write session right here would fail/lock if the caller still held one.
        with db.session() as inner:
            inner.add(Job(type="probe.no_lock"))
            inner.commit()
        captured.append((resolved, headers, body))
        return 200, "accepted"

    monkeypatch.setattr(webhooks_net, "TRANSPORT", inspecting_transport)
    response = admin_client.post(f"/api/v1/webhooks/{wid}/test", headers=csrf(admin_client))
    assert response.status_code == 200, response.text
    delivery = response.json()
    assert delivery["success"] is True
    assert delivery["status_code"] == 200
    assert delivery["event"] == "webhook.test"
    assert len(captured) == 1

    resolved, headers, body = captured[0]
    assert resolved.addresses == (PUBLIC_IP,)
    assert headers["X-Banyan-Event"] == "webhook.test"
    assert headers["X-Banyan-Delivery"] == delivery["delivery_id"]
    ts = headers["X-Banyan-Timestamp"]
    expected_mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    assert headers["X-Banyan-Signature"] == f"sha256={expected_mac}"
    parsed = json.loads(body.decode("utf-8"))
    assert parsed["id"] == delivery["delivery_id"]
    assert parsed["event"] == "webhook.test"
    assert parsed["data"]["webhook_id"] == wid


# --- publish lifecycle event emission, async delivery, retries, history -------------------------


def test_publish_lifecycle_emits_webhook_events_and_delivers_asynchronously(
    admin_client: TestClient, db: Database, fake_api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One enabled hook for publish events, one disabled hook, one subscribed only to report.generated
    pub_hook = _create_webhook(
        admin_client,
        name="Publish Hook",
        events=["publish.ready", "publish.success", "publish.failed", "publish.unknown"],
    )
    pub_secret = pub_hook["secret"]
    pub_id = pub_hook["webhook"]["id"]
    disabled_hook = _create_webhook(admin_client, name="Disabled", enabled=False)
    other_hook = _create_webhook(admin_client, name="Reports Only", events=["report.generated"])

    sent: list[dict[str, Any]] = []

    def recording_transport(
        _resolved: webhooks_net.ResolvedUrl, headers: dict[str, str], body: bytes, _timeout: float
    ) -> tuple[int, str]:
        # Verify HMAC signature on every single worker delivery
        assert webhooks_net.verify_signature(
            pub_secret, headers["X-Banyan-Timestamp"], body, headers["X-Banyan-Signature"]
        )
        sent.append({"headers": dict(headers), "payload": json.loads(body.decode("utf-8"))})
        return 200, "ok"

    monkeypatch.setattr(webhooks_net, "TRANSPORT", recording_transport)

    # 1. Manual channel: dispatch -> awaiting_manual (publish.ready), manual-done -> publish.success
    account(admin_client, "x", "@ops_x")
    secret_body_text = "CONFIDENTIAL_DRAFT_BODY_MUST_NOT_LEAK_TO_WEBHOOK"
    cid = approved_content(admin_client, "x", body=secret_body_text)
    h = csrf(admin_client)
    job = admin_client.post(
        "/api/v1/publish-jobs",
        json={"content_id": cid, "targets": [{"platform": "x"}]},
        headers={**h, "Idempotency-Key": "wh-manual-1"},
    ).json()
    tid = job["targets"][0]["id"]
    assert run_jobs(db) >= 2  # publish.dispatch + webhook.deliver

    assert [s["payload"]["event"] for s in sent] == ["publish.ready"]
    assert sent[0]["payload"]["data"]["state"] == "awaiting_manual"
    assert sent[0]["payload"]["data"]["target_id"] == tid
    assert secret_body_text not in json.dumps(sent[0]["payload"])

    done = admin_client.post(
        f"/api/v1/publish-targets/{tid}/manual-done",
        json={"post_url": "https://x.com/ops_x/status/101"},
        headers=h,
    )
    assert done.status_code == 200
    assert run_jobs(db) == 1
    assert [s["payload"]["event"] for s in sent] == ["publish.ready", "publish.success"]
    assert sent[1]["payload"]["data"]["post_url"] == "https://x.com/ops_x/status/101"

    # 2. FakeApi channel: ready -> submit failed -> retry -> ready -> submit unknown
    with db.session() as session:
        x_account_id = session.scalar(
            select(PublishTarget.account_id).where(PublishTarget.id == uuid.UUID(tid))
        )
        assert x_account_id is not None
        api_ch = Channel(name="Fake API", kind="api", is_shared=True, enabled=True)
        session.add(api_ch)
        session.flush()
        session.add(AccountChannel(account_id=x_account_id, channel_id=api_ch.id, is_default_publish=True))
        session.commit()

    cid2 = approved_content(admin_client, "x", body="Second post for API failure + unknown")
    job2 = admin_client.post(
        "/api/v1/publish-jobs",
        json={"content_id": cid2, "targets": [{"platform": "x"}]},
        headers={**h, "Idempotency-Key": "wh-api-1"},
    ).json()
    tid2 = job2["targets"][0]["id"]
    run_jobs(db)
    assert sent[-1]["payload"]["event"] == "publish.ready"
    assert sent[-1]["payload"]["data"]["state"] == "ready"

    fake_api.mode = "failed"
    assert admin_client.post(f"/api/v1/publish-targets/{tid2}/confirm", headers=h).status_code == 200
    run_jobs(db)
    assert sent[-1]["payload"]["event"] == "publish.failed"
    assert sent[-1]["payload"]["data"]["error_code"] == "CHANNEL_REFUSED"

    # Retry -> ready -> unknown
    assert admin_client.post(f"/api/v1/publish-targets/{tid2}/retry", headers=h).status_code == 200
    run_jobs(db)
    assert sent[-1]["payload"]["event"] == "publish.ready"

    fake_api.mode = "unknown"
    assert admin_client.post(f"/api/v1/publish-targets/{tid2}/confirm", headers=h).status_code == 200
    run_jobs(db)
    assert sent[-1]["payload"]["event"] == "publish.unknown"
    assert sent[-1]["payload"]["data"]["error_code"] == "OUTCOME_UNKNOWN"

    # Disabled and unsubscribed webhooks received ZERO deliveries
    assert (
        admin_client.get(f"/api/v1/webhooks/{disabled_hook['webhook']['id']}/deliveries").json()["total"] == 0
    )
    assert admin_client.get(f"/api/v1/webhooks/{other_hook['webhook']['id']}/deliveries").json()["total"] == 0

    # Delivery history pagination & filtering on pub_hook
    all_deliv = admin_client.get(f"/api/v1/webhooks/{pub_id}/deliveries?limit=2&offset=0").json()
    assert all_deliv["total"] == 6
    assert len(all_deliv["items"]) == 2
    only_failed = admin_client.get(f"/api/v1/webhooks/{pub_id}/deliveries?event=publish.failed").json()
    assert only_failed["total"] == 1
    assert only_failed["items"][0]["event"] == "publish.failed"


def test_webhook_retries_with_backoff_stable_delivery_id_and_dead_limit(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _create_webhook(admin_client, name="Flaky Receiver", events=["publish.success"])
    wid = uuid.UUID(created["webhook"]["id"])

    # Emit one event; fail twice (500, timeout), succeed on attempt 3
    with db.session() as session:
        [delivery_id] = webhook_service.emit_event(session, "publish.success", {"target_id": "t1"})
        session.commit()

    calls = 0
    seen_delivery_headers: list[str] = []

    def flaky_transport(
        _resolved: webhooks_net.ResolvedUrl, headers: dict[str, str], _body: bytes, _timeout: float
    ) -> tuple[int, str]:
        nonlocal calls
        calls += 1
        seen_delivery_headers.append(headers["X-Banyan-Delivery"])
        if calls == 1:
            return 500, "upstream error"
        if calls == 2:
            raise TimeoutError("timed out")
        return 200, "recovered"

    monkeypatch.setattr(webhooks_net, "TRANSPORT", flaky_transport)
    worker = Worker(db, worker_id="test-wh")

    # Attempt 1 -> 500 -> requeued with ~30s backoff
    assert asyncio.run(worker.run_once()) is True
    with db.session() as session:
        job = session.scalars(select(Job).where(Job.type == "webhook.deliver")).one()
        assert job.state == "queued" and job.attempts == 1
        delay1 = (job.run_after - utcnow()).total_seconds()
        assert 15 <= delay1 <= 35
        job.run_after = utcnow() - timedelta(seconds=1)
        session.commit()

    # Attempt 2 -> timeout -> requeued with ~60s backoff
    assert asyncio.run(worker.run_once()) is True
    with db.session() as session:
        job = session.scalars(select(Job).where(Job.type == "webhook.deliver")).one()
        assert job.state == "queued" and job.attempts == 2
        delay2 = (job.run_after - utcnow()).total_seconds()
        assert 45 <= delay2 <= 65
        job.run_after = utcnow() - timedelta(seconds=1)
        session.commit()

    # Attempt 3 -> 200 -> done
    assert asyncio.run(worker.run_once()) is True
    with db.read_session() as session:
        job = session.scalars(select(Job).where(Job.type == "webhook.deliver")).one()
        assert job.state == "done" and job.attempts == 3

    # Stable X-Banyan-Delivery across all retries, 3 delivery rows recorded
    assert seen_delivery_headers == [str(delivery_id)] * 3
    page = admin_client.get(f"/api/v1/webhooks/{wid}/deliveries").json()
    assert page["total"] == 3
    assert sorted(item["attempt"] for item in page["items"]) == [1, 2, 3]
    assert admin_client.get(f"/api/v1/webhooks/{wid}/deliveries?success=true").json()["total"] == 1
    assert admin_client.get(f"/api/v1/webhooks/{wid}/deliveries?success=false").json()["total"] == 2

    # Now exhaust all 6 attempts (1 initial + 5 retries) -> job ends dead
    monkeypatch.setattr(webhooks_net, "TRANSPORT", lambda _r, _h, _b, _t: (503, "down"))
    with db.session() as session:
        webhook_service.emit_event(session, "publish.success", {"target_id": "t2"})
        session.commit()

    for attempt_no in range(1, 7):
        assert asyncio.run(worker.run_once()) is True
        if attempt_no < 6:
            with db.session() as session:
                session.execute(
                    update(Job)
                    .where(Job.type == "webhook.deliver", Job.state == "queued")
                    .values(run_after=utcnow() - timedelta(seconds=1))
                )
                session.commit()

    with db.read_session() as session:
        dead_jobs = list(
            session.scalars(select(Job).where(Job.type == "webhook.deliver", Job.state == "dead"))
        )
        assert len(dead_jobs) == 1
        assert dead_jobs[0].attempts == 6


def test_disabled_webhook_skips_queued_delivery(
    admin_client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _create_webhook(admin_client, name="Disable Mid-Flight", events=["publish.success"])
    wid = created["webhook"]["id"]
    with db.session() as session:
        webhook_service.emit_event(session, "publish.success", {"target_id": "t-skip"})
        session.commit()

    # Disable before worker runs
    assert (
        admin_client.patch(
            f"/api/v1/webhooks/{wid}", json={"enabled": False}, headers=csrf(admin_client)
        ).status_code
        == 200
    )
    called = 0

    def counting_transport(
        _r: webhooks_net.ResolvedUrl, _h: dict[str, str], _b: bytes, _t: float
    ) -> tuple[int, str]:
        nonlocal called
        called += 1
        return 200, "ok"

    monkeypatch.setattr(webhooks_net, "TRANSPORT", counting_transport)
    assert run_jobs(db) == 1
    assert called == 0
    assert admin_client.get(f"/api/v1/webhooks/{wid}/deliveries").json()["total"] == 0


# --- worker idle discipline & flow registration -------------------------------------------------


def test_webhook_job_registered_and_worker_idle_takes_zero_sqlite_write_locks(
    admin_client: TestClient, db: Database
) -> None:
    """``webhook.deliver`` is registered by ``flows`` (and ``demo``); idle worker checks with
    webhooks configured and future retries queued never take a SQLite write lock (docs/13 §1.1)."""
    assert "webhook.deliver" in jobs.REGISTRY
    assert hasattr(flows, "webhooks") and hasattr(demo, "flows")

    _create_webhook(admin_client, name="Idle Check")
    future = utcnow() + timedelta(hours=1)
    with db.session() as session:
        jobs.enqueue(
            session,
            "webhook.deliver",
            {
                "webhook_id": str(uuid.uuid4()),
                "delivery_id": str(uuid.uuid4()),
                "event": "publish.success",
                "payload": {},
            },
            run_after=future,
        )
        session.commit()

    write_begins = 0

    def count_begin(_conn: Any) -> None:
        nonlocal write_begins
        write_begins += 1

    event.listen(db.engine, "begin", count_begin)
    try:
        assert queue.claim(db, "idle-worker") is None
        assert queue.recover_stale(db, timedelta(minutes=10)) == []
        due = queue.next_due(db)
        assert due is not None and due >= future - timedelta(seconds=1)
        asyncio.run(Worker(db).run_ticks())
    finally:
        event.remove(db.engine, "begin", count_begin)

    if db.dialect == "sqlite":
        assert write_begins == 0
