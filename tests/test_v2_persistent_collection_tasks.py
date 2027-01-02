from contextlib import closing
from dataclasses import replace
import hashlib
import json
import sqlite3
from pathlib import Path
from threading import Event

import pytest

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_STATIC_VERSION
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, read_collection_history, read_collection_task,
    read_collection_tasks, transition_collection_task,
)


@pytest.fixture
def collection_site(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "integer" / "collection"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    return foundation.initialize_integer_site(run, 1)


def test_one_shared_admission_lifecycle_and_history_raw_binding(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="FIT_AP_OPTICAL", session_id=9001, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=10,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    assert read_collection_task(view, admission.task_id).raw_receipt_sha256 is None
    raw_dir = collection_site.directory / "raw" / "fit_ap_optical" / "session-9001"
    raw_dir.mkdir(parents=True)
    payload = b"display transceiver diagnosis interface\r\n"
    (raw_dir / "1.raw").write_bytes(payload)
    receipt = json.dumps({
        "kind": "fit-ap-optical", "raw_sha256": hashlib.sha256(payload).hexdigest(),
    }, separators=(",", ":")).encode()
    (raw_dir / "1.receipt").write_bytes(receipt)
    finish_collection_task(
        view, admission, outcome="OBSERVED", fact_count=2, raw_receipt_sha256=hashlib.sha256(receipt).hexdigest(),
        raw_file_id="b" * 32, receipt_file_id="c" * 32,
        raw_locator="fit_ap_optical/session-9001/1.raw", observed_at_ns=11,
    )

    page = read_collection_history(view, operation="FIT_AP_OPTICAL", device_id=4, address_id=5)
    assert page[0].task_id == admission.task_id and page[0].raw_locator.endswith("1.raw")
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw
    assert read_collection_raw(view, admission.task_id)[1] == payload
    restarted = _ReadOnlySite(collection_site.directory, 1, Event())
    assert read_collection_task(restarted, admission.task_id).raw_receipt_sha256 == hashlib.sha256(receipt).hexdigest()
    assert read_collection_tasks(restarted, (admission.task_id,))[admission.task_id].raw_receipt_sha256 == hashlib.sha256(receipt).hexdigest()
    assert read_collection_history(restarted, operation="FIT_AP_OPTICAL", device_id=4, address_id=5)[0].session_id == 9001
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone() == ("COMPLETED",)
        assert db.execute("SELECT session_id FROM collection_admissions").fetchone() == (9001,)


@pytest.mark.parametrize("outcome,fact_count,state", [("UNCONFIRMED", None, "UNCONFIRMED"), ("OBSERVED", 0, "COMPLETED")])
def test_save_force_attempt_round_trips_tasks_history_and_exact_raw(collection_site, outcome, fact_count, state):
    from netconsole.repositories.v2_config_snapshot_schema import require_config_save_force_schema
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_closed_collection_task, read_exact_persisted_task_raw, read_persisted_task_page,
    )

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    require_config_save_force_schema(view)
    admission = admit_collection_task(view, operation="CONFIG_SAVE_FORCE", session_id=None, source_id=2,
                                      generation_id=3, device_id=4, address_id=5, role="BACKUP", admitted_at_ns=10)
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    scoped = collection_site.directory / "raw" / "config_save_force" / f"session-{admission.session_id}"
    scoped.mkdir(parents=True)
    document = {
        "schema": 1, "kind": "config-save-force-attempt", "phase": "DISPATCH_PREPARED",
        "scope": {"site_id": 1, "source_id": 2, "generation_id": 3, "local_device_id": 4,
                  "device_id": 4, "address_id": 5, "role": "BACKUP", "address": "192.0.2.1"},
        "profile_id": "h3c.comware.v9.mobile_router.config-save-force.v1", "command": "save force",
        "task_id": admission.task_id, "session_id": admission.session_id,
        "observed_at_ns": 11, "attempt_receipt_sha256": None, "output": None,
    }

    def envelope(data):
        payload = json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
        metadata = {"kind": "config-save-force-attempt", "raw_sha256": hashlib.sha256(payload).hexdigest(),
                    "task_id": data["task_id"], "session_id": data["session_id"],
                    "observed_at_ns": data["observed_at_ns"]}
        return payload, metadata

    def publish(path, payload, metadata):
        receipt = json.dumps(metadata).encode()
        path.write_bytes(payload)
        path.with_suffix(".receipt").write_bytes(receipt)
        return receipt

    if outcome == "OBSERVED":
        raw, original = envelope(document)
        attempt_receipt = publish(scoped / "1.raw", raw, original)
        document = {**document, "phase": "RESPONSE_RECEIVED", "observed_at_ns": 12,
                    "attempt_receipt_sha256": hashlib.sha256(attempt_receipt).hexdigest(),
                    "output": "Save the current configuration successfully."}
    path = scoped / ("2.raw" if outcome == "OBSERVED" else "1.raw")
    locator = path.relative_to(collection_site.directory / "raw").as_posix()
    completed = document["observed_at_ns"]
    payload, metadata = envelope(document)

    def commit(receipt):
        finish_collection_task(view, admission, outcome=outcome, fact_count=fact_count, observed_at_ns=completed,
                               raw_receipt_sha256=hashlib.sha256(receipt).hexdigest(), raw_file_id="b" * 32,
                               receipt_file_id="c" * 32, raw_locator=locator)

    with pytest.raises(ValueError, match="Raw evidence|Raw attempt"):
        finish_collection_task(view, admission, outcome=outcome, fact_count=fact_count, observed_at_ns=completed)
    with pytest.raises(ValueError, match="Raw locator"):
        commit(json.dumps(metadata).encode())
    wrong_receipt = publish(path, payload, {**metadata, "task_id": admission.task_id + 1})
    with pytest.raises(ValueError, match="exact attempt scope"):
        commit(wrong_receipt)
    assert read_collection_task(view, admission.task_id).state == "RUNNING"
    assert read_collection_history(view, operation="CONFIG_SAVE_FORCE", device_id=4, address_id=5) == ()

    receipt = publish(path, payload, metadata)
    commit(receipt)
    commit(receipt)
    restarted = _ReadOnlySite(collection_site.directory, 1, Event())
    status = read_closed_collection_task(restarted, admission.task_id)
    assert (status.state, status.outcome, status.fact_count) == (state, outcome, fact_count)
    history, replay = read_exact_persisted_task_raw(restarted, admission.task_id, admission.session_id,
                                                    hashlib.sha256(receipt).hexdigest())
    assert (history.outcome, history.fact_count, replay) == (outcome, fact_count, payload)
    page = read_persisted_task_page(restarted, operation="CONFIG_SAVE_FORCE", state=state)
    assert page[0][0]["raw_receipt_sha256"] == hashlib.sha256(receipt).hexdigest()
    with pytest.raises(ValueError, match="differs"):
        finish_collection_task(restarted, admission, outcome="FAILED", observed_at_ns=12)
    assert read_closed_collection_task(restarted, admission.task_id) == status
    if outcome == "OBSERVED":
        (scoped / "1.raw").write_bytes(b"changed dispatch proof")
        with pytest.raises(ValueError, match="exact attempt scope"):
            read_exact_persisted_task_raw(restarted, admission.task_id, admission.session_id,
                                          hashlib.sha256(receipt).hexdigest())


def test_unconfirmed_outcome_is_reserved_for_configuration_writes(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(view, operation="HEARTBEAT", session_id=None, source_id=2,
                                      generation_id=3, device_id=4, address_id=5, role="PRIMARY")
    with pytest.raises(ValueError, match="reserved for an admitted controlled configuration write"):
        finish_collection_task(view, admission, outcome="UNCONFIRMED")
    assert read_collection_task(view, admission.task_id).state == "ADMITTED"


def test_config_save_force_unresolved_check_filters_before_limit_and_covers_device_roles(collection_site):
    from netconsole.repositories.v2_config_snapshot_schema import require_config_save_force_schema
    from netconsole.repositories.v2_persistent_collection_tasks import has_unresolved_config_save_force, read_persisted_task_page

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    require_config_save_force_schema(view)
    write = admit_collection_task(view, operation="CONFIG_SAVE_FORCE", session_id=None, source_id=2,
                                  generation_id=3, device_id=4, address_id=5, role="BACKUP")
    transition_collection_task(view, write, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, write, expected="DISPATCH_CLAIMED", state="RUNNING")
    admit_collection_task(view, operation="HEARTBEAT", session_id=None, source_id=2, generation_id=3,
                          device_id=4, address_id=6, role="PRIMARY")
    admit_collection_task(view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
                          device_id=7, address_id=8, role="PRIMARY")

    assert not read_persisted_task_page(view, operation="CONFIG_SAVE_FORCE", state="RUNNING", device_id=4, limit=1)[0]
    assert has_unresolved_config_save_force(view, 4) is True
    assert has_unresolved_config_save_force(view, 7) is False
    with pytest.raises(PermissionError, match="earlier configuration save"):
        admit_collection_task(view, operation="CONFIG_SAVE_FORCE", session_id=None, source_id=2,
                              generation_id=3, device_id=4, address_id=6, role="PRIMARY")
    finish_collection_task(view, write, outcome="FAILED", error_code="COMMAND_NOT_SENT")
    assert has_unresolved_config_save_force(view, 4) is False


def _publish_indexed_syslog(view, admission, *, damage=None, outcome="OBSERVED"):
    from netconsole.application.rail_transit.v2_persistent_syslog_segment import _canonical, _encode_records
    from netconsole.services.ground_unattended.integer_syslog_ingress import (
        IntegerSyslogEnvelope, IntegerSyslogRawAdmission, IntegerSyslogTransport,
    )

    scope = IntegerSyslogRawAdmission(view.site_id, 7, 8, 9)
    envelope = IntegerSyslogEnvelope(
        view.site_id, 7, 8, 9, 1, b"<13>syslog segment", "127.0.0.1", 514, IntegerSyslogTransport.UDP, 21,
    )
    payload, receipt = _encode_records(scope, "a" * 64, 1, 1, (envelope,))
    if damage is not None:
        metadata = json.loads(receipt)
        if damage == "missing_fields":
            metadata = {"raw_sha256": metadata["raw_sha256"]}
        elif damage == "wrong_scope":
            metadata["scope"][2] = "10"
        elif damage == "wrong_size":
            metadata["records"][0][0] -= 1
        receipt = _canonical(metadata)
    locator = "syslog/run-7-session-8-stream-9/1.raw"
    raw = view.directory / "raw" / locator
    raw.parent.mkdir(parents=True)
    raw.write_bytes(payload)
    raw.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(
        view, admission, outcome=outcome, fact_count=1,
        raw_receipt_sha256=hashlib.sha256(receipt).hexdigest(), raw_file_id="b" * 32,
        receipt_file_id="c" * 32, raw_locator=locator, observed_at_ns=22,
    )
    return payload, receipt


@pytest.mark.parametrize("damage", ["missing_fields", "wrong_scope", "wrong_size"])
def test_closed_syslog_raw_rejects_malformed_indexed_receipt(collection_site, damage):
    from netconsole.repositories.v2_persistent_collection_tasks import read_closed_collection_raw

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SYSLOG", session_id=7, source_id=None, generation_id=None,
        device_id=None, address_id=None, role=None, admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    _publish_indexed_syslog(view, admission, damage=damage)
    with pytest.raises(ValueError, match="Syslog"):
        read_closed_collection_raw(view, admission.task_id)


def test_collection_session_cannot_be_reused(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    kwargs = dict(operation="SWITCH_LLDP", session_id=9001, source_id=2, generation_id=3,
                  device_id=4, address_id=5, role="BACKUP")
    admit_collection_task(view, **kwargs)
    with pytest.raises(ValueError, match="already bound"):
        admit_collection_task(view, **kwargs)


@pytest.mark.parametrize("missing", [
    "raw_receipt_sha256", "raw_file_id", "receipt_file_id", "raw_locator",
])
def test_collection_terminal_rejects_partial_raw_binding_without_changing_tasks_or_history(collection_site, missing):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    raw_binding = {
        "raw_receipt_sha256": "a" * 64, "raw_file_id": "b" * 32,
        "receipt_file_id": "c" * 32, "raw_locator": "switch_lldp/session-1/1.raw",
    }
    raw_binding[missing] = None
    with pytest.raises(ValueError, match="Raw binding must include"):
        finish_collection_task(
            view, admission, outcome="OBSERVED", fact_count=1, observed_at_ns=21, **raw_binding,
        )

    restarted = _ReadOnlySite(collection_site.directory, 1, Event())
    assert read_collection_task(restarted, admission.task_id).state == "RUNNING"
    assert read_collection_history(restarted, operation="SWITCH_LLDP", device_id=4, address_id=5) == ()


@pytest.mark.parametrize(("column", "changed"), [("source_id", 8), ("generation_id", 9)])
def test_exact_task_status_rejects_session_owner_identity_drift(collection_site, column, changed):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    finish_collection_task(view, admission, outcome="FAILED", error_code="fixture", observed_at_ns=21)
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db, db:
        db.execute(
            f"UPDATE sessions SET {column}=? WHERE session_id=?", (changed, admission.session_id),
        )

    restarted = _ReadOnlySite(collection_site.directory, 1, Event())
    with pytest.raises(ValueError, match="session ownership differs"):
        read_collection_task(restarted, admission.task_id)

@pytest.mark.parametrize(("table", "column", "changed"), [
    ("tasks", "state", "RUNNING"),
    ("collection_admissions", "outcome", "CANCELLED"),
    ("collection_admissions", "completed_at_ns", None),
])
def test_task_status_fails_closed_when_terminal_state_and_receipt_disagree(collection_site, table, column, changed):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    finish_collection_task(view, admission, outcome="FAILED", error_code="fixture", observed_at_ns=21)
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db, db:
        db.execute(f"UPDATE {table} SET {column}=? WHERE task_id=?", (changed, admission.task_id))

    restarted = _ReadOnlySite(collection_site.directory, 1, Event())
    with pytest.raises(ValueError, match="terminal state differs|terminal evidence"):
        read_collection_task(restarted, admission.task_id)

def test_task_status_rejects_partial_raw_receipt_binding(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    finish_collection_task(
        view, admission, outcome="OBSERVED", fact_count=1, observed_at_ns=21,
        raw_receipt_sha256="a" * 64, raw_file_id="b" * 32, receipt_file_id="c" * 32,
        raw_locator="switch_lldp/session-1/1.raw",
    )
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE collection_admissions SET receipt_file_id=NULL WHERE task_id=?", (admission.task_id,))

    restarted = _ReadOnlySite(collection_site.directory, 1, Event())
    with pytest.raises(ValueError, match="Raw receipt binding is incomplete"):
        read_collection_task(restarted, admission.task_id)


def test_observed_collection_finish_requires_raw_receipt_before_terminal_commit(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    with pytest.raises(ValueError, match="successful collection completion requires a committed Raw binding"):
        finish_collection_task(view, admission, outcome="OBSERVED", fact_count=1, observed_at_ns=21)
    assert read_collection_task(view, admission.task_id).state == "RUNNING"
    assert read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5) == ()


def test_closed_observed_task_rejects_missing_tasks_history_raw_binding(collection_raw_pair):
    from netconsole.repositories.v2_persistent_collection_tasks import read_closed_collection_task

    view, admission, _raw, _receipt = collection_raw_pair
    fields = "raw_receipt_sha256=NULL,raw_file_id=NULL,receipt_file_id=NULL,raw_locator=NULL"
    with closing(sqlite3.connect(view.directory / "tasks.sqlite3")) as db, db:
        db.execute(f"UPDATE collection_admissions SET {fields} WHERE task_id=?", (admission.task_id,))
    with closing(sqlite3.connect(view.directory / "history.sqlite3")) as db, db:
        db.execute(f"UPDATE collection_history_index SET {fields} WHERE task_id=?", (admission.task_id,))
    with pytest.raises(ValueError, match="lacks its committed Raw receipt"):
        read_closed_collection_task(view, admission.task_id)


def test_history_page_rejects_observed_task_with_missing_raw_binding(collection_raw_pair):
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_history, validate_collection_history_tasks_binding,
    )

    view, admission, _raw, _receipt = collection_raw_pair
    fields = "raw_receipt_sha256=NULL,raw_file_id=NULL,receipt_file_id=NULL,raw_locator=NULL"
    for name in ("tasks.sqlite3", "history.sqlite3"):
        with closing(sqlite3.connect(view.directory / name)) as db, db:
            table = "collection_admissions" if name.startswith("tasks") else "collection_history_index"
            db.execute(f"UPDATE {table} SET {fields} WHERE task_id=?", (admission.task_id,))

    items = read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5)
    with pytest.raises(PermissionError, match="terminal Raw binding is incomplete"):
        validate_collection_history_tasks_binding(view, items)


@pytest.mark.parametrize("claimed_state", ["ADMITTED", "DISPATCH_CLAIMED"])
def test_collection_failure_before_running_reaches_terminal_history(collection_site, claimed_state):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    if claimed_state == "DISPATCH_CLAIMED":
        transition_collection_task(view, admission, expected="ADMITTED", state=claimed_state)

    finish_collection_task(view, admission, outcome="FAILED", error_code="pre-run-failure", observed_at_ns=21)

    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as tasks:
        assert tasks.execute(
            "SELECT state,outcome FROM tasks JOIN collection_admissions USING(task_id) WHERE task_id=?",
            (admission.task_id,),
        ).fetchone() == ("FAILED", "FAILED")
    assert read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5)[0].outcome == "FAILED"


def test_terminal_commit_is_atomic_when_tasks_database_is_locked(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=9002, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")

    lock = sqlite3.connect(collection_site.directory / "tasks.sqlite3", isolation_level=None, timeout=0)
    lock.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            finish_collection_task(
                view, admission, outcome="FAILED", error_code="synthetic-lock", observed_at_ns=21,
            )
    finally:
        lock.execute("ROLLBACK")
        lock.close()

    assert read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5) == ()
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT outcome,completed_at_ns FROM collection_admissions WHERE task_id=?", (admission.task_id,)).fetchone() == (None, None)
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone() == ("RUNNING",)


def test_terminal_commit_uses_attached_history_and_keeps_both_domains_consistent(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SYSLOG", session_id=None, source_id=None, generation_id=None,
        device_id=None, address_id=None, role=None, admitted_at_ns=30,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")

    finish_collection_task(
        view, admission, outcome="RAW_ONLY", fact_count=4,
        raw_receipt_sha256="a" * 64, raw_file_id="b" * 32,
        receipt_file_id="c" * 32, raw_locator="syslog/session-1/1.raw",
        observed_at_ns=31,
    )

    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as tasks:
        assert tasks.execute(
            "SELECT state,outcome,fact_count FROM tasks JOIN collection_admissions USING(task_id) WHERE task_id=?",
            (admission.task_id,),
        ).fetchone() == ("RAW_ONLY", "RAW_ONLY", 4)
    with closing(sqlite3.connect(collection_site.directory / "history.sqlite3")) as history:
        assert history.execute(
            "SELECT task_id,outcome,fact_count FROM collection_history_index WHERE task_id=?",
            (admission.task_id,),
        ).fetchone() == (admission.task_id, "RAW_ONLY", 4)


def test_explicit_split_version_allows_reads_but_not_collection_admission(tmp_path):
    folder = foundation.initialize_fit_ap_split_test_site(tmp_path, 1)
    view = _ReadOnlySite(folder, 1, Event(), site_schema=FIT_AP_SPLIT_STATIC_VERSION)
    stores = tuple(folder / f"{domain}.sqlite3" for domain in ("static", "dynamic", "tasks", "history"))
    before = {path: path.read_bytes() for path in stores}

    for db_path in stores:
        domain = db_path.stem
        with closing(view._open(domain)) as db:
            assert db.execute("SELECT site_id, domain, version FROM site_meta").fetchone() == (
                1, domain, FIT_AP_SPLIT_STATIC_VERSION,
            )
    with pytest.raises(ValueError, match="persistent collection Tasks identity mismatch"):
        admit_collection_task(
            view, operation="AC_FIT_AP_RESOURCES", session_id=None, source_id=2, generation_id=3,
            device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=30,
        )
    assert {path: path.read_bytes() for path in stores} == before


def test_terminal_commit_rejects_split_history_replacement_without_writing(collection_site, tmp_path):
    folder = collection_site.directory
    view = _ReadOnlySite(folder, 1, Event())
    admission = admit_collection_task(
        view, operation="AC_FIT_AP_RESOURCES", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=30,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")

    split_root = collection_site.root.parent / "split"
    split_root.mkdir()
    split_history = foundation.initialize_fit_ap_split_test_site(split_root, 1) / "history.sqlite3"
    history = folder / "history.sqlite3"
    original = tmp_path / "original-history.sqlite3"
    history.rename(original)
    split_history.rename(history)
    stores = tuple(folder / f"{domain}.sqlite3" for domain in ("static", "dynamic", "tasks", "history"))
    before = {path: path.read_bytes() for path in (*stores, original)}

    def finish():
        finish_collection_task(view, admission, outcome="FAILED", error_code="synthetic", observed_at_ns=31)

    with pytest.raises(ValueError, match="persistent collection History identity changed before commit"):
        finish()
    assert {path: path.read_bytes() for path in (*stores, original)} == before
    assert read_collection_task(view, admission.task_id).state == "RUNNING"

    history.rename(split_history)
    original.rename(history)
    finish()
    assert read_collection_task(view, admission.task_id).state == "FAILED"
    page = read_collection_history(view, operation="AC_FIT_AP_RESOURCES", device_id=4, address_id=5)
    assert [(entry.task_id, entry.outcome) for entry in page] == [(admission.task_id, "FAILED")]


def test_terminal_retry_preserves_first_error_code_and_rejects_conflict(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    finish_collection_task(view, admission, outcome="FAILED", error_code="FIRST_FAILURE", observed_at_ns=21)

    # A replay with no diagnostic code must preserve the original evidence.
    finish_collection_task(view, admission, outcome="FAILED", observed_at_ns=22)
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db:
        assert db.execute(
            "SELECT state,outcome,completed_at_ns,error_code FROM tasks JOIN collection_admissions USING(task_id)"
        ).fetchone() == ("FAILED", "FAILED", 21, "FIRST_FAILURE")

    with pytest.raises(ValueError, match="terminal error evidence differs"):
        finish_collection_task(view, admission, outcome="FAILED", error_code="SECOND_FAILURE", observed_at_ns=21)


@pytest.mark.parametrize(("column", "changed"), [
    ("completed_at_ns", 22), ("fact_count", 5), ("raw_file_id", "d" * 32),
    ("receipt_file_id", "e" * 32), ("raw_receipt_sha256", "f" * 64),
    ("raw_locator", "switch_lldp/session-1/2.raw"), ("outcome", "RAW_ONLY"),
    ("outcome", None),
])
def test_terminal_retry_preserves_divergent_tasks_and_history(collection_site, column, changed):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    proof = dict(outcome="OBSERVED", fact_count=4, raw_receipt_sha256="a" * 64,
                 raw_file_id="b" * 32, receipt_file_id="c" * 32, raw_locator="switch_lldp/session-1/1.raw")
    finish_collection_task(view, admission, **proof, observed_at_ns=21)
    tasks, history = (collection_site.directory / name for name in ("tasks.sqlite3", "history.sqlite3"))
    with closing(sqlite3.connect(tasks)) as db, db:
        db.execute(f"UPDATE collection_admissions SET {column}=? WHERE task_id=?", (changed, admission.task_id))
    before = tasks.read_bytes(), history.read_bytes()

    restarted = _ReadOnlySite(collection_site.directory, 1, Event())
    with pytest.raises(ValueError, match="terminal Tasks evidence"):
        finish_collection_task(restarted, admission, **proof, observed_at_ns=30)
    assert (tasks.read_bytes(), history.read_bytes()) == before


def test_terminal_retry_rebuilds_missing_history_only_from_matching_tasks(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    proof = dict(outcome="OBSERVED", fact_count=4, raw_receipt_sha256="a" * 64,
                 raw_file_id="b" * 32, receipt_file_id="c" * 32, raw_locator="switch_lldp/session-1/1.raw")
    finish_collection_task(view, admission, **proof, observed_at_ns=21)
    history = collection_site.directory / "history.sqlite3"
    with closing(sqlite3.connect(history)) as db, db:
        db.execute("DELETE FROM collection_history_index WHERE task_id=?", (admission.task_id,))

    restarted = _ReadOnlySite(collection_site.directory, 1, Event())
    with pytest.raises(ValueError, match="terminal Tasks evidence"):
        finish_collection_task(restarted, admission, **(proof | {"fact_count": 5}), observed_at_ns=30)
    assert read_collection_history(restarted, operation="SWITCH_LLDP", device_id=4, address_id=5) == ()
    assert read_collection_task(restarted, admission.task_id).fact_count == 4
    finish_collection_task(restarted, admission, **proof, observed_at_ns=30)
    finish_collection_task(restarted, admission, **proof, observed_at_ns=31)
    restored, = read_collection_history(restarted, operation="SWITCH_LLDP", device_id=4, address_id=5)
    assert restored.observed_at_ns == 21
    assert read_collection_task(restarted, admission.task_id).completed_at_ns == 21


def test_closed_task_read_retries_across_atomic_raw_only_promotion(collection_site, monkeypatch):
    from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    proof = dict(
        raw_receipt_sha256="a" * 64, raw_file_id="b" * 32,
        receipt_file_id="c" * 32, raw_locator="switch_lldp/session-1/1.raw",
    )
    finish_collection_task(view, admission, outcome="RAW_ONLY", fact_count=4, observed_at_ns=21, **proof)

    original_read = collection_tasks.read_collection_task
    promoted = False

    def read_then_promote(site, task_id):
        nonlocal promoted
        status = original_read(site, task_id)
        if not promoted:
            promoted = True
            finish_collection_task(
                view, admission, outcome="OBSERVED", fact_count=4, observed_at_ns=22, **proof,
            )
        return status

    monkeypatch.setattr(collection_tasks, "read_collection_task", read_then_promote)

    status = collection_tasks.read_closed_collection_task(view, admission.task_id)

    assert promoted
    assert status.state == "COMPLETED"
    assert status.outcome == "OBSERVED"
    assert status.completed_at_ns == 22


def test_drain_retry_keeps_confirmation_evidence(collection_site):
    from netconsole.repositories.v2_persistent_collection_tasks import confirm_collection_drain, read_collection_task

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    finish_collection_task(
        view, admission, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED",
        raw_receipt_sha256="a" * 64, raw_file_id="b" * 32, receipt_file_id="c" * 32,
        raw_locator="switch_lldp/session-1/1.raw", observed_at_ns=21,
    )
    finish_collection_task(
        view, admission, outcome="DRAIN_UNCONFIRMED", observed_at_ns=22,
        raw_receipt_sha256="a" * 64, raw_file_id="b" * 32, receipt_file_id="c" * 32,
        raw_locator="switch_lldp/session-1/1.raw",
    )
    assert read_collection_task(view, admission.task_id).state == "DRAIN_UNCONFIRMED"
    assert confirm_collection_drain(view, admission, confirmed_at_ns=25) == 25


def test_site_level_syslog_admission_keeps_device_scope_empty_and_replays_raw(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SYSLOG", session_id=None, source_id=None, generation_id=None,
        device_id=None, address_id=None, role=None, admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    payload, _ = _publish_indexed_syslog(view, admission, outcome="RAW_ONLY")
    page = read_collection_history(view, operation="SYSLOG", device_id=None, address_id=None)
    assert page[0].device_id is None and page[0].address_id is None and page[0].outcome == "RAW_ONLY"
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw
    assert read_collection_raw(view, admission.task_id)[1] == payload


@pytest.mark.parametrize("changed", [
    {"site_id": 2}, {"session_id": 999}, {"operation": "FIT_AP_OPTICAL"},
    {"source_id": 999}, {"generation_id": 999}, {"device_id": 999},
    {"address_id": 999}, {"role": "BACKUP"},
])
@pytest.mark.parametrize("advance_task_state", [True, False])
def test_collection_finish_rejects_mismatched_scope_without_publishing(collection_site, changed, advance_task_state):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=9001, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    wrong = replace(admission, **changed)

    with pytest.raises(ValueError, match="outside the active site|scope changed"):
        finish_collection_task(view, wrong, outcome="OBSERVED", fact_count=1,
                               observed_at_ns=21, advance_task_state=advance_task_state)

    assert read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5) == ()
    with closing(sqlite3.connect(collection_site.directory / "history.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM collection_history_index").fetchone() == (0,)
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state,outcome,completed_at_ns FROM tasks JOIN collection_admissions USING(task_id)").fetchone() == ("RUNNING", None, None)

    # A valid completion remains possible after the failed attempt.
    finish_collection_task(view, admission, outcome="FAILED", error_code="fixture", observed_at_ns=22)
    page = read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5)
    assert len(page) == 1 and page[0].task_id == admission.task_id


def test_collection_finish_rejects_changed_session_binding(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=9001, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE sessions SET generation_id=99 WHERE session_id=?", (admission.session_id,))

    with pytest.raises(ValueError, match="scope changed"):
        finish_collection_task(view, admission, outcome="OBSERVED", fact_count=1, observed_at_ns=21)
    assert read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5) == ()
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state,outcome FROM tasks JOIN collection_admissions USING(task_id)").fetchone() == ("RUNNING", None)


@pytest.fixture
def collection_raw_pair(collection_site, request):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=9001, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    raw_dir = collection_site.directory / "raw" / "switch_lldp" / "session-9001"
    raw_dir.mkdir(parents=True)
    raw = raw_dir / "1.raw"
    receipt_path = raw.with_suffix(".receipt")
    payload = b"display lldp neighbor-information verbose\r\n"
    raw.write_bytes(payload)
    receipt = json.dumps({"kind": "switch-lldp", "raw_sha256": hashlib.sha256(payload).hexdigest()}).encode()
    receipt_path.write_bytes(receipt)
    outcome = getattr(request, "param", "OBSERVED")
    finish_collection_task(
        view, admission, outcome=outcome, fact_count=1 if outcome in {"OBSERVED", "RAW_ONLY"} else None,
        raw_receipt_sha256=hashlib.sha256(receipt).hexdigest(),
        raw_file_id="b" * 32, receipt_file_id="c" * 32, raw_locator="switch_lldp/session-9001/1.raw",
        observed_at_ns=21,
    )
    return view, admission, raw, receipt_path


@pytest.mark.parametrize(
    ("collection_raw_pair", "expected"),
    [(outcome, outcome) for outcome in ("RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED")],
    indirect=["collection_raw_pair"],
)
def test_closed_history_raw_keeps_consistent_non_success_receipts(collection_raw_pair, expected):
    from netconsole.repositories.v2_persistent_collection_tasks import read_closed_collection_raw

    view, admission, raw, _ = collection_raw_pair
    reopened = _ReadOnlySite(view.directory, view.site_id, Event())
    item, payload = read_closed_collection_raw(reopened, admission.task_id)

    assert item.outcome == expected
    assert payload == raw.read_bytes()


@pytest.mark.parametrize("table, column, changed", [
    ("tasks", "state", "RUNNING"),
    ("sessions", "generation_id", 99),
    ("collection_admissions", "raw_receipt_sha256", None),
    ("collection_admissions", "raw_receipt_sha256", "f" * 64),
    ("collection_admissions", "raw_locator", "switch_lldp/session-9001/2.raw"),
])
def test_closed_history_raw_http_requires_matching_terminal_tasks(collection_raw_pair, monkeypatch, table, column, changed):
    from contextlib import contextmanager

    from fastapi.testclient import TestClient

    from netconsole.backend import v2_persistent_catalog as backend
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

    view, admission, raw, receipt = collection_raw_pair

    @contextmanager
    def held(_enrollment):
        yield _ReadOnlySite(view.directory, view.site_id, Event())

    monkeypatch.setattr(backend, "open_pinned_catalog_scope", held)
    enrollment = backend.TrustedV2CatalogEnrollment(view.directory.parent, view.site_id, "b" * 64)
    token, launch = "synthetic-desktop-session-closed-raw-12345", "a" * 32
    endpoint = f"/api/v2/integer/collection-history/{admission.task_id}/raw"
    params = {"site_id": str(view.site_id), "requested_launch_id": launch}
    headers = {"x-netconsole-session": token}
    with backend.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch) as app, TestClient(app) as client:
        original = client.get(endpoint, params=params, headers=headers)
        assert original.status_code == 200 and original.content == raw.read_bytes()

        tasks = view.directory / "tasks.sqlite3"
        with closing(sqlite3.connect(tasks)) as db, db:
            db.execute(f"UPDATE {table} SET {column}=? WHERE task_id=?", (changed, admission.task_id))
        preserved = tuple(view.directory / f"{domain}.sqlite3" for domain in ("static", "dynamic", "tasks", "history")) + (raw, receipt)
        before = tuple(path.read_bytes() for path in preserved)

        rejected = client.get(endpoint, params=params, headers=headers)
        assert rejected.status_code == 403
        assert read_collection_raw_evidence(view, admission.task_id)[1:] == (original.content, receipt.read_bytes())
        assert tuple(path.read_bytes() for path in preserved) == before


@pytest.mark.parametrize("target, limit", [("raw", 4 * 1024 * 1024), ("receipt", 4096)])
def test_collection_raw_read_is_bounded_before_allocation(collection_raw_pair, monkeypatch, target, limit):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw
    view, admission, raw, receipt = collection_raw_pair
    oversized = raw if target == "raw" else receipt
    with oversized.open("ab") as stream:
        stream.truncate(32 * 1024 * 1024)
    real_open = Path.open
    reads = []

    class RecordingReader:
        def __init__(self, file):
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.file.close()

        def read(self, size=-1):
            reads.append(size)
            # Fail immediately instead of allocating an unbounded buffer if
            # the implementation ever regresses to read_bytes().
            assert size == limit + 1
            return self.file.read(size)

    def open_recorded(path, *args, **kwargs):
        file = real_open(path, *args, **kwargs)
        return RecordingReader(file) if path == oversized and args and args[0] == "rb" else file

    monkeypatch.setattr(Path, "open", open_recorded)
    with pytest.raises(ValueError, match="exceeds its byte limit"):
        read_collection_raw(view, admission.task_id)
    assert reads == [limit + 1]


def test_collection_raw_rejects_receipt_redirect_even_if_digest_matches(collection_raw_pair, tmp_path):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw
    view, admission, _, receipt = collection_raw_pair
    outside = tmp_path / "outside.receipt"
    outside.write_bytes(receipt.read_bytes())
    receipt.unlink()
    try:
        receipt.symlink_to(outside)
    except OSError:
        pytest.skip("creating test symlinks is unavailable on this platform")
    with pytest.raises(ValueError, match="receipt is missing or redirected"):
        read_collection_raw(view, admission.task_id)


def test_collection_history_and_raw_reject_row_with_wrong_site(collection_raw_pair):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw
    view, admission, _, _ = collection_raw_pair
    with closing(sqlite3.connect(view.directory / "history.sqlite3")) as db, db:
        db.execute("UPDATE collection_history_index SET site_id=2 WHERE task_id=?", (admission.task_id,))
    with pytest.raises(ValueError, match="differs from the active site"):
        read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5)
    with pytest.raises(ValueError, match="differs from the active site"):
        read_collection_raw(view, admission.task_id)


@pytest.mark.parametrize("task_digest", [None, "f" * 64])
def test_exact_finite_raw_readback_requires_matching_tasks_receipt(collection_raw_pair, monkeypatch, task_digest):
    from contextlib import ExitStack
    from types import SimpleNamespace

    from netconsole.backend import v2_product_finite_collection_readback as finite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task

    view, admission, raw, receipt = collection_raw_pair
    item = read_collection_history_task(view, admission.task_id)
    proof = finite.ExactFiniteCollectionReadback(
        admission, ("1" * 32, "2" * 32), item.outcome, item.fact_count, item.raw_receipt_sha256,
        "3" * 32, item.raw_file_id, item.receipt_file_id, item.raw_locator,
    )
    native_ids = {raw.parent: proof.raw_directory_id, raw: proof.raw_file_id, receipt: proof.receipt_file_id}
    monkeypatch.setattr(finite, "pin_collection_indexes", lambda *_args, **_kwargs: proof.index_ids)
    monkeypatch.setattr(finite, "_pin_raw_object", lambda _root, path, _held, **_kwargs: (path, native_ids.get(path)))
    root = SimpleNamespace(api=SimpleNamespace(
        snapshot_length=lambda path, _limit: path.stat().st_size,
        read_snapshot=lambda path, size: path.read_bytes()[:size],
    ))
    with ExitStack() as held:
        verified = finite.read_exact_finite_collection(root, view, held, proof=proof, forbidden_ids=())
        assert verified.item == item and verified.payload == raw.read_bytes()

    tasks = view.directory / "tasks.sqlite3"
    with closing(sqlite3.connect(tasks)) as db, db:
        db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",
                   (task_digest, admission.task_id))
    preserved = (tasks, view.directory / "history.sqlite3", raw, receipt)
    before = tuple(path.read_bytes() for path in preserved)

    with ExitStack() as held, pytest.raises(PermissionError, match="terminal Tasks and History evidence differs"):
        finite.read_exact_finite_collection(root, view, held, proof=proof, forbidden_ids=())

    assert tuple(path.read_bytes() for path in preserved) == before


def test_exact_completed_receipt_retry_restores_missing_history_index(collection_raw_pair):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_raw

    view, admission, raw, receipt_path = collection_raw_pair
    with closing(sqlite3.connect(view.directory / "history.sqlite3")) as db, db:
        original = db.execute(
            "SELECT * FROM collection_history_index WHERE task_id=?", (admission.task_id,),
        ).fetchone()
        assert original is not None
        db.execute("DELETE FROM collection_history_index WHERE task_id=?", (admission.task_id,))

    assert read_collection_history_task(view, admission.task_id) is None

    finish_collection_task(
        view, admission, outcome="OBSERVED", fact_count=original[11],
        raw_receipt_sha256=original[12], raw_file_id=original[13], receipt_file_id=original[14],
        raw_locator=original[15], observed_at_ns=original[9] + 100,
    )

    restored = read_collection_history_task(view, admission.task_id)
    assert restored == type(restored)(*original)
    assert restored.observed_at_ns == original[9]
    assert receipt_path.read_bytes()
    assert read_collection_raw(view, admission.task_id) == (restored, raw.read_bytes())
    with closing(sqlite3.connect(view.directory / "tasks.sqlite3")) as db:
        assert db.execute(
            "SELECT state,outcome,completed_at_ns FROM tasks JOIN collection_admissions USING(task_id) WHERE task_id=?",
            (admission.task_id,),
        ).fetchone() == ("COMPLETED", "OBSERVED", original[9])


@pytest.mark.parametrize("change", [
    {"fact_count": None},
    {"raw_file_id": None},
    {"raw_receipt_sha256": "f" * 64},
    {"raw_locator": "switch_lldp/session-9001/2.raw"},
    {"admission": "wrong_generation"},
])
def test_completed_receipt_retry_refuses_missing_or_conflicting_proof(collection_raw_pair, change):
    view, admission, _, _ = collection_raw_pair
    with closing(sqlite3.connect(view.directory / "history.sqlite3")) as db, db:
        original = db.execute(
            "SELECT * FROM collection_history_index WHERE task_id=?", (admission.task_id,),
        ).fetchone()
        assert original is not None
        db.execute("DELETE FROM collection_history_index WHERE task_id=?", (admission.task_id,))

    kwargs = dict(
        outcome="OBSERVED", fact_count=original[11], raw_receipt_sha256=original[12],
        raw_file_id=original[13], receipt_file_id=original[14], raw_locator=original[15],
        observed_at_ns=original[9] + 100,
    )
    target = admission
    if change.get("admission") == "wrong_generation":
        target = replace(admission, generation_id=admission.generation_id + 1)
    else:
        kwargs.update(change)

    with pytest.raises(ValueError):
        finish_collection_task(view, target, **kwargs)

    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
    assert read_collection_history_task(view, admission.task_id) is None
    with closing(sqlite3.connect(view.directory / "tasks.sqlite3")) as db:
        assert db.execute(
            "SELECT state,outcome,completed_at_ns FROM tasks JOIN collection_admissions USING(task_id) WHERE task_id=?",
            (admission.task_id,),
        ).fetchone() == ("COMPLETED", "OBSERVED", original[9])



def test_collection_history_cursor_preserves_equal_timestamp_tasks_without_duplicates(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    tasks = []
    for stamp, device in [(21, 4), (21, 4), (22, 4), (21, 4), (21, 99), (23, 4)]:
        admission = admit_collection_task(
            view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
            device_id=device, address_id=5, role="PRIMARY", admitted_at_ns=20,
        )
        transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
        finish_collection_task(view, admission, outcome="FAILED", error_code="fixture", observed_at_ns=stamp)
        tasks.append(admission)
    scope = dict(operation="SWITCH_LLDP", device_id=4, address_id=5, before_observed_at_ns=23, limit=2)
    first = read_collection_history(view, **scope, after_observed_at_ns=21)
    assert [item.task_id for item in first] == [tasks[0].task_id, tasks[1].task_id]
    second = read_collection_history(view, **scope, after_observed_at_ns=first[-1].observed_at_ns, after_task_id=first[-1].task_id)
    assert [item.task_id for item in second] == [tasks[3].task_id, tasks[2].task_id]
    assert read_collection_history(view, **scope, after_observed_at_ns=second[-1].observed_at_ns,
                                   after_task_id=second[-1].task_id) == ()
    # Initial-page contract is still inclusive; no silent behavior change for
    # the existing time-range export and collection callers without cursors.
    assert read_collection_history(view, **scope, after_observed_at_ns=21) == first
    for stamp, task in [(21, tasks[4].task_id), (22, tasks[1].task_id), (21, 999)]:
        with pytest.raises(ValueError, match="cursor is outside"):
            read_collection_history(view, **scope, after_observed_at_ns=stamp, after_task_id=task)
    with pytest.raises(ValueError, match="requires an observed timestamp"):
        read_collection_history(view, **scope, after_task_id=tasks[0].task_id)


def test_collection_history_lookahead_is_internal_and_keeps_public_limit_bounded(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    for index in range(101):
        admission = admit_collection_task(
            view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
            device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
        )
        transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
        finish_collection_task(view, admission, outcome="FAILED", error_code="fixture", observed_at_ns=21 + index)

    scope = dict(operation="SWITCH_LLDP", device_id=4, address_id=5, limit=100)
    assert len(read_collection_history(view, **scope)) == 100
    assert len(read_collection_history(view, **scope, include_lookahead=True)) == 101
    with pytest.raises(ValueError, match="bounded collection History page required"):
        read_collection_history(view, **{**scope, "limit": 101})


def test_collection_history_can_filter_one_exact_session(collection_site):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    sessions = []
    for session_id in (7001, 7002):
        admission = admit_collection_task(
            view, operation="SWITCH_LLDP", session_id=session_id, source_id=2, generation_id=3,
            device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
        )
        transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
        finish_collection_task(view, admission, outcome="FAILED", error_code="fixture", observed_at_ns=21)
        sessions.append(admission)

    rows = read_collection_history(view, operation="SWITCH_LLDP", device_id=4, address_id=5, collection_id=7002)
    assert [row.task_id for row in rows] == [sessions[1].task_id]



@pytest.mark.parametrize("terminal", [False, True])
def test_collection_transaction_rolls_back_if_lease_ends_after_admission_check(collection_site, monkeypatch, terminal):
    from netconsole.repositories import v2_persistent_collection_tasks as collection
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    real_require = collection._require_committed_admission

    def end_lease_after_scope_check(db, candidate):
        real_require(db, candidate)
        view.closed.set()

    monkeypatch.setattr(collection, "_require_committed_admission", end_lease_after_scope_check)
    with pytest.raises(ValueError, match="lease ended before commit"):
        if terminal:
            finish_collection_task(view, admission, outcome="FAILED", error_code="fixture", observed_at_ns=21)
        else:
            transition_collection_task(view, admission, expected="RUNNING", state="CANCELLED")
    # Both writable domains must retain the same pre-attempt state. No lower
    # runtime permission or new Root lease is used to continue the attempt.
    cold = _ReadOnlySite(collection_site.directory, 1, Event())
    assert read_collection_history(cold, operation="SWITCH_LLDP", device_id=4, address_id=5) == ()
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state,outcome,completed_at_ns FROM tasks JOIN collection_admissions USING(task_id)").fetchone() == ("RUNNING", None, None)



def test_static_only_collection_lease_cannot_read_or_modify_unadmitted_domains(collection_raw_pair):
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_raw_evidence, read_collection_task, read_collection_history_task,
    )
    whole, admission, raw, receipt = collection_raw_pair
    static = _ReadOnlySite(whole.directory, whole.site_id, Event(), domains=("static",))
    tasks = _ReadOnlySite(whole.directory, whole.site_id, Event(), domains=("tasks",))
    history = _ReadOnlySite(whole.directory, whole.site_id, Event(), domains=("history",))
    before = tuple((whole.directory / f"{name}.sqlite3").read_bytes() for name in ("tasks", "history"))
    for action in (
        lambda: read_collection_task(static, admission.task_id),
        lambda: read_collection_history(static, operation="SWITCH_LLDP", device_id=4, address_id=5),
        lambda: read_collection_raw_evidence(static, admission.task_id),
        lambda: read_collection_history_task(static, admission.task_id),
        lambda: admit_collection_task(static, operation="SWITCH_LLDP", session_id=None, source_id=2,
                                      generation_id=3, device_id=4, address_id=5, role="PRIMARY"),
        lambda: transition_collection_task(static, admission, expected="RUNNING", state="FAILED"),
        lambda: finish_collection_task(static, admission, outcome="OBSERVED", fact_count=1),
        lambda: finish_collection_task(tasks, admission, outcome="OBSERVED", fact_count=1),
        lambda: read_collection_task(history, admission.task_id),
        lambda: read_collection_raw_evidence(tasks, admission.task_id),
    ):
        with pytest.raises(ValueError, match="domain is not admitted"):
            action()
    # A separately admitted domain (the real caller still must pin its native
    # file identity) can read only its own persisted evidence, unchanged.
    assert read_collection_task(tasks, admission.task_id).state == "COMPLETED"
    indexed = read_collection_history(history, operation="SWITCH_LLDP", device_id=4, address_id=5)
    assert indexed[0].task_id == admission.task_id
    assert read_collection_history_task(history, admission.task_id) == indexed[0]
    assert read_collection_history_task(history, 999) is None
    assert read_collection_raw_evidence(history, admission.task_id) == (indexed[0], raw.read_bytes(), receipt.read_bytes())
    assert tuple((whole.directory / f"{name}.sqlite3").read_bytes() for name in ("tasks", "history")) == before



def test_exact_collection_history_read_includes_terminal_without_raw(collection_site):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_raw_evidence
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    assert read_collection_history_task(view, admission.task_id) is None
    finish_collection_task(view, admission, outcome="FAILED", observed_at_ns=21)
    item = read_collection_history_task(view, admission.task_id)
    assert item.task_id == admission.task_id and item.session_id == admission.session_id
    assert item.outcome == "FAILED" and item.raw_locator is None
    with pytest.raises(LookupError, match="no committed Raw evidence"):
        read_collection_raw_evidence(view, admission.task_id)


def test_formal_collection_history_http_composite_cursor_is_exact_and_closed_scope_only(collection_site, monkeypatch):
    from contextlib import contextmanager
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as backend

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    tasks = []
    for stamp, device in [(21, 4), (21, 4), (22, 4), (21, 4), (21, 99), (23, 4)]:
        admission = admit_collection_task(
            view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
            device_id=device, address_id=5, role="PRIMARY", admitted_at_ns=20,
        )
        finish_collection_task(view, admission, outcome="FAILED", error_code="isolated-fixture", observed_at_ns=stamp)
        tasks.append(str(admission.task_id))

    @contextmanager
    def held(_enrollment):
        yield view

    monkeypatch.setattr(backend, "open_pinned_catalog_scope", held)
    token = "synthetic-desktop-session-pagination-12345"
    launch = "a" * 32
    scope = {"site_id":"1", "requested_launch_id":launch, "operation":"SWITCH_LLDP",
             "device_id":"4", "address_id":"5", "after_observed_at_ns":"21",
             "before_observed_at_ns":"23", "limit":"2"}
    enrollment = backend.TrustedV2CatalogEnrollment(view.directory.parent, 1, "b" * 64)
    endpoint = "/api/v2/integer/collection-history"
    headers = {"x-netconsole-session":token}
    with backend.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch) as app, TestClient(app) as client:
        assert client.get(endpoint, params=scope).status_code == 401
        response = client.get(endpoint, params=scope, headers=headers)
        assert response.status_code == 200
        payload = response.json()
        first = payload["items"]
        assert [str(item["task_id"]) for item in first] == tasks[:2]
        assert payload["next_cursor"] == {
            "observed_at_ns": first[-1]["observed_at_ns"],
            "task_id": first[-1]["task_id"],
        }
        # The public page cap remains 100 while the History route may read one
        # internal lookahead row to decide whether a cursor is needed.
        hundred = client.get(endpoint, params=scope | {"limit": "100"}, headers=headers)
        assert hundred.status_code == 200
        assert len(hundred.json()["items"]) == 4
        exact = client.get(endpoint, params=scope | {"collection_id": first[0]["session_id"]}, headers=headers)
        assert exact.status_code == 200
        assert [item["task_id"] for item in exact.json()["items"]] == [first[0]["task_id"]]
        cursor = {**scope, "after_observed_at_ns":first[-1]["observed_at_ns"], "after_task_id":first[-1]["task_id"]}
        response = client.get(endpoint, params=cursor, headers=headers)
        assert response.status_code == 200
        payload = response.json()
        second = payload["items"]
        assert [str(item["task_id"]) for item in second] == [tasks[3], tasks[2]]
        assert payload["next_cursor"] is None
        cursor = {**scope, "after_observed_at_ns":second[-1]["observed_at_ns"], "after_task_id":second[-1]["task_id"]}
        assert client.get(endpoint, params=cursor, headers=headers).json()["items"] == []
        for changes in ({"after_task_id":tasks[4]}, {"after_task_id":tasks[0],"after_observed_at_ns":"22"},
                        {"after_task_id":"0"}, {"after_task_id":"01"}, {"after_task_id":tasks[0],"after_observed_at_ns":"0"},
                        {"after_task_id":"9223372036854775808"}):
            assert client.get(endpoint, params=scope | changes, headers=headers).status_code == 400
        assert client.get(endpoint, params=list(scope.items())+[("after_task_id", tasks[0]), ("after_task_id", tasks[1])],
                          headers=headers).status_code == 400
        assert client.get(endpoint, params=cursor | {"site_id":"2"}, headers=headers).status_code == 409
    view = _ReadOnlySite(collection_site.directory, 1, Event(), domains=("static",))
    with backend.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch) as app, TestClient(app) as client:
        assert client.get(endpoint, params=cursor, headers=headers).status_code == 403


def test_formal_collection_history_http_rejects_tasks_history_terminal_mismatch(collection_site, monkeypatch):
    from contextlib import contextmanager
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as backend

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    finish_collection_task(view, admission, outcome="FAILED", error_code="isolated-fixture", observed_at_ns=21)
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=?", (admission.task_id,))

    @contextmanager
    def held(_enrollment):
        yield view

    monkeypatch.setattr(backend, "open_pinned_catalog_scope", held)
    token, launch = "synthetic-desktop-session-mismatch-12345", "d" * 32
    enrollment = backend.TrustedV2CatalogEnrollment(view.directory.parent, 1, "e" * 64)
    endpoint = "/api/v2/integer/collection-history"
    params = {"site_id": "1", "requested_launch_id": launch, "operation": "SWITCH_LLDP",
              "device_id": "4", "address_id": "5"}
    with backend.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch) as app, TestClient(app) as client:
        response = client.get(endpoint, params=params, headers={"x-netconsole-session": token})
    assert response.status_code == 403


