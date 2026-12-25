"""Read sealed Syslog History using real Windows admission after a process exit."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import time_ns

from fastapi.testclient import TestClient

from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog
from netconsole.backend.v2_product_first_run import _construct_first, first_import_preview, verify_first_run_completion
from netconsole.backend.v2_product_launch_rotation import rotate_stopped_product_native_launch
from netconsole.backend.v2_product_native_launch import consume_product_native_launch, persist_product_native_launch_closed
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_site_create import _canonical, _snapshot
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt, read_fixed_catalog_selection
from test_v2_product_heartbeat_approval import _wait
from test_v2_product_quick_ping_native_control import _acl, control_temp, windows_control  # noqa: F401

_SYSLOG = "/api/v2/integer/syslog"
_HISTORY = "/api/v2/integer/history-index/syslog-facts"
_PAYLOAD = b"<34>Dec 25 12:00:00 host Syslog native restart evidence"
_SESSION = "a" * 32
_HEADERS = {"x-netconsole-session": _SESSION}


def _open_catalog(runtime):
    return open_v2_persistent_catalog(
        runtime.enrollment, session_token=_SESSION, launch_id=runtime.launch_id,
        runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
    )


def _read_scope(operator):
    selection = read_fixed_catalog_selection(operator)
    receipt = read_approved_catalog_receipt(
        selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
    )
    verify_first_run_completion(operator, receipt)
    return selection, receipt


def _capture(operator, port):
    selection, receipt = _read_scope(operator)
    launch = consume_product_native_launch(selection, receipt)
    assert launch is not None
    runtime = ProductRuntimeAdmission(selection, receipt, launch)
    scope = {"site_id": str(selection.site_id), "launch_id": launch}
    with _open_catalog(runtime) as app, TestClient(app) as client:
        local = client.post("/api/v2/integer/runtime/local-source", params=scope, headers=_HEADERS,
                            json={"device_id": "11", "address_id": "22"})
        assert local.status_code == 200, local.text
        started = client.post(_SYSLOG + "/reopen", params=scope, headers=_HEADERS)
        assert started.status_code == 200, started.text
        low = time_ns()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(_PAYLOAD, ("127.0.0.1", int(port)))

        def sealed():
            status = client.get(_SYSLOG + "/status", params=scope, headers=_HEADERS)
            assert status.status_code == 200, status.text
            return status.json()["storage"]["sealed_records"] == 1

        _wait(sealed)
        stopped = client.post(_SYSLOG + "/stop", params=scope, headers=_HEADERS)
        assert stopped.status_code == 200, stopped.text
        high = time_ns()
        preview = client.get(_SYSLOG + "/readback", params=scope, headers=_HEADERS)
        assert preview.status_code == 200, preview.text
        (row,) = preview.json()["readback"]
    persist_product_native_launch_closed(selection, receipt, launch)
    return {"pid": os.getpid(), "launch": launch, "low": low, "high": high, "preview": row}


def _cold_readback(operator, initial_launch, low, high):
    selection, receipt = _read_scope(operator)
    launch = rotate_stopped_product_native_launch(selection, receipt)
    assert launch != initial_launch
    assert consume_product_native_launch(selection, receipt) == launch
    runtime = ProductRuntimeAdmission(selection, receipt, launch)
    scope = {"site_id": str(selection.site_id), "launch_id": launch}
    query = {"site_id": scope["site_id"], "requested_launch_id": launch,
             "device_id": "11", "address_id": "22", "received_from_ns": low, "received_before_ns": high}
    with _open_catalog(runtime) as app, TestClient(app) as client:
        rejected = client.get(_HISTORY, params={**query, "requested_launch_id": initial_launch}, headers=_HEADERS)
        assert rejected.status_code == 409, rejected.text
        response = client.get(_HISTORY, params=query, headers=_HEADERS)
        assert response.status_code == 200, response.text
        current = client.get(_SYSLOG + "/readback", params=scope, headers=_HEADERS)
        assert current.status_code == 200, current.text
        assert current.json()["readback"] == []
    persist_product_native_launch_closed(selection, receipt, launch)
    return {"pid": os.getpid(), "page": response.json()}


def _run_backend(entry, operator, *args):
    project = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(project / part) for part in ("src", "tests"))}
    child = subprocess.run(
        [sys.executable, "-c", "import json, sys; from pathlib import Path; "
         f"from test_v2_product_syslog_native_restart import {entry}; "
         f"print(json.dumps({entry}(Path(sys.argv[1]), *sys.argv[2:])))",
         str(operator), *(str(value) for value in args)],
        cwd=project, env=env, capture_output=True, text=True, encoding="utf-8", timeout=40,
    )
    assert child.returncode == 0, child.stderr
    return json.loads(child.stdout)


@windows_control
def test_native_closed_syslog_history_survives_a_fresh_backend_process(control_temp, monkeypatch):  # noqa: F811
    # The repository's opt-in fixture owns a disposable private Workspace temp directory.
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_STORAGE_MODE"):
        monkeypatch.delenv(key, raising=False)
    operator = control_temp / "NetConsole-V2-Operator"
    destination, exchange = control_temp / "business", control_temp / "exchange"
    _acl(control_temp)
    for directory in (destination, exchange):
        directory.mkdir()
        _acl(directory)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind(("127.0.0.1", 0))
        port = udp.getsockname()[1]
    value = json.loads(_snapshot(1, "Synthetic Syslog site"))
    value["records"]["devices"] = [{"device_id": 11, "name": "Loopback switch", "kind": "switch",
                                    "org_id": 1, "retired": False}]
    value["records"]["management_addresses"] = [
        {"address_id": 22, "device_id": 11, "role": "PRIMARY", "address": "127.0.0.1"},
    ]
    value["records"]["syslog_settings"][0].update(bind_address="127.0.0.1", port=port, tcp_enabled=False)
    selected = exchange / "selected.json"
    selected.write_bytes(_canonical(value))
    with first_import_preview(operator, destination, selected) as (offer, _selected, body, op_parent, data_parent, target):
        _construct_first(operator, offer, body, op_parent, data_parent, target)

    before = _run_backend("_capture", operator, port)
    indexes = tuple(target / "1" / (domain + ".sqlite3") for domain in ("static", "dynamic", "tasks", "history"))
    before_indexes = tuple(path.read_bytes() for path in indexes)
    after = _run_backend("_cold_readback", operator, before["launch"], before["low"], before["high"])
    assert tuple(path.read_bytes() for path in indexes) == before_indexes
    assert before["pid"] != after["pid"]
    page = after["page"]
    assert page["evidence"] == "ENROLLED_TASKS_RAW_FACTS_RECONCILED"
    (item,) = page["items"]
    assert item["origin"] == "NATIVE_CAPTURE" and item["transport"] == "UDP"
    assert item["message"] == before["preview"]["message"] == "Syslog native restart evidence"
    assert not page["has_more"]
