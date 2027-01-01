"""D29: actual split candidate TEST import with existing D23 anonymized topology.
No production DB, real collection, or Schema changes. Synthetic Task/History
contract fixtures are physically separate from real-topology-only databases.
"""
from __future__ import annotations
import collections
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import uuid

CANDIDATE = "4c7118075be278383bf4151310f551c70549f787"
INPUT_SHA = "a9230c014e48469932ad26f1ce48804dd7d92b5f0515d6c341f5365176557b07"
EVIDENCE = Path(r"D:\NetConsoleData-vlab\evidence\dot-d23-20270101")
INPUT = EVIDENCE / "D23_prepared_topology.json"
REPO = Path(__file__).resolve().parents[3]
D23_WORKTREE = REPO.parent / "dot-d23-20270101"
DOMAINS = ("static", "dynamic", "tasks", "history")

def require(value, message):
    if not value:
        raise ValueError(message)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def safe_existing(path):
    require(path.is_absolute() and path.resolve(strict=True) == path, "unsafe existing path")
    for p in (path, *path.parents):
        info = p.lstat()
        require(not p.is_symlink() and not getattr(info, "st_file_attributes", 0) & 0x400, "reparse or symlink")
    return path

def checked_input():
    safe_existing(INPUT)
    require(INPUT.stat().st_nlink == 1 and sha(INPUT) == INPUT_SHA, "D23 provenance changed")
    return json.loads(INPUT.read_bytes())

def git(*args, cwd=REPO):
    return subprocess.check_output(["git", "--no-optional-locks", "-C", str(cwd), *args], text=True).strip()

def validate_code():
    require(git("merge-base", CANDIDATE, "HEAD") == CANDIDATE, "candidate must be ancestor")
    require(not git("diff", CANDIDATE, "--", "src", "tests"), "candidate production/tests changed")
    require(not git("status", "--porcelain", "--", "src", "tests"), "candidate source worktree dirty")
    require(git("rev-parse", "HEAD", cwd=D23_WORKTREE) == "a3af64c987f07492dbf06881fe9121d77da8a443", "D23 tool SHA changed")
    require(not git("status", "--porcelain", cwd=D23_WORKTREE), "D23 verification tool worktree dirty")

def mkdir_checked(path):
    if not path.exists():
        safe_existing(path.parent)
        path.mkdir()
    return safe_existing(path)

def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")

def open_store(folder, domain, write=False):
    p = folder / (domain + ".sqlite3")
    require(not any(Path(str(p)+s).exists() for s in ("-wal","-shm","-journal")), "unexpected sidecar")
    c = sqlite3.connect(p.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True)
    c.execute("PRAGMA foreign_keys=ON")
    return c

def row_mapping(folder, site):
    with closing(open_store(folder,"static")) as c:
        devices = c.execute("SELECT device_id,kind,retired FROM devices ORDER BY device_id").fetchall()
        aps = c.execute("SELECT fit_ap_id,ac_id,retired FROM fit_ap_devices ORDER BY fit_ap_id").fetchall()
        require(not c.execute("PRAGMA foreign_key_check").fetchall(),"static FK")
    ds = {(x["device_ref"],x["kind"],x["retired"]) for x in site["devices"]}
    ap = {(x["fit_ap_ref"],x["ac_device_ref"],x["retired"]) for x in site["fit_ap_devices"]}
    require(set(devices)==ds and set(aps)==ap, "real topology not exact")
    ac_ids = {i for i,k,r in devices if k=="ac" and not r}
    require(all(a in ac_ids for _,a,_ in aps), "unresolved AC parent")
    return {"site_id":site["site_id"],"devices":[{"device_ref":i,"device_id":i,"kind":k,"retired":r} for i,k,r in devices],
            "fit_ap_devices":[{"fit_ap_ref":i,"fit_ap_id":i,"ac_id":a,"retired":r} for i,a,r in aps]}

