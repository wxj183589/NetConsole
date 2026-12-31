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
    "交换机端口报告状态", "交换机侧光衰状态", "AP侧收光光衰", "AP侧光衰状态", "业务更新时间",
)


def test_workbook_suppresses_unverified_switch_ports_without_losing_independent_facts(inventory):  # noqa: F811
    from test_v2_persistent_trackside_ap import publish_trackside_switch_port

    _, scope, *_ = inventory
    publish_trackside_switch_port(inventory, ports=[{"interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-3"}])
    result = export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH, _verify_ports=lambda row: False)
    workbook = load_workbook(BytesIO(result.data), data_only=False)
    try:
        sheet = workbook["轨旁AP业务"]
        row = tuple(cell.value for cell in sheet[2])
        assert sheet.max_column == 14 and row[1] == "TEST switch" and row[3] == "GE1/0/1"
        assert row[4] == "未知" and row[7] is None and row[8] == "未知" and row[10] == -7.5 and row[12] == "101"
        assert workbook["观测证据"].cell(2, 9).value is None
    finally:
        workbook.close()


def test_workbook_records_the_pinned_optical_settings_snapshot(inventory):  # noqa: F811
    _, scope, *_ = inventory
    version = "d" * 64

    result = export.build_trackside_ap_workbook(
        scope, launch_id=_LAUNCH, optical_threshold_dbm=-12.5,
        optical_settings_version=version,
    )
    workbook = load_workbook(BytesIO(result.data), data_only=True)
    try:
        notes = list(workbook.worksheets[1].values)
        assert ("Optical threshold dBm", -12.5) in notes
        assert ("Optical settings version", version) in notes
    finally:
        workbook.close()


def test_workbook_keeps_missing_optical_settings_unknown(inventory):  # noqa: F811
    _, scope, *_ = inventory

    result = export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH)
    workbook = load_workbook(BytesIO(result.data), data_only=True)
    try:
        notes = list(workbook.worksheets[1].values)
        assert ("Optical threshold dBm", None) in notes
        assert ("Optical settings version", None) in notes
    finally:
        workbook.close()


def test_workbook_exports_the_same_ap_business_optical_classification(inventory):  # noqa: F811
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_business

    site, scope, ap, *_ = inventory
    write_device_metadata(site, ap, vendor=None, model="WA6521", serial=None, expected_updated_at_ns=None)
    threshold = -7.4
    page = read_trackside_ap_business(
        scope, optical_threshold_dbm=threshold, optical_settings_version="d" * 64,
    )
    row = page["items"][0]
    assert (row["ap_business_optical_status"], row["ap_business_optical_reason"]) == (
        "abnormal", "rx_below_threshold",
    )

    result = export.build_trackside_ap_workbook(
        scope, launch_id=_LAUNCH, optical_threshold_dbm=threshold,
        optical_settings_version="d" * 64,
    )
    workbook = load_workbook(BytesIO(result.data), data_only=True)
    try:
        evidence = list(workbook["观测证据"].values)
        assert evidence[1][-2:] == (
            row["ap_business_optical_status"], row["ap_business_optical_reason"],
        )
        business = list(workbook.worksheets[0].values)
        assert business[1][-1] is row["optical_abnormal"] is True
    finally:
        workbook.close()


