"""Everything PostgreSQL-specific. One of the three places dialect SQL may live (docs/03 §2)."""

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Connection, Engine, Table, cast, create_engine, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import QueryableAttribute
from sqlalchemy.sql.dml import Insert

MIN_VERSION = 16
STATEMENT_TIMEOUT_MS = 30_000


def make_engine(
    url: str, *, poolclass: Any = None, statement_timeout_ms: int | None = STATEMENT_TIMEOUT_MS
) -> Engine:
    """``statement_timeout_ms=None`` for migrations: an index build on a big table may take minutes."""
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if statement_timeout_ms is not None:
        # Keeps one runaway analytics query from holding a pooled connection forever.
        kwargs["connect_args"] = {"options": f"-c statement_timeout={statement_timeout_ms}"}
    if poolclass is None:
        kwargs.update(pool_size=5, max_overflow=5)
    else:
        kwargs["poolclass"] = poolclass
    return create_engine(url, **kwargs)


def server_version(connection: Connection) -> str:
    return str(connection.exec_driver_sql("SHOW server_version").scalar())


def reset_public_schema(connection: Connection) -> None:
    """Drop every table by recreating ``public``. Only the test suite calls this, on a ``*_test`` database."""
    connection.exec_driver_sql("DROP SCHEMA public CASCADE")
    connection.exec_driver_sql("CREATE SCHEMA public")


def server_version_ok(connection: Connection) -> bool:
    num = int(connection.exec_driver_sql("SHOW server_version_num").scalar() or 0)
    return num >= MIN_VERSION * 10000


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
    """``value`` is one of the elements of the JSONB array in ``column`` (``@>``)."""
    return column.op("@>")(cast(literal(json.dumps([value])), JSONB))


def claim_job(connection: Connection, jobs: Table, worker_id: str, now: datetime) -> uuid.UUID | None:
    """Mark the oldest due job as running; ``SKIP LOCKED`` lets concurrent workers pass each other."""
    pick = (
        select(jobs.c.id)
        .where(jobs.c.state == "queued", jobs.c.run_after <= now)
        .order_by(jobs.c.run_after, jobs.c.id)
        .limit(1)
        .with_for_update(skip_locked=True)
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
