"""Actual stopped copy/SQLite DDL with synthetic native paths and exact close proof."""
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_closed_config_upgrade as upgrade
from netconsole.backend import v2_product_native_launch as launch
from netconsole.repositories import v2_integer_foundation as f
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite,TrustedV2CatalogEnrollment
from netconsole.repositories.v2_config_snapshot_schema import (
    AC_MESH_LINK_HISTORY_SCHEMA, ac_mesh_link_history_schema_upgrade_needed, require_config_snapshot_schema,
    require_mr_mesh_current_schema,
)
from netconsole.repositories.v2_product_export_tasks import vehicle_quality_export_schema_ready
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage import v2_host_operator_approval as grants
from netconsole.repositories import v2_integer_site_copy_read as copy_read
from test_v2_product_closed_site_copy import approved_closed_copy as approved_closed_copy_fixture,_LAUNCH  # noqa: F401
from test_v2_integer_site_copy_read import copy_destination,stopped_source,copied_site,_wire  # noqa: F401


@pytest.fixture(params=[False,True],ids=["primary","additive"])
def prior_closed(monkeypatch,request):
    env=request.getfixturevalue("approved_closed_copy_fixture")
    source=env.source
    mr_mesh = request.param in {"mr-mesh-primary", "mr-mesh-additive"}
    if not mr_mesh:
        for domain,table,ddl in (("tasks","collection_admissions",f._PRE_CONFIG_ADMISSION_DDL),
                                 ("history","collection_history_index",f._PRE_CONFIG_HISTORY_DDL)):
            with sqlite3.connect(source.directory/(domain+".sqlite3")) as db:
                db.execute(f"DROP TABLE {table}")
                db.execute(ddl)
                if domain=="history":
                    db.execute("DROP TABLE config_snapshot_facts")
                    db.execute(f._COLLECTION_HISTORY_LOOKUP_DDL)
                    db.execute(f._COLLECTION_HISTORY_RAW_LOCATOR_DDL)
    root_fields={"schema":1,"profile":"integer-v2","state":"READY","site_schema":3,
                 "root_volume_id":env.receipt.root_volume_id,"root_file_id":env.receipt.root_file_id,
                 "static_snapshot_sha256":env.receipt.static_snapshot_sha256}
    online_mr = request.param in {"online-mr-primary", "online-mr-additive"}
    reporter_role = request.param in {"reporter-role-primary", "reporter-role-additive"}
    vehicle_quality = request.param in {"vehicle-quality-primary", "vehicle-quality-additive"}
    ac_mesh = request.param in {"ac-mesh-primary", "ac-mesh-additive"}
    if ac_mesh:
        with sqlite3.connect(source.directory / "history.sqlite3") as db:
            db.execute("DROP TABLE IF EXISTS ac_mesh_link_observations")
            if request.param == "ac-mesh-additive":
                db.execute(f._AC_MESH_LINK_DDL)
                db.execute("INSERT INTO ac_mesh_link_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    11, 12, 1, 13, 14, 15, 16, 100, None, "local", "peer", "00:11:22:33:44:55",
                    "00:11:22:33:44:56", "UP", -61, 2, 3, "a" * 64,
                ))
    if mr_mesh:
        with sqlite3.connect(source.directory / "dynamic.sqlite3") as db:
            db.execute("INSERT INTO mr_mesh_link_current VALUES (1,2,'PRIMARY',3,4,5,6,7,?, '[]')", ("a" * 64,))
        if request.param == "mr-mesh-additive":
            with sqlite3.connect(source.directory / "history.sqlite3") as db:
                db.execute(f._MR_MESH_LINK_DDL)
                db.execute("INSERT INTO mr_mesh_link_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    11, 12, 1, 13, 14, 15, 16, 100, "peer", "00:11:22:33:44:55", "00:11:22:33:44:56",
                    "WLAN-BSS1", "UP", -61, "ACTIVE", "00:02", "a" * 64,
                ))
    if vehicle_quality:
        with sqlite3.connect(source.directory / "tasks.sqlite3") as db:
            db.execute("DROP TABLE IF EXISTS product_export_tasks")
            db.execute("INSERT INTO tasks(task_id,state) VALUES(81,'COMPLETED')")
    if reporter_role:
        prior_fact = (11, 12, 1, 13, 1, "UDP", "192.0.2.9", 514, 1797897600000000000,
                      24, "a"*64, "c"*64, "fixture", "PARSED", "RFC5424", 14, "WMESH/MESH_LINKUP",
                      None, None, 1, 1, "MAPPED")
        with sqlite3.connect(source.directory / "history.sqlite3") as db:
            for _, _, _, ddl in f._FORMAL_SYSLOG_SCHEMA["history"]:
                db.execute(ddl)
            db.execute("INSERT INTO syslog_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", prior_fact)
    if online_mr:
        with sqlite3.connect(source.directory / "tasks.sqlite3") as db:
            db.execute("DROP TABLE mr_online_session_rounds")
            db.execute("DROP TABLE mr_online_sessions")
    if request.param is True or request.param in {
        "online-mr-additive", "reporter-role-additive", "vehicle-quality-additive", "ac-mesh-additive", "mr-mesh-additive",
    }:
        primary=1
        primary_marker=_wire({**root_fields,"kind":"netconsole-v2-persistent","site_id":primary})
        (env.receipt.root/".netconsole-v2-persistent").write_bytes(primary_marker)
        digest=sha256(primary_marker).hexdigest()
        marker=_wire({**root_fields,"kind":"netconsole-v2-site-ready","site_id":str(source.site_id),
                      "primary_ready_marker_sha256":digest})
        (source.directory/".netconsole-v2-site-ready").write_bytes(marker)
        receipt=replace(env.receipt,ready_marker_sha256=sha256(marker).hexdigest(),
                        primary_site_id=primary,primary_ready_marker_sha256=digest)
        env.selection=replace(env.selection,additive=True)
        monkeypatch.setattr(launch,"read_approved_catalog_receipt",lambda *args,**kwargs:receipt)
        monkeypatch.setattr(launch,"_protected_profile",grants._protected_profile)
    else:
        marker=_wire({**root_fields,"kind":"netconsole-v2-persistent","site_id":str(source.site_id)})
        (env.receipt.root/".netconsole-v2-persistent").write_bytes(marker)
        receipt=replace(env.receipt,ready_marker_sha256=sha256(marker).hexdigest())
    intent={**env.intent,"ready_marker_sha256":receipt.ready_marker_sha256}
    (env.control/launch._FILENAME).write_bytes(_wire(intent))
    monkeypatch.setattr(upgrade,"read_approved_catalog_receipt",lambda *args,**kwargs:receipt)
    monkeypatch.setattr(controls,"_protected_profile",grants._protected_profile)
    # Existing independently selected synthetic copy parent admission, with
    # only native Windows file-ID/ACL API emulated.
    monkeypatch.setattr(upgrade,"pin_selected_windows_directory",copy_read.pin_persistent_windows_root)
    original=env.driver.open_checked
    def pin(path,held,*,pinned_index=False,**kwargs):
        if kwargs.pop("raw_writer",False) and path.name==".netconsole-v2-collector.guard":
            kwargs["snapshot_reader"]=True
            result=original(path,held,**kwargs)
            env.active["guard"]=True
            held.callback(lambda:env.active.update(guard=False))
            return result
        return original(path,held,**kwargs)
    monkeypatch.setattr(env.driver,"open_checked",pin)
    scope=TrustedV2CatalogEnrollment(receipt.root,receipt.site_id,receipt.ready_marker_sha256,
        receipt.root_volume_id,receipt.root_file_id,receipt.static_snapshot_sha256,receipt.primary_site_id,receipt.primary_ready_marker_sha256)
    def identity(name):
        return (source.directory/name).stat().st_ino.to_bytes(16,"little").hex()
    @contextmanager
    def held_site():
        active=Event()
        try:
            yield _ReadOnlySite(source.directory,receipt.site_id,active),None,None
        finally:
            active.set()
    runtime=SimpleNamespace(_receipt=receipt,_selection=env.selection,enrollment=scope,launch_id=_LAUNCH,
        require_current=lambda:None,hold_site=held_site,pins=SimpleNamespace(
            reservation=SimpleNamespace(guard_file_id=source.approved_guard_file_id),
            static_file_id=identity("static.sqlite3"),dynamic_file_id=identity("dynamic.sqlite3"),
            tasks_file_id=identity("tasks.sqlite3"),history_file_id=identity("history.sqlite3")))
    capability=("MR_SWITCH_HISTORY_SCHEMA_V1" if request.param=="switch" else
                "QUICK_PING_HISTORY_SCHEMA_V1" if request.param=="quick-ping" else
                "MR_ONLINE_SESSION_SCHEMA_V1" if online_mr else
                "SYSLOG_REPORTER_ROLE_SCHEMA_V1" if reporter_role else
                "VEHICLE_QUALITY_EXPORT_SCHEMA_V1" if vehicle_quality else
                AC_MESH_LINK_HISTORY_SCHEMA if ac_mesh else
                "MR_MESH_LINK_CURRENT_SCHEMA_V1" if mr_mesh else
                "CONFIG_SNAPSHOT_SCHEMA_V1")
    action=upgrade.prepare_selected_config_upgrade(runtime,str(env.destination.parent),capability=capability)
    assert not (action.destination.parent/action.destination.name).exists()
    return env,receipt,action


