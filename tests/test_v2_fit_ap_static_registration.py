"""Static registration atomicity; original evidence and native publication are external gates."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from netconsole.repositories.v2_fit_ap_static_registration import FitApRegistrationObservation, register_verified_fit_ap
from netconsole.repositories.v2_integer_foundation import export_fit_ap_split_test_snapshot, initialize_fit_ap_split_test_site


def _database(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    return (folder / "static.sqlite3").as_uri() + "?mode=rw"


def _connect(uri):
    db = sqlite3.connect(uri, uri=True)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def _observation():
    return FitApRegistrationObservation(
        1, 2, 3, 4, 5, 1, "inventory", 1, 100, "a" * 64, "b" * 64, "c" * 64, "d" * 64,
        "fixture AP", "h3c", "synthetic-serial", "024200000001",
    )


def test_split_registration_replays_frozen_result_and_never_crosses_ac(tmp_path):
    uri = _database(tmp_path)
    obs = _observation()
    checks = []

    def verify(row, require_fresh):
        checks.append(require_fresh)
        return row

    with closing(_connect(uri)) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC 1','ac'),('AC 2','ac'),('other','switch')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.1')")
        original = register_verified_fit_ap(db, obs, verify_observation=verify)
        assert original.fit_ap_id == original.ac_id == 1
    with closing(_connect(uri)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        assert register_verified_fit_ap(db, obs, verify_observation=verify) == original
        assert checks == [True, False]
        for changed in (replace(obs, receipt_sha256="e" * 64), replace(obs, line_sha256="e" * 64),
                        replace(obs, name="other name")):
            with pytest.raises(ValueError, match="reused with different evidence"):
                register_verified_fit_ap(db, changed, verify_observation=verify)
        for changed in (replace(obs, task_id=8, ac_id=2), replace(obs, task_id=8, serial_number="collision")):
            with pytest.raises(ValueError, match="physical identity conflicts"):
                register_verified_fit_ap(db, changed, verify_observation=verify)
        with pytest.raises(PermissionError, match="active observed AC"):
            register_verified_fit_ap(db, replace(obs, task_id=8, ac_id=3), verify_observation=verify)
        db.execute("UPDATE fit_ap_devices SET ac_id=2 WHERE fit_ap_id=1")
        assert register_verified_fit_ap(db, obs, verify_observation=verify) == original
        assert db.execute("SELECT device_id, kind FROM devices ORDER BY device_id").fetchall() == [(1, "ac"), (2, "ac"), (3, "switch")]
        assert db.execute("SELECT device_id,address FROM management_addresses").fetchall() == [(1, "192.0.2.1")]
        assert db.execute("SELECT fit_ap_id,ac_id FROM fit_ap_registration_observations").fetchall() == [(1, 1)]
    snapshot = export_fit_ap_split_test_snapshot(tmp_path, 1)
    restored = tmp_path / "restored"
    restored.mkdir()
    initialize_fit_ap_split_test_site(restored, 1, static_snapshot=snapshot)
    assert export_fit_ap_split_test_snapshot(restored, 1) == snapshot


def test_split_registration_rejects_unverified_and_rolls_back_all_partial_rows(tmp_path):
    uri = _database(tmp_path)
    obs = _observation()
    with closing(_connect(uri)) as db, db:
        with pytest.raises(PermissionError, match="write transaction"):
            register_verified_fit_ap(db, obs, verify_observation=lambda row, _: row)
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        with pytest.raises(PermissionError, match="not verified"):
            register_verified_fit_ap(db, obs, verify_observation=lambda row, _: replace(row, ac_id=2))
        db.execute("""CREATE TEMP TRIGGER fail_observation BEFORE INSERT ON fit_ap_registration_observations
                    BEGIN SELECT RAISE(ABORT, 'fixture write failure'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="fixture write failure"):
            register_verified_fit_ap(db, obs, verify_observation=lambda row, _: row)
        for table in ("fit_ap_devices", "fit_ap_registration_identities", "fit_ap_registration_observations"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        db.execute("DROP TRIGGER fail_observation")
        assert register_verified_fit_ap(db, obs, verify_observation=lambda row, _: row).fit_ap_id == 1
        db.rollback()
        assert db.execute("SELECT count(*) FROM fit_ap_devices").fetchone() == (0,)
