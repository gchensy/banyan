"""The FastAPI application: REST under /api/v1, and (later) MCP and the exported UI on the same port."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import __version__
from .config import Settings, get_settings
from .db.base import Database
from .middleware import HostCheckMiddleware
from .routes import health
from .worker import Worker

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    """Build the app. Passing ``db`` lets the caller own the database (tests, the CLI)."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = db or Database(settings.resolved_database_url)
        app.state.db = database
        app.state.settings = settings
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
    app.add_middleware(HostCheckMiddleware, allowed=settings.allowed_host_names)
    app.include_router(health.router, prefix=API_PREFIX)
    return app
