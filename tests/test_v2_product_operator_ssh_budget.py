"""Actual fixed Windows Product children with synthetic LLDP SSH and SQLite."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from queue import Queue
from threading import Event, Thread
from time import monotonic, sleep
import json
import os
import socket
import sqlite3
import subprocess
import sys

import pytest

from netconsole.core.v2_collection_resources import ResourceBudget
from netconsole.core.v2_integer_identity import decode_id
from netconsole.models.connection_target import ConnectionTarget
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_closed_collection_raw,
    read_collection_history_task,
    read_collection_task,
    validate_collection_history_tasks_binding,
)
from netconsole.services.terminal_transport_io import NativeDirectSshInteractiveTransport
from netconsole.services import v2_native_ssh_budget as budget
from test_v2_product_cross_source_managed_drain import _seed
from test_v2_product_fit_ap_optical_managed_restart import _request
from test_v2_product_quick_ping_native_control import _acl, control_temp, windows_control  # noqa: F401
from test_v2_product_trackside_optical_parent_route import _SWITCH_ID, route_runtime  # noqa: F401


_ROUTE = "/api/v2/integer/catalog/switch-lldp"
_API = "/api/v2/integer"
_PRIMARY_IP, _SECONDARY_IP = "192.0.2.33", "192.0.2.74"
_ENTRY = (
    "from pathlib import Path; import sys; from test_v2_product_operator_ssh_budget import _serve; "
    "raise SystemExit(_serve(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]))"
)


def _await_file(path, timeout=4):
    deadline = monotonic() + timeout
    while not path.is_file():
        if monotonic() >= deadline:
            raise TimeoutError(path)
        sleep(0.01)


def _serve(operator, renderer, identity):
    import netmiko
    from netconsole.backend.v2_persistent_catalog_child import serve_from_parent
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider, _bind_product_catalog_write_owner
    from test_v2_persistent_switch_lldp import _HEADER, _ROW, _END

    base = operator.parent
    endpoint = (_PRIMARY_IP if identity == "first" else _SECONDARY_IP, 22)
    try_reserve = budget._OperatorSshBudget.try_reserve

    def observe_contention(self):
        release = try_reserve(self)
        if release is None:
            (base / f"{identity}-waiting").touch()
        return release

    def connect(target, *, timeout):
        assert target == endpoint and timeout > 0, (target, endpoint)
        owned, peer = socket.socketpair()
        peers.callback(peer.close)
        (base / f"{identity}-dialled").touch()
        return owned

    class Host:
        RETURN = chr(10)
        protocol = "ssh"

        def __init__(self, *, host, sock, **_options):
            self.host, self.sock = host, sock

        def establish_connection(self):
            assert self.sock.fileno() != -1

        def write_channel(self, _text):
            pass

        def session_preparation(self):
            pass

        def clear_buffer(self, *, backoff):
            assert not backoff

        def disconnect(self):
            assert self.sock.fileno() == -1
            if identity == "first":
                (base / "first-awaiting-close").touch()
                _await_file(base / "confirm-first-close", timeout=12)
            (base / f"{identity}-native-closed").touch()

        def send_command_timing(self, _command, **_kwargs):
            if identity == "first":
                _await_file(base / "release-first", timeout=12)
                assert self.sock.fileno() != -1
            return (_HEADER + _ROW + _END).decode()

    with ExitStack() as peers, pytest.MonkeyPatch.context() as patch:
        patch.setattr(budget._OperatorSshBudget, "try_reserve", observe_contention)
        patch.setattr(netmiko, "ConnectHandler", Host)
        patch.setattr(socket, "create_connection", connect)
        return serve_from_parent(
            sys.stdin, sys.stdout, fixed_operator_directory=operator, bundled_renderer_root=renderer,
            allow_private_fit_ap_credential=True,
            product_approval_provider=ProductCollectorApprovalProvider(catalog_write_owner_factory=_bind_product_catalog_write_owner),
        )


@contextmanager
def _running(operator, renderer, env, identity, site=None):
    token = ("a" if identity == "first" else "b") * 32
    events = Queue()
    log_path = operator.parent / f"{identity}.log"
    with log_path.open("w", encoding="utf-8") as log, subprocess.Popen(
        [sys.executable, "-B", "-c", _ENTRY, str(operator), str(renderer), identity], env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
    ) as child:
        def pump():
            for line in child.stdout:
                events.put(json.loads(line))
            events.put(None)

        def private(message):
            child.stdin.write(json.dumps(message) + chr(10))
            child.stdin.flush()
            reply = events.get(timeout=5)
            assert reply["request_id"] == message["request_id"], reply
            return reply

        reader = Thread(target=pump, daemon=True)
        reader.start()
        wire = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                "session_token": token, "launch_id": token}
        if site is not None:
            wire["requested_site_id"] = site
        try:
            child.stdin.write(json.dumps(wire) + chr(10))
            child.stdin.flush()
            event = events.get(timeout=25)
            assert event and event["event"] == "listening", event
            assert "switch-lldp" in event["runtime_collection_operations"], event
            yield child, event, {"x-netconsole-session": token, "Content-Type": "application/json"}, private
            if child.poll() is None:
                child.stdin.close()
                assert child.wait(timeout=15) == 0
                assert events.get(timeout=5) == {"event": "closed"}
        except Exception as exc:
            exc.add_note(log_path.read_text(encoding="utf-8"))
            raise
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            reader.join(timeout=2)


def _prepare_dispatch(event, headers, private, site, target, token):
    request_id = token * 32
    approval = private({"command": "prepare-runtime-collection", "operation": "switch-lldp", "request_id": request_id,
                        "site_id": str(site), "launch_id": event["launch_id"], **target})
    assert approval["status"] == "prepared", approval
    received = private({"command": "provide-switch-lldp-credential", "request_id": request_id, "scope": approval["scope"],
                        "username": "fixture", "password": "synthetic", "port": 22})
    assert received["status"] == "accepted", received
    scope = {"site_id": str(site), "requested_launch_id": event["launch_id"], **target}
    return event, scope, headers | {"x-netconsole-switch-request": request_id}


@contextmanager
def _reserve_background_slots(operator):
    stop = Event()
    with budget.bind_operator_native_ssh_budget(operator), ExitStack() as leases:
        for _ in range(ResourceBudget().max_connections - 1):
            leases.callback(budget.reserve_native_ssh_slot(stop, wait=False))
        yield


def _assert_lldp_evidence(site, result, state, outcome):
    task_id, session_id = decode_id(result["task_id"]), decode_id(result["session_id"])
    task = read_collection_task(site, task_id)
    item = read_collection_history_task(site, task_id)
    assert (task.state, task.session_id) == (state, session_id)
    assert (item.session_id, item.outcome) == (session_id, outcome)
    validate_collection_history_tasks_binding(site, (item,))
    if outcome == "OBSERVED":
        raw_item, raw = read_closed_collection_raw(site, task_id)
        assert raw_item == item and raw and item.raw_locator
        return item, raw
    assert item.raw_locator is None
    return item, None


@windows_control
@pytest.mark.parametrize("force_exit", [False, True], ids=["native-close", "force-exit"])
def test_fixed_writers_share_ssh_budget(control_temp, route_runtime, record_property, force_exit):  # noqa: F811
    source, _ = route_runtime
    operator, renderer, env, primary_site = _seed(control_temp, source)
    base = operator.parent
    primary_id = source.site_id
    with closing(source._open("static")) as db:
        first_addr, = db.execute("SELECT address_id FROM management_addresses WHERE address=?", (_PRIMARY_IP,)).fetchone()
    with (
        _reserve_background_slots(operator),
        _running(operator, renderer, env, "first") as (first_process, first, first_headers, first_private),
    ):
        primary_scope = {"site_id": str(primary_id), "requested_launch_id": first["launch_id"]}
        status, created = _request(first, "POST", _API + "/catalog/sites", primary_scope,
                                   {"display_name": "Secondary synthetic", "confirmed": True}, first_headers)
        assert status == 200, created
        secondary_id = created["created_site_id"]
        with _running(operator, renderer, env, "second", secondary_id) as (second_process, second, second_headers, second_private):
            status, device = _request(second, "POST", _API + "/catalog/devices", {"site_id": str(secondary_id)},
                                      {"name": "Secondary switch", "kind": "switch", "org_id": None,
                                       "primary_address": _SECONDARY_IP, "backup_address": None}, second_headers)
            assert status == 200, device
            secondary_site = primary_site.parent / str(secondary_id)
            with closing(sqlite3.connect((secondary_site / "static.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
                address, = db.execute("SELECT address_id FROM management_addresses WHERE address=?", (_SECONDARY_IP,)).fetchone()
            first_target = {"device_id": str(_SWITCH_ID), "address_id": str(first_addr)}
            second_target = {"device_id": str(device["device_id"]), "address_id": str(address)}
            secondary_scope = {"site_id": str(secondary_id), "requested_launch_id": second["launch_id"]}
            status, saved = _request(second, "PUT", f"{_API}/catalog/devices/{device['device_id']}/archive-metadata", secondary_scope,
                                     {"vendor": "H3C", "model": None, "serial": None, "expected_updated_at_ns": None}, second_headers)
            assert status == 200, (status, saved)
            for event, site_id, headers, target in ((first, primary_id, first_headers, first_target),
                                                     (second, secondary_id, second_headers, second_target)):
                source_scope = {"site_id": str(site_id), "launch_id": event["launch_id"]}
                status, registered = _request(event, "POST", _API + "/runtime/local-source", source_scope, target, headers)
                assert status == 200 and registered["status"] == "registered", (status, registered)
            first_dispatch = _prepare_dispatch(first, first_headers, first_private, primary_id, first_target, "3")
            second_dispatch = _prepare_dispatch(second, second_headers, second_private, secondary_id, second_target, "4")

            def post(dispatch, suffix):
                event, scope, headers = dispatch
                return _request(event, "POST", _ROUTE + suffix, scope, headers=headers)

            with ThreadPoolExecutor(2) as workers:
                holder = workers.submit(post, first_dispatch, "/collect")
                try:
                    _await_file(base / "first-dialled")
                    waiter = workers.submit(post, second_dispatch, "/collect")
                    _await_file(base / "second-waiting")
                    assert not (base / "second-dialled").exists() and not holder.done()
                    status, stopped = post(second_dispatch, "/collect/stop")
                    assert status in {200, 202}, stopped
                    waiter.result(5)
                    assert not (base / "second-dialled").exists() and not holder.done()
                    successor = _prepare_dispatch(second, second_headers, second_private, secondary_id, second_target, "5")
                    (base / "second-waiting").unlink()
                    waiter = workers.submit(post, successor, "/collect")
                    _await_file(base / "second-waiting")
                    if force_exit:
                        first_process.kill()
                        assert first_process.wait(timeout=5) != 0
                        with pytest.raises(OSError):
                            holder.result(5)
                    else:
                        (base / "release-first").touch()
                        _await_file(base / "first-awaiting-close")
                        (base / "second-waiting").unlink()
                        _await_file(base / "second-waiting")
                        assert not (base / "second-dialled").exists()
                        (base / "confirm-first-close").touch()
                        status, observed = holder.result(5)
                        assert status == 200 and observed["status"] == "observed", (status, observed)
                    _await_file(base / "second-dialled")
                    status, observed = waiter.result(5)
                    assert second_process.poll() is None and status == 200 and observed["status"] == "observed", (status, observed)
                    assert observed["task_id"] != stopped["task_id"]
                    record_property("sites", f"{primary_id}/{secondary_id}")
                    record_property("native_slot_capacity", ResourceBudget().max_connections)
                finally:
                    (base / "release-first").touch(exist_ok=True)
                    (base / "confirm-first-close").touch(exist_ok=True)
        secondary = _ReadOnlySite(secondary_site, decode_id(secondary_id), Event())
        _assert_lldp_evidence(secondary, stopped, "CANCELLED", "CANCELLED")
        item, raw = _assert_lldp_evidence(secondary, observed, "COMPLETED", "OBSERVED")
        with _running(operator, renderer, env, "second", secondary_id) as (_, cold, cold_headers, _):
            assert cold["launch_id"] != second["launch_id"]
            cold_scope = {"site_id": str(secondary_id), "requested_launch_id": cold["launch_id"]}
            status, tasks = _request(cold, "GET", _API + "/tasks/history",
                                     cold_scope | second_target | {"operation": "SWITCH_LLDP", "role": "PRIMARY"},
                                     headers=cold_headers)
            assert status == 200, tasks
            assert {(row["task_id"], row["session_id"], row["state"]) for row in tasks["items"]} == {
                (stopped["task_id"], stopped["session_id"], "CANCELLED"),
                (observed["task_id"], observed["session_id"], "COMPLETED"),
            }
            raw_scope = cold_scope | {"session_id": item.session_id, "receipt_sha256": item.raw_receipt_sha256}
            status, downloaded = _request(cold, "GET", f"{_API}/tasks/history/{item.task_id}/raw",
                                          raw_scope, headers=cold_headers)
            assert status == 200 and downloaded == raw, (status, downloaded)


@windows_control
def test_operator_budget_preserves_default_capacity_and_private_native_identity(control_temp, monkeypatch):  # noqa: F811
    _acl(control_temp)
    stop = Event()
    lock_path = control_temp / budget._LOCK_FILE
    with budget.bind_operator_native_ssh_budget(control_temp):
        assert lock_path.stat().st_size == 0
        with ExitStack() as leases:
            assert ResourceBudget().max_connections == 16
            for _ in range(16):
                release = budget.reserve_native_ssh_slot(stop, wait=False)
                leases.callback(release)
            monkeypatch.setattr(socket, "create_connection", lambda *_args, **_kwargs: pytest.fail("terminal dialled"))
            terminal = NativeDirectSshInteractiveTransport(ConnectionTarget(
                "ssh", "hp_comware", _PRIMARY_IP, 22, "fixture", "synthetic",
            ))
            with pytest.raises(RuntimeError, match="budget unavailable"):
                terminal.connect(80, 24)
            with pytest.raises(OSError) as denied:
                lock_path.open("wb")
            assert denied.value.winerror == 32 or denied.value.errno == 13
            with pytest.raises(OSError) as denied:
                lock_path.rename(lock_path.with_suffix(".moved"))
            assert denied.value.winerror == 32
            with ThreadPoolExecutor(1) as worker:
                worker.submit(release).result(3)
            leases.callback(budget.reserve_native_ssh_slot(stop, wait=False))
            release()  # The old lease cannot release the next connection's slot.
            with pytest.raises(RuntimeError, match="budget unavailable"):
                budget.reserve_native_ssh_slot(stop, wait=False)
    assert budget._operator_budget is None


@windows_control
def test_fixed_backend_rejects_damaged_budget_before_consuming_launch(control_temp, route_runtime):  # noqa: F811
    source, _ = route_runtime
    operator, renderer, env, _ = _seed(control_temp, source)
    lock_path = operator / budget._LOCK_FILE
    lock_path.write_bytes(b"altered")
    handoff = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
               "session_token": "a" * 32, "launch_id": "a" * 32}
    child = subprocess.run(
        [sys.executable, "-B", "-c", _ENTRY, str(operator), str(renderer), "first"],
        input=json.dumps(handoff) + "\n", env=env, capture_output=True, encoding="utf-8", timeout=20,
    )
    assert child.returncode == 1 and json.loads(child.stdout) == {"event": "startup-blocked"}, child.stderr
    assert lock_path.read_bytes() == b"altered"
    assert not list(operator.rglob("*-consumed.proof"))
    assert not (operator.parent / "first-dialled").exists()
    lock_path.unlink()
    with _running(operator, renderer, env, "first"):
        assert lock_path.stat().st_size == 0


@windows_control
@pytest.mark.parametrize("damaged", ["nonempty", "hard-link", "directory", "foreign-dacl"])
def test_operator_budget_rejects_damaged_lock(control_temp, damaged):  # noqa: F811
    _acl(control_temp)
    lock_path = control_temp / budget._LOCK_FILE
    if damaged == "directory":
        lock_path.mkdir()
    else:
        lock_path.write_bytes(b"altered" if damaged == "nonempty" else b"")
        if damaged == "hard-link":
            os.link(lock_path, control_temp / "alias.lock")
        if damaged == "foreign-dacl":
            _acl(lock_path, shared=True)
    with pytest.raises((OSError, ValueError)):
        with budget.bind_operator_native_ssh_budget(control_temp):
            pytest.fail("damaged operator budget was enabled")
    assert budget._operator_budget is None
