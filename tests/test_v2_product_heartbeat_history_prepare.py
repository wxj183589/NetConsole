"""Prior Heartbeat read grant staged only from original retained native evidence."""

from contextlib import contextmanager
from dataclasses import replace
import json
import sqlite3
from threading import Event
from time import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.backend import v2_product_heartbeat_history_prepare as prepare
from netconsole.backend import v2_product_heartbeat_history_approval as approval
from netconsole.backend import v2_product_heartbeat_approval as capture
from netconsole.backend import v2_product_native_launch as launch
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_product_heartbeat_history import _capture_fixture, _LAUNCH, _CURRENT, _app, _HEADERS, _PATH, _bytes
from test_v2_product_quick_ping_native_control import _acl, control_temp, windows_control  # noqa: F401

_REQUEST = prepare.PriorHeartbeatSelection(_LAUNCH, 21, (1, 2, 3))


@pytest.fixture
def scene(monkeypatch, tmp_path):
    f, original, grant, _stage = _capture_fixture(monkeypatch, tmp_path, False)
    root = f.slot.reservation.enrollment.root
    guard = f.directory / prepare._GUARD
    guard.touch()
    f.driver.ids[guard] = bytes.fromhex(f.slot.reservation.guard_file_id)
    ticket = {
        "kind": launch._KIND, "schema": 1, "site_id": "12", "root_volume_id": f.receipt.root_volume_id,
        "root_file_id": f.receipt.root_file_id, "ready_marker_sha256": f.receipt.ready_marker_sha256,
        "static_snapshot_sha256": f.receipt.static_snapshot_sha256, "launch_id": _CURRENT,
        "issued_at_unix": int(time())-1, "expires_at_unix": int(time())+300,
    }
    (f.control / launch._FILENAME).write_bytes(launch._canonical(ticket))

    @contextmanager
    def protected(path):
        with capture._protected_profile(path) as profile:
            yield SimpleNamespace(
                api=profile.api, acl=profile.acl, volume_id=profile.volume_id,
                file_id=profile.file_id, canonical_root=path,
            )

    @contextmanager
    def primary(operator):
        assert operator == f.control.parent
        with protected(f.control) as control:
            yield f.selection, f.receipt, control, {f.selection.location.file_id}, lambda: None

    @contextmanager
    def pins(path):
        assert path == root
        yield SimpleNamespace(
            api=f.driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
            volume_id=f.receipt.root_volume_id, file_id=f.receipt.root_file_id,
        )

    @contextmanager
    def catalog_pin(enrollment):
        assert enrollment == f.slot.reservation.enrollment
        closed = Event()
        try:
            yield _ReadOnlySite(f.directory, enrollment.site_id, closed)
        finally:
            closed.set()

    monkeypatch.setattr(prepare, "_primary_control", primary)
    monkeypatch.setattr(prepare, "_protected_profile", protected)
    monkeypatch.setattr(prepare, "pin_persistent_windows_root", pins)
    monkeypatch.setattr(prepare, "open_pinned_catalog_scope", catalog_pin)
    monkeypatch.setattr(prepare, "_write_marker_handle", f.driver.flush)
    return SimpleNamespace(f=f, root=root, grant=grant, ticket=ticket, original=original, operator=f.control.parent)


def test_preview_and_confirm_original_role_after_current_static_change(scene):
    f = scene.f
    with sqlite3.connect(f.directory / "static.sqlite3") as db:
        db.execute("UPDATE management_addresses SET address='192.0.2.10',role='BACKUP' WHERE address_id=2")
        db.execute("UPDATE devices SET retired=1 WHERE device_id=1")
    db.close()
    before, ctl = _bytes(scene.root), _bytes(f.control)
    preview = prepare.preview_fixed_product_heartbeat_history(scene.operator, _REQUEST)
    assert "address 2 (PRIMARY 192.0.2.9)" in preview
    assert "2 Fact slots and 1 Raw-only" in preview
    assert before == _bytes(scene.root) and ctl == _bytes(f.control) and not scene.grant.exists()
    scopes = []
    def confirm():
        assert scopes == [preview] and not scene.grant.exists()
        return True
    selected = prepare.confirm_fixed_product_heartbeat_history(scene.operator, _REQUEST, review=scopes.append, confirm=confirm)
    actual = approval.bind_product_heartbeat_history(f.selection, f.receipt, _CURRENT)
    assert selected == actual.approval
    assert json.loads(scene.grant.read_bytes()) == scene.original
    assert before == _bytes(scene.root)
    with TestClient(_app(f.slot.reservation.enrollment, actual)) as client:
        response = client.get(
            _PATH, params=dict(site_id="12", launch_id=_CURRENT, prior_launch_id=_LAUNCH, run_id="21"),
            headers=_HEADERS,
        )
    assert response.status_code == 200, response.text
    assert [item["projection"] for item in response.json()["items"]] == ["FACT", "RAW_ONLY", "FACT"]
    assert response.json()["items"][0]["fact"]["role"] == "PRIMARY"
    assert len(f.invoked) == 1 and not f.active_profiles
    with pytest.raises(FileExistsError):
        prepare.confirm_fixed_product_heartbeat_history(scene.operator, _REQUEST, review=lambda *_: None, confirm=lambda: True)


