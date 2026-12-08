import json
import sqlite3

import pytest

from netconsole.models.api.rail_ap_design import PublishedDesignPoint
from netconsole.models.api.rail_infrastructure import InfrastructureNodeDTO
from netconsole.models.api.rail_transit_base_data import StationDTO
from netconsole.services.rail_transit.ap_design_interval_labels import DesignIntervalLabels

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.repositories.rail_transit_base_data_repository import RailTransitBaseDataRepository
from netconsole.services.rail_transit.base_data_query_service import RailTransitBaseDataQueryService
from netconsole.services.ap_identity.query_service import ApIdentityMapService
from scripts.maintenance.preview_rail_section_recovery import apply_section_recovery, section_recovery_plan


def test_section_recovery_is_idempotent_for_the_same_evidence(tmp_path):
    paths = PathResolver(data_root=tmp_path)
    database_path = paths.site_db_path("demo")
    database_path.parent.mkdir(parents=True)
    Database(database_path).initialize()
    repository = RailTransitBaseDataRepository(paths)
    with sqlite3.connect(":memory:") as connection:
        connection.execute("CREATE TABLE rail_ap_design_version(id,status,data_json)")
        connection.execute("CREATE TABLE rail_ap_design_point(version_id,data_json)")
        connection.execute("CREATE TABLE rail_infra_node(node_uid,node_type,code,official_name)")
        stations = []
        for design_id, uid, name, mileage in [
            ("from", "node-a", "A", 50115),
            ("to", "node-b", "B", 51370),
        ]:
            connection.execute("INSERT INTO rail_infra_node VALUES(?,'station',?,?)", (uid, uid, name))
            stations.append({
                "id": design_id, "station_uid": uid, "mapped_station_name": name,
                "mapping_status": "resolved", "right_m": mileage, "left_m": mileage,
            })
        connection.execute("INSERT INTO rail_ap_design_version VALUES('v','published',?)",
                           (json.dumps({"stations": stations}),))
        for side, direction in (("right", "up"), ("left", "down")):
            point = dict(side=side, direction=direction,
                         from_station_id="from", to_station_id="to")
            connection.execute("INSERT INTO rail_ap_design_point VALUES('v',?)", (json.dumps(point),))
        revision, changes = section_recovery_plan(connection, "v", "from", "to", repository, "demo", [])
        identity = ApIdentityMapService(Database(database_path))
        identity.ensure_index("test")
        result = apply_section_recovery(repository, database_path, "demo", revision, changes)
        assert result["identity_index_refreshed"]
        assert identity.ensure_index("test") is None
        sections = RailTransitBaseDataQueryService(paths).list_sections("demo").items
        sections.sort(key=lambda item: item.direction_role, reverse=True)
        assert [(item.start_node_uid, item.end_node_uid) for item in sections] == [
            ("node-a", "node-b"), ("node-b", "node-a"),
        ]
        assert {item.line_direction for item in sections} == {"上行", "下行"}
        assert {(item.section_mileage_start_m, item.section_mileage_end_m) for item in sections} == {
            (50115, 51370),
        }
        labels = DesignIntervalLabels([
            InfrastructureNodeDTO(
                uid=uid, name=name, kind="station", source="engineering",
                station=StationDTO(id=uid, node_uid=uid, name=name, sort_order=order),
                sections=sections,
            )
            for order, (uid, name) in enumerate((("node-a", "A"), ("node-b", "B")))
        ])
        for index, mileage in enumerate((50810, 50930)):
            published = PublishedDesignPoint(
                project_id="p", version_id="v", version_number=1,
                point={"id": str(index), "direction": "up", "mileage_m": mileage,
                       "interval_id": "workbook-id", "interval_source": "workbook_station_chainage"},
                from_station_uid="node-a", to_station_uid="node-b",
            )
            section = labels.published_formal_section(published)
            assert section.id == sections[0].id
            assert section.interval_uid == sections[1].interval_uid
            assert (section.start_node_uid, section.end_node_uid) == ("node-a", "node-b")
        manual = sections[0].model_copy(update={"auto_generated": False, "name": "Manual renamed"})
        with pytest.raises(ValueError, match="same endpoints"):
            section_recovery_plan(connection, "v", "from", "to", repository, "demo", [manual])
        assert section_recovery_plan(connection, "v", "from", "to", repository, "demo", sections) == (
            repository.base_data_revision("demo"), [],
        )