def sterile_hashes(folder):
    values={}
    for d in DOMAINS:
        p=folder/(d+".sqlite3")
        require(not any(Path(str(p)+tail).exists() for tail in ("-wal","-shm","-journal")), "live sidecar")
        values[d]=sha(p)
    return values

def contract_spec(columns, keys, count):
    return {"columns":list(columns),"keys":list(keys),"expected_count":count,
            "declared_types":{x:("TEXT" if x in {"kind","domain","entity_kind","observation_kind","raw_receipt_sha256"} else "INTEGER") for x in columns}}

def contract(site, mapping, synthetic):
    n=len(mapping["fit_ap_devices"])
    stores={d:{"file":d+".sqlite3","tables":{"site_meta":contract_spec(("site_id","domain","version"),("domain",),1)},
               "site_check":{"table":"site_meta","columns":["site_id"]}} for d in DOMAINS}
    stores["static"]["tables"].update(
        devices=contract_spec(("device_id","kind","retired"),("device_id",),len(mapping["devices"])),
        fit_ap_devices=contract_spec(("fit_ap_id","ac_id","retired"),("fit_ap_id",),n),
        fit_ap_radios=contract_spec(("fit_ap_id","radio_id"),("fit_ap_id","radio_id"),0),
        fit_ap_wlans=contract_spec(("fit_ap_id","wlan_id"),("fit_ap_id","wlan_id"),0))
    stores["dynamic"]["tables"]["fit_ap_optical_current"]=contract_spec(("observation_id","fit_ap_id","ac_id"),("observation_id",),0)
    refs={}
    def link(name,domain,table,cols,target,tcols,count,where=None):
        to={"store":"static","table":target,"columns":tcols}
        if where:to["where"]=where
        refs[name]={"from":{"store":domain,"table":table,"columns":cols},"to":to,
                    "expected_source_rows":count,"allow_null":False,"expected_null_rows":0,"expected_linked_rows":count}
    link("ap_owner","static","fit_ap_devices",["ac_id"],"devices",["device_id"],n,{"kind":"ac","retired":0})
    link("radio_parent","static","fit_ap_radios",["fit_ap_id"],"fit_ap_devices",["fit_ap_id"],0)
    link("wlan_parent","static","fit_ap_wlans",["fit_ap_id"],"fit_ap_devices",["fit_ap_id"],0)
    link("optical_parent","dynamic","fit_ap_optical_current",["fit_ap_id","ac_id"],"fit_ap_devices",["fit_ap_id","ac_id"],0)
    for d in ("tasks","history"):
        cols=("task_id","session_id","observation_kind","observation_ordinal","entity_kind","fit_ap_id","ac_id")
        if d=="history":cols+=("raw_receipt_sha256",)
        stores[d]["tables"]["collection_fit_ap_subjects"]=contract_spec(cols,("task_id","observation_kind","observation_ordinal"),n if synthetic else 0)
        link(d+"_ap_subject",d,"collection_fit_ap_subjects",["fit_ap_id","ac_id"],"fit_ap_devices",["fit_ap_id","ac_id"],n if synthetic else 0)
    return {"scope":"D23_ISOLATED","candidate_sha":CANDIDATE,"site_id":site,"stores":stores,"references":refs}

def cold_verify(folder, contract_path, tool):
    args=[sys.executable,"-B",str(tool),"--candidate-sha",CANDIDATE,"--root",str(folder),"--contract",contract_path.name]
    before=sterile_hashes(folder)
    snap=json.loads(subprocess.check_output(args+["--mode","snapshot"],text=True))
    require(snap["status"]=="READONLY_SNAPSHOT_ONLY","snapshot verification failed")
    spec=json.loads(contract_path.read_bytes())
    for d,store in spec["stores"].items():
        for table,t in store["tables"].items():
            t["expected_sha256"]=snap["table_digests"][d+"."+table]["sha256"]
    final=folder/"contract_verify.json"
    final.open("xb").write(canonical(spec))
    verified=json.loads(subprocess.check_output(args[:-1]+[final.name,"--mode","verify"],text=True))
    require(verified["status"]=="ISOLATED_COLD_READ_CHECKS_PASS","cold verify failed")
    require(sterile_hashes(folder)==before,"cold read changed bytes")
    return verified

