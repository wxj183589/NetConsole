import sqlite3
from contextlib import closing

from netconsole.core.database import AC_FIT_AP_METADATA_SCHEMA, Database
from netconsole.repositories.rail_ap_engineering_repository import engineering_read_source
from scripts.maintenance.stage_rail_engineering import (
    expected_metadata_change,
    reconcile_old_tables,
    retire_ap_metadata,
    retire_device_engineering_columns,
    retire_fit_ap_resource_engineering,
    stage,
)


def initialize_legacy_fixture(path):
    Database(path).initialize()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DELETE FROM schema_metadata WHERE key IN ('legacy_device_engineering_retired','legacy_ap_metadata_retired')")
        conn.executescript(AC_FIT_AP_METADATA_SCHEMA)
        conn.execute("ALTER TABLE devices ADD COLUMN station TEXT")
        conn.execute("ALTER TABLE devices ADD COLUMN station_id TEXT DEFAULT '' NOT NULL")
        conn.execute("ALTER TABLE devices ADD COLUMN project_phase TEXT DEFAULT 'unspecified' NOT NULL")
        conn.execute("CREATE INDEX idx_devices_project_phase ON devices(project_phase)")


def test_reconciliation_rejects_nonempty_business_change():
    before = {
        "devices": {"count": 1, "sha256": "original", "columns": ["id"]},
        "empty": {"count": 0, "sha256": "empty", "columns": ["id"]},
    }
    after = {
        "devices": {"count": 1, "sha256": "modified", "columns": ["id"]},
        "empty": {"count": 0, "sha256": "empty", "columns": ["id", "new"]},
    }
    assert reconcile_old_tables(before, after, {}, {}) == (
        ["devices"], {"empty": "empty_table_schema_change"}
    )


def test_metadata_differences_are_limited_to_known_migration_keys():
    before = {"base_data_revision": ("4", "created", "updated"), "custom": ("stable", "created", "updated")}
    after = {**before, "base_data_revision": ("5", "created", "later")}
    assert expected_metadata_change("schema_metadata", before, after)
    assert not expected_metadata_change("schema_metadata", before, {**after, "custom": ("changed", "created", "later")})
    assert not expected_metadata_change("schema_metadata", before, {**after, "base_data_revision": ("3", "created", "later")})


def test_staging_already_migrated_database_preserves_ap_metadata(tmp_path):
    source = tmp_path / "source.db"
    initialize_legacy_fixture(source)
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute("INSERT INTO ac_fit_ap_metadata (ap_uuid, ap_name, created_at, updated_at) VALUES ('ap', 'AP', 'created', 'updated')")
        conn.execute("""INSERT INTO devices(device_uuid,name,primary_address,normalized_primary_address,station_id,station,project_phase,created_at,updated_at)
            VALUES ('device','Device','192.0.2.1','192.0.2.1','station:1','Station 1','phase_2','created','updated')""")
    first = tmp_path / "first" / "devices.db"
    second = tmp_path / "second" / "devices.db"
    result = stage(source, first)
    assert not result["changed_old_tables"]
    assert result["missing_engineering"] == 0
    assert result["missing_device_engineering"] == 0
    with closing(sqlite3.connect(first)) as conn:
        assert conn.execute("SELECT device_uuid, station_id, station_name, project_phase FROM rail_device_engineering").fetchall() == [
            ("device", "station:1", "Station 1", "phase_2")
        ]
    result = stage(first, second)
    assert not result["changed_old_tables"]
    assert result["missing_engineering"] == 0
    assert result["missing_device_engineering"] == 0
    assert result["before"] == result["after"]
    retire_ap_metadata(second)
    retire_fit_ap_resource_engineering(second)
    Database(second).initialize(startup_policy="production_safe")
    with closing(sqlite3.connect(second)) as conn:
        assert engineering_read_source(conn) == "rail_ap_engineering"
        assert conn.execute("SELECT ap_name FROM rail_ap_engineering").fetchone() == ("AP",)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ac_fit_ap_resources)")}
        assert "site" in columns
        assert columns.isdisjoint({"mileage", "location_note", "direction"})
    with closing(Database(second).connect()) as conn:
        scripts = Database(second)._schema_scripts_for_existing_database(conn)
        assert all("CREATE TABLE IF NOT EXISTS ac_fit_ap_metadata" not in script for script in scripts)
        assert all(" ON ac_fit_ap_metadata" not in script for script in scripts)
    retire_device_engineering_columns(second)
    Database(second).initialize(startup_policy="production_safe")
    with closing(sqlite3.connect(second)) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(devices)")}
        assert columns.isdisjoint({"station", "station_id", "project_phase"})
        assert conn.execute("SELECT station_name FROM rail_device_engineering").fetchone() == ("Station 1",)


def test_existing_authority_wins_and_null_legacy_station_is_preserved(tmp_path):
    source = tmp_path / "source.db"
    initialize_legacy_fixture(source)
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute("INSERT INTO ac_fit_ap_metadata (ap_uuid, ap_name, created_at, updated_at) VALUES ('ap', 'Legacy AP', 'created', 'updated')")
        conn.execute("INSERT INTO rail_ap_engineering (ap_uuid, ap_name, created_at, updated_at) VALUES ('ap', 'Rail AP', 'created', 'updated')")
        conn.execute("""INSERT INTO devices(device_uuid,name,primary_address,normalized_primary_address,station,created_at,updated_at)
            VALUES ('device','Device','192.0.2.1','192.0.2.1',NULL,'created','updated')""")
        conn.execute("""INSERT INTO devices(device_uuid,name,primary_address,normalized_primary_address,station,created_at,updated_at)
            VALUES ('other','Other','192.0.2.2','192.0.2.2','Legacy','created','updated')""")
        conn.execute("INSERT INTO rail_device_engineering(device_uuid,station_name,updated_at) VALUES ('other','Rail station','updated')")
        conn.execute("UPDATE devices SET station='Legacy' WHERE device_uuid='other'")
    target = tmp_path / "target" / "devices.db"
    result = stage(source, target)
    assert result['missing_engineering'] == result['missing_device_engineering'] == 0
    assert not result['changed_old_tables']
    with closing(sqlite3.connect(target)) as conn:
        assert conn.execute("SELECT ap_name FROM rail_ap_engineering").fetchone() == ('Rail AP',)
        assert conn.execute("SELECT station_name FROM rail_device_engineering WHERE device_uuid='other'").fetchone() == ('Rail station',)
        assert conn.execute("SELECT station FROM devices WHERE device_uuid='device'").fetchone() == (None,)
        assert conn.execute("SELECT station_name FROM rail_device_engineering WHERE device_uuid='device'").fetchone() == ('',)
