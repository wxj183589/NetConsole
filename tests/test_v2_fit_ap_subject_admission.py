"""File-backed readonly characterization of the non-enabled FIT-AP admission helper.

The gate below is a synthetic RLock and the site is not native-pinned. These
cases exercise the real four-store candidate and the repository's committed
admission readback. They do not grant write authority or prove Raw ownership,
historical ownership, transaction fencing, or production readiness.
"""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import sqlite3
from threading import Event, RLock

import pytest

from netconsole.repositories.v2_fit_ap_subject_admission import require_live_fit_ap_subject
from netconsole.repositories.v2_integer_foundation import (
    initialize_fit_ap_split_test_site,
    verify_fit_ap_split_test_site,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission


def _snapshot(folder):
    return {path.name: (path.stat().st_size, sha256(path.read_bytes()).hexdigest())
            for path in folder.glob("*.sqlite3")}


@pytest.fixture
def scoped_site(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executemany("INSERT INTO devices(device_id,name,kind) VALUES(?,?,?)", [
            (7, "AC-7", "ac"), (9, "AC-9", "ac"), (11, "MR-11", "mr"),
        ])
        db.executemany("INSERT INTO management_addresses(address_id,device_id,role,address) VALUES(?,?,?,?)", [
            (20, 7, "PRIMARY", "192.0.2.7"), (21, 9, "PRIMARY", "192.0.2.9"),
            (22, 7, "BACKUP", "192.0.2.8"),
        ])
        db.executemany("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name,retired) VALUES(?,?,?,?)", [
            (7, 7, "AP-7", 0), (8, 9, "AP-8", 0), (10, 7, "AP-10", 1),
        ])

    admissions = {
        "primary": CollectionAdmission(1, 1, 2, "AC_FIT_AP_RESOURCES", 3, 4, 7, 20, "PRIMARY"),
        "wrong_address": CollectionAdmission(1, 2, 3, "AC_FIT_AP_RESOURCES", 3, 4, 7, 21, "PRIMARY"),
        "backup": CollectionAdmission(1, 3, 4, "AC_FIT_AP_RESOURCES", 3, 4, 7, 22, "BACKUP"),
        "missing_ac": CollectionAdmission(1, 4, 5, "AC_FIT_AP_RESOURCES", 3, 4, 404, 20, "PRIMARY"),
        "wrong_role": CollectionAdmission(1, 5, 6, "AC_FIT_AP_RESOURCES", 3, 4, 7, 22, "PRIMARY"),
        "stale_session": CollectionAdmission(1, 6, 7, "AC_FIT_AP_RESOURCES", 3, 4, 7, 20, "PRIMARY"),
    }
    with closing(sqlite3.connect(folder / "tasks.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        for name, item in admissions.items():
            db.execute("INSERT INTO tasks(task_id,state) VALUES(?,'ADMITTED')", (item.task_id,))
            # The stale-session row has a persisted admission but a mismatched
            # session generation. No invented lookup or mocked FK is used.
            session_generation = 99 if name == "stale_session" else item.generation_id
            db.execute("INSERT INTO sessions(session_id,task_id,source_id,generation_id) VALUES(?,?,?,?)",
                       (item.session_id, item.task_id, item.source_id, session_generation))
            db.execute(
                """INSERT INTO collection_admissions
                (task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns)
                VALUES(?,?,?,?,?,?,?,?,1)""",
                (item.task_id, item.session_id, item.operation, item.source_id, item.generation_id,
                 item.device_id, item.address_id, item.role),
            )
    verify_fit_ap_split_test_site(tmp_path, 1)
    site = _ReadOnlySite(folder, 1, Event(), _transaction_gate=RLock(), site_schema=4)
    return site, admissions


@pytest.mark.parametrize(("key", "ac_id", "ap_id", "overrides", "error"), [
    ("primary", 7, 7, {}, None),
    ("backup", 7, 7, {}, None),
    ("primary", 7, 8, {}, ValueError),
    ("primary", 7, 10, {}, ValueError),
    ("primary", 7, 11, {}, ValueError),
    ("primary", 7, 404, {}, ValueError),
    ("missing_ac", 404, 7, {}, ValueError),
    ("wrong_address", 7, 7, {}, ValueError),
    ("wrong_role", 7, 7, {}, ValueError),
    ("primary", 9, 7, {}, ValueError),
    ("primary", 7, 7, {"task_id": 2}, ValueError),
    ("primary", 7, 7, {"session_id": 3}, ValueError),
    ("primary", 7, 7, {"site_id": 2}, ValueError),
    ("primary", 7, 7, {"source_id": 99}, ValueError),
    ("primary", 7, 7, {"generation_id": 99}, ValueError),
    ("primary", 7, 7, {"operation": "AC_MESH_LINK"}, ValueError),
    ("primary", 7, 7, {"address_id": 22}, ValueError),
    ("stale_session", 7, 7, {}, ValueError),
    ("primary", 7, True, {}, ValueError),
], ids=[
    "same-number", "valid-backup", "foreign-ac", "retired-ap", "ordinary-only-id",
    "unknown-ap", "unknown-ac", "foreign-endpoint", "wrong-role", "wrong-executing-ac",
    "wrong-task", "wrong-session", "wrong-site", "wrong-source", "wrong-generation", "wrong-operation",
    "wrong-stored-address", "stale-session-row", "bool-is-not-an-id",
])
def test_admission_filebacked_current_scope(scoped_site, key, ac_id, ap_id, overrides, error):
    site, admissions = scoped_site
    before = _snapshot(site.directory)
    admission = replace(admissions[key], **overrides)
    with site.transaction_guard(), closing(site._open("tasks")) as tasks:
        assert tasks.execute("PRAGMA query_only").fetchone() == (1,)
        tasks.execute("BEGIN")
        changes = tasks.total_changes
        if error is None:
            assert require_live_fit_ap_subject(site, tasks, admission, ac_id=ac_id, fit_ap_id=ap_id) is None
        else:
            with pytest.raises(error):
                require_live_fit_ap_subject(site, tasks, admission, ac_id=ac_id, fit_ap_id=ap_id)
        assert tasks.total_changes == changes
        assert tasks.execute("SELECT count(*) FROM collection_fit_ap_subjects").fetchone() == (0,)
        tasks.rollback()
    with closing(site._open("history")) as history:
        assert history.execute("SELECT count(*) FROM collection_fit_ap_subjects").fetchone() == (0,)
    assert _snapshot(site.directory) == before


@pytest.mark.parametrize("missing", ["transaction", "shared-gate", "active", "v4", "tasks-domain"], ids=str)
def test_admission_rejects_missing_declared_scope(scoped_site, missing):
    site, admissions = scoped_site
    before = _snapshot(site.directory)
    with closing(site._open("history" if missing == "tasks-domain" else "tasks")) as tasks:
        if missing != "transaction":
            tasks.execute("BEGIN")
        if missing == "active":
            site.closed.set()
        elif missing == "shared-gate":
            site = replace(site, _transaction_gate=None)
        elif missing == "v4":
            site = replace(site, site_schema=3)
        with pytest.raises(PermissionError):
            require_live_fit_ap_subject(site, tasks, admissions["primary"], ac_id=7, fit_ap_id=7)
        assert tasks.total_changes == 0
        tasks.rollback()
    assert _snapshot(site.directory) == before


def test_reassigned_ap_does_not_authorize_stale_ac_new_admission(scoped_site):
    site, admissions = scoped_site
    # Reassign only an isolated synthetic Static fixture before opening the
    # admission. This is not a historical replay or a concurrency test.
    with closing(sqlite3.connect(site.directory / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("UPDATE fit_ap_devices SET ac_id=9 WHERE fit_ap_id=7")
    before = _snapshot(site.directory)
    with site.transaction_guard(), closing(site._open("tasks")) as tasks:
        tasks.execute("BEGIN")
        with pytest.raises(ValueError, match="ownership or original AC endpoint changed"):
            require_live_fit_ap_subject(site, tasks, admissions["primary"], ac_id=7, fit_ap_id=7)
        assert tasks.total_changes == 0
        tasks.rollback()
    assert _snapshot(site.directory) == before
