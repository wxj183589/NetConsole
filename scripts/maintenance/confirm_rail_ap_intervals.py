"""Confirm exact formal intervals for existing AP design associations."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from itertools import zip_longest
from pathlib import Path
from types import SimpleNamespace

from netconsole.application.rail_transit.ap_design_application_service import RailApDesignApplicationService
from netconsole.application.rail_transit.infrastructure_application_service import RailInfrastructureApplicationService
from netconsole.backend.api.rail_ap_design_router import _change_station_associations
from netconsole.core.paths import PathResolver
from netconsole.core.test_storage import probe_cleanup_entry, safe_path
from netconsole.models.api.rail_ap_design import DesignAssociationRequest
from netconsole.services.rail_transit.ap_design_interval_labels import DesignIntervalLabels
from netconsole.services.rail_transit.base_data_query_service import RailTransitBaseDataQueryService
from netconsole.services.rail_transit.base_data_write_guard import BaseDataWriteGuard
from netconsole.services.rail_transit.trackside_ap_business_query_service import TracksideApBusinessQueryService
from netconsole.services.site_storage import _atomic_json
from scripts.maintenance.preview_rail_node_alias_recovery import readonly
from scripts.maintenance.restore_single_site import sqlite_check


def requests_for_confirmation(points, labels, identities, station_uid):
    result, observed = [], []
    for identity in identities:
        matches = [item for item in points if item.association and item.association.ap_uuid == identity]
        if len(matches) != 1:
            raise ValueError(f"Expected one published association for {identity}")
        item = matches[0]
        section = labels.published_formal_section(item)
        if section is None or item.owner_station_uid != station_uid:
            raise ValueError(f"Expected one formal section in the specified station for {identity}")
        if item.confirmed_formal_interval_uid not in ("", section.interval_uid):
            raise ValueError(f"Existing confirmation requires an explicit interval migration for {identity}")
        observed.append(dict(ap_uuid=identity, association_id=item.association.id,
                             version_id=item.version_id, point_id=item.point["id"],
                             interval_uid=section.interval_uid))
        if item.confirmed_formal_interval_uid == section.interval_uid and not item.association.review_required:
            continue
        result.append((identity, DesignAssociationRequest(
            action="replace", explicit_confirmation=True, station_uid=station_uid,
            point_id=item.point["id"], expected_association_id=item.association.id,
            expected_published_version_id=item.version_id,
            reason="核验同站已发布设计与唯一正式区间",
        )))
    return result, observed


def versions(database):
    with closing(readonly(database)) as connection:
        return connection.execute("SELECT * FROM rail_ap_design_version ORDER BY id").fetchall()


def run(args):
    if not args.ap or len(set(args.ap)) != len(args.ap):
        raise ValueError("Specify distinct AP IDs")
    root = safe_path(args.root)
    paths = PathResolver(data_root=root)
    database = safe_path(paths.site_db_path(args.site_id))
    if args.apply:
        probe_cleanup_entry(database)
    design_before = versions(database)
    query = RailTransitBaseDataQueryService(paths)
    infrastructure = RailInfrastructureApplicationService(query, TracksideApBusinessQueryService(paths))
    design = RailApDesignApplicationService(paths, guard=BaseDataWriteGuard(paths, feature_enabled=True))
    state = SimpleNamespace(rail_ap_design_application_service=design,
                            rail_infrastructure_application_service=infrastructure)
    request = SimpleNamespace(app=SimpleNamespace(state=state))

    def plan():
        return requests_for_confirmation(
            design.published_points(args.site_id, args.station_uid).items,
            DesignIntervalLabels(infrastructure.infrastructure(args.site_id).nodes),
            args.ap, args.station_uid,
        )

    changes, observed = plan()
    token = hashlib.sha256(json.dumps(observed, sort_keys=True).encode()).hexdigest()
    result = {"preview_sha256": token, "associations": observed, "pending": len(changes)}
    if not args.apply or not changes:
        return result
    if not args.app_stopped or token != args.expect or args.backup is None:
        raise ValueError("Apply requires a stopped application, preview digest and a new backup")
    station = infrastructure.station_workspace(args.site_id, args.station_uid)
    authorized = {
        ap.ap_uuid for ap in station.aps if ap.ap_uuid and ap.recognition_status == "identified"
        and ap.physical_station_uid == args.station_uid and ap.station_affiliation_status == "confirmed"
    }
    missing = sorted(set(args.ap) - authorized)
    if missing:
        raise ValueError(f"Station workspace has no exact confirmed LLDP evidence for {missing}")
    design.guard.authorize_apply(args.site_id, explicit_confirmation=True)
    backup = safe_path(args.backup)
    workspace = Path(__file__).resolve().parents[3]
    if not backup.is_relative_to(workspace / "test-data" / "NetConsole") or backup.is_relative_to(root):
        raise ValueError("Backup must be in Workspace test-data outside the target root")
    receipt = safe_path(backup.with_suffix(".rollback.json"))
    if receipt == backup or receipt.exists():
        raise ValueError("Backup requires a distinct, new rollback receipt path")
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.touch(exist_ok=False)
    with closing(readonly(database)) as source, closing(sqlite3.connect(backup)) as saved:
        source.backup(saved)
    sqlite_check(backup)
    with closing(readonly(database)) as source, closing(readonly(backup)) as saved, closing(sqlite3.connect(":memory:")) as restored:
        saved.backup(restored)
        if any(a != b for a, b in zip_longest(source.iterdump(), restored.iterdump())):
            raise ValueError("Backup restore differs from source")
    with backup.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    evidence = {"status": "BACKUP_VERIFIED", "database": str(database), "backup": str(backup),
                "backup_sha256": digest, "preview_sha256": token}
    _atomic_json(receipt, evidence)
    try:
        _change_station_associations(request, args.site_id, args.station_uid, changes)
        pending, confirmed = plan()
        if pending or versions(database) != design_before:
            raise RuntimeError("Read-back differs")
    except Exception as error:
        _atomic_json(receipt, {**evidence, "status": "FAILED", "error": str(error)})
        raise
    _atomic_json(receipt, {**evidence, "status": "APPLIED", "confirmed": confirmed})
    return {**result, "confirmed": confirmed, "rollback_receipt": str(receipt)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--station-uid", required=True)
    parser.add_argument("--ap", nargs="+", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--app-stopped", action="store_true")
    parser.add_argument("--expect")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
