"""Exercise exact Syslog stop alongside independent probes in a Windows writer."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Queue
import socket
import sqlite3
import subprocess
import sys
from threading import Thread
from time import perf_counter

import pytest

from netconsole.backend.v2_product_runtime_syslog import syslog_listener_revision
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection
from test_v2_native_launch_lifecycle_child import _HEADERS
from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
from test_v2_product_fit_ap_optical_managed_restart import _park_until_exit, _request, _serve_fixed_trackside
from test_v2_product_periodic_probe_managed_restart import _await
from test_v2_product_quick_ping_native_control import _acl, control_temp, windows_control  # noqa: F401
from test_v2_product_runtime_syslog import _port
from test_v2_product_trackside_optical_parent_route import _SWITCH_ID, route_runtime  # noqa: F401


_API = "/api/v2/integer"
_GROUND = _API + "/unattended"
_HTTP_HEADERS = _HEADERS | {"Content-Type": "application/json", "Idempotency-Key": "5" * 32}
_LLDP = "SWITCH_LLDP"
_PORTS = "SWITCH_PORT_INVENTORY"
_PAYLOAD = b"<34>Dec 25 12:00:00 loopback switch-drain cross-source fixture"


def _serve(operator, renderer, resources, boundary):
    if boundary and boundary.startswith("mixed-exit-"):
        return _serve_mixed_exit(operator, renderer, resources, boundary)
    from netconsole.application.rail_transit import (
        v2_persistent_heartbeat_desktop as heartbeat,
        v2_persistent_quick_ping_native as quick_ping,
    )
    from netconsole.backend import v2_product_runtime_resident_plan as resident_plan
    from netconsole.backend import v2_product_runtime_syslog_history as syslog_history
    from netconsole.backend.v2_product_switch_cycle import SwitchCollectionCycle
    from test_v2_product_runtime_heartbeat import _Child, _STAMP

    gate = operator.parent

    class Probe:
        def __init__(self, host):
            self.host = host

        def records(self):
            for sequence in range(3):
                body = {"resp": {"host": self.host, "seq": sequence, "size": 72, "rtt": 0.1}}
                yield json.dumps(body).encode() + b"\n", f"2026-12-21T00:01:00.{100 + 200 * sequence}+08:00", 100
            body = {"summary": {"host": self.host, "xmt": 3, "rcv": 3, "loss": 0}}
            yield json.dumps(body).encode() + b"\n", "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            pass

        def finish(self):
            return 0

    def fping(**options):
        options["process_observer"](_Child())
        body = {"resp": {"host": options["target"], "seq": 1, "rtt": 4.25}}
        options["persist_timed_output"](json.dumps(body).encode(), _STAMP, options["timeout_ms"])
        (gate / "heartbeat-running").touch()
        if boundary in {"probe-pause-stage", "probe-pause-cold"}:
            return iter(())
        assert options["stop_event"].wait(30)
        return iter(())

    def wait_for_stop(dispatch):
        if dispatch.position == 2:
            (gate / "switch-boundary").touch(exist_ok=False)
            _await((gate / "release-switch").is_file, timeout=25)

    prepare = SwitchCollectionCycle._prepare
    dispatch = SwitchCollectionCycle._dispatch
    create_file = resident_plan._create_file
    rename_no_replace = resident_plan._rename_no_replace
    append = resident_plan.append_resident_plan_event

    def pause_before_first_round(*_args, **_kwargs):
        _park_until_exit(gate / "switch-boundary")

    def pause_before_bind_proof(*_args):
        _park_until_exit(gate / "before-bind-proof")

    def pause_before_activation(runtime, action, **kwargs):
        if action == "ACTIVE":
            _park_until_exit(gate / "before-activation")
        return append(runtime, action, **kwargs)

    def pause_before_revoke_stage(root, path, stack, forbidden):
        if path.name.startswith("unattended-resident-plan-"):
            _park_until_exit(gate / "before-revoke-stage")
        return create_file(root, path, stack, forbidden)

    def pause_before_revoke_publication(stage, final):
        if stage.name.startswith("unattended-resident-plan-"):
            if boundary != "before-bind-revoke-publication" or json.loads(stage.read_bytes())["action"] == "REVOKED":
                _park_until_exit(gate / boundary)
        return rename_no_replace(stage, final)

    def pause_before_retirement_publication(stage, final):
        if final.name.startswith("resident-switch-syslog-retired-") and final.suffix == ".proof":
            assert stage.is_file() and not final.exists()
            _park_until_exit(gate / "before-retirement-publication")
        return rename_no_replace(stage, final)

    def pause_probe_revocation(stage, final):
        if stage.name.startswith("unattended-resident-plan-") and json.loads(stage.read_bytes())["action"] == "REVOKED":
            _park_until_exit(gate / "probe-revocation-staged")
        return rename_no_replace(stage, final)

    def pause_before_admission(cycle, operation, device_id, address_id, expected_target, origin):
        if boundary == "no-admissions" or (boundary == "single-admission" and origin.position == 2):
            _park_until_exit(gate / "switch-boundary")
        wait_for_stop(origin)
        return prepare(cycle, operation, device_id, address_id, expected_target, origin)

    def pause_after_admission(cycle, attempt):
        wait_for_stop(attempt.dispatch)
        if boundary == "unfinished" and attempt.dispatch.position == 2:
            _park_until_exit(gate / "switch-dispatched")
        result = dispatch(cycle, attempt)
        if boundary == "during-drain" and attempt.dispatch.position == 2:
            _park_until_exit(gate / "switch-dispatched")
        return result

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(quick_ping, "_spawn_desktop", lambda host, *_: Probe(host))
        patch.setattr(heartbeat, "run_fping_v5_json", fping)
        if boundary == "probe-pause-stage":
            patch.setattr(resident_plan, "_rename_no_replace", pause_probe_revocation)
        elif boundary == "probe-pause-cold":
            pass
        elif boundary == "zero-rounds":
            patch.setattr(SwitchCollectionCycle, "run_round", pause_before_first_round)
        elif boundary == "before-revoke-stage":
            patch.setattr(resident_plan, "_create_file", pause_before_revoke_stage)
        elif boundary in {"before-revoke-publication", "before-bind-revoke-publication"}:
            patch.setattr(resident_plan, "_rename_no_replace", pause_before_revoke_publication)
        elif boundary == "before-retirement-publication":
            patch.setattr(resident_plan, "_rename_no_replace", pause_before_retirement_publication)
        elif boundary == "before-bind-proof":
            patch.setattr(syslog_history, "retain_syslog_bind_unavailable", pause_before_bind_proof)
        elif boundary == "before-activation":
            patch.setattr(resident_plan, "append_resident_plan_event", pause_before_activation)
        elif boundary in {"before-admission", "no-admissions", "single-admission"}:
            patch.setattr(SwitchCollectionCycle, "_prepare", pause_before_admission)
        elif boundary:
            patch.setattr(SwitchCollectionCycle, "_dispatch", pause_after_admission)
        first = boundary not in {None, "before-revoke-stage", "before-revoke-publication", "before-retirement-publication",
                                 "before-bind-revoke-publication", "probe-pause-cold"}
        return _serve_fixed_trackside(operator, renderer, resources, first=first, switch_kind=_LLDP)


@contextmanager
def _running(operator, renderer, env, resources, boundary, *, direct_writer=False):
    entry = (
        "from pathlib import Path; import sys; "
        "from test_v2_product_cross_source_managed_drain import _serve; "
        f"raise SystemExit(_serve(Path(sys.argv[1]), Path(sys.argv[2]), {resources!r}, {boundary!r}))"
    )
    events = Queue()
    stderr = operator.parent / (f"{boundary or 'cold'}.log")
    executable = sys.executable
    mixed_exit = boundary and boundary.startswith("mixed-exit-")
    if mixed_exit or direct_writer:
        from site import getsitepackages

        # The Windows venv launcher delegates to another Python process.
        # Start the interpreter directly so kill() names the Catalog writer.
        executable = sys._base_executable
        env = env | {"PYTHONPATH": os.pathsep.join((env["PYTHONPATH"], *getsitepackages()))}
    with stderr.open("w", encoding="utf-8") as log, subprocess.Popen(
        [executable, "-B", "-c", entry, str(operator), str(renderer)], env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
    ) as child:
        def pump():
            for line in child.stdout:
                events.put(json.loads(line))
            events.put(None)

        reader = Thread(target=pump, daemon=True)
        reader.start()
        outer_job = None
        try:
            if mixed_exit:
                from netconsole.services.job_center.windows_process_tree import windows_process_tree_factory

                outer_job = windows_process_tree_factory(child)
                (operator.parent / f"{boundary}-outer-job").touch(exist_ok=False)
            wire = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                    "session_token": _HEADERS["x-netconsole-session"], "launch_id": "b" * 32}
            child.stdin.write(json.dumps(wire) + "\n")
            child.stdin.flush()
            event = events.get(timeout=25)
            assert event and event["event"] == "listening", event
            yield child, events, event
        except Exception as exc:
            exc.add_note(stderr.read_text(encoding="utf-8"))
            raise
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            reader.join(timeout=2)
            if outer_job is not None:
                outer_job.close()


def _seed(control, source):
    _acl(control)
    operator, business, renderer = (control / name for name in ("NetConsole-V2-Operator", "business", "renderer"))
    business.mkdir()
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("<!doctype html><title>Synthetic</title>", encoding="utf-8")
    package = control / "source" / "snapshot.json"
    package.parent.mkdir()
    package.write_bytes(source._export_complete_static_snapshot())
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update(PYTHONPATH=os.pathsep.join(str(repo / part) for part in ("src", "tests")),
               NETCONSOLE_RUNTIME_MODE="desktop-development", NETCONSOLE_ALLOW_PRODUCTION_WRITE="0")
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_COLLECTION_MODE"):
        env.pop(key, None)
    first_run = (
        "from pathlib import Path; import sys; "
        "from netconsole.backend import v2_product_quick_ping_prepare as profile, v2_product_first_run as first; "
        "profile._windows_operator_directory = lambda: Path(sys.argv[1]); "
        "first.token_hex = lambda n: 'a' * 32; raise SystemExit(first.main())"
    )
    steps = [{"command": "preview-first-import", "package": str(package), "data_parent": str(business)},
             {"command": "confirm-first-import", "preview_id": "a" * 32}]
    child = subprocess.run([sys.executable, "-B", "-c", first_run, str(operator)],
                           input="".join(json.dumps(step) + "\n" for step in steps),
                           env=env, capture_output=True, encoding="utf-8", timeout=20)
    assert child.returncode == 0, child.stdout + child.stderr
    return operator, renderer, env, business / "NetConsoleData-v2" / str(source.site_id)


@windows_control
@pytest.mark.parametrize(("boundary", "missing_evidence"), [
    pytest.param("before-admission", None, id="before-admission"),
    pytest.param("after-admission", None, id="after-admission"),
    pytest.param("during-drain", None, id="during-drain"),
    pytest.param("during-drain", "syslog-marker", id="missing-syslog-marker"),
    pytest.param("during-drain", "syslog-facts", id="missing-syslog-facts"),
    pytest.param("during-drain", "switch-raw", id="damaged-switch-raw"),
    pytest.param("unfinished", None, id="unfinished"),
    pytest.param("zero-rounds", None, id="zero-rounds"),
    pytest.param("no-admissions", None, id="no-admissions"),
    pytest.param("during-drain", "multiple-segments", id="multiple-segments"),
    pytest.param("during-drain", "first-segment", id="damaged-first-segment"),
    pytest.param("during-drain", "revoke-interrupted", id="interrupted-before-revoke-stage"),
    pytest.param("during-drain", "revoke-stage-complete", id="interrupted-after-revoke-stage"),
    pytest.param("during-drain", "revoke-stage-duplicate", id="duplicate-revoke-stage"),
    pytest.param("during-drain", "revoke-stage-truncated", id="truncated-revoke-stage"),
    pytest.param("during-drain", "revoke-stage-writer", id="unproven-revoke-stage-writer"),
    pytest.param("during-drain", "revoke-stage-scope", id="wrong-revoke-stage-source"),
    pytest.param("during-drain", "revoke-stage-conflict", id="revoke-stage-final-conflict"),
    pytest.param("during-drain", "revoke-stage-no-close", id="revoke-stage-without-closed-cycle"),
    pytest.param("during-drain", "retirement-stage-complete", id="interrupted-before-retirement-publication"),
    pytest.param("during-drain", "retirement-stage-truncated", id="truncated-retirement-stage"),
    pytest.param("during-drain", "retirement-stage-no-archive", id="retirement-stage-without-syslog-facts"),
    pytest.param("during-drain", "retirement-stage-no-writer", id="retirement-stage-without-writer-proof"),
    pytest.param("during-drain", "retirement-stage-conflict", id="retirement-stage-with-final-conflict"),
    pytest.param("single-admission", None, id="single-admission"),
    pytest.param("single-admission", "dispatch-origin", id="missing-only-dispatch-origin"),
    pytest.param("unfinished", "dispatch-origin", id="missing-tail-dispatch-origin"),
    pytest.param("during-drain", "dispatch-token", id="changed-dispatch-token"),
    pytest.param("no-admissions", "legacy-members", id="legacy-unproven-empty-round"),
    pytest.param("single-admission", "legacy-members", id="legacy-unproven-short-round"),
    pytest.param("during-drain", "legacy-members", id="legacy-full-round"),
])
def test_exact_syslog_stop_preserves_switch_drain_and_independent_probes(
    control_temp, route_runtime, boundary, missing_evidence, record_property,  # noqa: F811
):
    source, _ = route_runtime
    site_id = str(source.site_id)
    with closing(source._open("static")) as db:
        switch_address, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (_SWITCH_ID,),
        ).fetchone()
    heartbeat_device = source.register_device("Loopback Heartbeat", kind="mr")
    heartbeat_address = source.register_management_address(heartbeat_device, "PRIMARY", "127.0.0.1")
    ping_device = source.register_device("Independent Quick Ping", kind="mr")
    ping_address = source.register_management_address(ping_device, "PRIMARY", "192.0.2.12")
    config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
    source.set_syslog_settings(bind_address=config.address, port=config.port, tcp_enabled=False, udp_enabled=True)
    operator, renderer, env, site = _seed(control_temp, source)
    control = read_fixed_catalog_selection(operator).location.directory
    switch = {"device_id": str(_SWITCH_ID), "address_id": str(switch_address)}
    heartbeat = {"device_id": str(heartbeat_device), "address_id": str(heartbeat_address)}
    quick_ping = {"device_id": str(ping_device), "address_id": str(ping_address)}
    resources = ((_SWITCH_ID, switch_address),)
    targets = [switch | {"operation": operation, "role": "PRIMARY", "address": "192.0.2.33"}
               for operation in (_LLDP, _PORTS)]
    plan = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [], "syslog": True,
            "period_seconds": 3600, "switch_targets": targets}
    revision = syslog_listener_revision(source.site_id, config)

    def query(event, method, path, body=None, *, params=None):
        return _request(event, method, path, {"site_id": site_id, "launch_id": event["launch_id"]} | (params or {}),
                        body, _HTTP_HEADERS)

    def rows(domain, sql, *args):
        with closing(sqlite3.connect((site / f"{domain}.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(sql, args).fetchall()

    def tasks(operation):
        return rows("tasks", """SELECT task_id,session_id,state FROM tasks JOIN collection_admissions USING(task_id)
                             WHERE operation=? ORDER BY task_id""", operation)

    def raw_files():
        return {path.relative_to(site): path.read_bytes() for path in (site / "raw").rglob("*") if path.is_file()}

    def persisted_evidence():
        return (
            raw_files(),
            rows("tasks", "SELECT * FROM tasks ORDER BY task_id"),
            rows("tasks", "SELECT * FROM sessions ORDER BY session_id"),
            rows("tasks", "SELECT * FROM collection_admissions ORDER BY task_id"),
            rows("history", "SELECT * FROM collection_history_index ORDER BY task_id"),
            rows("history", "SELECT * FROM syslog_facts ORDER BY session_id, raw_stream_id, sequence"),
            rows("dynamic", "SELECT * FROM switch_lldp_current ORDER BY device_id"),
            rows("dynamic", "SELECT * FROM switch_port_current ORDER BY device_id"),
        )

    def cycle_progress(launch_id, cycle_id):
        return rows("tasks", """SELECT rounds_started, rounds_completed, closed_at_ns FROM ground_switch_cycle_origins
                             WHERE launch_id=? AND cycle_id=?""", launch_id, cycle_id)

    def journal():
        return [json.loads(path.read_bytes()) for path in sorted(control.glob("unattended-resident-plan-*.json"))
                if ".stage-" not in path.name]

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    no_switch_members = boundary in {"zero-rounds", "no-admissions"}
    blocked_before_second = boundary == "single-admission"
    abrupt = no_switch_members or blocked_before_second or boundary in {"during-drain", "unfinished"}
    rounds_started = int(boundary != "zero-rounds")
    multi_segment = missing_evidence in {"multiple-segments", "first-segment"}
    staged_revoke = (missing_evidence or "").startswith("revoke-stage-")
    reject_stage = staged_revoke and missing_evidence != "revoke-stage-complete"
    staged_retirement = (missing_evidence or "").startswith("retirement-stage-")
    interrupted_revoke = staged_revoke or staged_retirement or missing_evidence == "revoke-interrupted"
    must_block = boundary == "unfinished" or missing_evidence in {
        "syslog-marker", "syslog-facts", "switch-raw", "first-segment", "dispatch-origin", "dispatch-token",
    } or (missing_evidence == "legacy-members" and (no_switch_members or blocked_before_second))
    payloads = tuple(_PAYLOAD + f" {n}".encode() for n in range(65)) if multi_segment else (_PAYLOAD,)
    with _running(operator, renderer, env, resources, boundary) as (child, events, first):
        code, saved = query(first, "PUT", _GROUND + "/plan", {"plan": plan, "expected_revision": None,
                                                            "syslog_revision": revision})
        assert code == 200, saved
        code, started = query(first, "POST", _GROUND + "/start", plan | {"syslog_revision": revision})
        assert code == 202, started
        _await((control_temp / "switch-boundary").is_file)
        original_lldp = tasks(_LLDP)
        assert [task[2] for task in original_lldp] == ([] if no_switch_members else ["COMPLETED"])
        admitted = tasks(_PORTS)
        assert [task[2] for task in admitted] == (
            [] if no_switch_members or boundary == "before-admission" or blocked_before_second else ["ADMITTED"]
        )
        assert query(first, "POST", _API + "/heartbeat/start", heartbeat)[0] == 202
        _await((control_temp / "heartbeat-running").is_file)

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for payload in payloads:
                sender.sendto(payload, (config.address, config.port))
        _await(lambda: query(first, "GET", _API + "/syslog/status")[1]["traffic"]["UDP"]["raw_confirmed_records"] == len(payloads))
        active = journal()[-1]
        cycle_id = active["switch_cycle_id"]
        run = str(active["switch_syslog_run_id"])
        code, stop = query(first, "POST", f"{_GROUND}/syslog-runs/{run}/stop", params={"session_id": run})
        assert code == 200 and stop["archive_confirmed"], stop
        assert tasks(_PORTS) == admitted
        assert query(first, "GET", _API + "/heartbeat/status")[1]["state"] == "RUNNING"
        code, ping = query(first, "POST", _API + "/quick-ping/start", quick_ping)
        assert code == 200 and ping["facts"] == 3, ping
        assert query(first, "GET", _API + "/heartbeat/status")[1]["state"] == "RUNNING"
        assert query(first, "POST", _API + "/heartbeat/stop")[0] == 200
        (control_temp / "release-switch").touch()
        if abrupt and not no_switch_members and not blocked_before_second:
            _await((control_temp / "switch-dispatched").is_file)
            assert query(first, "GET", _GROUND + "/status")[1]["cycle"]["active"]
        elif not abrupt:
            _await(lambda: not query(first, "GET", _GROUND + "/status")[1]["cycle"]["active"])
        final_ports = admitted if boundary == "unfinished" else [(*row[:2], "COMPLETED") for row in admitted]
        assert tasks(_PORTS) == final_ports
        if abrupt:
            child.kill()
            assert child.wait(timeout=10) != 0
        else:
            _await(lambda: query(first, "POST", _GROUND + "/cycle/stop",
                                 {"generation": started["cycle"]["generation"]})[0] == 200)
            close(child, events)

    assert_synthetic_syslog_raw_hashes(site, payloads)
    syslog_run = site / "raw" / "syslog" / f"run-{run}-session-{run}-stream-{run}"
    close_marker = syslog_run / "run.closed"
    if multi_segment:
        segment_count = int(json.loads(close_marker.read_bytes())["segments"])
        assert segment_count >= 2
        record_property("syslog_segment_count", segment_count)
    if missing_evidence == "syslog-marker":
        close_marker.unlink()
    elif missing_evidence == "first-segment":
        (syslog_run / "1.raw").unlink()
    elif missing_evidence == "syslog-facts":
        with closing(sqlite3.connect(site / "history.sqlite3")) as db, db:
            assert db.execute("DELETE FROM syslog_facts WHERE run_id=?", (int(run),)).rowcount == 1
    elif missing_evidence == "switch-raw":
        raw_path = site / "raw" / "switch_port_inventory" / f"session-{final_ports[0][1]}" / "1.raw"
        raw_path.write_bytes(b"damaged synthetic switch evidence")
    elif missing_evidence == "dispatch-origin":
        task_id, session_id, _ = (original_lldp if blocked_before_second else final_ports)[0]
        with closing(sqlite3.connect(site / "tasks.sqlite3")) as db, db:
            assert db.execute(
                "DELETE FROM ground_switch_dispatch_origins WHERE task_id=? AND session_id=?",
                (task_id, session_id),
            ).rowcount == 1
            assert db.execute(
                """SELECT a.task_id,s.session_id FROM collection_admissions a
                   JOIN tasks t ON t.task_id=a.task_id
                   JOIN sessions s ON s.session_id=a.session_id AND s.task_id=t.task_id
                   WHERE t.task_id=? AND s.session_id=?""",
                (task_id, session_id),
            ).fetchone() == (task_id, session_id)
    elif missing_evidence == "dispatch-token":
        with closing(sqlite3.connect(site / "tasks.sqlite3")) as db, db:
            assert db.execute(
                "UPDATE ground_switch_dispatch_origins SET dispatch_id=? WHERE task_id=? AND dispatch_id<>?",
                ("f" * 32, final_ports[0][0], "f" * 32),
            ).rowcount == 1
    elif missing_evidence == "legacy-members":
        with closing(sqlite3.connect(site / "tasks.sqlite3")) as db, db:
            db.execute("DROP TABLE ground_switch_round_members")
    original_evidence = persisted_evidence()
    if abrupt:
        assert cycle_progress(first["launch_id"], cycle_id) == [(rounds_started, 0, None)]
        assert [event["action"] for event in journal()] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED"]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        listener.bind((config.address, config.port))

    def assert_revoked(stop_result):
        stop_code, stop = stop_result
        assert (stop_code, stop["state"]) == (200, "DRAINED"), stop
        (started, completed, closed_at), = cycle_progress(first["launch_id"], cycle_id)
        assert (started, completed) == (rounds_started, 0) and closed_at is not None
        assert [event["action"] for event in journal()] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED", "REVOKED"]

    cold_mode = "before-revoke-stage" if interrupted_revoke else None
    if staged_revoke:
        cold_mode = "before-revoke-publication"
    if staged_retirement:
        cold_mode = "before-retirement-publication"
    with _running(operator, renderer, env, resources, cold_mode) as (child, events, cold):
        assert cold["launch_id"] != first["launch_id"]
        code, ready = query(cold, "GET", _API + "/ready")
        assert code == 200 and ready["metadata_edit_enabled"] and not ready.get("launch_fallback_reason"), ready
        assert ready["collection_finite_budget"]["dispatched_slots"] == 0
        assert persisted_evidence() == original_evidence
        if abrupt:
            assert (control / f"product-native-launch-{first['launch_id']}-retired.json").is_file()
            assert not (control / f"product-native-launch-{first['launch_id']}-closed.proof").exists()
            if interrupted_revoke:
                failures = Queue()

                def request_stop():
                    try:
                        failures.put(query(cold, "POST", _GROUND + "/stop"))
                    except ConnectionError as exc:
                        failures.put(exc)

                stop_thread = Thread(target=request_stop, daemon=True)
                stop_thread.start()
                _await((control_temp / cold_mode).is_file)
                child.kill()
                assert child.wait(timeout=10) != 0
                stop_thread.join(timeout=5)
                assert isinstance(failures.get(timeout=1), ConnectionError)
                (started, completed, closed_at), = cycle_progress(first["launch_id"], cycle_id)
                assert (started, completed) == (1, 0)
                assert (closed_at is None) == staged_retirement
                assert [event["action"] for event in journal()] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED"]
                if staged_revoke:
                    stage_path, = control.glob("unattended-resident-plan-*.stage-*.json")
                    stage_identity = stage_path.stat()
                    staged_bytes = stage_path.read_bytes()
                    staged_event = json.loads(staged_bytes)
                    assert (staged_event["action"], staged_event["launch_id"]) == ("REVOKED", cold["launch_id"])
                    final_path = control / f"unattended-resident-plan-{site_id}-{staged_event['sequence']:020d}.json"
            elif must_block:
                stop_code, stop = query(cold, "POST", _GROUND + "/stop")
                assert (stop_code, stop["state"]) == (202, "DRAIN_PENDING"), stop
                assert cycle_progress(first["launch_id"], cycle_id) == [(rounds_started, 0, None)]
                assert [event["action"] for event in journal()] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED"]
            else:
                request_start = perf_counter()
                stop_result = query(cold, "POST", _GROUND + "/stop")
                if multi_segment:
                    record_property("cold_stop_http_ms", round((perf_counter() - request_start) * 1000, 1))
                assert_revoked(stop_result)
        assert persisted_evidence() == original_evidence
        if not interrupted_revoke:
            close(child, events)
    first_recovery_journal, first_recovery_cycle = journal(), cycle_progress(first["launch_id"], cycle_id)
    if staged_retirement:
        interrupted_launch_id = cold["launch_id"]
        stage_path, = control.glob("resident-switch-syslog-retired-*.stage-*")
        proof_path = stage_path.with_suffix(".proof")
        assert not proof_path.exists()
        stage_identity = stage_path.stat()
        stage_bytes = stage_path.read_bytes()
        proof = json.loads(stage_bytes)
        stop_bytes = json.dumps(first_recovery_journal[-1], sort_keys=True, separators=(",", ":"),
                                ensure_ascii=False).encode()
        assert (proof["owner_launch_id"], proof["stop_sha256"]) == (first["launch_id"], sha256(stop_bytes).hexdigest())
        assert all(proof[key] == active[key] for key in ("site_id", "source_id", "generation_id"))
        if missing_evidence == "retirement-stage-truncated":
            stage_path.write_bytes(stage_bytes[:len(stage_bytes) // 2])
        elif missing_evidence == "retirement-stage-no-archive":
            with closing(sqlite3.connect(site / "history.sqlite3")) as db, db:
                assert db.execute("DELETE FROM syslog_facts WHERE run_id=?", (int(run),)).rowcount == 1
        elif missing_evidence == "retirement-stage-no-writer":
            (control / f"product-native-launch-{first['launch_id']}-writer.proof").unlink()
        elif missing_evidence == "retirement-stage-conflict":
            proof_path.write_bytes(stage_bytes)
        expected_stage_bytes = stage_path.read_bytes()
        expected_proof_bytes = proof_path.read_bytes() if proof_path.exists() else None
        expected_evidence = persisted_evidence()
        expected_journal, expected_cycle = first_recovery_journal, first_recovery_cycle
        for attempt in range(2):
            with _running(operator, renderer, env, resources, None) as (child, events, successor):
                assert (control / f"product-native-launch-{interrupted_launch_id}-retired.json").is_file()
                code, ready = query(successor, "GET", _API + "/ready")
                assert code == 200 and ready["metadata_edit_enabled"] and not ready.get("launch_fallback_reason"), ready
                assert ready["collection_finite_budget"]["dispatched_slots"] == 0
                assert journal() == expected_journal
                assert cycle_progress(first["launch_id"], cycle_id) == expected_cycle
                if missing_evidence == "retirement-stage-complete":
                    assert not stage_path.exists() and proof_path.read_bytes() == stage_bytes
                    final_identity = proof_path.stat()
                    assert (final_identity.st_dev, final_identity.st_ino) == (stage_identity.st_dev, stage_identity.st_ino)
                    assert_revoked(query(successor, "POST", _GROUND + "/stop"))
                    if attempt == 0:
                        expected_journal, expected_cycle = journal(), cycle_progress(first["launch_id"], cycle_id)
                else:
                    code, stop = query(successor, "POST", _GROUND + "/stop")
                    assert (code, stop["state"]) == (202, "DRAIN_PENDING"), stop
                    assert stage_path.read_bytes() == expected_stage_bytes
                    actual_proof_bytes = proof_path.read_bytes() if proof_path.exists() else None
                    assert actual_proof_bytes == expected_proof_bytes
                assert journal() == expected_journal
                assert cycle_progress(first["launch_id"], cycle_id) == expected_cycle
                assert persisted_evidence() == expected_evidence
                close(child, events)
        return

    if interrupted_revoke:
        interrupted_launch_id = cold["launch_id"]
        proof_path, = control.glob("resident-switch-syslog-retired-*.proof")
        proof_bytes = proof_path.read_bytes()
        proof = json.loads(proof_bytes)
        stop_record = first_recovery_journal[-1]
        stop_bytes = json.dumps(stop_record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        assert (proof["owner_launch_id"], proof["stop_sha256"]) == (first["launch_id"], sha256(stop_bytes).hexdigest())
        assert all(proof[key] == active[key] for key in ("site_id", "source_id", "generation_id"))

    if reject_stage:
        if missing_evidence == "revoke-stage-duplicate":
            duplicate = stage_path.with_name(f"{stage_path.name.split('.stage-')[0]}.stage-{'0' * 24}.json")
            assert duplicate != stage_path
            duplicate.write_bytes(staged_bytes)
        elif missing_evidence == "revoke-stage-truncated":
            stage_path.write_bytes(staged_bytes[:len(staged_bytes) // 2])
        elif missing_evidence in {"revoke-stage-writer", "revoke-stage-scope"}:
            changes = {"launch_id": "f" * 32} if missing_evidence == "revoke-stage-writer" else {
                "source_id": staged_event["source_id"] + 1,
            }
            stage_path.write_text(json.dumps(staged_event | changes, sort_keys=True, separators=(",", ":"),
                                             ensure_ascii=False), encoding="utf-8")
        elif missing_evidence == "revoke-stage-conflict":
            final_path.write_bytes(staged_bytes)
        elif missing_evidence == "revoke-stage-no-close":
            with closing(sqlite3.connect(site / "tasks.sqlite3")) as db, db:
                assert db.execute(
                    "UPDATE ground_switch_cycle_origins SET closed_at_ns=NULL WHERE launch_id=? AND cycle_id=?",
                    (first["launch_id"], cycle_id),
                ).rowcount == 1
        expected_database_evidence = persisted_evidence()
        expected_control_files = {path: path.read_bytes() for path in control.glob("unattended-resident-plan-*.json")}
        first_recovery_cycle = cycle_progress(first["launch_id"], cycle_id)
        for _ in range(2):
            with _running(operator, renderer, env, resources, None) as (child, events, cold):
                code, stop = query(cold, "POST", _GROUND + "/stop")
                assert (code, stop["state"]) == (202, "DRAIN_PENDING"), stop
                control_files = {path: path.read_bytes() for path in control.glob("unattended-resident-plan-*.json")}
                assert control_files == expected_control_files
                assert proof_path.read_bytes() == proof_bytes
                assert persisted_evidence() == expected_database_evidence
                assert cycle_progress(first["launch_id"], cycle_id) == first_recovery_cycle
                close(child, events)
        return

    with _running(operator, renderer, env, resources, None) as (child, events, cold):
        if interrupted_revoke:
            assert (control / f"product-native-launch-{interrupted_launch_id}-retired.json").is_file()
            assert not (control / f"product-native-launch-{interrupted_launch_id}-closed.proof").exists()
            assert_revoked(query(cold, "POST", _GROUND + "/stop"))
            assert journal()[:-1] == first_recovery_journal
            assert proof_path.read_bytes() == proof_bytes
            if staged_revoke:
                assert not stage_path.exists()
                assert final_path.read_bytes() == staged_bytes
                final_identity = final_path.stat()
                assert (final_identity.st_dev, final_identity.st_ino) == (stage_identity.st_dev, stage_identity.st_ino)
        else:
            assert journal() == first_recovery_journal
        assert persisted_evidence() == original_evidence
        assert cycle_progress(first["launch_id"], cycle_id) == first_recovery_cycle
        close(child, events)

    if interrupted_revoke:
        revoked_journal = journal()
        with _running(operator, renderer, env, resources, None) as (child, events, cold):
            assert_revoked(query(cold, "POST", _GROUND + "/stop"))
            assert journal() == revoked_journal
            assert cycle_progress(first["launch_id"], cycle_id) == first_recovery_cycle
            assert persisted_evidence() == original_evidence
            close(child, events)


@windows_control
def test_pause_pending_survives_forced_writer_exit_without_redispatch(control_temp, route_runtime):  # noqa: F811
    source, _ = route_runtime
    site_id = str(source.site_id)
    with closing(source._open("static")) as db:
        switch_address, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (_SWITCH_ID,),
        ).fetchone()
    config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
    source.set_syslog_settings(bind_address=config.address, port=config.port, tcp_enabled=False, udp_enabled=True)
    operator, renderer, env, site = _seed(control_temp, source)
    control = read_fixed_catalog_selection(operator).location.directory
    resources = ((_SWITCH_ID, switch_address),)
    switch = {"device_id": str(_SWITCH_ID), "address_id": str(switch_address)}
    plan = {
        "quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [], "syslog": True,
        "period_seconds": 3600,
        "switch_targets": [switch | {"operation": operation, "role": "PRIMARY", "address": "192.0.2.33"}
                          for operation in (_LLDP, _PORTS)],
    }
    revision = syslog_listener_revision(source.site_id, config)

    def query(event, method, path, body=None):
        return _request(event, method, path, {"site_id": site_id, "launch_id": event["launch_id"]}, body,
                        _HTTP_HEADERS)

    def rows(domain, sql, *args):
        with closing(sqlite3.connect((site / f"{domain}.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(sql, args).fetchall()

    def evidence():
        raw = {path.relative_to(site): path.read_bytes() for path in (site / "raw").rglob("*") if path.is_file()}
        return (
            raw,
            rows("tasks", "SELECT * FROM tasks ORDER BY task_id"),
            rows("tasks", "SELECT * FROM sessions ORDER BY session_id"),
            rows("tasks", "SELECT * FROM collection_admissions ORDER BY task_id"),
            rows("history", "SELECT * FROM collection_history_index ORDER BY task_id"),
            rows("history", "SELECT * FROM syslog_facts ORDER BY session_id, raw_stream_id, sequence"),
            rows("history", "SELECT * FROM switch_port_facts ORDER BY task_id"),
            rows("dynamic", "SELECT * FROM switch_lldp_current ORDER BY device_id"),
            rows("dynamic", "SELECT * FROM switch_port_current ORDER BY device_id"),
        )

    def journal():
        return [json.loads(path.read_bytes()) for path in sorted(control.glob("unattended-resident-plan-*.json"))
                if ".stage-" not in path.name]

    def cycle_progress(launch_id, cycle_id):
        return rows("tasks", """SELECT rounds_started, rounds_completed, closed_at_ns FROM ground_switch_cycle_origins
                             WHERE launch_id=? AND cycle_id=?""", launch_id, cycle_id)

    with _running(operator, renderer, env, resources, "during-drain", direct_writer=True) as (child, _events, first):
        code, saved = query(first, "PUT", _GROUND + "/plan", {
            "plan": plan, "expected_revision": None, "syslog_revision": revision,
        })
        assert code == 200, saved
        code, started = query(first, "POST", _GROUND + "/start", plan | {"syslog_revision": revision})
        assert code == 202, started
        _await((control_temp / "switch-boundary").is_file)
        cycle_id = journal()[-1]["switch_cycle_id"]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(_PAYLOAD, (config.address, config.port))
        _await(lambda: query(first, "GET", _API + "/syslog/status")[1]["traffic"]["UDP"]["raw_confirmed_records"] == 1)
        (control_temp / "release-switch").touch()
        _await((control_temp / "switch-dispatched").is_file)
        plan_view = query(first, "GET", _GROUND + "/plan")[1]
        pause_body = {
            "expected_revision": plan_view["revision"],
            "action_token": plan_view["management"]["action_token"],
        }
        code, paused = query(first, "POST", _GROUND + "/plan/pause", pause_body)
        assert code == 202, paused
        assert paused["management"]["state"] == "PAUSE_PENDING", paused
        stop_record = journal()[-1]
        assert (stop_record["action"], stop_record["stop_reason"]) == ("STOP_REQUESTED", "PAUSE")
        original_journal = journal()
        original_evidence = evidence()
        members = rows("tasks", """SELECT o.operation, o.task_id, o.session_id
                         FROM ground_switch_dispatch_origins o
                         JOIN tasks t ON t.task_id=o.task_id
                         JOIN sessions s ON s.session_id=o.session_id AND s.task_id=t.task_id
                         JOIN collection_admissions a ON a.task_id=t.task_id AND a.session_id=s.session_id
                         WHERE o.launch_id=? AND o.cycle_id=? AND o.round_number=1 ORDER BY o.position""",
                       first["launch_id"], cycle_id)
        assert [operation for operation, _, _ in members] == [_LLDP, _PORTS]
        for operation, task_id, session_id in members:
            domain = {_LLDP: "switch_lldp", _PORTS: "switch_port_inventory"}[operation]
            locator = f"{domain}/session-{session_id}/1.raw"
            assert rows("history", """SELECT raw_locator FROM collection_history_index
                                     WHERE task_id=? AND session_id=? AND operation=?""",
                        task_id, session_id, operation) == [(locator,)]
            assert original_evidence[0][Path("raw") / locator]
        original_progress = cycle_progress(first["launch_id"], cycle_id)
        assert original_progress == [(1, 0, None)]
        child.kill()
        assert child.wait(timeout=10) != 0

    with _running(operator, renderer, env, resources, None, direct_writer=True) as (successor, events, cold):
        assert cold["launch_id"] != first["launch_id"]
        code, ready = query(cold, "GET", _API + "/ready")
        assert code == 200 and ready["metadata_edit_enabled"] and not ready.get("launch_fallback_reason"), ready
        assert ready["collection_finite_budget"]["dispatched_slots"] == 0
        code, view = query(cold, "GET", _GROUND + "/plan")
        assert code == 200 and view["management"]["state"] == "PAUSED", view
        assert view["revision"] == plan_view["revision"]
        assert view["management"]["can_resume"] is True
        recovered_journal = journal()
        assert recovered_journal[:-1] == original_journal
        revoked = recovered_journal[-1]
        assert (revoked["action"], revoked["stop_reason"], revoked["launch_id"]) == (
            "REVOKED", "PAUSE", cold["launch_id"],
        )
        assert evidence() == original_evidence
        (rounds_started, rounds_completed, closed_at), = cycle_progress(first["launch_id"], cycle_id)
        assert (rounds_started, rounds_completed) == original_progress[0][:2] and closed_at is not None
        assert query(cold, "GET", _GROUND + "/status")[1]["cycle"]["active"] is False
        successor.stdin.close()
        assert successor.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}


@windows_control
@pytest.mark.parametrize("boundary", [
    "forced-exit", "explicit-stop", "interrupted-revocation", "before-bind-proof",
    "before-activation", "changed-proof", "unexpected-raw",
])
def test_failed_syslog_bind_resolves_only_exact_unadmitted_start(control_temp, route_runtime, boundary):  # noqa: F811
    source, _ = route_runtime
    site_id = str(source.site_id)
    with closing(source._open("static")) as db:
        switch_address, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (_SWITCH_ID,),
        ).fetchone()
    partial = boundary == "before-activation"
    unresolved = partial or boundary in {"before-bind-proof", "changed-proof", "unexpected-raw"}

    def call(event, method, path, body=None):
        return _request(event, method, path, {"site_id": site_id, "launch_id": event["launch_id"]}, body, _HTTP_HEADERS)

    def journal():
        return [json.loads(path.read_bytes())["action"] for path in sorted(control.glob("unattended-resident-plan-*.json"))
                if ".stage-" not in path.name]

    def evidence():
        raw = {path.relative_to(site): path.read_bytes() for path in (site / "raw").rglob("*") if path.is_file()}
        rows = {}
        for domain, tables in (("tasks", ("tasks", "sessions", "collection_admissions")),
                               ("history", ("collection_history_index", "syslog_facts"))):
            with closing(sqlite3.connect((site / f"{domain}.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
                for table in tables:
                    rows[table] = db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
        return raw, rows

    def interrupt(event, method, path, marker, body=None):
        responses = Queue()

        def request():
            try:
                responses.put(call(event, method, path, body))
            except ConnectionError as exc:
                responses.put(exc)

        thread = Thread(target=request, daemon=True)
        thread.start()
        _await((control_temp / marker).is_file)
        return thread, responses

    def kill(child, request=None):
        child.kill()
        assert child.wait(timeout=10) != 0
        if request is not None:
            thread, responses = request
            thread.join(timeout=5)
            assert isinstance(responses.get(timeout=1), ConnectionError)

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as occupied:
        occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        occupied.bind(("127.0.0.1", 0))
        config = SyslogListenerConfig("127.0.0.1", occupied.getsockname()[1], partial, True)
        source.set_syslog_settings(bind_address=config.address, port=config.port, tcp_enabled=partial, udp_enabled=True)
        operator, renderer, env, site = _seed(control_temp, source)
        control = read_fixed_catalog_selection(operator).location.directory
        resources = ((_SWITCH_ID, switch_address),)
        switch = {"device_id": str(_SWITCH_ID), "address_id": str(switch_address),
                  "role": "PRIMARY", "address": "192.0.2.33"}
        plan = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [], "syslog": True,
                "period_seconds": 3600, "switch_targets": [switch | {"operation": operation}
                for operation in (_LLDP, _PORTS)]}
        revision = {"syslog_revision": syslog_listener_revision(source.site_id, config)}
        first_boundary = boundary if boundary in {"before-bind-proof", "before-activation"} else "during-drain"
        with _running(operator, renderer, env, resources, first_boundary) as (child, _, first):
            assert call(first, "PUT", _GROUND + "/plan", {"plan": plan, "expected_revision": None} | revision)[0] == 200
            start = plan | revision
            if first_boundary == boundary:
                request = interrupt(first, "POST", _GROUND + "/start", boundary, start)
                assert not list(control.glob("*bind-unavailable.proof"))
                if partial:
                    with socket.create_connection((config.address, config.port), timeout=2) as sender:
                        sender.sendall(_PAYLOAD + b"\n")
                    _await(lambda: bool(list((site / "raw" / "syslog").rglob("*.raw"))))
            else:
                request = None
                code, started = call(first, "POST", _GROUND + "/start", start)
                assert code == 202 and {"owner": "syslog", "status": "UNCONFIRMED"} in started["start_results"], started
                _await(lambda: call(first, "GET", _GROUND + "/status")[1]["cycle"]["state"] == "FAILED")
                proof, = control.glob("*bind-unavailable.proof")
            assert journal() == ["START_PENDING"]
            if not partial:
                raw, rows = evidence()
                assert not raw and not any(rows.values())
            if boundary == "explicit-stop":
                code, listener = call(first, "GET", _API + "/syslog/status")
                assert code == 200 and listener["resources_released"] and listener["udp_address"] is None, listener
                for _ in range(2):
                    code, stopped = call(first, "POST", _GROUND + "/stop")
                    assert (code, stopped["state"]) == (503, "DRAIN_FAILED"), stopped
                    assert stopped["owners"]["syslog"]["drain"] == "FINALIZATION_FAILED"
                occupied.close()
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as available:
                    available.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    available.bind((config.address, config.port))
            kill(child, request)

    if boundary == "changed-proof":
        changed = json.loads(proof.read_bytes()) | {"run_directory_id": "f" * 32}
        proof.write_text(json.dumps(changed, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    elif boundary == "unexpected-raw":
        run, = (site / "raw" / "syslog").iterdir()
        (run / "1.raw").write_bytes(_PAYLOAD)

    if boundary == "interrupted-revocation":
        with _running(operator, renderer, env, resources, "before-bind-revoke-publication") as (child, _, cold):
            request = interrupt(cold, "POST", _GROUND + "/stop", "before-bind-revoke-publication")
            stage, = control.glob("unattended-resident-plan-*.stage-*.json")
            staged_bytes = stage.read_bytes()
            assert json.loads(staged_bytes)["action"] == "REVOKED"
            kill(child, request)

    expected = (202, "DRAIN_PENDING") if unresolved else (200, "DRAINED")
    original = evidence()
    for _ in range(2):
        with _running(operator, renderer, env, resources, None) as (child, events, cold):
            assert cold["launch_id"] != first["launch_id"]
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as available:
                available.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                available.bind((config.address, config.port))
            if partial:
                original = evidence()
                assert original[0]
            for _ in range(2):
                code, stopped = call(cold, "POST", _GROUND + "/stop")
                assert (code, stopped["state"]) == expected, stopped
            assert journal() == ["START_PENDING", "STOP_REQUESTED"] + ([] if unresolved else ["REVOKED"])
            assert evidence() == original
            close(child, events)
    if boundary == "interrupted-revocation":
        assert not stage.exists()
        assert any(path.read_bytes() == staged_bytes for path in control.glob("unattended-resident-plan-*.json"))

    if boundary == "forced-exit":
        old_run, = (site / "raw" / "syslog").iterdir()
        with _running(operator, renderer, env, resources, None) as (child, events, cold):
            code, started = call(cold, "POST", _GROUND + "/start", plan | revision)
            assert code == 202 and {"owner": "syslog", "status": "ACCEPTED"} in started["start_results"], started
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.sendto(_PAYLOAD, (config.address, config.port))
            _await(lambda: call(cold, "GET", _API + "/syslog/status")[1]["traffic"]["UDP"]["raw_confirmed_records"] == 1)
            _await(lambda: call(cold, "POST", _GROUND + "/stop")[0] == 200)
            close(child, events)
        assert not list(old_run.iterdir())
        assert_synthetic_syslog_raw_hashes(site, (_PAYLOAD,))


def test_product_writer_refuses_to_serve_when_process_job_setup_fails(monkeypatch, capsys):
    from io import StringIO

    from netconsole.backend import v2_persistent_product_child as product

    def deny_assignment():
        raise OSError(5, "Access is denied")

    monkeypatch.setattr(product, "bind_windows_process_lifetime", deny_assignment)
    monkeypatch.setattr(product, "serve_catalog_from_parent", lambda *_args: pytest.fail("Catalog started"))
    output = StringIO()
    assert product.serve_from_parent(StringIO(), output) == 1
    assert json.loads(output.getvalue()) == {"event": "startup-blocked"}
    assert "(5): Access is denied" in capsys.readouterr().err


def _serve_mixed_exit(operator, renderer, resources, boundary):
    import ctypes
    from ctypes import wintypes
    from threading import Event

    import netmiko

    from netconsole.application.rail_transit import v2_persistent_quick_ping_native as quick_ping
    from netconsole.backend import v2_product_runtime_admission as admission
    from netconsole.backend import v2_product_ssh_credentials as ssh
    from netconsole.backend.v2_persistent_product_child import serve_from_parent
    from netconsole.backend.v2_product_host_approval import (
        ProductCollectorApprovalProvider, _bind_product_catalog_write_owner,
    )
    from netconsole.core.ping import fping_v5_runner
    from netconsole.services.ground_unattended.quick_ping_ownership import process_identity
    from netconsole.services.job_center import windows_process_tree

    gate = operator.parent
    connect = socket.create_connection
    bundled = quick_ping._tool_directory() / "fping.exe"
    populate = admission.ProductRuntimeAdmission.__init__

    def seed(runtime, *args, **kwargs):
        populate(runtime, *args, **kwargs)
        if boundary == "mixed-exit-first":
            switch, heartbeat = resources
            runtime.register_local_source(*heartbeat)
            ssh.ProductSshCredentialStore(runtime).save(*switch, ssh.SshConfiguration(22, "fixture", "synthetic"))

    def dial(address, *, timeout):
        assert address == ("192.0.2.33", 22), address
        return connect(("127.0.0.1", int((gate / "ssh-port").read_text())), timeout=timeout)

    class SshFixture:
        RETURN = "\n"
        protocol = "ssh"

        def __init__(self, *, host, sock, **_kwargs):
            self.host = host
            self.sock = sock

        def establish_connection(self):
            assert self.sock.fileno() >= 0

        def write_channel(self, _):
            pass

        def session_preparation(self):
            pass

        def clear_buffer(self, *, backoff):
            assert not backoff

        def disconnect(self):
            assert self.sock.fileno() == -1

        def send_command_timing(self, command, **_kwargs):
            (gate / f"{boundary}-command").write_text(command, encoding="utf-8")
            assert Event().wait(20), "fixture did not kill an active SSH owner"

    class ObserveFping:
        def __getattr__(self, name):
            return getattr(subprocess, name)

        @staticmethod
        def Popen(argv, **kwargs):
            assert Path(argv[0]) == bundled and argv[-1] == "127.0.0.1", argv
            assert kwargs["cwd"] == bundled.parent and not kwargs.get("shell"), kwargs
            child = subprocess.Popen(argv, **kwargs)
            stamp = process_identity(child.pid)
            assert stamp.isdecimal(), stamp
            inner_job = getattr(windows_process_tree, "_process_lifetime_job", None)
            linked = wintypes.BOOL()
            flags = wintypes.DWORD()
            if inner_job is not None:
                kernel = inner_job._kernel32
                kernel.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
                kernel.IsProcessInJob.restype = wintypes.BOOL
                kernel.GetHandleInformation.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
                kernel.GetHandleInformation.restype = wintypes.BOOL
                assert kernel.IsProcessInJob(child._handle, inner_job._handle, ctypes.byref(linked))
                assert kernel.GetHandleInformation(inner_job._handle, ctypes.byref(flags))
            event = {"pid": child.pid, "stamp": stamp, "parent": os.getpid(),
                     "inner_job_member": bool(linked.value), "job_handle_inheritable": bool(flags.value & 1)}
            target = gate / f"{boundary}-fping.json"
            stage = target.with_suffix(".tmp")
            stage.write_text(json.dumps(event), encoding="utf-8")
            stage.replace(target)
            if boundary == "mixed-exit-successor":
                assert Event().wait(20), "fixture did not kill writer before Popen returned"
            return child

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(admission.ProductRuntimeAdmission, "__init__", seed)
        patch.setattr(socket, "create_connection", dial)
        patch.setattr(netmiko, "ConnectHandler", SshFixture)
        patch.setattr(fping_v5_runner, "subprocess", ObserveFping())
        _await((gate / f"{boundary}-outer-job").is_file)
        return serve_from_parent(
            sys.stdin, sys.stdout, fixed_operator_directory=operator, bundled_renderer_root=renderer,
            product_approval_provider=ProductCollectorApprovalProvider(catalog_write_owner_factory=_bind_product_catalog_write_owner),
        )


@windows_control
def test_real_fping_and_sockets_after_mixed_writer_exit(control_temp, route_runtime, record_property):  # noqa: F811
    import _winapi
    from contextlib import ExitStack
    import ctypes
    from ctypes import wintypes
    from threading import Event

    from netconsole.services.ground_unattended.quick_ping_ownership import process_identity
    from netconsole.services.v2_native_ssh_budget import bind_operator_native_ssh_budget, reserve_native_ssh_slot

    source, _ = route_runtime
    site_id = str(source.site_id)
    with closing(source._open("static")) as db:
        address_id, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (_SWITCH_ID,),
        ).fetchone()
    probe = source.register_device("Loopback Heartbeat", kind="mr")
    probe_address = source.register_management_address(probe, "PRIMARY", "127.0.0.1")
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    source.set_syslog_settings(bind_address=config.address, port=config.port, tcp_enabled=True, udp_enabled=True)
    operator, renderer, env, site = _seed(control_temp, source)
    resources = ((_SWITCH_ID, address_id), (probe, probe_address))
    heartbeat = {"device_id": str(probe), "address_id": str(probe_address)}
    switch = {"device_id": str(_SWITCH_ID), "address_id": str(address_id)}
    plan = {"quick_ping_targets": [], "heartbeat_targets": [heartbeat], "mr_mesh_targets": [], "syslog": True,
            "period_seconds": 3600, "switch_targets": []}
    start = plan | {"syslog_revision": syslog_listener_revision(source.site_id, config)}
    budgets = ("dispatched_slots", "pending_tickets", "parked_native_slots", "reserved_raw_bytes")
    evidence = {"source": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()}
    fping = Path(__file__).resolve().parents[1] / "resources/tools/windows-x64/fping/fping.exe"

    def query(event, method, path, body=None):
        return _request(event, method, _API + path, {"site_id": site_id, "launch_id": event["launch_id"]},
                        body, _HTTP_HEADERS)

    def snapshot(event):
        code, ready = query(event, "GET", "/ready")
        assert code == 200, ready
        return {key: ready.get("collection_finite_budget", {}).get(key) for key in budgets}

    def tasks():
        path = (site / "tasks.sqlite3").as_uri()
        with closing(sqlite3.connect(path + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT operation,task_id,session_id,tasks.state FROM collection_admissions "
                              "JOIN tasks USING(task_id) ORDER BY task_id").fetchall()

    def persistent_counts():
        counts = {}
        for domain, names in (
            ("tasks", ("tasks", "sessions")),
            ("history", ("collection_history_index", "heartbeat_facts", "syslog_facts")),
            ("dynamic", ("heartbeat_current", "switch_lldp_current")),
        ):
            with closing(sqlite3.connect((site / f"{domain}.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
                for table in names:
                    counts[table] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        counts["raw_receipt_files"] = len(list((site / "raw").rglob("*.receipt")))
        return counts

    def peer_close(peer):
        try:
            assert peer.recv(1) == b""
            return "EOF"
        except ConnectionResetError as exc:
            assert exc.winerror == 10054
            return "RESET"

    def owned_fping(child, identity):
        assert identity["parent"] == child.pid and process_identity(identity["pid"]) == identity["stamp"]
        handle = _winapi.OpenProcess(0x101001, False, identity["pid"])
        try:
            assert process_identity(identity["pid"]) == identity["stamp"]
            query_image = ctypes.WinDLL("kernel32", use_last_error=True).QueryFullProcessImageNameW
            query_image.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
            query_image.restype = wintypes.BOOL
            image = ctypes.create_unicode_buffer(32768)
            length = wintypes.DWORD(len(image))
            assert query_image(handle, 0, image, ctypes.byref(length))
            assert Path(image.value).resolve() == fping.resolve(), identity
            return handle
        except BaseException:
            _winapi.CloseHandle(handle)
            raise

    def force_exit(child, identity, sample):
        handle = owned_fping(child, identity)
        try:
            sample.update(writer_pid=child.pid, writer_stamp=process_identity(child.pid), fping=identity)
            assert sample["writer_stamp"].isdecimal()
            begun = perf_counter()
            child.kill()
            assert child.wait(timeout=10) != 0
            sample["exit_ms"] = round((perf_counter() - begun) * 1000, 3)
            sample["fping_alive_at_writer_exit"] = process_identity(identity["pid"]) == identity["stamp"]
            sample["native_fping_wait_status"] = _winapi.WaitForSingleObject(handle, 500)
            sample["native_fping_sample_ms"] = round((perf_counter() - begun) * 1000, 3)
            return begun
        finally:
            _winapi.CloseHandle(handle)

    def cleanup_fping(child, marker, sample):
        if not marker.is_file():
            return
        identity = json.loads(marker.read_bytes())
        sample["fixture_cleanup"] = process_identity(identity["pid"]) == identity["stamp"]
        if sample["fixture_cleanup"]:
            handle = owned_fping(child, identity)
            try:
                _winapi.TerminateProcess(handle, 1)
                assert _winapi.WaitForSingleObject(handle, 5000) == _winapi.WAIT_OBJECT_0
            finally:
                _winapi.CloseHandle(handle)
        sample["remaining_fping_stamp"] = process_identity(identity["pid"])

    def exclusive_reads():
        files = sorted((*site.glob("*.sqlite3"), *(site / "raw" / "syslog").rglob("*.raw")))
        assert sum(path.suffix == ".sqlite3" for path in files) == 4
        assert any(path.suffix == ".raw" for path in files)
        for path in files:
            handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 0, 0, _winapi.OPEN_EXISTING, 0, 0)
            _winapi.CloseHandle(handle)
        return [path.relative_to(site).as_posix() for path in files]

    def rebind_syslog():
        for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
            with socket.socket(socket.AF_INET, kind) as rebind:
                rebind.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                rebind.bind((config.address, config.port))

    def raw_hashes():
        return {path.relative_to(site).as_posix(): sha256(path.read_bytes()).hexdigest()
                for path in (site / "raw" / "syslog").rglob("*.raw")}

    def task_identities(rows):
        return {tuple(row[:3]) for row in rows}

    def start_switch(child, events, event):
        request_id = "7" * 32
        route = "switch-lldp"

        def private(command, **fields):
            child.stdin.write(json.dumps({"command": command, "request_id": request_id, **fields}) + "\n")
            child.stdin.flush()
            reply = events.get(timeout=10)
            assert reply["request_id"] == request_id, reply
            return reply

        reply = private("prepare-runtime-collection", operation=route, site_id=site_id, launch_id=event["launch_id"], **switch)
        assert reply["status"] == "prepared", reply
        provided = private(f"provide-{route}-credential", scope=reply["scope"], username="fixture", password="synthetic", port=22)
        assert provided["status"] == "accepted", provided

        def capture():
            try:
                evidence["ssh_result"] = _request(
                    event, "POST", _API + f"/catalog/{route}/collect",
                    {"site_id": site_id, "requested_launch_id": event["launch_id"], **switch},
                    headers=_HEADERS | {"x-netconsole-switch-request": request_id},
                )
            except OSError as exc:
                evidence["ssh_result"] = type(exc).__name__

        worker = Thread(target=capture, daemon=True)
        worker.start()
        return worker

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as ssh_listener:
            ssh_listener.bind(("127.0.0.1", 0))
            ssh_listener.listen(1)
            ssh_listener.settimeout(5)
            (control_temp / "ssh-port").write_text(str(ssh_listener.getsockname()[1]))
            with _running(operator, renderer, env, resources, "mixed-exit-first") as (child, events, first):
                marker = control_temp / "mixed-exit-first-fping.json"
                try:
                    code, saved = query(first, "PUT", "/unattended/plan", {
                        "plan": plan, "syslog_revision": start["syslog_revision"], "expected_revision": None,
                    })
                    assert code == 200, saved
                    ssh_work = start_switch(child, events, first)
                    code, started = query(first, "POST", "/unattended/start", start)
                    evidence["first_start"] = started
                    assert code == 202, started
                    _await(marker.is_file)
                    identity = json.loads(marker.read_bytes())
                    _winapi.CloseHandle(owned_fping(child, identity))
                    with ExitStack() as sockets:
                        try:
                            ssh_peer, _ = ssh_listener.accept()
                        except TimeoutError:
                            evidence["at_ssh_timeout"] = {
                                "ground": query(first, "GET", "/unattended/status"), "tasks": tasks(),
                                "budget": snapshot(first),
                            }
                            raise
                        sockets.enter_context(ssh_peer)
                        ssh_peer.settimeout(2)
                        _await((control_temp / "mixed-exit-first-command").is_file)
                        address = (config.address, config.port)
                        tcp = sockets.enter_context(socket.create_connection(address, timeout=2))
                        udp = sockets.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                        tcp.sendall(str(len(_PAYLOAD)).encode() + b" " + _PAYLOAD)
                        udp.sendto(_PAYLOAD, address)
                        _await(lambda: query(first, "GET", "/syslog/status")[1]["storage"]["sealed_records"] == 2)
                        sample = {"launch": first["launch_id"], "before_exit_budget": snapshot(first),
                                  "before_exit_tasks": tasks()}
                        evidence["writer"] = sample
                        assert sample["before_exit_budget"]["dispatched_slots"] >= 2, sample
                        assert sample["before_exit_budget"]["reserved_raw_bytes"] > 0, sample
                        begun = force_exit(child, identity, sample)
                        sample["peer_close"] = {"ssh": peer_close(ssh_peer), "syslog_tcp": peer_close(tcp)}
                        sample["peer_close_ms"] = round((perf_counter() - begun) * 1000, 3)
                        ssh_work.join(timeout=3)
                        assert not ssh_work.is_alive()
                    rebind_syslog()
                    sample["exclusive_rebind_ms"] = round((perf_counter() - begun) * 1000, 3)
                    with bind_operator_native_ssh_budget(operator), ExitStack() as leases:
                        for _ in range(16):
                            leases.callback(reserve_native_ssh_slot(Event(), wait=False))
                        sample["reacquired_ssh_leases"] = 16
                    sample["after_exit_persistent_counts"] = persistent_counts()
                    sample["exclusive_reopen"] = exclusive_reads()
                    sample["raw_hashes"] = raw_hashes()
                    assert sum(path.read_bytes().count(_PAYLOAD)
                               for path in (site / "raw" / "syslog").rglob("*.raw")) == 2
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=10)
                    cleanup_fping(child, marker, evidence.setdefault("writer", {}))

            with _running(operator, renderer, env, resources, "mixed-exit-successor") as (child, _, cold):
                marker = control_temp / "mixed-exit-successor-fping.json"
                second = {"launch": cold["launch_id"]}
                evidence["successor"] = second
                try:
                    assert cold["launch_id"] != first["launch_id"]
                    _await(marker.is_file)
                    second["before_exit_budget"] = snapshot(cold)
                    second["before_exit_tasks"] = tasks()
                    assert second["before_exit_budget"]["dispatched_slots"] >= 1, second
                    second["duplicate_start"] = query(cold, "POST", "/unattended/start", start)
                    assert second["duplicate_start"][0] == 409, second
                    assert task_identities(tasks()) == task_identities(second["before_exit_tasks"])
                    force_exit(child, json.loads(marker.read_bytes()), second)
                    rebind_syslog()
                    second["exclusive_reopen"] = exclusive_reads()
                    second["after_exit_persistent_counts"] = persistent_counts()
                    assert raw_hashes() == sample["raw_hashes"]
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=10)
                    cleanup_fping(child, marker, second)

            with _running(operator, renderer, env, resources, "mixed-exit-final") as (child, events, cold):
                assert cold["launch_id"] not in {first["launch_id"], second["launch"]}
                evidence["final_launch"] = cold["launch_id"]
                stops = evidence["final_stops"] = []
                for _ in range(2):
                    code, stopped = query(cold, "POST", "/unattended/stop")
                    stops.append([code, stopped["state"]])
                    assert (code, stopped["state"]) in {(202, "DRAIN_PENDING"), (200, "DRAINED")}, stopped
                child.stdin.close()
                assert child.wait(timeout=15) == 0
                assert events.get(timeout=5) == {"event": "closed"}
                rebind_syslog()
                evidence["closed_tasks"] = tasks()
                evidence["closed_counts"] = persistent_counts()
                evidence["exclusive_reopen_after_close"] = exclusive_reads()
                assert raw_hashes() == sample["raw_hashes"]

        first_ids = task_identities(sample["before_exit_tasks"])
        second_ids = task_identities(second["before_exit_tasks"])
        closed_ids = task_identities(evidence["closed_tasks"])
        assert first_ids < second_ids <= closed_ids
        assert all(row[0] == "HEARTBEAT" for row in closed_ids - first_ids)
        for checkpoint in (sample["after_exit_persistent_counts"], second["after_exit_persistent_counts"],
                           evidence["closed_counts"]):
            assert checkpoint["tasks"] == checkpoint["sessions"]
            assert checkpoint["switch_lldp_current"] == 0
        for release in (sample, second):
            assert release["native_fping_wait_status"] == _winapi.WAIT_OBJECT_0, release
            assert release["fping"]["inner_job_member"] and not release["fping"]["job_handle_inheritable"], release
            assert not release["fixture_cleanup"], release
    finally:
        record_property("mixed_exit_evidence", json.dumps(evidence, ensure_ascii=False, sort_keys=True))
