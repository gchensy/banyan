"""Every database test runs on SQLite, and on PostgreSQL too when BANYAN_TEST_DATABASE_URL is set.

The PostgreSQL database is wiped at the start of the session, so its name must end in ``_test``.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import delete
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from banyan import jobs, migrate
from banyan.db import postgres
from banyan.db.base import Base, Database
from banyan.models import MANUAL_CHANNEL_ID

PG_URL = os.environ.get("BANYAN_TEST_DATABASE_URL", "")


def _reset_postgres(url: str) -> None:
    name = make_url(url).database or ""
    if not name.endswith("_test"):
        raise RuntimeError("BANYAN_TEST_DATABASE_URL must name a database ending in _test; the tests wipe it")
    db = Database(url, poolclass=NullPool)
    try:
        with db.engine.begin() as connection:
            postgres.reset_public_schema(connection)
    finally:
        db.dispose()


@pytest.fixture(scope="session", params=["sqlite", "postgresql"])
def database_url(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> str:
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path_factory.mktemp('sqlite') / 'banyan.db'}"
    else:
        if not PG_URL:
            pytest.skip("set BANYAN_TEST_DATABASE_URL to also run on PostgreSQL")
        _reset_postgres(PG_URL)
        url = PG_URL
    migrate.upgrade(url)
    return url


@pytest.fixture(scope="session")
def _database(database_url: str) -> Iterator[Database]:
    db = Database(database_url)
    yield db
    db.dispose()


@pytest.fixture
def db(_database: Database) -> Database:
    """The session's database, emptied before each test."""
    with _database.session() as session:
        for table in reversed(Base.metadata.sorted_tables):
            statement = delete(table)
            if table.name == "channels":  # keep the built-in manual channel from migration 0003
                statement = statement.where(table.c.id != MANUAL_CHANNEL_ID)
            session.execute(statement)
        session.commit()
    return _database


@pytest.fixture
def registry() -> Iterator[dict[str, jobs.JobType]]:
    """Lets a test register job types and ticks without leaking them into other tests."""
    saved_types, saved_ticks = dict(jobs.REGISTRY), list(jobs.TICKS)
    yield jobs.REGISTRY
    jobs.REGISTRY.clear()
    jobs.REGISTRY.update(saved_types)
    jobs.TICKS[:] = saved_ticks


@pytest.fixture
def sqlite_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'banyan.db'}"
