"""Managed Backend exit with a committed trackside parent cancellation."""

from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
from queue import Queue
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector_lease
from netconsole.application.rail_transit import v2_persistent_ac_resources as ac_raw
from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap_target
from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical_raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as ac_capture
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend import v2_product_ac_resources_approval as ac_approval
from netconsole.backend import v2_product_fit_ap_optical_approval as optical_approval
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_ssh_credentials as ssh
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
from netconsole.repositories.v2_parent_child_journal import read_parent_journal
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history, read_collection_history_task, read_collection_raw_evidence, read_collection_task,
    read_unfinished_collection_admissions_page,
)
from test_v2_native_launch_lifecycle_child import _HEADERS, _LAUNCH, _process
from test_v2_product_runtime_ac_resources import _OUTPUTS
from test_v2_product_quick_ping_native_control import _acl, control_temp
from test_v2_product_trackside_optical_parent_route import route_runtime


class _FixtureHandles:
    """Emulate Windows pin identities for the child-owned synthetic tree."""

    @staticmethod
    def identity(path):
        return sha256(str(path).encode()).digest()[:16]

    def open_checked(self, path, _held, *, directory=False, **_options):
        if not path.exists():
            raise FileNotFoundError(path)
        assert path.is_dir() == directory and not path.is_symlink()
        return path, SimpleNamespace(volume=11, file_id=self.identity(path))

    def create_empty_raw_slot(self, path, held):
        path.touch(exist_ok=False)
        return self.open_checked(path, held)

    def snapshot_length(self, path, limit):
        size = path.stat().st_size
        if size > limit:
            raise ValueError("fixture read exceeds the native bound")
        return size

    def read_snapshot(self, path, length):
        return path.read_bytes()[:length]

    def snapshot_chunks(self, path, length):
        yield self.read_snapshot(path, length)


def _prepare_trackside(patch, fixture):
    receipt, selection = fixture.receipt, fixture.selection
    site = PersistentIntegerSite(receipt.root, receipt.site_id)
    line = site.register_organization("Synthetic line", "line")
    site.register_site_profile("Synthetic trackside site", line)
    ac_id = site.register_device("synthetic AC", kind="ac")
    ap_id = site.register_device("synthetic trackside AP", kind="fit_ap")
    site.enroll_fit_ap(ap_id, ac_id)
    ac_address = site.register_management_address(ac_id, "PRIMARY", "192.0.2.44")
    ap_address = site.register_management_address(ap_id, "PRIMARY", "192.0.2.12")
    (fixture.directory / admission._GUARD).touch()
    driver = _FixtureHandles()

    def native(path, file_id):
        return SimpleNamespace(api=driver, acl=SimpleNamespace(check=lambda *_a, **_kw: None),
                               volume_id=receipt.root_volume_id, file_id=file_id, canonical_root=path)

    @contextmanager
    def pin_root(path):
        assert path == receipt.root
        yield native(path, receipt.root_file_id)

    @contextmanager
    def pin_control(path):
        assert path == fixture.control
        yield native(path, selection.location.file_id)

    @contextmanager
    def reserve(reservation, *, approved_static_file_id, **_options):
        assert reservation.enrollment == fixture.slot.reservation.enrollment
        assert approved_static_file_id == driver.identity(fixture.directory / "static.sqlite3").hex()
        broker = reservation.runtime_guard
        closed = Event()
        with broker.hold(reservation) if broker else nullcontext():
            try:
                yield _ReadOnlySite(fixture.directory, receipt.site_id, closed,
                                    _transaction_gate=broker.transaction_gate if broker else None)
            finally:
                closed.set()

    def write(path, payload):
        path.write_bytes(payload)

    patch.setattr(admission, "read_approved_catalog_receipt", lambda *_a, **_kw: receipt)
    patch.setattr(admission, "_write_marker_handle", write)
    patch.setattr(collector_lease, "pin_persistent_windows_root", pin_root)
    for module in (admission, optical_raw, optical_approval, ac_raw, ac_approval):
        patch.setattr(module, "pin_persistent_windows_root", pin_root)
        patch.setattr(module, "_reserve_persistent_v2_collector", reserve)
    for module in (local_source, ssh):
        patch.setattr(module, "_protected_profile", pin_control)
        patch.setattr(module, "_write_marker_handle", write)
    for module in (fit_ap_target, optical_raw, ac_raw, ac_capture):
        patch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    for module in (optical_raw, ac_raw):
        original_publish = module._publish_approved_empty_pair
        patch.setattr(module, "_publish_approved_empty_pair", _with_fixture_flush(original_publish, write))

    vault = {}

    def protect(payload, entropy):
        digest = sha256(payload + entropy).digest()
        vault[digest, entropy] = payload
        return digest

    patch.setattr(ssh, "protect_windows_data", protect)
    patch.setattr(ssh, "unprotect_windows_data", lambda payload, entropy: vault[payload, entropy])
    seed = admission.ProductRuntimeAdmission(selection, receipt, _LAUNCH)
    seed.register_local_source(ap_id, ap_address)
    store = ssh.ProductSshCredentialStore(seed)
    configuration = ssh.SshConfiguration(22, "fixture", "synthetic")
    store.save(ac_id, ac_address, configuration)
    store.save(ap_id, ap_address, configuration)

    _patch_transport(patch)


def _patch_transport(patch, *, unconfirmed=True, park_second_capture=None, unconfirmed_second=False,
                     park_batch_capture=None):
    captures = 0
    batch_captures = 0

    @contextmanager
    def optical_transport(slot, *, credential_provider, **_options):
        nonlocal captures, batch_captures
        assert credential_provider(slot.target).target == slot.target

        def send(command, **_kwargs):
            assert command == "display transceiver diagnosis interface"
            return ("GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
                    "Current diagnostic parameters:\r\n"
                    "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
                    "43       3.31       6.10     -7.55         -6.09\r\n")

        yield SimpleNamespace(host=slot.target.approved_address, send_command_timing=send)
        captures += 1
        if park_batch_capture is not None and slot.target.approved_address == "192.0.2.13":
            batch_captures += 1
            if batch_captures == 2:
                _park_until_exit(park_batch_capture)
        if park_second_capture is not None and captures == 2:
            _park_until_exit(park_second_capture)
        if unconfirmed or (unconfirmed_second and captures == 2):
            raise HostFitApSshCloseUnconfirmed("synthetic close pending", lambda: False)

    @contextmanager
    def ac_transport(slot, *, credential_provider, **_options):
        assert credential_provider(slot).slot == slot
        yield SimpleNamespace(host="192.0.2.44", send_command_timing=lambda command, **_kw: _OUTPUTS[command])

    patch.setattr(optical_approval, "open_native_fit_ap_ssh_session", optical_transport)
    patch.setattr(ac_approval, "open_native_ac_resource_ssh_session", ac_transport)


