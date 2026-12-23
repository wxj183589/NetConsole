"""Independent closed-site metadata read; no collection, Raw or full detail grant."""

from contextlib import ExitStack
from dataclasses import dataclass
import re

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.v2_history_index_scope import HistoryIndexSelection
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_history_index import read_history_index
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
    catalog = IntegerCatalog(site)
    detail = catalog.get_device(
        selection.device_id, after_address_id=selection.address_id - 1 or None, limit=1,
    )
    if (
        detail is None or detail.device.device_id != selection.device_id
        or len(detail.addresses.items) != 1
        or (detail.addresses.items[0].address_id, detail.addresses.items[0].role)
        != (selection.address_id, selection.role)
    ):
        raise PermissionError("selected History address is not registered for this enrolled device and role")
    return read_history_index(site, selection, after=after, limit=limit)
