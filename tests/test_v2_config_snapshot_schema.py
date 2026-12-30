from contextlib import nullcontext
from threading import Event
import shutil
import sqlite3

import pytest

from netconsole.repositories import v2_integer_foundation as f
from netconsole.repositories.v2_config_snapshot_schema import (
    upgrade_stopped_config_schema, require_config_snapshot_schema, require_device_diagnostic_schema,
    require_config_save_force_schema, require_mr_mesh_current_schema,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)


@pytest.fixture
def prior(tmp_path):
    site = tmp_path / "1"
    site.mkdir()
    for domain, ddl in (("tasks", f._PRE_CONFIG_ADMISSION_DDL), ("history", f._PRE_CONFIG_HISTORY_DDL)):
        with sqlite3.connect(site / (domain + ".sqlite3")) as db:
            db.execute("CREATE TABLE site_meta(site_id INTEGER, domain TEXT, version INTEGER) STRICT")
            db.execute("INSERT INTO site_meta VALUES(1,?,?)", (domain, f._SCHEMA_VERSION))
            if domain == "tasks":
                db.executescript("CREATE TABLE tasks(task_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(task_id > 0), parent_task_id INTEGER REFERENCES tasks(task_id),state TEXT NOT NULL) STRICT;" + f._COLLECTION_SESSIONS_DDL + ";")
            db.execute(ddl)
            if domain == "history":
                db.execute(f._COLLECTION_HISTORY_LOOKUP_DDL)
                db.execute(f._COLLECTION_HISTORY_RAW_LOCATOR_DDL)
    with sqlite3.connect(site / "dynamic.sqlite3") as db:
        db.execute("CREATE TABLE site_meta(site_id INTEGER, domain TEXT, version INTEGER) STRICT")
        db.execute("INSERT INTO site_meta VALUES(1,'dynamic',?)", (f._SCHEMA_VERSION,))
        db.execute(f._FIT_AP_OPTICAL_CURRENT_V1_DDL)
        db.execute("INSERT INTO fit_ap_optical_current VALUES(51,11,21,'GE1',12,31,41,70,-18.5,-17.5,?)", ("b" * 64,))
        db.execute("CREATE TABLE retained_current(key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT")
        db.execute("INSERT INTO retained_current VALUES('keep','existing')")
    with sqlite3.connect(site / "history.sqlite3") as db:
        db.execute(f._HEARTBEAT_FACTS_DDL)
        db.execute(f._HEARTBEAT_HISTORY_RANGE_DDL)
        db.execute("INSERT INTO heartbeat_facts VALUES(21,1,1,31,41,11,21,'PRIMARY','192.0.2.11','2026-01-01T12:00:00.000+08:00',1,'REPLY',8.5,500,?)", ("a" * 64,))
    with sqlite3.connect(site / "static.sqlite3") as db:
        db.executescript("""
            CREATE TABLE site_meta(site_id INTEGER, domain TEXT, version INTEGER) STRICT;
            INSERT INTO site_meta VALUES(1,'static',3);
            CREATE TABLE devices(device_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, retired INTEGER NOT NULL) STRICT;
            INSERT INTO devices VALUES(11,'switch',0);
            CREATE TABLE management_addresses(address_id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL, role TEXT NOT NULL, address TEXT NOT NULL) STRICT;
            INSERT INTO management_addresses VALUES(21,11,'PRIMARY','192.0.2.11');
            CREATE TABLE sources(source_id INTEGER PRIMARY KEY, name TEXT NOT NULL) STRICT;
            INSERT INTO sources VALUES(31,'synthetic');
            CREATE TABLE source_generations(source_id INTEGER NOT NULL, generation_id INTEGER NOT NULL) STRICT;
            INSERT INTO source_generations VALUES(31,41);
            CREATE TABLE source_device_bindings(source_id INTEGER NOT NULL, generation_id INTEGER NOT NULL, device_id INTEGER NOT NULL) STRICT;
            INSERT INTO source_device_bindings VALUES(31,41,11);
        """)
    view = _ReadOnlySite(site, 1, Event())
    a = admit_collection_task(view, operation="HEARTBEAT", session_id=None, source_id=1, generation_id=1,
                              device_id=1, address_id=1, role="PRIMARY", admitted_at_ns=20)
    finish_collection_task(view, a, outcome="FAILED", error_code="synthetic", observed_at_ns=21)
    backup = tmp_path / "backup"
    backup.mkdir()
    for p in site.iterdir():
        shutil.copyfile(p, backup / p.name)
    return view, backup, a


