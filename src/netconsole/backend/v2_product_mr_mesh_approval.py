"""Product owner for one independently approved, already admitted MR observation.

No renderer payload, grant issuance or alternate identity path is accepted. The
Host remains responsible for acquiring and closing the exact endpoint session.
"""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager, nullcontext
from threading import Event, Lock
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import ApprovedMrMeshRawSlot
from netconsole.application.rail_transit.v2_mr_mesh_host_session import (
    HostMrMeshSshCredential, open_native_mr_mesh_ssh_session,
)
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend.v2_product_fit_ap_credentials import _PendingCollectorCredential
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, read_exact_finite_collection,
)
from netconsole.backend.v2_product_mr_mesh_dispatch import (
    HostMrMeshDispatch, MrMeshDispatchBinding, MrMeshDispatchUnconfirmed,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import SourceDeviceKey, decode_id, encode_id
from netconsole.repositories.v2_persistent_catalog import (
    TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment, _no_live_journals, _rollback_header,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import (
    IntegerMrMeshTarget, current_mr_mesh_scope, read_exact_mr_mesh_task, start_mr_mesh_dispatch,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex
from netconsole.storage.v2_host_operator_approval import _hold_product_grant
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root


_FILENAME = "product-mr-mesh-link-approval.json"
_KIND = "netconsole-v2-product-mr-mesh-link-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "source_id", "generation_id", "local_device_id", "device_id",
    "address_id", "role", "address", "task_id", "session_id", "sequence", "guard_file_id", "static_file_id",
    "tasks_file_id", "history_file_id", "raw_directory_id", "raw_file_id", "receipt_file_id",
}


def _decode(selection, receipt, record, launch_id):
    if (
        not _hex(launch_id, 32) or record["launch_id"] != launch_id
        or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256
    ):
        raise PermissionError("MR Mesh-Link product approval differs from enrolled launch")
    identities = [
        receipt.root_file_id, record["guard_file_id"], record["static_file_id"], record["tasks_file_id"],
        record["history_file_id"], record["raw_directory_id"], record["raw_file_id"], record["receipt_file_id"],
    ]
    if (
        len(set(identities)) != len(identities)
        or (selection.location.volume_id == receipt.root_volume_id and selection.location.file_id in identities)
        or selection.location.directory.is_relative_to(receipt.root)
        or receipt.root.is_relative_to(selection.location.directory)
    ):
        raise PermissionError("MR Mesh-Link product approval aliases protected DATA or control identities")
    enrollment = TrustedV2CatalogEnrollment(
        receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
        receipt.root_file_id, receipt.static_snapshot_sha256,
    )
    target = IntegerMrMeshTarget(
        receipt.site_id, SourceDeviceKey(*(decode_id(record[k]) for k in (
            "source_id", "generation_id", "local_device_id",
        ))), decode_id(record["device_id"]), decode_id(record["address_id"]), record["role"],
    )
    slot = ApprovedMrMeshRawSlot(
        ApprovedV2CollectorReservation(enrollment, record["guard_file_id"]), target, record["address"],
        *(decode_id(record[k]) for k in ("task_id", "session_id", "sequence")),
        *(record[k] for k in ("static_file_id", "tasks_file_id", "history_file_id", "raw_directory_id",
                              "raw_file_id", "receipt_file_id")),
    )
    return MrMeshDispatchBinding(slot, launch_id)


@contextmanager
def _hold_mr_grant(selection, receipt, launch_id):
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (record, _):
        yield _decode(selection, receipt, record, launch_id)


@contextmanager
def reserve_mr_mesh_scope(slot):
    enrollment = slot.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(
            slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
        ) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("MR Mesh-Link owner DATA root changed")
        history = site.directory / "history.sqlite3"
        handle, identity = root.api.open_checked(
            history, held, directory=False, read_control=True, pinned_index=True,
        )
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != slot.history_file_id:
            raise PermissionError("MR Mesh-Link owner History differs from approval")
        with site.transaction_guard():
            _no_live_journals(history)
            _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))
        yield site


