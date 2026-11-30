from __future__ import annotations

from threading import Lock
from time import monotonic


class RestartAdmission:
    """Make work admission and the restart reservation mutually exclusive."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._active = 0
        self._reservation: tuple[str, float] | None = None
        self._committed = False

    def _reserved(self) -> bool:
        if self._reservation is not None and self._reservation[1] <= monotonic():
            self._reservation = None
        return self._reservation is not None

    def enter(self) -> bool:
        with self._lock:
            if self._committed or self._reserved():
                return False
            self._active += 1
            return True

    def leave(self) -> None:
        with self._lock:
            self._active -= 1

    def reserve(self, ticket: str) -> tuple[bool, int]:
        with self._lock:
            if self._committed or self._reserved() or self._active:
                return False, self._active
            self._reservation = (ticket, monotonic() + 60)
            return True, 0

    def release(self, ticket: str) -> None:
        with self._lock:
            if self._reservation is not None and self._reservation[0] == ticket:
                self._reservation = None

    def commit(self, ticket: str) -> bool:
        with self._lock:
            if not self._reserved() or self._reservation[0] != ticket:
                return False
            self._committed = True
            self._reservation = None
            return True