def test_explicit_subset_only(scene):
    f = scene.f
    scope = prepare.confirm_fixed_product_heartbeat_history(
        scene.operator, replace(_REQUEST, sequences=(2,)), review=lambda *_: None, confirm=lambda: True,
    )
    assert scope.sequences == (2,)
    reader = approval.bind_product_heartbeat_history(f.selection, f.receipt, _CURRENT)
    assert reader.read() == ({"sequence": 2, "projection": "RAW_ONLY", "fact": None},)


@pytest.mark.parametrize("fault", [
    "decline", "expired", "audience-consumed", "same-audience", "wrong-prior", "missing-proof",
    "changed-proof", "changed-consumed", "changed-raw", "changed-receipt", "changed-fact", "occupied", "out-of-range",
])
def test_wrong_or_unverified_history_never_grants(scene, fault):
    f = scene.f
    requested = _REQUEST
    slot = f.evidence / f"heartbeat-{_LAUNCH}-21-1.proof"
    if fault == "expired":
        scene.ticket.update(issued_at_unix=1, expires_at_unix=2)
    elif fault == "audience-consumed":
        (f.control / f"product-native-launch-{_CURRENT}-consumed.proof").touch()
    elif fault == "same-audience":
        scene.ticket["launch_id"] = _LAUNCH
    elif fault == "wrong-prior":
        requested = replace(requested, capture_launch_id="c"*32)
    elif fault == "missing-proof":
        slot.unlink()
    elif fault == "changed-proof":
        value = json.loads(slot.read_bytes())
        value["raw_sha256"] = "a"*64
        slot.write_bytes(launch._canonical(value))
    elif fault == "changed-consumed":
        path = f.evidence / "heartbeat-site-12-run-21-consumed.proof"
        value = json.loads(path.read_bytes())
        value["slots"] = 1
        path.write_bytes(launch._canonical(value))
    elif fault == "changed-raw":
        (f.folder / "1.raw").write_bytes(b"wrong")
    elif fault == "changed-receipt":
        (f.folder / "1.receipt").write_bytes(b"wrong")
    elif fault == "changed-fact":
        with sqlite3.connect(f.directory / "history.sqlite3") as db:
            db.execute("UPDATE heartbeat_facts SET rtt_ms=99 WHERE sequence=1")
        db.close()
    elif fault == "occupied":
        scene.grant.write_bytes(b"partial")
    elif fault == "out-of-range":
        requested = replace(requested, sequences=(4,))
    (f.control / launch._FILENAME).write_bytes(launch._canonical(scene.ticket))
    before, ctl = _bytes(scene.root), _bytes(f.control)
    with pytest.raises((OSError, RuntimeError, ValueError, sqlite3.DatabaseError)):
        prepare.confirm_fixed_product_heartbeat_history(
            scene.operator, requested, review=lambda *_: None, confirm=lambda: fault != "decline",
        )
    assert before == _bytes(scene.root) and ctl == _bytes(f.control)
    assert len(f.invoked) == 1 and not f.active_profiles


@pytest.mark.parametrize("value", ["0", "01", "1,,2", "1, 2", "-1", "1," + "1," * 32 + "1"])
def test_invalid_console_slot_input(value):
    with pytest.raises(ValueError):
        prepare._slot_numbers(value)