def test_formal_collection_task_status_rejects_tasks_history_terminal_mismatch(collection_site, monkeypatch):
    from contextlib import contextmanager
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as backend

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    raw_path = collection_site.directory / "raw" / "switch_lldp" / f"session-{admission.session_id}" / "1.raw"
    raw_path.parent.mkdir(parents=True)
    raw_path.write_bytes(b"committed switch evidence")
    receipt = json.dumps({"kind": "switch-lldp", "raw_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()},
                         separators=(",", ":")).encode()
    raw_path.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(
        view, admission, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=hashlib.sha256(receipt).hexdigest(),
        raw_file_id="b" * 32, receipt_file_id="c" * 32,
        raw_locator=f"switch_lldp/session-{admission.session_id}/1.raw", observed_at_ns=21,
    )
    with closing(sqlite3.connect(collection_site.directory / "history.sqlite3")) as db, db:
        db.execute("UPDATE collection_history_index SET outcome='FAILED' WHERE task_id=?", (admission.task_id,))

    @contextmanager
    def held(_enrollment):
        yield view

    monkeypatch.setattr(backend, "open_pinned_catalog_scope", held)
    token, launch = "synthetic-desktop-session-task-mismatch-12345", "f" * 32
    enrollment = backend.TrustedV2CatalogEnrollment(view.directory.parent, 1, "e" * 64)
    endpoint = f"/api/v2/integer/collection-tasks/{admission.task_id}"
    params = {"site_id": "1", "requested_launch_id": launch}
    with backend.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch) as app, TestClient(app) as client:
        response = client.get(endpoint, params=params, headers={"x-netconsole-session": token})
    assert response.status_code == 403


