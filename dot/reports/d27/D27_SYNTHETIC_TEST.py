"""Deterministic D27 synthetic refusal tests; never read a real data root."""
import argparse, copy, hashlib, json, sqlite3
from pathlib import Path
import D27_EVIDENCE_BINDING as m
def run(root):
    allowed=Path(r"D:\NetConsoleData-vlab\evidence\dot-d27-20270101").resolve()
    root=root.resolve()
    if allowed not in root.parents: raise ValueError("isolated D27 test output required")
    root.mkdir(parents=True,exist_ok=False)
    sha="f9793b009c5f3bbf9c318e599ef88728ff4c0c2d"
    def a(n): return {"file":n,"sha256":hashlib.sha256((root/n).read_bytes()).hexdigest()}
    stores={}
    for k in sorted(m.STORES):
        n=k+".sqlite3"
        c=sqlite3.connect(root/n); c.execute("create table synthetic (id integer)"); c.commit(); c.close()
        stores[k]=a(n)
    d={"scope":"D23_ISOLATED","status":"ISOLATED_COLD_READ_CHECKS_PASS","candidate_sha":sha,"site_id":1,"file_hashes":{k:v["sha256"] for k,v in stores.items()},"declared_reference_checks":[{"name":"ap_owner"}]}
    (root/"d23.json").write_text(json.dumps(d),encoding="utf8")
    for n in ("raw.bin","receipt.json","facts.json","history.json"): (root/n).write_bytes(("SYNTHETIC:"+n).encode())
    phase={"collector":{"site_id":1,"entity_kind":"DEVICE","entity_id":1},"observed":{"site_id":1,"entity_kind":"FIT_AP","entity_id":1},"task_id":1,"session_id":1}
    for k in ("receipt","facts","history","raw"): phase[k+"_sha256"]=a(k+(".bin" if k=="raw" else ".json"))["sha256"]
    arts={k:a(k+".json") for k in ("receipt","facts","history")}
    v={"format":"D27_OFFLINE_EVIDENCE_V1","candidate_sha":sha,"site_id":1,"d23_cold_report":a("d23.json"),"closed_stores":stores,"preclose":phase,"coldread":copy.deepcopy(phase),"raw":a("raw.bin"),"preclose_artifacts":arts,"coldread_artifacts":arts}
    manifest=root/"manifest.json"
    def check(x):
        manifest.write_text(json.dumps(x),encoding="utf8")
        return m.verify(root,manifest,sha)
    def reject(x):
        try: check(x)
        except m.Refuse: return
        raise AssertionError("expected refusal")
    assert check(v)["product_verification"]=="NOT_VERIFIED"
    for key,val in [("candidate_sha","0"*40),("site_id",2)]:
        x=copy.deepcopy(v);x[key]=val;reject(x)
    x=copy.deepcopy(v);x["coldread"]["observed"]["entity_kind"]="DEVICE";reject(x)
    x=copy.deepcopy(v);x["coldread"]["task_id"]=2;reject(x)
    x=copy.deepcopy(v);x["raw"]["sha256"]="0"*64;reject(x)
    x=copy.deepcopy(v);x["raw"]["file"]="../raw.bin";reject(x)
    x=copy.deepcopy(v);x["closed_stores"]["history"]=x["closed_stores"]["tasks"];reject(x)
    (root/"history.sqlite3-wal").write_bytes(b"synthetic");reject(v)
    print("9/9 synthetic checks PASS; Product NOT_VERIFIED")
if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--output",type=Path,required=True);run(a.parse_args().output)