def test_native_export_rejects_a_stale_settings_version_until_the_page_refreshes(inventory):  # noqa: F811
    from contextlib import contextmanager
    import json
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.core.optical_rx_threshold import OPTICAL_RX_THRESHOLD_KEY
    from netconsole.core.paths import PathResolver
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata

    site, scope, ap, *_ = inventory
    write_device_metadata(site, ap, vendor=None, model="WA6521", serial=None, expected_updated_at_ns=None)
    settings = PathResolver(data_root=site.directory.parent).settings_path
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({OPTICAL_RX_THRESHOLD_KEY: -7.5}), encoding="utf-8")

    @contextmanager
    def hold_site(*, exclusive):
        assert exclusive is True
        yield scope, None, None

    runtime = SimpleNamespace(
        enrollment=SimpleNamespace(site_id=site.site_id, root=site.directory.parent),
        matches=lambda enrollment, launch: launch == _LAUNCH,
        collector_guard_drained=True, hold_site=hold_site,
    )
    app = FastAPI()
    token = "c" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH, runtime=runtime)
    path = "/api/v2/integer/catalog/trackside-ap"
    headers = {DESKTOP_SESSION_HEADER: token}
    page_query = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH}
    selected = {**page_query, "mode": "selected", "selected_ids": str(ap)}
    filtered = {**page_query, "mode": "filtered", "ap_name": "unplanned"}
    anomaly_flag = {"optical_anomaly_only": "1"}
    anomaly_filter = {**page_query, "mode": "filtered", **anomaly_flag}

    with TestClient(app) as client:
        page = client.get(path, params=page_query, headers=headers).json()
        version = page["optical_settings_version"]
        assert page["items"][0]["ap_business_optical_status"] == "normal"
        matching = client.get(path + "/export", params={**selected, "expected_optical_settings_version": version}, headers=headers)
        assert matching.status_code == 200, matching.text
        at_threshold = client.get(path + "/export", params={**anomaly_filter, "expected_optical_settings_version": version}, headers=headers)
        assert at_threshold.status_code == 200, at_threshold.text
        workbook = load_workbook(BytesIO(at_threshold.content), data_only=True)
        try:
            assert workbook["轨旁AP业务"].max_row == 1
        finally:
            workbook.close()

        settings.write_text(json.dumps({OPTICAL_RX_THRESHOLD_KEY: -7.4}), encoding="utf-8")
        for export_query in (selected, filtered, anomaly_filter):
            stale = client.get(path + "/export", params={**export_query, "expected_optical_settings_version": version}, headers=headers)
            assert stale.status_code == 409, stale.text
            assert stale.json()["detail"] == "trackside AP optical Settings changed; refresh the business page and retry"
            assert "Content-Disposition" not in stale.headers

        for invalid in ("D" * 64, "a" * 63, ""):
            bad_version = client.get(path + "/export", params={**selected, "expected_optical_settings_version": invalid}, headers=headers)
            assert bad_version.status_code == 400
        duplicate = list(selected.items()) + [("expected_optical_settings_version", version)] * 2
        assert client.get(path + "/export", params=duplicate, headers=headers).status_code == 400

        page = client.get(path, params=page_query, headers=headers).json()
        new_version = page["optical_settings_version"]
        assert new_version != version
        assert page["items"][0]["ap_business_optical_status"] == "abnormal"
        assert client.get(path + "/export", params=filtered, headers=headers).status_code == 200
        updated = client.get(path + "/export", params={**filtered, "expected_optical_settings_version": new_version}, headers=headers)
        assert updated.status_code == 200, updated.text
        workbook = load_workbook(BytesIO(updated.content), data_only=True)
        try:
            assert ("Optical settings version", new_version) in list(workbook["证据范围"].values)
            assert workbook["观测证据"].cell(2, 12).value == "abnormal"
            assert workbook["轨旁AP业务"].cell(2, 14).value is True
        finally:
            workbook.close()

        page = client.get(path, params={**page_query, **anomaly_flag}, headers=headers).json()
        assert [str(row["fit_ap_id"]) for row in page["items"]] == [str(ap)]
        version_key = {"expected_optical_settings_version": new_version}
        anomaly = client.get(path + "/export", params={**anomaly_filter, **version_key}, headers=headers)
        assert anomaly.status_code == 200, anomaly.text
        workbook = load_workbook(BytesIO(anomaly.content), data_only=True)
        try:
            notes = dict(list(workbook["证据范围"].values)[1:])
            assert notes["AP光衰业务筛选"] == "仅业务异常"
            assert notes["Optical settings version"] == page["optical_settings_version"]
            assert [row[1] for row in list(workbook["观测证据"].values)[1:]] == [str(ap)]
        finally:
            workbook.close()
        for invalid in (
            anomaly_filter,
            {**selected, **anomaly_flag, **version_key},
            {**anomaly_filter, **version_key, "selected_ids": str(ap)},
            {**anomaly_filter, **version_key, "mode": "all"},
            {**anomaly_filter, **version_key, "optical_anomaly_only": "0"},
            {**filtered, **version_key, "optical_anomaly_only": "2"},
        ):
            assert client.get(path + "/export", params=invalid, headers=headers).status_code == 400
        disabled = client.get(path + "/export", params={**filtered, "optical_anomaly_only": "0"}, headers=headers)
        assert disabled.status_code == 200, disabled.text


