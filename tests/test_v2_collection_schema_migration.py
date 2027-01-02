import sqlite3

from netconsole.repositories import v2_integer_foundation as foundation
from scripts.maintenance.ensure_v2_collection_schema import _mutate


def _legacy_collection_admissions() -> str:
    ddl = foundation._PRE_CONFIG_ADMISSION_DDL.replace(
        "('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT','SYSLOG')",
        "('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT')",
    )
    for field in ("source_id", "generation_id", "device_id", "address_id"):
        ddl = ddl.replace(
            f"{field} INTEGER CHECK({field} IS NULL OR {field} > 0)",
            f"{field} INTEGER NOT NULL CHECK({field} > 0)",
        )
    ddl = ddl.replace(
        "    role TEXT CHECK(role IS NULL OR role IN ('PRIMARY','BACKUP'))",
        "    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP'))",
    )
    marker = "    CHECK((operation='SYSLOG' AND "
    return ddl[:ddl.index(marker)].rstrip().rstrip(",") + "\n) STRICT"


def _nullable_legacy_collection_admissions() -> str:
    return foundation._PRE_CONFIG_ADMISSION_DDL.replace(
        "('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT','SYSLOG','AC_FIT_AP_RESOURCES','SWITCH_PORT_INVENTORY')",
        "('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT','SYSLOG')",
    )


def test_tasks_schema_upgrade_rebuilds_sessions_and_preserves_foreign_keys(tmp_path):
    path = tmp_path / "tasks.sqlite3"
    legacy_sessions = """CREATE TABLE sessions (
        session_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(session_id > 0),
        task_id INTEGER NOT NULL REFERENCES tasks(task_id),
        source_id INTEGER NOT NULL CHECK(source_id > 0),
        generation_id INTEGER NOT NULL CHECK(generation_id > 0)
    ) STRICT"""
    with sqlite3.connect(path) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(
            "CREATE TABLE site_meta(site_id INTEGER NOT NULL, domain TEXT NOT NULL, version INTEGER NOT NULL) STRICT;"
            "CREATE TABLE tasks(task_id INTEGER PRIMARY KEY) STRICT;"
            + legacy_sessions + ";" + _legacy_collection_admissions()
        )
        db.execute("INSERT INTO site_meta VALUES (7, 'tasks', ?)", (foundation._SCHEMA_VERSION,))
        db.execute("INSERT INTO tasks VALUES (1)")
        db.execute("INSERT INTO sessions(task_id,source_id,generation_id) VALUES (1,2,3)")
        db.execute(
            "INSERT INTO collection_admissions(task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns) "
            "VALUES (1,1,'HEARTBEAT',2,3,4,5,'PRIMARY',10)"
        )

    created = _mutate(
        path, 7, "tasks",
        (("sessions", foundation._COLLECTION_SESSIONS_DDL),
         ("collection_admissions", foundation._PRE_CONFIG_ADMISSION_DDL)),
    )

    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        assert created == ["sessions:upgraded", "collection_admissions:upgraded"]
        assert db.execute("SELECT task_id,source_id,generation_id FROM sessions").fetchall() == [(1, 2, 3)]
        assert db.execute("SELECT operation,device_id FROM collection_admissions").fetchall() == [("HEARTBEAT", 4)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_tasks_schema_upgrade_accepts_nullable_syslog_legacy_contract(tmp_path):
    path = tmp_path / "tasks.sqlite3"
    with sqlite3.connect(path) as db, db:
        db.executescript(
            "CREATE TABLE site_meta(site_id INTEGER NOT NULL, domain TEXT NOT NULL, version INTEGER NOT NULL) STRICT;"
            "CREATE TABLE tasks(task_id INTEGER PRIMARY KEY) STRICT;"
            + foundation._COLLECTION_SESSIONS_DDL + ";"
            + _nullable_legacy_collection_admissions()
        )
        db.execute("INSERT INTO site_meta VALUES (7, 'tasks', ?)", (foundation._SCHEMA_VERSION,))
        db.execute("INSERT INTO tasks VALUES (1)")
        db.execute("INSERT INTO sessions(task_id,source_id,generation_id) VALUES (1,NULL,NULL)")
        db.execute(
            "INSERT INTO collection_admissions(task_id,session_id,operation,admitted_at_ns) "
            "VALUES (1,1,'SYSLOG',10)"
        )

    assert _mutate(
        path, 7, "tasks", (("collection_admissions", foundation._PRE_CONFIG_ADMISSION_DDL),),
    ) == ["collection_admissions:upgraded"]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT operation,source_id FROM collection_admissions").fetchall() == [("SYSLOG", None)]
