"""B218 repository behavior on A192's actual fresh split-schema databases."""

from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import json
import sqlite3
import os
import subprocess
import sys
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_product_tasks_history import install_closed_task_summaries
from netconsole.core.v2_collection_targets import DeviceExecutionTarget, FitApObservationSubject, require_ac_observation_subject
from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, bind_collection_fit_ap_subject, finish_collection_task,
    read_collection_history_task, read_collection_raw_evidence, transition_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_subjects import (
    read_history_subjects, read_verified_ac_inventory_row, read_verified_fit_ap_history_rows,
)


def test_typed_same_number_subject_persists_atomically_and_cold_reads_original_ac(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        ac = db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')").lastrowid
        other_ac = db.execute("INSERT INTO devices(name,kind) VALUES ('other AC','ac')").lastrowid
        address = db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (?,'PRIMARY','192.0.2.1')", (ac,)).lastrowid
        ap = db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (?,'AP')", (ac,)).lastrowid
    assert ac == ap == 1
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    admission = admit_collection_task(view, operation="AC_FIT_AP_RESOURCES", session_id=None,
                                     source_id=1, generation_id=1, device_id=ac, address_id=address, role="PRIMARY")
    subject = FitApObservationSubject(ap, ac, "INVENTORY", 1)
    require_ac_observation_subject(DeviceExecutionTarget(ac, address, "PRIMARY"), subject)
    with pytest.raises(ValueError):
        FitApObservationSubject(ap, ac, "INVENTORY", 1, "DEVICE")
    with pytest.raises(ValueError, match="another execution AC"):
        bind_collection_fit_ap_subject(view, admission, replace(subject, ac_id=other_ac))
    with pytest.raises(ValueError, match="scope changed"):
        bind_collection_fit_ap_subject(view, replace(admission, session_id=999), subject)
    bind_collection_fit_ap_subject(view, admission, subject)
    bind_collection_fit_ap_subject(view, admission, subject)
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    payload = b'{"display wlan ap all":"AP-01 1 R/M WA SN-01"}'
    locator = f"ac_fit_ap_resources/session-{admission.session_id}/1.raw"
    path = folder / "raw" / locator
    path.parent.mkdir(parents=True)
    metadata = {"kind": "ac-fit-ap-resources", "schema": 1, "task_id": admission.task_id,
                "session_id": admission.session_id, "observed_at_ns": 100, "size": len(payload),
                "raw_sha256": sha256(payload).hexdigest(), "capture": {"site_id": 1, "source_id": 1,
                "generation_id": 1, "ac_id": ac, "address_id": address, "role": "PRIMARY"},
                "fit_ap_subjects": [asdict(subject)]}
    from netconsole.application.rail_transit.v2_fit_ap_observation_rows import original_inventory_rows

    metadata["observation_locations"] = [{"observation_kind": "INVENTORY", "observation_ordinal": 1,
                                          **original_inventory_rows(payload)["INVENTORY", 1]}]

    def seal(value):
        receipt = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        path.write_bytes(payload)
        path.with_suffix(".receipt").write_bytes(receipt)
        return receipt

    def finish(receipt):
        finish_collection_task(view, admission, outcome="OBSERVED", fact_count=1, observed_at_ns=100,
                               raw_receipt_sha256=sha256(receipt).hexdigest(), raw_file_id="b" * 32,
                               receipt_file_id="c" * 32, raw_locator=locator)

    for changed in (
        metadata | {"fit_ap_subjects": [asdict(replace(subject, ac_id=other_ac))]},
        metadata | {"capture": metadata["capture"] | {"ac_id": other_ac}},
        metadata | {"raw_sha256": "0" * 64},
        {key: value for key, value in metadata.items() if key != "observation_locations"},
        metadata | {"observation_locations": [metadata["observation_locations"][0] | {"line_sha256": "0" * 64}]},
    ):
        wrong = seal(changed)
        with pytest.raises(ValueError):
            finish(wrong)
        assert read_collection_history_task(view, admission.task_id) is None
    assert read_collection_history_task(view, admission.task_id) is None
    with closing(view._open("history")) as db:
        assert db.execute("SELECT * FROM collection_fit_ap_subjects").fetchall() == []
    receipt = seal(metadata)
    finish(receipt)
    finish(receipt)
    original = read_collection_raw_evidence(view, admission.task_id)
    assert original[1:] == (payload, receipt)
    selection = {"task_id": admission.task_id, "session_id": admission.session_id,
                 "receipt_sha256": sha256(receipt).hexdigest(), "ac_id": ac,
                 "observation_kind": "INVENTORY", "observation_ordinal": 1}
    evidence_row = read_verified_ac_inventory_row(view, **selection)
    assert evidence_row.original_line == "AP-01 1 R/M WA SN-01"
    assert evidence_row.ac_id == ap == 1
    assert not hasattr(evidence_row, "fit_ap_id")
    assert read_verified_ac_inventory_row(view, **selection) == evidence_row
    for wrong in ({"ac_id": other_ac}, {"session_id": 999}, {"observation_ordinal": 2},
                  {"receipt_sha256": "0" * 64}, {"observation_kind": "DISPLAY_SORTED"}):
        with pytest.raises((ValueError, LookupError, PermissionError)):
            read_verified_ac_inventory_row(view, **(selection | wrong))
    # Reassignment is fixture setup via SQL, not a Product business mutation.
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("UPDATE fit_ap_devices SET ac_id=? WHERE fit_ap_id=?", (other_ac, ap))
    cold = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    assert read_history_subjects(cold, task_id=admission.task_id, session_id=admission.session_id) == (subject,)

    assert read_collection_raw_evidence(cold, admission.task_id) == original
    assert read_verified_ac_inventory_row(cold, **selection) == evidence_row
    history_selection = {key: value for key, value in selection.items() if key != "observation_ordinal"} | {"fit_ap_id": ap}
    bound, = read_verified_fit_ap_history_rows(cold, **history_selection)
    assert (bound.site_id, bound.task_id, bound.session_id, bound.fit_ap_id, bound.ac_id,
            bound.raw_receipt_sha256, bound.original_line, bound.line_sha256) == (
        1, admission.task_id, admission.session_id, ap, ac, sha256(receipt).hexdigest(),
        evidence_row.original_line, evidence_row.line_sha256,
    )
    assert read_verified_fit_ap_history_rows(cold, **history_selection) == (bound,)
    assert read_verified_fit_ap_history_rows(cold, **history_selection, after_ordinal=1) == ()
    for wrong in ({"fit_ap_id": ap + 100}, {"ac_id": other_ac}, {"session_id": 999},
                  {"receipt_sha256": "0" * 64}, {"after_ordinal": 999}, {"limit": 101}):
        with pytest.raises((ValueError, LookupError, PermissionError)):
            read_verified_fit_ap_history_rows(cold, **(history_selection | wrong))
    # Re-signing altered command text cannot replace the original receipt that
    # Tasks and History already froze, or borrow its original AP binding.
    altered_payload = payload.replace(b"SN-01", b"SN-02")
    altered_metadata = metadata | {"raw_sha256": sha256(altered_payload).hexdigest()}
    altered_receipt = json.dumps(altered_metadata, sort_keys=True, separators=(",", ":")).encode()
    path.write_bytes(altered_payload)
    path.with_suffix(".receipt").write_bytes(altered_receipt)
    with pytest.raises((ValueError, PermissionError)):
        read_verified_fit_ap_history_rows(cold, **(history_selection | {
            "receipt_sha256": sha256(altered_receipt).hexdigest(),
        }))
    seal(metadata)
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token="a" * 32)
    install_closed_task_summaries(app, cold, "b" * 32)
    query = {"site_id": "1", "requested_launch_id": "b" * 32, "session_id": str(admission.session_id),
             "receipt_sha256": sha256(receipt).hexdigest(), "entity_kind": "FIT_AP", "fit_ap_id": str(ap), "ac_id": str(ac)}
    route = f"/api/v2/integer/tasks/history/{admission.task_id}/fit-ap-subjects"
    with TestClient(app) as client:
        assert client.get(route, params=query).status_code == 401
        response = client.get(route, params=query, headers={"x-netconsole-session": "a" * 32})
        assert response.status_code == 200, response.text
        assert response.json()["items"] == [asdict(subject)]
        for wrong in ({"entity_kind": "DEVICE"}, {"ac_id": str(other_ac)}, {"session_id": "999"}):
            assert client.get(route, params=query | wrong, headers={"x-netconsole-session": "a" * 32}).status_code == 409
    code = (
        "import sys,json;from pathlib import Path;from threading import Event;"
        "from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite;"
        "from netconsole.repositories.v2_persistent_fit_ap_subjects import read_history_subjects;"
        "from dataclasses import asdict;"
        "print(json.dumps([asdict(s) for s in read_history_subjects(_ReadOnlySite(Path(sys.argv[1]),1,Event(),site_schema=4),"
        "task_id=int(sys.argv[2]),session_id=int(sys.argv[3]))]))"
    )
    process = subprocess.run([sys.executable, "-B", "-c", code, str(folder), str(admission.task_id), str(admission.session_id)],
                             env=os.environ.copy(), capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout) == [asdict(subject)]
    history_code = (
        "import sys,json;from pathlib import Path;from threading import Event;from dataclasses import asdict;"
        "from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite;"
        "from netconsole.repositories.v2_persistent_fit_ap_subjects import read_verified_fit_ap_history_rows;"
        "print(json.dumps([asdict(s) for s in read_verified_fit_ap_history_rows("
        "_ReadOnlySite(Path(sys.argv[1]),1,Event(),site_schema=4),task_id=int(sys.argv[2]),"
        "session_id=int(sys.argv[3]),receipt_sha256=sys.argv[4],ac_id=1,fit_ap_id=1)]))"
    )
    history_process = subprocess.run(
        [sys.executable, "-B", "-c", history_code, str(folder), str(admission.task_id),
         str(admission.session_id), sha256(receipt).hexdigest()],
        env=os.environ.copy(), capture_output=True, text=True, encoding="utf-8", timeout=15,
    )
    assert history_process.returncode == 0, history_process.stderr
    assert json.loads(history_process.stdout) == [asdict(bound)]
    with pytest.raises(ValueError, match="task/session"):
        read_history_subjects(cold, task_id=admission.task_id, session_id=999)
    with closing(cold._open("history")) as db:
        assert db.execute("SELECT fit_ap_id,ac_id,raw_receipt_sha256 FROM collection_fit_ap_subjects").fetchall() == [
            (ap, ac, sha256(receipt).hexdigest()),
        ]
    with pytest.raises(ValueError):
        finish(seal(metadata | {"extra": "different receipt"}))
    seal(metadata)
    assert read_history_subjects(cold, task_id=admission.task_id, session_id=admission.session_id) == (subject,)


