"""Desktop mode: the launch secret, the local user, API tokens, and nothing else (docs/13 §4.1)."""

import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from banyan import desktop
from banyan.config import Settings
from banyan.db.base import Database
from banyan.main import create_app
from banyan.models import AuditLog, User, UserSession
from banyan.services import identity

BASE = "http://127.0.0.1:8010"
SECRET = "k3y-from-the-shell-0123456789abcdefABCDEF"
WINDOW = {"X-Banyan-Desktop-Secret": SECRET}


def _app(db: Database, tmp_path: Path, **settings: Any) -> FastAPI:
    values: dict[str, Any] = {"desktop_secret": SECRET, **settings}
    return create_app(Settings(run_worker=False, data_dir=tmp_path, desktop=True, **values), db)


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(_app(db, tmp_path), base_url=BASE) as c:
        yield c


def _sessions(db: Database) -> int:
    with db.read_session() as session:
        return session.scalar(select(func.count()).select_from(UserSession)) or 0


def _csrf(client: TestClient) -> dict[str, str]:
    return {**WINDOW, "X-CSRF-Token": client.cookies["banyan_csrf"]}


def _token(client: TestClient) -> str:
    client.get("/api/v1/auth/me", headers=WINDOW)
    response = client.post(
        "/api/v1/api-tokens", json={"name": "agent", "scopes": ["read"]}, headers=_csrf(client)
    )
    assert response.status_code == 201, response.text
    secret: str = response.json()["secret"]
    return secret


# --- starting --------------------------------------------------------------------------------------


@pytest.mark.parametrize("secret", [None, "", "too-short"])
def test_refuses_to_start_without_a_usable_secret(db: Database, tmp_path: Path, secret: str | None) -> None:
    with pytest.raises(RuntimeError, match="BANYAN_DESKTOP_SECRET"):
        _app(db, tmp_path, desktop_secret=secret)


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "banyan.example.com"])
def test_refuses_to_listen_beyond_loopback(db: Database, tmp_path: Path, host: str) -> None:
    with pytest.raises(RuntimeError, match="loopback"):
        _app(db, tmp_path, host=host)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "[::1]", "localhost"])
def test_loopback_hosts_are_fine(db: Database, tmp_path: Path, host: str) -> None:
    _app(db, tmp_path, host=host)


def test_the_local_admin_is_created_on_the_first_start_only(db: Database, tmp_path: Path) -> None:
    for _ in range(2):
        with TestClient(_app(db, tmp_path), base_url=BASE) as client:
            state = client.get("/api/v1/auth/setup", headers=WINDOW).json()
            assert state == {"needed": False, "signup_mode": "closed", "desktop": True}
            assert not client.app.state.setup_gate.open  # type: ignore[attr-defined]
    with db.read_session() as session:
        users = session.scalars(select(User)).all()
        created = session.scalars(select(AuditLog).where(AuditLog.action == "user.created")).all()
    assert [(u.username, u.role, u.status) for u in users] == [("admin", "admin", "active")]
    assert [row.meta["via"] for row in created] == ["desktop"]


def test_sign_up_is_closed(client: TestClient) -> None:
    body = {
        "username": "eve",
        "email": "eve@example.com",
        "password": "a-long-password",
        "display_name": "Eve",
    }
    response = client.post("/api/v1/auth/signup", json=body, headers=WINDOW)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "SIGNUP_CLOSED"


# --- the gate ----------------------------------------------------------------------------------------


def test_health_stays_public(client: TestClient) -> None:
    assert client.get("/api/v1/health").status_code == 200


