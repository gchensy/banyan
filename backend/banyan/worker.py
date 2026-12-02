"""The worker: one asyncio loop that claims jobs, runs their handlers and runs the ticks.

It runs inside ``banyan serve`` by default (``BANYAN_RUN_WORKER``) or alone via ``banyan worker``;
several workers on the same database are safe on both dialects (docs/02 §6).
"""

import asyncio
import logging
import os
import socket
import time
from datetime import timedelta

from . import jobs
from .db import queue
from .db.base import Database
from .db.queue import ClaimedJob

log = logging.getLogger("banyan.worker")


class Worker:
    def __init__(
        self,
        db: Database,
        *,
        worker_id: str | None = None,
        concurrency: int = 4,
        poll_interval: float = 1.0,
        tick_interval: float = 60.0,
        heartbeat_interval: float = 30.0,
        stale_after: timedelta = timedelta(minutes=10),
    ) -> None:
        self.db = db
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{id(self):x}"[:64]
        self.concurrency = concurrency
        self.poll_interval = poll_interval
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
        running: set[asyncio.Task[None]] = set()
        next_tick = 0.0
        while not stop.is_set():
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
                task.add_done_callback(running.discard)
            if not claimed_any:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self.poll_interval)
                except TimeoutError:
                    pass
        if running:
            await asyncio.gather(*running, return_exceptions=True)

    async def _execute(self, claimed: ClaimedJob) -> None:
        spec = jobs.REGISTRY.get(claimed.type)
        if spec is None:
            await asyncio.to_thread(
                queue.fail, self.db, claimed.id, f"no handler for job type {claimed.type!r}", retry=False
            )
            return
        beat = asyncio.create_task(self._heartbeat(claimed))
        try:
            await spec.handler(self.db, claimed)
        except jobs.JobFailed as error:
            state = await asyncio.to_thread(queue.fail, self.db, claimed.id, str(error), retry=False)
        except Exception as error:  # noqa: BLE001 - every failure is recorded on the job
            log.warning("job %s (%s) failed", claimed.id, claimed.type, exc_info=True)
            state = await asyncio.to_thread(
                queue.fail,
                self.db,
                claimed.id,
                f"{type(error).__name__}: {error}",
                retry=True,
                base_delay=spec.base_delay,
            )
        else:
            await asyncio.to_thread(queue.complete, self.db, claimed.id)
            state = "done"
        finally:
            beat.cancel()
        if state == "dead":
            await self._on_dead(claimed)

    async def _heartbeat(self, claimed: ClaimedJob) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            await asyncio.to_thread(queue.heartbeat, self.db, claimed.id)

    async def _on_dead(self, job: ClaimedJob) -> None:
        spec = jobs.REGISTRY.get(job.type)
        if spec is None or spec.on_dead is None:
            log.error("job %s (%s) is dead", job.id, job.type)
            return
        try:
            await asyncio.to_thread(spec.on_dead, self.db, job)
        except Exception:  # noqa: BLE001 - the hook's failure must not take the worker down
            log.exception("on_dead hook for job %s (%s) failed", job.id, job.type)
