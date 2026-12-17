import hashlib
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.rail_infrastructure_schema import RAIL_INFRASTRUCTURE_TABLES
from netconsole.models.api.rail_infrastructure import (
    ApAssignmentBatchRequest,
    OrganizationBatchRequest,
    OrganizationDeviceReassignmentRequest,
    OrganizationNodeOperationRequest,
    OrganizationNodeRequest,
)
from netconsole.repositories.rail_infrastructure_repository import RailInfrastructureRepository
from netconsole.repositories.rail_relationship_repository import RelationshipError
from netconsole.services.rail_transit.base_data_query_service import RailTransitBaseDataQueryService
from netconsole.services.rail_transit.base_data_write_guard import BaseDataWriteGuard
from tests.support.rail_transit_base_data_fixture import build_rail_transit_base_data_fixture


def test_official_initialization_and_additive_legacy_upgrade(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert RAIL_INFRASTRUCTURE_TABLES <= tables
        conn.execute("INSERT INTO devices (device_uuid, name, primary_address, normalized_primary_address, created_at, updated_at) VALUES ('legacy', '旧设备', '192.0.2.1', '192.0.2.1', '2026-07-14', '2026-07-14')")
        for table in (
            "rail_infra_train_mr", "rail_infra_device_link", "rail_infra_ac_service",
            "rail_infra_node_name", "rail_infra_node_project", "rail_infra_device_project",
            "rail_infra_train", "rail_infra_node", "rail_infra_project",
        ):
            conn.execute(f"DROP TABLE {table}")
    assert not RailInfrastructureRepository(database).read().schema_available
    database.initialize(startup_policy="production_safe")
    assert not RailInfrastructureRepository(database).read().schema_available
    database.initialize()
    database.initialize()
    facts = RailInfrastructureRepository(database).read()
    assert facts.schema_available
    assert facts.devices[0]["device_uuid"] == "legacy"
    with closing(database.connect_readonly()) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_v5_organization_remains_readable_without_v6_ap_assignment_table(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) "
            "VALUES ('legacy-cocc','cocc','COCC','既有控制中心')"
        )
        conn.execute("DROP TABLE rail_infra_ap_assignment")
        conn.execute(
            "UPDATE schema_metadata SET value='5' "
            "WHERE key='rail_infrastructure_schema_version'"
        )

    before = hashlib.sha256(database.path.read_bytes()).hexdigest()
    facts = RailInfrastructureRepository(database).read()
    after = hashlib.sha256(database.path.read_bytes()).hexdigest()

    assert not facts.schema_available
    assert next(node for node in facts.nodes if node["uid"] == "legacy-cocc")["name"] == "既有控制中心"
    assert after == before


def test_station_device_affiliation_projects_organization_and_rejects_legacy_conflict(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO schema_metadata(key,value,created_at,updated_at) "
            "VALUES ('rail_organization_initialized_v1','device_groups','t','t')"
        )
        conn.execute(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) "
            "VALUES ('station-a','station','0101','车站A')"
        )
        conn.execute(
            "INSERT INTO ap_extension_points(site_id,belong_type,station_id,station_name,"
            "ap_point_code,raw_payload_json,created_at,updated_at) "
            "VALUES ('demo','__base_station__','base-a','车站A','-',"
            "'{\"node_uid\":\"station-a\",\"node_type\":\"station\"}','t','t')"
        )
        for device_uuid, station_id in (("switch-a", ""), ("switch-conflict", "base-b")):
            conn.execute(
                "INSERT INTO devices(device_uuid,name,device_type,"
                "primary_address,normalized_primary_address,created_at,updated_at) "
                "VALUES (?,?, 'SW', ?, ?, 't', 't')",
                (device_uuid, device_uuid, f"192.0.2.{1 if not station_id else 2}", f"192.0.2.{1 if not station_id else 2}"),
            )
            conn.execute(
                "INSERT INTO rail_device_engineering(device_uuid,station_id,station_name,updated_at) "
                "VALUES (?,?, '', 't')",
                (device_uuid, station_id),
            )
            conn.execute(
                "INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES ('station-a',?)",
                (device_uuid,),
            )

    affiliations = RailInfrastructureRepository(database).station_device_affiliations()

    assert affiliations["switch-a"].status == "matched"
    assert affiliations["switch-a"].station_id == "base-a"
    assert affiliations["switch-a"].station_name == "车站A"
    assert affiliations["switch-conflict"].status == "conflict"
    assert affiliations["switch-conflict"].station_id == ""
    assert affiliations["switch-conflict"].reason == "LEGACY_ORGANIZATION_STATION_CONFLICT"


def test_station_device_affiliation_uses_unique_legacy_station_id_for_stale_node_uid(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO schema_metadata(key,value,created_at,updated_at) "
            "VALUES ('rail_organization_initialized_v1','device_groups','t','t')"
        )
        conn.execute(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) "
            "VALUES ('canonical-station','station','0101','车站A')"
        )
        conn.execute(
            "INSERT INTO ap_extension_points(site_id,belong_type,station_id,station_name,"
            "ap_point_code,raw_payload_json,created_at,updated_at) "
            "VALUES ('demo','__base_station__','base-a','车站A','-',"
            "'{\"node_uid\":\"stale-station\",\"node_type\":\"station\"}','t','t')"
        )
        conn.execute(
            "INSERT INTO devices(device_uuid,name,device_type,"
            "primary_address,normalized_primary_address,created_at,updated_at) "
            "VALUES ('switch-a','交换机A','SW',"
            "'192.0.2.1','192.0.2.1','t','t')"
        )
        conn.execute(
            "INSERT INTO rail_device_engineering(device_uuid,station_id,station_name,updated_at) "
            "VALUES ('switch-a','base-a','车站A','t')"
        )
        conn.execute(
            "INSERT INTO rail_infra_device_link(node_uid,device_uuid) "
            "VALUES ('canonical-station','switch-a')"
        )

    affiliation = RailInfrastructureRepository(database).station_device_affiliations()["switch-a"]

    assert affiliation.status == "matched"
    assert affiliation.station_id == "base-a"
    assert affiliation.station_name == "车站A"


