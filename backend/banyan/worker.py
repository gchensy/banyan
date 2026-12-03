"""The worker: one asyncio loop that claims jobs, runs their handlers and runs the ticks.

It runs inside ``banyan serve`` by default (``BANYAN_RUN_WORKER``) or alone via ``banyan worker``;
several workers on the same database are safe on both dialects (docs/02 §6).
"""

import asyncio
import logging
import os
import socket
import time
from collections.abc import Callable
from datetime import UTC, timedelta
from typing import Any, TypeVar

from . import jobs
from .clock import utcnow
from .db import queue
from .db.base import Database
from .db.queue import ClaimedJob

log = logging.getLogger("banyan.worker")
T = TypeVar("T")
RECORD_ATTEMPTS = 3


class Worker:
    def __init__(
        self,
        db: Database,
        *,
        worker_id: str | None = None,
        concurrency: int = 4,
        poll_interval: float = 1.0,
        max_idle: float = 30.0,
        tick_interval: float = 60.0,
        heartbeat_interval: float = 30.0,
        stale_after: timedelta = timedelta(minutes=10),
    ) -> None:
        self.db = db
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{id(self):x}"[:64]
        self.concurrency = concurrency
        # Idle, the loop sleeps until the next job is due, the next tick or a wake-up (a commit
        # that queued work in this process), never longer than max_idle and never shorter than
        # poll_interval. An idle Banyan should cost nothing (docs/02 §6, resource budget).
        self.poll_interval = poll_interval
        self.max_idle = max_idle
        self._wake: asyncio.Event | None = None
        self.tick_interval = tick_interval
        self.heartbeat_interval = heartbeat_interval
        self.stale_after = stale_after

    async def run_once(self) -> bool:
        """Claim and run one job. Returns False when nothing was due."""
        claimed = await asyncio.to_thread(queue.claim, self.db, self.worker_id)
        if claimed is None:
            return False
        await self._execute(claimed)
        return True

    async def run_ticks(self) -> None:
        for fn in jobs.TICKS:
            try:
                await asyncio.to_thread(fn, self.db)
            except Exception:  # noqa: BLE001 - one failing tick must not stop the others
                log.exception("tick %s failed", getattr(fn, "__name__", fn))
        dead = await asyncio.to_thread(queue.recover_stale, self.db, self.stale_after)
        for job in dead:
            await self._on_dead(job)

    async def run(self, stop: asyncio.Event) -> None:
        loop = asyncio.get_running_loop()
        wake = self._wake = asyncio.Event()

        def waker() -> None:
            loop.call_soon_threadsafe(wake.set)

        jobs.WAKERS.add(waker)
        running: set[asyncio.Task[None]] = set()

        def finished(task: asyncio.Task[None]) -> None:
            running.discard(task)
            wake.set()  # a free slot: look for more work

        next_tick = 0.0
        errors = 0
        try:
            while not stop.is_set():
                try:
                    wake.clear()  # before claiming: a job queued from now on wakes the sleep below
                    if time.monotonic() >= next_tick:
                        await self.run_ticks()
                        next_tick = time.monotonic() + self.tick_interval
                    claimed_any = False
                    while len(running) < self.concurrency:
                        claimed = await asyncio.to_thread(queue.claim, self.db, self.worker_id)
                        if claimed is None:
                            break
                        claimed_any = True
                        task = asyncio.create_task(self._execute(claimed))
                        running.add(task)
                        task.add_done_callback(finished)
                    errors = 0
                    delay = 0.0 if claimed_any else await self._idle_delay(next_tick)
                except Exception:  # noqa: BLE001 - a database hiccup must not stop the worker for good
                    errors += 1
                    delay = min(self.poll_interval * (1 << min(errors, 6)), 60.0)
                    log.exception("worker loop failed; retrying in %.1fs", delay)
                if delay:
                    await self._sleep(stop, wake, delay)
        finally:
            jobs.WAKERS.discard(waker)
        if running:
            await asyncio.gather(*running, return_exceptions=True)

    async def _idle_delay(self, next_tick: float) -> float:
        """Until the earliest of: the next queued job's run_after, the next tick, max_idle."""
        delay = min(self.max_idle, max(0.0, next_tick - time.monotonic()))
        due = await asyncio.to_thread(queue.next_due, self.db)
        if due is not None:
            due_at = due if due.tzinfo is not None else due.replace(tzinfo=UTC)
            delay = min(delay, (due_at - utcnow()).total_seconds())
        return max(self.poll_interval, delay)

    @staticmethod
    async def _sleep(stop: asyncio.Event, wake: asyncio.Event, delay: float) -> None:
        waiters = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(wake.wait())]
        try:
            await asyncio.wait(waiters, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for waiter in waiters:
                waiter.cancel()

    async def _execute(self, claimed: ClaimedJob) -> None:
        spec = jobs.REGISTRY.get(claimed.type)
        if spec is None:
            await self._record(queue.fail, claimed, f"no handler for job type {claimed.type!r}", retry=False)
            return
        beat = asyncio.create_task(self._heartbeat(claimed))
        try:
            await spec.handler(self.db, claimed)
        except jobs.JobFailed as error:
            state = await self._record(queue.fail, claimed, str(error), retry=False)
        except Exception as error:  # noqa: BLE001 - every failure is recorded on the job
            log.warning("job %s (%s) failed", claimed.id, claimed.type, exc_info=True)
            state = await self._record(
                queue.fail,
                claimed,
                f"{type(error).__name__}: {error}",
                retry=True,
                base_delay=spec.base_delay,
            )
        else:
            state = "done" if await self._record(queue.complete, claimed) else queue.LOST
        finally:
            beat.cancel()
        if state == queue.LOST:
            log.warning(
                "job %s (%s) was taken over while running; its outcome was not recorded",
                claimed.id,
                claimed.type,
            )
        elif state == "dead":
            await self._on_dead(claimed)

    async def _record(self, fn: Callable[..., T], claimed: ClaimedJob, *args: Any, **kwargs: Any) -> T:
        """Record a job's outcome, retrying briefly: losing it would leave the job ``running`` and
        get it re-run by stale recovery even though the handler already did its work."""
        for attempt in range(RECORD_ATTEMPTS):
            try:
                return await asyncio.to_thread(fn, self.db, claimed.id, self.worker_id, *args, **kwargs)
            except Exception:  # noqa: BLE001 - retried, then re-raised
                if attempt == RECORD_ATTEMPTS - 1:
                    log.exception("could not record the outcome of job %s (%s)", claimed.id, claimed.type)
                    raise
                await asyncio.sleep(0.5 * (attempt + 1))
        raise AssertionError("unreachable")

    async def _heartbeat(self, claimed: ClaimedJob) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            try:
                owned = await asyncio.to_thread(queue.heartbeat, self.db, claimed.id, self.worker_id)
            except Exception:  # noqa: BLE001 - keep beating; one failed beat must not end the heartbeat
                log.warning("heartbeat for job %s failed", claimed.id, exc_info=True)
                continue
            if not owned:
                return

    async def _on_dead(self, job: ClaimedJob) -> None:
        spec = jobs.REGISTRY.get(job.type)
        if spec is None or spec.on_dead is None:
            log.error("job %s (%s) is dead", job.id, job.type)
            return
        try:
            await asyncio.to_thread(spec.on_dead, self.db, job)
        except Exception:  # noqa: BLE001 - the hook's failure must not take the worker down
            log.exception("on_dead hook for job %s (%s) failed", job.id, job.type)