def test_workbook_marks_formal_station_conflict_without_discarding_independent_optical(inventory):  # noqa: F811
    site, scope, ap, *_ = inventory
    parent=site.register_organization("TEST another line", "line")
    other=site.register_organization("TEST station", "station", parent)
    site.save_device("TEST unplanned AP",kind="fit_ap",org_id=other,device_id=ap)
    before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    result=export.build_trackside_ap_workbook(scope,launch_id=_LAUNCH,ap_name="unplanned",association_state="ambiguous")
    workbook=load_workbook(BytesIO(result.data),data_only=True)
    try:
        values=list(workbook["轨旁AP业务"].values)
        assert len(values)==2 and values[1][1]==values[1][3]=="未知"
        assert values[1][10]==-7.5
        evidence=list(workbook["观测证据"].values)[1]
        assert evidence[1]==str(ap) and evidence[4]=="ambiguous" and evidence[5]=="observed"
    finally:
        workbook.close()
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_workbook_global_query_exports_only_matching_business_rows(inventory):  # noqa: F811
    _, scope, ap, *_ = inventory
    result = export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH, query="ge1/0/1")
    workbook = load_workbook(BytesIO(result.data), data_only=True)
    try:
        rows = list(workbook["轨旁AP业务"].values)
        assert len(rows) == 2
        assert rows[1][3] == "GE1/0/1" and rows[1][6] == "TEST unplanned AP"
        notes = list(workbook["证据范围"].values)
        assert ("全局检索", "ge1/0/1") in notes
        evidence = list(workbook["观测证据"].values)
        assert evidence[1][1] == str(ap)
    finally:
        workbook.close()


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
        assert tuple(cell.value for cell in sheet[1][:-1]) == _HEADERS
        assert sheet[1][-1].value == export._COLUMNS[-1][1]
        assert sheet.max_column == 14 and sheet.max_row == result.row_count + 1
        values = {row[6].value: row for row in list(sheet.rows)[1:]}
        unplanned = values["TEST unplanned AP"]
        assert tuple(cell.value for cell in unplanned[:-1]) == (
            "TEST station", "TEST switch", "未知", "GE1/0/1", "未知", "aa:bb:cc:dd:ee:ff",
            "TEST unplanned AP", None, "未知", "未知", 0, "未知", "104",
        )
        assert unplanned[-1].value is False
        assert unplanned[10].data_type == "n" and unplanned[12].data_type == "s"
        assert values["TEST planned missing AP"][10].value is None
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
        assert workbook["轨旁AP业务"].max_column == 14
        assert workbook["轨旁AP业务"].cell(1, 14).value == "光衰异常"
        assert workbook["轨旁AP业务"].max_row == result.row_count + 1
    finally:
        workbook.close()


def test_workbook_retains_native_switch_link_rx_and_independent_timestamp(inventory):  # noqa: F811
    from test_v2_persistent_trackside_ap import publish_trackside_switch_port

    _, scope, *_ = inventory
    publish_trackside_switch_port(inventory, ports=[{
        "interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-2.10", "status": "module_ready",
    }])
    result = export.build_trackside_ap_workbook(scope, launch_id=_LAUNCH)
    workbook = load_workbook(BytesIO(result.data), data_only=True)
    try:
        row = list(workbook["轨旁AP业务"].values)[1]
        assert (row[4], row[7], row[8], row[9], row[10], row[11], row[12]) == (
            "UP", -2.1, "module_ready", "未知", -7.5, "未知", "103",
        )
        evidence = list(workbook["观测证据"].values)
        assert evidence[0][8] == "交换机端口观测时间（Unix ns）"
        assert evidence[1][6:9] == ("100", "101", "103")
    finally:
        workbook.close()
    # A later AP observation updates only its own side and the maximum
    # business timestamp. It cannot freshen the independent switch evidence.
    inventory[-1](stamp=104,rx=-9.5)
    workbook=load_workbook(BytesIO(export.build_trackside_ap_workbook(scope,launch_id=_LAUNCH).data),data_only=True)
    try:
        row=list(workbook["轨旁AP业务"].values)[1]
        evidence=list(workbook["观测证据"].values)[1]
        assert (row[7],row[10],row[12])==(-2.1,-9.5,"104")
        assert evidence[6:9]==("100","104","103")
    finally:
        workbook.close()



