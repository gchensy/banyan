"""Everything SQLite-specific. One of the three places dialect SQL may live (docs/03 §2).

Transactions: pysqlite's own transaction handling issues a deferred ``BEGIN`` lazily, before the
first write, which makes ``BEGIN IMMEDIATE`` impossible and lets two deferred transactions that
both read and then write fail with ``SQLITE_BUSY`` instead of waiting. So we switch pysqlite's
handling off (``isolation_level = None``) and emit ``BEGIN`` ourselves on SQLAlchemy's ``begin``
event. The main engine uses ``BEGIN IMMEDIATE``: a write transaction takes the write lock up front
and waits up to ``busy_timeout`` for it, which serialises writers cleanly and makes the job claim
safe across threads and processes. Read-only work uses a second engine with ``BEGIN DEFERRED`` so
analytics never queue behind writers (WAL lets readers run alongside the single writer).
"""

import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    Table,
    create_engine,
    event,
    exists,
    func,
    literal,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import make_url
from sqlalchemy.orm import QueryableAttribute
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.sql.dml import Insert

MIN_VERSION = (3, 35, 0)
BUSY_TIMEOUT_MS = 5000
BeginMode = Literal["DEFERRED", "IMMEDIATE"]


def check_version() -> None:
    if sqlite3.sqlite_version_info < MIN_VERSION:
        wanted = ".".join(map(str, MIN_VERSION))
        raise RuntimeError(f"Banyan needs SQLite >= {wanted}; this Python links {sqlite3.sqlite_version}")


def make_engine(url: str, *, begin: BeginMode = "IMMEDIATE", poolclass: Any = None) -> Engine:
    check_version()
    database = make_url(url).database
    if not database or database == ":memory:":
        # Several connections must see the same database, and WAL needs a real file.
        raise ValueError("Banyan's SQLite database must be a file, not :memory:")
    Path(database).parent.mkdir(parents=True, exist_ok=True)

    kwargs: dict[str, Any] = {"connect_args": {"check_same_thread": False, "timeout": BUSY_TIMEOUT_MS / 1000}}
    if poolclass is not None:
        kwargs["poolclass"] = poolclass
    engine = create_engine(url, **kwargs)

    pragmas = [
        "journal_mode = WAL",
        "foreign_keys = ON",
        f"busy_timeout = {BUSY_TIMEOUT_MS}",
        "synchronous = NORMAL",
    ]
    if begin == "DEFERRED":
        # The deferred engine is for reads only: a read-then-write transaction on it would fail
        # with "database is locked" under concurrent writers instead of waiting. Make that a loud
        # error at the first write rather than a rare one in production.
        pragmas.append("query_only = ON")

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: sqlite3.Connection, _record: ConnectionPoolEntry) -> None:
        dbapi_connection.isolation_level = None
        for pragma in pragmas:
            dbapi_connection.execute(f"PRAGMA {pragma}")

    @event.listens_for(engine, "begin")
    def _on_begin(connection: Connection) -> None:
        mode = connection.get_execution_options().get("sqlite_begin", begin)
        if mode not in ("DEFERRED", "IMMEDIATE"):
            raise ValueError(f"unknown SQLite begin mode {mode!r}")
        connection.exec_driver_sql(f"BEGIN {mode}")

    return engine


def server_version(connection: Connection) -> str:
    return sqlite3.sqlite_version


def pragma(connection: Connection, name: str) -> Any:
    """Read one pragma's value (diagnostics and tests)."""
    if not name.isidentifier():
        raise ValueError(f"not a pragma name: {name!r}")
    return connection.exec_driver_sql(f"PRAGMA {name}").scalar()


def json_supported(connection: Connection) -> bool:
    try:
        return connection.exec_driver_sql("SELECT json_valid('[]')").scalar() == 1
    except Exception:  # noqa: BLE001 - any failure means the JSON functions are missing
        return False


def upsert_statement(
    table: Table,
    rows: Sequence[Mapping[str, Any]],
    conflict_cols: Sequence[str],
    update_cols: Sequence[str],
    index_where: ColumnElement[bool] | None,
) -> Insert:
    stmt = insert(table).values(list(rows))
    if update_cols:
        return stmt.on_conflict_do_update(
            index_elements=list(conflict_cols),
            index_where=index_where,
            set_={col: stmt.excluded[col] for col in update_cols},
        )
    return stmt.on_conflict_do_nothing(index_elements=list(conflict_cols), index_where=index_where)


def json_array_contains(
    column: ColumnElement[Any] | QueryableAttribute[Any], value: str
) -> ColumnElement[bool]:
    """``value`` is one of the elements of the JSON array in ``column``."""
    elements = func.json_each(column).table_valued("value")
    return exists(select(literal(1)).select_from(elements).where(elements.c.value == value))


def claim_job(connection: Connection, jobs: Table, worker_id: str, now: datetime) -> uuid.UUID | None:
    """Mark the oldest due job as running and return its id.

    Must run inside a ``BEGIN IMMEDIATE`` transaction (the main engine's default): holding the
    write lock from the start is what stops two workers from picking the same row.
    """
    pick = (
        select(jobs.c.id)
        .where(jobs.c.state == "queued", jobs.c.run_after <= now)
        .order_by(jobs.c.run_after, jobs.c.id)
        .limit(1)
        .scalar_subquery()
    )
    stmt = (
        update(jobs)
        .where(jobs.c.id == pick)
        .values(
            state="running",
            worker_id=worker_id,
            started_at=now,
            heartbeat_at=now,
            attempts=jobs.c.attempts + 1,
        )
        .returning(jobs.c.id)
    )
    found: uuid.UUID | None = connection.execute(stmt).scalar_one_or_none()
    return found


def backup_to(engine: Engine, target: Path) -> Path:
    """Consistent online snapshot with ``VACUUM INTO`` (docs/03 §7)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = engine.raw_connection()
    try:
        driver = raw.driver_connection
        assert isinstance(driver, sqlite3.Connection)
        # VACUUM cannot run inside a transaction; with isolation_level None none is open here.
        driver.execute("VACUUM INTO ?", (str(target),))
    finally:
        raw.close()
    return target


def set_foreign_keys(connection: Connection, enabled: bool) -> None:
    """Toggle FK enforcement on the raw connection, outside any transaction.

    Alembic's batch mode rebuilds a table by copying it and dropping the old one; with foreign
    keys on, that DROP fires ``ON DELETE CASCADE`` on child tables. Migrations turn them off and
    run ``foreign_key_check`` afterwards instead.
    """
    driver = connection.connection.driver_connection
    assert isinstance(driver, sqlite3.Connection)
    driver.execute(f"PRAGMA foreign_keys = {'ON' if enabled else 'OFF'}")


def foreign_key_violations(connection: Connection) -> list[tuple[Any, ...]]:
    driver = connection.connection.driver_connection
    assert isinstance(driver, sqlite3.Connection)
    return list(driver.execute("PRAGMA foreign_key_check").fetchall())