def test_station_device_affiliation_projects_depot_and_parking_yard_links(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO schema_metadata(key,value,created_at,updated_at) "
            "VALUES ('rail_organization_initialized_v1','device_groups','t','t')"
        )
        conn.executemany(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) "
            "VALUES (?,?,?,?)",
            [
                ("depot-a", "depot", "15", "车辆段A"),
                ("parking-a", "parking_yard", "16", "停车场A"),
            ],
        )
        conn.executemany(
            "INSERT INTO ap_extension_points(site_id,belong_type,station_id,station_name,"
            "ap_point_code,raw_payload_json,created_at,updated_at) "
            "VALUES ('demo','__base_station__',?,?,?,?,'t','t')",
            [
                ("depot-id", "车辆段A", "-", '{"node_uid":"depot-a","node_type":"depot"}'),
                ("parking-id", "停车场A", "-", '{"node_uid":"parking-a","node_type":"parking_lot"}'),
            ],
        )
        for device_uuid, node_uid, address in (
            ("switch-depot", "depot-a", "192.0.2.10"),
            ("switch-parking", "parking-a", "192.0.2.11"),
        ):
            conn.execute(
                "INSERT INTO devices(device_uuid,name,device_type,primary_address,"
                "normalized_primary_address,created_at,updated_at) "
                "VALUES (?,?,'SW',?,?, 't','t')",
                (device_uuid, device_uuid, address, address),
            )
            conn.execute(
                "INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES (?,?)",
                (node_uid, device_uuid),
            )

    affiliations = RailInfrastructureRepository(database).station_device_affiliations()

    assert affiliations["switch-depot"].status == "matched"
    assert affiliations["switch-depot"].station_id == "depot-id"
    assert affiliations["switch-parking"].status == "matched"
    assert affiliations["switch-parking"].station_id == "parking-id"


def test_node_history_trigger_requires_deleted_tombstone_before_physical_delete(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) "
            "VALUES ('protected-depot','depot','922','受保护车辆段')"
        )
        conn.execute(
            "INSERT INTO rail_infra_relation_history "
            "(event_id,relation_type,relation_id,action,source_uid,changed_at) "
            "VALUES ('history-1','organization_node','protected-depot','create',"
            "'protected-depot','2026-12-04')"
        )
        with pytest.raises(sqlite3.IntegrityError, match="RELATION_HISTORY_PROTECTED"):
            conn.execute(
                "DELETE FROM rail_infra_node WHERE node_uid='protected-depot'"
            )
        conn.execute(
            "INSERT INTO rail_infra_relation_state "
            "(relation_id,relation_type,source_uid,target_uid,state_json) "
            "VALUES ('protected-depot-state','organization_node','protected-depot','',"
            "'{\"lifecycle_state\":\"deleted\"}')"
        )
        conn.execute("DELETE FROM rail_infra_node WHERE node_uid='protected-depot'")
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_relation_history WHERE event_id='history-1'"
        ).fetchone()[0] == 1


