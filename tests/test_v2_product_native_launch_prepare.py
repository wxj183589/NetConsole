"""Local operator launch preparation, synthetic CONTROL only and opt-in real ACL."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from netconsole.backend import v2_product_native_launch as consumer
from netconsole.backend import v2_product_native_launch_prepare as prepare
from netconsole.storage import v2_host_operator_approval as grants
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from test_v2_persistent_syslog_raw_run import RunDriver, _VOLUME
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401

_LAUNCH = "a" * 32


@pytest.fixture
def fixture(monkeypatch, tmp_path):
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())  # synthetic profile only
    operator = tmp_path / "NetConsole-V2-Operator"
    operator.mkdir()
    control = operator / "catalog-control"
    control.mkdir()
    selection_path = operator / "catalog-selection.json"
    receipt_path = control / "catalog-enrollment.json"
    selection_path.touch()
    receipt_path.touch()
    driver = RunDriver(control)
    driver.ids[operator] = bytes.fromhex("c" * 32)
    driver.ids[control] = bytes.fromhex("d" * 32)
    volume = f"{_VOLUME:016x}"
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(control, volume, driver.ids[control].hex()), 12,
    )
    receipt = ApprovedCatalogReceipt(
        tmp_path / "never-open-data", volume, "e" * 32, 12, 3, "1" * 64, "2" * 64,
    )

    @contextmanager
    def protected(path):
        assert path in {operator, control}
        with ExitStack() as held:
            _, identity = driver.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(
                api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                canonical_root=path, volume_id=volume, file_id=bytes(identity.file_id).hex(),
            )

    def read_selection(path):
        assert path == operator and selection_path in driver.handles
        return selection

    def read_receipt(location, **kwargs):
        assert location == selection.location
        assert kwargs == {"expected_site_id": 12, "expected_site_schema": 3}
        assert receipt_path in driver.handles
        return receipt

    monkeypatch.setattr(prepare, "_protected_profile", protected)
    monkeypatch.setattr(grants, "_protected_profile", protected)
    monkeypatch.setattr(prepare, "read_fixed_catalog_selection", read_selection)
    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", read_receipt)
    monkeypatch.setattr(prepare, "_write_marker_handle", driver.flush)
    monkeypatch.setattr(consumer, "_write_marker_handle", driver.flush)
    monkeypatch.setattr(prepare, "token_hex", lambda size: _LAUNCH if size == 16 else pytest.fail("wrong size"))
    return SimpleNamespace(
        operator=operator, control=control, selection=selection, receipt=receipt, driver=driver,
        ticket=control / prepare._FILENAME, proof=control / f"product-native-launch-{_LAUNCH}-consumed.proof",
        selection_path=selection_path, receipt_path=receipt_path,
    )


def test_stage_review_and_confirmation_then_consume_exact_immutable_ticket(fixture):
    f = fixture
    calls = []

    def review(site, launch, ttl):
        assert f.selection_path in f.driver.handles and f.receipt_path in f.driver.handles
        assert not f.ticket.exists()
        calls.append((site, launch, ttl))

    def confirm():
        assert calls == [(12, _LAUNCH, 900)] and not f.ticket.exists()
        return True

    site, launch, expiry = prepare.stage_fixed_product_native_launch(f.operator, review=review, confirm=confirm)
    assert (site, launch) == (12, _LAUNCH)
    record = json.loads(f.ticket.read_bytes())
    assert record["expires_at_unix"] == expiry
    assert expiry - record["issued_at_unix"] == 900
    assert set(record) == consumer._FIELDS and record["static_snapshot_sha256"] == f.receipt.static_snapshot_sha256
    assert not f.driver.handles and not f.receipt.root.exists()
    assert consumer.consume_product_native_launch(f.selection, f.receipt) == _LAUNCH
    assert consumer.consume_product_native_launch(f.selection, f.receipt) is None
    assert not f.receipt.root.exists()


@pytest.mark.parametrize("fault", ["decline", "existing", "empty", "proof", "changed", "write-fails", "additive"])
def test_stage_refuses_unsafe_reuse_and_unconfirmed_writes(monkeypatch, fixture, fault):
    f = fixture
    review = Mock()
    confirm = Mock(return_value=fault != "decline")
    if fault in {"existing", "empty"}:
        f.ticket.write_bytes(b"prior" if fault == "existing" else b"")
    if fault == "proof":
        f.proof.write_bytes(b"ambiguous")
    if fault == "changed":
        values = iter([f.receipt, replace(f.receipt, static_snapshot_sha256="f"*64)])
        monkeypatch.setattr(prepare, "read_approved_catalog_receipt", lambda *_a, **_k: next(values))
    if fault == "write-fails":
        f.driver.fail_flush = f.ticket.name
    if fault == "additive":
        monkeypatch.setattr(prepare, "read_fixed_catalog_selection", lambda _: replace(f.selection, additive=True))
    with pytest.raises((OSError, RuntimeError, ValueError)):
        prepare.stage_fixed_product_native_launch(f.operator, review=review, confirm=confirm)
    if fault in {"existing", "empty", "proof", "additive"}:
        review.assert_not_called()
        confirm.assert_not_called()
    if fault in {"existing", "empty", "write-fails"}:
        assert f.ticket.read_bytes() == (b"prior" if fault == "existing" else b"")
        # Even failure before native readback cannot reuse the fixed ticket.
        f.driver.fail_flush = None
        with pytest.raises(FileExistsError):
            prepare.stage_fixed_product_native_launch(f.operator, review=review, confirm=confirm)
    else:
        assert not f.ticket.exists()
    assert not f.driver.handles and not f.receipt.root.exists()


@pytest.mark.parametrize("schema", [4, 2, 5])
def test_stage_rejects_nonlegacy_receipt_before_review_or_ticket(monkeypatch, fixture, schema):
    """No split launch is issued until typed target and writer contracts exist."""
    f = fixture
    raw = json.dumps({
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "state": "READY",
        "root": str(f.receipt.root), "root_volume_id": f.receipt.root_volume_id,
        "root_file_id": f.receipt.root_file_id, "site_id": 12, "site_schema": schema,
        "static_snapshot_sha256": f.receipt.static_snapshot_sha256,
        "ready_marker_sha256": f.receipt.ready_marker_sha256,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def read_receipt(location, *, expected_site_id, expected_site_schema):
        assert f.receipt_path in f.driver.handles
        return controls._parse(raw, location, expected_site_id, expected_site_schema)

    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", read_receipt)
    review, confirm = Mock(), Mock(return_value=True)
    with pytest.raises(ValueError):
        prepare.stage_fixed_product_native_launch(f.operator, review=review, confirm=confirm)
    review.assert_not_called()
    confirm.assert_not_called()
    assert not f.ticket.exists() and not f.proof.exists()
    assert not f.receipt.root.exists() and not f.driver.handles


def test_cli_requires_explicit_console_and_exact_mode(monkeypatch):
    stdin = SimpleNamespace(isatty=lambda: True)
    stdout = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(prepare, "sys", SimpleNamespace(platform="win32", stdin=stdin, stdout=stdout, stderr=None))
    for key in (
        "NETCONSOLE_RUNTIME_MODE", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_DEV_REAL_DATA",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE", "NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT",
        "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_V2_TEST_HOME",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: pytest.fail("operator opened"))
    assert prepare.main([]) == 1
    assert prepare.main(["--confirm-prepare", "extra"]) == 1
    monkeypatch.setattr(stdin, "isatty", lambda: False)
    assert prepare.main(["--confirm-prepare"]) == 1
    monkeypatch.setattr(stdin, "isatty", lambda: True)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", "not-allowed")
    assert prepare.main(["--confirm-prepare"]) == 1


@pytest.mark.parametrize("packaged", [False, True])
def test_cli_shows_exact_scope_and_stages_only_after_typed_confirmation(monkeypatch, fixture, capsys, packaged):
    from netconsole.backend import v2_persistent_product_child as child

    f = fixture
    stdin = SimpleNamespace(isatty=lambda: True)
    stdout = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(prepare, "sys", SimpleNamespace(
        platform="win32", stdin=stdin, stdout=stdout, stderr=None,
        argv=["NetConsoleBackend.exe", "--v2-native-launch-prepare", "--confirm-prepare"],
    ))
    for key in (
        "NETCONSOLE_RUNTIME_MODE", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_DEV_REAL_DATA",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE", "NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT",
        "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_V2_TEST_HOME",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: f.operator)
    monkeypatch.setattr(child, "_packaged_renderer_root", lambda: f.operator / "synthetic-bundle")

    def typed(prompt):
        assert "PREPARE" in prompt and not f.ticket.exists()
        printed = capsys.readouterr().out
        assert "site: 12" in printed and _LAUNCH in printed and "900 seconds" in printed
        return "PREPARE"

    monkeypatch.setattr("builtins.input", typed)
    assert (prepare.packaged_main() if packaged else prepare.main(["--confirm-prepare"])) == 0
    assert f.ticket.exists() and not f.receipt.root.exists()
    assert "NETCONSOLE_V2_NATIVE_LAUNCH_STAGED" in capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="requires real Windows protected CONTROL native pins")
def test_native_operator_console_stage_and_consume_without_data_path(control_temp):  # noqa: F811
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    control = operator / "catalog-control"
    control.mkdir()
    _acl(control)
    with pin_operator_private_windows_profile(control) as profile:
        selection = ApprovedCatalogSelection(
            TrustedCatalogReceiptLocation(control, profile.volume_id, profile.file_id), 12,
        )
        receipt = ApprovedCatalogReceipt(
            control_temp / "never-create-data", profile.volume_id, "e"*32, 12, 3, "1"*64, "2"*64,
        )
    selection_path = operator / "catalog-selection.json"
    selection_path.write_bytes(consumer._canonical({
        "kind": "netconsole-v2-catalog-selection", "schema": 1, "site_id": 12,
        "volume_id": selection.location.volume_id, "file_id": selection.location.file_id,
    }))
    _acl(selection_path)
    receipt_path = control / "catalog-enrollment.json"
    receipt_path.write_bytes(json.dumps({
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "state": "READY", "root": str(receipt.root),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
        "site_id": 12, "site_schema": 3, "static_snapshot_sha256": receipt.static_snapshot_sha256,
        "ready_marker_sha256": receipt.ready_marker_sha256,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    _acl(receipt_path)
    with pytest.raises(PermissionError):
        prepare.stage_fixed_product_native_launch(operator, review=lambda *_: None, confirm=lambda: False)
    assert not (control / prepare._FILENAME).exists()
    site, launch, _expiry = prepare.stage_fixed_product_native_launch(
        operator, review=lambda *_: None, confirm=lambda: True,
    )
    assert site == 12 and consumer.consume_product_native_launch(selection, receipt) == launch
    with pytest.raises(FileExistsError):
        prepare.stage_fixed_product_native_launch(operator, review=lambda *_: None, confirm=lambda: True)
    assert not receipt.root.exists()
