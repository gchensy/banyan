"""Process-wide settings the flows need (media directory and encryption cipher). Set once at
start-up by ``create_app`` or ``banyan worker``; job handlers only receive the database."""

from pathlib import Path

from ..config import Settings
from ..crypto import Cipher
from ..keys import Keys, parse_previous_keys

_data_dir = Path("data")
_cipher: Cipher | None = None
_allow_stdio_mcp_in_container = False
_timezone = "Asia/Shanghai"
_agent_runs_retention_days = 90


def configure(settings: Settings, *, keys: Keys | None = None) -> None:
    global _data_dir, _cipher, _allow_stdio_mcp_in_container, _timezone, _agent_runs_retention_days
    _data_dir = settings.data_dir
    _allow_stdio_mcp_in_container = settings.allow_stdio_mcp_in_container
    _timezone = settings.timezone
    _agent_runs_retention_days = settings.agent_runs_retention_days
    if keys is not None:
        _cipher = Cipher.from_keys(keys)
    elif settings.encryption_key:
        _cipher = Cipher(
            settings.encryption_key,
            previous_keys=parse_previous_keys(settings.encryption_key_previous),
        )
    else:
        _cipher = None


def set_cipher(new_cipher: Cipher | None) -> None:
    global _cipher
    _cipher = new_cipher


def data_dir() -> Path:
    return _data_dir


def timezone() -> str:
    return _timezone


def agent_runs_retention_days() -> int:
    return _agent_runs_retention_days


def allow_stdio_mcp_in_container() -> bool:
    return _allow_stdio_mcp_in_container


def cipher_optional() -> Cipher | None:
    return _cipher


def cipher() -> Cipher:
    if _cipher is None:
        raise RuntimeError("Encryption key is not configured for worker flows")
    return _cipher
