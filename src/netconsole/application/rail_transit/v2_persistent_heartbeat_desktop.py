"""Bounded native Heartbeat Host adapter for the existing Desktop runtime.

This is one finite observation window, not the final rolling/unattended owner.
Stopping at the authorized capacity or time bound does not certify unseen
subprocess output or authorize a subsequent capture.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack, closing
from dataclasses import dataclass
from functools import partial
from threading import Lock, Timer

from netconsole.application.rail_transit.v2_integer_heartbeat_desktop import (
    HeartbeatDurableRawFacts, LaunchScopedHeartbeatRunner, TrustedIntegerHeartbeatDesktopApproval,
)
from netconsole.application.rail_transit import v2_persistent_heartbeat as native
from netconsole.application.rail_transit.v2_persistent_quick_ping_native import _pin_tools
from netconsole.core.ping.fping_v5_runner import FpingLaunchScope, FpingProcessExitUnconfirmed, run_fping_v5_json
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.shutdown_manager import shutdown_manager
from netconsole.repositories.v2_persistent_heartbeat_facts import (
    read_native_heartbeat_facts, require_current_heartbeat_target,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    MAX_NATIVE_HEARTBEAT_SLOTS, CollectionAdmission, _require_committed_admission,
    admit_running_native_heartbeat_window, finish_collection_task, read_collection_task, require_heartbeat_device_drained,
)
from netconsole.repositories.v2_resident_probe_execution import ResidentProbeExecution


_MAX_SLOTS = MAX_NATIVE_HEARTBEAT_SLOTS
_MAX_WINDOW_MS = 60_000
_FACT_FIELDS = (
    "run_id", "sequence", "site_id", "source_id", "generation_id", "device_id", "address_id",
    "role", "target", "received_at", "probe_sequence", "outcome", "rtt_ms", "timeout_ms", "receipt_sha256",
)


@dataclass(frozen=True, slots=True)
class TrustedHeartbeatNativeRun:
    """Independent Host decision for one explicit, preallocated capture window.

    Retainer must independently durably retain each exact seal, not merely
    return a writer's self-issued read grant. No renderer inputs or default.
    """

    slots: tuple[native.TrustedHeartbeatNativeSlot, ...]
    period_ms: int
    timeout_ms: int
    window_ms: int
    retain_seal: Callable[[native.TrustedHeartbeatNativeSlot, native.HeartbeatNativeSeal], bool]
    hold_operator_approval: Callable[[], AbstractContextManager] | None = None
    claim_operator_run: Callable[[], None] | None = None
    retain_task_binding: Callable[[native.TrustedHeartbeatNativeSlot, native.HeartbeatNativeSeal, CollectionAdmission], None] | None = None
    retain_window_binding: Callable[[tuple[CollectionAdmission, ...]], None] | None = None
    resident_execution: ResidentProbeExecution | None = None

    def __post_init__(self):
        if (
            type(self.slots) is not tuple or not 1 <= len(self.slots) <= _MAX_SLOTS
            or any(type(slot) is not native.TrustedHeartbeatNativeSlot for slot in self.slots)
            or tuple(slot.sequence for slot in self.slots) != tuple(range(1, len(self.slots) + 1))
            or any(type(n) is not int or not 1 <= n <= _MAX_WINDOW_MS
                   for n in (self.period_ms, self.timeout_ms, self.window_ms))
            or not callable(self.retain_seal)
            or (self.hold_operator_approval is None) != (self.claim_operator_run is None)
            or (self.hold_operator_approval is not None and
                (not callable(self.hold_operator_approval) or not callable(self.claim_operator_run)))
            or (self.retain_task_binding is not None and not callable(self.retain_task_binding))
            or (self.retain_window_binding is not None and not callable(self.retain_window_binding))
            or (self.resident_execution is not None and (
                not isinstance(self.resident_execution, ResidentProbeExecution) or self.claim_operator_run is None
            ))
        ):
            raise ValueError("Heartbeat requires an exact bounded ordered native run allocation and seal retainer")
        first = self.slots[0]
        keys = ("reservation", "run_id", "source_id", "generation_id", "device_id",
                "address_id", "role", "target", "static_file_id", "history_file_id", "raw_layer_id", "directory_id")
        if any(getattr(slot, key) != getattr(first, key) for slot in self.slots for key in keys):
            raise ValueError("Heartbeat run slots do not share one approved native scope")
        ids = (
            first.reservation.guard_file_id, first.reservation.enrollment.approved_root_file_id,
            first.static_file_id, first.history_file_id, first.raw_layer_id, first.directory_id,
            *(value for slot in self.slots for value in (slot.raw_file_id, slot.receipt_file_id)),
        )
        if len(set(ids)) != len(ids):
            raise ValueError("Heartbeat run native file identities alias")


class NativeHeartbeatDurable(HeartbeatDurableRawFacts):
    """Hold one exact native collector lease through all accepted Raw records."""

    def __init__(self, approval: TrustedHeartbeatNativeRun):
        if type(approval) is not TrustedHeartbeatNativeRun:
            raise ValueError("independent native Heartbeat run approval required")
        self.approval = approval
        self._owned: ExitStack | None = None
        self._scope = None
        self._used = False
        self._cursor = 0
        self._capture_failed = False
        self._pending_slot_completion: Callable[[], None] | None = None
        self._rows = []
        self._rows_lock = Lock()
        self._lock = Lock()
        self._collection_admissions: tuple[CollectionAdmission, ...] = ()
        self._collection_tasks: list[dict[str, object]] = []

    @property
    def capacity_exhausted(self):
        with self._lock:
            return self._cursor == len(self.approval.slots)

    def admit(self, site_id: int, run_id: int, target: str) -> None:
        if runtime_mode() is not RuntimeMode.DESKTOP:
            raise PermissionError("native Heartbeat run requires Desktop")
        first = self.approval.slots[0]
        if (site_id, run_id, target) != (first.reservation.enrollment.site_id, first.run_id, first.target):
            raise PermissionError("Heartbeat approval does not match the Desktop owner scope")
        with self._lock:
            if self._used:
                raise RuntimeError("native Heartbeat run is one-use")
            self._used = True
            with ExitStack() as opening:
                if self.approval.hold_operator_approval is not None:
                    opening.enter_context(self.approval.hold_operator_approval())
                site, root, folder, history, _ = opening.enter_context(native._held(first, writer=True))
                with site.transaction_guard():
                    require_current_heartbeat_target(site, first)
                    require_heartbeat_device_drained(site, first.device_id)
                    for slot in self.approval.slots:
                        native._publish_approved_empty_pair(
                            root, folder, sequence=slot.sequence, raw_file_id=slot.raw_file_id,
                            receipt_file_id=slot.receipt_file_id, payload=None, receipt=None,
                            payload_limit=native.FPING_OUTPUT_LIMIT, receipt_limit=native._RECEIPT_LIMIT,
                        )
                    # Reject every occupied allegedly fresh Fact slot within one
                    # exact same-run snapshot; all native Raw preflights have
                    # succeeded and the independently claimed run is still unused.
                    read_native_heartbeat_facts(site, tuple((slot.scope()[:2], None) for slot in self.approval.slots))
                    # The resident claim rechecks ACTIVE while the site gate is held through commit.
                    # A later Tasks failure leaves the file claim consumed and the worker unstarted.
                    if self.approval.claim_operator_run is not None:
                        self.approval.claim_operator_run()
                    admissions = admit_running_native_heartbeat_window(
                        site, slot_count=len(self.approval.slots),
                        source_id=first.source_id, generation_id=first.generation_id,
                        device_id=first.device_id, address_id=first.address_id, role=first.role,
                        resident_execution=self.approval.resident_execution, run_id=first.run_id,
                    )
                    if self.approval.retain_window_binding is not None:
                        try:
                            self.approval.retain_window_binding(admissions)
                        except (OSError, ValueError, RuntimeError):
                            # No probe can start until admit() returns. Preserve
                            # the consumed task IDs without using the failed proof.
                            for admission in admissions:
                                finish_collection_task(site, admission, outcome="CANCELLED",
                                                       error_code="HEARTBEAT_WINDOW_BIND_FAILED")
                            raise
                    self._collection_tasks = [
                        {"task_id": admission.task_id, "session_id": admission.session_id,
                         "operation": admission.operation, "state": "RUNNING", "outcome": None,
                         "fact_count": None}
                        for admission in admissions
                    ]
                self._collection_admissions = admissions
                self._scope = (site, root, folder, history)
                self._owned = opening.pop_all()

    def persist_raw_fact(self, payload: bytes, received_at: str, timeout_ms: int) -> None:
        with self._lock:
            if (self._owned is None or self._scope is None or self._capture_failed
                    or self._cursor >= len(self.approval.slots)):
                raise RuntimeError("Heartbeat native Raw allocation unavailable or exhausted")
            if self._pending_slot_completion is not None:
                raise RuntimeError("Heartbeat prior slot completion is unconfirmed")
            if type(timeout_ms) is not int or timeout_ms != self.approval.timeout_ms:
                raise PermissionError("Heartbeat capture timeout differs from approved run")
            slot_index = self._cursor
            slot = self.approval.slots[slot_index]
            admission = self._collection_admissions[slot_index]
            # Consume the slot even when write, seal retention or Facts verification fails.
            self._cursor += 1
            with self._scope[0].transaction_guard():
                def retain(captured_slot, seal):
                    if self.approval.retain_seal(captured_slot, seal) is not True:
                        return False
                    if self.approval.retain_task_binding is not None:
                        self.approval.retain_task_binding(captured_slot, seal, admission)
                    return True

                def defer_history(seal, expected):
                    self._pending_slot_completion = partial(
                        self._complete_deferred_history, admission, slot, seal, expected,
                    )

                try:
                    seal, rows = native._persist_held_heartbeat_slot(
                        *self._scope, slot, payload, received_at, timeout_ms,
                        retain=retain, on_history_busy=defer_history,
                    )
                except BaseException:
                    if self._pending_slot_completion is not None:
                        # The native runner must exit before this exact sealed slot can resume.
                        raise
                    # Keep this terminal decision under the same lease if Tasks or
                    # History cannot commit it before the native runner exits.
                    self._capture_failed = True
                    self._pending_slot_completion = partial(
                        self._finish_collection_task, admission, outcome="FAILED", error_code="HEARTBEAT_CAPTURE_FAILED",
                    )
                    if self._cursor < len(self.approval.slots):
                        self._finish_pending_slot()
                    raise
                # Raw and Facts have already been verified. Hold the exact
                # task completion so drain can retry without capturing again.
                self._stage_task_completion(admission, slot, seal, rows)
                # Leave the last Task pending until the child exit is confirmed.
                if self._cursor < len(self.approval.slots):
                    self._finish_pending_slot()

    def _complete_deferred_history(self, admission, slot, seal, expected):
        site = self._scope[0]
        with closing(site._open("tasks")) as db:
            _require_committed_admission(db, admission)
        status = read_collection_task(site, admission.task_id)
        if status is None or (status.session_id, status.state, status.outcome) != (admission.session_id, "RUNNING", None):
            raise ValueError("Heartbeat original task is no longer pending")
        rows = native._resume_held_heartbeat_history(*self._scope, slot, seal, expected)
        # If Tasks fails next, the owner retries only Tasks through the existing path.
        self._stage_task_completion(admission, slot, seal, rows)
        self._pending_slot_completion()

    def _stage_task_completion(self, admission, slot, seal, rows):
        self._pending_slot_completion = partial(
            self._complete_verified_slot, admission, rows,
            raw_receipt_sha256=seal.receipt_sha256, raw_file_id=slot.raw_file_id,
            receipt_file_id=slot.receipt_file_id,
            raw_locator=f"heartbeat/run-{slot.run_id}/{slot.sequence}.raw",
        )

    def _complete_verified_slot(self, admission, rows, **raw):
        self._finish_collection_task(
            admission, outcome="OBSERVED" if rows else "RAW_ONLY", fact_count=len(rows), **raw,
        )
        with self._rows_lock:
            self._rows.extend(rows)

    def _finish_pending_slot(self):
        if self._pending_slot_completion is not None:
            self._pending_slot_completion()
            self._pending_slot_completion = None

    def read_facts(self):
        # Current-run observations already verified synchronously with Raw and
        # History. Reopening prior slots still needs the independent read type.
        with self._rows_lock:
            return tuple(dict(zip(_FACT_FIELDS, row, strict=True)) for row in self._rows)

    def collection_tasks(self):
        with self._lock:
            return tuple(dict(row) for row in self._collection_tasks)

    def _finish_collection_task(self, admission, *, outcome, fact_count=None, **kwargs):
        finish_collection_task(
            self._scope[0], admission, outcome=outcome, fact_count=fact_count, **kwargs,
        )
        states = {"OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED", "CANCELLED": "CANCELLED"}
        for row in self._collection_tasks:
            if row["task_id"] == admission.task_id:
                row.update(state=states[outcome], outcome=outcome, fact_count=fact_count)

    def close_after_confirmed_exit(self):
        with self._lock:
            if self._scope is not None and self._collection_admissions:
                with self._scope[0].transaction_guard():
                    self._finish_pending_slot()
                    error_code = "HEARTBEAT_CAPTURE_FAILED" if self._capture_failed else "HEARTBEAT_WINDOW_STOPPED"
                    for admission in self._collection_admissions[self._cursor:]:
                        self._finish_collection_task(admission, outcome="CANCELLED", error_code=error_code)
            if self._owned is not None:
                self._owned.close()
                self._owned = None
                self._scope = None


class _PinnedHeartbeatChild:
    """Hold tool pins before Popen until native runner outcome and exit are known."""

    def __init__(self, tools, launch_scope: FpingLaunchScope):
        self.tools = tools
        self.launch_scope = launch_scope
        self.child = None
        self.finished = False
        self.no_spawn = False
        self.stop_watcher = None

    def poll(self):
        if not self.finished or (self.stop_watcher is not None and self.stop_watcher.is_alive()):
            return None
        if self.no_spawn:
            self.tools.close()
            return 0
        _, launch_child = self.launch_scope.launch_observation()
        child = self.child if launch_child is None else launch_child
        if child is None:
            # Unknown Popen/observer boundary; never infer that nobody started.
            return None
        status = child.poll()
        if type(status) is int:
            shutdown_manager.unregister_process(child)
            self.tools.close()
            return status
        return None


def _bounded_runner(approval, stop, observe, persist, launch_scope):
    if type(launch_scope) is not FpingLaunchScope or stop is not launch_scope.stop_event:
        raise PermissionError("native Heartbeat requires its owner launch scope")
    durable = approval.durable
    if type(durable) is not NativeHeartbeatDurable:
        raise PermissionError("native Heartbeat requires the bounded durable run adapter")
    tools = ExitStack()
    try:
        executable = _pin_tools(tools)
    except BaseException:
        tools.close()  # prelaunch rejection, no process attempted
        raise
    holder = _PinnedHeartbeatChild(tools, launch_scope)
    observe(holder)
    timer = None

    def on_output(payload, stamp, timeout):
        persist(payload, stamp, timeout)
        if durable.capacity_exhausted:
            launch_scope.request_stop()

    try:
        timer = Timer(durable.approval.window_ms / 1000, launch_scope.request_stop)
        timer.daemon = True
        timer.start()
        for _ in run_fping_v5_json(
            target=approval.target, period_ms=approval.period_ms, timeout_ms=approval.timeout_ms,
            fping_path=executable, count_json=None, stop_event=stop, parse_output=False,
            process_observer=lambda child: setattr(holder, "child", child), persist_timed_output=on_output,
            launch_scope=launch_scope,
        ):
            pass
    except FpingProcessExitUnconfirmed as exc:
        # On a later stop, check that the original watcher and child both exited.
        holder.stop_watcher = exc.stop_watcher
        raise
    finally:
        if timer is not None:
            timer.cancel()
            if timer.ident is not None:
                timer.join()
        # The runner has unwound; no worker can make a new claim through it.
        # Early preparation failures and cooperative cancellation both have
        # the same no-spawn proof, but a Popen exception after claim does not.
        claimed, launch_child = launch_scope.launch_observation()
        holder.no_spawn = not claimed and launch_child is None and holder.child is None
        holder.finished = True


def make_native_heartbeat_desktop(approval: TrustedHeartbeatNativeRun):
    """Return exact Desktop approval+runner for an explicitly started Host owner."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not TrustedHeartbeatNativeRun:
        raise PermissionError("independent native Desktop Heartbeat approval required")
    first = approval.slots[0]
    return (
        TrustedIntegerHeartbeatDesktopApproval(
            first.reservation.enrollment.site_id, first.run_id, first.target,
            approval.period_ms, approval.timeout_ms, NativeHeartbeatDurable(approval),
        ),
        LaunchScopedHeartbeatRunner(_bounded_runner),
    )
