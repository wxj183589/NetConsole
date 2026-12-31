"""D23 isolated read-only cold-read verifier. No DDL, fixture creation or product claims."""
from __future__ import annotations
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys

BASE = Path(r"D:\NetConsoleData-vlab\evidence\dot-d23-20270101\candidate-isolated")
STORES = ("static", "dynamic", "tasks", "history")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
# This verifier compares typed identity metadata only, not raw values/credentials.
SENSITIVE = re.compile(r"(password|passwd|secret|token|credential|private_key|raw_payload|raw_text|payload|content|device_name|ap_name|(^|_)(ip|mac|username)(_|$)|address_value)", re.I)
LIMIT = 500_000

class Refuse(Exception):
    pass

def require(ok, message):
    if not ok:
        raise Refuse(message)

def ident(value):
    require(isinstance(value, str) and IDENT.fullmatch(value), "invalid SQL identifier")
    return value

def sqlid(value):
    return '"' + ident(value) + '"'

def metadata_col(value):
    ident(value)
    require(not SENSITIVE.search(value), "sensitive column prohibited")
    return value

def unique_object(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "duplicate JSON key")
        out[key] = value
    return out

def sha_file(path):
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for data in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(data)
    return h.hexdigest()

def checked_path(path, want_file=False):
    require(path.is_absolute(), "absolute path required")
    require(".." not in path.parts, "parent traversal prohibited")
    # lstat every existing component and reject Windows junction/reparse and symlinks.
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        info = current.lstat()
        require(not stat.S_ISLNK(info.st_mode) and not (
            getattr(info, "st_file_attributes", 0) & 0x400
        ), "symlink/reparse point prohibited")
    info = path.lstat()
    if want_file:
        require(stat.S_ISREG(info.st_mode), "not a regular file")
        require(info.st_nlink == 1, "hardlinked input prohibited")
    else:
        require(stat.S_ISDIR(info.st_mode), "existing directory required")
    return path.resolve(strict=True)

def checked_root(raw, sha):
    require(os.name == "nt", "Windows VLAB only")
    require(HEX40.fullmatch(sha), "explicit full lowercase candidate SHA required")
    p = Path(raw)
    require(p.is_absolute(), "absolute isolated root required")
    # Lexical check before touching arbitrary user-specified paths.
    try:
        rel = p.relative_to(BASE)
    except ValueError as exc:
        raise Refuse("outside designated D23 candidate-isolated area") from exc
    require(rel.parts and rel.parts[0] == "candidate-" + sha,
            "root must be bound to candidate-<full SHA>")
    r = checked_path(p)
    require(r.is_relative_to(checked_path(BASE)), "resolved root escaped isolated area")
    return r

def child_file(root, name):
    require(isinstance(name, str) and name and "/" not in name and "\\" not in name
            and ":" not in name and name not in (".", ".."), "basename only")
    p = checked_path(root / name, want_file=True)
    require(p.parent == root, "file escaped isolated root")
    return p

def no_sidecars(path):
    require(all(not os.path.lexists(str(path) + tail) for tail in ("-wal", "-shm", "-journal")),
            "SQLite sidecars present; shut down/checkpoint candidate then retry")

def fingerprint(path):
    p = checked_path(path, want_file=True)
    no_sidecars(p)
    s0 = p.stat()
    digest = sha_file(p)
    s1 = p.stat()
    require((s0.st_dev,s0.st_ino,s0.st_size,s0.st_mtime_ns) ==
            (s1.st_dev,s1.st_ino,s1.st_size,s1.st_mtime_ns), "input changed while hashing")
    no_sidecars(p)
    return (s1.st_dev, s1.st_ino, s1.st_size, s1.st_mtime_ns, digest)

def nonnegative(value, message):
    require(type(value) is int and value >= 0, message)
    return value

def canonical(value):
    # Deterministic typed values; do not print actual values.
    if isinstance(value, bytes):
        return ["blob", value.hex()]
    if value is None:
        return ["null", None]
    if type(value) is int:
        return ["int", value]
    if type(value) is float:
        return ["float", value.hex()]
    if type(value) is str:
        return ["text", value]
    raise Refuse("unrecognized SQLite type")

def encode(row):
    return json.dumps([canonical(x) for x in row], ensure_ascii=True, separators=(",", ":")).encode("ascii")

