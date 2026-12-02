"""Module-level helpers so ``multiprocessing`` (spawn) can import them in child processes."""

from banyan.db import queue
from banyan.db.base import Database


def drain(url: str, worker_id: str) -> list[str]:
    """Claim jobs until the queue is empty; return the ids this worker got."""
    db = Database(url)
    got: list[str] = []
    try:
        while (job := queue.claim(db, worker_id)) is not None:
            got.append(str(job.id))
    finally:
        db.dispose()
    return got
