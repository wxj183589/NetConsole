"""Real isolated v4 Tasks/History writes; Host and native custody are fixtures."""
from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
import sqlite3
from threading import Event

import pytest

from netconsole.backend import v2_product_fit_ap_optical_tasks as writer
from netconsole.backend.v2_product_fit_ap_optical_binding import (
    _OpticalCaptureSeal, _OpticalOperation, _OpticalScope, _split_optical_receipt_bytes,
)
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_fit_ap_collection_subjects import read_fit_ap_collection_subjects
from test_v2_typed_fit_ap_target import target  # noqa: F401


def _query(folder, store, sql):
    with closing(sqlite3.connect((folder / f"{store}.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(sql).fetchall()


@pytest.fixture
def site_target(target):  # noqa: F811
    folder, site, request = target
    # An existing valid Current row must survive even unparseable captures.
    with closing(sqlite3.connect(folder / "dynamic.sqlite3")) as db, db:
        db.execute("""INSERT INTO fit_ap_optical_current
            (fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,evidence)
            VALUES(1,1,'ge1/0/2',1,1,1,120,-7.5,?)""", ("a" * 64,))
    return folder, replace(site, domains=("static", "tasks", "history", "dynamic")), request


def _stage(folder, site, request, *, payload=b"unparseable device response"):
    admission = writer._allocate_split_optical_task(site, request, authorize=lambda subject: subject == request)
    scope = _OpticalScope("10" * 16, "01" * 8, "20" * 16, "30" * 16, "40" * 32)
    operation = _OpticalOperation("50" * 16, scope, request, "192.0.2.11", 100, 200, admission.session_id, 3,
                                  "60" * 16, "70" * 16, "80" * 16, None)
    session = folder / "raw" / "fit_ap_optical" / f"session-{admission.session_id}"
    session.mkdir(parents=True)
    raw, receipt = session / "3.raw", session / "3.receipt"
    body = _split_optical_receipt_bytes(operation, task_id=admission.task_id, observed_at_ns=125, payload=payload)
    raw.write_bytes(payload)
    receipt.write_bytes(body)
    capture = _OpticalCaptureSeal(request, admission.task_id, admission.session_id, 3, 125, sha256(body).hexdigest())
    return admission, operation, capture, raw, receipt


def test_allocation_and_raw_seal_persist_with_readback_and_exact_restart(site_target, monkeypatch):
    folder, site, request = site_target
    initial = {name: (folder / f"{name}.sqlite3").read_bytes() for name in ("static", "dynamic")}
    admission, operation, capture, raw, receipt = _stage(folder, site, request)
    assert _query(folder, "tasks", "SELECT task_id,state FROM tasks") == [(admission.task_id, "RUNNING")]
    assert _query(folder, "tasks", "SELECT task_id,session_id FROM sessions") == [
        (admission.task_id, admission.session_id),
    ]
    read = lambda *_: (raw.read_bytes(), receipt.read_bytes())
    writer._seal_split_optical_raw(site, operation, capture, read_verified_raw=read)
    # Simulate a lost response: a new lease retries an already committed seal.
    site.closed.set()
    restarted = replace(site, closed=Event())
    with pytest.raises(PermissionError, match="custody unavailable"):
        writer._seal_split_optical_raw(restarted, operation, capture, read_verified_raw=None)
    transaction = writer._tasks_history_transaction

    @contextmanager
    def expect_no_writes(*args, **kwargs):
        with transaction(*args, **kwargs) as db:
            yield db
            assert db.total_changes == 0

    with monkeypatch.context() as replay:
        replay.setattr(writer, "_tasks_history_transaction", expect_no_writes)
        writer._seal_split_optical_raw(restarted, operation, capture, read_verified_raw=read)
    assert _query(folder, "tasks", "SELECT task_id,state FROM tasks") == [(admission.task_id, "RAW_ONLY")]
    sql = "SELECT outcome,fact_count,raw_receipt_sha256,raw_locator FROM "
    expected = [("RAW_ONLY", 0, capture.receipt_sha256, f"fit_ap_optical/session-{admission.session_id}/3.raw")]
    assert _query(folder, "tasks", sql + "collection_admissions") == expected
    assert _query(folder, "history", sql + "collection_history_index") == expected
    for domain in ("tasks", "history"):
        rows = read_fit_ap_collection_subjects(
            restarted, ac_id=request.ac_id, fit_ap_id=request.fit_ap_id, domain=domain,
            task_id=admission.task_id, session_id=admission.session_id, observation_kind="optical-raw",
        )["items"]
        assert rows == [{"observation_ordinal": 1, **(
            {"raw_receipt_sha256": capture.receipt_sha256} if domain == "history" else {})}]
    assert all((folder / f"{name}.sqlite3").read_bytes() == before for name, before in initial.items())
    assert raw.read_bytes() == b"unparseable device response"
    assert sha256(receipt.read_bytes()).hexdigest() == capture.receipt_sha256


def test_rollback_after_terminal_updates_preserves_raw_and_retries(site_target, monkeypatch):
    folder, site, request = site_target
    admission, operation, capture, raw, receipt = _stage(folder, site, request)
    original = writer._commit_collection_finish

    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise InterruptedError("before attached transaction commits")

    current = (folder / "dynamic.sqlite3").read_bytes()
    pair = (raw.read_bytes(), receipt.read_bytes())
    with monkeypatch.context() as injected:
        injected.setattr(writer, "_commit_collection_finish", interrupted)
        with pytest.raises(InterruptedError, match="before attached transaction commits"):
            writer._seal_split_optical_raw(site, operation, capture, read_verified_raw=lambda *_: pair)
    assert _query(folder, "tasks", "SELECT state FROM tasks") == [("RUNNING",)]
    assert _query(folder, "tasks", "SELECT outcome FROM collection_admissions") == [(None,)]
    assert _query(folder, "history", "SELECT * FROM collection_history_index") == []
    assert _query(folder, "history", "SELECT * FROM collection_fit_ap_subjects") == []
    assert (raw.read_bytes(), receipt.read_bytes()) == pair
    assert (folder / "dynamic.sqlite3").read_bytes() == current
    writer._seal_split_optical_raw(replace(site, closed=Event()), operation, capture,
                                   read_verified_raw=lambda *_: pair)
    assert _query(folder, "tasks", "SELECT state FROM tasks") == [("RAW_ONLY",)]


def test_verified_raw_must_match_persisted_task_and_receipt(site_target):
    folder, site, request = site_target
    admission, operation, capture, raw, receipt = _stage(folder, site, request)
    other = writer._allocate_split_optical_task(site, request, authorize=lambda _: True)
    payload = raw.read_bytes()
    mismatched = _split_optical_receipt_bytes(operation, task_id=other.task_id, observed_at_ns=125, payload=payload)
    with pytest.raises(PermissionError, match="allocated task subject"):
        writer._seal_split_optical_raw(site, operation, replace(capture, task_id=other.task_id,
            receipt_sha256=sha256(mismatched).hexdigest()), read_verified_raw=lambda *_: (payload, mismatched))
    with pytest.raises(PermissionError, match="custody unavailable"):
        writer._seal_split_optical_raw(site, operation, capture, read_verified_raw=None)
    with pytest.raises(PermissionError, match="exact receipt"):
        writer._seal_split_optical_raw(site, operation, capture,
                                       read_verified_raw=lambda *_: (b"different payload", receipt.read_bytes()))
    assert _query(folder, "tasks", "SELECT task_id,state FROM tasks ORDER BY task_id") == [
        (admission.task_id, "RUNNING"), (other.task_id, "RUNNING"),
    ]
    assert _query(folder, "history", "SELECT * FROM collection_history_index") == []


@pytest.mark.parametrize(("store", "damage"), [
    ("history", "DELETE FROM collection_fit_ap_subjects"),
    ("history", "DELETE FROM collection_fit_ap_subjects; DELETE FROM collection_history_index"),
    ("tasks", "UPDATE tasks SET state='RUNNING'"),
])
def test_partial_terminal_evidence_is_not_repaired(site_target, store, damage):
    folder, site, request = site_target
    _, operation, capture, raw, receipt = _stage(folder, site, request)
    read = lambda *_: (raw.read_bytes(), receipt.read_bytes())
    writer._seal_split_optical_raw(site, operation, capture, read_verified_raw=read)
    with closing(sqlite3.connect(folder / f"{store}.sqlite3")) as db, db:
        db.executescript(damage)
    paths = [folder / f"{name}.sqlite3" for name in ("static", "dynamic", "tasks", "history")] + [raw, receipt]
    before = [path.read_bytes() for path in paths]
    with pytest.raises(PermissionError, match="terminal evidence is partial"):
        writer._seal_split_optical_raw(site, operation, capture, read_verified_raw=read)
    assert [path.read_bytes() for path in paths] == before


def test_retry_with_different_verified_capture_is_rejected(site_target):
    folder, site, request = site_target
    admission, operation, capture, raw, receipt = _stage(folder, site, request)
    read = lambda *_: (raw.read_bytes(), receipt.read_bytes())
    writer._seal_split_optical_raw(site, operation, capture, read_verified_raw=read)
    payload = raw.read_bytes()
    amended = _split_optical_receipt_bytes(operation, task_id=admission.task_id, observed_at_ns=126, payload=payload)
    conflicting = replace(capture, observed_at_ns=126, receipt_sha256=sha256(amended).hexdigest())
    with pytest.raises(PermissionError, match="conflicts with the sealed capture"):
        writer._seal_split_optical_raw(site, operation, conflicting, read_verified_raw=lambda *_: (payload, amended))
    assert _query(folder, "history", "SELECT observed_at_ns,raw_receipt_sha256 FROM collection_history_index") == [
        (125, capture.receipt_sha256),
    ]


def test_no_allocation_without_approval_static_or_test_runtime(site_target, monkeypatch):
    folder, site, request = site_target
    with pytest.raises(PermissionError, match="lacks verified approval"):
        writer._allocate_split_optical_task(site, request, authorize=None)
    with pytest.raises(PermissionError, match="typed target unavailable"):
        writer._allocate_split_optical_task(site, replace(request, address_id=2), authorize=lambda _: True)
    monkeypatch.setattr(writer, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    with pytest.raises(PermissionError, match="isolated TEST"):
        writer._allocate_split_optical_task(site, request, authorize=lambda _: True)
    assert _query(folder, "tasks", "SELECT * FROM tasks") == []
