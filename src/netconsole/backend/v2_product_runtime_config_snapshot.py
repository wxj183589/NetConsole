"""Native ordinary read-only configuration collection, one exact credential scope."""
from dataclasses import dataclass, asdict, field
from contextlib import ExitStack, nullcontext
from sqlite3 import DatabaseError
from time import time_ns
from hashlib import sha256
import json
from threading import Event, Lock

from netconsole.application.rail_transit.v2_config_snapshot_capture import (
    IntegerConfigSnapshotTarget, capture_config_snapshots, project_config_snapshots,
)
from netconsole.application.rail_transit.v2_fit_ap_host_session import _open_direct, _close_owned, HostFitApSshCloseUnconfirmed
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object, _publish_approved_empty_pair
from netconsole.backend.v2_product_fit_ap_credentials import _PendingCollectorCredential
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, read_exact_finite_collection, pin_collection_indexes,
)
from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, decide_pressure
from netconsole.core.v2_integer_identity import require_id
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainCoordinator, run_native_finite_ssh_collection
from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks
from netconsole.repositories.v2_config_read_runtime_origins import admit_runtime_config_read
from netconsole.repositories.v2_config_snapshot_schema import require_config_snapshot_schema
from netconsole.repositories.v2_integer_foundation import (
    _CONFIG_SNAPSHOT_FACTS_DDL, _DEVICE_SOFTWARE_VERSION_FACTS_DDL, _verify_exact_table,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, finish_collection_task, read_collection_task, transition_collection_task,
    confirm_collection_drain, read_collection_history_task, validate_collection_history_tasks_binding,
)
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target


_CONFIG_READ_TARGETS = {
    "CONFIG_SNAPSHOT": (frozenset({"switch", "ac"}), "config_snapshot"),
    "DEVICE_DIAGNOSTIC": (frozenset({"switch", "ac", "mr"}), "device_diagnostic"),
}


@dataclass(frozen=True, slots=True)
class _Binding:
    target: IntegerConfigSnapshotTarget
    admission: CollectionAdmission
    raw_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    operation_directory: str = "config_snapshot"
    device_kind: str = "switch"

    @property
    def locator(self):
        return f"{self.operation_directory}/session-{self.admission.session_id}/1.raw"

    @property
    def unstarted_raw_slots(self):
        return ((self.locator, self.raw_file_id, self.receipt_file_id),)


@dataclass(frozen=True, slots=True)
class _Credential:
    target: IntegerConfigSnapshotTarget
    port: int
    username: str = field(repr=False)
    password: str = field(repr=False)

    def __post_init__(self):
        if (type(self.port) is not int or not 1 <= self.port <= 65535
                or type(self.username) is not str or not 0 < len(self.username) <= 255 or "\0" in self.username
                or type(self.password) is not str or not 0 < len(self.password) <= 1024 or "\0" in self.password):
            raise ValueError("invalid private configuration credential")


@dataclass(frozen=True, slots=True)
class _ClosedTerminal:
    index_ids: tuple[str, str]
    outcome: str
    observed_at_ns: int
    receipt_sha256: str | None
    fact_count: int | None

    def raw_binding(self, binding):
        if self.receipt_sha256 is None:
            return {}
        return dict(raw_receipt_sha256=self.receipt_sha256, raw_file_id=binding.raw_file_id,
                    receipt_file_id=binding.receipt_file_id, raw_locator=binding.locator)

    def readback(self, binding, outcome):
        if self.receipt_sha256 is None:
            return None
        return ExactFiniteCollectionReadback(
            binding.admission, self.index_ids, outcome, self.fact_count if outcome == self.outcome else None,
            self.receipt_sha256, binding.raw_directory_id, binding.raw_file_id, binding.receipt_file_id, binding.locator,
        )