class PendingMrMeshCredential(_PendingCollectorCredential):
    """Private parent supplies one secret to the exact independently held slot."""

    def __init__(self, binding: MrMeshDispatchBinding):
        slot = binding.slot
        target = slot.target
        super().__init__(slot, {
            "launch_id": binding.launch_id, "site_id": str(target.site_id), "device_id": str(target.device_id),
            "address_id": str(target.address_id), "role": target.role, "address": slot.address,
            "source_id": str(target.source.source_id), "generation_id": str(target.source.generation_id),
            "local_device_id": str(target.source.local_device_id),
        }, HostMrMeshSshCredential)


class MeshOwnerLockBusy(RuntimeError):
    """An actual nonblocking native owner lock acquisition failed."""


class _ProductMeshOwner:
    """Shared finite Mesh-Link lifecycle; concrete owners supply independent grants and transports."""

    _closed_dispatch_finalizes_task = False

    def __init__(self, selection, receipt, launch_id, *, session=None,
                 credential_provider=None,
                 budget: ResourceBudget, sample: Callable[[], ResourceSample]):
        if (session is None) == (credential_provider is None) or (
            credential_provider is not None and not callable(credential_provider)
        ):
            raise ValueError("Mesh-Link requires exactly one trusted Host session source")
        if type(budget) is not ResourceBudget or not callable(sample):
            raise ValueError("Mesh-Link owner needs typed resource evidence")
        with self._hold_grant(selection, receipt, launch_id) as binding:
            if session is not None and (
                getattr(session, "host", None) != binding.slot.address
                or not callable(getattr(session, "send_command_timing", None))
            ):
                raise PermissionError("Mesh-Link owner session differs from approved endpoint")
            self._binding = binding
        self._selection, self._receipt = selection, receipt
        self._session, self._credential_provider, self._budget, self._sample = session, credential_provider, budget, sample
        self._stop, self._lock = Event(), Lock()
        self._dispatch = None
        self._used = False
        self._terminal_unconfirmed = False
        self._exit_probe = None
        self._cancelled_unstarted = False
        self._readback: ExactFiniteCollectionReadback | None = None

    @property
    def live_static_enrollment(self):
        slot = self._binding.slot
        return TrustedLiveStaticCatalogEnrollment(slot.reservation.enrollment, slot.static_file_id)

    @property
    def request(self):
        return self._binding.slot.target

    @property
    def last_task_id(self):
        return self._binding.slot.task_id if self._used else None

    def matches(self, enrollment, launch_id):
        return (enrollment, launch_id) == (self.live_static_enrollment.catalog, self._binding.launch_id)

    def request_shutdown(self):
        self._stop.set()
        if type(self._credential_provider) is self._pending_type:
            self._credential_provider.discard()
        dispatch = self._dispatch
        if dispatch is not None:
            dispatch.request_shutdown()

    def accepts_pending_credential(self, binding, pending):
        return (
            binding == self._binding and pending is self._credential_provider
            and not self._used and not self._stop.is_set()
        )

    @property
    def shutdown_drained(self):
        if not self._stop.is_set() or not self._lock.acquire(blocking=False):
            return False
        try:
            if not self._used and not self._cancelled_unstarted:
                # The finite admission was allocated before launch. Closing a
                # never-started owner must record cancellation, not leave a
                # persisted ADMITTED row that can no longer be dispatched.
                slot = self._binding.slot
                try:
                    with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as grant:
                        if grant != self._binding:
                            return False
                        with self._reserve() as site:
                            address, task = self._read_task(site, slot.target, slot.task_id, slot.session_id)
                            if address != slot.address:
                                return False
                            if task.state == "ADMITTED":
                                finish_collection_task(
                                    site, self._admission(), outcome="CANCELLED", error_code="owner_stopped_before_dispatch",
                                )
                            elif task.state not in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"}:
                                return False
                    self._cancelled_unstarted = True
                except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
                    return False
            return not self._terminal_unconfirmed and (self._dispatch is None or self._dispatch.shutdown_drained)
        finally:
            self._lock.release()

    @property
    def unattended_state(self):
        if not self._lock.acquire(blocking=False):
            return "BUSY"
        try:
            if self._terminal_unconfirmed:
                return "DRAIN_UNCONFIRMED"
            if self._cancelled_unstarted:
                return "STOPPED"
            return "ATTEMPTED" if self._used else "NOT_STARTED"
        finally:
            self._lock.release()

    def task_snapshot(self, *, report_lock_contention=False) -> dict:
        """Exact persisted task; optional private distinction for busy native cycle proof."""
        slot = self._binding.slot
        snapshot = {"session_id": encode_id(slot.session_id), "status": "UNAVAILABLE", "tasks": []}
        if not self._lock.acquire(blocking=False):
            if report_lock_contention:snapshot["status"]="LOCK_BUSY"
            return snapshot
        try:
            with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as grant:
                if grant != self._binding:
                    return snapshot
                with self._reserve() as site:
                    address, task = self._read_task(site, slot.target, slot.task_id, slot.session_id)
                    if address != slot.address or task.state not in {
                        "ADMITTED", "DISPATCH_CLAIMED", "RUNNING", "COMPLETED", "RAW_ONLY",
                        "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED",
                    }:
                        return snapshot
            snapshot.update(status="READ", tasks=[{
                "task_id": encode_id(task.task_id), "session_id": encode_id(task.session_id),
                "operation": task.operation, "state": task.state, "outcome": task.outcome,
                "fact_count": task.fact_count,
            }])
            return snapshot
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            return snapshot
        finally:
            self._lock.release()

    def _revalidate(self):
        try:
            with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as current:
                return current
        except (OSError, RuntimeError, TypeError, ValueError):
            return None

    def _reserve(self):
        return self._reserve_scope(self._binding.slot)

    def _admission(self) -> CollectionAdmission:
        slot = self._binding.slot
        key = slot.target.source
        return CollectionAdmission(
            slot.target.site_id, slot.task_id, slot.session_id, self._operation,
            key.source_id, key.generation_id, self._device_id(slot.target), slot.target.address_id, slot.target.role,
        )

    @staticmethod
    def _pin_readback_root(path):
        return pin_persistent_windows_root(path)

    def _remember_terminal_readback(self, admission, *, outcome, count, receipt_sha256):
        slot = self._binding.slot
        # These index identities were independently approved before the
        # task was admitted and re-held by the owner during terminal commit.
        self._readback = ExactFiniteCollectionReadback(
            admission, (slot.tasks_file_id, slot.history_file_id), outcome, count,
            receipt_sha256, slot.directory_id, slot.raw_file_id, slot.receipt_file_id,
            f"{self._raw_domain}/session-{slot.session_id}/{slot.sequence}.raw",
        )

    def _retain_closed_terminal(self, projection, publish_error, index_error):
        """Only the ordinary MR runtime may retain a closed index retry."""

    def _retain_unconfirmed_close(self, projection, index_error):
        """A runtime owner can retain failed close indexing with its exact exit probe."""

    def _retain_closed_capture_failure(self, outcome, error_code, index_error):
        """A runtime owner can retry indexing after an already-closed capture failed."""

    def _index_unconfirmed_close(self, site, admission, projection):
        raw_fields = {}
        if projection is not None:
            slot = self._binding.slot
            raw_fields = {
                "raw_receipt_sha256": projection.receipt_sha256,
                "raw_file_id": slot.raw_file_id,
                "receipt_file_id": slot.receipt_file_id,
                "raw_locator": f"{self._raw_domain}/session-{slot.session_id}/{slot.sequence}.raw",
                "observed_at_ns": projection.received_ns,
            }
        finish_collection_task(
            site, admission, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED", **raw_fields,
        )
        if projection is not None:
            self._remember_terminal_readback(
                admission, outcome="FAILED", count=None, receipt_sha256=projection.receipt_sha256,
            )

    def _start_dispatch(self, site, admission):
        transition_collection_task(site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        self._used = True
        self._terminal_unconfirmed = True
        transition_collection_task(site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")

    def read_collection_evidence(self, task_id: int):
        if not self._lock.acquire(blocking=False):
            raise MeshOwnerLockBusy("Mesh-Link owner has not drained")
        try:
            proof = self._readback
            if (
                proof is None or proof.admission.task_id != task_id
                or self._terminal_unconfirmed
            ):
                raise PermissionError("Mesh-Link readback requires exact current owner result")
            with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as grant:
                if grant != self._binding:
                    raise PermissionError("Mesh-Link readback grant changed")
                slot = grant.slot
                enrollment = slot.reservation.enrollment
                with (
                    self._reserve() as site,
                    self._pin_readback_root(enrollment.root) as root,
                    ExitStack() as held,
                ):
                    if (root.volume_id, root.file_id) != (
                        enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
                    ):
                        raise PermissionError("Mesh-Link readback DATA root changed")
                    return read_exact_finite_collection(
                        root, site, held, proof=proof, forbidden_ids=(
                            enrollment.approved_root_file_id, slot.reservation.guard_file_id,
                            slot.static_file_id, slot.directory_id, slot.raw_file_id, slot.receipt_file_id,
                        ),
                    )
        finally:
            self._lock.release()

    def run(self, *, dispatch_id: str | None = None) -> dict:
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Mesh-Link product owner already running")
        try:
            if self._used or self._stop.is_set():
                raise PermissionError("Mesh-Link product owner already attempted or stopping")
            if type(self._credential_provider) is self._pending_type and not self._credential_provider.authorized(dispatch_id):
                raise PermissionError("Mesh-Link requires exact private credential dispatch")
            with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as current:
                if current != self._binding:
                    raise PermissionError("Mesh-Link product approval changed")
                slot = current.slot
                admission = self._admission()
                with self._reserve() as site:
                    address, _ = self._validate_scope(
                        site, slot.target, slot.task_id, slot.session_id, preclaim=True,
                    )
                    if address != slot.address or self._stop.is_set():
                        raise PermissionError("Mesh-Link approved scope changed or stopped")
                    self._start_dispatch(site, admission)
                projection = None
                native_closed = False
                capture_error = None
                try:
                    session_context = nullcontext(self._session) if self._session is not None else (
                        self._open_session(
                            slot, credential_provider=self._credential_provider, budget=self._budget,
                            sample=self._sample, stop=self._stop,
                        )
                    )
                    with session_context as session:
                        dispatch = self._new_dispatch(
                            current, session=session, revalidate=self._revalidate, budget=self._budget, sample=self._sample,
                        )
                        self._dispatch = dispatch
                        if self._stop.is_set():
                            dispatch.request_shutdown()
                        try:
                            projection = dispatch.run(capture_only=True)
                        except Exception as exc:
                            capture_error = exc
                            raise
                    native_closed = self._session is None
                    outcome = dispatch.complete_captured(projection)
                except HostFitApSshCloseUnconfirmed as exc:
                    self._exit_probe = exc.take_exit_probe()
                    try:
                        with self._reserve() as site:
                            self._index_unconfirmed_close(site, admission, projection)
                    except DatabaseError as index_error:
                        self._retain_unconfirmed_close(projection, index_error)
                        raise
                    raise
                except self._retained_errors as exc:
                    # A publication/analysis failure cannot erase captured Raw.
                    # Do not overwrite earlier OBSERVED evidence if publication partly completed.
                    try:
                        with self._reserve() as site:
                            finish_collection_task(
                                site, admission, outcome="RAW_ONLY",
                                raw_receipt_sha256=exc.projection.receipt_sha256, raw_file_id=slot.raw_file_id,
                                receipt_file_id=slot.receipt_file_id,
                                raw_locator=f"{self._raw_domain}/session-{slot.session_id}/{slot.sequence}.raw",
                                error_code=type(exc).__name__, observed_at_ns=exc.projection.received_ns,
                            )
                    except DatabaseError as index_error:
                        if native_closed and projection is not None and exc.projection is projection:
                            self._retain_closed_terminal(projection, exc, index_error)
                        raise
                    self._remember_terminal_readback(
                        admission, outcome="RAW_ONLY", count=None,
                        receipt_sha256=exc.projection.receipt_sha256,
                    )
                    self._terminal_unconfirmed = False
                    return {
                        "status": "raw_only", "task_id": encode_id(slot.task_id),
                        "session_id": encode_id(slot.session_id), "count": None,
                        "raw_receipt_sha256": exc.projection.receipt_sha256,
                    }
                except BaseException as exc:
                    failure_outcome = "CANCELLED" if self._stop.is_set() else "FAILED"
                    error_code = type(exc).__name__
                    try:
                        with self._reserve() as site:
                            finish_collection_task(site, admission, outcome=failure_outcome, error_code=error_code)
                    except DatabaseError as index_error:
                        # The same capture exception passed through the native context's close.
                        # A different close exception or an injected session proves no exit.
                        if exc is capture_error and self._session is None:
                            self._retain_closed_capture_failure(failure_outcome, error_code, index_error)
                        raise
                    self._terminal_unconfirmed = False
                    raise
                # Verify actual committed observations rather than a successful send-only acknowledgement.
                count = self._verify_before_finish(dispatch, outcome)
                if not self._closed_dispatch_finalizes_task:
                    with self._reserve() as site:
                        finish_collection_task(
                            site, admission, outcome="OBSERVED", fact_count=count,
                            raw_receipt_sha256=outcome.projection.receipt_sha256, raw_file_id=slot.raw_file_id,
                            receipt_file_id=slot.receipt_file_id,
                            raw_locator=f"{self._raw_domain}/session-{slot.session_id}/{slot.sequence}.raw",
                            observed_at_ns=outcome.projection.received_ns,
                        )
                self._verify_after_finish(dispatch, outcome)
                self._remember_terminal_readback(
                    admission, outcome="OBSERVED", count=count,
                    receipt_sha256=outcome.projection.receipt_sha256,
                )
                self._terminal_unconfirmed = False
                return {
                    "status": "observed", "task_id": encode_id(slot.task_id), "session_id": encode_id(slot.session_id),
                    "count": count, "raw_receipt_sha256": outcome.projection.receipt_sha256,
                }
        finally:
            self._lock.release()



class ProductMrMeshOwner(_ProductMeshOwner):
    """One finite exact MR command from its own independent protected grant."""
    _operation = "MR_MESH_LINK"
    _closed_dispatch_finalizes_task = True
    _raw_domain = "mr_mesh_link"
    _pending_type = PendingMrMeshCredential
    _retained_errors = (MrMeshDispatchUnconfirmed,)

    def _start_dispatch(self, site, admission):
        start_mr_mesh_dispatch(site, admission)
        self._used = True
        self._terminal_unconfirmed = True

    @staticmethod
    def _hold_grant(*args):
        return _hold_mr_grant(*args)

    @staticmethod
    def _reserve_scope(slot):
        return reserve_mr_mesh_scope(slot)

    @staticmethod
    def _read_task(*args):
        return read_exact_mr_mesh_task(*args)

    @staticmethod
    def _validate_scope(*args, **kwargs):
        return current_mr_mesh_scope(*args, **kwargs)

    @staticmethod
    def _device_id(target):
        return target.device_id

    @staticmethod
    def _open_session(*args, **kwargs):
        return open_native_mr_mesh_ssh_session(*args, **kwargs)

    @staticmethod
    def _new_dispatch(*args, **kwargs):
        return HostMrMeshDispatch(*args, **kwargs)

    @staticmethod
    def _verify_before_finish(dispatch, outcome):
        return dispatch.verify_owner_completed(outcome)

    @staticmethod
    def _verify_after_finish(dispatch, outcome):
        # The MR dispatcher independent readback already proved its rows above.
        pass


def bind_product_mr_mesh_owner(selection, receipt, launch_id, *, session=None, credential_provider=None, budget, sample):
    """No protected grant or no independent Host session means no collection owner."""
    if session is None and credential_provider is None:
        return None
    try:
        return ProductMrMeshOwner(
            selection, receipt, launch_id, session=session, credential_provider=credential_provider,
            budget=budget, sample=sample,
        )
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