@pytest.mark.parametrize(("prior_closed", "interrupt"), [
    ("ac-mesh-primary", None), ("ac-mesh-additive", None),
    ("ac-mesh-primary", "lease"), ("ac-mesh-additive", "conflicting-index"),
], indirect=["prior_closed"])
def test_ac_mesh_history_upgrade_only_changes_verified_stopped_history(prior_closed, interrupt, monkeypatch):
    env, receipt, action = prior_closed
    source = env.source.directory
    site = _ReadOnlySite(source, receipt.site_id, Event())
    history = source / "history.sqlite3"
    target = action.destination.parent / action.destination.name
    assert action.capability == AC_MESH_LINK_HISTORY_SCHEMA
    assert ac_mesh_link_history_schema_upgrade_needed(site)
    assert launch.consume_product_native_launch(env.selection, receipt) == _LAUNCH
    with pytest.raises((PermissionError, FileNotFoundError)):
        upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action)
    assert not target.exists()
    launch.persist_product_native_launch_closed(env.selection, receipt, _LAUNCH)
    if interrupt == "lease":
        original = upgrade.upgrade_stopped_config_schema

        def expire_before_commit(site, *, backup_root, recheck_stopped, capability):
            checks = iter((True, False))
            return original(site, backup_root=backup_root, recheck_stopped=lambda: next(checks), capability=capability)

        monkeypatch.setattr(upgrade, "upgrade_stopped_config_schema", expire_before_commit)
    with sqlite3.connect(history) as db:
        prior_rows = db.execute("SELECT * FROM ac_mesh_link_observations").fetchall() if env.selection.additive else []
        if interrupt == "conflicting-index":
            db.execute("CREATE INDEX ac_mesh_link_history_range ON ac_mesh_link_observations(ac_id)")
    db.close()
    if interrupt == "conflicting-index":
        with pytest.raises(ValueError, match="range index differs"):
            ac_mesh_link_history_schema_upgrade_needed(site)
    before = {path.name: path.read_bytes() for path in source.glob("*.sqlite3")}
    assert upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action) == (
        "upgraded" if interrupt is None else "rolled_back"
    )
    for name, content in before.items():
        assert (target / name).read_bytes() == content
        assert ((source / name).read_bytes() != content) is (name == "history.sqlite3" and interrupt is None)
    assert (target / "raw/capture.sealed").read_bytes() == (source / "raw/capture.sealed").read_bytes()
    if interrupt is None:
        assert not ac_mesh_link_history_schema_upgrade_needed(site)
        with sqlite3.connect(history) as db:
            assert db.execute("SELECT * FROM ac_mesh_link_observations").fetchall() == prior_rows
        db.close()
    upgrade.ensure_no_unconfirmed_config_upgrade(env.selection, receipt)


