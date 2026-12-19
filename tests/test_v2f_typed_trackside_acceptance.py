"""F21/T07 isolated existing product organization, trackside optics, and XLSX."""
from __future__ import annotations

import json
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from netconsole import export_worker
from netconsole.application.rail_transit.web_application_service import RailTransitWebApplicationService
from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.optical_severity_engine import display_optical_status
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.storage.lldp_retention import upsert_lldp_current_and_history
from netconsole.models.device import Device
from netconsole.repositories.ac_repository import AcRepository, TRACKSIDE_AP_PLAN_MODE
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.ap_identity import ApIdentityQueryService
from netconsole.services.site_manager import SiteManager
from netconsole.services.trackside_ap_business import (
    TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS, count_current_optical_abnormal_by_site,
    normalize_trackside_ap_business_row,
)
from netconsole.services.wps_trackside_ap_sync import TracksideApWpsSyncService
from tests.support.job_process_test_support import FakeExportProcessAdapter, FakeLocalProcessAdapter
from tests.test_trackside_ap_business_export_web import _NoopAsyncService, _enable_feature

SITE = "demo"
BUSINESS = "/api/rail-transit/trackside-ap-business"
NODES = (
    ("fixture-main", "f21-main", "station", "车站", "同名地点", "01", 2, "R/M"),
    ("fixture-depot", "f21-depot", "depot", "车辆段", "同名地点", "51", 1, "R/M"),
    ("fixture-yard", "f21-yard", "parking_yard", "停车场", "试验停车场", "52", 1, "I"),
    ("fixture-empty-yard", "f21-empty", "parking_yard", "停车场", "空置停车场", "53", 0, ""),
)


def seed(
    paths, *, separate_dom_time=False, first_sample_time=None, include_first_dom=True,
    skip_lldp_stations=(), ap_groups: dict[str, str] | None = None,
):
    db = Database(paths.site_db_path(SITE))
    db.initialize()
    site = SiteManager(paths)
    site.save_site_metadata(SITE, {"display_name": "F21 合成线路"})
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.app_config_path.write_text(json.dumps({"current_site": SITE}), encoding="utf-8")
    ac, facts = AcRepository(db), DeviceFactRepository(db)
    groups = DeviceGroupRepository(db, SITE)
    group_by_name = {row.name: row for row in groups.list()}
    devices = DeviceRepository(db)
    keys = {}
    extensions, plans, resources, optics = [], [], [], []
    now = datetime.now(timezone.utc).replace(microsecond=0)
    stamp = now.isoformat()
    sample_stamp = (now - timedelta(minutes=1)).isoformat() if separate_dom_time else stamp
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO schema_metadata(key,value,created_at,updated_at) "
            "VALUES ('rail_organization_initialized_v1','device_groups',?,?)", (stamp, stamp),
        )
        conn.executemany(
            "INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) VALUES (?,?,?,?)",
            [(uid, kind, code, name) for uid, _, kind, _, name, code, _, _ in NODES],
        )
    controller = "f21-simulated-controller"
    for i, (uid, stable, kind, group, name, code, planned, state) in enumerate(NODES, 1):
        extensions.append({
            "site_id": SITE, "belong_type": "__base_station__", "station_id": stable, "station_name": name,
            "ap_point_code": code,
            "raw_payload_json": json.dumps({
                "node_uid": uid, "node_type": "parking_lot" if kind == "parking_yard" else kind,
                "canonical_station_name": name, "sort_order": i,
            }),
        })
        plans.append({
            "station_id": stable, "sequence_no": i, "station_name": f"{code}-{name}",
            "ap_count": planned, "management_vlan": 920 + i,
            "ap_management_vlans": str(920 + i), "remark": uid, "sort_order": i,
        })
    result = ac.import_ap_extension_points(extensions, source_file="fixture.xlsx", template_type="fixture")
    assert result["success_rows"] == 4
    extensions.clear()
    for i, (uid, stable, _kind, group, name, _code, _planned, state) in enumerate(NODES, 1):
        if not state:
            continue
        if group not in group_by_name:
            group_by_name[group] = groups.create(group)
        dev = devices.create(Device(
            device_uuid=str(UUID(int=100 + i, version=4)), name="同名交换机", station=name, station_id=stable,
            group_id=group_by_name[group].id, device_type="SW", device_vendor="H3C",
            project_phase="phase_1", work_scope_status="included", primary_address=f"192.0.2.{10+i}",
        ))
        key = str(dev.device_uuid)
        keys[stable] = key
        with closing(db.connect()) as conn, conn:
            conn.execute("INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES (?,?)", (uid, key))
        mac, ap = f"0200-0000-21{i:02x}", f"F21-AP-{i}"
        extensions.append({
            "site_id": SITE, "belong_type": "station", "station_id": stable, "station_name": name,
            "ap_name": ap, "ap_mac_norm": mac.replace("-", ""), "ap_point_code": f"F21-{i}",
            "raw_payload_json": json.dumps({
                "station_node_uid": uid, "operation_status": "in_service", "project_id": SITE, "ap_uuid": ap,
            }),
        })
        resources.append({
            "ap_uuid": ap, "ap_name": ap, "ap_mac": mac, "state": state, "updated_at": stamp,
            "group_name": (ap_groups or {}).get(stable),
        })
        if i != 1 or include_first_dom:
            optics.append({
                "ap_uuid": ap, "ap_name": ap, "ap_mac": mac, "rx_power": "-22.50" if i == 1 else "-9.00",
                "collected_at": first_sample_time if i == 1 and first_sample_time is not None else sample_stamp,
                "updated_at": stamp, "status": "success",
            })
        iface = f"XGE1/0/{i}"
        facts.replace_device_interfaces(key, [{
            "interface_name": iface, "description": "Trackside AP", "link_status": "UP",
            "port_status": "access", "pvid": str(920 + i),
        }])
        if stable not in skip_lldp_stations:
            facts.replace_lldp_neighbors(
                key, [{"local_interface": iface, "neighbor_mac": mac}], preserve_existing=False)
        facts.replace_optical_modules(key, [{
            "interface_name": iface, "rx_power": "-9.00", "tx_power": "-1.00", "updated_at": stamp,
        }])
    result = ac.import_ap_extension_points(extensions, source_file="fixture.xlsx", template_type="fixture")
    assert result["error_rows"] == 0
    ac.replace_trackside_ap_plan_rows(TRACKSIDE_AP_PLAN_MODE, plans)
    ac.replace_fit_ap_resources(controller, resources)
    ac.replace_fit_ap_optical(controller, optics)
    ApIdentityQueryService(db).rebuild_index("f21_synthetic")
    return keys


