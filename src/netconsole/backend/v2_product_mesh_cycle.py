"""Periodic Mesh-Link and radio-scoped MR observations over native finite owners."""
from contextlib import ExitStack
from dataclasses import dataclass, asdict, replace
from ipaddress import ip_address
import json
import re
from secrets import token_hex
from sqlite3 import DatabaseError
from threading import Event, RLock, Thread
from time import monotonic, monotonic_ns, sleep, time_ns

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.backend.v2_persistent_collection_admission import (
    catalog_collection_job_id, wait_for_catalog_connection_capacity,
)
from netconsole.backend.v2_product_runtime_ssh_drain import run_native_finite_ssh_collection
from netconsole.backend.v2_product_mr_mesh_approval import MeshOwnerLockBusy
from netconsole.backend.v2_product_runtime_mesh import (
    AcCycleRoundPreparationFailed, MrCycleRoundPreparationFailed, _is_sqlite_contention,
)
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_ac_mesh_runtime_origins import require_resident_ac_mesh_terminal
from netconsole.repositories.v2_online_mr_sessions import (
    OnlineMrSession, confirm_online_mr_round, create_online_mr_group, create_online_mr_session, finish_online_mr_session,
    list_online_mr_session_history, read_online_mr_group, read_online_mr_resident_cycle, read_online_mr_session,
)
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
from netconsole.services.online_mr.v2_native_mr_radio_statistics import (
    MR_RADIO_SCOPED_OPERATIONS, MR_RADIO_STATISTICS, SUPPORTED_AR5DRV_RADIOS,
)

_OPERATIONS = {
    "mr-mesh-link": "MR_MESH_LINK", "ac-mesh-link": "AC_MESH_LINK",
    "mr-channel-busy": "MR_CHANNEL_BUSY", "mr-radio-statistics": MR_RADIO_STATISTICS,
}
_MAX_ROUNDS=100000
_NO_STORE={"Cache-Control":"no-store"}
_ERRORS=(OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError,DatabaseError,HTTPException)


class _TerminalProofPending(RuntimeError):
    """Only explicitly observed owner-lock or scheduler-slot contention."""


@dataclass(frozen=True,slots=True)
class MeshCycleTarget:
    device_id:str
    address_id:str
    role:str
    address:str
    radio:int|None=None


def parse_mesh_cycle_target(value, *, radio_scoped=False):
    keys = {"device_id", "address_id", "role", "address"}
    if radio_scoped:
        keys.add("radio")
    if type(value) is not dict or value.keys() != keys:
        raise ValueError("exact native cycle target required")
    for key in ("device_id","address_id"):
        if type(value[key]) is not str or not re.fullmatch("[1-9][0-9]{0,18}",value[key]):
            raise ValueError("invalid Mesh-Link cycle identity")
        require_id(int(value[key]))
    if value["role"] not in ("PRIMARY","BACKUP") or type(value["address"]) is not str or str(ip_address(value["address"]))!=value["address"]:
        raise ValueError("invalid native MR cycle address")
    if "radio" in value and (type(value["radio"]) is not int or value["radio"] not in SUPPORTED_AR5DRV_RADIOS):
        raise ValueError("invalid MR cycle radio")
    return MeshCycleTarget(**value)


