"""Derive a narrow section recovery plan from a published design version."""
import hashlib
import json

from netconsole.models.api.rail_transit_base_data import SectionGenerationLineMetadataDTO, StationDTO
from netconsole.core.database import Database
from netconsole.services.ap_identity.query_service import ApIdentityMapService
from netconsole.services.rail_transit.section_generation_service import SectionGenerationService


def section_recovery_plan(connection, version_id, from_design_id, to_design_id, repository, site_id, existing):
    row = connection.execute(
        "SELECT data_json FROM rail_ap_design_version WHERE id=? AND status='published'", (version_id,)
    ).fetchone()
    if row is None:
        raise ValueError("Published design version is required")
    data = json.loads(row[0])
    stations = {item["id"]: item for item in data["stations"]}
    endpoints = [stations[key] for key in (from_design_id, to_design_id)]
    if len(stations) != len(data["stations"]) or len({item["station_uid"] for item in endpoints}) != 2:
        raise ValueError("Ambiguous station identity")
    lower, upper = (item["right_m"] for item in endpoints)
    if not lower < upper or any(item["right_m"] != item["left_m"] for item in endpoints):
        raise ValueError("Directional mileage windows require separate evidence")
    if any(lower < item["right_m"] < upper for item in stations.values()):
        raise ValueError("Design stations are not adjacent")
    dto = []
    for order, item in enumerate(endpoints):
        node = connection.execute(
            "SELECT code,official_name FROM rail_infra_node WHERE node_uid=? AND node_type='station'",
            (item["station_uid"],),
        ).fetchone()
        if node is None or item["mapping_status"] != "resolved" or node[1] != item["mapped_station_name"]:
            raise ValueError("Published station mapping differs from the formal node")
        dto.append(StationDTO(
            id=item["id"], node_uid=item["station_uid"], name=node[1], code=node[0],
            sort_order=order, center_mileage_m=item["right_m"],
        ))
    points = [json.loads(value) for value, in connection.execute(
        "SELECT data_json FROM rail_ap_design_point WHERE version_id=?", (version_id,)
    )]
    slopes = {(p.get("side"), p.get("direction")) for p in points
              if p.get("from_station_id") == from_design_id and p.get("to_station_id") == to_design_id}
    if slopes != {("right", "up"), ("left", "down")}:
        raise ValueError(f"Published design cannot prove both line sides and directions: {slopes}")
    endpoint_uids = {item.node_uid for item in dto}
    for section in existing:
        if {section.start_node_uid, section.end_node_uid} == endpoint_uids and (
            not section.auto_generated or section.generation_key not in {
                f"MAIN|between|{dto[0].node_uid}|{dto[1].node_uid}|{role}"
                for role in ("increasing", "decreasing")
            }
        ):
            raise ValueError("Existing section has the same endpoints with a different identity")
    revision = repository.base_data_revision(site_id)
    result = SectionGenerationService(repository).preview(
        site_id=site_id, base_revision=revision, line_metadata=SectionGenerationLineMetadataDTO(),
        stations=dto, current_sections=existing,
    )
    if result.blocking_count or any(item.result not in {"CREATE", "UNCHANGED", "STALE"} for item in result.generated_sections):
        raise ValueError("Existing formal section differs from the published design")
    changes = []
    for item in result.generated_sections:
        if item.result == "CREATE":
            section = item.proposed_section
            values = section.model_dump()
            values["section_id"] = section.id
            changes.append({"entity_type": "section", "action": "create", "entity_id": section.id, "values": values})
    return revision, changes


def associated_recovery_plan(connection, repository, site_id, existing):
    """Audit every active association before presenting any scoped insert."""
    rows = connection.execute("""
        SELECT a.ap_uuid, a.version_id, v.project_id, p.data_json
        FROM rail_ap_design_association a
        LEFT JOIN rail_ap_design_point p ON p.version_id=a.version_id AND p.point_id=a.point_id
        LEFT JOIN rail_ap_design_version v ON v.id=a.version_id
        WHERE a.status='active' ORDER BY a.ap_uuid
    """).fetchall()
    from collections import Counter

    duplicates = Counter(row[0] for row in rows)
    candidates = {}
    review = []
    for ap_uid, version_id, project_id, raw in rows:
        try:
            if duplicates[ap_uid] != 1:
                raise ValueError("Duplicate active AP association")
            if raw is None or project_id is None:
                raise ValueError("Missing design point or version")
            point = json.loads(raw)
            pair = point.get("from_station_id"), point.get("to_station_id")
            direction = point.get("side"), point.get("direction")
            if (
                not all(pair)
                or direction not in {("left", "down"), ("right", "up")}
                or not isinstance(point.get("mileage_m"), (int, float))
            ):
                raise ValueError(f"Missing direction, endpoints or mileage for AP {ap_uid}")
            scope = version_id, *pair
            design = json.loads(connection.execute(
                "SELECT data_json FROM rail_ap_design_version WHERE id=?", (version_id,)
            ).fetchone()[0])
            mileage = {item["id"]: item[f"{direction[0]}_m"] for item in design["stations"]}
            if not mileage[pair[0]] < point["mileage_m"] < mileage[pair[1]]:
                raise ValueError(f"AP {ap_uid} is outside the published mileage window")
            if scope not in candidates:
                _, candidates[scope] = section_recovery_plan(
                    connection, *scope, repository, site_id, existing,
                )
            review.append({"status": "VERIFIED", "ap_uuid": ap_uid, "version_id": version_id, "project_id": project_id,
                           "point_id": point.get("id"), "direction": direction,
                           "mileage_m": point["mileage_m"], "window_m": [mileage[pair[0]], mileage[pair[1]]]})
        except (KeyError, TypeError, ValueError) as exc:
            review.append({"status": "NOT VERIFIED", "ap_uuid": ap_uid,
                           "version_id": version_id, "project_id": project_id, "reason": str(exc)})
    changes = [change for group in candidates.values() for change in group]
    counts = Counter(change["entity_id"] for change in changes)
    conflicts = sorted(key for key, count in counts.items() if count > 1)
    changes = [change for change in changes if counts[change["entity_id"]] == 1]
    return {
        "revision": repository.base_data_revision(site_id),
        "associations": review,
        "changes": changes,
        "conflicting_section_ids": conflicts,
        "design_sha256": design_digest(connection),
    }


