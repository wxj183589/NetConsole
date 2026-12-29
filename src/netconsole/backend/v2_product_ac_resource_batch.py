"""Bounded AC/FIT-AP resource batch using the shared finite runtime owners."""

from concurrent.futures import CancelledError, FIRST_COMPLETED, wait
from dataclasses import asdict, dataclass
from ipaddress import ip_address
from secrets import token_hex
from sqlite3 import DatabaseError
from threading import Event, RLock, Thread
from time import monotonic
import json
import re

from netconsole.backend.v2_persistent_collection_admission import _QUEUE_START_SECONDS, _RAW_LIMIT, catalog_collection_job_id
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
from netconsole.core.v2_collection_scheduler import CollectionPrelaunchResourceBlocked, ScheduleAdmission
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_catalog import IntegerCatalog

_MAX_TARGETS = 1000


@dataclass(frozen=True, slots=True)
class AcResourceBatchTarget:
    ac_id: str
    address_id: str
    role: str
    address: str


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
        self._pending = {}
        self._dispatch = {}
        self._parked = {}
        self._individual_cancelled = set()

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
            self._individual_cancelled.clear()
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
            pending, dispatches = list(self._pending.values()), list(self._dispatch.values())
        for job, future, _ in pending:
            self.scheduler.cancel_pending(job, future)
        for dispatch in dispatches:
            try:
                self.coordinator.cancel(dispatch)
            except (OSError, RuntimeError, ValueError, DatabaseError):
                pass

    def owns_parked_owner(self, owner):
        with self._lock:
            return any(value is owner for value in self._parked.values())

    def owns_active_dispatch(self, dispatch):
        with self._lock:
            return dispatch in self._dispatch.values()

    def cancel_exact_owner(self, owner, dispatch, device_id):
        with self._lock:
            index = next((i for i, value in self._dispatch.items() if value == dispatch), None)
            parked = next((i for i, value in self._parked.items() if value is owner), None)
            if index is None and parked is None:
                return False
            if index is not None:
                self._individual_cancelled.add(index)
                token = self._rows[index]
            else:
                token = None
        owner.request_shutdown()
        if index is not None:
            self.scheduler.cancel_owned(
                catalog_collection_job_id("AC_FIT_AP_RESOURCES", self.runtime.enrollment.site_id, device_id), token,
            )
        if parked is not None:
            result = self.coordinator.recover_parked_owner(owner, self.scheduler, device_id)
            if result is not None:
                self._retain_drained_failure(parked, owner, result)
        return True

    def recover(self, group=None):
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
        with self._lock:
            if self._group != current_group:
                raise PermissionError("AC resource batch scope changed")
            return self._status != "drain_unconfirmed"

    def _retain_drained_failure(self, index, owner, result):
        with self._lock:
            if self._parked.get(index) is not owner:
                return
            row = self._rows[index]
            task_id, session_id = str(result.task_id), str(result.session_id)
            known_task = task_id if row["task_id"] is None else str(row["task_id"])
            known_session = session_id if row["session_id"] is None else str(row["session_id"])
            if (result.outcome, result.fact_count) == ("FAILED", None) and (
                str(result.device_id), str(result.address_id), result.role
            ) == (row["ac_id"], row["address_id"], row["role"]) and (
                known_task, known_session
            ) == (task_id, session_id):
                row.update(task_id=task_id, session_id=session_id, raw_receipt_sha256=result.raw_receipt_sha256)
            self._parked.pop(index)
            row.update(state="failed", reason="native_exit_confirmed_after_prior_failure")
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
                self._pending.clear()
                self._dispatch.clear()
                self._active = False

    def _run_waves(self, targets, keys, store, origin):
        remaining = list(range(len(targets)))
        active = {}
        halted = False
        wave_limit = max(1, int(getattr(self.scheduler, "max_active", 1)))
        try:
            while remaining or active:
                if self._stop.is_set() or not self.lease_active():
                    halted = True
                while not halted and remaining and len(active) < wave_limit:
                    index = remaining.pop(0)
                    queued = self._submit(index, targets[index], keys[index], store, origin)
                    if queued is None:
                        # One target's admission result is isolated; the
                        # remaining exact targets still receive their own
                        # scheduler decision.
                        continue
                    active[index] = queued
                if not active:
                    break
                for job, future, deadline in active.values():
                    if self._stop.is_set() or monotonic() >= deadline:
                        self.scheduler.cancel_pending(job, future)
                wait([future for _, future, _ in active.values()], timeout=.05, return_when=FIRST_COMPLETED)
                for index, (job, future, _) in tuple(active.items()):
                    if not future.done():
                        continue
                    try:
                        if not future.result():
                            continue
                    except CancelledError:
                        self._change(index, state="not_submitted", reason="stopped_or_expired_before_dispatch")
                    except CollectionPrelaunchResourceBlocked:
                        self._change(index, state="not_submitted", reason="resource_prelaunch_blocked")
                    except (OSError, RuntimeError, ValueError, PermissionError, DatabaseError):
                        with self._lock:
                            state = self._rows[index]["state"]
                        self._change(index, state="not_submitted" if state == "queued" else "drain_unconfirmed",
                                     reason="resource_or_dispatch_unconfirmed")
                    finally:
                        del active[index]
                        with self._lock:
                            self._pending.pop(index, None)
                if halted:
                    for job, future, _ in active.values():
                        self.scheduler.cancel_pending(job, future)
        finally:
            for index, (job, future, _) in active.items():
                self.scheduler.cancel_pending(job, future)
                try:
                    future.result()
                except (CancelledError, OSError, RuntimeError, ValueError, PermissionError, DatabaseError):
                    with self._lock:
                        if self._rows[index]["state"] in ("running", "preparing"):
                            self._rows[index].update(state="drain_unconfirmed", reason="group_exception")
                finally:
                    with self._lock:
                        self._pending.pop(index, None)

    def _submit(self, index, target, key, store, origin):
        device, address = int(target.ac_id), int(target.address_id)
        job = catalog_collection_job_id("AC_FIT_AP_RESOURCES", self.runtime.enrollment.site_id, device)
        deadline = monotonic() + _QUEUE_START_SECONDS

        def run(stop):
            if stop.is_set() or self._stop.is_set() or monotonic() >= deadline or not self.lease_active():
                return False
            return self._capture(index, target, key, store, origin)

        self._change(index, state="queued")
        admission, future = self.scheduler.submit(job, f"{self.runtime.enrollment.site_id}:{device}", run,
            estimated_raw_bytes=_RAW_LIMIT, owner_token=self._rows[index])
        if admission != ScheduleAdmission.ACCEPTED or future is None:
            self._change(index, state="not_submitted", reason="scheduler_unavailable")
            return None
        queued = (job, future, deadline)
        with self._lock:
            self._pending[index] = queued
        if self._stop.is_set():
            self.scheduler.cancel_pending(job, future)
        return queued

    def _capture(self, index, target, key, store, origin):
        dispatch = token_hex(16)
        device, address = int(target.ac_id), int(target.address_id)
        prepared = False
        owner_token = None
        try:
            if self._credential_key(store, target)[0] != key or self._stop.is_set():
                raise PermissionError("AC selected credential changed")
            self._change(index, state="preparing")
            origin_args = dict(origin or {})
            if ordinary_group := origin_args.pop("ordinary_group", None):
                from netconsole.repositories.v2_ac_resource_batch_origins import AcResourceBatchOrigin

                group, count = ordinary_group
                origin_args["ordinary_origin"] = AcResourceBatchOrigin(group, index + 1, count)
            scope = self.coordinator.prepare_batch_target(device, address, dispatch, target.role, target.address, **origin_args)
            prepared = True
            owner_token = self.coordinator.batch_owner_token(dispatch)
            with self._lock:
                self._dispatch[index] = dispatch
            if (scope.get("ac_id"), scope.get("address_id"), scope.get("role"), scope.get("address")) != (
                target.ac_id, target.address_id, target.role, target.address
            ) or not self.lease_active():
                raise PermissionError("prepared AC resource scope changed")
            config = store.resolve(device, address, expected_scope=key)
            if config is None or self._stop.is_set():
                raise PermissionError("saved AC credential unavailable or operation stopped")
            self.coordinator.provide(dispatch, scope, config.port, config.username, config.password)
            del config
            self._change(index, state="running")
            self.coordinator.run(device, address, dispatch_id=dispatch)
            proof = self.coordinator.read_batch_evidence(dispatch)
            item = proof.item
            if item.outcome not in ("OBSERVED", "RAW_ONLY") or (item.device_id, item.address_id, item.role) != (device, address, target.role):
                raise PermissionError("AC resource exact terminal evidence differs")
            self._change(index, state=item.outcome.lower(), task_id=str(item.task_id), session_id=str(item.session_id),
                         fact_count=item.fact_count, raw_receipt_sha256=item.raw_receipt_sha256)
            return True
        except (OSError, RuntimeError, ValueError, PermissionError, DatabaseError):
            state, task = "failed", None
            if prepared:
                try:
                    drained = self.coordinator.cancel(dispatch)
                except (OSError, RuntimeError, ValueError, PermissionError, DatabaseError):
                    drained = False
                try:
                    snapshot = self.coordinator.batch_task_snapshot(dispatch)
                    task = snapshot["tasks"][0] if snapshot and snapshot["status"] == "READ" and len(snapshot["tasks"]) == 1 else None
                except (OSError, RuntimeError, ValueError, PermissionError, DatabaseError):
                    pass
                if not drained or task is None:
                    state = "drain_unconfirmed"
                    owner_token.park_batch_reservation(self.scheduler, f"{self.runtime.enrollment.site_id}:{device}")
                    with self._lock:
                        self._parked[index] = owner_token
                elif task["outcome"] in ("OBSERVED", "RAW_ONLY"):
                    state = "readback_unconfirmed"
                elif task["state"] == "CANCELLED" and (self._stop.is_set() or index in self._individual_cancelled):
                    state = "cancelled"
            self._change(index, state=state, reason="individual_task_stopped" if state == "cancelled" else "capture_or_verified_readback_failed",
                         **({"task_id": task["task_id"], "session_id": task["session_id"]} if task else {}))
            with self._lock:
                individual = index in self._individual_cancelled
            return individual and state == "cancelled"
        finally:
            with self._lock:
                self._dispatch.pop(index, None)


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
