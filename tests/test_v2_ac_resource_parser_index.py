"""Equivalent order-sensitive indexed merge of the real AC resource parser."""
import random

from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as native
from netconsole.parsers.h3c.ac import wlan_ap_resource_parser as parser


def _linear_reference(ap_rows, address_rows, radio_rows):
    """Pre-optimization semantics, used only as a deterministic regression oracle."""
    merged=[]
    for row in (*ap_rows,*address_rows.values(),*radio_rows.values()):
        name=str(row.get("ap_name") or "").strip().casefold()
        mac=parser._normalize_mac_text(row.get("ap_mac"))
        match=next((item for item in merged if name and str(item.get("ap_name") or "").strip().casefold()==name),None)
        if match is None and mac:
            match=next((item for item in merged if mac==parser._normalize_mac_text(item.get("ap_mac"))),None)
        if match is None:
            merged.append(dict(row))
            continue
        for key,value in row.items():
            if value is not None and value != "":
                match[key]=value
    return merged


def _edge_rows():
    ap=[
        {"ap_name":" Alpha ","ap_mac":"0011-2233-4455","serial":"first","numeric":1},
        {"ap_name":"Beta","ap_mac":"0011-2233-4466","serial":"second"},
        {"ap_name":"Gamma","ap_mac":"0011-2233-4477","serial":"third"},
    ]
    address={
        # Name match wins over earlier MAC match; both rows now share a MAC.
        "one":{"ap_name":"BETA","ap_mac":"00:11:22:33:44:55","ip":"192.0.2.1"},
        # A MAC-only row must still use the earlier Alpha, not latest Beta.
        "two":{"ap_name":"Renamed via MAC","ap_mac":"001122334455","zero":0},
        # Change the earliest row's MAC again; the old duplicate is now Beta.
        "three":{"ap_name":"Renamed via MAC","ap_mac":"0011-2233-4488","serial":""},
        "four":{"ap_name":"Alias B","ap_mac":"0011.2233.4455","flag":False},
    }
    radio={
        # Old name Alpha was removed by first rename; cannot select stale index.
        "five":{"ap_name":"Alpha","ap_mac":"0011-2233-4499","rid1_status":"Up"},
        "six":{"ap_name":"Gamma","ap_mac":"0011-2233-4488","serial":None},
        "seven":{"ap_name":"Merged", "ap_mac":"0011-2233-4488", "rid2_status":"Down"},
        "eight":{"ap_name":None,"ap_mac":"invalid","extra":False},
        "nine":{"ap_name":None,"ap_mac":"invalid","extra":0},
    }
    return ap,address,radio


def test_ac_resource_index_preserves_name_precedence_duplicate_mac_and_rename_order():
    rows=_edge_rows()
    result=parser._merge_ap_ledgers(*rows)
    assert result==_linear_reference(*rows)
    assert [item.get("ap_name") for item in result]==["Merged","Alias B","Gamma","Alpha",None,None]
    assert result[0]["serial"]=="first" and result[0]["zero"]==0
    assert result[1]["flag"] is False
    assert result[2]["serial"]=="third"
    assert result[3]["rid1_status"]=="Up"


def test_ac_resource_index_matches_linear_reference_for_seeded_conflicting_reports():
    rng=random.Random(1409)
    names=["Alpha","alpha"," ALPHA ","Beta","gamma","new","",None,False,0]
    macs=["0011-2233-4455","00:11:22:33:44:55","001122334466","0011.2233.4477","invalid","",None]
    def row():
        result={"ap_name":rng.choice(names),"ap_mac":rng.choice(macs)}
        for key in ("model","serial","ip","state","rid1_status"):
            if rng.randrange(2):
                result[key]=rng.choice(["old","new","",None,0,False])
        return result
    for _ in range(200):
        args=([row() for _ in range(15)],{str(i):row() for i in range(18)},{str(i):row() for i in range(20)})
        assert parser._merge_ap_ledgers(*args)==_linear_reference(*args)


def resource_outputs(count):
    main=["AP name APID State Model Serial ID Group name Online time",f"Total number of APs: {count}"]
    address=["AP name IP address MAC address"]
    radio=["AP name RID State Channel BW Usage TxPower Clients"]
    for index in range(count):
        name=f"AP-{index:05d}"
        mac=f"{index+1:012x}"
        main.append(f"{name} {index+1} R/M WA6624X SN-{index:05d} default 1:00:00")
        address.append(f"{name} 10.2.{index//250}.{index%250+1} {mac[:4]}-{mac[4:8]}-{mac[8:]}")
        radio.append(f"{name} 1 Up 149 40 27 17 0")
    return {"display wlan ap all":"\n".join(main),"display wlan ap all address":"\n".join(address),
            "display wlan ap all radio":"\n".join(radio),"display wlan ap unauthenticated":"Total number of connected auto APs: 0\n"}


def test_real_native_ac_resource_projection_matches_preoptimization_at_1000_aps(monkeypatch):
    outputs=resource_outputs(1000)
    native_result=native._resource_rows(outputs,11,1_700_000_000_000_000_000)
    with monkeypatch.context() as original:
        original.setattr(parser,"_merge_ap_ledgers",_linear_reference)
        linear_result=native._resource_rows(outputs,11,1_700_000_000_000_000_000)
    assert len(native_result)==len(linear_result)==1000
    assert native_result==linear_result
    assert all(item["state_raw"]=="R/M" and item["rid1_status"]=="Up" for item in native_result)