def test_export_window_matches_original_pages_and_scans_once_per_window(inventory,monkeypatch):
    """Exact pages, wire identities, unknowns and observations must remain equal."""
    import json
    from time import perf_counter
    from netconsole.core.v2_integer_identity import SourceDeviceKey,decode_id
    from netconsole.repositories import v2_persistent_trackside_ap as reader
    from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp
    site,scope,ap,missing,_,ac,source,*_=inventory
    count=1000 if os.environ.get("NC_TRACKSIDE_BENCH_CHILDREN")=="1" else 81
    switches=80 if count==1000 else 5
    ips=[]
    for i in range(count):
        device=site.register_device(f"Scope AP {i}",kind="fit_ap")
        address=f"198.18.{i//250}.{i%250+1}"
        site.register_management_address(device,"PRIMARY",address)
        ips.append(address)
    duplicate=site.register_device("Duplicate address",kind="fit_ap")
    site.register_management_address(duplicate,"BACKUP",ips[0])
    for i in range(switches):
        switch=site.register_device(f"Scope switch {i}",kind="switch")
        address_id=site.register_management_address(switch,"PRIMARY",f"192.0.2.{50+i}")
        site.bind_source_device(SourceDeviceKey(source,1,10000+i),switch)
        neighbors=[]
        for j,ip in enumerate(ips[i::switches]):
            neighbors.append({"neighbor_ip":ip,"local_interface":f"GE1/0/{j+1}","neighbor_mac":"00:11:22:33:44:55"})
        for j in range(25):
            neighbors.append({"neighbor_ip":f"198.19.{i}.{j+1}","local_interface":f"GE2/0/{j+1}"})
        _publish_verified_switch_lldp(scope,(switch,address_id,source,1,200,"a"*64,
            json.dumps(neighbors,sort_keys=True,separators=(",",":"))))
    class Instrumented:
        def __init__(self):
            self.ll_scan=0;self.zero_scan=0
        def __getattr__(self,key):return getattr(scope,key)
        def _open(self,domain,**kwargs):
            connection=scope._open(domain,**kwargs)
            if domain=="dynamic":
                def trace(statement):
                    if "FROM switch_lldp_current l, json_each" in statement:self.ll_scan+=1
                    if "FROM switch_lldp_current WHERE neighbors_json='[]'" in statement:self.zero_scan+=1
                connection.set_trace_callback(trace)
            return connection
    def baseline(view):
        after=None
        while True:
            row=reader.read_trackside_ap_business(view,after_id=after);yield row
            if row["next_cursor"] is None:return
            after=decode_id(row["next_cursor"])
    old=Instrumented();started=perf_counter();expected=list(baseline(old));old_time=perf_counter()-started
    new=Instrumented();started=perf_counter();actual=list(reader.iter_trackside_ap_snapshot_pages(new));new_time=perf_counter()-started
    assert expected==actual
    assert old.ll_scan>new.ll_scan and old.zero_scan>new.zero_scan
    assert new.ll_scan==(len(actual)+reader._EXPORT_WINDOW_PAGES-1)//reader._EXPORT_WINDOW_PAGES
    assert new.zero_scan==1
    assert next(row for row in actual[-1]["items"] if row["ap_name"]=="Duplicate address")["association_state"]=="ambiguous"
    assert next(row for page in actual for row in page["items"] if row["ap_name"]=="Scope AP 0")["association_state"]=="ambiguous"
    print(f"trackside {count+3} AP rows, {switches+2} switch snapshots: baseline {old.ll_scan} neighbor scans/{old.zero_scan} zero scans {old_time:.3f}s, new {new.ll_scan}/{new.zero_scan} {new_time:.3f}s")
    if os.environ.get("NC_TRACKSIDE_BENCH_CHILDREN")=="1":
        # Separate Linux processes measure complete XLSX work, not only SQL.
        import statistics,subprocess,sys
        script=r"""
import json,resource,sys
from pathlib import Path
from threading import Event
from time import perf_counter
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories import v2_persistent_trackside_ap as reader
from netconsole.application.rail_transit import v2_trackside_ap_export as exporter
scope=_ReadOnlySite(Path(sys.argv[1]),int(sys.argv[2]),Event())
def baseline(site,**filters):
    after=None
    while True:
        page=reader.read_trackside_ap_business(site,after_id=after,**filters);yield page
        if page["next_cursor"] is None:return
        after=int(page["next_cursor"])
if sys.argv[3]=="baseline":exporter.iter_trackside_ap_snapshot_pages=baseline
start=perf_counter()
workbook=exporter.build_trackside_ap_workbook(scope,launch_id="a"*32)
print(json.dumps({"seconds":perf_counter()-start,"peak_rss_mib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,"rows":workbook.row_count,"xlsx_bytes":len(workbook.data)}))
"""
        for mode in ("baseline","window"):
            samples=[json.loads(subprocess.check_output([sys.executable,"-c",script,str(scope.directory),str(scope.site_id),mode],text=True)) for _ in range(3)]
            assert all(sample["rows"]==count+3 for sample in samples)
            print(mode,"whole-xlsx",json.dumps(samples),"median seconds",statistics.median(s["seconds"] for s in samples))
    monkeypatch.setattr(reader,"_EXPORT_WINDOW_BYTES",1)
    assert list(reader.iter_trackside_ap_snapshot_pages(scope))==expected


