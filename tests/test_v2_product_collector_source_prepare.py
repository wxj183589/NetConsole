"""Synthetic first source and native guard provisioning, never real DATA or devices."""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector
from netconsole.backend import v2_product_collector_source_prepare as prepare
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_collector_source import FirstCollectorSource
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_quick_ping_admission import QuickPingAdmission, _current_target_address
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_persistent_bootstrap import PERSISTENT_COLLECTOR_GUARD_NAME
from test_v2_persistent_syslog_raw_run import RunDriver, _VOLUME
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401

_REQUEST = FirstCollectorSource("local test source", 11, 4)


def _build(root):
    directory = root / "12"
    directory.mkdir()
    _build_integer_site(directory, 12, include_formal_quick_ping=True,
                        include_formal_syslog=True, include_formal_heartbeat=True, include_formal_ac_mesh=True,
                        include_formal_mr_mesh=True)
    with sqlite3.connect(directory / "static.sqlite3") as db:
        db.execute("INSERT INTO devices VALUES (11,'switch','switch',NULL,0)")
        db.execute("INSERT INTO management_addresses VALUES (13,11,'PRIMARY','192.0.2.1')")
    db.close()
    return directory


def _receipt(root, volume, root_id):
    pin = bootstrap.IntegerPersistentBootstrapPin(volume, root_id, 12, "e" * 64)
    ready = bootstrap._marker_bytes(pin, state="READY")
    (root / bootstrap.PERSISTENT_MARKER_NAME).write_bytes(ready)
    return controls.ApprovedCatalogReceipt(root, volume, root_id, 12, 3, "e"*64, sha256(ready).hexdigest())


@pytest.fixture
def source_fixture(monkeypatch, tmp_path):
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    operator = tmp_path / "NetConsole-V2-Operator"
    operator.mkdir()
    control = operator / "catalog-control"
    control.mkdir()
    (operator / "catalog-selection.json").touch()
    (control / "catalog-enrollment.json").touch()
    root = tmp_path / "synthetic-native-site"
    root.mkdir()
    directory = _build(root)
    driver = RunDriver(root)
    driver.ids[operator] = bytes.fromhex("c"*32)
    driver.ids[control] = bytes.fromhex("d"*32)
    driver.ids[root] = bytes.fromhex("b"*32)
    volume = f"{_VOLUME:016x}"
    receipt = _receipt(root, volume, driver.ids[root].hex())
    selection = controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(control, volume, driver.ids[control].hex()), 12,
    )

    @contextmanager
    def pinned(path):
        assert path in {operator, control, root}
        with ExitStack() as held:
            _, identity = driver.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(
                api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None), held=held,
                volume_id=volume, file_id=bytes(identity.file_id).hex(), canonical_root=path,
            )

    monkeypatch.setattr(prepare, "_protected_profile", pinned)
    monkeypatch.setattr(prepare, "pin_persistent_windows_root", pinned)
    monkeypatch.setattr(prepare, "read_fixed_catalog_selection", lambda *_: selection)
    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
    monkeypatch.setattr(bootstrap, "_write_marker_handle", driver.flush)
    return SimpleNamespace(
        operator=operator, control=control, root=root, directory=directory, driver=driver,
        guard=directory / PERSISTENT_COLLECTOR_GUARD_NAME, receipt=receipt, pinned=pinned,
    )


