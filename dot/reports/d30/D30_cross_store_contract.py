"""D30 synthetic FIT-AP Current/Radio/WLAN cross-store contract.
Uses the existing native candidate TEST initializer and D23 cold reader.
No production files, no real field values, no repeat of D29 true-data import.
"""
from __future__ import annotations
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"d29"))
import D29_fit_ap_candidate_adaptation as d29

SITE = 1
AP = [(1,1),(2,2),(4,1)]  # three synthetic APs; ordinary device 3 is not an AP
AC = (1,2)
def receipt(ac):
    return hashlib.sha256(f"D30_TEST_ONLY_AC_{ac}".encode()).hexdigest()
def reject_sql(c, sql, params=()):
    c.execute("SAVEPOINT d30_negative")
    try:
        try:
            c.execute(sql,params)
        except sqlite3.IntegrityError:
            return True
        raise ValueError("candidate native SQL guard unexpectedly accepted a negative")
    finally:
        c.execute("ROLLBACK TO d30_negative")
        c.execute("RELEASE d30_negative")

def seed(folder):
    rejected=[]
    with closing(d29.open_store(folder,"static",True)) as c,c:
        c.executemany("INSERT INTO devices(device_id,name,kind) VALUES (?,?,?)",[(1,"SYNTHETIC AC 1","ac"),(2,"SYNTHETIC AC 2","ac"),(3,"SYNTHETIC switch","switch")])
        c.executemany("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES (?,?,'SYNTHETIC AP')",AP)
        c.executemany("INSERT INTO management_addresses(address_id,device_id,role,address) VALUES (?,?,'PRIMARY',?)",[(101,1,"192.0.2.1"),(102,2,"192.0.2.2")])
        c.executemany("INSERT INTO fit_ap_radios VALUES (?,1)",[(a,) for a,_ in AP])
        c.executemany("INSERT INTO fit_ap_wlans VALUES (?,1)",[(a,) for a,_ in AP])
        for name,sql,params in [
            ("radio_wrong_parent","INSERT INTO fit_ap_radios VALUES (3,1)",()),
            ("wlan_wrong_parent","INSERT INTO fit_ap_wlans VALUES (3,1)",()),
            ("radio_duplicate_parent_key","INSERT INTO fit_ap_radios VALUES (1,1)",()),
            ("active_ac_retirement","UPDATE devices SET retired=1 WHERE device_id=1",()),
            ("ap_delete","DELETE FROM fit_ap_devices WHERE fit_ap_id=1",()),
            ("ordinary_ac_delete","DELETE FROM devices WHERE device_id=1",()),
            ("ap_on_switch","UPDATE fit_ap_devices SET ac_id=3 WHERE fit_ap_id=1",()),
        ]:
            if reject_sql(c,sql,params):rejected.append(name)
        # Retire a *synthetic* AP within a savepoint; same-number AC remains active.
        c.execute("SAVEPOINT d30_retirement")
        try:
            c.execute("UPDATE fit_ap_devices SET retired=1 WHERE fit_ap_id=1")
            d29.require(c.execute("SELECT retired FROM devices WHERE device_id=1").fetchone()==(0,),"AP retired ordinary AC")
        finally:
            c.execute("ROLLBACK TO d30_retirement");c.execute("RELEASE d30_retirement")
    with closing(d29.open_store(folder,"dynamic",True)) as c,c:
        # Values are contract-only: no field measurements or actual Raw evidence.
        c.executemany("""INSERT INTO fit_ap_optical_current
            (observation_id,fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,evidence)
            VALUES (?,?,?,'SYNTHETIC',?,1,1,1,-20.0,?)""",
            [(i,a,100+ac,ac,receipt(ac)) for i,(a,ac) in enumerate(AP,1)])
    for domain in ("tasks","history"):
        with closing(d29.open_store(folder,domain,True)) as c,c:
            for ac in AC:
                task=ac;session=1000+ac
                if domain=="tasks":
                    c.execute("INSERT INTO tasks(task_id,state) VALUES (?,'ADMITTED')",(task,))
                    c.execute("INSERT INTO sessions(session_id,task_id) VALUES (?,?)",(session,task))
                    c.execute("""INSERT INTO collection_admissions(task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns)
                        VALUES (?,?,'AC_FIT_AP_RESOURCES',1,1,?,?,'PRIMARY',1)""",(task,session,ac,100+ac))
                else:
                    c.execute("""INSERT INTO collection_history_index(task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,observed_at_ns,outcome,raw_receipt_sha256)
                        VALUES (?,?,1,'AC_FIT_AP_RESOURCES',1,1,?,?,'PRIMARY',1,'OBSERVED',?)""",(task,session,ac,100+ac,receipt(ac)))
                vals=[(task,session,"inventory",i,"FIT_AP",ap,ac)+((receipt(ac),) if domain=="history" else ())
                      for i,(ap,owner) in enumerate((x for x in AP if x[1]==ac),1)]
                c.executemany("INSERT INTO collection_fit_ap_subjects VALUES ("+",".join("?"*len(vals[0]))+")",vals)
                if domain=="history" and reject_sql(c,"UPDATE collection_fit_ap_subjects SET raw_receipt_sha256=? WHERE task_id=?",("b"*64,ac)):
                    rejected.append(f"history_wrong_receipt_ac{ac}")
    return rejected