def test_completed_heartbeat_exact_locator_index_and_bounded_old_root_fallback(collection_site):
    from netconsole.repositories.v2_integer_foundation import _COLLECTION_HISTORY_RAW_LOCATOR_DDL
    from netconsole.repositories.v2_persistent_collection_tasks import read_completed_heartbeat_raw_binding

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    scope = dict(run_id=9, sequence=1, source_id=2, generation_id=3,
                 device_id=4, address_id=5, role="PRIMARY", receipt_sha256="a"*64)
    task = admit_collection_task(view, operation="HEARTBEAT", session_id=None, source_id=2, generation_id=3,
                                 device_id=4, address_id=5, role="PRIMARY")
    transition_collection_task(view, task, expected="ADMITTED", state="RUNNING")
    finish_collection_task(view, task, outcome="OBSERVED", fact_count=1, raw_receipt_sha256="a"*64,
                           raw_file_id="b"*32, receipt_file_id="c"*32, raw_locator="heartbeat/run-9/1.raw")
    assert read_completed_heartbeat_raw_binding(view, **scope).task_id == task.task_id
    path = collection_site.directory / "history.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        plan = db.execute("EXPLAIN QUERY PLAN SELECT task_id FROM collection_history_index "
                          "INDEXED BY collection_history_raw_locator WHERE raw_locator=? LIMIT 2",
                          ("heartbeat/run-9/1.raw",)).fetchall()
        assert "SEARCH" in str(plan) and "collection_history_raw_locator" in str(plan)
        db.execute("DROP INDEX collection_history_raw_locator")
    # No implicit DDL on read of an existing root.
    before = path.read_bytes()
    assert read_completed_heartbeat_raw_binding(view, **scope).task_id == task.task_id
    assert path.read_bytes() == before
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE INDEX collection_history_raw_locator ON collection_history_index(task_id)")
    with pytest.raises(ValueError, match="canonical"):
        read_completed_heartbeat_raw_binding(view, **scope)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP INDEX collection_history_raw_locator")
        db.execute(_COLLECTION_HISTORY_RAW_LOCATOR_DDL)
        # Different target sharing the same file locator is also ambiguous.
        db.execute("INSERT INTO collection_history_index SELECT task_id+100,session_id+100,site_id,operation,"
                   "source_id,generation_id,device_id+100,address_id,role,observed_at_ns,outcome,fact_count,"
                   "raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator FROM collection_history_index WHERE task_id=?",
                   (task.task_id,))
    with pytest.raises(PermissionError, match="unique"):
        read_completed_heartbeat_raw_binding(view, **scope)


