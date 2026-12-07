"""Portable database export/import (SQLite <-> PostgreSQL 18) and SQLite backup/restore."""

import json
import stat
import warnings
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from banyan import audit, keys, migrate
from banyan.actors import Actor
from banyan.cli import main as cli
from banyan.crypto import Cipher
from banyan.db import transfer
from banyan.db.base import Base, Database
from banyan.ids import new_id
from banyan.models import (
    MANUAL_CHANNEL_ID,
    AccountChannel,
    AccountCredential,
    AccountSnapshot,
    AgentRun,
    ApiToken,
    Bookmark,
    Channel,
    Content,
    ContentVariant,
    ExtensionTask,
    Idea,
    Job,
    Material,
    MetricImport,
    PostMetricSnapshot,
    PublishJob,
    PublishTarget,
    Report,
    User,
    UserSession,
    VariantMedia,
    Webhook,
    WebhookDelivery,
    WordlistEntry,
)
from banyan.security import digest
from banyan.services import accounts, contents, ideas, identity, materials


def _seed_rich_dataset(db: Database, enc_key: str) -> dict[str, Any]:
    """Populate every persistent table with realistic Chinese + English data, self-FKs, and secrets."""
    cipher = Cipher(enc_key)
    account_secret = json.dumps({"bearer_token": "x-api-roundtrip-token-abc"})
    channel_secret = json.dumps({"env": {"MCP_API_TOKEN": "mcp-secret-token-xyz"}})
    webhook_secret = "whsec_roundtrip_signing_secret_987654321"
    now = datetime(2026, 12, 5, 14, 30, 15, 654321, tzinfo=UTC)

    with db.session() as session:
        admin = identity.create_user(
            session, username="admin", email="admin@example.com", password="x" * 12, display_name="管理员"
        )
        member = identity.create_user(
            session, username="writer", email="writer@example.com", password="y" * 12, display_name="创作者"
        )
        admin_actor = Actor.human(admin.id, "admin")

        session.add(
            UserSession(
                user_id=admin.id,
                token_hash=digest("sess-token-1"),
                expires_at=now + timedelta(days=30),
                created_at=now,
                last_seen_at=now,
                user_agent="BanyanTest/1.0",
            )
        )
        api_token = ApiToken(
            user_id=admin.id,
            name="agent-reader",
            token_hash=digest("api-token-1"),
            scopes=["read", "write"],
            allow_agent_submit=False,
            created_at=now,
        )
        session.add(api_token)
        session.flush()

        x_acc = accounts.create_account(
            session,
            admin_actor,
            platform="x",
            display_name="Banyan Official",
            handle="@banyan_app",
            positioning="Cross-posting updates",
            cadence="daily",
        )
        xhs_acc = accounts.create_account(
            session,
            admin_actor,
            platform="xiaohongshu",
            display_name="开源工具日记",
            handle="xhs_001",
            positioning="中文独立开发笔记",
            cadence="每周 3 篇",
        )

        x_cred = AccountCredential(
            id=new_id(),
            account_id=x_acc.id,
            kind="oauth",
            secret_enc=cipher.encrypt(account_secret),
            meta={"auth_mode": "oauth2", "secret_keys": ["bearer_token"]},
            expires_at=now + timedelta(days=30),
            created_at=now,
            rotated_at=None,
        )
        session.add(x_cred)

        mcp_chan = Channel(
            id=new_id(),
            owner_id=admin.id,
            name="Bilibili MCP",
            kind="mcp",
            is_shared=True,
            config_public={"transport": "http", "url": "http://127.0.0.1:18060/mcp"},
            config_enc=cipher.encrypt(channel_secret),
            enabled=True,
            health_status="ok",
            created_at=now,
            updated_at=now,
        )
        ext_chan = Channel(
            id=new_id(),
            owner_id=admin.id,
            name="Chrome Extension",
            kind="extension",
            is_shared=False,
            config_public={"paired_at": now.isoformat()},
            config_enc=None,
            enabled=True,
            health_status="ok",
            created_at=now,
            updated_at=now,
        )
        session.add_all([mcp_chan, ext_chan])
        session.flush()

        session.add(
            AccountChannel(
                account_id=x_acc.id,
                channel_id=mcp_chan.id,
                remote_account_id="remote-x-1",
                capabilities=["publish", "collect"],
                is_default_publish=True,
                is_default_collect=True,
                created_at=now,
            )
        )

        # Materials: parent image + derived crop (tests self-referential FK source_material_id!)
        parent_img = Material(
            id=new_id(),
            owner_id=admin.id,
            kind="image",
            title="Hero Cover 封面原图",
            file_path="media/01/orig.png",
            mime="image/png",
            size_bytes=2048,
            width=1600,
            height=900,
            sha256="a" * 64,
            tags=["封面", "cover"],
            license="licensed",
            license_expires_on=date(2027, 6, 30),
            created_at=now,
        )
        session.add(parent_img)
        session.flush()
        # Give child an id that could sort differently than parent if not FK-ordered.
        crop_img = Material(
            id=new_id(),
            owner_id=admin.id,
            kind="image",
            title="Hero Cover (3:4)",
            file_path="media/02/crop.png",
            mime="image/png",
            size_bytes=1024,
            width=900,
            height=1200,
            sha256="b" * 64,
            tags=["封面"],
            license="licensed",
            license_expires_on=date(2027, 6, 30),
            source_material_id=parent_img.id,
            crop_meta={
                "mode": "ratio",
                "ratio": "3:4",
                "box": {"x": 0, "y": 0, "width": 900, "height": 1200},
            },
            created_at=now + timedelta(seconds=1),
        )
        note_mat = Material(
            id=new_id(),
            owner_id=admin.id,
            kind="note",
            title="100% 原创开源工具",
            body="Banyan Notes for cross-posting workflow 效率提升",
            tags=["效率"],
            license="original",
            created_at=now + timedelta(seconds=2),
        )
        session.add_all([crop_img, note_mat])
        session.flush()

        idea = Idea(
            id=new_id(),
            owner_id=admin.id,
            title="一稿多发架构拆解",
            note="从 SQLite 迁移到 PostgreSQL 18",
            status="writing",
            topics=["架构", "postgres"],
            score=92,
            scheduled_for=date(2026, 12, 10),
            created_at=now,
            updated_at=now,
        )
        session.add(idea)
        session.flush()

        bm = Bookmark(
            id=new_id(),
            owner_id=admin.id,
            platform_code="x",
            url="https://x.com/author/status/42",
            author="@pg_expert",
            title="Full-text search at scale",
            excerpt="Combining tsvector GIN indexes with clean CJK fallback.",
            metrics={"views": 50000, "likes": 1200},
            hook="为什么中文全文检索总踩坑",
            structure="问题 -> 原理 -> 实测",
            takeaway="结论放第一句效果最好",
            topics=["数据库"],
            status="adapted",
            idea_id=idea.id,
            created_at=now,
            updated_at=now,
        )
        session.add(bm)

        content = Content(
            id=new_id(),
            owner_id=admin.id,
            title="Alpha 跨库迁移实战",
            summary="SQLite 到 PostgreSQL 零丢数迁移",
            body_md="使用 banyan db export 与 import 在两种数据库间无损迁移，支持 FTS5 与 tsvector。",
            content_type="dynamic",
            topics=["postgres", "迁移"],
            status="published",
            idea_id=idea.id,
            created_at=now,
            updated_at=now,
            published_at=now + timedelta(hours=1),
        )
        session.add(content)
        session.flush()

        variant = ContentVariant(
            id=new_id(),
            content_id=content.id,
            platform_code="x",
            title="",
            body="Migrating Banyan from SQLite to PostgreSQL 18 smoothly!",
            tags=["banyan", "postgres"],
            extra={"thread": ["Step 1: export", "Step 2: import"]},
            status="approved",
            version=2,
            validation={"ok": True, "issues": []},
            validation_ok=True,
            word_count={"title": 0, "body": 55},
            approved_by=admin.id,
            approved_at=now,
            created_at=now,
            updated_at=now,
        )
        session.add(variant)
        session.flush()

        session.add(VariantMedia(variant_id=variant.id, material_id=crop_img.id, position=0, role="cover"))
        session.add(WordlistEntry(owner_id=admin.id, list="sensitive", term="绝对第一", created_at=now))

        pjob = PublishJob(
            id=new_id(),
            content_id=content.id,
            created_by=admin.id,
            status="done",
            idempotency_key="idem-001",
            request_sha256="c" * 64,
            created_at=now,
            completed_at=now + timedelta(hours=1),
        )
        session.add(pjob)
        session.flush()

        ptarget = PublishTarget(
            id=new_id(),
            job_id=pjob.id,
            variant_id=variant.id,
            variant_version=2,
            account_id=x_acc.id,
            channel_id=MANUAL_CHANNEL_ID,
            state="success",
            post_url="https://x.com/banyan_app/status/999",
            external_id="999",
            payload={"body": "Migrating Banyan from SQLite to PostgreSQL 18 smoothly!"},
            payload_sha256="d" * 64,
            confirmed_by=admin.id,
            confirmed_at=now,
            confirmed_via="ui",
            published_at=now + timedelta(hours=1),
            attempts=1,
            logs=[{"at": now.isoformat(), "event": "published"}],
            created_at=now,
            updated_at=now,
        )
        session.add(ptarget)
        session.flush()

        session.add(
            ExtensionTask(
                channel_id=ext_chan.id,
                target_id=ptarget.id,
                state="published",
                platform_code="x",
                payload={"fields": ["body"]},
                unfilled=[],
                post_url="https://x.com/banyan_app/status/999",
                created_at=now,
                updated_at=now,
            )
        )
        metric_import = MetricImport(
            id=new_id(),
            owner_id=admin.id,
            kind="account_snapshots",
            file_name="x-growth-2026.csv",
            platform_code="x",
            account_id=x_acc.id,
            mapping={"日期": "captured_on", "粉丝数": "followers"},
            rows_total=2,
            rows_created=1,
            rows_updated=1,
            status="committed",
            created_at=now,
            committed_at=now + timedelta(seconds=5),
        )
        session.add(metric_import)
        session.flush()

        acc_snap = AccountSnapshot(
            id=new_id(),
            account_id=x_acc.id,
            captured_on=date(2026, 12, 5),
            followers=12345,
            following=321,
            posts_count=88,
            likes_total=54321,
            reads_total=None,
            collects_total=None,
            source="import",
            raw={"csv_row": 2},
            import_id=metric_import.id,
            created_by=admin.id,
            created_at=now + timedelta(seconds=5),
        )
        session.add(acc_snap)

        post_snap = PostMetricSnapshot(
            id=new_id(),
            target_id=ptarget.id,
            window_kind="d1",
            captured_at=now + timedelta(days=1),
            views=12345,
            likes=678,
            comments=45,
            shares=23,
            saves=89,
            source="manual",
            raw={"note": "day 1"},
            import_id=metric_import.id,
            created_by=admin.id,
            created_at=now + timedelta(days=1),
        )
        session.add(post_snap)

        webhook = Webhook(
            id=new_id(),
            name="Release Alerts",
            url="https://hooks.example.com/banyan",
            secret_enc=cipher.encrypt(webhook_secret),
            events=["publish.success", "publish.failed"],
            enabled=True,
            created_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        session.add(webhook)
        session.flush()

        session.add(
            WebhookDelivery(
                webhook_id=webhook.id,
                delivery_id=new_id(),
                event="publish.success",
                payload={"event": "publish.success"},
                attempt=1,
                success=True,
                status_code=200,
                duration_ms=42,
                created_at=now,
            )
        )

        report = Report(
            id=new_id(),
            owner_id=admin.id,
            period_start=date(2026, 11, 30),
            period_end=date(2026, 12, 6),
            body_md="# 周报（2026-11-30 ~ 2026-12-06）\n\n本周发布 1 篇内容。",
            data={"published_count": 1, "platforms": [{"platform_code": "x", "posts": 1}]},
            created_at=now,
        )
        session.add(report)

        orphan_token_id = new_id()
        agent_run_ok = AgentRun(
            id=new_id(),
            token_id=api_token.id,
            owner_id=admin.id,
            mcp_session_id="mcp-sess-001",
            tool="get_topic_context",
            arguments={"window": "d7", "days": 90},
            status="ok",
            error_code=None,
            result_summary="Returned 2 accounts and 1 top post",
            duration_ms=27,
            created_at=now,
        )
        agent_run_denied = AgentRun(
            id=new_id(),
            token_id=orphan_token_id,
            owner_id=member.id,
            mcp_session_id=None,
            tool="confirm_publish",
            arguments={"target_id": str(ptarget.id), "token": "[REDACTED]"},
            status="denied",
            error_code="HIGH_RISK_REQUIRES_UI",
            result_summary="Denied on high-risk platform",
            duration_ms=4,
            created_at=now + timedelta(seconds=3),
        )
        session.add_all([agent_run_ok, agent_run_denied])

        session.add(
            Job(
                type="demo.noop",
                payload={"hello": "世界"},
                idempotency_key="job-001",
                run_after=now,
                created_at=now,
            )
        )
        audit.record(
            session,
            admin_actor,
            "publish.confirm",
            target_type="publish_target",
            target_id=ptarget.id,
            job_id=str(pjob.id),
        )
        session.commit()

        return {
            "admin_id": admin.id,
            "member_id": member.id,
            "x_acc_id": x_acc.id,
            "x_cred_id": x_cred.id,
            "xhs_acc_id": xhs_acc.id,
            "mcp_chan_id": mcp_chan.id,
            "parent_img_id": parent_img.id,
            "crop_img_id": crop_img.id,
            "note_mat_id": note_mat.id,
            "content_id": content.id,
            "bookmark_id": bm.id,
            "metric_import_id": metric_import.id,
            "acc_snap_id": acc_snap.id,
            "post_snap_id": post_snap.id,
            "report_id": report.id,
            "agent_run_ok_id": agent_run_ok.id,
            "agent_run_denied_id": agent_run_denied.id,
            "orphan_token_id": orphan_token_id,
            "webhook_id": webhook.id,
            "account_secret": account_secret,
            "channel_secret": channel_secret,
            "webhook_secret": webhook_secret,
            "now": now,
        }


def _table_counts(db: Database) -> dict[str, int]:
    counts: dict[str, int] = {}
    with db.read_engine.connect() as conn:
        for tbl in Base.metadata.sorted_tables:
            counts[tbl.name] = int(conn.execute(select(func.count()).select_from(tbl)).scalar() or 0)
    return counts


def _assert_dataset_intact(db: Database, seeded: dict[str, Any], enc_key: str) -> None:
    cipher = Cipher(enc_key)
    admin_actor = Actor.human(seeded["admin_id"], "admin")

    with db.read_session() as session:
        # Encrypted fields decrypt identically
        cred = session.get_one(AccountCredential, seeded["x_cred_id"])
        assert cipher.decrypt(cred.secret_enc) == seeded["account_secret"]

        chan = session.get_one(Channel, seeded["mcp_chan_id"])
        assert chan.config_enc is not None
        assert cipher.decrypt(chan.config_enc) == seeded["channel_secret"]

        wh = session.get_one(Webhook, seeded["webhook_id"])
        assert cipher.decrypt(wh.secret_enc) == seeded["webhook_secret"]

        # Self-FK, dates, JSON, and timezone-aware UTC timestamps preserved verbatim
        crop = session.get_one(Material, seeded["crop_img_id"])
        assert crop.source_material_id == seeded["parent_img_id"]
        assert crop.license_expires_on == date(2027, 6, 30)
        assert crop.crop_meta is not None and crop.crop_meta["ratio"] == "3:4"

        content = session.get_one(Content, seeded["content_id"])
        assert content.created_at == seeded["now"]
        assert content.created_at.tzinfo == UTC

        # MetricImport, AccountSnapshot (preserving None reads_total), and PostMetricSnapshot.import_id
        imp = session.get_one(MetricImport, seeded["metric_import_id"])
        assert imp.status == "committed" and imp.rows_created == 1 and imp.rows_updated == 1
        assert imp.mapping == {"日期": "captured_on", "粉丝数": "followers"}

        acc_snap = session.get_one(AccountSnapshot, seeded["acc_snap_id"])
        assert acc_snap.captured_on == date(2026, 12, 5)
        assert acc_snap.followers == 12345 and acc_snap.reads_total is None
        assert acc_snap.import_id == seeded["metric_import_id"]

        post_snap = session.get_one(PostMetricSnapshot, seeded["post_snap_id"])
        assert post_snap.import_id == seeded["metric_import_id"]

        rep = session.get_one(Report, seeded["report_id"])
        assert rep.period_start == date(2026, 11, 30) and rep.period_end == date(2026, 12, 6)
        assert "周报" in rep.body_md and rep.data["published_count"] == 1
        assert rep.created_at == seeded["now"] and rep.created_at.tzinfo == UTC

        run_ok = session.get_one(AgentRun, seeded["agent_run_ok_id"])
        assert run_ok.tool == "get_topic_context" and run_ok.status == "ok"
        assert run_ok.mcp_session_id == "mcp-sess-001"
        assert run_ok.arguments == {"window": "d7", "days": 90}
        assert run_ok.duration_ms == 27 and run_ok.created_at == seeded["now"]
        assert run_ok.created_at.tzinfo == UTC

        run_denied = session.get_one(AgentRun, seeded["agent_run_denied_id"])
        assert run_denied.status == "denied" and run_denied.error_code == "HIGH_RISK_REQUIRES_UI"
        assert run_denied.token_id == seeded["orphan_token_id"]
        assert run_denied.arguments["token"] == "[REDACTED]"

        # FTS queries (English, Chinese/CJK, mixed, literal %) work identically on target DB
        for q, expected in [
            ("banyan notes", [seeded["note_mat_id"]]),
            ("100%", [seeded["note_mat_id"]]),
            ("开源工具", [seeded["note_mat_id"]]),
            ("Banyan 效率", [seeded["note_mat_id"]]),
        ]:
            rows, _ = materials.list_materials(session, admin_actor, materials.MaterialFilter(q=q))
            assert [r.id for r in rows] == expected, f"materials FTS mismatch on {db.dialect} for {q!r}"

        for q, expected in [
            ("alpha", [seeded["content_id"]]),
            ("postgresql tsvector", [seeded["content_id"]]),
            ("零丢数", [seeded["content_id"]]),
            ("FTS5 迁移", [seeded["content_id"]]),
        ]:
            rows_c, _ = contents.list_contents(session, admin_actor, contents.ContentFilter(q=q))
            assert [r.id for r in rows_c] == expected, f"contents FTS mismatch on {db.dialect} for {q!r}"

        for q, expected in [
            ("tsvector scale", [seeded["bookmark_id"]]),
            ("@pg_expert", [seeded["bookmark_id"]]),
            ("中文全文检索", [seeded["bookmark_id"]]),
            ("结论", [seeded["bookmark_id"]]),
        ]:
            rows_b, _ = ideas.list_bookmarks(session, admin_actor, ideas.BookmarkFilter(q=q))
            assert [r.id for r in rows_b] == expected, f"bookmarks FTS mismatch on {db.dialect} for {q!r}"


def test_sqlite_to_sqlite_export_import_roundtrip_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    enc_key = keys.new_encryption_key()
    src_url = f"sqlite:///{tmp_path / 'src.db'}"
    dst_url = f"sqlite:///{tmp_path / 'dst.db'}"
    dump_path = tmp_path / "banyan-export.zip"

    migrate.upgrade(src_url)
    migrate.upgrade(dst_url)

    src_db = Database(src_url)
    try:
        seeded = _seed_rich_dataset(src_db, enc_key)
        expected_counts = _table_counts(src_db)
        assert all(v > 0 for v in expected_counts.values())
    finally:
        src_db.dispose()

    # Export via CLI
    monkeypatch.setenv("BANYAN_DATABASE_URL", src_url)
    assert cli(["db", "export", str(dump_path)]) == 0
    assert "exported" in capsys.readouterr().out
    assert stat.S_IMODE(dump_path.stat().st_mode) == 0o600

    # Import into fresh migrated SQLite DB via CLI
    monkeypatch.setenv("BANYAN_DATABASE_URL", dst_url)
    assert cli(["db", "import", str(dump_path)]) == 0
    assert "imported" in capsys.readouterr().out

    dst_db = Database(dst_url)
    try:
        assert _table_counts(dst_db) == expected_counts
        _assert_dataset_intact(dst_db, seeded, enc_key)
    finally:
        dst_db.dispose()

    # Reversing materials.jsonl so derived crop precedes its source_material_id still imports cleanly
    reversed_dump = tmp_path / "reversed-materials.zip"
    with zipfile.ZipFile(dump_path, "r") as zin, zipfile.ZipFile(reversed_dump, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "tables/materials.jsonl":
                lines = [ln for ln in data.decode("utf-8").splitlines() if ln.strip()]
                data = ("\n".join(reversed(lines)) + "\n").encode("utf-8")
            zout.writestr(item, data)
    rev_url = f"sqlite:///{tmp_path / 'rev.db'}"
    migrate.upgrade(rev_url)
    rev_db = Database(rev_url)
    try:
        transfer.import_database(rev_db, reversed_dump)
        assert _table_counts(rev_db) == expected_counts
        _assert_dataset_intact(rev_db, seeded, enc_key)
    finally:
        rev_db.dispose()


def test_sqlite_postgres_bidirectional_roundtrip(db: Database, tmp_path: Path) -> None:
    if db.dialect != "postgresql":
        pytest.skip("bidirectional SQLite <-> PostgreSQL round-trip runs on the postgresql fixture")

    enc_key = keys.new_encryption_key()
    sqlite_src_url = f"sqlite:///{tmp_path / 'src.db'}"
    sqlite_rt_url = f"sqlite:///{tmp_path / 'roundtrip.db'}"
    dump_sq_to_pg = tmp_path / "sq-to-pg.zip"
    dump_pg_to_sq = tmp_path / "pg-to-sq.zip"

    # 1. Seed SQLite and export
    migrate.upgrade(sqlite_src_url)
    sq_db = Database(sqlite_src_url)
    try:
        seeded = _seed_rich_dataset(sq_db, enc_key)
        expected_counts = _table_counts(sq_db)
        _assert_dataset_intact(sq_db, seeded, enc_key)
        exp1 = transfer.export_database(sq_db, dump_sq_to_pg)
        assert exp1.dialect == "sqlite" and exp1.table_counts == expected_counts
    finally:
        sq_db.dispose()

    # 2. Import SQLite dump into the clean migrated PostgreSQL 18 DB and verify!
    imp1 = transfer.import_database(db, dump_sq_to_pg)
    assert imp1.source_dialect == "sqlite" and imp1.target_dialect == "postgresql"
    assert _table_counts(db) == expected_counts
    _assert_dataset_intact(db, seeded, enc_key)

    # 3. Export back out of PostgreSQL 18!
    exp2 = transfer.export_database(db, dump_pg_to_sq)
    assert exp2.dialect == "postgresql" and exp2.table_counts == expected_counts

    # 4. Import PG dump into a brand-new SQLite DB and verify identical data, secrets, and FTS!
    migrate.upgrade(sqlite_rt_url)
    rt_db = Database(sqlite_rt_url)
    try:
        imp2 = transfer.import_database(rt_db, dump_pg_to_sq)
        assert imp2.source_dialect == "postgresql" and imp2.target_dialect == "sqlite"
        assert _table_counts(rt_db) == expected_counts
        _assert_dataset_intact(rt_db, seeded, enc_key)
    finally:
        rt_db.dispose()


def test_import_refuses_populated_db_schema_mismatch_and_corrupt_archives(tmp_path: Path) -> None:
    src_url = f"sqlite:///{tmp_path / 'src.db'}"
    dst_url = f"sqlite:///{tmp_path / 'dst.db'}"
    unmigrated_url = f"sqlite:///{tmp_path / 'empty.db'}"
    dump = tmp_path / "dump.zip"

    migrate.upgrade(src_url)
    migrate.upgrade(dst_url)

    src_db = Database(src_url)
    try:
        with src_db.session() as session:
            identity.create_user(
                session, username="user1", email="u1@example.com", password="x" * 12, display_name="U1"
            )
            session.commit()
        transfer.export_database(src_db, dump)
    finally:
        src_db.dispose()

    # Unmigrated target refused
    empty_db = Database(unmigrated_url)
    try:
        with pytest.raises(transfer.SchemaMismatchError, match="not migrated"):
            transfer.import_database(empty_db, dump)
    finally:
        empty_db.dispose()

    # Populated target refused without --force, original data kept
    dst_db = Database(dst_url)
    try:
        with dst_db.session() as session:
            identity.create_user(
                session, username="existing", email="e@example.com", password="x" * 12, display_name="E"
            )
            session.commit()

        with pytest.raises(transfer.TargetNotEmptyError, match="not empty"):
            transfer.import_database(dst_db, dump)

        # Corrupt archive with --force rolls back without clobbering existing data!
        bad_dump = tmp_path / "bad.zip"
        with zipfile.ZipFile(dump, "r") as zin, zipfile.ZipFile(bad_dump, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "tables/users.jsonl":
                    data = b"not-valid-json\n"
                zout.writestr(item, data)
        with pytest.raises(transfer.TransferError, match="invalid JSON"):
            transfer.import_database(dst_db, bad_dump, force=True)
        with dst_db.read_session() as session:
            assert session.scalar(select(User.username)) == "existing"

        # --force with valid archive replaces data cleanly
        transfer.import_database(dst_db, dump, force=True)
        with dst_db.read_session() as session:
            assert session.scalar(select(User.username)) == "user1"

        # Schema revision mismatch refused
        wrong_rev = tmp_path / "wrong-rev.zip"
        with zipfile.ZipFile(dump, "r") as zin, zipfile.ZipFile(wrong_rev, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == transfer.MANIFEST_NAME:
                    m = json.loads(data)
                    m["alembic_revision"] = "0013"
                    data = json.dumps(m).encode()
                zout.writestr(item, data)
        with pytest.raises(transfer.SchemaMismatchError, match="revision mismatch"):
            transfer.import_database(dst_db, wrong_rev, force=True)

        # Path traversal archive refused
        traversal = tmp_path / "traversal.zip"
        with zipfile.ZipFile(traversal, "w") as zout:
            zout.writestr(transfer.MANIFEST_NAME, json.dumps({"format": transfer.EXPORT_FORMAT}))
            zout.writestr("../evil.jsonl", "{}\n")
        with pytest.raises(transfer.TransferError, match="unexpected archive entry"):
            transfer.import_database(dst_db, traversal, force=True)

        # Duplicate ZIP entry names refused
        dup_zip = tmp_path / "dup.zip"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(dup_zip, "w") as zout:
                zout.writestr(transfer.MANIFEST_NAME, "{}")
                zout.writestr(transfer.MANIFEST_NAME, "{}")
        with pytest.raises(transfer.TransferError, match="duplicate entries"):
            transfer.import_database(dst_db, dup_zip, force=True)
    finally:
        dst_db.dispose()


def test_sqlite_backup_and_restore_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("BANYAN_DATABASE_URL", raising=False)
    data_dir = tmp_path / "data"
    snap = tmp_path / "snap.db"

    assert cli(["db", "upgrade", "--data-dir", str(data_dir)]) == 0
    db_url = f"sqlite:///{(data_dir / 'banyan.db').resolve()}"
    db = Database(db_url)
    try:
        with db.session() as session:
            u = identity.create_user(
                session, username="kept", email="kept@example.com", password="x" * 12, display_name="Kept"
            )
            materials.create_text(
                session, Actor.human(u.id, "admin"), kind="note", title="Restored Note", body="Find me"
            )
            session.commit()
    finally:
        db.dispose()

    assert cli(["db", "backup", "--data-dir", str(data_dir), "--output", str(snap)]) == 0
    capsys.readouterr()

    # Mutate database after backup
    db = Database(db_url)
    try:
        with db.session() as session:
            u = session.scalar(select(User))
            assert u is not None
            u.display_name = "Mutated"
            session.commit()
    finally:
        db.dispose()

    # Refuses overwrite without --force
    assert cli(["db", "restore", "--data-dir", str(data_dir), str(snap)]) == 1
    assert "--force" in capsys.readouterr().err

    # Restores with --force and takes a safety backup first
    assert cli(["db", "restore", "--data-dir", str(data_dir), "--force", str(snap)]) == 0
    out = capsys.readouterr().out
    assert "previous database backed up" in out and "restored" in out

    db = Database(db_url)
    try:
        with db.read_session() as session:
            u = session.scalar(select(User))
            assert u is not None and u.display_name == "Kept"
            rows, _ = materials.list_materials(
                session, Actor.human(u.id, "admin"), materials.MaterialFilter(q="restored")
            )
            assert len(rows) == 1
    finally:
        db.dispose()

    # Rejects corrupt backup file
    bad = tmp_path / "not-sqlite.db"
    bad.write_text("definitely not sqlite")
    assert cli(["db", "restore", "--data-dir", str(data_dir), "--force", str(bad)]) == 1

    # Backup path with URI-special characters (#, ?, %) restores cleanly without creating stray files
    special_snap = tmp_path / "snap#1?v=100%.db"
    special_snap.write_bytes(snap.read_bytes())
    # Corrupt the live target database on disk to verify restore recovers over a corrupt SQLite file
    live_db_path = (data_dir / "banyan.db").resolve()
    corrupt_bytes = b"corrupt-sqlite-header-payload"
    live_db_path.write_bytes(corrupt_bytes)
    assert cli(["db", "restore", "--data-dir", str(data_dir), "--force", str(special_snap)]) == 0
    restore_out = capsys.readouterr().out
    assert "previous database backed up to" in restore_out and "restored" in restore_out
    # No stray file truncated at '#' was created
    assert not (tmp_path / "snap").exists()
    # The safety backup preserved the corrupt bytes for forensics
    backup_files = sorted((data_dir / "backups").glob("*-before-restore.db"))
    assert backup_files and backup_files[-1].read_bytes() == corrupt_bytes
    # Restored DB is intact and searchable
    db = Database(db_url)
    try:
        with db.read_session() as session:
            u = session.scalar(select(User))
            assert u is not None and u.display_name == "Kept"
            rows, _ = materials.list_materials(
                session, Actor.human(u.id, "admin"), materials.MaterialFilter(q="restored")
            )
            assert len(rows) == 1
    finally:
        db.dispose()

    # Rejects PostgreSQL with exit code 2
    monkeypatch.setenv("BANYAN_DATABASE_URL", "postgresql+psycopg://banyan:banyan@127.0.0.1:5434/banyan")
    assert cli(["db", "restore", str(snap)]) == 2
