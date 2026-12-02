"""Users, sign-in sessions and API tokens (docs/03 §4.A, docs/09 §2)."""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from .. import audit, features
from ..actors import ROLE_SCOPES, Actor, Via
from ..clock import utcnow
from ..config import Settings
from ..db.base import Database
from ..errors import ApiError, forbidden, human_only, not_found
from ..models import ApiToken, User, UserSession
from ..security import digest, hash_password, needs_rehash, new_api_token, new_session_token, verify_password
from ..setup import SetupGate
from .ratelimit import FailureLimiter
from .scope import owned

USERNAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,31}$")
# Sessions slide forward on use, but at most this often, so a busy UI does not write on every call.
SESSION_TOUCH_EVERY = timedelta(minutes=10)
TOKEN_TOUCH_EVERY = timedelta(minutes=1)


def normalise_username(username: str) -> str:
    name = username.strip().lower()
    if not USERNAME.match(name):
        raise ApiError(
            422,
            "INVALID_USERNAME",
            "Usernames are 3-32 letters, digits, '.', '_' or '-', starting with a letter or digit",
        )
    return name


# --- users -----------------------------------------------------------------------------------


def user_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(User)) or 0


def _ensure_unique(
    session: Session, username: str | None, email: str | None, exclude: uuid.UUID | None
) -> None:
    for column, value, code in (
        (User.username, username, "USERNAME_TAKEN"),
        (User.email, email, "EMAIL_TAKEN"),
    ):
        if value is None:
            continue
        query = select(User.id).where(column == value)
        if exclude is not None:
            query = query.where(User.id != exclude)
        if session.scalar(query) is not None:
            raise ApiError(409, code, f"That {column.key} is already registered")


def create_user(
    session: Session,
    *,
    username: str,
    email: str,
    password: str,
    display_name: str,
    role: str = "member",
    status: str = "active",
) -> User:
    name, mail = normalise_username(username), email.strip().lower()
    _ensure_unique(session, name, mail, None)
    user = User(
        username=name,
        email=mail,
        display_name=display_name.strip() or name,
        password_hash=hash_password(password),
        role=role,
        status=status,
    )
    session.add(user)
    session.flush()
    return user


def _active_admins(session: Session) -> int:
    return (
        session.scalar(
            select(func.count()).select_from(User).where(User.role == "admin", User.status == "active")
        )
        or 0
    )


def update_user(
    session: Session,
    actor: Actor,
    user_id: uuid.UUID,
    *,
    role: str | None = None,
    status: str | None = None,
    display_name: str | None = None,
    ip: str | None = None,
) -> User:
    if not actor.is_admin:
        raise forbidden("Administrator role required")
    user = session.get(User, user_id)
    if user is None:
        raise not_found("User")
    was_active_admin = user.role == "admin" and user.status == "active"
    changes: dict[str, str] = {}
    if role is not None and role != user.role:
        user.role, changes["role"] = role, role
    if status is not None and status != user.status:
        user.status, changes["status"] = status, status
    if display_name is not None and display_name.strip() != user.display_name:
        user.display_name, changes["display_name"] = display_name.strip(), display_name.strip()
    if was_active_admin and not (user.role == "admin" and user.status == "active"):
        session.flush()
        if _active_admins(session) == 0:
            raise ApiError(409, "LAST_ADMIN", "Banyan needs at least one active administrator")
    if user.status != "active":
        # A disabled (or re-pended) user is signed out everywhere and their tokens stop working.
        end_all_sessions(session, user.id)
    if changes:
        audit.record(session, actor, "user.updated", target_type="user", target_id=user.id, ip=ip, **changes)
    return user


# --- first-run setup and sign-up -----------------------------------------------------------------


def setup_needed(session: Session, gate: SetupGate) -> bool:
    if gate.open and user_count(session) > 0:
        gate.close()  # someone ran `banyan create-admin` while the server was up
    return gate.open


@dataclass(frozen=True)
class SignedIn:
    user: User
    token: str
    session: UserSession


