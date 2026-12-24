from __future__ import annotations

import json
from pathlib import Path

from netconsole.core.database import Database
from netconsole.repositories.rail_infrastructure_repository import RailInfrastructureRepository
from netconsole.services.rail_transit.auto_ap_organization import (
    AutomaticApOrganizationService,
)


def _fixture(tmp_path: Path) -> tuple[Database, str, str, str]:
    db_path = tmp_path / "sites" / "hzl10" / "db" / "devices.db"
    db_path.parent.mkdir(parents=True)
    database = Database(db_path)
    database.initialize()
    now = "2026-12-10T00:00:00Z"
    with database.connect() as conn:
        conn.executemany(
            "INSERT INTO devices(device_uuid,name,device_type,primary_address,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?)",
            [
                ("switch-1", "S1", "SWITCH", "10.0.0.1", now, now),
                ("switch-2", "S2", "SWITCH", "10.0.0.2", now, now),
                ("ac-1", "AC1", "AC", "10.0.0.10", now, now),
            ],
        )
        conn.executemany(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) VALUES (?,?,?,?)",
            [("station-1", "station", "S01", "车站一"), ("station-2", "station", "S02", "车站二")],
        )
        conn.execute(
            "INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES ('station-1','switch-1')"
        )
        conn.execute(
            "INSERT INTO ap_identity_entities("
            "entity_id,site_id,effective_ap_name,effective_ap_mac_key,effective_ap_mac_display,"
            "effective_serial_number,ac_ap_uuid,ac_device_uuid,effective_source,identity_status,created_at,updated_at) "
            "VALUES ('entity-1','current','AP-1','001122334455','0011-2233-4455','SER-1',"
            "'ap-1','ac-1','ac','matched',?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO ac_fit_ap_resources(ac_device_uuid,ap_uuid,ap_name,ap_mac,serial_number,collected_at,updated_at) "
            "VALUES ('ac-1','ap-1','AP-1','0011-2233-4455','SER-1',?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO device_lldp_neighbors(device_uuid,local_interface,neighbor_mac,chassis_id,"
            "neighbor_device_uuid,collected_at,updated_at,neighbor_present) "
            "VALUES ('switch-1','Ten-GigabitEthernet1/0/1','0011-2233-4455','0011-2233-4455','ap-1',?,?,1)",
            (now, now),
        )
        conn.commit()
    return database, "entity-1", "switch-1", "switch-2"


def _state(database: Database) -> dict[str, object]:
    with database.connect_readonly() as conn:
        row = conn.execute(
            "SELECT target_uid,state_json FROM rail_infra_relation_state WHERE relation_type='ap_physical'"
        ).fetchone()
    assert row is not None
    return {"target_uid": row["target_uid"], **json.loads(row["state_json"])}


def _history_count(database: Database) -> int:
    with database.connect_readonly() as conn:
        return int(
            conn.execute(
                "SELECT count(*) FROM rail_infra_relation_history WHERE relation_type='ap_physical'"
            ).fetchone()[0]
        )


def test_exact_mac_relation_is_persisted_and_idempotent(tmp_path: Path) -> None:
    database, _entity, _switch, _other = _fixture(tmp_path)
    service = AutomaticApOrganizationService(database)

    first = service.sync("hzl10", device_uuid="switch-1", complete_snapshot=True)
    second = service.sync("hzl10", device_uuid="switch-1", complete_snapshot=True)

    assert first.current_relations == 1
    assert second.history_events == 0
    assert _history_count(database) == 1
    state = _state(database)
    assert state["status"] == "current"
    assert state["target_uid"] == "switch-1"
    assert state["station_uid"] == "station-1"
    assert state["source"] == "exact_mac"
    readback = RailInfrastructureRepository(database).ap_physical_relations(
        statuses={"current"}
    )
    assert len(readback) == 1
    assert readback[0]["ap_uuid"] == "ap-1"
    assert readback[0]["switch_name"] == "S1"