def _response(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def current_workbook(client, app, export, **filters):
    started = _response(client.post(BUSINESS + "/export", json=filters), 202)
    job_id = started["task_id"]
    job = export.jobs[job_id]
    assert job.job_type == "trackside_ap_business"
    path = Path(job.output_path)
    worker_job = replace(job, tmp_path=str(path.with_name(f".{job_id}.tmp.xlsx")))
    events = []
    with patch.object(export_worker, "_emit", events.append):
        assert export_worker.run_job(worker_job) == 0, events[-1]
    assert path.is_file()
    content = path.read_bytes()
    assert events[-1]["type"] == "finished"
    for event in events:
        app.state.task_service.feed_stdout(job_id, (json.dumps(event) + "\n").encode())
    payload = app.state.task_service.complete(job_id, 0)
    export._finish(job_id, 0, payload, False)
    download = client.get(BUSINESS + f"/artifacts/{started['artifact_id']}/download")
    assert download.status_code == 200 and download.content == content
    # The HTTP artifact is generated by the real handler, not a fixture workbook.
    with closing(load_workbook(BytesIO(download.content), read_only=True, data_only=True)) as book:
        return {name: list(book[name].values) for name in book.sheetnames}


def test_f21_product_three_location_types_and_empty_plan(tmp_path):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    keys = seed(paths)
    app = create_app(RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
                     traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent")
    export = FakeExportProcessAdapter(app.state.task_service)
    app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
        paths, app.state.task_service, process_adapter=FakeLocalProcessAdapter(app.state.task_service),
        export_adapter=export,
    )
    for feature in ("capability.trackside_ap.export", "capability.trackside_ap.plan",
                    "capability.rail_transit.task_control", "module.trackside_ap"):
        _enable_feature(app, feature)
    with TestClient(app) as client:
        org = _response(client.get("/api/rail-transit/infrastructure", params={"site_id": SITE}))
        nodes = {row["uid"]: row for row in org["nodes"]}
        for uid, stable, kind, _, name, _, _, state in NODES:
            assert nodes[uid]["kind"] == kind and nodes[uid]["name"] == name
            assert [d["device_uuid"] for d in nodes[uid]["devices"]] == ([keys[stable]] if state else [])

        wrong_site = client.get(BUSINESS + "/rows", params={"expected_site": "another-synthetic-site"})
        assert wrong_site.status_code == 409
        rows = _response(client.get(BUSINESS + "/rows"))
        assert rows["total"] == rows["physical_ap_total"] == 3
        assert rows["planned_ap_total"] == 4 and rows["optical_abnormal_count"] == 1
        assert set(rows["station_options"]) == {"同名地点", "试验停车场", "空置停车场"}
        by_id = {row["effective_station_id"]: row for row in rows["items"]}
        assert {key: row["switch_device_uuid"] for key, row in by_id.items()} == keys
        assert {key: row["ap_rx_power"] for key, row in by_id.items()} == {
            "f21-main": "-22.50", "f21-depot": "-9.00", "f21-yard": "-9.00",
        }
        assert all(float(row["switch_rx_power"]) == -9 for row in by_id.values())
        same_name = _response(client.get(BUSINESS + "/rows", params={"station": "同名地点"}))
        assert same_name["total"] == 2 and {r["effective_station_id"] for r in same_name["items"]} == {
            "f21-main", "f21-depot",
        }
        filtered = _response(client.get(BUSINESS + "/rows", params={"optical_anomaly_only": True}))
        assert filtered["total"] == 1 and filtered["items"][0]["effective_station_id"] == "f21-main"
        empty = _response(client.get(BUSINESS + "/rows", params={"station": "空置停车场"}))
        assert empty["total"] == 0 and not empty["items"]

        status = _response(client.get(BUSINESS + "/plan/online-status"))
        counts = [(key, status[key]) for key in ("planned_ap_count", "actual_online_count",
                                                "offline_count", "optical_problem_count")]
        assert dict(counts) == {"planned_ap_count": 4, "actual_online_count": 2,
                                "offline_count": 2, "optical_problem_count": 1}
        assert {row["station_id"]: (row["planned_ap_count"], row["actual_online_count"],
                row["offline_count"], row["optical_problem_count"]) for row in status["items"]} == {
            "f21-main": (2, 1, 1, 1), "f21-depot": (1, 1, 0, 0),
            "f21-yard": (1, 0, 1, 0), "f21-empty": (0, 0, 0, 0),
        }
        output = current_workbook(client, app, export)
        overview = [row[:6] for row in output["AP上线情况概览"][3:] if row[0] is not None]
        assert overview == [
            ("同名地点", "2", "1", "1", 0.5, "1"),
            ("同名地点", "1", "1", "0", 1, "0"),
            ("试验停车场", "1", "0", "1", 0, "0"),
            ("空置停车场", "0", "0", "0", "—", "0"),
            ("合计", "4", "2", "2", 0.5, "1"),
        ]
        main = output["轨旁AP业务"]
        headers, data_rows = main[0], [row for row in main[1:] if row[0] is not None]
        assert len(data_rows) == 3
        assert {row[headers.index("AP名称")] for row in data_rows} == {"F21-AP-1", "F21-AP-2", "F21-AP-3"}
        col = {field: index for index, (_, field) in enumerate(TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS)}
        assert {
            row[col["ap_name"]]: (row[col["switch_rx_power"]], row[col["ap_rx_power"]])
            for row in data_rows
        } == {"F21-AP-1": (-9, -22.5), "F21-AP-2": (-9, -9), "F21-AP-3": (-9, -9)}
        abnormal = output["当前异常光衰"]
        assert [row[abnormal[0].index("AP名称")] for row in abnormal[1:] if row[0] is not None] == ["F21-AP-1"]
        selected = current_workbook(client, app, export, stations=["同名地点"])
        assert [row[:6] for row in selected["AP上线情况概览"][3:] if row[0] is not None][-1] == (
            "合计", "3", "2", "1", 0.667, "1",
        )
        assert len([row for row in selected["轨旁AP业务"][1:] if row[0] is not None]) == 2
        empty_book = current_workbook(client, app, export, stations=["空置停车场"])
        assert [row[:6] for row in empty_book["AP上线情况概览"][3:] if row[0] is not None] == [
            ("空置停车场", "0", "0", "0", "—", "0"), ("合计", "0", "0", "0", "—", "0"),
        ]
        assert not [row for row in empty_book["轨旁AP业务"][1:] if row[0] is not None]


def test_f21_legacy_name_fallback_requires_unique_scope_and_no_conflicting_id():
    names = {"main": "同名地点", "depot": "同名地点", "yard": "试验停车场"}
    base = normalize_trackside_ap_business_row({
        "site": "试验停车场", "site_key": SITE, "model": "WA6528X-E",
        "ap_side_has_data": True, "ap_mac": "0200-0000-2101", "ap_name": "F21",
        "switch_rx_power": "-22.00", "ap_rx_power": "-9.00",
    })
    base.pop("effective_station_id", None)
    base.pop("station_id", None)
    duplicate = {**base, "interface_name": "XGE1/0/9"}
    same_name = {**base, "site": "同名地点", "ap_mac": "0200-0000-2102"}
    wrong_id = {**base, "effective_station_id": "another-scope", "ap_mac": "0200-0000-2103"}
    known = {**same_name, "effective_station_id": "depot", "ap_mac": "0200-0000-2104"}
    conflict = {**base, "effective_station_id": "", "ap_mac": "0200-0000-2105"}
    assert count_current_optical_abnormal_by_site(
        [base, duplicate, same_name, wrong_id, known, conflict], station_names_by_id=names,
    ) == {"yard": 1, "depot": 1, "": 3}



def test_no_formal_plan_retains_typed_business_and_actual_online_http(tmp_path):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    keys = seed(paths, separate_dom_time=True)
    AcRepository(Database(paths.site_db_path(SITE))).replace_trackside_ap_plan_rows(
        TRACKSIDE_AP_PLAN_MODE, [],
    )
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    export = FakeExportProcessAdapter(app.state.task_service)
    app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
        paths, app.state.task_service, process_adapter=FakeLocalProcessAdapter(app.state.task_service),
        export_adapter=export,
    )
    for feature in ("capability.trackside_ap.plan", "module.trackside_ap",
                    "capability.trackside_ap.export", "capability.rail_transit.task_control"):
        _enable_feature(app, feature)
    with TestClient(app) as client:
        business = _response(client.get(BUSINESS + "/rows", params={"expected_site": SITE}))
        status = _response(client.get(BUSINESS + "/plan/online-status", params={"expected_site": SITE}))
        full = current_workbook(client, app, export)
        selected = current_workbook(client, app, export, stations=["同名地点"])
        selected_yard = current_workbook(client, app, export, stations=["试验停车场"])

    assert business["total"] == business["physical_ap_total"] == 3
    assert business["planned_ap_total"] == 0
    assert {row["effective_station_id"]: row["switch_device_uuid"] for row in business["items"]} == keys
    assert {row["effective_station_id"]: row["ap_rx_power"] for row in business["items"]} == {
        "f21-main": "-22.50", "f21-depot": "-9.00", "f21-yard": "-9.00",
    }
    assert status["planning_missing"] is True and status["online_rate"] is None
    assert status["planned_ap_count"] == status["offline_count"] == 0
    assert status["actual_online_count"] == status["fit_ap_online_total_count"] == 2
    assert status["fit_ap_offline_total_count"] == 1
    assert "仍显示实际在线数量" in status["warning"]
    rows = {item["station_id"]: item for item in status["items"]}
    assert set(rows) == set(keys)
    assert {key: (row["actual_online_count"], row["status"]) for key, row in rows.items()} == {
        "f21-main": (1, "unplanned_online"), "f21-depot": (1, "unplanned_online"),
        "f21-yard": (0, "planning_missing"),
    }
    assert all(
        row["planning_missing"] and row["planned_ap_count"] == row["offline_count"] == 0
        and row["online_rate"] is None for row in rows.values()
    )

    def overview(book):
        return [row[:6] for row in book["AP上线情况概览"][3:] if row[0] is not None]

    assert overview(full) == [
        ("同名地点", "-", "1", "-", "—", "1"),
        ("同名地点", "-", "1", "-", "—", "0"),
        ("试验停车场", "-", "0", "-", "—", "0"),
        ("合计", "-", "2", "-", "—", "1"),
    ]
    assert overview(selected) == [*overview(full)[:2], overview(full)[-1]]
    assert overview(selected_yard) == [
        ("试验停车场", "-", "0", "-", "—", "0"),
        ("合计", "-", "0", "-", "—", "0"),
    ]
    main = full["轨旁AP业务"]
    headers, data_rows = main[0], [row for row in main[1:] if row[0] is not None]
    assert len(headers) == 12
    assert headers[-1] == "业务更新时间"
    by_ap = {row["ap_name"]: row for row in business["items"]}
    local_zone = timezone(timedelta(hours=8))
    assert len(data_rows) == len(by_ap) == 3
    for export_row in data_rows:
        api = by_ap[export_row[headers.index("AP名称")]]
        assert api["ap_optical"]["collected_at"] != api["updated_at"]
        assert export_row[-1] == datetime.fromisoformat(api["updated_at"]).astimezone(local_zone).replace(tzinfo=None)