def test_stopped_upgrade_preserves_existing_rows_and_allows_actual_new_operation(prior):
    view, backup, old = prior
    with pytest.raises(ValueError, match="stopped schema upgrade"):
        require_config_snapshot_schema(view)
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True)
    require_config_snapshot_schema(view)
    for domain, table in (("tasks", "collection_admissions"), ("history", "collection_history_index")):
        with sqlite3.connect(view.directory / (domain + ".sqlite3")) as db, sqlite3.connect(backup / (domain + ".sqlite3")) as olddb:
            assert db.execute(f"SELECT * FROM {table}").fetchall() == olddb.execute(f"SELECT * FROM {table}").fetchall()
    a = admit_collection_task(view, operation="CONFIG_SNAPSHOT", session_id=None, source_id=1, generation_id=1,
                              device_id=1, address_id=1, role="PRIMARY", admitted_at_ns=30)
    assert a.task_id > old.task_id and a.session_id > old.session_id
    finish_collection_task(view,a,outcome="FAILED",error_code="synthetic",observed_at_ns=31)
    with sqlite3.connect(view.directory / "history.sqlite3") as db:
        assert db.execute("SELECT operation FROM collection_history_index ORDER BY task_id").fetchall() == [("HEARTBEAT",), ("CONFIG_SNAPSHOT",)]


@pytest.mark.parametrize("save_force_first", [True, False])
def test_save_force_upgrade_preserves_history_and_composes_with_existing_upgrades(prior, save_force_first):
    from netconsole.backend.v2_product_closed_config_upgrade import config_upgrade_needed
    from netconsole.repositories.v2_persistent_collection_tasks import read_closed_collection_task

    view, backup, original = prior

    class Runtime:
        def hold_site(self):
            return nullcontext((view, None, None))

    runtime = Runtime()
    save_force = "CONFIG_SAVE_FORCE_SCHEMA_V1"
    existing = [
        "CONFIG_SNAPSHOT_SCHEMA_V1", "MR_SWITCH_HISTORY_SCHEMA_V1", "QUICK_PING_HISTORY_SCHEMA_V1",
        "MR_CHANNEL_BUSY_SCHEMA_V1", "DEVICE_DIAGNOSTIC_SCHEMA_V1",
    ]
    order = [save_force, *existing] if save_force_first else [*existing, save_force]
    saved = None
    for capability in order:
        assert config_upgrade_needed(runtime, capability)
        for path in view.directory.glob("*.sqlite3"):
            shutil.copyfile(path, backup / path.name)
        upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True, capability=capability)
        assert not config_upgrade_needed(runtime, capability)
        if capability == save_force:
            saved = admit_collection_task(view, operation="CONFIG_SAVE_FORCE", session_id=None, source_id=1,
                                          generation_id=1, device_id=1, address_id=1, role="PRIMARY")
            finish_collection_task(view, saved, outcome="FAILED", error_code="COMMAND_NOT_SENT")
    assert saved is not None
    require_config_save_force_schema(view)
    assert all(not config_upgrade_needed(runtime, capability) for capability in order)
    assert read_closed_collection_task(view, original.task_id).outcome == "FAILED"
    assert read_closed_collection_task(view, saved.task_id).outcome == "FAILED"
    with sqlite3.connect(view.directory / "tasks.sqlite3") as db:
        assert db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?", (saved.task_id,)).fetchone() == (
            "COMMAND_NOT_SENT",
        )


def test_save_force_upgrade_rolls_back_tasks_and_history_if_stopped_reservation_changes(prior):
    view, backup, _ = prior
    held = iter((True, False))
    with pytest.raises(PermissionError, match="before commit"):
        upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: next(held),
                                      capability="CONFIG_SAVE_FORCE_SCHEMA_V1")
    for file in ("tasks.sqlite3", "history.sqlite3"):
        assert (view.directory / file).read_bytes() == (backup / file).read_bytes()
    with pytest.raises(ValueError, match="schema upgrade required"):
        require_config_save_force_schema(view)


