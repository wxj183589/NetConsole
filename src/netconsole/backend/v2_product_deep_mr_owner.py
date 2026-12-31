"""One Deep MR work unit at the existing native worker's dispatch boundary.

This owner does not create, submit to, or wait on a scheduler. The existing
Scheduler worker calls dispatch_at_worker only when it can enter the native
starter, not at HTTP admission or when enqueuing a ticket. The starter owns its
process/SSH work and must honor the cooperative stop event, including at a
prelaunch boundary it can still cancel. The owner never manufactures process,
Raw, Tasks, or Scheduler drain observations.
"""

from collections.abc import Callable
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


class DeepMrDispatchOwner:
    """Linearize stop against transferring one reservation to the native starter."""

    def __init__(
        self, scope: DeepMrScope, *, current_scope: DeepMrScope, current_endpoint: RuntimeTargetPreview,
        eligibility: DeepMrEligibility, probe_task: DeepMrTask, work_unit_id: str,
        clock_ns: Callable[[], int], start_native: Callable[[DeepMrScope, str, DeepMrTask, Event], None],
    ) -> None:
        self._scope = scope
        self._work_unit_id = work_unit_id
        self._clock_ns = clock_ns
        self._start_native = start_native
        self._gate = DeepMrSessionGate(
            scope, current_scope=current_scope, current_endpoint=current_endpoint, eligibility=eligibility,
            probe_task=probe_task, work_unit_id=work_unit_id, now_ns=clock_ns(),
        )
        self._lock = Lock()
        self._stop = Event()
        self._stop_id = token_hex(16)
        self._native_in_flight = False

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
        """True means the reservation was consumed, not that dispatch was observed."""
        with self._lock:
            if type(work_unit_id) is not str or work_unit_id != self._work_unit_id:
                raise PermissionError("Deep MR work unit changed")
            if self._stop.is_set():
                return False
            self._gate.authorize_mr(
                current_scope=current_scope, current_endpoint=current_endpoint, eligibility=eligibility,
                readback=probe, mr_task=mr_task, now_ns=self._clock_ns(),
            )
            # This is the last cancellable dispatch reservation. A concurrent
            # stop now owns cancellation, not the right to assume no dispatch.
            self._native_in_flight = True
        try:
            self._start_native(self._scope, self._work_unit_id, mr_task, self._stop)
        except BaseException:
            with self._lock:
                # The starter might have launched successfully before throwing.
                # Fail closed without expecting its caller to send another stop.
                if not self._stop.is_set():
                    self._request_stop_locked(self._scope, self._work_unit_id)
            raise
        finally:
            with self._lock:
                self._native_in_flight = False
        return True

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
            if self._native_in_flight:
                raise RuntimeError("Deep MR native starter exit is unconfirmed")
            self._gate.confirm_closed(proof, now_ns=self._clock_ns())