@pytest.mark.parametrize(("prior_closed", "expire"), [
    ("mr-mesh-primary", False), ("mr-mesh-additive", False), ("mr-mesh-primary", True),
], indirect=["prior_closed"])
def test_mr_mesh_history_upgrade_preserves_current_and_existing_facts(prior_closed, expire, monkeypatch):
    env, receipt, action = prior_closed
    source = env.source.directory
    site = _ReadOnlySite(source, receipt.site_id, Event())
    target = action.destination.parent / action.destination.name
    capability = "MR_MESH_LINK_CURRENT_SCHEMA_V1"
    assert action.capability == capability
    runtime = SimpleNamespace(hold_site=lambda: _test_site(site))
    assert upgrade.config_upgrade_needed(runtime, capability)
    assert launch.consume_product_native_launch(env.selection, receipt) == _LAUNCH
    with pytest.raises((PermissionError, FileNotFoundError)):
        upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action)
    assert not target.exists()
    launch.persist_product_native_launch_closed(env.selection, receipt, _LAUNCH)
    if expire:
        original = upgrade.upgrade_stopped_config_schema

        def expire_before_commit(site, *, backup_root, recheck_stopped, capability):
            checks = iter((True, False))
            return original(site, backup_root=backup_root, recheck_stopped=lambda: next(checks), capability=capability)

        monkeypatch.setattr(upgrade, "upgrade_stopped_config_schema", expire_before_commit)
    original_bytes = {path.name: path.read_bytes() for path in source.glob("*.sqlite3")}
    assert upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action) == (
        "rolled_back" if expire else "upgraded"
    )
    for name, content in original_bytes.items():
        assert (target / name).read_bytes() == content
        assert ((source / name).read_bytes() != content) is (name == "history.sqlite3" and not expire)
    assert (target / "raw/capture.sealed").read_bytes() == (source / "raw/capture.sealed").read_bytes()
    assert upgrade.config_upgrade_needed(runtime, capability) is expire
    if not expire:
        require_mr_mesh_current_schema(site)
        with sqlite3.connect(source / "history.sqlite3") as db:
            observations = db.execute("SELECT session_id, receipt_sha256 FROM mr_mesh_link_observations").fetchall()
            assert observations == ([(11, "a" * 64)] if env.selection.additive else [])
        db.close()
    upgrade.ensure_no_unconfirmed_config_upgrade(env.selection, receipt)


