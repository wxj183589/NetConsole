"""Independent preparation intent staging only: synthetic DATA, emulated native CONTROL."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
import json
import os
import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector
from netconsole.backend import v2_product_quick_ping_intent as staging
from netconsole.backend import v2_product_quick_ping_prepare as prepare
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage import v2_host_operator_approval as grants
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from test_v2_persistent_collector_lease import _snapshot, enrolled as enrolled, quick_ping as quick_ping
from test_v2_persistent_syslog_raw_run import RunDriver
from test_v2_product_quick_ping_native_control import _acl, _record, control_temp as control_temp
import test_v2_persistent_syslog_raw_run as fake_native

_ADDRESS = "192.0.2.2"


@pytest.fixture()
def scene(quick_ping, tmp_path, monkeypatch):
    scope, tasks, guard, _opened, _exclusive = quick_ping
    enrollment = scope.reservation.enrollment
    data = enrollment.root
    leaf = tasks.parent
    operator = tmp_path / "NetConsole-V2-Operator"
    profile = operator / "catalog-control"
    profile.mkdir(parents=True)
    selection_path = operator / "catalog-selection.json"
    receipt_path = profile / "catalog-enrollment.json"
    selection_path.touch()
    receipt_path.touch()
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())  # disposable synthetic profile only
    volume = enrollment.approved_root_volume_id
    monkeypatch.setattr(fake_native, "_VOLUME", int(volume, 16))
    control_driver = RunDriver(profile)
    control_driver.ids.update({operator: b"u" * 16, profile: b"v" * 16})
    data_driver = RunDriver(leaf / "raw")
    data_driver.ids.update({
        leaf: b"b" * 16, guard: bytes.fromhex(scope.reservation.guard_file_id),
        leaf / "static.sqlite3": b"s" * 16, tasks: bytes.fromhex(scope.tasks_file_id),
        leaf / "history.sqlite3": b"h" * 16, leaf / "raw": b"r" * 16,
    })
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(profile, volume, control_driver.ids[profile].hex()), enrollment.site_id,
    )
    receipt = ApprovedCatalogReceipt(
        data, volume, enrollment.approved_root_file_id, enrollment.site_id, 3,
        enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )

    @contextmanager
    def protected(path):
        assert path in {operator, profile}
        with ExitStack() as held:
            _, identity = control_driver.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(api=control_driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                                  volume_id=volume, file_id=bytes(identity.file_id).hex())

    @contextmanager
    def data_pin(path):
        assert path == data
        yield SimpleNamespace(api=data_driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=volume, file_id=enrollment.approved_root_file_id)

    @contextmanager
    def catalog_pin(candidate):
        assert candidate == enrollment
        ended = Event()
        try:
            yield _ReadOnlySite(leaf, candidate.site_id, ended)
        finally:
            ended.set()

    def read_selection(path):
        assert path == operator
        return selection

    def read_receipt(location, **options):
        assert location == selection.location and options == {
            "expected_site_id": enrollment.site_id, "expected_site_schema": 3,
        }
        return receipt

    def forbidden(*_a, **_kw):
        pytest.fail("intent authoring attempted a DATA writer or collector authorization")

    monkeypatch.setattr(data_driver, "create_empty_raw_slot", forbidden)
    monkeypatch.setattr(data_driver, "flush", forbidden)
    monkeypatch.setattr(staging, "_protected_profile", protected)
    monkeypatch.setattr(grants, "_protected_profile", protected)
    monkeypatch.setattr(staging, "pin_persistent_windows_root", data_pin)
    monkeypatch.setattr(staging, "open_pinned_catalog_scope", catalog_pin)
    monkeypatch.setattr(staging, "read_fixed_catalog_selection", read_selection)
    monkeypatch.setattr(staging, "read_approved_catalog_receipt", read_receipt)
    monkeypatch.setattr(prepare, "read_fixed_catalog_selection", read_selection)
    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", read_receipt)
    monkeypatch.setattr(staging, "_write_marker_handle", control_driver.flush)
    monkeypatch.setattr(prepare, "prepare_persistent_quick_ping", forbidden)
    monkeypatch.setattr(prepare, "provision_persistent_quick_ping_raw", forbidden)
    return SimpleNamespace(
        operator=operator, profile=profile, selection_path=selection_path, receipt_path=receipt_path,
        control=control_driver, data=data_driver, root=data, guard=guard, request=scope.approved_request,
        selection=selection, receipt=receipt, scope=scope, intent=profile / prepare._INTENT,
        grant=profile / prepare._GRANT,
    )


def test_preview_and_explicit_stage_use_current_bindings_without_data_writes(scene):
    f = scene
    before_data = _snapshot(f.root)
    before_control = _snapshot(f.operator)
    text = staging.preview_fixed_product_quick_ping_intent(f.operator, f.request, _ADDRESS, 5)
    assert "device 11, address 22 (BACKUP 192.0.2.2)" in text
    assert "Admission 47, source 7, generation 2, Raw slots 5" in text
    assert _snapshot(f.operator) == before_control and not f.control.handles and not f.data.handles
    reviews = []

    def review(value):
        assert value == text and f.selection_path in f.control.handles and f.receipt_path in f.control.handles
        assert f.guard in f.data.handles and not any(f.data.handles.values())
        assert not f.intent.exists() and not f.grant.exists()
        reviews.append(value)

    def confirm():
        assert reviews == [text] and f.guard in f.data.handles and not f.grant.exists()
        return True

    expiry = staging.stage_fixed_product_quick_ping_intent(f.operator, f.request, _ADDRESS, 5, review=review, confirm=confirm)
    record = json.loads(f.intent.read_bytes())
    assert set(record) == prepare._INTENT_FIELDS
    assert (record["site_id"], record["source_id"], record["generation_id"], record["device_id"],
            record["address_id"], record["role"], record["approved_address"]) == ("8", 7, 2, 11, 22, "BACKUP", _ADDRESS)
    assert record["expires_at_unix"] == expiry and expiry - record["issued_at_unix"] == 900
    assert record["grant_file_id"] == f.control.ids[f.grant].hex()
    assert f.grant.read_bytes() == b"" and _snapshot(f.root) == before_data
    assert set(_snapshot(f.operator)) - set(before_control) == {
        f.intent.relative_to(f.operator), f.grant.relative_to(f.operator),
    }
    assert "BACKUP 192.0.2.2" in prepare.inspect_fixed_product_quick_ping(f.operator)
    saved = _snapshot(f.operator)
    with pytest.raises(FileExistsError):
        staging.stage_fixed_product_quick_ping_intent(f.operator, f.request, _ADDRESS, 5, review=review, confirm=confirm)
    assert _snapshot(f.operator) == saved and _snapshot(f.root) == before_data
    assert not f.control.handles and not f.data.handles


@pytest.mark.parametrize("failure", ["missing-guard", "stale-generation", "unbound-source", "wrong-ip", "wrong-role",
                                     "consumed-id", "wrong-site", "existing-grant", "existing-intent", "declined"])
def test_no_prerequisite_or_consent_never_creates_or_overwrites_control(scene, failure):
    f = scene
    request, address = f.request, _ADDRESS
    if failure == "missing-guard":
        f.guard.unlink()
    elif failure == "stale-generation":
        request = replace(request, generation_id=1)
    elif failure == "unbound-source":
        request = replace(request, source_id=9)
    elif failure == "wrong-ip":
        address = "192.0.2.9"
    elif failure == "wrong-role":
        request = replace(request, role="PRIMARY")
    elif failure == "consumed-id":
        collector.admit_persistent_quick_ping(f.scope, f.request)
    elif failure == "wrong-site":
        request = replace(request, site_id=9)
    elif failure == "existing-grant":
        f.grant.touch()
    elif failure == "existing-intent":
        f.intent.write_bytes(b"preserve prior or partial intent")
    before = _snapshot(f.operator), _snapshot(f.root)
    review = Mock()
    confirm = Mock(return_value=False)
    with pytest.raises((OSError, ValueError)) as rejected:
        staging.stage_fixed_product_quick_ping_intent(f.operator, request, address, 4, review=review, confirm=confirm)
    if failure == "missing-guard":
        assert str(rejected.value) == "COLLECTOR_GUARD_ABSENT"
    elif failure == "consumed-id":
        assert str(rejected.value) == "ADMISSION_ALREADY_CONSUMED"
    elif failure in {"stale-generation", "unbound-source", "wrong-ip", "wrong-role"}:
        assert str(rejected.value) == "CURRENT_STATIC_TARGET_OR_SOURCE_BINDING_UNAVAILABLE"
    if failure == "declined":
        review.assert_called_once()
        confirm.assert_called_once()
    else:
        review.assert_not_called()
        confirm.assert_not_called()
    assert (_snapshot(f.operator), _snapshot(f.root)) == before
    assert not f.control.handles and not f.data.handles


@pytest.mark.parametrize("fault", ["grant-flush", "intent-flush", "scope-changed"])
def test_partial_or_changed_publication_never_reuses_existing_slots(scene, monkeypatch, fault):
    f = scene
    if fault == "scope-changed":
        receipts = iter((f.receipt, replace(f.receipt, static_snapshot_sha256="9" * 64)))
        monkeypatch.setattr(staging, "read_approved_catalog_receipt", lambda *_a, **_kw: next(receipts))
    else:
        f.control.fail_flush = (f.grant if fault == "grant-flush" else f.intent).name
    before = _snapshot(f.root)
    with pytest.raises((OSError, ValueError)):
        staging.stage_fixed_product_quick_ping_intent(f.operator, f.request, _ADDRESS, 4,
                                                      review=lambda _: None, confirm=lambda: True)
    assert _snapshot(f.root) == before
    if fault == "scope-changed":
        assert not f.grant.exists() and not f.intent.exists()
    else:
        assert f.grant.read_bytes() == b""
        assert f.intent.exists() == (fault == "intent-flush")
        saved = _snapshot(f.operator)
        f.control.fail_flush = None
        with pytest.raises(FileExistsError):
            staging.stage_fixed_product_quick_ping_intent(f.operator, f.request, _ADDRESS, 4,
                                                          review=lambda _: None, confirm=lambda: True)
        assert _snapshot(f.operator) == saved
    assert not f.control.handles and not f.data.handles


def test_console_requires_exact_local_mode_and_confirmation(scene, monkeypatch, capsys):
    f = scene
    runtime = SimpleNamespace(platform="win32", stdin=SimpleNamespace(isatty=lambda: True),
                              stdout=SimpleNamespace(isatty=lambda: True), stderr=sys.stderr)
    monkeypatch.setattr(prepare, "sys", runtime)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: f.operator)
    for key in ("NETCONSOLE_RUNTIME_MODE", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_DEV_REAL_DATA",
                "NETCONSOLE_ALLOW_PRODUCTION_WRITE", "NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT",
                "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_V2_TEST_HOME"):
        monkeypatch.delenv(key, raising=False)
    entries = ["47", "7", "2", "11", "22", "BACKUP", _ADDRESS, "4"]
    values = iter(entries)
    monkeypatch.setattr("builtins.input", lambda _: next(values))
    assert prepare.main(["--preview-intent"]) == 0
    assert "INTENT_PREVIEW" in capsys.readouterr().out and not f.grant.exists() and not f.intent.exists()
    values = iter(entries + ["no"])
    assert prepare.main(["--stage-intent"]) == 1
    assert not f.grant.exists() and not f.intent.exists()
    values = iter(entries + ["CONFIRM INTENT"])
    assert prepare.main(["--stage-intent"]) == 0
    assert "INTENT_STAGED" in capsys.readouterr().out and f.grant.read_bytes() == b""
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: pytest.fail("untrusted console accessed profile"))
    assert prepare.main(["--stage-intent", "C:/arbitrary"]) == 1
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    assert prepare.main(["--stage-intent"]) == 1


@pytest.mark.skipif(os.name != "nt", reason="native NTFS CONTROL only")
def test_native_control_stages_and_reopens_exact_empty_grant_and_intent(scene, control_temp, monkeypatch):
    from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
    from netconsole.core.v2_integer_identity import encode_id
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

    f = scene
    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    profile = operator / "catalog-control"
    profile.mkdir()
    _acl(profile)
    # The receipt remains the explicit synthetic TEST DATA fixture. Only the
    # separate temporary CONTROL storage uses actual Win32 creation/ACL/flush.
    synthetic_receipt = profile / "catalog-enrollment.json"
    synthetic_receipt.touch(exist_ok=False)
    _acl(synthetic_receipt)
    with pin_operator_private_windows_profile(profile) as pinned:
        volume, profile_id = pinned.volume_id, pinned.file_id
    _record(operator / "catalog-selection.json", kind="netconsole-v2-catalog-selection", schema=1,
            site_id=encode_id(f.request.site_id), volume_id=volume, file_id=profile_id)
    selection = controls.read_fixed_catalog_selection(operator)

    def fixture_receipt(location, **options):
        assert location == selection.location and options["expected_site_id"] == f.request.site_id
        return f.receipt

    monkeypatch.setattr(staging, "_protected_profile", controls._protected_profile)
    monkeypatch.setattr(grants, "_protected_profile", controls._protected_profile)
    monkeypatch.setattr(staging, "read_fixed_catalog_selection", controls.read_fixed_catalog_selection)
    monkeypatch.setattr(prepare, "read_fixed_catalog_selection", controls.read_fixed_catalog_selection)
    monkeypatch.setattr(staging, "read_approved_catalog_receipt", fixture_receipt)
    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", fixture_receipt)
    monkeypatch.setattr(staging, "_write_marker_handle", _write_marker_handle)
    before = _snapshot(f.root)
    expiry = staging.stage_fixed_product_quick_ping_intent(operator, f.request, _ADDRESS, 4,
                                                           review=lambda _: None, confirm=lambda: True)
    actual_intent, actual_grant = profile / prepare._INTENT, profile / prepare._GRANT
    payload = json.loads(actual_intent.read_bytes())
    assert payload["expires_at_unix"] == expiry and actual_grant.read_bytes() == b""
    with pin_operator_private_windows_profile(profile) as pinned, ExitStack() as held:
        _, grant_id = staging._pin_raw_object(pinned, actual_grant, held)
        assert payload["grant_file_id"] == grant_id
    assert "BACKUP 192.0.2.2" in prepare.inspect_fixed_product_quick_ping(operator)
    old = actual_intent.read_bytes()
    with pytest.raises(FileExistsError):
        staging.stage_fixed_product_quick_ping_intent(operator, f.request, _ADDRESS, 4,
                                                      review=lambda _: pytest.fail("occupied intent prompted"), confirm=lambda: True)
    assert actual_intent.read_bytes() == old and actual_grant.read_bytes() == b"" and _snapshot(f.root) == before


@pytest.mark.parametrize("mode", ["--preview-intent", "--stage-intent"])
def test_frozen_console_dispatches_only_fixed_local_intent_modes(scene, monkeypatch, mode):
    from netconsole.backend import v2_persistent_product_child as product

    f = scene
    runtime = SimpleNamespace(platform="win32", argv=["NetConsoleBackend.exe", prepare._PACKAGED_COMMAND, mode],
                              stdin=SimpleNamespace(isatty=lambda: True), stdout=SimpleNamespace(isatty=lambda: True),
                              stderr=sys.stderr)
    monkeypatch.setattr(prepare, "sys", runtime)
    for key in ("NETCONSOLE_RUNTIME_MODE", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_DEV_REAL_DATA",
                "NETCONSOLE_ALLOW_PRODUCTION_WRITE", "NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT",
                "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_V2_TEST_HOME"):
        monkeypatch.delenv(key, raising=False)
    lookup = Mock(return_value=f.operator)
    check_bundle = Mock(return_value=None)
    run = Mock()
    monkeypatch.setattr(prepare, "_windows_operator_directory", lookup)
    monkeypatch.setattr(product, "_packaged_renderer_root", check_bundle)
    monkeypatch.setattr(staging, "run_local_intent_command", run)
    runtime.argv.append("C:/alternate")
    assert prepare.packaged_main() == 1
    lookup.assert_not_called()
    check_bundle.assert_not_called()
    run.assert_not_called()
    runtime.argv.pop()
    assert prepare.packaged_main() == 0
    check_bundle.assert_called_once()
    lookup.assert_called_once()
    run.assert_called_once_with(f.operator, mode)
    assert os.environ["NETCONSOLE_RUNTIME_MODE"] == "desktop-packaged"