def synthetic_subjects(folder,mapping):
    # No raw capture or Product task exists. Values below are test-only witnesses.
    byac=collections.defaultdict(list)
    for row in mapping["fit_ap_devices"]:byac[row["ac_id"]].append(row["fit_ap_id"])
    negatives=0
    for domain in ("tasks","history"):
        with closing(open_store(folder,domain,True)) as c,c:
            for task,(ac,aps) in enumerate(sorted(byac.items()),1):
                session=1000+task;receipt=hashlib.sha256(f"D29_SYNTHETIC:{mapping['site_id']}:{ac}".encode()).hexdigest()
                if domain=="tasks":
                    c.execute("INSERT INTO tasks(task_id,state) VALUES (?,'ADMITTED')",(task,))
                    c.execute("INSERT INTO sessions(session_id,task_id) VALUES (?,?)",(session,task))
                    c.execute("INSERT INTO collection_admissions(task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns) VALUES (?,?,'AC_FIT_AP_RESOURCES',1,1,?,1,'PRIMARY',1)",(task,session,ac))
                else:
                    c.execute("INSERT INTO collection_history_index(task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,observed_at_ns,outcome,raw_receipt_sha256) VALUES (?,?,?,'AC_FIT_AP_RESOURCES',1,1,?,1,'PRIMARY',1,'OBSERVED',?)",(task,session,mapping["site_id"],ac,receipt))
                values=[(task,session,"inventory",i,"FIT_AP",ap,ac)+((receipt,) if domain=="history" else ()) for i,ap in enumerate(aps,1)]
                sql="INSERT INTO collection_fit_ap_subjects VALUES ("+",".join("?"*len(values[0]))+")"
                c.executemany(sql,values)
                wrong=values[0][:3]+(len(values)+1,"DEVICE",*values[0][5:])
                try:c.execute(sql,wrong)
                except sqlite3.IntegrityError:negatives+=1
                else:raise ValueError("wrong entity type admitted")
            require(not c.execute("PRAGMA foreign_key_check").fetchall(),"synthetic FK violation")
    return negatives

def copy_closed(src,dst):
    dst.mkdir()
    for d in DOMAINS:
        name=d+".sqlite3"
        require(not (src/(name+"-wal")).exists(),"source sidecar")
        with (dst/name).open("xb") as out,(src/name).open("rb") as data:shutil.copyfileobj(data,out)
        require(sha(dst/name)==sha(src/name),"closed copy hash mismatch")