def _capture_receipt(binding, payload, stamp):
    admission = binding.admission
    kind = "device-diagnostic" if admission.operation == "DEVICE_DIAGNOSTIC" else "config-snapshot"
    return json.dumps({
        "kind": kind, "raw_sha256": sha256(payload).hexdigest(), "observed_at_ns": stamp,
        "task_id": admission.task_id, "session_id": admission.session_id,
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


def _scope(target, launch):
    return {**{field: str(value) if type(value) is int else value for field,value in asdict(target).items()}, "launch_id": launch}


def config_read_runtime_scope_digest(runtime, operation, target, device_kind):
    pins = runtime.pins
    enrollment = pins.reservation.enrollment
    control = runtime._selection.location
    scope = (
        operation, asdict(target), device_kind, control.volume_id, control.file_id,
        enrollment.approved_root_volume_id, enrollment.approved_root_file_id, pins.reservation.guard_file_id,
        pins.static_file_id, pins.dynamic_file_id, pins.tasks_file_id, pins.history_file_id, pins.raw_layer_id,
    )
    return sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def capture_device_diagnostic(target, *, device_kind, session, budget, sample, stop, persist_raw):
    """Persist diagnostic and version command evidence and project verified version Facts."""
    from netconsole.models.device import Device
    from netconsole.services.device_command_profile_service import resolve_device_capability_commands

    if (runtime_mode() is not RuntimeMode.DESKTOP or type(target) is not IntegerConfigSnapshotTarget
            or getattr(session, "host", None) != target.address
            or not callable(getattr(session, "send_command_timing", None))):
        raise PermissionError("device diagnostic requires exact Desktop Host scope")
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample) or not callable(persist_raw):
        raise ValueError("device diagnostic requires resource and durable Raw evidence")
    role = {"ac": "AC", "mr": "MR", "switch": "SW"}.get(device_kind)
    if role is None:
        raise PermissionError("device diagnostic requires a registered H3C switch, AC, or MR")
    version_commands = resolve_device_capability_commands(
        Device(device_vendor="H3C", device_type=role), "version",
    )
    commands = resolve_device_capability_commands(
        Device(device_vendor="H3C", device_type=role), "diagnostic_bundle",
    )
    if version_commands != ("display version",) or commands != ("screen-length disable", "display diagnostic-information", "n"):
        raise PermissionError("registered diagnostic command profile differs from the V2 contract")
    outputs = []
    payload = b""
    stamp = 0

    def envelope(observed_at_ns):
        document = {
            "kind": "device-diagnostic", "schema": 1, "scope": asdict(target),
            "observed_at_ns": observed_at_ns,
            "commands": [{"command": command, "output": output} for command, output in outputs],
        }
        encoded = json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
        if len(encoded) > 4 * 1024 * 1024:
            raise ValueError("device diagnostic Raw envelope exceeds bounded size")
        return encoded

    try:
        selected_commands = (*version_commands, *commands)
        for index, command in enumerate(selected_commands):
            if stop.is_set() or not decide_pressure(sample(), budget).may_start_capture:
                raise InterruptedError("device diagnostic cancelled or resource limited")
            output = session.send_command_timing(
                command, read_timeout=(15, 60, 120, 600)[index], last_read=2,
                strip_prompt=False, strip_command=False,
            )
            if type(output) is not str or not 0 < len(output.encode("utf-8", errors="strict")) <= 1024 * 1024:
                raise ValueError("device diagnostic response outside bound")
            outputs.append((command, output))
            stamp = require_id(time_ns())
            payload = envelope(stamp)
    except BaseException:
        if payload:
            persist_raw(payload, stamp)
        raise
    persist_raw(payload, stamp)
    from netconsole.parsers.h3c.device_parser import parse_device
    parsed = parse_device(outputs[0][1])
    version = parsed.get("software_version")
    if type(version) is not str or not version.strip():
        return stamp, payload, None
    major = parsed.get("software_major_version")
    return stamp, payload, {
        "software_version": version.strip(),
        "software_major": str(major) if type(major) is int else major,
        "software_release": parsed.get("software_release"),
    }


class RuntimeConfigSnapshotOwner:
    def __init__(self, runtime, binding, *, budget, sample):
        self._runtime, self._runtime_binding = runtime, binding
        self._budget, self._sample = budget, sample
        self._stop, self._lock = Event(), Lock()
        self._used = self._drained = self._unconfirmed = False
        self._proof = None
        self._site_lock=Lock()
        self._active_site=None
        self._parked_guard=None
        self._parked_scheduler=None
        self._exit_probe=None
        self._closed_terminal = None
        self._target_rejected = False
        self._unstarted_terminal_ns = None
        self.pending = _PendingCollectorCredential(binding.target, _scope(binding.target, runtime.launch_id), _Credential)

    def _drain_admission(self):
        return self._runtime_binding.admission

    def read_control_task(self):
        with self._site_lock:
            if self._active_site is not None:
                site,_,__=self._active_site
                return read_collection_task(site,self.last_task_id)
        with self._runtime.hold_site() as (site,_,__):
            return read_collection_task(site,self.last_task_id)

    def bind_parked_scheduler(self,scheduler,key):
        with self._site_lock:
            if self._parked_guard is None:
                if not self._unconfirmed:raise RuntimeError("configuration native ownership was not retained")
            self._parked_scheduler=(scheduler,key)

    def _read_closed_raw(self, site, root, held, pending):
        b = self._runtime_binding
        path = site.directory / "raw" / b.locator
        _, folder_id = _pin_raw_object(root, path.parent, held, directory=True)
        raw, raw_id = _pin_raw_object(root, path, held)
        receipt, receipt_id = _pin_raw_object(root, path.with_suffix(".receipt"), held)
        if (folder_id, raw_id, receipt_id) != (b.raw_directory_id, b.raw_file_id, b.receipt_file_id):
            raise PermissionError("configuration recovery Raw identities changed")
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, 4 * 1024 * 1024))
        metadata = root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, 4096))
        if (sha256(metadata).hexdigest() != pending.receipt_sha256
                or metadata != _capture_receipt(b, payload, pending.observed_at_ns)):
            raise PermissionError("configuration recovery Raw differs from the original capture")

    def _recover_closed_terminal(self, site, root, held):
        pending = self._closed_terminal
        if pending is None:
            return False
        b = self._runtime_binding
        a = b.admission
        pin_collection_indexes(root, site, held, expected=pending.index_ids,
                               forbidden_ids={b.raw_directory_id, b.raw_file_id, b.receipt_file_id})
        with site.transaction_guard():
            task = read_collection_task(site, a.task_id)
            if task is None or (task.session_id, task.operation) != (a.session_id, a.operation):
                return False
            fallback = pending.outcome
            if pending.outcome == "OBSERVED":
                fallback = "RAW_ONLY" if pending.receipt_sha256 is not None else "FAILED"
            if task.state == "RUNNING":
                if read_collection_history_task(site, a.task_id) is not None:
                    return False
                if pending.receipt_sha256 is not None:
                    self._read_closed_raw(site, root, held, pending)
                # A rollback leaves only Raw evidence. Never republish an
                # uncommitted success or update software-version Current.
                finish_collection_task(site, a, outcome=fallback, error_code="configuration_terminal_write_failed",
                                       observed_at_ns=pending.observed_at_ns, **pending.raw_binding(b))
                task = read_collection_task(site, a.task_id)
            if task is None or task.outcome not in {pending.outcome, fallback}:
                return False
            proof = pending.readback(b, task.outcome)
            if proof is not None:
                if self._read_evidence(site, root, held, proof).item.observed_at_ns != pending.observed_at_ns:
                    return False
            else:
                item = read_collection_history_task(site, a.task_id)
                if (item is None or (item.session_id, item.operation, item.source_id, item.generation_id,
                        item.device_id, item.address_id, item.role, item.observed_at_ns,
                        item.fact_count, item.raw_receipt_sha256) != (a.session_id, a.operation, a.source_id,
                        a.generation_id, a.device_id, a.address_id, a.role, pending.observed_at_ns, None, None)):
                    return False
                validate_collection_history_tasks_binding(site, (item,))
        self._proof = proof
        return True

    def _settle_unstarted_locked(self, native_site=None):
        b = self._runtime_binding
        a = b.admission
        outcome = "FAILED" if self._target_rejected else "CANCELLED"
        error_code = "target_changed_before_dispatch" if self._target_rejected else "owner_stopped_before_dispatch"
        scope = self._runtime.hold_site() if native_site is None else nullcontext(native_site)
        with scope as (site, root, held):
            raw_root = site.directory / "raw"
            for locator, expected_raw_id, expected_receipt_id in b.unstarted_raw_slots:
                path = raw_root / locator
                _, directory_id = _pin_raw_object(root, path.parent, held, directory=True)
                raw, raw_id = _pin_raw_object(root, path, held)
                receipt, receipt_id = _pin_raw_object(root, path.with_suffix(".receipt"), held)
                if ((directory_id, raw_id, receipt_id) != (b.raw_directory_id, expected_raw_id, expected_receipt_id)
                        or root.api.snapshot_length(raw, 1) != 0 or root.api.snapshot_length(receipt, 1) != 0):
                    raise PermissionError("undispatched configuration Raw slots changed")

            with collection_tasks._tasks_history_transaction(site) as db:
                collection_tasks._require_committed_admission(db, a)
                table, ddl = (
                    ("device_software_version_facts", _DEVICE_SOFTWARE_VERSION_FACTS_DDL)
                    if a.operation == "DEVICE_DIAGNOSTIC" else ("config_snapshot_facts", _CONFIG_SNAPSHOT_FACTS_DDL)
                )
                _verify_exact_table(db, table, ddl, "undispatched configuration Facts", schema="history_db")
                if db.execute(
                    f"SELECT 1 FROM history_db.{table} WHERE task_id=? OR session_id=? LIMIT 1",
                    (a.task_id, a.session_id),
                ).fetchone() is not None:
                    raise PermissionError("undispatched configuration already has Facts")

                def read_tasks_and_history():
                    status = db.execute(
                        """SELECT t.state,t.parent_task_id,ca.started_at_ns,ca.completed_at_ns,ca.outcome,ca.error_code,
                                  ca.fact_count,ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator
                           FROM tasks AS t JOIN collection_admissions AS ca USING(task_id) WHERE t.task_id=?""",
                        (a.task_id,),
                    ).fetchone()
                    history = db.execute(
                        """SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                                  observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
                           FROM history_db.collection_history_index WHERE task_id=? OR session_id=?""",
                        (a.task_id, a.session_id),
                    ).fetchall()
                    return status, history

                status, history = read_tasks_and_history()
                if status == ("ADMITTED", None, None, None, None, None, None, None, None, None, None) and not history:
                    if self._unstarted_terminal_ns is None:
                        self._unstarted_terminal_ns = time_ns()
                    prepared = collection_tasks._prepare_collection_finish(
                        site, a, outcome=outcome, error_code=error_code, observed_at_ns=self._unstarted_terminal_ns,
                    )
                    collection_tasks._commit_collection_finish(db, site, a, **prepared)
                    status, history = read_tasks_and_history()

                # Require the original write even when its commit acknowledgement was lost.
                stamp = self._unstarted_terminal_ns
                if stamp is None or status != (
                    outcome, None, None, stamp, outcome, error_code, None, None, None, None, None,
                ) or history != [(
                    a.task_id, a.session_id, a.site_id, a.operation, a.source_id, a.generation_id,
                    a.device_id, a.address_id, a.role, stamp, outcome, None, None, None, None, None,
                )]:
                    raise PermissionError("undispatched configuration Tasks or History changed")
        if native_site is None:
            self._unconfirmed = False
            self._drained = True

    def recover_drain(self):
        if not self._lock.acquire(blocking=False):return False
        try:
            if not self._unconfirmed:return self._drained
            if not self._used and self._stop.is_set():
                try:
                    self._settle_unstarted_locked()
                    return True
                except (OSError, RuntimeError, ValueError, LookupError, DatabaseError):
                    return False
            with self._site_lock:
                if self._parked_guard is None or self._active_site is None or self._parked_scheduler is None:
                    return False
                site,root,_=self._active_site
                a=self._runtime_binding.admission
                scheduler,key=self._parked_scheduler
                if not scheduler.owns_parked_device(key,self):return False
                try:
                    with ExitStack() as readheld:
                        if self._target_rejected:
                            self._settle_unstarted_locked((site, root, readheld))
                        elif self._exit_probe is None:
                            if not self._recover_closed_terminal(site, root, readheld):
                                return False
                        else:
                            if not self._exit_probe():
                                return False
                            confirm_collection_drain(site,a,confirmed_at_ns=time_ns())
                            task=read_collection_task(site,a.task_id);history=read_collection_history_task(site,a.task_id)
                            if task is None or history is None or task.state!="FAILED" or history.outcome!="FAILED":return False
                            if self._proof is not None:
                                self._read_evidence(site, root, readheld, self._proof)
                    self._parked_guard.close()
                    if not scheduler.release_parked_device(key,self):return False
                    self._parked_guard=self._active_site=self._parked_scheduler=self._exit_probe=None
                    self._closed_terminal = None
                    self._unconfirmed=False;self._drained=True
                    return True
                except (OSError,RuntimeError,ValueError,LookupError,DatabaseError):return False
        finally:self._lock.release()

    def cancel_unstarted_after_rejection(self):
        if self._used:return False
        self.request_shutdown()
        return self.shutdown_drained

    @property
    def last_task_id(self):
        return self._runtime_binding.admission.task_id

    @property
    def unattended_state(self):
        if self._unconfirmed:
            return "DRAIN_UNCONFIRMED"
        if self._lock.locked():
            return "BUSY"
        if self._drained:
            return "STOPPED" if self._stop.is_set() else "ATTEMPTED"
        return "NOT_STARTED"

    @property
    def shutdown_drained(self):
        if self._stop.is_set() and self._unconfirmed:self.recover_drain()
        return self._stop.is_set() and self._drained and not self._lock.locked() and not self._unconfirmed

    def accepts_pending_credential(self, binding, pending):
        return binding == self._runtime_binding and pending is self.pending and not self._used and not self._stop.is_set()

    def task_snapshot(self):
        a = self._runtime_binding.admission
        if self._lock.locked():
            return {"session_id": str(a.session_id), "status": "UNAVAILABLE", "tasks": []}
        task = self.read_control_task()
        if task is None:
            raise RuntimeError("configuration task missing")
        return {"session_id": str(a.session_id), "status": "READ", "tasks": [{
            "task_id": str(a.task_id), "session_id": str(a.session_id), "operation": a.operation,
            "state": task.state, "outcome": task.outcome, "fact_count":task.fact_count,
        }]}

    def request_shutdown(self):
        self._stop.set()
        self.pending.discard()
        if not self._lock.acquire(blocking=False):
            return
        try:
            if not self._used and not self._drained:
                self._settle_unstarted_locked()
        except Exception:
            self._unconfirmed = True
            raise
        finally:
            self._lock.release()

    def _validate_target(self, site, identity):
        target = self._runtime_binding.target
        current = resolve_runtime_target(site, target.device_id, target.address_id,
                                         source_id=identity.source_id, generation_id=identity.generation_id)
        if (current.kind != self._runtime_binding.device_kind or
            (current.device_id,current.address_id,current.source_id,current.generation_id,current.local_device_id,current.role,current.address) !=
            (target.device_id,target.address_id,target.source_id,target.generation_id,target.local_device_id,target.role,target.address)):
            raise PermissionError("configuration selected H3C target changed")

    def run(self, *, dispatch_id):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("configuration collection already running")
        b = self._runtime_binding
        target, a = b.target, b.admission
        proof = None
        native_held=ExitStack()
        try:
            if self._used or self._stop.is_set() or not self.pending.authorized(dispatch_id):
                raise PermissionError("configuration private dispatch no longer valid")
            self._used = True
            credential = self.pending(target)
            site,root,held=native_held.enter_context(self._runtime.hold_site(exclusive=True))
            with self._site_lock:self._active_site=(site,root,held)
            with self._runtime.hold_local_source(site) as identity:
                try:
                    self._validate_target(site, identity)
                except PermissionError:
                    # Close the original admission under the same guard before any transport can start.
                    self._target_rejected = True
                    self._settle_unstarted_locked((site, root, held))
                    self._drained = True
                    return {"task_id": str(a.task_id), "session_id": str(a.session_id), "outcome": "FAILED",
                            "fact_count": None, "raw_receipt_sha256": None}
                if a.operation == "DEVICE_DIAGNOSTIC":
                    from netconsole.repositories.v2_config_snapshot_schema import require_device_diagnostic_schema
                    require_device_diagnostic_schema(site)
                else:
                    require_config_snapshot_schema(site)
                current = read_collection_task(site, a.task_id)
                if current is None or (current.state, current.session_id, current.operation) != ("ADMITTED",a.session_id,a.operation):
                    raise PermissionError("configuration prepared Tasks changed")
                folder = site.directory / "raw" / b.operation_directory / f"session-{a.session_id}"
                _, folder_id = _pin_raw_object(root, folder, held, directory=True)
                if folder_id != b.raw_directory_id:
                    raise PermissionError("configuration Raw directory changed")
                forbidden = {b.raw_directory_id,b.raw_file_id,b.receipt_file_id,self._runtime.pins.static_file_id,
                             self._runtime.pins.dynamic_file_id}
                ids = pin_collection_indexes(root,site,held,forbidden_ids=forbidden,
                    expected=(self._runtime.pins.tasks_file_id,self._runtime.pins.history_file_id))
                def publish(payload=None, stamp=None):
                    nonlocal proof
                    receipt = None if payload is None else _capture_receipt(b, payload, stamp)
                    try:
                        _publish_approved_empty_pair(root,folder,sequence=1,raw_file_id=b.raw_file_id,
                            receipt_file_id=b.receipt_file_id,payload=payload,receipt=receipt,
                            payload_limit=4*1024*1024,receipt_limit=4096)
                    except BaseException:
                        self._unconfirmed = True
                        raise
                    if receipt is not None:
                        proof = (sha256(receipt).hexdigest(),stamp)
                publish()
                transition_collection_task(site,a,expected="ADMITTED",state="DISPATCH_CLAIMED")
                transition_collection_task(site,a,expected="DISPATCH_CLAIMED",state="RUNNING")
                outcome, facts, payload = "FAILED", (), None
                software_facts = None
                from netmiko import ConnectHandler
                session = owned = None
                transport_closed = False
                try:
                    session,owned = _open_direct(target.address,credential,self._stop,connector=ConnectHandler)
                    if a.operation == "DEVICE_DIAGNOSTIC":
                        _,payload,software_facts = capture_device_diagnostic(target,device_kind=b.device_kind,session=session,
                            budget=self._budget,sample=self._sample,stop=self._stop,persist_raw=publish)
                        outcome = "OBSERVED" if software_facts else "RAW_ONLY"
                    else:
                        _,payload,facts,_ = capture_config_snapshots(target,session=session,budget=self._budget,
                            sample=self._sample,stop=self._stop,persist_raw=publish)
                        outcome = "OBSERVED"
                except Exception as exc:
                    outcome = "RAW_ONLY" if proof else ("CANCELLED" if self._stop.is_set() else "FAILED")
                    if isinstance(exc,HostFitApSshCloseUnconfirmed):self._exit_probe=exc.take_exit_probe()
                    if self._unconfirmed or isinstance(exc,HostFitApSshCloseUnconfirmed):
                        self._unconfirmed = True
                        outcome = "DRAIN_UNCONFIRMED"
                finally:
                    if owned is not None:
                        try:
                            _close_owned(session,owned)
                            transport_closed = True
                        except Exception as exc:
                            if isinstance(exc,HostFitApSshCloseUnconfirmed):self._exit_probe=exc.take_exit_probe()
                            self._unconfirmed = True
                            outcome = "DRAIN_UNCONFIRMED"
                if outcome == "OBSERVED" and self._stop.is_set():
                    outcome = "RAW_ONLY"
                count = (1 if a.operation == "DEVICE_DIAGNOSTIC" else 2) if outcome == "OBSERVED" else None
                terminal = _ClosedTerminal(ids, outcome, proof[1] if proof else time_ns(), proof[0] if proof else None, count)
                if transport_closed and not self._unconfirmed:
                    self._closed_terminal = terminal
                if a.operation == "DEVICE_DIAGNOSTIC" and outcome == "OBSERVED":
                    if proof is None or software_facts is None:
                        raise ValueError("device software version Facts require committed Raw evidence")
                    from netconsole.repositories.v2_persistent_device_software_version import (
                        commit_device_software_version_snapshot,
                    )
                    commit_device_software_version_snapshot(
                        site, a, observed_at_ns=proof[1], evidence=sha256(payload).hexdigest(),
                        software_version=software_facts["software_version"],
                        software_major=software_facts["software_major"],
                        software_release=software_facts["software_release"],
                        raw_receipt_sha256=proof[0], raw_file_id=b.raw_file_id,
                        receipt_file_id=b.receipt_file_id, stop=self._stop,
                    )
                else:
                    kwargs = dict(outcome=outcome, fact_count=count, observed_at_ns=terminal.observed_at_ns,
                                  **terminal.raw_binding(b))
                    if outcome == "OBSERVED":
                        kwargs.update(config_facts=tuple((f.kind,f.body_sha256,f.body_bytes,f.body_lines) for f in facts),
                                      config_raw_sha256=sha256(payload).hexdigest())
                    elif outcome != "RAW_ONLY" or not proof:
                        kwargs["error_code"]="HOST_CLOSE_UNCONFIRMED" if outcome=="DRAIN_UNCONFIRMED" and self._exit_probe is not None else "configuration_capture_incomplete"
                    finish_collection_task(site,a,**kwargs)
                if proof and outcome in {"OBSERVED","RAW_ONLY","DRAIN_UNCONFIRMED"}:
                    self._proof = terminal.readback(b, "FAILED" if outcome == "DRAIN_UNCONFIRMED" else outcome)
                self._closed_terminal = None
                self._drained = not self._unconfirmed
                if self._unconfirmed:raise RuntimeError("configuration native drain unconfirmed")
                return {"task_id":str(a.task_id),"session_id":str(a.session_id),"outcome":outcome,"fact_count":count,
                        "raw_receipt_sha256":proof[0] if proof else None}
        except Exception:
            if self._used or not self._drained:
                self._unconfirmed = True
            raise
        finally:
            try:
                with self._site_lock:
                    if self._unconfirmed and self._active_site is not None:self._parked_guard=native_held
                    else:
                        native_held.close();self._active_site=None
            finally:
                self.pending.discard()
                self._lock.release()

    def _read_evidence(self, site, root, held, proof):
        b = self._runtime_binding
        a = proof.admission
        evidence = read_exact_finite_collection(root, site, held, proof=proof,
            forbidden_ids={b.raw_directory_id, b.raw_file_id, b.receipt_file_id})
        if a.operation == "DEVICE_DIAGNOSTIC" and proof.outcome == "OBSERVED":
            from netconsole.repositories.v2_persistent_device_software_version import read_device_software_version_fact
            from netconsole.parsers.h3c.device_parser import parse_device

            item = read_device_software_version_fact(site, task_id=a.task_id)
            try:
                raw = json.loads(evidence.payload)
            except (TypeError, ValueError) as exc:
                raise PermissionError("device diagnostic Raw envelope is invalid") from exc
            version_output = next((row.get("output") for row in raw.get("commands", [])
                                   if type(row) is dict and row.get("command") == "display version"), "")
            parsed = parse_device(version_output) if type(version_output) is str else {}
            major = parsed.get("software_major_version")
            if (raw.get("kind") != "device-diagnostic"
                    or any(item[key] != value for key, value in asdict(a).items() if key != "operation")
                    or item["observed_at_ns"] != str(evidence.item.observed_at_ns)
                    or parsed.get("software_version") != item["software_version"]
                    or (str(major) if type(major) is int else major) != item["software_major"]
                    or parsed.get("software_release") != item["software_release"]
                    or item["evidence"] != sha256(evidence.payload).hexdigest()):
                raise PermissionError("device software version Fact differs from exact Raw evidence")
        elif proof.outcome == "OBSERVED":
            facts, _ = project_config_snapshots(b.target, evidence.item.observed_at_ns, evidence.payload)
            from netconsole.repositories.v2_persistent_config_snapshots import read_config_snapshot_facts
            rows = read_config_snapshot_facts(site, a.task_id)
            if rows != tuple((a.task_id,a.session_id,a.site_id,a.source_id,a.generation_id,a.device_id,a.address_id,
                a.role,evidence.item.observed_at_ns,f.kind,sha256(evidence.payload).hexdigest(),
                f.body_sha256,f.body_bytes,f.body_lines) for f in facts):
                raise PermissionError("configuration committed Facts differ from Raw proof")
        return evidence

    def read_collection_evidence(self, task_id):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("configuration owner not drained")
        try:
            proof = self._proof
            if proof is None or task_id != self.last_task_id or self._unconfirmed:
                raise PermissionError("configuration exact current owner result unavailable")
            with self._runtime.hold_site() as (site,root,held):
                return self._read_evidence(site, root, held, proof)
        finally:
            self._lock.release()