def test_stable_nodes_multiple_projects_and_exact_device_projection(tmp_path):
    paths, db_path = build_rail_transit_base_data_fixture(tmp_path)
    database = Database(db_path)
    with closing(database.connect()) as conn, conn:
        conn.executescript("""
            INSERT INTO rail_infra_node VALUES
                ('node-101', 'station', '0101', '大道站'),
                ('node-102', 'depot', '0102', '实验车辆段'),
                ('center-1', 'cocc', '', '控制中心');
            INSERT INTO rail_infra_node_name VALUES
                ('name-1', 'node-101', '大道东站', 'engineering', '工程图纸', '2020-01-01', '2024-01-01'),
                ('name-2', 'node-101', '东站', 'historical', '运营记录', NULL, NULL);
            INSERT INTO rail_infra_project VALUES ('phase-1', '初建', '一期'), ('phase-2', '扩建', '二期');
            INSERT INTO rail_infra_node_project VALUES ('node-101','phase-1'), ('node-101','phase-2');
            INSERT INTO devices (device_uuid, name, device_type, primary_address, created_at, updated_at) VALUES
                ('infra-switch-1', 'SW-1', 'switch', '192.0.2.10', '2026-07-14', '2026-07-14'),
                ('switch-guess', '大道站-SW', 'switch', '192.0.2.11', '2026-07-14', '2026-07-14'),
                ('infra-ac-1', 'AC-1', 'wireless_controller', '192.0.2.12', '2026-07-14', '2026-07-14');
            INSERT INTO rail_device_engineering(device_uuid, project_phase, updated_at)
                VALUES ('infra-switch-1', 'phase_2', '2026-07-14');
            UPDATE devices SET work_scope_status='excluded' WHERE device_uuid='infra-switch-1';
            INSERT INTO device_facts(device_uuid, model, collected_at, updated_at) VALUES
                ('infra-switch-1', 'SW-Test', '2026-07-14', '2026-07-14');
            INSERT INTO rail_infra_device_link VALUES
                ('node-101', 'infra-switch-1', '车站交换机', NULL),
                ('center-1', 'infra-ac-1', '无线控制器', NULL);
            INSERT INTO rail_infra_ac_service VALUES ('infra-ac-1', 'node-101'), ('infra-ac-1', 'node-102');
            UPDATE rail_infra_node SET official_name='大道开通站' WHERE node_uid='node-101';
        """)
    source = RailTransitBaseDataQueryService(paths)
    result = source.infrastructure("demo")
    station = next(node for node in result.nodes if node.uid == "node-101")
    center = next(node for node in result.nodes if node.uid == "center-1")
    assert (station.code, station.name) == ("0101", "大道开通站")
    assert {alias.name for alias in station.aliases} == {"大道东站", "东站"}
    assert {project.project_id for project in station.projects} == {"phase-1", "phase-2"}
    assert [device.device_uuid for device in station.devices] == ["infra-switch-1"]
    assert all(device.device_role != "wireless_controller" for device in station.devices)
    assert station.devices[0].primary_address == "192.0.2.10"
    assert station.devices[0].model == "SW-Test"
    assert station.devices[0].project_phase == "phase_2"
    assert station.devices[0].work_scope_status == "excluded"
    assert center.ac_service_stations == ["0101 大道开通站", "0102 实验车辆段"]
    controller = next(device for device in center.devices if device.device_uuid == "infra-ac-1")
    assert controller.service_stations == ["0101 大道开通站", "0102 实验车辆段"]
    assert any(device.device_uuid == "switch-guess" for device in result.unassociated_devices)
    assert not any(node.name == "车站A" for node in result.nodes)
    assert "private-pass" not in result.model_dump_json()
    app = create_app(paths=paths, frontend_dist=tmp_path / "missing")
    app.state.feature_gate.features["module.rail_base_data"] = {"enabled": True, "visible": True}
    with TestClient(app) as client:
        response = client.get("/api/rail-transit/base-data/infrastructure?site_id=demo")
        assert response.status_code == 200
        assert response.json()["device_count"] == result.device_count


def test_base_data_station_rename_updates_initialized_organization_and_keeps_history(tmp_path):
    paths, db_path = build_rail_transit_base_data_fixture(tmp_path)
    query = RailTransitBaseDataQueryService(paths)
    station = query.list_stations("demo", page_size=200).items[0]
    database = Database(db_path)
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) VALUES (?,?,?,?)",
            (station.node_uid, "station", station.code, station.name),
        )
        conn.execute(
            "INSERT INTO schema_metadata(key,value,created_at,updated_at) VALUES "
            "('rail_organization_initialized_v1','test','2026-12-04','2026-12-04')"
        )

    from netconsole.repositories.rail_transit_base_data_repository import (
        RailTransitBaseDataRepository,
    )

    repository = RailTransitBaseDataRepository(paths)
    repository.apply_base_data_changes(
        "demo",
        repository.base_data_revision("demo"),
        [{
            "entity_type": "station",
            "action": "update",
            "entity_id": station.id,
            "values": {
                **station.model_dump(),
                "old_name": station.name,
                "name": "开通名称站",
            },
        }],
    )

    renamed = next(node for node in query.infrastructure("demo").nodes if node.uid == station.node_uid)
    assert renamed.name == "开通名称站"
    assert station.name in {alias.name for alias in renamed.aliases}
    assert next(alias for alias in renamed.aliases if alias.name == station.name).source == "base_data"


