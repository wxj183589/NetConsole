"""Managed Backend exit with a committed trackside parent cancellation."""

from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
import http.client
import json
from pathlib import Path
import sqlite3
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import urlencode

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
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
from test_v2_native_launch_lifecycle_child import _HEADERS, _LAUNCH, _process
from test_v2_product_runtime_ac_resources import _OUTPUTS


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

    @contextmanager
    def optical_transport(slot, *, credential_provider, **_options):
        assert credential_provider(slot.target).target == slot.target

        def send(command, **_kwargs):
            assert command == "display transceiver diagnosis interface"
            return ("GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
                    "Current diagnostic parameters:\r\n"
                    "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
                    "43       3.31       6.10     -7.55         -6.09\r\n")

        yield SimpleNamespace(host="192.0.2.12", send_command_timing=send)
        raise HostFitApSshCloseUnconfirmed("synthetic close pending", lambda: False)

    @contextmanager
    def ac_transport(slot, *, credential_provider, **_options):
        assert credential_provider(slot).slot == slot
        yield SimpleNamespace(host="192.0.2.44", send_command_timing=lambda command, **_kw: _OUTPUTS[command])

    patch.setattr(optical_approval, "open_native_fit_ap_ssh_session", optical_transport)
    patch.setattr(ac_approval, "open_native_ac_resource_ssh_session", ac_transport)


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
