"""The FastAPI application: REST under /api/v1, the exported UI, and MCP at /mcp, on one port."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import __version__, desktop, flows, setup, webui
from .config import Settings, get_settings
from .db.base import Database
from .errors import install_error_handlers
from .keys import load_keys
from .mcp import McpServer, McpSessionStore
from .middleware import RequestGuardMiddleware
from .ratelimit import TokenRateLimiter
from .routes import (
    accounts,
    agent_runs,
    analytics,
    audit_logs,
    auth,
    calendar,
    channels,
    contents,
    extension,
    health,
    ideas,
    imports,
    materials,
    mcp,
    metrics,
    platforms,
    publishing,
    reports,
    tokens,
    users,
    webhooks,
    wordlists,
)
from .services import identity
from .services.ratelimit import FailureLimiter
from .worker import Worker

API_PREFIX = "/api/v1"
MIB = 1024 * 1024
# Request bodies are capped before they are read: JSON bodies are small, and an upload may be the
# configured file limit plus room for the multipart envelope and form fields (docs/11 §8).
JSON_BODY_LIMIT = MIB
CSV_UPLOAD_LIMIT = 10 * MIB
MCP_MAX_BODY_LIMIT = 16 * MIB
MULTIPART_OVERHEAD = 64 * 1024


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    """Build the app. Passing ``db`` lets the caller own the database (tests, the CLI)."""
    settings = settings or get_settings()
    # Fail at start-up, not on the first request, if the keys are unusable.
    keys = load_keys(settings)
    flows.configure(settings, keys=keys)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = db or Database.from_settings(settings)
        app.state.db = database
        app.state.mcp_server = McpServer(
            db=database,
            settings=settings,
            keys=keys,
            rate_limiter=app.state.token_rate_limiter,
        )
        if settings.desktop:
            desktop.ensure_local_user(database)  # before the check below: desktop mode has no setup page
        with database.read_session() as session:
            if identity.user_count(session) == 0:
                setup.announce(app.state.setup_gate.arm())
        stop = asyncio.Event()
        worker_task = asyncio.create_task(Worker(database).run(stop)) if settings.run_worker else None
        try:
            yield
        finally:
            stop.set()
            if worker_task is not None:
                await worker_task
            if db is None:
                database.dispose()

    app = FastAPI(
        title="Banyan",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.keys = keys
    app.state.setup_gate = setup.SetupGate()
    app.state.login_throttle = identity.LoginThrottle()
    app.state.pairing_throttle = FailureLimiter(limit=10, window=15 * 60)
    app.state.token_rate_limiter = TokenRateLimiter.from_settings(settings)
    app.state.mcp_sessions = McpSessionStore()
    install_error_handlers(app)
    if settings.desktop:
        # Added first, so it runs inside RequestGuardMiddleware: Host and Origin are checked before it.
        desktop.install(app, settings)
    app.add_middleware(RequestGuardMiddleware, allowed=settings.allowed_host_names)
    for router in (
        health.router,
        auth.router,
        users.router,
        tokens.router,
        audit_logs.router,
        agent_runs.router,
        platforms.router,
        accounts.router,
        channels.router,
        channels.links_router,
        extension.router,
        contents.router,
        wordlists.router,
        publishing.jobs_router,
        publishing.targets_router,
        calendar.router,
        metrics.router,
        analytics.router,
        reports.router,
        ideas.ideas_router,
        ideas.bookmarks_router,
        webhooks.router,
    ):
        # Limits are set per router, not on FastAPI(): the app-level limiter runs outside
        # RequestGuardMiddleware, whose rewrite gives its 413 the API's error shape.
        app.include_router(router, prefix=API_PREFIX, max_body_size=JSON_BODY_LIMIT)
    app.include_router(
        materials.router,
        prefix=API_PREFIX,
        max_body_size=settings.max_upload_mb * MIB + MULTIPART_OVERHEAD,
    )
    app.include_router(
        imports.router,
        prefix=API_PREFIX,
        max_body_size=CSV_UPLOAD_LIMIT + MULTIPART_OVERHEAD,
    )
    app.include_router(
        mcp.router,
        max_body_size=min(settings.max_upload_mb * MIB * 4 // 3 + MULTIPART_OVERHEAD, MCP_MAX_BODY_LIMIT),
    )
    # Paths no route claims fall through to the exported UI, on the same port (docs/10 §10).
    webui.install(app, settings)
    return app