def _park_until_exit(marker):
    marker.touch(exist_ok=False)
    Event().wait(timeout=25)
    pytest.fail("optical fixture did not terminate the parked Backend")


def _with_fixture_flush(publish, write):
    def publish_with_fixture_flush(*args, **kwargs):
        return publish(*args, **kwargs, write_and_flush=write)
    return publish_with_fixture_flush


def _request(event, method, path, query=None, body=None, headers=_HEADERS, *, expect_no_store=False):
    connection = http.client.HTTPConnection("127.0.0.1", event["port"], timeout=5)
    try:
        connection.request(method, path + ("?" + urlencode(query) if query else ""),
                           body=json.dumps(body) if body is not None else None, headers=headers)
        reply = connection.getresponse()
        payload = reply.read()
        if expect_no_store:
            assert reply.getheader("Cache-Control") == "no-store"
        if (reply.getheader("Content-Type") or "").startswith("application/json"):
            payload = json.loads(payload)
        return reply.status, payload
    finally:
        connection.close()


def _retained_files(directory, control):
    return {path: sha256(path.read_bytes()).hexdigest()
            for path in (*directory.rglob("*"), *control.rglob("*")) if path.is_file()}


def test_managed_exit_retains_trackside_parent_cancel_and_optical_raw(tmp_path):
    folder = tmp_path / "managed-trackside"
    folder.mkdir()
    source = Path(__file__).resolve().parents[1]
    directory = folder / "fixture" / "12"
    control = folder / "synthetic-operator-control"
    closed = control / f"product-native-launch-{_LAUNCH}-closed.proof"
    consumed = control / f"product-native-launch-{_LAUNCH}-consumed.proof"
    base = "/api/v2/integer"
    parent = base + "/catalog/fit-ap-optical/parent"
    site = _ReadOnlySite(directory, 12, Event())

    with _process(folder, source, True, prepare=_prepare_trackside) as (process, _, event):
        assert event["launch_id"] == _LAUNCH and consumed.is_file()
        scope = {"site_id": "12", "requested_launch_id": event["launch_id"]}
        code, started = _request(event, "POST", parent + "/start", scope, {"role": "PRIMARY", "ap_name": "synthetic trackside AP"},
                                 _HEADERS | {"Idempotency-Key": "c" * 32, "Content-Type": "application/json"})
        assert code == 202, started
        parent_id = int(started["parent_task_id"])
        parent_scope = scope | {"parent_task_id": str(parent_id)}
        deadline = monotonic() + 10
        while True:
            code, detail = _request(event, "GET", parent + "/status", parent_scope)
            assert code == 200, detail
            child, = (item for item in detail["items"] if item["kind"] == "FIT_AP_OPTICAL")
            if child["state"] == "drain_unconfirmed":
                break
            assert detail["status"] != "failed" and monotonic() < deadline, detail
            sleep(0.025)

        code, stopped = _request(event, "POST", parent + "/stop", parent_scope)
        assert code == 200 and stopped["status"] == "drain_unconfirmed", stopped
        task_id, session_id = int(child["task_id"]), int(child["session_id"])
        journal = read_parent_journal(site, parent_id)
        history, raw, receipt = read_collection_raw_evidence(site, task_id)
        assert journal.cancel_intent
        assert (history.task_id, history.session_id, history.outcome, history.raw_receipt_sha256) == (
            task_id, session_id, "DRAIN_UNCONFIRMED", sha256(receipt).hexdigest(),
        )
        assert b"-7.55" in raw
        code, unified = _request(event, "POST", base + "/unattended/stop", {
            "site_id": "12", "launch_id": event["launch_id"],
        })
        assert (code, unified["state"]) == (202, "DRAIN_PENDING"), unified
        assert read_parent_journal(site, parent_id) == journal
        original_pid = process.pid
        process.kill()
        assert process.wait(timeout=10) != 0
        assert not closed.exists()

    retained = _retained_files(directory, control)
    with _process(folder, source, False) as (process, events, event):
        assert process.pid != original_pid and event["launch_id"] != _LAUNCH
        scope = {"site_id": "12", "requested_launch_id": event["launch_id"]}
        code, ready = _request(event, "GET", base + "/ready")
        assert code == 200 and ready["launch_fallback_reason"] == "PRIOR_LAUNCH_CLOSE_PROOF_MISSING", ready
        assert not ready["write_enabled"] and not ready["metadata_edit_enabled"]
        parent_scope = scope | {"parent_task_id": str(parent_id)}
        code, current = _request(event, "GET", parent + "/current", scope)
        assert code == 200 and current["status"] == "drain_unconfirmed", current
        assert (str(current["site_id"]), current["launch_id"], int(current["parent_task_id"])) == (
            scope["site_id"], scope["requested_launch_id"], parent_id,
        )
        resumed_child, = (item for item in current["items"] if item["kind"] == "FIT_AP_OPTICAL")
        assert (int(resumed_child["task_id"]), int(resumed_child["session_id"]),
                resumed_child["state"], resumed_child["raw_receipt_sha256"]) == (
            task_id, session_id, "drain_unconfirmed", history.raw_receipt_sha256,
        )
        assert _request(event, "GET", parent + "/status", parent_scope) == (200, current)
        assert _request(event, "GET", parent + "/status", parent_scope | {"site_id": "13"})[0] == 409
        assert _request(event, "GET", parent + "/status", parent_scope | {"requested_launch_id": _LAUNCH})[0] == 409
        assert _request(event, "GET", parent + "/status", parent_scope | {"parent_task_id": str(task_id)},
                        expect_no_store=True)[0] == 404
        assert _request(event, "GET", parent + "/status", parent_scope, headers={})[0] == 401
        assert _request(event, "POST", parent + "/stop", parent_scope)[0] == 404
        code, page = _request(event, "GET", base + "/tasks/history", scope | {"operation": "FIT_AP_OPTICAL"})
        assert code == 200, page
        row, = page["items"]
        assert (int(row["task_id"]), int(row["session_id"]), row["outcome"], row["raw_receipt_sha256"]) == (
            task_id, session_id, "DRAIN_UNCONFIRMED", None,
        )
        raw_scope = scope | {"session_id": str(session_id), "receipt_sha256": history.raw_receipt_sha256}
        assert _request(event, "GET", f"{base}/tasks/history/{task_id}/raw", raw_scope)[0] == 409
        unified_scope = {"site_id": "12", "launch_id": event["launch_id"]}
        code, unified = _request(event, "GET", base + "/unattended/status", unified_scope)
        assert (code, unified["state"], unified["availability"], unified["aggregate_start_available"],
                unified["prior_trackside_drain_unconfirmed"]) == (200, "DRAIN_PENDING", "EMPTY", False, True), unified
        assert not any(owner["configured"] for owner in unified["owners"].values())
        assert _request(event, "POST", base + "/unattended/stop", unified_scope) == (202, unified)
        assert _request(event, "POST", base + "/unattended/stop", unified_scope) == (202, unified)
        assert read_parent_journal(site, parent_id) == journal
        assert read_collection_raw_evidence(site, task_id) == (history, raw, receipt)
        process.stdin.close()
        assert process.wait(timeout=15) == 0
        assert json.loads(events.get(timeout=5)) == {"event": "closed"}

    assert not closed.exists()
    assert _retained_files(directory, control) == retained

    # Break only the synthetic attempt identity after proving the normal restart retained every file.
    with closing(sqlite3.connect(directory / "tasks.sqlite3")) as db, db:
        changed = db.execute(
            "UPDATE parent_child_attempts SET generation_id=generation_id+1 "
            "WHERE parent_task_id=? AND owner_task_id=? AND owner_session_id=?",
            (parent_id, task_id, session_id),
        )
        assert changed.rowcount == 1

    retained_with_mismatch = _retained_files(directory, control)
    with _process(folder, source, False) as (process, events, event):
        scope = {"site_id": "12", "requested_launch_id": event["launch_id"]}
        unavailable = (409, {"detail": "persisted parent status unavailable"})
        assert _request(event, "GET", parent + "/current", scope, expect_no_store=True) == unavailable
        assert _request(event, "GET", parent + "/status", scope | {"parent_task_id": str(parent_id)},
                        expect_no_store=True) == unavailable
        code, unified = _request(event, "POST", base + "/unattended/stop", {
            "site_id": "12", "launch_id": event["launch_id"],
        }, expect_no_store=True)
        assert (code, unified["state"], unified["prior_trackside_drain_unconfirmed"]) == (202, "DRAIN_PENDING", True)
        process.stdin.close()
        assert process.wait(timeout=15) == 0
        assert json.loads(events.get(timeout=5)) == {"event": "closed"}
    assert _retained_files(directory, control) == retained_with_mismatch