def test_train_unlink_ends_current_mapping_and_preserves_historical_identity(tmp_path):
    paths, db_path = build_rail_transit_base_data_fixture(tmp_path)
    database = Database(db_path)
    with closing(database.connect()) as conn, conn:
        conn.execute("INSERT INTO rail_infra_train VALUES ('train-01', '01', '列车01')")
        conn.execute(
            "INSERT INTO rail_infra_train_mr VALUES ('assign-1', 'train-01', 'mr-01-ct', 'CT', '2026-07-14', NULL)"
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute(
                "INSERT INTO rail_infra_train_mr VALUES ('assign-2', 'train-01', 'mr-01-cw', 'CT', '2026-07-14', NULL)"
            )
    from netconsole.repositories.rail_transit_base_data_repository import (
        RailTransitBaseDataConstraintError,
        RailTransitBaseDataRepository,
    )

    legacy_repository = RailTransitBaseDataRepository(paths)
    with pytest.raises(RailTransitBaseDataConstraintError, match="设备管理"):
        legacy_repository.apply_base_data_changes(
            "demo", legacy_repository.base_data_revision("demo"), [{
                "entity_type": "vehicle_mr", "action": "delete", "entity_id": "mr-01-ct",
            }],
        )
    repository = RailInfrastructureRepository(database)
    source = RailTransitBaseDataQueryService(paths)
    before = source.get_mr("demo", "mr-01-ct")
    assert before is not None
    assert not repository.end_train_mr_assignment("assign-1", "mr-01-cw", "2026-07-15")
    assert repository.end_train_mr_assignment("assign-1", "mr-01-ct", "2026-07-15")
    assert not repository.end_train_mr_assignment("assign-1", "mr-01-ct", "2026-07-16")
    with closing(database.connect_readonly()) as conn:
        assert conn.execute("SELECT active_to FROM rail_infra_train_mr").fetchone()[0] == "2026-07-15"
        assert conn.execute("SELECT COUNT(*) FROM devices WHERE device_uuid='mr-01-ct'").fetchone()[0] == 1
    assert source.get_mr("demo", "mr-01-ct") is None
    from netconsole.repositories.rail_relationship_repository import RailRelationshipRepository
    historical = RailRelationshipRepository(paths).list_current(
        "demo", relationship_type="train_mr", at_time="2026-07-14T12:00:00Z")
    assert historical.items[0].target_uid == "mr-01-ct"
    assert source.get_mr("demo", "mr-01-cw") is not None
    train = next(node for node in source.infrastructure("demo").nodes if node.uid == "train-01")
    assert train.devices == []


def test_organization_initializes_once_and_later_assets_require_link(tmp_path):
    paths, db_path = build_rail_transit_base_data_fixture(tmp_path)
    database = Database(db_path)
    with closing(database.connect()) as conn, conn:
        group_id = conn.execute(
            "INSERT INTO device_groups(site_id, name, created_at, updated_at) "
            "VALUES ('demo', 'COCC', '2026-11-25', '2026-11-25')"
        ).lastrowid
        conn.execute("UPDATE devices SET group_id=? WHERE device_uuid='mr-01-ct'", (group_id,))
        conn.execute(
            "INSERT INTO devices(device_uuid, name, device_type, group_id, primary_address, created_at, updated_at) "
            "VALUES ('first-sw', 'CORE-SW', 'switch', ?, '192.0.2.51', '2026-11-25', '2026-11-25')",
            (group_id,),
        )
    from netconsole.application.rail_transit.infrastructure_application_service import (
        RailInfrastructureApplicationService,
    )

    service = RailInfrastructureApplicationService(
        RailTransitBaseDataQueryService(paths), None,
        guard=BaseDataWriteGuard(paths, feature_enabled=True, write_enabled=True, real_write_enabled=True),
        resolve_site=lambda site: site,
    )
    assert not service.infrastructure("demo").organization_initialized
    first = service.initialize("demo")
    assert first.organization_initialized
    center = next(node for node in first.nodes if node.kind == "cocc")
    assert [device.device_uuid for device in center.devices] == ["first-sw"]
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO devices(device_uuid, name, device_type, group_id, primary_address, created_at, updated_at) "
            "VALUES ('new-sw', 'NEW-SW', 'switch', ?, '192.0.2.52', '2026-11-25', '2026-11-25')",
            (group_id,),
        )
    repeated = service.initialize("demo")
    assert [node.uid for node in repeated.nodes if node.kind == "cocc"] == [center.uid]
    assert "new-sw" in {device.device_uuid for device in repeated.unassociated_devices}

    from netconsole.models.api.rail_infrastructure import OrganizationNodeRequest

    rename_revision = service.organization_catalog("demo").revision
    rename = OrganizationNodeRequest(
        revision=rename_revision, node_uid=center.uid, kind="cocc", name="控制中心验收",
    )
    with pytest.raises(RelationshipError, match="明确确认"):
        service.save_organization_node("demo", rename)
    rename = rename.model_copy(update={"explicit_confirmation": True})
    assert service.save_organization_node("demo", rename) == center.uid
    renamed = next(node for node in service.infrastructure("demo").nodes if node.uid == center.uid)
    assert renamed.name == "控制中心验收"
    assert center.name in {alias.name for alias in renamed.aliases}
    assert [device.device_uuid for device in renamed.devices] == ["first-sw"]

    with closing(database.connect()) as conn, conn:
        conn.execute("INSERT INTO rail_infra_project VALUES ('p1', '一期工程', '一期'), ('p2', '二期工程', '二期')")
    before = service.organization_catalog("demo")
    missing_project = OrganizationBatchRequest(
        revision=before.revision,
        device_uuids=["new-sw"],
        construction_stage="phase_1",
        debugging_status="included",
    )
    missing_project_preview = service.change_organization_assets(
        "demo", missing_project, preview=True,
    )
    assert not missing_project_preview.failures
    assert missing_project_preview.changes[0].after.project_ids == []
    assert missing_project_preview.changes[0].after.legacy_project_phase == "phase_1"
    assert missing_project_preview.changes[0].after.legacy_debugging_status == "included"
    service.change_organization_assets(
        "demo", missing_project.model_copy(update={"explicit_confirmation": True}), preview=False,
    )
    saved_without_project = next(
        device for device in service.organization_catalog("demo").devices if device.device_uuid == "new-sw"
    )
    assert saved_without_project.project_ids == []
    assert (saved_without_project.legacy_project_phase, saved_without_project.legacy_debugging_status) == (
        "phase_1", "included",
    )
    before = service.organization_catalog("demo")
    request = OrganizationBatchRequest(
        revision=before.revision, device_uuids=["new-sw", "mr-01-ct"], node_uid=center.uid,
        add_projects=["p1", "p2"], property_project_ids=["p1"],
        construction_stage="phase_1", debugging_status="excluded",
    )
    preview = service.change_organization_assets("demo", request, preview=True)
    assert preview.changes[0].after.project_ids == ["p1", "p2"]
    assert [(failure.device_uuid, failure.code) for failure in preview.failures] == [
        ("mr-01-ct", "RELATION_INVALID")
    ]
    assert service.organization_catalog("demo") == before
    with pytest.raises(RelationshipError, match="明确确认"):
        service.change_organization_assets("demo", request, preview=False)
    result = service.change_organization_assets(
        "demo", request.model_copy(update={"explicit_confirmation": True}), preview=False
    )
    assert result.changes == preview.changes
    assert result.failures == preview.failures
    updated = next(device for device in service.organization_catalog("demo").devices if device.device_uuid == "new-sw")
    assert (updated.project_ids, updated.node_uids) == (["p1", "p2"], [center.uid])
    assert [item.model_dump() for item in updated.engineering_properties] == [
        {
            "project_id": "p1", "project_name": "一期工程",
            "construction_stage": "phase_1", "debugging_status": "excluded",
        },
        {
            "project_id": "p2", "project_name": "二期工程",
            "construction_stage": "phase_2", "debugging_status": "unspecified",
        },
    ]
    second = OrganizationBatchRequest(
        revision=service.organization_catalog("demo").revision,
        device_uuids=["new-sw"], property_project_ids=["p2"],
        construction_stage="phase_3", debugging_status="included",
        explicit_confirmation=True,
    )
    second_preview = service.change_organization_assets("demo", second, preview=True)
    assert second_preview.changes[0].before.engineering_properties[1].construction_stage == "phase_2"
    service.change_organization_assets("demo", second, preview=False)
    updated = next(device for device in service.organization_catalog("demo").devices if device.device_uuid == "new-sw")
    assert [(item.construction_stage, item.debugging_status) for item in updated.engineering_properties] == [
        ("phase_1", "excluded"), ("phase_3", "included"),
    ]
    with pytest.raises(RelationshipError, match="变化"):
        service.change_organization_assets("demo", request, preview=True)
    with closing(database.connect_readonly()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM rail_infra_relation_audit WHERE operation='organization_assets'").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM rail_infra_relation_history WHERE relation_type='device_node'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM rail_infra_relation_history WHERE relation_type='device_project'").fetchone()[0] == 3
        assert conn.execute("SELECT work_scope_status FROM devices WHERE device_uuid='new-sw'").fetchone()[0] == "included"