def get_contract():
    mapping={"devices":[{}, {}, {}],"fit_ap_devices":[{}, {}, {}]}
    c=d29.contract(SITE,mapping,True)
    stores=c["stores"]; refs=c["references"]
    def add(domain,table,cols,keys,count):
        stores[domain]["tables"][table]=d29.contract_spec(cols,keys,count)
    def ref(name,domain,table,cols,t_domain,t_table,t_cols,count,where=None):
        target={"store":t_domain,"table":t_table,"columns":t_cols}
        if where:target["where"]=where
        refs[name]={"from":{"store":domain,"table":table,"columns":cols},"to":target,"expected_source_rows":count,
                    "allow_null":False,"expected_null_rows":0,"expected_linked_rows":count}
    for name,col in (("radio","radio_id"),("wlan","wlan_id")):
        add("static","fit_ap_"+name+"s",("fit_ap_id",col),("fit_ap_id",col),len(AP))
        ref(name+"_parent","static","fit_ap_"+name+"s",["fit_ap_id"],"static","fit_ap_devices",["fit_ap_id"],len(AP))
    add("static","management_addresses",("address_id","device_id"),("address_id",),len(AC))
    add("dynamic","fit_ap_optical_current",("observation_id","fit_ap_id","ac_id","address_id"),("observation_id",),len(AP))
    ref("optical_parent","dynamic","fit_ap_optical_current",["fit_ap_id","ac_id"],"static","fit_ap_devices",["fit_ap_id","ac_id"],len(AP))
    ref("optical_collector_address","dynamic","fit_ap_optical_current",["ac_id","address_id"],"static","management_addresses",["device_id","address_id"],len(AP))
    add("tasks","collection_admissions",("task_id","session_id","device_id","address_id"),("task_id",),len(AC))
    add("tasks","sessions",("task_id","session_id"),("session_id",),len(AC))
    add("history","collection_history_index",("task_id","session_id","site_id","device_id","address_id","raw_receipt_sha256"),("task_id",),len(AC))
    ref("tasks_collector","tasks","collection_admissions",["device_id","address_id"],"static","management_addresses",["device_id","address_id"],len(AC))
    ref("history_collector","history","collection_history_index",["device_id","address_id"],"static","management_addresses",["device_id","address_id"],len(AC))
    ref("tasks_parent_session","tasks","collection_fit_ap_subjects",["task_id","session_id","ac_id"],"tasks","collection_admissions",["task_id","session_id","device_id"],len(AP))
    ref("tasks_exact_session","tasks","collection_admissions",["task_id","session_id"],"tasks","sessions",["task_id","session_id"],len(AC))
    ref("history_parent_receipt","history","collection_fit_ap_subjects",["task_id","session_id","ac_id","raw_receipt_sha256"],"history","collection_history_index",["task_id","session_id","device_id","raw_receipt_sha256"],len(AP))
    return c

