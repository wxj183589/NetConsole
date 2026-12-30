"""Recover ordinary switch Tasks after a real Windows managed process exits."""

from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Empty, Queue
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history, read_collection_history_task, read_collection_raw_evidence, read_collection_task,
    read_unfinished_collection_admissions_page,
)
from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection
from test_v2_native_launch_lifecycle_child import _HEADERS
from test_v2_product_fit_ap_optical_managed_restart import _park_until_exit, _request, _serve_fixed_trackside
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401
from test_v2_product_trackside_optical_parent_route import _SWITCH_ID, route_runtime  # noqa: F401


def _force_recovery_commit_reader(patch, recovery, *, recover_name, release_on_busy):
    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    recover = getattr(recovery, recover_name)
    commit = tasks._commit_collection_transaction

    def commit_with_reader(db, site, scope, *, wait_for_readers):
        path = site.directory / "tasks.sqlite3"
        attempts = 0

        class CommitObserver:
            @property
            def in_transaction(self):
                return db.in_transaction

            def execute(self, sql):
                nonlocal attempts
                try:
                    return db.execute(sql)
                except sqlite3.OperationalError as error:
                    assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
                    attempts += 1
                    if release_on_busy and reader.in_transaction:
                        reader.rollback()
                    raise

        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)) as reader:
            reader.execute("BEGIN")
            assert reader.execute("SELECT domain FROM site_meta").fetchone() == ("tasks",)
            try:
                commit(CommitObserver(), site, scope, wait_for_readers=wait_for_readers)
            finally:
                assert attempts >= (1 if release_on_busy else 2)

    def recover_with_reader(*args):
        with pytest.MonkeyPatch.context() as reader_patch:
            reader_patch.setattr(tasks, "_commit_collection_transaction", commit_with_reader)
            return recover(*args)

    patch.setattr(recovery, recover_name, recover_with_reader)


