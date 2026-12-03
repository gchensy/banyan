"""Process-wide settings the flows need (where media files live). Set once at start-up by
``create_app`` or ``banyan worker``; job handlers only receive the database."""

from pathlib import Path

from ..config import Settings

_data_dir = Path("data")


def configure(settings: Settings) -> None:
    global _data_dir
    _data_dir = settings.data_dir


def data_dir() -> Path:
    return _data_dir
