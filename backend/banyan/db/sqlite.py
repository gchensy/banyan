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

import os
import shutil
import sqlite3
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    Table,
    and_,
    bindparam,
    column,
    create_engine,
    event,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    table,
    text,
    update,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import QueryableAttribute
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.sql.dml import Insert

MIN_VERSION = (3, 35, 0)
BUSY_TIMEOUT_MS = 5000
BeginMode = Literal["DEFERRED", "IMMEDIATE"]

# FTS5 virtual table definitions: fts_table -> (base_table, indexed_columns).
FTS_TABLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "materials_fts": ("materials", ("title", "body")),
    "contents_fts": ("contents", ("title", "summary", "body_md")),
    "bookmarks_fts": ("bookmarks", ("title", "excerpt", "author", "hook", "structure", "takeaway")),
}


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
        for pragma_stmt in pragmas:
            dbapi_connection.execute(f"PRAGMA {pragma_stmt}")

    @event.listens_for(engine, "begin")
    def _on_begin(connection: Connection) -> None:
        mode = connection.get_execution_options().get("sqlite_begin", begin)
        if mode not in ("DEFERRED", "IMMEDIATE"):
            raise ValueError(f"unknown SQLite begin mode {mode!r}")
        connection.exec_driver_sql(f"BEGIN {mode}")

    return engine


def pool_summary(engine: Engine, connection: Connection) -> str:
    """Human-readable SQLite runtime/pool summary for ``banyan db check``."""
    pool_cls = type(engine.pool).__name__
    journal = pragma(connection, "journal_mode")
    fks = "on" if pragma(connection, "foreign_keys") == 1 else "off"
    busy = pragma(connection, "busy_timeout")
    return f"{pool_cls} journal_mode={journal} foreign_keys={fks} busy_timeout={busy}ms (rw+ro engines)"


def server_version(connection: Connection) -> str:
    del connection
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


def fts5_supported(connection: Connection) -> bool:
    """Return True if this SQLite build includes FTS5."""
    try:
        rows = connection.exec_driver_sql("PRAGMA compile_options").scalars().all()
        if any(str(opt).upper() == "ENABLE_FTS5" for opt in rows):
            return True
        # Some builds register FTS5 dynamically without listing ENABLE_FTS5 in compile_options.
        loaded = connection.exec_driver_sql("PRAGMA module_list").scalars().all()
        return any(str(mod).lower() == "fts5" for mod in loaded)
    except Exception:  # noqa: BLE001 - conservative fallback to LIKE
        return False


def fts_tables_present(connection: Connection) -> tuple[str, ...]:
    """Return the subset of Banyan's FTS5 virtual tables currently present in the database."""
    rows = connection.execute(
        text(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name IN ('materials_fts', 'contents_fts', 'bookmarks_fts') "
            "ORDER BY name"
        )
    ).scalars()
    return tuple(str(name) for name in rows)


def fts_table_exists(connection: Connection, fts_table: str) -> bool:
    if fts_table not in FTS_TABLES:
        raise ValueError(f"unknown FTS5 table {fts_table!r}")
    found = connection.execute(
        text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"),
        {"name": fts_table},
    ).scalar_one_or_none()
    return found is not None


def fts_status(connection: Connection) -> str:
    if not fts5_supported(connection):
        return "fts5 unavailable (LIKE fallback)"
    present = fts_tables_present(connection)
    expected = tuple(sorted(FTS_TABLES))
    if present == expected:
        return f"fts5 ({', '.join(present)})"
    if present:
        return f"fts5 partial ({', '.join(present)})"
    return "fts5 available (pending migration)"


def rebuild_fts(connection: Connection) -> dict[str, int]:
    """Rebuild all present SQLite FTS5 virtual tables from their base tables inside the caller's tx."""
    counts: dict[str, int] = {}
    for fts_name, (base_table, cols) in FTS_TABLES.items():
        if not fts_table_exists(connection, fts_name):
            continue
        col_list = ", ".join(cols)
        coalesced = ", ".join(f"COALESCE({c}, '')" for c in cols)
        connection.exec_driver_sql(f"DELETE FROM {fts_name}")
        connection.exec_driver_sql(
            f"INSERT INTO {fts_name}(rowid, entity_id, {col_list}) "
            f"SELECT rowid, id, {coalesced} FROM {base_table}"
        )
        counts[fts_name] = int(connection.exec_driver_sql(f"SELECT COUNT(*) FROM {fts_name}").scalar() or 0)
    return counts


def upsert_statement(
    table_obj: Table,
    rows: Sequence[Mapping[str, Any]],
    conflict_cols: Sequence[str],
    update_cols: Sequence[str],
    index_where: ColumnElement[bool] | None,
) -> Insert:
    stmt = insert(table_obj).values(list(rows))
    if update_cols:
        return stmt.on_conflict_do_update(
            index_elements=list(conflict_cols),
            index_where=index_where,
            set_={col: stmt.excluded[col] for col in update_cols},
        )
    return stmt.on_conflict_do_nothing(index_elements=list(conflict_cols), index_where=index_where)


