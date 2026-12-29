"""Bounded formal Quick Ping owner seam. No concrete fping adapter registered."""

from collections.abc import Callable, Iterable
from contextlib import ExitStack
from dataclasses import dataclass, field
from threading import Lock
from typing import Protocol

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    TrustedQuickPingDispatchApproval, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import (
    PersistentQuickPingRawReceipt, TrustedQuickPingRawSlot, _publish_pair, _timed_receipt,
)
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    ClaimedQuickPingDispatch, _claim_dispatch_under_held_pins,
)
from netconsole.services.job_center.local_process_adapter import ProcessBudgetExceeded
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_RUN_SECONDS = 5.0
_COMPLETE_OWNED_RUN = object()
_OWNER_CONFIRMED_STOP = object()


class _ProvenQuickPingPrelaunchRejection(ValueError):
    """Trusted native adapter confirms the process launch was never attempted."""


class _FiniteOwnedChild(Protocol):
    """Trusted adapter owns one child, finite combined stdout/stderr and deadline.

    records may return normally only at actual EOF; timeout/early stop must
    raise. finish uses the same deadline and bounded stop/reap, returning the
    observed exit code or None when ownership cannot be released.
    """

    def records(self) -> Iterable[tuple[bytes, str, int]]: ...

    def request_stop(self) -> None: ...

    def finish(self) -> int | None: ...


@dataclass(frozen=True, slots=True)
class BoundedQuickPingRawRun:
    """Evidence of one owned child EOF and confirmed slots, not a task seal."""

    claim: ClaimedQuickPingDispatch
    receipts: tuple[PersistentQuickPingRawReceipt, ...]
    _owner_proof: object | None = field(default=None, init=False, repr=False, compare=False)
    _exit_status: int | None = field(default=None, init=False, repr=False, compare=False)


def _owner_confirmed_exit_status(run: object) -> int | None:
    # In-process capability only: arbitrary/create-from-JSON records (or
    # reconstructed cold receipts without an owner witness) are insufficient.
    if type(run) is BoundedQuickPingRawRun and run._owner_proof is _COMPLETE_OWNED_RUN:
        return run._exit_status
    return None


@dataclass(frozen=True, slots=True)
class _StoppedQuickPingDispatch:
    claim: ClaimedQuickPingDispatch
    receipts: tuple[PersistentQuickPingRawReceipt, ...]
    _owner_proof: object | None = field(default=None, init=False, repr=False, compare=False)


def _owned_cancel_evidence(error: object) -> _StoppedQuickPingDispatch | None:
    if type(error) is QuickPingStopped:
        evidence = error._dispatch
        if type(evidence) is _StoppedQuickPingDispatch and evidence._owner_proof is _OWNER_CONFIRMED_STOP:
            return evidence
    return None


def _confirmed_stop(message, claim, receipts):
    # Only used before any spawn or after finish confirms the owned child exited.
    evidence = _StoppedQuickPingDispatch(claim, tuple(receipts))
    object.__setattr__(evidence, "_owner_proof", _OWNER_CONFIRMED_STOP)
    error = QuickPingStopped(message)
    error._dispatch = evidence
    return error