def test_stopped_mr_mesh_current_upgrade_is_additive_and_backup_gated(prior):
    view, backup, _ = prior
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True)
    for name in ("history.sqlite3", "dynamic.sqlite3"):
        shutil.copyfile(view.directory / name, backup / name)
    with pytest.raises(ValueError, match="MR Mesh-Link History"):
        require_mr_mesh_current_schema(view)

    with pytest.raises(ValueError, match="independent exact stopped backup"):
        upgrade_stopped_config_schema(
            view, backup_root=view.directory, recheck_stopped=lambda: True,
            capability="MR_MESH_LINK_CURRENT_SCHEMA_V1",
        )

    upgrade_stopped_config_schema(
        view, backup_root=backup, recheck_stopped=lambda: True,
        capability="MR_MESH_LINK_CURRENT_SCHEMA_V1",
    )
    require_mr_mesh_current_schema(view)
    with sqlite3.connect(view.directory / "history.sqlite3") as history:
        f._verify_exact_table(history, "mr_mesh_link_observations", f._MR_MESH_LINK_DDL, "MR Mesh-Link Facts")
        assert history.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (1,)
    with sqlite3.connect(view.directory / "dynamic.sqlite3") as dynamic, sqlite3.connect(backup / "dynamic.sqlite3") as old:
        f._verify_exact_table(dynamic, "mr_mesh_link_current", f._MR_MESH_LINK_CURRENT_DDL, "MR Mesh-Link Current")
        assert dynamic.execute("SELECT * FROM retained_current").fetchall() == old.execute("SELECT * FROM retained_current").fetchall()
        assert old.execute("SELECT count(*) FROM sqlite_schema WHERE name='mr_mesh_link_current'").fetchone() == (0,)


def test_device_diagnostic_upgrade_is_additive_and_preserves_prior_rows(prior):
    view, backup, old = prior
    upgrade_stopped_config_schema(
        view, backup_root=backup, recheck_stopped=lambda: True,
        capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )
    require_config_snapshot_schema(view)
    require_device_diagnostic_schema(view)
    with sqlite3.connect(view.directory / "dynamic.sqlite3") as db, sqlite3.connect(backup / "dynamic.sqlite3") as olddb:
        assert db.execute("SELECT * FROM retained_current").fetchall() == olddb.execute("SELECT * FROM retained_current").fetchall()
        f._verify_exact_table(db, "device_software_version_current", f._DEVICE_SOFTWARE_VERSION_CURRENT_DDL, "version Current")
        f._verify_exact_table(db, "heartbeat_current", f._HEARTBEAT_CURRENT_DDL, "Heartbeat Current")
        assert db.execute("SELECT observation_id,rx_dbm,tx_dbm,module_status,optical_status,evidence FROM fit_ap_optical_current").fetchall() == [
            (51, -18.5, -17.5, "unknown", "unknown", "b" * 64),
        ]
        assert olddb.execute("SELECT count(*) FROM fit_ap_optical_current").fetchone() == (1,)
        assert db.execute("SELECT device_id,address_id,role,run_id,outcome FROM heartbeat_current").fetchall() == [
            (11, 21, "PRIMARY", 21, "REPLY"),
        ]
    with sqlite3.connect(view.directory / "history.sqlite3") as db:
        f._verify_exact_table(db, "device_software_version_facts", f._DEVICE_SOFTWARE_VERSION_FACTS_DDL, "version Facts")
    for domain, table in (("tasks", "collection_admissions"), ("history", "collection_history_index")):
        with sqlite3.connect(view.directory / (domain + ".sqlite3")) as db, sqlite3.connect(backup / (domain + ".sqlite3")) as olddb:
            assert db.execute(f"SELECT * FROM {table}").fetchall() == olddb.execute(f"SELECT * FROM {table}").fetchall()
    admission = admit_collection_task(
        view, operation="DEVICE_DIAGNOSTIC", session_id=None, source_id=1,
        generation_id=1, device_id=1, address_id=1, role="PRIMARY", admitted_at_ns=30,
    )
    finish_collection_task(view, admission, outcome="FAILED", error_code="synthetic", observed_at_ns=31)
    with sqlite3.connect(view.directory / "history.sqlite3") as db:
        assert db.execute("SELECT operation,outcome FROM collection_history_index ORDER BY task_id").fetchall() == [
            ("HEARTBEAT", "FAILED"), ("DEVICE_DIAGNOSTIC", "FAILED"),
        ]


