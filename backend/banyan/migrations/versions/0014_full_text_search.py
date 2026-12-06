"""full-text search indexes (SQLite FTS5 + PostgreSQL tsvector/GIN) and PG JSONB GIN (docs/03 §6)

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

from banyan.db import sqlite

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQLITE_FTS_SPECS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("materials_fts", "materials", ("title", "body")),
    ("contents_fts", "contents", ("title", "summary", "body_md")),
    ("bookmarks_fts", "bookmarks", ("title", "excerpt", "author", "hook", "structure", "takeaway")),
)


def _upgrade_sqlite() -> None:
    bind = op.get_bind()
    if not sqlite.fts5_supported(bind):
        # docs/03 §2: SQLite builds without FTS5 fall back cleanly to LIKE.
        return
    for fts_name, base_table, cols in _SQLITE_FTS_SPECS:
        col_list = ", ".join(cols)
        new_vals = ", ".join(f"COALESCE(NEW.{c}, '')" for c in cols)
        select_vals = ", ".join(f"COALESCE({c}, '')" for c in cols)
        op.execute(
            f"CREATE VIRTUAL TABLE {fts_name} USING fts5("
            f"entity_id UNINDEXED, {col_list}, tokenize='unicode61 remove_diacritics 0')"
        )
        op.execute(
            f"CREATE TRIGGER {fts_name}_ai AFTER INSERT ON {base_table} BEGIN "
            f"INSERT INTO {fts_name}(rowid, entity_id, {col_list}) "
            f"VALUES (NEW.rowid, NEW.id, {new_vals}); "
            "END"
        )
        op.execute(
            f"CREATE TRIGGER {fts_name}_ad AFTER DELETE ON {base_table} BEGIN "
            f"DELETE FROM {fts_name} WHERE rowid = OLD.rowid; "
            "END"
        )
        op.execute(
            f"CREATE TRIGGER {fts_name}_au AFTER UPDATE OF {col_list} ON {base_table} BEGIN "
            f"DELETE FROM {fts_name} WHERE rowid = OLD.rowid; "
            f"INSERT INTO {fts_name}(rowid, entity_id, {col_list}) "
            f"VALUES (NEW.rowid, NEW.id, {new_vals}); "
            "END"
        )
        op.execute(
            f"INSERT INTO {fts_name}(rowid, entity_id, {col_list}) "
            f"SELECT rowid, id, {select_vals} FROM {base_table}"
        )


def _downgrade_sqlite() -> None:
    for fts_name, _base_table, _cols in reversed(_SQLITE_FTS_SPECS):
        op.execute(f"DROP TRIGGER IF EXISTS {fts_name}_au")
        op.execute(f"DROP TRIGGER IF EXISTS {fts_name}_ad")
        op.execute(f"DROP TRIGGER IF EXISTS {fts_name}_ai")
        op.execute(f"DROP TABLE IF EXISTS {fts_name}")


def _upgrade_postgresql() -> None:
    op.execute(
        "ALTER TABLE materials "
        "ADD COLUMN search_tsv tsvector GENERATED ALWAYS AS ("
        "setweight(to_tsvector('simple', coalesce(title, '')), 'A') || "
        "setweight(to_tsvector('simple', coalesce(body, '')), 'B')"
        ") STORED"
    )
    op.execute("CREATE INDEX ix_materials_search_tsv ON materials USING gin (search_tsv)")
    op.execute("CREATE INDEX ix_materials_tags_gin ON materials USING gin (tags jsonb_path_ops)")

    op.execute(
        "ALTER TABLE contents "
        "ADD COLUMN search_tsv tsvector GENERATED ALWAYS AS ("
        "setweight(to_tsvector('simple', coalesce(title, '')), 'A') || "
        "setweight(to_tsvector('simple', coalesce(summary, '')), 'B') || "
        "setweight(to_tsvector('simple', coalesce(body_md, '')), 'C')"
        ") STORED"
    )
    op.execute("CREATE INDEX ix_contents_search_tsv ON contents USING gin (search_tsv)")
    op.execute("CREATE INDEX ix_contents_topics_gin ON contents USING gin (topics jsonb_path_ops)")

    op.execute(
        "ALTER TABLE bookmarks "
        "ADD COLUMN search_tsv tsvector GENERATED ALWAYS AS ("
        "setweight(to_tsvector('simple', coalesce(title, '')), 'A') || "
        "setweight(to_tsvector('simple', coalesce(author, '')), 'B') || "
        "setweight(to_tsvector('simple', coalesce(excerpt, '')), 'C') || "
        "setweight(to_tsvector('simple', "
        "coalesce(hook, '') || ' ' || coalesce(structure, '') || ' ' || coalesce(takeaway, '')), 'B')"
        ") STORED"
    )
    op.execute("CREATE INDEX ix_bookmarks_search_tsv ON bookmarks USING gin (search_tsv)")
    op.execute("CREATE INDEX ix_bookmarks_topics_gin ON bookmarks USING gin (topics jsonb_path_ops)")

    op.execute("CREATE INDEX ix_ideas_topics_gin ON ideas USING gin (topics jsonb_path_ops)")


def _downgrade_postgresql() -> None:
    op.execute("DROP INDEX IF EXISTS ix_ideas_topics_gin")
    op.execute("DROP INDEX IF EXISTS ix_bookmarks_topics_gin")
    op.execute("DROP INDEX IF EXISTS ix_bookmarks_search_tsv")
    op.execute("ALTER TABLE bookmarks DROP COLUMN IF EXISTS search_tsv")
    op.execute("DROP INDEX IF EXISTS ix_contents_topics_gin")
    op.execute("DROP INDEX IF EXISTS ix_contents_search_tsv")
    op.execute("ALTER TABLE contents DROP COLUMN IF EXISTS search_tsv")
    op.execute("DROP INDEX IF EXISTS ix_materials_tags_gin")
    op.execute("DROP INDEX IF EXISTS ix_materials_search_tsv")
    op.execute("ALTER TABLE materials DROP COLUMN IF EXISTS search_tsv")


def upgrade() -> None:
    dialect = op.get_context().dialect.name
    if dialect == "sqlite":
        _upgrade_sqlite()
    elif dialect == "postgresql":
        _upgrade_postgresql()
    else:
        raise RuntimeError(f"unsupported dialect for migration 0014: {dialect}")


def downgrade() -> None:
    dialect = op.get_context().dialect.name
    if dialect == "sqlite":
        _downgrade_sqlite()
    elif dialect == "postgresql":
        _downgrade_postgresql()
    else:
        raise RuntimeError(f"unsupported dialect for migration 0014: {dialect}")