def setup_admin(
    session: Session,
    gate: SetupGate,
    *,
    code: str,
    username: str,
    email: str,
    password: str,
    display_name: str,
    days: int,
    user_agent: str | None,
    ip: str | None,
) -> SignedIn:
    """Create the first administrator with the one-time code and sign them in. Commits: the gate
    must stay locked until the new user is visible to everyone else."""
    with gate.lock:
        if not gate.open or user_count(session) > 0:
            gate.close()
            raise ApiError(409, "SETUP_DONE", "Banyan already has an administrator")
        if not gate.accepts(code):
            raise ApiError(403, "INVALID_SETUP_CODE", "That is not the setup code from the server log")
        user = create_user(
            session,
            username=username,
            email=email,
            password=password,
            display_name=display_name,
            role="admin",
        )
        audit.record(session, None, "auth.setup", target_type="user", target_id=user.id, ip=ip)
        token, row = start_session(session, user, days=days, user_agent=user_agent)
        session.commit()
        gate.close()
    return SignedIn(user, token, row)


def signup(
    session: Session,
    settings: Settings,
    *,
    username: str,
    email: str,
    password: str,
    display_name: str,
    ip: str | None,
) -> User:
    if not features.enabled("signup", settings):
        raise ApiError(403, "SIGNUP_CLOSED", "Self-service sign-up is disabled")
    if user_count(session) == 0:
        raise ApiError(409, "SETUP_REQUIRED", "Create the administrator with the setup code first")
    user = create_user(
        session,
        username=username,
        email=email,
        password=password,
        display_name=display_name,
        status="pending" if settings.signup_mode == "approval" else "active",
    )
    audit.record(session, None, "auth.signup", target_type="user", target_id=user.id, ip=ip)
    return user


def list_users(session: Session, *, status: str | None, limit: int, offset: int) -> tuple[list[User], int]:
    query = select(User)
    if status is not None:
        query = query.where(User.status == status)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(query.order_by(User.created_at, User.id).limit(limit).offset(offset)).all()
    return list(rows), total


# --- sign-in -----------------------------------------------------------------------------------


class LoginThrottle:
    """Two limits, both keyed on the real client address (see ``deps.client_ip``):

    * per address and account — stops guessing one person's password;
    * per address — stops "password spraying" a few common passwords over many accounts.

    Neither is keyed on the account alone, so nobody can lock someone else out by failing on
    purpose from another address.
    """

    def __init__(self) -> None:
        self.per_account = FailureLimiter(limit=10, window=15 * 60)
        self.per_address = FailureLimiter(limit=30, window=15 * 60)

    def check(self, ip: str | None, login: str) -> None:
        wait = max(self.per_account.blocked_for(f"{ip}|{login}"), self.per_address.blocked_for(str(ip)))
        if wait:
            raise ApiError(
                429,
                "TOO_MANY_ATTEMPTS",
                "Too many failed sign-ins; try again later",
                {"retry_after": int(wait) + 1},
            )

    def failed(self, ip: str | None, login: str) -> None:
        self.per_account.fail(f"{ip}|{login}")
        self.per_address.fail(str(ip))

    def succeeded(self, ip: str | None, login: str) -> None:
        self.per_account.reset(f"{ip}|{login}")


def sign_in(
    session: Session,
    throttle: LoginThrottle,
    *,
    login: str,
    password: str,
    days: int,
    user_agent: str | None,
    ip: str | None,
) -> SignedIn:
    key = login.strip().lower()
    throttle.check(ip, key)
    try:
        user = authenticate(session, key, password)
    except ApiError as error:
        if error.code == "INVALID_CREDENTIALS":
            throttle.failed(ip, key)
            _record_failed_login(session, key, ip)
            session.commit()
        raise
    throttle.succeeded(ip, key)
    token, row = start_session(session, user, days=days, user_agent=user_agent)
    audit.record(session, None, "auth.login", target_type="user", target_id=user.id, ip=ip)
    return SignedIn(user, token, row)


