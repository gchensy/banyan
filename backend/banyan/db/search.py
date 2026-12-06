"""Query helpers whose SQL differs by dialect, or that are easy to get subtly wrong (docs/03 §6).

This module only dispatches: the dialect-specific expressions live in ``sqlite.py`` and
``postgres.py``. Services call these and never see the dialect.
"""

import re
from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, and_, func
from sqlalchemy.orm import QueryableAttribute, Session

from .base import dialect_module

# Pure ASCII alphanumeric words tokenize identically under SQLite FTS5 `unicode61` and PostgreSQL
# `to_tsvector('simple', ...)`. Non-ASCII terms (CJK, diacritics) and terms with punctuation (such as
# `100%` or `@someone`) use case-insensitive escaped substring matching so both databases return
# identical results across Chinese, English, and mixed queries.
_ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9]+$")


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

    Used directly by tables without an FTS index (e.g. ``ideas``).
    """
    return func.lower(column).like(f"%{_escape_like(text.lower())}%", escape="\\")


def starts_with_text(
    column: ColumnElement[Any] | QueryableAttribute[Any], prefix: str
) -> ColumnElement[bool]:
    """Case-insensitive prefix match with LIKE (portable across SQLite and PostgreSQL)."""
    return func.lower(column).like(f"{_escape_like(prefix.lower())}%", escape="\\")


def full_text_search(
    session: Session,
    id_column: ColumnElement[Any] | QueryableAttribute[Any],
    columns: Sequence[ColumnElement[Any] | QueryableAttribute[Any]],
    query_text: str,
    *,
    fts_table: str,
    tsv_column: str = "search_tsv",
) -> ColumnElement[bool] | None:
    """Full-text search across ``columns`` using SQLite FTS5 or PostgreSQL ``tsvector`` + GIN.

    Splits ``query_text`` on whitespace (AND semantics):
    - Pure ASCII word terms hit the dialect's FTS index (``unicode61`` on SQLite, ``'simple'``
      tsvector on PostgreSQL) with prefix matching, producing identical results on both engines.
    - CJK / non-ASCII / punctuation terms use escaped case-insensitive substring matching across
      ``columns``, so Chinese queries and literals like ``100%`` never return empty or diverge.
    - Returns ``None`` when ``query_text`` contains only whitespace.
    """
    terms = [part for part in query_text.strip().split() if part]
    if not terms:
        return None
    connection = session.connection()
    module = dialect_module(connection.dialect.name)

    fts_terms = [term.lower() for term in terms if _ASCII_WORD_RE.fullmatch(term)]
    fallback_terms = [term for term in terms if not _ASCII_WORD_RE.fullmatch(term)]

    clauses: list[ColumnElement[bool]] = []
    if fts_terms:
        expr: ColumnElement[bool] = module.full_text_match(
            connection,
            id_column,
            columns,
            fts_terms,
            fts_table=fts_table,
            tsv_column=tsv_column,
        )
        clauses.append(expr)
    for term in fallback_terms:
        sub_expr: ColumnElement[bool] = module.substring_match_any(columns, term)
        clauses.append(sub_expr)

    if len(clauses) == 1:
        return clauses[0]
    return and_(*clauses)
