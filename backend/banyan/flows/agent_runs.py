"""Periodic retention cleanup for ``agent_runs`` (docs/08 §8)."""

from .. import jobs
from ..db.base import Database
from ..services import agent_runs as agent_runs_service
from . import runtime


@jobs.tick
def prune_agent_runs(db: Database) -> None:
    """Retention cleanup tick: delete ``agent_runs`` older than ``BANYAN_AGENT_RUNS_RETENTION_DAYS``.

    Checks in a read-only ``read_session()`` first so idle SQLite instances take ZERO write locks.
    """
    agent_runs_service.prune_expired(db, retention_days=runtime.agent_runs_retention_days())
