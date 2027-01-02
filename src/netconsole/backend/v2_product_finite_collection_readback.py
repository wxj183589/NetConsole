"""Exact current-launch readback for one finite Host-owned collection."""

from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import PurePosixPath
from threading import Event

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, CollectionHistoryItem, CollectionTaskStatus,
    read_collection_history_task, read_collection_raw_evidence, read_collection_task,
)

_RAW_LIMIT = 4 * 1024 * 1024
_RECEIPT_LIMIT = 4096
_TERMINAL_STATE = {
    "OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "CANCELLED": "CANCELLED", "FAILED": "FAILED",
    "UNCONFIRMED": "UNCONFIRMED",
}


def pin_collection_indexes(root, site, held: ExitStack, *, forbidden_ids, expected=None) -> tuple[str, str]:
    """Keep exact existing Tasks/History identities across one owner run."""
    if not site.active():
        raise PermissionError("finite collection index lease ended")
    identities = []
    for domain in ("tasks", "history"):
        path = site.directory / (domain + ".sqlite3")
        handle, identity = root.api.open_checked(
            path, held, directory=False, read_control=True, pinned_index=True,
        )
        root.acl.check(handle, protected=False)
        file_id = bytes(identity.file_id).hex()
        if f"{int(identity.volume):016x}" != root.volume_id or file_id in forbidden_ids or file_id in identities:
            raise PermissionError("finite collection index identity changed or aliases its approved scope")
        with site.transaction_guard():
            _no_live_journals(path)
            size = root.api.snapshot_length(handle, 1 << 50)
            # Read the first bounded chunk from the pinned file. Full snapshots
            # require the requested length to match the entire file.
            _rollback_header(next(root.api.snapshot_chunks(handle, size), b""))
            if root.api.snapshot_length(handle, size) != size:
                raise PermissionError("finite collection index changed size during header verification")
            with closing(site._open(domain)):
                pass
        identities.append(file_id)
    result = tuple(identities)
    if expected is not None and result != expected:
        raise PermissionError("finite collection index identity changed after admission")
    return result


@dataclass(frozen=True, slots=True)
class ExactFiniteCollectionReadback:
    admission: CollectionAdmission
    index_ids: tuple[str, str]
    outcome: str
    count: int | None
    receipt_sha256: str
    raw_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    raw_locator: str


@dataclass(frozen=True, slots=True)
class VerifiedFiniteCollectionReadback:
    task: CollectionTaskStatus
    item: CollectionHistoryItem
    payload: bytes


def read_exact_finite_collection(
    root, site, held: ExitStack, *, proof: ExactFiniteCollectionReadback, forbidden_ids,
) -> VerifiedFiniteCollectionReadback:
    """Read only the exact admitted task and independently pinned Raw pair."""
    if (
        type(proof) is not ExactFiniteCollectionReadback or proof.admission.site_id != site.site_id
        or proof.outcome not in _TERMINAL_STATE
        or proof.outcome == "FAILED" and proof.count is not None
    ):
        raise PermissionError("finite collection readback differs from active owner scope")
    admission = proof.admission
    pin_collection_indexes(root, site, held, forbidden_ids=forbidden_ids, expected=proof.index_ids)
    closed = Event()
    held.callback(closed.set)
    view = _ReadOnlySite(site.directory, site.site_id, closed, domains=("tasks", "history"), _transaction_gate=site._transaction_gate)
    try:
        task = read_collection_task(view, admission.task_id)
    except ValueError:
        raise PermissionError("finite collection terminal Tasks and History evidence differs") from None
    item = read_collection_history_task(view, admission.task_id)
    if task is None or item is None or (
        task.task_id, task.session_id, task.operation, task.state, task.outcome, task.fact_count,
        task.raw_receipt_sha256,
    ) != (
        admission.task_id, admission.session_id, admission.operation, _TERMINAL_STATE.get(proof.outcome),
        proof.outcome, proof.count, proof.receipt_sha256,
    ) or (
        item.task_id, item.session_id, item.site_id, item.operation, item.source_id, item.generation_id,
        item.device_id, item.address_id, item.role, item.outcome, item.fact_count,
    ) != (
        admission.task_id, admission.session_id, admission.site_id, admission.operation, admission.source_id,
        admission.generation_id, admission.device_id, admission.address_id, admission.role, proof.outcome, proof.count,
    ) or task.completed_at_ns != item.observed_at_ns or (
        item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator
    ) != (
        proof.receipt_sha256, proof.raw_file_id, proof.receipt_file_id, proof.raw_locator,
    ):
        raise PermissionError("finite collection terminal Tasks and History evidence differs from this owner admission")
    relative = PurePosixPath(proof.raw_locator)
    if relative.is_absolute() or len(relative.parts) != 3 or ".." in relative.parts or "\\" in proof.raw_locator:
        raise ValueError("invalid finite collection Raw locator")
    layer = site.directory / "raw"
    domain, session, filename = relative.parts
    folder = layer / domain / session
    _pin_raw_object(root, layer, held, directory=True)
    _pin_raw_object(root, layer / domain, held, directory=True)
    _, folder_id = _pin_raw_object(root, folder, held, directory=True)
    if folder_id != proof.raw_directory_id:
        raise PermissionError("finite collection Raw directory differs from owner approval")
    raw_path = folder / filename
    raw, raw_id = _pin_raw_object(root, raw_path, held)
    receipt, receipt_id = _pin_raw_object(root, raw_path.with_suffix(".receipt"), held)
    if (raw_id, receipt_id) != (proof.raw_file_id, proof.receipt_file_id):
        raise PermissionError("finite collection Raw files differ from owner approval")
    verified, payload, receipt_bytes = read_collection_raw_evidence(view, admission.task_id)
    if (verified != item or root.api.read_snapshot(raw, root.api.snapshot_length(raw, _RAW_LIMIT)) != payload
            or root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, _RECEIPT_LIMIT)) != receipt_bytes
            or not site.active()):
        raise PermissionError("finite collection Raw readback differs from held native evidence")
    return VerifiedFiniteCollectionReadback(task, item, payload)
