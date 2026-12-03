"""FastAPI dependencies: the database, sessions, and who is acting.

SQLite note: a write session takes the database's write lock at its first statement (``BEGIN
IMMEDIATE``), so GET handlers use ``ReadSession`` and only mutating handlers use ``WriteSession``.
"""

from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from .actors import Actor
from .config import Settings
from .db.base import Database
from .errors import ApiError, forbidden, human_only, unauthenticated
from .keys import Keys
from .security import csrf_matches
from .services import identity

SESSION_COOKIE = "banyan_session"
CSRF_COOKIE = "banyan_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def get_database(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_keys(request: Request) -> Keys:
    keys: Keys = request.app.state.keys
    return keys


DatabaseDep = Annotated[Database, Depends(get_database)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
KeysDep = Annotated[Keys, Depends(get_keys)]


def read_session(db: DatabaseDep) -> Iterator[Session]:
    with db.read_session() as session:
        yield session


def write_session(db: DatabaseDep) -> Iterator[Session]:
    with db.session() as session:
        yield session


ReadSession = Annotated[Session, Depends(read_session)]
WriteSession = Annotated[Session, Depends(write_session)]


def client_ip(request: Request) -> str | None:
    """The real client address. Behind a reverse proxy every request comes from the proxy, which
    would let one person's failed sign-ins throttle everyone; so when the peer is a trusted proxy
    (``BANYAN_TRUSTED_PROXIES``), take the right-most X-Forwarded-For entry it did not add itself."""
    peer = request.client.host if request.client else None
    settings: Settings = request.app.state.settings
    trusted = settings.trusted_proxy_ips
    if peer is None or peer not in trusted:
        return peer
    forwarded = [
        part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()
    ]
    for address in reversed(forwarded):
        if address not in trusted:
            return address
    return peer


def current_actor(request: Request, db: DatabaseDep, settings: SettingsDep, keys: KeysDep) -> Actor:
    """A bearer token wins over a cookie. Cookie requests that change state must carry the session's
    CSRF token; token requests carry no ambient credentials, so they need none."""
    authorization = request.headers.get("authorization", "")
    if authorization[:7].lower() == "bearer ":
        actor = identity.actor_for_token(db, authorization[7:].strip(), via="api")
        if actor is None:
            raise unauthenticated()
        return actor
    raw = request.cookies.get(SESSION_COOKIE)
    actor = identity.actor_for_session(db, raw, days=settings.session_days) if raw else None
    if actor is None or actor.session_id is None:
        raise unauthenticated()
    if request.method not in SAFE_METHODS and not csrf_matches(
        keys.secret_key, actor.session_id, request.headers.get(CSRF_HEADER)
    ):
        raise ApiError(403, "CSRF_FAILED", "Missing or wrong X-CSRF-Token header")
    return actor


CurrentActor = Annotated[Actor, Depends(current_actor)]


def need(scope: str) -> Callable[[Actor], Actor]:
    """Require a scope (for people: their role's scopes; for tokens: token ∩ role)."""

    def check(actor: CurrentActor) -> Actor:
        if not actor.can(scope):
            raise forbidden(f"This needs the '{scope}' scope")
        return actor

    return check


def require_human(actor: CurrentActor) -> Actor:
    if not actor.is_human:
        raise human_only()
    return actor


Reader = Annotated[Actor, Depends(need("read"))]
Writer = Annotated[Actor, Depends(need("write"))]
Publisher = Annotated[Actor, Depends(need("publish"))]
Admin = Annotated[Actor, Depends(need("admin"))]
Human = Annotated[Actor, Depends(require_human)]