def test_station_name_changes_preserve_other_name_identity_and_audit(tmp_path):
    from netconsole.application.rail_transit.infrastructure_application_service import RailInfrastructureApplicationService

    paths, db_path = build_rail_transit_base_data_fixture(tmp_path)
    service = RailInfrastructureApplicationService(
        RailTransitBaseDataQueryService(paths), None,
        guard=BaseDataWriteGuard(paths, feature_enabled=True, write_enabled=True, real_write_enabled=True),
    )
    service.initialize("demo")
    with closing(Database(db_path).connect()) as conn, conn:
        conn.execute("INSERT INTO rail_infra_node VALUES ('legacy-station', 'station', '901', '工程站甲')")
    station = next(node for node in service.infrastructure("demo").nodes if node.uid == "legacy-station")

    def save(**fields):
        request = OrganizationNodeRequest(
            revision=service.organization_catalog("demo").revision, node_uid=station.uid,
            kind="station", explicit_confirmation=True, **fields,
        )
        assert service.save_organization_node("demo", request) == station.uid
        return next(node for node in service.infrastructure("demo").nodes if node.uid == station.uid)

    renamed = save(formal_name="运营站甲", formal_name_source="命名批复")
    assert renamed.engineering_name == station.name
    updated = save(engineering_name="建设站乙")
    assert (updated.name, updated.formal_name, updated.code) == ("运营站甲", "运营站甲", station.code)
    assert updated.devices == station.devices
    assert station.name in {alias.name for alias in updated.aliases}
    pending = save(formal_name="")
    assert pending.name == "建设站乙"
    with closing(Database(db_path).connect_readonly()) as conn:
        assert conn.execute(
            "SELECT count(*) FROM rail_infra_relation_history WHERE relation_type='organization_node' AND source_uid=?",
            (station.uid,),
        ).fetchone()[0] == 3