def _record_failed_login(session: Session, login: str, ip: str | None) -> None:
    """Audit a failed sign-in without keeping what was typed: people sometimes type their password
    into the username box. A known account is referenced by id, anything else by a short hash."""
    user_id = session.scalar(select(User.id).where(or_(User.username == login, User.email == login)))
    if user_id is not None:
        audit.record(session, None, "auth.login_failed", target_type="user", target_id=user_id, ip=ip)
    else:
        audit.record(session, None, "auth.login_failed", ip=ip, login_sha256=digest(login)[:16])


def authenticate(session: Session, login: str, password: str) -> User:
    """The user for a username-or-email and password; raises on anything wrong."""
    key = login.strip().lower()
    user = session.scalar(select(User).where(or_(User.username == key, User.email == key)))
    if not verify_password(user.password_hash if user else None, password) or user is None:
        raise ApiError(401, "INVALID_CREDENTIALS", "Incorrect username or password")
    if user.status == "pending":
        raise ApiError(403, "ACCOUNT_PENDING", "This account is waiting for an administrator's approval")
    if user.status == "disabled":
        raise ApiError(403, "ACCOUNT_DISABLED", "This account has been disabled")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    return user


def start_session(
    session: Session, user: User, *, days: int, user_agent: str | None
) -> tuple[str, UserSession]:
    token = new_session_token()
    now = utcnow()
    row = UserSession(
        user_id=user.id,
        token_hash=digest(token),
        expires_at=now + timedelta(days=days),
        created_at=now,
        last_seen_at=now,
        user_agent=(user_agent or "")[:255] or None,
    )
    session.add(row)
    session.flush()
    return token, row


def end_session(session: Session, session_id: uuid.UUID) -> None:
    row = session.get(UserSession, session_id)
    if row is not None:
        session.delete(row)


def end_all_sessions(session: Session, user_id: uuid.UUID, *, keep: uuid.UUID | None = None) -> None:
    rows = session.scalars(select(UserSession).where(UserSession.user_id == user_id)).all()
    for row in rows:
        if row.id != keep:
            session.delete(row)


def change_password(session: Session, actor: Actor, current: str, new: str, *, ip: str | None = None) -> None:
    if not actor.is_human:
        raise human_only()
    user = session.get_one(User, actor.user_id)
    if not verify_password(user.password_hash, current):
        raise ApiError(400, "WRONG_PASSWORD", "The current password is incorrect")
    user.password_hash = hash_password(new)
    end_all_sessions(session, user.id, keep=actor.session_id)
    audit.record(session, actor, "user.password_changed", target_type="user", target_id=user.id, ip=ip)


# --- resolving a request to an Actor -------------------------------------------------------------


def actor_for_session(db: Database, token: str, *, days: int) -> Actor | None:
    """The person behind a session cookie, or None. Slides the expiry forward, at most every 10 min."""
    now = utcnow()
    with db.read_session() as session:
        row = session.scalar(select(UserSession).where(UserSession.token_hash == digest(token)))
        if row is None or row.expires_at <= now or row.user.status != "active":
            return None
        actor = Actor.human(row.user_id, row.user.role, row.id)
        stale = now - row.last_seen_at >= SESSION_TOUCH_EVERY
    if stale:
        with db.session() as session:
            session.execute(
                update(UserSession)
                .where(UserSession.id == actor.session_id)
                .values(last_seen_at=now, expires_at=now + timedelta(days=days))
            )
            session.commit()
    return actor


def actor_for_token(db: Database, raw: str, *, via: Via = "api") -> Actor | None:
    now = utcnow()
    with db.read_session() as session:
        token = session.scalar(select(ApiToken).where(ApiToken.token_hash == digest(raw)))
        if (
            token is None
            or token.revoked_at is not None
            or (token.expires_at is not None and token.expires_at <= now)
            or token.user.status != "active"
        ):
            return None
        actor = Actor.token(
            token.user_id,
            token.user.role,
            token.id,
            list(token.scopes),
            allow_agent_submit=token.allow_agent_submit,
            via=via,
        )
        stale = token.last_used_at is None or now - token.last_used_at >= TOKEN_TOUCH_EVERY
    if stale:
        with db.session() as session:
            session.execute(update(ApiToken).where(ApiToken.id == actor.token_id).values(last_used_at=now))
            session.commit()
    return actor