def test_interface_aliases_share_one_stable_physical_relation(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO device_lldp_neighbors(device_uuid,local_interface,neighbor_mac,chassis_id,"
            "neighbor_device_uuid,collected_at,updated_at,neighbor_present) "
            "VALUES ('switch-1','XGE1/0/1','0011-2233-4455','0011-2233-4455','ap-1',?,?,1)",
            ("2026-12-10T00:01:00Z", "2026-12-10T00:01:00Z"),
        )
        conn.commit()

    service = AutomaticApOrganizationService(database)
    result = service.sync("hzl10", device_uuid=switch, complete_snapshot=True)

    assert result.current_relations == 1
    assert result.pending == 0
    assert result.conflicts == 0
    assert _history_count(database) == 1
    assert _state(database)["interface_name"] == "Ten-GigabitEthernet1/0/1"


def test_physical_relation_is_hidden_when_ap_identity_is_retired(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    service = AutomaticApOrganizationService(database)
    service.sync("hzl10", device_uuid=switch, complete_snapshot=True)

    with database.connect() as conn:
        conn.execute("DELETE FROM ap_identity_entities WHERE entity_id='entity-1'")
        conn.commit()

    assert RailInfrastructureRepository(database).ap_physical_relations(
        statuses={"current"}
    ) == []


def test_current_physical_relation_is_hidden_when_switch_is_missing(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    service = AutomaticApOrganizationService(database)
    service.sync("hzl10", device_uuid=switch, complete_snapshot=True)

    with database.connect() as conn:
        conn.execute(
            "UPDATE rail_infra_relation_state SET target_uid='missing-switch' "
            "WHERE relation_type='ap_physical'"
        )
        conn.commit()

    assert RailInfrastructureRepository(database).ap_physical_relations(
        statuses={"current"}
    ) == []


def test_current_physical_relation_is_hidden_when_identity_is_unconfirmed(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    service = AutomaticApOrganizationService(database)
    service.sync("hzl10", device_uuid=switch, complete_snapshot=True)

    with database.connect() as conn:
        conn.execute(
            "UPDATE ap_identity_entities SET identity_status='ambiguous' WHERE entity_id='entity-1'"
        )
        conn.commit()

    assert RailInfrastructureRepository(database).ap_physical_relations(
        statuses={"current"}
    ) == []


def test_missing_lldp_local_interface_stays_pending(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    with database.connect() as conn:
        conn.execute(
            "UPDATE device_lldp_neighbors SET local_interface='' WHERE device_uuid=?",
            (switch,),
        )
        conn.commit()

    result = AutomaticApOrganizationService(database).sync(
        "hzl10", device_uuid=switch, complete_snapshot=True
    )

    assert result.pending == 1
    state = _state(database)
    assert state["status"] == "pending"
    assert state["conflict_reason"] == "LOCAL_INTERFACE_MISSING"


def test_depot_lldp_is_included_in_physical_relation_scope(tmp_path: Path) -> None:
    database, _entity, _switch, other = _fixture(tmp_path)
    now = "2026-12-10T00:00:00Z"
    with database.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO schema_metadata(key,value,created_at,updated_at) "
            "VALUES ('rail_organization_initialized_v1','1',?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) "
            "VALUES ('depot-1','depot','D01','车辆段一')"
        )
        conn.execute(
            "INSERT INTO ap_extension_points(site_id,belong_type,station_id,station_name,"
            "raw_payload_json,created_at,updated_at) VALUES ('hzl10','__base_station__',"
            "'D01','车辆段一','{\"node_uid\":\"depot-1\",\"node_type\":\"depot\"}',?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES ('depot-1',?)",
            (other,),
        )
        conn.execute(
            "INSERT INTO device_lldp_neighbors(device_uuid,local_interface,neighbor_mac,chassis_id,"
            "neighbor_device_uuid,collected_at,updated_at,neighbor_present) "
            "VALUES (?, 'Ten-GigabitEthernet1/0/2','0011-2233-4466','0011-2233-4466','ap-2',?,?,1)",
            (other, now, now),
        )
        conn.execute(
            "INSERT INTO ap_identity_entities(entity_id,site_id,effective_ap_name,effective_ap_mac_key,"
            "effective_ap_mac_display,effective_serial_number,ac_ap_uuid,ac_device_uuid,effective_source,"
            "identity_status,created_at,updated_at) VALUES ('entity-2','current','AP-2','001122334466',"
            "'0011-2233-4466','SER-2','ap-2','ac-1','ac','matched',?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO ac_fit_ap_resources(ac_device_uuid,ap_uuid,ap_name,ap_mac,serial_number,"
            "collected_at,updated_at) VALUES ('ac-1','ap-2','AP-2','0011-2233-4466','SER-2',?,?)",
            (now, now),
        )
        conn.commit()

    result = AutomaticApOrganizationService(database).sync(
        "hzl10", device_uuid=other, complete_snapshot=True
    )

    assert result.scanned_rows == 1
    assert result.current_relations == 1
    with database.connect_readonly() as conn:
        row = conn.execute(
            "SELECT state_json FROM rail_infra_relation_state WHERE relation_type='ap_physical' "
            "AND source_uid='entity-2'"
        ).fetchone()
    assert row is not None
    assert json.loads(row["state_json"])["station_id"] == "D01"


def test_port_change_and_complete_missing_keep_history_and_last_relation(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    service = AutomaticApOrganizationService(database)
    service.sync("hzl10", device_uuid=switch, complete_snapshot=True)
    with database.connect() as conn:
        conn.execute(
            "UPDATE device_lldp_neighbors SET local_interface='Ten-GigabitEthernet1/0/2'"
        )
        conn.commit()
    changed = service.sync("hzl10", device_uuid=switch, complete_snapshot=True)
    assert changed.history_events == 1
    assert _history_count(database) == 2
    assert _state(database)["interface_name"].endswith("/2")

    with database.connect() as conn:
        conn.execute(
            "UPDATE device_lldp_neighbors SET neighbor_present=0, first_missing_at='2026-12-10T01:00:00Z'"
        )
        conn.commit()
    missing = service.sync("hzl10", device_uuid=switch, complete_snapshot=True)
    state = _state(database)
    assert missing.historical_relations == 1
    assert state["status"] == "historical"
    assert state["target_uid"] == switch
    assert state["interface_name"].endswith("/2")
    assert _history_count(database) == 3
    first_missing_at = state["last_missing_at"]
    repeated = service.sync("hzl10", device_uuid=switch, complete_snapshot=True)
    assert repeated.history_events == 0
    assert repeated.historical_relations == 1
    assert _history_count(database) == 3
    assert _state(database)["last_missing_at"] == first_missing_at


def test_partial_snapshot_does_not_mark_relation_missing(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    service = AutomaticApOrganizationService(database)
    service.sync("hzl10", device_uuid=switch, complete_snapshot=True)
    with database.connect() as conn:
        conn.execute("UPDATE device_lldp_neighbors SET neighbor_present=0")
        conn.commit()
    result = service.sync("hzl10", device_uuid=switch, complete_snapshot=False)
    assert result.historical_relations == 0
    assert _state(database)["status"] == "current"
    assert _history_count(database) == 1


def test_manual_relation_is_not_overwritten_by_new_observation(tmp_path: Path) -> None:
    database, entity, switch, other = _fixture(tmp_path)
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES ('station-2','switch-2')"
        )
        conn.execute(
            "UPDATE device_lldp_neighbors SET device_uuid=?, local_interface='GigabitEthernet1/0/9'",
            (other,),
        )
        state = {
            "entity_id": entity,
            "status": "current",
            "ownership_mode": "manual",
            "switch_device_uuid": switch,
            "target_uid": switch,
            "interface_name": "Ten-GigabitEthernet1/0/1",
            "station_uid": "station-1",
            "station_id": "S01",
            "station_name": "车站一",
            "source": "manual",
        }
        conn.execute(
            "INSERT INTO rail_infra_relation_state(relation_id,relation_type,source_uid,target_uid,state_json) "
            "VALUES ('manual-1','ap_physical',?,?,?)",
            (entity, switch, json.dumps(state, ensure_ascii=False)),
        )
        conn.commit()
    result = AutomaticApOrganizationService(database).sync("hzl10")
    assert result.conflicts == 1
    state = _state(database)
    assert state["ownership_mode"] == "manual"
    assert state["target_uid"] == switch
    assert state["interface_name"].endswith("/1")
    assert state["status"] == "conflict"


def test_ambiguous_station_ownership_is_pending_without_guessing(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES ('station-2',?)",
            (switch,),
        )
        conn.commit()
    result = AutomaticApOrganizationService(database).sync("hzl10", device_uuid=switch)
    assert result.pending == 1
    state = _state(database)
    assert state["status"] == "pending"
    assert state["target_uid"] == ""
    assert state["conflict_reason"] == "MULTIPLE_PHYSICAL_CANDIDATES"


def test_scoped_sync_keeps_cross_switch_candidates_for_same_ap(tmp_path: Path) -> None:
    database, _entity, switch, other = _fixture(tmp_path)
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES ('station-1',?)",
            (other,),
        )
        conn.execute(
            "INSERT INTO device_lldp_neighbors(device_uuid,local_interface,neighbor_mac,chassis_id,"
            "neighbor_device_uuid,collected_at,updated_at,neighbor_present) "
            "VALUES (?, 'Ten-GigabitEthernet1/0/2','0011-2233-4455','0011-2233-4455','ap-1',?,?,1)",
            (other, "2026-12-10T00:00:00Z", "2026-12-10T00:00:00Z"),
        )
        conn.commit()
    result = AutomaticApOrganizationService(database).sync(
        "hzl10", device_uuid=switch, complete_snapshot=True
    )
    assert result.pending == 1
    state = _state(database)
    assert state["status"] == "pending"
    assert state["conflict_reason"] == "MULTIPLE_PHYSICAL_CANDIDATES"


def test_relation_uses_canonical_stable_station_id(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    with database.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO schema_metadata(key,value,created_at,updated_at) "
            "VALUES ('rail_organization_initialized_v1','1',?,?)",
            ("2026-12-10T00:00:00Z", "2026-12-10T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO ap_extension_points(site_id,belong_type,station_id,station_name,"
            "raw_payload_json,created_at,updated_at) VALUES ('hzl10','__base_station__',?,?,?, ?,?)",
            (
                "OFFICIAL-S01",
                "权威车站一",
                '{"node_uid":"station-1"}',
                "2026-12-10T00:00:00Z",
                "2026-12-10T00:00:00Z",
            ),
        )
        conn.commit()
    AutomaticApOrganizationService(database).sync(
        "hzl10", device_uuid=switch, complete_snapshot=True
    )
    state = _state(database)
    assert state["station_id"] == "OFFICIAL-S01"
    assert state["station_id"] != "S01"


def test_missing_stable_station_id_stays_unconfirmed(tmp_path: Path) -> None:
    database, _entity, switch, _other = _fixture(tmp_path)
    with database.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO schema_metadata(key,value,created_at,updated_at) "
            "VALUES ('rail_organization_initialized_v1','1',?,?)",
            ("2026-12-10T00:00:00Z", "2026-12-10T00:00:00Z"),
        )
        conn.commit()
    result = AutomaticApOrganizationService(database).sync(
        "hzl10", device_uuid=switch, complete_snapshot=True
    )
    assert result.pending == 1
    state = _state(database)
    assert state["status"] == "pending"
    assert state["conflict_reason"] == "STABLE_STATION_ID_MISSING"
