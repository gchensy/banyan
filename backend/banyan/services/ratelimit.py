"""Login throttling (docs/11 §8). In memory: Banyan serves HTTP from a single process."""

import threading
import time
from collections import defaultdict, deque


class FailureLimiter:
    """Allow at most ``limit`` failures per key within ``window`` seconds."""

    def __init__(self, limit: int = 10, window: float = 15 * 60) -> None:
        self.limit, self.window = limit, window
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> deque[float]:
        hits = self._failures.get(key)
        if hits is None:
            return deque()
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if not hits:
            # Keep only keys with recent failures, so every address that ever asked is not kept forever.
            del self._failures[key]
        return hits

    def blocked_for(self, key: str) -> float:
        """Seconds until the key may try again; 0 when it may try now."""
        now = time.monotonic()
        with self._lock:
            hits = self._trim(key, now)
            if len(hits) < self.limit:
                return 0.0
            return max(hits[0] + self.window - now, 0.0)

    def fail(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._trim(key, now)
            self._failures[key].append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
