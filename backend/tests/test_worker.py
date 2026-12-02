import asyncio

from banyan import jobs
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