def test_device_diagnostic_upgrade_recognizes_exact_schema(prior):
    from contextlib import contextmanager
    from netconsole.backend.v2_product_closed_config_upgrade import config_upgrade_needed

    view, backup, _ = prior
    upgrade_stopped_config_schema(
        view, backup_root=backup, recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )

    @contextmanager
    def hold_site():
        yield view, None, None

    runtime = type("Runtime", (), {"hold_site": staticmethod(hold_site)})()
    assert config_upgrade_needed(runtime, "DEVICE_DIAGNOSTIC_SCHEMA_V1") is False


def test_installed_device_diagnostic_site_can_upgrade_missing_heartbeat_and_optical_current(prior):
    from contextlib import contextmanager

    from netconsole.backend.v2_product_closed_config_upgrade import (
        config_upgrade_needed,
    )

    view, backup, _ = prior
    upgrade_stopped_config_schema(
        view, backup_root=backup, recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )
    dynamic_path = view.directory / "dynamic.sqlite3"
    with sqlite3.connect(dynamic_path) as db:
        db.execute("DROP TABLE heartbeat_current")
        db.execute("DROP TABLE fit_ap_optical_current")
    for domain in ("dynamic", "tasks", "history"):
        path = view.directory / f"{domain}.sqlite3"
        shutil.copyfile(path, backup / path.name)

    @contextmanager
    def hold_site():
        yield view, None, None

    runtime = type("Runtime", (), {"hold_site": staticmethod(hold_site)})()
    assert config_upgrade_needed(runtime, "DEVICE_DIAGNOSTIC_SCHEMA_V1") is True

    upgrade_stopped_config_schema(
        view, backup_root=backup, recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )
    require_device_diagnostic_schema(view)
    with sqlite3.connect(dynamic_path) as db:
        f._verify_exact_table(db, "fit_ap_optical_current", f._FIT_AP_OPTICAL_DDL, "FIT-AP optical Current")
        assert db.execute("SELECT * FROM fit_ap_optical_current").fetchall() == []
        assert db.execute("SELECT device_id,address_id,role,run_id,outcome FROM heartbeat_current").fetchall() == [
            (11, 21, "PRIMARY", 21, "REPLY"),
        ]