@pytest.mark.parametrize("packaged", [False, True])
def test_cli_exact_explicit_read_approval(monkeypatch, scene, capsys, packaged):
    from netconsole.backend import v2_persistent_product_child as child
    monkeypatch.setattr(prepare, "sys", SimpleNamespace(argv=["NetConsoleBackend.exe", prepare._COMMAND, "--confirm-history"], stderr=None))
    monkeypatch.setattr(prepare, "_local_console", lambda **_: False)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: pytest.fail("operator profile accessed"))
    assert (prepare.packaged_main() if packaged else prepare.main(["--confirm-history"])) == 1
    monkeypatch.setattr(prepare, "_local_console", lambda **_: True)
    assert prepare.main(["--confirm-history", "--target", "other"]) == 1
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: scene.operator)
    monkeypatch.setattr(child, "_packaged_renderer_root", lambda: scene.operator)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "")
    answers = iter([_LAUNCH, "21", "1,2,3"])
    def typed(prompt):
        if "APPROVE HISTORY" in prompt:
            assert not scene.grant.exists()
            assert "2 Fact slots and 1 Raw-only slots" in capsys.readouterr().out
            return "APPROVE HISTORY"
        return next(answers)
    monkeypatch.setattr("builtins.input", typed)
    assert (prepare.packaged_main() if packaged else prepare.main(["--confirm-history"])) == 0
    assert scene.grant.exists() and "no collection" in capsys.readouterr().out


