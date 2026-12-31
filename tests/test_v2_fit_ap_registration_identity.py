"""Application-only identity/freshness proof; no writer, allocation or new DDL."""

from dataclasses import replace
from contextlib import closing
from hashlib import sha256
import json
import sqlite3
from threading import Event

import pytest

from netconsole.application.rail_transit.v2_fit_ap_registration_evidence import (
    registration_observation, verify_fit_ap_registration_identity,
)
from netconsole.repositories.v2_fit_ap_static_registration import register_verified_fit_ap
from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
from netconsole.repositories.v2_persistent_fit_ap_subjects import VerifiedAcInventoryRow
from netconsole.repositories.v2_persistent_fit_ap_subjects import read_verified_ac_inventory_row
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, PersistentCatalogSidecarsPresent
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)


def fixture_evidence(*, serial="SN-01", mac="0011-2233-4455", extra_inventory="", extra_address=""):
    line = f"AP-01 1 R/M WA {serial} default 1:00:00"
    text = "AP name APID State Model Serial ID Group name Online time\n" + line + "\n" + extra_inventory
    payload = json.dumps({"display wlan ap all": text,
                          "display wlan ap all address": f"AP-01 192.0.2.41 {mac}\n" + extra_address}).encode()
    evidence = VerifiedAcInventoryRow(1, 7, 8, 2, 3, 1, 1, "PRIMARY", "INVENTORY", 2, 100,
                                     "a" * 64, sha256(payload).hexdigest(), sha256(text.encode()).hexdigest(),
                                     sha256(line.encode()).hexdigest(), line)
    return evidence, payload


def test_registration_identity_keeps_original_evidence_without_ap_allocation():
    evidence, payload = fixture_evidence(extra_address="Other AP 192.0.2.41 0011-2233-4466\n")
    result = verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1, current=evidence)
    assert (result.apid, result.name, result.mac, result.serial) == (1, "AP-01", "001122334455", "sn-01")
    assert result.observation is evidence and not hasattr(result, "fit_ap_id")
    assert verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1, current=evidence) == result


@pytest.mark.parametrize("field,value", [("task_id", 9), ("session_id", 9), ("ac_id", 2),
                                         ("source_id", 9), ("generation_id", 9), ("receipt_sha256", "b" * 64),
                                         ("observed_at_ns", 101), ("observation_ordinal", 3)])
def test_registration_identity_rejects_stale_server_observation(field, value):
    evidence, payload = fixture_evidence()
    with pytest.raises(ValueError, match="stale"):
        verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1,
                                            current=replace(evidence, **{field: value}))


@pytest.mark.parametrize("fields", [
    {"serial": "-"}, {"mac": "-"}, {"mac": "0100-5e00-0001"},
    {"extra_inventory": "Other AP 2 R/M WA SN-01 default 1:00:00\n"},
    {"extra_inventory": "AP-01 2 R/M WA SN-02 default 1:00:00\n"},
    {"extra_address": "AP-01 192.0.2.42 0011-2233-4466\n"},
    {"extra_address": "Other AP 192.0.2.42 0011-2233-4455\n"},
])
def test_registration_identity_missing_or_ambiguous_never_invents_ap(fields):
    evidence, payload = fixture_evidence(**fields)
    with pytest.raises(ValueError):
        verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1, current=evidence)


def test_registration_identity_rejects_changed_original_body_and_wrong_ac():
    evidence, payload = fixture_evidence()
    with pytest.raises(ValueError, match="body differs"):
        verify_fit_ap_registration_identity(evidence, payload.replace(b"SN-01", b"SN-02"),
                                            site_id=1, ac_id=1, current=evidence)
    with pytest.raises(ValueError, match="another scope"):
        verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=2, current=evidence)


def test_registration_identity_composes_with_owned_static_transaction(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    evidence, payload = fixture_evidence()
    identity = verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1, current=evidence)
    observation = registration_observation(identity)
    checks = []

    def verify_original(candidate, require_fresh):
        checks.append(require_fresh)
        # This isolated composition supplies server-held evidence. Production
        # must obtain it from B's original-row verifier under the v4 writer.
        verified = verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1, current=evidence)
        assert candidate == registration_observation(verified)
        return registration_observation(verified)

    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        result = register_verified_fit_ap(db, observation, verify_observation=verify_original)
        assert result.fit_ap_id == result.ac_id == 1
        assert register_verified_fit_ap(db, observation, verify_observation=verify_original) == result
        assert checks == [True, False]
        assert db.execute("SELECT device_id,kind FROM devices").fetchall() == [(1, "ac")]
        assert db.execute("SELECT * FROM management_addresses").fetchall() == []
        for changed in (replace(observation, receipt_sha256="b" * 64),
                        replace(observation, raw_sha256="b" * 64)):
            with pytest.raises(ValueError, match="different evidence"):
                register_verified_fit_ap(db, changed, verify_observation=verify_original)
        assert db.execute("SELECT count(*) FROM fit_ap_devices").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM fit_ap_registration_observations").fetchone() == (1,)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db:
        assert db.execute("SELECT fit_ap_id,ac_id,name FROM fit_ap_devices").fetchall() == [(1, 1, "AP-01")]