def test_device_software_version_current_and_history_are_bound_to_integer_target_and_generation(prior):
    from netconsole.repositories.v2_persistent_device_software_version import (
        read_device_software_version_current, read_device_software_version_fact, read_device_software_version_history,
    )

    view, backup, _ = prior
    upgrade_stopped_config_schema(
        view, backup_root=backup, recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )
    current = (11, 21, 31, 41, "PRIMARY", 50, "a" * 64, "Comware 7.1.070", "7", "7.1.070")
    fact = (61, 62, 1, *current)
    with sqlite3.connect(view.directory / "dynamic.sqlite3") as db:
        db.execute("INSERT INTO device_software_version_current VALUES(?,?,?,?,?,?,?,?,?,?)", current)
    with sqlite3.connect(view.directory / "history.sqlite3") as db:
        db.execute("INSERT INTO device_software_version_facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", fact)
        db.execute("INSERT INTO device_software_version_facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (63, 64, 1, 11, 21, 31, 41, "PRIMARY", 55, "b" * 64, "Comware 7.2.000", "7", "7.2.000"))
        db.executemany(
            """INSERT INTO collection_history_index(task_id,session_id,site_id,operation,source_id,generation_id,
                   device_id,address_id,role,observed_at_ns,outcome,fact_count,raw_receipt_sha256)
               VALUES(?,?,1,'DEVICE_DIAGNOSTIC',31,41,11,21,'PRIMARY',?,'OBSERVED',1,?)""",
            ((61, 62, 50, "c" * 64), (63, 64, 55, "d" * 64)),
        )
    assert read_device_software_version_current(view, device_id=11, address_id=21) == {
        "status": "observed", "device_id": 11, "address_id": 21, "source_id": 31,
        "generation_id": 41, "role": "PRIMARY", "observed_at_ns": "50",
        "evidence": "a" * 64, "software_version": "Comware 7.1.070",
        "software_major": "7", "software_release": "7.1.070",
    }
    assert read_device_software_version_fact(view, task_id=61)["software_version"] == "Comware 7.1.070"
    first, cursor = read_device_software_version_history(view, device_id=11, address_id=21, limit=1)
    assert [item["software_version"] for item in first] == ["Comware 7.2.000"]
    assert first[0]["raw_receipt_sha256"] == "d" * 64
    assert first[0]["evidence"] == "b" * 64
    assert cursor == (55, 63)
    second, cursor = read_device_software_version_history(view, device_id=11, address_id=21, after=cursor, limit=1)
    assert [item["software_version"] for item in second] == ["Comware 7.1.070"]
    assert cursor is None
    with sqlite3.connect(view.directory / "static.sqlite3") as db:
        db.execute("INSERT INTO source_generations VALUES(31,42)")
    assert read_device_software_version_current(view, device_id=11, address_id=21)["status"] == "absent"
    with pytest.raises(LookupError):
        read_device_software_version_current(view, device_id=11, address_id=22)
    with sqlite3.connect(view.directory / "history.sqlite3") as db:
        db.execute("UPDATE device_software_version_facts SET generation_id=42 WHERE task_id=63")
    with pytest.raises(ValueError, match="differs from committed History"):
        read_device_software_version_history(view, device_id=11, address_id=21)


def test_device_software_version_current_accepts_registered_mobile_router(prior):
    from netconsole.repositories.v2_persistent_device_software_version import read_device_software_version_current

    view, backup, _ = prior
    upgrade_stopped_config_schema(
        view, backup_root=backup, recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )
    with sqlite3.connect(view.directory / "static.sqlite3") as db:
        db.execute("INSERT INTO devices VALUES(12,'mr',0)")
        db.execute("INSERT INTO management_addresses VALUES(22,12,'PRIMARY','192.0.2.12')")

    result = read_device_software_version_current(view, device_id=12, address_id=22)

    assert result == {
        "status": "absent", "device_id": 12, "address_id": 22,
        "observed_at_ns": None, "software_version": None, "software_major": None,
        "software_release": None, "evidence": None,
    }


def test_device_software_version_consumer_replays_prior_task_with_live_static_catalog(prior, monkeypatch):
    from contextlib import contextmanager
    from hashlib import sha256
    import json
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.backend import v2_product_tasks_history
    from netconsole.backend.v2_persistent_device_diagnostic import install_persistent_device_diagnostic_routes
    from netconsole.repositories.v2_persistent_device_software_version import commit_device_software_version_snapshot

    view, backup, _ = prior
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True,
                                  capability="DEVICE_DIAGNOSTIC_SCHEMA_V1")
    admission = admit_collection_task(view, operation="DEVICE_DIAGNOSTIC", session_id=None, source_id=31,
                                      generation_id=41, device_id=11, address_id=21, role="PRIMARY", admitted_at_ns=70)
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    payload = b"Comware 7.1.070"
    evidence = sha256(payload).hexdigest()
    receipt = json.dumps({"kind": "device-diagnostic", "raw_sha256": evidence}).encode()
    receipt_digest = sha256(receipt).hexdigest()
    raw = view.directory / "raw" / "device_diagnostic" / f"session-{admission.session_id}" / "1.raw"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(payload)
    raw.with_suffix(".receipt").write_bytes(receipt)
    commit_device_software_version_snapshot(
        view, admission, observed_at_ns=75, evidence=evidence, software_version="Comware 7.1.070",
        software_major="7", software_release="7.1.070", raw_receipt_sha256=receipt_digest,
        raw_file_id="a" * 32, receipt_file_id="b" * 32,
    )
    view.closed.set()
    catalog = _ReadOnlySite(view.directory, view.site_id, Event(), domains=("static",))
    root = SimpleNamespace(api=SimpleNamespace(snapshot_length=lambda path, limit: min(path.stat().st_size, limit),
                                              read_snapshot=lambda path, length: path.read_bytes()[:length]))

    @contextmanager
    def hold_site():
        yield _ReadOnlySite(view.directory, view.site_id, Event()), root, None

    def pin(_root, path, _held, *, directory=False):
        assert _root is root
        assert path.is_dir() if directory else path.is_file()
        return path, "a" * 32 if path == raw else "b" * 32

    monkeypatch.setattr(v2_product_tasks_history, "_pin_raw_object", pin)
    app = FastAPI()
    launch = "c" * 32
    runtime = SimpleNamespace(hold_site=hold_site)

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    install_persistent_device_diagnostic_routes(app, catalog, launch, owner=None, scheduler=None, runtime=runtime)
    v2_product_tasks_history.install_persisted_task_history(app, catalog, launch, runtime)
    scope = {"site_id": str(view.site_id), "requested_launch_id": launch}
    target = scope | {"device_id": "11", "address_id": "21"}
    software_version = "/api/v2/integer/catalog/device-diagnostic/software-version/"
    with TestClient(app) as client:
        current = client.get(software_version + "current", params=target)
        assert current.status_code == 200, current.text
        assert current.json()["evidence"] == evidence
        history = client.get(software_version + "history", params=target)
        assert history.status_code == 200, history.text
        row, = history.json()["items"]
        assert row["raw_receipt_sha256"] == receipt_digest != row["evidence"]
        raw_endpoint = f"/api/v2/integer/tasks/history/{row['task_id']}/raw"
        query = scope | {"session_id": row["session_id"], "receipt_sha256": row["raw_receipt_sha256"]}
        replay = client.get(raw_endpoint, params=query)
        assert replay.status_code == 200, replay.text
        assert replay.content == payload
        assert replay.headers["x-netconsole-raw-payload-sha256"] == row["evidence"]
        assert replay.headers["x-netconsole-raw-receipt-sha256"] == receipt_digest
        assert client.get(raw_endpoint, params=query | {"receipt_sha256": evidence}).status_code == 409