@pytest.mark.parametrize(
    ("plan_station_id", "diagnostic"),
    [
        (None, ""),
        ("", "未填写正式站点 ID"),
        ("another-site-station", "引用无效站点 ID"),
        ("f21-main", ""),
    ],
)
def test_online_status_reports_bad_same_name_plan_without_claiming_its_station(
    tmp_path, plan_station_id, diagnostic,
):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    seed(paths)
    replacement = [] if plan_station_id is None else [{
        "station_id": plan_station_id, "station_name": "同名地点", "ap_count": 1,
    }]
    AcRepository(Database(paths.site_db_path(SITE))).replace_trackside_ap_plan_rows(
        TRACKSIDE_AP_PLAN_MODE, replacement,
    )
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    for feature in ("capability.trackside_ap.plan", "module.trackside_ap"):
        _enable_feature(app, feature)
    with TestClient(app) as client:
        status = _response(client.get(BUSINESS + "/plan/online-status", params={"expected_site": SITE}))
    by_id = {row["station_id"]: row for row in status["items"]}
    assert status["actual_online_count"] == status["fit_ap_matched_online_count"] == 2
    assert status["fit_ap_unmatched_online_count"] == 0
    assert status["fit_ap_plan_station_missing_count"] == status["fit_ap_plan_station_invalid_count"] == 0
    assert status["planned_ap_count"] == (1 if plan_station_id == "f21-main" else 0)
    for stable in ("f21-main", "f21-depot"):
        row = by_id[stable]
        assert row["actual_online_count"] == 1
        if stable == plan_station_id:
            assert not row["planning_missing"]
            assert row["planned_ap_count"] == 1
        else:
            assert row["planning_missing"] and row["status"] == "unplanned_online"
            assert row["planned_ap_count"] == 0 and row["online_rate"] is None
            assert "缺少有效正式 AP 规划" in row["warning"]
        if diagnostic:
            assert "同名 AP 规划记录" in row["warning"]
            assert diagnostic in row["warning"]
        else:
            assert "同名 AP 规划记录" not in row["warning"]
    assert "同名 AP 规划记录" not in by_id["f21-yard"]["warning"]