@contextmanager
def _test_site(site):
    yield site, None, None


@pytest.mark.parametrize("prior_closed", ["vehicle-quality-primary", "vehicle-quality-additive"], indirect=True)
def test_vehicle_quality_upgrade_adds_tasks_only_after_closed_backup(prior_closed):
    env, receipt, action = prior_closed
    target = action.destination.parent / action.destination.name
    site = _ReadOnlySite(env.source.directory, receipt.site_id, Event())
    originals = {name: (env.source.directory / name).read_bytes() for name in (
        "static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3",
    )}
    assert action.capability == "VEHICLE_QUALITY_EXPORT_SCHEMA_V1"
    assert not vehicle_quality_export_schema_ready(site)
    assert launch.consume_product_native_launch(env.selection, receipt) == _LAUNCH
    with pytest.raises((PermissionError, FileNotFoundError)):
        upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action)
    assert not target.exists()
    launch.persist_product_native_launch_closed(env.selection, receipt, _LAUNCH)
    assert upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action) == "upgraded"
    assert all((target / name).read_bytes() == raw for name, raw in originals.items())
    assert all((env.source.directory / name).read_bytes() == raw for name, raw in originals.items() if name != "tasks.sqlite3")
    assert vehicle_quality_export_schema_ready(site)
    upgrade.ensure_no_unconfirmed_config_upgrade(env.selection, receipt)
    with sqlite3.connect(env.source.directory / "tasks.sqlite3") as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=81").fetchone() == ("COMPLETED",)


