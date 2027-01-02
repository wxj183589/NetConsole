"""Product owner for one independently approved, already admitted AC observation.

No renderer payload, grant issuance or alternate identity path is accepted. The
Host remains responsible for acquiring and closing the exact endpoint session.
"""

from contextlib import ExitStack, contextmanager

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import AcMeshAnalysisDeferred, AcMeshProjection, AcMeshSlot, read_ac_mesh
from netconsole.application.rail_transit.v2_ac_mesh_host_session import (
    HostAcMeshSshCredential, open_native_ac_mesh_ssh_session,
)
from netconsole.backend.v2_product_fit_ap_credentials import _PendingCollectorCredential
from netconsole.backend.v2_product_ac_mesh_dispatch import (
    HostAcMeshDispatch, AcMeshDispatchBinding, AcMeshDispatchUnconfirmed,
)
from netconsole.core.v2_integer_identity import SourceDeviceKey, decode_id
from netconsole.repositories.v2_persistent_catalog import (
    TrustedV2CatalogEnrollment, _no_live_journals, _rollback_header,
)
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
from netconsole.repositories.v2_persistent_ac_mesh_link import (
    IntegerAcMeshTarget, current_ac_mesh_scope, read_exact_ac_mesh_task,
)
from netconsole.backend.v2_product_mr_mesh_approval import _ProductMeshOwner
from netconsole.storage.v2_catalog_operator_receipt import _hex
from netconsole.storage.v2_host_operator_approval import _hold_product_grant
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root


_FILENAME = "product-ac-mesh-link-approval.json"
_KIND = "netconsole-v2-product-ac-mesh-link-approval"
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
        raise PermissionError("AC Mesh-Link product approval differs from enrolled launch")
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
        raise PermissionError("AC Mesh-Link product approval aliases protected DATA or control identities")
    enrollment = TrustedV2CatalogEnrollment(
        receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
        receipt.root_file_id, receipt.static_snapshot_sha256,
    )
    target = IntegerAcMeshTarget(
        receipt.site_id, SourceDeviceKey(*(decode_id(record[k]) for k in (
            "source_id", "generation_id", "local_device_id",
        ))), decode_id(record["device_id"]), decode_id(record["address_id"]), record["role"],
    )
    slot = AcMeshSlot(
        ApprovedV2CollectorReservation(enrollment, record["guard_file_id"]), target, record["address"],
        *(decode_id(record[k]) for k in ("task_id", "session_id", "sequence")),
        *(record[k] for k in ("static_file_id", "tasks_file_id", "history_file_id", "raw_directory_id",
                              "raw_file_id", "receipt_file_id")),
    )
    return AcMeshDispatchBinding(slot, launch_id)


@contextmanager
def _hold_ac_grant(selection, receipt, launch_id):
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (record, _):
        yield _decode(selection, receipt, record, launch_id)


@contextmanager
def reserve_ac_mesh_scope(slot):
    enrollment = slot.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(
            slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
        ) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("AC Mesh-Link owner DATA root changed")
        history = site.directory / "history.sqlite3"
        handle, identity = root.api.open_checked(
            history, held, directory=False, read_control=True, pinned_index=True,
        )
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != slot.history_file_id:
            raise PermissionError("AC Mesh-Link owner History differs from approval")
        _no_live_journals(history)
        _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))
        yield site


class PendingAcMeshCredential(_PendingCollectorCredential):
    """Private parent supplies one secret to the exact independently held slot."""

    def __init__(self, binding: AcMeshDispatchBinding):
        slot = binding.slot
        target = slot.target
        super().__init__(slot, {
            "launch_id": binding.launch_id, "site_id": str(target.site_id), "device_id": str(target.ac_id),
            "address_id": str(target.address_id), "role": target.role, "address": slot.address,
            "source_id": str(target.source.source_id), "generation_id": str(target.source.generation_id),
            "local_device_id": str(target.source.local_device_id),
        }, HostAcMeshSshCredential)


class ProductAcMeshOwner(_ProductMeshOwner):
    """Exact AC Mesh-Link authority is deliberately distinct from other AC grants."""
    _operation = "AC_MESH_LINK"
    _closed_dispatch_finalizes_task = True
    _raw_domain = "ac_mesh_link"
    _pending_type = PendingAcMeshCredential
    _retained_errors = (AcMeshAnalysisDeferred, AcMeshDispatchUnconfirmed)

    def read_current_observation(self):
        """Only read the observation bound to this active Host grant and completed task."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("AC Mesh-Link owner busy")
        try:
            with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as binding:
                if binding != self._binding:
                    raise PermissionError("AC Mesh-Link grant changed")
                slot = binding.slot
                with self._reserve() as site:
                    _, status = self._read_task(site, slot.target, slot.task_id, slot.session_id)
                    if status.state != "COMPLETED" or status.outcome != "OBSERVED":
                        return status.state, ()
                    item = read_collection_history_task(site, slot.task_id)
                    if item is None or (item.task_id, item.session_id, item.site_id, item.operation, item.source_id, item.generation_id,
                        item.device_id, item.address_id, item.role, item.outcome, item.fact_count,
                        item.raw_file_id, item.receipt_file_id, item.raw_locator) != (
                        slot.task_id, slot.session_id, slot.target.site_id, self._operation,
                        slot.target.source.source_id, slot.target.source.generation_id, slot.target.ac_id, slot.target.address_id, slot.target.role,
                        "OBSERVED", status.fact_count, slot.raw_file_id, slot.receipt_file_id,
                        f"ac_mesh_link/session-{slot.session_id}/{slot.sequence}.raw",
                    ):
                        raise PermissionError("AC Mesh-Link exact History index changed")
                    projection = AcMeshProjection(slot, item.raw_receipt_sha256, item.observed_at_ns)
                rows = read_ac_mesh(projection)
                if len(rows) != status.fact_count:
                    raise ValueError("AC Mesh-Link persisted fact count changed")
                return status.state, rows
        finally:
            self._lock.release()

    @staticmethod
    def _hold_grant(*args):
        return _hold_ac_grant(*args)

    @staticmethod
    def _pin_readback_root(*args, **kwargs):
        return pin_persistent_windows_root(*args, **kwargs)

    @staticmethod
    def _reserve_scope(slot):
        return reserve_ac_mesh_scope(slot)

    @staticmethod
    def _read_task(*args):
        return read_exact_ac_mesh_task(*args)

    @staticmethod
    def _validate_scope(*args, **kwargs):
        return current_ac_mesh_scope(*args, **kwargs)

    @staticmethod
    def _device_id(target):
        return target.ac_id

    @staticmethod
    def _open_session(*args, **kwargs):
        return open_native_ac_mesh_ssh_session(*args, **kwargs)

    @staticmethod
    def _new_dispatch(*args, **kwargs):
        return HostAcMeshDispatch(*args, **kwargs)

    @staticmethod
    def _verify_before_finish(dispatch, outcome):
        count = len(read_ac_mesh(outcome.projection))
        if count != outcome.observations:
            raise ValueError("AC Mesh-Link completed observation count changed")
        return count

    @staticmethod
    def _verify_after_finish(dispatch, outcome):
        dispatch.verify_owner_completed(outcome)


def bind_product_ac_mesh_owner(selection, receipt, launch_id, *, session=None, credential_provider=None, budget, sample):
    """No protected grant or no independent Host session means no collection owner."""
    if session is None and credential_provider is None:
        return None
    try:
        return ProductAcMeshOwner(
            selection, receipt, launch_id, session=session, credential_provider=credential_provider,
            budget=budget, sample=sample,
        )
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