class ProductMeshCycle:
    """No overlapping rounds, missed-period catchup, new capture engine or raw credential storage."""
    def __init__(self,coordinator,scheduler,site):
        self.coordinator,self.scheduler,self.site=coordinator,scheduler,site
        self.runtime=coordinator._admission
        self._lock=RLock()
        self._stop=Event()
        self._active=False
        self._seen=set()
        self._cycle_id=None
        self._token=None
        self._target=None
        self._period=None
        self._state="idle"
        self._started=0
        self._completed=0
        self._lifetime_rounds=0
        self._last=None
        self._last_execution_time_ns = None
        self._next_eligible = None
        self._current=None
        self._parked=None
        self._parked_proof_failed=False
        self._failure_reason=None
        self._online_session=None
        self._deep_ground_cursor = None
        self._pending_pre_dispatch=None
        self._pending_ac_pre_dispatch = None
        self._pending_online_finish=None
        self._online_finish_busy = False

    @property
    def active(self):
        with self._lock:return self._active

    def snapshot(self):
        with self._lock:
            target = asdict(self._target) if self._target else None
            if target is not None and target["radio"] is None:
                del target["radio"]
            snapshot={"cycle_id":self._cycle_id,"state":self._state,"active":self._active,
                    "target":target,"period_seconds":self._period,
                    "rounds_started":self._started,"rounds_completed":self._completed,
                    "failure_reason":self._failure_reason,"last":self._last.copy() if self._last else None}
            next_eligible = self._next_eligible
            snapshot["last_execution_time_ns"] = self._last_execution_time_ns
            snapshot["last_execution_round"] = self._completed if self._last is not None else None
            snapshot["next_eligible_time_ns"] = (
                next_eligible[1] if next_eligible is not None and self._active
                and self._state == "waiting" and self._running() and monotonic() < next_eligible[0] else None
            )
            if self._online_session is not None:
                snapshot["online_session_id"]=str(self._online_session.online_session_id)
            return snapshot

    def _credential(self,store,target):
        device,address=int(target.device_id),int(target.address_id)
        current=self.runtime.preview_target(device,address)
        kind="ac" if self.coordinator.operation=="AC_MESH_LINK" else "mr"
        if (current.kind,current.role,current.address)!=(kind,target.role,target.address):
            raise PermissionError("native cycle target changed")
        if self.coordinator.operation in MR_RADIO_SCOPED_OPERATIONS:
            if type(target.radio) is not int or target.radio not in SUPPORTED_AR5DRV_RADIOS:
                raise PermissionError("MR cycle requires an exact radio selector")
        elif target.radio is not None:
            raise PermissionError("radio selector requires a radio-scoped MR cycle")
        status=store.status(device,address)
        if (status["configured"],status["unreadable"],status["role"],status["address"])!=(True,False,target.role,target.address):
            raise PermissionError("native cycle saved credential unavailable")
        return status["scope_key"]

    def consume_deep_ground(self, context, *, read_snapshot):
        """Uninstalled Core boundary; no default source or dispatch authority.

        Call outside the slot lock. The injected source must independently
        read scope and bounded native observations using the same clock.
        """
        from netconsole.application.rail_transit.v2_deep_mr_eligibility import (
            DeepMrQualification,
            DeepMrQualificationState,
        )
        from netconsole.application.rail_transit.v2_deep_mr_ground_evidence import (
            DeepMrGroundReadContext,
            read_deep_mr_ground_eligibility,
        )

        unknown = DeepMrQualification(DeepMrQualificationState.UNKNOWN)
        if read_snapshot is None or type(context) is not DeepMrGroundReadContext or context.last_consumed_sequence != 0:
            return unknown
        with self._lock:
            session, stop, generation = self._online_session, self._stop, self._cycle_id
            cursor = self._deep_ground_cursor
            if not self._deep_ground_live(context.scope):
                return unknown
            if cursor is not None:
                current, _, owned_session = cursor
                if owned_session is not session:
                    return unknown
                context = replace(context, last_consumed_sequence=current.last_consumed_sequence)
                if current != context:
                    return unknown
        read_time = -1 if cursor is None else cursor[1]

        def clock():
            nonlocal read_time
            now = monotonic_ns()
            if now < read_time:
                raise ValueError("Deep MR clock regressed")
            read_time = now
            return now

        result = read_deep_mr_ground_eligibility(context, read_snapshot=read_snapshot, monotonic_ns=clock)
        if result.state is not DeepMrQualificationState.ELIGIBLE:
            return unknown
        with self._lock:
            if (self._online_session is not session or self._stop is not stop or self._cycle_id != generation
                    or self._deep_ground_cursor is not cursor or not self._deep_ground_live(context.scope)):
                return unknown
            now = monotonic_ns()
            if not read_time <= now < result.expires_ns:
                return unknown
            self._deep_ground_cursor = (
                replace(context, last_consumed_sequence=result.evidence.sequence), now, session,
            )
            return result

    def _deep_ground_live(self, scope):
        session = self._online_session
        target = self._target
        return (
            self.coordinator.operation == "MR_MESH_LINK" and self._active and self._running()
            and type(session) is OnlineMrSession and session.state == "RUNNING" and session.closed_at_ns is None
            and type(target) is MeshCycleTarget
            and (scope.site_id, scope.launch_id, scope.online_session_id) == (
                self.site.site_id, self.runtime.launch_id, session.online_session_id,
            )
            and (session.site_id, session.launch_id) == (scope.site_id, scope.launch_id)
            and (scope.target.device_id, scope.target.address_id, scope.target.role, scope.target.address) == (
                session.device_id, session.address_id, session.role, session.address,
            )
            and (target.device_id, target.address_id, target.role, target.address) == (
                str(session.device_id), str(session.address_id), session.role, session.address,
            )
        )

    def _begin(self,cycle_id,target,period,token,online_session,group_stop):
        if self._deep_ground_cursor is not None:
            scope = self._deep_ground_cursor[0].scope
            previous = self._deep_ground_cursor[2]
            if (type(previous) is OnlineMrSession and type(online_session) is OnlineMrSession
                    and (previous.site_id, previous.launch_id, previous.online_session_id) == (
                        scope.site_id, scope.launch_id, scope.online_session_id,
                    )
                    and previous.state in {"STOPPED", "PARTIAL", "FAILED", "ROUND_LIMIT"}
                    and previous.closed_at_ns is not None
                    and online_session.state == "RUNNING" and online_session.closed_at_ns is None
                    and (online_session.site_id, online_session.launch_id) == (scope.site_id, scope.launch_id)
                    and online_session.online_session_id > scope.online_session_id):
                self._deep_ground_cursor = None
        self._online_session=online_session
        self._pending_online_finish=None
        self._online_finish_busy = False
        self._seen.add(cycle_id)
        self._cycle_id,self._target,self._period,self._token=cycle_id,target,period,token
        self._active,self._state=True,"starting"
        self._stop=group_stop if group_stop is not None else Event()
        self._started=0;self._completed=0;self._last=None;self._failure_reason=None
        self._last_execution_time_ns = None
        self._next_eligible = None

    def fail_unstarted_group_member(self,cycle_id,target,period,online_session):
        with self._lock:
            self._begin(cycle_id,target,period,None,online_session,None)
            self._finalize("failed","WORKER_START_FAILED")

    def start(self,cycle_id,target,period,*,reserved=None,gate=None,
              online_session=None,group_stop=None,on_failure=None,resident_ac=False,resident_radio_plan_sha256=None):
        if (type(cycle_id) is not str or not re.fullmatch("[a-f0-9]{32}",cycle_id)
                or type(target) is not MeshCycleTarget or type(period) is not int or not 5<=period<=3600):
            raise ValueError("invalid native cycle start")
        if reserved is None:
            store=ProductSshCredentialStore(self.runtime)
            key=self._credential(store,target)
            token=object()
        else:
            store,key,token=reserved
        with self._lock:
            if (self._active or self._parked is not None or self._pending_pre_dispatch is not None
                    or self._pending_ac_pre_dispatch is not None
                    or cycle_id in self._seen or len(self._seen)>=1000 or self._lifetime_rounds>=_MAX_ROUNDS
                    or not self.site.active()):
                raise PermissionError("Mesh-Link cycle unavailable")
            if reserved is None:self.coordinator.reserve_cycle(token,int(target.device_id))
            self._begin(cycle_id,target,period,token,online_session,group_stop)
        try:
            Thread(target=self._run,args=(target,period,store,key,token,gate,on_failure,cycle_id if resident_ac else None,
                                          resident_radio_plan_sha256),
                   name="v2-mesh-observation-cycle",daemon=False).start()
        except BaseException:
            with self._lock:
                try:self._finalize("failed","WORKER_START_FAILED")
                finally:self.coordinator.release_cycle(token)
            raise

    def _confirm_online_round(self,owner,evidence):
        session=self._online_session
        if session is None:return
        task_id,session_id=int(evidence["task_id"]),int(evidence["session_id"])
        outcome=evidence["outcome"]
        receipt=evidence["raw_receipt_sha256"]
        with self.runtime.hold_site() as (site, _, __):
            if outcome=="FAILED":
                # A positive host-exit recovery can leave verified Raw on an
                # unsuccessful Task. Keep it in replay without claiming Facts.
                task=read_collection_task(site,task_id)
                if task is not None and task.raw_receipt_sha256 is not None:
                    item=owner.read_collection_evidence(task_id).item
                    if (item.task_id,item.session_id,item.outcome,item.raw_receipt_sha256)!=(
                            task_id,session_id,outcome,task.raw_receipt_sha256):
                        raise PermissionError("Online MR recovered Raw evidence differs")
                    receipt=item.raw_receipt_sha256
            confirm_online_mr_round(
                site,session,launch_id=self.runtime.launch_id,task_id=task_id,session_id=session_id,
                outcome=outcome,fact_count=evidence["fact_count"],raw_receipt_sha256=receipt,
            )

    def _finish_online_session(self,state):
        original = self._online_session
        if original is not None:
            with self.runtime.hold_site() as (site, _, __):
                self._online_session = finished = finish_online_mr_session(
                    site, original, launch_id=self.runtime.launch_id, state=state.upper(),
                )
            cursor = self._deep_ground_cursor
            # Only the existing persistence finish path may transfer ownership
            # to its exact returned row. A substituted equal session is not proof.
            if (cursor is not None and cursor[2] is original and type(finished) is OnlineMrSession
                    and finished.state == state.upper() and finished.closed_at_ns is not None
                    and replace(finished, state=original.state, closed_at_ns=original.closed_at_ns) == original):
                self._deep_ground_cursor = cursor[0], cursor[1], finished

    def _record_round_result(self, evidence):
        self._last = evidence
        self._completed += 1
        self._last_execution_time_ns = str(time_ns())

    def _record_pre_dispatch_failure(self, admission):
        self._record_round_result({
            "task_id": str(admission.task_id), "session_id": str(admission.session_id),
            "outcome": "FAILED", "fact_count": None, "raw_receipt_sha256": None, "observed_at_ns": None,
        })

    def _finalize(self,state,reason):
        self._online_finish_busy = False
        try:
            self._finish_online_session(state)
        except _ERRORS as exc:
            self._pending_online_finish=(state,reason)
            self._online_finish_busy = state != "drain_unconfirmed" and _is_sqlite_contention(exc)
            state="drain_unconfirmed";reason="DRAIN_UNCONFIRMED"
        else:
            self._pending_online_finish=None
        self._state=state;self._active=False;self._failure_reason=reason

    def _running(self):
        return not self._stop.is_set() and self.site.active()

    def _cancel(self,current):
        dispatch,owner,target=current
        try:self.coordinator.cancel(dispatch)
        except _ERRORS:pass
        self.scheduler.cancel_owned(catalog_collection_job_id(self.coordinator.operation,self.site.site_id,int(target.device_id)),owner)

    def stop(self,cycle_id=None):
        with self._lock:
            if cycle_id is not None and cycle_id!=self._cycle_id:
                raise PermissionError("Mesh-Link cycle identity changed")
            self._stop.set()
            current=self._current
            if self._active:self._state="stopping"
        if current:self._cancel(current)
        self.observe_recovery()

    def _prove_terminal(self,owner,target):
        admission=owner._drain_admission()
        if target.radio is not None and owner._runtime_binding.slot.radio != target.radio:
            raise RuntimeError("MR Channel Busy cycle radio differs from prepared task")
        snap=owner.task_snapshot(report_lock_contention=True)
        if snap["status"]=="LOCK_BUSY":
            raise _TerminalProofPending("Mesh-Link cycle native owner lock still occupied")
        if snap["status"]!="READ" or len(snap["tasks"])!=1:
            raise RuntimeError("Mesh-Link cycle terminal evidence unavailable")
        task=snap["tasks"][0]
        if (str(task["task_id"]),str(task["session_id"]))!=(str(admission.task_id),str(admission.session_id)):
            raise RuntimeError("Mesh-Link cycle task identity differs")
        raw_state=task["state"]
        if raw_state not in {"COMPLETED","RAW_ONLY","FAILED","CANCELLED"}:
            raise RuntimeError("Mesh-Link cycle durable task not terminal")
        state=owner.unattended_state
        if state=="BUSY":
            raise _TerminalProofPending("Mesh-Link cycle native owner lock still occupied")
        if state in {"DRAIN_UNCONFIRMED","NOT_STARTED"}:
            raise RuntimeError("Mesh-Link cycle native owner not terminal")
        if self.scheduler.owns_job(catalog_collection_job_id(self.coordinator.operation,self.site.site_id,int(target.device_id)),owner):
            raise _TerminalProofPending("Mesh-Link cycle scheduler slot not released")
        result={"task_id":str(admission.task_id),"session_id":str(admission.session_id),"outcome":task["outcome"],"fact_count":task["fact_count"],"raw_receipt_sha256":None,"observed_at_ns":None}
        if task["outcome"] in {"OBSERVED","RAW_ONLY"}:
            evidence=owner.read_collection_evidence(admission.task_id)
            item=evidence.item
            if (item.task_id,item.session_id,item.outcome,item.fact_count)!=(admission.task_id,admission.session_id,task["outcome"],task["fact_count"]):
                raise RuntimeError("Mesh-Link cycle durable evidence differs")
            result["raw_receipt_sha256"]=item.raw_receipt_sha256
            result["observed_at_ns"]=str(item.observed_at_ns)
        return result

    def _prove_terminal_after_dispatch(self,owner,target):
        # A concurrent stop/status may temporarily own the exact native lock
        # after the capture future has returned. Retry only this proven
        # contention, never a failed identity, Raw, receipt or Facts check.
        for attempt in range(5):
            try:return self._prove_terminal(owner,target)
            except (_TerminalProofPending,MeshOwnerLockBusy):
                if attempt==4:raise
                sleep(0.05)

    def _run(self,target,period,store,key,token,gate=None,on_failure=None,resident_ac_cycle_id=None,
             resident_radio_plan_sha256=None):
        final="stopped"
        failure=None
        device,address=int(target.device_id),int(target.address_id)
        try:
            if gate is not None:gate.wait()
            for _ in range(_MAX_ROUNDS-self._lifetime_rounds):
                if not wait_for_catalog_connection_capacity(self.scheduler, self._stop, self.site.active):
                    break
                dispatch=token_hex(16);owner=None;stage="TARGET_OR_CREDENTIAL_CHANGED";proof_started=False
                try:
                    with self._lock:self._state="preparing"
                    if self._credential(store,target)!=key:raise PermissionError("Mesh-Link cycle credential scope changed")
                    stage="TASK_PREPARATION_FAILED"
                    with self._lock:
                        if not self._running():break
                        options={} if self._online_session is None else {"online_session":self._online_session}
                        if resident_ac_cycle_id is not None:
                            options["resident_ac_round"] = (resident_ac_cycle_id, target.role, target.address)
                        if self.coordinator.operation == MR_RADIO_STATISTICS:
                            options["radio_cycle_round"] = (
                                self._cycle_id, self._started + 1, target.role, target.address, period,
                                resident_radio_plan_sha256,
                            )
                        scope,owner=self.coordinator.prepare_cycle(token,device,address,dispatch,radio=target.radio,**options)
                        self._current=(dispatch,owner,target)
                        self._started+=1
                        self._lifetime_rounds+=1
                    if not self._running():raise InterruptedError("Mesh-Link cycle stopped")
                    if (scope["role"],scope["address"])!=(target.role,target.address):raise PermissionError("Mesh-Link cycle prepared address differs")
                    stage="CREDENTIAL_DELIVERY_FAILED"
                    credentials=store.resolve(device,address,expected_scope=key)
                    if credentials is None:raise PermissionError("Mesh-Link cycle credential unavailable")
                    self.coordinator.provide(dispatch,scope,credentials.port,credentials.username,credentials.password)
                    del credentials
                    with self._lock:
                        if not self._running():raise InterruptedError("Mesh-Link cycle stopped")
                        self._state="running"
                    stage="COLLECTION_OR_TERMINAL_CHECK_FAILED"
                    result=run_native_finite_ssh_collection(self.scheduler,site=self.site,operation=self.coordinator.operation,
                        device_id=device,address_id=address,dispatch_id=dispatch,runtime_owner=self.coordinator,
                        connection_hold_stop=self._stop)
                    proof_started=True
                    evidence=self._prove_terminal_after_dispatch(owner,target)
                    if (result["status"],str(result["task_id"]),str(result["session_id"]),result["count"],result["raw_receipt_sha256"])!=(
                        evidence["outcome"].lower(),evidence["task_id"],evidence["session_id"],evidence["fact_count"],evidence["raw_receipt_sha256"]):
                        raise RuntimeError("Mesh-Link cycle returned evidence differs")
                    with self._lock:
                        self._confirm_online_round(owner,evidence)
                        self._record_round_result(evidence)
                    if evidence["outcome"]!="OBSERVED":
                        final="partial" if self._running() else "stopped"
                        failure="ROUND_NOT_OBSERVED" if final=="partial" else None
                        break
                except Exception as exc:
                    # A worker exception must never present a falsely drained
                    # cycle. Keep its exact owner until terminal evidence.
                    if isinstance(exc, AcCycleRoundPreparationFailed):
                        with self._lock:
                            self._started += 1
                            self._lifetime_rounds += 1
                            stopped = self._stop.is_set()
                            result_state = "stopped" if stopped else "failed"
                            try:
                                self.coordinator.retry_ac_cycle_pre_dispatch_failure(exc, token)
                            except _ERRORS:
                                self._pending_ac_pre_dispatch = (exc, result_state, token)
                                final, failure = "drain_unconfirmed", "DRAIN_UNCONFIRMED"
                            else:
                                self._record_pre_dispatch_failure(exc.origin.admission)
                                final = result_state
                                failure = None if stopped else stage
                    elif isinstance(exc,MrCycleRoundPreparationFailed):
                        with self._lock:
                            self._started+=1
                            self._lifetime_rounds+=1
                            if exc.confirmed:
                                self._record_pre_dispatch_failure(exc.admission)
                            else:
                                retryable = _is_sqlite_contention(exc.__cause__)
                                if retryable or self.coordinator.operation == MR_RADIO_STATISTICS:
                                    self._pending_pre_dispatch = (exc.admission, exc.error_code, token, retryable)
                        final="failed" if exc.confirmed else "drain_unconfirmed"
                        failure=stage if exc.confirmed else "DRAIN_UNCONFIRMED"
                    elif owner is None:
                        final="failed" if self._running() else "stopped"
                        failure=stage if final=="failed" else None
                    elif proof_started:
                        # The native future returned, but its exact proof
                        # failed or differed. Do not mask a definite mismatch
                        # by immediately asking for a second proof.
                        with self._lock:
                            self._parked=(owner,target,token)
                            self._parked_proof_failed=not (
                                isinstance(exc,(_TerminalProofPending,MeshOwnerLockBusy))
                                or (self._online_session is not None and _is_sqlite_contention(exc))
                            )
                        final="drain_unconfirmed"
                        failure="DRAIN_UNCONFIRMED"
                    else:
                        try:
                            self._cancel((dispatch,owner,target))
                            evidence=self._prove_terminal_after_dispatch(owner,target)
                            with self._lock:
                                self._confirm_online_round(owner,evidence)
                                self._record_round_result(evidence)
                            final="stopped" if not self._running() else "partial"
                            failure=stage if final=="partial" else None
                        except Exception:
                            with self._lock:self._parked=(owner,target,token)
                            final="drain_unconfirmed"
                            failure="DRAIN_UNCONFIRMED"
                    break
                finally:
                    with self._lock:self._current=None
                with self._lock:
                    if not self._running():break
                    self._state="waiting"
                    deadline = monotonic() + period
                    if self._lifetime_rounds < _MAX_ROUNDS:
                        self._next_eligible = (deadline, str(time_ns() + period * 1_000_000_000))
                try:
                    if self._stop.wait(max(0, deadline - monotonic())):
                        break
                finally:
                    with self._lock:
                        self._next_eligible = None
            else:
                final="round_limit";failure="ROUND_LIMIT"
        finally:
            with self._lock:
                self._finalize(final,failure)
                if on_failure is not None and failure is not None:
                    self._stop.set()
                if self._parked is None and self._pending_pre_dispatch is None and self._pending_ac_pre_dispatch is None:
                    self.coordinator.release_cycle(token)
            # The stop event gates the next dispatch. Cancel any already active
            # sibling outside the member lock, using the original group ID.
            if on_failure is not None and failure is not None:
                on_failure()

    def recover_terminal_for_status(self, cycle_id):
        """Retry exact MR cycle terminal writes after SQLite contention."""
        with self._lock, ExitStack() as held:
            if self._cycle_id != cycle_id or self._active or self._parked is not None:
                return
            if self._pending_pre_dispatch is not None or self._pending_ac_pre_dispatch is not None:
                # This retry verifies the original coordinator reservation before
                # entering the runtime transaction gate. Preserve that lock order.
                coordinator_lock = self.coordinator._lock
                if not coordinator_lock.acquire(blocking=False):
                    return
                held.callback(coordinator_lock.release)
            elif not self._online_finish_busy or self._started != self._completed:
                return
            gate = self.runtime.pins.reservation.runtime_guard.transaction_gate
            if not gate.acquire(blocking=False):
                return
            held.callback(gate.release)
            self.observe_recovery()

    def observe_recovery(self):
        with self._lock:
            if self._pending_ac_pre_dispatch is not None:
                if self._active:
                    return False
                pending, result_state, token = self._pending_ac_pre_dispatch
                try:
                    self.coordinator.retry_ac_cycle_pre_dispatch_failure(pending, token)
                    self.coordinator.release_cycle(token)
                except _ERRORS:
                    return False
                self._pending_ac_pre_dispatch = None
                self._record_pre_dispatch_failure(pending.origin.admission)
                self._state = result_state
                self._failure_reason = None if result_state == "stopped" else "TASK_PREPARATION_FAILED"
                return True
            if self._pending_pre_dispatch is not None:
                if self._active:
                    return False
                admission, error_code, token, retryable = self._pending_pre_dispatch
                if not retryable:
                    return False
                try:
                    self.coordinator.retry_mr_cycle_pre_dispatch_failure(
                        token, self._online_session, admission, cycle_id=self._cycle_id, error_code=error_code,
                    )
                    self._finish_online_session("failed")
                except _ERRORS:
                    return False
                self.coordinator.release_cycle(token)
                self._pending_pre_dispatch = None
                self._pending_online_finish = None
                self._record_pre_dispatch_failure(admission)
                self._state = "failed"
                self._failure_reason = "TASK_PREPARATION_FAILED"
                return True
            parked=self._parked
            if parked is not None and (self._active or self._parked_proof_failed):return False
            if parked is None:
                if self._pending_online_finish is not None:
                    self._finalize(*self._pending_online_finish)
                return self._state!="drain_unconfirmed"
        owner,target,token=parked
        try:
            if owner.unattended_state=="DRAIN_UNCONFIRMED" and not owner.recover_drain():return False
            evidence=self._prove_terminal(owner,target)
        except _ERRORS:return False
        with self._lock:
            if self._parked is parked:
                try:
                    self._confirm_online_round(owner,evidence)
                    self._finish_online_session("partial")
                except _ERRORS:return False
                self._pending_online_finish=None
                self._record_round_result(evidence)
                self._parked=None
                self._state="partial";self._failure_reason="DRAIN_RECOVERED"
                self.coordinator.release_cycle(token)
        return True

    @property
    def shutdown_drained(self):
        return not self.active and self.observe_recovery()



