from contextlib import closing, contextmanager
from hashlib import sha256
from shutil import copyfile
import sqlite3
from threading import Event

import pytest

from netconsole.backend import v2_product_runtime_config_snapshot as reads
from netconsole.backend.v2_product_collector_source_prepare import prepare_first_product_collector_source
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_config_snapshot_schema import require_device_diagnostic_schema, upgrade_stopped_config_schema
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_integer_foundation import _CONFIG_READ_RUNTIME_ORIGINS_DDL, initialize_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collector_source import FirstCollectorSource
from test_v2_integer_catalog import isolated  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_collector_source_prepare import source_fixture  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


def _upgrade_diagnostic(site, backup):
    backup.mkdir()
    for name in ("dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"):
        copyfile(site.directory / name, backup / name)
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    upgrade_stopped_config_schema(
        view, backup_root=backup, recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )
    require_device_diagnostic_schema(view)


@pytest.fixture(params=("CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC"))
def config_read_origin(request, ordinary, tmp_path):
    operation = request.param
    site = ordinary.site
    if operation == "DEVICE_DIAGNOSTIC":
        _upgrade_diagnostic(site, tmp_path / "diagnostic-schema-backup")
    device = site.register_device("Config read origin switch", kind="switch")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.82")
    budget = ResourceBudget()
    coordinator = reads.ProductRuntimeConfigSnapshotCoordinator(
        ordinary.runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    return site, ordinary.runtime, coordinator, device, address


def _read_admissions(db):
    return tuple(db.execute(
        """SELECT t.task_id,t.state,s.session_id,s.task_id,s.source_id,s.generation_id,a.operation,
                  a.source_id,a.generation_id,a.device_id,a.address_id,a.role
           FROM tasks AS t JOIN sessions AS s ON s.task_id=t.task_id
           JOIN collection_admissions AS a ON a.task_id=t.task_id AND a.session_id=s.session_id
           ORDER BY t.task_id""",
    ))


def test_origin_insert_refusal_rolls_back_entire_prepare(config_read_origin, monkeypatch):
    site, runtime, coordinator, device, address = config_read_origin
    path = site.directory / "tasks.sqlite3"
    initial = path.read_bytes()
    raw_before = sorted((site.directory / "raw").rglob("*"))
    real_transaction = tasks._tasks_transaction
    denied = []

    def deny_origin_insert(action, table, *_):
        if action == sqlite3.SQLITE_INSERT and table == "config_read_runtime_origins":
            denied.append(table)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    @contextmanager
    def reject_origin(*args, **kwargs):
        with real_transaction(*args, **kwargs) as db:
            db.set_authorizer(deny_origin_insert)
            try:
                yield db
            finally:
                db.set_authorizer(None)

    original_request = "a" * 32
    with monkeypatch.context() as patch:
        patch.setattr(tasks, "_tasks_transaction", reject_origin)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            coordinator.prepare(device, address, original_request)
    assert denied == ["config_read_runtime_origins"]
    assert path.read_bytes() == initial
    assert sorted((site.directory / "raw").rglob("*")) == raw_before
    with pytest.raises(PermissionError):
        coordinator.exact_dispatch_owner(device, address, original_request)

    request_id = "b" * 32
    coordinator.prepare(device, address, request_id)
    owner = coordinator.exact_dispatch_owner(device, address, request_id)
    assert not owner.pending.ready
    a = owner._drain_admission()
    scope = reads.config_read_runtime_scope_digest(runtime, a.operation, owner._runtime_binding.target, "switch")
    proof = sha256(f"{a.task_id}:{a.session_id}:{runtime.launch_id}:{scope}".encode("ascii")).hexdigest()
    with closing(sqlite3.connect(path)) as db:
        assert _read_admissions(db) == ((
            a.task_id, "ADMITTED", a.session_id, a.task_id, a.source_id, a.generation_id, a.operation,
            a.source_id, a.generation_id, device, address, a.role,
        ),)
        assert db.execute("SELECT * FROM config_read_runtime_origins").fetchall() == [
            (a.task_id, a.session_id, runtime.launch_id, proof),
        ]
    assert coordinator.cancel(request_id)


def test_new_origin_does_not_backfill_legacy_admission(config_read_origin):
    site, runtime, coordinator, device, address = config_read_origin
    current = runtime.allocate_target(device, address, coordinator.operation)
    with runtime.hold_site() as (view, _, __):
        old = tasks.admit_collection_task(
            view, operation=coordinator.operation, session_id=None, source_id=current.source_id,
            generation_id=current.generation_id, device_id=device, address_id=address, role=current.role,
        )
    request_id = "b" * 32
    coordinator.prepare(device, address, request_id)
    new = coordinator.exact_dispatch_owner(device, address, request_id)._drain_admission()
    assert new.task_id != old.task_id and new.session_id != old.session_id
    with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT task_id,session_id,launch_id FROM config_read_runtime_origins").fetchall() == [
            (new.task_id, new.session_id, runtime.launch_id),
        ]
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (old.task_id,)).fetchone() == ("ADMITTED",)
    assert coordinator.cancel(request_id)


