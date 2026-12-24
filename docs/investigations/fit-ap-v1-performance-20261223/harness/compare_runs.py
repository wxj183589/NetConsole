"""Row-level comparison of business results of two runs seeded from the same data (ignores ids/timestamps)."""
import sqlite3, sys, json

VOLATILE_EXACT = {"id", "collect_run_uuid", "raw_log_path", "duration_ms"}
VOLATILE_PARTS = ("_at", "revision", "fingerprint", "json", "collected", "updated", "created", "seen", "time")

def rows(db, table):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cols = [r[1] for r in c.execute(f"pragma table_info({table})")]
    keep = [x for x in cols if x not in VOLATILE_EXACT and not any(v in x for v in VOLATILE_PARTS)]
    out = sorted((tuple(str(v) for v in r) for r in c.execute(f"select {', '.join(keep)} from {table}")))
    return keep, out

a, b = (f"{p}/data/sites/demo/db/devices.db" for p in sys.argv[1:3])
for table in ("ac_fit_ap_optical", "optical_current", "ac_fit_ap_resources", "device_optical_modules", "device_lldp_neighbors", "ap_identity_entities"):
    ka, ra = rows(a, table)
    kb, rb = rows(b, table)
    diff = len(set(ra) ^ set(rb))
    print(json.dumps({"table": table, "rows_a": len(ra), "rows_b": len(rb), "symmetric_diff": diff, "columns_compared": len(ka)}))
    if diff and len(ra) == len(rb):
        first = sorted(set(ra) - set(rb))[:1]
        other = sorted(set(rb) - set(ra))[:1]
        if first and other:
            print("  first differing columns:", [k for k, x, y in zip(ka, first[0], other[0]) if x != y][:12])
