"""Everything PostgreSQL-specific. One of the three places dialect SQL may live (docs/03 §2)."""

import json
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    Table,
    cast,
    create_engine,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import QueryableAttribute
from sqlalchemy.sql.dml import Insert

MIN_VERSION = 16
DEFAULT_POOL_SIZE = 5
DEFAULT_MAX_OVERFLOW = 10
DEFAULT_POOL_RECYCLE = 1800
DEFAULT_POOL_TIMEOUT = 30
STATEMENT_TIMEOUT_MS = 30_000

FTS_TABLE_MAP: dict[str, str] = {
    "materials_fts": "materials",
    "contents_fts": "contents",
    "bookmarks_fts": "bookmarks",
}
FTS_TSV_COLUMN = "search_tsv"


def make_engine(
    url: str,
    *,
    poolclass: Any = None,
    pool_size: int | None = None,
    max_overflow: int | None = None,
    pool_recycle: int | None = None,
    pool_timeout: int | None = None,
    statement_timeout_ms: int | None = STATEMENT_TIMEOUT_MS,
) -> Engine:
    """``statement_timeout_ms=None`` or ``0`` disables the timeout (migrations may build large indexes)."""
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if statement_timeout_ms is not None and statement_timeout_ms > 0:
        # Keeps one runaway analytics query from holding a pooled connection forever.
        kwargs["connect_args"] = {"options": f"-c statement_timeout={statement_timeout_ms}"}
    if poolclass is None:
        kwargs.update(
            pool_size=DEFAULT_POOL_SIZE if pool_size is None else pool_size,
            max_overflow=DEFAULT_MAX_OVERFLOW if max_overflow is None else max_overflow,
            pool_recycle=DEFAULT_POOL_RECYCLE if pool_recycle is None else pool_recycle,
            pool_timeout=DEFAULT_POOL_TIMEOUT if pool_timeout is None else pool_timeout,
        )
    else:
        kwargs["poolclass"] = poolclass
    return create_engine(url, **kwargs)


def pool_summary(engine: Engine, *, statement_timeout_ms: int | None = STATEMENT_TIMEOUT_MS) -> str:
    """Human-readable pool configuration summary for ``banyan db check``."""
    pool = engine.pool
    pool_cls = type(pool).__name__
    size = getattr(pool, "size", None)
    overflow = getattr(pool, "_max_overflow", None)
    recycle = getattr(pool, "_recycle", None)
    timeout = getattr(pool, "_timeout", None)
    pre_ping = "on" if getattr(pool, "_pre_ping", False) else "off"
    parts = [pool_cls]
    if callable(size):
        parts.append(f"size={size()}")
    if overflow is not None:
        parts.append(f"max_overflow={overflow}")
    if recycle is not None:
        parts.append(f"recycle={recycle}s")
    if timeout is not None:
        parts.append(f"timeout={timeout}s")
    parts.append(f"pre_ping={pre_ping}")
    if statement_timeout_ms is not None and statement_timeout_ms > 0:
        parts.append(f"statement_timeout={statement_timeout_ms}ms")
    else:
        parts.append("statement_timeout=off")
    return " ".join(parts)


@contextmanager
def snapshot_read(engine: Engine) -> Iterator[Connection]:
    """A read-only REPEATABLE READ transaction so multi-table exports see one consistent snapshot."""
    with engine.connect() as connection:
        conn = connection.execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True)
        with conn.begin():
            yield conn


def server_version(connection: Connection) -> str:
    return str(connection.exec_driver_sql("SHOW server_version").scalar())


def reset_public_schema(connection: Connection) -> None:
    """Drop every table by recreating ``public``. Only the test suite calls this, on a ``*_test`` database."""
    connection.exec_driver_sql("DROP SCHEMA public CASCADE")
    connection.exec_driver_sql("CREATE SCHEMA public")


def server_version_ok(connection: Connection) -> bool:
    num = int(connection.exec_driver_sql("SHOW server_version_num").scalar() or 0)
    return num >= MIN_VERSION * 10000


def fts_tables_present(connection: Connection) -> tuple[str, ...]:
    """Base tables that have the ``search_tsv`` column provisioned by migration 0014."""
    rows = connection.execute(
        text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND column_name = :col "
            "AND table_name IN ('materials', 'contents', 'bookmarks') "
            "ORDER BY table_name"
        ),
        {"col": FTS_TSV_COLUMN},
    ).scalars()
    return tuple(str(name) for name in rows)


def fts_status(connection: Connection) -> str:
    present = fts_tables_present(connection)
    expected = tuple(sorted(FTS_TABLE_MAP.values()))
    if present == expected:
        return f"tsvector+gin ({', '.join(present)})"
    if present:
        return f"tsvector partial ({', '.join(present)})"
    return "tsvector pending migration"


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


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def substring_match_any(
    columns: Sequence[ColumnElement[Any] | QueryableAttribute[Any]], term: str
) -> ColumnElement[bool]:
    """Case-insensitive substring match across any of ``columns`` via PostgreSQL ``ILIKE``."""
    pattern = f"%{_escape_like(term)}%"
    return or_(*(col.ilike(pattern, escape="\\") for col in columns))


def full_text_match(
    connection: Connection,
    id_column: ColumnElement[Any] | QueryableAttribute[Any],
    columns: Sequence[ColumnElement[Any] | QueryableAttribute[Any]],
    terms: Sequence[str],
    *,
    fts_table: str,
    tsv_column: str = FTS_TSV_COLUMN,
) -> ColumnElement[bool]:
    """Match pre-sanitized lowercase ASCII word ``terms`` against PostgreSQL ``search_tsv`` (GIN)."""
    del connection, id_column, columns
    base_table = FTS_TABLE_MAP.get(fts_table)
    if base_table is None:
        raise ValueError(f"unknown FTS target {fts_table!r}")
    if tsv_column != FTS_TSV_COLUMN:
        raise ValueError(f"unknown tsvector column {tsv_column!r}")
    tsquery = " & ".join(f"{term}:*" for term in terms)
    return literal_column(f'"{base_table}"."{tsv_column}"').op("@@")(func.to_tsquery("simple", tsquery))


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