# --- API tokens ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class NewToken:
    token: ApiToken
    secret: str


def list_tokens(session: Session, actor: Actor, *, all_users: bool = False) -> list[ApiToken]:
    query = select(ApiToken).order_by(ApiToken.created_at.desc())
    if not (all_users and actor.is_admin):
        query = owned(query, ApiToken.user_id, actor)
    return list(session.scalars(query).unique())


def create_token(
    session: Session,
    actor: Actor,
    *,
    name: str,
    scopes: list[str],
    expires_at: datetime | None,
    allow_agent_submit: bool,
    ip: str | None = None,
) -> NewToken:
    # A token can never mint another token: that would let an agent widen its own access.
    if not actor.is_human:
        raise human_only()
    wanted = set(scopes)
    allowed = ROLE_SCOPES.get(actor.role, frozenset())
    if not wanted or not wanted <= allowed:
        raise ApiError(
            422,
            "INVALID_SCOPES",
            "Scopes must be a non-empty subset of your role's",
            {"allowed": sorted(allowed)},
        )
    if expires_at is not None and expires_at <= utcnow():
        raise ApiError(422, "INVALID_EXPIRY", "The expiry must be in the future")
    secret = new_api_token()
    token = ApiToken(
        user_id=actor.user_id,
        name=name.strip(),
        token_hash=digest(secret),
        scopes=sorted(wanted),
        allow_agent_submit=allow_agent_submit,
        expires_at=expires_at,
    )
    session.add(token)
    session.flush()
    audit.record(
        session,
        actor,
        "token.created",
        target_type="api_token",
        target_id=token.id,
        ip=ip,
        scopes=token.scopes,
        allow_agent_submit=allow_agent_submit,
    )
    return NewToken(token, secret)


def _token_for(session: Session, actor: Actor, token_id: uuid.UUID, *, admin_may: bool) -> ApiToken:
    """Only the owner may change a token; an administrator may also revoke it (docs/09 §2), but
    never change it — turning on someone else's agent-submit is that person's decision."""
    token = session.get(ApiToken, token_id)
    if token is None or (token.user_id != actor.user_id and not (admin_may and actor.is_admin)):
        raise not_found("API token")
    return token


def update_token(
    session: Session,
    actor: Actor,
    token_id: uuid.UUID,
    *,
    name: str | None = None,
    allow_agent_submit: bool | None = None,
    ip: str | None = None,
) -> ApiToken:
    if not actor.is_human:
        raise human_only()
    token = _token_for(session, actor, token_id, admin_may=False)
    if token.revoked_at is not None:
        raise ApiError(409, "TOKEN_REVOKED", "A revoked token cannot be changed")
    changes: dict[str, object] = {}
    if name is not None and name.strip() != token.name:
        token.name = changes["name"] = name.strip()
    if allow_agent_submit is not None and allow_agent_submit != token.allow_agent_submit:
        token.allow_agent_submit = changes["allow_agent_submit"] = allow_agent_submit
    if changes:
        audit.record(
            session, actor, "token.updated", target_type="api_token", target_id=token.id, ip=ip, **changes
        )
    return token


def revoke_token(session: Session, actor: Actor, token_id: uuid.UUID, *, ip: str | None = None) -> ApiToken:
    if not actor.is_human:
        raise human_only()
    token = _token_for(session, actor, token_id, admin_may=True)
    if token.revoked_at is None:
        token.revoked_at = utcnow()
        audit.record(session, actor, "token.revoked", target_type="api_token", target_id=token.id, ip=ip)
    return token