@pytest.mark.parametrize("outcome", ["CANCELLED", "FAILED"])
@pytest.mark.parametrize("started", [False, True], ids=["admitted", "running"])
def test_bound_subject_without_raw_can_terminalize_without_verified_history(tmp_path, outcome, started):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.1')")
        db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (1,'AP')")
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    admission = admit_collection_task(view, operation="AC_FIT_AP_RESOURCES", session_id=None,
                                     source_id=1, generation_id=1, device_id=1, address_id=1, role="PRIMARY")
    bind_collection_fit_ap_subject(view, admission, FitApObservationSubject(1, 1, "INVENTORY", 1))
    if started:
        transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    finish_collection_task(view, admission, outcome=outcome, error_code="BEFORE_RAW", observed_at_ns=100)
    finish_collection_task(view, admission, outcome=outcome, error_code="BEFORE_RAW", observed_at_ns=100)
    assert read_collection_history_task(view, admission.task_id).outcome == outcome
    with closing(view._open("history")) as db:
        assert db.execute("SELECT * FROM collection_fit_ap_subjects").fetchall() == []
    assert read_history_subjects(view, task_id=admission.task_id, session_id=admission.session_id) == ()


def test_subject_binding_and_reconciliation_reject_overflow_before_terminal(tmp_path, monkeypatch):
    from netconsole.repositories import v2_persistent_fit_ap_subjects as subjects

    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.1')")
        db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (1,'AP')")
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    admission = admit_collection_task(view, operation="AC_FIT_AP_RESOURCES", session_id=None,
                                     source_id=1, generation_id=1, device_id=1, address_id=1, role="PRIMARY")
    monkeypatch.setattr(subjects, "_MAX_SUBJECTS", 1)
    first = FitApObservationSubject(1, 1, "INVENTORY", 1)
    bind_collection_fit_ap_subject(view, admission, first)
    bind_collection_fit_ap_subject(view, admission, first)
    with pytest.raises(ValueError, match="exceed bound"):
        bind_collection_fit_ap_subject(view, admission, replace(first, observation_ordinal=2))
    # Fault injection into the isolated candidate store proves readers do not
    # rely solely on binding-time enforcement.
    with closing(sqlite3.connect(folder / "tasks.sqlite3")) as db, db:
        db.execute("INSERT INTO collection_fit_ap_subjects VALUES (?,?,?,?,?,?,?)",
                   (admission.task_id, admission.session_id, "INVENTORY", 2, "FIT_AP", 1, 1))
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    with pytest.raises(ValueError, match="exceed bound"):
        finish_collection_task(view, admission, outcome="CANCELLED", observed_at_ns=100)
    assert read_collection_history_task(view, admission.task_id) is None


@pytest.mark.parametrize("schema,receipt", [("", False), ("", True), ("history_db.", True)])
def test_every_subject_reconciliation_select_has_sql_limit(schema, receipt):
    from netconsole.repositories.v2_persistent_fit_ap_subjects import _bounded_rows

    class Probe:
        def execute(self, sql, args):
            assert "LIMIT 5001" in sql and args == (1,)
            return self

        def fetchall(self):
            return [()] * 5001

    with pytest.raises(ValueError, match="exceed bound"):
        _bounded_rows(Probe(), schema, 1, receipt=receipt)