def snapshot_reject(folder, tool, expected):
    # Snapshot mode intentionally lacks expected row hashes; failures must be
    # semantic identity checks, not just a digest comparison.
    args=[sys.executable,"-B",str(tool),"--candidate-sha",d29.CANDIDATE,"--root",str(folder),"--contract","contract.json","--mode","snapshot"]
    before=d29.sterile_hashes(folder)
    run=subprocess.run(args,capture_output=True,text=True,check=False)
    data=json.loads(run.stdout)
    d29.require(run.returncode==2 and data["status"]=="REFUSED_OR_FAILED" and expected in data["reason"],"negative was not rejected for expected reason")
    d29.require(d29.sterile_hashes(folder)==before,"negative audit changed bytes")
    return data["reason"]

def main():
    os.environ.update(NETCONSOLE_RUNTIME_MODE="test",NETCONSOLE_ALLOW_PRODUCTION_WRITE="0",NETCONSOLE_DEV_REAL_DATA="0",NETCONSOLE_PROJECT_ROOT=str(d29.REPO))
    for key in ("NETCONSOLE_DATA_ROOT","NETCONSOLE_STORAGE_MODE"):os.environ.pop(key,None)
    d29.validate_code()
    from netconsole.core.runtime_environment import test_data_root_base
    from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
    unique="run-"+uuid.uuid4().hex[:12]
    test_base=d29.safe_existing(test_data_root_base())
    run=d29.mkdir_checked(d29.mkdir_checked(d29.mkdir_checked(test_base/"_runs")/"dot-d30-20270101")/unique)
    isolated=initialize_fit_ap_split_test_site(run,SITE)
    native_rejected=seed(isolated)
    private=d29.mkdir_checked(d29.mkdir_checked(d29.safe_existing(d29.EVIDENCE)/"candidate-isolated")/("candidate-"+d29.CANDIDATE))
    evidence=private/("dot-d30-"+unique);evidence.mkdir()
    pos=evidence/"positive";d29.copy_closed(isolated,pos)
    spec=get_contract(); cp=pos/"contract.json";cp.open("xb").write(d29.canonical(spec))
    coldtool=d29.D23_WORKTREE/"dot"/"reports"/"d23"/"D23_cold_read.py"
    positive=d29.cold_verify(pos,cp,coldtool)
    before=d29.sterile_hashes(pos)
    negatives=[]
    cases=[
      ("dynamic_wrong_ac","dynamic","UPDATE fit_ap_optical_current SET ac_id=2 WHERE fit_ap_id=1"),
      ("dynamic_ordinary_id_not_ap","dynamic","UPDATE fit_ap_optical_current SET fit_ap_id=3 WHERE fit_ap_id=1"),
      ("dynamic_wrong_collector_address","dynamic","UPDATE fit_ap_optical_current SET address_id=102 WHERE fit_ap_id=1"),
      ("tasks_wrong_ac","tasks","UPDATE collection_fit_ap_subjects SET ac_id=2 WHERE fit_ap_id=1"),
      ("history_wrong_ac","history","UPDATE collection_fit_ap_subjects SET ac_id=2 WHERE fit_ap_id=1"),
    ]
    for name,domain,sql in cases:
        dst=evidence/name;d29.copy_closed(pos,dst)
        (dst/"contract.json").open("xb").write(d29.canonical(spec))
        with closing(d29.open_store(dst,domain,True)) as db,db:
            d29.require(db.execute(sql).rowcount==1,"negative fixture not exactly one")
            # Deliberately accepted by local store; cross-database semantic check is essential.
            d29.require(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not db.execute("PRAGMA foreign_key_check").fetchall(),"negative local SQLite must remain internally valid")
        reason=snapshot_reject(dst,coldtool,"reference unresolved/ambiguous")
        negatives.append({"case":name,"status":"REJECTED_BY_INDEPENDENT_TYPED_REFERENCE_CHECK","reason":reason})
    d29.require(d29.sterile_hashes(pos)==before,"positive fixture changed by negative probes")
    print(json.dumps({"candidate":d29.CANDIDATE,"d29_parent":"0bbf7e265772edb41871c967e557460268d8b65a","scope":"SYNTHETIC_CONTRACT_ONLY","positive":positive,"native_rejected":native_rejected,"cross_store_rejected":negatives,"retirement_isolation":"PASS","private_evidence":str(evidence),"limitations":["no actual field measurement","no Product writer installed or exercised","wrong AC or ID accepted at isolated local SQLite level is not a proven Product defect; cross-store guard required","no Raw files, G2, Windows GUI or NC-LowIO"]},ensure_ascii=True))
if __name__=="__main__":main()
