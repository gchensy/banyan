"""Setup, sign-in, sessions and CSRF, API tokens, users and the audit trail — on both databases."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from banyan.config import Settings
from banyan.db.base import Database
from banyan.main import create_app
from banyan.models import AuditLog, User, UserSession
from banyan.services import identity

PASSWORD = "correct-horse-battery"
BASE = "http://127.0.0.1:8010"


def _client(db: Database, tmp_path: Path, **settings: Any) -> TestClient:
    app = create_app(Settings(run_worker=False, data_dir=tmp_path, **settings), db)
    return TestClient(app, base_url=BASE)


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    with _client(db, tmp_path) as c:
        yield c


def add_user(db: Database, username: str, role: str = "member", status: str = "active") -> User:
    with db.session() as session:
        user = identity.create_user(
            session,
            username=username,
            email=f"{username}@example.com",
            password=PASSWORD,
            display_name=username.title(),
            role=role,
            status=status,
        )
        session.commit()
        return user


def login(client: TestClient, username: str, password: str = PASSWORD) -> None:
    response = client.post("/api/v1/auth/login", json={"login": username, "password": password})
    assert response.status_code == 200, response.text


def csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["banyan_csrf"]}


def make_token(client: TestClient, scopes: list[str], **extra: Any) -> str:
    response = client.post(
        "/api/v1/api-tokens", json={"name": "agent", "scopes": scopes, **extra}, headers=csrf(client)
    )
    assert response.status_code == 201, response.text
    secret: str = response.json()["secret"]
    return secret


def bearer(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def actions(db: Database) -> list[str]:
    with db.read_session() as session:
        return list(session.scalars(select(AuditLog.action).order_by(AuditLog.created_at, AuditLog.id)))


# --- first-run setup ---------------------------------------------------------------------------


def test_setup_creates_the_first_admin_once(client: TestClient, db: Database) -> None:
    assert client.get("/api/v1/auth/setup").json() == {"needed": True, "signup_mode": "approval"}
    gate = client.app.state.setup_gate  # type: ignore[attr-defined]
    code = gate.arm()  # the code printed to the log at start-up
    body = {"username": "Ada", "email": "ada@example.com", "password": PASSWORD}

    wrong = client.post("/api/v1/auth/setup", json={**body, "code": "AAAA-BBBB-CCCC"})
    assert wrong.status_code == 403
    assert wrong.json()["error"]["code"] == "INVALID_SETUP_CODE"

    ok = client.post("/api/v1/auth/setup", json={**body, "code": code.lower()})
    assert ok.status_code == 201
    assert ok.json()["role"] == "admin" and ok.json()["username"] == "ada"
    assert client.get("/api/v1/auth/me").json()["user"]["username"] == "ada"  # signed in

    again = client.post("/api/v1/auth/setup", json={**body, "username": "eve", "code": code})
    assert again.status_code == 409
    assert client.get("/api/v1/auth/setup").json()["needed"] is False
    assert "auth.setup" in actions(db)


def test_no_setup_code_when_users_exist(db: Database, tmp_path: Path) -> None:
    add_user(db, "ada", role="admin")
    with _client(db, tmp_path) as client:
        assert client.get("/api/v1/auth/setup").json()["needed"] is False


# --- sign-in, sessions, CSRF, Origin -------------------------------------------------------------


def test_login_me_and_logout(client: TestClient, db: Database) -> None:
    add_user(db, "ada", role="admin")
    assert client.get("/api/v1/auth/me").status_code == 401
    login(client, "ADA@example.com")  # username or email, any case
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["username"] == "ada"
    assert me["actor"] == {"kind": "human", "scopes": ["admin", "publish", "read", "write"], "via": "ui"}

    refused = client.post("/api/v1/auth/logout")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "CSRF_FAILED"
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "0" * 64}).status_code == 403
    assert client.post("/api/v1/auth/logout", headers=csrf(client)).status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401
    assert actions(db)[-1] == "auth.login"


def test_wrong_passwords_are_throttled(client: TestClient, db: Database) -> None:
    add_user(db, "ada")
    for _ in range(10):
        response = client.post("/api/v1/auth/login", json={"login": "ada", "password": "nope-nope-nope"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"
    throttled = client.post("/api/v1/auth/login", json={"login": "ada", "password": PASSWORD})
    assert throttled.status_code == 429
    assert "auth.login_failed" in actions(db)


def test_unknown_users_and_pending_or_disabled_accounts_cannot_sign_in(
    client: TestClient, db: Database
) -> None:
    add_user(db, "pat", status="pending")
    add_user(db, "dan", status="disabled")
    cases = {"nobody": "INVALID_CREDENTIALS", "pat": "ACCOUNT_PENDING", "dan": "ACCOUNT_DISABLED"}
    for name, code in cases.items():
        response = client.post("/api/v1/auth/login", json={"login": name, "password": PASSWORD})
        assert response.json()["error"]["code"] == code


def test_expired_sessions_are_rejected(client: TestClient, db: Database) -> None:
    add_user(db, "ada")
    login(client, "ada")
    with db.session() as session:
        session.execute(update(UserSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        session.commit()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_cross_origin_posts_are_refused_before_routing(client: TestClient, db: Database) -> None:
    add_user(db, "ada")
    body = {"login": "ada", "password": PASSWORD}
    evil = client.post("/api/v1/auth/login", json=body, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403 and evil.json()["error"]["code"] == "CROSS_ORIGIN"
    assert client.post("/api/v1/auth/login", json=body, headers={"Origin": "null"}).status_code == 403
    # The dev server on :3010 proxies to :8010: same host, other port, allowed.
    dev = client.post("/api/v1/auth/login", json=body, headers={"Origin": "http://127.0.0.1:3010"})
    assert dev.status_code == 200


def test_changing_the_password_signs_out_other_sessions(db: Database, tmp_path: Path) -> None:
    add_user(db, "ada")
    with _client(db, tmp_path) as laptop, _client(db, tmp_path) as phone:
        login(laptop, "ada")
        login(phone, "ada")
        wrong = laptop.post(
            "/api/v1/auth/password",
            json={"current_password": "not-it-at-all", "new_password": "another-long-one"},
            headers=csrf(laptop),
        )
        assert wrong.status_code == 400
        ok = laptop.post(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": "another-long-one"},
            headers=csrf(laptop),
        )
        assert ok.status_code == 204
        assert laptop.get("/api/v1/auth/me").status_code == 200
        assert phone.get("/api/v1/auth/me").status_code == 401
        login(phone, "ada", "another-long-one")


# --- sign-up -------------------------------------------------------------------------------------


def test_signup_in_approval_mode_waits_for_an_admin(client: TestClient, db: Database) -> None:
    add_user(db, "ada", role="admin")
    body = {"username": "newbie", "email": "newbie@example.com", "password": PASSWORD}
    created = client.post("/api/v1/auth/signup", json=body)
    assert created.status_code == 201 and created.json()["requires_approval"] is True
    duplicate = client.post("/api/v1/auth/signup", json={**body, "email": "other@example.com"})
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "USERNAME_TAKEN"

    pending = client.post("/api/v1/auth/login", json={"login": "newbie", "password": PASSWORD})
    assert pending.json()["error"]["code"] == "ACCOUNT_PENDING"
    login(client, "ada")
    user_id = created.json()["user"]["id"]
    approved = client.patch(f"/api/v1/users/{user_id}", json={"status": "active"}, headers=csrf(client))
    assert approved.status_code == 200 and approved.json()["status"] == "active"


@pytest.mark.parametrize(
    ("mode", "seeded", "status", "code"),
    [("closed", True, 403, "SIGNUP_CLOSED"), ("open", False, 409, "SETUP_REQUIRED")],
)
def test_signup_refusals(
    db: Database, tmp_path: Path, mode: str, seeded: bool, status: int, code: str
) -> None:
    if seeded:
        add_user(db, "ada", role="admin")
    with _client(db, tmp_path, signup_mode=mode) as client:
        response = client.post(
            "/api/v1/auth/signup", json={"username": "x-user", "email": "x@example.com", "password": PASSWORD}
        )
    assert response.status_code == status and response.json()["error"]["code"] == code


# --- users ---------------------------------------------------------------------------------------


def test_admins_manage_users_and_members_cannot(client: TestClient, db: Database) -> None:
    add_user(db, "ada", role="admin")
    member = add_user(db, "mel")
    login(client, "mel")
    assert client.get("/api/v1/users").status_code == 403
    login(client, "ada")
    listed = client.get("/api/v1/users").json()
    assert listed["total"] == 2 and {u["username"] for u in listed["items"]} == {"ada", "mel"}
    created = client.post(
        "/api/v1/users",
        json={"username": "bob", "email": "bob@example.com", "password": PASSWORD},
        headers=csrf(client),
    )
    assert created.status_code == 201 and created.json()["role"] == "member"
    promoted = client.patch(f"/api/v1/users/{member.id}", json={"role": "admin"}, headers=csrf(client))
    assert promoted.json()["role"] == "admin"
    assert {"user.created", "user.updated"} <= set(actions(db))


def test_the_last_active_admin_cannot_be_removed(client: TestClient, db: Database) -> None:
    ada = add_user(db, "ada", role="admin")
    login(client, "ada")
    for change in ({"role": "member"}, {"status": "disabled"}):
        response = client.patch(f"/api/v1/users/{ada.id}", json=change, headers=csrf(client))
        assert response.status_code == 409 and response.json()["error"]["code"] == "LAST_ADMIN"


def test_disabling_a_user_ends_their_sessions_and_tokens(db: Database, tmp_path: Path) -> None:
    add_user(db, "ada", role="admin")
    mel = add_user(db, "mel")
    with _client(db, tmp_path) as admin, _client(db, tmp_path) as member:
        login(admin, "ada")
        login(member, "mel")
        secret = make_token(member, ["read"])
        disabled = admin.patch(f"/api/v1/users/{mel.id}", json={"status": "disabled"}, headers=csrf(admin))
        assert disabled.status_code == 200
        assert member.get("/api/v1/auth/me").status_code == 401
        assert admin.get("/api/v1/auth/me", headers=bearer(secret)).status_code == 401


# --- API tokens ----------------------------------------------------------------------------------


def test_tokens_authenticate_and_are_bounded_by_scope(client: TestClient, db: Database) -> None:
    add_user(db, "ada", role="admin")
    login(client, "ada")
    secret = make_token(client, ["read", "write"])
    assert secret.startswith("banyan_")
    client.cookies.clear()
    me = client.get("/api/v1/auth/me", headers=bearer(secret)).json()
    assert me["actor"] == {"kind": "token", "scopes": ["read", "write"], "via": "api"}
    assert client.get("/api/v1/users", headers=bearer(secret)).status_code == 403  # no admin scope
    assert client.get("/api/v1/auth/me", headers=bearer("banyan_wrong")).status_code == 401
    assert "token.created" in actions(db)


def test_a_member_cannot_mint_admin_scope(client: TestClient, db: Database) -> None:
    add_user(db, "mel")
    login(client, "mel")
    response = client.post(
        "/api/v1/api-tokens", json={"name": "x", "scopes": ["read", "admin"]}, headers=csrf(client)
    )
    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_SCOPES"


def test_token_scopes_shrink_with_the_owners_role(db: Database, tmp_path: Path) -> None:
    add_user(db, "ada", role="admin")
    bob = add_user(db, "bob", role="admin")
    with _client(db, tmp_path) as client:
        login(client, "bob")
        secret = make_token(client, ["read", "admin"])
        assert client.get("/api/v1/users", headers=bearer(secret)).status_code == 200
        login(client, "ada")
        client.patch(f"/api/v1/users/{bob.id}", json={"role": "member"}, headers=csrf(client))
        client.cookies.clear()
        me = client.get("/api/v1/auth/me", headers=bearer(secret)).json()
        assert me["actor"]["scopes"] == ["read"]
        assert client.get("/api/v1/users", headers=bearer(secret)).status_code == 403


def test_tokens_cannot_manage_tokens(client: TestClient, db: Database) -> None:
    add_user(db, "ada", role="admin")
    login(client, "ada")
    secret = make_token(client, ["read", "write", "publish", "admin"])
    token_id = client.get("/api/v1/api-tokens").json()[0]["id"]
    client.cookies.clear()
    attempts = [
        client.get("/api/v1/api-tokens", headers=bearer(secret)),
        client.post("/api/v1/api-tokens", json={"name": "x", "scopes": ["read"]}, headers=bearer(secret)),
        client.patch(
            f"/api/v1/api-tokens/{token_id}", json={"allow_agent_submit": True}, headers=bearer(secret)
        ),
        client.delete(f"/api/v1/api-tokens/{token_id}", headers=bearer(secret)),
    ]
    for response in attempts:
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "HUMAN_ONLY"


def test_people_toggle_agent_submit_and_revoke(client: TestClient, db: Database) -> None:
    add_user(db, "ada", role="admin")
    login(client, "ada")
    secret = make_token(client, ["read", "publish"])
    token_id = client.get("/api/v1/api-tokens").json()[0]["id"]
    turned_on = client.patch(
        f"/api/v1/api-tokens/{token_id}", json={"allow_agent_submit": True}, headers=csrf(client)
    )
    assert turned_on.json()["allow_agent_submit"] is True
    revoked = client.delete(f"/api/v1/api-tokens/{token_id}", headers=csrf(client))
    assert revoked.json()["revoked_at"] is not None
    assert client.get("/api/v1/auth/me", headers=bearer(secret)).status_code == 401
    assert {"token.updated", "token.revoked"} <= set(actions(db))


def test_people_cannot_touch_each_others_tokens(db: Database, tmp_path: Path) -> None:
    add_user(db, "mel")
    add_user(db, "sam")
    with _client(db, tmp_path) as mel, _client(db, tmp_path) as sam:
        login(mel, "mel")
        login(sam, "sam")
        make_token(mel, ["read"])
        token_id = mel.get("/api/v1/api-tokens").json()[0]["id"]
        assert sam.get("/api/v1/api-tokens").json() == []
        assert sam.delete(f"/api/v1/api-tokens/{token_id}", headers=csrf(sam)).status_code == 404


def test_expired_tokens_stop_working(client: TestClient, db: Database) -> None:
    add_user(db, "ada")
    login(client, "ada")
    soon = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    secret = make_token(client, ["read"], expires_at=soon)
    assert client.get("/api/v1/auth/me", headers=bearer(secret)).status_code == 200
    past = client.post(
        "/api/v1/api-tokens",
        json={"name": "old", "scopes": ["read"], "expires_at": "2020-01-01T00:00:00Z"},
        headers=csrf(client),
    )
    assert past.status_code == 422


# --- audit ---------------------------------------------------------------------------------------


def test_admins_read_the_audit_trail(client: TestClient, db: Database) -> None:
    ada = add_user(db, "ada", role="admin")
    login(client, "ada")
    make_token(client, ["read"])
    page = client.get("/api/v1/audit-logs", params={"action": "token.created"}).json()
    assert page["total"] == 1
    entry = page["items"][0]
    assert entry["actor_type"] == "user" and entry["actor_id"] == str(ada.id)
    assert entry["meta"]["scopes"] == ["read"]
    add_user(db, "mel")
    login(client, "mel")
    assert client.get("/api/v1/audit-logs").status_code == 403


# --- review fixes --------------------------------------------------------------------------------


def test_spraying_many_accounts_from_one_address_is_throttled(client: TestClient, db: Database) -> None:
    add_user(db, "ada")
    for n in range(30):
        response = client.post("/api/v1/auth/login", json={"login": f"user{n}", "password": "Winter2026!!"})
        assert response.status_code == 401
    blocked = client.post("/api/v1/auth/login", json={"login": "ada", "password": PASSWORD})
    assert blocked.status_code == 429


def test_behind_a_trusted_proxy_one_client_cannot_lock_out_another(db: Database, tmp_path: Path) -> None:
    add_user(db, "ada")
    # TestClient's peer address is "testclient"; declare it a trusted proxy.
    with _client(db, tmp_path, trusted_proxies="testclient") as client:
        attacker = {"X-Forwarded-For": "203.0.113.9"}
        for _ in range(10):
            client.post(
                "/api/v1/auth/login", json={"login": "ada", "password": "wrong-wrong"}, headers=attacker
            )
        assert (
            client.post(
                "/api/v1/auth/login", json={"login": "ada", "password": PASSWORD}, headers=attacker
            ).status_code
            == 429
        )
        ada = {"X-Forwarded-For": "198.51.100.7"}
        ok = client.post("/api/v1/auth/login", json={"login": "ada", "password": PASSWORD}, headers=ada)
        assert ok.status_code == 200
    with db.read_session() as session:
        ips = set(session.scalars(select(AuditLog.ip).where(AuditLog.action.like("auth.login%"))))
    assert ips == {"203.0.113.9", "198.51.100.7"}


def test_forwarded_for_is_ignored_from_untrusted_peers(client: TestClient, db: Database) -> None:
    add_user(db, "ada")
    login(client, "ada")
    with db.read_session() as session:
        ip = session.scalar(select(AuditLog.ip).where(AuditLog.action == "auth.login"))
    assert ip == "testclient"
    client.post(
        "/api/v1/auth/login",
        json={"login": "ada", "password": PASSWORD},
        headers={"X-Forwarded-For": "1.2.3.4"},
    )
    with db.read_session() as session:
        assert "1.2.3.4" not in set(session.scalars(select(AuditLog.ip)))


def test_admins_may_revoke_but_not_change_someone_elses_token(db: Database, tmp_path: Path) -> None:
    add_user(db, "ada", role="admin")
    add_user(db, "mel")
    with _client(db, tmp_path) as admin, _client(db, tmp_path) as member:
        login(admin, "ada")
        login(member, "mel")
        make_token(member, ["read", "publish"])
        token_id = member.get("/api/v1/api-tokens").json()[0]["id"]
        assert [t["id"] for t in admin.get("/api/v1/api-tokens", params={"all": "true"}).json()] == [token_id]
        changed = admin.patch(
            f"/api/v1/api-tokens/{token_id}", json={"allow_agent_submit": True}, headers=csrf(admin)
        )
        assert changed.status_code == 404
        revoked = admin.delete(f"/api/v1/api-tokens/{token_id}", headers=csrf(admin))
        assert revoked.status_code == 200 and revoked.json()["revoked_at"] is not None


def test_setup_closes_once_an_admin_appears_some_other_way(client: TestClient, db: Database) -> None:
    client.app.state.setup_gate.arm()  # type: ignore[attr-defined]
    assert client.get("/api/v1/auth/setup").json()["needed"] is True
    add_user(db, "root", role="admin")  # e.g. `banyan create-admin` while the server runs
    assert client.get("/api/v1/auth/setup").json()["needed"] is False


def test_failed_logins_never_store_what_was_typed(client: TestClient, db: Database) -> None:
    ada = add_user(db, "ada")
    client.post("/api/v1/auth/login", json={"login": "my-secret-pw", "password": "x"})
    client.post("/api/v1/auth/login", json={"login": "ada", "password": "wrong-wrong"})
    with db.read_session() as session:
        rows = session.scalars(select(AuditLog).where(AuditLog.action == "auth.login_failed")).all()
    assert "my-secret-pw" not in str([r.meta for r in rows])
    assert {r.target_id for r in rows} == {None, str(ada.id)}


def test_desktop_mode_refuses_to_start_until_the_shell_exists(db: Database, tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="P2"):
        _client(db, tmp_path, desktop=True)
