import json
import sqlite3
from contextlib import closing

import pytest

from scripts.maintenance.rebuild_site_facts import rebuild


def create(path, sql):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(sql)


def test_rebuild_nine_sites_restores_facts_sequence_and_release_triggers(tmp_path):
    template = tmp_path / "release.db"
    create(template, """
        CREATE TABLE device(value BLOB, id INTEGER PRIMARY KEY AUTOINCREMENT);
        CREATE TABLE audit(n INTEGER);
        CREATE TRIGGER device_insert AFTER INSERT ON device BEGIN INSERT INTO audit VALUES(1); END;
        PRAGMA user_version=7;
    """)
    facts = tmp_path / "facts"
    names = [f"site-{i}" for i in range(9)]
    for name in names:
        create(facts / "sites" / name / "db/devices.db", """
            CREATE TABLE device(id INTEGER PRIMARY KEY AUTOINCREMENT, value BLOB);
            CREATE TABLE audit(n INTEGER);
            INSERT INTO device VALUES(7,x'ff'),(9,x'00');
            DELETE FROM device WHERE id=9;
        """)
    result = tmp_path / "result"
    rebuild(facts, template, result)
    report = json.loads((result / "site-facts-reconciliation.json").read_text())
    assert set(report) == set(names)
    for name in names:
        assert report[name]["device"]["count"] == 1
        with closing(sqlite3.connect(result / "sites" / name / "db/devices.db")) as conn:
            assert conn.execute("SELECT * FROM device").fetchall() == [(b"\xff", 7)]
            assert conn.execute("SELECT * FROM audit").fetchall() == []
            assert conn.execute("INSERT INTO device(value) VALUES(NULL)").lastrowid == 10
            assert conn.execute("SELECT * FROM audit").fetchall() == [(1,)]
            assert conn.execute("PRAGMA user_version").fetchone() == (7,)


@pytest.mark.parametrize("broken,error", [
    ("CREATE TABLE t(unknown TEXT);", "columns differ"),
    ("CREATE TABLE unexpected(x);", "tables missing"),
    ("CREATE TABLE t(id INTEGER, parent INTEGER); INSERT INTO t VALUES(1,2);", "foreign key"),
])
def test_failed_second_site_leaves_no_published_or_partial_dataset(tmp_path, broken, error):
    template = tmp_path / "release.db"
    create(template, "CREATE TABLE t(id INTEGER PRIMARY KEY, parent INTEGER REFERENCES t(id));")
    facts = tmp_path / "facts"
    create(facts / "sites/a/db/devices.db", "CREATE TABLE t(id INTEGER PRIMARY KEY,parent INTEGER);")
    failing = facts / "sites/b/db/devices.db"
    create(failing, broken)
    original = failing.read_bytes()
    with pytest.raises(ValueError, match=error):
        rebuild(facts, template, tmp_path / "out", expected_sites=2)
    assert not (tmp_path / "out").exists()
    assert not list(tmp_path.glob(".fact-rebuild-*"))
    assert failing.read_bytes() == original