def test_node_settings_delete_preflight_and_transactional_merge(tmp_path):
    paths, db_path = build_rail_transit_base_data_fixture(tmp_path)
    from netconsole.application.rail_transit.infrastructure_application_service import (
        RailInfrastructureApplicationService,
    )

    service = RailInfrastructureApplicationService(
        RailTransitBaseDataQueryService(paths), None,
        guard=BaseDataWriteGuard(
            paths, feature_enabled=True, write_enabled=True, real_write_enabled=True
        ),
        resolve_site=lambda site: site,
    )
    service.initialize("demo")

    def create_node(name: str, kind: str) -> str:
        request = OrganizationNodeRequest(
            revision=service.organization_catalog("demo").revision,
            kind=kind,
            name=name,
            construction_stage="phase_2",
            debugging_status="included",
            remark="组织治理验收",
            explicit_confirmation=True,
        )
        return service.save_organization_node("demo", request)

    source_uid = create_node("源车辆段", "depot")
    target_uid = create_node("目标车辆段", "depot")
    empty_uid = create_node("待删除停车场", "parking_yard")
    with closing(Database(db_path).connect()) as conn, conn:
        conn.execute(
            "INSERT INTO rail_infra_device_link(node_uid,device_uuid,engineering_role) "
            "VALUES (?, 'mr-01-ct', '测试设备')",
            (source_uid,),
        )

    preflight = service.organization_node_preflight("demo", source_uid)
    assert preflight.status == "REQUIRES_MERGE"
    assert preflight.dependencies[0].items == ["列车01-MR-CT"]
    with pytest.raises(RelationshipError, match="仍有依赖"):
        service.delete_organization_node(
            "demo", source_uid,
            OrganizationNodeOperationRequest(
                revision=preflight.revision, explicit_confirmation=True
            ),
        )

    merged = service.merge_organization_node(
        "demo", source_uid,
        OrganizationNodeOperationRequest(
            revision=service.organization_catalog("demo").revision,
            target_uid=target_uid,
            explicit_confirmation=True,
        ),
    )
    assert merged.status == "MERGED"
    infrastructure = service.infrastructure("demo")
    assert source_uid not in {node.uid for node in infrastructure.nodes}
    target = next(node for node in infrastructure.nodes if node.uid == target_uid)
    assert [device.name for device in target.devices] == ["列车01-MR-CT"]
    assert (target.construction_stage, target.debugging_status) == (
        "phase_2", "included",
    )

    empty_preflight = service.organization_node_preflight("demo", empty_uid)
    assert empty_preflight.can_delete
    with closing(Database(db_path).connect()) as conn, conn:
        conn.execute(
            "UPDATE rail_infra_node SET official_name=official_name WHERE node_uid=?",
            (target_uid,),
        )
    with pytest.raises(RelationshipError, match="重新执行删除预检"):
        service.delete_organization_node(
            "demo",
            empty_uid,
            OrganizationNodeOperationRequest(
                revision=empty_preflight.revision, explicit_confirmation=True
            ),
        )
    empty_preflight = service.organization_node_preflight("demo", empty_uid)
    deleted = service.delete_organization_node(
        "demo", empty_uid,
        OrganizationNodeOperationRequest(
            revision=empty_preflight.revision, explicit_confirmation=True
        ),
    )
    assert deleted.status == "DELETED"
    assert empty_uid not in {node.uid for node in service.infrastructure("demo").nodes}
    with closing(Database(db_path).connect_readonly()) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_node WHERE node_uid IN (?, ?)",
            (source_uid, empty_uid),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_relation_audit "
            "WHERE operation IN ('organization_node_merge','organization_node_delete')"
        ).fetchone()[0] == 2


def test_base_depot_device_reference_can_be_reassigned_then_physically_deleted(tmp_path):
    paths, db_path = build_rail_transit_base_data_fixture(tmp_path)
    database = Database(db_path)
    now = "2026-12-04T08:00:00+00:00"
    source_uid = "depot-node-922"
    target_uid = "depot-node-923"
    source_station_id = "station:7ebcc5a88838"
    target_station_id = "station:target-depot"
    with closing(database.connect()) as conn, conn:
        conn.executemany(
            "INSERT INTO ap_extension_points "
            "(site_id,belong_type,station_id,station_name,raw_payload_json,created_at,updated_at) "
            "VALUES ('demo','__base_station__',?,?,?,?,?)",
            [
                (
                    source_station_id,
                    "922-车辆段",
                    '{"node_uid":"depot-node-922","node_type":"depot","code":"922","source_kind":"device_station_field"}',
                    now,
                    now,
                ),
                (
                    target_station_id,
                    "923-车辆段",
                    '{"node_uid":"depot-node-923","node_type":"depot","code":"923","source_kind":"manual"}',
                    now,
                    now,
                ),
            ],
        )
        conn.execute(
            "INSERT INTO devices "
            "(device_uuid,name,device_type,primary_address,created_at,updated_at) "
            "VALUES ('53b2e961-46e7-49c1-b5a7-a446dd59fcbc','922-车辆段','SW',"
            "'192.0.2.92',?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO rail_device_engineering(device_uuid,station_id,station_name,updated_at) "
            "VALUES ('53b2e961-46e7-49c1-b5a7-a446dd59fcbc',?,?,?)",
            (source_station_id, "922-车辆段", now),
        )

    from netconsole.application.rail_transit.infrastructure_application_service import (
        RailInfrastructureApplicationService,
    )

    service = RailInfrastructureApplicationService(
        RailTransitBaseDataQueryService(paths),
        None,
        guard=BaseDataWriteGuard(
            paths, feature_enabled=True, write_enabled=True, real_write_enabled=True
        ),
        resolve_site=lambda site: site,
    )
    preflight = service.organization_node_preflight("demo", source_uid)
    assert preflight.status == "REQUIRES_MERGE"
    dependency = next(
        item for item in preflight.dependencies if item.kind == "device_station_field"
    )
    assert dependency.items == ["922-车辆段"]
    assert dependency.details[0].device_uuid == "53b2e961-46e7-49c1-b5a7-a446dd59fcbc"
    assert dependency.details[0].archive_path.endswith(
        "/53b2e961-46e7-49c1-b5a7-a446dd59fcbc"
    )

    reassigned = service.reassign_organization_devices(
        "demo",
        source_uid,
        OrganizationDeviceReassignmentRequest(
            revision=preflight.revision,
            device_uuids=["53b2e961-46e7-49c1-b5a7-a446dd59fcbc"],
            target_uid=target_uid,
            explicit_confirmation=True,
        ),
    )
    assert reassigned.moved_count == 1
    assert reassigned.preflight.can_delete
    deleted = service.delete_organization_node(
        "demo",
        source_uid,
        OrganizationNodeOperationRequest(
            revision=reassigned.preflight.revision, explicit_confirmation=True
        ),
    )
    assert deleted.status == "DELETED"

    with closing(database.connect_readonly()) as conn:
        device = conn.execute(
            "SELECT station_id,station_name FROM rail_device_engineering WHERE device_uuid=?",
            ("53b2e961-46e7-49c1-b5a7-a446dd59fcbc",),
        ).fetchone()
        assert tuple(device) == (target_station_id, "923-车辆段")
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_device_link WHERE node_uid=? AND device_uuid=?",
            (target_uid, "53b2e961-46e7-49c1-b5a7-a446dd59fcbc"),
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM ap_extension_points "
            "WHERE belong_type='__base_station__' AND station_id=?",
            (source_station_id,),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_relation_history "
            "WHERE source_uid=? AND relation_type='organization_node'",
            (source_uid,),
        ).fetchone()[0] == 1
        state = conn.execute(
            "SELECT state_json FROM rail_infra_relation_state WHERE source_uid=?",
            (source_uid,),
        ).fetchone()[0]
        assert '"lifecycle_state": "deleted"' in state