def json_array_contains(
    column_expr: ColumnElement[Any] | QueryableAttribute[Any], value: str
) -> ColumnElement[bool]:
    """``value`` is one of the elements of the JSON array in ``column``."""
    elements = func.json_each(column_expr).table_valued("value")
    return exists(select(literal(1)).select_from(elements).where(elements.c.value == value))


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def substring_match_any(
    columns: Sequence[ColumnElement[Any] | QueryableAttribute[Any]], term: str
) -> ColumnElement[bool]:
    """Case-insensitive substring match across any of ``columns`` via escaped ``LIKE``."""
    pattern = f"%{_escape_like(term.lower())}%"
    return or_(*(func.lower(col).like(pattern, escape="\\") for col in columns))


def full_text_match(
    connection: Connection,
    id_column: ColumnElement[Any] | QueryableAttribute[Any],
    columns: Sequence[ColumnElement[Any] | QueryableAttribute[Any]],
    terms: Sequence[str],
    *,
    fts_table: str,
    tsv_column: str = "search_tsv",
) -> ColumnElement[bool]:
    """Match pre-sanitized lowercase ASCII word ``terms`` via FTS5 (falling back to LIKE if absent)."""
    del tsv_column
    if fts_table not in FTS_TABLES:
        raise ValueError(f"unknown FTS5 table {fts_table!r}")
    if not fts_table_exists(connection, fts_table):
        return and_(*(substring_match_any(columns, term) for term in terms))
    match_expr = " ".join(f'"{term}"*' for term in terms)
    fts_tbl = table(fts_table, column("entity_id"))
    subquery = select(fts_tbl.c.entity_id).where(
        literal_column(fts_table).op("MATCH")(bindparam(None, match_expr))
    )
    return id_column.in_(subquery)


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


@contextmanager
def snapshot_read(engine: Engine) -> Iterator[Connection]:
    """One read-only WAL transaction so multi-table exports read a consistent point-in-time snapshot."""
    with engine.connect() as connection, connection.begin():
        yield connection


def verify_sqlite_file(path: Path) -> str | None:
    """Verify ``path`` is a valid, intact SQLite Banyan database and return its Alembic revision."""
    if not path.is_file():
        raise FileNotFoundError(f"backup file not found: {path}")
    # RFC 8089 file URI percent-encodes #, ?, % and handles Windows drive paths cleanly so SQLite
    # never treats '#' as a URI fragment and silently creates an empty file.
    uri = f"{path.resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as error:
        raise ValueError(f"cannot open SQLite backup {path}: {error}") from error
    try:
        check = conn.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise ValueError(f"SQLite integrity check failed for {path}: {check}")
        has_alembic = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alembic_version'"
        ).fetchone()
        if has_alembic is None:
            raise ValueError(f"{path} is not a Banyan database (missing alembic_version table)")
        row = conn.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
        return str(row[0]) if row and row[0] is not None else None
    except sqlite3.Error as error:
        raise ValueError(f"invalid SQLite backup {path}: {error}") from error
    finally:
        conn.close()


def restore_from(
    source: Path,
    target_url: str,
    *,
    force: bool = False,
    safety_backup_path: Path | None = None,
) -> tuple[Path, str | None, Path | None]:
    """Restore a SQLite snapshot onto ``target_url`` after validating integrity.

    Stop ``banyan serve`` / ``banyan worker`` before restoring so no active WAL writers race with
    replacing the file. Returns ``(target_path, restored_revision, safety_backup_used)``.
    """
    database = make_url(target_url).database
    if not database or database == ":memory:":
        raise ValueError("Banyan's SQLite database must be a file, not :memory:")
    target = Path(database).resolve()
    source_resolved = source.resolve()
    if source_resolved == target:
        raise ValueError("source backup and target database point to the same file")

    revision = verify_sqlite_file(source_resolved)
    if target.exists() and not force:
        raise FileExistsError(
            f"target database {target} already exists; stop Banyan and re-run with --force to replace it"
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    saved_backup: Path | None = None
    if target.exists() and safety_backup_path is not None:
        safety_backup_path.parent.mkdir(parents=True, exist_ok=True)
        existing_engine = make_engine(target_url)
        try:
            saved_backup = backup_to(existing_engine, safety_backup_path)
        except (sqlite3.Error, SQLAlchemyError):
            # Target may itself be corrupt (the primary reason to restore): preserve the raw bytes
            # for forensics rather than failing recovery.
            safety_backup_path.unlink(missing_ok=True)
            shutil.copy2(target, safety_backup_path)
            with safety_backup_path.open("rb") as handle:
                os.fsync(handle.fileno())
            saved_backup = safety_backup_path
        finally:
            existing_engine.dispose()

    staged = target.with_name(f".{target.name}.restore-{uuid.uuid4().hex}.tmp")
    try:
        shutil.copy2(source_resolved, staged)
        # Flush copied bytes before atomically replacing target.
        with staged.open("rb") as handle:
            os.fsync(handle.fileno())
        # Remove stale WAL/SHM sidecars from the old database before swapping in the snapshot.
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{target}{suffix}")
            sidecar.unlink(missing_ok=True)
        os.replace(staged, target)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise

    return target, revision, saved_backup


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
