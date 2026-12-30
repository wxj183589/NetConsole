"""Independent closed-site metadata read; no collection, Raw or full detail grant."""

from contextlib import ExitStack, closing
from dataclasses import dataclass
from hashlib import sha256
from types import SimpleNamespace
import re

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.v2_history_index_scope import HistoryIndexSelection
from netconsole.application.rail_transit.v2_persistent_heartbeat import (
    FPING_OUTPUT_LIMIT, _RECEIPT_LIMIT, _project, _receipt,
)
from netconsole.repositories.v2_persistent_collection_tasks import read_completed_heartbeat_raw_binding, read_imported_heartbeat_binding
from netconsole.repositories.v2_persistent_heartbeat_facts import read_committed_heartbeat_fact
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_history_index import read_history_index
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter, management_address_has_role
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root


@dataclass(frozen=True, slots=True)
class TrustedHistoryIndexApproval:
    reservation: ApprovedV2CollectorReservation
    audience_launch_id: str
    static_file_id: str
    history_file_id: str
    selection: HistoryIndexSelection

    def __post_init__(self):
        if type(self.reservation) is not ApprovedV2CollectorReservation or type(self.selection) is not HistoryIndexSelection:
            raise ValueError("independent History metadata approval required")
        enrollment = self.reservation.enrollment
        values = (self.audience_launch_id, self.static_file_id, self.history_file_id)
        if (
            enrollment.primary_site_id is not None
            or any(type(value) is not str or re.fullmatch("[a-f0-9]{32}", value) is None for value in values)
            or len({enrollment.approved_root_file_id, self.reservation.guard_file_id,
                    self.static_file_id, self.history_file_id}) != 4
        ):
            raise ValueError("exact primary History metadata and independent native identities required")


def read_closed_history_index(approval, selection, *, after=None, limit=32):
    if type(approval) is not TrustedHistoryIndexApproval or type(selection) is not HistoryIndexSelection:
        raise PermissionError("independent History metadata approval required")
    if not approval.selection.contains(selection):
        raise PermissionError("requested History metadata is outside approved scope")
    enrollment = approval.reservation.enrollment
    # Same native guard/rollback file contract as existing cold reads. This
    # consumes no execution authority and never opens Raw or a writer.
    with (
        _reserve_persistent_v2_collector(approval.reservation, approved_static_file_id=approval.static_file_id) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("History metadata root differs from operator approval")
        path = site.directory / "history.sqlite3"
        handle, identity = _pin_raw_object(root, path, held)
        if identity != approval.history_file_id:
            raise PermissionError("History metadata store differs from operator approval")
        _no_live_journals(path)
        length = root.api.snapshot_length(handle, 1 << 50)
        _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
        return read_history_index(site, selection, after=after, limit=limit)


def read_enrolled_history_index(site, selection, *, after=None, limit=32):
    """Bounded History metadata inside the trusted runtime's native held read lease.

    Resolve the selected role/address against the same pinned Static store.
    Retired device identities remain valid for historical lookup; this read
    never grants a collection, Raw access, or modification.
    """
    if type(selection) is not HistoryIndexSelection:
        raise ValueError("exact typed History selection required")
    if not site.active() or not {"static", "history"}.issubset(site.domains):
        raise PermissionError("enrolled History requires pinned Static and History domains")
    _require_enrolled_history_target(site, selection.device_id, selection.address_id, selection.role)
    return read_history_index(site, selection, after=after, limit=limit)


def _require_enrolled_history_target(site, device_id, address_id, role, *, current_only=False):
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        active = active_management_address_filter(db) if current_only else ""
        found = db.execute(
            "SELECT role FROM management_addresses a WHERE a.device_id=? AND a.address_id=?" + active,
            (device_id, address_id),
        ).fetchone()
        if found is None or (found[0] != role if current_only else not management_address_has_role(db, address_id, found[0], role)):
            raise PermissionError("selected History address is not registered for this enrolled device and role")


def read_enrolled_heartbeat_fact(site, root, held, *, run_id, sequence, source_id, generation_id,
                                 device_id, address_id, role, received_utc, include_raw=False, include_origin=False,
                                 include_origin_slot=False):
    """Reconcile persisted Fact, terminal Tasks and native immutable Raw pair."""
    if not site.active() or not {"static", "tasks", "history"}.issubset(site.domains):
        raise PermissionError("enrolled Heartbeat replay requires pinned Static/Tasks/History")
    # Exact committed row lookup establishes selection; independently verify
    # the native Raw pair and its terminal Tasks binding below.
    row = read_committed_heartbeat_fact(
        site, run_id=run_id, sequence=sequence, source_id=source_id, generation_id=generation_id,
        device_id=device_id, address_id=address_id, role=role, received_utc=received_utc,
    )
    _require_enrolled_history_target(site, device_id, address_id, role)
    selection = dict(run_id=run_id,sequence=sequence,source_id=source_id,generation_id=generation_id,
                     device_id=device_id,address_id=address_id,role=role,receipt_sha256=row[-1])
    imported = read_imported_heartbeat_binding(site,**selection)
    if imported is not None:
        from netconsole.application.rail_transit.v2_machine_transfer import verify_imported_heartbeat_evidence
        payload,body,origin_slot = verify_imported_heartbeat_evidence(site,root,held,imported,row)
        result = (row,imported,payload,body) if include_raw else row
        if include_origin_slot:
            return result,"MACHINE_RETURN",origin_slot
        return (result,"MACHINE_RETURN") if include_origin else result
    bound = read_completed_heartbeat_raw_binding(
        site, run_id=run_id, sequence=sequence, source_id=source_id, generation_id=generation_id,
        device_id=device_id, address_id=address_id, role=role, receipt_sha256=row[-1],
    )
    # The runtime holds the independently pinned Raw layer. Do not trust a
    # request path or infer a new Raw pair; verify the recorded native IDs.
    capture = site.directory / "raw" / "heartbeat"
    folder = capture / f"run-{run_id}"
    _pin_raw_object(root, capture, held, directory=True)
    _pin_raw_object(root, folder, held, directory=True)
    raw, raw_id = _pin_raw_object(root, folder / f"{sequence}.raw", held)
    receipt, receipt_id = _pin_raw_object(root, folder / f"{sequence}.receipt", held)
    if (raw_id, receipt_id) != (bound.raw_file_id, bound.receipt_file_id):
        raise PermissionError("Heartbeat Raw pair native IDs changed")
    payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, FPING_OUTPUT_LIMIT))
    body = root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, _RECEIPT_LIMIT))
    projection_scope = SimpleNamespace(scope=lambda: row[:9], target=row[8])
    canonical, seal = _receipt(projection_scope, payload, row[9], row[13])
    if canonical != body or sha256(body).hexdigest() != bound.raw_receipt_sha256:
        raise ValueError("Heartbeat persisted Raw/receipt digest differs")
    if _project(projection_scope, payload, row[9], row[13], seal) != row or not site.active():
        raise ValueError("Heartbeat persisted Fact differs from exact Raw projection")
    result = (row, bound, payload, body) if include_raw else row
    if include_origin_slot:
        return result,"NATIVE_CAPTURE",None
    return (result,"NATIVE_CAPTURE") if include_origin else result