def test_confirm_exact_native_drain_preserves_original_raw_and_failure_evidence(collection_site):
    from netconsole.repositories.v2_persistent_collection_tasks import (
        confirm_collection_drain, read_collection_task, read_collection_history_task,
    )
    view = _ReadOnlySite(collection_site.directory,1,Event())
    admission=admit_collection_task(view,operation="SWITCH_LLDP",session_id=8,source_id=1,generation_id=2,
        device_id=3,address_id=4,role="PRIMARY",admitted_at_ns=10)
    transition_collection_task(view,admission,expected="ADMITTED",state="DISPATCH_CLAIMED")
    transition_collection_task(view,admission,expected="DISPATCH_CLAIMED",state="RUNNING")
    finish_collection_task(view,admission,outcome="DRAIN_UNCONFIRMED",error_code="HOST_CLOSE_UNCONFIRMED",
        raw_receipt_sha256="a"*64,raw_file_id="b"*32,receipt_file_id="c"*32,
        raw_locator="switch_lldp/session-8/1.raw",observed_at_ns=20)
    original=read_collection_history_task(view,admission.task_id)
    with pytest.raises(ValueError):
        confirm_collection_drain(view,admission,confirmed_at_ns=19)
    with pytest.raises(ValueError):
        confirm_collection_drain(view,replace(admission,device_id=9),confirmed_at_ns=25)
    assert read_collection_task(view,admission.task_id).state=="DRAIN_UNCONFIRMED"
    assert confirm_collection_drain(view,admission,confirmed_at_ns=25)==25
    assert confirm_collection_drain(view,admission,confirmed_at_ns=30)==25
    now=read_collection_history_task(view,admission.task_id)
    assert now==replace(original,outcome="FAILED")
    task=read_collection_task(view,admission.task_id)
    assert (task.state,task.outcome,task.fact_count,task.completed_at_ns)==("FAILED","FAILED",None,20)
    with sqlite3.connect(collection_site.directory/"tasks.sqlite3") as db:
        assert db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?",(admission.task_id,)).fetchone()==(
            "HOST_CLOSE_UNCONFIRMED;CONFIRMED_25",)


