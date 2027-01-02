"""Current product launch's aggregate collector observation and terminal drain.

Individual independently approved owners remain the only collection entry points.
This route does not construct owners, authorize work, or claim finalization of
business data based solely on process exit.
"""
from collections.abc import Callable

from fastapi import Body, FastAPI, HTTPException, Request, Response
from netconsole.backend.v2_ground_switch_cycle import parse_unattended_switch_targets
from netconsole.backend.v2_product_quick_ping_batch import parse_quick_ping_batch
from netconsole.backend.v2_unattended_plan import (
    parse_reviewed_switch_targets, parse_unattended_ac_mesh_targets, parse_unattended_ac_targets,
    parse_unattended_mr_radio_targets, parse_unattended_optical_targets,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_unattended_plan_contract import AC_MESH_WIRE_FIELD, MR_RADIO_PLAN_FIELD, MR_RADIO_WIRE_FIELD, OPTICAL_PLAN_FIELD
import re
from threading import Event, Lock, Thread
from time import monotonic, time_ns

_PATH = "/api/v2/integer/unattended"
_NO_STORE = {"Cache-Control": "no-store"}


def install_persistent_unattended_routes(
    app: FastAPI, binding: dict, *, lease_active: Callable[[], bool],
    snapshot: Callable[[], dict], drain: Callable[[], str] | None, tasks_snapshot: Callable[[], dict],
    start_plan: Callable[..., list[dict]] | None = None,
    read_saved_plan: Callable[[], dict] | None = None, save_saved_plan: Callable[..., dict] | None = None,
    stop_finite_plan: Callable[[int], bool] | None = None,
    delete_saved_plan: Callable[..., dict] | None = None, pause_saved_plan: Callable[..., dict] | None = None,
    resume_saved_plan: Callable[..., dict] | None = None,
) -> None:
    def require_scope(request: Request, response: Response, site_id: str, launch_id: str, *, starting=False):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, launch_id) != (str(binding["site_id"]), binding["launch_id"]):
            raise HTTPException(409, "persistent V2 unattended scope changed", headers=_NO_STORE)
        if sorted(key for key, _ in request.query_params.multi_items()) != ["launch_id", "site_id"]:
            raise HTTPException(400, "unattended accepts only the current site and launch", headers=_NO_STORE)
        if request.method == "POST" and not starting and (
            request.headers.get("content-length") not in (None, "0") or "transfer-encoding" in request.headers
        ):
            raise HTTPException(400, "unattended drain accepts no payload", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)

    @app.get(f"{_PATH}/status")
    def status(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        return {**binding, **snapshot()}

    @app.get(f"{_PATH}/tasks")
    def tasks(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        return {**binding, **tasks_snapshot()}

    @app.post(f"{_PATH}/stop")
    def stop(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        result = drain() if drain is not None else None
        observed = snapshot()
        if drain is None:
            result = "pending" if observed.get("prior_trackside_drain_unconfirmed") else "closed"
        # Pending always retains the same owner/lease; a durable finalization
        # failure is not a clean drain even when all native resources closed.
        response.status_code = {"pending": 202, "closed": 200, "failed": 503}[result]
        return {**binding, **observed}

    if stop_finite_plan is not None:
        @app.post(f"{_PATH}/cycle/stop")
        def stop_cycle(request: Request,response: Response,site_id: str,launch_id: str,payload: object=Body(...)):
            require_scope(request,response,site_id,launch_id,starting=True)
            if (type(payload) is not dict or set(payload)!={"generation"}
                    or type(payload["generation"]) is not int or not 1<=payload["generation"]<=2**53-1):
                raise HTTPException(400,"exact finite plan generation required",headers=_NO_STORE)
            drained=stop_finite_plan(payload["generation"])
            response.status_code=200 if drained else 202
            return {**binding,**snapshot()}

    if read_saved_plan is not None and save_saved_plan is not None:
        from netconsole.backend.v2_unattended_plan import parse_saved_unattended_write

        @app.get(f"{_PATH}/plan")
        def read_plan(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            require_scope(request,response,site_id,launch_id)
            return {**binding, **read_saved_plan()}

        @app.put(f"{_PATH}/plan")
        def save_plan(request: Request, response: Response, site_id: str, launch_id: str, payload: object=Body(...)) -> dict:
            require_scope(request,response,site_id,launch_id)
            try:
                plan,expected,syslog_revision=parse_saved_unattended_write(payload)
            except (ValueError,TypeError):
                raise HTTPException(400,"select exact saved unattended configuration",headers=_NO_STORE) from None
            return {**binding,**save_saved_plan(response,site_id,plan,expected,syslog_revision)}

    def plan_expectation(payload, *, resume=False):
        fields = {"expected_revision", "action_token"}
        if resume:
            fields.add("syslog_revision")
        if type(payload) is not dict or set(payload) != fields or any(
            type(payload[key]) is not str or re.fullmatch(r"[a-f0-9]{64}", payload[key]) is None
            for key in ("expected_revision", "action_token")
        ):
            raise HTTPException(400, "review the exact resident plan before changing it", headers=_NO_STORE)
        syslog_revision = payload.get("syslog_revision")
        if syslog_revision is not None and (type(syslog_revision) is not str
                or re.fullmatch(r"[a-f0-9]{64}", syslog_revision) is None):
            raise HTTPException(400, "select the exact Syslog settings revision", headers=_NO_STORE)
        return payload["expected_revision"], payload["action_token"]

    if delete_saved_plan is not None:
        @app.delete(f"{_PATH}/plan")
        def delete_plan(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(...)) -> dict:
            require_scope(request, response, site_id, launch_id)
            return {**binding, **delete_saved_plan(response, site_id, *plan_expectation(payload))}

    if pause_saved_plan is not None:
        @app.post(f"{_PATH}/plan/pause")
        def pause_plan(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(...)) -> dict:
            require_scope(request, response, site_id, launch_id, starting=True)
            return {**binding, **pause_saved_plan(response, *plan_expectation(payload))}

    if resume_saved_plan is not None:
        @app.post(f"{_PATH}/plan/resume", status_code=202)
        def resume_plan(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(...)) -> dict:
            require_scope(request, response, site_id, launch_id, starting=True)
            revision, token = plan_expectation(payload, resume=True)
            return {**binding, **resume_saved_plan(response, site_id, launch_id, revision, token, payload["syslog_revision"])}

    if start_plan is not None:
        @app.post(f"{_PATH}/start", status_code=202)
        def start(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(...)) -> dict:
            require_scope(request, response, site_id, launch_id, starting=True)
            try:
                (targets, heartbeat, heartbeat_targets, mesh_targets, revision, period, ac_targets, switch_targets,
                 switch_endpoints, optical_targets, ac_mesh_targets, mr_radio_targets) = parse_unattended_selection(payload)
            except (ValueError, TypeError):
                raise HTTPException(400, "select valid unattended businesses and addresses", headers=_NO_STORE) from None
            results = start_plan(response, site_id, launch_id, targets, heartbeat, heartbeat_targets, mesh_targets, revision,
                                 period, ac_targets=ac_targets, switch_targets=switch_targets,
                                 **({"switch_endpoints": switch_endpoints} if switch_endpoints is not None else {}),
                                 **({"optical_targets": optical_targets} if optical_targets else {}),
                                 **({"ac_mesh_targets": ac_mesh_targets} if ac_mesh_targets else {}),
                                 **({"mr_radio_targets": mr_radio_targets} if mr_radio_targets else {}))
            return {**binding, **snapshot(), "start_results": results}


def parse_saved_resident_start(plan, syslog_revision):
    """Compile a persisted selection through the normal unattended route parser."""
    from netconsole.backend.v2_unattended_plan import endpoint_plan_wire, optical_plan_wire
    from netconsole.core.v2_unattended_plan_contract import AC_MESH_PLAN_FIELD, AC_PLAN_FIELD, SWITCH_PLAN_FIELD

    return parse_unattended_selection({
        "quick_ping_targets": [{key: str(row[key]) for key in ("device_id", "address_id")} for row in plan["quick_ping"]],
        "heartbeat_targets": [{key: str(row[key]) for key in ("device_id", "address_id")} for row in plan["heartbeat"]],
        "mr_mesh_targets": [{key: str(row[key]) for key in ("device_id", "address_id")} for row in plan["mr_mesh_link"]],
        "syslog": plan["syslog_enabled"],
        "syslog_revision": syslog_revision,
        "period_seconds": plan["period_seconds"],
        "ac_resource_targets": [endpoint_plan_wire(row) for row in plan.get(AC_PLAN_FIELD, ())],
        SWITCH_PLAN_FIELD: [endpoint_plan_wire(row) for row in plan.get(SWITCH_PLAN_FIELD, ())],
        OPTICAL_PLAN_FIELD: [optical_plan_wire(row) for row in plan.get(OPTICAL_PLAN_FIELD, ())],
        AC_MESH_WIRE_FIELD: [endpoint_plan_wire(row) for row in plan.get(AC_MESH_PLAN_FIELD, ())],
        MR_RADIO_WIRE_FIELD: [endpoint_plan_wire(row) for row in plan.get(MR_RADIO_PLAN_FIELD, ())],
    })


def parse_unattended_selection(payload):
    """Validate the entire operator selection before calling any collector."""
    required = {"quick_ping_targets", "syslog", "syslog_revision"}
    if (type(payload) is not dict or set(payload) - {"heartbeat_target", "heartbeat_targets", "mr_mesh_targets",
                                                     "ac_resource_targets", "switch_targets", "period_seconds",
                                                     OPTICAL_PLAN_FIELD, AC_MESH_WIRE_FIELD, MR_RADIO_WIRE_FIELD} != required
        or ("heartbeat_target" in payload) == ("heartbeat_targets" in payload)):
        raise ValueError("exact source selection required")
    raw_targets = payload["quick_ping_targets"]
    if type(raw_targets) is not list:
        raise ValueError("invalid Quick Ping selection")
    targets = tuple() if not raw_targets else parse_quick_ping_batch({"targets": raw_targets})
    heartbeat_targets = ()
    if "heartbeat_targets" in payload:
        raw_heartbeat = payload["heartbeat_targets"]
        if type(raw_heartbeat) is not list:
            raise ValueError("invalid Heartbeat target list")
        heartbeat_targets = parse_quick_ping_batch({"targets":raw_heartbeat}) if raw_heartbeat else ()
    heartbeat = payload.get("heartbeat_target")
    if heartbeat is not None:
        if type(heartbeat) is not dict or set(heartbeat) != {"device_id", "address_id"} or not all(
            type(value) is str and re.fullmatch("[1-9][0-9]{0,18}", value) for value in heartbeat.values()
        ):
            raise ValueError("select exact Heartbeat address")
        heartbeat = tuple(require_id(int(heartbeat[key])) for key in ("device_id", "address_id"))
    mesh_targets=()
    if "mr_mesh_targets" in payload:
        raw_mesh=payload["mr_mesh_targets"]
        if type(raw_mesh) is not list or len(raw_mesh)>2:raise ValueError("select at most two MR Mesh targets")
        parsed=[]
        for target in raw_mesh:
            if type(target) is not dict or set(target)!={"device_id","address_id"}:raise ValueError("select exact MR Mesh device/address identities")
            parsed.extend(parse_quick_ping_batch({"targets":[target]}))
        mesh_targets=tuple(parsed)
        if len(mesh_targets)!=len({target.device_id for target in mesh_targets}):raise ValueError("MR Mesh targets require distinct devices")
    syslog, revision = payload["syslog"], payload["syslog_revision"]
    if type(syslog) is not bool or (syslog and (type(revision) is not str or not re.fullmatch("[a-f0-9]{64}", revision))) or (not syslog and revision is not None):
        raise ValueError("explicit saved Syslog settings revision required")
    ac_targets = parse_unattended_ac_targets(payload.get("ac_resource_targets", []))
    raw_switch_targets = payload.get("switch_targets", [])
    switch_endpoints = None
    if type(raw_switch_targets) is list and any(type(row) is dict and ({"role", "address"} & row.keys()) for row in raw_switch_targets):
        reviewed = parse_reviewed_switch_targets(raw_switch_targets)
        switch_targets = tuple((row["operation"], row["device_id"], row["address_id"]) for row in reviewed)
        switch_endpoints = {(row["device_id"], row["address_id"]): (row["role"], row["address"]) for row in reviewed}
    else:
        switch_targets = parse_unattended_switch_targets(raw_switch_targets)
    optical_targets = parse_unattended_optical_targets(payload.get(OPTICAL_PLAN_FIELD, []))
    ac_mesh_targets = parse_unattended_ac_mesh_targets(payload.get(AC_MESH_WIRE_FIELD, []))
    finite = bool(targets or heartbeat is not None or heartbeat_targets or mesh_targets or ac_targets or switch_targets)
    mr_radio_targets = parse_unattended_mr_radio_targets(payload.get(MR_RADIO_WIRE_FIELD, []))
    if not (finite or optical_targets or ac_mesh_targets or mr_radio_targets or syslog):
        raise ValueError("at least one source must be selected")
    period = payload.get("period_seconds")
    if mr_radio_targets and (finite or optical_targets or ac_mesh_targets or syslog
                             or type(period) is not int or not 5 <= period <= 3600):
        raise ValueError("MR radio requires a standalone periodic plan of 5–3600 seconds")
    if optical_targets and (period is None or heartbeat is not None):
        raise ValueError("trackside FIT-AP requires a periodic plan and batch Heartbeat selection")
    if ac_mesh_targets and (type(period) is not int or period < 5 or heartbeat is not None):
        raise ValueError("AC Mesh-Link requires a periodic plan of at least five seconds and batch Heartbeat selection")
    if period is not None and (type(period) is not int or not 1 <= period <= 3600
                               or not (finite or optical_targets or ac_mesh_targets or mr_radio_targets)):
        raise ValueError("continued finite rounds require a bounded interval")
    if mesh_targets and (period is None or period<5):raise ValueError("MR Mesh unattended cycles require an interval of at least five seconds")
    if ac_targets and (period is None or heartbeat is not None):
        raise ValueError("AC resource plans require a cycle and batch Heartbeat selection")
    if switch_targets and (period is None or heartbeat is not None):
        raise ValueError("switch collection plans require a cycle and batch Heartbeat selection")
    return (targets, heartbeat, heartbeat_targets, mesh_targets, revision, period, ac_targets, switch_targets,
            switch_endpoints, optical_targets, ac_mesh_targets, mr_radio_targets)

class UnattendedCycleOwner:
    """One launch-bound bounded continuation, not another collection scheduler.

    Each round calls existing admitted native owners. No backlog, retry storm,
    synthesized task IDs or historical result cache: only the latest outcomes
    and counters remain in memory; real Tasks/Raw/Facts are independently durable.
    """
    def __init__(self, stop: Event):
        self._stop = stop
        self._lock = Lock()
        self._thread: Thread | None = None
        self._state = "IDLE"
        self._period = None
        self._started = self._completed = 0
        self._last = []
        self._last_execution = None
        self._resident_pending_sha256 = None
        self._next_eligible = None
        self._fault = None
        self._generation = 0
        self._local_stop = None
        self._local_pending = False
        self._start_failure = None

    @property
    def reserved(self) -> bool:
        with self._lock:
            return self._local_stop is not None or self._thread is not None and self._thread.is_alive()

    def request_local_stop(self,generation):
        with self._lock:
            if self._stop.is_set() or self._local_stop is None or self._generation != generation:
                raise ValueError("finite plan no longer selected")
            self._local_pending=True
            self._local_stop.set()

    def retain_start_failure(self, generation, results):
        with self._lock:
            if self._generation == generation and self._local_stop is not None:
                self._start_failure = [dict(result) for result in results]

    def drained_failed_start(self, generation):
        with self._lock:
            return (self._generation == generation and self._local_stop is None
                    and self._start_failure is not None and self._state == "FAILED")

    def mark_local_drain_fault(self,fault):
        with self._lock:
            if self._local_pending:self._fault=fault

    def confirm_local_stop(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            if self._local_pending:
                self._local_pending = False
                self._local_stop = None
                if self._fault=="SYSLOG_ARCHIVE_UNCONFIRMED":self._fault=None
                self._state = "FAILED" if self._start_failure is not None else "STOPPED"
                return True
            if self._stop.is_set():
                self._local_stop = None
            return False

    def retain_drained_result(self, result, *, pending_fault, fault):
        """Replace a pending result only when the original round gains terminal evidence."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            for index, previous in enumerate(self._last):
                if previous["owner"] != result["owner"] or previous["status"] != "UNCONFIRMED":
                    continue
                previous_items, items = previous["items"], result["items"]
                if len(items) > len(previous_items) and items[:len(previous_items)] == previous_items:
                    self._last[index] = result
                    if self._fault == pending_fault:
                        self._fault = fault
                return

    @property
    def active(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot_locked()

    def resident_snapshot(self, resident_pending_sha256: str) -> dict | None:
        """Read only the cycle created for this exact pending lifecycle record."""
        with self._lock:
            if self._resident_pending_sha256 is None or self._resident_pending_sha256 != resident_pending_sha256:
                return None
            return self._snapshot_locked()

    def _snapshot_locked(self) -> dict:
        active = self._thread is not None and self._thread.is_alive()
        start_failure = self._start_failure
        state = ("STOPPING" if self._local_pending or active and self._stop.is_set()
                 else "FAILED" if start_failure is not None else self._state)
        next_eligible = self._next_eligible
        if (state != "WAITING" or not active or self._stop.is_set()
                or self._local_stop is not None and self._local_stop.is_set()
                or next_eligible is not None and monotonic() >= next_eligible[0]):
            next_eligible = None
        execution_round, execution_time, execution_results = self._last_execution or (None, None, ())
        return {"active": active, "state": state, "period_seconds": self._period,
                "last_execution_time_ns": execution_time, "last_execution_round": execution_round,
                "last_execution_results": [dict(result) for result in execution_results],
                "next_eligible_time_ns": None if next_eligible is None else next_eligible[1],
                "rounds_started": self._started, "rounds_completed": self._completed,
                "last_results": [dict(result) for result in (self._last if start_failure is None else start_failure)],
                "fault": self._fault if start_failure is None or self._fault == "SYSLOG_ARCHIVE_UNCONFIRMED"
                else "RESIDENT_ADMISSION_UNCONFIRMED",
                "generation": self._generation, "local_stop_available": self._local_stop is not None and not self._stop.is_set(),
                "local_stop_pending": self._local_pending}

    def start(self, period: int, execute_round: Callable[[], tuple[list[dict], str | None]] | None = None, *,
              observe_rounds: Callable[[], tuple[int, int, str | None] | tuple[int, int, str | None, list[dict]]] | None = None,
              local_stop: Event | None = None, check_renewal: Callable[[], str | None] | None = None,
              check_wait: Callable[[], str | None] | None = None,
              await_round_admission: Callable[[], str | None] | None = None,
              allow_resume_after_resource_hold: bool = False, resident_pending_sha256: str | None = None) -> None:
        if resident_pending_sha256 is not None and (type(resident_pending_sha256) is not str
                or re.fullmatch(r"[0-9a-f]{64}", resident_pending_sha256) is None):
            raise ValueError("invalid resident plan pending identity")
        if (type(period) is not int or not 1 <= period <= 3600
                or (execute_round is None) == (observe_rounds is None)
                or not callable(execute_round if observe_rounds is None else observe_rounds)):
            raise ValueError("invalid continuation bounds")
        with self._lock:
            if self._stop.is_set() or self._local_stop is not None or self._thread is not None and self._thread.is_alive():
                raise RuntimeError("unattended continuation already active or stopping")
            self._generation += 1
            self._local_stop = local_stop
            self._period = period
            self._started = self._completed = 0
            self._last = []
            self._last_execution = None
            self._resident_pending_sha256 = resident_pending_sha256
            self._next_eligible = None
            self._fault = None
            self._start_failure = None
            self._state = "RUNNING"
            try:
                thread = self._thread = Thread(
                    target=self._run, args=(execute_round, observe_rounds, local_stop, check_renewal,
                                            check_wait, await_round_admission, allow_resume_after_resource_hold),
                    daemon=True, name="native-unattended-continuation",
                )
                thread.start()
            except BaseException:
                self._thread = None
                self._state, self._fault = "FAILED", "WORKER_START_FAILED"
                raise

    def _run(self, execute_round, observe_rounds, local_stop, check_renewal, check_wait,
             await_round_admission, allow_resume_after_resource_hold):
        def stopping():
            return self._stop.is_set() or local_stop is not None and local_stop.is_set()
        try:
            if observe_rounds is not None:
                self._observe_rounds(observe_rounds, stopping, local_stop if local_stop is not None else self._stop)
                return
            while True:
                if await_round_admission is not None:
                    with self._lock:
                        if stopping():
                            return
                        self._state = "WAITING"
                    fault = await_round_admission()
                    if fault is not None:
                        with self._lock:
                            if not stopping():
                                self._state, self._fault = "FAILED", fault
                        return
                with self._lock:
                    if stopping():
                        return
                    self._state = "RUNNING"
                    self._started += 1
                results, fault = execute_round()
                with self._lock:
                    self._last = [dict(result) for result in results]
                    if results:
                        self._last_execution = self._started, str(time_ns()), self._last
                    if stopping():
                        self._state = "STOPPED"
                        return
                    if fault is not None:
                        self._state, self._fault = "FAILED", fault
                        # A pause before admission can release an eligible
                        # plan for reselection under the normal preflight.
                        if fault == "RESOURCE_HOLD" and allow_resume_after_resource_hold:
                            self._local_stop = None
                        return
                    self._completed += 1
                    self._state = "WAITING"
                    # Publish the deadline of this wait, before renewal and resource checks.
                    deadline = monotonic() + self._period
                    self._next_eligible = (deadline, str(time_ns() + self._period * 1_000_000_000))
                wait_event = local_stop if local_stop is not None else self._stop
                try:
                    if local_stop is None and check_wait is None:
                        if self._stop.wait(max(0, deadline - monotonic())):
                            return
                    else:
                        while not stopping():
                            if check_wait is not None:
                                fault = check_wait()
                                if fault is not None:
                                    with self._lock:
                                        if not stopping():
                                            self._state, self._fault = "FAILED", fault
                                    return
                            remaining = deadline - monotonic()
                            if remaining <= 0:
                                break
                            wait_event.wait(min(.1, remaining))
                        if stopping():
                            return
                finally:
                    with self._lock:
                        self._next_eligible = None
                if not stopping() and check_renewal is not None:
                    fault = check_renewal()
                    if fault is not None:
                        with self._lock:
                            if not stopping():
                                self._state, self._fault = "FAILED", fault
                        return
        except Exception:
            with self._lock:
                self._state, self._fault = "FAILED", "ROUND_UNCONFIRMED"
        finally:
            with self._lock:
                if stopping():
                    self._state = "STOPPED"
                elif self._state != "FAILED":
                    self._state, self._fault = "FAILED", "ROUND_UNCONFIRMED"

    def _observe_rounds(self, observe_rounds, stopping, wait_event):
        # Native sources already schedule themselves. Read their absolute
        # counts without introducing a second period or dropping skipped polls.
        while not stopping():
            started, completed, fault, *results = observe_rounds()
            with self._lock:
                if stopping():
                    return
                if not 0 <= completed <= started:
                    raise ValueError("invalid native unattended round counts")
                self._started = max(self._started, started)
                self._completed = max(self._completed, completed)
                if results:
                    self._last = [dict(result) for result in results[0]]
                if fault is not None:
                    self._state, self._fault = "FAILED", fault
                    return
                self._state = "WAITING" if self._started == self._completed > 0 else "RUNNING"
            wait_event.wait(.1)
