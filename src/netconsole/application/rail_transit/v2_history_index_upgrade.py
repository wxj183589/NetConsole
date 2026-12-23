"""Explicit native stopped maintenance interface, not a launch/read grant or CLI."""

from contextlib import ExitStack, contextmanager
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
    TrustedStoppedSiteCopyEnrollment, _check_children, _file_fingerprint, _manifest, _pin_entry, open_verified_stopped_site_copy,
)
from netconsole.repositories.v2_integer_site_copy_source import (
    TrustedStoppedSiteCopySource, _pin_stopped_copy_source,
)
from netconsole.repositories.v2_persistent_catalog import _hex, _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_history_index_upgrade import (
    _add_mr_mesh_history, _selected_tables, _upgrade_history_indexes, read_history_logical_snapshot,
    read_mr_mesh_maintenance_snapshot, _add_quick_ping_proof_history, read_quick_ping_proof_maintenance_snapshot,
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
        _require_maintenance_scope(self)


@dataclass(frozen=True, slots=True)
class TrustedMrMeshHistoryMaintenanceApproval:
    """Independent MR-only additive capability; index approval grants no DDL here."""

    reservation: ApprovedV2CollectorReservation
    source: TrustedStoppedSiteCopySource
    backup: TrustedStoppedSiteCopyEnrollment
    static_file_id: str
    history_file_id: str
    capability: str

    def __post_init__(self):
        if type(self.capability) is not str or self.capability != "MR_MESH_LINK_HISTORY_V1":
            raise ValueError("explicit MR-only History maintenance capability required")
        _require_maintenance_scope(self)



@dataclass(frozen=True, slots=True)
class TrustedQuickPingProofMaintenanceApproval:
    """Explicit empty proof-table upgrade; never backfill historical evidence."""
    reservation: ApprovedV2CollectorReservation
    source: TrustedStoppedSiteCopySource
    backup: TrustedStoppedSiteCopyEnrollment
    static_file_id: str
    history_file_id: str
    capability: str

    def __post_init__(self):
        if self.capability != "QUICK_PING_COMPLETION_PROOF_V1":
            raise ValueError("exact Quick Ping completion proof maintenance capability required")
        _require_maintenance_scope(self)


def _require_maintenance_scope(self):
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
    with _hold_history_maintenance(approval, manifest, owner,
                                   lambda copied: read_history_logical_snapshot(copied, approval.kinds)) as held:
        site, path, backup, original_matches_backup = held
        return _upgrade_history_indexes(
            site, path, approval.kinds, backup=backup, require_original_backup_bytes=original_matches_backup,
        )


def upgrade_approved_mr_mesh_history(
    approval: TrustedMrMeshHistoryMaintenanceApproval, manifest: bytes, owner: RegisteredStoppedSiteWriter,
):
    """Add just the empty MR History table to one approved stopped V2 site.

    This internal capability requires separate independent Host maintenance
    approval. It never derives authority from an index grant, starts a task,
    upgrades on startup or creates/repairs other stores.
    """
    if type(approval) is not TrustedMrMeshHistoryMaintenanceApproval or owner is None:
        raise PermissionError("MR Mesh-Link History needs the independent MR-only maintenance approval")
    with _hold_history_maintenance(approval, manifest, owner, read_mr_mesh_maintenance_snapshot,
                                   verify_source_raw=True) as held:
        site, path, backup, original_matches_backup = held
        return _add_mr_mesh_history(
            site, path, backup=backup, require_original_backup_bytes=original_matches_backup,
        )



def upgrade_approved_quick_ping_proof_history(
    approval: TrustedQuickPingProofMaintenanceApproval, manifest: bytes, owner: RegisteredStoppedSiteWriter,
):
    if type(approval) is not TrustedQuickPingProofMaintenanceApproval or owner is None:
        raise PermissionError("Quick Ping completion proof needs independent stopped maintenance approval")
    with _hold_history_maintenance(approval, manifest, owner, read_quick_ping_proof_maintenance_snapshot) as held:
        site, path, backup, original_matches_backup = held
        return _add_quick_ping_proof_history(
            site, path, backup=backup, require_original_backup_bytes=original_matches_backup,
        )


def _verify_source_raw(root, entries):
    """Hold and compare the exact source Raw tree against the verified backup.

    Existing native copy pins deny write/delete while maintenance is in scope.
    Files are hashed once; only History receives a writer handle.
    """
    parents = {}
    for entry in entries:
        if entry.parts[0] != "raw":
            continue
        if len(entry.parts) > 1:
            parents.setdefault(entry.parts[:-1], set()).add(entry.parts[-1])
        if entry.is_directory:
            parents.setdefault(entry.parts, set())
        handle, _ = _pin_entry(root, entry.parts, directory=entry.is_directory)
        if not entry.is_directory:
            length, digest, _ = _file_fingerprint(root, handle, entry.length)
            if (length, digest) != (entry.length, entry.digest):
                raise ValueError("source Raw evidence differs from independently verified backup")
    for parts, children in parents.items():
        _check_children(root.canonical_root, parts, children)
    return parents


@contextmanager
def _hold_history_maintenance(approval, manifest, owner, read_backup, *, verify_source_raw=False):
    entries = _manifest(approval.backup, manifest)
    body = json.loads(manifest)
    if (body["source_volume_id"], body["source_file_id"]) != (approval.source.source_volume_id,
                                                             approval.source.source_file_id):
        raise PermissionError("independent stopped backup does not identify the approved source")
    history_entry, = [entry for entry in entries if entry.parts == ("history.sqlite3",)]
    lifecycle = bind_stopped_site_copy_lifecycle(approval.source, approval.reservation, owner)
    with open_verified_stopped_site_copy(approval.backup, manifest) as copied:
        backup = read_backup(copied)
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
                raw_parents = _verify_source_raw(root, entries) if verify_source_raw else {}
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

                yield site, path, backup, original_matches_backup
                # All approved Raw file handles remain pinned; make a final
                # inventory check without re-reading large Raw payloads.
                for parts, children in raw_parents.items():
                    _check_children(root.canonical_root, parts, children)
