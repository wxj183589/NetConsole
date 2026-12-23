"""Actual XLSX roundtrip and no-clobber operator publication on isolated fixtures."""
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import os

import pytest
from openpyxl import load_workbook

from netconsole.application.rail_transit import v2_trackside_ap_export as export
from netconsole.backend.v2_persistent_trackside_ap import install_persistent_trackside_ap_route
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_integer_foundation import isolated  # noqa: F401
from test_v2_persistent_trackside_ap import inventory  # noqa: F401
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401

_LAUNCH = "a"*32
_HEADERS = (
    "站点", "车站交换机", "交换机厂商", "接口", "链路", "AP MAC", "AP名称", "交换机侧收光光衰",
    "交换机侧光衰状态", "AP侧收光光衰", "AP侧光衰状态", "业务更新时间",
)


def test_actual_workbook_all_pages_unplanned_station_depot_parking_and_exact_values(inventory):  # noqa: F811
    site, scope, ap, missing, *_ = inventory
    optics = inventory[-1]
    optics(stamp=104, rx=0)
    depot = site.register_organization("TEST depot", "depot")
    parking = site.register_organization("TEST parking", "parking_yard")
    site.register_device("TEST depot AP", kind="fit_ap", org_id=depot)
    site.register_device("=unsafe_formula()", kind="fit_ap", org_id=parking)
    for i in range(41):
        site.register_device(f"TEST extra AP {i}", kind="fit_ap")
    before = {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    result = export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH)
    assert result.site_id == site.site_id and result.launch_id == _LAUNCH and result.row_count == 45
    workbook = load_workbook(BytesIO(result.data), data_only=False)
    try:
        sheet = workbook["轨旁AP业务"]
        assert tuple(cell.value for cell in sheet[1]) == _HEADERS
        assert sheet.max_column == 12 and sheet.max_row == result.row_count + 1
        values = {row[6].value: row for row in list(sheet.rows)[1:]}
        unplanned = values["TEST unplanned AP"]
        assert tuple(cell.value for cell in unplanned) == (
            "TEST station", "TEST switch", "未知", "GE1/0/1", "未知", "aa:bb:cc:dd:ee:ff",
            "TEST unplanned AP", None, "未知", 0, "未知", "104",
        )
        assert unplanned[9].data_type == "n" and unplanned[11].data_type == "s"
        assert values["TEST planned missing AP"][9].value is None
        assert values["TEST depot AP"][0].value == "TEST depot"
        assert values["=unsafe_formula()"][0].value == "TEST parking"
        assert values["=unsafe_formula()"][6].data_type == "s"
        assert len(values) == result.row_count
        evidence = list(workbook["观测证据"].values)
        assert len(evidence) == 46
        assert evidence[1][:6] == (2, str(ap), str(inventory[5]), "not_recorded", "reported_ip_match", "observed")
        assert evidence[2][1] == str(missing) and evidence[2][3] == "segment_recorded"
        notes = dict(list(workbook["证据范围"].values)[1:])
        assert notes["局点整数ID"] == str(site.site_id) and notes["启动ID"] == _LAUNCH
        assert notes["业务记录数"] == 45 and notes["已验证零邻居交换机管理地址观测数"] == 1
    finally:
        workbook.close()
    assert before == {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_no_fake_complete_workbook_when_dynamic_unavailable_or_scope_changes(inventory, monkeypatch):  # noqa: F811
    site, scope, *_ = inventory
    static_only = _ReadOnlySite(scope.directory, scope.site_id, scope.closed, domains=("static",))
    with pytest.raises(PermissionError):
        export.build_trackside_ap_workbook(static_only, launch_id=_LAUNCH)
    with pytest.raises(PermissionError):
        export.build_trackside_ap_workbook(scope, launch_id="unapproved")
    monkeypatch.setattr(export, "_MAX_ROWS", 1)
    with pytest.raises(ValueError, match="row limit"):
        export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH)
    monkeypatch.setattr(export, "_MAX_ROWS", 10_000)
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("UPDATE switch_lldp_current SET neighbors_json='bad' WHERE neighbors_json != '[]'")
    with pytest.raises(ValueError, match="facts unavailable"):
        export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH)


