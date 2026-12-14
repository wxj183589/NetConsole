from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.infrastructure_application_service import (
    RailInfrastructureApplicationService,
    RelationshipApplicationError,
    _assignment_candidate,
)
from netconsole.core.database import Database
from netconsole.models.api.rail_infrastructure import (
    ApAssignmentBatchRequest, InfrastructureDTO, InfrastructureDeviceDTO, InfrastructureNodeDTO, StationApResourceDTO,
)
from netconsole.models.api.rail_transit_base_data import MileageDTO, SectionDTO, StationDTO
from netconsole.models.api.trackside_ap_business import TracksideApBusinessPageDTO, TracksideApBusinessRowDTO
from netconsole.services.ap_identity.query_service import ApIdentityQueryService
from netconsole.services.rail_transit.base_data_query_service import RailTransitBaseDataQueryService


class _BaseQuery:
    def __init__(self, db_path, snapshot):
        self.paths = SimpleNamespace(site_db_path=lambda _site: db_path, site_dir=lambda _site: db_path.parent)
        self.snapshot = snapshot

    def current_site_id(self):
        return "demo"

    def infrastructure(self, _site):
        return self.snapshot.model_copy(deep=True)

    def list_ap_location_items(self, site):
        return RailTransitBaseDataQueryService(self.paths).list_ap_location_items(site)


class _TracksideQuery:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def list_rows(self, site, **kwargs):
        self.calls.append((site, kwargs))
        rows = self.rows
        stations = kwargs.get("stations", ())
        if stations and any(item.site for item in rows):
            rows = [item for item in rows if item.site in stations]
        page_size = kwargs.get("page_size", 50)
        start = (kwargs.get("page", 1) - 1) * page_size
        return TracksideApBusinessPageDTO(
            site_id=site, items=rows[start:start + page_size], total=len(rows),
            page=kwargs.get("page", 1), page_size=page_size,
        )


def test_station_workspace_scopes_large_trackside_page_scan(tmp_path):
    db_path = tmp_path / "devices.db"
    Database(db_path).initialize()
    station = InfrastructureNodeDTO(
        uid="station-a", kind="station", code="0101", name="车站A", source="engineering",
        station=StationDTO(id="base-a", node_uid="station-a", name="车站A"),
        devices=[InfrastructureDeviceDTO(
            device_uuid="switch-a", name="SW-A", device_type="SW", device_role="switch",
            source="engineering",
        )],
    )
    snapshot = InfrastructureDTO(
        site_id="demo", site_name="测试", line_name="测试线", schema_available=True,
        organization_initialized=True, organization_writable=True, device_count=1,
        unassociated_device_count=0, unresolved_binding_count=0, nodes=[station],
    )
    selected = TracksideApBusinessRowDTO(
        row_id="selected", site="车站A", ap_identity_entity_id="selected", ap_uuid="ap-selected",
        switch_device_uuid="switch-a", device_name="SW-A", interface_name="GE1/0/1",
        link_status="UP", recognition_status="identified", lldp_match_status="MATCHED",
        ap_match_source="LLDP_MAC",
    )
    unrelated = [selected.model_copy(
        update={
            "row_id": f"unrelated-{index}", "site": "车站B",
            "ap_identity_entity_id": f"unrelated-{index}", "ap_uuid": f"ap-{index}",
        },
    ) for index in range(450)]
    trackside = _TracksideQuery([selected, *unrelated])

    result = RailInfrastructureApplicationService(
        _BaseQuery(db_path, snapshot), trackside,
    ).station_workspace("demo", "station-a")

    assert [item.row_id for item in result.aps] == ["selected"]
    assert len(trackside.calls) == 1
    assert trackside.calls[0][1]["stations"] == ("0101", "车站A")


