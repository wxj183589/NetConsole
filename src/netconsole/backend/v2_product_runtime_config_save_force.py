"""Native finite owner for an explicitly confirmed H3C configuration save."""
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from hashlib import sha256
from hmac import compare_digest
import json
import re
from secrets import token_hex
from sqlite3 import DatabaseError
from types import SimpleNamespace

from netconsole.application.rail_transit.v2_config_save_force import (
    ConfigSaveExecution, classify_save_force_response, execute_approved_config_save_force, publish_config_save_force_raw,
    resolve_config_save_force_profile, verify_save_force_intent, verify_save_force_raw_pair,
)
from netconsole.application.rail_transit.v2_config_snapshot_capture import IntegerConfigSnapshotTarget
from netconsole.application.rail_transit.v2_fit_ap_host_session import (
    HostFitApSshCloseUnconfirmed, _close_owned, _open_direct,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, pin_collection_indexes, read_exact_finite_collection,
)
from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
from netconsole.backend.v2_product_runtime_config_snapshot import RuntimeConfigSnapshotOwner
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainCoordinator, run_native_finite_ssh_collection
from netconsole.parsers.h3c.version_parser import parse_comware_version_details
from netconsole.repositories.v2_config_snapshot_schema import require_config_save_force_schema
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, admit_collection_task, finish_collection_task, has_unresolved_config_save_force,
    read_closed_collection_raw, read_closed_collection_task, read_collection_task, read_unfinished_collection_admissions_page,
    transition_collection_task,
)
from netconsole.repositories.v2_persistent_device_software_version import (
    read_device_software_version_current, read_device_software_version_history,
)
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target