def test_bounded_exact_tasks_snapshot_matches_individual_reads_without_filling_missing_ids(collection_site):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task,read_collection_tasks
    view=_ReadOnlySite(collection_site.directory,1,Event())
    admissions=[admit_collection_task(view,operation="FIT_AP_OPTICAL",session_id=None,source_id=2,generation_id=3,
        device_id=4,address_id=5,role="BACKUP") for _ in range(3)]
    finish_collection_task(view,admissions[0],outcome="FAILED",error_code="fixture")
    transition_collection_task(view,admissions[1],expected="ADMITTED",state="DISPATCH_CLAIMED")
    transition_collection_task(view,admissions[1],expected="DISPATCH_CLAIMED",state="RUNNING")
    requested=[admissions[2].task_id,9999,admissions[1].task_id,admissions[0].task_id]
    expected={task_id:status for task_id in requested if (status:=read_collection_task(view,task_id)) is not None}
    assert read_collection_tasks(view,requested)==expected
    assert read_collection_tasks(view,[])=={}
    for invalid in ([admissions[0].task_id]*2,[True],[0],[str(admissions[0].task_id)],list(range(1,130))):
        with pytest.raises(ValueError):
            read_collection_tasks(view,invalid)
    no_tasks=_ReadOnlySite(collection_site.directory,1,Event(),domains=("static",))
    with pytest.raises((ValueError,PermissionError)):
        read_collection_tasks(no_tasks,requested)
    view.closed.set()
    with pytest.raises((ValueError,PermissionError)):
        read_collection_tasks(view,requested)


