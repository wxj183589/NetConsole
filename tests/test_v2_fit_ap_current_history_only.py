"""Atomic projection primitive preserves a newer Current for History-only results."""

from contextlib import closing
import sqlite3

from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
from netconsole.repositories.v2_persistent_fit_ap_resources import _write_snapshot


def test_history_only_observation_does_not_replace_valid_current(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "history.sqlite3")) as db, db:
        db.execute("ATTACH DATABASE ? AS dynamic_db", (str(folder / "dynamic.sqlite3"),))
        current = (1, 1, 1, 1, 200, "a" * 64, '[{"ap_name":"new"}]')
        _write_snapshot(db, "main", (1, 1, 1, *current), current)
        before = db.execute("SELECT * FROM dynamic_db.fit_ap_resource_current").fetchall()
        original = (1, 1, 1, 1, 100, "b" * 64, '[{"ap_name":"original"}]')
        _write_snapshot(db, "main", (2, 2, 1, *original), original, promote_current=False)
        _write_snapshot(db, "main", (2, 2, 1, *original), original, promote_current=False)
        assert db.execute("SELECT * FROM dynamic_db.fit_ap_resource_current").fetchall() == before
        assert db.execute("SELECT task_id,resources_json FROM fit_ap_resource_facts ORDER BY task_id").fetchall() == [
            (1, current[-1]), (2, original[-1]),
        ]