def design_digest(connection):
    digest = hashlib.sha256()
    for table in (
        "rail_ap_design_project", "rail_ap_design_version", "rail_ap_design_point",
        "rail_ap_design_association", "rail_ap_design_association_history",
    ):
        rows = sorted(json.dumps(row, ensure_ascii=False) for row in connection.execute(
            f'SELECT * FROM "{table}"'
        ))
        digest.update(json.dumps([table, rows], ensure_ascii=False).encode("utf-8"))
    return digest.hexdigest()


def apply_section_recovery(repository, database_path, site_id, revision, changes):
    result = repository.apply_base_data_changes(site_id, revision, changes)
    rebuild = ApIdentityMapService(Database(database_path)).ensure_index("rail_section_recovery")
    return {**result, "identity_index_refreshed": rebuild is not None}


def main():
    import argparse
    import sqlite3
    from contextlib import closing
    from itertools import zip_longest
    from pathlib import Path

    from netconsole.core.paths import PathResolver
    from netconsole.core.test_storage import probe_cleanup_entry, safe_path
    from netconsole.repositories.rail_transit_base_data_repository import RailTransitBaseDataRepository
    from netconsole.services.rail_transit.base_data_query_service import RailTransitBaseDataQueryService
    from scripts.maintenance.preview_rail_node_alias_recovery import readonly
    from scripts.maintenance.restore_single_site import sqlite_check

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--app-stopped", action="store_true")
    parser.add_argument("--expected-revision")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    root = safe_path(args.root)
    paths = PathResolver(data_root=root)
    database = safe_path(paths.site_db_path(args.site_id))
    repository = RailTransitBaseDataRepository(paths)
    sections = RailTransitBaseDataQueryService(paths).list_sections
    source_before = database.stat()
    with closing(readonly(database)) as connection:
        existing = sections(args.site_id, page_size=2000)
        if existing.total > len(existing.items):
            raise ValueError("Section review is incomplete")
        plan = associated_recovery_plan(connection, repository, args.site_id, existing.items)
    if args.apply and plan["changes"]:
        if not args.app_stopped or args.expected_revision != plan["revision"] or not args.backup:
            parser.error("Apply requires a stopped application, the preview revision and a backup path")
        backup = safe_path(args.backup)
        workspace = Path(__file__).resolve().parents[3]
        if backup.is_relative_to(root) or not backup.is_relative_to(workspace / "test-data" / "NetConsole"):
            parser.error("Backup must be outside the data root, inside Workspace test-data/NetConsole")
        probe_cleanup_entry(database)
        backup.parent.mkdir(parents=True, exist_ok=True)
        with backup.open("xb"):
            pass
        with closing(readonly(database)) as source, closing(sqlite3.connect(backup)) as destination:
            source.backup(destination)
        sqlite_check(backup)
        with backup.open("rb") as stream:
            backup_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        with closing(readonly(database)) as original, closing(readonly(backup)) as saved, closing(sqlite3.connect(":memory:")) as restored:
            saved.backup(restored)
            if any(left != right for left, right in zip_longest(original.iterdump(), restored.iterdump())):
                raise ValueError("Restored backup differs from the source database")
        if not source_before.st_mtime_ns == database.stat().st_mtime_ns or repository.base_data_revision(args.site_id) != plan["revision"]:
            raise ValueError("Source changed after preview")
        from netconsole.services.site_storage import _atomic_json
        rollback = backup.with_name(backup.name + ".rollback.json")
        evidence = {"database": str(database), "backup": str(backup), "sha256": backup_digest,
                    "backup_restored_and_compared": True, "revision": plan["revision"],
                    "design_sha256": plan["design_sha256"], "status": "BACKUP_VERIFIED"}
        _atomic_json(rollback, evidence)
        plan["applied"] = apply_section_recovery(
            repository, database, args.site_id, plan["revision"], plan["changes"],
        )
        sqlite_check(database)
        with closing(readonly(database)) as connection:
            after = associated_recovery_plan(connection, repository, args.site_id, sections(args.site_id, page_size=2000).items)
        if after["design_sha256"] != plan["design_sha256"] or after["changes"]:
            raise RuntimeError(f"Read-back differs after applying plan. Verified rollback receipt: {rollback}")
        evidence.update(status="APPLIED", revision_after=after["revision"], design_sha256_after=after["design_sha256"])
        _atomic_json(rollback, evidence)
        plan["rollback_receipt"] = str(rollback)
    print(json.dumps(plan, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