@pytest.mark.parametrize("damage", ["terminal_state", "session_source", "partial_raw"])
def test_bounded_tasks_snapshot_rejects_corrupt_terminal_and_session_evidence(collection_site, damage):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    finish_collection_task(view, admission, outcome="FAILED", error_code="fixture", observed_at_ns=21)

    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db, db:
        if damage == "terminal_state":
            db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=?", (admission.task_id,))
        elif damage == "session_source":
            db.execute("UPDATE sessions SET source_id=99 WHERE session_id=?", (admission.session_id,))
        else:
            db.execute("UPDATE collection_admissions SET raw_file_id=? WHERE task_id=?", ("a" * 32, admission.task_id))

    with pytest.raises(ValueError):
        read_collection_tasks(view, (admission.task_id,))


@pytest.mark.parametrize("column,value", [
    ("raw_receipt_sha256", "a" * 64),
    ("raw_file_id", "b" * 32),
    ("receipt_file_id", "c" * 32),
    ("raw_locator", "heartbeat/run-9/1.raw"),
    ("error_code", "partial-terminal-write"),
    ("source_id", 8),
    ("generation_id", 9),
])
def test_pending_heartbeat_recovery_rejects_partial_or_mismatched_tasks_evidence(collection_site, column, value):
    from netconsole.repositories.v2_persistent_collection_tasks import read_pending_heartbeat_recovery_page

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="HEARTBEAT", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=100,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db, db:
        db.execute(f"UPDATE collection_admissions SET {column}=? WHERE task_id=?", (value, admission.task_id))

    with pytest.raises(PermissionError, match="partial terminal or mismatched identity"):
        read_pending_heartbeat_recovery_page(view, source_id=2, generation_id=3, before_session_id=None)


@pytest.mark.parametrize("column,value", [("source_id", 8), ("generation_id", 9)])
def test_pending_heartbeat_recovery_rejects_session_identity_mismatch(collection_site, column, value):
    from netconsole.repositories.v2_persistent_collection_tasks import read_pending_heartbeat_recovery_page

    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="HEARTBEAT", session_id=None, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="PRIMARY", admitted_at_ns=100,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="RUNNING")
    with closing(sqlite3.connect(collection_site.directory / "tasks.sqlite3")) as db, db:
        db.execute(f"UPDATE sessions SET {column}=? WHERE session_id=?", (value, admission.session_id))

    with pytest.raises(PermissionError, match="partial terminal or mismatched identity"):
        read_pending_heartbeat_recovery_page(view, source_id=2, generation_id=3, before_session_id=None)
