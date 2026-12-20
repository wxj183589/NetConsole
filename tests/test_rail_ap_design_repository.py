from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.ap_design_application_service import RailApDesignApplicationService
from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.api.rail_ap_design import (
    DesignAssociationRequest,
    DesignBaselineConfirm,
    DesignData,
    DesignProjectCreate,
    DesignPublish,
)
from netconsole.repositories.ap_design_repository import ApDesignError, ApDesignRepository
from netconsole.repositories.ac_repository import AcRepository, TRACKSIDE_AP_PLAN_MODE
from netconsole.services.rail_transit.base_data_write_guard import BaseDataWriteGuard


@pytest.fixture
def storage(tmp_path):
    paths = PathResolver(tmp_path)
    database = Database(paths.site_db_path("demo"))
    database.initialize()
    return paths, database, ApDesignRepository(database)


def point(identifier, code="Z01-01", mileage=1000, **changes):
    return {
        "id": identifier, "code": code, "side": "left", "direction": "down", "mileage_m": mileage,
        "continuous_m": mileage, "station_id": "design-a", "owner_station_id": "design-a", "interval_id": "interval-ab",
        "source": "manual", "locked": True, "active": True, "remark": "", **changes,
    }


def _read_sql(database, sql):
    with closing(database.connect_readonly()) as conn:
        return [tuple(row) for row in conn.execute(sql)]


def _publish(repo, workspace):
    preview = repo.publish_preview(workspace.project.id, workspace.version.id, workspace.version.revision)
    return repo.publish(workspace.project.id, workspace.version.id, DesignPublish(
        revision=workspace.version.revision,
        explicit_confirmation=True,
        expected_published_version_id=preview.expected_published_version_id,
    ))


def test_engineering_version_rollback_restores_endpoints_and_auxiliary_identity(storage):
    _, _, repo = storage
    identifier = str(uuid4())
    region = {"id": "depot", "name": "车辆段", "type": "depot"}
    line = {"id": "test-line", "region_id": "depot", "name": "试车线", "type": "test"}
    data = DesignData(
        left={"start_m": 0, "end_m": 2000, "direction": "down", "low_endpoint_name": "西站（延长线）"},
        regions=[region], auxiliary=[line],
        points=[
            point(identifier, mileage=200, interval_id="", auxiliary_id=line["id"], side="shared",
                  direction="not_applicable"),
        ],
    )
    initial = repo.create_project("工程回滚", DesignData())
    project = initial.project.id
    original = _publish(repo, repo.save(project, initial.version.id, 0, data))
    newer = repo.create_version(project, original.version.id)
    invalid = data.model_copy(update={"auxiliary": []})
    with pytest.raises(ApDesignError, match="仍引用不存在"):
        repo.save(project, newer.version.id, 0, invalid)
    changed = data.model_copy(update={"left": {**data.left, "low_endpoint_name": "新端点"}})
    newer = repo.save(project, newer.version.id, 0, changed)
    preview = repo.publish_preview(project, newer.version.id, newer.version.revision)
    assert preview.engineering_changes == ["left"] and preview.changed == []
    _publish(repo, newer)
    restored = repo.create_version(project, original.version.id)
    assert restored.version.data.left["low_endpoint_name"] == "西站（延长线）"
    restored = _publish(repo, restored)
    assert restored.version.data.regions == [region] and restored.version.data.auxiliary == [line]
    assert restored.version.data.points[0]["id"] == identifier
    assert repo.workspace(project, original.version.id).version.status == "archived"


def test_legacy_read_and_denied_write_never_add_schema(storage):
    paths, database, repo = storage
    previous = _read_sql(database, "SELECT name, sql FROM sqlite_master ORDER BY name")
    assert repo.list_projects() == []
    assert repo.published_points() == []
    assert repo.association_history("ap-1").history == []
    with pytest.raises(ApDesignError, match="找不到设计项目"):
        repo.workspace("invalid")
    denied = RailApDesignApplicationService(paths, guard=BaseDataWriteGuard(paths, write_enabled=False))
    with pytest.raises(ApDesignError) as error:
        denied.create_project("demo", DesignProjectCreate(name="测试线"))
    assert error.value.status == 403
    assert _read_sql(database, "SELECT name, sql FROM sqlite_master ORDER BY name") == previous


def test_legacy_planning_policy_blocks_old_plan_writes_after_formal_publication(storage):
    _, database, repo = storage
    assert repo.legacy_planning_policy()["authority"] == "legacy_compatibility"

    data = DesignData(points=[{
        "id": str(uuid4()), "code": "P-1", "side": "left", "direction": "down",
        "mileage_m": 1000, "continuous_m": 1000, "station_id": "station-a",
        "owner_station_id": "station-a", "interval_id": "", "source": "manual",
        "locked": True, "active": True, "remark": "",
    }])
    draft = repo.create_project("待发布项目", data)
    assert repo.legacy_planning_policy()["authority"] == "formal_pending"

    _publish(repo, repo.save(draft.project.id, draft.version.id, 0, data))
    policy = repo.legacy_planning_policy()
    assert policy["authority"] == "formal_published"
    assert policy["project_names"] == ["待发布项目"]

    with pytest.raises(ApDesignError) as denied:
        AcRepository(database).replace_trackside_ap_plan_rows(
            TRACKSIDE_AP_PLAN_MODE,
            [],
        )
    assert denied.value.code == "AP_DESIGN_LEGACY_PLAN_READ_ONLY"