def test_stopped_upgrade_rolls_back_both_files_if_reservation_lost(prior):
    view, backup, _ = prior
    checks = iter((True, False))
    with pytest.raises(PermissionError):
        upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: next(checks))
    for path in view.directory.iterdir():
        assert path.read_bytes() == (backup / path.name).read_bytes()


def test_stopped_upgrade_refuses_unknown_index_and_preserves_prior_data(prior):
    view, backup, _ = prior
    path = view.directory / "history.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE INDEX foreign_extra ON collection_history_index(device_id)")
    shutil.copyfile(path, backup / path.name)
    with pytest.raises(ValueError, match="dependency"):
        upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True)
    for path in view.directory.iterdir():
        assert path.read_bytes() == (backup / path.name).read_bytes()


def test_switch_upgrade_from_already_configured_native_preserves_exact_prior(prior,tmp_path):
    from netconsole.repositories.v2_config_snapshot_schema import require_mr_switch_history_schema
    view,backup,old=prior
    upgrade_stopped_config_schema(view,backup_root=backup,recheck_stopped=lambda: True)
    second=tmp_path/"config-backup"
    second.mkdir()
    for p in view.directory.iterdir():
        shutil.copyfile(p,second/p.name)
    upgrade_stopped_config_schema(view,backup_root=second,recheck_stopped=lambda: True,capability="MR_SWITCH_HISTORY_SCHEMA_V1")
    require_mr_switch_history_schema(view)
    require_config_snapshot_schema(view)
    with sqlite3.connect(view.directory/"history.sqlite3") as db,sqlite3.connect(second/"history.sqlite3") as saved:
        for table in ("config_snapshot_facts","collection_history_index"):
            assert db.execute(f"SELECT * FROM {table}").fetchall()==saved.execute(f"SELECT * FROM {table}").fetchall()


def test_channel_busy_upgrade_preserves_tasks_history_and_adds_its_own_facts(prior, tmp_path):
    from netconsole.repositories.v2_config_snapshot_schema import (
        require_channel_busy_schema, require_config_snapshot_schema, require_mr_switch_history_schema,
    )

    view, backup, old = prior
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True)
    switch_backup = tmp_path / "switch-history-backup"
    switch_backup.mkdir()
    for path in view.directory.iterdir():
        shutil.copyfile(path, switch_backup / path.name)
    upgrade_stopped_config_schema(
        view, backup_root=switch_backup, recheck_stopped=lambda: True,
        capability="MR_SWITCH_HISTORY_SCHEMA_V1",
    )
    channel_backup = tmp_path / "channel-busy-backup"
    channel_backup.mkdir()
    for path in view.directory.iterdir():
        shutil.copyfile(path, channel_backup / path.name)
    upgrade_stopped_config_schema(
        view, backup_root=channel_backup, recheck_stopped=lambda: True,
        capability="MR_CHANNEL_BUSY_SCHEMA_V1",
    )
    require_channel_busy_schema(view)
    require_mr_switch_history_schema(view)
    require_config_snapshot_schema(view)
    admission = admit_collection_task(
        view, operation="MR_CHANNEL_BUSY", session_id=None, source_id=1, generation_id=1,
        device_id=1, address_id=1, role="PRIMARY", admitted_at_ns=30,
    )
    finish_collection_task(
        view, admission, outcome="FAILED", error_code="synthetic", observed_at_ns=31,
    )
    with sqlite3.connect(view.directory / "history.sqlite3") as db:
        assert db.execute("SELECT operation,outcome FROM collection_history_index ORDER BY task_id").fetchall() == [
            ("HEARTBEAT", "FAILED"), ("MR_CHANNEL_BUSY", "FAILED"),
        ]
        assert db.execute("SELECT count(*) FROM mr_channel_busy_facts").fetchone() == (0,)