def test_base_parking_yard_merge_migrates_station_references_and_removes_source(tmp_path):
    paths, db_path = build_rail_transit_base_data_fixture(tmp_path)
    database = Database(db_path)
    now = "2026-12-04T08:30:00+00:00"
    source_uid = "parking-source"
    target_uid = "parking-target"
    source_station_id = "station:parking-source"
    target_station_id = "station:parking-target"
    with closing(database.connect()) as conn, conn:
        conn.executemany(
            "INSERT INTO ap_extension_points "
            "(site_id,belong_type,station_id,station_name,raw_payload_json,created_at,updated_at) "
            "VALUES ('demo','__base_station__',?,?,?,?,?)",
            [
                (
                    source_station_id,
                    "源停车场",
                    '{"node_uid":"parking-source","node_type":"parking_lot","source_kind":"manual"}',
                    now,
                    now,
                ),
                (
                    target_station_id,
                    "目标停车场",
                    '{"node_uid":"parking-target","node_type":"parking_lot","source_kind":"manual"}',
                    now,
                    now,
                ),
            ],
        )
        conn.execute(
            "INSERT INTO devices "
            "(device_uuid,name,device_type,primary_address,created_at,updated_at) "
            "VALUES ('parking-device','停车场交换机','SW','192.0.2.93',?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO rail_device_engineering(device_uuid,station_id,station_name,updated_at) "
            "VALUES ('parking-device',?,?,?)",
            (source_station_id, "源停车场", now),
        )

    repository = RailInfrastructureRepository(database)
    preflight = repository.organization_node_preflight(source_uid)
    merged = repository.merge_organization_node(
        "demo",
        source_uid,
        OrganizationNodeOperationRequest(
            revision=preflight.revision,
            target_uid=target_uid,
            explicit_confirmation=True,
        ),
    )
    assert merged.status == "MERGED"
    with closing(database.connect_readonly()) as conn:
        assert tuple(
            conn.execute(
                "SELECT station_id,station_name FROM rail_device_engineering WHERE device_uuid='parking-device'"
            ).fetchone()
        ) == (target_station_id, "目标停车场")
        assert conn.execute(
            "SELECT COUNT(*) FROM ap_extension_points "
            "WHERE belong_type='__base_station__' AND station_id=?",
            (source_station_id,),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_node WHERE node_uid=?", (source_uid,)
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_device_link "
            "WHERE node_uid=? AND device_uuid='parking-device'",
            (target_uid,),
        ).fetchone()[0] == 1