def test_list_projects_scopes_to_unique_published_station(storage):
    _, _, repo = storage

    data_a = DesignData(stations=[
        {"id": "design-a", "station_uid": "station-a", "name": "车站甲"},
    ], points=[point(str(uuid4()), station_id="design-a", owner_station_id="design-a")])
    station_a = repo.create_project("工程甲", data_a)
    station_a = _publish(repo, repo.save(
        station_a.project.id, station_a.version.id, 0, data_a,
    ))
    data_b = DesignData(stations=[
        {"id": "design-b", "station_uid": "station-b", "name": "车站乙"},
    ], points=[point(str(uuid4()), station_id="design-b", owner_station_id="design-b")])
    station_b = repo.create_project("工程乙", data_b)
    station_b = _publish(repo, repo.save(
        station_b.project.id, station_b.version.id, 0, data_b,
    ))
    duplicate_data = DesignData(stations=[
        {"id": "duplicate-a", "station_uid": "station-a", "name": "车站甲"},
        {"id": "duplicate-b", "station_uid": "station-a", "name": "车站甲别名"},
    ], points=[point(str(uuid4()), station_id="duplicate-a", owner_station_id="duplicate-a")])
    duplicate = repo.create_project("工程重复", duplicate_data)
    _publish(repo, repo.save(
        duplicate.project.id, duplicate.version.id, 0, duplicate_data,
    ))

    assert [item.id for item in repo.list_projects("station-a")] == [station_a.project.id]
    assert [item.id for item in repo.list_projects("station-b")] == [station_b.project.id]


def test_saving_workbook_point_remark_preserves_unrelated_pending_intervals(storage):
    _, _, repo = storage
    edited = point(str(uuid4()), source="workbook")
    pending = point(str(uuid4()), code="Z01-02", mileage=200, source="workbook",
                    interval_id="", interval_source="pending")
    data = DesignData(
        rules={"source_workbook_identity": {"sha256": "a" * 64, "source_version": "V1"}},
        left={"start_m": 0, "end_m": 2000, "direction": "down"},
        stations=[{"id": "design-a", "name": "车站", "left_m": 1000}],
        points=[edited, pending],
    )
    initial = repo.ingest_published_workbook("工程原表", data, apply=True)
    project_id, published_id = initial["project_id"], initial["version_id"]
    published = repo.workspace(project_id, published_id).version
    draft = repo.create_version(project_id, published_id).version
    remark = {**edited, "remark": "验收备注"}
    saved = repo.save(project_id, draft.id, draft.revision, data.model_copy(update={"points": [remark, pending]}))
    assert saved.version.data.points == [remark, pending]
    assert repo.workspace(project_id, published_id).version == published

    moved = {**pending, "mileage_m": 250}
    relocated = repo.save(
        project_id, draft.id, saved.version.revision, data.model_copy(update={"points": [remark, moved]}),
    )
    # A station center alone does not establish a surveyed interval boundary.
    assert relocated.version.data.points[1]["interval_source"] == "pending"


def test_historical_ingest_is_atomic_idempotent_and_returns_conflict_diff(storage):
    _, database, repo = storage
    identity = {"sha256": "a" * 64, "source_version": "V1.0.2"}
    row = point(str(uuid4()))
    data = DesignData(rules={"source_workbook_identity": identity}, points=[row])
    assert repo.ingest_published_workbook("项目", data, apply=False)["state"] == "preview"
    assert repo.list_projects() == []
    duplicate = data.model_copy(update={"points": [row, point(str(uuid4()))]})
    with pytest.raises(ApDesignError, match="唯一"):
        repo.ingest_published_workbook("项目", duplicate, apply=True)
    assert repo.list_projects() == []
    created = repo.ingest_published_workbook("项目", data, apply=True)
    assert created["state"] == "published"
    assert repo.ingest_published_workbook("项目", data, apply=True)["state"] == "exists"
    changed = data.model_copy(update={"points": [{**row, "mileage_m": 1090}]})
    preview = repo.ingest_published_workbook("项目", changed, apply=True)
    assert preview["state"] == "conflict" and preview["changed"] == [row["code"]]
    assert repo.published_points()[0].point == row
    assert _read_sql(database, "SELECT action FROM rail_ap_design_audit ORDER BY id") == [("create",), ("publish",)]