def test_ordinary_maintenance_positive_close_actual_copy_and_cold_schema(prior_closed):
    env,receipt,action=prior_closed
    target=action.destination.parent/action.destination.name
    original={name:(env.source.directory/name).read_bytes() for name in ("tasks.sqlite3","history.sqlite3")}
    assert launch.consume_product_native_launch(env.selection,receipt)==_LAUNCH
    with pytest.raises((PermissionError,FileNotFoundError)):
        upgrade.upgrade_closed_product_config_schema(env.selection,receipt,_LAUNCH,action)
    assert not target.exists()
    launch.persist_product_native_launch_closed(env.selection,receipt,_LAUNCH)
    assert upgrade.upgrade_closed_product_config_schema(env.selection,receipt,_LAUNCH,action)=="upgraded"
    assert all((target/name).read_bytes()==raw for name,raw in original.items())
    assert (target/"raw/capture.sealed").read_bytes()==(env.source.directory/"raw/capture.sealed").read_bytes()
    assert (target/"ready").stat().st_size==0
    require_config_snapshot_schema(_ReadOnlySite(env.source.directory,receipt.site_id,Event()))
    assert (env.control/f"product-config-schema-{_LAUNCH}.manifest.json").exists()
    upgrade.ensure_no_unconfirmed_config_upgrade(env.selection,receipt)
    with sqlite3.connect(env.source.directory/"history.sqlite3") as db,sqlite3.connect(target/"history.sqlite3") as prior:
        assert db.execute("SELECT * FROM device_events").fetchall()==prior.execute("SELECT * FROM device_events").fetchall()


def test_unconfirmed_cold_result_never_restarts_writable_site(prior_closed,monkeypatch):
    env,receipt,action=prior_closed
    assert launch.consume_product_native_launch(env.selection,receipt)==_LAUNCH
    launch.persist_product_native_launch_closed(env.selection,receipt,_LAUNCH)
    original=upgrade.upgrade_stopped_config_schema
    def fail_after(*args,**kw):
        original(*args,**kw)
        raise RuntimeError("synthetic cold read unavailable")
    monkeypatch.setattr(upgrade,"upgrade_stopped_config_schema",fail_after)
    with pytest.raises(RuntimeError):
        upgrade.upgrade_closed_product_config_schema(env.selection,receipt,_LAUNCH,action)
    assert (action.destination.parent/action.destination.name/"ready").exists()
    assert (env.control/f"product-config-schema-{_LAUNCH}-pending.proof").exists()
    with pytest.raises((PermissionError,FileNotFoundError)):
        upgrade.ensure_no_unconfirmed_config_upgrade(env.selection,receipt)
    # Even a new otherwise valid ordinary product launch cannot resume over
    # unresolved maintenance. The prior result is never inferred from DDL.
    from time import time
    now=int(time())
    candidate={**env.intent,"ready_marker_sha256":receipt.ready_marker_sha256,"launch_id":"b"*32,
               "issued_at_unix":now-1,"expires_at_unix":now+60}
    (env.control/launch._FILENAME).write_bytes(_wire(candidate))
    assert launch.consume_product_native_launch(env.selection,receipt) is None
    assert not (env.control/("product-native-launch-"+"b"*32+"-consumed.proof")).exists()


