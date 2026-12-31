#!/usr/bin/env python3
"""D23 data preparation only. Read hash-pinned D22 sanitized fixtures, not source or formal databases.
No DDL, no SQL writes, no candidate schema guessing. Outputs are local evidence; do not upload data rows."""
import argparse
import hashlib
import json
import re
import sqlite3
from pathlib import Path

D22_COMMIT = "49eaf964be63fcf5d14dbf27a6e9b3a346222147"
D17_COMMIT = "d86cf8040734bf9f3c228eec638491f8c60eccb3"
D17_EVIDENCE_SHA = "77e7cb201c04c6b498cc315f6be64d1b6e0c4407173e0eb073ed95ff915c58ba"
PREPARED_SHA = "a9230c014e48469932ad26f1ce48804dd7d92b5f0515d6c341f5365176557b07"
D23_ROOT = Path(r"D:\NetConsoleData-vlab\evidence\dot-d23-20270101")
SITES = {
    1: {"file": "site-1-static.sqlite3", "fixture_sha256": "a7fa3296e93e3ef772b4ebe7d1e998297dc7901b67fbb2b2620447e6233109b2",
        "prior_source_sha256": "4e87a8aa2979cc97ff254664c7f1293ee3074e9925480ca3d1605cf91ec5f8e3",
        "ordinary": 117, "fit_ap": 683, "ac": 3, "children": [0,189,494]},
    2: {"file": "site-2-static.sqlite3", "fixture_sha256": "7988ebfb421539abfa1202042d96b99cc799267f417b1efe2ff728030b92ed26",
        "prior_source_sha256": "831d21665e1f4dc89d9edbad4b261afc688ba1a6804747008f78259d70afef18",
        "ordinary": 76, "fit_ap": 950, "ac": 3, "children": [0,0,950]},
}
def sha(data):
    return hashlib.sha256(data).hexdigest()

def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")

def safe_existing(path, name):
    # Exact visible VLAB structure, no real source/production folder and no reparse aliases.
    p = Path(path).absolute()
    expected = tuple(x.casefold() for x in name)
    if tuple(x.casefold() for x in p.parts[-len(expected):]) != expected:
        raise ValueError("not an approved isolated VLAB path")
    if not p.exists():
        raise ValueError("approved input missing")
    for q in (p, *p.parents):
        if q.is_symlink() or (hasattr(q, "is_junction") and q.is_junction()):
            raise ValueError("path contains alias/reparse point")
    return p.resolve(strict=True)

def d23_existing(path):
    root=safe_existing(D23_ROOT, ("NetConsoleData-vlab","evidence","dot-d23-20270101"))
    p=Path(path).absolute()
    if not p.exists() or not p.resolve(strict=True).is_relative_to(root):
        raise ValueError("path must already exist under D23 evidence")
    for q in (p,*p.parents):
        if q.is_symlink() or (hasattr(q,"is_junction") and q.is_junction()):
            raise ValueError("path alias not allowed")
    return p.resolve(strict=True)

def approved_output(root, relative, filename):
    p=d23_existing(root)
    if not p.is_dir():
        raise ValueError("output directory must already exist")
    f=p/filename
    if f.exists():
        raise FileExistsError("never overwrite a previous evidence package")
    return f

def open_fixture(p, expected_sha):
    if not p.is_file() or p.is_symlink() or any(Path(str(p)+s).exists() for s in ("-wal","-shm","-journal")):
        raise ValueError("fixture must be closed, single file, no sidecars")
    if sha(p.read_bytes()) != expected_sha:
        raise ValueError("D22 fixture digest differs; no extraction")
    c=sqlite3.connect(p.as_uri()+"?mode=ro&immutable=1", uri=True)
    c.execute("PRAGMA query_only=ON")
    return c

