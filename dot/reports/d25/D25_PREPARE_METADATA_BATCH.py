"""Prepare a deterministic metadata-only D25 batch; never imports or opens source DBs."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

VERSION = "D25_METADATA_PREPARATION_V1"
BASELINE = "09ed2b29bce626da5a249059bfe5f73dd9ff9c53"
HEX = re.compile(r"[a-f0-9]{64}")
SITE = re.compile(r"site-\d{4}")
SIGNATURES = {
    "OPTICAL_OBSERVATION_CANDIDATE": {"device_name","device_ip","device_type","interface_name","rx_power","tx_power","collected_at","raw_log_path"},
    "MR_MESH_LINK_CANDIDATE": {"session_id","collector_time","device_time","radio","peer_mac","link_state","identity_entity_id"},
    "MR_SESSION_PING_CANDIDATE": {"session_id","collector_time","local_time","device_aligned_time","target_ip","seq","success","latency_ms"},
}
def canonical(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")
def digest(b):
    return hashlib.sha256(b).hexdigest()

def build(raw: bytes, expected: str, baseline: str=BASELINE):
    if not HEX.fullmatch(expected) or digest(raw)!=expected:
        raise ValueError("D24 manifest SHA-256 mismatch")
    if not re.fullmatch(r"[a-f0-9]{40}",baseline):
        raise ValueError("invalid source code SHA")
    rows=[json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    ids=[r.get("asset_id") for r in rows]
    if any(not isinstance(i,str) or not re.fullmatch(r"asset-\d+",i) for i in ids) or len(set(ids))!=len(ids):
        raise ValueError("asset IDs must be unique and valid")
    result=[]; counts=Counter(); matches=Counter()
    duplicates=Counter((r.get("site_id"),r.get("sha256")) for r in rows if r.get("hash_state")=="HASHED" and HEX.fullmatch(str(r.get("sha256",""))))
    for r in sorted(rows,key=lambda r:r["asset_id"]):
        site=r.get("site_id","NO_SITE")
        db=r.get("sqlite",{})
        sha=r.get("sha256","")
        sig=[]
        if r.get("hash_state")!="HASHED":
            state="EXCLUDED_UNHASHED_OR_SENSITIVE"
        elif not HEX.fullmatch(str(sha)) or r.get("unstable") is not False:
            state="BLOCKED_UNSTABLE_OR_UNBOUND"
        elif not r.get("sqlite_candidate"):
            state="PENDING_NON_SQLITE_PROVENANCE"
        elif db.get("state")!="VERIFIED_READ_ONLY" or db.get("quick_check")!="ok" or db.get("sidecars"):
            state="BLOCKED_SQLITE_SAFE_SNAPSHOT"
        elif not SITE.fullmatch(site) or r.get("storage_hint")!="sites":
            state="BLOCKED_SITE_OR_SOURCE_ROLE"
        else:
            cols=[set(t.get("columns",[])) for t in db.get("tables",[])]
            sig=sorted(n for n, keys in SIGNATURES.items() if any(keys<=c for c in cols))
            state="SCHEMA_SIGNATURE_CANDIDATE" if sig else "UNKNOWN_SCHEMA_SIGNATURE"
            matches.update(sig)
        counts[state]+=1
        # Only opaque inventory IDs and reason metadata; no paths, values, credentials,
        # Raw, legacy identity or guessed V2 IDs. Duplicate fingerprints are not
        # deduplication proof; keep each provenance record.
        result.append({"asset_id":r["asset_id"],"site_group":site if SITE.fullmatch(site) else "UNKNOWN","state":state,
                       "candidate_signatures":sig,"byte_duplicate_within_site":bool(site!="NO_SITE" and duplicates[(site,sha)]>1)})
    meta={"format":VERSION,"source_inventory_sha256":expected,"source_code_sha":baseline,
          "schema_state":"WAIT_SCHEMA_CANDIDATE","production_write_authorized":False,
          "rows_converted":0,"counts":dict(sorted(counts.items())),"signatures":dict(sorted(matches.items()))}
    body={"metadata":meta,"assets":result}
    body["batch_id"]="D25-"+digest(canonical(body))
    return body

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--sha256",required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    output=a.output.resolve()
    evidence=Path(r"D:\NetConsoleData-vlab\evidence").resolve()
    if evidence not in output.parents or output.exists() or output==a.manifest.resolve() or not output.name.endswith(".json"):
        p.error("output must be a new JSON file under the independent VLAB evidence root")
    batch=build(a.manifest.read_bytes(),a.sha256)
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.open("xb") as f:
        f.write(canonical(batch)+b"\n")
    print(json.dumps({"batch_id":batch["batch_id"],"metadata":batch["metadata"],"sha256":digest(output.read_bytes())},ensure_ascii=False))
if __name__=="__main__":
    main()
