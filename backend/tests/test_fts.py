"""Full-text search (SQLite FTS5 + PostgreSQL tsvector/GIN) and pool/check diagnostics (docs/03 §6–§7)."""

import os
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.pool import NullPool

from banyan import migrate
from banyan.actors import Actor
from banyan.cli import main as cli
from banyan.config import Settings
from banyan.db import postgres, sqlite
from banyan.db.base import Database
from banyan.services import contents, ideas, identity, materials


def _make_actors(db: Database) -> tuple[Actor, Actor]:
    with db.session() as session:
        alice = identity.create_user(
            session, username="alice", email="alice@example.com", password="x" * 12, display_name="Alice"
        )
        bob = identity.create_user(
            session, username="bob", email="bob@example.com", password="x" * 12, display_name="Bob"
        )
        session.commit()
        return Actor.human(alice.id, "admin"), Actor.human(bob.id, "member")


def test_fts_schema_and_db_check_diagnostics(
    db: Database, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    info = migrate.status(db)
    assert info.up_to_date
    if db.dialect == "sqlite":
        assert "fts5 (" in info.fts
        assert "materials_fts" in info.fts
        assert "contents_fts" in info.fts
        assert "bookmarks_fts" in info.fts
        assert "journal_mode=wal" in info.pool
        assert info.json_ok
    else:
        assert "tsvector+gin (bookmarks, contents, materials)" == info.fts
        assert "size=5" in info.pool
        assert "max_overflow=10" in info.pool
        assert "recycle=1800s" in info.pool
        assert "timeout=30s" in info.pool
        assert "pre_ping=on" in info.pool
        assert "statement_timeout=30000ms" in info.pool

    monkeypatch.setenv("BANYAN_DATABASE_URL", db.url)
    assert cli(["db", "check"]) == 0
    out = capsys.readouterr().out
    assert f"dialect:   {db.dialect}" in out
    assert "fts:" in out
    assert "pool:" in out


def test_postgres_pool_tuning_settings() -> None:
    pg_url = os.environ.get("BANYAN_TEST_DATABASE_URL", "")
    if not pg_url:
        pytest.skip("set BANYAN_TEST_DATABASE_URL to test PostgreSQL pool tuning")
    settings = Settings(
        database_url=pg_url,
        db_pool_size=8,
        db_max_overflow=12,
        db_pool_recycle=900,
        db_pool_timeout=15,
        db_statement_timeout_ms=45_000,
    )
    db = Database.from_settings(settings)
    try:
        summary = db.pool_summary()
        assert "size=8" in summary
        assert "max_overflow=12" in summary
        assert "recycle=900s" in summary
        assert "timeout=15s" in summary
        assert "pre_ping=on" in summary
        assert "statement_timeout=45000ms" in summary
        with db.engine.connect() as connection:
            timeout = connection.exec_driver_sql("SHOW statement_timeout").scalar()
            assert timeout == "45s"
            assert postgres.server_version_ok(connection)
    finally:
        db.dispose()


def test_fts_materials_english_cjk_mixed_updates_and_isolation(db: Database) -> None:
    alice, bob = _make_actors(db)
    with db.session() as session:
        m1 = materials.create_text(
            session, alice, kind="note", title="Banyan 开源工具", body="100% 原创自媒体效率方法"
        )
        m2 = materials.create_text(
            session, alice, kind="hook", title="Growth Notes", body="Start with the result and hook readers"
        )
        m3 = materials.create_text(
            session, alice, kind="note", title="100 Plain", body="No percent sign here; keynote speaker"
        )
        m4 = materials.create_text(
            session, alice, kind="note", title="Soft Deleted", body="Banyan secret draft"
        )
        materials.delete_material(session, alice, m4.id)
        # Bob's material with the same keywords must never leak into Alice's search.
        materials.create_text(session, bob, kind="note", title="Banyan 开源工具", body="Bob private note")
        session.commit()
        m1_id, m2_id, m3_id = m1.id, m2.id, m3.id

    def search_ids(q: str, **extra: Any) -> tuple[list[Any], int]:
        with db.read_session() as session:
            rows, total = materials.list_materials(session, alice, materials.MaterialFilter(q=q, **extra))
            return [r.id for r in rows], total

    # English single-word, prefix, multi-word across title+body, case-insensitive
    assert search_ids("banyan") == ([m1_id], 1)
    assert search_ids("growth hook") == ([m2_id], 1)
    assert search_ids("note") == ([m2_id], 1)  # matches Notes (prefix), does NOT match keynote
    assert search_ids("100") == ([m3_id, m1_id], 2)
    assert search_ids("100%") == ([m1_id], 1)  # literal %, not wildcard

    # Chinese / CJK (1, 2, 4 chars + multi-term) and mixed English+CJK
    assert search_ids("原") == ([m1_id], 1)
    assert search_ids("效率") == ([m1_id], 1)
    assert search_ids("开源工具") == ([m1_id], 1)
    assert search_ids("开源 效率") == ([m1_id], 1)
    assert search_ids("Banyan 效率") == ([m1_id], 1)

    # FTS operator / syntax-injection terms never raise SQL errors
    assert search_ids("and") == ([m2_id], 1)
    assert search_ids("OR") == ([], 0)
    assert search_ids('foo "bar" OR baz* (test) : ^ -') == ([], 0)
    # Whitespace-only q returns all non-deleted materials owned by Alice
    rows, total = search_ids("   ")
    assert total == 3 and set(rows) == {m1_id, m2_id, m3_id}

    # Pagination & total preserved
    paged_ids, paged_total = search_ids("100", limit=1, offset=1)
    assert paged_total == 2 and paged_ids == [m1_id]

    # UPDATE syncs the FTS index immediately
    with db.session() as session:
        materials.update_material(
            session, alice, m2_id, {"title": "Updated Analytics", "body": "Fresh workflow metrics"}
        )
        session.commit()
    assert search_ids("growth") == ([], 0)
    assert search_ids("analytics workflow") == ([m2_id], 1)


def test_fts_contents_english_cjk_summary_and_updates(db: Database) -> None:
    alice, bob = _make_actors(db)
    with db.session() as session:
        c1 = contents.create_content(
            session,
            alice,
            content_type="article",
            title="Alpha 发布指南",
            summary="PostgreSQL 与 SQLite 全文检索对比",
            body_md="使用 FTS5 和 tsvector 实现双引擎一致搜索",
            platforms=["zhihu"],
        )
        c2 = contents.create_content(
            session,
            alice,
            content_type="dynamic",
            title="Beta Launch",
            summary="Quick update",
            body_md="Cross-post notes for Alpha release",
            platforms=["x"],
        )
        c3 = contents.create_content(
            session, alice, content_type="dynamic", title="Deleted Alpha", body_md="Gone", platforms=["x"]
        )
        contents.delete_content(session, alice, c3.id)
        contents.create_content(
            session, bob, content_type="dynamic", title="Alpha Bob", body_md="Private", platforms=["x"]
        )
        session.commit()
        c1_id, c2_id = c1.id, c2.id

    def search_ids(q: str) -> list[Any]:
        with db.read_session() as session:
            rows, total = contents.list_contents(session, alice, contents.ContentFilter(q=q))
            assert total == len(rows)
            return [r.id for r in rows]

    assert set(search_ids("alpha")) == {c1_id, c2_id}
    assert search_ids("postgresql tsvector") == [c1_id]  # spans summary + body_md
    assert search_ids("全文检索") == [c1_id]
    assert search_ids("双引擎 搜索") == [c1_id]
    assert search_ids("FTS5 双引擎") == [c1_id]

    with db.session() as session:
        contents.update_content(session, alice, c2_id, {"summary": "Revised benchmark summary"})
        session.commit()
    assert search_ids("benchmark") == [c2_id]
    assert search_ids("quick") == []


def test_fts_bookmarks_all_fields_and_delete(db: Database) -> None:
    alice, bob = _make_actors(db)
    with db.session() as session:
        b1 = ideas.create_bookmark(
            session,
            alice,
            url="https://x.com/writer/status/101",
            platform_code="x",
            author="@tech_writer",
            title="How I scaled newsletters",
            excerpt="Consistent cadence beats viral spikes.",
            hook="开头抛反常识数据",
            structure="背景 -> 拆解三步 -> 行动清单",
            takeaway="结论放第一句最抓人",
        )
        b2 = ideas.create_bookmark(
            session,
            alice,
            url="https://zhihu.com/p/202",
            platform_code="zhihu",
            author="架构师笔记",
            title="PostgreSQL 生产调优",
            excerpt="连接池与 GIN 索引实战经验",
        )
        ideas.create_bookmark(
            session, bob, url="https://x.com/bob/status/1", title="How I scaled newsletters"
        )
        session.commit()
        b1_id, b2_id = b1.id, b2.id

    def search_ids(q: str) -> list[Any]:
        with db.read_session() as session:
            rows, total = ideas.list_bookmarks(session, alice, ideas.BookmarkFilter(q=q))
            assert total == len(rows)
            return [r.id for r in rows]

    assert search_ids("newsletters cadence") == [b1_id]
    assert search_ids("@tech_writer") == [b1_id]
    assert search_ids("反常识") == [b1_id]
    assert search_ids("拆解三步") == [b1_id]
    assert search_ids("结论") == [b1_id]
    assert search_ids("PostgreSQL 调优") == [b2_id]
    assert search_ids("GIN 索引") == [b2_id]

    with db.session() as session:
        ideas.delete_bookmark(session, alice, b1_id)
        session.commit()
    assert search_ids("newsletters") == []
    assert search_ids("结论") == []


def test_sqlite_fts_backfill_downgrade_and_like_fallback(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'fts_mig.db'}"
    db = Database(url, poolclass=NullPool, for_migrations=True)
    try:
        # Upgrade to 0013 (before FTS5), insert data, then upgrade to 0014 and verify backfill.
        with db.engine.connect() as connection:
            cfg = migrate.alembic_config()
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "0013")

        with db.session() as session:
            alice = identity.create_user(
                session, username="alice", email="alice@example.com", password="x" * 12, display_name="Alice"
            )
            actor = Actor.human(alice.id, "admin")
            mat = materials.create_text(
                session, actor, kind="note", title="Preexisting 指南", body="Legacy English text"
            )
            cnt = contents.create_content(
                session, actor, content_type="dynamic", title="Backfilled Draft", body_md="迁移前内容"
            )
            bm = ideas.create_bookmark(
                session, actor, url="https://example.com/old", title="Old Bookmark", takeaway="旧结论"
            )
            session.commit()
            mat_id, cnt_id, bm_id = mat.id, cnt.id, bm.id

        # While still at 0013 (no FTS5 tables), search gracefully falls back to LIKE.
        with db.read_session() as session:
            rows, _ = materials.list_materials(session, actor, materials.MaterialFilter(q="legacy"))
            assert [r.id for r in rows] == [mat_id]

        # Upgrade to head (0014): backfill populates FTS5 virtual tables.
        migrate.upgrade(url)
        migrate.check(url)
        with db.read_session() as session:
            assert [
                r.id
                for r in materials.list_materials(session, actor, materials.MaterialFilter(q="legacy"))[0]
            ] == [mat_id]
            assert [
                r.id
                for r in contents.list_contents(session, actor, contents.ContentFilter(q="backfilled"))[0]
            ] == [cnt_id]
            assert [
                r.id for r in ideas.list_bookmarks(session, actor, ideas.BookmarkFilter(q="旧结论"))[0]
            ] == [bm_id]

        # Downgrade to 0013 drops FTS5 tables and triggers cleanly; re-upgrade restores them.
        with db.engine.connect() as connection:
            cfg = migrate.alembic_config()
            cfg.attributes["connection"] = connection
            command.downgrade(cfg, "0013")
            assert sqlite.fts_tables_present(connection) == ()
            triggers = (
                connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE '%_fts_%'")
                )
                .scalars()
                .all()
            )
            assert triggers == []

        migrate.upgrade(url)
        migrate.check(url)
        with db.read_session() as session:
            assert [
                r.id
                for r in materials.list_materials(session, actor, materials.MaterialFilter(q="legacy"))[0]
            ] == [mat_id]
    finally:
        db.dispose()