class _BoundedQuickPingOwner:
    """Private host seam: only a separately qualified finite adapter may call it.

    The legacy loop-mode fping runner is intentionally not a provider. On
    uncertain exit this object must remain owned by the host; it deliberately
    keeps its native scope until the same child confirms exit.
    """

    def __init__(
        self, approval: TrustedQuickPingDispatchApproval, slots: tuple[TrustedQuickPingRawSlot, ...],
    ) -> None:
        if (
            type(approval) is not TrustedQuickPingDispatchApproval
            or type(slots) is not tuple or not 1 <= len(slots) <= 8
            or any(type(item) is not TrustedQuickPingRawSlot or item.start != approval for item in slots)
            or tuple(item.sequence for item in slots) != tuple(range(1, len(slots) + 1))
            or len({item.directory_id for item in slots}) != 1
            or len({identity for item in slots for identity in (item.raw_file_id, item.receipt_file_id)}) != 2 * len(slots)
        ):
            raise ValueError("Quick Ping requires an exact bounded ordered Raw slot allocation")
        self._approval, self._slots = approval, slots
        self._held: ExitStack | None = None
        self._child: _FiniteOwnedChild | None = None
        self._used = False
        self._stop_requested = False
        self._finished = False
        self._late_stop: _StoppedQuickPingDispatch | None = None
        self._lock = Lock()
        self._received = 0

    @property
    def received_count(self) -> int:
        with self._lock:
            return self._received

    def request_stop(self) -> bool:
        with self._lock:
            if self._finished:
                return False
            self._stop_requested = True
            child = self._child
        if child is not None:
            child.request_stop()
        return True

    def _require_not_stopped_before_launch(self, claim: ClaimedQuickPingDispatch | None = None) -> None:
        with self._lock:
            if self._stop_requested:
                message = "Quick Ping stopped before native capture started"
                if claim is not None:
                    raise _confirmed_stop(message, claim, ())
                stopped = QuickPingStopped(message)
                stopped._unclaimed_start = self._approval
                raise stopped

    def release_after_confirmed_exit(self) -> bool:
        if self._held is None:
            return True
        if self._child is None or type(self._child.finish()) is not int:
            return False
        self._held.close()
        self._held = None
        self._child = None
        with self._lock:
            self._finished = True
        return True

    def take_recovered_stop(self) -> "QuickPingStopped | None":
        with self._lock:
            evidence = self._late_stop
            if evidence is None or not self._finished:
                return None
            self._late_stop = None
        return _confirmed_stop("Quick Ping stopped after delayed exit confirmation", evidence.claim, evidence.receipts)

    def run(
        self, spawn: Callable[[str, int, float], _FiniteOwnedChild], *, allow_unreachable: bool = False,
    ) -> BoundedQuickPingRawRun:
        """Private testable integration; no registered HTTP/UI/native caller."""
        if self._used:
            raise ValueError("Quick Ping run owner is one-use")
        self._require_not_stopped_before_launch()
        self._used = True
        authority = self._approval
        admitted = authority.approved_admission
        request = authority.scope.approved_request
        enrollment = authority.scope.reservation.enrollment
        held = ExitStack()
        try:
            site = held.enter_context(_reserve_persistent_v2_collector(
                authority.scope.reservation, approved_tasks_file_id=authority.scope.tasks_file_id,
            ))
            root = held.enter_context(pin_persistent_windows_root(enrollment.root))
            if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
                raise ValueError("Quick Ping Raw root differs from approved enrollment")
            for slot in self._slots:
                _publish_pair(root, slot, site.directory, None, None)
            # A stop during Raw preflight can leave the preparation unclaimed.
            self._require_not_stopped_before_launch()
            claim = _claim_dispatch_under_held_pins(site, request, admitted, authority.approved_address)
            # A stop during the claim still prevents native launch. Keep the
            # consumed dispatch identity and release the prelaunch holds.
            self._require_not_stopped_before_launch(claim)
        except BaseException:
            held.close()
            raise

        # Retain the reservation BEFORE invoking spawn. A provider must never
        # raise after starting an unregistered process; an exception without a
        # child handle leaves the reservation fenced rather than assuming exit.
        self._held = held
        try:
            self._child = spawn(claim.address, len(self._slots), _RUN_SECONDS)
        except (ProcessBudgetExceeded, _ProvenQuickPingPrelaunchRejection):
            # The process budget or native prelaunch rejected before Popen.
            # The one-shot claim remains consumed, but no process depends on
            # the native reservation. All unproven launch errors stay fenced.
            held.close()
            self._held = None
            raise
        receipts = []
        records_drained = False
        stop_error: Exception | None = None
        try:
            with self._lock:
                stop_requested = self._stop_requested
            if stop_requested:
                try:
                    self._child.request_stop()
                except Exception as error:
                    # A child exists. Preserve buffered Raw and confirm exit
                    # before propagating the stop request failure.
                    stop_error = error
            for payload, stamp, timeout in self._child.records():
                # Cancellation stops new process output; it must not discard
                # already accepted bytes during the bounded pipe drain.
                if len(receipts) >= len(self._slots):
                    raise ValueError("Quick Ping output exceeded reserved slots; capture incomplete")
                slot = self._slots[len(receipts)]
                data, evidence = _timed_receipt(slot, claim, payload, stamp, timeout)
                _publish_pair(root, slot, site.directory, payload, data)
                receipts.append(evidence)
                with self._lock:
                    self._received = len(receipts)
            records_drained = True
        finally:
            status = None
            try:
                status = self._child.finish()
            finally:
                if type(status) is not int:
                    # A cleanup error can leave the original child and its Raw awaiting the next stop.
                    with self._lock:
                        if records_drained and self._stop_requested and stop_error is None:
                            self._late_stop = _StoppedQuickPingDispatch(claim, tuple(receipts))
            if type(status) is not int:
                error = RuntimeError("Quick Ping child exit unconfirmed; reservation held")
                if stop_error is not None:
                    raise error from stop_error
                raise error
            with self._lock:
                self._finished = True
                stop_requested = self._stop_requested
            held.close()
            self._held = None
            self._child = None
        if stop_error is not None:
            raise stop_error
        if stop_requested:
            raise _confirmed_stop("Quick Ping stopped before Raw capture completed", claim, receipts)
        # The pinned single-target fping uses 1 for an unreachable host. Only
        # the Desktop caller may forward that candidate to Facts, where the
        # exit must match complete, independently reread probe evidence.
        if (status != 0 and not (allow_unreachable and status == 1)) or not receipts:
            raise RuntimeError("Quick Ping did not produce admissible natural-exit Raw evidence")
        proven = BoundedQuickPingRawRun(claim, tuple(receipts))
        object.__setattr__(proven, "_owner_proof", _COMPLETE_OWNED_RUN)
        object.__setattr__(proven, "_exit_status", status)
        return proven


class QuickPingStopped(RuntimeError):
    """The operator stopped the owned native capture before natural EOF."""

    def __init__(self, message: str):
        super().__init__(message)
        self._dispatch: _StoppedQuickPingDispatch | None = None
        self._unclaimed_start: TrustedQuickPingDispatchApproval | None = None

    def confirms_unclaimed_start(self, approval: TrustedQuickPingDispatchApproval) -> bool:
        return self._unclaimed_start is approval