def test_distance_backfill_updates_only_missing_source_values_in_existing_version(storage):
    _, database, repo = storage
    identity = {"sha256": "a" * 64, "source_version": "V1.0.2", "imported_by": "fixture"}
    row = {**point(str(uuid4())), "source_extra_fields": {"距上个\nAP(米)": 0}}
    data = DesignData(rules={"source_workbook_identity": identity}, points=[row])
    corrected = data.model_copy(update={"points": [{**row, "distance_to_prev_m": 0}]})
    with pytest.raises(ApDesignError) as missing:
        repo.ingest_published_workbook("项目", corrected, apply=True, backfill_distance=True)
    assert missing.value.code == "AP_DESIGN_BACKFILL_VERSION_NOT_FOUND"
    created = repo.ingest_published_workbook("项目", data, apply=True)
    assert repo.ingest_published_workbook("项目", corrected, apply=False, backfill_distance=True)["state"] == "distance_backfill_preview"
    assert repo.published_points()[0].point == row
    wrong = data.model_copy(update={"points": [{**row, "distance_to_prev_m": 1}]})
    assert repo.ingest_published_workbook("项目", wrong, apply=True, backfill_distance=True)["state"] == "conflict"
    assert repo.published_points()[0].point == row
    before = repo.workspace(created["project_id"], created["version_id"])
    applied = repo.ingest_published_workbook("项目", corrected, apply=True, backfill_distance=True)
    after = repo.workspace(created["project_id"], created["version_id"])
    assert applied["state"] == "distance_backfilled" and applied["updated_distance_count"] == 1
    assert before.project == after.project and before.versions == after.versions
    assert after.version.data.points == corrected.points
    assert repo.ingest_published_workbook("项目", corrected, apply=True)["state"] == "exists"
    audit = _read_sql(database, "SELECT action, details_json FROM rail_ap_design_audit ORDER BY id DESC LIMIT 1")
    assert audit[0][0] == "save" and "workbook_distance_backfill" in audit[0][1]


def test_chainage_prefix_backfill_requires_matching_original_and_source_row(storage):
    _, database, repo = storage
    identity = {"sha256": "a" * 64, "source_version": "V1.0.2"}
    row = point(str(uuid4()), "Aux-01", 0, auxiliary_id="yard", source_sheet="出入线", source_row=4)
    data = DesignData(rules={"source_workbook_identity": identity}, points=[row])
    created = repo.ingest_published_workbook("项目", data, apply=True)
    evidence = {"sheet": "出入线", "cell": "A3", "raw": "CRDK0"}
    update = {**row, "chainage_prefix": "CRDK", "chainage_prefix_source": evidence}
    fixed = data.model_copy(update={"points": [update]})
    unrelated = data.model_copy(update={"points": [{**update, "owner_station_id": "different"}]})
    undocumented = data.model_copy(update={"points": [{**update, "chainage_prefix_source": {**evidence, "sheet": "错表"}}]})

    assert repo.ingest_published_workbook("项目", fixed, apply=True)["state"] == "conflict"
    for rejected in (unrelated, undocumented):
        assert repo.ingest_published_workbook("项目", rejected, apply=True, backfill_chainage_prefix=True)["state"] == "conflict"
    assert repo.ingest_published_workbook("项目", fixed, apply=False, backfill_chainage_prefix=True)["state"] == "chainage_prefix_backfill_preview"
    assert repo.published_points()[0].point == row
    result = repo.ingest_published_workbook("项目", fixed, apply=True, backfill_chainage_prefix=True)
    assert result["state"] == "chainage_prefix_backfilled" and result["updated_chainage_prefix_count"] == 1
    assert result["version_id"] == created["version_id"]
    assert repo.published_points()[0].point == update
    assert repo.ingest_published_workbook("项目", fixed, apply=False)["state"] == "exists"
    latest = _read_sql(database, "SELECT details_json FROM rail_ap_design_audit ORDER BY id DESC LIMIT 1")
    assert "workbook_chainage_prefix_backfill" in latest[0][0]


def test_distance_display_backfill_keeps_exact_stored_distance_and_requires_formula_evidence(storage):
    _, _, repo = storage
    identity = {"sha256": "a" * 64, "source_version": "V1.0.2"}
    row = point(str(uuid4()), source_sheet="左线", source_row=4, distance_to_prev_m=99.9250000000029)
    persisted = DesignData(rules={"source_workbook_identity": identity}, points=[row])
    repo.ingest_published_workbook("项目", persisted, apply=True)
    new_point = {**row, "distance_to_prev_display_m": "99.925"}
    proposed = persisted.model_copy(update={"points": [new_point]})
    assert repo.ingest_published_workbook("项目", proposed, apply=True, backfill_distance_display=True)["state"] == "conflict"
    evidence = {"name": "左线", "formulas": {"C4": {"cached": 99.9250000000029, "display_decimal": "99.925"}}}
    proposed = proposed.model_copy(update={"rules": {**persisted.rules, "workbook_source": {"sheets": [evidence]}}})
    assert repo.ingest_published_workbook("项目", proposed, apply=False, backfill_distance_display=True)["state"] == "distance_display_backfill_preview"
    assert repo.published_points()[0].point == row
    result = repo.ingest_published_workbook("项目", proposed, apply=True, backfill_distance_display=True)
    assert result["state"] == "distance_display_backfilled" and result["updated_distance_display_count"] == 1
    assert repo.published_points()[0].point == new_point
    assert repo.ingest_published_workbook("项目", proposed, apply=False)["state"] == "exists"