@pytest.mark.parametrize("sample_age", ["fresh", "stale", "unknown", "date_only"])
def test_trackside_ap_sample_freshness_uses_dom_time_not_business_update(tmp_path, sample_age):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    observed = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(
        minutes=1 if sample_age == "fresh" else 60 * 25,
    )
    sample_time = (
        "legacy-unknown-dom-time" if sample_age == "unknown"
        else observed.date().isoformat() if sample_age == "date_only"
        else observed.isoformat()
    )
    seed(paths, first_sample_time=sample_time)
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    export = FakeExportProcessAdapter(app.state.task_service)
    app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
        paths, app.state.task_service, process_adapter=FakeLocalProcessAdapter(app.state.task_service),
        export_adapter=export,
    )
    for feature in ("capability.trackside_ap.plan", "module.trackside_ap",
                    "capability.trackside_ap.export", "capability.rail_transit.task_control"):
        _enable_feature(app, feature)
    with TestClient(app) as client:
        rows = _response(client.get(BUSINESS + "/rows", params={"expected_site": SITE}))
        anomalies = _response(client.get(BUSINESS + "/rows", params={
            "expected_site": SITE, "optical_anomaly_only": True,
        }))
        status = _response(client.get(BUSINESS + "/plan/online-status", params={"expected_site": SITE}))
        workbook = current_workbook(client, app, export)

    row = next(item for item in rows["items"] if item["effective_station_id"] == "f21-main")
    switch = row["switch_optical"]
    ap = row["ap_optical"]
    assert row["updated_at"] != sample_time
    assert switch["rx_power"] == "-9.00" and switch["freshness"] == "fresh"
    assert ap["freshness"] == ("unknown" if sample_age == "date_only" else sample_age)
    active_alarm_count = int(sample_age == "fresh")
    assert rows["optical_abnormal_count"] == anomalies["total"] == status["optical_problem_count"] == active_alarm_count
    station = next(item for item in status["items"] if item["station_id"] == "f21-main")
    assert station["optical_problem_count"] == active_alarm_count and station["actual_online_count"] == 1
    if sample_age == "fresh":
        assert ap["rx_power"] == "-22.50" and ap["collected_at"] == sample_time
        assert ap["last_known_rx_power"] == ""
    else:
        assert ap["rx_power"] == "" and ap["collected_at"] == ""
        if sample_age == "stale":
            assert ap["last_known_rx_power"] == "-22.50"
            assert ap["last_known_collected_at"] == sample_time
        else:
            assert ap["last_known_collected_at"] == ""


    main = workbook["轨旁AP业务"]
    headers = main[0]
    assert len(headers) == 12 and headers[-1] == "业务更新时间"
    col = {field: index for index, (_, field) in enumerate(TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS)}
    main_row = next(source for source in main[1:] if source[col["ap_name"]] == row["ap_name"])
    assert main_row[col["switch_rx_power"]] == -9
    assert main_row[col["ap_rx_power"]] == (-22.5 if sample_age == "fresh" else None)
    assert main_row[col["ap_optical_status"]] == display_optical_status(row["ap_optical_status"])
    local_zone = timezone(timedelta(hours=8))
    assert main_row[col["updated_at"]] == datetime.fromisoformat(row["updated_at"]).astimezone(local_zone).replace(tzinfo=None)
    abnormal = workbook["当前异常光衰"]
    abnormal_aps = {
        source[abnormal[0].index("AP名称")] for source in abnormal[1:] if source[0] is not None
    }
    assert (row["ap_name"] in abnormal_aps) is (sample_age == "fresh")


def test_infrastructure_ap_group_uses_only_current_confirmed_fit_ap_without_plan(tmp_path):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    seed(
        paths, skip_lldp_stations=("f21-yard",),
        ap_groups={"f21-main": "F21-A", "f21-depot": "F21-B", "f21-yard": "F21-B"},
    )
    AcRepository(Database(paths.site_db_path(SITE))).replace_trackside_ap_plan_rows(
        TRACKSIDE_AP_PLAN_MODE, [],
    )
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    for feature in ("module.trackside_ap", "module.rail_infrastructure"):
        _enable_feature(app, feature)

    endpoint = "/api/rail-transit/infrastructure/ap-resources"
    with TestClient(app) as client:
        business = _response(client.get(BUSINESS + "/rows", params={"expected_site": SITE}))
        infrastructure = _response(client.get(endpoint, params={"site_id": SITE}))
        filtered = _response(client.get(endpoint, params={"site_id": SITE, "ap_group": "F21-B"}))
        wrong_controller = _response(client.get(endpoint, params={
            "site_id": SITE, "ap_group": "F21-B", "ac_device_uuid": "other-controller",
        }))

    assert business["planned_ap_total"] == 0
    source = {row["effective_station_id"]: row for row in business["items"]}
    assert source["f21-main"]["lldp_match_status"] == source["f21-depot"]["lldp_match_status"] == "MATCHED"
    assert source["f21-yard"]["lldp_match_status"] != "MATCHED"
    expected = {"f21-main": "F21-A", "f21-depot": "F21-B", "f21-yard": ""}
    assert {station: row["ap_group_name"] for station, row in source.items()} == expected
    assert {row["effective_station_id"]: row["ap_group_name"] for row in infrastructure["items"]} == expected
    assert filtered["total"] == 1
    assert [(row["ap_uuid"], row["effective_station_id"]) for row in filtered["items"]] == [
        ("F21-AP-2", "f21-depot"),
    ]
    assert wrong_controller["total"] == 0 and wrong_controller["items"] == []