class ProductMeshCycleGroup:
    """One explicit group of up to two native target cycles; no second scheduler."""
    def __init__(self,coordinator,scheduler,site):
        self.coordinator=coordinator
        self._lock=RLock()
        self._slots=tuple(ProductMeshCycle(coordinator,scheduler,site) for _ in range(2))
        self._members=(self._slots[0],)
        self._cycle_id=None

    @property
    def active(self):
        with self._lock:return any(member.active for member in self._members)

    @property
    def shutdown_drained(self):
        with self._lock:return all(member.shutdown_drained for member in self._members)

    def start_resident(self, cycle_id, targets, period, *, before_dispatch=None, radio_plan_sha256=None):
        """Publish native plan activation before the collection owner can dispatch."""
        if before_dispatch is not None and not callable(before_dispatch):
            raise ValueError("resident Mesh-Link activation callback must be callable")
        if self.coordinator.operation == MR_RADIO_STATISTICS:
            if type(radio_plan_sha256) is not str or not re.fullmatch("[a-f0-9]{64}", radio_plan_sha256) or before_dispatch is None:
                raise ValueError("resident MR radio cycle requires its exact plan and activation callback")
        elif self.coordinator.operation not in {"MR_MESH_LINK", "AC_MESH_LINK"} or radio_plan_sha256 is not None:
            raise ValueError("resident cycle requires its native owner")
        self.start(cycle_id, targets, period, persist_online_mr=self.coordinator.operation == "MR_MESH_LINK",
                   stop_group_on_failure=True,
                   _resident=True, _before_dispatch=before_dispatch, _resident_radio_plan_sha256=radio_plan_sha256)

    def start(self,cycle_id,target,period,*,persist_online_mr=False,stop_group_on_failure=False,_resident=False,
              _before_dispatch=None,_resident_radio_plan_sha256=None):
        targets=target if type(target) is tuple else (target,)
        if (type(cycle_id) is not str or not re.fullmatch("[a-f0-9]{32}",cycle_id) or type(period) is not int or not 5<=period<=3600
                or not 1<=len(targets)<=2 or any(type(t) is not MeshCycleTarget for t in targets) or len({t.device_id for t in targets})!=len(targets)
                or (self.coordinator.operation in MR_RADIO_SCOPED_OPERATIONS and len(targets)!=1)
                or (persist_online_mr and self.coordinator.operation!="MR_MESH_LINK")):
            raise ValueError("select one or two distinct Mesh-Link devices")
        with self._lock:
            if not self.shutdown_drained:raise PermissionError("previous Mesh-Link group not drained")
            members=self._slots[:len(targets)]
            if any(cycle_id in slot._seen for slot in self._slots):raise PermissionError("Mesh-Link cycle identity reused")
            if _resident_radio_plan_sha256 is not None:
                selected, = targets
                if self.read_radio_cycle_terminal(
                    origin_launch_id=members[0].runtime.launch_id, cycle_id=cycle_id, target=selected,
                    period_seconds=period, resident_plan_sha256=_resident_radio_plan_sha256,
                ):
                    raise PermissionError("resident MR radio cycle already has an original round")
            store=ProductSshCredentialStore(self._slots[0].runtime)
            keys=[member._credential(store,t) for member,t in zip(members,targets,strict=True)]
            tokens=[object() for _ in targets]
            if any(len(member._seen)>=1000 or member._lifetime_rounds>=_MAX_ROUNDS for member in members):
                raise PermissionError("Mesh-Link group round budget exhausted")
            self.coordinator.reserve_cycles((token,int(t.device_id)) for token,t in zip(tokens,targets,strict=True))
            gate=Event()
            group_stop=Event() if stop_group_on_failure else None

            def stop_failed_group():
                self.stop_if_current(cycle_id)

            started=[]
            previous=self._members,self._cycle_id
            sessions=(None,)*len(targets)
            self._members=members;self._cycle_id=cycle_id
            try:
                if persist_online_mr:
                    runtime=self._slots[0].runtime
                    with runtime.hold_site() as (site, _, __):
                        if _resident or len(targets) == 2:
                            sessions=create_online_mr_group(site,launch_id=runtime.launch_id,cycle_id=cycle_id,
                                targets=tuple((int(t.device_id),int(t.address_id),t.role,t.address) for t in targets),
                                period_seconds=period)
                        else:
                            selected, = targets
                            sessions = (create_online_mr_session(
                                site, launch_id=runtime.launch_id, device_id=int(selected.device_id),
                                address_id=int(selected.address_id), role=selected.role, address=selected.address,
                                period_seconds=period,
                            ),)
                for member,t,key,token,online_session in zip(members,targets,keys,tokens,sessions,strict=True):
                    member.start(cycle_id,t,period,reserved=(store,key,token),gate=gate,
                                 online_session=online_session,
                                 group_stop=group_stop,on_failure=stop_failed_group if group_stop is not None else None,
                                 resident_ac=_resident and self.coordinator.operation == "AC_MESH_LINK",
                                 resident_radio_plan_sha256=_resident_radio_plan_sha256)
                    started.append(member)
                if _before_dispatch is not None:
                    _before_dispatch()
            except BaseException:
                for member in started:member.stop(cycle_id)
                # A failed Thread.start releases its own reservation; all
                # remaining unstarted reservations must be released exactly.
                for token in tokens[len(started):]:
                    with self.coordinator._lock:
                        if token in self.coordinator._cycle_reservations:self.coordinator.release_cycle(token)
                for member,t,online_session in zip(members,targets,sessions,strict=True):
                    if online_session is not None and member.snapshot()["cycle_id"]!=cycle_id:
                        member.fail_unstarted_group_member(cycle_id,t,period,online_session)
                present=tuple(member for member in members if member.snapshot()["cycle_id"]==cycle_id)
                self._members,self._cycle_id=(present,cycle_id) if present else previous
                raise
            finally:gate.set()

    def read_resident_sessions(self, *, origin_launch_id, cycle_id, target_ids, period_seconds):
        if self.coordinator.operation != "MR_MESH_LINK":
            raise ValueError("resident Online MR sessions require the MR Mesh-Link owner")
        with self._slots[0].runtime.hold_site() as (site, _, __):
            return read_online_mr_resident_cycle(
                site, launch_id=origin_launch_id, cycle_id=cycle_id,
                target_ids=target_ids, period_seconds=period_seconds,
            )

    def read_resident_rounds(self, *, origin_launch_id, cycle_id, targets):
        """Verify old AC Mesh-Link terminal evidence before admitting its replacement."""
        if self.coordinator.operation != "AC_MESH_LINK":
            raise ValueError("resident AC Mesh-Link rounds require its native owner")
        from netconsole.backend.v2_product_runtime_ac_mesh_recovery import require_resident_ac_mesh_round_raw

        runtime = self._slots[0].runtime
        endpoints = tuple((int(t.device_id), int(t.address_id), t.role, t.address) for t in targets)
        with runtime.hold_site() as (site, root, _), runtime.hold_local_source(site) as identity:
            for device, address_id, role, address in endpoints:
                selected = preview_runtime_target(site, device, address_id)
                if (selected.kind, selected.role, selected.address) != ("ac", role, address):
                    raise PermissionError("resident AC Mesh-Link endpoint changed before recovery")
            evidence = require_resident_ac_mesh_terminal(
                site, origin_launch_id=origin_launch_id, cycle_id=cycle_id, source_id=identity.source_id,
                generation_id=identity.generation_id, endpoints=endpoints,
            )
            for row in evidence:
                require_resident_ac_mesh_round_raw(runtime, site, root, row)
            return tuple(row[1] for row in evidence)

    def read_radio_cycle_terminal(self, *, origin_launch_id, cycle_id, target, period_seconds, resident_plan_sha256=None):
        """Reconcile a radio cycle's original Tasks, Sessions and immutable Raw."""
        if self.coordinator.operation != MR_RADIO_STATISTICS or type(target) is not MeshCycleTarget:
            raise ValueError("MR radio cycle terminal requires its exact native owner and endpoint")
        from netconsole.backend.v2_product_runtime_resident_mr_radio import read_radio_cycle_evidence

        runtime = self._slots[0].runtime
        with runtime.hold_site() as (site, root, _), runtime.hold_local_source(site) as identity:
            return read_radio_cycle_evidence(
                runtime, site, root, launch_id=origin_launch_id, cycle_id=cycle_id, source_id=identity.source_id,
                generation_id=identity.generation_id, device_id=int(target.device_id), address_id=int(target.address_id),
                role=target.role, address=target.address, radio=target.radio, period_seconds=period_seconds,
                resident_plan_sha256=resident_plan_sha256,
            )

    def stop(self,cycle_id=None):
        with self._lock:
            if cycle_id is not None and cycle_id!=self._cycle_id:raise PermissionError("Mesh-Link group identity changed")
            for member in self._members:member.stop()

    def stop_if_current(self, cycle_id: str) -> None:
        with self._lock:
            if cycle_id == self._cycle_id:
                self.stop(cycle_id)

    def drained_for_cycle(self, cycle_id: str) -> bool:
        with self._lock:
            # A replacement can be admitted only after the previous group drains.
            return cycle_id != self._cycle_id or self.shutdown_drained

    def recover_terminal_for_status(self):
        with self._lock:
            cycle_id, members = self._cycle_id, self._members
        for member in members:
            member.recover_terminal_for_status(cycle_id)

    def snapshot(self):
        with self._lock:
            rows=[member.snapshot() for member in self._members]
            cycle_id=self._cycle_id
        if len(rows)==1:return rows[0]
        active=any(row["active"] for row in rows)
        if active:
            state=next((name for name in ("stopping","running","preparing","starting","waiting") if any(row["state"]==name for row in rows)),"waiting")
        else:
            state=next((name for name in ("drain_unconfirmed","partial","failed","round_limit","stopped") if any(row["state"]==name for row in rows)),"failed")
        reason=next((row["failure_reason"] for row in rows if row["state"]==state and row["failure_reason"]),None) if not active else None
        next_eligible = min((int(row["next_eligible_time_ns"]) for row in rows
                             if row["next_eligible_time_ns"] is not None), default=None)
        return {"cycle_id":cycle_id,"state":state,"active":active,"target":None,"period_seconds":rows[0]["period_seconds"],
                "next_eligible_time_ns": None if next_eligible is None else str(next_eligible),
                "last_execution_time_ns": None, "last_execution_round": None,
                "rounds_started":sum(row["rounds_started"] for row in rows),"rounds_completed":sum(row["rounds_completed"] for row in rows),
                "failure_reason":reason,"last":None,"members":rows}


