"""Explicit native stopped maintenance interface, not a launch/read grant or CLI."""

from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
import json

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_stopped_site_copy_adapter import (
    RegisteredStoppedSiteWriter, bind_stopped_site_copy_lifecycle,
)
from netconsole.repositories.v2_integer_site_copy_read import (
    TrustedStoppedSiteCopyEnrollment, _manifest, open_verified_stopped_site_copy,
)
from netconsole.repositories.v2_integer_site_copy_source import (
    TrustedStoppedSiteCopySource, _pin_stopped_copy_source,
)
from netconsole.repositories.v2_persistent_catalog import _hex, _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_history_index_upgrade import (
    _selected_tables, _upgrade_history_indexes, read_history_logical_snapshot,
)


@dataclass(frozen=True, slots=True)
class TrustedHistoryIndexMaintenanceApproval:
    """Independent exact write capability; never derived from metadata read permission."""

    reservation: ApprovedV2CollectorReservation
    source: TrustedStoppedSiteCopySource
    backup: TrustedStoppedSiteCopyEnrollment
    static_file_id: str
    history_file_id: str
    kinds: tuple[str, ...]

    def __post_init__(self):
        _selected_tables(self.kinds)
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.source) is not TrustedStoppedSiteCopySource
            or type(self.backup) is not TrustedStoppedSiteCopyEnrollment
            or not _hex(self.static_file_id, 32) or not _hex(self.history_file_id, 32)
        ):
            raise ValueError("independent exact History maintenance and stopped backup approval required")
        enrollment = self.reservation.enrollment
        source = self.source
        if (
            enrollment.primary_site_id is not None or source.approved_additive_marker_sha256 is not None
            or (source.directory, source.site_id, source.source_volume_id,
                source.approved_data_root_file_id, source.approved_guard_file_id) != (
                enrollment.root / str(enrollment.site_id), enrollment.site_id, enrollment.approved_root_volume_id,
                enrollment.approved_root_file_id, self.reservation.guard_file_id,
            )
            or self.backup.site_id != source.site_id
            or self.backup.directory.is_relative_to(enrollment.root) or enrollment.root.is_relative_to(self.backup.directory)
            or len({source.source_file_id, source.approved_data_root_file_id, source.approved_guard_file_id,
                    self.static_file_id, self.history_file_id}) != 5
        ):
            raise ValueError("History maintenance requires distinct approved primary native source and backup")


def upgrade_approved_history_indexes(
    approval: TrustedHistoryIndexMaintenanceApproval, manifest: bytes, owner: RegisteredStoppedSiteWriter,
):
    """Maintain one already-enrolled History after positive stopped-owner evidence.

    Caller must supply real registered writer owner and separate maintenance/
    backup approval; no authority is generated here. Never touch Raw/other
    domain files or restore data. On unconfirmed maintenance keep owner stopped.
    """
    if type(approval) is not TrustedHistoryIndexMaintenanceApproval or owner is None:
        raise PermissionError("History index maintenance needs explicit approval and registered owner")
    entries = _manifest(approval.backup, manifest)
    body = json.loads(manifest)
    if (body["source_volume_id"], body["source_file_id"]) != (approval.source.source_volume_id,
                                                             approval.source.source_file_id):
        raise PermissionError("independent stopped backup does not identify the approved source")
    history_entry, = [entry for entry in entries if entry.parts == ("history.sqlite3",)]
    lifecycle = bind_stopped_site_copy_lifecycle(approval.source, approval.reservation, owner)
    # Backup is independently verified and held read-only before stopping source.
    with open_verified_stopped_site_copy(approval.backup, manifest) as copied:
        backup = read_history_logical_snapshot(copied, approval.kinds)
        with lifecycle.hold_stopped_owner(release_on_error=False) as evidence:
            source = approval.source
            if (evidence.site_id, evidence.source_volume_id, evidence.source_file_id) != (
                source.site_id, source.source_volume_id, source.source_file_id,
            ):
                raise PermissionError("stopped maintenance owner differs from approved source")
            with (
                _reserve_persistent_v2_collector(approval.reservation, approved_static_file_id=approval.static_file_id) as site,
                _pin_stopped_copy_source(source) as root,
                ExitStack() as held,
            ):
                if root.canonical_root != site.directory or (root.volume_id, root.file_id) != (
                    source.source_volume_id, source.source_file_id,
                ):
                    raise PermissionError("History maintenance native source changed")
                path = site.directory / "history.sqlite3"
                handle, identity = root.api.open_checked(
                    path, held, directory=False, read_control=True, pinned_index=True,
                )
                root.acl.check(handle, protected=False)
                if (f"{int(identity.volume):016x}", bytes(identity.file_id).hex()) != (
                    root.volume_id, approval.history_file_id,
                ):
                    raise PermissionError("History maintenance store identity changed")
                _no_live_journals(path)
                length = root.api.snapshot_length(handle, 1 << 50)
                _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))

                def original_matches_backup():
                    root.api.rewind(handle)
                    length = root.api.snapshot_length(handle, history_entry.length)
                    if length != history_entry.length:
                        return False
                    digest = sha256()
                    for chunk in root.api.snapshot_chunks(handle, length):
                        digest.update(chunk)
                    return digest.hexdigest() == history_entry.digest

                return _upgrade_history_indexes(
                    site, path, approval.kinds, backup=backup,
                    require_original_backup_bytes=original_matches_backup,
                )
