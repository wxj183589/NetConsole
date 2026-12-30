"""Cold-start exact Radio cycle evidence in an isolated Windows Product writer."""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
from queue import Queue
import sqlite3
import subprocess
import sys
from threading import Thread
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import mr_command_contract
from test_v2_native_launch_lifecycle_child import _HEADERS
from test_v2_product_cross_source_managed_drain import _seed
from test_v2_product_fit_ap_optical_managed_restart import _park_until_exit, _request, _serve_fixed_trackside
from test_v2_product_periodic_probe_managed_restart import _await
from test_v2_product_quick_ping_native_control import control_temp, windows_control  # noqa: F401
from test_v2_product_trackside_optical_parent_route import route_runtime  # noqa: F401


_OPERATION = "MR_RADIO_STATISTICS"
_ROUTE = "mr-radio-statistics"
_API = "/api/v2/integer"
_CYCLE = f"{_API}/catalog/mesh-cycle/{_ROUTE}"
_ADDRESS = "192.0.2.12"
_DOMAIN, _, _COMMAND, _ = mr_command_contract(_OPERATION, 2)
_RAW = (f"<MR>{_COMMAND}\n[Radio Statistics]\nRadio ID: 2\n\n"
        "TxFrameAllCnt: 12\nRxFrameAllBytes: 901\n<MR>\n").encode()


def _serve(operator, renderer, ids, boundary):
    from netconsole.backend import v2_product_mr_mesh_approval as approval
    from netconsole.backend import v2_product_runtime_admission as admission
    from netconsole.backend.v2_product_mr_mesh_dispatch import HostMrMeshDispatch

    @contextmanager
    def transport(slot, *, credential_provider, **_options):
        assert (slot.operation, slot.radio, slot.address) == (_OPERATION, 2, _ADDRESS)
        assert credential_provider(slot).slot == slot

        def send(command, **_kwargs):
            assert command == _COMMAND
            return _RAW.decode()

        yield SimpleNamespace(host=_ADDRESS, send_command_timing=send)

    def pause_before_facts(_self, projection, *, finalize_closed_task):
        assert finalize_closed_task and projection.slot.radio == 2
        _park_until_exit(operator.parent / "radio-raw-sealed")

    provision = admission.provision_finite_raw

    def fail_before_raw(*args, operation_directory, **kwargs):
        if operation_directory == _DOMAIN:
            raise OSError("synthetic MR Raw preparation failure")
        return provision(*args, operation_directory=operation_directory, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(approval, "open_native_mr_mesh_ssh_session", transport)
        if boundary == "after-raw":
            patch.setattr(HostMrMeshDispatch, "_publish_captured", pause_before_facts)
        elif boundary == "pre-dispatch-lock":
            patch.setattr(admission, "provision_finite_raw", fail_before_raw)
        return _serve_fixed_trackside(operator, renderer, (ids,), first=boundary is not None)


@contextmanager
def _running(operator, renderer, env, ids, label, *, boundary=None):
    entry = (
        "from pathlib import Path; import sys; "
        "from test_v2_product_mr_radio_cycle_managed_restart import _serve; "
        f"raise SystemExit(_serve(Path(sys.argv[1]), Path(sys.argv[2]), {ids!r}, {boundary!r}))"
    )
    log = operator.parent / f"{label}.log"
    events = Queue()
    with log.open("w", encoding="utf-8") as stderr, subprocess.Popen(
        [sys.executable, "-B", "-c", entry, str(operator), str(renderer)], env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True, encoding="utf-8",
    ) as child:
        def pump():
            for line in child.stdout:
                events.put(json.loads(line))
            events.put(None)

        reader = Thread(target=pump, daemon=True)
        reader.start()
        try:
            request = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                       "session_token": _HEADERS["x-netconsole-session"], "launch_id": "b" * 32}
            child.stdin.write(json.dumps(request) + "\n")
            child.stdin.flush()
            event = events.get(timeout=25)
            assert event and event["event"] == "listening", event
            assert event["runtime_mesh_cycle"] and _ROUTE in event["runtime_collection_operations"]

            def ready():
                try:
                    code, response = _request(event, "GET", _API + "/ready")
                except OSError:
                    return False
                return code == 200 and response["metadata_edit_enabled"]

            _await(ready)
            yield child, events, event
        except Exception as exc:
            exc.add_note(log.read_text(encoding="utf-8"))
            raise
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            reader.join(timeout=2)


