"""Desktop mode (``BANYAN_DESKTOP=1``): the sidecar behind the Electron shell (docs/13 §4.1).

There is no sign-in page, but the port is not open either. The shell generates a random
``BANYAN_DESKTOP_SECRET`` on every launch, hands it to this process in the environment, and adds it
to its own window's requests as the ``X-Banyan-Desktop-Secret`` header, from the main process, so
the page's scripts never see it. On the loopback port:

* ``/api/v1/health`` stays public: the shell polls it while the sidecar starts;
* ``/api/v1/extension/`` is left to its own routes: pairing takes a one-time code, everything else
  the extension's credential, and none of them honours a cookie;
* a request carrying the secret is the window. When it has no valid session, it is given one for
  the local user as the usual HttpOnly cookie, so everything behind the gate (the human actor, the
  CSRF double-submit) works exactly as it does in a browser;
* a request carrying a valid API token is that token (agents on the REST API and ``/mcp``);
* anything else is ``401``.

RequestGuardMiddleware sits outside this gate, so Host and Origin are checked first.

Desktop mode is one person on their own computer (docs/03 §8): the local administrator is created
on the first start, and sign-up is closed (``config.Settings``).
"""

import asyncio
import getpass
import hmac
import os
import secrets
import sys
import threading
import time
import uuid
from collections.abc import Callable
from functools import partial
from ipaddress import ip_address

import anyio
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import cookie_parser
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import audit
from .config import Settings
from .db.base import Database
from .deps import CSRF_COOKIE, SESSION_COOKIE
from .keys import Keys
from .models import User
from .routes.auth import set_session_cookies
from .security import csrf_token
from .services import identity

SECRET_HEADER = "x-banyan-desktop-secret"
MIN_SECRET_LENGTH = 32
HEALTH_PATH = "/api/v1/health"
# The browser extension's API authenticates every request itself: ``POST …/pair`` with the one-time
# pairing code in its body (no header at all), the rest with the ``Bearer banyan_ext_…`` credential,
# which is not an API token (docs/09 §2). No route there accepts a cookie or the launch secret.
EXTENSION_PREFIX = "/api/v1/extension/"
# Streamable HTTP MCP accepts ONLY a valid Bearer API token — never the desktop window secret or
# anonymous loopback access, and never mints a session cookie on /mcp (docs/08 §3.1, docs/11 §3).
MCP_PATH = "/mcp"
LOCAL_USERNAME = "admin"
LOCAL_EMAIL = "admin@localhost"
# The window's own requests are same-origin, or "none" for the shell's first navigation. Anything
# else carrying the secret came from a foreign frame inside the window, never from Banyan's UI.
WINDOW_FETCH_SITES = frozenset({"same-origin", "none"})
# A session cookie seen valid is trusted this long before the database is asked again, so the thirty
# asset requests of a page load cost no queries.
RECHECK_AFTER = 60.0
# After asking the server to stop, how long to wait for a clean shutdown before exiting anyway.
EXIT_GRACE = 10.0


# --- the local user ------------------------------------------------------------------------------


def ensure_local_user(db: Database) -> None:
    """Create the local administrator on the first start. Its password is random and never shown:
    the window signs in with the launch secret, agents with API tokens."""
    with db.session() as session:
        if identity.user_count(session) > 0:
            return
        user = identity.create_user(
            session,
            username=LOCAL_USERNAME,
            email=LOCAL_EMAIL,
            password=secrets.token_urlsafe(32),
            display_name=_os_user_name(),
            role="admin",
        )
        audit.record(
            session, None, "user.created", target_type="user", target_id=user.id, role="admin", via="desktop"
        )
        session.commit()


def _os_user_name() -> str:
    try:
        return getpass.getuser()[:100]
    except (OSError, KeyError, ImportError):  # no login name in the environment or the user database
        return ""


def _local_user(session: Session) -> User | None:
    """The earliest active administrator: the one created on the first start, unless it was replaced."""
    query = (
        select(User)
        .where(User.role == "admin", User.status == "active")
        .order_by(User.created_at, User.id)
        .limit(1)
    )
    return session.scalar(query)


def start_window_session(db: Database, settings: Settings, user_agent: str | None) -> tuple[str, uuid.UUID]:
    with db.session() as session:
        user = _local_user(session)
        if user is None:
            raise RuntimeError("Desktop mode has no active administrator to run as")
        token, row = identity.start_session(session, user, days=settings.session_days, user_agent=user_agent)
        audit.record(session, None, "auth.login", target_type="user", target_id=user.id, via="desktop")
        session.commit()
        return token, row.id


# --- the gate ------------------------------------------------------------------------------------