def test_infrastructure_switch_ap_context_returns_only_confirmed_aps_for_device_uuid(tmp_path):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    keys = seed(paths, skip_lldp_stations=("f21-yard",))
    db = Database(paths.site_db_path(SITE))
    AcRepository(db).replace_trackside_ap_plan_rows(TRACKSIDE_AP_PLAN_MODE, [])
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    for feature in ("module.trackside_ap", "module.rail_infrastructure"):
        _enable_feature(app, feature)
    with TestClient(app) as client:
        source = _response(client.get(BUSINESS + "/rows", params={"expected_site": SITE}))
        assert source["planned_ap_total"] == 0
        uncollected = next(row for row in source["items"] if row["switch_device_uuid"] == keys["f21-yard"])
        assert uncollected["lldp_match_status"] != "MATCHED"
        expected_by_switch = {}
        for station, ap_uuid in (("f21-main", "F21-AP-1"), ("f21-depot", "F21-AP-2")):
            switch_uuid = keys[station]
            observed = next(row for row in source["items"] if row["switch_device_uuid"] == switch_uuid)
            assert observed["lldp_match_status"] == "MATCHED"
            assert observed["lldp_history_status"] == "current_consistent"
            assert observed["ap_identity_entity_id"] and observed["ap_uuid"] == ap_uuid
            expected_by_switch[switch_uuid] = (ap_uuid, observed["row_id"])
        for endpoint in (
            "/api/rail-transit/infrastructure/switch-aps",
            "/api/rail-transit/base-data/infrastructure/switch-aps",
        ):
            for switch_uuid, expected in expected_by_switch.items():
                page = _response(client.get(endpoint, params={"device_uuid": switch_uuid, "site_id": SITE}))
                assert page["total"] == 1
                assert [(row["ap_uuid"], row["row_id"]) for row in page["items"]] == [expected]
                item = page["items"][0]
                if "/base-data/" in endpoint:
                    assert set(item) == {"row_id", "ap_uuid", "ap_name", "interface_name", "link_status"}
                else:
                    assert item["identity_match_status"] == "matched"
                    assert "section_ids" in item and "partial_data" in page
                second_page = _response(client.get(endpoint, params={"device_uuid": switch_uuid, "site_id": SITE, "page": 2}))
                assert second_page["total"] == 1 and second_page["items"] == []
            unconfirmed = _response(client.get(endpoint, params={"device_uuid": keys["f21-yard"], "site_id": SITE}))
            assert unconfirmed["total"] == 0 and unconfirmed["items"] == []


@pytest.mark.parametrize("ap_side_evidence", [False, True])
def test_trackside_confirmed_lldp_disappearance_is_not_current_ap_evidence(tmp_path, ap_side_evidence):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    keys = seed(paths)
    db = Database(paths.site_db_path(SITE))
    facts = DeviceFactRepository(db)
    switch_uuid = keys["f21-main"]
    if ap_side_evidence:
        # Bounded AP-side evidence still suggests the same historical link.
        # Keep this distinguishable from an absent or failing switch poll.
        devices = DeviceRepository(db)
        switch = devices.get_by_uuid(switch_uuid)
        assert switch is not None
        switch.name = "F21-scope-disappearance"
        devices.update(switch)
        with closing(db.connect()) as conn, conn:
            upsert_lldp_current_and_history(conn, {
                "ac_device_uuid": "f21-simulated-controller", "ap_uuid": "F21-AP-1",
                "ap_name": "F21-AP-1", "ap_mac": "0200-0000-2101", "local_interface": "GE1/0/1",
                "neighbor_device_name": switch.name, "neighbor_interface": "XGE1/0/1",
                "collected_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
            })
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    for feature in ("module.trackside_ap", "module.rail_infrastructure"):
        _enable_feature(app, feature)
    interface = "XGE1/0/1"
    context_endpoint = "/api/rail-transit/infrastructure/switch-aps"
    with TestClient(app) as client:
        def read_row():
            page = _response(client.get(BUSINESS + "/rows", params={"expected_site": SITE}))
            return next(row for row in page["items"] if row["switch_device_uuid"] == switch_uuid), page

        def context():
            return _response(client.get(context_endpoint, params={"device_uuid": switch_uuid, "site_id": SITE}))

        first, _ = read_row()
        assert first["lldp_match_status"] == "MATCHED" and first["ap_optical"]["rx_power"] == "-22.50"
        facts.replace_lldp_neighbors(switch_uuid, [], complete_snapshot=False)
        assert read_row()[0]["lldp_match_status"] == "MATCHED"
        facts.replace_lldp_neighbors(switch_uuid, [], complete_snapshot=True)
        retained = facts.list_lldp_neighbors(switch_uuid)
        assert len(retained) == 1 and retained[0]["neighbor_present"] == 0
        assert retained[0]["neighbor_mac"] == "0200-0000-2101"
        assert any(row["change_kind"] == "missing" for row in facts.list_lldp_history(switch_uuid, interface))
        after, page = read_row()
        assert after["lldp_match_status"] == "NO_NEIGHBOR"
        assert after["lldp_history_status"] == "stale_snapshot"
        assert after["effective_station_id"] == "f21-main"
        assert not after["lldp_observed_neighbor_mac"] and not after["ap_uuid"] and not after["ap_mac"]
        assert not after["ap_terminal_available"] and not after["ap_optical"]["rx_power"]
        assert page["optical_abnormal_count"] == 0
        assert context()["items"] == []
        facts.replace_lldp_neighbors(switch_uuid, [{
            "local_interface": interface, "neighbor_mac": "0200-0000-2101",
            "collected_at": (datetime.fromisoformat(facts._now()) + timedelta(seconds=2)).isoformat(),
            "collect_run_uuid": "f21-after-lldp-disappearance",
        }], preserve_existing=False, complete_snapshot=True)
        # The production update job rebuilds physical identity after publishing
        # a collection. The fixture above invokes the writer directly.
        ApIdentityQueryService(db).rebuild_index("f21_synthetic_return")
        recovered, _ = read_row()
        assert recovered["lldp_match_status"] == "MATCHED" and recovered["ap_uuid"] == "F21-AP-1"
        assert recovered["ap_optical"]["rx_power"] == "-22.50"
        if not ap_side_evidence:
            assert [row["ap_uuid"] for row in context()["items"]] == ["F21-AP-1"], {
                label: recovered[label] for label in (
                    "ap_identity_entity_id", "identity_match_status", "ap_match_source", "lldp_history_status",
                )
            }


