"""Shared lifecycle seam for explicitly admitted integer TEST profiles."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
import os
import re
from secrets import compare_digest
from threading import BoundedSemaphore, Event, Lock, Semaphore, Thread

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import decode_id
from netconsole.services.job_center.local_process_adapter import ProcessBudget, ProcessBudgetExceeded


class IntegerManagedTask(str, Enum):
    QUICK_PING = "quick_ping"
    HEARTBEAT = "heartbeat"


class IntegerManagedProfile(str, Enum):
    QUICK_PING = "quick_ping"
    HEARTBEAT = "heartbeat"


_IDS = ("site_id", "task_id", "session_id", "source_id", "generation_id", "device_id", "address_id")
_ROLES = frozenset({"PRIMARY", "BACKUP"})
_CAPABILITY_RE = re.compile(r"[a-z0-9]{48,96}")
_DRAIN_SECONDS = 12.0
# In-process only: a child with unconfirmed exit keeps this capacity unavailable.
_INTEGER_NATIVE_PROCESS_BUDGET = BoundedSemaphore(1)


@dataclass(frozen=True, slots=True)
class IntegerManagedTestManifest:
    """Typed identity shared by a mounted TEST owner and its future profiles."""

    task: IntegerManagedTask
    profile: IntegerManagedProfile
    site_id: int
    task_id: int
    session_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    launch_id: str
    start_capability: str

    @classmethod
    def from_raw(
        cls,
        raw: object,
        *,
        launch_id: str,
        session_token: str,
        expected_task: IntegerManagedTask,
        expected_profile: IntegerManagedProfile,
        allow_existing_quick_ping_manifest: bool = False,
    ) -> "IntegerManagedTestManifest":
        if (
            runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        ):
            raise ValueError("integer managed TEST owner requires isolated TEST storage")
        base_keys = {*_IDS, "role", "launch_id", "start_capability"}
        if type(raw) is not dict:
            raise ValueError("invalid isolated integer TEST manifest")
        existing_quick_ping = (
            allow_existing_quick_ping_manifest
            and expected_task is IntegerManagedTask.QUICK_PING
            and expected_profile is IntegerManagedProfile.QUICK_PING
            and raw.keys() == base_keys
        )
        if not existing_quick_ping and raw.keys() != base_keys | {"task", "profile"}:
            raise ValueError("invalid isolated integer TEST manifest")
        if raw["launch_id"] != launch_id:
            raise ValueError("integer TEST launch scope changed")
        try:
            task = IntegerManagedTask.QUICK_PING if existing_quick_ping else IntegerManagedTask(raw["task"])
            profile = IntegerManagedProfile.QUICK_PING if existing_quick_ping else IntegerManagedProfile(raw["profile"])
            values = {key: decode_id(raw[key]) for key in _IDS}
        except (TypeError, ValueError):
            raise ValueError("invalid isolated integer TEST manifest resource IDs") from None
        role = raw["role"]
        capability = raw["start_capability"]
        if (
            task.value != profile.value
            or task is not expected_task
            or profile is not expected_profile
            or type(role) is not str
            or role not in _ROLES
            or type(capability) is not str
            or _CAPABILITY_RE.fullmatch(capability) is None
            or compare_digest(capability, session_token)
        ):
            raise ValueError("integer TEST task/profile/role authority mismatch")
        return cls(
            task=task,
            profile=profile,
            role=role,
            launch_id=launch_id,
            start_capability=capability,
            **values,
        )


@dataclass(frozen=True, slots=True)
class IntegerManagedOwnerSnapshot:
    state: str
    drain_unconfirmed: bool


class IntegerManagedOwnerStopping(RuntimeError):
    """A shutdown raced the admission check; no start was admitted."""


class IntegerManagedStartUsed(RuntimeError):
    """This owner no longer has unused start authority."""


class IntegerManagedWorkerNotStarted(RuntimeError):
    """Start authority was consumed, but worker creation failed."""


class IntegerManagedCapacityFull(RuntimeError):
    """The shared native-process budget is temporarily full."""


class IntegerManagedOwner:
    """One admitted TEST profile with shared authorization and shutdown semantics."""

    def __init__(
        self,
        manifest: IntegerManagedTestManifest,
        *,
        capture: Callable[[], object],
        stop: Callable[[], None],
        child_exit_confirmed: Callable[[], bool],
        on_completed: Callable[[object], None],
        on_failed: Callable[[Exception], str],
        thread_name: str,
        native_process_budget: Semaphore | None = None,
        process_budget: ProcessBudget | None = None,
    ) -> None:
        if type(manifest) is not IntegerManagedTestManifest or manifest.task.value != manifest.profile.value:
            raise ValueError("typed integer TEST manifest required")
        if native_process_budget is not None and process_budget is not None:
            raise ValueError("choose one integer native process budget")
        self._manifest = manifest
        self._capture = capture
        self._stop = stop
        self._child_exit_confirmed = child_exit_confirmed
        self._on_completed = on_completed
        self._on_failed = on_failed
        self._thread_name = thread_name
        self._native_process_budget = (
            native_process_budget
            if native_process_budget is not None
            else _INTEGER_NATIVE_PROCESS_BUDGET
        )
        self._process_budget = process_budget
        self._process_budget_lease = None
        self._native_process_permit_held = False
        self._lock = Lock()
        self._shutting_down = Event()
        self._authority: str | None = manifest.start_capability
        self._worker: Thread | None = None
        self._state = "READY"
        self._drain_unconfirmed = False

    def is_shutting_down(self) -> bool:
        return self._shutting_down.is_set()

    def snapshot(self) -> IntegerManagedOwnerSnapshot:
        with self._lock:
            return IntegerManagedOwnerSnapshot(self._state, self._drain_unconfirmed)

    def start(self, supplied: Sequence[str]) -> IntegerManagedOwnerSnapshot:
        with self._lock:
            if self._shutting_down.is_set():
                raise IntegerManagedOwnerStopping("integer managed TEST owner is stopping")
            if self._authority is None:
                raise IntegerManagedStartUsed("integer managed TEST start authority used")
            if (
                len(supplied) != 1
                or type(supplied[0]) is not str
                or not supplied[0].isascii()
                or not compare_digest(supplied[0], self._authority)
            ):
                raise PermissionError("integer managed TEST start authority required")
            if self._shutting_down.is_set():
                raise IntegerManagedOwnerStopping("integer managed TEST owner is stopping")
            worker = Thread(target=self._execute, name=self._thread_name, daemon=False)
            try:
                if self._process_budget is not None:
                    self._process_budget_lease = self._process_budget.reserve()
                elif not self._native_process_budget.acquire(blocking=False):
                    raise IntegerManagedCapacityFull(
                        "integer managed TEST native-process capacity is temporarily full"
                    )
            except ProcessBudgetExceeded as exc:
                raise IntegerManagedCapacityFull(str(exc)) from None
            self._native_process_permit_held = True
            if self._shutting_down.is_set():
                self._release_native_process_permit_locked()
                raise IntegerManagedOwnerStopping("integer managed TEST owner is stopping")
            self._authority = None
            self._worker = worker
            self._state = "RUNNING"
            try:
                self._worker.start()
            except RuntimeError:
                self._worker = None
                self._state = "FAILED_UNCONFIRMED"
                self._release_native_process_permit_locked()
                raise IntegerManagedWorkerNotStarted("integer managed TEST worker did not start") from None
            return IntegerManagedOwnerSnapshot(self._state, self._drain_unconfirmed)

    def request_shutdown(self) -> None:
        self._shutting_down.set()
        self._stop()

    def stop_and_join(self) -> bool:
        self.request_shutdown()
        with self._lock:
            self._authority = None
            worker = self._worker
            if self._state == "READY":
                self._state = "STOPPED"
        if worker is not None:
            worker.join(_DRAIN_SECONDS)
        drained = (worker is None or not worker.is_alive()) and self._native_child_exit_confirmed()
        self._record_drain_observation(drained)
        return drained

    def _native_child_exit_confirmed(self) -> bool:
        try:
            return self._child_exit_confirmed() is True
        except Exception:  # noqa: BLE001 - failed process observation must not release the permit
            return False

    def _release_native_process_permit_locked(self) -> None:
        if self._native_process_permit_held:
            self._native_process_permit_held = False
            if self._process_budget_lease is not None:
                self._process_budget_lease.release()
                self._process_budget_lease = None
            else:
                self._native_process_budget.release()

    def _record_drain_observation(self, confirmed: bool) -> None:
        with self._lock:
            if confirmed:
                self._release_native_process_permit_locked()
            else:
                self._drain_unconfirmed = True

    def _execute(self) -> None:
        try:
            result = self._capture()
            if not self._native_child_exit_confirmed():
                with self._lock:
                    self._state = "FAILED_UNCONFIRMED"
                    self._drain_unconfirmed = True
                return
            self._on_completed(result)
        except Exception as error:  # noqa: BLE001 - terminal state is supplied by the durable owner
            try:
                state = self._on_failed(error)
            except Exception:  # noqa: BLE001 - preserve an unconfirmed terminal write
                state = "FAILED_UNCONFIRMED"
            with self._lock:
                self._state = state
        else:
            with self._lock:
                self._state = "COMPLETED"
        finally:
            self._record_drain_observation(self._native_child_exit_confirmed())
