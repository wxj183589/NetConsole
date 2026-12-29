"""Shared admission budget for local worker processes."""

from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProcessBudgetSnapshot:
    limit: int
    active: int
    rejected: int


class ProcessBudgetExceeded(RuntimeError):
    def __init__(self, snapshot: ProcessBudgetSnapshot) -> None:
        self.snapshot = snapshot
        super().__init__(f"全局 Worker 进程预算已满：{snapshot.active}/{snapshot.limit}")


class ProcessBudget:
    """宿主进程内共享的 Worker 进程准入账本。"""

    def __init__(self, limit: int = 8) -> None:
        if type(limit) is not int or limit < 1:
            raise ValueError("Worker 进程预算必须是正整数")
        self._limit = limit
        self._active = 0
        self._rejected = 0
        self._lock = threading.Lock()

    def reserve(self) -> _ProcessBudgetLease:
        with self._lock:
            if self._active >= self._limit:
                self._rejected += 1
                raise ProcessBudgetExceeded(self._snapshot_locked())
            self._active += 1
        return _ProcessBudgetLease(self)

    def snapshot(self) -> ProcessBudgetSnapshot:
        with self._lock:
            return self._snapshot_locked()

    def _release(self) -> None:
        with self._lock:
            if self._active <= 0:
                raise RuntimeError("Worker 进程预算释放次数不匹配")
            self._active -= 1

    def _snapshot_locked(self) -> ProcessBudgetSnapshot:
        return ProcessBudgetSnapshot(self._limit, self._active, self._rejected)


class _ProcessBudgetLease:
    def __init__(self, budget: ProcessBudget) -> None:
        self._budget = budget
        self._released = False
        self._lock = threading.Lock()

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._budget._release()


# shortcut: only Worker process slots are global here; migrate thread/device sites before claiming a three-dimensional budget.
_DEFAULT_PROCESS_BUDGET = ProcessBudget()


def default_process_budget() -> ProcessBudget:
    return _DEFAULT_PROCESS_BUDGET