def test_station_workspace_uses_exact_switch_scope_and_natural_port_order(tmp_path, monkeypatch):
    db_path = tmp_path / "devices.db"
    Database(db_path).initialize()
    with Database(db_path).connect() as conn:
        conn.execute("INSERT INTO rail_infra_node VALUES ('station-a','station','0101','车站A')")
        conn.executemany(
            """INSERT INTO ap_extension_points
            (id, site_id, belong_type, station_id, ap_name, ap_mac_norm, mileage_text, created_at, updated_at)
            VALUES (?, 'demo', 'station', 'base-a', '同名AP', ?, ?, '2026-01-01', '2026-01-01')""",
            [(10, "000000000010", "ZDK1+020.5"), (2, "000000000002", "无效公里标")],
        )
        conn.commit()
    identity = ApIdentityQueryService(Database(db_path))
    identity.rebuild_index("fixture")
    section = SectionDTO(
        id="section-up", name="A-B 上行区间", source_kind="manual",
        start_node_uid="station-a", end_node_uid="station-b", direction_role="increasing",
    )
    station = InfrastructureNodeDTO(
        uid="station-a", kind="station", code="0101", name="车站A", source="engineering",
        station=StationDTO(id="base-a", node_uid="station-a", name="车站A", center_mileage_m=1000),
        devices=[InfrastructureDeviceDTO(
            device_uuid="switch-a", name="SW-01", device_type="SW", device_role="switch",
            source="engineering",
        )],
        sections=[section],
    )
    snapshot = InfrastructureDTO(
        site_id="demo", site_name="测试", line_name="测试线", schema_available=True,
        organization_initialized=True, organization_writable=True, device_count=1,
        unassociated_device_count=0, unresolved_binding_count=0, nodes=[station],
    )
    rows = [
        TracksideApBusinessRowDTO(
            row_id=f"row-{port}", ap_identity_entity_id=f"base:{port}", ap_uuid=f"ap-{port}",
            ap_name="同名AP", ap_mac=f"0000-0000-{port:04d}", switch_device_uuid="switch-a",
            device_name="SW-01", interface_name=f"GE1/0/{port}", link_status="UP",
            recognition_status="identified", lldp_match_status="MATCHED",
            ap_match_source="LLDP_MAC",
        )
        for port in (10, 2, 1, 3)
    ]
    trackside = _TracksideQuery(rows)
    service = RailInfrastructureApplicationService(_BaseQuery(db_path, snapshot), trackside)

    result = service.station_workspace("demo", "station-a", include_interval_aps=True)

    assert [item.interface_name for item in result.aps] == [
        "GE1/0/1", "GE1/0/2", "GE1/0/3", "GE1/0/10",
    ]
    assert result.switches[0].ap_count == 4
    assert result.direction_configured
    assert [group.key for group in result.area_groups] == ["up"]
    assert result.area_groups[0].section_uids == ["section-up"]
    assert all(item.assignment is None for item in result.aps)
    assert all(item.physical_station_uid == "station-a" for item in result.aps)
    assert all(item.physical_station_id == "base-a" for item in result.aps)
    assert all(item.physical_station_name == "车站A" for item in result.aps)
    assert all(item.station_affiliation_status == "confirmed" for item in result.aps)
    assert [item.mileage.meters if item.mileage else None for item in result.aps] == [None, None, None, 1020.5]
    assert result.aps[-1].mileage.raw == "ZDK1+020.5"
    assert trackside.calls == [("demo", {
        "page": 1, "page_size": 200, "stations": ("0101", "车站A"),
    })]

    stale_trackside = _TracksideQuery([*rows, TracksideApBusinessRowDTO(
        row_id="row-stale", ap_identity_entity_id="stale-identity", ap_uuid="stale-ap",
        ap_name="历史 AP", ap_mac="0000-0000-0099", switch_device_uuid="switch-a",
        device_name="SW-01", interface_name="GE1/0/99", link_status="UP",
        recognition_status="identified", lldp_match_status="LLDP_SNAPSHOT_STALE",
        lldp_history_status="stale_snapshot",
    )])
    stale = RailInfrastructureApplicationService(
        _BaseQuery(db_path, snapshot), stale_trackside,
    ).station_workspace("demo", "station-a")
    assert stale.switches[0].ap_count == 5
    assert stale.aps[-1].physical_station_source == "switch_lldp_exact_stale"
    assert stale.aps[-1].station_affiliation_reason == "LLDP_SNAPSHOT_STALE"

    monkeypatch.setattr(service, "_authorize_write", lambda *_args, **_kwargs: None)
    with pytest.raises(RelationshipApplicationError, match="精确 LLDP"):
        service.change_ap_assignments("demo", ApAssignmentBatchRequest(
            revision=result.revision, ap_identity_entity_ids=["foreign"],
            station_uid="station-a", direction="up", section_uid="section-up", area_type="section",
        ), preview=True)

    with Database(db_path).connect() as conn:
        conn.execute("UPDATE ap_identity_entities SET base_record_id = 'ap:10' WHERE entity_id = 'base:2'")
        conn.commit()
    ambiguous = service.station_workspace("demo", "station-a", include_interval_aps=True)
    assert all(item.mileage is None for item in ambiguous.aps)

    with Database(db_path).connect() as conn:
        conn.execute("DROP TABLE ap_identity_index_state")
        conn.commit()
    unavailable = service.station_workspace("demo", "station-a", include_interval_aps=True)
    assert [item.row_id for item in unavailable.aps] == [item.row_id for item in result.aps]
    assert all(item.mileage is None for item in unavailable.aps)


