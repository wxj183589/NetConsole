"""Native writer exit after the three-source stop or pause was durably staged."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import socket
import sqlite3

import pytest

from netconsole.backend.v2_product_runtime_syslog import syslog_listener_revision
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection
from test_v2_product_cross_source_managed_drain import _API, _GROUND, _HTTP_HEADERS, _PAYLOAD, _running, _seed
from test_v2_product_fit_ap_optical_managed_restart import _request
from test_v2_product_periodic_probe_managed_restart import _await
from test_v2_product_quick_ping_native_control import control_temp, windows_control  # noqa: F401
from test_v2_product_runtime_syslog import _port
from test_v2_product_trackside_optical_parent_route import route_runtime  # noqa: F401


@windows_control
@pytest.mark.parametrize("pause", [True, False], ids=["pause", "explicit-stop"])
def test_native_three_source_pause_stage_survives_writer_kill(control_temp, route_runtime, pause):  # noqa: F811
    source, _ = route_runtime
    heartbeat_device = source.register_device("Synthetic Heartbeat", kind="mr")
    heartbeat_address = source.register_management_address(heartbeat_device, "PRIMARY", "127.0.0.1")
    ping_device = source.register_device("Synthetic Quick Ping", kind="mr")
    ping_address = source.register_management_address(ping_device, "PRIMARY", "192.0.2.12")
    config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
    source.set_syslog_settings(bind_address=config.address, port=config.port, tcp_enabled=False, udp_enabled=True)
    operator, renderer, env, site = _seed(control_temp, source)
    control = read_fixed_catalog_selection(operator).location.directory
    plan = {"quick_ping_targets": [{"device_id": str(ping_device), "address_id": str(ping_address)}],
            "heartbeat_targets": [{"device_id": str(heartbeat_device), "address_id": str(heartbeat_address)}],
            "mr_mesh_targets": [], "syslog": True, "period_seconds": 3600}
    revision = syslog_listener_revision(source.site_id, config)

    def query(event, method, path, body=None):
        return _request(event, method, path, {"site_id": str(source.site_id), "launch_id": event["launch_id"]},
                        body, _HTTP_HEADERS)

    def rows(domain, table, order):
        with closing(sqlite3.connect((site / f"{domain}.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()

    def evidence():
        return ({path.relative_to(site): path.read_bytes() for path in (site / "raw").rglob("*") if path.is_file()},
                *(rows(*args) for args in (("tasks", "tasks", "task_id"), ("tasks", "sessions", "session_id"),
                    ("tasks", "collection_admissions", "task_id"), ("history", "collection_history_index", "task_id"),
                    ("history", "quick_ping_facts", "session_id,probe_sequence"),
                    ("history", "heartbeat_facts", "run_id,sequence"),
                    ("history", "syslog_facts", "session_id,raw_stream_id,sequence"),
                    ("dynamic", "heartbeat_current", "device_id,address_id"))))

    def journal():
        return [path.read_bytes() for path in sorted(control.glob("unattended-resident-plan-*.json"))
                if ".stage-" not in path.name]

    with _running(operator, renderer, env, ((ping_device, ping_address),), "probe-pause-stage", direct_writer=True) as (child, _, first):
        code, saved = query(first, "PUT", _GROUND + "/plan", {
            "plan": plan, "expected_revision": None, "syslog_revision": revision})
        assert code == 200, saved
        code, started = query(first, "POST", _GROUND + "/start", plan | {"syslog_revision": revision})
        assert code == 202, started
        _await(lambda: query(first, "GET", _GROUND + "/status")[1]["cycle"]["rounds_completed"] == 1)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(_PAYLOAD, (config.address, config.port))
        _await(lambda: query(first, "GET", _API + "/syslog/status")[1]["traffic"]["UDP"]["raw_confirmed_records"] == 1)
        with ThreadPoolExecutor(max_workers=1) as requests:
            if pause:
                view = query(first, "GET", _GROUND + "/plan")[1]
                pending = requests.submit(query, first, "POST", _GROUND + "/plan/pause", {
                    "expected_revision": view["revision"], "action_token": view["management"]["action_token"]})
            else:
                pending = requests.submit(query, first, "POST", _GROUND + "/stop")
            _await((control_temp / "probe-revocation-staged").is_file)
            stage, = control.glob("unattended-resident-plan-*.stage-*.json")
            staged_bytes = stage.read_bytes()
            staged = json.loads(staged_bytes)
            assert (staged["action"], staged["launch_id"]) == ("REVOKED", first["launch_id"])
            original_journal = journal()
            stopped = json.loads(original_journal[-1])
            assert stopped["action"] == "STOP_REQUESTED"
            for record in (stopped, staged):
                if pause:
                    assert record["stop_reason"] == "PAUSE"
                else:
                    assert "stop_reason" not in record
            original = evidence()
            assert len(original[5]) == 3 and len(original[6]) == 1 and len(original[7]) == 1
            with closing(sqlite3.connect(site / "history.sqlite3")) as db:
                identities = db.execute("SELECT operation,task_id,session_id,raw_locator FROM collection_history_index").fetchall()
            assert {item[0] for item in identities} == {"QUICK_PING", "HEARTBEAT", "SYSLOG"}
            for operation, task, session, locator in identities:
                assert task > 0 and session > 0
                if locator is not None:
                    assert original[0][Path("raw") / locator]
            assert all(any(kind == operation and locator is not None for kind, _, _, locator in identities)
                       for operation in ("HEARTBEAT", "SYSLOG"))
            _, ping_task, ping_session, _ = next(item for item in identities if item[0] == "QUICK_PING")
            assert all(original[0][Path("raw/quick_ping") / f"task-{ping_task}-session-{ping_session}" / f"{sequence}.raw"]
                       for sequence in (1, 2, 3))
            child.kill()
            assert child.wait(timeout=10) != 0
            try:
                pending.result(timeout=10)
            except (OSError, TimeoutError):
                pass

    for resume in (False, True):
        with _running(operator, renderer, env, (), "probe-pause-cold", direct_writer=True) as (child, events, cold):
            assert cold["launch_id"] != first["launch_id"]
            ready = query(cold, "GET", _API + "/ready")[1]
            assert ready["metadata_edit_enabled"] and not ready.get("launch_fallback_reason"), ready
            assert ready["collection_finite_budget"]["dispatched_slots"] == 0
            code, stopped = query(cold, "GET", _GROUND + "/plan")
            assert code == 200 and stopped["management"]["state"] == ("PAUSED" if pause else "STOPPED"), stopped
            assert stopped["management"]["can_resume"]
            assert not stage.exists() and journal() == original_journal + [staged_bytes]
            assert evidence() == original
            if resume:
                if pause:
                    code, result = query(cold, "POST", _GROUND + "/plan/resume", {
                        "expected_revision": stopped["revision"], "action_token": stopped["management"]["action_token"],
                        "syslog_revision": revision})
                else:
                    code, result = query(cold, "POST", _GROUND + "/start", plan | {"syslog_revision": revision})
                assert code == 202, result
                _await(lambda: query(cold, "GET", _GROUND + "/status")[1]["cycle"]["rounds_completed"] == 1)
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                    sender.sendto(_PAYLOAD, (config.address, config.port))
                _await(lambda: query(cold, "GET", _API + "/syslog/status")[1]["traffic"]["UDP"]["raw_confirmed_records"] == 1)
                _await(lambda: query(cold, "POST", _GROUND + "/stop")[1]["state"] == "DRAINED")
                renewed = evidence()
                assert len(renewed[5]) == 6 and len(renewed[6]) == 2 and len(renewed[7]) == 2
                assert all(renewed[0].get(path) == raw for path, raw in original[0].items())
                assert all(row in renewed[index] for index in range(1, 8) for row in original[index])
            child.stdin.close()
            assert child.wait(timeout=15) == 0
            assert events.get(timeout=5) == {"event": "closed"}
