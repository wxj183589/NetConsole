"""Ordinary host-issued peer enrollment and human-reviewed mapping on fresh native field data."""
import json
from io import StringIO
from types import SimpleNamespace

from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog, v2_persistent_catalog_child as child
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history,read_collection_raw_evidence
from netconsole.storage import v2_persistent_bootstrap as storage
from test_v2_product_runtime_heartbeat import runtime_site_fixture
from test_v2_persistent_collector_lease import enrolled
from test_v2_machine_transfer import _native_lldp_return_fixture


def test_host_issued_peer_source_and_explicit_field_pairing(monkeypatch,tmp_path,enrolled):
    host,_leaf,_control,host_pin,_protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    host.register_local_source(11,21)
    own=host.resolve_target(11,21)
    token="a"*32;headers={"x-netconsole-session":token}
    url="/api/v2/integer/runtime/peer-source"
    params=lambda owner:{"site_id":str(owner.enrollment.site_id),"requested_launch_id":owner.launch_id}
    def open_client(owner):
        return catalog.open_v2_persistent_catalog(owner.enrollment,session_token=token,launch_id=owner.launch_id,
            runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment)
    def send(client,owner,**payload):
        return client.post(url,params=params(owner),headers=headers,json={"confirmed":True,**payload})
    ap_payload={"name":"new field AP","kind":"fit_ap","org_id":None,
                "primary_address":"192.0.2.90","backup_address":"192.0.2.91"}
    def create_resource(client,owner,payload):
        response=client.post("/api/v2/integer/catalog/devices",params={"site_id":str(owner.enrollment.site_id)},headers=headers,json=payload)
        assert response.status_code==200,response.text
        return str(response.json()["device_id"])
    with open_client(host) as app,TestClient(app) as client:
        assert client.post(url,params=params(host),json={"confirmed":True,"action":"issue","name":"field"}).status_code==401
        result=send(client,host,action="issue",name="field computer")
        assert result.status_code==200,result.text
        descriptor=result.json()["result"]
        assert int(descriptor["source_id"])!=own.source_id and descriptor["generation_id"]=="1"
        assert send(client,host,action="issue",name="field computer").json()["result"]==descriptor
    exchange=tmp_path/"exchange";exchange.mkdir()
    from test_v2_persistent_collector_lease import enrolled as enrolled_fn
    field_tmp=tmp_path/"field";field_tmp.mkdir()
    with monkeypatch.context() as field_patch:
        field_fixture=enrolled_fn.__wrapped__(field_patch,field_tmp)
        field,_leaf,_control,pin,_protected=runtime_site_fixture(field_patch,field_tmp,field_fixture,writable_receipt=True)
        with open_client(field) as app,TestClient(app) as client:
            bad={**descriptor,"static_snapshot_sha256":"0"*64}
            assert send(client,field,action="accept",descriptor=bad,device_id="11",address_id="21").status_code==409
            result=send(client,field,action="accept",descriptor=descriptor,device_id="11",address_id="21")
            assert result.status_code==200,result.text
            assert field.resolve_target(11,21).source_id==int(descriptor["source_id"])
            # Exact acknowledgement retry is read-only, while a new device
            # or wrong descriptor must not replace the committed identity.
            field_site=PersistentIntegerSite(field.enrollment.root,field.enrollment.site_id)
            from netconsole.backend.v2_product_local_source import profile_filename
            profile=field._selection.location.directory/profile_filename(field.enrollment.site_id)
            durable_paths=[profile,*[field_site.directory/f"{domain}.sqlite3" for domain in ("static","dynamic","tasks","history")]]
            prior={path:(path.stat().st_ino,path.read_bytes()) for path in durable_paths}
            assert send(client,field,action="accept",descriptor=descriptor,device_id="11",address_id="21").status_code==200
            for wrong,device,address in ((descriptor,"33","21"),(descriptor,"11","22"),
                                          ({**descriptor,"source_id":"999"},"11","21"),
                                          ({**descriptor,"generation_id":"2"},"11","21"),
                                          ({**descriptor,"name":"local-collector:other"},"11","21"),
                                          (bad,"11","21")):
                assert send(client,field,action="accept",descriptor=wrong,device_id=device,address_id=address).status_code==409
            assert {path:(path.stat().st_ino,path.read_bytes()) for path in durable_paths}==prior
            review=[]
            for device in ("11","33"):
                result=send(client,field,action="describe",device_id=device)
                assert result.status_code==200,result.text
                review.append(result.json()["result"])
        # A restart after an unacknowledged committed response can safely
        # confirm the exact original selection without creating a new source.
        field=ProductRuntimeAdmission(field._selection,field._receipt,"c"*32)
        with open_client(field) as app,TestClient(app) as client:
            assert send(client,field,action="accept",descriptor=descriptor,device_id="11",address_id="21").status_code==200
            assert send(client,field,action="accept",descriptor=descriptor,device_id="11",address_id="22").status_code==409
        assert {path:(path.stat().st_ino,path.read_bytes()) for path in durable_paths}==prior
        with open_client(field) as app,TestClient(app) as client:
            field_ap=create_resource(client,field,ap_payload)
            result=send(client,field,action="describe",device_id=field_ap)
            assert result.status_code==200,result.text
            ap_review=result.json()["result"]
            assert ap_review["review"]=={"name":ap_payload["name"],"kind":"fit_ap",
                                        "addresses":{"PRIMARY":"192.0.2.90","BACKUP":"192.0.2.91"}}
        field_site=PersistentIntegerSite(field.enrollment.root,field.enrollment.site_id)
        source,generation=int(descriptor["source_id"]),int(descriptor["generation_id"])
        raw=(b"<TEST-SW>display lldp neighbor-information list\r\nLocal Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
             b"GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n<TEST-SW>\r\n")
        _native_lldp_return_fixture(field_site,source,generation,11,11,100,110,raw,native_path_ids=True)
        with pin(field.enrollment.root) as root:
            destination=SimpleNamespace(canonical_root=exchange,api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="f"*32)
        field_patch.setattr(storage,"pin_persistent_windows_root",pin)
        out=StringIO()
        assert child._runtime_collection_transfer_command({"command":"export-lldp-transfer","request_id":"4"*32,
            "site_id":field.enrollment.site_id,"launch_id":field.launch_id,"filename":"peer.zip"},runtime=field,destination=destination,
            site_id=field.enrollment.site_id,launch_id=field.launch_id,running=lambda:True,output=out)
        assert json.loads(out.getvalue())["status"]=="saved"
    # No source-device binding is inferred from equal local integer IDs/IPs.
    host_site=PersistentIntegerSite(host.enrollment.root,host.enrollment.site_id)
    assert host_site.resolve_source_device(SourceDeviceKey(source,generation,11)) is None
    with open_client(host) as app,TestClient(app) as client:
        assert send(client,host,action="bind",descriptor=review[0],device_id="33").status_code==409
        for device,reviewed in zip(("11","33"),review,strict=True):
            result=send(client,host,action="bind",descriptor=reviewed,device_id=device)
            assert result.status_code==200,result.text
            assert send(client,host,action="bind",descriptor=reviewed,device_id=device).status_code==200
        assert send(client,host,action="bind",descriptor={**review[0],"generation_id":"2"},device_id="11").status_code==409
        decoy=create_resource(client,host,{**ap_payload,"name":"unrelated host AP","primary_address":"192.0.2.92","backup_address":None})
        # Same compact integer is deliberately occupied by a different AP.
        assert decoy==field_ap
        assert send(client,host,action="bind",descriptor=ap_review,device_id=decoy).status_code==409
        assert host_site.resolve_source_device(SourceDeviceKey(source,generation,int(field_ap))) is None
        host_ap=create_resource(client,host,ap_payload)
        assert host_ap!=field_ap
        wrong_roles={**ap_review,"review":{**ap_review["review"],"addresses":{"PRIMARY":"192.0.2.91","BACKUP":"192.0.2.90"}}}
        assert send(client,host,action="bind",descriptor=wrong_roles,device_id=host_ap).status_code==409
        for _ in range(2):
            result=send(client,host,action="bind",descriptor=ap_review,device_id=host_ap)
            assert result.status_code==200,result.text
        assert host_site.resolve_source_device(SourceDeviceKey(source,generation,int(field_ap)))==int(host_ap)
        read_params={**params(host),"device_id":host_ap}
        assert client.get(url,params=read_params).status_code==401
        assert client.get(url,params={**read_params,"requested_launch_id":"f"*32},headers=headers).status_code==409
        assert client.get(url,params={**read_params,"site_id":"999"},headers=headers).status_code==409
        assert client.get(url,params={**read_params,"device_id":"-1"},headers=headers).status_code==409
        assert client.get(url,params=[*read_params.items(),("device_id",decoy)],headers=headers).status_code==409
        assert client.get(url,params={**read_params,"device_id":"99999"},headers=headers).status_code==409
        result=client.get(url,params=read_params,headers=headers)
        assert result.status_code==200,result.text
        assert result.json()=={**{"site_id":str(host.enrollment.site_id),"launch_id":host.launch_id},
            "device_id":host_ap,"result":{"items":[{"source_name":"local-collector:field computer",
                "generation":"1","current":True,"binding_count":1}],"has_more":False}}
        result=client.get(url,params={**read_params,"device_id":decoy},headers=headers)
        assert result.json()["result"]=={"items":[],"has_more":False}
    with host_pin(host.enrollment.root) as root:
        destination=SimpleNamespace(canonical_root=exchange,api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="f"*32)
    for _ in range(2):
        out=StringIO()
        assert child._runtime_collection_transfer_command({"command":"import-lldp-transfer","request_id":"5"*32,
            "site_id":host.enrollment.site_id,"launch_id":host.launch_id,"filename":"peer.zip"},runtime=host,destination=destination,
            site_id=host.enrollment.site_id,launch_id=host.launch_id,running=lambda:True,output=out)
        assert json.loads(out.getvalue())["status"]=="imported"
    reopened=ProductRuntimeAdmission(host._selection,host._receipt,"b"*32)
    with reopened.hold_site() as (site,root,held):
        item,=read_collection_history(site,operation="SWITCH_LLDP",device_id=11,address_id=22)
        assert item.source_id==source and item.generation_id==generation
        assert read_collection_raw_evidence(site,item.task_id)[1]==raw
    readback_site=PersistentIntegerSite(reopened.enrollment.root,reopened.enrollment.site_id)
    before_read={path:path.read_bytes() for path in [readback_site.directory/f"{domain}.sqlite3" for domain in ("static","dynamic","tasks","history")]}
    with open_client(reopened) as app,TestClient(app) as client:
        result=client.get(url,params={**params(reopened),"device_id":host_ap},headers=headers)
        assert result.status_code==200,result.text
        assert result.json()["result"]["items"]==[{"source_name":"local-collector:field computer","generation":"1","current":True,"binding_count":1}]
        assert all(path.read_bytes()==prior for path,prior in before_read.items())
        assert send(client,reopened,action="bind",descriptor=ap_review,device_id=host_ap).status_code==200
        assert send(client,reopened,action="bind",descriptor=ap_review,device_id=decoy).status_code==409
        retired=client.delete(f"/api/v2/integer/catalog/devices/{host_ap}",params={"site_id":str(reopened.enrollment.site_id)},headers=headers)
        assert retired.status_code==200,retired.text
        result=client.get(url,params={**params(reopened),"device_id":host_ap},headers=headers)
        assert result.status_code==200,result.text
        assert result.json()["result"]["items"]==[{"source_name":"local-collector:field computer","generation":"1","current":True,"binding_count":1}]
        assert send(client,reopened,action="bind",descriptor=ap_review,device_id=host_ap).status_code==409
        assert readback_site.resolve_source_device(SourceDeviceKey(source,generation,int(field_ap)))==int(host_ap)
        # A later generation does not erase/reclassify the old identity as current.
        assert readback_site.enroll_source_generation(source)==generation+1
        result=client.get(url,params={**params(reopened),"device_id":host_ap},headers=headers)
        assert result.status_code==200,result.text
        assert result.json()["result"]["items"]==[{"source_name":"local-collector:field computer","generation":"1","current":False,"binding_count":1}]