def test_assignment_candidate_requires_unique_formal_mileage_and_prefix():
    ap = StationApResourceDTO(
        row_id="row", ap_identity_entity_id="identity", recognition_status="identified",
        station_affiliation_status="confirmed",
        mileage=MileageDTO(valid=True, meters=1020.5, line_type="ZDK"),
    )
    section = SectionDTO(
        id="up", name="A—B 上行", source_kind="manual", line_side="ZDK", direction_role="increasing",
        section_mileage_start_m=1000, section_mileage_end_m=1100, section_mileage_source="manual",
    )
    node = InfrastructureNodeDTO(uid="a", kind="station", name="A", source="engineering", sections=[section])
    assert _assignment_candidate(ap, node).direction == "up"
    node.sections.append(section.model_copy(update={"id": "other"}))
    assert _assignment_candidate(ap, node) is None
    node.sections[1].line_side = "YDK"
    assert _assignment_candidate(ap, node).section_uid == "up"


def test_station_workspace_interval_projection_includes_neighboring_engineering_owners(tmp_path):
    db_path = tmp_path / "devices.db"
    database = Database(db_path)
    database.initialize()
    with database.connect() as conn:
        conn.executemany("INSERT INTO rail_infra_node VALUES (?, 'station', ?, ?)", [
            ("station-a", "0101", "车站A"), ("station-b", "0102", "车站B"),
        ])
        conn.executemany(
            """INSERT INTO rail_infra_ap_assignment
            (ap_identity_entity_id, station_uid, direction, section_uid, area_type, updated_at)
            VALUES (?, ?, ?, ?, ?, '2026-01-01')""",
            [
                ("ap-a", "station-a", "up", "section-up", "section"),
                ("ap-b", "station-b", "up", "section-up", "section"),
                ("ap-unrelated", "station-b", "down", "other-interval", "section"),
                ("ap-special", "station-b", "not_applicable", "section-up", "stabling"),
                ("ap-terminal", "station-a", "up", "terminal-up", "section"),
                ("ap-foreign-terminal", "station-b", "up", "terminal-up", "section"),
            ],
        )
        conn.commit()
    sections = [
        SectionDTO(
            id=f"section-{direction}", name=f"A–B {direction}", source_kind="manual",
            interval_uid="interval-ab", section_kind="between_stations",
            start_node_type="station", start_node_uid=start, end_node_type="station", end_node_uid=end,
            direction_role=role,
        )
        for direction, start, end, role in (
            ("up", "station-a", "station-b", "increasing"),
            ("down", "station-b", "station-a", "decreasing"),
        )
    ]
    station_a, station_b = [
        InfrastructureNodeDTO(
            uid=f"station-{key}", kind="station", code=code, name=f"车站{key.upper()}", source="engineering",
            station=StationDTO(id=f"base-{key}", node_uid=f"station-{key}", name=f"车站{key.upper()}"),
            devices=[InfrastructureDeviceDTO(
                device_uuid=f"switch-{key}", name=f"SW-{key.upper()}", device_type="SW",
                device_role="switch", source="engineering",
            )],
            sections=sections,
        )
        for key, code in (("a", "0101"), ("b", "0102"))
    ]
    station_a.large_mileage_interval_uid = "interval-ab"
    station_b.small_mileage_interval_uid = "interval-ab"
    station_a.sections += [
        SectionDTO(
            id=f"terminal-{direction}", name=f"端点–A {direction}", source_kind="manual",
            interval_uid="interval-terminal", section_kind="terminal_extension",
            start_node_type="terminal_endpoint", start_node_uid="endpoint:MAIN:low",
            end_node_type="station", end_node_uid="station-a", direction_role=role,
        )
        for direction, role in (("up", "increasing"), ("down", "decreasing"))
    ]
    interval = InfrastructureNodeDTO(
        uid="interval-ab", kind="section", name="车站A–车站B", source="engineering", sections=sections,
    )
    snapshot = InfrastructureDTO(
        site_id="demo", site_name="测试", line_name="测试线", schema_available=True,
        organization_initialized=True, organization_writable=True, device_count=2,
        unassociated_device_count=0, unresolved_binding_count=0, nodes=[station_a, station_b, interval],
    )
    trackside = _TracksideQuery([
        TracksideApBusinessRowDTO(
            row_id=f"row-{ap}", ap_identity_entity_id=ap, ap_name=ap, switch_device_uuid=f"switch-{station}",
            recognition_status="identified", lldp_match_status="MATCHED", ap_match_source="LLDP_MAC",
        )
        for ap, station in (
            ("ap-a", "a"), ("ap-b", "b"), ("ap-unrelated", "b"), ("ap-special", "b"), ("ap-terminal", "a"),
            ("ap-foreign-terminal", "b"),
        )
    ])
    service = RailInfrastructureApplicationService(_BaseQuery(db_path, snapshot), trackside)

    local = service.station_workspace("demo", "station-a")
    assert [item.row_id for item in local.aps] == ["row-ap-a", "row-ap-terminal"]
    assert local.interval_aps == []

    result = service.station_workspace("demo", "station-a", include_interval_aps=True)
    assert result.aps == local.aps
    assert result.switches == local.switches
    assert result.area_groups == local.area_groups
    assert [item.row_id for item in result.interval_aps] == ["row-ap-a", "row-ap-terminal", "row-ap-b"]
    assert [item.assignment.station_uid for item in result.interval_aps] == ["station-a", "station-a", "station-b"]
    assert [item.physical_station_uid for item in result.interval_aps] == ["station-a", "station-a", "station-b"]
    assert [item.assignment.section_uid for item in result.interval_aps] == ["section-up", "terminal-up", "section-up"]
    assert trackside.calls == [
        ("demo", {"page": 1, "page_size": 200, "stations": ("0101", "车站A")}),
        ("demo", {
            "page": 1, "page_size": 200,
            "stations": ("0101", "0102", "车站A", "车站B"),
        }),
    ]

    for section in station_a.sections:
        if section.section_kind == "terminal_extension":
            section.interval_uid = ""
    pending = service.station_workspace("demo", "station-a", include_interval_aps=True)
    assert [item.row_id for item in pending.aps] == ["row-ap-a", "row-ap-terminal"]
    assert [item.row_id for item in pending.interval_aps] == ["row-ap-a", "row-ap-b"]


