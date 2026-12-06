"""Query helpers whose SQL differs by dialect, or that are easy to get subtly wrong (docs/03 §6).

This module only dispatches: the dialect-specific expressions live in ``sqlite.py`` and
``postgres.py``. Services call these and never see the dialect.
"""

from typing import Any

from sqlalchemy import ColumnElement, func
from sqlalchemy.orm import QueryableAttribute, Session

from .base import dialect_module


def json_array_contains(
    session: Session, column: ColumnElement[Any] | QueryableAttribute[Any], value: str
) -> ColumnElement[bool]:
    module = dialect_module(session.get_bind().dialect.name)
    expression: ColumnElement[bool] = module.json_array_contains(column, value)
    return expression


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def contains_text(column: ColumnElement[Any] | QueryableAttribute[Any], text: str) -> ColumnElement[bool]:
    """Case-insensitive substring match with LIKE (portable; ILIKE is PostgreSQL-only).

    Both sides are lower-cased, which covers ASCII and leaves CJK untouched. Full-text search
    replaces this in P3 (FTS5 / tsvector).
    """
    return func.lower(column).like(f"%{_escape_like(text.lower())}%", escape="\\")


def starts_with_text(
    column: ColumnElement[Any] | QueryableAttribute[Any], prefix: str
) -> ColumnElement[bool]:
    """Case-insensitive prefix match with LIKE (portable across SQLite and PostgreSQL)."""
    return func.lower(column).like(f"{_escape_like(prefix.lower())}%", escape="\\")
