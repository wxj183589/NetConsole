"""Consent and exact primary grant issuance with synthetic DATA and protected pins."""
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_catalog_write_prepare as prepare
from netconsole.backend import v2_product_heartbeat_prepare as primary
from netconsole.backend.v2_product_host_approval import _bind_product_catalog_write_owner
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.storage import v2_host_operator_approval as grants
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from test_v2_persistent_syslog_raw_run import RunDriver, _VOLUME


@pytest.fixture
def scenario(monkeypatch, tmp_path):
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())  # synthetic profile only
    root = tmp_path / "synthetic-data"
    root.mkdir()
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    site = initialize_integer_site(root, 12)
    line = site.register_organization("synthetic line", "line")
    site.register_site_profile("synthetic site", line)
    site.set_syslog_settings()
    site.register_device("synthetic seed", kind="switch")
    (site.directory / prepare._GUARD).touch()
    operator = tmp_path / "NetConsole-V2-Operator"
    operator.mkdir()
    control = operator / "catalog-control"
    control.mkdir()
    selected = operator / "catalog-selection.json"
    selected.touch()
    enrolled = control / "catalog-enrollment.json"
    enrolled.touch()
    driver = RunDriver(root)
    volume = f"{_VOLUME:016x}"
    driver.ids[root] = bytes.fromhex("e"*32)
    driver.ids[operator] = bytes.fromhex("c"*32)
    driver.ids[control] = bytes.fromhex("d"*32)
    selection = ApprovedCatalogSelection(TrustedCatalogReceiptLocation(control, volume, "d"*32), 12)
    receipt = ApprovedCatalogReceipt(
        root, volume, "e"*32, 12, 3, sha256(prepare._static_snapshot(site)).hexdigest(), "2"*64,
    )
    f = SimpleNamespace(
        root=root, site=site, operator=operator, control=control, selection=selection, receipt=receipt,
        driver=driver, path=control / prepare._GRANT, intent=control / prepare._LAUNCH_INTENT,
        stale_receipt=False, wrong_root=False,
    )

    @contextmanager
    def pin(path):
        with ExitStack() as held:
            _, identity = driver.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(
                api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                volume_id=volume, file_id=(
                    "f"*32 if path == root and f.wrong_root else bytes(identity.file_id).hex()
                ),
            )

    @contextmanager
    def scope(enrollment):
        # The Windows pinned READY reader is separate; this seam verifies exact
        # requested enrollment then uses the actual synthetic SQLite Static.
        assert enrollment.root == root and enrollment.site_id == 12
        assert enrollment.approved_ready_marker_sha256 == receipt.ready_marker_sha256
        assert enrollment.approved_snapshot_sha256 == receipt.static_snapshot_sha256
        yield SimpleNamespace(site_id=12, directory=site.directory)

    def read_selection(path):
        assert path == operator and selected in driver.handles
        return selection

    def read_receipt(location, **kwargs):
        assert location == selection.location and enrolled in driver.handles
        return replace(receipt, ready_marker_sha256="7"*64) if f.stale_receipt else receipt

    monkeypatch.setattr(primary, "_protected_profile", pin)
    monkeypatch.setattr(primary, "read_fixed_catalog_selection", read_selection)
    monkeypatch.setattr(primary, "read_approved_catalog_receipt", read_receipt)
    monkeypatch.setattr(grants, "_protected_profile", pin)
    monkeypatch.setattr(prepare, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(prepare, "open_pinned_catalog_scope", scope)
    monkeypatch.setattr(prepare, "_write_marker_handle", driver.flush)
    return f


def test_explicit_grant_consumed_by_actual_product_write_owner(scenario):
    f = scenario
    assert _bind_product_catalog_write_owner(f.selection, f.receipt, "a"*32) is None
    before = prepare._static_snapshot(f.site)

    def review(receipt):
        assert receipt == f.receipt and not f.path.exists()
        assert f.driver.handles[f.site.directory / prepare._GUARD] is True

    assert prepare.prepare_fixed_product_catalog_write(f.operator, review=review, confirm=lambda: True) == 12
    assert prepare._static_snapshot(f.site) == before and not f.intent.exists()
    owner = _bind_product_catalog_write_owner(f.selection, f.receipt, "a"*32)
    assert owner is not None and owner.receipt == f.receipt and owner.launch_id == "a"*32
    assert _bind_product_catalog_write_owner(f.selection, replace(f.receipt, ready_marker_sha256="7"*64), "a"*32) is None
    assert _bind_product_catalog_write_owner(f.selection, replace(f.receipt, root_file_id="f"*32), "a"*32) is None


@pytest.mark.parametrize("failure", ["declined", "wrong-root", "stale-receipt", "existing", "intent", "flush"])
def test_preparation_fail_closed_without_grant_overwrite(scenario, failure):
    f = scenario
    before = prepare._static_snapshot(f.site)
    if failure == "wrong-root":
        f.wrong_root = True
    if failure == "existing":
        f.path.write_bytes(b"prior proof")
    if failure == "intent":
        f.intent.write_bytes(b"prior launch")
    if failure == "flush":
        f.driver.fail_flush = f.path.name

    def confirm():
        if failure == "stale-receipt":
            f.stale_receipt = True
        return failure != "declined"

    with pytest.raises((OSError, ValueError, RuntimeError)):
        prepare.prepare_fixed_product_catalog_write(f.operator, review=lambda _: None, confirm=confirm)
    if failure == "existing":
        assert f.path.read_bytes() == b"prior proof"
    elif failure == "flush":
        assert f.path.read_bytes() == b""
    else:
        assert not f.path.exists()
    assert prepare._static_snapshot(f.site) == before and not f.driver.handles


def test_cli_refuses_noninteractive_or_extra_args(monkeypatch):
    monkeypatch.setattr(prepare, "_local_console", lambda **_: False)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: pytest.fail("opened operator profile"))
    assert prepare.main([]) == 1
    assert prepare.main(["--confirm-prepare", "--allow-production-write"]) == 1
    assert prepare.main(["--confirm-prepare"]) == 1


def test_cli_requires_typed_confirmation_and_describes_scope(scenario, monkeypatch, capsys):
    f = scenario
    monkeypatch.setattr(prepare, "_local_console", lambda **_: True)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: f.operator)

    def typed(prompt):
        assert "APPROVE CATALOG" in prompt and not f.path.exists()
        printed = capsys.readouterr().out
        assert "site: 12" in printed and repr(str(f.root)) in printed
        assert f.receipt.ready_marker_sha256 in printed and "does not authorize collection" in printed
        return "APPROVE CATALOG"

    monkeypatch.setattr("builtins.input", typed)
    assert prepare.main(["--confirm-prepare"]) == 0
    assert "NETCONSOLE_V2_CATALOG_WRITE_PREPARED" in capsys.readouterr().out
    assert f.path.exists() and not f.intent.exists()
