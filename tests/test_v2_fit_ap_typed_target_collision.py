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
from netconsole.repositories.v2_persistent_fit_ap_subjects import read_history_subjects


def test_typed_same_number_subject_persists_atomically_and_cold_reads_original_ac(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        ac = db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')").lastrowid
        other_ac = db.execute("INSERT INTO devices(name,kind) VALUES ('other AC','ac')").lastrowid
        address = db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (?,'PRIMARY','192.0.2.1')", (ac,)).lastrowid
        ap = db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (?,'AP')", (ac,)).lastrowid
    assert ac == ap == 1
    view = _ReadOnlySite(folder, 1, Event())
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
    payload = b'{"display wlan ap all":"synthetic AP row"}'
    locator = f"ac_fit_ap_resources/session-{admission.session_id}/1.raw"
    path = folder / "raw" / locator
    path.parent.mkdir(parents=True)
    metadata = {"kind": "ac-fit-ap-resources", "schema": 1, "task_id": admission.task_id,
                "session_id": admission.session_id, "observed_at_ns": 100, "size": len(payload),
                "raw_sha256": sha256(payload).hexdigest(), "capture": {"site_id": 1, "source_id": 1,
                "generation_id": 1, "ac_id": ac, "address_id": address, "role": "PRIMARY"},
                "fit_ap_subjects": [asdict(subject)]}

    def seal(value):
        receipt = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        path.write_bytes(payload)
        path.with_suffix(".receipt").write_bytes(receipt)
        return receipt

    def finish(receipt):
        finish_collection_task(view, admission, outcome="OBSERVED", fact_count=1, observed_at_ns=100,
                               raw_receipt_sha256=sha256(receipt).hexdigest(), raw_file_id="b" * 32,
                               receipt_file_id="c" * 32, raw_locator=locator)

    wrong = seal(metadata | {"fit_ap_subjects": [asdict(replace(subject, ac_id=other_ac))]})
    with pytest.raises(ValueError, match="original Raw receipt"):
        finish(wrong)
    assert read_collection_history_task(view, admission.task_id) is None
    with closing(view._open("history")) as db:
        assert db.execute("SELECT * FROM collection_fit_ap_subjects").fetchall() == []
    receipt = seal(metadata)
    finish(receipt)
    finish(receipt)
    original = read_collection_raw_evidence(view, admission.task_id)
    assert original[1:] == (payload, receipt)
    # Reassignment is fixture setup via SQL, not a Product business mutation.
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("UPDATE fit_ap_devices SET ac_id=? WHERE fit_ap_id=?", (other_ac, ap))
    cold = _ReadOnlySite(folder, 1, Event())
    assert read_history_subjects(cold, task_id=admission.task_id, session_id=admission.session_id) == (subject,)
    assert read_collection_raw_evidence(cold, admission.task_id) == original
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
        "print(json.dumps([asdict(s) for s in read_history_subjects(_ReadOnlySite(Path(sys.argv[1]),1,Event()),"
        "task_id=int(sys.argv[2]),session_id=int(sys.argv[3]))]))"
    )
    process = subprocess.run([sys.executable, "-B", "-c", code, str(folder), str(admission.task_id), str(admission.session_id)],
                             env=os.environ.copy(), capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout) == [asdict(subject)]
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
