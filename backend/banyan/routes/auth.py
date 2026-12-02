"""Setup, sign-in, sign-up, sign-out, the current actor, and changing one's password (docs/09 §2)."""

import uuid

from fastapi import APIRouter, Request, Response, status

from .. import audit
from ..config import Settings
from ..deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    CurrentActor,
    Human,
    KeysDep,
    ReadSession,
    SettingsDep,
    WriteSession,
    client_ip,
)
from ..errors import ApiError
from ..keys import Keys
from ..models import User
from ..schemas.identity import (
    ActorOut,
    LoginIn,
    MeOut,
    PasswordChangeIn,
    SetupIn,
    SetupStateOut,
    SignupIn,
    SignupOut,
    UserOut,
)
from ..security import csrf_token
from ..services import identity
from ..services.ratelimit import FailureLimiter
from ..setup import SetupGate

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookies(
    response: Response, settings: Settings, keys: Keys, token: str, session_id: uuid.UUID
) -> None:
    max_age = settings.session_days * 86400
    for name, value, http_only in (
        (SESSION_COOKIE, token, True),
        # Readable by the UI's JavaScript, which echoes it in X-CSRF-Token.
        (CSRF_COOKIE, csrf_token(keys.secret_key, session_id), False),
    ):
        response.set_cookie(
            name,
            value,
            max_age=max_age,
            httponly=http_only,
            secure=settings.cookie_secure,
            samesite="lax",
            path="/",
        )


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def _gate(request: Request) -> SetupGate:
    gate: SetupGate = request.app.state.setup_gate
    return gate


@router.get("/setup", response_model=SetupStateOut)
def setup_state(request: Request, settings: SettingsDep) -> SetupStateOut:
    return SetupStateOut(needed=_gate(request).open, signup_mode=settings.signup_mode)


@router.post("/setup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def setup(
    body: SetupIn,
    request: Request,
    response: Response,
    session: WriteSession,
    settings: SettingsDep,
    keys: KeysDep,
) -> User:
    gate = _gate(request)
    with gate.lock:
        if not gate.open or identity.user_count(session) > 0:
            gate.close()
            raise ApiError(409, "SETUP_DONE", "Banyan already has an administrator")
        if not gate.accepts(body.code):
            raise ApiError(403, "INVALID_SETUP_CODE", "That is not the setup code from the server log")
        user = identity.create_user(
            session,
            username=body.username,
            email=str(body.email),
            password=body.password,
            display_name=body.display_name,
            role="admin",
        )
        audit.record(
            session, None, "auth.setup", target_type="user", target_id=user.id, ip=client_ip(request)
        )
        token, row = identity.start_session(
            session, user, days=settings.session_days, user_agent=request.headers.get("user-agent")
        )
        session.commit()
        gate.close()
    _set_session_cookies(response, settings, keys, token, row.id)
    return user


@router.post("/login", response_model=UserOut)
def login(
    body: LoginIn,
    request: Request,
    response: Response,
    session: WriteSession,
    settings: SettingsDep,
    keys: KeysDep,
) -> User:
    limiter: FailureLimiter = request.app.state.login_limiter
    key = f"{client_ip(request)}|{body.login.strip().lower()}"
    wait = limiter.blocked_for(key)
    if wait:
        raise ApiError(
            429,
            "TOO_MANY_ATTEMPTS",
            "Too many failed sign-ins; try again later",
            {"retry_after": int(wait) + 1},
        )
    try:
        user = identity.authenticate(session, body.login, body.password)
    except ApiError as error:
        if error.code == "INVALID_CREDENTIALS":
            limiter.fail(key)
            audit.record(
                session, None, "auth.login_failed", ip=client_ip(request), login=body.login.strip().lower()
            )
            session.commit()
        raise
    limiter.reset(key)
    token, row = identity.start_session(
        session, user, days=settings.session_days, user_agent=request.headers.get("user-agent")
    )
    audit.record(session, None, "auth.login", target_type="user", target_id=user.id, ip=client_ip(request))
    session.commit()
    _set_session_cookies(response, settings, keys, token, row.id)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(actor: Human, response: Response, session: WriteSession) -> None:
    if actor.session_id is not None:
        identity.end_session(session, actor.session_id)
        session.commit()
    _clear_session_cookies(response)


@router.get("/me", response_model=MeOut)
def me(actor: CurrentActor, session: ReadSession) -> MeOut:
    user = session.get_one(User, actor.user_id)
    return MeOut(
        user=UserOut.model_validate(user),
        actor=ActorOut.model_validate({"kind": actor.kind, "scopes": sorted(actor.scopes), "via": actor.via}),
    )


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: PasswordChangeIn, actor: Human, request: Request, session: WriteSession) -> None:
    identity.change_password(session, actor, body.current_password, body.new_password, ip=client_ip(request))
    session.commit()


@router.post("/signup", response_model=SignupOut, status_code=status.HTTP_201_CREATED)
def signup(body: SignupIn, request: Request, session: WriteSession, settings: SettingsDep) -> SignupOut:
    mode = settings.signup_mode
    if mode == "closed":
        raise ApiError(403, "SIGNUP_CLOSED", "Self-service sign-up is disabled")
    if identity.user_count(session) == 0:
        raise ApiError(409, "SETUP_REQUIRED", "Create the administrator with the setup code first")
    user = identity.create_user(
        session,
        username=body.username,
        email=str(body.email),
        password=body.password,
        display_name=body.display_name,
        status="pending" if mode == "approval" else "active",
    )
    audit.record(session, None, "auth.signup", target_type="user", target_id=user.id, ip=client_ip(request))
    session.commit()
    return SignupOut(user=UserOut.model_validate(user), requires_approval=mode == "approval")
