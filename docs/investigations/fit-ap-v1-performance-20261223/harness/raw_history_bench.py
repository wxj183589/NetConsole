"""Time RawCaptureStore.record_batch against N pre-existing 2000-AP captures."""
import json, os, shutil, sys, time, uuid
from pathlib import Path

# usage: raw_history_bench.py BASE_DATA_DIR CAPTURE_SOURCE_DIR WORK_DIR
#   BASE_DATA_DIR: a seeded data root (e.g. <s100>/data); CAPTURE_SOURCE_DIR: raw_captures of a finished 2000-AP run.
base_data = Path(sys.argv[1]).resolve()
src = Path(sys.argv[2]).resolve()
work = Path(sys.argv[3]).resolve()
manifest = next(src.glob("*.manifest.json"))
archive = next(src.glob("*.zip"))

from netconsole.core import tool_path_resolver
tool_path_resolver.platform_tools_dir_name = lambda **_k: "windows-x64"

for count in (0, 10, 30, 100):
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(base_data, work / "data")
    os.environ.update(NETCONSOLE_DATA_ROOT=str(work / "data"), NETCONSOLE_RUNTIME_MODE="test")
    from netconsole.core.paths import PathResolver
    from netconsole.services.raw_capture import RawCaptureStore
    paths = PathResolver()
    store = RawCaptureStore(paths)
    root = store.root("demo")
    root.mkdir(parents=True, exist_ok=True)
    for old in root.glob("*"):
        old.unlink()
    text = manifest.read_text(encoding="utf-8")
    original = json.loads(text)["capture_id"]
    for _ in range(count):
        new_id = uuid.uuid4().hex
        (root / f"{new_id}.manifest.json").write_text(text.replace(original, new_id), encoding="utf-8")
        shutil.copy(archive, root / f"{new_id}.zip")
    timings = []
    for _ in range(3):
        started = time.monotonic()
        result = store.record_batch(
            site_name="demo", task_id="bench", session_id="bench", device={"device_uuid": "d", "name": "AC-1"},
            protocol="telnet", task_type="trackside_ap_optical",
            command_results=[{"result": {"command": "display version", "output": "H3C Comware\n<AC>", "success": True, "status": "OK"}}],
            status="SUCCESS")
        timings.append(round(time.monotonic() - started, 3))
    print(json.dumps({"existing_captures": count, "record_batch_s": timings, "stored": result.get("stored", True), "reason": result.get("reason")}))
shutil.rmtree(work, ignore_errors=True)