@pytest.mark.parametrize(("neighbors", "older_second"), [
    (("ap1", "ap2"), False), (("ap2", "ap1"), False), (("ap1", "ap1"), False),
    (("ap1", "ap2"), True),
])
def test_trackside_first_multi_neighbor_snapshot_does_not_choose_ap_by_row_order(tmp_path, neighbors, older_second):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    keys = seed(paths)
    switch_uuid = keys["f21-main"]
    db = Database(paths.site_db_path(SITE))
    facts = DeviceFactRepository(db)
    sample = datetime.fromisoformat(facts._now()) + timedelta(seconds=2)
    facts.replace_lldp_neighbors(switch_uuid, [{
        "local_interface": "XGE1/0/1",
        "neighbor_mac": {"ap1": "0200-0000-2101", "ap2": "0200-0000-2102"}[ap],
        "neighbor_interface": f"GE1/0/{index}",
        "chassis_id": {"ap1": "0200-0000-2101", "ap2": "0200-0000-2102"}[ap],
        "collect_run_uuid": "f21-older-lldp" if older_second and index == 2 else "f21-one-lldp-snapshot",
        "collected_at": (sample - timedelta(minutes=1 if older_second and index == 2 else 0)).isoformat(),
    } for index, ap in enumerate(neighbors, 1)], preserve_existing=False, complete_snapshot=True)
    persisted = facts.list_lldp_neighbors(switch_uuid)
    selected_batch = [row for row in persisted if row["collect_run_uuid"] == "f21-one-lldp-snapshot"]
    assert {row["neighbor_mac"] for row in selected_batch} == (
        {"0200-0000-2101"} if older_second or neighbors[0] == neighbors[1]
        else {"0200-0000-2101", "0200-0000-2102"}
    ), [(row["collect_run_uuid"], row["neighbor_mac"], row["neighbor_interface"], row["neighbor_present"]) for row in persisted]
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    export_rows = neighbors == ("ap1", "ap2") and not older_second
    if export_rows:
        export = FakeExportProcessAdapter(app.state.task_service)
        app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
            paths, app.state.task_service, process_adapter=FakeLocalProcessAdapter(app.state.task_service),
            export_adapter=export,
        )
        for feature in ("capability.trackside_ap.export", "capability.rail_transit.task_control"):
            _enable_feature(app, feature)
    _enable_feature(app, "module.trackside_ap")
    with TestClient(app) as client:
        page = _response(client.get(BUSINESS + "/rows", params={"expected_site": SITE}))
        if export_rows:
            workbook = current_workbook(client, app, export)
            assert len(workbook["轨旁AP业务"][0]) == 12
    row = next(row for row in page["items"] if row["switch_device_uuid"] == switch_uuid)
    if neighbors[0] != neighbors[1] and not older_second:
        assert row["lldp_match_status"] == "AMBIGUOUS"
        assert row["lldp_history_status"] == "current_conflict"
        assert not row["lldp_observed_neighbor_mac"] and row["identity_match_status"] != "matched"
        assert not row["ap_uuid"] and not row["ap_mac"] and not row["ap_optical"]["rx_power"]
        assert row["effective_station_id"] == "f21-main"
        assert page["optical_abnormal_count"] == 0
    else:
        assert row["lldp_match_status"] == "MATCHED" and row["ap_uuid"] == "F21-AP-1"
        assert row["ap_optical"]["rx_power"] == "-22.50"


