import asyncio
import time
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from banyan import jobs
from banyan.clock import utcnow
from banyan.db import queue
from banyan.db.base import Database
from banyan.db.queue import ClaimedJob
from banyan.models import Job
from banyan.worker import Worker


def _enqueue(db: Database, name: str) -> object:
    with db.session() as session:
        job_id = jobs.enqueue(session, name, {"x": 1})
        session.commit()
    return job_id


def _state(db: Database, job_id: object) -> str:
    with db.read_session() as session:
        return session.get_one(Job, job_id).state


def test_a_successful_handler_completes_the_job(db: Database, registry: dict[str, jobs.JobType]) -> None:
    seen: list[dict[str, object]] = []

    @jobs.job_type("test.ok")
    async def handle(_db: Database, job: ClaimedJob) -> None:
        seen.append(job.payload)

    job_id = _enqueue(db, "test.ok")
    assert asyncio.run(Worker(db).run_once()) is True
    assert seen == [{"x": 1}]
    assert _state(db, job_id) == "done"
    assert asyncio.run(Worker(db).run_once()) is False


def test_errors_retry_and_job_failed_stops(db: Database, registry: dict[str, jobs.JobType]) -> None:
    @jobs.job_type("test.flaky")
    async def flaky(_db: Database, _job: ClaimedJob) -> None:
        raise RuntimeError("temporary")

    @jobs.job_type("test.hopeless")
    async def hopeless(_db: Database, _job: ClaimedJob) -> None:
        raise jobs.JobFailed("cannot work")

    flaky_id = _enqueue(db, "test.flaky")
    hopeless_id = _enqueue(db, "test.hopeless")
    worker = Worker(db)
    asyncio.run(worker.run_once())
    asyncio.run(worker.run_once())
    assert _state(db, flaky_id) == "queued"
    assert _state(db, hopeless_id) == "failed"


def test_the_dead_hook_runs_when_attempts_run_out(db: Database, registry: dict[str, jobs.JobType]) -> None:
    died: list[str] = []

    @jobs.job_type("test.once", max_attempts=1, on_dead=lambda _db, job: died.append(job.type))
    async def once(_db: Database, _job: ClaimedJob) -> None:
        raise RuntimeError("timed out; outcome unknown")

    job_id = _enqueue(db, "test.once")
    asyncio.run(Worker(db).run_once())
    assert _state(db, job_id) == "dead"
    assert died == ["test.once"]


def test_the_loop_survives_database_errors(
    db: Database, registry: dict[str, jobs.JobType], monkeypatch: pytest.MonkeyPatch
) -> None:
    done: list[int] = []

    @jobs.job_type("test.after_hiccup")
    async def handle(_db: Database, _job: ClaimedJob) -> None:
        done.append(1)

    _enqueue(db, "test.after_hiccup")
    real_claim = queue.claim
    calls = {"n": 0}

    def flaky_claim(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] <= 2:
            raise OperationalError("UPDATE jobs", {}, Exception("database is locked"))
        return real_claim(*args, **kwargs)

    monkeypatch.setattr(queue, "claim", flaky_claim)

    async def main() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(Worker(db, poll_interval=0.01).run(stop))
        for _ in range(300):
            if done:
                break
            await asyncio.sleep(0.02)
        stop.set()
        await task

    asyncio.run(main())
    assert done == [1]


def test_a_failed_heartbeat_does_not_stop_the_heartbeat(
    db: Database, registry: dict[str, jobs.JobType], monkeypatch: pytest.MonkeyPatch
) -> None:
    beats: list[str] = []
    real_heartbeat = queue.heartbeat

    def flaky_heartbeat(*args: Any) -> bool:
        beats.append("try")
        if len(beats) == 1:
            raise OperationalError("UPDATE jobs", {}, Exception("database is locked"))
        return real_heartbeat(*args)

    monkeypatch.setattr(queue, "heartbeat", flaky_heartbeat)

    @jobs.job_type("test.slow")
    async def slow(_db: Database, _job: ClaimedJob) -> None:
        await asyncio.sleep(0.2)

    job_id = _enqueue(db, "test.slow")
    asyncio.run(Worker(db, heartbeat_interval=0.02).run_once())
    assert len(beats) >= 3
    assert _state(db, job_id) == "done"