def test_design_publication_and_manually_audited_association(storage):
    _, database, repo = storage
    first = repo.create_project("测试线", DesignData())
    assert first.version.status == "draft" and first.project.published_version_id is None
    project_id, version_id = first.project.id, first.version.id
    point_id, other_id = str(uuid4()), str(uuid4())
    draft = repo.save(project_id, version_id, 0, DesignData(
        stations=[{"id": "design-a", "station_uid": "org-a", "name": "车站甲"},
                  {"id": "design-b", "station_uid": "org-b", "name": "车站乙"}],
        points=[point(point_id), point(other_id, "Z01-02", 1100, station_id="design-b", owner_station_id="design-b")],
    ))
    assert repo.published_points() == []
    assert draft.version.revision == 1
    with pytest.raises(ApDesignError, match="已更新"):
        repo.save(project_id, version_id, 0, DesignData())
    initial = _publish(repo, draft)
    assert initial.project.published_version_id == version_id
    assert _publish_commit_retry(repo, project_id, version_id).version == initial.version
    assert [item.id for item in repo.list_projects("org-a")] == [project_id]
    assert [row.point["id"] for row in repo.published_points("org-a")] == [point_id]
    assert [row.point["id"] for row in repo.published_points("org-a", ("interval-ab",))] == [point_id, other_id]
    assert repo.published_points("alias-a") == []
    projected = repo.published_points(point_id=other_id)[0]
    assert projected.point["id"] == other_id and projected.owner_station_uid == "org-b"
    assert projected.owner_station_name == "车站乙"

    with closing(database.connect()) as conn, conn:
        for uuid in ("ap-1", "ap-2"):
            conn.execute(
                "INSERT INTO ap_entities(ap_uuid, ap_name, created_at, updated_at) VALUES (?, ?, 'now', 'now')",
                (uuid, f"resource-{uuid}"),
            )
            conn.execute(
                "INSERT INTO ac_fit_ap_resources(ap_uuid, ac_device_uuid, collected_at, updated_at) "
                "VALUES (?, 'ac-demo', 'now', 'now')", (uuid,),
            )
    before = _read_sql(database, "SELECT ap_uuid, ap_name FROM ap_entities ORDER BY ap_uuid")
    link = DesignAssociationRequest(action="link", explicit_confirmation=True, point_id=point_id,
                                    expected_published_version_id=version_id)
    manual = repo.change_association("ap-1", link)
    assert manual.current.ap_uuid == "ap-1" and manual.current.point_id == point_id
    assert manual.history[0].action == "link"
    assert repo.published_points("org-a")[0].association.id == manual.current.id
    with pytest.raises(ApDesignError) as occupied:
        repo.change_association("ap-2", link)
    assert occupied.value.code == "AP_DESIGN_POINT_OCCUPIED"
    with pytest.raises(ApDesignError) as missing:
        repo.change_association("resource-ap-1", link)
    assert missing.value.code == "AP_DESIGN_ACTUAL_AP_NOT_FOUND"
    with pytest.raises(ApDesignError, match="归属站"):
        repo.change_associations([
            ("ap-1", DesignAssociationRequest(action="unlink", expected_association_id=manual.current.id, explicit_confirmation=True)),
            ("ap-2", link.model_copy(update={"station_uid": "org-b"})),
        ])
    assert repo.association_history("ap-1") == manual
    assert repo.association_history("ap-2").current is None

    original = {(version_id, point_id): {
        "formal_interval_uid": "before", "formal_interval_name": "原", "formal_endpoint_uids": ["org-a", "org-b"],
    }}
    migrated = {(version_id, point_id): {
        "formal_interval_uid": "after", "formal_interval_name": "新", "formal_endpoint_uids": ["org-a", "org-b"],
    }}
    change = link.model_copy(update={"action": "replace", "expected_association_id": manual.current.id})
    published_before_confirmation = _read_sql(database, "SELECT * FROM rail_ap_design_version")
    manual = repo.change_associations([("ap-1", change)], formal_intervals=original)[0]
    assert manual.history[0].design_snapshot["formal_interval_uid"] == "before"
    assert _read_sql(database, "SELECT * FROM rail_ap_design_version") == published_before_confirmation
    assert repo.published_points("org-a")[0].confirmed_formal_interval_uid == "before"
    change = change.model_copy(update={"expected_association_id": manual.current.id})
    changed_endpoints = {(version_id, point_id): {
        **original[(version_id, point_id)], "formal_endpoint_uids": ["org-a", "org-c"],
    }}
    with pytest.raises(ApDesignError) as endpoints_changed:
        repo.change_associations([("ap-1", change)], formal_intervals=changed_endpoints)
    assert endpoints_changed.value.code == "AP_DESIGN_INTERVAL_ENDPOINTS_CHANGED"
    assert repo.association_history("ap-1") == manual
    with pytest.raises(ApDesignError) as migration_required:
        repo.change_associations([("ap-1", change)], formal_intervals=migrated)
    assert migration_required.value.code == "AP_DESIGN_INTERVAL_MIGRATION_REQUIRED"
    confirmed = change.model_copy(update={
        "migration_from_uid": "before", "migration_to_uid": "after", "migration_evidence": "验收换号证明", "reason": "换号",
    })
    with pytest.raises(ApDesignError):
        repo.change_associations([("ap-1", confirmed), ("ap-2", link)], formal_intervals=migrated)
    assert repo.association_history("ap-1") == manual
    with pytest.raises(ApDesignError):
        repo.change_associations([("ap-1", confirmed)], formal_intervals={})
    manual = repo.change_associations([("ap-1", confirmed)], formal_intervals=migrated)[0]
    assert manual.history[0].before_design_snapshot["formal_interval_uid"] == "before"
    assert manual.history[0].design_snapshot["interval_migration"]["to_uid"] == "after"
    assert manual.history[0].design_snapshot["interval_migration"]["evidence"] == "验收换号证明"
    with pytest.raises(ApDesignError, match="已变更"):
        repo.change_associations([("ap-1", confirmed)], formal_intervals=migrated)

    original_interval = {(version_id, point_id): {"formal_interval_uid": "after", "formal_interval_name": "旧区间名称"}}
    renamed_interval = {(version_id, point_id): {"formal_interval_uid": "after", "formal_interval_name": "新区间名称"}}
    refresh = link.model_copy(update={"action": "replace", "expected_association_id": manual.current.id})
    manual = repo.change_associations([("ap-1", refresh)], formal_intervals=original_interval)[0]
    refresh = refresh.model_copy(update={"expected_association_id": manual.current.id})
    manual = repo.change_associations([("ap-1", refresh)], formal_intervals=renamed_interval)[0]
    assert manual.history[0].before_design_snapshot["formal_interval_name"] == "旧区间名称"
    assert manual.history[0].design_snapshot["formal_interval_name"] == "新区间名称"
    assert manual.history[0].before_design_snapshot["formal_interval_uid"] == manual.history[0].design_snapshot["formal_interval_uid"]
    retry = refresh.model_copy(update={"expected_association_id": manual.current.id})
    assert repo.change_associations([("ap-1", retry)], formal_intervals=renamed_interval)[0] == manual

    swap = link.model_copy(update={"expected_replaced_association_id": manual.current.id, "reason": "现场换机"})
    swapped = repo.change_association("ap-2", swap)
    assert swapped.current.ap_uuid == "ap-2"
    assert swapped.history[0].before.ap_uuid == "ap-1"
    assert swapped.history[0].after.ap_uuid == "ap-2"
    assert swapped.history[0].actor == "desktop-session"
    assert swapped.history[0].reason == "现场换机"
    assert swapped.history[0].design_snapshot["id"] == point_id
    assert swapped.history[0].design_snapshot["direction"] == "down"
    former = repo.association_history("ap-1")
    assert former.current is None and former.history[0] == swapped.history[0]
    with pytest.raises(ApDesignError, match="已变更"):
        repo.change_association("ap-1", swap)
    manual = repo.change_association("ap-1", swap.model_copy(update={"expected_replaced_association_id": swapped.current.id}))

    next_draft = repo.create_version(project_id, version_id)
    next_id = next_draft.version.id
    assert next_draft.version.data.points[0]["id"] == point_id
    altered_data = next_draft.version.data.model_copy(update={
        "points": [point(point_id, mileage=1040), {
            **next_draft.version.data.points[1], "from_station_id": "design-a", "to_station_id": "design-b",
        }],
    })
    altered = repo.save(project_id, next_id, 0, altered_data)
    assert repo.published_points("org-a")[0].point["mileage_m"] == 1000
    delta = repo.publish_preview(project_id, next_id, 1)
    assert delta.changed[0]["mileage_m"] == 1040
    with pytest.raises(ApDesignError) as stale:
        repo.publish(project_id, next_id, DesignPublish(
            revision=1, explicit_confirmation=True, expected_published_version_id=None,
        ))
    assert stale.value.code == "AP_DESIGN_STALE_PUBLICATION"
    _publish(repo, altered)
    projected = repo.published_points("org-a")[1]
    assert projected.point["id"] == other_id
    assert (projected.from_station_uid, projected.to_station_uid) == ("org-a", "org-b")
    assert repo.workspace(project_id, version_id).version.status == "archived"
    archived = repo.workspace(project_id, version_id).version
    assert archived.data.points[0]["mileage_m"] == 1000
    with pytest.raises(ApDesignError, match="只能查看"):
        repo.save(project_id, version_id, archived.revision, DesignData())
    flagged = repo.association_history("ap-1")
    assert flagged.current.id == manual.current.id and flagged.current.review_required
    assert _read_sql(database, "SELECT ap_uuid, ap_name FROM ap_entities ORDER BY ap_uuid") == before

    replacement = repo.change_association("ap-1", DesignAssociationRequest(
        action="replace", explicit_confirmation=True, point_id=other_id,
        expected_published_version_id=next_id, expected_association_id=flagged.current.id,
    ))
    assert replacement.current.point_id == other_id and not replacement.current.review_required
    assert [event.action for event in replacement.history] == ["replace"] * 7 + ["link"]
    with closing(database.connect()) as conn, conn:
        conn.execute("DELETE FROM ac_fit_ap_resources WHERE ap_uuid='ap-1'")
        conn.execute("DELETE FROM ap_entities WHERE ap_uuid='ap-1'")
    assert repo.association_history("ap-1").current.point_id == other_id

    retired_draft = repo.create_version(project_id, next_id)
    retired_data = retired_draft.version.data.model_copy(update={
        "points": [{**point, "active": False} for point in retired_draft.version.data.points],
    })
    _publish(repo, repo.save(project_id, retired_draft.version.id, 0, retired_data))
    assert repo.published_points() == []
    with pytest.raises(ApDesignError) as retired:
        repo.published_points(point_id=other_id)
    assert retired.value.code == "AP_DESIGN_STALE_POINT"
    assert repo.association_history("ap-1").current.review_required

    closed = repo.change_association("ap-1", DesignAssociationRequest(
        action="close", explicit_confirmation=True, expected_association_id=replacement.current.id,
    ))
    assert closed.current is None and closed.history[0].after.status == "closed"
    assert len(repo.workspace(project_id, version_id).version.data.points) == 2
    assert _read_sql(database, "PRAGMA foreign_key_check") == []


