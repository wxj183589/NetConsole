from types import SimpleNamespace

from netconsole.application.rail_transit.infrastructure_application_service import RailInfrastructureApplicationService
from netconsole.core.database import Database
from netconsole.models.api.rail_infrastructure import InfrastructureDTO, InfrastructureDeviceDTO, InfrastructureNodeDTO
from netconsole.models.api.rail_transit_base_data import SectionDTO, StationDTO
from netconsole.models.api.trackside_ap_business import TracksideApBusinessPageDTO, TracksideApBusinessRowDTO


class _BaseQuery:
    def __init__(self, db_path, snapshot):
        self.paths = SimpleNamespace(site_db_path=lambda _site: db_path)
        self.snapshot = snapshot

    def current_site_id(self):
        return "demo"

    def infrastructure(self, _site):
        return self.snapshot.model_copy(deep=True)


class _TracksideQuery:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def list_rows(self, site, **kwargs):
        self.calls.append((site, kwargs))
        return TracksideApBusinessPageDTO(
            site_id=site, items=self.rows, total=len(self.rows),
            page=kwargs.get("page", 1), page_size=kwargs.get("page_size", 50),
        )


def test_station_workspace_uses_exact_switch_scope_and_natural_port_order(tmp_path):
    db_path = tmp_path / "devices.db"
    Database(db_path).initialize()
    with Database(db_path).connect() as conn:
        conn.execute("INSERT INTO rail_infra_node VALUES ('station-a','station','0101','车站A')")
        conn.commit()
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
            row_id=f"row-{port}", ap_identity_entity_id=f"identity-{port}", ap_uuid=f"ap-{port}",
            ap_name=f"AP-{port}", ap_mac=f"0000-0000-00{port}", switch_device_uuid="switch-a",
            device_name="SW-01", interface_name=f"GE1/0/{port}", link_status="UP",
            recognition_status="identified", lldp_match_status="MATCHED",
            ap_match_source="LLDP_MAC",
        )
        for port in (10, 2, 1, 3)
    ]
    trackside = _TracksideQuery(rows)
    service = RailInfrastructureApplicationService(_BaseQuery(db_path, snapshot), trackside)

    result = service.station_workspace("demo", "station-a")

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
    assert trackside.calls == [("demo", {"page": 1, "page_size": 200})]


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