def test_station_workspace_marks_cross_station_switch_ownership_as_conflict(tmp_path):
    db_path = tmp_path / "devices.db"
    Database(db_path).initialize()
    switch = InfrastructureDeviceDTO(
        device_uuid="switch-shared", name="SW-SHARED", device_type="SW",
        device_role="switch", source="engineering",
    )
    station_a = InfrastructureNodeDTO(
        uid="station-a", kind="station", code="0101", name="车站A", source="engineering",
        station=StationDTO(id="base-a", node_uid="station-a", name="车站A"),
        devices=[switch],
    )
    station_b = InfrastructureNodeDTO(
        uid="station-b", kind="station", code="0102", name="车站B", source="engineering",
        station=StationDTO(id="base-b", node_uid="station-b", name="车站B"),
        devices=[switch.model_copy(deep=True)],
    )
    snapshot = InfrastructureDTO(
        site_id="demo", site_name="测试", line_name="测试线", schema_available=True,
        organization_initialized=True, organization_writable=True, device_count=1,
        unassociated_device_count=0, unresolved_binding_count=0,
        nodes=[station_a, station_b],
    )
    row = TracksideApBusinessRowDTO(
        row_id="row-1", ap_identity_entity_id="identity-1", ap_uuid="ap-1",
        ap_name="AP-1", ap_mac="0011-2233-4455", switch_device_uuid="switch-shared",
        device_name="SW-SHARED", interface_name="GE1/0/1", link_status="UP",
        recognition_status="identified", lldp_match_status="MATCHED",
        ap_match_source="LLDP_MAC",
    )

    result = RailInfrastructureApplicationService(
        _BaseQuery(db_path, snapshot), _TracksideQuery([row]),
    ).station_workspace("demo", "station-a")

    assert len(result.aps) == 1
    assert result.aps[0].station_affiliation_status == "conflict"
    assert result.aps[0].station_affiliation_reason == "AP_PHYSICAL_STATION_AMBIGUOUS"
    assert result.aps[0].physical_station_uid == ""