def _serve_switch(operator, renderer, resources, *, first, operation, window, reader_lock=None):
    from netconsole.application.rail_transit import v2_persistent_switch_lldp, v2_persistent_switch_port_capture
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _write_marker_handle
    from netconsole.backend.v2_product_runtime_switch_lldp import RuntimeSwitchLldpOwner
    from netconsole.backend.v2_product_runtime_switch_ports import RuntimeSwitchPortOwner

    owner = RuntimeSwitchPortOwner if operation == "SWITCH_PORT_INVENTORY" else RuntimeSwitchLldpOwner

    def park(*_args, **_kwargs):
        _park_until_exit(operator.parent / "switch-sealed")

    with pytest.MonkeyPatch.context() as patch:
        if reader_lock is not None:
            from netconsole.backend import v2_product_runtime_switch_recovery as recovery

            _force_recovery_commit_reader(patch, recovery, recover_name="_recover_task",
                                          release_on_busy=reader_lock == "release")
        if first and window == "sealed":
            patch.setattr(owner, "_record_close_failure", park)
        if first and window in {"unsealed", "partial-receipt"}:
            module = v2_persistent_switch_port_capture if operation == "SWITCH_PORT_INVENTORY" else v2_persistent_switch_lldp
            publish = module._publish_approved_empty_pair
            captures = 0

            def publish_interrupted(*args, **kwargs):
                nonlocal captures
                if kwargs["payload"] is not None:
                    captures += 1
                    if captures == 2:
                        stop_bytes = kwargs["payload" if window == "unsealed" else "receipt"]

                        def write_partial(handle, payload):
                            if payload == stop_bytes:
                                _write_marker_handle(handle, payload[: len(payload) // 2])
                                park()
                            _write_marker_handle(handle, payload)

                        kwargs["write_and_flush"] = write_partial
                return publish(*args, **kwargs)

            patch.setattr(module, "_publish_approved_empty_pair", publish_interrupted)
        return _serve_fixed_trackside(operator, renderer, resources, first=first, switch_kind=operation)


def _replace_with_same_bytes(path):
    original_id = path.stat().st_ino
    replacement = path.with_suffix(".replacement")
    replacement.write_bytes(path.read_bytes())
    replacement.replace(path)
    assert path.stat().st_ino != original_id


def _serve_ground_switch(operator, renderer, resources, *, first, operation, reader_lock, replace_before_claim=None,
                         park_after_claim=False, lock_claim_cycle=None):
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_native, v2_persistent_switch_lldp, v2_persistent_switch_port_capture,
    )
    from netconsole.backend import v2_product_runtime_ground_switch_recovery as recovery

    class Probe:
        def __init__(self, target):
            self.target = target

        def records(self):
            stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            for sequence in range(3):
                yield json.dumps({"resp": {"host": self.target, "seq": sequence, "rtt": 0.1}}).encode(), stamp, 100
            yield json.dumps({"summary": {"host": self.target, "xmt": 3, "rcv": 3, "loss": 0}}).encode(), stamp, 100

        def request_stop(self):
            pass

        def finish(self):
            return 0

    module = v2_persistent_switch_port_capture if operation == "SWITCH_PORT_INVENTORY" else v2_persistent_switch_lldp
    publish = module._publish_approved_empty_pair

    def publish_then_park(*args, **kwargs):
        publish(*args, **kwargs)
        if kwargs["payload"] is not None:
            _park_until_exit(operator.parent / "switch-sealed")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(v2_persistent_quick_ping_native, "_spawn_desktop", lambda target, *_: Probe(target))
        if replace_before_claim:
            from netconsole.backend import v2_product_runtime_resident_plan as resident

            verify = resident.verify_resident_switch_recovery

            def replace_after_verification(runtime, prior):
                verify(runtime, prior)
                if replace_before_claim == "receipt":
                    directory = runtime.enrollment.root / str(runtime.enrollment.site_id) / "raw" / operation.lower()
                    witness, = directory.glob("session-*/1.receipt")
                else:
                    witness = runtime._selection.location.directory / f"product-native-launch-{prior.launch_id}-consumed.proof"
                _replace_with_same_bytes(witness)
                (operator.parent / "replaced-before-claim").write_text(witness.name, encoding="utf-8")

            patch.setattr(resident, "verify_resident_switch_recovery", replace_after_verification)
        from netconsole.backend import v2_product_runtime_resident_plan as resident

        if lock_claim_cycle is not None:
            from netconsole.backend import v2_product_runtime_resident_switch as switch_recovery

            close_cycle = switch_recovery.close_ground_switch_cycle

            def close_with_reader(site, origin, **kwargs):
                if origin.launch_id != lock_claim_cycle:
                    return close_cycle(site, origin, **kwargs)
                assert (origin.rounds_started, origin.rounds_completed, origin.closed_at_ns) == (0, 0, None)
                path = site.directory / "tasks.sqlite3"
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)) as reader:
                    reader.execute("BEGIN")
                    assert reader.execute("SELECT domain FROM site_meta").fetchone() == ("tasks",)
                    try:
                        return close_cycle(site, origin, **kwargs)
                    except sqlite3.OperationalError as error:
                        assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
                        (operator.parent / "claim-seal-busy").touch(exist_ok=False)
                        raise

            patch.setattr(switch_recovery, "close_ground_switch_cycle", close_with_reader)
        if park_after_claim:

            append = resident.append_resident_plan_event

            def append_then_park(runtime, action, **kwargs):
                intent = append(runtime, action, **kwargs)
                if action == "RECOVERY_CLAIM":
                    _park_until_exit(operator.parent / "recovery-claim-written")
                return intent

            patch.setattr(resident, "append_resident_plan_event", append_then_park)
        if first:
            patch.setattr(module, "_publish_approved_empty_pair", publish_then_park)
        if reader_lock:
            _force_recovery_commit_reader(patch, recovery, recover_name="_recover_sealed_dispatch_raw",
                                          release_on_busy=reader_lock == "release")
        return _serve_fixed_trackside(operator, renderer, resources, first=first, switch_kind=operation)