@pytest.mark.parametrize("evidence", [
    "other_switch", "unlocated", "multiple_aps", "exact_switch", "unique_name", "current_lldp",
    "other_phase", "out_of_work_scope",
])
def test_trackside_missing_switch_lldp_does_not_infer_another_stations_ap(tmp_path, evidence):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    keys = seed(paths, skip_lldp_stations=("f21-depot",))
    if evidence == "other_phase":
        # Keep the phase selection real and leave the excluded switch in this
        # site's inventory, where its unscoped AP-side observation still exists.
        manager = SiteManager(paths)
        metadata = manager.load_site_metadata(SITE)
        manager.save_site_metadata(SITE, {**metadata, "project_phase": "phase_1"})
    db = Database(paths.site_db_path(SITE))
    devices, facts, ac = DeviceRepository(db), DeviceFactRepository(db), AcRepository(db)
    for station, mac in (("f21-main", "0200-0000-aa01"), ("f21-depot", "0200-0000-aa02")):
        switch = devices.get_by_uuid(keys[station])
        assert switch is not None
        switch.mac_address = mac
        if station == "f21-depot" and evidence == "unique_name":
            switch.name = "F21-unique-depot"
        if station == "f21-main":
            if evidence == "other_phase":
                switch.project_phase = "phase_2"
            if evidence == "out_of_work_scope":
                switch.work_scope_status = "excluded"
        devices.update(switch)
    if evidence in {"other_phase", "out_of_work_scope"}:
        yard_switch = devices.get_by_uuid(keys["f21-yard"])
        assert yard_switch is not None
        yard_switch.name = "Unrelated yard switch"
        devices.update(yard_switch)
    depot_uuid = keys["f21-depot"]
    facts.replace_device_interfaces(depot_uuid, [{
        "interface_name": "XGE1/0/1", "description": "Trackside AP",
        "link_status": "UP", "port_status": "access", "pvid": "922",
    }])
    facts.replace_lldp_neighbors(depot_uuid, (
        [{"local_interface": "XGE1/0/1", "neighbor_mac": "0200-0000-2102"}]
        if evidence == "current_lldp" else []
    ), preserve_existing=False, complete_snapshot=True)
    hidden_owner = evidence in {"other_phase", "out_of_work_scope"}
    candidate_index = 1 if hidden_owner or evidence in {"other_switch", "unlocated", "current_lldp"} else 2
    sample = datetime.now(UTC).isoformat()
    ac.replace_fit_ap_optical("f21-simulated-controller", [{
        "ap_uuid": f"F21-AP-{index}", "ap_name": f"F21-AP-{index}", "ap_mac": f"0200-0000-210{index}",
        "status": "success", "rx_power": "-22.50" if index == 1 else "-9.00",
        "collected_at": sample, "updated_at": sample,
        **({
            "neighbor_device_name": "F21-unique-depot" if evidence == "unique_name" else "同名交换机",
            "neighbor_interface": "XGE1/0/1",
            "neighbor_mac": {"other_switch": "0200-0000-aa01", "exact_switch": "0200-0000-aa02",
                             "multiple_aps": "0200-0000-aa02", "current_lldp": "0200-0000-aa01"}.get(evidence),
        } if index == candidate_index or evidence == "multiple_aps" and index == 1 else {}),
    } for index in (1, 2, 3)])
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    _enable_feature(app, "module.trackside_ap")
    with TestClient(app) as client:
        rows = _response(client.get(BUSINESS + "/rows", params={"expected_site": SITE}))["items"]
    main = next((row for row in rows if row["switch_device_uuid"] == keys["f21-main"]), None)
    depot = next(row for row in rows if row["switch_device_uuid"] == depot_uuid and row["interface_name"].endswith("1/0/1"))
    if hidden_owner:
        assert main is None
        assert len(rows) == (1 if evidence == "other_phase" else 2)
        assert depot["effective_station_id"] == "f21-depot"
    else:
        assert main is not None
        assert main["ap_uuid"] == "F21-AP-1" and main["lldp_match_status"] == "MATCHED"
        assert main["ap_optical"]["rx_power"] == "-22.50"
    if hidden_owner or evidence in {"other_switch", "unlocated", "multiple_aps"}:
        assert not depot["ap_uuid"] and not depot["ap_mac"]
        assert not depot["ap_optical"]["rx_power"]
        assert depot["ap_optical_status"] != "offline"
    else:
        assert depot["ap_uuid"] == "F21-AP-2"
        assert depot["ap_optical"]["rx_power"] == "-9.00"
        if evidence == "current_lldp":
            assert depot["lldp_match_status"] == "MATCHED"
        else:
            assert depot["lldp_match_status"] == "LLDP_EXACT_MATCH_PENDING"
            assert depot["lldp_history_status"] == "stale_snapshot"


def test_trackside_selected_offline_ledger_keeps_current_station_and_historical_neighbor(tmp_path):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    keys = seed(paths)
    db = Database(paths.site_db_path(SITE))
    devices = DeviceRepository(db)
    historical_switch = devices.get_by_uuid(keys["f21-main"])
    assert historical_switch is not None
    historical_switch.name = "F21-historical-station-switch"
    devices.update(historical_switch)
    sampled_at = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    with closing(db.connect()) as conn, conn:
        upsert_lldp_current_and_history(conn, {
            "ac_device_uuid": "f21-simulated-controller", "ap_uuid": "F21-AP-3",
            "ap_name": "F21-AP-3", "ap_mac": "0200-0000-2103",
            "local_interface": "GE1/0/1", "neighbor_device_name": historical_switch.name,
            "neighbor_mac": "0200-0000-9901", "neighbor_interface": "GE1/0/19",
            "collected_at": sampled_at,
        })
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    export = FakeExportProcessAdapter(app.state.task_service)
    app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
        paths, app.state.task_service, process_adapter=FakeLocalProcessAdapter(app.state.task_service),
        export_adapter=export,
    )
    for feature in ("module.trackside_ap", "capability.trackside_ap.export", "capability.rail_transit.task_control"):
        _enable_feature(app, feature)
    with TestClient(app) as client:
        yard = current_workbook(client, app, export, stations=["试验停车场"])
        history_station = current_workbook(client, app, export, stations=["同名地点"])

    headers, *rows = yard["AP离线台账"]
    ap = next(dict(zip(headers, row)) for row in rows if row[headers.index("AP名称")] == "F21-AP-3")
    assert ap["归属站点"] == "试验停车场"
    assert ap["历史邻居交换机"] == historical_switch.name
    assert ap["历史邻居接口"] == "GE1/0/19"
    headers, *rows = history_station["AP离线台账"]
    assert all(row[headers.index("AP名称")] != "F21-AP-3" for row in rows)
    for workbook in (yard, history_station):
        assert len(workbook["轨旁AP业务"][0]) == 12
    stats_headers, stats_values = yard["AP离线情况"][:2]
    stats = dict(zip(stats_headers, stats_values))
    assert stats["AP总数"] == "1" and stats["离线AP数"] == "1"
    assert stats["有历史LLDP记录"] == "1"
    snapshot = TracksideApWpsSyncService(paths)._build_snapshot(SITE, stations=["试验停车场"])
    assert snapshot["workbook"]["offline_ledger_rows"][0]["last_lldp_at"] == sampled_at


