"""The portability primitives behave the same on both databases (docs/03 §2)."""

import threading
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, StatementError

from banyan import migrate
from banyan.db import sqlite
from banyan.db.base import Database
from banyan.db.ops import upsert
from banyan.ids import new_id
from banyan.models import Job


def test_new_id_is_a_plain_uuid7() -> None:
    ids = [new_id() for _ in range(50)]
    assert all(type(i) is uuid.UUID and i.version == 7 for i in ids)
    assert len(set(ids)) == 50


def test_utc_datetime_round_trips_as_aware_utc(db: Database) -> None:
    shanghai = timezone(timedelta(hours=8))
    moment = datetime(2026, 12, 2, 9, 30, 15, 123456, tzinfo=shanghai)
    with db.session() as session:
        job = Job(type="t", run_after=moment)
        session.add(job)
        session.commit()
        job_id = job.id
    with db.read_session() as session:
        stored = session.get_one(Job, job_id)
        assert stored.run_after == moment
        assert stored.run_after.tzinfo == UTC
        assert stored.run_after.hour == 1


def test_utc_datetime_rejects_naive_values(db: Database) -> None:
    with db.session() as session:
        session.add(Job(type="t", run_after=datetime(2026, 12, 2, 9, 30)))
        with pytest.raises(StatementError, match="timezone-aware"):
            session.commit()


def test_utc_datetime_compares_correctly_in_queries(db: Database) -> None:
    base = datetime(2026, 12, 2, tzinfo=UTC)
    with db.session() as session:
        for hours in (1, 2, 3):
            session.add(Job(type="t", run_after=base + timedelta(hours=hours)))
        session.commit()
        later = session.scalars(
            select(Job.run_after).where(Job.run_after > base + timedelta(hours=1, minutes=30))
        )
        assert sorted(later) == [base + timedelta(hours=2), base + timedelta(hours=3)]


def _row(key: str, payload: dict[str, int]) -> dict[str, object]:
    now = datetime.now(UTC)
    return {
        "id": new_id(),
        "type": "t",
        "payload": payload,
        "state": "queued",
        "run_after": now,
        "attempts": 0,
        "max_attempts": 3,
        "idempotency_key": key,
        "created_at": now,
    }


def test_upsert_inserts_updates_and_ignores(db: Database) -> None:
    with db.session() as session:
        upsert(session, Job, _row("k1", {"v": 1}), conflict_cols=["idempotency_key"], update_cols=["payload"])
        upsert(session, Job, _row("k1", {"v": 2}), conflict_cols=["idempotency_key"], update_cols=["payload"])
        upsert(session, Job, _row("k1", {"v": 3}), conflict_cols=["idempotency_key"])
        upsert(session, Job, [_row("k2", {"v": 9}), _row("k3", {"v": 9})], conflict_cols=["idempotency_key"])
        session.commit()
        rows = {key: payload for key, payload in session.execute(select(Job.idempotency_key, Job.payload))}
    assert rows == {"k1": {"v": 2}, "k2": {"v": 9}, "k3": {"v": 9}}


def test_models_match_migrations(database_url: str) -> None:
    migrate.check(database_url)


def test_schema_is_at_head(db: Database) -> None:
    info = migrate.status(db)
    assert info.up_to_date and info.current == migrate.head_revision()


def test_sqlite_foreign_keys_and_wal_are_on(sqlite_url: str) -> None:
    db = Database(sqlite_url)
    try:
        with db.engine.connect() as connection:
            assert sqlite.pragma(connection, "foreign_keys") == 1
            assert sqlite.pragma(connection, "journal_mode") == "wal"
            assert sqlite.json_supported(connection)
    finally:
        db.dispose()


def test_sqlite_read_then_write_transactions_wait_instead_of_failing(sqlite_url: str) -> None:
    """The P1 spike's finding. With pysqlite's deferred BEGIN, a transaction that reads and then
    writes gets "database is locked" as soon as another writer commits in between (busy_timeout
    cannot help a read snapshot that has gone stale): 168 of 200 such updates failed. BEGIN
    IMMEDIATE takes the write lock up front, so they queue and all succeed."""
    migrate.upgrade(sqlite_url)
    db = Database(sqlite_url)
    errors: list[Exception] = []
    try:
        with db.session() as session:
            counter = Job(type="counter")
            session.add(counter)
            session.commit()
            counter_id = counter.id

        def bump() -> None:
            for _ in range(25):
                try:
                    with db.session() as session:
                        job = session.get_one(Job, counter_id)  # read ...
                        job.attempts += 1  # ... then write
                        session.commit()
                except Exception as error:  # noqa: BLE001 - collected and asserted below
                    errors.append(error)

        threads = [threading.Thread(target=bump) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with db.read_session() as session:
            assert session.get_one(Job, counter_id).attempts == 200
    finally:
        db.dispose()
    assert errors == []


def test_sqlite_read_sessions_refuse_writes(sqlite_url: str) -> None:
    migrate.upgrade(sqlite_url)
    db = Database(sqlite_url)
    try:
        with db.read_session() as session:
            session.add(Job(type="sneaky"))
            with pytest.raises(OperationalError, match="readonly"):
                session.commit()
    finally:
        db.dispose()


def test_sqlite_refuses_memory_databases() -> None:
    with pytest.raises(ValueError, match="must be a file"):
        Database("sqlite:///:memory:")


def test_sqlite_backup_is_a_consistent_copy(sqlite_url: str, tmp_path) -> None:  # type: ignore[no-untyped-def]
    migrate.upgrade(sqlite_url)
    db = Database(sqlite_url)
    try:
        with db.session() as session:
            session.add(Job(type="kept"))
            session.commit()
        target = sqlite.backup_to(db.engine, tmp_path / "backups" / "snap.db")
    finally:
        db.dispose()
    copy = Database(f"sqlite:///{target}")
    try:
        with copy.read_session() as session:
            assert session.scalar(select(Job.type)) == "kept"
    finally:
        copy.dispose()