def test_ap_engineering_assignment_is_unique_persistent_and_audited(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) "
            "VALUES ('station-a','station','0101','车站A')"
        )
        conn.execute(
            "INSERT INTO ap_identity_entities "
            "(entity_id,site_id,effective_source,identity_status,created_at,updated_at) "
            "VALUES ('ap-identity-1','demo','base','matched','2026-12-04','2026-12-04')"
        )
    repository = RailInfrastructureRepository(database)
    request = ApAssignmentBatchRequest(
        revision=repository.base_revision(),
        ap_identity_entity_ids=["ap-identity-1", "ap-identity-1"],
        station_uid="station-a",
        direction="up",
        section_uid="section-a-b-up",
        area_type="section",
        explicit_confirmation=True,
    )
    preview = repository.change_ap_assignments(
        "demo", request, station_name="车站A",
        valid_sections={"section-a-b-up": ("A-B 上行区间", "increasing", "section")},
        preview=True,
    )
    assert len(preview.changes) == 1
    with closing(database.connect_readonly()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM rail_infra_ap_assignment").fetchone()[0] == 0

    result = repository.change_ap_assignments(
        "demo", request, station_name="车站A",
        valid_sections={"section-a-b-up": ("A-B 上行区间", "increasing", "section")},
        preview=False,
    )
    assert result.revision != request.revision
    assignment = repository.ap_assignments(section_names={"section-a-b-up": "A-B 上行区间"})["ap-identity-1"]
    assert assignment.model_dump(exclude={"updated_at"}) == {
        "ap_identity_entity_id": "ap-identity-1",
        "station_uid": "station-a",
        "station_name": "车站A",
        "direction": "up",
        "section_uid": "section-a-b-up",
        "section_name": "A-B 上行区间",
        "area_type": "section",
    }
    with closing(database.connect_readonly()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM rail_infra_ap_assignment").fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_relation_state WHERE relation_type='ap_engineering_assignment'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_relation_history WHERE relation_type='ap_engineering_assignment'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_relation_audit WHERE operation='ap_engineering_assignment'"
        ).fetchone()[0] == 1

    unassign_request = request.model_copy(update={
        "revision": result.revision,
        "direction": "unspecified",
        "section_uid": "",
        "area_type": "unspecified",
    })
    unassign_preview = repository.change_ap_assignments(
        "demo", unassign_request, station_name="车站A",
        valid_sections={"section-a-b-up": ("A-B 上行区间", "increasing", "section")},
        preview=True,
    )
    assert len(unassign_preview.changes) == 1
    assert unassign_preview.changes[0].before is not None
    assert unassign_preview.changes[0].after is None

    unassign_result = repository.change_ap_assignments(
        "demo", unassign_request, station_name="车站A",
        valid_sections={"section-a-b-up": ("A-B 上行区间", "increasing", "section")},
        preview=False,
    )
    assert "ap-identity-1" not in repository.ap_assignments()
    with closing(database.connect_readonly()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM rail_infra_ap_assignment").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_relation_state WHERE relation_type='ap_engineering_assignment'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT action FROM rail_infra_relation_history WHERE relation_type='ap_engineering_assignment' "
            "ORDER BY changed_at DESC, rowid DESC LIMIT 1"
        ).fetchone()[0] == "terminate"
        assert conn.execute(
            "SELECT COUNT(*) FROM rail_infra_relation_audit WHERE operation='ap_engineering_assignment'"
        ).fetchone()[0] == 2

    no_op = repository.change_ap_assignments(
        "demo", unassign_request.model_copy(update={"revision": unassign_result.revision}),
        station_name="车站A", valid_sections={}, preview=False,
    )
    assert not no_op.changes
    assert no_op.revision == unassign_result.revision


def test_ap_engineering_assignment_rejects_unconfirmed_identity_and_direction_mismatch(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute("INSERT INTO rail_infra_node VALUES ('station-a','station','0101','车站A')")
        conn.execute(
            "INSERT INTO ap_identity_entities "
            "(entity_id,site_id,effective_source,identity_status,created_at,updated_at) "
            "VALUES ('ap-conflict','demo','base','conflict','2026-12-04','2026-12-04')"
        )
    repository = RailInfrastructureRepository(database)
    mismatch = ApAssignmentBatchRequest(
        revision=repository.base_revision(), ap_identity_entity_ids=["ap-conflict"],
        station_uid="station-a", direction="down", section_uid="section-up",
        area_type="section", explicit_confirmation=True,
    )
    with pytest.raises(RelationshipError, match="方向配置不一致"):
        repository.change_ap_assignments(
            "demo", mismatch, station_name="车站A",
            valid_sections={"section-up": ("A-B 上行区间", "increasing", "section")}, preview=True,
        )
    unconfirmed = mismatch.model_copy(update={"direction": "up"})
    result = repository.change_ap_assignments(
        "demo", unconfirmed, station_name="车站A",
        valid_sections={"section-up": ("A-B 上行区间", "increasing", "section")}, preview=True,
    )
    assert not result.changes
    assert result.failures[0].code == "AP_IDENTITY_UNCONFIRMED"


def test_ap_special_area_requires_not_applicable_direction(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute("INSERT INTO rail_infra_node VALUES ('station-a','station','0101','车站A')")
        conn.execute(
            "INSERT INTO ap_identity_entities "
            "(entity_id,site_id,effective_source,identity_status,created_at,updated_at) "
            "VALUES ('ap-1','demo','base','matched','2026-12-04','2026-12-04')"
        )
    repository = RailInfrastructureRepository(database)
    request = ApAssignmentBatchRequest(
        revision=repository.base_revision(), ap_identity_entity_ids=["ap-1"],
        station_uid="station-a", direction="up", section_uid="stabling-a",
        area_type="stabling", explicit_confirmation=True,
    )
    with pytest.raises(RelationshipError, match="方向必须为不适用"):
        repository.change_ap_assignments(
            "demo", request, station_name="车站A",
            valid_sections={"stabling-a": ("车站A存车线", "none", "stabling")}, preview=True,
        )


def test_ap_runtime_context_core_serves_distinct_client_processes(tmp_path):
    import json
    import socket
    import subprocess
    import sys
    from threading import Thread
    from time import monotonic, sleep

    import uvicorn

    from netconsole.core.paths import PathResolver
    from netconsole.services.ap_identity import ApIdentityMapService

    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    database = Database(paths.site_db_path("demo"))
    database.initialize()
    expected = ApIdentityMapService(database).publish_collection("test_clients").revision
    app = create_app(paths=paths, frontend_dist=tmp_path / "missing")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{sock.getsockname()[1]}/api/rail-transit/infrastructure/ap-runtime-context?site_id=demo&mac=00:11:22:33:44:55"
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
    thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    child = """
import json, sys, time, urllib.request
deadline = time.monotonic() + 5
while time.monotonic() < deadline:
    with urllib.request.urlopen(sys.argv[1], timeout=2) as response:
        data = json.load(response)
    if data["contexts"]:
        print(json.dumps(data))
        break
    time.sleep(0.02)
else:
    raise SystemExit("context lookup timed out")
"""
    try:
        deadline = monotonic() + 5
        while not server.started and monotonic() < deadline:
            sleep(0.01)
        assert server.started
        first = json.loads(subprocess.check_output([sys.executable, "-c", child, url], timeout=8))
        second = json.loads(subprocess.check_output([sys.executable, "-c", child, url], timeout=8))
        assert first == second
        assert first["revision"] == expected
        assert "001122334455" in first["contexts"]
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        app.state.rail_infrastructure_application_service.close_runtime_contexts()
        sock.close()