def test_quick_ping_upgrade_adds_shared_contract_without_raw_identity(prior, tmp_path):
    from netconsole.repositories.v2_config_snapshot_schema import require_quick_ping_history_schema

    view, backup, _ = prior
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True)
    second = tmp_path / "config-backup"
    second.mkdir()
    for path in view.directory.iterdir():
        shutil.copyfile(path, second / path.name)
    upgrade_stopped_config_schema(
        view, backup_root=second, recheck_stopped=lambda: True,
        capability="QUICK_PING_HISTORY_SCHEMA_V1",
    )
    require_quick_ping_history_schema(view)
    admission = admit_collection_task(
        view, operation="QUICK_PING", session_id=None, source_id=1, generation_id=1,
        device_id=1, address_id=1, role="PRIMARY", admitted_at_ns=30,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    finish_collection_task(view, admission, outcome="OBSERVED", fact_count=3, observed_at_ns=31)
    with sqlite3.connect(view.directory / "history.sqlite3") as db:
        assert db.execute(
            "SELECT operation,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator"
            " FROM collection_history_index WHERE task_id=?", (admission.task_id,),
        ).fetchone() == ("QUICK_PING", "OBSERVED", 3, None, None, None, None)


def test_quick_ping_upgrade_preserves_existing_mr_switch_extension(prior, tmp_path):
    from netconsole.repositories.v2_config_snapshot_schema import require_quick_ping_history_schema

    view, backup, _ = prior
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True)
    second = tmp_path / "config-backup"
    second.mkdir()
    for path in view.directory.iterdir():
        shutil.copyfile(path, second / path.name)
    upgrade_stopped_config_schema(
        view, backup_root=second, recheck_stopped=lambda: True, capability="MR_SWITCH_HISTORY_SCHEMA_V1",
    )
    third = tmp_path / "switch-backup"
    third.mkdir()
    for path in view.directory.iterdir():
        shutil.copyfile(path, third / path.name)
    upgrade_stopped_config_schema(
        view, backup_root=third, recheck_stopped=lambda: True,
        capability="QUICK_PING_HISTORY_SCHEMA_V1",
    )
    require_quick_ping_history_schema(view)
    from netconsole.repositories.v2_config_snapshot_schema import require_mr_switch_history_schema
    require_mr_switch_history_schema(view)


def test_config_history_reaches_older_pages_with_tied_timestamps_and_exact_target(prior):
    from netconsole.repositories.v2_persistent_config_snapshots import list_config_snapshot_page, list_config_snapshot_tasks

    view, backup, _ = prior
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True)
    ids = []
    for index in range(103):
        admission = admit_collection_task(view, operation="CONFIG_SNAPSHOT", session_id=None, source_id=1,
            generation_id=1, device_id=1 if index < 102 else 2, address_id=1, role="PRIMARY", admitted_at_ns=30)
        finish_collection_task(view, admission, outcome="FAILED", error_code="synthetic", observed_at_ns=40)
        if index < 102:
            ids.append(str(admission.task_id))
    first_page = list_config_snapshot_page(view, 1, 1)
    first = first_page["items"]
    assert len(first) == 100
    assert first_page["has_more"] is True
    assert list_config_snapshot_tasks(view, 1, 1) == first
    tail = first[-1]
    second_page = list_config_snapshot_page(view, 1, 1, before=(int(tail["observed_at_ns"]), int(tail["task_id"])))
    second = second_page["items"]
    assert len(second) == 2
    assert second_page["has_more"] is False
    assert list_config_snapshot_tasks(view, 1, 1, before=(int(tail["observed_at_ns"]), int(tail["task_id"]))) == second
    assert [row["task_id"] for row in first + second] == list(reversed(ids))
    assert list_config_snapshot_tasks(view, 1, 2) == []
    with pytest.raises(ValueError):
        list_config_snapshot_tasks(view, 1, 1, before=(40, 0))


