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
        assert (row[4], row[7], row[8], row[9], row[10], row[11]) == ("UP", -2.1, "未知", -7.5, "未知", "103")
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
        assert (row[7],row[9],row[11])==(-2.1,-9.5,"104")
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
        assert rows[1][2]=="Confirmed vendor" and rows[1][11]==live["updated_at"]
        assert rows[2][2]=="未知"
        evidence=list(workbook["观测证据"].values)
        assert evidence[1][-2:]==("USER_CONFIRMED",str(proof.updated_at_ns))
        assert evidence[2][-2:]==(None,None)
    finally:
        workbook.close()
    assert all(p.read_bytes()==raw for p,raw in before.items())


def test_filtered_native_http_workbook_matches_evidence_across_pages_and_bounds_scan(inventory, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware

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
            evidence=list(workbook["观测证据"].values)[1:]
            assert evidence[0][1]==str(missing)
            assert all(row[4:6]==("not_observed","not_observed") for row in evidence)
            notes=dict(list(workbook["证据范围"].values)[1:])
            assert notes["业务记录数"]==44 and notes["已核查范围内 AP 数"]==45
            assert notes["AP光衰观测状态筛选"]==notes["LLDP关联状态筛选"]=="not_observed"
        finally:
            workbook.close()
        list_query={k:v for k,v in query.items() if k!="mode"}
        first=client.get("/api/v2/integer/catalog/trackside-ap",params=list_query,headers=headers).json()
        second=client.get("/api/v2/integer/catalog/trackside-ap",
            params={**list_query,"after_id":str(first["next_cursor"])},headers=headers).json()
        assert len(first["items"])==40 and len(second["items"])==4 and second["next_cursor"] is None
        assert first["scanned_count"]==42 and second["scanned_count"]==4
        assert [row["ap_name"] for row in first["items"]+second["items"]]==names
        # A very selective filter still cannot traverse beyond the input
        # inventory limit and silently publish a truncated report.
        monkeypatch.setattr(export,"_MAX_ROWS",40)
        assert client.get(path,params={**query,"optical_state":"observed"},headers=headers).status_code==409
        assert client.get(path,params={**query,"optical_state":"offline"},headers=headers).status_code==400
        assert client.get(path,params={k:v for k,v in query.items() if k!="ap_name"},headers=headers).status_code==400
        assert client.get(path,params={**{k:v for k,v in query.items() if k!="ap_name"},"mode":"selected","selected_ids":str(ap)},headers=headers).status_code==400
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_reported_switch_interface_mac_global_http_and_workbook_beyond_first_page(inventory, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.repositories import v2_persistent_trackside_ap as reader
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    site, scope, first, _, _, _, _, peer, lldp, _ = inventory
    for index in range(55):
        site.register_device(f"TEST unrelated AP {index:02}", kind="fit_ap")
    late=site.register_device("TEST late AP",kind="fit_ap")
    site.register_management_address(late,"PRIMARY","192.0.2.200")
    lldp([peer, {"neighbor_ip":"192.0.2.200","neighbor_mac":"11:22:33:44:55:66","local_interface":"GE1/0/99"}],stamp=110)
    before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    @contextmanager
    def hold_site(*,exclusive):
        assert exclusive
        yield scope,None,None
    runtime=SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id,root=site.directory.parent),
        matches=lambda enrollment,launch:launch==_LAUNCH,collector_guard_drained=True,hold_site=hold_site)
    app=FastAPI(); token="c"*32
    app.add_middleware(DesktopSessionMiddleware,token=token)
    install_persistent_trackside_ap_route(app,scope,_LAUNCH,runtime=runtime)
    catalog="/api/v2/integer/catalog/trackside-ap"
    params={"site_id":str(site.site_id),"requested_launch_id":_LAUNCH}
    with TestClient(app) as client:
        headers={DESKTOP_SESSION_HEADER:token}
        first_page=client.get(catalog,params=params|{"reported_query":"test SWITCH","limit":1},headers=headers)
        assert first_page.status_code==200,first_page.text
        a=first_page.json()
        assert [row["fit_ap_id"] for row in a["items"]]==[first] and a["next_cursor"]==first
        assert a["scanned_count"]==58
        b=client.get(catalog,params=params|{"reported_query":"test SWITCH","limit":1,"after_id":str(first)},headers=headers).json()
        assert [row["fit_ap_id"] for row in b["items"]]==[late] and b["next_cursor"] is None
        for query in ("GE1/0/99","1122.3344.5566","11-22-33-44-55-66"):
            match=client.get(catalog,params=params|{"reported_query":query},headers=headers)
            assert match.status_code==200,match.text
            assert [row["fit_ap_id"] for row in match.json()["items"]]==[late]
        no=client.get(catalog,params=params|{"reported_query":"not observed"},headers=headers)
        assert no.status_code==200 and no.json()["items"]==[]
        response=client.get(catalog+"/export",params=params|{"mode":"filtered","reported_query":"test SWITCH"},headers=headers)
        assert response.status_code==200,response.text
        workbook=load_workbook(BytesIO(response.content),data_only=True)
        try:
            assert [row[6] for row in list(workbook["轨旁AP业务"].values)[1:]]==[row["ap_name"] for row in a["items"]+b["items"]]
            assert dict(list(workbook["证据范围"].values)[1:])["已核证交换机/接口/MAC检索"]=="test SWITCH"
        finally:
            workbook.close()
        assert client.get(catalog+"/export",params=params|{"mode":"selected","selected_ids":str(first),"reported_query":"switch"},headers=headers).status_code==400
        assert client.get(catalog,params=params|{"reported_query":" switch"},headers=headers).status_code==400
        monkeypatch.setattr(reader,"_MAX_FILTER_SCAN",40)
        assert client.get(catalog,params=params|{"reported_query":"GE1/0/99"},headers=headers).status_code==409
    static=FastAPI();static.add_middleware(DesktopSessionMiddleware,token=token)
    install_persistent_trackside_ap_route(static,_ReadOnlySite(site.directory,site.site_id,scope.closed,domains=("static",)),_LAUNCH)
    with TestClient(static) as client:
        assert client.get(catalog,params=params|{"reported_query":"switch"},headers=headers).status_code==503
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_explicit_rx_threshold_anomaly_scope_exact_ap_switch_evidence_and_export(inventory,monkeypatch):
    from contextlib import closing,contextmanager
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories import v2_persistent_trackside_ap as reader
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical
    from test_v2_persistent_trackside_ap import publish_trackside_switch_port
    site,scope,first,missing,_,ac,source,*_=inventory
    optics=inventory[-1]
    optics(stamp=104,rx=-14.01)
    publish_trackside_switch_port(inventory,ports=({"interface_name":"GigabitEthernet1/0/1","link_status":"UP","rx_power":"-13.99"},),stamp=105)
    for index in range(50):
        site.register_device(f"TEST no Rx {index:02}",kind="fit_ap")
    late=site.register_device("TEST later low AP",kind="fit_ap")
    site.enroll_fit_ap(late,ac)
    addr=site.register_management_address(late,"PRIMARY","192.0.2.200")
    with closing(site._open("static")) as db:
        generation=db.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?",(source,)).fetchone()[0]
    site.bind_source_device(SourceDeviceKey(source,generation,90),late)
    assert _publish_verified_fit_ap_optical(scope,((late,addr,"GE1/0/2",ac,source,generation,106,-15.0,-4.0,"d"*64),))
    before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    @contextmanager
    def hold_site(*,exclusive):
        assert exclusive
        yield scope,None,None
    runtime=SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id,root=site.directory.parent),
        matches=lambda enrollment,launch:launch==_LAUNCH,collector_guard_drained=True,hold_site=hold_site)
    app=FastAPI();token="c"*32
    app.add_middleware(DesktopSessionMiddleware,token=token)
    install_persistent_trackside_ap_route(app,scope,_LAUNCH,runtime=runtime)
    path="/api/v2/integer/catalog/trackside-ap"
    base={"site_id":str(site.site_id),"requested_launch_id":_LAUNCH}
    with TestClient(app) as client:
        headers={DESKTOP_SESSION_HEADER:token}
        plain=client.get(path,params=base,headers=headers).json()
        assert plain["items"][0]["ap_optical_status"] is None
        evaluated=client.get(path,params=base|{"rx_threshold_dbm":"-13.99"},headers=headers).json()
        row=evaluated["items"][0]
        assert evaluated["rx_threshold_dbm"]==-13.99
        assert row["ap_optical_status"]=="abnormal" and row["switch_optical_status"]=="normal"
        assert row["ap_optical_observed_at_ns"]=="104" and row["switch_port_observed_at_ns"]=="105"
        assert evaluated["items"][1]["ap_optical_status"] is None and evaluated["items"][1]["switch_optical_status"] is None
        exact=client.get(path,params=base|{"rx_threshold_dbm":"-14.01"},headers=headers).json()["items"][0]
        assert exact["ap_optical_status"]=="normal"
        options=base|{"rx_threshold_dbm":"-13.99","optical_anomaly_only":"1"}
        a=client.get(path,params=options|{"limit":1},headers=headers).json()
        assert a["next_cursor"]==first and a["scanned_count"]==53
        b=client.get(path,params=options|{"limit":1,"after_id":str(first)},headers=headers).json()
        assert [row["fit_ap_id"] for row in a["items"]+b["items"]]==[first,late]
        response=client.get(path+"/export",params=options|{"mode":"filtered"},headers=headers)
        assert response.status_code==200,response.text
        workbook=load_workbook(BytesIO(response.content),data_only=True)
        try:
            values=list(workbook["轨旁AP业务"].values)[1:]
            assert [row[6] for row in values]==[row["ap_name"] for row in a["items"]+b["items"]]
            assert values[0][8]=="阈值内" and values[0][10]=="低于阈值"
            assert values[1][8]=="未知" and values[1][10]=="低于阈值"
            notes=dict(list(workbook["证据范围"].values)[1:])
            assert notes["本次业务收光阈值（dBm）"]==-13.99 and notes["仅收光低于阈值"]=="是"
        finally:
            workbook.close()
        assert client.get(path+"/export",params=base|{"mode":"selected","selected_ids":str(first),"rx_threshold_dbm":"-13.99"},headers=headers).status_code==200
        assert client.get(path,params=base|{"optical_anomaly_only":"1"},headers=headers).status_code==400
        assert client.get(path,params=base|{"rx_threshold_dbm":"nan"},headers=headers).status_code==400
        monkeypatch.setattr(reader,"_MAX_FILTER_SCAN",40)
        assert client.get(path,params=options,headers=headers).status_code==409
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
