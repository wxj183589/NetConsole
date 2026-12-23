"""Semantic and algorithmic regression for large native Static upgrades."""
import builtins
from netconsole.application.rail_transit import v2_static_catalog_upgrade as upgrade


def synthetic_static_snapshot(amount):
    value={"kind":"netconsole-v2-static-snapshot","schema":4,"site_id":1,
        "records":{key:[] for key in ("organizations","devices","management_addresses","ports","fit_ap_ac",
                                    "rail_segments","fit_ap_segments","site_profile","vehicles","syslog_settings")}}
    records=value["records"]
    records["organizations"]=[{"org_id":1,"name":"Synthetic performance test","kind":"line","parent_org_id":None}]
    records["site_profile"]=[{"site_id":1,"display_name":"Synthetic performance test","line_org_id":1}]
    records["syslog_settings"]=[{"site_id":1,"bind_address":"0.0.0.0","port":514,"tcp_enabled":True,"udp_enabled":True}]
    for device_id in range(1,amount+1):
        records["devices"].append({"device_id":device_id,"kind":"switch","org_id":1,
                                    "name":f"synthetic-switch-{device_id}","retired":False})
        for p in range(1,5):
            records["ports"].append({"port_id":(device_id-1)*4+p,"device_id":device_id,"name":f"Gi1/0/{p}"})
    return upgrade._canonical(value)


def test_static_upgrade_old_maximum_scanned_once_per_table_and_exact_delta(monkeypatch):
    n=300
    before,after=synthetic_static_snapshot(n),synthetic_static_snapshot(2*n)
    consumed=[]
    def counted_max(values,*,default):
        ids=list(values)
        consumed.append(len(ids))
        return builtins.max(ids,default=default)
    monkeypatch.setattr(upgrade,"max",counted_max,raising=False)
    previous,target,delta=upgrade.compare_additive_static(before,after,site_id=1)
    # Every old ID is visited once for each table with new allocated rows,
    # regardless of the number of new rows.
    assert consumed==[n,4*n]
    assert tuple(delta["devices"])==target.records["devices"][n:]
    assert tuple(delta["ports"])==target.records["ports"][4*n:]
    assert all(not rows for table,rows in delta.items() if table not in ("devices","ports"))
    assert target.records["devices"][:n]==previous.records["devices"]
    assert target.records["ports"][:4*n]==previous.records["ports"]
