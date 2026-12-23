"""Explicit stopped-owner upgrade of the two CONFIG_SNAPSHOT native stores."""
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
import json

from netconsole.application.rail_transit.v2_history_index_upgrade import _require_maintenance_scope
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_stopped_site_copy_adapter import (
    RegisteredStoppedSiteWriter, bind_stopped_site_copy_lifecycle,
)
from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema
from netconsole.repositories.v2_integer_site_copy_read import (
    TrustedStoppedSiteCopyEnrollment, _manifest, open_verified_stopped_site_copy,
)
from netconsole.repositories.v2_integer_site_copy_source import TrustedStoppedSiteCopySource, _pin_stopped_copy_source
from netconsole.repositories.v2_persistent_catalog import _hex, _rollback_header, _no_live_journals


@dataclass(frozen=True, slots=True)
class TrustedConfigSnapshotSchemaApproval:
    reservation: ApprovedV2CollectorReservation
    source: TrustedStoppedSiteCopySource
    backup: TrustedStoppedSiteCopyEnrollment
    static_file_id: str
    history_file_id: str
    tasks_file_id: str
    capability: str

    def __post_init__(self):
        _require_maintenance_scope(self)
        if (self.capability != "CONFIG_SNAPSHOT_SCHEMA_V1"
                or not _hex(self.tasks_file_id, 32)
                or self.tasks_file_id in {self.static_file_id, self.history_file_id, self.source.source_file_id,
                                         self.source.approved_data_root_file_id, self.source.approved_guard_file_id}):
            raise PermissionError("independent exact CONFIG_SNAPSHOT Tasks and History maintenance required")


def upgrade_approved_config_snapshot_schema(approval, manifest: bytes, owner: RegisteredStoppedSiteWriter):
    """Native writer exclusion, independently verified full stopped-copy backup.

    No startup invocation; an unconfirmed attempt must leave the registered
    owner stopped, and backup/source identities intact for operator recovery.
    """
    if type(approval) is not TrustedConfigSnapshotSchemaApproval or owner is None:
        raise PermissionError("configuration schema maintenance requires independent approval")
    entries = _manifest(approval.backup, manifest)
    body = json.loads(manifest)
    source = approval.source
    if (body["source_volume_id"], body["source_file_id"]) != (source.source_volume_id, source.source_file_id):
        raise PermissionError("configuration backup does not bind the exact stopped site")
    files = {"tasks.sqlite3": approval.tasks_file_id, "history.sqlite3": approval.history_file_id}
    expected = {entry.parts[0]: entry for entry in entries if len(entry.parts) == 1 and entry.parts[0] in files}
    if set(expected) != set(files):
        raise PermissionError("configuration source backup is incomplete")
    lifecycle = bind_stopped_site_copy_lifecycle(source, approval.reservation, owner)
    with open_verified_stopped_site_copy(approval.backup, manifest) as copied:
        with lifecycle.hold_stopped_owner(release_on_error=False) as evidence:
            if (evidence.site_id, evidence.source_volume_id, evidence.source_file_id) != (
                source.site_id, source.source_volume_id, source.source_file_id,
            ):
                raise PermissionError("configuration maintenance owner differs from approved source")
            with (_reserve_persistent_v2_collector(approval.reservation, approved_static_file_id=approval.static_file_id) as site,
                  _pin_stopped_copy_source(source) as root, ExitStack() as held):
                if root.canonical_root != site.directory or (root.volume_id, root.file_id) != (
                        source.source_volume_id, source.source_file_id):
                    raise PermissionError("configuration maintenance source changed")
                for name, file_id in files.items():
                    path = site.directory / name
                    handle, identity = root.api.open_checked(path, held, directory=False, read_control=True, pinned_index=True)
                    root.acl.check(handle, protected=False)
                    if (f"{int(identity.volume):016x}", bytes(identity.file_id).hex()) != (root.volume_id, file_id):
                        raise PermissionError("configuration maintenance SQLite identity changed")
                    _no_live_journals(path)
                    length = root.api.snapshot_length(handle, expected[name].length)
                    _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
                    root.api.rewind(handle)
                    digest = sha256()
                    for chunk in root.api.snapshot_chunks(handle, length):
                        digest.update(chunk)
                    if (length, digest.hexdigest()) != (expected[name].length, expected[name].digest):
                        raise ValueError("configuration source differs from verified stopped copy")
                return upgrade_stopped_config_schema(
                    site, backup_root=copied.directory,
                    recheck_stopped=lambda: site.active() and copied.active(),
                )
