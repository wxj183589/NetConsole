"""Fixed product control grant, native proof writer and bounded Desktop owner."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
import os
import time
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_heartbeat as heartbeat
from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
from netconsole.backend import v2_product_heartbeat_approval as product
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage import v2_host_operator_approval as grants
from test_v2_persistent_heartbeat import _fixture, _REPLY, _STAMP

_LAUNCH = "a" * 32


class _Child:
    def poll(self):
        return 0


def _wait(predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate()


def _product_fixture(monkeypatch, tmp_path, *, native=False):
    slot, driver, folder, directory = _fixture(monkeypatch, tmp_path, native=native)
    enrollment = slot.reservation.enrollment
    control = tmp_path / "synthetic-operator-control"
    control.mkdir()
    evidence_dir = control / "heartbeat-evidence"
    evidence_dir.mkdir()
    volume = enrollment.approved_root_volume_id

    def profile_id(path, fallback):
        if not native:
            driver.ids[path] = bytes.fromhex(fallback)
            return fallback
        with ExitStack() as held:
            _, identity = driver.open_checked(path, held, directory=True, read_control=True)
            return bytes(identity.file_id).hex()

    control_id, evidence_id = profile_id(control, "43" * 16), profile_id(evidence_dir, "42" * 16)
    profiles = {control: control_id, evidence_dir: evidence_id}
    # Only this fixture replaces OS owner ACL/path authorization. Native
    # Windows variant still uses actual native file creation/flush/readback.
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    selection = controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(control, volume, control_id), enrollment.site_id,
    )
    receipt = controls.ApprovedCatalogReceipt(
        enrollment.root, volume, enrollment.approved_root_file_id, enrollment.site_id, 3,
        enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    active_profiles = set()

    @contextmanager
    def protected(path):
        assert path in profiles
        profile = SimpleNamespace(api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                                  volume_id=volume, file_id=profiles[path],canonical_root=path)
        if path in active_profiles and not native:
            # The synthetic RunDriver allows one directory handle. Real
            # Windows permits the re-open under the same directory writer pin.
            yield profile
            return
        with ExitStack() as held:
            driver.open_checked(path, held, directory=True, read_control=True)
            already_active = path in active_profiles
            active_profiles.add(path)
            try:
                yield profile
            finally:
                # The real native variant may hold nested handles to the
                # same profile; closing the inner one cannot clear the outer.
                if not already_active:
                    active_profiles.discard(path)

    monkeypatch.setattr(product, "_protected_profile", protected)
    monkeypatch.setattr(grants, "_protected_profile", protected)
    if not native:
        monkeypatch.setattr(product, "_write_marker_handle", driver.flush)
    monkeypatch.setattr(adapter, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr("netconsole.application.rail_transit.v2_integer_heartbeat_desktop.runtime_mode",
                        lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(adapter, "_pin_tools", lambda _held: tmp_path / "synthetic-fping.exe")
    invoked = []

    def fping(**kwargs):
        invoked.append(kwargs)
        assert control in active_profiles and evidence_dir in active_profiles
        consumed = evidence_dir / f"heartbeat-site-{enrollment.site_id}-run-{slot.run_id}-consumed.proof"
        assert consumed.is_file()
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](_REPLY, _STAMP, kwargs["timeout_ms"])
        assert kwargs["stop_event"].is_set()
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    record = {
        "kind": product._KIND, "schema": 1, "site_id": str(receipt.site_id), "root_volume_id": volume,
        "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256,
        "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": _LAUNCH,
        "run_id": slot.run_id, "source_id": slot.source_id, "generation_id": slot.generation_id,
        "device_id": slot.device_id, "address_id": slot.address_id, "role": slot.role, "target": slot.target,
        "period_ms": 200, "timeout_ms": 100, "window_ms": 3000,
        "guard_file_id": slot.reservation.guard_file_id, "static_file_id": slot.static_file_id,
        "history_file_id": slot.history_file_id, "raw_layer_id": slot.raw_layer_id, "directory_id": slot.directory_id,
        "slots": [[slot.raw_file_id, slot.receipt_file_id]], "evidence_volume_id": volume,
        "evidence_file_id": evidence_id,
    }
    grant_path = control / product._FILENAME

    def stage(value):
        grant_path.write_bytes(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())

    return SimpleNamespace(
        slot=slot, driver=driver, folder=folder, directory=directory, selection=selection, receipt=receipt,
        record=record, stage=stage, evidence=evidence_dir, control=control, grant_path=grant_path,
        invoked=invoked, active_profiles=active_profiles,
    )


@pytest.mark.parametrize("native", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.name != "nt", reason="requires Windows native immutable proof and Raw file handles"))])
def test_product_fixed_grant_native_run_proof_before_history(monkeypatch, tmp_path, native):
    f = _product_fixture(monkeypatch, tmp_path, native=native)
    assert product.bind_product_heartbeat_factory(f.selection, f.receipt, _LAUNCH) is None
    f.stage(f.record)
    approval = product.build_product_native_heartbeat_approval(f.selection, f.receipt, _LAUNCH)
    with pytest.raises(PermissionError, match="authority not held"):
        approval.claim_operator_run()
    factory = product.bind_product_heartbeat_factory(f.selection, f.receipt, _LAUNCH)
    assert callable(factory) and not f.invoked and not list(f.evidence.iterdir())
    app = factory()
    assert app.state == "READY" and not f.invoked and not list(f.evidence.iterdir())
    original = heartbeat.publish_native_heartbeat_fact
    proof_path = f.evidence / f"heartbeat-{_LAUNCH}-{f.slot.run_id}-1.proof"

    def publish(*args, **kwargs):
        proof = json.loads(proof_path.read_bytes())
        assert proof["raw_sha256"] == sha256((f.folder / "1.raw").read_bytes()).hexdigest()
        assert proof["receipt_sha256"] == sha256((f.folder / "1.receipt").read_bytes()).hexdigest()
        assert proof["grant_sha256"] == sha256(f.grant_path.read_bytes()).hexdigest()
        if not native:
            assert f.driver.handles[f.grant_path] is False
        return original(*args, **kwargs)

    monkeypatch.setattr(heartbeat, "publish_native_heartbeat_fact", publish)
    app.start()
    _wait(lambda: app.state in ("STOPPED", "FAILED") and not f.active_profiles)
    assert app.state == "STOPPED" and app.stop()
    assert len(f.invoked) == 1 and len(app.readback()) == 1
    proofs = {path.name: path.read_bytes() for path in f.evidence.iterdir()}
    assert len(proofs) == 2 and (f.folder / "1.raw").read_bytes() == _REPLY
    # A new app cannot re-use the occupied exact Raw pair or proof.
    with pytest.raises(ValueError):
        factory().start()
    assert proofs == {path.name: path.read_bytes() for path in f.evidence.iterdir()} and len(f.invoked) == 1


def test_absent_changed_wrong_launch_or_malformed_no_spawn(monkeypatch, tmp_path):
    f = _product_fixture(monkeypatch, tmp_path)
    for changes in (
        {"launch_id": "b" * 32}, {"static_snapshot_sha256": "a" * 64},
        {"slots": [[f.slot.raw_file_id, f.slot.raw_file_id]]},
        {"slots": f.record["slots"] * 33}, {"window_ms": True}, {"run_id": "21"},
        {"evidence_file_id": f.selection.location.file_id}, {"evidence_directory": str(f.directory)},
    ):
        f.stage({**f.record, **changes})
        assert product.bind_product_heartbeat_factory(f.selection, f.receipt, _LAUNCH) is None
    f.stage(f.record)
    factory = product.bind_product_heartbeat_factory(f.selection, f.receipt, _LAUNCH)
    assert product.bind_product_heartbeat_factory(replace(f.selection, additive=True), f.receipt, _LAUNCH) is None
    app = factory()
    assert not f.invoked and not list(f.evidence.iterdir())
    f.stage({**f.record, "window_ms": 999})
    with pytest.raises(PermissionError, match="changed"):
        app.start()
    assert not f.invoked and not list(f.evidence.iterdir())
    assert (f.folder / "1.raw").read_bytes() == b""


def test_consumed_proof_blocks_retry_even_when_no_raw_was_received(monkeypatch, tmp_path):
    f = _product_fixture(monkeypatch, tmp_path)
    f.stage(f.record)
    factory = product.bind_product_heartbeat_factory(f.selection, f.receipt, _LAUNCH)

    def no_output(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["stop_event"].set()
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", no_output)
    app = factory()
    app.start()
    _wait(lambda: app.state == "STOPPED" and not f.active_profiles)
    assert app.stop()
    consumed, = tuple(f.evidence.iterdir())
    before = consumed.read_bytes()
    assert (f.folder / "1.raw").read_bytes() == b""
    with pytest.raises(FileExistsError):
        factory().start()
    assert consumed.read_bytes() == before and (f.folder / "1.raw").read_bytes() == b""
    new_launch = "b" * 32
    f.stage({**f.record, "launch_id": new_launch})
    with pytest.raises(FileExistsError):
        product.bind_product_heartbeat_factory(f.selection, f.receipt, new_launch)().start()
    assert consumed.read_bytes() == before and len(tuple(f.evidence.iterdir())) == 1


def test_seal_proof_failed_preserves_raw_without_fact(monkeypatch, tmp_path):
    f = _product_fixture(monkeypatch, tmp_path)
    f.stage(f.record)
    f.driver.fail_flush = f"heartbeat-{_LAUNCH}-{f.slot.run_id}-1.proof"
    app = product.bind_product_heartbeat_factory(f.selection, f.receipt, _LAUNCH)()
    app.start()
    _wait(lambda: app.state == "FAILED" and not f.active_profiles)
    assert app.stop()
    assert (f.folder / "1.raw").read_bytes() == _REPLY
    assert (f.folder / "1.receipt").read_bytes()
    assert app.readback() == ()
    assert (f.evidence / f.driver.fail_flush).read_bytes() == b""


# Reuse the existing explicitly opt-in disposable native CONTROL directory.
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: E402,F401


@pytest.mark.skipif(os.name != "nt", reason="requires native protected Windows CONTROL")
def test_native_owner_only_control_consumes_and_retains_without_opening_data(control_temp):  # noqa: F811
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    control = operator / "catalog-control"
    control.mkdir()
    _acl(control)
    evidence = control / "heartbeat-evidence"
    evidence.mkdir()
    _acl(evidence)
    with pin_operator_private_windows_profile(control) as parent, pin_operator_private_windows_profile(evidence) as proof:
        selection = controls.ApprovedCatalogSelection(
            controls.TrustedCatalogReceiptLocation(control, parent.volume_id, parent.file_id), 12,
        )
        receipt = controls.ApprovedCatalogReceipt(
            control_temp / "never-create-data", parent.volume_id, "d" * 32,
            12, 3, "e" * 64, "f" * 64,
        )
        record = {
            "kind": product._KIND, "schema": 1, "site_id": "12", "root_volume_id": receipt.root_volume_id,
            "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256,
            "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": _LAUNCH,
            "run_id": 21, "source_id": 3, "generation_id": 4, "device_id": 1, "address_id": 2,
            "role": "PRIMARY", "target": "192.0.2.9", "period_ms": 200, "timeout_ms": 100, "window_ms": 3000,
            "guard_file_id": "1" * 32, "static_file_id": "2" * 32, "history_file_id": "3" * 32,
            "raw_layer_id": "4" * 32, "directory_id": "5" * 32, "slots": [["6" * 32, "7" * 32]],
            "evidence_volume_id": proof.volume_id, "evidence_file_id": proof.file_id,
        }
    path = control / product._FILENAME
    path.write_bytes(json.dumps(record, sort_keys=True, separators=(",", ":")).encode())
    _acl(path, shared=True)
    assert product.bind_product_heartbeat_factory(selection, receipt, _LAUNCH) is None
    _acl(path)
    approved = product.build_product_native_heartbeat_approval(selection, receipt, _LAUNCH)
    seal = heartbeat.HeartbeatNativeSeal(sha256(b"synthetic Raw").hexdigest(), sha256(b"synthetic receipt").hexdigest())
    with approved.hold_operator_approval():
        approved.claim_operator_run()
        assert approved.retain_seal(approved.slots[0], seal) is True
        with pytest.raises((OSError, PermissionError)):
            approved.retain_seal(approved.slots[0], seal)
    assert len(tuple(evidence.iterdir())) == 2 and not receipt.root.exists()
    other = product.build_product_native_heartbeat_approval(selection, receipt, _LAUNCH)
    with other.hold_operator_approval(), pytest.raises(OSError):
        other.claim_operator_run()