def table_rows(connection, name, spec, mode):
    require(type(spec) is dict, "bad table mapping")
    columns = spec["columns"]
    keys = spec["keys"]
    require(type(columns) is list and columns and len(set(columns)) == len(columns), "bad column list")
    require(type(keys) is list and keys and len(set(keys)) == len(keys)
            and all(x in columns for x in keys), "explicit unique typed key subset required")
    for x in columns:
        metadata_col(x)
    require(type(spec["expected_count"]) is int and 0 <= spec["expected_count"] <= LIMIT,
            "explicit bounded expected count required")
    obj = connection.execute("SELECT type, sql FROM sqlite_schema WHERE name=?", (name,)).fetchone()
    require(obj is not None and obj[0] == "table" and isinstance(obj[1], str)
            and not re.match(r"\s*CREATE\s+VIRTUAL\s+TABLE", obj[1], flags=re.I),
            "actual ordinary table missing")
    actual = {row[1]: row[2].upper() for row in connection.execute("PRAGMA table_info(" + sqlid(name) + ")")}
    require(set(columns) <= set(actual), "candidate column missing")
    declared = spec["declared_types"]
    require(type(declared) is dict and set(declared) == set(columns)
            and all(type(v) is str and actual[k] == v.upper() for k,v in declared.items()),
            "candidate declared column type differs from approved contract")
    rows = connection.execute("SELECT " + ",".join(map(sqlid, columns)) + " FROM " +
                              sqlid(name) + " LIMIT ?", (LIMIT + 1,)).fetchall()
    require(len(rows) == spec["expected_count"], "table count mismatch")
    indexes = [columns.index(k) for k in keys]
    keyrows = [tuple(row[i] for i in indexes) for row in rows]
    require(all(None not in row for row in keyrows)
            and len(set(keyrows)) == len(rows), "typed key null or duplicate")
    # Sort canonical row bytes; hash ordered selected columns as well, not only values.
    h = hashlib.sha256()
    h.update(json.dumps(columns, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n")
    for row in sorted(map(encode, rows)):
        h.update(row + b"\n")
    digest = h.hexdigest()
    if mode == "verify":
        require(isinstance(spec.get("expected_sha256"), str) and HEX64.fullmatch(spec["expected_sha256"]),
                "missing independently recorded expected row digest")
        require(digest == spec["expected_sha256"], "logical cold-read row digest mismatch")
    else:
        require("expected_sha256" not in spec or spec["expected_sha256"] == digest,
                "optional existing expected digest mismatch")
    return (columns, rows, {"count":len(rows), "sha256":digest})

def selected_rows(tables, endpoint):
    require(type(endpoint) is dict, "bad reference endpoint")
    key = (endpoint["store"], ident(endpoint["table"]))
    require(key in tables, "reference table not mapped")
    columns, rows, _ = tables[key]
    cols = endpoint["columns"]
    require(type(cols) is list and cols and len(set(cols)) == len(cols)
            and all(c in columns for c in cols), "reference fields not mapped")
    where = endpoint.get("where", {})
    require(type(where) is dict and all(c in columns and
            (type(v) in (int,str) or v is None) for c,v in where.items()), "invalid reference qualifier")
    return [tuple(row[columns.index(c)] for c in cols) for row in rows
            if all(row[columns.index(k)] == v for k,v in where.items())]

def refcheck(tables, spec):
    source = selected_rows(tables, spec["from"])
    target = selected_rows(tables, spec["to"])
    require(len(spec["from"]["columns"]) == len(spec["to"]["columns"]), "reference arity mismatch")
    require(len(source) == nonnegative(spec["expected_source_rows"],"explicit reference source count required"),
            "reference source count mismatch")
    nulls = [k for k in source if None in k]
    # NULL is allowed only if declared; partial-null composite keys remain prohibited.
    require(type(spec["allow_null"]) is bool, "explicit null policy required")
    require(not nulls or (spec["allow_null"] and all(all(x is None for x in k) for k in nulls)),
            "illegal null or partial-null reference")
    require(len(nulls) == nonnegative(spec["expected_null_rows"],"explicit null count required"),
            "reference null count mismatch")
    counts = collections.Counter(target)
    linked = [k for k in source if None not in k]
    require(all(counts[k] == 1 for k in linked), "reference unresolved/ambiguous")
    require(len(linked) == nonnegative(spec["expected_linked_rows"],"explicit link count required"),
            "linked count mismatch")
    return {"source_rows":len(source), "links":len(linked),"null_rows":len(nulls),
            "status":"PASS" if source else "NOT_EXERCISED"}

def run(args):
    root = checked_root(args.root, args.candidate_sha)
    contract_file = child_file(root, args.contract)
    require(contract_file.suffix.lower()==".json", "JSON contract required")
    require(contract_file.stat().st_size <= 1024*1024, "contract exceeds size limit")
    raw = contract_file.read_bytes()
    contract_sha = hashlib.sha256(raw).hexdigest()
    contract = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    require(contract["candidate_sha"] == args.candidate_sha and contract["scope"]=="D23_ISOLATED",
            "candidate SHA or isolated attestation mismatch")
    require(type(contract["site_id"]) is int and contract["site_id"] > 0, "site_id required")
    mapped = contract["stores"]
    require(type(mapped) is dict and set(mapped)==set(STORES), "exactly four stores required")
    paths = {s:child_file(root,mapped[s]["file"]) for s in STORES}
    require(len(set(paths.values()))==4 and all(p.suffix.lower() in (".db",".sqlite",".sqlite3") for p in paths.values()),
            "four distinct existing SQLite files required")
    # Verify byte hashes and original file identity throughout read-only analysis.
    before = {s:fingerprint(p) for s,p in paths.items()}
    tables = {}
    checks = []
    try:
        for s in STORES:
            c = sqlite3.connect(paths[s].as_uri() + "?mode=ro&immutable=1",uri=True)
            try:
                c.execute("PRAGMA query_only=ON")
                c.execute("PRAGMA trusted_schema=OFF")
                require(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)], "SQLite integrity failure")
                require(not c.execute("PRAGMA foreign_key_check").fetchall(), "SQLite FK violation")
                specs = mapped[s]["tables"]
                require(type(specs) is dict and specs, "explicit table mappings required per store")
                if s == "static":
                    require({"devices","fit_ap_devices"} <= set(specs), "both independent entity tables required")
                for name,spec in specs.items():
                    tables[(s,ident(name))] = table_rows(c,name,spec,args.mode)
                # Candidate explicitly maps its per-store site provenance metadata.
                site_check = mapped[s]["site_check"]
                site_values = selected_rows(tables,dict(site_check,store=s))
                require(site_values == [(contract["site_id"],)], "store site provenance mismatch")
            finally:
                c.close()
        refs = contract["references"]
        require(type(refs) is dict and refs, "explicit cross-store reference contract required")
        # Require fully specified AP owner check; allow actual candidate's relation table.
        require("ap_owner" in refs, "ap_owner reference missing")
        for name,spec in refs.items():
            ident(name)
            checks.append({"name":name,**refcheck(tables,spec)})
    finally:
        after = {s:fingerprint(p) for s,p in paths.items()}
        require(before == after, "database bytes or identity changed across read")
        require(child_file(root,args.contract).read_bytes() == raw, "contract changed during validation")
    return {
        "scope":"D23_ISOLATED", "site_id":contract["site_id"], "candidate_sha":args.candidate_sha,
        "contract_sha256":contract_sha, "sqlite_version":sqlite3.sqlite_version,
        "status":"ISOLATED_COLD_READ_CHECKS_PASS" if args.mode=="verify" else "READONLY_SNAPSHOT_ONLY",
        "file_hashes":{s:before[s][-1] for s in STORES},
        "table_digests":{s+"."+n:result for (s,n),(_,_,result) in tables.items()},
        "declared_reference_checks":checks,
        "limitations":["candidate build provenance is separately attested by ROG",
                       "checks cover only declared sanitized metadata mappings",
                       "no raw payload read, no product lifecycle or recovery exercised",
                       "PRODUCT_PERSISTENCE/ WINDOWS_PRODUCT / FIELD_VERIFICATION not established"],
    }

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-sha",required=True)
    parser.add_argument("--root",required=True,help="existing candidate-isolated/candidate-SHA/site root")
    parser.add_argument("--contract",required=True,help="approved relative JSON basename in the root")
    parser.add_argument("--mode",choices=("snapshot","verify"),required=True)
    args = parser.parse_args()
    try:
        result=run(args)
    except Refuse as exc:
        print(json.dumps({"status":"REFUSED_OR_FAILED","reason":str(exc)}))
        return 2
    except (KeyError,TypeError,ValueError,OSError,sqlite3.Error) as exc:
        # Do not print DB contents, SQL error values or arbitrary paths.
        print(json.dumps({"status":"REFUSED_OR_FAILED","reason":type(exc).__name__}))
        return 2
    print(json.dumps(result,ensure_ascii=True,sort_keys=True,indent=2))
    return 0

if __name__ == "__main__":
    sys.exit(main())
