"""Unregistered AC rows yield evidence only, never allocate an AP identity."""

from contextlib import closing
from hashlib import sha256
import json
import sqlite3
from threading import Event

import pytest

from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_subjects import read_verified_ac_inventory_row


def test_unregistered_original_row_is_read_only_evidence_and_changed_body_is_rejected(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.1')")
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    admission = admit_collection_task(view, operation="AC_FIT_AP_RESOURCES", session_id=None,
        source_id=1, generation_id=1, device_id=1, address_id=1, role="PRIMARY")
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    payload = json.dumps({"display wlan ap all": "AP-01 1 R/M WA SN-01"}).encode()
    path = folder / "raw" / "ac_fit_ap_resources" / f"session-{admission.session_id}" / "1.raw"
    path.parent.mkdir(parents=True)
    receipt = json.dumps({"kind": "ac-fit-ap-resources", "schema": 1, "session_id": admission.session_id,
        "observed_at_ns": 100, "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
        "capture": {"site_id": 1, "source_id": 1, "generation_id": 1, "ac_id": 1,
                    "address_id": 1, "role": "PRIMARY"}}).encode()
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(view, admission, outcome="OBSERVED", fact_count=1, observed_at_ns=100,
        raw_locator=path.relative_to(folder / "raw").as_posix(), raw_receipt_sha256=sha256(receipt).hexdigest(),
        raw_file_id="b" * 32, receipt_file_id="c" * 32)
    before = {p.name: p.read_bytes() for p in folder.glob("*.sqlite3")}
    selection = dict(task_id=admission.task_id, session_id=admission.session_id,
        receipt_sha256=sha256(receipt).hexdigest(), ac_id=1, observation_kind="INVENTORY", observation_ordinal=1)
    evidence = read_verified_ac_inventory_row(view, **selection)
    assert evidence.original_line == "AP-01 1 R/M WA SN-01" and not hasattr(evidence, "fit_ap_id")
    assert read_verified_ac_inventory_row(view, **selection) == evidence
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db:
        assert db.execute("SELECT * FROM fit_ap_devices").fetchall() == []
    assert {p.name: p.read_bytes() for p in folder.glob("*.sqlite3")} == before

    path.write_bytes(payload.replace(b"SN-01", b"SN-02"))
    with pytest.raises((ValueError, PermissionError)):
        read_verified_ac_inventory_row(view, **selection)
    path.write_bytes(payload)
    path.with_suffix(".receipt").unlink()
    with pytest.raises((ValueError, OSError)):
        read_verified_ac_inventory_row(view, **selection)
    assert {p.name: p.read_bytes() for p in folder.glob("*.sqlite3")} == before


@pytest.mark.parametrize("domain", ["static", "dynamic", "tasks", "history"])
def test_v4_collection_rejects_any_mixed_domain_before_admission(tmp_path, domain):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / f"{domain}.sqlite3")) as db, db:
        db.execute("UPDATE site_meta SET version=3")
    before = {p.name: p.read_bytes() for p in folder.glob("*.sqlite3")}
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    with pytest.raises(ValueError, match="identity mismatch"):
        admit_collection_task(view, operation="AC_FIT_AP_RESOURCES", session_id=None,
            source_id=1, generation_id=1, device_id=1, address_id=1, role="PRIMARY")
    assert {p.name: p.read_bytes() for p in folder.glob("*.sqlite3")} == before


def test_split_site_cannot_be_admitted_by_default_v3_lease(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    before = {p.name: p.read_bytes() for p in folder.glob("*.sqlite3")}
    with pytest.raises(ValueError, match="identity mismatch"):
        admit_collection_task(_ReadOnlySite(folder, 1, Event()), operation="AC_FIT_AP_RESOURCES", session_id=None,
            source_id=1, generation_id=1, device_id=1, address_id=1, role="PRIMARY")
    assert {p.name: p.read_bytes() for p in folder.glob("*.sqlite3")} == before