@pytest.mark.parametrize("state", ["fresh", "stale", "failed", "different_mac"])
def test_trackside_treatment_export_separates_current_ap_power_from_history(tmp_path, state):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    now = datetime.now(UTC).replace(microsecond=0)
    sample = (now - timedelta(minutes=5 if state in {"fresh", "failed"} else 1500)).isoformat()
    seed(paths, first_sample_time=sample)
    db = Database(paths.site_db_path(SITE))
    ap_uuid, mac = "F21-AP-1", "0200-0000-2101"
    if state == "failed":
        AcRepository(db).replace_fit_ap_optical("f21-simulated-controller", [{
            "ap_uuid": ap_uuid, "ap_name": ap_uuid, "ap_mac": mac, "status": "failed",
            "collected_at": (now - timedelta(minutes=1)).isoformat(), "updated_at": now.isoformat(),
        }])
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "UPDATE ap_optical_treatment_events SET ap_name=?, ap_mac=?, worst_abnormal_side=?, "
            "first_ap_rx_dbm=?, worst_ap_rx_dbm=?, recovered_ap_rx_dbm=? WHERE site_id=? AND ap_uuid=?",
            ("B11 fixture", "0200-0000-99ff" if state == "different_mac" else mac,
             "AP", "-24.0", "-26.0", "-9.0", SITE, ap_uuid),
        )
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    export = FakeExportProcessAdapter(app.state.task_service)
    app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
        paths, app.state.task_service, process_adapter=FakeLocalProcessAdapter(app.state.task_service),
        export_adapter=export,
    )
    for feature in ("module.trackside_ap", "capability.trackside_ap.export", "capability.rail_transit.task_control"):
        _enable_feature(app, feature)
    with TestClient(app) as client:
        workbook = current_workbook(client, app, export)
    sheet = workbook["AP光衰处理记录"]
    assert len(workbook["轨旁AP业务"][0]) == 12

    def assert_cells(cells):
        headers = list(cells[0])
        row = next(entry for entry in cells[1:] if entry[headers.index("AP名称")] == "B11 fixture")
        for label, expected in (("首次", -24), ("最差", -26), ("恢复", -9)):
            assert float(next(row[i] for i, title in enumerate(headers) if label + "接收光功率" in title)) == expected
        current = next(row[i] for i, title in enumerate(headers) if "当前接收光功率" in title)
        if state in {"stale", "failed"}:
            assert current == "-"
        else:
            assert float(current) == -22.5

    assert_cells(sheet)
    wps = TracksideApWpsSyncService(paths)
    payload, *_ = wps._build_workbook_dto(SITE, "b11-dto", wps._build_snapshot(SITE))
    assert_cells(next(sheet.cells for sheet in payload.sheets if sheet.sheet_name == "AP光衰处理记录"))



@pytest.mark.parametrize(
    "authority",
    ["valid", "shared_uuid", "wrong_mac", "never_succeeded", "unproven_time", "newer_read", "missing_authority"],
)
def test_trackside_failed_ap_keeps_only_its_verified_earlier_dom_in_last_known(tmp_path, monkeypatch, authority):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    first_at = (now - timedelta(minutes=5)).isoformat()
    failed_at = (now - timedelta(minutes=1)).isoformat()
    seed(paths, first_sample_time=first_at, include_first_dom=authority != "never_succeeded")
    db = Database(paths.site_db_path(SITE))
    ac = AcRepository(db)
    controller = "f21-simulated-controller"
    target = {"ap_uuid": "F21-AP-1", "ap_name": "F21-AP-1", "ap_mac": "0200-0000-2101"}
    ac.replace_fit_ap_optical(controller, [{
        **target, "status": "failed", "error_message": "fixture optical timeout",
        "collected_at": failed_at, "updated_at": now.isoformat(),
    }])
    if authority == "shared_uuid":
        ac.replace_fit_ap_optical("different-controller", [{
            **target, "status": "success", "rx_power": "-23.20",
            "collected_at": (now - timedelta(minutes=4)).isoformat(),
        }])
    else:
        # Synthetic authority corruption or a newer concurrent endpoint, after
        # the failed legacy snapshot was written; do not modify the app data path.
        with closing(db.connect()) as conn, conn:
            if authority == "wrong_mac":
                conn.execute(
                    "UPDATE optical_current SET ap_mac=?, ap_mac_normalized=? "
                    "WHERE site_id=? AND ap_identity=? AND side='AP'",
                    ("0200-0000-99ff", "0200000099ff", SITE, target["ap_uuid"]),
                )
            elif authority == "unproven_time":
                conn.execute(
                    "UPDATE optical_current SET collected_at=? "
                    "WHERE site_id=? AND ap_identity=? AND side='AP'",
                    ((now - timedelta(minutes=3)).isoformat(), SITE, target["ap_uuid"]),
                )
            elif authority == "missing_authority":
                conn.execute("DROP TABLE optical_retention_meta")
            elif authority == "newer_read":
                conn.execute(
                    "UPDATE optical_current SET collected_at=?, "
                    "payload_json=json_set(payload_json, '$.collected_at', ?) "
                    "WHERE site_id=? AND ap_identity=? AND side='AP'",
                    (now.isoformat(), now.isoformat(), SITE, target["ap_uuid"]),
                )
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "absent",
    )
    for feature in ("capability.trackside_ap.plan", "module.trackside_ap"):
        _enable_feature(app, feature)

    sql = []
    if authority == "valid":
        original_connect = Database.connect_readonly

        def trace_reads(self):
            connection = original_connect(self)
            connection.set_trace_callback(sql.append)
            return connection

        monkeypatch.setattr(Database, "connect_readonly", trace_reads)

    with TestClient(app) as client:
        rows = _response(client.get(BUSINESS + "/rows", params={
            "query": target["ap_name"], "page_size": 1, "expected_site": SITE,
        }))
        status = _response(client.get(BUSINESS + "/plan/online-status", params={"expected_site": SITE}))
    row, = rows["items"]
    assert rows["total"] == 1
    assert row["ap_name"] == target["ap_name"]
    assert row["ap_rx_power"] in (None, "")
    assert row["ap_optical"]["collection_status"] == "failed"
    assert row["ap_optical"]["rx_power"] == row["ap_optical"]["collected_at"] == ""
    if authority == "valid":
        assert float(row["ap_optical"]["last_known_rx_power"]) == -22.50
        assert row["ap_optical"]["last_known_collected_at"] == first_at
        assert row["ap_optical"]["last_known_collected_at"] != failed_at
        endpoint_reads = [statement for statement in sql if "ap_identity IN" in statement and "optical_current" in statement]
        statement, = endpoint_reads
        assert "ap_identity IN ('F21-AP-1')" in statement
        with closing(db.connect_readonly()) as conn:
            steps = conn.execute(f"EXPLAIN QUERY PLAN {statement}").fetchall()
        assert any("SEARCH optical_current USING INDEX" in str(step[3]) for step in steps)
        assert not any("SCAN optical_current" in str(step[3]) for step in steps)
        with pytest.raises(ValueError, match="limited to 200"):
            ac.list_ap_optical_endpoints_for_page(["fixture-ap"] * 201)
    else:
        assert row["ap_optical"]["last_known_rx_power"] == row["ap_optical"]["last_known_collected_at"] == ""
    assert rows["optical_abnormal_count"] == status["optical_problem_count"] == 0
