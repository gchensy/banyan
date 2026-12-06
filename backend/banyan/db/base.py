"""Declarative base, engines and sessions. The dialect is chosen from the URL, nowhere else."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from types import ModuleType
from typing import TYPE_CHECKING, Any

from sqlalchemy import MetaData, Uuid
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from . import postgres, sqlite
from .types import JSONType, UTCDateTime

if TYPE_CHECKING:
    from ..config import Settings

# Named constraints are required for Alembic's batch mode on SQLite to alter them later.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        uuid.UUID: Uuid(as_uuid=True),
        datetime: UTCDateTime(),
        dict[str, Any]: JSONType,
        list[str]: JSONType,
        list[Any]: JSONType,
    }


def dialect_module(name: str) -> ModuleType:
    if name == "sqlite":
        return sqlite
    if name == "postgresql":
        return postgres
    raise ValueError(f"unsupported database dialect {name!r}")


class Database:
    """One database: a read-write engine and, on SQLite, a separate read-only one."""

    def __init__(
        self,
        url: str,
        *,
        poolclass: Any = None,
        for_migrations: bool = False,
        pool_size: int | None = None,
        max_overflow: int | None = None,
        pool_recycle: int | None = None,
        pool_timeout: int | None = None,
        statement_timeout_ms: int | None = None,
    ) -> None:
        """``for_migrations`` lifts PostgreSQL's per-statement timeout (long DDL is expected)."""
        self.url = url
        self._statement_timeout_ms: int | None = None
        if url.startswith("sqlite"):
            self.engine = sqlite.make_engine(url, begin="IMMEDIATE", poolclass=poolclass)
            self.read_engine = sqlite.make_engine(url, begin="DEFERRED", poolclass=poolclass)
        elif url.startswith("postgresql"):
            if for_migrations:
                timeout: int | None = None
            elif statement_timeout_ms is None:
                timeout = postgres.STATEMENT_TIMEOUT_MS
            else:
                timeout = statement_timeout_ms
            self._statement_timeout_ms = timeout
            self.engine = postgres.make_engine(
                url,
                poolclass=poolclass,
                pool_size=pool_size,
                max_overflow=max_overflow,
                pool_recycle=pool_recycle,
                pool_timeout=pool_timeout,
                statement_timeout_ms=timeout,
            )
            self.read_engine = self.engine
        else:
            raise ValueError("BANYAN_DATABASE_URL must be a sqlite:// or postgresql+psycopg:// URL")
        self.dialect: str = self.engine.dialect.name
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)
        self._read_sessions = sessionmaker(self.read_engine, expire_on_commit=False)

    @classmethod
    def from_settings(
        cls,
        settings: "Settings",
        *,
        poolclass: Any = None,
        for_migrations: bool = False,
    ) -> "Database":
        return cls(
            settings.resolved_database_url,
            poolclass=poolclass,
            for_migrations=for_migrations,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_recycle=settings.db_pool_recycle,
            pool_timeout=settings.db_pool_timeout,
            statement_timeout_ms=settings.db_statement_timeout_ms,
        )

    @property
    def module(self) -> ModuleType:
        return dialect_module(self.dialect)

    def pool_summary(self) -> str:
        """Human-readable connection pool and dialect runtime summary (for ``banyan db check``)."""
        if self.dialect == "postgresql":
            return postgres.pool_summary(self.engine, statement_timeout_ms=self._statement_timeout_ms)
        with self.read_engine.connect() as connection:
            return sqlite.pool_summary(self.engine, connection)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """A read-write session. Keep it short: never hold it across a network call."""
        with self._sessions() as session:
            yield session

    @contextmanager
    def read_session(self) -> Iterator[Session]:
        """A session for reads only (analytics, listings); does not take SQLite's write lock."""
        with self._read_sessions() as session:
            yield session

    def dispose(self) -> None:
        self.engine.dispose()
        if self.read_engine is not self.engine:
            self.read_engine.dispose()