@pytest.mark.parametrize("existing_guard,current_tables,reporter_roles,export_tasks", [
    (False, True, True, True), (True, True, True, True), (True, False, True, True),
    (False, True, False, True), (False, True, True, False),
])
def test_exact_first_source_is_committed_and_never_repeated(
    source_fixture, existing_guard, current_tables, reporter_roles, export_tasks, monkeypatch,
):
    f = source_fixture
    if existing_guard:
        f.guard.touch()
    if not current_tables:
        with closing(sqlite3.connect(f.directory / "dynamic.sqlite3")) as db, db:
            db.execute("DROP TABLE heartbeat_current")
            db.execute("DROP TABLE mr_mesh_link_current")
    if not reporter_roles:
        with closing(sqlite3.connect(f.directory / "history.sqlite3")) as db, db:
            db.execute("DROP TABLE syslog_reporter_roles")
    with closing(sqlite3.connect(f.directory / "tasks.sqlite3")) as db, db:
        assert db.execute("SELECT count(*) FROM product_export_tasks").fetchone() == (0,)
        if not export_tasks:
            db.execute("DROP TABLE product_export_tasks")
    before = {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3") if p.name != "static.sqlite3"}

    def review(scope):
        assert scope["site_id"] == 12 and scope["device_id"] == 11 and scope["local_device_id"] == 4
        assert scope["addresses"] == ((13, "PRIMARY", "192.0.2.1"),)
        assert scope["create_local_guard"] is not existing_guard

    result = prepare.prepare_first_product_collector_source(f.operator, _REQUEST, review=review, confirm=lambda: True)
    assert (result.source_id, result.generation_id, result.device_id, result.local_device_id) == (1, 1, 11, 4)
    assert f.guard.read_bytes() == b"" and result.guard_file_id == f.driver.ids[f.guard].hex()
    assert before == {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3") if p.name != "static.sqlite3"}
    with sqlite3.connect(f.directory / "static.sqlite3") as db:
        assert db.execute("SELECT * FROM source_device_bindings").fetchall() == [(1, 1, 4, 11)]
        assert db.execute("SELECT address FROM management_addresses WHERE address_id=13").fetchone() == ("192.0.2.1",)
    db.close()
    with pytest.raises(ValueError, match="unused site"):
        prepare.prepare_first_product_collector_source(f.operator, _REQUEST, review=review, confirm=lambda: True)
    # Actual downstream admission query sees the committed bound device
    # under exactly the guard and Static file just approved, with no launch.
    monkeypatch.setattr(collector, "pin_persistent_windows_root", f.pinned)
    enrollment = TrustedV2CatalogEnrollment(
        f.root, 12, f.receipt.ready_marker_sha256, f.receipt.root_volume_id,
        f.receipt.root_file_id, f.receipt.static_snapshot_sha256,
    )
    with collector._reserve_persistent_v2_collector(
        collector.ApprovedV2CollectorReservation(enrollment, result.guard_file_id),
        approved_static_file_id=result.static_file_id,
    ) as site:
        assert _current_target_address(site, QuickPingAdmission(12, 1, 1, 1, 11, 13, "PRIMARY")) == "192.0.2.1"
        assert _current_target_address(site, QuickPingAdmission(12, 1, 1, 1, 11, 13, "BACKUP")) is None
    assert not f.driver.handles


@pytest.mark.parametrize("fault", [
    "declined", "retired", "history", "raw", "occupied-guard", "flush-failed", "prior-source",
    "export-table-definition", "export-table-index",
])
def test_unconfirmed_or_used_site_is_never_modified(source_fixture, fault):
    f = source_fixture
    if fault == "retired":
        with sqlite3.connect(f.directory / "static.sqlite3") as db:
            db.execute("UPDATE devices SET retired=1")
        db.close()
    elif fault == "history":
        with sqlite3.connect(f.directory / "history.sqlite3") as db:
            db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (11,2,3,'keep')")
        db.close()
    elif fault == "raw":
        (f.directory / "raw" / "old").write_bytes(b"keep")
    elif fault == "occupied-guard":
        f.guard.write_bytes(b"not empty")
    elif fault == "flush-failed":
        f.driver.fail_flush = f.guard.name
    elif fault == "prior-source":
        with sqlite3.connect(f.directory / "static.sqlite3") as db:
            db.execute("INSERT INTO sources(name) VALUES ('previous')")
            db.execute("DELETE FROM sources")
        db.close()
    elif fault in {"export-table-definition", "export-table-index"}:
        with closing(sqlite3.connect(f.directory / "tasks.sqlite3")) as db, db:
            if fault == "export-table-definition":
                db.execute("DROP TABLE product_export_tasks")
                db.execute("CREATE TABLE product_export_tasks(task_id INTEGER PRIMARY KEY) STRICT")
            else:
                db.execute("CREATE INDEX unexpected_export_state ON product_export_tasks(state)")
    before = {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3")}
    with pytest.raises((PermissionError, ValueError, OSError, sqlite3.DatabaseError)):
        prepare.prepare_first_product_collector_source(
            f.operator, _REQUEST, review=lambda *_: None, confirm=lambda: fault != "declined",
        )
    assert before == {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3")}
    if fault not in {"occupied-guard", "flush-failed"}:
        assert not f.guard.exists()
    assert not f.driver.handles


@pytest.mark.parametrize(
    "statements,error",
    [
        pytest.param(
            "CREATE TABLE unknown_current (device_id INTEGER) STRICT;",
            "unexpected store table", id="unknown-table",
        ),
        pytest.param(
            "DROP TABLE heartbeat_current; CREATE TABLE heartbeat_current (device_id INTEGER) STRICT;",
            "unexpected optional native schema", id="invalid-heartbeat-schema",
        ),
        pytest.param(
            "DROP TABLE mr_mesh_link_current; CREATE TABLE mr_mesh_link_current (device_id INTEGER) STRICT;",
            "unexpected optional native schema", id="invalid-mr-mesh-schema",
        ),
        pytest.param(
            "INSERT INTO heartbeat_current VALUES (11,13,'PRIMARY',1,1,1,1,'192.0.2.1',"
            "'2026-12-28T00:00:00Z',0,'REPLY',1.0,100,printf('%064d',0));",
            "unused site", id="populated-heartbeat-current",
        ),
        pytest.param(
            "INSERT INTO mr_mesh_link_current VALUES (11,13,'PRIMARY',1,1,1,1,1,printf('%064d',0),'[]');",
            "unused site", id="populated-mr-mesh-current",
        ),
    ],
)
def test_first_source_rejects_unapproved_or_used_dynamic_store(source_fixture, statements, error):
    f = source_fixture
    with closing(sqlite3.connect(f.directory / "dynamic.sqlite3")) as db:
        db.executescript(statements)

    before = {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3")}
    with pytest.raises(ValueError, match=error):
        prepare.prepare_first_product_collector_source(
            f.operator, _REQUEST,
            review=lambda *_: pytest.fail("invalid Dynamic store reached operator review"),
            confirm=lambda: True,
        )
    assert before == {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3")}
    assert not f.guard.exists() and not f.driver.handles


@pytest.mark.parametrize("statements,error", [
    pytest.param(
        "DROP TABLE syslog_reporter_roles; CREATE TABLE syslog_reporter_roles (role TEXT) STRICT;",
        "Syslog reporter role schema is missing or differs", id="malformed-table",
    ),
    pytest.param(
        "CREATE INDEX unexpected_syslog_role_index ON syslog_reporter_roles(role);",
        "Syslog reporter role schema has unexpected indexes", id="unexpected-index",
    ),
    pytest.param(
        "CREATE TRIGGER unexpected_syslog_role_trigger BEFORE INSERT ON syslog_reporter_roles "
        "BEGIN SELECT RAISE(IGNORE); END;",
        "verified closed V2 store", id="unexpected-trigger",
    ),
    pytest.param(
        "INSERT INTO syslog_facts VALUES (1,1,1,1,1,'UDP','192.0.2.1',514,1,0,printf('%064d',0),"
        "printf('%064d',1),'test','UNINTERPRETED',NULL,NULL,NULL,NULL,NULL,11,13,'MAPPED');"
        "INSERT INTO syslog_reporter_roles VALUES (1,1,1,11,13,printf('%064d',1),'PRIMARY');",
        "unused site", id="occupied-history",
    ),
])
def test_first_source_rejects_unapproved_or_used_reporter_role_history(source_fixture, statements, error):
    f = source_fixture
    with closing(sqlite3.connect(f.directory / "history.sqlite3")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(statements)

    before = {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3")}
    with pytest.raises(ValueError, match=error):
        prepare.prepare_first_product_collector_source(
            f.operator, _REQUEST, review=lambda *_: pytest.fail("invalid History reached operator review"),
            confirm=lambda: True,
        )
    assert before == {p.name: p.read_bytes() for p in f.directory.glob("*.sqlite3")}
    assert not f.guard.exists() and not f.driver.handles


def test_bootstrap_native_guard_fresh_creation_identity(source_fixture):
    f = source_fixture
    with f.pinned(f.root) as root:
        site_id, guard_id = bootstrap._provision_fresh_collector_guard(root, f.directory)
        assert site_id != guard_id and f.guard.read_bytes() == b""
        bootstrap._verify_published_site(root, f.directory, 12, stage_id=site_id, guard_id=guard_id)
    with f.pinned(f.root) as root:
        with pytest.raises(FileExistsError):
            bootstrap._provision_fresh_collector_guard(root, f.directory)
    assert f.guard.read_bytes() == b""


@pytest.mark.parametrize("packaged", [False, True])
def test_cli_exact_scope_requires_interactive_register(monkeypatch, source_fixture, capsys, packaged):
    from netconsole.backend import v2_persistent_product_child as child

    f = source_fixture
    args = ["--confirm-register", "--source-name", "local test source", "--device-id", "11", "--local-device-id", "4"]
    monkeypatch.setattr(prepare, "sys", SimpleNamespace(
        argv=["NetConsoleBackend.exe", prepare._COMMAND, *args], stderr=None,
    ))
    monkeypatch.setattr(prepare, "_local_console", lambda **_: False)
    monkeypatch.setattr(child, "_packaged_renderer_root", lambda: f.operator)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: pytest.fail("operator accessed"))
    assert (prepare.packaged_main() if packaged else prepare.main(args)) == 1
    monkeypatch.setattr(prepare, "_local_console", lambda **_: True)
    assert prepare.main([*args, "--data-root", "other"]) == 1
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: f.operator)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "")
    def typed(_prompt):
        assert not f.guard.exists()
        shown = capsys.readouterr().out
        assert '"device_id": 11' in shown and '"local_device_id": 4' in shown and "192.0.2.1" in shown
        return "REGISTER"
    monkeypatch.setattr("builtins.input", typed)
    assert (prepare.packaged_main() if packaged else prepare.main(args)) == 0
    assert f.guard.exists() and "NETCONSOLE_V2_FIRST_COLLECTOR_SOURCE_REGISTERED" in capsys.readouterr().out


@pytest.fixture
def native_first_source_site(control_temp, monkeypatch):  # noqa: F811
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
    directory = root / "12"
    with pin_operator_private_windows_profile(control) as profile:
        location = controls.TrustedCatalogReceiptLocation(control, profile.volume_id, profile.file_id)
    # This explicit opt-in disposable fixture uses native DATA admission,
    # not a real business root. Only the fixture runtime mode is synthetic.
    monkeypatch.setattr(runtime_environment, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    snapshot = json.dumps({
        "kind": "netconsole-v2-static-snapshot", "schema": 1, "site_id": 12,
        "records": {
            "organizations": [], "devices": [
                {"device_id": 11, "name": "switch", "kind": "switch", "org_id": None, "retired": False},
            ],
            "management_addresses": [
                {"address_id": 13, "device_id": 11, "role": "PRIMARY", "address": "192.0.2.1"},
            ],
            "ports": [], "fit_ap_ac": [],
        },
    }, sort_keys=True, separators=(",", ":")).encode()
    with pin_persistent_windows_root(root) as profile:
        pin = bootstrap.IntegerPersistentBootstrapPin(
            profile.volume_id, profile.file_id, 12, sha256(snapshot).hexdigest(),
        )
    # Actual native fresh primary bootstrap, including guard creation and
    # WRITE_THROUGH directory publication; no synthetic existing database.
    result = bootstrap.IntegerPersistentBootstrapOperator(root, pin, snapshot).construct()
    guard_id = result.collector_guard_file_id
    assert guard_id and (directory / PERSISTENT_COLLECTOR_GUARD_NAME).read_bytes() == b""
    receipt = controls.ApprovedCatalogReceipt(
        root, result.root_volume_id, result.root_file_id, 12, 3,
        result.static_snapshot_sha256, result.ready_marker_sha256,
    )
    with pin_persistent_windows_root(root) as profile, ExitStack() as held:
        _, identity = profile.api.open_checked(directory, held, directory=True, read_control=True)
        stage_id = bytes(identity.file_id).hex()
    selection_path = operator / "catalog-selection.json"
    selection_path.write_bytes(json.dumps({
        "kind": "netconsole-v2-catalog-selection", "schema": 1, "site_id": 12,
        "volume_id": location.volume_id, "file_id": location.file_id,
    }, sort_keys=True, separators=(",", ":")).encode())
    _acl(selection_path)
    enrollment_path = control / "catalog-enrollment.json"
    enrollment_path.write_bytes(json.dumps({
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "state": "READY", "root": str(root),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
        "site_id": 12, "site_schema": 3, "static_snapshot_sha256": receipt.static_snapshot_sha256,
        "ready_marker_sha256": receipt.ready_marker_sha256,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    _acl(enrollment_path)
    return operator, location, receipt, directory, stage_id, guard_id


@pytest.mark.skipif(os.name != "nt", reason="requires actual Windows native pins on isolated fixture")
def test_native_operator_first_source_and_exclusive_guard(native_first_source_site):
    operator, _, receipt, _, stage_id, guard_id = native_first_source_site
    result = prepare.prepare_first_product_collector_source(
        operator, _REQUEST, review=lambda *_: None, confirm=lambda: True,
    )
    assert result.site_file_id == stage_id and result.guard_file_id == guard_id
    assert (result.source_id, result.generation_id) == (1, 1)
    enrollment = TrustedV2CatalogEnrollment(
        receipt.root, 12, receipt.ready_marker_sha256, receipt.root_volume_id, receipt.root_file_id,
        receipt.static_snapshot_sha256,
    )
    reservation = collector.ApprovedV2CollectorReservation(enrollment, guard_id)
    with collector._reserve_persistent_v2_collector(reservation, approved_static_file_id=result.static_file_id) as site:
        assert _current_target_address(site, QuickPingAdmission(12, 1, 1, 1, 11, 13, "PRIMARY")) == "192.0.2.1"
        with pytest.raises(OSError):
            with collector._reserve_persistent_v2_collector(reservation):
                pytest.fail("competing collector admitted")


@pytest.mark.skipif(os.name != "nt", reason="requires actual Windows native pins on isolated fixture")
def test_native_local_source_recovers_original_protected_intent_after_locked_commit(native_first_source_site, monkeypatch):
    from netconsole.backend import v2_product_local_source as profile, v2_product_runtime_admission as runtime

    _, location, receipt, directory, _, _ = native_first_source_site
    selection = controls.ApprovedCatalogSelection(location, receipt.site_id)
    owned = runtime.ProductRuntimeAdmission(selection, receipt, "a" * 32)
    static = directory / "static.sqlite3"
    before = {path: path.read_bytes() for path in directory.glob("*.sqlite3")}
    begin = runtime.begin_profile
    with closing(sqlite3.connect(static)) as reader:
        def block_static_commit(*args):
            file_id = begin(*args)
            reader.execute("BEGIN")
            assert reader.execute("SELECT count(*) FROM sources").fetchone() == (0,)
            return file_id

        with monkeypatch.context() as patch:
            patch.setattr(runtime, "begin_profile", block_static_commit)
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                owned.register_local_source(11, 13)
    assert {path: path.read_bytes() for path in before} == before
    with profile.hold_profile(owned) as (_, __, pending, pending_file_id):
        assert pending.state == "PENDING"
        assert pending.expected_endpoint == ("PRIMARY", "192.0.2.1")
    restarted = runtime.ProductRuntimeAdmission(selection, receipt, "b" * 32)
    assert restarted.local_source_state() == "SETUP_REQUIRED"
    restarted.register_local_source(11, 13)
    assert restarted.local_source_state() == "READY"
    with profile.hold_profile(restarted) as (_, __, committed, committed_file_id):
        assert committed.state == "COMMITTED"
        assert committed_file_id == pending_file_id
        assert committed.expected_endpoint is None
        assert (committed.source_id, committed.generation_id, committed.local_device_id) == (1, 1, 1)
    assert all(path.read_bytes() == snapshot for path, snapshot in before.items() if path != static)
