"""Same-snapshot port projection index: exact semantics, bounded and never persistent."""
import json
from netconsole.core.v2_integer_identity import SourceDeviceKey,decode_id
from netconsole.repositories import v2_persistent_trackside_ap as reader
from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp
from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot
from test_v2_integer_foundation import isolated  # noqa: F401
from test_v2_persistent_trackside_ap import inventory  # noqa: F401


def test_snapshot_port_index_matches_plain_pages_and_cap_fallback(inventory,monkeypatch):
    site,scope,_,_,_,_,source,*_=inventory
    ips=[]
    for i in range(81):
        device=site.register_device(f"Scope AP {i}",kind="fit_ap")
        ip=f"198.18.0.{i+1}"
        site.register_management_address(device,"PRIMARY",ip)
        ips.append(ip)
    switches=[]
    for i in range(5):
        switch=site.register_device(f"Scope switch {i}",kind="switch")
        address=site.register_management_address(switch,"PRIMARY",f"192.0.2.{50+i}")
        site.bind_source_device(SourceDeviceKey(source,1,10000+i),switch)
        neighbors=[{"neighbor_ip":ip,"local_interface":f"GE1/0/{j+1}","neighbor_mac":"00:11:22:33:44:55"}
            for j,ip in enumerate(ips[i::5])]
        _publish_verified_switch_lldp(scope,(switch,address,source,1,200,"a"*64,
            json.dumps(neighbors,sort_keys=True,separators=(",",":"))))
        ports=[{"interface_name":f"GigabitEthernet1/0/{j+1}","link_status":"UP","rx_power":"-3.4",
                "neighbor_ip":ip,"neighbor_mac":"0011.2233.4455"} for j,ip in enumerate(ips[i::5])]
        if i==0:
            # A second spelling of the same physical interface must never
            # provide a fake unique port observation.
            ports.append({"interface_name":"GE1/0/1","link_status":"DOWN","rx_power":"-40"})
        if i==1:
            ports[0]["neighbor_ip"]="198.19.0.1"
        if i==2:
            ports[0]["status"]="no_module"
        publish_switch_port_snapshot(scope,task_id=1000+i,session_id=3000+i,device_id=switch,address_id=address,
            source_id=source,generation_id=1,observed_at_ns=220,evidence="b"*64,ports=ports)
        switches.append((switch,address,ports))

    def plain_pages():
        after=None
        result=[]
        while True:
            page=reader.read_trackside_ap_business(scope,after_id=after)
            result.append(page)
            if page["next_cursor"] is None:return result
            after=decode_id(page["next_cursor"])

    before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    expected=plain_pages()
    parse=reader._read_ports
    calls=[]
    def read(raw):
        calls.append(raw)
        return parse(raw)
    monkeypatch.setattr(reader,"_read_ports",read)
    actual=list(reader.iter_trackside_ap_snapshot_pages(scope))
    assert actual==expected
    assert len(calls)==5 and len(actual)==3
    rows={r["ap_name"]:r for page in actual for r in page["items"]}
    assert rows["Scope AP 0"]["switch_rx_power"] is None # normalized interface ambiguity
    assert rows["Scope AP 1"]["switch_rx_power"] is None # different observed peer
    assert rows["Scope AP 2"]["switch_rx_power"] is None # no module, independent link remains
    assert rows["Scope AP 2"]["link_status"]=="UP"
    assert rows["Scope AP 80"]["switch_rx_power"]==-3.4
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}

    # Independently exercise each cap: parsing fallback, no omission or
    # changed provenance even if a row cannot enter the transient index.
    for cap in ("_PORT_INDEX_MAX_ENTRIES","_PORT_INDEX_MAX_PORTS","_PORT_INDEX_MAX_BYTES"):
        with monkeypatch.context() as m:
            m.setattr(reader,cap,1)
            calls.clear()
            assert list(reader.iter_trackside_ap_snapshot_pages(scope))==expected
            assert len(calls)>5
    # Next request must not retain the prior Current row or its timestamp.
    switch,address,ports=switches[-1]
    ports[0]["rx_power"]="0"
    publish_switch_port_snapshot(scope,task_id=9999,session_id=9998,device_id=switch,address_id=address,
        source_id=source,generation_id=1,observed_at_ns=230,evidence="c"*64,ports=ports)
    updated={r["ap_name"]:r for page in reader.iter_trackside_ap_snapshot_pages(scope) for r in page["items"]}
    assert updated["Scope AP 4"]["switch_rx_power"]==0
    assert updated["Scope AP 4"]["switch_port_observed_at_ns"]=="230"
    assert updated["Scope AP 4"]["lldp_observed_at_ns"]=="200"
    assert list(reader.iter_trackside_ap_snapshot_pages(scope))==plain_pages()


def test_equivalent_ipv6_port_and_lldp_peer_keep_verified_port_projection(inventory):  # noqa: F811
    site,scope,ap,_,_,_,source,peer,lldp,*_=inventory
    site.register_management_address(ap,"BACKUP","2001:db8::21")
    reported=peer|{"neighbor_ip":"2001:0DB8:0000:0000:0000:0000:0000:0021"}
    lldp([reported],stamp=102)
    with site._open("static") as db:
        [(switch,address)]=db.execute("SELECT d.device_id,a.address_id FROM devices d JOIN management_addresses a USING(device_id) WHERE d.name='TEST switch'").fetchall()
    port={"interface_name":"GE1/0/1","link_status":"UP","neighbor_ip":"2001:db8::21",
          "neighbor_mac":peer["neighbor_mac"],"rx_power":"-4.4"}
    publish_switch_port_snapshot(scope,task_id=400,session_id=401,device_id=switch,address_id=address,
        source_id=source,generation_id=1,observed_at_ns=103,evidence="d"*64,ports=[port])

    row=next(row for row in reader.read_trackside_ap_business(scope)["items"] if row["fit_ap_id"]==ap)

    assert row["association_state"]=="reported_ip_match"
    assert row["switch_port_observed_at_ns"]=="103"
    assert row["link_status"]=="UP" and row["switch_rx_power"]==-4.4
    with site._open("dynamic") as db:
        [(lldp_raw,port_raw)]=db.execute("SELECT l.neighbors_json,p.ports_json FROM switch_lldp_current l JOIN switch_port_current p USING(device_id,address_id) WHERE l.device_id=? AND l.address_id=?",(switch,address)).fetchall()
    assert json.loads(lldp_raw)==[reported]
    assert json.loads(port_raw)==[port]
    with site._open("history") as db:
        [(history_raw,evidence)]=db.execute("SELECT ports_json,evidence FROM switch_port_facts WHERE task_id=400").fetchall()
    assert json.loads(history_raw)==[port] and evidence=="d"*64