def test_station_workspace_does_not_confirm_node_without_stable_station_id(tmp_path):
    db_path = tmp_path / "devices.db"
    Database(db_path).initialize()
    switch = InfrastructureDeviceDTO(
        device_uuid="switch-a", name="SW-A", device_type="SW",
        device_role="switch", source="engineering",
    )
    station = InfrastructureNodeDTO(
        uid="station-a", kind="station", code="0101", name="车站A",
        source="engineering", devices=[switch],
    )
    snapshot = InfrastructureDTO(
        site_id="demo", site_name="测试", line_name="测试线", schema_available=True,
        organization_initialized=True, organization_writable=True, device_count=1,
        unassociated_device_count=0, unresolved_binding_count=0, nodes=[station],
    )
    row = TracksideApBusinessRowDTO(
        row_id="row-1", ap_identity_entity_id="identity-1", ap_uuid="ap-1",
        ap_name="AP-1", ap_mac="0011-2233-4455", switch_device_uuid="switch-a",
        device_name="SW-A", interface_name="GE1/0/1", link_status="UP",
        recognition_status="identified", lldp_match_status="MATCHED",
        ap_match_source="LLDP_MAC",
    )

    result = RailInfrastructureApplicationService(
        _BaseQuery(db_path, snapshot), _TracksideQuery([row]),
    ).station_workspace("demo", "station-a")

    assert result.aps[0].physical_station_uid == "station-a"
    assert result.aps[0].physical_station_id == ""
    assert result.aps[0].station_affiliation_status == "unresolved"
    assert result.aps[0].station_affiliation_reason == "STABLE_STATION_ID_MISSING"


def test_station_workspace_regions_come_from_engineering_configuration_not_ap_count(tmp_path):
    db_path = tmp_path / "devices.db"
    Database(db_path).initialize()
    station = InfrastructureNodeDTO(
        uid="station-a", kind="station", code="0101", name="车站A", source="engineering",
        station=StationDTO(
            id="base-a", node_uid="station-a", name="车站A", center_mileage_m=1000,
            track_facilities=["storage_track"],
        ),
        sections=[
            SectionDTO(
                id="section-down", name="B-A 下行区间", source_kind="manual",
                start_node_uid="station-b", end_node_uid="station-a", direction_role="decreasing",
            ),
        ],
    )
    snapshot = InfrastructureDTO(
        site_id="demo", site_name="测试", line_name="测试线", schema_available=True,
        organization_initialized=True, organization_writable=True, device_count=0,
        unassociated_device_count=0, unresolved_binding_count=0, nodes=[station],
    )
    result = RailInfrastructureApplicationService(
        _BaseQuery(db_path, snapshot), _TracksideQuery([]),
    ).station_workspace("demo", "station-a")

    assert [group.key for group in result.area_groups] == ["down", "stabling"]
    assert all(group.ap_count == 0 for group in result.area_groups)
    assert "up" not in {group.key for group in result.area_groups}
    assert "access_line" not in {group.key for group in result.area_groups}
