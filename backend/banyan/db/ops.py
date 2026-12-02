"""Writes whose SQL differs by dialect. This module only dispatches; the statements live in
``sqlite.py`` and ``postgres.py`` (docs/03 §2)."""

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import ColumnElement, Table
from sqlalchemy.orm import DeclarativeBase, Session

from .base import dialect_module


def upsert(
    session: Session,
    target: type[DeclarativeBase] | Table,
    rows: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    conflict_cols: Sequence[str],
    update_cols: Sequence[str] = (),
    *,
    index_where: ColumnElement[bool] | None = None,
) -> None:
    """Insert rows; on a unique conflict update ``update_cols``, or do nothing when it is empty.

    ``index_where`` names a partial unique index (e.g. ``deleted_at IS NULL``) as the conflict
    target.
    """
    table = target if isinstance(target, Table) else target.__table__
    assert isinstance(table, Table)
    batch = [rows] if isinstance(rows, Mapping) else list(rows)
    if not batch:
        return
    module = dialect_module(session.get_bind().dialect.name)
    session.execute(module.upsert_statement(table, batch, conflict_cols, update_cols, index_where))
