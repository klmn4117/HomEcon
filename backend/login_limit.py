"""Bound password verification attempts per client in the single-server process."""

from collections import deque
from math import ceil
from threading import Lock
from time import monotonic


class LoginLimiter:
    attempts = 10
    window = 60
    max_clients = 1024

    def __init__(self):
        self.lock = Lock()
        # Each bucket tracks at most one minute of attempts.
        self.clients: dict[str, deque[float]] = {}

    def retry_after(self, client: str) -> int | None:
        with self.lock:
            now = monotonic()
            cutoff = now - self.window
            if client not in self.clients and len(self.clients) >= self.max_clients:
                for key, times in tuple(self.clients.items()):
                    if times[-1] <= cutoff:
                        del self.clients[key]
                if len(self.clients) >= self.max_clients:
                    return max(1, ceil(min(times[-1] for times in self.clients.values()) - cutoff))
            times = self.clients.setdefault(client, deque())
            while times and times[0] <= cutoff:
                times.popleft()
            if len(times) >= self.attempts:
                return max(1, ceil(times[0] - cutoff))
            times.append(now)
            return None
