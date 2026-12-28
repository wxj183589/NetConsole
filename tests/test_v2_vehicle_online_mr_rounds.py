from contextlib import closing, contextmanager
from sqlite3 import connect
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_vehicle_history import install_persistent_vehicle_history_route
from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID
from netconsole.repositories.v2_integer_foundation import _build_integer_site, _create_vehicle_assignment_schema
from netconsole.repositories.v2_online_mr_sessions import (
    admit_online_mr_round,
    confirm_online_mr_round,
    create_online_mr_session,
    finish_online_mr_session,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import finish_collection_task, transition_collection_task
from netconsole.repositories.v2_vehicle_online_mr_rounds import read_vehicle_online_mr_rounds


@pytest.fixture
def site(tmp_path):
    folder = tmp_path / "12"
    folder.mkdir()
    _build_integer_site(folder, 12)
    return _ReadOnlySite(folder, 12, Event())


def _session(site, *, launch_id="a" * 32):
    return create_online_mr_session(
        site, launch_id=launch_id, device_id=21, address_id=23, role="PRIMARY",
        address="192.0.2.2", period_seconds=30,
    )


def _round(site, session, *, source_id=5, generation_id=6, outcome, receipt=None):
    admission = admit_online_mr_round(
        site, session, launch_id=session.launch_id, source_id=source_id, generation_id=generation_id,
    )
    if receipt is not None:
        transition_collection_task(site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    finish_collection_task(
        site, admission, outcome=outcome,
        fact_count=1 if outcome == "OBSERVED" else None,
        raw_receipt_sha256=receipt,
        raw_file_id="a" * 32 if receipt else None, receipt_file_id="b" * 32 if receipt else None,
        raw_locator=f"mr_mesh_link/session-{admission.session_id}/1.raw" if receipt else None,
    )
    confirm_online_mr_round(
        site, session, launch_id=session.launch_id, task_id=admission.task_id,
        session_id=admission.session_id, outcome=outcome,
        fact_count=1 if outcome == "OBSERVED" else None, raw_receipt_sha256=receipt,
    )
    return admission


def test_online_mr_vehicle_rounds_include_raw_only_failure_and_interrupted_evidence(site):
    receipt = "a" * 64
    running = _session(site, launch_id="b" * 32)
    observed = _round(site, running, outcome="OBSERVED", receipt=receipt)
    raw_only = _round(site, running, outcome="RAW_ONLY", receipt="b" * 64)
    failed = _round(site, running, outcome="FAILED")

    page, more = read_vehicle_online_mr_rounds(
        site, launch_id="c" * 32, device_id=21, address_id=23, role="PRIMARY",
        source_id=5, generation_id=6, start_ns=1, before_ns=SQLITE_MAX_ID,
        after=None, limit=32,
    )

    assert not more
    assert [(row.task_id, row.outcome, row.raw_receipt_sha256, row.session_state) for row in page] == [
        (observed.task_id, "OBSERVED", receipt, "INTERRUPTED"),
        (raw_only.task_id, "RAW_ONLY", "b" * 64, "INTERRUPTED"),
        (failed.task_id, "FAILED", None, "INTERRUPTED"),
    ]


def test_online_mr_vehicle_rounds_preserve_unconfirmed_as_unknown_and_page_exactly(site):
    session = _session(site)
    first = _round(site, session, outcome="FAILED")
    pending = admit_online_mr_round(site, session, launch_id=session.launch_id, source_id=5, generation_id=6)
    for admission in (first, pending):
        assert admission.operation == "MR_MESH_LINK"

    page, more = read_vehicle_online_mr_rounds(
        site, launch_id=session.launch_id, device_id=21, address_id=23, role="PRIMARY",
        source_id=5, generation_id=6, start_ns=1, before_ns=SQLITE_MAX_ID,
        after=None, limit=1,
    )
    assert more is True
    assert page[0].outcome == "FAILED"
    next_page, more = read_vehicle_online_mr_rounds(
        site, launch_id=session.launch_id, device_id=21, address_id=23, role="PRIMARY",
        source_id=5, generation_id=6, start_ns=1, before_ns=SQLITE_MAX_ID,
        after=(page[-1].admitted_ns, page[-1].task_id), limit=1,
    )
    assert more is False
    assert next_page[0].outcome is None
    assert next_page[0].task_state == "ADMITTED"
    assert next_page[0].raw_receipt_sha256 is None


def test_online_mr_vehicle_rounds_reject_missing_confirmation_binding(site):
    session = _session(site)
    admission = admit_online_mr_round(site, session, launch_id=session.launch_id, source_id=5, generation_id=6)
    finish_online_mr_session(site, session, launch_id=session.launch_id, state="DRAIN_UNCONFIRMED")
    with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE mr_online_session_rounds SET confirmed=1 WHERE task_id=?", (admission.task_id,))

    with pytest.raises(ValueError, match="terminal Tasks evidence"):
        read_vehicle_online_mr_rounds(
            site, launch_id=session.launch_id, device_id=21, address_id=23, role="PRIMARY",
            source_id=5, generation_id=6, start_ns=1, before_ns=SQLITE_MAX_ID, after=None, limit=32,
        )


def test_vehicle_online_mr_round_route_preserves_exact_scope_and_half_open_assignment(site, monkeypatch):
    from netconsole.repositories import v2_online_mr_sessions as sessions

    start = "2026-12-22T00:00:00.000Z"
    end = "2026-12-22T01:00:00.000Z"
    start_ns = history_epoch_millis(start) * 1_000_000
    end_ns = history_epoch_millis(end) * 1_000_000
    timestamps = iter((start_ns - 10, start_ns - 1, start_ns, start_ns, end_ns - 1,
                       start_ns - 5, start_ns + 1, start_ns - 3, end_ns))
    monkeypatch.setattr(sessions, "time_ns", lambda: next(timestamps))
    session = _session(site)
    _round(site, session, outcome="FAILED")
    failed = _round(site, session, outcome="FAILED")
    _round(site, session, generation_id=7, outcome="FAILED")
    pending = admit_online_mr_round(site, session, launch_id=session.launch_id, source_id=5, generation_id=6)
    backup = create_online_mr_session(
        site, launch_id=session.launch_id, device_id=21, address_id=23, role="BACKUP",
        address="192.0.2.2", period_seconds=30,
    )
    _round(site, backup, outcome="FAILED")
    _round(site, _session(site), outcome="FAILED")

    with closing(connect(site.directory / "static.sqlite3")) as db, db:
        _create_vehicle_assignment_schema(db)
        db.execute("INSERT INTO vehicles(vehicle_id,fleet_code) VALUES (7,'T-7'),(8,'T-8')")
        db.executemany(
            "INSERT INTO vehicle_device_address_assignments VALUES (?,?,?,?,?,?,?)",
            ((11, 7, 21, 23, "PRIMARY", start, end), (12, 8, 21, 23, "PRIMARY", start, "2026-12-22T00:30:00.000Z")),
        )

    @contextmanager
    def hold_site():
        yield site, None, None

    @contextmanager
    def hold_local_source(actual_site):
        assert actual_site is site
        yield SimpleNamespace(source_id=5, generation_id=6)

    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token="s" * 32)
    launch = "b" * 32
    install_persistent_vehicle_history_route(
        app, SimpleNamespace(site_id=site.site_id), launch, lease_active=site.active,
        runtime_admission=SimpleNamespace(hold_site=hold_site, hold_local_source=hold_local_source),
    )
    path = "/api/v2/integer/history-index/vehicle-assignment/online-mr-rounds"
    params = {"site_id": str(site.site_id), "requested_launch_id": launch, "vehicle_id": "7", "assignment_id": "11",
              "admitted_from": "2026-12-21T23:00:00.000Z", "admitted_before": "2026-12-22T02:00:00.000Z", "limit": "1"}
    headers = {"x-netconsole-session": "s" * 32}
    with TestClient(app) as client:
        assert client.get(path, params=params).status_code == 401
        assert client.get(path, params=params | {"site_id": "13"}, headers=headers).status_code == 409
        assert client.get(path, params=params | {"vehicle_id": "8"}, headers=headers).status_code == 404
        assert client.get(path, params=params | {"role": "BACKUP"}, headers=headers).status_code == 400
        assert client.get(path, params=params | {"after_admitted_ns": str(end_ns), "after_task_id": "1"},
                          headers=headers).status_code == 400
        response = client.get(path, params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        page = response.json()
        assert page["next_cursor"] == {"admitted_ns": str(start_ns), "task_id": failed.task_id}
        assert page["items"][0]["outcome"] == "FAILED"
        assert page["items"][0]["vehicle_location"] == {
            "status": "AMBIGUOUS", "vehicle_id": None, "fleet_code": None, "assignment_ids": [11, 12],
        }
        response = client.get(path, params=params | {"after_admitted_ns": str(start_ns), "after_task_id": str(failed.task_id)},
                              headers=headers)
        assert response.status_code == 200, response.text

    page = response.json()
    assert page["next_cursor"] is None
    assert page["items"] == [{
        "admitted_ns": str(end_ns - 1), "online_session_id": session.online_session_id, "round_number": 4,
        "session_state": "INTERRUPTED", "session_id": pending.session_id, "task_id": pending.task_id,
        "task_state": "ADMITTED", "outcome": None, "raw_receipt_sha256": None,
        "vehicle_location": {"status": "MATCHED", "vehicle_id": 7, "fleet_code": "T-7", "assignment_ids": [11]},
    }]
