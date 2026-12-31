"""D27 offline evidence binding check, complementary to D23; never executes Product."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat

H64=re.compile(r"[0-9a-f]{64}")
H40=re.compile(r"[0-9a-f]{40}")
NAME=re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
STORES={"static","dynamic","tasks","history"}
class Refuse(Exception): pass
def require(ok, msg):
    if not ok: raise Refuse(msg)
def positive(x): return type(x) is int and x>0
def hash_ok(x): return isinstance(x,str) and H64.fullmatch(x) is not None
def regular(p):
    for a in (p,*p.parents):
        st=a.lstat()
        require(not stat.S_ISLNK(st.st_mode) and not getattr(st,"st_file_attributes",0)&0x400,"link or reparse refused")
    st=p.stat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink==1,"not a distinct regular file")
    return st
def artifact(root, a):
    require(type(a) is dict and set(a)=={"file","sha256"},"artifact shape")
    n=a["file"]
    require(type(n) is str and NAME.fullmatch(n) and not n.endswith(("."," ")) and hash_ok(a["sha256"]),"artifact identity")
    p=root/n
    b=regular(p)
    h=hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    c=regular(p)
    require((b.st_ino,b.st_size,b.st_mtime_ns)==(c.st_ino,c.st_size,c.st_mtime_ns),"artifact changed")
    require(h.hexdigest()==a["sha256"],"artifact digest mismatch")
    return p
def unique(pairs):
    d={}
    for k,v in pairs:
        require(k not in d,"duplicate JSON key")
        d[k]=v
    return d
def read_json(p):
    require(regular(p).st_size<=4*1024*1024,"JSON too large")
    return json.loads(p.read_text(encoding="utf-8"),object_pairs_hook=unique)
def ref(x,site):
    require(type(x) is dict and set(x)=={"site_id","entity_kind","entity_id"},"typed subject")
    require(positive(x["site_id"]) and x["site_id"]==site and positive(x["entity_id"]) and x["entity_kind"] in ("DEVICE","FIT_AP"),"typed site/kind/id")
    return (site,x["entity_kind"],x["entity_id"])
def phase(x,site):
    require(type(x) is dict and set(x)=={"collector","observed","task_id","session_id","receipt_sha256","facts_sha256","history_sha256","raw_sha256"},"phase shape")
    require(all(hash_ok(x[k]) for k in ("receipt_sha256","facts_sha256","history_sha256","raw_sha256")),"phase hash shape")
    require(positive(x["task_id"]) and positive(x["session_id"]),"phase task identity")
    return ref(x["collector"],site),ref(x["observed"],site),x["task_id"],x["session_id"],x["receipt_sha256"],x["facts_sha256"],x["history_sha256"],x["raw_sha256"]
def verify(root, manifest, sha):
    require(type(sha) is str and H40.fullmatch(sha),"exact candidate SHA")
    m=read_json(manifest)
    require(m.get("format")=="D27_OFFLINE_EVIDENCE_V1" and m.get("candidate_sha")==sha,"candidate binding")
    site=m.get("site_id"); require(positive(site),"site")
    p=artifact(root,m["d23_cold_report"]); d=read_json(p)
    require(d.get("scope")=="D23_ISOLATED" and d.get("status")=="ISOLATED_COLD_READ_CHECKS_PASS" and d.get("candidate_sha")==sha and type(d.get("site_id")) is int and d["site_id"]==site,"D23 candidate/site/status mismatch")
    require(type(d.get("file_hashes")) is dict and set(d["file_hashes"])==STORES and all(hash_ok(h) for h in d["file_hashes"].values()),"D23 four store digests")
    require(type(d.get("declared_reference_checks")) is list and any(isinstance(r,dict) and r.get("name")=="ap_owner" for r in d["declared_reference_checks"]),"D23 typed AP ownership evidence missing")
    require(type(m.get("closed_stores")) is dict and set(m["closed_stores"])==STORES,"exact four-store files")
    paths=[artifact(root,m["closed_stores"][k]) for k in sorted(STORES)]
    require(len({s.name.lower() for s in paths})==4,"distinct four store files")
    for k in STORES:
        require(m["closed_stores"][k]["sha256"]==d["file_hashes"][k],"closed-store/D23 digest mismatch")
        f=root/m["closed_stores"][k]["file"]
        require(not any(Path(str(f)+s).exists() for s in ("-wal","-shm","-journal")),"active SQLite sidecars refused")
    pre=phase(m["preclose"],site); post=phase(m["coldread"],site)
    require(pre==post,"cold read projection identity or digest mismatch")
    require(pre[0][1]=="DEVICE","collector must be ordinary device")
    raw=artifact(root,m["raw"])
    require(m["raw"]["sha256"]==pre[-1],"raw digest mismatch")
    # Bind the separately produced preclose/coldread receipt, Facts and History exports
    # by exact artifact digest. This checks claims against bytes, not their provenance.
    for k in ("receipt","facts","history"):
        for label in ("preclose","coldread"):
            a=m[label+"_artifacts"][k]; artifact(root,a)
            require(a["sha256"]==m[label][k+"_sha256"],"phase artifact digest mismatch")
    return {"status":"OFFLINE_ARTIFACT_BINDING_PASS","candidate_sha":sha,"site_id":site,
            "product_verification":"NOT_VERIFIED","raw_bytes_match":True,"four_store_digests_match":True,
            "limitations":["D23 results are supplied evidence, not rerun","claimed typed scope and export semantics require ROG provenance",
                           "does not start or stop Product, read DB rows, verify genuine process evidence, or confer G2"]}
def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--root",type=Path,required=True);a.add_argument("--candidate-sha",required=True);a.add_argument("--manifest",required=True)
    x=a.parse_args()
    try:
        root=x.root.absolute()
        allowed=Path(r"D:\NetConsoleData-vlab\evidence\dot-d27-20270101").resolve()
        require(root==root.resolve() and allowed in root.parents and root.is_dir(),"only independent D27 child evidence root")
        require(NAME.fullmatch(x.manifest) and x.manifest.lower().endswith(".json"),"manifest basename")
        print(json.dumps(verify(root,root/x.manifest,x.candidate_sha),sort_keys=True))
    except (Refuse,KeyError,TypeError,ValueError,OSError) as e:
        print(json.dumps({"status":"REFUSED_OR_FAILED","reason":str(e) if isinstance(e,Refuse) else type(e).__name__}))
        return 2
    return 0
if __name__=="__main__": raise SystemExit(main())