@pytest.mark.parametrize(
    "path", ["/api/v1/auth/me", "/api/v1/auth/setup", "/", "/contents", "/api/docs", "/nope"]
)
@pytest.mark.parametrize(
    "headers", [{}, {"X-Banyan-Desktop-Secret": "wrong"}, {"Authorization": "Bearer nope"}]
)
def test_everything_else_needs_the_secret_or_a_token(
    client: TestClient, path: str, headers: dict[str, str]
) -> None:
    response = client.get(path, headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_the_window_is_signed_in_as_the_local_admin(client: TestClient, db: Database) -> None:
    response = client.get("/api/v1/auth/me", headers=WINDOW)
    assert response.status_code == 200
    me = response.json()
    assert me["user"]["username"] == "admin"
    assert me["actor"]["kind"] == "human"
    session_cookie = next(
        c for c in response.headers.get_list("set-cookie") if c.startswith("banyan_session=")
    )
    assert "HttpOnly" in session_cookie
    # Later requests reuse the cookie instead of starting more sessions.
    for _ in range(3):
        assert client.get("/api/v1/auth/me", headers=WINDOW).status_code == 200
    assert _sessions(db) == 1
    with db.read_session() as session:
        logins = session.scalars(select(AuditLog).where(AuditLog.action == "auth.login")).all()
    assert [row.meta["via"] for row in logins] == ["desktop"]


def test_the_shells_own_requests_share_the_windows_session(client: TestClient, db: Database) -> None:
    # A session from an earlier launch, still in the window's cookie jar.
    with db.session() as session:
        admin = session.scalars(select(User)).one()
        token, _ = identity.start_session(session, admin, days=30, user_agent=None)
        session.commit()
    client.cookies.set("banyan_session", token)
    assert client.get("/api/v1/auth/me", headers=WINDOW).status_code == 200
    # The tray's polling sends the secret and no cookie: it gets the same session, not a new one.
    client.cookies.clear()
    response = client.get("/api/v1/auth/me", headers=WINDOW)
    assert response.status_code == 200
    assert client.cookies["banyan_session"] == token
    assert _sessions(db) == 1


def test_the_cookie_alone_is_not_enough(client: TestClient) -> None:
    assert client.get("/api/v1/auth/me", headers=WINDOW).status_code == 200
    assert "banyan_session" in client.cookies
    assert client.get("/api/v1/auth/me").status_code == 401


def test_the_window_still_needs_the_csrf_token(client: TestClient) -> None:
    client.get("/api/v1/auth/me", headers=WINDOW)
    body = {"name": "agent", "scopes": ["read"]}
    refused = client.post("/api/v1/api-tokens", json=body, headers=WINDOW)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "CSRF_FAILED"
    assert client.post("/api/v1/api-tokens", json=body, headers=_csrf(client)).status_code == 201


def test_api_tokens_work_without_the_secret(client: TestClient) -> None:
    secret = _token(client)
    client.cookies.clear()
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {secret}"})
    assert me.status_code == 200
    assert me.json()["actor"]["kind"] == "token"
    # A token is a token, not the window: it cannot mint another one.
    minted = client.post(
        "/api/v1/api-tokens",
        json={"name": "x", "scopes": ["read"]},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert minted.status_code == 403


def test_revoked_tokens_stop_at_the_gate(client: TestClient) -> None:
    secret = _token(client)
    token_id = client.get("/api/v1/api-tokens", headers=WINDOW).json()[0]["id"]
    assert client.delete(f"/api/v1/api-tokens/{token_id}", headers=_csrf(client)).status_code == 200
    client.cookies.clear()
    response = client.get("/", headers={"Authorization": f"Bearer {secret}"})
    assert response.status_code == 401


def test_the_extension_api_is_left_to_its_own_routes(client: TestClient) -> None:
    # Pairing sends only the one-time code in its body; the route judges it, not the gate.
    paired = client.post("/api/v1/extension/pair", json={"code": "WRONG-CODE", "version": "1.0.0"})
    assert paired.status_code == 400
    assert paired.json()["error"]["code"] == "INVALID_PAIRING_CODE"
    # The rest need the extension's credential, which is not an API token: still the route's call.
    tasks = client.get("/api/v1/extension/tasks", headers={"Authorization": "Bearer banyan_ext_x"})
    assert tasks.status_code == 401
    assert "desktop mode" not in tasks.text
    # Only that prefix: an unknown Bearer elsewhere stays at the gate.
    other = client.get("/api/v1/extensions", headers={"Authorization": "Bearer banyan_ext_x"})
    assert "desktop mode" in other.text


def test_a_stale_cookie_is_replaced(
    client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desktop, "RECHECK_AFTER", 0.0)
    assert client.get("/api/v1/auth/me", headers=WINDOW).status_code == 200
    old = client.cookies["banyan_session"]
    with db.session() as session:
        session.execute(delete(UserSession))
        session.commit()
    response = client.get("/api/v1/auth/me", headers=WINDOW)
    assert response.status_code == 200
    assert client.cookies["banyan_session"] != old
    assert _sessions(db) == 1


def test_after_signing_out_the_window_gets_a_new_session(client: TestClient, db: Database) -> None:
    client.get("/api/v1/auth/me", headers=WINDOW)
    assert client.post("/api/v1/auth/logout", headers=_csrf(client)).status_code == 204
    assert "banyan_session" not in client.cookies
    assert client.get("/api/v1/auth/me", headers=WINDOW).status_code == 200
    assert _sessions(db) == 1


@pytest.mark.parametrize(
    ("site", "status"), [("same-origin", 200), ("none", 200), ("cross-site", 401), ("same-site", 401)]
)
def test_the_secret_only_counts_for_the_windows_own_requests(
    client: TestClient, site: str, status: int
) -> None:
    # The shell adds the secret to every request the window makes to the sidecar, including any a
    # foreign frame inside the window might make; those are never same-origin.
    response = client.get("/api/v1/auth/me", headers={**WINDOW, "Sec-Fetch-Site": site})
    assert response.status_code == status


def test_host_and_origin_are_still_checked(client: TestClient) -> None:
    wrong_host = client.get("/api/v1/auth/me", headers={**WINDOW, "Host": "evil.example"})
    assert wrong_host.status_code == 400
    client.get("/api/v1/auth/me", headers=WINDOW)
    cross = client.post(
        "/api/v1/api-tokens",
        json={"name": "x", "scopes": ["read"]},
        headers={**_csrf(client), "Origin": "https://evil.example"},
    )
    assert cross.status_code == 403
    assert cross.json()["error"]["code"] == "CROSS_ORIGIN"


# --- living and dying with the shell ---------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="os.pipe() file objects behave differently on Windows")
def test_the_sidecar_stops_when_the_shell_goes_away(monkeypatch: pytest.MonkeyPatch) -> None:
    read_end, write_end = os.pipe()
    with os.fdopen(read_end, "r") as stdin:
        monkeypatch.setattr(sys, "stdin", stdin)
        stopped = threading.Event()
        desktop.exit_with_parent(stopped.set, force_after=None)
        os.write(write_end, b"still here")
        assert not stopped.wait(0.2)
        os.close(write_end)
        assert stopped.wait(5)
