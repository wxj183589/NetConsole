"""Cold recovery of a native periodic probe after its Windows writer exits."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.client import RemoteDisconnected
import json
import os
from pathlib import Path
from queue import Queue
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from test_v2_native_launch_lifecycle_child import _HEADERS
from test_v2_product_fit_ap_optical_managed_restart import _request
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401


def _serve_probe(operator, renderer, marker, first, case):
    from netconsole.application.rail_transit import (
        v2_persistent_heartbeat_desktop as heartbeat, v2_persistent_quick_ping_native as quick_ping,
    )
    from netconsole.backend.v2_persistent_catalog_child import serve_from_parent
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider, _bind_product_catalog_write_owner
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from test_v2_product_runtime_heartbeat import _Child, _STAMP

    spawned = 0

    class Probe:
        def __init__(self, host):
            self.host = host
            nonlocal spawned
            spawned += 1
            self.park = first and spawned == (2 if case == "stop" else 1)

        def records(self):
            for sequence in range(3):
                body = json.dumps({"resp": {"host": self.host, "seq": sequence, "size": 72, "rtt": 0.1}})
                yield body.encode() + b"\n", "2026-12-21T00:01:00.123+08:00", 100
                if self.park:
                    marker.touch()
                    Event().wait()
            summary = json.dumps({"summary": {"host": self.host, "xmt": 3, "rcv": 3, "loss": 0}})
            yield summary.encode() + b"\n", "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            pass

        def finish(self):
            return 0

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        body = {"resp": {"host": kwargs["target"], "seq": 1, "rtt": 4.25}}
        kwargs["persist_timed_output"](json.dumps(body).encode(), _STAMP, kwargs["timeout_ms"])
        return iter(())

    append = ProductRuntimeAdmission.append_resident_plan_event

    def pause_before_activation(runtime, action, **kwargs):
        if action == "ACTIVE":
            marker.touch()
            Event().wait()
        return append(runtime, action, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(quick_ping, "_spawn_desktop", lambda host, *_: Probe(host))
        patch.setattr(heartbeat, "run_fping_v5_json", fping)
        if first and case == "pending":
            patch.setattr(ProductRuntimeAdmission, "append_resident_plan_event", pause_before_activation)
        return serve_from_parent(
            sys.stdin, sys.stdout, fixed_operator_directory=operator, bundled_renderer_root=renderer,
            product_approval_provider=ProductCollectorApprovalProvider(catalog_write_owner_factory=_bind_product_catalog_write_owner),
        )


def _await(probe, *, timeout=10):
    deadline = monotonic() + timeout
    while not probe():
        assert monotonic() < deadline, "periodic probe did not reach the expected state"
        sleep(0.025)


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows writer identity")
@pytest.mark.parametrize("case", ["resume", "damaged", "stop", "pending"])
def test_fixed_product_recovers_periodic_quick_ping_writer(control_temp, case):  # noqa: F811
    from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection

    _acl(control_temp)
    operator = control_temp / "NetConsole-V2-Operator"
    business, renderer = control_temp / "business", control_temp / "renderer"
    business.mkdir()
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("<!doctype html><title>Synthetic</title>", encoding="utf-8")
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update(PYTHONPATH=os.pathsep.join((str(repo / "src"), str(repo / "tests"))),
               NETCONSOLE_RUNTIME_MODE="desktop-development", NETCONSOLE_ALLOW_PRODUCTION_WRITE="0")
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_COLLECTION_MODE"):
        env.pop(key, None)
    first_run = (
        "from pathlib import Path; import sys; "
        "from netconsole.backend import v2_product_quick_ping_prepare as profile, v2_product_first_run as first; "
        "profile._windows_operator_directory = lambda: Path(sys.argv[1]); "
        "first.token_hex = lambda n: 'a' * 32; raise SystemExit(first.main())"
    )
    steps = [{"command": "preview-first-empty", "display_name": "Synthetic", "data_parent": str(business)},
             {"command": "confirm-first-import", "preview_id": "a" * 32}]
    seeded = subprocess.run([sys.executable, "-B", "-c", first_run, str(operator)],
                            input="".join(json.dumps(step) + "\n" for step in steps),
                            env=env, capture_output=True, encoding="utf-8", timeout=20)
    assert seeded.returncode == 0, seeded.stdout + seeded.stderr
    control = read_fixed_catalog_selection(operator).location.directory
    site = business / "NetConsoleData-v2" / "1"
    marker = control_temp / "captured-first-probe"
    base = "/api/v2/integer"
    ground = base + "/unattended"
    headers = _HEADERS | {"Content-Type": "application/json", "Idempotency-Key": "5" * 32}
    mixed = case == "stop"

    @contextmanager
    def running(*, first):
        command = (
            "from pathlib import Path; import sys; "
            "from test_v2_product_periodic_probe_managed_restart import _serve_probe; "
            f"raise SystemExit(_serve_probe(*map(Path, sys.argv[1:]), {first!r}, {case!r}))"
        )
        events = Queue()
        stderr = control_temp / ("retired.log" if first else "successor.log")
        with stderr.open("w", encoding="utf-8") as log, subprocess.Popen(
            [sys.executable, "-B", "-c", command, str(operator), str(renderer), str(marker)], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
        ) as child:
            def pump():
                for line in child.stdout:
                    events.put(json.loads(line))
                events.put(None)

            reader = Thread(target=pump, daemon=True)
            reader.start()
            try:
                child.stdin.write(json.dumps({"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                                              "session_token": _HEADERS["x-netconsole-session"], "launch_id": "b" * 32}) + "\n")
                child.stdin.flush()
                event = events.get(timeout=25)
                assert event and event["event"] == "listening", (event, stderr.read_text(encoding="utf-8"))
                code, ready = _request(event, "GET", base + "/ready")
                assert code == 200 and ready["metadata_edit_enabled"] and not ready.get("launch_fallback_reason"), ready
                yield child, events, event
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
                reader.join(timeout=2)

    def query(event, method, path, body=None, *, launch_field="launch_id"):
        return _request(event, method, path, {"site_id": "1", launch_field: event["launch_id"]}, body, headers)

    def tasks():
        with closing(sqlite3.connect((site / "tasks.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("""SELECT t.task_id,c.session_id,t.state FROM tasks t JOIN collection_admissions c USING(task_id)
                                 WHERE c.operation='QUICK_PING' ORDER BY t.task_id""").fetchall()

    def original_history(task):
        with closing(sqlite3.connect((site / "history.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT * FROM collection_history_index WHERE task_id=?", (task,)).fetchall()

    def current_heartbeat():
        with closing(sqlite3.connect((site / "dynamic.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT * FROM heartbeat_current").fetchall()

    def events_on_disk():
        return [json.loads(path.read_bytes()) for path in sorted(control.glob("unattended-resident-plan-*.json"))]

    origin_task_id = None
    with running(first=True) as (child, _, first):
        code, device = query(first, "POST", base + "/catalog/devices", {
            "name": "synthetic MR", "kind": "mr", "org_id": None, "primary_address": "192.0.2.11", "backup_address": None,
        }, launch_field="requested_launch_id")
        assert code == 200, device
        with closing(sqlite3.connect((site / "static.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (device["device_id"],)).fetchone()
        target = {"device_id": str(device["device_id"]), "address_id": str(address)}
        assert query(first, "POST", base + "/runtime/local-source", target)[0] == 200
        plan = {"quick_ping_targets": [target], "heartbeat_targets": [target] if mixed else [],
                "mr_mesh_targets": [], "syslog": False, "period_seconds": 3 if mixed else 3600}
        assert query(first, "PUT", ground + "/plan", {"plan": plan, "expected_revision": None, "syslog_revision": None})[0] == 200
        start_payload = plan | {"syslog_revision": None}
        if case == "pending":
            with ThreadPoolExecutor(max_workers=1) as worker:
                started = worker.submit(query, first, "POST", ground + "/start", start_payload)
                _await(marker.is_file)
                assert not tasks()
                assert events_on_disk()[-1]["action"] == "START_PENDING"
                child.kill()
                assert child.wait(timeout=10) != 0
                with pytest.raises((RemoteDisconnected, ConnectionResetError)):
                    started.result(timeout=5)
        else:
            code, started = query(first, "POST", ground + "/start", start_payload)
            assert code == 202, started
            _await(marker.is_file)
            *prior_tasks, original = tasks()
            origin_task_id = original[0]
            assert original[2] == "DISPATCH_CLAIMED"
            assert events_on_disk()[-1]["action"] == "ACTIVE"
            if case == "stop":
                assert len(prior_tasks) == 1 and prior_tasks[0][2] == "COMPLETED"
                code, stopped = query(first, "POST", ground + "/stop")
                assert (code, stopped["state"]) == (202, "DRAIN_PENDING"), stopped
                assert events_on_disk()[-1]["action"] == "STOP_REQUESTED"
                current = current_heartbeat()
                assert len(current) == 1 and "REPLY" in current[0]
            child.kill()
            assert child.wait(timeout=10) != 0

    origin = first["launch_id"]
    closed = control / f"product-native-launch-{origin}-closed.proof"
    assert not closed.exists()
    folder = site / "raw" / "quick_ping" / f"task-{original[0]}-session-{original[1]}" if origin_task_id is not None else None
    if case == "damaged":
        (folder / "2.raw").write_bytes(b"interrupted write before the paired receipt")
    original_raw = {path: path.read_bytes() for path in folder.iterdir()} if folder is not None else {}
    with running(first=False) as (child, events, successor):
        assert successor["launch_id"] != origin
        assert (control / f"product-native-launch-{origin}-retired.json").is_file() and not closed.exists()
        if case == "damaged":
            code, status = query(successor, "GET", ground + "/status")
            assert code == 200 and status["cycle"]["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED", status
            assert status["cycle"]["rounds_started"] == 0 and not status["aggregate_start_available"], status
            assert events_on_disk()[-1]["launch_id"] == origin
            assert query(successor, "POST", ground + "/start", start_payload)[0] == 409
            assert tasks() == [original]
        elif case == "stop":
            code, stopped = query(successor, "POST", ground + "/stop")
            assert (code, stopped["state"]) == (200, "DRAINED"), stopped
            assert events_on_disk()[-1]["action"] == "REVOKED"
            assert tasks() == [*prior_tasks, (*original[:2], "CANCELLED")]
            assert current_heartbeat() == current
        elif case == "resume":
            _await(lambda: query(successor, "GET", ground + "/status")[1]["cycle"]["rounds_completed"] == 1)
            assert events_on_disk()[-1]["launch_id"] == successor["launch_id"]
            retired, fresh = tasks()
            assert retired == (*original[:2], "CANCELLED")
            assert fresh[0] != original[0] and fresh[1] != original[1] and fresh[2] == "COMPLETED"
        else:
            _await(lambda: query(successor, "GET", ground + "/status")[1]["cycle"]["rounds_completed"] == 1)
            fresh, = tasks()
            assert fresh[2] == "COMPLETED"
            assert [event["action"] for event in events_on_disk()] == ["START_PENDING", "RECOVERY_CLAIM", "ACTIVE"]
        if folder is not None:
            assert {path: path.read_bytes() for path in folder.iterdir()} == original_raw
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    if case == "pending":
        return
    retained = original_history(origin_task_id)
    assert len(retained) == (0 if case == "damaged" else 1)
    with running(first=False) as (child, events, second):
        assert second["launch_id"] != successor["launch_id"]
        if case == "resume":
            _await(lambda: query(second, "GET", ground + "/status")[1]["cycle"]["rounds_completed"] == 1)
            assert len(tasks()) == 3
        elif case == "damaged":
            code, status = query(second, "GET", ground + "/status")
            assert code == 200 and status["cycle"]["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED", status
            assert status["cycle"]["rounds_started"] == 0 and tasks() == [original]
        else:
            assert events_on_disk()[-1]["action"] == "REVOKED"
            assert tasks() == [*prior_tasks, (*original[:2], "CANCELLED")]
            assert current_heartbeat() == current
        assert original_history(origin_task_id) == retained
        assert {path: path.read_bytes() for path in folder.iterdir()} == original_raw
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}