def _publish_commit_retry(repo, project_id, version_id):
    return repo.publish(project_id, version_id, DesignPublish(
        revision=1, explicit_confirmation=True, expected_published_version_id=None,
    ))


def test_duplicate_or_foreign_point_id_rolls_back_draft(storage):
    _, _, repo = storage
    first = repo.create_project("甲", DesignData())
    second = repo.create_project("乙", DesignData())
    identifier = str(uuid4())
    one = DesignData(points=[point(identifier)])
    repo.save(first.project.id, first.version.id, 0, one)
    with pytest.raises(ApDesignError) as foreign:
        repo.save(second.project.id, second.version.id, 0, one)
    assert foreign.value.code == "AP_DESIGN_FOREIGN_POINT"
    with pytest.raises(ApDesignError) as duplicate:
        repo.save(second.project.id, second.version.id, 0, DesignData(points=[point(identifier), point(identifier)]))
    assert duplicate.value.code == "AP_DESIGN_DUPLICATE_POINT"
    snapshot = repo.workspace(second.project.id)
    assert snapshot.version.revision == 0 and snapshot.version.data.points == []


def test_design_routes_confirm_publication_and_keep_project_store_readonly_when_disabled(storage):
    paths, _, _ = storage
    app = create_app(paths=paths, frontend_dist=paths.app_root / "missing")
    gate = app.state.feature_gate
    gate.features["module.rail_ap_design"] = dict(visible=True, enabled=True)
    gate.features["capability.rail_ap_design.write"] = dict(visible=True, enabled=False)
    service = RailApDesignApplicationService(paths, guard=BaseDataWriteGuard(
        paths, feature_enabled=True, write_enabled=True, real_write_enabled=True,
    ))
    app.state.rail_ap_design_application_service = service
    client = TestClient(app)
    api = "/api/rail-transit/ap-design"
    site = {"site_id": "demo"}
    assert client.get(f"{api}/projects", params=site).json() == {"items": []}
    assert client.post(f"{api}/projects", params=site, json={"name": "新设计"}).status_code == 404
    gate.features["capability.rail_ap_design.write"] = dict(visible=True, enabled=True)
    response = client.post(f"{api}/projects", params=site, json={"name": "新设计", "preset": "taizhou_s2"})
    assert response.status_code == 200, response.text
    workspace = response.json()
    assert workspace["version"]["data"]["rules"]["target_spacing_m"] == 100
    identifier = str(uuid4())
    version = f"{api}/projects/{workspace['project']['id']}/versions/{workspace['version']['id']}"
    saved = client.put(version, params=site, json={"revision": 0, "data": {
        "points": [point(identifier)],
        "stations": [{"id": "design-a", "name": "车站甲", "station_uid": "org-a"}],
    }})
    assert saved.status_code == 200, saved.text
    revision = saved.json()["version"]["revision"]
    preview = client.post(f"{version}/publish-preview", params=site, json={"revision": revision})
    assert preview.status_code == 200, preview.text
    assert preview.json()["added"][0]["id"] == identifier
    params = {"revision": revision, "expected_published_version_id": None}
    assert client.post(f"{version}/publish", params=site, json=params).status_code == 422
    published = client.post(f"{version}/publish", params=site, json={**params, "explicit_confirmation": True})
    assert published.status_code == 200, published.text
    listed = client.get(f"{api}/projects", params=site)
    assert listed.json()["items"][0]["baseline_status"] == "PENDING_CONFIRMATION"
    confirmed = client.post(
        f"{api}/projects/{workspace['project']['id']}/baseline", params=site,
        json={"version_id": published.json()["version"]["id"], "explicit_confirmation": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert client.get(f"{api}/projects", params=site).json()["items"][0]["baseline_status"] == "CURRENT"
    summary = client.get(
        f"{api}/projects/{workspace['project']['id']}/planning-summary", params=site,
    )
    assert summary.status_code == 200, summary.text
    assert summary.json()["current_total"] == 1
    points = client.get(f"{api}/published-points", params=site)
    assert points.json()["items"][0]["point"]["id"] == identifier
    engineering_url = f"{version}/engineering-preview"
    saved_projection = client.get(engineering_url, params=site)
    assert saved_projection.status_code == 200, saved_projection.text
    assert saved_projection.json()["engineering_summary"]["point_total"] == 1
    revision = published.json()["version"]["revision"]
    assert client.get(engineering_url, params={**site, "revision": revision}).status_code == 200
    assert client.get(engineering_url, params={**site, "revision": revision + 1}).status_code == 409
    edited = {"points": [point(identifier)], "project_engineering": {"cad_origin": {"x": -125, "y": 123}}}
    draft_projection = client.post(f"{version}/engineering-draft-preview", params=site, json={"data": edited})
    assert draft_projection.status_code == 200, draft_projection.text
    assert draft_projection.json()["review"]["affected_point_ids"] == [identifier]
    assert client.post(engineering_url, params=site, json={"data": edited}).status_code == 405
    assert client.get(f"{version}/engineering-draft-preview", params=site).status_code == 405
    assert client.get(engineering_url, params=site).json()["review"]["affected_point_ids"] == []

    with closing(Database(paths.site_db_path("demo")).connect()) as conn, conn:
        for uuid in ("fit-original", "fit-replacement"):
            conn.execute(
                "INSERT INTO ap_entities(ap_uuid, ap_name, created_at, updated_at) VALUES (?, ?, 'now', 'now')",
                (uuid, uuid),
            )
            conn.execute(
                "INSERT INTO ac_fit_ap_resources(ap_uuid, ac_device_uuid, collected_at, updated_at) "
                "VALUES (?, 'ac-demo', 'now', 'now')", (uuid,),
            )
    original = f"{api}/associations/fit-original"
    replacement = f"{api}/associations/fit-replacement"
    app.state.rail_infrastructure_application_service.station_workspace = lambda *_args: SimpleNamespace(aps=[
        SimpleNamespace(ap_uuid=uid, recognition_status="identified", physical_station_uid="org-a",
                        station_affiliation_status="confirmed") for uid in ("fit-original", "fit-replacement")
    ])
    payload = {"action": "link", "explicit_confirmation": True, "point_id": identifier,
               "expected_published_version_id": workspace["version"]["id"], "reason": "安装确认"}
    assert client.post(original, params=site, json=payload).status_code == 422
    payload["station_uid"] = "org-a"
    batch = client.post(f"{api}/association-batches", params=site, json={
        "station_uid": "org-a", "items": [{**payload, "ap_uuid": "fit-original"}],
    })
    assert batch.status_code == 200, batch.text
    assert client.post(replacement, params=site, json=payload).status_code == 409
    replaced = client.post(replacement, params=site, json={
        **payload, "expected_replaced_association_id": batch.json()[0]["current"]["id"], "reason": "现场换机",
    })
    assert replaced.status_code == 200, replaced.text
    assert client.get(original, params=site).json()["history"][0]["after"]["ap_uuid"] == "fit-replacement"
    unlinked = client.post(replacement, params=site, json={
        "action": "unlink", "explicit_confirmation": True, "expected_association_id": replaced.json()["current"]["id"],
        "reason": "拆除",
    })
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["current"] is None
    assert [event["reason"] for event in unlinked.json()["history"]] == ["拆除", "现场换机"]


def test_draft_engineering_impact_is_audited_without_moving_points(storage):
    _, _, repo = storage
    identifier = str(uuid4())
    data = DesignData(points=[point(identifier)])
    draft = repo.create_project("工程变更核查", data)
    edited = data.model_copy(update={"project_engineering": {"line_name": "设计线路"}})
    updated = repo.save(draft.project.id, draft.version.id, 0, edited)
    _, review = repo.engineering_context(draft.project.id, draft.version.id)
    assert review == {"changed_sections": ["project_engineering"], "affected_point_ids": [identifier]}
    assert updated.version.data.points == data.points
    assert repo.publish_preview(draft.project.id, draft.version.id, 1).review_point_ids == [identifier]


def test_planning_summary_compares_published_baseline_and_preserves_legacy_vlan_metadata(storage):
    _, database, repo = storage
    first_id, second_id, removed_id = (str(uuid4()) for _ in range(3))
    stations = [
        {"id": "station-a", "station_uid": "org-a", "name": "车站甲"},
        {"id": "station-b", "station_uid": "org-b", "name": "车站乙"},
    ]
    initial_data = DesignData(stations=stations, points=[
        point(first_id, "A-01", owner_station_id="station-a", station_id="station-a"),
        point(removed_id, "A-02", owner_station_id="station-a", station_id="station-a", mileage=1100),
    ])
    draft = repo.create_project("规划汇总", initial_data)
    published = _publish(repo, repo.save(draft.project.id, draft.version.id, 0, initial_data))
    assert repo.list_projects()[0].baseline_status == "PENDING_CONFIRMATION"
    repo.confirm_baseline(draft.project.id, DesignBaselineConfirm(
        version_id=published.version.id, explicit_confirmation=True,
    ))

    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO ac_trackside_ap_plan(mode, station_id, station_name, ap_count, management_vlan, "
            "ap_management_vlans, remark, created_at, updated_at) VALUES ('unified', ?, ?, ?, ?, ?, ?, 'now', 'now')",
            ("org-a", "车站甲", 999, 100, "100,101", "历史 VLAN 备注"),
        )
        conn.execute(
            "INSERT INTO ap_entities(ap_uuid, ap_name, created_at, updated_at) VALUES ('fit-summary', 'FIT-汇总', 'now', 'now')"
        )
        conn.execute(
            "INSERT INTO ac_fit_ap_resources(ap_uuid, ac_device_uuid, collected_at, updated_at) "
            "VALUES ('fit-summary', 'ac-demo', 'now', 'now')"
        )
    repo.change_association("fit-summary", DesignAssociationRequest(
        action="link", explicit_confirmation=True, point_id=first_id,
        expected_published_version_id=published.version.id,
    ))

    next_draft = repo.create_version(draft.project.id, published.version.id)
    current_data = DesignData(stations=stations, points=[
        point(first_id, "A-01", owner_station_id="station-b", station_id="station-b"),
        point(second_id, "A-03", owner_station_id="station-a", station_id="station-a", mileage=1200),
    ])
    current = _publish(repo, repo.save(draft.project.id, next_draft.version.id, 0, current_data))

    project = repo.list_projects()[0]
    assert project.published_version_id == current.version.id
    assert project.baseline_version_id == published.version.id
    assert project.baseline_status == "CONFIRMED"

    summary = repo.planning_summary(project.id)
    assert summary.baseline_total == 2 and summary.current_total == 2
    assert summary.associated_total == 1 and summary.pending_total == 1
    by_name = {item.station_name: item for item in summary.items}
    station_a = by_name["车站甲"]
    assert (station_a.baseline_count, station_a.current_count) == (2, 1)
    assert (station_a.added_count, station_a.removed_count, station_a.moved_out_count) == (1, 1, 1)
    assert station_a.management_vlans == ["100", "101"]
    assert station_a.remark == "历史 VLAN 备注"
    station_b = by_name["车站乙"]
    assert station_b.current_count == 1 and station_b.moved_in_count == 1
    assert station_b.associated_count == 1 and station_b.review_required_count == 1


def test_planning_summary_without_published_version_requires_baseline_confirmation(storage):
    _, _, repo = storage
    draft = repo.create_project("待发布规划", DesignData(points=[point(str(uuid4()))]))
    summary = repo.planning_summary(draft.project.id)
    assert summary.current_version_id is None
    assert summary.baseline_status == "PENDING_CONFIRMATION"
    assert summary.items == [] and summary.current_total == 0


def test_baseline_confirmation_rejects_draft_and_records_explicit_history(storage):
    _, database, repo = storage
    workspace = repo.create_project("基线确认", DesignData())
    with pytest.raises(ApDesignError) as error:
        repo.confirm_baseline(workspace.project.id, DesignBaselineConfirm(
            version_id=workspace.version.id, explicit_confirmation=True,
        ))
    assert error.value.code == "AP_DESIGN_BASELINE_NOT_PUBLISHED"
    published = _publish(repo, repo.save(workspace.project.id, workspace.version.id, 0, DesignData(points=[point(str(uuid4()))])))
    repo.confirm_baseline(workspace.project.id, DesignBaselineConfirm(
        version_id=published.version.id, explicit_confirmation=True,
    ))
    assert _read_sql(database, "SELECT action FROM rail_ap_design_baseline_audit") == [("confirm",)]


def test_legacy_ap_schema_stays_pending_until_explicit_baseline_confirmation(storage):
    _, database, repo = storage
    workspace = repo.create_project("旧 schema 基线", DesignData())
    published = _publish(repo, repo.save(workspace.project.id, workspace.version.id, 0, DesignData(points=[point(str(uuid4()))])))
    with closing(database.connect()) as conn, conn:
        conn.execute("DROP TABLE rail_ap_design_baseline_audit")
        conn.execute("DROP TABLE rail_ap_design_baseline")
    assert repo.list_projects()[0].baseline_status == "PENDING_CONFIRMATION"
    repo.confirm_baseline(workspace.project.id, DesignBaselineConfirm(
        version_id=published.version.id, explicit_confirmation=True,
    ))
    assert repo.list_projects()[0].baseline_status == "CURRENT"


def test_phase_one_upload_rejects_ambiguous_required_worksheet_without_writing(storage):
    from io import BytesIO
    from openpyxl import Workbook

    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.services.site_manager import SiteManager
    from netconsole.services.site_storage import SiteRecord, SiteRegistryRepository

    paths, _, repository = storage
    project = repository.create_project("一期测试设计", DesignData())
    other = Database(paths.site_db_path("other"))
    other.initialize()
    ApDesignRepository(other).create_project("另一局点设计", DesignData())
    registry = SiteRegistryRepository(paths)
    for site, label in (("demo", "本局点"), ("other", "另一局点")):
        registry.register(SiteRecord(site, label, paths.site_dir(site)))
    SiteManager(paths).set_current_site_reference("demo", site_id="demo")
    app = create_app(RuntimeMode.TEST, paths=paths, frontend_dist=paths.app_root / "missing")
    app.state.feature_gate.features["module.rail_ap_design"] = dict(visible=True, enabled=True)
    endpoint = f"/api/rail-transit/ap-design/projects/{project.project.id}"

    def book(names):
        workbook = Workbook()
        workbook.active.title = names[0]
        for name in names[1:]:
            workbook.create_sheet(name)
        with BytesIO() as buffer:
            workbook.save(buffer)
            return buffer.getvalue()

    optional = {"engineering_plan": ("plan.xlsx", book(["other sheet"]))}
    ambiguous = book(["一期区间AP编号", " 一期区间AP编号 "])
    with TestClient(app) as client:
        found = client.post(
            endpoint + "/workbook-preview", params={"site_id": "other"},
            files={"file": ("numbering.xlsx", ambiguous), **optional},
        )
        assert found.status_code == 404, found.text
        assert found.json()["detail"]["code"] == "AP_DESIGN_PROJECT_NOT_FOUND"
        baseline = client.get(endpoint, params={"site_id": "demo"})
        assert baseline.status_code == 200, baseline.text
        rejected = client.post(
            endpoint + "/workbook-preview", params={"site_id": "demo"},
            files={"file": ("numbering.xlsx", ambiguous), **optional},
        )
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["detail"] == "一期资料包含名称重复的工作表：一期区间AP编号"
        padded = client.post(
            endpoint + "/workbook-preview", params={"site_id": "demo"},
            files={"file": ("numbering.xlsx", book([" 一期区间AP编号 "])), **optional},
        )
        assert padded.status_code == 422, padded.text
        assert padded.json()["detail"].startswith("一期资料缺少工作表：")
        final = client.get(endpoint, params={"site_id": "demo"})
        assert final.status_code == 200, final.text
        assert final.json() == baseline.json()