def _online_session_summary(session, launch_id):
    result = {
        "online_session_id": str(session.online_session_id),
        "target": {"device_id": str(session.device_id), "address_id": str(session.address_id),
                   "role": session.role, "address": session.address},
        "period_seconds": session.period_seconds,
        "state": session.read_state(launch_id),
        "created_at_ns": str(session.created_at_ns),
        "closed_at_ns": None if session.closed_at_ns is None else str(session.closed_at_ns),
    }
    if session.group_size == 2:
        result["group"] = {"origin_launch_id": session.launch_id, "cycle_id": session.group_cycle_id,
                           "position": session.group_position}
    return result


def install_runtime_mesh_cycles(app:FastAPI,site,launch_id,*,scheduler,mr,ac,channel_busy=None,radio_statistics=None):
    owners = {
        "mr-mesh-link": mr, "ac-mesh-link": ac,
        "mr-channel-busy": channel_busy, "mr-radio-statistics": radio_statistics,
    }
    for owner in owners.values():
        if owner is not None:
            owner.cycle=ProductMeshCycleGroup(owner,scheduler,site)
    path="/api/v2/integer/catalog/mesh-cycle/{operation}"
    def check(request,response,operation,site_id,requested_launch_id,keys):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):raise HTTPException(409,"Mesh-Link cycle scope changed",headers=_NO_STORE)
        if sorted(k for k,_ in request.query_params.multi_items())!=sorted(keys):raise HTTPException(400,"Mesh-Link cycle accepts exact scope",headers=_NO_STORE)
        owner=owners.get(operation)
        if owner is None or owner.cycle is None:raise HTTPException(403,"Mesh-Link cycle unavailable",headers=_NO_STORE)
        if not site.active():raise HTTPException(503,"Mesh-Link cycle site ended",headers=_NO_STORE)
        return owner.cycle
    @app.get(path)
    def status(request:Request,response:Response,operation:str,site_id:str,requested_launch_id:str):
        cycle=check(request,response,operation,site_id,requested_launch_id,("site_id","requested_launch_id"))
        if operation == "mr-mesh-link":
            cycle.recover_terminal_for_status()
        return {"site_id":site_id,"launch_id":launch_id,**cycle.snapshot()}
    @app.post(path+"/stop")
    def stop(request:Request,response:Response,operation:str,site_id:str,requested_launch_id:str,cycle_id:str):
        cycle=check(request,response,operation,site_id,requested_launch_id,("site_id","requested_launch_id","cycle_id"))
        if request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers:raise HTTPException(400,"Mesh-Link cycle stop takes no body",headers=_NO_STORE)
        try:cycle.stop(cycle_id)
        except _ERRORS:raise HTTPException(409,"Mesh-Link cycle stop unconfirmed",headers=_NO_STORE) from None
        result=cycle.snapshot()
        if result["active"] or result["state"]=="drain_unconfirmed":response.status_code=202
        return {"site_id":site_id,"launch_id":launch_id,**result}

    if mr is not None:
        sessions_path = "/api/v2/integer/catalog/mesh-cycle/mr-mesh-link/sessions"

        @app.get(sessions_path)
        def session_history(request: Request, response: Response, site_id: str, requested_launch_id: str,
                            before_session_id: str | None = None):
            keys = ["site_id", "requested_launch_id"]
            if before_session_id is not None:
                keys.append("before_session_id")
            check(request, response, "mr-mesh-link", site_id, requested_launch_id, keys)
            try:
                if before_session_id is not None and re.fullmatch(r"[1-9][0-9]{0,18}", before_session_id) is None:
                    raise ValueError("invalid Online MR session cursor")
                before_id = None if before_session_id is None else require_id(int(before_session_id))
            except ValueError:
                raise HTTPException(400, "invalid Online MR session cursor", headers=_NO_STORE) from None
            try:
                with mr._admission.hold_site() as (owned, _, __):
                    sessions, next_id = list_online_mr_session_history(owned, launch_id, before_id=before_id)
            except _ERRORS:
                raise HTTPException(409, "Online MR session history unavailable", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "Mesh-Link cycle site ended", headers=_NO_STORE)
            return {"site_id": site_id, "launch_id": launch_id,
                    "items": [_online_session_summary(session, launch_id) for session in sessions],
                    "next_session_id": None if next_id is None else str(next_id)}

        @app.get(sessions_path + "/groups/{origin_launch_id}/{cycle_id}")
        def session_group(request: Request, response: Response, site_id: str, requested_launch_id: str,
                          origin_launch_id: str, cycle_id: str):
            check(request, response, "mr-mesh-link", site_id, requested_launch_id, ("site_id", "requested_launch_id"))
            if any(re.fullmatch(r"[0-9a-f]{32}", value) is None for value in (origin_launch_id, cycle_id)):
                raise HTTPException(400, "invalid Online MR group identity", headers=_NO_STORE)
            try:
                with mr._admission.hold_site() as (owned, _, __):
                    members = read_online_mr_group(owned, launch_id=origin_launch_id, cycle_id=cycle_id)
            except _ERRORS:
                raise HTTPException(409, "Online MR group evidence unavailable", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "Mesh-Link cycle site ended", headers=_NO_STORE)
            if members is None:
                raise HTTPException(404, "Online MR group not found", headers=_NO_STORE)
            return {"site_id": site_id, "launch_id": launch_id, "origin_launch_id": origin_launch_id, "cycle_id": cycle_id,
                    "members": [_online_session_summary(member, launch_id) for member in members]}

        @app.get(sessions_path + "/{online_session_id}")
        def session_read(request:Request,response:Response,online_session_id:str,site_id:str,
                         requested_launch_id:str,after_round:str|None=None,limit:str|None=None):
            keys=["site_id","requested_launch_id"]
            if after_round is not None:keys.append("after_round")
            if limit is not None:keys.append("limit")
            check(request,response,"mr-mesh-link",site_id,requested_launch_id,keys)
            try:
                if re.fullmatch(r"[1-9][0-9]{0,18}",online_session_id) is None:
                    raise ValueError("invalid exact Online MR session identity")
                exact_id=require_id(int(online_session_id))
                if after_round is not None and re.fullmatch(r"0|[1-9][0-9]{0,5}",after_round) is None:
                    raise ValueError("invalid Online MR round cursor")
                if limit is not None and re.fullmatch(r"[1-9][0-9]?",limit) is None:
                    raise ValueError("invalid Online MR round page size")
                cursor=0 if after_round is None else int(after_round)
                page_size=32 if limit is None else int(limit)
                if cursor>_MAX_ROUNDS or page_size>32:
                    raise ValueError("Online MR page out of bounds")
            except ValueError:
                raise HTTPException(400,"invalid exact Online MR session query",headers=_NO_STORE) from None
            try:
                with mr._admission.hold_site() as (owned, _, __):
                    page=read_online_mr_session(owned,exact_id,after_round=cursor,limit=page_size)
            except _ERRORS:
                raise HTTPException(409,"Online MR session evidence unavailable",headers=_NO_STORE) from None
            if not site.active():raise HTTPException(503,"Mesh-Link cycle site ended",headers=_NO_STORE)
            if page is None:raise HTTPException(404,"Online MR session not found",headers=_NO_STORE)
            session,rounds,next_round=page
            items=[]
            for row in rounds:
                item=asdict(row)
                for field in ("task_id","session_id","completed_at_ns"):
                    if item[field] is not None:item[field]=str(item[field])
                items.append(item)
            return {"site_id": site_id, "launch_id": launch_id, **_online_session_summary(session, launch_id),
                    "items": items, "next_round": next_round}


