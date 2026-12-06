"""Alembic environment.

``banyan.migrate`` passes an open connection in ``config.attributes["connection"]``; the plain
``alembic`` CLI (backend/alembic.ini) falls back to the configured database URL.
"""

from collections.abc import MutableMapping
from typing import Any

from alembic import context
from alembic.autogenerate.api import AutogenContext
from sqlalchemy import JSON, Connection
from sqlalchemy.pool import NullPool

from banyan import models  # noqa: F401  (registers tables on Base.metadata)
from banyan.config import get_settings
from banyan.db import sqlite
from banyan.db.base import Base, Database
from banyan.db.types import UTCDateTime

target_metadata = Base.metadata

# Dialect-only search infrastructure managed exclusively in migration 0014 so Base.metadata stays
# 100% portable across SQLite and PostgreSQL (docs/03 §2, §6).
_SQLITE_FTS_PREFIXES = ("materials_fts", "contents_fts", "bookmarks_fts")
_PG_FTS_COLUMNS = frozenset(
    {
        ("materials", "search_tsv"),
        ("contents", "search_tsv"),
        ("bookmarks", "search_tsv"),
    }
)
_PG_FTS_INDEXES = frozenset(
    {
        "ix_materials_search_tsv",
        "ix_contents_search_tsv",
        "ix_bookmarks_search_tsv",
        "ix_materials_tags_gin",
        "ix_contents_topics_gin",
        "ix_bookmarks_topics_gin",
        "ix_ideas_topics_gin",
    }
)


def _is_sqlite_fts_table(name: str) -> bool:
    return any(name == prefix or name.startswith(f"{prefix}_") for prefix in _SQLITE_FTS_PREFIXES)


def include_name(name: str | None, type_: str, parent_names: MutableMapping[str, str | None]) -> bool:
    del parent_names
    if name is None:
        return True
    if type_ == "table" and _is_sqlite_fts_table(name):
        return False
    if type_ == "index" and name in _PG_FTS_INDEXES:
        return False
    return True


def include_object(obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
    del compare_to
    if not reflected or name is None:
        return True
    if type_ == "table" and _is_sqlite_fts_table(name):
        return False
    if type_ == "column":
        table_name = getattr(getattr(obj, "table", None), "name", None)
        if (table_name, name) in _PG_FTS_COLUMNS:
            return False
    if type_ == "index" and name in _PG_FTS_INDEXES:
        return False
    return True


def render_item(kind: str, obj: Any, autogen_context: AutogenContext) -> str | bool:
    """Write Banyan's portable types the way hand-written migrations do (autogenerate only)."""
    if kind == "type":
        if isinstance(obj, UTCDateTime):
            autogen_context.imports.add("from banyan.db.types import UTCDateTime")
            return "UTCDateTime()"
        if isinstance(obj, JSON):
            autogen_context.imports.add("from banyan.db.types import JSONType")
            return "JSONType"
    return False


def run_on(connection: Connection) -> None:
    on_sqlite = connection.dialect.name == "sqlite"
    if on_sqlite:
        # Batch mode rebuilds tables by copy-and-drop; with FKs on, the DROP would cascade.
        sqlite.set_foreign_keys(connection, False)
    try:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
            render_item=render_item,
            include_name=include_name,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()
            if on_sqlite:
                violations = sqlite.foreign_key_violations(connection)
                if violations:
                    raise RuntimeError(f"migration left foreign key violations: {violations[:5]}")
    finally:
        if on_sqlite:
            sqlite.set_foreign_keys(connection, True)


def run_online() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        run_on(connection)
        return
    db = Database(get_settings().resolved_database_url, poolclass=NullPool, for_migrations=True)
    try:
        with db.engine.connect() as fresh:
            run_on(fresh)
    finally:
        db.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) migrations are not supported; run them against a database.")
run_online()