@windows_control
def test_native_prior_operator_cold_verifies_original_slots_without_fping(control_temp, monkeypatch):  # noqa: F811
    from hashlib import sha256
    from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
    from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
    from netconsole.backend import v2_product_collector_source_prepare as source
    from netconsole.backend import v2_product_native_launch_prepare as stage_launch
    from netconsole.backend import v2_product_heartbeat_prepare as stage_capture
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.repositories.v2_persistent_collector_source import FirstCollectorSource
    from netconsole.storage import v2_catalog_operator_receipt as controls
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile, pin_persistent_windows_root
    from test_v2_product_heartbeat_approval import _Child, _wait
    from test_v2_persistent_heartbeat import _REPLY, _STAMP, _TIMEOUT

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    # Native allocation/Raw/History actual handles, no subprocess, no device.
    monkeypatch.setattr(stage_capture, "verify_bundled_quick_ping_tools", lambda: None)
    monkeypatch.setattr(adapter, "_pin_tools", lambda _: control_temp / "synthetic-fping")
    invoked = []
    def fping(**kwargs):
        invoked.append(kwargs)
        kwargs["process_observer"](_Child())
        for payload in (_REPLY, b"not a Fact", _TIMEOUT):
            kwargs["persist_timed_output"](payload, _STAMP, kwargs["timeout_ms"])
        return iter(())
    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)

    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    control = operator / "catalog-control"
    control.mkdir()
    _acl(control)
    root = control_temp / "synthetic-data"
    root.mkdir()
    _acl(root)
    snapshot = json.dumps({
        "kind": "netconsole-v2-static-snapshot", "schema": 1, "site_id": 12,
        "records": {
            "organizations": [],
            "devices": [{"device_id": 1, "name": "TEST", "kind": "switch", "org_id": None, "retired": False}],
            "management_addresses": [{"address_id": 2, "device_id": 1, "role": "PRIMARY", "address": "192.0.2.9"}],
            "ports": [], "fit_ap_ac": [],
        },
    }, sort_keys=True, separators=(",", ":")).encode()
    with pin_persistent_windows_root(root) as native:
        pin = bootstrap.IntegerPersistentBootstrapPin(native.volume_id, native.file_id, 12, sha256(snapshot).hexdigest())
    result = bootstrap.IntegerPersistentBootstrapOperator(root, pin, snapshot).construct()
    with pin_operator_private_windows_profile(control) as native:
        location = controls.TrustedCatalogReceiptLocation(control, native.volume_id, native.file_id)
    selection_path = operator / "catalog-selection.json"
    selection_path.write_bytes(launch._canonical({
        "kind": "netconsole-v2-catalog-selection", "schema": 1, "site_id": 12,
        "volume_id": location.volume_id, "file_id": location.file_id,
    }))
    _acl(selection_path)
    receipt_path = control / "catalog-enrollment.json"
    receipt_path.write_bytes(json.dumps({
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "state": "READY", "root": str(root),
        "root_volume_id": result.root_volume_id, "root_file_id": result.root_file_id,
        "site_id": 12, "site_schema": 3, "static_snapshot_sha256": result.static_snapshot_sha256,
        "ready_marker_sha256": result.ready_marker_sha256,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
    _acl(receipt_path)
    registered = source.prepare_first_product_collector_source(
        operator, FirstCollectorSource("TEST source", 1, 1), review=lambda *_: None, confirm=lambda: True,
    )
    _, original_launch, _ = stage_launch.stage_fixed_product_native_launch(
        operator, review=lambda *_: None, confirm=lambda: True,
    )
    stage_capture.prepare_fixed_heartbeat_evidence(operator, review=lambda *_: None, confirm=lambda: True)
    capture_request = stage_capture.HeartbeatPreparationRequest(
        12, 21, registered.source_id, registered.generation_id, 1, 2, "PRIMARY", "192.0.2.9", 3, 100, 100, 3000,
    )
    stage_capture.confirm_fixed_product_heartbeat_run(operator, capture_request, review=lambda *_: None, confirm=lambda: True)
    selection = controls.read_fixed_catalog_selection(operator)
    receipt = controls.read_approved_catalog_receipt(selection.location, expected_site_id=12, expected_site_schema=3)
    assert launch.consume_product_native_launch(selection, receipt) == original_launch
    app = capture.bind_product_heartbeat_factory(selection, receipt, original_launch)()
    app.start()
    _wait(lambda: app.state == "STOPPED" and app.drained)
    assert app.stop() and len(app.readback()) == 2 and len(invoked) == 1
    # Explicit fixture archival of consumed launch/capture files, never a
    # production auto-delete. History issuer must not need the old grant.
    (control / launch._FILENAME).rename(control / "archive-old-launch.json")
    (control / capture._FILENAME).rename(control / "archive-old-capture.json")
    _, current, _ = stage_launch.stage_fixed_product_native_launch(operator, review=lambda *_: None, confirm=lambda: True)
    requested = prepare.PriorHeartbeatSelection(original_launch, 21, (1, 2, 3))
    before = _bytes(root)
    assert "2 Fact slots and 1 Raw-only" in prepare.preview_fixed_product_heartbeat_history(operator, requested)
    scope = prepare.confirm_fixed_product_heartbeat_history(operator, requested, review=lambda *_: None, confirm=lambda: True)
    assert scope.audience_launch_id == current and launch.consume_product_native_launch(selection, receipt) == current
    reader = approval.bind_product_heartbeat_history(selection, receipt, current)
    assert [item["projection"] for item in reader.read()] == ["FACT", "RAW_ONLY", "FACT"]
    assert _bytes(root) == before and len(invoked) == 1


def test_prepare_keeps_all_proofs_held_during_one_bounded_snapshot_per_check(scene, monkeypatch):
    f = scene.f
    reads = []
    original = prepare.read_native_heartbeat_facts

    def batch(site, selection):
        assert tuple(key for key, _expected in selection) == ((21, 1), (21, 2), (21, 3))
        for seq in (1, 2, 3):
            assert f.driver.handles[f.folder / f"{seq}.raw"] is False
            assert f.driver.handles[f.folder / f"{seq}.receipt"] is False
        rows = original(site, selection)
        assert [bool(row) for row in rows] == [True, False, True]
        reads.append(selection)
        return rows

    monkeypatch.setattr(prepare, "read_native_heartbeat_facts", batch)
    before = _bytes(scene.root)
    preview = prepare.preview_fixed_product_heartbeat_history(scene.operator, _REQUEST)
    assert "2 Fact slots and 1 Raw-only" in preview
    assert len(reads) == 2  # opening snapshot and pre-review recheck
    reads.clear()
    prepare.confirm_fixed_product_heartbeat_history(
        scene.operator, _REQUEST, review=lambda _: None, confirm=lambda: True,
    )
    assert len(reads) == 3  # opening snapshot, both fresh checks around review
    assert all(selection == reads[0] for selection in reads)
    assert _bytes(scene.root) == before


def test_batched_prepare_rejects_fact_change_during_operator_review(scene):
    # The synthetic handle driver permits an injected corruption; the actual
    # native guard/pins must already prevent competing writes. Rechecking the
    # whole approved snapshot is still mandatory before creating the grant.
    def review(_):
        with sqlite3.connect(scene.f.directory / "history.sqlite3") as db:
            db.execute("UPDATE heartbeat_facts SET rtt_ms=99 WHERE sequence=1")
        db.close()

    before = _bytes(scene.f.control)
    with pytest.raises(ValueError, match="History differs"):
        prepare.confirm_fixed_product_heartbeat_history(
            scene.operator, _REQUEST, review=review, confirm=lambda: True,
        )
    assert _bytes(scene.f.control) == before and not scene.grant.exists()
    assert len(scene.f.invoked) == 1 and not scene.f.active_profiles
