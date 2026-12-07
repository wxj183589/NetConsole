from io import BytesIO

from openpyxl import load_workbook

from netconsole.models.api.rail_ap_design import DesignData, PublishedDesignPoint
from netconsole.models.api.rail_infrastructure import InfrastructureNodeDTO
from netconsole.models.api.rail_transit_base_data import SectionDTO, StationDTO
from netconsole.services.rail_transit.ap_design_interval_labels import DesignIntervalLabels
from netconsole.services.rail_transit.ap_design_workbook import read_design_workbook, write_design_workbook


def _station(uid, name, order, sections=()):
    return InfrastructureNodeDTO(
        uid=uid, kind="station", name=name, source="engineering",
        station=StationDTO(id=uid, name=name, sort_order=order), sections=list(sections),
    )


def test_design_interval_labels_follow_organization_and_keep_owner_separate():
    sections = [
        SectionDTO(
            id="up", name="正式名称-上行", interval_uid="formal", line_direction="上行",
            direction_role="increasing", start_node_uid="a", end_node_uid="b",
            section_kind="between_stations", source_kind="generated",
        ),
        SectionDTO(
            id="down", name="正式名称-下行", interval_uid="formal", line_direction="下行",
            direction_role="decreasing", start_node_uid="b", end_node_uid="a",
            section_kind="between_stations", source_kind="generated",
        ),
    ]
    nodes = [_station("a", "甲站", 1, sections), _station("b", "乙站", 2), _station("c", "丙站", 3)]
    point = {
        "id": "p1", "direction": "down", "from_station_id": "d-a", "to_station_id": "d-b",
        "owner_station_id": "d-c", "interval_id": "formal",
    }
    data = DesignData(
        stations=[{"id": f"d-{node.uid}", "station_uid": node.uid} for node in nodes],
        points=[
            point, {**point, "id": "p2", "interval_id": "derived", "interval_source": "workbook_station_chainage"},
            {**point, "id": "p3", "interval_id": "missing"},
            {**point, "id": "p4", "interval_id": "bad", "to_station_id": "d-c",
             "interval_source": "workbook_station_chainage"},
        ],
    )
    labels = DesignIntervalLabels(nodes)
    assert labels.workspace(data) == {
        "p1": "丙站 · 下行 · 正式名称",
        "p2": "丙站 · 下行 · 甲站—乙站区间",
        "p3": "待确定", "p4": "待确定",
    }
    design = PublishedDesignPoint(
        project_id="project", version_id="version", version_number=1, point=point,
        from_station_uid="a", to_station_uid="b", owner_station_uid="c",
    )
    assert labels.published(design) == "丙站 · 下行 · 正式名称"
    assert labels.published_formal_section(design).id == "down"
    imported = design.model_copy(update={"point": {**point, "interval_id": "source", "interval_source": "workbook_station_chainage"}})
    assert labels.published_formal_section(imported).interval_uid == "formal"
    assert labels.published_formal_section(imported.model_copy(update={"to_station_uid": "c"})) is None
    nodes[0].sections[1].name = "改名后的区间"
    assert DesignIntervalLabels(nodes).workspace(data)["p1"] == "丙站 · 下行 · 改名后的区间"


def test_design_interval_label_in_export_and_interval_id_survives_roundtrip():
    point = {
        "id": "d8286ce8-ff05-41da-bd91-2f1e7a954a07", "code": "AP-01", "side": "left", "direction": "down",
        "interval_id": "5c96ff30-cf53-51ff-9750-fe836cd79c42", "mileage_m": 46974.925,
        "distance_to_prev_m": 100.0365,
    }
    label = "丙站 · 下行 · 甲站—乙站区间"
    content = write_design_workbook({"points": [point], "point_interval_labels": {point["id"]: label}})
    workbook = load_workbook(BytesIO(content), data_only=True)
    left = workbook["左线正线段"]
    header = {cell.value: cell.column_letter for cell in left[1]}
    assert left.column_dimensions[header["区间ID"]].hidden
    assert left[f'{header["物理区间名称"]}2'].value == label
    report_rows = list(workbook["AP归属区间"].values)
    assert "区间ID" not in report_rows[0] and point["interval_id"] not in report_rows[1]
    restored = read_design_workbook(content)["data"]["points"][0]
    assert all(restored[key] == value for key, value in point.items())
    assert "_interval_display" not in restored
