"""Alembic environment.

``banyan.migrate`` passes an open connection in ``config.attributes["connection"]``; the plain
``alembic`` CLI (backend/alembic.ini) falls back to the configured database URL.
"""

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.pool import NullPool

from banyan import models  # noqa: F401  (registers tables on Base.metadata)
from banyan.config import get_settings
from banyan.db import sqlite
from banyan.db.base import Base, Database

target_metadata = Base.metadata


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
