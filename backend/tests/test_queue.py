"""The job queue, including the P1 spike: concurrent claims never hand out a job twice."""

import multiprocessing
import threading
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from banyan.db import queue
from banyan.db.base import Database
from banyan.models import Job

from queue_helpers import drain


def _fill(db: Database, count: int) -> set[str]:
    with db.session() as session:
        ids = {str(queue.enqueue(session, "t", {"i": i})) for i in range(count)}
        session.commit()
    return ids


def test_enqueue_with_the_same_key_returns_the_existing_job(db: Database) -> None:
    with db.session() as session:
        first = queue.enqueue(session, "t", {"a": 1}, idempotency_key="t:1:0")
        second = queue.enqueue(session, "t", {"a": 2}, idempotency_key="t:1:0")
        session.commit()
        assert first == second
        assert session.scalar(select(func.count()).select_from(Job)) == 1


def test_claim_takes_due_jobs_oldest_first(db: Database) -> None:
    now = datetime.now(UTC)
    with db.session() as session:
        later = queue.enqueue(session, "t", run_after=now + timedelta(hours=1))
        older = queue.enqueue(session, "t", run_after=now - timedelta(minutes=2))
        newer = queue.enqueue(session, "t", run_after=now - timedelta(minutes=1))
        session.commit()
    got = [queue.claim(db, "w", now=now) for _ in range(3)]
    assert [g.id if g else None for g in got] == [older, newer, None]
    assert got[0] is not None and got[0].attempts == 1
    assert queue.claim(db, "w", now=now + timedelta(hours=2)) is not None  # `later` becomes due
    assert later


def test_failures_retry_with_backoff_then_die(db: Database) -> None:
    with db.session() as session:
        job_id = queue.enqueue(session, "t", max_attempts=2)
        session.commit()
    assert queue.claim(db, "w") is not None
    assert queue.fail(db, job_id, "w", "boom") == "queued"
    with db.read_session() as session:
        assert session.get_one(Job, job_id).run_after > datetime.now(UTC)
    assert queue.claim(db, "w") is None  # backing off
    assert queue.claim(db, "w", now=datetime.now(UTC) + timedelta(hours=1)) is not None
    assert queue.fail(db, job_id, "w", "boom again") == "dead"


def test_a_non_retriable_failure_ends_failed(db: Database) -> None:
    with db.session() as session:
        job_id = queue.enqueue(session, "t")
        session.commit()
    queue.claim(db, "w")
    assert queue.fail(db, job_id, "w", "pointless", retry=False) == "failed"


def test_a_worker_that_lost_its_job_cannot_record_an_outcome(db: Database) -> None:
    with db.session() as session:
        once = queue.enqueue(session, "publish.submit", max_attempts=1)
        again = queue.enqueue(session, "t", max_attempts=3)
        session.commit()
    queue.claim(db, "slow")
    queue.claim(db, "slow")
    with db.session() as session:
        session.execute(update(Job).values(heartbeat_at=datetime.now(UTC) - timedelta(hours=1)))
        session.commit()
    queue.recover_stale(db, timedelta(minutes=10))  # `once` is dead, `again` is requeued
    retaken = queue.claim(db, "fast")
    assert retaken is not None and retaken.id == again

    assert queue.complete(db, once, "slow") is False
    assert queue.fail(db, again, "slow", "late") == queue.LOST
    assert queue.heartbeat(db, again, "slow") is False
    assert queue.complete(db, again, "fast") is True
    with db.read_session() as session:
        assert session.get_one(Job, once).state == "dead"
        assert session.get_one(Job, again).state == "done"


def test_backoff_doubles_and_is_capped() -> None:
    base = timedelta(seconds=30)
    assert [queue.backoff(n, base) for n in (1, 2, 3)] == [base, base * 2, base * 4]
    assert queue.backoff(30, base) == queue.MAX_BACKOFF


def test_stale_jobs_are_requeued_or_declared_dead(db: Database) -> None:
    with db.session() as session:
        retriable = queue.enqueue(session, "t", max_attempts=3)
        single_shot = queue.enqueue(session, "publish.submit", max_attempts=1)
        session.commit()
    queue.claim(db, "w")
    queue.claim(db, "w")
    long_ago = datetime.now(UTC) - timedelta(hours=1)
    with db.session() as session:
        session.execute(update(Job).values(heartbeat_at=long_ago))
        session.commit()
    dead = queue.recover_stale(db, timedelta(minutes=10))
    assert [j.id for j in dead] == [single_shot]
    with db.read_session() as session:
        assert session.get_one(Job, retriable).state == "queued"
        assert session.get_one(Job, single_shot).state == "dead"


def test_concurrent_threads_never_claim_a_job_twice(db: Database) -> None:
    expected = _fill(db, 200)
    claimed: list[str] = []
    lock = threading.Lock()

    def work(n: int) -> None:
        got = drain(db.url, f"thread-{n}")
        with lock:
            claimed.extend(got)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(claimed) == len(expected)
    assert set(claimed) == expected


def test_concurrent_processes_never_claim_a_job_twice(db: Database) -> None:
    expected = _fill(db, 120)
    with ProcessPoolExecutor(max_workers=4, mp_context=multiprocessing.get_context("spawn")) as pool:
        results = list(pool.map(drain, [db.url] * 4, [f"proc-{n}" for n in range(4)]))
    claimed = [job for batch in results for job in batch]
    assert len(claimed) == len(expected)
    assert set(claimed) == expected
