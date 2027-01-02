"""One Deep MR work unit at the existing native worker's dispatch boundary.

This owner does not create, submit to, or wait on a scheduler. Do not mount it
for a native backend that cannot split inert preparation, a bounded atomic
launch action, and a lock-free continuation. A legacy monolithic starter is
not a valid launch port. No actual product native backend is wired here.
"""

from collections.abc import Callable
from dataclasses import dataclass
from secrets import token_hex
from threading import Event, Lock

from netconsole.backend.v2_product_deep_mr_contract import (
    DeepMrDispatchReadback,
    DeepMrDrainReadback,
    DeepMrEligibility,
    DeepMrProbeReadback,
    DeepMrScope,
    DeepMrSessionGate,
    DeepMrState,
    DeepMrTask,
)
from netconsole.repositories.v2_product_runtime_targets import RuntimeTargetPreview


@dataclass(frozen=True, slots=True)
class PreparedDeepMrLaunch:
    """Native port: only commit may initiate work; run may only service it.

    commit must perform the actual irrevocable (short, bounded) native handoff
    before returning. It must not defer that handoff to run, wait for SSH or
    collection, wait for drain, or reenter the owner. Preparation must not
    acquire live native resources or create device work. Exceptions after
    commit is entered do not distinguish a failed launch from an active one.
    """

    commit: Callable[[Event], None]
    run: Callable[[], None]

    def __post_init__(self) -> None:
        if not callable(self.commit) or not callable(self.run):
            raise TypeError("Deep MR requires separate commit and continuation callbacks")


class DeepMrDispatchOwner:
    """Order exact stop and the actual native launch commit under one lock."""

    def __init__(
        self, scope: DeepMrScope, *, current_scope: DeepMrScope, current_endpoint: RuntimeTargetPreview,
        eligibility: DeepMrEligibility, probe_task: DeepMrTask, work_unit_id: str,
        clock_ns: Callable[[], int], prepare_native: Callable[[DeepMrScope, str, DeepMrTask], PreparedDeepMrLaunch],
    ) -> None:
        self._scope = scope
        self._work_unit_id = work_unit_id
        self._clock_ns = clock_ns
        self._prepare_native = prepare_native
        self._gate = DeepMrSessionGate(
            scope, current_scope=current_scope, current_endpoint=current_endpoint, eligibility=eligibility,
            probe_task=probe_task, work_unit_id=work_unit_id, now_ns=clock_ns(),
        )
        self._lock = Lock()
        self._stop = Event()
        self._stop_id = token_hex(16)
        self._worker_active = False

    @property
    def state(self) -> DeepMrState:
        with self._lock:
            return self._gate.state

    def confirm_probe(self, readback: DeepMrProbeReadback) -> None:
        with self._lock:
            self._gate.confirm_probe(readback, now_ns=self._clock_ns())

    def dispatch_at_worker(
        self, *, current_scope: DeepMrScope, work_unit_id: str, current_endpoint: RuntimeTargetPreview,
        eligibility: DeepMrEligibility, probe: DeepMrProbeReadback, mr_task: DeepMrTask,
    ) -> bool:
        """True means commit returned; it is not an independent dispatch readback."""
        with self._lock:
            if type(work_unit_id) is not str or work_unit_id != self._work_unit_id:
                raise PermissionError("Deep MR work unit changed")
            if self._stop.is_set():
                return False
            if self._worker_active or self._gate.state is not DeepMrState.READY:
                raise RuntimeError("Deep MR worker reservation not available")
            self._worker_active = True
        commit_entered = False
        try:
            prepared = self._prepare_native(self._scope, self._work_unit_id, mr_task)
            if type(prepared) is not PreparedDeepMrLaunch:
                raise TypeError("Deep MR cannot use a monolithic native starter")
            with self._lock:
                if self._stop.is_set():
                    return False
                self._gate.authorize_mr(
                    current_scope=current_scope, current_endpoint=current_endpoint, eligibility=eligibility,
                    readback=probe, mr_task=mr_task, now_ns=self._clock_ns(),
                )
                # No unlocked gap between consuming authorization and the
                # one irrevocable action. Only this bounded handoff holds the lock.
                commit_entered = True
                prepared.commit(self._stop)
            prepared.run()
            return True
        except BaseException:
            if commit_entered:
                with self._lock:
                    if not self._stop.is_set():
                        self._request_stop_locked(self._scope, self._work_unit_id)
            raise
        finally:
            with self._lock:
                self._worker_active = False

    def confirm_mr_dispatch(self, readback: DeepMrDispatchReadback) -> None:
        with self._lock:
            self._gate.confirm_mr_dispatch(readback, now_ns=self._clock_ns())

    def _request_stop_locked(self, scope: DeepMrScope, work_unit_id: str) -> str:
        self._gate.request_stop(
            scope, work_unit_id=work_unit_id, stop_id=self._stop_id, now_ns=self._clock_ns(),
        )
        self._stop.set()
        return self._stop_id

    def request_stop(self, scope: DeepMrScope, *, work_unit_id: str) -> str:
        with self._lock:
            return self._request_stop_locked(scope, work_unit_id)

    def confirm_closed(self, proof: DeepMrDrainReadback) -> None:
        with self._lock:
            if self._worker_active:
                raise RuntimeError("Deep MR native worker exit is unconfirmed")
            self._gate.confirm_closed(proof, now_ns=self._clock_ns())
