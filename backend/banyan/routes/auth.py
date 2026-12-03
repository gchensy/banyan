"""Setup, sign-in, sign-up, sign-out, the current actor, and changing one's password (docs/09 §2)."""

import uuid

from fastapi import APIRouter, Request, Response, status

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
from ..setup import SetupGate

router = APIRouter(prefix="/auth", tags=["auth"])


def set_session_cookies(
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
def setup_state(request: Request, session: ReadSession, settings: SettingsDep) -> SetupStateOut:
    return SetupStateOut(
        needed=identity.setup_needed(session, _gate(request)),
        signup_mode=settings.signup_mode,
        desktop=settings.desktop,
    )


@router.post("/setup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def setup(
    body: SetupIn,
    request: Request,
    response: Response,
    session: WriteSession,
    settings: SettingsDep,
    keys: KeysDep,
) -> User:
    signed_in = identity.setup_admin(
        session,
        _gate(request),
        code=body.code,
        username=body.username,
        email=str(body.email),
        password=body.password,
        display_name=body.display_name,
        days=settings.session_days,
        user_agent=request.headers.get("user-agent"),
        ip=client_ip(request),
    )
    set_session_cookies(response, settings, keys, signed_in.token, signed_in.session.id)
    return signed_in.user


@router.post("/login", response_model=UserOut)
def login(
    body: LoginIn,
    request: Request,
    response: Response,
    session: WriteSession,
    settings: SettingsDep,
    keys: KeysDep,
) -> User:
    signed_in = identity.sign_in(
        session,
        request.app.state.login_throttle,
        login=body.login,
        password=body.password,
        days=settings.session_days,
        user_agent=request.headers.get("user-agent"),
        ip=client_ip(request),
    )
    session.commit()
    set_session_cookies(response, settings, keys, signed_in.token, signed_in.session.id)
    return signed_in.user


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
    user = identity.signup(
        session,
        settings,
        username=body.username,
        email=str(body.email),
        password=body.password,
        display_name=body.display_name,
        ip=client_ip(request),
    )
    session.commit()
    return SignupOut(user=UserOut.model_validate(user), requires_approval=user.status == "pending")