@windows_control
@pytest.mark.parametrize("boundary", ["after-raw", "pre-dispatch-lock"])
def test_radio_cycle_cold_start_settles_original_round_without_automatic_dispatch(control_temp, route_runtime, boundary):  # noqa: F811
    source, _ = route_runtime
    device = source.register_device("Synthetic radio MR", kind="mr")
    address = source.register_management_address(device, "BACKUP", _ADDRESS)
    operator, renderer, env, site = _seed(control_temp, source)
    ids = (device, address)
    target = {"device_id": str(device), "address_id": str(address), "role": "BACKUP", "address": _ADDRESS, "radio": 2}

    def query(event, path=_CYCLE, method="GET", **params):
        return _request(event, method, path,
                        {"site_id": str(source.site_id), "requested_launch_id": event["launch_id"], **params})

    def rows(domain, sql, *args):
        with closing(sqlite3.connect((site / f"{domain}.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(sql, args).fetchall()

    def tasks():
        return rows("tasks", """SELECT t.task_id, a.session_id, t.state FROM tasks t
                    JOIN collection_admissions a ON a.task_id=t.task_id
                    JOIN sessions s ON s.task_id=t.task_id AND s.session_id=a.session_id
                    WHERE a.operation=? ORDER BY t.task_id""", _OPERATION)

    def cycle_rounds():
        return rows("tasks", """SELECT task_id,launch_id,cycle_id,round_number,address,radio,period_seconds,round_count
                    FROM mr_radio_statistics_cycle_rounds ORDER BY task_id""")

    def start(child, events, event, cycle_id):
        message = {"command": "start-mesh-cycle", "request_id": cycle_id, "site_id": str(source.site_id),
                   "launch_id": event["launch_id"], "operation": _ROUTE, "target": target, "period_seconds": 30}
        child.stdin.write(json.dumps(message) + "\n")
        child.stdin.flush()
        assert events.get(timeout=10) == {"event": "mesh-cycle-start", "request_id": cycle_id, "status": "accepted"}

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    admitted_only = boundary == "pre-dispatch-lock"
    with ExitStack() as held:
        child, events, first = held.enter_context(_running(operator, renderer, env, ids, "first", boundary=boundary))
        if admitted_only:
            reader = held.enter_context(closing(sqlite3.connect(
                (site / "history.sqlite3").as_uri() + "?mode=ro", uri=True, isolation_level=None,
            )))
            reader.execute("BEGIN")
            assert reader.execute("SELECT COUNT(*) FROM collection_history_index").fetchone() == (0,)
        start(child, events, first, "c" * 32)
        if admitted_only:
            _await(lambda: query(first)[1]["state"] == "drain_unconfirmed")
            code, draining = query(first, _CYCLE + "/stop", "POST", cycle_id="c" * 32)
            assert code == 202 and (draining["rounds_started"], draining["rounds_completed"]) == (1, 0)
        else:
            _await((operator.parent / "radio-raw-sealed").is_file)
        (task_id, session_id, state), = tasks()
        assert state == ("ADMITTED" if admitted_only else "RUNNING")
        assert cycle_rounds() == [(task_id, first["launch_id"], "c" * 32, 1, _ADDRESS, 2, 30, 1)]
        if not admitted_only:
            assert query(first)[1]["state"] == "running"
        assert rows("history", "SELECT COUNT(*) FROM collection_history_index WHERE task_id=?", task_id) == [(0,)]
        child.kill()
        assert child.wait(timeout=10) != 0

    raw_dir = site / "raw" / _DOMAIN / f"session-{session_id}"
    if admitted_only:
        assert not raw_dir.exists()
        receipt = receipt_hash = None
    else:
        receipt = (raw_dir / "1.receipt").read_bytes()
        assert (raw_dir / "1.raw").read_bytes() == _RAW
        receipt_hash = sha256(receipt).hexdigest()
    cold_state = "CANCELLED" if admitted_only else "RAW_ONLY"
    dynamic = (site / "dynamic.sqlite3").read_bytes()

    with _running(operator, renderer, env, ids, "cold") as (child, events, cold):
        assert cold["launch_id"] != first["launch_id"]
        code, idle = query(cold)
        assert code == 200 and idle["state"] == "idle" and idle["cycle_id"] is None and idle["rounds_started"] == 0
        assert tasks() == [(task_id, session_id, cold_state)]
        old_round, = cycle_rounds()
        assert old_round == (task_id, first["launch_id"], "c" * 32, 1, _ADDRESS, 2, 30, 1)
        history = rows("history", "SELECT session_id,outcome,fact_count,raw_receipt_sha256 FROM collection_history_index WHERE task_id=?", task_id)
        assert history == [(session_id, cold_state, None, receipt_hash)]
        assert rows("history", "SELECT COUNT(*) FROM mr_radio_statistics_facts") == [(0,)]
        assert (site / "dynamic.sqlite3").read_bytes() == dynamic
        if admitted_only:
            assert not raw_dir.exists()
        else:
            assert query(cold, f"{_API}/tasks/history/{task_id}/raw",
                         session_id=str(session_id), receipt_sha256=receipt_hash) == (200, _RAW)

        start(child, events, cold, "d" * 32)
        _await(lambda: query(cold)[1]["rounds_completed"] == 1)
        code, stopping = query(cold, _CYCLE + "/stop", "POST", cycle_id="d" * 32)
        assert code in (200, 202) and stopping["cycle_id"] == "d" * 32
        _await(lambda: query(cold)[1]["state"] == "stopped")
        _, (new_task, new_session, new_state) = tasks()
        assert new_task != task_id and new_session != session_id and new_state == "COMPLETED"
        assert cycle_rounds() == [old_round, (new_task, cold["launch_id"], "d" * 32, 1, _ADDRESS, 2, 30, 1)]
        assert rows("history", "SELECT COUNT(*) FROM mr_radio_statistics_facts") == [(2,)]
        close(child, events)

    with _running(operator, renderer, env, ids, "reopened") as (child, events, reopened):
        assert query(reopened)[1]["state"] == "idle"
        assert tasks() == [(task_id, session_id, cold_state), (new_task, new_session, "COMPLETED")]
        assert cycle_rounds() == [old_round, (new_task, cold["launch_id"], "d" * 32, 1, _ADDRESS, 2, 30, 1)]
        assert rows("history", "SELECT session_id,outcome,fact_count,raw_receipt_sha256 FROM collection_history_index WHERE task_id=?", task_id) == history
        if admitted_only:
            assert not raw_dir.exists()
        else:
            assert (raw_dir / "1.receipt").read_bytes() == receipt
        close(child, events)
