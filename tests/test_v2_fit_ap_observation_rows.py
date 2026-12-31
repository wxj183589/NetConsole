"""Original command line locations remain distinct from presentation ordering."""

from hashlib import sha256
from contextlib import closing
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_fit_ap_observation_rows import original_inventory_rows
from netconsole.application.rail_transit.v2_persistent_ac_resources import _receipt
from netconsole.repositories.v2_persistent_fit_ap_subjects import verify_ac_subject_raw


OUTPUT = ("AP name APID State Model Serial ID\r\n"
          "Z-AP 2 R/M WA SN-Z\r\n"
          "A-AP 1 R/M WA SN-A\r\n")


def test_original_line_number_not_display_sort_and_writer_round_trip():
    payload = json.dumps({"display wlan ap all": OUTPUT}).encode()
    locations = original_inventory_rows(payload)
    assert list(locations) == [("INVENTORY", 2), ("INVENTORY", 3)]
    assert locations["INVENTORY", 2]["line_sha256"] == sha256(OUTPUT.splitlines()[1].encode()).hexdigest()
    subject = {"entity_kind": "FIT_AP", "fit_ap_id": 1, "ac_id": 1,
               "observation_kind": "INVENTORY", "observation_ordinal": 2}
    # The production receipt writer uses a dataclass capture, as it does for
    # ordinary AC receipts; do not mock the encoding or verifier.
    from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import IntegerAcResourceCapture
    capture = IntegerAcResourceCapture(1, 1, 1, 1, 1, "PRIMARY", "192.0.2.1")
    fields = {"task_id": 1, "fit_ap_subjects": [subject], "observation_locations": [
        {"observation_kind": "INVENTORY", "observation_ordinal": 2, **locations["INVENTORY", 2]},
    ]}
    receipt = _receipt(capture, 1, payload, 100, subject_fields=fields)
    item = SimpleNamespace(site_id=1, task_id=1, session_id=1, source_id=1, generation_id=1,
                           device_id=1, address_id=1, role="PRIMARY", observed_at_ns=100,
                           raw_locator="ac_fit_ap_resources/session-1/1.raw")
    rows = [(1, 1, "INVENTORY", 2, "FIT_AP", 1, 1)]
    verify_ac_subject_raw(item, payload, receipt, rows)
    changed = payload.replace(b"Z-AP", b"Y-AP")
    rebound = _receipt(capture, 1, changed, 100, subject_fields=fields)
    with pytest.raises(ValueError, match="row locations"):
        verify_ac_subject_raw(item, changed, rebound, rows)


def test_frozen_subjects_feed_production_receipt_and_reassignment_blocks_current(tmp_path):
    from netconsole.core.v2_collection_targets import FitApObservationSubject
    from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, bind_collection_fit_ap_subject
    from netconsole.repositories.v2_persistent_fit_ap_subjects import capture_subject_receipt_fields, subjects_allow_current

    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        db.execute("INSERT INTO devices(name,kind) VALUES ('other','ac')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.1')")
        db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (1,'AP')")
    view = _ReadOnlySite(folder, 1, Event())
    admission = admit_collection_task(view, operation="AC_FIT_AP_RESOURCES", session_id=None,
                                     source_id=1, generation_id=1, device_id=1, address_id=1, role="PRIMARY")
    subject = FitApObservationSubject(1, 1, "INVENTORY", 2)
    bind_collection_fit_ap_subject(view, admission, subject)
    payload = json.dumps({"display wlan ap all": OUTPUT}).encode()
    fields = capture_subject_receipt_fields(view, admission, payload)
    assert fields["task_id"] == admission.task_id
    assert fields["fit_ap_subjects"][0]["fit_ap_id"] == admission.device_id == 1
    assert fields["observation_locations"][0]["line_number"] == 2
    with closing(view._open("tasks")) as db:
        assert subjects_allow_current(db, view, admission)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("UPDATE fit_ap_devices SET ac_id=2 WHERE fit_ap_id=1")
    with closing(view._open("tasks")) as db:
        assert not subjects_allow_current(db, view, admission)
    with pytest.raises(ValueError, match="another AC"):
        capture_subject_receipt_fields(view, admission, payload)