def runtime_mesh_cycle_private_command(message,*,coordinators,site_id,launch_id,running,output):
    if type(message) is not dict or message.get("command")!="start-mesh-cycle":return False
    cycle=message.get("request_id")
    if type(cycle) is not str or not re.fullmatch("[a-f0-9]{32}",cycle):return False
    result={"event":"mesh-cycle-start","request_id":cycle,"status":"failed"}
    try:
        target_key="targets" if "targets" in message else "target"
        if (not running() or message.keys()!={"command","request_id","site_id","launch_id","operation",target_key,"period_seconds"}
                or (message["site_id"],message["launch_id"])!=(str(site_id),launch_id)):
            raise PermissionError("Mesh-Link cycle current launch differs")
        operation = _OPERATIONS[message["operation"]]
        owner=coordinators.get(operation)
        if owner is None or owner.cycle is None:raise PermissionError("Mesh-Link cycle unavailable")
        target=message[target_key]
        if operation in MR_RADIO_SCOPED_OPERATIONS:
            if target_key != "target":
                raise ValueError("Radio-scoped MR collection requires one cycle target")
            target = parse_mesh_cycle_target(target, radio_scoped=True)
        elif target_key=="targets":
            if type(target) is not list or not 1<=len(target)<=2:raise ValueError("invalid Mesh-Link cycle group")
            target=tuple(parse_mesh_cycle_target(t) for t in target)
        else:target=parse_mesh_cycle_target(target)
        if operation=="MR_MESH_LINK":
            owner.cycle.start(cycle,target,message["period_seconds"],persist_online_mr=True)
        else:
            owner.cycle.start(cycle,target,message["period_seconds"])
        result["status"]="accepted"
    except _ERRORS:pass
    finally:message.clear()
    output.write(json.dumps(result,separators=(",",":"))+"\n");output.flush()
    return True