def _patch_switch_transport(patch, interrupted):
    from netconsole.application.rail_transit.v2_persistent_switch_ports import _COMMANDS
    from netconsole.backend import v2_product_switch_lldp_approval, v2_product_switch_ports_approval
    from test_v2_persistent_switch_lldp import _HEADER, _ROW, _END
    from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL

    def session_for(operation, outputs):
        captures = 0

        @contextmanager
        def session(slot, *, credential_provider, **_options):
            nonlocal captures
            assert credential_provider(slot).slot == slot
            captures += 1
            yield SimpleNamespace(host=slot.approved_address, send_command_timing=lambda command, **kw: outputs[command])
            if interrupted == operation and captures == 2:
                raise HostFitApSshCloseUnconfirmed("synthetic switch close pending", lambda: False)

        return session

    patch.setattr(v2_product_switch_ports_approval, "open_native_switch_ssh_session", session_for(
        "SWITCH_PORT_INVENTORY", dict(zip(_COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True)),
    ))
    patch.setattr(v2_product_switch_lldp_approval, "open_native_switch_ssh_session", session_for(
        "SWITCH_LLDP", {_COMMANDS[1]: (_HEADER + _ROW + _END).decode()},
    ))


def _serve_fixed_trackside(operator, renderer, resources, *, first, switch_kind=None, standalone=None,
                           ordinary_batch=False, resident=False):
    from netconsole.backend.v2_persistent_catalog_child import serve_from_parent
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider, _bind_product_catalog_write_owner

    with pytest.MonkeyPatch.context() as patch:
        if switch_kind:
            _patch_switch_transport(patch, switch_kind if first else None)
        else:
            park = operator.parent / "standalone-optical-captured" if standalone == "RAW_ONLY" and first else None
            batch_park = operator.parent / "batch-optical-captured" if ordinary_batch and first else None
            _patch_transport(patch, unconfirmed=first and not standalone and not ordinary_batch and not resident,
                             park_second_capture=park, unconfirmed_second=first and (standalone == "FAILED" or resident),
                             park_batch_capture=batch_park)
        if ordinary_batch and first:
            from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator

            provide = ProductRuntimeOpticalCoordinator.provide

            def park_before_dispatch(self, request_id, scope, port, username, password):
                if scope["address"] == "192.0.2.15":
                    _park_until_exit(operator.parent / "batch-optical-admitted")
                return provide(self, request_id, scope, port, username, password)

            patch.setattr(ProductRuntimeOpticalCoordinator, "provide", park_before_dispatch)
        if first:
            initializer = admission.ProductRuntimeAdmission.__init__

            def seed(runtime, *args, **kwargs):
                initializer(runtime, *args, **kwargs)
                runtime.register_local_source(*resources[-1])
                store = ssh.ProductSshCredentialStore(runtime)
                configuration = ssh.SshConfiguration(22, "fixture", "synthetic")
                for device_id, address_id in resources:
                    store.save(device_id, address_id, configuration)

            patch.setattr(admission.ProductRuntimeAdmission, "__init__", seed)
        return serve_from_parent(
            sys.stdin, sys.stdout, fixed_operator_directory=operator, bundled_renderer_root=renderer,
            allow_private_fit_ap_credential=True,
            product_approval_provider=ProductCollectorApprovalProvider(catalog_write_owner_factory=_bind_product_catalog_write_owner),
        )