def test_run_loop_processes_jobs_and_ticks_until_stopped(
    db: Database, registry: dict[str, jobs.JobType]
) -> None:
    done: list[int] = []
    ticks: list[int] = []

    @jobs.job_type("test.loop")
    async def loop_job(_db: Database, job: ClaimedJob) -> None:
        done.append(1)

    jobs.tick(lambda _db: ticks.append(1))
    for _ in range(5):
        _enqueue(db, "test.loop")

    async def main() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(Worker(db, poll_interval=0.05).run(stop))
        for _ in range(200):
            if len(done) == 5:
                break
            await asyncio.sleep(0.05)
        stop.set()
        await task

    asyncio.run(main())
    assert len(done) == 5
    assert ticks, "ticks run at start-up"


def test_an_idle_worker_sleeps_and_wakes_when_work_is_queued(
    db: Database, registry: dict[str, jobs.JobType], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Idle costs nothing (docs/02 §6): no claim every second, yet new work starts at once."""
    done: list[float] = []
    claims = {"n": 0}
    real_claim = queue.claim

    def counting_claim(*args: Any, **kwargs: Any) -> Any:
        claims["n"] += 1
        return real_claim(*args, **kwargs)

    monkeypatch.setattr(queue, "claim", counting_claim)

    @jobs.job_type("test.wake")
    async def handle(_db: Database, _job: ClaimedJob) -> None:
        done.append(time.monotonic())

    async def main() -> float:
        stop = asyncio.Event()
        task = asyncio.create_task(Worker(db, poll_interval=0.05, max_idle=30, tick_interval=3600).run(stop))
        await asyncio.sleep(1.0)  # idle: a 1-second poll would have claimed ~20 times by now
        idle_claims = claims["n"]
        queued_at = time.monotonic()
        await asyncio.to_thread(_enqueue, db, "test.wake")  # committed from another thread
        for _ in range(100):
            if done:
                break
            await asyncio.sleep(0.02)
        stop.set()
        await task
        assert idle_claims <= 2, idle_claims
        return done[0] - queued_at

    latency = asyncio.run(main())
    assert latency < 1.0, latency  # woken by the commit, not by the 30 s idle timer


def test_an_idle_worker_wakes_for_a_job_that_becomes_due(
    db: Database, registry: dict[str, jobs.JobType]
) -> None:
    done: list[int] = []

    @jobs.job_type("test.later")
    async def handle(_db: Database, _job: ClaimedJob) -> None:
        done.append(1)

    with db.session() as session:
        jobs.enqueue(session, "test.later", run_after=utcnow() + timedelta(milliseconds=400))
        session.commit()

    async def main() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(Worker(db, poll_interval=0.05, max_idle=30, tick_interval=3600).run(stop))
        for _ in range(100):
            if done:
                break
            await asyncio.sleep(0.02)
        stop.set()
        await task

    asyncio.run(main())
    assert done == [1]  # within ~0.4 s, not after the 30 s idle cap


def test_a_failing_wake_up_never_breaks_a_commit(db: Database, registry: dict[str, jobs.JobType]) -> None:
    @jobs.job_type("test.noop")
    async def handle(_db: Database, _job: ClaimedJob) -> None:
        return None

    def broken() -> None:
        raise RuntimeError("Event loop is closed")

    jobs.WAKERS.add(broken)
    try:
        job_id = _enqueue(db, "test.noop")  # commits; the waker raises inside after_commit
    finally:
        jobs.WAKERS.discard(broken)
    assert _state(db, job_id) == "queued"


def test_idle_checks_avoid_sqlite_write_locks(db: Database, registry: dict[str, jobs.JobType]) -> None:
    """With only future-scheduled jobs and no stale running jobs, idle worker checks stay read-only
    and never acquire SQLite's BEGIN IMMEDIATE write lock (docs/13 §1.1)."""
    from sqlalchemy import event

    @jobs.job_type("test.future")
    async def handle(_db: Database, _job: ClaimedJob) -> None:
        return None

    future = utcnow() + timedelta(hours=2)
    with db.session() as session:
        jobs.enqueue(session, "test.future", run_after=future)
        session.commit()

    write_begins = 0

    def count_begin(_conn: Any) -> None:
        nonlocal write_begins
        write_begins += 1

    event.listen(db.engine, "begin", count_begin)
    try:
        assert queue.claim(db, "w") is None
        assert queue.recover_stale(db, timedelta(minutes=10)) == []
        due = queue.next_due(db)
        assert due is not None and due >= future - timedelta(seconds=1)
        asyncio.run(Worker(db).run_ticks())
    finally:
        event.remove(db.engine, "begin", count_begin)

    if db.dialect == "sqlite":
        assert write_begins == 0
