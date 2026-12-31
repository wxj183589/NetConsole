"""Validate the new Static boundary on freshly initialized isolated four-store sites."""
from contextlib import closing
import sqlite3

import pytest

from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_STATIC_VERSION
from netconsole.repositories.v2_integer_foundation import IntegerSite, initialize_fit_ap_split_test_site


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
            if domain == "static":
                assert version == FIT_AP_SPLIT_STATIC_VERSION
    with pytest.raises(ValueError, match="domain or schema mismatch"):
        IntegerSite(tmp_path, 1).verify_ready()
    with closing(_connect(folder)) as db, db:
        ac = db.execute("INSERT INTO devices(name,kind) VALUES ('controller','ac')").lastrowid
        ap = db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (?,'access point')", (ac,)).lastrowid
        assert ac == ap == 1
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