def main():
    # Hard-bound known input; use candidate's native isolated TEST guard, no monkeypatch.
    os.environ["NETCONSOLE_RUNTIME_MODE"]="test"
    os.environ["NETCONSOLE_ALLOW_PRODUCTION_WRITE"]="0"
    os.environ["NETCONSOLE_DEV_REAL_DATA"]="0"
    os.environ["NETCONSOLE_PROJECT_ROOT"]=str(REPO)
    for key in ("NETCONSOLE_DATA_ROOT","NETCONSOLE_STORAGE_MODE"):
        os.environ.pop(key,None)
    validate_code()
    data=checked_input()
    require(data["format"]=="D23_ANONYMIZED_TOPOLOGY_INPUT_V1" and [x["site_id"] for x in data["sites"]]==[1,2],"unexpected D23 input")
    from netconsole.core.runtime_environment import test_data_root_base
    from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site,export_fit_ap_split_test_snapshot,verify_fit_ap_split_test_site
    unique="run-"+uuid.uuid4().hex[:12]
    test_base=safe_existing(test_data_root_base())
    runs=mkdir_checked(test_base/"_runs")
    top=mkdir_checked(runs/"dot-d29-20270101")
    run=top/unique;run.mkdir()
    private=mkdir_checked(mkdir_checked(safe_existing(EVIDENCE)/"candidate-isolated")/("candidate-"+CANDIDATE))
    evidence=private/("dot-d29-"+unique);evidence.mkdir()
    exports=[];results=[]
    coldtool=D23_WORKTREE/"dot"/"reports"/"d23"/"D23_cold_read.py"
    exporttool=coldtool.with_name("D23_prepare_adaptation.py")
    for site in data["sites"]:
        sid=site["site_id"]
        for x in ("empty","real","synthetic"):(run/(x+str(sid))).mkdir()
        empty=run/("empty"+str(sid)); real=run/("real"+str(sid)); synthetic=run/("synthetic"+str(sid))
        initialize_fit_ap_split_test_site(empty,sid)
        snap=json.loads(export_fit_ap_split_test_snapshot(empty,sid))
        snap["records"]["devices"]=[[x["device_ref"],x["label"],x["kind"],None,x["retired"]] for x in site["devices"]]
        snap["records"]["fit_ap_devices"]=[[x["fit_ap_ref"],x["ac_device_ref"],"ac",x["label"],x["retired"]] for x in site["fit_ap_devices"]]
        payload=canonical(snap)
        folder=initialize_fit_ap_split_test_site(real,sid,static_snapshot=payload)
        require(export_fit_ap_split_test_snapshot(real,sid)==payload,"canonical import/export mismatch")
        verify_fit_ap_split_test_site(real,sid)
        mapping=row_mapping(folder,site);exports.append(mapping)
        initial=sterile_hashes(folder)
        cold_real=evidence/("real-site-"+str(sid));copy_closed(folder,cold_real)
        rc=cold_real/"contract.json";rc.open("xb").write(canonical(contract(sid,mapping,False)))
        real_result=cold_verify(cold_real,rc,coldtool)
        require(sterile_hashes(folder)==initial,"original isolated real topology DB modified")
        contract_folder=initialize_fit_ap_split_test_site(synthetic,sid,static_snapshot=payload)
        negative=synthetic_subjects(contract_folder,mapping)
        contract_copy=evidence/("synthetic-site-"+str(sid));copy_closed(contract_folder,contract_copy)
        cc=contract_copy/"contract.json";cc.open("xb").write(canonical(contract(sid,mapping,True)))
        synthetic_result=cold_verify(contract_copy,cc,coldtool)
        results.append({"site_id":sid,"ordinary":len(mapping["devices"]),"fit_ap":len(mapping["fit_ap_devices"]),
                        "same_numeric_overlap":len({d["device_id"] for d in mapping["devices"]}&{a["fit_ap_id"] for a in mapping["fit_ap_devices"]}),
                        "snapshot_sha256":hashlib.sha256(payload).hexdigest(),"real_topology_cold":real_result,
                        "synthetic_subject_cold":synthetic_result,"synthetic_wrong_type_rejected":negative})
    output=evidence/"D29_candidate_export.json"
    output.open("xb").write(canonical({"format":"D23_CANDIDATE_EXPORT_V1","candidate_sha":CANDIDATE,"input_sha256":INPUT_SHA,"sites":exports}))
    check=json.loads(subprocess.check_output([sys.executable,"-B",str(exporttool),"verify-export","--prepared",str(INPUT),"--export",str(output),"--candidate-sha",CANDIDATE],text=True))
    require(check["status"]=="CANDIDATE_CANONICAL_EXPORT_TOPOLOGY_MATCH","D23 export comparison failed")
    require(sha(INPUT)==INPUT_SHA,"original changed")
    print(json.dumps({"candidate":CANDIDATE,"input_sha256":INPUT_SHA,"status":"DATA_ADAPTATION_AND_ISOLATED_COLD_READ_PASS","sites":results,"export_check":check,"private_evidence":str(evidence),"limits":["TEST initializer only; read-only candidate, no Product write","real topology no real optical/Radio/WLAN/Raw/Facts/task data","synthetic Task/History receipts and IDs are not field evidence","no Windows GUI or G2"]},ensure_ascii=True))
if __name__=="__main__":
    main()