def _assert_fixed_standalone_recovery(running, control, site, resources, recovered_state):
    base = "/api/v2/integer"
    route = f"{base}/catalog/fit-ap-optical"
    (ac, _), (ap, address) = resources

    def scope(event):
        return {"site_id": str(site.site_id), "requested_launch_id": event["launch_id"]}

    def ap_scope(event):
        return scope(event) | {"fit_ap_id": str(ap), "address_id": str(address)}

    def private(child, events, message):
        child.stdin.write(json.dumps(message) + "\n")
        child.stdin.flush()
        reply = events.get(timeout=10)
        assert reply["request_id"] == message["request_id"], reply
        return reply

    def prepare(child, events, event, request_id):
        prepared = private(child, events, {
            "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": request_id,
            "site_id": str(site.site_id), "launch_id": event["launch_id"],
            "device_id": str(ap), "address_id": str(address),
            "optical_selection": {"ac_id": str(ac), "assignment_period": "0", "role": "PRIMARY", "address": "192.0.2.12"},
        })
        assert prepared["status"] == "prepared", prepared
        credential = private(child, events, {
            "command": "provide-fit-ap-credential", "request_id": request_id,
            "scope": prepared["scope"], "username": "fixture", "password": "synthetic", "port": 22,
        })
        assert credential["status"] == "accepted", credential
        return _HEADERS | {"x-netconsole-optical-request": request_id}

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    with running(True) as (child, events, event):
        assert "fit-ap" in event["runtime_collection_operations"], event
        deadline = monotonic() + 8
        while True:
            try:
                status, ready = _request(event, "GET", base + "/ready")
                assert status == 200 and ready["metadata_edit_enabled"], ready
                break
            except ConnectionRefusedError:
                if monotonic() >= deadline:
                    raise
                sleep(0.025)
        headers = prepare(child, events, event, "8" * 32)
        status, initial = _request(event, "POST", route + "/collect", ap_scope(event), headers=headers)
        assert status == 200 and initial["status"] == "observed", initial
        status, before = _request(event, "GET", route, ap_scope(event))
        assert status == 200 and len(before["items"]) == 1 and int(before["items"][0]["ac_id"]) == ac, before
        headers = prepare(child, events, event, "9" * 32)
        returned = Queue()

        def collect_interrupted():
            try:
                returned.put(_request(event, "POST", route + "/collect", ap_scope(event), headers=headers))
            except OSError as error:
                returned.put(error)

        thread = Thread(target=collect_interrupted, daemon=True)
        thread.start()
        marker = control / "standalone-optical-captured"
        deadline = monotonic() + 10
        if recovered_state == "FAILED":
            status, result = returned.get(timeout=10)
            assert status == 503, result
            interrupted, = (item for item in read_collection_history(
                site, operation="FIT_AP_OPTICAL", device_id=ap, address_id=address, limit=4,
            ) if item.outcome == "DRAIN_UNCONFIRMED")
        else:
            while not marker.exists() and monotonic() < deadline and returned.empty():
                sleep(0.025)
            assert marker.exists(), returned.get_nowait() if not returned.empty() else "Raw was not sealed"
            interrupted, = read_unfinished_collection_admissions_page(site, operation="FIT_AP_OPTICAL", limit=4)
        assert (interrupted.device_id, interrupted.address_id, interrupted.role) == (ap, address, "PRIMARY")
        assert read_collection_task(site, interrupted.task_id).state == (
            "DRAIN_UNCONFIRMED" if recovered_state == "FAILED" else "RUNNING"
        )
        folder = site.directory / "raw" / "fit_ap_optical" / f"session-{interrupted.session_id}"
        raw, receipt = (folder / "1.raw").read_bytes(), (folder / "1.receipt").read_bytes()
        assert raw and receipt
        child.kill()
        assert child.wait(timeout=10) != 0
        thread.join(timeout=5)
        assert not thread.is_alive()

    original_path = f"{base}/tasks/history/{interrupted.task_id}/raw"
    raw_identity = {"session_id": str(interrupted.session_id), "receipt_sha256": sha256(receipt).hexdigest()}
    with running(False) as (child, events, event):
        status, ready = _request(event, "GET", base + "/ready")
        assert status == 200 and ready["metadata_edit_enabled"], ready
        old = read_collection_task(site, interrupted.task_id)
        assert (old.state, old.outcome, old.session_id) == (recovered_state, recovered_state, interrupted.session_id), old
        history, retained, sealed = read_collection_raw_evidence(site, interrupted.task_id)
        if recovered_state == "FAILED":
            assert history == replace(interrupted, outcome="FAILED")
        assert (history.device_id, history.address_id, history.role, history.source_id, history.generation_id) == (
            ap, address, interrupted.role, interrupted.source_id, interrupted.generation_id,
        )
        assert (retained, sealed) == (raw, receipt)
        assert _request(event, "GET", original_path, scope(event) | raw_identity) == (200, raw)
        assert _request(event, "GET", original_path, scope(event) | raw_identity | {"session_id": "99999"})[0] == 409
        status, after = _request(event, "GET", route, ap_scope(event))
        assert status == 200 and after["items"] == before["items"], after
        headers = prepare(child, events, event, "7" * 32)
        status, fresh = _request(event, "POST", route + "/collect", ap_scope(event), headers=headers)
        assert status == 200 and fresh["status"] == "observed" and int(fresh["task_id"]) != old.task_id, fresh
        assert read_collection_task(site, int(fresh["task_id"])).state == "COMPLETED"
        close(child, events)

    with running(False) as (child, events, event):
        assert _request(event, "GET", original_path, scope(event) | raw_identity) == (200, raw)
        assert read_collection_task(site, interrupted.task_id) == old
        assert read_collection_task(site, int(fresh["task_id"])).state == "COMPLETED"
        assert not read_unfinished_collection_admissions_page(site, operation="FIT_AP_OPTICAL", limit=4)
        close(child, events)