@pytest.mark.parametrize("mutation", ["table", "origin_trigger", "admission_trigger", "indexed"])
def test_prepare_refuses_unverified_origin_storage(config_read_origin, mutation):
    site, _, coordinator, device, address = config_read_origin
    path = site.directory / "tasks.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        if mutation == "table":
            db.execute("CREATE TABLE config_read_runtime_origins(value INTEGER) STRICT")
        elif mutation == "origin_trigger":
            db.execute(_CONFIG_READ_RUNTIME_ORIGINS_DDL)
            db.execute(
                "CREATE TRIGGER ignore_origin BEFORE INSERT ON config_read_runtime_origins "
                "BEGIN SELECT RAISE(IGNORE); END",
            )
        elif mutation == "admission_trigger":
            db.execute(
                "CREATE TRIGGER ignore_admission BEFORE INSERT ON tasks BEGIN SELECT RAISE(IGNORE); END",
            )
    if mutation == "indexed":
        _seed_origin_schema(path, mutation)
    before = path.read_bytes()
    raw_before = sorted((site.directory / "raw").rglob("*"))
    with pytest.raises((ValueError, PermissionError), match="(configuration read origin|schema.*triggers)"):
        coordinator.prepare(device, address, "b" * 32)
    assert path.read_bytes() == before
    assert sorted((site.directory / "raw").rglob("*")) == raw_before


@pytest.mark.parametrize("config_read_origin", ["CONFIG_SNAPSHOT"], indirect=True)
def test_stopped_diagnostic_upgrade_preserves_configuration_origin(config_read_origin, tmp_path):
    site, _, coordinator, device, address = config_read_origin
    request_id = "b" * 32
    coordinator.prepare(device, address, request_id)
    assert coordinator.cancel(request_id)
    path = site.directory / "tasks.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        original = db.execute("SELECT * FROM config_read_runtime_origins").fetchall()
        assert len(original) == 1
    _upgrade_diagnostic(site, tmp_path / "post-origin-schema-backup")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM config_read_runtime_origins").fetchall() == original
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def _seed_origin_schema(path, schema):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        if schema == "malformed":
            db.execute("CREATE TABLE config_read_runtime_origins(value INTEGER) STRICT")
        elif schema == "unknown":
            db.execute("CREATE TABLE unknown_runtime_origins(value INTEGER) STRICT")
        elif schema in {"empty", "used", "indexed"}:
            db.execute(_CONFIG_READ_RUNTIME_ORIGINS_DDL)
        if schema == "indexed":
            db.execute("CREATE INDEX extra_config_read_origin_launch ON config_read_runtime_origins(launch_id)")
        if schema == "used":
            db.execute("INSERT INTO tasks(task_id,state) VALUES (1,'ADMITTED')")
            db.execute("INSERT INTO sessions(session_id,task_id) VALUES (1,1)")
            db.execute("INSERT INTO config_read_runtime_origins VALUES (1,1,?,?)", ("a" * 32, "b" * 64))
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize(("schema", "error"), [
    ("empty", None),
    ("malformed", "unexpected optional native schema"),
    ("indexed", "unexpected optional native schema"),
    ("unknown", "unexpected store table"),
    ("used", "unused site"),
])
def test_first_source_preserves_optional_configuration_origin_boundary(source_fixture, schema, error):
    f = source_fixture
    _seed_origin_schema(f.directory / "tasks.sqlite3", schema)

    request = FirstCollectorSource("first source", 11, 4)
    if error is None:
        result = prepare_first_product_collector_source(f.operator, request, review=lambda *_: None, confirm=lambda: True)
        assert result.source_id == 1
    else:
        before = {path.name: path.read_bytes() for path in f.directory.glob("*.sqlite3")}
        with pytest.raises(ValueError, match=error):
            prepare_first_product_collector_source(
                f.operator, request, review=lambda *_: pytest.fail("invalid site reached operator confirmation"),
                confirm=lambda: True,
            )
        assert {path.name: path.read_bytes() for path in f.directory.glob("*.sqlite3")} == before
    assert not f.driver.handles


@pytest.mark.parametrize("schema", ["absent", "empty", "malformed", "indexed", "unknown", "used"])
def test_address_correction_preserves_optional_configuration_origin_boundary(isolated, schema):
    site = initialize_integer_site(isolated, 77)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.10")
    catalog = IntegerCatalog(site)
    original = catalog.get_device(device)
    address_id = original.addresses.items[0].address_id
    _seed_origin_schema(site.directory / "tasks.sqlite3", schema)
    correction = {"device_id": device, "primary_address": "192.0.2.11", "backup_address": None}

    if schema in {"absent", "empty"}:
        assert site.save_device("corrected", kind="switch", **correction) == device
        updated = catalog.get_device(device).addresses.items[0]
        assert (updated.address_id, updated.address) == (address_id, "192.0.2.11")
    else:
        before = {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        with pytest.raises(ValueError, match="no collection evidence"):
            site.save_device("must not change", kind="switch", **correction)
        assert catalog.get_device(device) == original
        assert {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")} == before
