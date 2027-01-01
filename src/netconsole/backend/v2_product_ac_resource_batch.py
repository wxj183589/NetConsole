"""Bounded AC/FIT-AP resource batch using the shared finite runtime owners."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from ipaddress import ip_address
from secrets import token_hex
from sqlite3 import DatabaseError
from threading import Event, Lock, RLock, Thread
import json
import re

from netconsole.backend.v2_persistent_collection_admission import (
    CatalogCollectionNotStarted, catalog_collection_job_id, run_catalog_collection,
)
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_catalog import IntegerCatalog

_MAX_TARGETS = 1000
_BATCH_ERRORS = (OSError, RuntimeError, ValueError, DatabaseError)


@dataclass(frozen=True, slots=True)
class AcResourceBatchTarget:
    ac_id: str
    address_id: str
    role: str
    address: str


@dataclass(slots=True)
class _ActiveTarget:
    dispatch: str
    device_id: int
    stop: Event = field(default_factory=Event)
    cancel_lock: Lock = field(default_factory=Lock)
    owner: object | None = None


def parse_targets(items):
    if type(items) is not list or not 1 <= len(items) <= _MAX_TARGETS:
        raise ValueError("invalid AC resource batch target count")
    result = []
    for item in items:
        if type(item) is not dict or set(item) != {"ac_id", "address_id", "role", "address"}:
            raise ValueError("invalid AC resource batch target fields")
        for key in ("ac_id", "address_id"):
            value = item[key]
            if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
                raise ValueError("canonical AC resource target required")
            require_id(int(value))
        if item["role"] not in ("PRIMARY", "BACKUP") or type(item["address"]) is not str:
            raise ValueError("exact AC management address required")
        try:
            canonical_address = str(ip_address(item["address"]))
        except ValueError as exc:
            raise ValueError("exact AC management address required") from exc
        if canonical_address != item["address"]:
            raise ValueError("exact AC management address required")
        result.append(AcResourceBatchTarget(**item))
    if len({(item.ac_id, item.address_id) for item in result}) != len(result):
        raise ValueError("duplicate AC resource selection")
    if len({item.ac_id for item in result}) != len(result):
        raise ValueError("one AC resource task per device is required")
    return tuple(result)


class ProductAcResourceBatch:
    """Batch admission; every actual capture remains a normal finite owner."""

    def __init__(self, coordinator, scheduler, lease_active):
        self.coordinator, self.scheduler, self.lease_active = coordinator, scheduler, lease_active
        self.runtime = coordinator._admission if coordinator is not None else None
        self._lock = RLock()
        self._stop = Event()
        self._active = False
        self._seen = set()
        self._group = None
        self._cycle_owner = None
        self._cycle_devices = frozenset()
        self._status = "idle"
        self._rows = []
        self._dispatch = {}
        self._parked = {}
        self._observed_readback = {}
        self._observed_readback_lock = Lock()
        self._observed_readback_closed = False
        self._observed_readback_inflight = False

    @property
    def busy(self):
        with self._lock:
            return self._active

    def cycle_reserved(self, device_id=None):
        with self._lock:
            return self._cycle_owner is not None and (device_id is None or device_id in self._cycle_devices)

    def snapshot(self, *, summary=False, group=None):
        with self._lock:
            if group is not None and group != self._group:
                raise PermissionError("AC resource batch scope changed")
            result = {"batch_id": self._group, "status": self._status}
            if not summary:
                result["items"] = [row.copy() for row in self._rows]
            return result

    def reserve_cycle(self, owner, targets):
        store = ProductSshCredentialStore(self.runtime)
        for target in targets:
            self._credential_key(store, target)
        with self._lock:
            if (self._cycle_owner is not None or self._active or self._parked
                    or self._status == "drain_unconfirmed" or not self.lease_active()):
                raise RuntimeError("AC resource batch active or unconfirmed")
            self._cycle_owner = owner
            self._cycle_devices = frozenset(int(target.ac_id) for target in targets)

    def release_cycle(self, owner):
        with self._lock:
            if self._cycle_owner is not owner or self._active or self._parked or self._status == "drain_unconfirmed":
                raise RuntimeError("AC resource cycle release unconfirmed")
            self._cycle_owner = None
            self._cycle_devices = frozenset()

    def start(self, group, targets, *, cycle_owner=None, resident=None):
        if type(group) is not str or re.fullmatch(r"[0-9a-f]{32}", group) is None:
            raise ValueError("invalid private AC resource batch identity")
        if type(targets) is not tuple or not all(type(item) is AcResourceBatchTarget for item in targets):
            raise ValueError("typed AC resource batch targets required")
        targets = parse_targets([asdict(item) for item in targets])
        if resident is not None and cycle_owner is None:
            raise PermissionError("resident AC resources require an exact Ground cycle owner")
        origin = {"resident": (resident, group)} if resident is not None else {}
        if cycle_owner is None:
            origin["ordinary_group"] = (group, len(targets))
        with self._lock:
            if (self._cycle_owner is not cycle_owner or self._active or self._parked
                    or self._status == "drain_unconfirmed" or group in self._seen or not self.lease_active()):
                raise PermissionError("AC resource batch active, stopped or duplicate")
            self._seen.add(group)
            self._group, self._status, self._active = group, "preflight", True
            self._stop.clear()
            self._observed_readback.clear()
            self._rows = [asdict(target) | {"state": "waiting", "reason": None, "task_id": None,
                "session_id": None, "fact_count": None, "raw_receipt_sha256": None, "name": None} for target in targets]
        try:
            Thread(target=self._run, args=(targets, origin), name="v2-ac-resource-batch", daemon=False).start()
        except BaseException:
            with self._lock:
                self._active, self._status = False, "failed"
            raise

    def stop(self, group=None):
        with self._lock:
            if group is not None and self._group != group:
                raise PermissionError("AC resource batch scope changed")
            self._stop.set()
            dispatches = tuple(self._dispatch.values())
            for target in dispatches:
                target.stop.set()
        for target in dispatches:
            if target.owner is None:
                continue  # Preparation observes stop before it can dispatch.
            try:
                self._stop_target(target, target.owner)
            except _BATCH_ERRORS:
                pass

    def owns_parked_owner(self, owner):
        with self._lock:
            return any(value is owner for value in self._parked.values())

    def owns_active_dispatch(self, dispatch):
        with self._lock:
            return any(target.dispatch == dispatch for target in self._dispatch.values())

    def cancel_exact_owner(self, owner, dispatch, device_id):
        with self._lock:
            target = next((target for target in self._dispatch.values()
                           if (target.dispatch, target.device_id) == (dispatch, device_id)), None)
            parked = next((i for i, value in self._parked.items() if value is owner), None)
            if target is None and parked is None:
                return False
        if target is not None:
            self._stop_target(target, owner)
        else:
            owner.request_shutdown()
        if parked is not None:
            result = self.coordinator.recover_parked_owner(owner, self.scheduler, device_id)
            if result is not None:
                self._retain_drained_failure(parked, owner, result)
        return True

    def _stop_target(self, target, owner):
        with target.cancel_lock:
            target.stop.set()
            self.scheduler.cancel_owned(self._job_id(target.device_id), owner)
            owner.request_shutdown()

    def close_readback_admission(self):
        with self._lock:
            self._observed_readback_closed = True

    @property
    def readback_idle(self):
        with self._lock:
            return not self._observed_readback_inflight

    def recover_drain(self, group=None):
        """Recover physical ownership only; never re-read already-drained evidence."""
        return self.recover(group, retry_observed=False)

    def recover(self, group=None, *, retry_observed=True):
        with self._lock:
            current_group = self._group
            if group is not None and group != current_group:
                raise PermissionError("AC resource batch scope changed")
            if self._active:
                return False
            parked = tuple(
                (index, owner, int(self._rows[index]["ac_id"])) for index, owner in self._parked.items()
            )
        for index, owner, device in parked:
            result = self.coordinator.recover_parked_owner(owner, self.scheduler, device)
            if result is not None:
                self._retain_drained_failure(index, owner, result)
        # Only explicit recovery can read evidence for owners already drained.
        # A single slow read cannot multiply by the batch size, and concurrent
        # requests do not retry the same pending item. Rotate failures fairly.
        if retry_observed and self._observed_readback_lock.acquire(blocking=False):
            try:
                with self._lock:
                    if self._group != current_group:
                        raise PermissionError("AC resource batch scope changed")
                    pending_item = (None if self._observed_readback_closed
                                    else next(iter(self._observed_readback.items()), None))
                    self._observed_readback_inflight = pending_item is not None
                if pending_item is not None:
                    index, pending = pending_item
                    self._retry_observed_readback(current_group, index, pending)
                    with self._lock:
                        if self._group == current_group and self._observed_readback.get(index) is pending:
                            self._observed_readback.pop(index)
                            self._observed_readback[index] = pending
            finally:
                with self._lock:
                    self._observed_readback_inflight = False
                self._observed_readback_lock.release()
        with self._lock:
            if self._group != current_group:
                raise PermissionError("AC resource batch scope changed")
            return self._status != "drain_unconfirmed"

    def _retry_observed_readback(self, group, index, pending):
        owner, admission, count, receipt = pending
        try:
            # Registered only after this one-shot Owner returned OBSERVED and
            # exact stop confirmed drain: neither recovery write branch applies.
            result = owner.recover_dispatch_result()
            if result is None or (
                result.site_id, result.operation, result.task_id, result.session_id,
                result.source_id, result.generation_id, result.device_id, result.address_id, result.role,
                result.outcome, result.fact_count, result.raw_receipt_sha256,
            ) != (
                admission.site_id, admission.operation, admission.task_id, admission.session_id,
                admission.source_id, admission.generation_id, admission.device_id, admission.address_id, admission.role,
                "OBSERVED", count, receipt,
            ):
                return
        except (*_BATCH_ERRORS, LookupError):
            return
        with self._lock:
            if self._group != group or self._observed_readback.get(index) is not pending:
                return
            row = self._rows[index]
            if (row["state"], row["task_id"], row["session_id"]) != (
                "readback_unconfirmed", str(admission.task_id), str(admission.session_id),
            ):
                return
            row.update(state="observed", reason=None, fact_count=count, raw_receipt_sha256=receipt)
            self._observed_readback.pop(index)

    def _retain_drained_failure(self, index, owner, result):
        with self._lock:
            if self._parked.get(index) is not owner:
                return
            row = self._rows[index]
            task_id, session_id = str(result.task_id), str(result.session_id)
            known_task = task_id if row["task_id"] is None else str(row["task_id"])
            known_session = session_id if row["session_id"] is None else str(row["session_id"])
            state = "failed"
            matches = (
                (str(result.device_id), str(result.address_id), result.role)
                == (row["ac_id"], row["address_id"], row["role"])
                and (known_task, known_session) == (task_id, session_id)
            )
            if matches and result.outcome in ("FAILED", "CANCELLED") and result.fact_count is None:
                row.update(task_id=task_id, session_id=session_id, raw_receipt_sha256=result.raw_receipt_sha256)
                state = result.outcome.lower()
            elif (matches and result.outcome == "OBSERVED" and type(result.fact_count) is int
                  and result.fact_count >= 0 and result.raw_receipt_sha256):
                row.update(task_id=task_id, session_id=session_id, fact_count=result.fact_count,
                           raw_receipt_sha256=result.raw_receipt_sha256)
                state = "observed"
            self._parked.pop(index)
            row.update(state=state, reason="native_exit_confirmed_after_prior_failure")
            if self._status == "drain_unconfirmed" and not self._parked and all(row["state"] != "drain_unconfirmed" for row in self._rows):
                self._status = "partial"

    def _change(self, index, **fields):
        with self._lock:
            self._rows[index].update(fields)

    def _validate_target(self, target):
        with self.runtime.hold_site() as (site, _, __):
            with site.transaction_guard():
                detail = IntegerCatalog(site).get_device(int(target.ac_id), limit=500)
            if detail is None or detail.device.kind != "ac" or detail.device.retired or detail.addresses.has_more:
                raise PermissionError("AC resource target relationship changed")
            addresses = [item for item in detail.addresses.items if item.role == target.role]
            if len(addresses) != 1 or (addresses[0].address_id, addresses[0].address) != (int(target.address_id), target.address):
                raise PermissionError("AC resource target address changed")
            return detail.device.name

    def _credential_key(self, store, target):
        name = self._validate_target(target)
        status = store.status(int(target.ac_id), int(target.address_id))
        if (status["role"], status["address"], status["configured"], status["unreadable"]) != (target.role, target.address, True, False):
            raise PermissionError("saved AC credential unavailable")
        return status["scope_key"], name

    def _run(self, targets, origin):
        store = ProductSshCredentialStore(self.runtime)
        keys = []
        try:
            with self.runtime.hold_site():
                for index, target in enumerate(targets):
                    if self._stop.is_set() or not self.lease_active():
                        return
                    try:
                        key, name = self._credential_key(store, target)
                        keys.append(key)
                        self._change(index, state="ready", name=name)
                    except (OSError, RuntimeError, ValueError, PermissionError, DatabaseError):
                        keys.append(None)
                        self._change(index, state="blocked", reason="target_or_saved_credential_unavailable")
                if any(key is None for key in keys):
                    return
                with self._lock:
                    self._status = "running"
                self._run_waves(targets, keys, store, origin)
        except (OSError, RuntimeError, ValueError, PermissionError, DatabaseError):
            pass
        finally:
            with self._lock:
                for row in self._rows:
                    if row["state"] in ("running", "preparing"):
                        row.update(state="drain_unconfirmed", reason="group_execution_unconfirmed")
                    elif row["state"] in ("waiting", "ready", "queued"):
                        row.update(state="not_submitted", reason="stopped_before_admission" if self._stop.is_set() else "group_not_admitted")
                if any(row["state"] == "drain_unconfirmed" for row in self._rows):
                    self._status = "drain_unconfirmed"
                elif all(row["state"] in ("observed", "raw_only") for row in self._rows):
                    self._status = "completed"
                elif self._stop.is_set():
                    self._status = "cancelled"
                else:
                    self._status = "partial"
                self._dispatch.clear()
                self._active = False

    def _run_waves(self, targets, keys, store, origin):
        remaining = iter(enumerate(zip(targets, keys, strict=True)))
        active = set()
        wave_limit = max(1, int(getattr(self.scheduler, "max_active", 1)))
        # Waiting for capacity uses these bounded batch workers. Only the
        # shared scheduler can start a native capture or reserve Raw bytes.
        with ThreadPoolExecutor(max_workers=wave_limit, thread_name_prefix="v2-ac-resource-admission") as executor:
            try:
                while True:
                    while len(active) < wave_limit and not self._stop.is_set() and self.lease_active():
                        item = next(remaining, None)
                        if item is None:
                            break
                        index, (target, key) = item
                        active.add(executor.submit(self._run_target, index, target, key, store, origin))
                    if not active:
                        return
                    done, active = wait(active, return_when=FIRST_COMPLETED)
                    for future in done:
                        future.result()
            except BaseException:
                self.stop()
                raise

    def _job_id(self, device_id):
        return catalog_collection_job_id("AC_FIT_AP_RESOURCES", self.runtime.enrollment.site_id, device_id)

    def _run_target(self, index, target, key, store, origin):
        device, address = int(target.ac_id), int(target.address_id)
        active = _ActiveTarget(token_hex(16), device)
        with self._lock:
            if self._stop.is_set() or not self.lease_active():
                return
            self._dispatch[index] = active
            self._rows[index]["state"] = "preparing"
        try:
            origin_args = dict(origin or {})
            if ordinary_group := origin_args.pop("ordinary_group", None):
                from netconsole.repositories.v2_ac_resource_batch_origins import AcResourceBatchOrigin

                group, count = ordinary_group
                origin_args["ordinary_origin"] = AcResourceBatchOrigin(group, index + 1, count)
            scope = self.coordinator.prepare_batch_target(
                device, address, active.dispatch, target.role, target.address, **origin_args,
            )
            active.owner = self.coordinator.batch_owner_token(active.dispatch)
            if (scope.get("ac_id"), scope.get("address_id"), scope.get("role"), scope.get("address")) != (
                target.ac_id, target.address_id, target.role, target.address
            ):
                raise PermissionError("prepared AC resource scope changed")
            task = active.owner._drain_admission()
            self._change(index, state="queued", task_id=str(task.task_id), session_id=str(task.session_id))
            run_catalog_collection(
                self.scheduler, operation="AC_FIT_AP_RESOURCES", site_id=self.runtime.enrollment.site_id,
                device_id=device, lease_active=self.lease_active, runtime_shared_owner=True,
                owner_token=active.owner, connection_hold_stop=active.stop,
                native_ssh=True,
                run=lambda: self._capture(index, target, key, store, active, scope),
            )
        except CatalogCollectionNotStarted as blocked:
            reason = "scheduler_unavailable" if blocked.admission is not None else "stopped_or_expired_before_dispatch"
            self._settle_target(index, active, "not_submitted", reason, rejection=blocked.admission)
        except _BATCH_ERRORS:
            self._settle_target(index, active, "failed", "capture_or_verified_readback_failed")
        finally:
            with self._lock:
                self._dispatch.pop(index, None)

    def _capture(self, index, target, key, store, active, scope):
        device, address, dispatch = active.device_id, int(target.address_id), active.dispatch
        result = None
        try:
            if active.stop.is_set() or not self.lease_active() or self._credential_key(store, target)[0] != key:
                raise PermissionError("AC selected credential changed or operation stopped")
            config = store.resolve(device, address, expected_scope=key)
            if config is None or active.stop.is_set():
                raise PermissionError("saved AC credential unavailable or operation stopped")
            self.coordinator.provide(dispatch, scope, config.port, config.username, config.password)
            del config
            self._change(index, state="running")
            result = self.coordinator.run(device, address, dispatch_id=dispatch)
            proof = self.coordinator.read_batch_evidence(dispatch)
            item = proof.item
            if item.outcome not in ("OBSERVED", "RAW_ONLY") or (item.device_id, item.address_id, item.role) != (device, address, target.role):
                raise PermissionError("AC resource exact terminal evidence differs")
            self._change(index, state=item.outcome.lower(), task_id=str(item.task_id), session_id=str(item.session_id),
                         fact_count=item.fact_count, raw_receipt_sha256=item.raw_receipt_sha256)
        except _BATCH_ERRORS:
            self._settle_target(index, active, "failed", "capture_or_verified_readback_failed",
                                in_scheduler=True, result=result)

    def _settle_target(self, index, active, state, reason, *, rejection=None, in_scheduler=False, result=None):
        task = None
        parked = pending = None
        if active.owner is not None:
            with active.cancel_lock:
                try:
                    if rejection is not None and not active.stop.is_set():
                        drained = active.owner.reject_unstarted(error_code=rejection)
                    else:
                        drained = self.coordinator.cancel(active.dispatch)
                except _BATCH_ERRORS:
                    drained = False
                try:
                    snapshot = self.coordinator.batch_task_snapshot(active.dispatch)
                    if snapshot and snapshot["status"] == "READ" and len(snapshot["tasks"]) == 1:
                        task = snapshot["tasks"][0]
                except _BATCH_ERRORS:
                    pass
            if not drained or task is None:
                state = "drain_unconfirmed"
                if in_scheduler:
                    active.owner.park_batch_reservation(self.scheduler, f"{self.runtime.enrollment.site_id}:{active.device_id}")
                parked = active.owner
            elif task["outcome"] in ("OBSERVED", "RAW_ONLY"):
                state = "readback_unconfirmed"
                if task["state"] == "COMPLETED" and task["outcome"] == "OBSERVED" and type(result) is dict:
                    admission = active.owner._drain_admission()
                    expected = (str(admission.task_id), str(admission.session_id))
                    count, receipt = result.get("count"), result.get("raw_receipt_sha256")
                    if (tuple(str(task[key]) for key in ("task_id", "session_id")) == expected
                            and tuple(str(result.get(key)) for key in ("task_id", "session_id")) == expected
                            and result.get("status") == "observed" and type(count) is int and count >= 0
                            and type(receipt) is str and re.fullmatch(r"[0-9a-f]{64}", receipt)):
                        pending = (active.owner, admission, count, receipt)
            elif task["state"] == "CANCELLED" and active.stop.is_set():
                state, reason = "cancelled", "individual_task_stopped"
        with self._lock:
            row = self._rows[index]
            row.update(state=state, reason=reason)
            if task is not None:
                row.update(task_id=str(task["task_id"]), session_id=str(task["session_id"]))
            if parked is not None:
                self._parked[index] = parked
            if pending is not None:
                row["reason"] = "observed_readback_retry_pending"
                self._observed_readback[index] = pending


def ac_resource_batch_private_command(message, *, coordinator, site_id, launch_id, running, output):
    if type(message) is not dict or message.get("command") != "start-ac-resource-batch":
        return False
    request = message.get("request_id")
    result = {"event": "ac-resource-batch-start", "request_id": request, "status": "failed"}
    try:
        if (coordinator is None or not running() or set(message) != {"command", "request_id", "site_id", "launch_id", "targets"}
                or (message["site_id"], message["launch_id"]) != (str(site_id), launch_id)):
            raise PermissionError("AC resource batch private scope differs")
        coordinator.start_batch(request, parse_targets(message["targets"]))
        result["status"] = "accepted"
    except (OSError, RuntimeError, TypeError, ValueError, PermissionError, DatabaseError):
        pass
    finally:
        message.clear()
    output.write(json.dumps(result, separators=(",", ":")) + "\n")
    output.flush()
    return True