def prepare(inp, out):
    inp=safe_existing(inp, ("NetConsoleData-vlab","evidence","dot-d22-20261231","static-adaptation-private"))
    if not inp.is_dir():
        raise ValueError("D22 fixture folder expected")
    dest=approved_output(out, ("NetConsoleData-vlab","evidence","dot-d23-20270101"), "D23_prepared_topology.json")
    sites=[]
    for site,e in SITES.items():
        p=inp/e["file"]
        c=open_fixture(p,e["fixture_sha256"])
        try:
            if c.execute("SELECT site_id FROM fixture_site").fetchall()!=[(site,)]:
                raise ValueError("unexpected site")
            ds=c.execute("SELECT device_id,kind,label,retired FROM devices ORDER BY device_id").fetchall()
            aps=c.execute("SELECT fit_ap_id,ac_id,ac_kind,label,retired FROM fit_ap_devices ORDER BY fit_ap_id").fetchall()
        finally:
            c.close()
        if sha(p.read_bytes()) != e["fixture_sha256"] or any(Path(str(p)+s).exists() for s in ("-wal","-shm","-journal")):
            raise ValueError("source changed during read")
        # D22 trial IDs and labels are anonymized; only accept the known generic label format.
        if any(not re.fullmatch(r"DEV-\d{4}", lab) or type(i) is not int or i<=0 or k not in ("ac","switch","mr","other") or ret not in (0,1) for i,k,lab,ret in ds):
            raise ValueError("invalid anonymized DEVICE row")
        if any(not re.fullmatch(r"AP-\d{4}", lab) or type(i) is not int or i<=0 or k!="ac" or ret not in (0,1) for i,a,k,lab,ret in aps):
            raise ValueError("invalid anonymized FIT_AP row")
        dev={i:(k,ret) for i,k,lab,ret in ds}
        ids={i for i,a,k,lab,ret in aps}
        acs={i for i,(k,ret) in dev.items() if k=="ac"}
        if len(ds)!=len(dev) or len(aps)!=len(ids) or len(ds)!=e["ordinary"] or len(aps)!=e["fit_ap"] or len(acs)!=e["ac"]:
            raise ValueError("unexpected inventory")
        if any(a not in acs for _,a,_,_,_ in aps):
            raise ValueError("AP parent not AC")
        if sorted(sum(a==ac for _,a,_,_,_ in aps) for ac in acs)!=e["children"]:
            raise ValueError("AC membership mismatch")
        sites.append({
            "site_id":site, "source_file":e["file"],"source_fixture_sha256":e["fixture_sha256"],
            "prior_isolated_source_sha256":e["prior_source_sha256"],
            "devices":[{"device_ref":i,"kind":k,"label":lab,"retired":ret} for i,k,lab,ret in ds],
            "fit_ap_devices":[{"fit_ap_ref":i,"ac_device_ref":a,"label":lab,"retired":ret} for i,a,k,lab,ret in aps],
            "real_evidence_limits":{"optical":"NOT_VERIFIED","radio":"NOT_VERIFIED","wlan":"NOT_VERIFIED","latest_observed_ip":"NOT_VERIFIED","tasks_history_raw_facts":"NOT_VERIFIED"},
        })
    packet={"format":"D23_ANONYMIZED_TOPOLOGY_INPUT_V1","d22_commit":D22_COMMIT,"d17_commit":D17_COMMIT,
            "d17_evidence_sha256":D17_EVIDENCE_SHA,"note":"D22 anonymized local fixture refs, not original/production IDs. No formal schema or fabricated field observations.",
            "sites":sites}
    b=json_bytes(packet)
    if sha(b)!=PREPARED_SHA:
        raise ValueError("prepared topology digest changed; review before release")
    # Exclusive create; never overwrite prior evidence.
    with dest.open("xb") as f:f.write(b)
    print(json.dumps({"status":"DATA_ADAPTATION_INPUT_PREPARED","file":dest.name,"sha256":sha(b),"sites":len(sites),
                      "device_count":sum(len(s["devices"]) for s in sites),"fit_ap_count":sum(len(s["fit_ap_devices"]) for s in sites)}))



