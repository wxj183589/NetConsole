"""Cold snapshot load with the identity shadow (shipped) vs. stubbed out, on a copy of a run."""
import shutil, sqlite3, subprocess, sys, os, json
from pathlib import Path

HARNESS = Path(__file__).resolve().parent
SRC = Path(os.environ.get("NCBENCH_SRC") or HARNESS.parents[3] / "src")

CHILD = r'''
import time, sys, json
from netconsole.core import tool_path_resolver
tool_path_resolver.platform_tools_dir_name = lambda **_k: "windows-x64"
import netconsole.services.trackside_ap_export_service as export
if sys.argv[1] == "stub":
    class Stub:
        def shadow_rows(self, rows, resources):
            return export.unavailable_trackside_identity_shadow(len(rows), RuntimeError("skipped"))
    export.TracksideApIdentityShadowService = Stub
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.repositories.device_repository import DeviceRepository
repo = DeviceRepository(Database(PathResolver().site_db_path("demo")))
t = time.monotonic()
snap = export.load_trackside_ap_business_snapshot(repo, "demo", generation=0)
print(json.dumps({"mode": sys.argv[1], "load_s": round(time.monotonic() - t, 2), "rows": len(snap.rows),
                  "shadow_json_kb": round(len(json.dumps(snap.identity_shadow, ensure_ascii=False, default=str)) / 1024)}))
'''

run_dir = Path(sys.argv[1]).resolve()
work = run_dir.parent / "snapab-work"
shutil.rmtree(work, ignore_errors=True)
shutil.copytree(run_dir / "data", work / "data")
db = work / "data/sites/demo/db/devices.db"
conn = sqlite3.connect(db)
for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'ncbench_%'").fetchall():
    conn.execute(f"DROP INDEX {name}")
conn.commit(); conn.close()
env = dict(os.environ, NETCONSOLE_DATA_ROOT=str(work / "data"), NETCONSOLE_RUNTIME_MODE="test",
           PYTHONPATH=f"{HARNESS}{os.pathsep}{SRC}")
for mode in ("shipped", "stub"):
    out = subprocess.run([sys.executable, "-c", CHILD, mode], env=env, capture_output=True, text=True, timeout=1800)
    print(run_dir.parent.name, out.stdout.strip() or out.stderr[-800:])
shutil.rmtree(work, ignore_errors=True)