def test_private_export_surface_has_no_renderer_path_and_binds_workbook_to_exact_scope(inventory, monkeypatch):  # noqa: F811
    from types import SimpleNamespace
    from fastapi import FastAPI

    _, scope, *_ = inventory
    app = FastAPI()
    install_persistent_trackside_ap_route(app, scope, _LAUNCH)
    result = app.state.capture_trackside_ap_workbook()
    assert result.site_id == scope.site_id and result.launch_id == _LAUNCH
    assert all("export" not in path.path for path in app.routes)
    app_static = FastAPI()
    install_persistent_trackside_ap_route(app_static, replace(scope, domains=("static",)), _LAUNCH)
    assert app_static.state.capture_trackside_ap_workbook is None
    calls = []
    destination = SimpleNamespace()
    monkeypatch.setattr(export, "_publish_approved_export_bytes", lambda *a, **k: calls.append((a, k)))
    for bad in ("bad.json", "../bad.xlsx", "CON.xlsx", "bad.xlsx:stream"):
        with pytest.raises(ValueError):
            export.publish_trackside_ap_workbook(destination, bad, result, site_id=scope.site_id, launch_id=_LAUNCH)
    with pytest.raises(ValueError):
        export.publish_trackside_ap_workbook(destination, "safe.xlsx", result, site_id=12, launch_id=_LAUNCH)
    with pytest.raises(ValueError):
        export.publish_trackside_ap_workbook(destination, "safe.xlsx", result, site_id=scope.site_id, launch_id="b"*32)
    assert not calls
    export.publish_trackside_ap_workbook(destination, "safe.xlsx", result, site_id=scope.site_id, launch_id=_LAUNCH)
    assert calls == [((destination, "safe.xlsx", result.data), {"site_id": scope.site_id})]


@pytest.mark.skipif(os.name != "nt", reason="actual disposable Windows native output fixture required")
def test_native_trackside_excel_create_new_preserves_original(inventory, control_temp):  # noqa: F811
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

    _, scope, *_ = inventory
    result = export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH)
    destination = control_temp / "synthetic-ap-export"
    destination.mkdir()
    _acl(destination)
    target = destination / "trackside-test.xlsx"
    with pin_operator_private_windows_profile(destination) as held:
        export.publish_trackside_ap_workbook(held, target.name, result, site_id=scope.site_id, launch_id=_LAUNCH)
        assert target.read_bytes() == result.data
        with pytest.raises(FileExistsError):
            export.publish_trackside_ap_workbook(held, target.name, result, site_id=scope.site_id, launch_id=_LAUNCH)
        assert target.read_bytes() == result.data
        assert list(destination.iterdir()) == [target]
    workbook = load_workbook(target, data_only=True)
    try:
        assert workbook["轨旁AP业务"].max_column == 12
        assert workbook["轨旁AP业务"].max_row == result.row_count + 1
    finally:
        workbook.close()


def test_workbook_retains_native_switch_link_rx_and_independent_timestamp(inventory):  # noqa: F811
    from test_v2_persistent_trackside_ap import publish_trackside_switch_port

    _, scope, *_ = inventory
    publish_trackside_switch_port(inventory, ports=[{
        "interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-2.10",
    }])
    result = export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH)
    workbook = load_workbook(BytesIO(result.data), data_only=True)
    try:
        row = list(workbook["轨旁AP业务"].values)[1]
        assert (row[4], row[7], row[8], row[11]) == ("UP", -2.1, "未知", "103")
        evidence = list(workbook["观测证据"].values)
        assert evidence[0][-1] == "交换机端口观测时间（Unix ns）"
        assert evidence[1][-3:] == ("100", "101", "103")
    finally:
        workbook.close()
