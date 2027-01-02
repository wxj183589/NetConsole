"""Validate the new Static boundary on freshly initialized isolated four-store sites."""
from contextlib import closing
from io import StringIO
import json
import sqlite3

import pytest

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _verify_built_site
from netconsole.backend.v2_product_first_run import serve_first_run
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_STATIC_VERSION, read_fit_ap_static_assignment
from netconsole.repositories.v2_integer_foundation import (
    IntegerSite, export_fit_ap_split_test_snapshot, initialize_fit_ap_split_test_site,
    initialize_integer_site, verify_fit_ap_split_test_site,
)


def _connect(folder):
    db = sqlite3.connect((folder / "static.sqlite3").as_uri() + "?mode=rw", uri=True)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def test_fit_ap_split_initializes_independent_same_number_entities(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    for domain in ("static", "dynamic", "tasks", "history"):
        path = folder / f"{domain}.sqlite3"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            site, actual_domain, version = db.execute("SELECT * FROM site_meta").fetchone()
            assert (site, actual_domain) == (1, domain)
            assert version == FIT_AP_SPLIT_STATIC_VERSION
    with pytest.raises(ValueError, match="domain or schema mismatch"):
        IntegerSite(tmp_path, 1).verify_ready()
    with closing(_connect(folder)) as db, db:
        ac = db.execute("INSERT INTO devices(name,kind) VALUES ('controller','ac')").lastrowid
        ap = db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (?,'access point')", (ac,)).lastrowid
        assert ac == ap == 1
        assert read_fit_ap_static_assignment(db, fit_ap_id=ap, ac_id=ac) == (ap, ac, "access point", False)
        assert read_fit_ap_static_assignment(db, fit_ap_id=ap, ac_id=ac + 1) is None
        assert db.execute("SELECT device_id, kind FROM devices").fetchall() == [(ac, "ac")]
        assert db.execute("SELECT fit_ap_id, ac_id FROM fit_ap_devices").fetchall() == [(ap, ac)]
        assert db.execute("SELECT name FROM sqlite_schema WHERE name='fit_ap_ac'").fetchone() is None
        assert not {"address_id", "address", "ip"} & {row[1] for row in db.execute("PRAGMA table_info(fit_ap_devices)")}
        db.execute("INSERT INTO fit_ap_radios VALUES (?,1)", (ap,))
        db.execute("INSERT INTO fit_ap_wlans VALUES (?,1)", (ap,))
        switch = db.execute("INSERT INTO devices(name,kind) VALUES ('switch','switch')").lastrowid
        for sql, params in (
            ("INSERT INTO devices(name,kind) VALUES ('not a device','fit_ap')", ()),
            ("INSERT INTO fit_ap_devices(ac_id,name) VALUES (?,'wrong AC kind')", (switch,)),
            ("INSERT INTO fit_ap_devices(ac_id,ac_kind,name,retired) VALUES (?,'switch','wrong discriminator',1)", (switch,)),
            ("INSERT INTO fit_ap_devices(ac_id,name,retired) VALUES (?,'wrong AC kind',1)", (switch,)),
            ("UPDATE devices SET kind='switch' WHERE device_id=?", (ac,)),
            ("INSERT INTO fit_ap_radios VALUES (?,1)", (switch,)),
            ("INSERT INTO fit_ap_wlans VALUES (?,1)", (switch,)),
            ("DELETE FROM fit_ap_devices WHERE fit_ap_id=?", (ap,)),
            ("UPDATE fit_ap_devices SET fit_ap_id=99 WHERE fit_ap_id=?", (ap,)),
            ("UPDATE devices SET retired=1 WHERE device_id=?", (ac,)),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql, params)
        # Ordinary addressing at the same numeric ID belongs to the AC only.
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (?,'PRIMARY','192.0.2.10')", (ac,))
        db.execute("UPDATE fit_ap_devices SET retired=1 WHERE fit_ap_id=?", (ap,))
        assert db.execute("SELECT retired FROM devices WHERE device_id=?", (ac,)).fetchone() == (0,)
        db.execute("UPDATE devices SET retired=1 WHERE device_id=?", (ac,))
        assert db.execute("SELECT retired FROM fit_ap_devices WHERE fit_ap_id=?", (ap,)).fetchone() == (1,)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE fit_ap_devices SET retired=0 WHERE fit_ap_id=?", (ap,))
        db.execute("UPDATE devices SET retired=0 WHERE device_id=?", (ac,))
        assert db.execute("SELECT retired FROM fit_ap_devices WHERE fit_ap_id=?", (ap,)).fetchone() == (1,)
    with closing(_connect(folder)) as db:
        assert db.execute("SELECT fit_ap_id,radio_id FROM fit_ap_radios").fetchall() == [(1, 1)]
        assert db.execute("SELECT fit_ap_id,wlan_id FROM fit_ap_wlans").fetchall() == [(1, 1)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_fit_ap_split_initializer_never_adopts_an_existing_site(tmp_path):
    folder = tmp_path / "1"
    folder.mkdir()
    marker = folder / "existing"
    marker.write_bytes(b"preserve")
    with pytest.raises(FileExistsError):
        initialize_fit_ap_split_test_site(tmp_path, 1)
    assert list(folder.iterdir()) == [marker]
    assert marker.read_bytes() == b"preserve"


def test_fit_ap_split_rejects_nonempty_root_and_legacy_publication(tmp_path):
    root = tmp_path / "NetConsoleData-v2"
    root.mkdir()
    folder = initialize_fit_ap_split_test_site(root, 1)
    original = {path: path.read_bytes() for path in folder.glob("*.sqlite3")}
    with pytest.raises(FileExistsError, match="empty isolated TEST root"):
        initialize_fit_ap_split_test_site(root, 2)
    with pytest.raises(ValueError, match="foundation verification"):
        _verify_built_site(folder, 1)
    # The actual first-run command must stop before opening or pinning an
    # already existing candidate root, not publish a version-3 receipt for it.
    operator = tmp_path / "NetConsole-V2-Operator"
    output = StringIO()
    command = {"command": "preview-first-empty", "data_parent": str(tmp_path), "display_name": "Synthetic"}
    assert serve_first_run(StringIO(json.dumps(command) + "\n"), output, operator=operator) == 1
    assert json.loads(output.getvalue()) == {"event": "failed"}
    assert not operator.exists()
    assert list(root.iterdir()) == [folder]
    assert not (root / ".netconsole-v2-persistent").exists()
    assert all(path.read_bytes() == data for path, data in original.items())


@pytest.mark.parametrize("old_domain", ["static", "dynamic", "tasks", "history", "all"])
def test_split_site_foundation_rejects_old_or_mixed_store_versions(tmp_path, old_domain):
    if old_domain == "all":
        folder = initialize_integer_site(tmp_path, 1).directory
    else:
        folder = initialize_fit_ap_split_test_site(tmp_path, 1)
        verify_fit_ap_split_test_site(tmp_path, 1)
        with closing(sqlite3.connect(folder / f"{old_domain}.sqlite3")) as db, db:
            db.execute("UPDATE site_meta SET version=3")
    original = {path: path.read_bytes() for path in folder.glob("*.sqlite3")}
    with pytest.raises(ValueError, match="foundation verification"):
        verify_fit_ap_split_test_site(tmp_path, 1)
    assert all(path.read_bytes() == data for path, data in original.items())
    assert not (tmp_path / ".netconsole-v2-persistent").exists()


def test_split_static_snapshot_round_trip_and_preflight_rejection(tmp_path):
    original, restored, invalid = (tmp_path / name for name in ("original", "restored", "invalid"))
    for root in (original, restored, invalid):
        root.mkdir()
    folder = initialize_fit_ap_split_test_site(original, 1)
    with closing(_connect(folder)) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (1,'AP')")
        db.execute("INSERT INTO fit_ap_radios VALUES (1,1)")
        db.execute("INSERT INTO fit_ap_wlans VALUES (1,2)")
    snapshot = export_fit_ap_split_test_snapshot(original, 1)
    initialize_fit_ap_split_test_site(restored, 1, static_snapshot=snapshot)
    assert export_fit_ap_split_test_snapshot(restored, 1) == snapshot
    for malformed in (snapshot + b"\n", snapshot.replace(b'"site_schema":4', b'"site_schema":3'),
                      snapshot.replace(b'[1,1,"ac","AP",0]', b'[1,2,"ac","AP",0]')):
        assert malformed != snapshot
        with pytest.raises((ValueError, sqlite3.IntegrityError)):
            initialize_fit_ap_split_test_site(invalid, 1, static_snapshot=malformed)
        assert not list(invalid.iterdir())


@pytest.mark.parametrize("domain", ["tasks", "history"])
def test_fit_ap_subject_binds_exact_task_session_and_retains_original_ac(tmp_path, domain):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    uri = (folder / f"{domain}.sqlite3").as_uri() + "?mode=rw"
    receipt = "a" * 64
    suffix = (receipt,) if domain == "history" else ()
    with closing(sqlite3.connect(uri, uri=True)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        columns = db.execute("PRAGMA table_info(collection_fit_ap_subjects)").fetchall()
        assert len(columns) == 7 + len(suffix)
        for task, session in ((1, 11), (2, 22)):
            if domain == "tasks":
                db.execute("INSERT INTO tasks(task_id,state) VALUES (?,'ADMITTED')", (task,))
                db.execute("INSERT INTO sessions(session_id,task_id) VALUES (?,?)", (session, task))
                db.execute("""INSERT INTO collection_admissions
                    (task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns)
                    VALUES (?,?,'AC_FIT_AP_RESOURCES',1,1,7,1,'PRIMARY',1)""", (task, session))
            else:
                db.execute("""INSERT INTO collection_history_index
                    (task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                     observed_at_ns,outcome,raw_receipt_sha256)
                    VALUES (?,?,1,'AC_FIT_AP_RESOURCES',1,1,7,1,'PRIMARY',1,?,?)""",
                           (task, session, "OBSERVED" if task == 1 else "FAILED", receipt if task == 1 else None))

        insert = "INSERT INTO collection_fit_ap_subjects VALUES (" + ",".join("?" for _ in columns) + ")"
        db.execute(insert, (1, 11, "inventory", 1, "FIT_AP", 7, 7) + suffix)
        db.execute(insert, (1, 11, "inventory", 2, "FIT_AP", 8, 7) + suffix)
        for wrong in (
            (1, 22, "inventory", 3, "FIT_AP", 7, 7),
            (1, 11, "inventory", 3, "DEVICE", 7, 7),
            (1, 11, "inventory", 3, "FIT_AP", 0, 7),
            (1, 11, "inventory", 1, "FIT_AP", 8, 7),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(insert, wrong + suffix)
        if domain == "tasks":
            # Independent references allow this legacy admission to exist,
            # but the subject must also match the true Sessions pairing.
            db.execute("INSERT INTO tasks(task_id,state) VALUES (3,'ADMITTED')")
            db.execute("INSERT INTO sessions(session_id,task_id) VALUES (33,2)")
            db.execute("""INSERT INTO collection_admissions
                (task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns)
                VALUES (3,33,'AC_FIT_AP_RESOURCES',1,1,7,1,'PRIMARY',1)""")
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(insert, (3, 33, "inventory", 1, "FIT_AP", 7, 7))
        else:
            assert columns[-1][1:5] == ("raw_receipt_sha256", "TEXT", 1, None)
            for task, session, bad_receipt in ((1, 11, None), (1, 11, "g" * 64), (1, 11, "b" * 64), (2, 22, receipt)):
                with pytest.raises(sqlite3.IntegrityError):
                    db.execute(insert, (task, session, "inventory", 3, "FIT_AP", 7, 7, bad_receipt))
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("UPDATE collection_fit_ap_subjects SET raw_receipt_sha256=? WHERE task_id=1", ("b" * 64,))
            assert db.execute("SELECT outcome,raw_receipt_sha256 FROM collection_history_index WHERE task_id=2").fetchone() == (
                "FAILED", None,
            )
    # The original AC is not inferred from the currently assigned AC on read.
    with closing(_connect(folder)) as db, db:
        db.executemany("INSERT INTO devices(device_id,name,kind) VALUES (?,'controller','ac')", [(7,), (9,)])
        db.execute("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES (7,7,'access point')")
        db.execute("UPDATE fit_ap_devices SET ac_id=9 WHERE fit_ap_id=7")
    with closing(sqlite3.connect(uri, uri=True)) as db:
        assert db.execute("SELECT entity_kind,fit_ap_id,ac_id FROM collection_fit_ap_subjects ORDER BY observation_ordinal").fetchall() == [
            ("FIT_AP", 7, 7), ("FIT_AP", 8, 7),
        ]
        if domain == "history":
            assert db.execute("SELECT DISTINCT raw_receipt_sha256 FROM collection_fit_ap_subjects").fetchall() == [(receipt,)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
