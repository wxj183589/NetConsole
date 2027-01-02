"""Native physical-port trend uses old immutable Facts, not today's AP/Current."""
from contextlib import closing, contextmanager
from hashlib import sha256
from io import StringIO
import json
from threading import Event
from time import time_ns

from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_switch_port_capture as raw
from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
from netconsole.backend import v2_product_switch_ports_approval as fixed
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_persistent_switch_ports import install_persistent_switch_ports_route
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_persistent_switch_ports import _INTERFACE,_LLDP,_OPTICAL


def test_port_optical_history_exact_cold_original_and_missing(ordinary,monkeypatch):
    f=ordinary; site=f.site
    device=site.register_device("Optical switch",kind="switch")
    primary=site.register_management_address(device,"PRIMARY","192.0.2.81")
    backup=site.register_management_address(device,"BACKUP","192.0.2.82")
    write_device_metadata(site,device,vendor="H3C",model=None,serial=None,expected_updated_at_ns=None)
    for module in (raw,fixed):
        monkeypatch.setattr(module,"pin_persistent_windows_root",admission.pin_persistent_windows_root)
        monkeypatch.setattr(module,"_reserve_persistent_v2_collector",admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    original=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw:original(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    outputs=dict(zip(ports._COMMANDS,(_INTERFACE,_LLDP,_OPTICAL),strict=True))
    calls=[]
    class Host:
        host="192.0.2.82"
        def send_command_timing(self,command,**kw):
            calls.append(command);return outputs[command]
    @contextmanager
    def session(slot,**kw):
        assert slot.approved_address=="192.0.2.82"
        yield Host()
    monkeypatch.setattr(fixed,"open_native_switch_ssh_session",session)
    budget=ResourceBudget()
    owner=ProductRuntimeSwitchPortCoordinator(f.runtime,"SWITCH_PORT_INVENTORY",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    output=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"SWITCH_PORT_INVENTORY":owner},site_id=site.site_id,
            launch_id=f.launch,running=lambda:True,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    path="/api/v2/integer/catalog/switch-port-inventory"
    params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"device_id":str(device),"address_id":str(backup)}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    start=time_ns()-1000000000;tasks=[]
    with open_catalog_collection_scheduler() as scheduler:
        app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        install_persistent_switch_ports_route(app,view,f.launch,runtime_owner=owner,scheduler=scheduler,runtime=f.runtime)
        with TestClient(app) as client:
            for i in range(9):
                if i==7:
                    # Synthetic fixture only: exhaust the compact task ID range
                    # before a real admission to exercise exact decimal wire IDs.
                    with closing(site._open("tasks",writable=True)) as db,db:
                        db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='tasks'",(9007199254740993,))
                if i == 0:
                    outputs[ports._COMMANDS[2]] = _OPTICAL.replace(
                        "25 3.30 5.00 -2.10 -1.80",
                        "Rx Power: -2.10\nTx Power: N/A",
                    )
                else:
                    outputs[ports._COMMANDS[2]]=_OPTICAL.replace("-2.10",f"-{i+2}.10").replace("-1.80",f"-{i+1}.80")
                token=f"{i+1:032x}"
                prepared=private({"command":"prepare-runtime-collection","operation":"switch-port-inventory","request_id":token,
                    "site_id":str(site.site_id),"launch_id":f.launch,"device_id":str(device),"address_id":str(backup)})
                assert prepared["status"]=="prepared"
                assert private({"command":"provide-switch-port-inventory-credential","request_id":token,
                    "scope":prepared["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
                response=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-port-request":token})
                assert response.status_code==200,response.text
                assert response.json()["status"]=="observed";tasks.append(int(response.json()["task_id"]))
            current=client.get(path,params=params,headers=headers).json()
            assert next(row for row in current["items"] if row["interface_name"]=="GigabitEthernet1/0/1")["rx_power"]=="-10.10"
    original_calls=list(calls)
    launch="c"*32
    cold=admission.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,launch)
    app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
    view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
    install_persistent_switch_ports_route(app,view,launch,runtime=cold)
    query=params|{"requested_launch_id":launch,"interface":"GE1/0/1","from_ns":str(start),"before_ns":str(time_ns()+1000000000)}
    with TestClient(app) as client:
        route=path+"/optical-history"
        assert client.get(route,params=query).status_code==401
        before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
        result=client.get(route,params=query,headers=headers)
        assert result.status_code==200,result.text
        data=result.json()
        assert data["scanned_count"]==8
        assert [row["rx_dbm"] for row in data["items"]]==[-(i+2.1) for i in range(8)]
        assert [row["tx_dbm"] for row in data["items"]]==[None,*[-(i+1.8) for i in range(1,8)]]
        assert all(row["role"]=="BACKUP" and row["captured_address"]=="192.0.2.82" for row in data["items"])
        export_route=route+"/export"
        selected=data["items"]
        export_query=query|{
            "task_ids":",".join(str(row["task_id"]) for row in selected),
            "session_ids":",".join(str(row["session_id"]) for row in selected),
            "receipt_sha256s":",".join(row["receipt_sha256"] for row in selected),
        }
        exported=client.get(export_route,params=export_query,headers=headers)
        assert exported.status_code==200,exported.text
        assert exported.headers["cache-control"]=="no-store"
        assert exported.headers["x-netconsole-switch-optical-page-sha256"]==sha256(exported.content).hexdigest()
        exported_items=exported.json()["items"]
        assert [row["rx_dbm"] for row in exported_items]==[row["rx_dbm"] for row in selected]
        assert [str(row["task_id"]) for row in exported_items]==[str(row["task_id"]) for row in selected]
        assert [str(row["session_id"]) for row in exported_items]==[str(row["session_id"]) for row in selected]
        bad_session=str(int(selected[0]["session_id"])+1)
        assert client.get(export_route,params=export_query|{
            "session_ids":",".join([bad_session,*[str(row["session_id"]) for row in selected[1:]]])
        },headers=headers).status_code==403
        bad_receipts=["a"*64,*[row["receipt_sha256"] for row in selected[1:]]]
        assert client.get(export_route,params=export_query|{"receipt_sha256s":",".join(bad_receipts)},headers=headers).status_code==403
        assert client.get(export_route,params=export_query|{"before_ns":str(start)},headers=headers).status_code==400
        assert client.get(export_route,params=export_query|{"address_id":str(primary)},headers=headers).status_code==503
        cursor=data["next_cursor"]
        assert type(data["items"][0]["task_id"]) is int
        assert cursor["task_id"]=="9007199254740994"
        result=client.get(route,params=query|{"cursor_ns":str(cursor["observed_at_ns"]),"cursor_task":str(cursor["task_id"])},headers=headers)
        assert result.status_code==200,result.text
        assert result.json()["next_cursor"] is None and result.json()["items"][0]["rx_dbm"]==-10.1
        assert result.json()["items"][0]["task_id"]=="9007199254740995"
        assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
        with closing(site._open("static", writable=True)) as db,db:
            db.execute("UPDATE management_addresses SET role='PRIMARY' WHERE address_id=?", (backup,))
        retained = client.get(route,params=query,headers=headers)
        assert retained.status_code == 200
        assert retained.json()["items"][0]["captured_address"] == "192.0.2.82"
        assert retained.json()["items"][0]["role"] == "BACKUP"
        with closing(site._open("static", writable=True)) as db,db:
            db.execute("UPDATE management_addresses SET role='BACKUP' WHERE address_id=?", (backup,))
        missing=client.get(route,params=query|{"interface":"GE2/0/9"},headers=headers).json()
        assert all(row["rx_dbm"] is None and row["tx_dbm"] is None and row["state"]=="MISSING_PORT" for row in missing["items"])
        assert client.get(route,params=query|{"address_id":str(primary)},headers=headers).json()["items"]==[]
        with closing(site._open("history",writable=True)) as db,db:
            db.execute("UPDATE switch_port_facts SET ports_json='[]' WHERE task_id=?",(tasks[0],))
        assert client.get(route,params=query,headers=headers).status_code==503
    assert calls==original_calls