@pytest.fixture
def fixed_switch(control_temp, route_runtime):  # noqa: F811
    source, _ = route_runtime
    with closing(source._open("static")) as db:
        address, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (_SWITCH_ID,),
        ).fetchone()
    _acl(control_temp)
    operator = control_temp / "NetConsole-V2-Operator"
    business = control_temp / "business"
    renderer = control_temp / "renderer"
    package = control_temp / "source" / "synthetic-static.json"
    business.mkdir()
    package.parent.mkdir()
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("<!doctype html><title>Synthetic</title>", encoding="utf-8")
    package.write_bytes(source._export_complete_static_snapshot())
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
    steps = [{"command": "preview-first-import", "package": str(package), "data_parent": str(business)},
             {"command": "confirm-first-import", "preview_id": "a" * 32}]
    seeded = subprocess.run([sys.executable, "-B", "-c", first_run, str(operator)],
                            input="".join(json.dumps(step) + "\n" for step in steps),
                            env=env, capture_output=True, encoding="utf-8", timeout=20)
    assert seeded.returncode == 0, seeded.stdout + seeded.stderr
    site = _ReadOnlySite(business / "NetConsoleData-v2" / str(source.site_id), source.site_id, Event())

    @contextmanager
    def running(operation, window, *, first=False, reader_lock=None, ground=False, replace_before_claim=None,
                park_after_claim=False, lock_claim_cycle=None):
        serve = "_serve_ground_switch" if ground else "_serve_switch"
        window_arg = f"window={window!r}, "
        if ground:
            window_arg = (f"replace_before_claim={replace_before_claim!r}, park_after_claim={park_after_claim!r}, "
                          f"lock_claim_cycle={lock_claim_cycle!r}, ")
        entry = (
            "from pathlib import Path; import sys; "
            f"from test_v2_product_standalone_switch_managed_restart import {serve}; "
            f"raise SystemExit({serve}(Path(sys.argv[1]), Path(sys.argv[2]), {((_SWITCH_ID, address),)!r}, "
            f"first={first!r}, operation={operation!r}, {window_arg}reader_lock={reader_lock!r}))"
        )
        events = Queue()
        stderr = control_temp / ("first.log" if first else "successor.log")
        with stderr.open("w", encoding="utf-8") as out, subprocess.Popen(
            [sys.executable, "-B", "-c", entry, str(operator), str(renderer)], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=out, text=True, encoding="utf-8",
        ) as child:
            def pump():
                for line in child.stdout:
                    events.put(json.loads(line))
                events.put(None)

            reader = Thread(target=pump, daemon=True)
            reader.start()
            try:
                wire = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                        "session_token": _HEADERS["x-netconsole-session"], "launch_id": "b" * 32}
                child.stdin.write(json.dumps(wire) + "\n")
                child.stdin.flush()
                if park_after_claim:
                    claim_marker = control_temp / "recovery-claim-written"
                    deadline = monotonic() + 20
                    while not claim_marker.exists():
                        assert child.poll() is None and monotonic() < deadline, stderr.read_text(encoding="utf-8")
                        try:
                            unexpectedly_ready = events.get(timeout=0.035)
                        except Empty:
                            continue
                        pytest.fail(f"Backend reached {unexpectedly_ready!r} without publishing its recovery claim")
                    yield child, events, None
                    return
                event = events.get(timeout=25)
                assert event and event["event"] == "listening", (event, stderr.read_text(encoding="utf-8"))
                yield child, events, event
            except AssertionError as exc:
                exc.add_note(stderr.read_text(encoding="utf-8"))
                raise
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
                reader.join(timeout=2)

    return running, site, address, control_temp / "switch-sealed"


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows writer identity")
@pytest.mark.parametrize(("operation", "route_name", "dispatch_header"), [
    ("SWITCH_PORT_INVENTORY", "switch-port-inventory", "x-netconsole-switch-port-request"),
    ("SWITCH_LLDP", "switch-lldp", "x-netconsole-switch-request"),
])
@pytest.mark.parametrize(("window", "expected", "reader_lock"), [
    pytest.param("drain", "FAILED", None, id="drain-FAILED"),
    pytest.param("sealed", "RAW_ONLY", None, id="sealed-RAW_ONLY"),
    pytest.param("unsealed", "FAILED", None, id="unsealed-FAILED"),
    pytest.param("partial-receipt", "FAILED", None, id="partial-receipt-FAILED"),
    pytest.param("prepared", "CANCELLED", None, id="prepared-CANCELLED"),
    pytest.param("damaged", "DRAIN_UNCONFIRMED", None, id="damaged-DRAIN_UNCONFIRMED"),
    pytest.param("partial-receipt", "FAILED", "release", id="partial-receipt-reader-released"),
    pytest.param("partial-receipt", "RUNNING", "hold", id="partial-receipt-reader-held"),
])
def test_standalone_switch_recovers_after_managed_writer_exits(
    fixed_switch, operation, route_name, dispatch_header, window, expected, reader_lock,
):
    running, site, address, marker = fixed_switch
    base = "/api/v2/integer"
    route = f"{base}/catalog/{route_name}"
    target = {"device_id": str(_SWITCH_ID), "address_id": str(address)}

    def scope(event):
        return {"site_id": str(site.site_id), "requested_launch_id": event["launch_id"]}

    def private(child, events, message):
        child.stdin.write(json.dumps(message) + "\n")
        child.stdin.flush()
        reply = events.get(timeout=10)
        assert reply["request_id"] == message["request_id"], reply
        return reply

    def prepare(child, events, event, request_id):
        return private(child, events, {
            "command": "prepare-runtime-collection", "operation": route_name, "request_id": request_id,
            "site_id": str(site.site_id), "launch_id": event["launch_id"], **target,
        })

    def collect(child, events, event, request_id):
        prepared = prepare(child, events, event, request_id)
        assert prepared["status"] == "prepared", prepared
        credential = private(child, events, {
            "command": f"provide-{route_name}-credential", "request_id": request_id,
            "scope": prepared["scope"], "username": "fixture", "password": "synthetic", "port": 22,
        })
        assert credential["status"] == "accepted", credential
        return _request(event, "POST", route + "/collect", scope(event) | target,
                        headers=_HEADERS | {dispatch_header: request_id})

    def current(event):
        status, result = _request(event, "GET", route, scope(event) | target)
        assert status == 200 and result["status"] == "observed" and result["items"], result
        return result["observed_at_ns"], result["evidence"], result["items"]

    def history():
        return read_collection_history(site, operation=operation, device_id=_SWITCH_ID, address_id=address, limit=8)

    def admissions():
        with closing(sqlite3.connect((site.directory / "tasks.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT task_id,session_id,state FROM collection_admissions JOIN tasks USING(task_id)").fetchall()

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    with running(operation, window, first=True) as (child, events, event):
        assert route_name in event["runtime_collection_operations"], event
        assert _request(event, "GET", base + "/ready")[0] == 200
        status, observed = collect(child, events, event, "7" * 32)
        assert status == 200 and observed["status"] == "observed", observed
        previous = current(event)
        thread = None
        if window == "prepared":
            prepared = prepare(child, events, event, "8" * 32)
            assert prepared["status"] == "prepared", prepared
            old, = read_unfinished_collection_admissions_page(site, operation=operation, limit=4)
            assert read_collection_task(site, old.task_id).state == "ADMITTED"
        elif window in {"sealed", "unsealed", "partial-receipt"}:
            returned = Queue()

            def collect_until_exit():
                try:
                    returned.put(collect(child, events, event, "8" * 32))
                except Exception as exc:
                    returned.put(exc)

            thread = Thread(target=collect_until_exit, daemon=True)
            thread.start()
            deadline = monotonic() + 10
            while not marker.exists() and returned.empty() and monotonic() < deadline:
                sleep(0.025)
            assert marker.exists(), returned.get_nowait() if not returned.empty() else "Raw was not sealed"
            old, = read_unfinished_collection_admissions_page(site, operation=operation, limit=4)
            assert read_collection_task(site, old.task_id).state == "RUNNING"
        else:
            status, interrupted = collect(child, events, event, "8" * 32)
            assert status == 503, interrupted
            old, = (item for item in history() if item.outcome == "DRAIN_UNCONFIRMED")
        folder = site.directory / "raw" / operation.lower() / f"session-{old.session_id}"
        raw_path_on_disk, receipt_path = folder / "1.raw", folder / "1.receipt"
        child.kill()
        assert child.wait(timeout=10) != 0
        raw, receipt = raw_path_on_disk.read_bytes(), receipt_path.read_bytes()
        assert (bool(raw), bool(receipt)) == (window != "prepared", window not in {"prepared", "unsealed"})
        if thread is not None:
            thread.join(timeout=5)
            assert not thread.is_alive() and isinstance(returned.get_nowait(), OSError)

    raw_path = f"{base}/tasks/history/{old.task_id}/raw"
    identity = {"session_id": str(old.session_id), "receipt_sha256": sha256(receipt).hexdigest()}
    if window == "damaged":
        raw = bytes([raw[0] ^ 1]) + raw[1:]
        raw_path_on_disk.write_bytes(raw)
    with running(operation, window, reader_lock=reader_lock) as (child, events, event):
        task = read_collection_task(site, old.task_id)
        outcome = None if expected == "RUNNING" else expected
        assert (task.state, task.outcome, task.session_id) == (expected, outcome, old.session_id), task
        assert task.fact_count is None
        assert (raw_path_on_disk.read_bytes(), receipt_path.read_bytes()) == (raw, receipt)
        if reader_lock is not None:
            assert task.raw_receipt_sha256 is None
            assert [(item.session_id, item.outcome) for item in history() if item.task_id == old.task_id] == (
                [] if reader_lock == "hold" else [(old.session_id, "FAILED")]
            )
        raw_status = 404 if reader_lock == "hold" else 409
        if window in {"drain", "sealed"}:
            raw_status = 200
            recovered, body, index = read_collection_raw_evidence(site, old.task_id)
            assert (body, index) == (raw, receipt)
            assert recovered.fact_count is None
            if window == "drain":
                assert recovered == replace(old, outcome="FAILED")
            assert _request(event, "GET", raw_path, scope(event) | identity) == (200, raw)
            assert _request(event, "GET", raw_path, scope(event) | identity | {"session_id": "99999"})[0] == 409
            assert _request(event, "GET", raw_path, scope(event) | identity | {"receipt_sha256": "0" * 64})[0] == 409
        else:
            assert _request(event, "GET", raw_path, scope(event) | identity)[0] == raw_status
        assert current(event) == previous
        if window == "damaged" or reader_lock == "hold":
            count = len(admissions())
            assert prepare(child, events, event, "9" * 32)["status"] == "failed"
            assert len(admissions()) == count
        else:
            status, fresh = collect(child, events, event, "9" * 32)
            assert status == 200 and fresh["status"] == "observed" and int(fresh["task_id"]) != old.task_id, fresh
            assert read_collection_task(site, int(fresh["task_id"])).state == "COMPLETED"
            status, stopped = _request(event, "POST", base + "/unattended/stop", {
                "site_id": str(site.site_id), "launch_id": event["launch_id"],
            })
            assert status == 200 and stopped["state"] == "DRAINED", stopped
        final = history(), admissions()
        close(child, events)

    with running(operation, window) as (child, events, event):
        assert (history(), admissions()) == final
        assert _request(event, "GET", raw_path, scope(event) | identity)[0] == raw_status
        assert read_collection_task(site, old.task_id) == task
        close(child, events)


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows writer identity")
@pytest.mark.parametrize(("operation", "window", "reader_lock", "recovery_exit"), [
    ("SWITCH_PORT_INVENTORY", "exact", None, None),
    ("SWITCH_LLDP", "exact", "release", None),
    ("SWITCH_LLDP", "exact", "hold", "closed"),
    ("SWITCH_PORT_INVENTORY", "exact", "hold", "abrupt"),
    ("SWITCH_PORT_INVENTORY", "exact", "hold", "claim-resume-immediately"),
    ("SWITCH_LLDP", "exact", "hold", "claim-resume-after-closed-lock"),
    ("SWITCH_PORT_INVENTORY", "exact", "hold", "claim-resume-after-abrupt-lock"),
    ("SWITCH_LLDP", "exact", "hold", "claim-interrupt-twice"),
    ("SWITCH_PORT_INVENTORY", "exact", "hold", "claim-replaced-active-consumed"),
    ("SWITCH_LLDP", "exact", "hold", "claim-replaced-claim-consumed"),
    ("SWITCH_PORT_INVENTORY", "exact", "hold", "claim-nonzero-switch-round"),
    ("SWITCH_LLDP", "exact", "hold", "claim-overlapping-probe-admission"),
    ("SWITCH_LLDP", "exact", "hold", "replaced-consumed"),
    ("SWITCH_PORT_INVENTORY", "exact", "hold", "invalid-writer"),
    ("SWITCH_LLDP", "exact", "hold", "wrong-quick-ping-writer"),
    ("SWITCH_LLDP", "exact", "hold", "stop-requested"),
    ("SWITCH_PORT_INVENTORY", "exact", "hold", "replace-consumed-before-claim"),
    ("SWITCH_LLDP", "exact", "hold", "replace-receipt-before-claim"),
    ("SWITCH_PORT_INVENTORY", "replaced-receipt", None, None),
    ("SWITCH_LLDP", "missing-binding", None, None),
])
def test_ground_switch_recovers_sealed_raw_from_original_dispatch(
    fixed_switch, operation, window, reader_lock, recovery_exit,
):
    running, site, address, marker = fixed_switch
    base, ground = "/api/v2/integer", "/api/v2/integer/unattended"
    target = {"device_id": str(_SWITCH_ID), "address_id": str(address)}
    plan = {"syslog": False, "period_seconds": 3600, "quick_ping_targets": [target], "heartbeat_targets": [],
            "switch_targets": [target | {"operation": operation, "role": "PRIMARY", "address": "192.0.2.33"}]}
    exact = window == "exact" and reader_lock != "hold"

    def scope(event, launch_field="launch_id"):
        return {"site_id": str(site.site_id), launch_field: event["launch_id"]}

    def wait_for(read, seconds=20):
        deadline = monotonic() + seconds
        while not (value := read()):
            assert monotonic() < deadline, "Ground switch did not reach the expected state"
            sleep(0.035)
        return value

    def history():
        return read_collection_history(site, operation=operation, device_id=_SWITCH_ID, address_id=address, limit=8)

    def status(event):
        code, result = _request(event, "GET", ground + "/status", scope(event))
        assert code == 200, result
        return result

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    def admissions():
        with closing(site._open("tasks")) as db:
            return db.execute(
                """SELECT a.operation,a.task_id,a.session_id,t.state,s.task_id
                   FROM collection_admissions a JOIN tasks t ON a.task_id=t.task_id
                   JOIN sessions s ON a.session_id=s.session_id ORDER BY a.task_id""",
            ).fetchall()

    def original_ping_facts():
        with closing(site._open("history")) as db:
            return db.execute(
                "SELECT * FROM quick_ping_facts WHERE session_id=? ORDER BY probe_sequence", (ping_session,),
            ).fetchall()

    def original_ping_raw():
        folder = site.directory / "raw" / "quick_ping" / f"task-{ping_task}-session-{ping_session}"
        return [(path.name, path.stat().st_ino, path.read_bytes()) for path in sorted(folder.iterdir())]

    def journal():
        events = (json.loads(path.read_bytes()) for path in sorted(control.glob("unattended-resident-plan-*.json")))
        return [(event["action"], event["launch_id"]) for event in events]

    def drain(event):
        def request_stop():
            code, stopped = _request(event, "POST", ground + "/stop", scope(event))
            assert code in {200, 202}, stopped
            return stopped if code == 200 else None

        assert wait_for(request_stop)["state"] == "DRAINED"

    def assert_successor(event, recovered, expected_prior):
        assert status(event)["cycle"]["fault"] != "RESIDENT_SWITCH_RECOVERY_BLOCKED"
        wait_for(lambda: status(event)["cycle"]["rounds_completed"] == 1)
        retained, fresh = history()
        assert retained == recovered
        assert fresh.outcome == "OBSERVED" and fresh.task_id > old.task_id and fresh.session_id > old.session_id
        original_ping, original_switch, new_ping, new_switch = admissions()
        assert original_ping == ("QUICK_PING", ping_task, ping_session, "COMPLETED", ping_task)
        assert original_switch == (operation, old.task_id, old.session_id, "RAW_ONLY", old.task_id)
        assert new_ping[0] == "QUICK_PING" and new_ping[1] == new_ping[4] and new_ping[3] == "COMPLETED"
        assert new_ping[1] > old.task_id and new_ping[2] > old.session_id
        assert new_switch == (operation, fresh.task_id, fresh.session_id, "COMPLETED", fresh.task_id)
        assert journal() == expected_prior + [("RECOVERY_CLAIM", event["launch_id"]), ("ACTIVE", event["launch_id"])]
        return fresh

    with running(operation, window, first=True, ground=True) as (child, _, event):
        wait_for(lambda: _request(event, "GET", base + "/ready")[0] == 200)
        request_headers = _HEADERS | {"Idempotency-Key": "5" * 32, "Content-Type": "application/json"}
        code, saved = _request(event, "PUT", ground + "/plan", scope(event),
                               {"plan": plan, "expected_revision": None, "syslog_revision": None}, request_headers)
        assert code == 200, saved
        code, started = _request(event, "POST", ground + "/start", scope(event), plan | {"syslog_revision": None},
                                 request_headers)
        assert code == 202, started
        wait_for(marker.exists)
        old, = read_unfinished_collection_admissions_page(site, operation=operation, limit=4)
        assert read_collection_task(site, old.task_id).state == "RUNNING"
        assert history() == ()
        old_launch = event["launch_id"]
        ping, switch = initial_admissions = admissions()
        assert switch == (operation, old.task_id, old.session_id, "RUNNING", old.task_id)
        assert ping[0] == "QUICK_PING" and ping[3] == "COMPLETED" and ping[1] == ping[4]
        ping_task, ping_session = ping[1:3]
        ping_history = read_collection_history_task(site, ping_task)
        ping_facts = original_ping_facts()
        ping_raw = original_ping_raw()
        assert ping_history.outcome == "OBSERVED" and ping_history.session_id == ping_session
        assert len(ping_facts) == ping_history.fact_count == 3
        assert ping_raw
        child.kill()
        assert child.wait(timeout=10) != 0

    folder = site.directory / "raw" / operation.lower() / f"session-{old.session_id}"
    raw, receipt = (folder / "1.raw").read_bytes(), (folder / "1.receipt").read_bytes()
    assert raw and receipt
    if window == "replaced-receipt":
        _replace_with_same_bytes(folder / "1.receipt")
    if window == "missing-binding":
        with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db, db:
            assert db.execute("DELETE FROM switch_runtime_origins WHERE task_id=?", (old.task_id,)).rowcount == 1

    history_route = f"{base}/tasks/history/{old.task_id}"
    raw_route = history_route + "/raw"
    current_table = "switch_port_current" if operation == "SWITCH_PORT_INVENTORY" else "switch_lldp_current"
    raw_scope = {"session_id": str(old.session_id), "receipt_sha256": sha256(receipt).hexdigest()}
    control = read_fixed_catalog_selection(marker.parent / "NetConsole-V2-Operator").location.directory
    original_journal = [("START_PENDING", old_launch), ("ACTIVE", old_launch)]
    assert journal() == original_journal

    def assert_original_switch(event, *, replaced_receipt=False):
        task = read_collection_task(site, old.task_id)
        assert (task.state, task.session_id, task.fact_count) == ("RAW_ONLY", old.session_id, None)
        recovered, original_raw, original_receipt = read_collection_raw_evidence(site, old.task_id)
        assert (recovered.outcome, recovered.fact_count) == ("RAW_ONLY", None)
        assert (original_raw, original_receipt) == (raw, receipt)
        response = _request(event, "GET", raw_route, scope(event, "requested_launch_id") | raw_scope)
        if replaced_receipt:
            assert response[0] == 409
        else:
            assert response == (200, raw)
        facts_route = "switch-port-facts" if operation == "SWITCH_PORT_INVENTORY" else "switch-lldp-neighbors"
        assert _request(event, "GET", history_route + "/" + facts_route,
                        scope(event, "requested_launch_id") | raw_scope)[0] == 409
        return task, recovered

    with running(operation, window, reader_lock=reader_lock, ground=True) as (child, events, event):
        task = read_collection_task(site, old.task_id)
        recovered = read_collection_history_task(site, old.task_id)
        current = []
        if exact:
            task, recovered = assert_original_switch(event)
            fresh = assert_successor(event, recovered, original_journal)
            current = [(fresh.observed_at_ns,)]
            drain(event)
        else:
            assert task.state == "RUNNING" and recovered is None
            assert status(event)["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
            assert read_unfinished_collection_admissions_page(site, operation=operation, limit=4) == (old,)
            assert admissions() == initial_admissions
            assert journal() == original_journal
        with closing(site._open("dynamic")) as db:
            assert db.execute(f"SELECT observed_at_ns FROM {current_table}").fetchall() == current
        assert ((folder / "1.raw").read_bytes(), (folder / "1.receipt").read_bytes()) == (raw, receipt)
        final_history = history()
        successor_launch = event["launch_id"]
        if recovery_exit == "stop-requested":
            code, stopped = _request(event, "POST", ground + "/stop", scope(event))
            assert code == 202, stopped
            assert journal() == original_journal + [("STOP_REQUESTED", successor_launch)]
        if recovery_exit in {"abrupt", "stop-requested"}:
            child.kill()
            assert child.wait(timeout=10) != 0
        else:
            close(child, events)

    if recovery_exit:
        assert not (control / f"product-native-launch-{old_launch}-closed.proof").exists()
        assert (control / f"product-native-launch-{successor_launch}-closed.proof").exists() == (
            recovery_exit not in {"abrupt", "stop-requested"}
        )
    if recovery_exit == "replaced-consumed":
        _replace_with_same_bytes(control / f"product-native-launch-{old_launch}-consumed.proof")
    if recovery_exit == "invalid-writer":
        writer = control / f"product-native-launch-{old_launch}-writer.proof"
        proof = json.loads(writer.read_bytes())
        proof["launch_id"] = successor_launch
        writer.write_bytes(json.dumps(proof, sort_keys=True, separators=(",", ":")).encode())
    if recovery_exit == "wrong-quick-ping-writer":
        with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db, db:
            assert db.execute("UPDATE quick_ping_runtime_origins SET launch_id=? WHERE task_id=?",
                              (successor_launch, ping_task)).rowcount == 1

    replace_before_claim = {"replace-consumed-before-claim": "consumed", "replace-receipt-before-claim": "receipt"}.get(
        recovery_exit,
    )
    resumes = recovery_exit in {"closed", "abrupt"}
    if resumes or replace_before_claim or recovery_exit in {"wrong-quick-ping-writer", "stop-requested"}:
        with running(operation, window, ground=True, replace_before_claim=replace_before_claim) as (child, events, event):
            task, recovered = assert_original_switch(event, replaced_receipt=replace_before_claim == "receipt")
            current = []
            if resumes:
                fresh = assert_successor(event, recovered, original_journal)
                current = [(fresh.observed_at_ns,)]
                drain(event)
            else:
                if replace_before_claim:
                    assert (marker.parent / "replaced-before-claim").exists()
                expected_journal = original_journal.copy()
                if recovery_exit == "stop-requested":
                    expected_journal += [("STOP_REQUESTED", successor_launch)]
                assert journal() == expected_journal
                assert history() == (recovered,)
                assert admissions() == [ping, (operation, old.task_id, old.session_id, "RAW_ONLY", old.task_id)]
            with closing(site._open("dynamic")) as db:
                assert db.execute(f"SELECT observed_at_ns FROM {current_table}").fetchall() == current
            final_history = history()
            close(child, events)
        exact = True

    if recovery_exit and recovery_exit.startswith("claim-"):
        def cycles():
            with closing(site._open("tasks")) as db:
                return db.execute(
                    """SELECT launch_id,cycle_id,rounds_started,rounds_completed,closed_at_ns
                       FROM ground_switch_cycle_origins ORDER BY created_at_ns""",
                ).fetchall()

        def verify_original_ping():
            assert read_collection_history_task(site, ping_task) == ping_history
            assert original_ping_facts() == ping_facts
            assert original_ping_raw() == ping_raw

        def kill_claim(expected_prior):
            with running(operation, window, ground=True, park_after_claim=True) as (child, _, _):
                action, launch_id = journal()[-1]
                assert action == "RECOVERY_CLAIM"
                assert launch_id not in {old_launch, successor_launch, *(row[1] for row in expected_prior)}
                assert journal() == expected_prior + [(action, launch_id)]
                assert admissions() == [ping, (operation, old.task_id, old.session_id, "RAW_ONLY", old.task_id)]
                recovered, = history()
                assert (recovered.task_id, recovered.session_id, recovered.outcome) == (old.task_id, old.session_id, "RAW_ONLY")
                assert cycles()[-1][0] == launch_id
                assert cycles()[-1][2:] == (0, 0, None)
                verify_original_ping()
                child.kill()
                assert child.wait(timeout=10) != 0
            (marker.parent / "recovery-claim-written").unlink()
            assert not (control / f"product-native-launch-{launch_id}-closed.proof").exists()
            return launch_id

        claim_launch = kill_claim(original_journal)
        pending_journal = journal()
        if recovery_exit == "claim-interrupt-twice":
            claim_launch = kill_claim(pending_journal)
            pending_journal = journal()

        if recovery_exit in {"claim-resume-after-closed-lock", "claim-resume-after-abrupt-lock"}:
            with running(operation, window, ground=True, lock_claim_cycle=claim_launch) as (child, events, event):
                assert (marker.parent / "claim-seal-busy").exists()
                assert status(event)["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
                assert cycles()[-1][2:] == (0, 0, None)
                assert journal() == pending_journal
                assert admissions() == [ping, (operation, old.task_id, old.session_id, "RAW_ONLY", old.task_id)]
                assert_original_switch(event)
                verify_original_ping()
                intermediate_launch = event["launch_id"]
                if recovery_exit == "claim-resume-after-abrupt-lock":
                    child.kill()
                    assert child.wait(timeout=10) != 0
                else:
                    close(child, events)
            assert (control / f"product-native-launch-{intermediate_launch}-closed.proof").exists() == (
                recovery_exit == "claim-resume-after-closed-lock"
            )

        if recovery_exit == "claim-nonzero-switch-round":
            with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db, db:
                assert db.execute("UPDATE ground_switch_cycle_origins SET rounds_started=1 WHERE launch_id=?",
                                  (claim_launch,)).rowcount == 1
        witness_replacement = recovery_exit in {"claim-replaced-active-consumed", "claim-replaced-claim-consumed"}
        overlapping_probe = recovery_exit == "claim-overlapping-probe-admission"
        if witness_replacement or overlapping_probe:
            # Let native rotation archive the claim intact before the next launch checks the older writer.
            with running(operation, window, ground=True, lock_claim_cycle=claim_launch) as (child, events, event):
                assert status(event)["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
                assert journal() == pending_journal
                if overlapping_probe:
                    code, result = _request(event, "POST", base + "/quick-ping/start", scope(event), target,
                                            _HEADERS | {"Content-Type": "application/json"})
                    assert code == 200, result
                close(child, events)
            if witness_replacement:
                victim = old_launch if recovery_exit == "claim-replaced-active-consumed" else claim_launch
                _replace_with_same_bytes(control / f"product-native-launch-{victim}-consumed.proof")

        expected_admissions = [ping, (operation, old.task_id, old.session_id, "RAW_ONLY", old.task_id)]
        if overlapping_probe:
            earlier_ping, earlier_switch, overlap = admissions()
            assert [earlier_ping, earlier_switch] == expected_admissions
            assert (overlap[0], overlap[3]) == ("QUICK_PING", "COMPLETED")
            overlap_history = read_collection_history_task(site, overlap[1])
            assert overlap_history.outcome == "OBSERVED"
            expected_admissions.append(overlap)
        reject = witness_replacement or overlapping_probe or recovery_exit == "claim-nonzero-switch-round"
        with running(operation, window, ground=True) as (child, events, event):
            task, recovered = assert_original_switch(event)
            verify_original_ping()
            if reject:
                assert status(event)["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
                assert status(event)["cycle"]["rounds_completed"] == 0
                assert journal() == pending_journal
                assert admissions() == expected_admissions
                assert history() == (recovered,)
                if overlapping_probe:
                    assert read_collection_history_task(site, overlap[1]) == overlap_history
            else:
                assert_successor(event, recovered, pending_journal)
                prior_cycles = {row[0]: row[2:] for row in cycles()}
                for action, launch in pending_journal:
                    if action == "RECOVERY_CLAIM":
                        assert prior_cycles[launch][:2] == (0, 0)
                        assert prior_cycles[launch][2] is not None
                drain(event)
            final_history = history()
            close(child, events)
        exact = True

    final_admissions, final_journal = admissions(), journal()
    with running(operation, window, ground=True) as (child, events, event):
        assert history() == final_history
        assert read_collection_task(site, old.task_id) == task
        assert admissions() == final_admissions
        assert journal() == final_journal
        assert read_collection_history_task(site, ping_task) == ping_history
        assert original_ping_facts() == ping_facts
        assert original_ping_raw() == ping_raw
        raw_status = 409 if replace_before_claim == "receipt" else 200 if exact else 404
        assert _request(event, "GET", raw_route, scope(event, "requested_launch_id") | raw_scope)[0] == raw_status
        close(child, events)