def test_product_maintenance_confirmed_atomic_rollback_retains_backup_and_old_capability(prior_closed,monkeypatch):
    env,receipt,action=prior_closed
    assert launch.consume_product_native_launch(env.selection,receipt)==_LAUNCH
    launch.persist_product_native_launch_closed(env.selection,receipt,_LAUNCH)
    original=upgrade.upgrade_stopped_config_schema
    def force_rollback(site,*,backup_root,recheck_stopped):
        calls=iter((True,False))
        return original(site,backup_root=backup_root,recheck_stopped=lambda: next(calls))
    monkeypatch.setattr(upgrade,"upgrade_stopped_config_schema",force_rollback)
    assert upgrade.upgrade_closed_product_config_schema(env.selection,receipt,_LAUNCH,action)=="rolled_back"
    backup=action.destination.parent/action.destination.name
    assert all((env.source.directory/name).read_bytes()==(backup/name).read_bytes() for name in ("tasks.sqlite3","history.sqlite3"))
    with pytest.raises(ValueError):
        require_config_snapshot_schema(_ReadOnlySite(env.source.directory,receipt.site_id,Event()))
    upgrade.ensure_no_unconfirmed_config_upgrade(env.selection,receipt)


@pytest.mark.parametrize("prior_closed",["switch"],indirect=True)
def test_explicit_switch_capability_uses_same_verified_closed_backup(prior_closed):
    from netconsole.repositories.v2_config_snapshot_schema import require_mr_switch_history_schema
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task,finish_collection_task
    env,receipt,action=prior_closed
    view=_ReadOnlySite(env.source.directory,receipt.site_id,Event())
    a=admit_collection_task(view,operation="HEARTBEAT",session_id=None,source_id=1,generation_id=1,
                            device_id=1,address_id=1,role="BACKUP",admitted_at_ns=20)
    finish_collection_task(view,a,outcome="FAILED",error_code="fixture",observed_at_ns=21)
    static_before=(env.source.directory/"static.sqlite3").read_bytes()
    assert action.capability=="MR_SWITCH_HISTORY_SCHEMA_V1"
    assert launch.consume_product_native_launch(env.selection,receipt)==_LAUNCH
    launch.persist_product_native_launch_closed(env.selection,receipt,_LAUNCH)
    assert upgrade.upgrade_closed_product_config_schema(env.selection,receipt,_LAUNCH,action)=="upgraded"
    reopened=_ReadOnlySite(env.source.directory,receipt.site_id,Event())
    require_mr_switch_history_schema(reopened)
    require_config_snapshot_schema(reopened)
    assert (env.source.directory/"static.sqlite3").read_bytes()==static_before
    b=admit_collection_task(reopened,operation="MR_MESH_SWITCH_HISTORY",session_id=None,source_id=1,generation_id=1,
                            device_id=1,address_id=1,role="BACKUP",admitted_at_ns=30)
    assert b.task_id>a.task_id and b.session_id>a.session_id
    target=action.destination.parent/action.destination.name
    with sqlite3.connect(env.source.directory/"history.sqlite3") as db,sqlite3.connect(target/"history.sqlite3") as prior:
        assert db.execute("SELECT * FROM collection_history_index").fetchall()==prior.execute("SELECT * FROM collection_history_index").fetchall()
    assert (target/"raw/capture.sealed").read_bytes()==(env.source.directory/"raw/capture.sealed").read_bytes()
    upgrade.ensure_no_unconfirmed_config_upgrade(env.selection,receipt)


@pytest.mark.parametrize("prior_closed",["quick-ping"],indirect=True)
def test_explicit_quick_ping_capability_uses_same_verified_closed_backup(prior_closed):
    from netconsole.repositories.v2_config_snapshot_schema import require_quick_ping_history_schema

    env,receipt,action=prior_closed
    assert action.capability=="QUICK_PING_HISTORY_SCHEMA_V1"
    assert launch.consume_product_native_launch(env.selection,receipt)==_LAUNCH
    launch.persist_product_native_launch_closed(env.selection,receipt,_LAUNCH)
    assert upgrade.upgrade_closed_product_config_schema(env.selection,receipt,_LAUNCH,action)=="upgraded"
    reopened=_ReadOnlySite(env.source.directory,receipt.site_id,Event())
    require_quick_ping_history_schema(reopened)
    with sqlite3.connect(env.source.directory/"tasks.sqlite3") as db:
        assert db.execute("SELECT sql FROM sqlite_schema WHERE name='collection_admissions'").fetchone()[0] == f._QUICK_PING_ADMISSION_DDL