def test_config_history_exactly_one_page_has_no_older_page(prior):
    from netconsole.repositories.v2_persistent_config_snapshots import list_config_snapshot_page

    view, backup, _ = prior
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True)
    for _ in range(100):
        admission = admit_collection_task(view, operation="CONFIG_SNAPSHOT", session_id=None, source_id=1,
            generation_id=1, device_id=1, address_id=1, role="PRIMARY", admitted_at_ns=30)
        finish_collection_task(view, admission, outcome="FAILED", error_code="synthetic", observed_at_ns=40)

    page = list_config_snapshot_page(view, 1, 1)
    assert len(page["items"]) == 100
    assert page["has_more"] is False


def test_mr_radio_statistics_stopped_upgrade_rolls_back_and_preserves_other_collectors(prior, tmp_path):
    from netconsole.repositories.v2_config_snapshot_schema import (
        MR_RADIO_STATISTICS_SCHEMA, mr_radio_statistics_schema_upgrade_needed,
        require_mr_radio_statistics_schema, require_mr_switch_history_schema, require_quick_ping_history_schema,
    )
    from netconsole.repositories.v2_persistent_quick_ping_admission import (
        QuickPingAdmission, _abandon_preparation_under_held_pins, _admit_under_held_pins,
    )

    view, backup, old = prior
    for step, capability in enumerate(("MR_SWITCH_HISTORY_SCHEMA_V1", "QUICK_PING_HISTORY_SCHEMA_V1",
                                       "CONFIG_SAVE_FORCE_SCHEMA_V1")):
        upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True, capability=capability)
        backup = tmp_path / f"after-{step}"
        backup.mkdir()
        for domain in ("tasks", "history"):
            name = f"{domain}.sqlite3"
            shutil.copyfile(view.directory / name, backup / name)

    assert mr_radio_statistics_schema_upgrade_needed(view)
    stopped = iter((True, False))
    with pytest.raises(PermissionError, match="before commit"):
        upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: next(stopped),
                                      capability=MR_RADIO_STATISTICS_SCHEMA)
    assert mr_radio_statistics_schema_upgrade_needed(view)
    upgrade_stopped_config_schema(view, backup_root=backup, recheck_stopped=lambda: True,
                                  capability=MR_RADIO_STATISTICS_SCHEMA)
    assert not mr_radio_statistics_schema_upgrade_needed(view)
    require_mr_radio_statistics_schema(view)
    require_config_save_force_schema(view)
    require_mr_switch_history_schema(view)
    require_quick_ping_history_schema(view)
    with sqlite3.connect(view.directory / "history.sqlite3") as db:
        assert db.execute("SELECT task_id,operation,outcome FROM collection_history_index").fetchall() == [
            (old.task_id, "HEARTBEAT", "FAILED"),
        ]
        assert db.execute("SELECT count(*) FROM mr_radio_statistics_facts").fetchone() == (0,)

    with sqlite3.connect(view.directory / "tasks.sqlite3") as db:
        db.execute(f._FORMAL_QUICK_PING_SCHEMA["tasks"][1])
    request = QuickPingAdmission(1, 1, 31, 41, 11, 21, "PRIMARY")
    launch = "a" * 32
    probe = _admit_under_held_pins(view, request, approved_address="192.0.2.11", runtime_launch_id=launch)
    with sqlite3.connect(view.directory / "tasks.sqlite3") as db:
        assert db.execute(
            "SELECT session_id,operation,source_id,generation_id,device_id,address_id,role "
            "FROM collection_admissions WHERE task_id=?", (probe.task_id,),
        ).fetchone() == (probe.session_id, "QUICK_PING", 31, 41, 11, 21, "PRIMARY")
    assert _abandon_preparation_under_held_pins(view, request, probe, recovered_launch_id=launch)