def verify_export(prepared, exported, candidate_sha):
    # Candidate-side repository/export adapter is supplied by ROG once schema is fixed.
    # This tool checks canonical export of the actual candidate, not the DB or Product itself.
    if not re.fullmatch(r"[0-9a-f]{40}",candidate_sha):
        raise ValueError("full exact candidate SHA required")
    p=d23_existing(prepared)
    if p.name!="D23_prepared_topology.json" or not p.is_file():
        raise ValueError("expected D23 prepared topology file")
    x=d23_existing(exported)
    # Only a designated candidate evidence subfolder under D23, not arbitrary JSON.
    root=D23_ROOT.resolve(strict=True)
    if not x.is_file() or x.is_symlink() or not x.resolve(strict=True).is_relative_to(root):
        raise ValueError("candidate canonical export outside D23 evidence")
    for q in (x,*x.parents):
        if q.is_symlink() or (hasattr(q,"is_junction") and q.is_junction()):
            raise ValueError("export path alias not allowed")
    b=p.read_bytes()
    if sha(b)!=PREPARED_SHA:
        raise ValueError("prepared input hash mismatch")
    inp=json.loads(b); exp=json.loads(x.read_bytes())
    if inp.get("format")!="D23_ANONYMIZED_TOPOLOGY_INPUT_V1" or inp.get("d22_commit")!=D22_COMMIT:
        raise ValueError("invalid preparation packet")
    if exp.get("format")!="D23_CANDIDATE_EXPORT_V1" or exp.get("candidate_sha")!=candidate_sha or exp.get("input_sha256")!=sha(b):
        raise ValueError("candidate SHA or input binding mismatch")
    exp_sites=exp.get("sites")
    if not isinstance(exp_sites,list) or len(exp_sites)!=2 or any(type(s["site_id"]) is not int for s in exp_sites) or {s["site_id"] for s in exp_sites}!={1,2}:
        raise ValueError("candidate sites mismatch")
    def valid_id(value):
        return type(value) is int and 0<value<2**63
    out=[]
    for s in inp["sites"]:
        t=next(x for x in exp_sites if x["site_id"]==s["site_id"])
        # Candidate record includes ref, assigned integer, kind/retired, actual parent ID.
        # Independent domains allow the same assigned ID across the two arrays.
        if any(not valid_id(row["device_ref"]) or type(row["retired"]) is not int for row in t["devices"]):
            raise ValueError("bad device ref or retired field")
        if any(not valid_id(row["fit_ap_ref"]) or not valid_id(row["ac_id"]) or type(row["retired"]) is not int for row in t["fit_ap_devices"]):
            raise ValueError("bad AP ref/parent or retired field")
        dev={row["device_ref"]:row for row in t["devices"]}
        ap={row["fit_ap_ref"]:row for row in t["fit_ap_devices"]}
        if len(dev)!=len(t["devices"]) or len(ap)!=len(t["fit_ap_devices"]):
            raise ValueError("duplicate mapping refs")
        if set(dev)!={row["device_ref"] for row in s["devices"]} or set(ap)!={row["fit_ap_ref"] for row in s["fit_ap_devices"]}:
            raise ValueError("missing/extra entity")
        for rows,col in ((dev.values(),"device_id"),(ap.values(),"fit_ap_id")):
            values=[row[col] for row in rows]
            if not all(valid_id(v) for v in values) or len(set(values))!=len(values):
                raise ValueError("invalid or duplicate domain ID")
        for row in s["devices"]:
            got=dev[row["device_ref"]]
            if (got.get("kind"),got.get("retired"))!=(row["kind"],row["retired"]):
                raise ValueError("device classification mismatch")
        for row in s["fit_ap_devices"]:
            got=ap[row["fit_ap_ref"]]; parent=dev[row["ac_device_ref"]]
            if got.get("ac_id")!=parent["device_id"] or parent.get("kind")!="ac" or got.get("retired")!=row["retired"]:
                raise ValueError("AP parent or retirement mismatch")
        out.append({"site_id":s["site_id"],"ordinary":len(dev),"fit_ap":len(ap),"owner_edges":len(ap)})
    print(json.dumps({"status":"CANDIDATE_CANONICAL_EXPORT_TOPOLOGY_MATCH","candidate_sha":candidate_sha,"counts":out,
                      "limit":"Export comparison only; provenance and actual repository/DB readback require independent verification."}))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    subs=p.add_subparsers(dest="cmd",required=True)
    s=subs.add_parser("prepare")
    s.add_argument("--input-dir",required=True)
    s.add_argument("--output-dir",required=True)
    s=subs.add_parser("verify-export")
    s.add_argument("--prepared",required=True)
    s.add_argument("--export",required=True)
    s.add_argument("--candidate-sha",required=True)
    a=p.parse_args()
    if a.cmd=="prepare":
        prepare(a.input_dir,a.output_dir)
    else:
        verify_export(a.prepared,a.export,a.candidate_sha)

if __name__=="__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, AttributeError, sqlite3.Error) as exc:
        raise SystemExit("REFUSED: "+str(exc)) from None