@pytest.mark.parametrize("prior_closed", ["online-mr-primary", "online-mr-additive"], indirect=True)
def test_explicit_online_mr_upgrade_preserves_cold_data_and_requires_verified_close(prior_closed):
    from netconsole.repositories.v2_config_snapshot_schema import require_online_mr_session_schema

    env, receipt, action = prior_closed
    assert action.capability == "MR_ONLINE_SESSION_SCHEMA_V1"
    target = action.destination.parent / action.destination.name
    before = {p.name: p.read_bytes() for p in env.source.directory.glob("*.sqlite3")}
    assert launch.consume_product_native_launch(env.selection, receipt) == _LAUNCH
    with pytest.raises((PermissionError, FileNotFoundError)):
        upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action)
    assert not target.exists()
    launch.persist_product_native_launch_closed(env.selection, receipt, _LAUNCH)
    assert upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action) == "upgraded"
    require_online_mr_session_schema(_ReadOnlySite(env.source.directory, receipt.site_id, Event()))
    for name, content in before.items():
        assert (target / name).read_bytes() == content
        assert ((env.source.directory / name).read_bytes() != content) == (name == "tasks.sqlite3")
    assert (target / "raw/capture.sealed").read_bytes() == (env.source.directory / "raw/capture.sealed").read_bytes()
    upgrade.ensure_no_unconfirmed_config_upgrade(env.selection, receipt)


@pytest.mark.parametrize(("prior_closed", "rollback"), [
    ("reporter-role-primary", False), ("reporter-role-additive", False), ("reporter-role-primary", True),
], indirect=["prior_closed"])
def test_explicit_syslog_reporter_role_upgrade_preserves_prior_facts(prior_closed, rollback, monkeypatch):
    from netconsole.repositories.v2_config_snapshot_schema import syslog_reporter_role_schema_upgrade_needed

    env, receipt, action = prior_closed
    source = env.source.directory
    reopened = _ReadOnlySite(source, receipt.site_id, Event())
    assert action.capability == "SYSLOG_REPORTER_ROLE_SCHEMA_V1"
    assert syslog_reporter_role_schema_upgrade_needed(reopened)
    target = action.destination.parent / action.destination.name
    before = {p.name: p.read_bytes() for p in source.glob("*.sqlite3")}
    with sqlite3.connect(source / "history.sqlite3") as db:
        facts = db.execute("SELECT * FROM syslog_facts").fetchall()
    assert len(facts) == 1
    assert launch.consume_product_native_launch(env.selection, receipt) == _LAUNCH
    with pytest.raises((PermissionError, FileNotFoundError)):
        upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action)
    assert not target.exists()
    launch.persist_product_native_launch_closed(env.selection, receipt, _LAUNCH)
    if rollback:
        original = upgrade.upgrade_stopped_config_schema

        def force_rollback(site, *, backup_root, recheck_stopped, capability):
            pins = iter((True, False))
            return original(site, backup_root=backup_root, recheck_stopped=lambda: next(pins), capability=capability)

        monkeypatch.setattr(upgrade, "upgrade_stopped_config_schema", force_rollback)
    assert upgrade.upgrade_closed_product_config_schema(env.selection, receipt, _LAUNCH, action) == (
        "rolled_back" if rollback else "upgraded"
    )
    assert syslog_reporter_role_schema_upgrade_needed(reopened) is rollback
    for name, content in before.items():
        assert (target / name).read_bytes() == content
        assert ((source / name).read_bytes() != content) == (name == "history.sqlite3" and not rollback)
    assert (target / "raw/capture.sealed").read_bytes() == (source / "raw/capture.sealed").read_bytes()
    with sqlite3.connect(source / "history.sqlite3") as db:
        assert db.execute("SELECT * FROM syslog_facts").fetchall() == facts
        if not rollback:
            assert db.execute("SELECT * FROM syslog_reporter_roles").fetchall() == []
    upgrade.ensure_no_unconfirmed_config_upgrade(env.selection, receipt)