_OPERATION = "CONFIG_SAVE_FORCE"
_RAW_DIRECTORY = "config_save_force"
_WRITE_TERMINAL_STATES = {"COMPLETED", "FAILED", "CANCELLED", "UNCONFIRMED"}
_VERSION_HEADER = re.compile(r"\bH3C\s+Comware\s+(?:Platform\s+)?Software\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _SaveBinding:
    target: IntegerConfigSnapshotTarget
    admission: CollectionAdmission
    device_kind: str
    software_version: str
    evidence: str
    profile_id: str
    raw_directory_id: str
    raw_pairs: tuple[tuple[str, str], tuple[str, str]]

    @property
    def raw_ids(self):
        return {identity for pair in self.raw_pairs for identity in pair} | {self.raw_directory_id}

    def locator(self, sequence):
        return f"{_RAW_DIRECTORY}/session-{self.admission.session_id}/{sequence}.raw"

    @property
    def unstarted_raw_slots(self):
        return tuple(
            (self.locator(sequence), raw_id, receipt_id)
            for sequence, (raw_id, receipt_id) in enumerate(self.raw_pairs, 1)
        )


def _device_profile(site, target, kind):
    scope = {"device_id": target.device_id, "address_id": target.address_id}
    current = read_device_software_version_current(site, **scope)
    if current["status"] != "observed" or (current["source_id"], current["generation_id"], current["role"]) != (
        target.source_id, target.generation_id, target.role,
    ):
        raise PermissionError("configuration save requires software evidence for the exact current source and address role")
    facts, _ = read_device_software_version_history(site, **scope, limit=1)
    fields = ("device_id", "address_id", "source_id", "generation_id", "role", "observed_at_ns", "evidence",
              "software_version", "software_major", "software_release")
    if not facts or any(facts[0][field] != current[field] for field in fields):
        raise PermissionError("configuration save software Current has no matching diagnostic History")
    item, payload = read_closed_collection_raw(site, facts[0]["task_id"])
    if (item.operation != "DEVICE_DIAGNOSTIC" or item.outcome != "OBSERVED"
            or item.raw_receipt_sha256 != facts[0]["raw_receipt_sha256"]
            or sha256(payload).hexdigest() != current["evidence"]):
        raise PermissionError("configuration save software evidence differs from the closed diagnostic Raw")
    document = json.loads(payload)
    if type(document) is not dict or document.get("scope") != asdict(target):
        raise PermissionError("configuration save diagnostic Raw target changed")
    commands = document.get("commands")
    if (type(commands) is not list or not commands or type(commands[0]) is not dict
            or commands[0].get("command") != "display version" or type(commands[0].get("output")) is not str):
        raise PermissionError("configuration save requires the exact software-version diagnostic")
    version = next((line.strip() for line in commands[0]["output"].splitlines() if _VERSION_HEADER.search(line)), "")
    parsed = parse_comware_version_details(version)
    if parsed is None or (parsed["software_version"], str(parsed["software_major_version"]), parsed["software_release"]) != (
        current["software_version"], current["software_major"], current["software_release"],
    ):
        raise PermissionError("configuration save requires exact Raw evidence for an H3C Comware profile")
    return version, current["evidence"], resolve_config_save_force_profile(kind, version).profile_id


class RuntimeConfigSaveForceOwner(RuntimeConfigSnapshotOwner):
    def __init__(self, runtime, binding, *, budget, sample):
        super().__init__(runtime, binding, budget=budget, sample=sample)
        self._terminal = None
        self._indexes = None
        self._transport_pending = False

    def _record_terminal(self, site):
        binding, result = self._runtime_binding, self._terminal
        fact_count = 0 if result.outcome == "OBSERVED" else None
        raw = {}
        if result.sequence is not None:
            raw_file, receipt_file = binding.raw_pairs[result.sequence - 1]
            locator = binding.locator(result.sequence)
            raw = dict(raw_receipt_sha256=result.receipt_sha256, raw_file_id=raw_file, receipt_file_id=receipt_file,
                       raw_locator=locator, observed_at_ns=result.observed_at_ns)
            self._proof = ExactFiniteCollectionReadback(binding.admission, self._indexes, result.outcome, fact_count,
                result.receipt_sha256, binding.raw_directory_id, raw_file, receipt_file, locator)
        finish_collection_task(site, binding.admission, outcome=result.outcome, fact_count=fact_count,
                               error_code=result.error_code, **raw)
        return {"task_id": str(binding.admission.task_id), "session_id": str(binding.admission.session_id),
                "outcome": result.outcome, "fact_count": fact_count, "raw_receipt_sha256": result.receipt_sha256,
                "error_code": result.error_code}

    def _capture(self, site, root, held, credential):
        self._terminal = ConfigSaveExecution("FAILED", "PREPARATION_COMMAND_NOT_SENT")
        binding = self._runtime_binding
        target, admission = binding.target, binding.admission
        folder = site.directory / "raw" / _RAW_DIRECTORY / f"session-{admission.session_id}"
        _, folder_id = _pin_raw_object(root, folder, held, directory=True)
        if folder_id != binding.raw_directory_id:
            raise PermissionError("configuration save Raw session changed since confirmation")
        self._indexes = pin_collection_indexes(root, site, held, forbidden_ids=binding.raw_ids | {
            self._runtime.pins.static_file_id, self._runtime.pins.dynamic_file_id,
        }, expected=(self._runtime.pins.tasks_file_id, self._runtime.pins.history_file_id))
        transition_collection_task(site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")

        def persist(sequence, payload, receipt):
            raw_id, receipt_id = binding.raw_pairs[sequence - 1]
            return publish_config_save_force_raw(root, folder, sequence=sequence, raw_file_id=raw_id,
                                                 receipt_file_id=receipt_id, payload=payload, receipt=receipt)

        from netmiko import ConnectHandler
        try:
            session, owned = _open_direct(target.address, credential, self._stop, connector=ConnectHandler)
        except HostFitApSshCloseUnconfirmed as error:
            self._transport_pending = True
            self._exit_probe = error.take_exit_probe()
            self._terminal = ConfigSaveExecution("FAILED", "CONNECTION_SETUP_COMMAND_NOT_SENT")
            return
        except Exception:
            self._terminal = ConfigSaveExecution(
                "CANCELLED" if self._stop.is_set() else "FAILED", "CONNECTION_SETUP_COMMAND_NOT_SENT",
            )
            return
        self._terminal = None
        try:
            # The shared SSH setup override is for short reads. This isolated
            # write uses its own bounded response timeout.
            session.read_timeout_override = None
            self._terminal = execute_approved_config_save_force(
                target, task_id=admission.task_id, session_id=admission.session_id, kind=binding.device_kind,
                software_version=binding.software_version, approved_profile_id=binding.profile_id,
                session=session, budget=self._budget, sample=self._sample, stop=self._stop, persist=persist,
            )
        finally:
            try:
                _close_owned(session, owned)
            except HostFitApSshCloseUnconfirmed as error:
                self._transport_pending = True
                self._exit_probe = error.take_exit_probe()

    def run(self, *, dispatch_id):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("configuration save already running")
        binding = self._runtime_binding
        native_held = ExitStack()
        try:
            if self._used or self._stop.is_set() or not self.pending.authorized(dispatch_id):
                raise PermissionError("configuration save requires a new exact approved dispatch")
            self._used = True
            credential = self.pending(binding.target)
            site, root, held = native_held.enter_context(self._runtime.hold_site(exclusive=True))
            with self._site_lock:
                self._active_site = (site, root, held)
            with self._runtime.hold_local_source(site) as identity:
                require_config_save_force_schema(site)
                status = read_collection_task(site, binding.admission.task_id)
                if status is None or (status.state, status.session_id, status.operation) != (
                    "ADMITTED", binding.admission.session_id, _OPERATION,
                ):
                    raise PermissionError("configuration save persisted admission changed")
                try:
                    self._validate_target(site, identity)
                    if _device_profile(site, binding.target, binding.device_kind) != (
                        binding.software_version, binding.evidence, binding.profile_id,
                    ):
                        raise PermissionError("configuration save software-version evidence changed since confirmation")
                except (LookupError, ValueError, OSError):
                    self._terminal = ConfigSaveExecution("FAILED", "TARGET_OR_PROFILE_CHANGED_COMMAND_NOT_SENT")
                else:
                    self._capture(site, root, held, credential)
                result = self._record_terminal(site)
            self._unconfirmed = self._transport_pending
            self._drained = not self._unconfirmed
            return {**result, "drain": "DRAIN_PENDING" if self._unconfirmed else "DRAINED"}
        except BaseException:
            self._unconfirmed = self._active_site is not None
            raise
        finally:
            try:
                with self._site_lock:
                    if self._unconfirmed and self._active_site is not None:
                        self._parked_guard = native_held
                    else:
                        native_held.close()
                        self._active_site = None
            finally:
                self.pending.discard()
                self._lock.release()

    def read_collection_evidence(self, task_id):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("configuration save owner is active")
        try:
            if task_id != self.last_task_id or self._proof is None or not self._drained:
                raise PermissionError("configuration save evidence differs from the finished admission")
            with self._runtime.hold_site() as (site, root, held):
                return read_exact_finite_collection(root, site, held, proof=self._proof,
                                                    forbidden_ids=self._runtime_binding.raw_ids)
        finally:
            self._lock.release()

    def recover_drain(self):
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if not self._unconfirmed:
                return self._drained
            with self._site_lock:
                if self._parked_guard is None or self._active_site is None or self._parked_scheduler is None:
                    return False
                scheduler, key = self._parked_scheduler
                if not scheduler.owns_parked_device(key, self):
                    return False
                if self._transport_pending:
                    if self._exit_probe is None or not self._exit_probe():
                        return False
                    self._transport_pending = False
                site, root, _ = self._active_site
                if self._terminal is not None:
                    self._record_terminal(site)
                else:
                    admission = self._runtime_binding.admission
                    status = read_collection_task(site, admission.task_id)
                    if status is None:
                        return False
                    if status.state == "RUNNING":
                        with ExitStack() as pinned:
                            _recover_running_save(site, root, pinned, admission)
                    elif status.state in {"ADMITTED", "DISPATCH_CLAIMED"}:
                        finish_collection_task(site, admission, outcome="FAILED", error_code="COMMAND_NOT_SENT")
                status = read_closed_collection_task(site, self.last_task_id)
                if status is None or status.state not in _WRITE_TERMINAL_STATES:
                    return False
                self._parked_guard.close()
                if not scheduler.release_parked_device(key, self):
                    return False
                self._parked_guard = self._active_site = self._parked_scheduler = self._exit_probe = None
                self._unconfirmed = False
                self._drained = True
                return True
        except (OSError, ValueError, RuntimeError, DatabaseError):
            return False
        finally:
            self._lock.release()


@dataclass(frozen=True, slots=True)
class _SavePlan:
    token: str
    target: IntegerConfigSnapshotTarget
    kind: str
    software_version: str
    evidence: str
    profile_id: str


class ProductRuntimeConfigSaveForceCoordinator(RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    operations = frozenset({_OPERATION})

    def __init__(self, runtime, *, budget, sample):
        super().__init__(runtime, _OPERATION, budget=budget, sample=sample)
        self._preview = self._confirmed = None

    def _check_preparation(self, device_id):
        previous = self._latest()
        if previous is None:
            return
        if previous.unattended_state not in {"ATTEMPTED", "STOPPED"}:
            raise RuntimeError("previous configuration save owner is still active")
        status = previous.read_control_task()
        if status is None or status.state not in _WRITE_TERMINAL_STATES:
            raise RuntimeError("previous configuration save task has no terminal proof")

    @staticmethod
    def _resolve_plan(site, identity, device_id, address_id, token):
        require_config_save_force_schema(site)
        if has_unresolved_config_save_force(site, device_id):
            raise PermissionError("an earlier configuration save still requires resolution for this device")
        current = resolve_runtime_target(site, device_id, address_id, source_id=identity.source_id,
                                         generation_id=identity.generation_id)
        target = IntegerConfigSnapshotTarget(site.site_id, current.source_id, current.generation_id,
            current.local_device_id, current.device_id, current.address_id, current.role, current.address)
        version, evidence, profile_id = _device_profile(site, target, current.kind)
        return _SavePlan(token, target, current.kind, version, evidence, profile_id)

    def preview(self, device_id, address_id):
        with self._lock:
            if self._stopping:
                raise PermissionError("configuration save owner is stopping")
            with self._admission.hold_site() as (site, _, __), self._admission.hold_local_source(site) as identity:
                plan = self._resolve_plan(site, identity, device_id, address_id, token_hex(16))
            self._preview = plan
            return {
                "confirmation_token": plan.token, "target": asdict(plan.target), "kind": plan.kind,
                "software_version": plan.software_version, "profile_id": plan.profile_id, "command": "save force",
            }

    def prepare(self, device_id, address_id, request_id, *, radio=None):
        raise PermissionError("configuration save requires explicit confirmation of its exact plan")

    def prepare_confirmed(self, device_id, address_id, request_id, confirmation_token):
        with self._lock:
            plan = self._preview
            if (plan is None or (device_id, address_id) != (plan.target.device_id, plan.target.address_id)
                    or type(confirmation_token) is not str or not confirmation_token.isascii()
                    or not compare_digest(confirmation_token, plan.token)):
                raise PermissionError("configuration save confirmation differs from the latest approved plan")
            self._preview = None
            self._confirmed = plan
            try:
                return super().prepare(device_id, address_id, request_id)
            finally:
                self._confirmed = None

    def _make_owner(self, device_id, address_id):
        plan, runtime = self._confirmed, self._admission
        if plan is None:
            raise PermissionError("configuration save plan is not confirmed")
        with runtime.hold_site(exclusive=True) as (site, root, held), runtime.hold_local_source(site) as identity:
            if self._resolve_plan(site, identity, device_id, address_id, plan.token) != plan:
                raise PermissionError("configuration save target or software evidence changed before dispatch")
            target = plan.target
            prepared = admit_collection_task(site, operation=_OPERATION, session_id=None, source_id=target.source_id,
                generation_id=target.generation_id, device_id=target.device_id, address_id=target.address_id, role=target.role)
            try:
                directory, raw1, receipt1, raw2, receipt2 = provision_finite_raw(
                    root, site, held, operation_directory=_RAW_DIRECTORY, session_id=prepared.session_id,
                )
                binding = _SaveBinding(target, prepared, plan.kind, plan.software_version, plan.evidence, plan.profile_id,
                                       directory, ((raw1, receipt1), (raw2, receipt2)))
                return RuntimeConfigSaveForceOwner(runtime, binding, budget=self._budget, sample=self._sample)
            except BaseException:
                finish_collection_task(site, prepared, outcome="FAILED", error_code="RAW_PREPARATION_COMMAND_NOT_SENT")
                raise

    def run_scheduled(self, scheduler, device_id, address_id, dispatch_id, lease_active):
        site = SimpleNamespace(site_id=self._admission.enrollment.site_id, active=lease_active)
        return run_native_finite_ssh_collection(scheduler, site=site, operation=_OPERATION, device_id=device_id,
                                                address_id=address_id, dispatch_id=dispatch_id, runtime_owner=self)

    def recover_unfinished_on_startup(self):
        """Reconcile previous-launch attempts before admitting any new dispatch."""
        with self._lock:
            if self._seen_requests:
                raise PermissionError("configuration save startup recovery precedes current-launch dispatches")
            with self._admission.hold_site(exclusive=True) as (site, root, _):
                require_config_save_force_schema(site)
                return _recover_config_save_admissions(site, root)


def _recover_config_save_admissions(site, root):
    count = after = 0
    while page := read_unfinished_collection_admissions_page(site, operation=_OPERATION, after_task_id=after):
        for admission in page:
            status = read_collection_task(site, admission.task_id)
            if status is None:
                raise PermissionError("configuration save recovery lost the exact Tasks admission")
            if status.state == "RUNNING":
                with ExitStack() as pinned:
                    recovered = _recover_running_save(site, root, pinned, admission)
            else:
                finish_collection_task(site, admission, outcome="FAILED", error_code="RESTART_COMMAND_NOT_SENT")
                recovered = True
            after = admission.task_id
            count += int(recovered)
    return count


def _recover_running_save(site, root, held, admission):
    locator = f"{_RAW_DIRECTORY}/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    try:
        _pin_raw_object(root, path.parent.parent, held, directory=True)
        _pin_raw_object(root, path.parent, held, directory=True)
        payload, receipt, raw_id, receipt_id = _read_recovery_pair(root, path, held)
        if payload or receipt:
            attempt, stamp = verify_save_force_intent(payload, receipt, admission)
    except (OSError, ValueError, RuntimeError):
        # Keep unverifiable intent closed to new dispatch on this device.
        # Its original RUNNING row lets recovery continue for other devices.
        return False
    if not payload and not receipt:
        finish_collection_task(site, admission, outcome="FAILED", error_code="RESTART_COMMAND_NOT_SENT")
        return True

    outcome, error_code = "UNCONFIRMED", "RESTART_COMMAND_RESULT_UNKNOWN"
    response_locator = f"{_RAW_DIRECTORY}/session-{admission.session_id}/2.raw"
    try:
        reply_raw, reply_receipt, reply_id, reply_receipt_id = _read_recovery_pair(
            root, path.with_name("2.raw"), held,
        )
        if reply_raw or reply_receipt:
            if len({raw_id, receipt_id, reply_id, reply_receipt_id}) != 4:
                raise ValueError("configuration save recovery Raw files overlap")
            reply, reply_stamp = verify_save_force_raw_pair(reply_raw, reply_receipt, admission, phase="RESPONSE_RECEIVED")
            outcome = classify_save_force_response(reply, attempt, receipt)
            error_code = None if outcome == "OBSERVED" else "COMMAND_RESULT_NOT_CONFIRMED"
            locator, receipt, raw_id, receipt_id, stamp = response_locator, reply_receipt, reply_id, reply_receipt_id, reply_stamp
    except (OSError, ValueError, RuntimeError):
        # The verified intent still proves that this command may have run.
        pass
    finish_collection_task(
        site, admission, outcome=outcome, fact_count=0 if outcome == "OBSERVED" else None, error_code=error_code,
        raw_locator=locator, raw_receipt_sha256=sha256(receipt).hexdigest(), raw_file_id=raw_id,
        receipt_file_id=receipt_id, observed_at_ns=stamp,
    )
    return True


def _read_recovery_pair(root, path, held):
    raw_handle, raw_id = _pin_raw_object(root, path, held)
    receipt_handle, receipt_id = _pin_raw_object(root, path.with_suffix(".receipt"), held)
    if raw_id == receipt_id:
        raise ValueError("configuration save recovery requires distinct Raw and receipt files")
    raw_length = root.api.snapshot_length(raw_handle, 128 * 1024)
    receipt_length = root.api.snapshot_length(receipt_handle, 4096)
    payload = root.api.read_snapshot(raw_handle, raw_length) if raw_length else b""
    receipt = root.api.read_snapshot(receipt_handle, receipt_length) if receipt_length else b""
    return payload, receipt, raw_id, receipt_id
