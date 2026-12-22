"""Synthetic stopped-site settings edit with optional native NTFS disposable CONTROL."""
from contextlib import ExitStack, closing
from hashlib import sha256
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend import v2_product_syslog_settings_prepare as prepare
from netconsole.repositories.v2_persistent_syslog_settings import save_stopped_syslog_settings
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_persistent_bootstrap import PERSISTENT_COLLECTOR_GUARD_NAME
from test_v2_product_collector_source_prepare import source_fixture  # noqa: F401
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401

_NEW = SyslogListenerConfig("127.0.0.1", 6514, False, True)


def _read(directory):
    with closing(sqlite3.connect((directory / "static.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT * FROM syslog_settings").fetchall()


@pytest.fixture
def stopped(source_fixture, monkeypatch):  # noqa: F811
    f = source_fixture
    f.guard.touch()
    selection = controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(f.control, f.receipt.root_volume_id, f.driver.ids[f.control].hex()), 12,
    )
    monkeypatch.setattr(prepare, "_protected_profile", f.pinned)
    monkeypatch.setattr(prepare, "pin_persistent_windows_root", f.pinned)
    monkeypatch.setattr(prepare, "read_fixed_catalog_selection", lambda *_: selection)
    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
    return f


@pytest.mark.parametrize("existing", [True, False])
def test_stopped_save_retains_all_other_data(stopped, existing):
    f = stopped
    with closing(sqlite3.connect(f.directory / "history.sqlite3")) as db, db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (11,2,3,'keep')")
    if not existing:
        with closing(sqlite3.connect(f.directory / "static.sqlite3")) as db, db:
            db.execute("DELETE FROM syslog_settings")
    before = {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3") if p.name != "static.sqlite3"}
    reports = []
    result = prepare.save_fixed_product_syslog_settings(f.operator, _NEW, review=reports.append, confirm=lambda: True)
    assert _read(f.directory) == [(12, "127.0.0.1", 6514, 0, 1)]
    assert result["site_id"] == 12 and result["guard_file_id"] == f.driver.ids[f.guard].hex()
    assert reports[0]["previous_configuration"] == (SyslogListenerConfig().as_settings() if existing else None)
    assert before == {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3") if p.name != "static.sqlite3"}
    assert f.guard.read_bytes() == b"" and not f.driver.handles
    assert not (f.control / "product-syslog-approval.json").exists()


@pytest.mark.parametrize("fault", ["decline", "guard-content", "changed-selection", "foreign-site", "locked-static"])
def test_invalid_or_unconfirmed_settings_preserve_existing_state(stopped, monkeypatch, fault):
    f = stopped
    if fault == "guard-content":
        f.guard.write_bytes(b"keep")
    elif fault == "foreign-site":
        with closing(sqlite3.connect(f.directory / "static.sqlite3")) as db, db:
            db.execute("UPDATE syslog_settings SET site_id=13")
    before = {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3")}
    with ExitStack() as held:
        if fault == "locked-static":
            db = held.enter_context(closing(sqlite3.connect(f.directory / "static.sqlite3", isolation_level=None)))
            db.execute("BEGIN IMMEDIATE")

        def confirm():
            if fault == "changed-selection":
                monkeypatch.setattr(prepare, "read_fixed_catalog_selection", lambda *_: None)
            return fault != "decline"

        with pytest.raises((OSError, ValueError, sqlite3.DatabaseError)):
            prepare.save_fixed_product_syslog_settings(f.operator, _NEW, review=lambda *_: None, confirm=confirm)
    assert before == {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3")}
    assert not f.driver.handles


def test_transaction_failure_after_review_rolls_back(stopped):
    f = stopped
    before = _read(f.directory)

    def fail():
        raise RuntimeError("synthetic recheck fault")

    with pytest.raises(RuntimeError, match="recheck fault"):
        save_stopped_syslog_settings(f.directory, 12, _NEW, confirm=lambda _: True, before_commit=fail)
    assert _read(f.directory) == before


@pytest.mark.parametrize("packaged", [False, True])
def test_cli_only_local_interactive_exact_save(stopped, monkeypatch, capsys, packaged):
    from netconsole.backend import v2_persistent_product_child as child

    f = stopped
    args = ["--confirm-save", "--address", "127.0.0.1", "--port", "6514", "--tcp-enabled", "0", "--udp-enabled", "1"]
    monkeypatch.setattr(prepare, "sys", SimpleNamespace(argv=["NetConsoleBackend.exe", prepare._COMMAND, *args], stderr=None))
    monkeypatch.setattr(prepare, "_local_console", lambda **_: False)
    monkeypatch.setattr(child, "_packaged_renderer_root", lambda: f.operator)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: pytest.fail("operator accessed"))
    run = lambda: prepare.packaged_main() if packaged else prepare.main(args)  # noqa: E731
    assert run() == 1
    monkeypatch.setattr(prepare, "_local_console", lambda **_: True)
    assert prepare.main([*args, "--data-root", "alternate"]) == 1
    assert prepare.main([*args[:-1], "0"]) == 1
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: f.operator)
    monkeypatch.setattr("builtins.input", lambda _: "NO")
    assert run() == 1
    assert _read(f.directory) == [(12, "0.0.0.0", 514, 1, 1)]
    monkeypatch.setattr("builtins.input", lambda _: "SAVE")
    assert run() == 0
    assert "NETCONSOLE_V2_SYSLOG_SETTINGS_SAVED" in capsys.readouterr().out
    assert _read(f.directory) == [(12, "127.0.0.1", 6514, 0, 1)]


@pytest.mark.skipif(os.name != "nt", reason="actual native NTFS disposable CONTROL fixture required")
def test_native_stopped_settings_and_competing_guard(control_temp, monkeypatch):  # noqa: F811
    from netconsole.core import runtime_environment
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.storage.v2_persistent_bootstrap import (
        pin_operator_private_windows_profile, pin_persistent_windows_root,
    )

    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    control = operator / "catalog-control"
    control.mkdir()
    _acl(control)
    root = control_temp / "synthetic-data"
    root.mkdir()
    _acl(root)
    with pin_operator_private_windows_profile(control) as profile:
        location = controls.TrustedCatalogReceiptLocation(control, profile.volume_id, profile.file_id)
    monkeypatch.setattr(runtime_environment, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)

    def wire(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()

    snapshot = wire({
        "kind": "netconsole-v2-static-snapshot", "schema": 1, "site_id": 12,
        "records": {"organizations": [], "devices": [], "management_addresses": [], "ports": [], "fit_ap_ac": []},
    })
    with pin_persistent_windows_root(root) as profile:
        pin = bootstrap.IntegerPersistentBootstrapPin(profile.volume_id, profile.file_id, 12, sha256(snapshot).hexdigest())
    result = bootstrap.IntegerPersistentBootstrapOperator(root, pin, snapshot).construct()
    selection = operator / "catalog-selection.json"
    selection.write_bytes(wire({
        "kind": "netconsole-v2-catalog-selection", "schema": 1, "site_id": 12,
        "volume_id": location.volume_id, "file_id": location.file_id,
    }))
    _acl(selection)
    enrollment = control / "catalog-enrollment.json"
    enrollment.write_bytes(wire({
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "state": "READY", "root": str(root),
        "root_volume_id": result.root_volume_id, "root_file_id": result.root_file_id,
        "site_id": 12, "site_schema": 3, "static_snapshot_sha256": result.static_snapshot_sha256,
        "ready_marker_sha256": result.ready_marker_sha256,
    }))
    _acl(enrollment)
    directory = result.site_directory
    with pin_persistent_windows_root(root) as held, ExitStack() as pins:
        _pin_raw_object(held, directory / PERSISTENT_COLLECTOR_GUARD_NAME, pins, write=True)
        with pytest.raises(OSError):
            prepare.save_fixed_product_syslog_settings(operator, _NEW, review=lambda *_: None, confirm=lambda: True)
    assert _read(directory) == [(12, "0.0.0.0", 514, 1, 1)]
    outcome = prepare.save_fixed_product_syslog_settings(operator, _NEW, review=lambda *_: None, confirm=lambda: True)
    assert outcome["guard_file_id"] == result.collector_guard_file_id
    assert _read(directory) == [(12, "127.0.0.1", 6514, 0, 1)]