def _assert_fixed_resident_recovery(running, control, site, resources, *, tamper):
    from netconsole.repositories.v2_parent_child_journal import read_parent_children

    base = "/api/v2/integer"
    ground = base + "/unattended"
    parent = base + "/catalog/fit-ap-optical/parent"
    headers = _HEADERS | {"Content-Type": "application/json", "Idempotency-Key": "5" * 32}
    (ac, ac_address), (ap, address) = resources
    plan = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [], "syslog": False,
            "period_seconds": 3, "fit_ap_optical_targets": [{
                "device_id": str(ap), "address_id": str(address), "ac_id": str(ac), "ac_address_id": str(ac_address),
                "role": "PRIMARY", "address": "192.0.2.12", "ac_address": "192.0.2.44",
            }]}

    def scope(event):
        return {"site_id": str(site.site_id), "launch_id": event["launch_id"]}

    def status(event):
        code, result = _request(event, "GET", ground + "/status", scope(event))
        assert code == 200, result
        return result

    def rounds():
        with closing(sqlite3.connect((site.directory / "tasks.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='resident_optical_rounds'").fetchone() is None:
                return []
            return db.execute("""SELECT cycle_id,round_number,parent_task_id,aggregate_state
                FROM resident_optical_rounds JOIN parent_task_journals USING(parent_task_id)
                ORDER BY parent_task_id""").fetchall()

    def await_value(probe, *, timeout=15):
        deadline = monotonic() + timeout
        while not (value := probe()):
            assert monotonic() < deadline, "native optical condition did not settle"
            sleep(0.025)
        return value

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    with running(True) as (child, _, event):
        code, ready = _request(event, "GET", base + "/ready")
        assert code == 200 and ready["metadata_edit_enabled"], ready
        code, saved = _request(event, "PUT", ground + "/plan", scope(event), headers=headers,
                               body={"plan": plan, "expected_revision": None, "syslog_revision": None})
        assert code == 200, saved
        persisted, = saved["plan"]["fit_ap_optical_targets"]
        assert {key: persisted[key] for key in plan["fit_ap_optical_targets"][0]} == plan["fit_ap_optical_targets"][0]
        assert persisted["state"] == "READY"
        code, started = _request(event, "POST", ground + "/start", scope(event), headers=headers,
                                 body=plan | {"syslog_revision": None})
        assert code == 202, started
        try:
            await_value(lambda: status(event)["cycle"]["fault"] == "OPTICAL_ROUND_UNCONFIRMED")
            before = rounds()
            assert len(before) == 2
        except AssertionError as error:
            pytest.fail(f"{error}: {rounds()}\n{status(event)}\n{(control / 'first.log').read_text(encoding='utf-8')}")
        assert before[0][0] == before[1][0] and before[0][1] == 1 and before[0][-1] == "SUCCEEDED", before
        assert before[1][1] == 2
        ap_child, = [item for item in read_parent_children(site, before[1][2]) if item.identity.child_kind == "FIT_AP_OPTICAL"]
        attempt = ap_child.latest_attempt
        history, payload, receipt = read_collection_raw_evidence(site, attempt.owner_task_id)
        assert history.outcome == "DRAIN_UNCONFIRMED" and payload and receipt
        child.kill()
        assert child.wait(timeout=10) != 0

    raw_file = site.directory / "raw" / "fit_ap_optical" / f"session-{attempt.owner_session_id}" / "1.raw"
    if tamper:
        original = raw_file.read_bytes()
        raw_file.write_bytes(original + b"changed")
    with running(False) as (child, events, event):
        code, ready = _request(event, "GET", base + "/ready")
        assert code == 200 and not ready.get("launch_fallback_reason"), ready
        assert _request(event, "GET", ground + "/plan", scope(event)) == (200, saved | {"launch_id": event["launch_id"]})
        if tamper:
            blocked = status(event)
            assert blocked["cycle"]["fault"] == "RESIDENT_OPTICAL_RECOVERY_BLOCKED" and rounds() == before
            assert _request(event, "POST", ground + "/start", scope(event), headers=headers,
                            body=plan | {"syslog_revision": None})[0] == 409
            assert _request(event, "POST", ground + "/stop", scope(event))[0] == 202
            assert child.poll() is None and rounds() == before
            child.kill()
            assert child.wait(timeout=10) != 0
            return

        await_value(lambda: status(event)["cycle"]["rounds_completed"] >= 1)
        progressed = rounds()
        first, settled, successor = progressed
        assert first == before[0] and settled == before[1][:-1] + ("PARTIAL",)
        assert successor[1] == 1 and successor[0] != settled[0]
        assert read_collection_raw_evidence(site, attempt.owner_task_id) == (replace(history, outcome="FAILED"), payload, receipt)
        exact = {"site_id": str(site.site_id), "requested_launch_id": event["launch_id"],
                 "session_id": str(attempt.owner_session_id), "receipt_sha256": sha256(receipt).hexdigest()}
        assert _request(event, "GET", f"{base}/tasks/history/{attempt.owner_task_id}/raw", exact) == (200, payload)
        skipped, response = _request(event, "POST", parent + "/start", {"site_id": str(site.site_id),
                                     "requested_launch_id": event["launch_id"]}, {"role": "PRIMARY"}, headers)
        assert skipped == 409, response
        child.stdin.write(json.dumps({
            "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": "6" * 32,
            "site_id": str(site.site_id), "launch_id": event["launch_id"],
            "device_id": str(ap), "address_id": str(address),
            "optical_selection": {"ac_id": str(ac), "assignment_period": "0", "role": "PRIMARY", "address": "192.0.2.12"},
        }) + "\n")
        child.stdin.flush()
        rejected = events.get(timeout=5)
        assert rejected["request_id"] == "6" * 32 and rejected["status"] != "prepared", rejected
        generation = status(event)["cycle"]["generation"]
        assert _request(event, "POST", ground + "/cycle/stop", scope(event), {"generation": generation + 1}, headers)[0] == 409

        def stop():
            code, result = _request(event, "POST", ground + "/cycle/stop", scope(event),
                                    {"generation": generation}, headers)
            assert code in (200, 202), result
            return result if code == 200 else None

        stopped = await_value(stop)
        assert stopped["state"] == "OPEN" and not stopped["cycle"]["local_stop_available"], stopped
        final_rounds = rounds()
        close(child, events)

    with running(False) as (child, events, event):
        assert status(event)["state"] != "RUNNING" and rounds() == final_rounds
        close(child, events)


def _fixed_optical_batch_resources(source):
    resources, targets = [], []
    for controller, addresses in (("192.0.2.44", ("192.0.2.12", "192.0.2.13", "192.0.2.14")),
                                  ("192.0.2.45", ("192.0.2.15",))):
        ac = source.register_device(f"Synthetic AC {controller}", kind="ac")
        resources.append((ac, source.register_management_address(ac, "PRIMARY", controller)))
        for address in addresses:
            ap = source.register_device(f"Synthetic AP {address}", kind="fit_ap")
            source.enroll_fit_ap(ap, ac)
            endpoint = source.register_management_address(ap, "PRIMARY", address)
            resources.append((ap, endpoint))
            targets.append({"device_id": str(ap), "address_id": str(endpoint), "ac_id": str(ac),
                            "role": "PRIMARY", "address": address})
    return tuple(resources), targets


def _assert_fixed_batch_recovery(running, control, site, targets):
    from netconsole.repositories.v2_fit_ap_optical_batch_origins import read_retired_optical_batch_origins

    base = "/api/v2/integer"
    optical = f"{base}/catalog/fit-ap-optical"
    batch_path = f"{optical}/batch/status"
    batch_id = "c" * 32

    def scope(event):
        return {"site_id": str(site.site_id), "requested_launch_id": event["launch_id"]}

    def await_ready(event):
        deadline = monotonic() + 8
        while True:
            try:
                status, ready = _request(event, "GET", f"{base}/ready")
                assert status == 200 and ready["metadata_edit_enabled"], ready
                return
            except ConnectionRefusedError:
                if monotonic() >= deadline:
                    raise
                sleep(.025)

    def start(child, events, event, request_id, selection):
        wire = {"command": "start-fit-ap-batch", "site_id": str(site.site_id), "launch_id": event["launch_id"],
                "request_id": request_id, "targets": selection}
        child.stdin.write(json.dumps(wire, separators=(",", ":")) + "\n")
        child.stdin.flush()
        reply = events.get(timeout=10)
        assert (reply["request_id"], reply["status"]) == (request_id, "accepted"), reply

    def await_batch(event, predicate):
        deadline = monotonic() + 15
        while True:
            status, value = _request(event, "GET", batch_path, scope(event))
            assert status == 200, value
            if predicate(value):
                return value
            assert monotonic() < deadline, value
            sleep(.025)

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    target = targets[1]
    ap, address = int(target["device_id"]), int(target["address_id"])
    pending_device, unsubmitted_device = int(targets[3]["device_id"]), int(targets[2]["device_id"])

    def current(event):
        status, value = _request(event, "GET", optical, scope(event) | {
            "fit_ap_id": str(ap), "address_id": str(address),
        })
        assert status == 200 and value["items"], value
        return value["items"]

    with running(True) as (child, events, event):
        old_launch = event["launch_id"]
        await_ready(event)
        start(child, events, event, "8" * 32, [target])
        await_batch(event, lambda value: value["status"] == "completed")
        before = current(event)
        start(child, events, event, batch_id, targets)
        live = await_batch(event, lambda value: (
            value["items"] and value["items"][0]["state"] == "observed"
            and (control / "batch-optical-captured").exists() and (control / "batch-optical-admitted").exists()
        ))
        observed_task = int(live["items"][0]["task_id"])
        observed = read_collection_raw_evidence(site, observed_task)
        unfinished = {item.device_id: item for item in read_unfinished_collection_admissions_page(
            site, operation="FIT_AP_OPTICAL", limit=8,
        )}
        assert set(unfinished) == {ap, pending_device}
        captured, pending = unfinished[ap], unfinished[pending_device]
        assert read_collection_task(site, captured.task_id).state == "RUNNING"
        assert read_collection_task(site, pending.task_id).state == "ADMITTED"
        origin_scope = {"launch_id": old_launch, "source_id": captured.source_id,
                        "generation_id": captured.generation_id, "after_task_id": 0}
        assert {origin.admission for origin in read_retired_optical_batch_origins(site, **origin_scope)} == {captured, pending}
        assert not read_retired_optical_batch_origins(site, **(origin_scope | {"generation_id": captured.generation_id + 1}))
        assert not read_retired_optical_batch_origins(site, **(origin_scope | {"launch_id": "0" * 32}))
        raw_dir = site.directory / "raw" / "fit_ap_optical" / f"session-{captured.session_id}"
        raw, receipt = (raw_dir / "1.raw").read_bytes(), (raw_dir / "1.receipt").read_bytes()
        assert raw and receipt
        child.kill()
        assert child.wait(timeout=10) != 0

    raw_path = f"{base}/tasks/history/{captured.task_id}/raw"
    raw_scope = {"session_id": str(captured.session_id), "receipt_sha256": sha256(receipt).hexdigest()}
    prior_batch = {"batch_launch_id": old_launch, "batch_id": batch_id}
    with running(False) as (child, events, event):
        await_ready(event)
        assert event["launch_id"] != old_launch
        status, cold = _request(event, "GET", batch_path, scope(event) | prior_batch)
        assert (status, cold["status"], cold["selected_count"]) == (200, "partial", len(targets)), cold
        assert [item["state"] for item in cold["items"]] == ["observed", "raw_only", "cancelled"], cold
        assert [int(item["task_id"]) for item in cold["items"]] == [observed_task, captured.task_id, pending.task_id]
        assert all(int(item["device_id"]) != unsubmitted_device for item in cold["items"])
        task_scope = {"task_id": str(captured.task_id), "session_id": str(captured.session_id)}
        assert _request(event, "GET", batch_path, scope(event) | task_scope) == (200, cold)
        assert _request(event, "GET", batch_path, scope(event) | task_scope | {"session_id": "99999"})[0] == 404
        assert read_collection_raw_evidence(site, observed_task) == observed
        recovered, retained, original = read_collection_raw_evidence(site, captured.task_id)
        assert (recovered.outcome, recovered.fact_count, retained, original) == ("RAW_ONLY", None, raw, receipt)
        cancelled = read_collection_history_task(site, pending.task_id)
        assert (cancelled.outcome, cancelled.fact_count, cancelled.raw_receipt_sha256) == ("CANCELLED", None, None)
        assert read_collection_task(site, captured.task_id).state == "RAW_ONLY"
        assert read_collection_task(site, pending.task_id).state == "CANCELLED"
        assert _request(event, "GET", raw_path, scope(event) | raw_scope, expect_no_store=True) == (200, raw)
        assert _request(event, "GET", raw_path, scope(event) | raw_scope | {"session_id": "99999"})[0] == 409
        assert current(event) == before
        assert not read_unfinished_collection_admissions_page(site, operation="FIT_AP_OPTICAL", limit=8)
        start(child, events, event, "7" * 32, targets)
        fresh = await_batch(event, lambda value: value["status"] == "completed")
        fresh_tasks = {int(item["task_id"]) for item in fresh["items"]}
        assert len(fresh_tasks) == len(targets) and min(fresh_tasks) > max(observed_task, captured.task_id, pending.task_id)
        close(child, events)

    with running(False) as (child, events, event):
        await_ready(event)
        status, again = _request(event, "GET", batch_path, scope(event) | prior_batch)
        assert (status, again) == (200, cold | {"launch_id": event["launch_id"]})
        assert read_collection_raw_evidence(site, captured.task_id) == (recovered, raw, receipt)
        assert read_collection_history_task(site, pending.task_id) == cancelled
        assert all(read_collection_task(site, task).state == "COMPLETED" for task in fresh_tasks)
        close(child, events)


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows writer identity")
@pytest.mark.skipif(not hasattr(admission.ProductRuntimeAdmission, "recovered_writer_launch_id"),
                    reason="requires interrupted Product writer rotation")
@pytest.mark.parametrize("case", (None, "SWITCH_PORT_INVENTORY", "SWITCH_LLDP",
                                  "STANDALONE_FIT_AP_OPTICAL", "STANDALONE_FIT_AP_OPTICAL_DRAIN", "FIT_AP_OPTICAL_BATCH",
                                  "RESIDENT_FIT_AP_OPTICAL", "RESIDENT_FIT_AP_OPTICAL_TAMPERED"))
def test_fixed_product_recovers_retired_trackside_owner_and_can_restart(control_temp, route_runtime, case):  # noqa: F811
    from netconsole.repositories.v2_parent_child_journal import read_parent_children
    from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection

    source, _ = route_runtime
    standalone = {"STANDALONE_FIT_AP_OPTICAL": "RAW_ONLY", "STANDALONE_FIT_AP_OPTICAL_DRAIN": "FAILED"}.get(case)
    ordinary_batch = case == "FIT_AP_OPTICAL_BATCH"
    resident = case in {"RESIDENT_FIT_AP_OPTICAL", "RESIDENT_FIT_AP_OPTICAL_TAMPERED"}
    switch_kind = None if standalone or ordinary_batch or resident else case
    if ordinary_batch:
        resources, targets = _fixed_optical_batch_resources(source)
    elif switch_kind:
        from test_v2_product_trackside_optical_parent_route import _SWITCH_ID

        with closing(source._open("static")) as db:
            address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (_SWITCH_ID,)).fetchone()
        resources = ((_SWITCH_ID, address),)
    else:
        ac_id = source.register_device("fixed synthetic AC", kind="ac")
        ap_id = source.register_device("fixed synthetic trackside AP", kind="fit_ap")
        source.enroll_fit_ap(ap_id, ac_id)
        ac_address = source.register_management_address(ac_id, "PRIMARY", "192.0.2.44")
        ap_address = source.register_management_address(ap_id, "PRIMARY", "192.0.2.12")
        resources = ((ac_id, ac_address), (ap_id, ap_address))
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
    selected = read_fixed_catalog_selection(operator)
    site = _ReadOnlySite(business / "NetConsoleData-v2" / str(source.site_id), source.site_id, Event())
    base = "/api/v2/integer"
    parent = base + "/catalog/fit-ap-optical/parent"
    selection = {"role": "PRIMARY"}
    if switch_kind is None:
        selection["ap_name"] = "fixed synthetic trackside AP"
    interrupted_kind = switch_kind or "FIT_AP_OPTICAL"

    @contextmanager
    def running(first):
        entry = (
            "from pathlib import Path; import sys; "
            "from test_v2_product_fit_ap_optical_managed_restart import _serve_fixed_trackside; "
            f"raise SystemExit(_serve_fixed_trackside(Path(sys.argv[1]), Path(sys.argv[2]), {resources!r}, "
            f"first={first!r}, switch_kind={switch_kind!r}, standalone={standalone!r}, "
            f"ordinary_batch={ordinary_batch!r}, resident={resident!r}))"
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
                event = events.get(timeout=25)
                assert event and event["event"] == "listening", (event, stderr.read_text(encoding="utf-8"))
                yield child, events, event
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
                reader.join(timeout=2)

    if standalone:
        _assert_fixed_standalone_recovery(running, control_temp, site, resources, standalone)
        return
    if ordinary_batch:
        _assert_fixed_batch_recovery(running, control_temp, site, targets)
        return
    if resident:
        _assert_fixed_resident_recovery(running, control_temp, site, resources, tamper=case.endswith("TAMPERED"))
        return

    def await_state(event, scope, state, *, child_kind=None):
        deadline = monotonic() + 15
        while True:
            status, result = _request(event, "GET", parent + "/status", scope)
            assert status == 200, result
            observed = result["status"] if child_kind is None else next(
                item["state"] for item in result["items"] if item["kind"] == child_kind
            )
            if observed == state:
                return result
            if monotonic() >= deadline:
                log = control_temp / ("first.log" if child_kind else "successor.log")
                pytest.fail(f"{json.dumps(result)}\n{log.read_text(encoding='utf-8')}")
            sleep(0.025)

    def switch_current(event, scope):
        device_id, address_id = resources[0]
        route = "switch-lldp" if switch_kind == "SWITCH_LLDP" else "switch-port-inventory"
        status, value = _request(event, "GET", f"{base}/catalog/{route}", scope | {
            "device_id": str(device_id), "address_id": str(address_id),
        })
        assert status == 200 and value["status"] == "observed" and value["items"], value
        return value["observed_at_ns"], value["evidence"], value["items"]

    with running(True) as (child, _, event):
        old_launch = event["launch_id"]
        scope = {"site_id": str(site.site_id), "requested_launch_id": old_launch}
        headers = _HEADERS | {"Idempotency-Key": "c" * 32, "Content-Type": "application/json"}
        name = "synthetic device recorded before interruption"
        created_status, created = _request(
            event, "POST", base + "/catalog/devices", scope,
            {"name": name, "kind": "mr", "org_id": None, "primary_address": "192.0.2.97", "backup_address": None},
            headers,
        )
        assert created_status == 200, created
        if switch_kind:
            status, baseline = _request(event, "POST", parent + "/start", scope, selection,
                                        headers | {"Idempotency-Key": "e" * 32})
            assert status == 202, baseline
            await_state(event, scope | {"parent_task_id": str(baseline["parent_task_id"])}, "completed")
            current_before = switch_current(event, scope)
        status, started = _request(event, "POST", parent + "/start", scope, selection, headers)
        assert status == 202, started
        parent_id = int(started["parent_task_id"])
        detail_scope = scope | {"parent_task_id": str(parent_id)}
        await_state(event, detail_scope, "drain_unconfirmed", child_kind=interrupted_kind)
        stop_code, draining = _request(event, "POST", parent + "/stop", detail_scope)
        assert (stop_code, draining.get("status")) == (200, "drain_unconfirmed"), draining
        if switch_kind == "SWITCH_PORT_INVENTORY":
            sibling, = [item for item in draining["items"] if item["kind"] == "SWITCH_LLDP"]
            assert sibling["task_id"] is None and sibling["session_id"] is None
            assert sibling["state"] in {"failed", "cancelled"}
        attempts = {item.identity.child_kind: item.latest_attempt for item in read_parent_children(site, parent_id)}
        interrupted = attempts[interrupted_kind]
        before, raw, receipt = read_collection_raw_evidence(site, interrupted.owner_task_id)
        if switch_kind is None:
            ac_before = read_collection_raw_evidence(site, attempts["AC_RESOURCES"].owner_task_id)
        child.kill()
        assert child.wait(timeout=10) != 0
    control = selected.location.directory
    assert not (control / f"product-native-launch-{old_launch}-closed.proof").exists()
    with running(False) as (child, events, event):
        scope = scope | {"requested_launch_id": event["launch_id"]}
        assert scope["requested_launch_id"] != old_launch
        status, ready = _request(event, "GET", base + "/ready")
        if status != 200 or not ready["metadata_edit_enabled"]:
            pytest.fail(f"{json.dumps(ready)}\n{(control_temp / 'successor.log').read_text(encoding='utf-8')}")
        status, device = _request(event, "GET", base + f"/catalog/devices/{created['device_id']}", scope)
        assert status == 200 and device["device"]["name"] == name, device
        restored = await_state(event, scope | {"parent_task_id": str(parent_id)}, "failed", child_kind=interrupted_kind)
        item, = [item for item in restored["items"] if item["kind"] == interrupted_kind]
        assert (item["task_id"], item["session_id"], item["state"], item["fact_count"], item["raw_receipt_sha256"]) == (
            interrupted.owner_task_id, interrupted.owner_session_id, "failed", None, before.raw_receipt_sha256,
        )
        assert read_collection_raw_evidence(site, interrupted.owner_task_id) == (replace(before, outcome="FAILED"), raw, receipt)
        if switch_kind:
            assert switch_current(event, scope) == current_before
            history = base + f"/tasks/history/{item['task_id']}"
            identity = scope | {"session_id": item["session_id"], "receipt_sha256": item["raw_receipt_sha256"]}
            assert _request(event, "GET", history + "/raw", identity, expect_no_store=True) == (200, raw)
            wrong_session = identity | {"session_id": str(int(item["session_id"]) + 1)}
            assert _request(event, "GET", history + "/raw", wrong_session, expect_no_store=True)[0] == 409
            facts = "/switch-lldp-neighbors" if switch_kind == "SWITCH_LLDP" else "/switch-port-facts"
            assert _request(event, "GET", history + facts, identity, expect_no_store=True)[0] == 409
        else:
            assert restored["status"] == "partial"
            assert read_collection_raw_evidence(site, attempts["AC_RESOURCES"].owner_task_id) == ac_before
        assert (control / f"product-native-launch-{old_launch}-retired.json").is_file()
        state, restarted = _request(
            event, "POST", parent + "/start", scope, selection, headers | {"Idempotency-Key": "d" * 32},
        )
        assert state == 202 and int(restarted["parent_task_id"]) != parent_id, restarted
        await_state(event, scope | {"parent_task_id": str(restarted["parent_task_id"])}, "completed")
        unified = {"site_id": str(site.site_id), "launch_id": event["launch_id"]}
        status, stopped = _request(event, "POST", base + "/unattended/stop", unified)
        deadline = monotonic() + 5
        while status == 202 and monotonic() < deadline:
            sleep(0.025)
            status, stopped = _request(event, "POST", base + "/unattended/stop", unified)
        assert (status, stopped["state"]) == (200, "DRAINED"), stopped
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}
