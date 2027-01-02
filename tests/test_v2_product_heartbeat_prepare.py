"""Independent Heartbeat operator preparation; no actual fping/device capture."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
import sqlite3
from threading import Event
from time import time
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_heartbeat_prepare as prepare
from netconsole.backend import v2_product_heartbeat_approval as approval
from netconsole.backend import v2_product_native_launch as launch
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage import v2_host_operator_approval as grants
from netconsole.storage import v2_operator_evidence_profile as profile_helper
from test_v2_persistent_syslog_raw_run import RunDriver, _VOLUME
from test_v2_product_quick_ping_native_control import _acl, control_temp, windows_control  # noqa: F401

_REQUEST = prepare.HeartbeatPreparationRequest(12, 21, 3, 4, 1, 2, "PRIMARY", "192.0.2.9", 3, 200, 100, 3000)
_LAUNCH = "5"*32


def _snapshot(path):
    return {p.relative_to(path).as_posix(): p.read_bytes() for p in path.rglob("*") if p.is_file()}


@pytest.fixture
def scene(monkeypatch, tmp_path):
    root = tmp_path / "data"
    leaf = root / "12"
    leaf.mkdir(parents=True)
    _build_integer_site(leaf, 12, include_formal_heartbeat=True)
    with sqlite3.connect(leaf / "static.sqlite3") as db:
        db.execute("INSERT INTO devices(device_id,name,kind,retired) VALUES(1,'synthetic','switch',0)")
        db.execute("INSERT INTO management_addresses VALUES(2,1,'PRIMARY','192.0.2.9')")
        db.execute("INSERT INTO sources VALUES(3,'synthetic')")
        db.execute("INSERT INTO source_generations VALUES(3,4)")
        db.execute("INSERT INTO source_device_bindings VALUES(3,4,1,1)")
    db.close()
    (leaf / prepare._GUARD).touch()
    operator = tmp_path / "NetConsole-V2-Operator"
    control = operator / "catalog-control"
    proof = control / "heartbeat-evidence"
    proof.mkdir(parents=True)
    (operator / "catalog-selection.json").touch()
    (control / "catalog-enrollment.json").touch()
    volume = f"{_VOLUME:016x}"
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    class DataDriver(RunDriver):
        def _handle(self, path, stack, write):
            self.ids.setdefault(path, (len(self.ids) + 1000).to_bytes(16, "little"))
            return super()._handle(path, stack, write)
    root_driver = DataDriver(leaf / "raw")
    root_driver.ids.update({
        leaf: b"l"*16, leaf / prepare._GUARD: b"g"*16, leaf / "static.sqlite3": b"s"*16,
        leaf / "history.sqlite3": b"h"*16,
    })
    ids = {operator: b"o"*16, control: b"c"*16, proof: b"e"*16}
    selection = controls.ApprovedCatalogSelection(controls.TrustedCatalogReceiptLocation(control, volume, ids[control].hex()), 12)
    receipt = controls.ApprovedCatalogReceipt(root, volume, "1"*32, 12, 3, "2"*64, "3"*64)
    ticket = {
        "kind": launch._KIND, "schema": 1, "site_id": "12", "root_volume_id": volume,
        "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256,
        "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": _LAUNCH,
        "issued_at_unix": int(time()) - 1, "expires_at_unix": int(time()) + 300,
    }
    (control / launch._FILENAME).write_bytes(launch._canonical(ticket))
    control_drivers = []

    @contextmanager
    def protected(path):
        assert path in {operator, control, proof}
        if not path.exists():
            raise FileNotFoundError(path)
        driver = RunDriver(path)
        driver.ids = ids
        control_drivers.append(driver)
        with ExitStack() as held:
            _, identity = driver.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(
                canonical_root=path, api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                volume_id=volume, file_id=bytes(identity.file_id).hex(),
            )

    @contextmanager
    def data_pin(path):
        assert path == root
        yield SimpleNamespace(api=root_driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=volume, file_id=receipt.root_file_id)

    @contextmanager
    def catalog_pin(candidate):
        assert candidate.site_id == 12 and candidate.root == root
        ended = Event()
        try:
            yield _ReadOnlySite(leaf, 12, ended)
        finally:
            ended.set()

    def flush(handle, data):
        if handle.is_relative_to(root):
            root_driver.flush(handle, data)
        else:
            assert handle.is_relative_to(control) and handle.read_bytes() == b""
            handle.write_bytes(data)

    monkeypatch.setattr(prepare, "_protected_profile", protected)
    monkeypatch.setattr(grants, "_protected_profile", protected)
    monkeypatch.setattr(approval, "_protected_profile", protected)
    monkeypatch.setattr(prepare, "pin_persistent_windows_root", data_pin)
    monkeypatch.setattr(prepare, "open_pinned_catalog_scope", catalog_pin)
    monkeypatch.setattr(prepare, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
    monkeypatch.setattr(prepare, "_write_marker_handle", flush)
    monkeypatch.setattr(prepare, "verify_bundled_quick_ping_tools", lambda: None)
    return SimpleNamespace(
        root=root, leaf=leaf, operator=operator, control=control, proof=proof, receipt=receipt,
        selection=selection, ticket=ticket, driver=root_driver, control_drivers=control_drivers,
        grant=control / approval._FILENAME, run=leaf / "raw" / "heartbeat" / "run-21",
    )


def test_preview_then_create_exact_bounded_host_grant(scene):
    f = scene
    before, before_control = _snapshot(f.root), _snapshot(f.operator)
    preview = prepare.preview_fixed_product_heartbeat_run(f.operator, _REQUEST)
    assert "device 1" in preview and "address 2 (PRIMARY 192.0.2.9)" in preview
    assert "3 Raw records" in preview and not f.run.exists()
    assert before == _snapshot(f.root) and before_control == _snapshot(f.operator)
    reviewed = []

    def confirm():
        assert reviewed == [preview] and not f.run.exists() and not f.grant.exists()
        return True

    effective = prepare.confirm_fixed_product_heartbeat_run(f.operator, _REQUEST, review=reviewed.append, confirm=confirm)
    assert effective == _LAUNCH
    stored = approval._read_native_grant(f.selection, f.receipt, effective)
    assert len(stored.slots) == 3 and stored.window_ms == 3000
    assert [slot.sequence for slot in stored.slots] == [1, 2, 3]
    assert all(slot.scope()[3:] == (3, 4, 1, 2, "PRIMARY", "192.0.2.9") for slot in stored.slots)
    assert set(_snapshot(f.root)) - set(before) == {
        f"12/raw/heartbeat/run-21/{i}.{suffix}" for i in range(1, 4) for suffix in ("raw", "receipt")
    }
    for path in f.run.iterdir():
        assert path.read_bytes() == b""
    assert all((f.root / path).read_bytes() == contents for path, contents in before.items())
    assert set(_snapshot(f.operator)) - set(before_control) == {"catalog-control/" + approval._FILENAME}
    assert not f.driver.handles and not any(driver.handles for driver in f.control_drivers)
    with pytest.raises(FileExistsError):
        prepare.confirm_fixed_product_heartbeat_run(f.operator, _REQUEST, review=lambda *_: None, confirm=lambda: True)


@pytest.mark.parametrize("fault", ["decline", "guard", "target", "generation", "occupied-run", "occupied-fact",
                                  "proof", "ticket", "expired", "grant", "tools", "partial", "missing-evidence"])
def test_refusal_no_grant_or_existing_data_overwrite(monkeypatch, scene, fault):
    f = scene
    request = _REQUEST
    if fault == "guard":
        (f.leaf / prepare._GUARD).unlink()
    elif fault == "target":
        request = replace(request, role="BACKUP")
    elif fault == "generation":
        request = replace(request, generation_id=5)
    elif fault == "occupied-run":
        f.run.mkdir(parents=True)
        (f.run / "1.raw").write_bytes(b"preserve")
    elif fault == "occupied-fact":
        with sqlite3.connect(f.leaf / "history.sqlite3") as db:
            # Existing sequence outside the newly requested three slots.
            db.execute("INSERT INTO heartbeat_facts VALUES (21,99,12,3,4,1,2,'PRIMARY','192.0.2.9',"
                       "'2026-01-01T12:00:00+08:00',1,'REPLY',1,100,?)", ("a"*64,))
        db.close()
    elif fault == "proof":
        (f.proof / "heartbeat-site-12-run-21-consumed.proof").touch()
    elif fault == "ticket":
        (f.control / f"product-native-launch-{_LAUNCH}-consumed.proof").touch()
    elif fault == "expired":
        f.ticket.update(issued_at_unix=1, expires_at_unix=2)
        (f.control / launch._FILENAME).write_bytes(launch._canonical(f.ticket))
    elif fault == "grant":
        f.grant.write_bytes(b"old partial")
    elif fault == "tools":
        def unavailable():
            raise FileNotFoundError("native tools unavailable")
        monkeypatch.setattr(prepare, "verify_bundled_quick_ping_tools", unavailable)
    elif fault == "partial":
        f.driver.fail_flush = "2.receipt"
    elif fault == "missing-evidence":
        f.proof.rmdir()
    before, before_control = _snapshot(f.root), _snapshot(f.operator)
    with pytest.raises((OSError, ValueError, RuntimeError, DatabaseError)):
        prepare.confirm_fixed_product_heartbeat_run(
            f.operator, request, review=lambda *_: None, confirm=lambda: fault != "decline",
        )
    assert all((f.root / path).read_bytes() == contents for path, contents in before.items())
    assert before_control == _snapshot(f.operator)
    if fault == "partial":
        assert f.run.exists() and (f.run / "1.raw").read_bytes() == b""
        f.driver.fail_flush = None
        with pytest.raises(FileExistsError):
            prepare.confirm_fixed_product_heartbeat_run(f.operator, request, review=lambda *_: None, confirm=lambda: True)
    elif fault != "occupied-run":
        assert before == _snapshot(f.root)
    assert not f.driver.handles


DatabaseError = sqlite3.DatabaseError


def test_create_evidence_only_with_explicit_confirmation(monkeypatch, scene):
    f = scene
    f.proof.rmdir()
    before = _snapshot(f.root)
    def create(control, *, forbidden):
        assert control.canonical_root == f.control
        assert control.file_id in forbidden
        f.proof.mkdir(exist_ok=False)
        return control.volume_id, "f"*32
    monkeypatch.setattr(prepare, "create_heartbeat_evidence_profile", create)
    with pytest.raises(PermissionError):
        prepare.prepare_fixed_heartbeat_evidence(f.operator, review=lambda _: None, confirm=lambda: False)
    assert not f.proof.exists()
    assert prepare.prepare_fixed_heartbeat_evidence(f.operator, review=lambda _: None, confirm=lambda: True)[1] == "f"*32
    assert _snapshot(f.root) == before and not f.grant.exists()
    with pytest.raises(FileExistsError):
        prepare.prepare_fixed_heartbeat_evidence(f.operator, review=lambda _: None, confirm=lambda: True)


def test_common_evidence_profile_fixed_heartbeat_child(monkeypatch, tmp_path):
    parent = tmp_path / "catalog-control"
    parent.mkdir()
    control = SimpleNamespace(canonical_root=parent, volume_id="1"*16, file_id="2"*32,
                              acl=SimpleNamespace(_owner="S-1-5-21-1"))
    child = parent / "heartbeat-evidence"
    monkeypatch.setattr(profile_helper, "_create_native_directory", lambda path, _: path.mkdir(exist_ok=False))
    @contextmanager
    def protected(path):
        assert path == child
        yield SimpleNamespace(canonical_root=child, volume_id=control.volume_id, file_id="3"*32)
    monkeypatch.setattr(profile_helper, "_protected_profile", protected)
    assert profile_helper.create_heartbeat_evidence_profile(control, forbidden=set()) == ("1"*16, "3"*32)
    with pytest.raises(FileExistsError):
        profile_helper.create_heartbeat_evidence_profile(control, forbidden=set())


@pytest.mark.parametrize("packaged", [False, True])
def test_exact_local_console_requires_typed_approval(monkeypatch, scene, capsys, packaged):
    from netconsole.backend import v2_persistent_product_child as child
    f = scene
    monkeypatch.setattr(prepare, "sys", SimpleNamespace(argv=["NetConsoleBackend.exe", prepare._COMMAND, "--confirm-run"], stderr=None))
    monkeypatch.setattr(prepare, "_local_console", lambda **_: False)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: pytest.fail("operator profile opened"))
    assert (prepare.packaged_main() if packaged else prepare.main(["--confirm-run"])) == 1
    monkeypatch.setattr(prepare, "_local_console", lambda **_: True)
    assert prepare.main(["--confirm-run", "--target", "other"]) == 1
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: f.operator)
    monkeypatch.setattr(child, "_packaged_renderer_root", lambda: f.operator)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "")
    answers = iter(["21", "3", "4", "1", "2", "PRIMARY", "192.0.2.9", "3", "200", "100", "3000"])
    def typed(prompt):
        if "APPROVE HEARTBEAT" in prompt:
            assert not f.run.exists() and not f.grant.exists()
            assert "device 1" in capsys.readouterr().out
            return "APPROVE HEARTBEAT"
        return next(answers)
    monkeypatch.setattr("builtins.input", typed)
    assert (prepare.packaged_main() if packaged else prepare.main(["--confirm-run"])) == 0
    assert f.grant.exists() and f.run.exists()
    assert "no collection started" in capsys.readouterr().out


@windows_control
def test_native_operator_prepares_real_slot_identities_without_collecting(control_temp, monkeypatch):  # noqa: F811
    from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
    from netconsole.backend import v2_product_collector_source_prepare as source
    from netconsole.backend import v2_product_native_launch_prepare as stage_launch
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.repositories.v2_persistent_collector_source import FirstCollectorSource
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile, pin_persistent_windows_root

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    # This case proves actual native DATA/CONTROL allocation only. The
    # installed fping tool verifier has separate tests; it never launches.
    monkeypatch.setattr(prepare, "verify_bundled_quick_ping_tools", lambda: None)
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
            "devices": [{"device_id": 1, "name": "TEST device", "kind": "switch", "org_id": None, "retired": False}],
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
    request = replace(_REQUEST, source_id=registered.source_id, generation_id=registered.generation_id)
    _, effective, _ = stage_launch.stage_fixed_product_native_launch(operator, review=lambda *_: None, confirm=lambda: True)
    prepare.prepare_fixed_heartbeat_evidence(operator, review=lambda *_: None, confirm=lambda: True)
    assert prepare.preview_fixed_product_heartbeat_run(operator, request)
    assert prepare.confirm_fixed_product_heartbeat_run(
        operator, request, review=lambda *_: None, confirm=lambda: True,
    ) == effective
    selection = controls.read_fixed_catalog_selection(operator)
    receipt = controls.read_approved_catalog_receipt(selection.location, expected_site_id=12, expected_site_schema=3)
    grant = approval._read_native_grant(selection, receipt, effective)
    assert len(grant.slots) == request.slot_count
    assert grant.slots[0].reservation.guard_file_id == result.collector_guard_file_id
    folder = root / "12" / "raw" / "heartbeat" / "run-21"
    assert len(list(folder.iterdir())) == 6 and all(p.stat().st_size == 0 for p in folder.iterdir())
    assert launch.consume_product_native_launch(selection, receipt) == effective
    factory = approval.bind_product_heartbeat_factory(selection, receipt, effective)
    assert factory is not None and factory.run_id == request.run_id
    assert not list((control / "heartbeat-evidence").iterdir())
