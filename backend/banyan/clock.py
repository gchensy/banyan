"""The one place that reads the wall clock, so tests and code agree on "now" being aware UTC."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)
