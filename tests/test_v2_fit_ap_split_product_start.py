"""Real Windows Product first-run and read-only open of a fresh split site."""
from contextlib import closing
from http.client import HTTPConnection
from importlib.util import find_spec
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
@pytest.mark.parametrize("scenario", ["start", "stage-rejected", "fit-ap-read", "registration-publication"])
def test_split_product_first_run_and_managed_open(control_temp, scenario):  # noqa: F811
    fail_before_publish = scenario == "stage-rejected"
    read_fit_ap = scenario == "fit-ap-read"
    registration = scenario == "registration-publication"
    if read_fit_ap and find_spec("netconsole.backend.v2_persistent_fit_ap_catalog") is None:
        pytest.skip("requires the C194 read API in the combination tree")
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
    if read_fit_ap or registration:
        # Seed authenticated fixture facts before the genuine publisher writes
        # its marker and receipt. Never rewrite published fixture bytes/pins.
        failure = """
from hashlib import sha256
original_preview = first.first_empty_preview
@first.contextmanager
def fixture_preview(*args, **kwargs):
    with original_preview(*args, **kwargs) as (offer, selected, raw, op, data, target):
        value = __import__('json').loads(raw)
        value['records']['devices'] = [[1, 'AC 1', 'ac', 1, 0], [2, 'AC 2', 'ac', 1, 0]]
        value['records']['fit_ap_devices'] = [[1, 1, 'ac', 'AP same number', 0],
                                              [2, 1, 'ac', 'AP second', 0], [3, 2, 'ac', 'AP other AC', 0]]
        raw = first._canonical(value)
        digest = sha256(raw).hexdigest()
        offer = offer | {'devices': 2, 'installed_snapshot_sha256': digest, 'source_snapshot_sha256': digest}
        yield offer, selected, raw, op, data, target
first.first_empty_preview = fixture_preview
"""
        if registration:
            failure = failure.replace("raw = first._canonical(value)",
                                      "value['records']['fit_ap_devices'] = []\n        raw = first._canonical(value)")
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

    def run(*, permitted, launch_id="c" * 32):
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
                        "session_token": _TOKEN, "launch_id": launch_id}
                child.stdin.write(json.dumps(wire) + "\n")
                child.stdin.flush()
                event = events.get(timeout=20)
                if permitted:
                    assert event["event"] == "listening", event
                    code, ready = _call(event, "GET", "/api/v2/integer/ready")
                    assert code == 200 and ready["site_schema"] == 4 and not ready["write_enabled"], ready
                    assert _call(event, "POST", "/api/v2/integer/syslog/reopen")[0] == 404
                    if read_fit_ap:
                        suffix = f"?site_id=1&requested_launch_id={launch_id}"
                        path = "/api/v2/integer/catalog/acs/1/fit-aps"
                        with closing(HTTPConnection("127.0.0.1", event["port"], timeout=3)) as connection:
                            connection.request("GET", path + suffix)
                            assert connection.getresponse().status == 401
                        code, page = _call(event, "GET", path + suffix + "&limit=1")
                        assert code == 200 and str(page["next_after_fit_ap_id"]) == "1"
                        assert page["items"] == [{"entity_kind": "FIT_AP", "fit_ap_id": 1, "ac_id": 1,
                                                  "name": "AP same number", "retired": False}]
                        code, last = _call(event, "GET", path + suffix + "&limit=1&after_fit_ap_id=1")
                        assert code == 200 and last["items"][0]["fit_ap_id"] == 2 and last["next_after_fit_ap_id"] is None
                        code, detail = _call(event, "GET", path + "/1" + suffix)
                        assert code == 200 and detail == {"site_id": 1, "launch_id": launch_id, **page["items"][0]}
                        assert _call(event, "GET", path + "/3" + suffix)[0] == 404
                        assert _call(event, "POST", path + "/1" + suffix)[0] == 405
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

    if registration:
        from netconsole.backend.v2_product_static_publication import FIT_AP_SPLIT_REGISTRATION, pending_publication_path

        registration_source = """
import os, sys
from pathlib import Path
from netconsole.backend import v2_fit_ap_registration_publication as publication
from netconsole.backend.v2_product_static_publication import recover_pending_publication
from netconsole.repositories.v2_fit_ap_static_registration import FitApRegistrationObservation
from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection
operator = Path(sys.argv[1])
mode = sys.argv[2]
if mode == 'recover':
    recover_pending_publication(operator, read_fixed_catalog_selection(operator))
else:
    if mode == 'crash':
        publication._write_marker_handle = lambda *_: os._exit(73)
    item = FitApRegistrationObservation(1, 2, 3, 4, 5, 1, 'inventory', 1, 100,
        'a' * 64, 'b' * 64, 'c' * 64, 'd' * 64, 'Fixture AP', 'h3c', 'fixture serial', '024200000001')
    def verify(reader, row, fresh):
        with __import__('contextlib').closing(reader._open('tasks')) as db:
            assert db.execute('SELECT version FROM site_meta').fetchone() == (4,)
        return row
    print(publication.publish_fit_ap_registration(operator, launch_id='e' * 32, observation=item,
                                                   verify_observation=verify).fit_ap_id)
"""

        def invoke(mode):
            return subprocess.run([sys.executable, "-B", "-c", registration_source, str(operator), mode],
                                  env=env, text=True, encoding="utf-8", capture_output=True, timeout=20)

        denied = invoke("publish")
        assert denied.returncode != 0 and not denied.stdout.strip()
        assert all(path.read_bytes() == raw for path, raw in files.items())
        grant = selection.location.directory / "product-catalog-write-approval.json"
        grant.write_bytes(json.dumps({"kind": "netconsole-v2-product-catalog-write-approval", "schema": 1,
                                    "site_id": "1", "root_volume_id": receipt.root_volume_id,
                                    "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256},
                                     sort_keys=True, separators=(",", ":")).encode())
        _acl(grant)
        crashed = invoke("crash")
        assert crashed.returncode == 73 and not crashed.stdout.strip(), crashed.stderr
        witness = pending_publication_path(selection.location.directory, FIT_AP_SPLIT_REGISTRATION)
        assert witness.is_file()
        assert read_approved_catalog_receipt(selection.location, expected_site_id=1, expected_site_schema=4) == receipt
        snapshot = {path: path.read_bytes() for path in files}
        blocked = invoke("publish")
        assert blocked.returncode != 0 and not blocked.stdout.strip()
        assert all(path.read_bytes() == raw for path, raw in snapshot.items())
        recovered = invoke("recover")
        assert recovered.returncode == 0 and not witness.exists(), recovered.stderr
        published = read_approved_catalog_receipt(selection.location, expected_site_id=1, expected_site_schema=4)
        assert published.static_snapshot_sha256 != receipt.static_snapshot_sha256
        run(permitted=True)
        # Existing one-generation approval does not float to a successor.
        stale = invoke("publish")
        assert stale.returncode != 0 and not stale.stdout.strip()
        old_grant = json.loads(grant.read_bytes())
        grant.write_bytes(json.dumps(old_grant | {"ready_marker_sha256": published.ready_marker_sha256},
                                     sort_keys=True, separators=(",", ":")).encode())
        replay = invoke("publish")
        assert replay.returncode == 0 and replay.stdout.strip() == "1", replay.stderr
        assert all(path.read_bytes() == raw for path, raw in snapshot.items())
        next_item = registration_source.replace("(1, 2, 3, 4, 5, 1, 'inventory'", "(1, 12, 13, 4, 5, 1, 'inventory'")
        normal = subprocess.run([sys.executable, "-B", "-c", next_item, str(operator), "publish"],
                                env=env, text=True, encoding="utf-8", capture_output=True, timeout=20)
        assert normal.returncode == 0 and normal.stdout.strip() == "1", normal.stderr
        final_receipt = read_approved_catalog_receipt(selection.location, expected_site_id=1, expected_site_schema=4)
        assert final_receipt.static_snapshot_sha256 != published.static_snapshot_sha256 and not witness.exists()
        run(permitted=True, launch_id="d" * 32)
        return

    run(permitted=True)
    if read_fit_ap:
        run(permitted=True, launch_id="d" * 32)
    assert all(path.read_bytes() == raw for path, raw in files.items())
    with sqlite3.connect(site / "tasks.sqlite3") as db:
        db.execute("UPDATE site_meta SET version=3")
    db.close()
    mixed = {path: path.read_bytes() for path in files}
    run(permitted=False)
    assert all(path.read_bytes() == raw for path, raw in mixed.items())