class DesktopGate:
    """Lets through the window (the launch secret) and API tokens; answers everything else 401."""

    def __init__(self, app: ASGIApp, settings: Settings, secret: str) -> None:
        self.app = app
        self.settings = settings
        self.secret = secret.encode()
        self._seen_valid: dict[str, float] = {}  # session token → when the database last confirmed it
        self._current: tuple[str, uuid.UUID] | None = None  # the session last given to the window
        self._minting = asyncio.Lock()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope.get("path", "")
        if scope["type"] not in ("http", "websocket") or (
            scope["type"] == "http" and (path == HEALTH_PATH or path.startswith(EXTENSION_PREFIX))
        ):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if scope["type"] == "http" and (path == MCP_PATH or path.startswith(MCP_PATH + "/")):
            if await self._token_ok(scope, headers):
                await self.app(scope, receive, send)
                return
        else:
            if self._from_window(headers):
                if scope["type"] == "http":
                    await self._window(scope, receive, send, headers)
                else:
                    await self.app(scope, receive, send)
                return
            if await self._token_ok(scope, headers):
                await self.app(scope, receive, send)
                return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        response = JSONResponse(
            {
                "error": {
                    "code": "UNAUTHENTICATED",
                    "message": "Banyan runs in desktop mode: use the app's window, or send a valid API token",
                    "details": None,
                }
            },
            status_code=401,
        )
        await response(scope, receive, send)

    def _from_window(self, headers: Headers) -> bool:
        presented = headers.get(SECRET_HEADER)
        if presented is None or not hmac.compare_digest(presented.encode(), self.secret):
            return False
        site = headers.get("sec-fetch-site")
        return site is None or site in WINDOW_FETCH_SITES

    async def _token_ok(self, scope: Scope, headers: Headers) -> bool:
        authorization = headers.get("authorization", "")
        if authorization[:7].lower() != "bearer ":
            return False
        db: Database = scope["app"].state.db
        actor = await anyio.to_thread.run_sync(identity.actor_for_token, db, authorization[7:].strip())
        return actor is not None

    async def _window(self, scope: Scope, receive: Receive, send: Send, headers: Headers) -> None:
        cookies = cookie_parser(headers.get("cookie", ""))
        token = cookies.get(SESSION_COOKIE)
        seen = self._seen_valid.get(token) if token else None
        if seen is not None and time.monotonic() - seen < RECHECK_AFTER:
            await self.app(scope, receive, send)
            return
        fresh = await self._session_for(scope, token, headers.get("user-agent"))
        if fresh is None:  # the cookie it sent is still good
            await self.app(scope, receive, send)
            return

        keys: Keys = scope["app"].state.keys
        holder = Response()
        set_session_cookies(holder, self.settings, keys, *fresh)
        set_cookies = [value for name, value in holder.raw_headers if name == b"set-cookie"]
        # This request already runs as the new session...
        cookies[SESSION_COOKIE] = fresh[0]
        cookies[CSRF_COOKIE] = csrf_token(keys.secret_key, fresh[1])
        cookie_header = "; ".join(f"{name}={value}" for name, value in cookies.items()).encode("latin-1")
        others = [(name, value) for name, value in scope["headers"] if name != b"cookie"]
        scope = {**scope, "headers": [*others, (b"cookie", cookie_header)]}

        # ...and the window keeps it.
        async def send_with_cookies(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for value in set_cookies:
                    response_headers.append("set-cookie", value.decode("latin-1"))
            await send(message)

        await self.app(scope, receive, send_with_cookies)

    async def _session_for(
        self, scope: Scope, token: str | None, user_agent: str | None
    ) -> tuple[str, uuid.UUID] | None:
        """None when ``token`` is a valid session; else the session the window should use now.
        Serialised, so a page that fires several requests at once does not start several sessions."""
        db: Database = scope["app"].state.db
        async with self._minting:
            if token and await self._still_valid(db, token):
                return None
            if self._current is not None and self._current[0] != token:
                if await self._still_valid(db, self._current[0]):
                    return self._current
            start = partial(start_window_session, db, self.settings, user_agent)
            self._current = await anyio.to_thread.run_sync(start)
            self._seen_valid[self._current[0]] = time.monotonic()
            return self._current

    async def _still_valid(self, db: Database, token: str) -> bool:
        check = partial(identity.actor_for_session, db, token, days=self.settings.session_days)
        actor = await anyio.to_thread.run_sync(check)
        if actor is None or actor.session_id is None:
            self._seen_valid.pop(token, None)
            return False
        if len(self._seen_valid) > 64:  # one window, one session: anything more is leftovers
            self._seen_valid.clear()
        self._seen_valid[token] = time.monotonic()
        # The window's session, even one from an earlier launch kept in its cookie jar, is the one the
        # shell's own cookieless requests (the tray's polling) use too, rather than a new one each launch.
        self._current = (token, actor.session_id)
        return True


def _is_loopback(host: str) -> bool:
    host = host.strip().strip("[]")
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def install(app: FastAPI, settings: Settings) -> None:
    """Put the gate in front of every route. Refuses to start without a usable secret, or anywhere
    but on loopback: the secret only keeps out what is on this computer."""
    secret = settings.desktop_secret or ""
    if len(secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(
            "Desktop mode needs BANYAN_DESKTOP_SECRET from the shell, "
            f"at least {MIN_SECRET_LENGTH} characters long"
        )
    if not _is_loopback(settings.host):
        raise RuntimeError(f"Desktop mode listens on loopback only, not on BANYAN_HOST={settings.host}")
    app.add_middleware(DesktopGate, settings=settings, secret=secret)


# --- living and dying with the shell -------------------------------------------------------------


def exit_with_parent(stop: Callable[[], None], *, force_after: float | None = EXIT_GRACE) -> None:
    """Stop when the shell goes away, however it goes: the shell holds this process's stdin open, so
    the pipe closes when it quits or crashes, and the read below returns. A blocked read costs
    nothing while idle, unlike polling the parent's pid, and works the same on every OS. A terminal
    (someone running desktop mode by hand) is left alone."""
    stdin = sys.stdin
    if stdin is None or stdin.isatty():
        return

    def watch() -> None:
        try:
            while stdin.buffer.read(4096):
                pass
        except (OSError, ValueError):
            pass
        stop()
        if force_after is not None:
            time.sleep(force_after)
            os._exit(1)  # shutdown hung; the shell is gone and nobody will stop us otherwise

    threading.Thread(target=watch, name="banyan-exit-with-parent", daemon=True).start()