def test_v4_original_raw_to_identity_to_static_staging_and_cold_replay(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC one','ac'),('AC two','ac')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.1')")
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    admission = admit_collection_task(view, operation="AC_FIT_AP_RESOURCES", session_id=None,
                                     source_id=2, generation_id=3, device_id=1, address_id=1, role="PRIMARY")
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    _, payload = fixture_evidence()
    raw = folder / "raw" / "ac_fit_ap_resources" / f"session-{admission.session_id}" / "1.raw"
    raw.parent.mkdir(parents=True)
    receipt = json.dumps({"kind": "ac-fit-ap-resources", "schema": 1, "session_id": admission.session_id,
                          "observed_at_ns": 100, "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
                          "capture": {"site_id": 1, "source_id": 2, "generation_id": 3,
                                      "ac_id": 1, "address_id": 1, "role": "PRIMARY"}}).encode()
    raw.write_bytes(payload)
    raw.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(view, admission, outcome="OBSERVED", fact_count=1, observed_at_ns=100,
                           raw_locator=raw.relative_to(folder / "raw").as_posix(),
                           raw_receipt_sha256=sha256(receipt).hexdigest(), raw_file_id="b" * 32, receipt_file_id="c" * 32)
    selection = dict(task_id=admission.task_id, session_id=admission.session_id,
                     receipt_sha256=sha256(receipt).hexdigest(), ac_id=1,
                     observation_kind="INVENTORY", observation_ordinal=2)

    def verified(current_view):
        original = read_verified_ac_inventory_row(current_view, **selection)
        return registration_observation(verify_fit_ap_registration_identity(
            original, raw.read_bytes(), site_id=1, ac_id=1, current=original))

    observation = verified(view)
    for change in ({"ac_id": 2}, {"session_id": admission.session_id + 1}, {"receipt_sha256": "e" * 64}):
        with pytest.raises((ValueError, PermissionError, LookupError)):
            read_verified_ac_inventory_row(view, **(selection | change))
    unchanged = {path: path.read_bytes() for path in folder.glob("*.sqlite3") if path.name != "static.sqlite3"}
    verification_calls = []
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")

        def verify_again(candidate, require_fresh):
            verification_calls.append(require_fresh)
            assert candidate == verified(view)
            return verified(view)

        result = register_verified_fit_ap(db, observation, verify_observation=verify_again)
        assert result.fit_ap_id == result.ac_id == 1
        staged = {table: db.execute(f"SELECT * FROM {table}").fetchall() for table in (
            "fit_ap_devices", "fit_ap_registration_identities", "fit_ap_registration_observations")}
        # A second invocation within this still-writing transaction must not
        # bypass the closed-database guard or damage the first staged result.
        assert (folder / "static.sqlite3-journal").is_file()
        with pytest.raises(PersistentCatalogSidecarsPresent):
            register_verified_fit_ap(db, observation, verify_observation=verify_again)
        assert db.in_transaction
        assert all(db.execute(f"SELECT * FROM {table}").fetchall() == rows for table, rows in staged.items())
        with pytest.raises(ValueError, match="different evidence"):
            register_verified_fit_ap(db, replace(observation, raw_sha256="e" * 64), verify_observation=verify_again)
    cold = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    assert verified(cold) == observation
    # A later request starts a separate transaction and rereads original
    # Tasks/History/Raw evidence. This isolated commit is NOT native publication.
    static_before_replay = (folder / "static.sqlite3").read_bytes()
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")

        def verify_cold(candidate, require_fresh):
            verification_calls.append(require_fresh)
            assert not require_fresh
            return verified(cold)

        assert register_verified_fit_ap(db, observation, verify_observation=verify_cold) == result
        assert db.execute("SELECT count(*) FROM fit_ap_devices").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM fit_ap_registration_observations").fetchone() == (1,)
    assert verification_calls == [True, False, False]
    assert (folder / "static.sqlite3").read_bytes() == static_before_replay
    raw.write_bytes(payload.replace(b"SN-01", b"SN-02"))
    try:
        with pytest.raises((ValueError, PermissionError)):
            verified(cold)
    finally:
        raw.write_bytes(payload)
    assert all(path.read_bytes() == body for path, body in unchanged.items())
    assert raw.read_bytes() == payload and raw.with_suffix(".receipt").read_bytes() == receipt
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db:
        assert db.execute("SELECT fit_ap_id,ac_id FROM fit_ap_devices").fetchall() == [(1, 1)]
        assert db.execute("SELECT count(*) FROM fit_ap_registration_observations").fetchone() == (1,)
