from threading import Event
import shutil
import sqlite3

import pytest

from netconsole.repositories import v2_integer_foundation as f
from netconsole.repositories.v2_config_snapshot_schema import (
    upgrade_stopped_config_schema, require_config_snapshot_schema, require_device_diagnostic_schema,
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
        db.execute("CREATE TABLE retained_current(key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT")
        db.execute("INSERT INTO retained_current VALUES('keep','existing')")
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


def test_device_software_version_current_and_history_are_bound_to_integer_target_and_generation(prior):
    from netconsole.repositories.v2_persistent_device_software_version import (
        read_device_software_version_current, read_device_software_version_fact,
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
    assert read_device_software_version_current(view, device_id=11, address_id=21) == {
        "status": "observed", "device_id": 11, "address_id": 21, "source_id": 31,
        "generation_id": 41, "role": "PRIMARY", "observed_at_ns": "50",
        "evidence": "a" * 64, "software_version": "Comware 7.1.070",
        "software_major": "7", "software_release": "7.1.070",
    }
    assert read_device_software_version_fact(view, task_id=61)["software_version"] == "Comware 7.1.070"
    with sqlite3.connect(view.directory / "static.sqlite3") as db:
        db.execute("INSERT INTO source_generations VALUES(31,42)")
    assert read_device_software_version_current(view, device_id=11, address_id=21)["status"] == "absent"
    with pytest.raises(LookupError):
        read_device_software_version_current(view, device_id=11, address_id=22)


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
