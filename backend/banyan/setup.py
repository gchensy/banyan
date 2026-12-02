"""First-run initialisation: creating the first administrator (docs/03 §4.A, docs/13 §3.2).

While the users table is empty, the process prints a one-time code to its log. Whoever can read
the log (``docker logs banyan``) can open ``/setup`` and create the administrator; someone who only
reaches the port cannot. The code lives in memory: Banyan serves HTTP from a single process, and a
restart simply prints a new one.
"""

import secrets
import threading

from .security import constant_time_equal

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I: it gets typed by hand


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


class SetupGate:
    def __init__(self) -> None:
        self._code: str | None = None
        # Serialises the check-and-create, so two people racing to /setup cannot both become admin.
        self.lock = threading.Lock()

    @property
    def open(self) -> bool:
        return self._code is not None

    def arm(self) -> str:
        self._code = new_code()
        return self._code

    def close(self) -> None:
        self._code = None

    def accepts(self, code: str) -> bool:
        expected = self._code
        return expected is not None and constant_time_equal(expected, code.strip().upper())


def announce(code: str) -> None:
    banner = "=" * 64
    print(
        f"\n{banner}\nBanyan has no users yet. Open the web UI and create the administrator\n"
        f"with this one-time setup code:\n\n    {code}\n\n"
        f"(or run `banyan create-admin`). The code changes every time Banyan restarts.\n{banner}\n",
        flush=True,
    )