def test_workbook_uses_confirmed_vendor_shared_snapshot_and_independent_static_time(inventory):
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_business
    site,scope,*_=inventory
    live=read_trackside_ap_business(scope)["items"][0]
    proof=write_device_metadata(site,live["switch_device_id"],vendor="Confirmed vendor",model=None,serial=None,expected_updated_at_ns=None)
    before={p:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    exported=export.build_trackside_ap_workbook(scope,launch_id=_LAUNCH)
    workbook=load_workbook(BytesIO(exported.data),data_only=False)
    try:
        rows=list(workbook["轨旁AP业务"].values)
        assert rows[1][2]=="Confirmed vendor" and rows[1][12]==live["updated_at"]
        assert rows[2][2]=="未知"
        evidence=list(workbook["观测证据"].values)
        assert evidence[1][9:11]==("USER_CONFIRMED",str(proof.updated_at_ns))
        assert evidence[1][11:]==("unknown","confirmed_model_unavailable")
        assert evidence[2][-2:]==("unknown","confirmed_model_unavailable")
    finally:
        workbook.close()
    assert all(p.read_bytes()==raw for p,raw in before.items())


def test_filtered_native_http_workbook_matches_evidence_across_pages_and_bounds_scan(inventory, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend import v2_persistent_trackside_ap as trackside_backend

    site, scope, ap, missing, *_ = inventory
    for index in range(43):
        site.register_device(f"TEST no evidence AP {index:02}", kind="fit_ap")
    before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}

    @contextmanager
    def hold_site(*,exclusive):
        assert exclusive is True
        yield scope,None,None

    runtime=SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id,root=site.directory.parent),
        matches=lambda enrollment,launch:launch==_LAUNCH,collector_guard_drained=True,hold_site=hold_site)
    settings_roots=[]
    def pinned_threshold(paths):
        settings_roots.append(paths.data_root)
        return -12.5,"e"*64
    monkeypatch.setattr(trackside_backend,"read_optical_rx_threshold_snapshot",pinned_threshold)
    app=FastAPI()
    token="c"*32
    app.add_middleware(DesktopSessionMiddleware,token=token)
    install_persistent_trackside_ap_route(app,scope,_LAUNCH,runtime=runtime)
    path="/api/v2/integer/catalog/trackside-ap/export"
    query={"site_id":str(site.site_id),"requested_launch_id":_LAUNCH,"mode":"filtered",
        "ap_name":"TEST","optical_state":"not_observed","association_state":"not_observed"}
    with TestClient(app) as client:
        headers={DESKTOP_SESSION_HEADER:token}
        response=client.get(path,params=query,headers=headers)
        assert response.status_code==200,response.text
        workbook=load_workbook(BytesIO(response.content),data_only=True)
        try:
            values=list(workbook["轨旁AP业务"].values)
            assert len(values)==45 # 44 matching rows plus one header; observed AP excluded
            names=[row[6] for row in values[1:]]
            assert "TEST unplanned AP" not in names and "TEST no evidence AP 42" in names
            assert len(set(names))==44
            note_rows=list(workbook.worksheets[1].values)
            assert ("Optical threshold dBm",-12.5) in note_rows
            assert ("Optical settings version","e"*64) in note_rows
            evidence=list(workbook["观测证据"].values)[1:]
            assert evidence[0][1]==str(missing)
            assert all(row[4:6]==("not_observed","not_observed") for row in evidence)
            notes=dict(list(workbook["证据范围"].values)[1:])
            assert notes["业务记录数"]==44 and notes["已核查范围内 AP 数"]==45
            assert notes["AP光衰观测状态筛选"]==notes["LLDP关联状态筛选"]=="not_observed"
        finally:
            workbook.close()
        assert settings_roots==[site.directory.parent]
        list_query={k:v for k,v in query.items() if k!="mode"}
        first=client.get("/api/v2/integer/catalog/trackside-ap",params=list_query,headers=headers).json()
        second=client.get("/api/v2/integer/catalog/trackside-ap",
            params={**list_query,"after_id":str(first["next_cursor"])},headers=headers).json()
        assert len(first["items"])==40 and len(second["items"])==4 and second["next_cursor"] is None
        assert (first["optical_threshold_dbm"],first["optical_settings_version"])==(-12.5,"e"*64)
        assert (second["optical_threshold_dbm"],second["optical_settings_version"])==(-12.5,"e"*64)
        assert first["scanned_count"]==42 and second["scanned_count"]==4
        assert [row["ap_name"] for row in first["items"]+second["items"]]==names
        # Planning is a Static fact and supplies an explicit scope by itself.
        for planning, expected in (("not_recorded", 44), ("segment_recorded", 1)):
            planning_query={"site_id":str(site.site_id),"requested_launch_id":_LAUNCH,
                "mode":"filtered","planning_state":planning}
            response=client.get(path,params=planning_query,headers=headers)
            assert response.status_code==200,response.text
            workbook=load_workbook(BytesIO(response.content),data_only=True)
            try:
                exported=[row[6] for row in list(workbook["轨旁AP业务"].values)[1:]]
                assert len(exported)==expected
                assert all(row[3]==planning for row in list(workbook["观测证据"].values)[1:])
                assert dict(list(workbook["证据范围"].values)[1:])["区间资料状态筛选"]==planning
            finally:
                workbook.close()
            list_scope={k:v for k,v in planning_query.items() if k!="mode"}
            actual=[]
            while True:
                got=client.get("/api/v2/integer/catalog/trackside-ap",params=list_scope,headers=headers)
                assert got.status_code==200,got.text
                page=got.json()
                actual.extend(row["ap_name"] for row in page["items"])
                if page["next_cursor"] is None:
                    break
                list_scope["after_id"]=str(page["next_cursor"])
            assert actual==exported
        combined=client.get(path,params={**query,"planning_state":"not_recorded"},headers=headers)
        assert combined.status_code==200,combined.text
        workbook=load_workbook(BytesIO(combined.content),data_only=True)
        try:
            assert len(list(workbook["轨旁AP业务"].values))==44
            assert all(row[3:6]==("not_recorded","not_observed","not_observed")
                for row in list(workbook["观测证据"].values)[1:])
        finally:
            workbook.close()
        search = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH, "mode": "filtered",
                  "query": "evidence AP 42", "planning_state": "not_recorded"}
        response = client.get(path, params=search, headers=headers)
        assert response.status_code == 200, response.text
        workbook = load_workbook(BytesIO(response.content), data_only=True)
        try:
            assert [row[6] for row in list(workbook["轨旁AP业务"].values)[1:]] == ["TEST no evidence AP 42"]
            assert [row[3] for row in list(workbook["观测证据"].values)[1:]] == ["not_recorded"]
        finally:
            workbook.close()
        assert client.get(path,params={**query,"planning_state":"unplanned_online"},headers=headers).status_code==400
        assert client.get(path,params={"site_id":str(site.site_id),"requested_launch_id":_LAUNCH,
            "mode":"selected","selected_ids":str(ap),"planning_state":"not_recorded"},headers=headers).status_code==400
        # A very selective filter still cannot traverse beyond the input
        # inventory limit and silently publish a truncated report.
        monkeypatch.setattr(export,"_MAX_ROWS",40)
        assert client.get(path,params={**query,"planning_state":"segment_recorded"},headers=headers).status_code==409
        assert client.get(path,params={**query,"optical_state":"observed"},headers=headers).status_code==409
        assert client.get(path,params={**query,"optical_state":"offline"},headers=headers).status_code==400
        assert client.get(path,params={k:v for k,v in query.items() if k!="ap_name"},headers=headers).status_code==400
        assert client.get(path,params={**{k:v for k,v in query.items() if k!="ap_name"},"mode":"selected","selected_ids":str(ap)},headers=headers).status_code==400
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