class ProductRuntimeConfigSnapshotCoordinator(RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    def __init__(self, admission, operation, *, budget, sample):
        super().__init__(admission, operation, budget=budget, sample=sample)
        from netconsole.backend.v2_product_runtime_config_snapshot_recovery import recover_prior_config_read_tasks

        recover_prior_config_read_tasks(admission, operation)

    def parked_dispatch(self, device_id, address_id, dispatch_id):
        # A queued request rejected after stop has no native session to park.
        owner = super().parked_dispatch(device_id, address_id, dispatch_id)
        return owner if owner is not None and owner._used else None

    def run_scheduled(self,scheduler,device_id,address_id,dispatch_id,lease_active):
        # Both individual product collection and a bounded group enter the same
        # original exclusive scheduler slot and park the exact native owner.
        from types import SimpleNamespace
        if not callable(lease_active):raise TypeError("configuration scheduler requires active Catalog scope")
        scope=SimpleNamespace(site_id=self._admission.enrollment.site_id,active=lease_active)
        return run_native_finite_ssh_collection(scheduler,site=scope,operation=self.operation,
            device_id=device_id,address_id=address_id,dispatch_id=dispatch_id,runtime_owner=self)

    def attach_batch(self,scheduler,lease_active):
        from netconsole.backend.v2_product_config_batch import ProductConfigBatch
        with self._lock:
            if getattr(self,"batch",None) is not None:
                raise RuntimeError("configuration batch already installed")
            self.batch=ProductConfigBatch(self,scheduler,lease_active)

    def start_batch(self,group,targets):
        with self._lock:
            if self._stopping:
                raise PermissionError("configuration stopping")
            previous=self._latest()
            if previous is not None and previous.unattended_state not in {"STOPPED","ATTEMPTED"}:
                raise RuntimeError("prior configuration owner unresolved")
            self.batch.start(group,targets)

    def prepare(self,device_id,address_id,request_id):
        with self._lock:
            batch=getattr(self,"batch",None)
            if batch is not None and not batch.accepts_individual():
                raise PermissionError("configuration group owns the operation")
            return super().prepare(device_id,address_id,request_id)

    def prepare_batch_target(self, device_id, address_id, request_id, *, expected_target):
        with self._lock:
            scope = super().prepare(device_id, address_id, request_id, expected_target=expected_target)
            return scope,self._get(request_id,device_id,address_id).owner

    def request_shutdown(self):
        batch=getattr(self,"batch",None)
        if batch is not None:batch.stop()
        super().request_shutdown()

    @property
    def shutdown_drained(self):
        batch=getattr(self,"batch",None)
        native=super().shutdown_drained
        return native and (batch is None or (not batch.busy and batch.observe_recovery()))

    @property
    def unattended_state(self):
        batch=getattr(self,"batch",None)
        if batch is not None and batch.busy:return "BUSY"
        return super().unattended_state

    operations = frozenset(_CONFIG_READ_TARGETS)

    def _make_owner(self, device_id, address_id, *, expected_target=None):
        runtime = self._admission
        preview = expected_target if expected_target is not None else runtime.preview_target(device_id, address_id)
        diagnostic = self.operation == "DEVICE_DIAGNOSTIC"
        supported_kinds, operation_directory = _CONFIG_READ_TARGETS[self.operation]
        if preview.kind not in supported_kinds:
            raise PermissionError("configuration or device diagnostic target kind is unsupported")
        with runtime.hold_site() as (site,_,__):
            if diagnostic:
                from netconsole.repositories.v2_config_snapshot_schema import require_device_diagnostic_schema
                require_device_diagnostic_schema(site)
            else:
                require_config_snapshot_schema(site)
        allocated=runtime.allocate_target(device_id,address_id,self.operation,expected_target=preview)
        with runtime.hold_site() as (site,root,held), runtime.hold_local_source(site) as identity:
            current=resolve_runtime_target(site,device_id,address_id,source_id=identity.source_id,generation_id=identity.generation_id)
            if current != allocated or (current.kind,current.role,current.address) != (preview.kind,preview.role,preview.address):
                raise PermissionError("configuration target changed during allocation")
            if diagnostic:
                from netconsole.repositories.v2_config_snapshot_schema import require_device_diagnostic_schema
                require_device_diagnostic_schema(site)
            else:
                require_config_snapshot_schema(site)
            target=IntegerConfigSnapshotTarget(site.site_id,current.source_id,current.generation_id,current.local_device_id,
                current.device_id,current.address_id,current.role,current.address)
            admission = admit_runtime_config_read(
                site, operation=self.operation, target=target, launch_id=runtime.launch_id,
                scope_sha256=config_read_runtime_scope_digest(runtime, self.operation, target, current.kind),
            )
            try:
                ids=provision_finite_raw(root,site,held,operation_directory=operation_directory,session_id=admission.session_id)
                binding = _Binding(target,admission,*ids,operation_directory=operation_directory,device_kind=current.kind)
                return RuntimeConfigSnapshotOwner(runtime,binding,budget=self._budget,sample=self._sample)
            except BaseException as exc:
                finish_collection_task(site,admission,outcome="FAILED",error_code=type(exc).__name__)
                raise


    def snapshot_history(self,device_id,address_id,*,before=None):
        return self.snapshot_history_page(device_id,address_id,before=before)["items"]

    def snapshot_history_page(self,device_id,address_id,*,before=None):
        from netconsole.repositories.v2_persistent_config_snapshots import (
            list_config_snapshot_page, preview_config_history_target,
        )
        with self._admission.hold_site() as (site,_,__):
            current=preview_config_history_target(site,device_id,address_id)
            if current["kind"] not in {"switch","ac"}:
                raise PermissionError("configuration history requires registered H3C selected target")
            return list_config_snapshot_page(site,device_id,address_id,before=before)

    def snapshot_content(self,device_id,address_id,task_id):
        from netconsole.repositories.v2_persistent_config_snapshots import (
            preview_config_history_target, read_config_snapshot_raw,
        )
        runtime=self._admission
        with runtime.hold_site() as (site,root,held):
            current=preview_config_history_target(site,device_id,address_id)
            if current["kind"] not in {"switch","ac"}:
                raise PermissionError("configuration readback requires registered H3C target")
            # Keep both database identities and immutable Raw file handles
            # across exact historical body projection, including cold launch.
            pin_collection_indexes(root,site,held,forbidden_ids={runtime.pins.static_file_id,runtime.pins.dynamic_file_id},
                expected=(runtime.pins.tasks_file_id,runtime.pins.history_file_id))
            item,payload,receipt,rows=read_config_snapshot_raw(site,task_id,device_id,address_id)
            folder=site.directory/"raw"/"config_snapshot"/f"session-{item.session_id}"
            _pin_raw_object(root,folder,held,directory=True)
            raw_handle,raw_id=_pin_raw_object(root,folder/"1.raw",held)
            receipt_handle,receipt_id=_pin_raw_object(root,folder/"1.receipt",held)
            if ((raw_id,receipt_id)!=(item.raw_file_id,item.receipt_file_id)
                    or root.api.read_snapshot(raw_handle,root.api.snapshot_length(raw_handle,4*1024*1024))!=payload
                    or root.api.read_snapshot(receipt_handle,root.api.snapshot_length(receipt_handle,4096))!=receipt):
                raise PermissionError("configuration historical native Raw pin differs")
            target=IntegerConfigSnapshotTarget(**json.loads(payload)["scope"])
            if (target.site_id,target.source_id,target.generation_id,target.device_id,target.address_id,target.role,target.address)!=(
                    site.site_id,item.source_id,item.generation_id,device_id,address_id,item.role,current["address"]):
                raise PermissionError("configuration historical Raw target differs")
            facts,texts=project_config_snapshots(target,item.observed_at_ns,payload)
            if rows != tuple((task_id,item.session_id,site.site_id,item.source_id,item.generation_id,device_id,address_id,
                item.role,item.observed_at_ns,row.kind,sha256(payload).hexdigest(),row.body_sha256,row.body_bytes,row.body_lines) for row in facts):
                raise PermissionError("configuration historical Facts differ from Raw proof")
            return {"observed_at_ns":str(item.observed_at_ns),"running":texts["running"],"saved":texts["saved"],"role":target.role,"address":target.address}
