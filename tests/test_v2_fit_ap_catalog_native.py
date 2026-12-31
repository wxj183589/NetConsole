"""Independent AP reads over a real pinned, read-only Product child lease."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
from queue import Queue
from site import getsitepackages
import subprocess
import sys
from threading import Thread

import pytest

from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt, read_fixed_catalog_selection
from test_v2_device_replacement_publication_recovery import _CHILD, _TOKEN, _call
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401


@pytest.mark.skipif(os.name != "nt", reason="requires real Windows Product native four-store lease")
def test_split_fit_ap_catalog_native_child_cold_reads(control_temp, record_property):  # noqa: F811
    _acl(control_temp)
    operator, business, renderer = (control_temp / part for part in ("NetConsole-V2-Operator", "business", "renderer"))
    business.mkdir()
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("<!doctype html><title>Synthetic</title>", encoding="utf-8")
    env = os.environ | {
        "PYTHONPATH": os.pathsep.join((str(Path(__file__).resolve().parents[1] / "src"), *getsitepackages())),
        "NETCONSOLE_RUNTIME_MODE": "desktop-development", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_DEV_REAL_DATA"):
        env.pop(key, None)
    # Populate only the fresh in-memory first-run candidate BEFORE its digest and
    # native publication. Never alter a published Static or its receipt/ACL.
    first = "\n".join([
        "from pathlib import Path",
        "import sys",
        "from netconsole.backend import v2_product_first_run as first, v2_product_quick_ping_prepare as profiles",
        "from netconsole.repositories import v2_integer_foundation as foundation",
        "profiles._windows_operator_directory = lambda: Path(sys.argv[1])",
        "first.token_hex = lambda n: 'a' * 32",
        "original = foundation._split_static_bytes",
        "def candidate(db, site_id):",
        "    if not db.execute('SELECT 1 FROM devices LIMIT 1').fetchone():",
        "        db.executemany('INSERT INTO devices(device_id,name,kind) VALUES (?,?,?)', [(1,'AC one','ac'),(2,'AC two','ac'),(3,'ordinary switch','switch')])",
        "        db.executemany('INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES (?,?,?)', [(1,1,'same name'),(2,2,'same name'),(3,1,'AP three')])",
        "    return original(db, site_id)",
        "foundation._split_static_bytes = candidate",
        "raise SystemExit(first.main())",
    ])
    steps = [{"command": "preview-first-empty-fit-ap-split", "display_name": "Synthetic AP catalog", "data_parent": str(business)},
             {"command": "confirm-first-import", "preview_id": "a" * 32}]
    executable = sys._base_executable
    created = subprocess.run([executable, "-B", "-c", first, str(operator)], env=env,
                             input="".join(json.dumps(step) + "\n" for step in steps),
                             text=True, encoding="utf-8", capture_output=True, timeout=25)
    assert created.returncode == 0, created.stdout + created.stderr
    selection = read_fixed_catalog_selection(operator)
    receipt = read_approved_catalog_receipt(selection.location, expected_site_id=1, expected_site_schema=4)
    folder = receipt.root / "1"
    stores = {path: path.read_bytes() for path in folder.glob("*.sqlite3")}
    assert len(stores) == 4
    record_property("source_sha", subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
    record_property("interpreter", executable)

    @contextmanager
    def running(launch):
        with subprocess.Popen([executable, "-B", "-c", _CHILD, str(operator), str(renderer), "current",
                               str(control_temp / "arm"), "device-replacement"], env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8") as child:
            events = Queue()

            def pump():
                for line in child.stdout:
                    events.put(json.loads(line))

            reader = Thread(target=pump, daemon=True)
            reader.start()
            try:
                child.stdin.write(json.dumps({"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                                              "session_token": _TOKEN, "launch_id": launch}) + "\n")
                child.stdin.flush()
                event = events.get(timeout=25)
                assert event["event"] == "listening", event
                yield child, event
                child.stdin.write('{"command":"shutdown"}\n')
                child.stdin.close()
                assert child.wait(timeout=15) == 0
                assert events.get(timeout=5) == {"event": "closed"}
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
                reader.join(timeout=2)

    import http.client
    for launch in ("c" * 32, "d" * 32):
        with running(launch) as (_, event):
            base = "/api/v2/integer/catalog/acs/1/fit-aps"
            scope = "?site_id=1&requested_launch_id=" + launch
            status, ready = _call(event, "GET", "/api/v2/integer/ready")
            assert status == 200 and ready["site_schema"] == 4 and not ready["write_enabled"]
            status, page = _call(event, "GET", base + scope + "&limit=1")
            assert status == 200, page
            expected = {"entity_kind": "FIT_AP", "fit_ap_id": 1, "ac_id": 1, "name": "same name", "retired": False}
            assert page["items"] == [expected] and page["next_after_fit_ap_id"] == 1
            assert _call(event, "GET", base + "/1" + scope) == (200, {"site_id": 1, "launch_id": launch, **expected})
            status, next_page = _call(event, "GET", base + scope + "&after_fit_ap_id=1&limit=1")
            assert status == 200 and next_page["items"][0]["fit_ap_id"] == 3 and next_page["next_after_fit_ap_id"] is None
            assert _call(event, "GET", base + "/2" + scope)[0] == 404
            assert _call(event, "GET", base.replace("acs/1", "acs/3") + scope)[0] == 404
            assert _call(event, "GET", base + scope.replace(launch, "e" * 32))[0] == 409
            with closing_connection(event["port"], http.client) as connection:
                connection.request("GET", base + scope)
                reply = connection.getresponse()
                assert reply.status == 401
                reply.read()
            assert _call(event, "POST", base + scope, {"name": "not allowed"})[0] in {404, 405}
            assert _call(event, "POST", "/api/v2/integer/syslog/reopen")[0] == 404
        assert all(path.read_bytes() == value for path, value in stores.items())


@contextmanager
def closing_connection(port, http_client):
    connection = http_client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        yield connection
    finally:
        connection.close()
