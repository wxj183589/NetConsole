"""Real Windows Product first-run and read-only open of a fresh split site."""
import json
import os
from queue import Queue
import sqlite3
import subprocess
import sys
from threading import Thread

import pytest

from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt, read_fixed_catalog_selection
from test_v2_device_replacement_publication_recovery import _CHILD, _TOKEN, _call
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows Product CONTROL")
@pytest.mark.parametrize("fail_before_publish", [False, True], ids=["start", "stage-rejected"])
def test_split_product_first_run_and_managed_open(control_temp, fail_before_publish):  # noqa: F811
    _acl(control_temp)
    operator = control_temp / "NetConsole-V2-Operator"
    business = control_temp / "business"
    business.mkdir()
    renderer = control_temp / "renderer"
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("<!doctype html><title>Synthetic</title>", encoding="utf-8")
    env = os.environ.copy()
    env.update(NETCONSOLE_RUNTIME_MODE="desktop-development", NETCONSOLE_ALLOW_PRODUCTION_WRITE="0")
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_DEV_REAL_DATA"):
        env.pop(key, None)
    setup = (
        "from pathlib import Path; import sys; "
        "from netconsole.backend import v2_product_quick_ping_prepare as profiles, v2_product_first_run as first; "
        "profiles._windows_operator_directory = lambda: Path(sys.argv[1]); "
        "first.token_hex = lambda n: 'a' * 32"
    )
    failure = (
        "\nfrom netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap\n"
        "def reject(*args, **kwargs):\n    raise ValueError('synthetic verification failure before publication')\n"
        "bootstrap._verify_built_site = reject\n"
    ) if fail_before_publish else "\n"
    first = setup + failure + "raise SystemExit(first.main())"
    steps = [{"command": "preview-first-empty-fit-ap-split", "display_name": "Synthetic split site", "data_parent": str(business)},
             {"command": "confirm-first-import", "preview_id": "a" * 32}]

    def create():
        return subprocess.run([sys.executable, "-B", "-c", first, str(operator)],
                              input="".join(json.dumps(step) + "\n" for step in steps), env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=20)

    created = create()
    if fail_before_publish:
        assert created.returncode == 1, created.stdout + created.stderr
        marker = business / "NetConsoleData-v2" / ".netconsole-v2-persistent"
        assert json.loads(marker.read_bytes())["state"] == "INCOMPLETE"
        assert not (business / "NetConsoleData-v2" / "1").exists()
        assert not (operator / "catalog-selection.json").exists()
        assert not (operator / "catalog-control" / "catalog-enrollment.json").exists()
        return
    assert created.returncode == 0, created.stdout + created.stderr
    selection = read_fixed_catalog_selection(operator)
    receipt = read_approved_catalog_receipt(selection.location, expected_site_id=1, expected_site_schema=4)
    site = receipt.root / "1"
    files = {path: path.read_bytes() for path in site.glob("*.sqlite3")}
    assert len(files) == 4
    assert create().returncode != 0
    assert all(path.read_bytes() == raw for path, raw in files.items())

    def run(*, permitted):
        child_source = _CHILD.replace("raise SystemExit(managed.serve_from_parent(", """
original_split = managed._serve_split_catalog
def explain_split(*args, **kwargs):
    try:
        return original_split(*args, **kwargs)
    except Exception:
        traceback.print_exc()
        raise
managed._serve_split_catalog = explain_split
raise SystemExit(managed.serve_from_parent(""")
        command = [sys.executable, "-B", "-c", child_source, str(operator), str(renderer), "current",
                   str(control_temp / "arm"), "device-replacement"]
        with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              encoding="utf-8") as child:
            events = Queue()

            def pump():
                for line in child.stdout:
                    events.put(json.loads(line))

            reader = Thread(target=pump, daemon=True)
            reader.start()
            try:
                wire = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                        "session_token": _TOKEN, "launch_id": "c" * 32}
                child.stdin.write(json.dumps(wire) + "\n")
                child.stdin.flush()
                event = events.get(timeout=20)
                if permitted:
                    assert event["event"] == "listening", event
                    code, ready = _call(event, "GET", "/api/v2/integer/ready")
                    assert code == 200 and ready["site_schema"] == 4 and not ready["write_enabled"], ready
                    assert _call(event, "POST", "/api/v2/integer/syslog/reopen")[0] == 404
                    child.stdin.write('{"command":"shutdown"}\n')
                    child.stdin.close()
                    assert child.wait(timeout=10) == 0
                    assert events.get(timeout=5) == {"event": "closed"}
                else:
                    assert event["event"] != "listening", event
                    assert child.wait(timeout=10) != 0
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
                reader.join(timeout=2)

    run(permitted=True)
    assert all(path.read_bytes() == raw for path, raw in files.items())
    with sqlite3.connect(site / "tasks.sqlite3") as db:
        db.execute("UPDATE site_meta SET version=3")
    db.close()
    mixed = {path: path.read_bytes() for path in files}
    run(permitted=False)
    assert all(path.read_bytes() == raw for path, raw in mixed.items())
