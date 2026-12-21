"""Isolated integer Heartbeat admission, owned Raw, and native TEST proof."""

from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from threading import Event
from weakref import ref

import pytest

from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_integer_foundation import IntegerSite, _build_integer_site, initialize_integer_site
from netconsole.repositories.v2_integer_heartbeat_test import (
    HeartbeatClaim, IntegerHeartbeatTestScope, require_heartbeat_test_claim,
)
from netconsole.services.ground_unattended import heartbeat_v2 as heartbeat
from netconsole.storage.v2_integer_heartbeat_test import read_integer_heartbeat_test_raw

_STAMP = "2026-01-01T00:00:00.000+00:00"


@pytest.fixture
def scope(tmp_path, monkeypatch):
    for key, value in (
        ("NETCONSOLE_RUNTIME_MODE", "test"), ("NETCONSOLE_STORAGE_MODE", "isolated_test"),
        ("NETCONSOLE_COLLECTION_MODE", "disabled"), ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    site = initialize_integer_site(tmp_path, 801)
    device = site.register_device("synthetic MR", kind="mr")
    address = site.register_management_address(device, "PRIMARY", "127.0.0.1")
    source = site.register_source("synthetic-typed-heartbeat")
    generation = site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source, generation, 1), device)
    with closing(site._open("tasks", writable=True)) as db, db:
        task = db.execute("INSERT INTO tasks(state) VALUES (?)", (HeartbeatClaim.ADMITTED,)).lastrowid
        session = db.execute(
            "INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,?)", (task, source, generation),
        ).lastrowid
    return site, IntegerHeartbeatTestScope(site.site_id, task, session, source, generation, device, address, "PRIMARY")


def _payload(sequence, *, host="127.0.0.1"):
    return (json.dumps({
        "resp": {
            "host": host, "seq": sequence, "size": 64, "rtt": 0.125,
            "probe_timing": {"planned_ns": 1000, "send_started_ns": 1010, "send_returned_ns": 1020,
                             "deadline_ns": 1_000_001_010, "event_ns": 1100, "skipped_slots": 0},
        },
    }) + "\n").encode()


def _synthetic_runner(persist, **_options):
    for ordinal in range(3):
        persist(_payload(ordinal), _STAMP, 1000)


def _use_synthetic(monkeypatch, driver=_synthetic_runner):
    # Linux proves the real SQLite/Raw owner; no runtime switch exposes this replacement.
    monkeypatch.setattr(heartbeat, "_require_windows_loopback_runner", lambda: None)
    monkeypatch.setattr(heartbeat, "run_windows_test_heartbeat_loopback", driver)


def _raw_path(site, scope):
    return site.directory / "raw" / "heartbeat" / f"task-{scope.task_id}-session-{scope.session_id}" / "capture.raw"


def test_typed_integer_owner_proves_complete_receipts_before_cold_readback(scope, monkeypatch):
    site, request = scope
    _use_synthetic(monkeypatch)
    result = heartbeat.capture_windows_test_integer_heartbeat(site, request)
    assert result.raw == b"".join(_payload(i) for i in range(3))
    assert [row.sha256 for row in result.receipts] == [sha256(_payload(i)).hexdigest() for i in range(3)]
    assert read_integer_heartbeat_test_raw(site, request) == result
    facts = heartbeat.read_verified_integer_heartbeat_test_facts(site, request)
    assert [row[1] for row in facts] == [receipt.sha256 for receipt in result.receipts]
    assert [row[4] for row in facts] == ["REPLY"] * 3
    assert all(row[2] == _STAMP and row[7:12] == (1000, 1010, 1020, 1_000_001_010, 1100) for row in facts)
    with pytest.raises(PermissionError):
        read_integer_heartbeat_test_raw(site, replace(request, site_id=802))
    with pytest.raises(PermissionError):
        heartbeat.capture_windows_test_integer_heartbeat(site, request)
    with _raw_path(site, request).open("ab") as raw:
        raw.write(b"unconfirmed tail")
    with pytest.raises(ValueError, match="unconfirmed tail"):
        read_integer_heartbeat_test_raw(site, request)


@pytest.mark.parametrize("fault", ("wrong-site", "wrong-role", "stale-generation", "quick-ping-task"))
def test_unadmitted_or_stale_input_cannot_reach_raw_or_runner(scope, monkeypatch, fault):
    site, request = scope
    _use_synthetic(monkeypatch, lambda *_a, **_kw: pytest.fail("unauthorized runner was called"))
    if fault == "wrong-site":
        request = replace(request, site_id=802)
    elif fault == "wrong-role":
        request = replace(request, role="BACKUP")
    elif fault == "stale-generation":
        site.enroll_source_generation(request.source_id)
    else:
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE tasks SET state='ADMITTED' WHERE task_id=?", (request.task_id,))
    with pytest.raises(PermissionError):
        heartbeat.capture_windows_test_integer_heartbeat(site, request)
    assert not _raw_path(site, request).exists()


@pytest.mark.parametrize("fault", ("cancel", "failed-complete", "mismatched-native-record"))
def test_incomplete_or_failed_claim_preserves_raw_but_never_reads_as_complete(scope, monkeypatch, fault):
    site, request = scope
    stop = Event()
    expected = _payload(0)

    def capture(persist, **_options):
        persist(_payload(0), _STAMP, 1000)
        if fault == "cancel":
            stop.set()
        elif fault == "mismatched-native-record":
            persist(_payload(1, host="wrong-host"), _STAMP, 1000)
        else:
            persist(_payload(1), _STAMP, 1000)
            persist(_payload(2), _STAMP, 1000)

    _use_synthetic(monkeypatch, capture)
    mark = heartbeat.finish_heartbeat_test_claim

    def refuse_completion(site, request, state):
        if state is HeartbeatClaim.COMPLETED:
            raise RuntimeError("injected final commit failure")
        return mark(site, request, state)

    monkeypatch.setattr(heartbeat, "finish_heartbeat_test_claim", refuse_completion)
    error = {
        "cancel": heartbeat.HeartbeatLoopbackCancelled,
        "failed-complete": RuntimeError,
        "mismatched-native-record": ValueError,
    }[fault]
    with pytest.raises(error):
        heartbeat.capture_windows_test_integer_heartbeat(site, request, stop_event=stop)
    state = HeartbeatClaim.CANCELLED if fault == "cancel" else HeartbeatClaim.FAILED
    require_heartbeat_test_claim(site, request, state)
    evidence = _raw_path(site, request).read_bytes()
    if fault == "failed-complete":
        expected += _payload(1) + _payload(2)
    elif fault == "mismatched-native-record":
        expected += _payload(1, host="wrong-host")
    assert evidence == expected
    with pytest.raises(PermissionError):
        read_integer_heartbeat_test_raw(site, request)
    with pytest.raises(PermissionError):
        heartbeat.read_verified_integer_heartbeat_test_facts(site, request)
    with pytest.raises(PermissionError):
        heartbeat.read_verified_integer_heartbeat_test_history(site, request)
    with closing(site._open("history")) as db:
        expected_staged = 3 if fault == "failed-complete" else 0
        assert db.execute("SELECT COUNT(*) FROM heartbeat_test_facts_v1").fetchone() == (expected_staged,)
    with pytest.raises(PermissionError):
        heartbeat.capture_windows_test_integer_heartbeat(site, request)


@pytest.mark.parametrize("fault", ("missing-history", "bad-history", "changed-raw", "cancel-after-commit"))
def test_terminal_completion_requires_closed_readback_and_final_stop_check(scope, monkeypatch, fault):
    site, request = scope
    stop = Event()
    _use_synthetic(monkeypatch)
    publish = heartbeat.publish_heartbeat_test_history
    before = b"".join(_payload(n) for n in range(3))

    def publish_then_fault(site, request, facts):
        with pytest.raises(PermissionError):
            heartbeat.read_verified_integer_heartbeat_test_facts(site, request)
        if fault == "missing-history":
            return
        publish(site, request, facts)
        if fault == "bad-history":
            with closing(site._open("history", writable=True)) as db, db:
                db.execute("UPDATE heartbeat_test_facts_v1 SET rtt_ms=0.25 WHERE probe_sequence=0")
        elif fault == "changed-raw":
            with _raw_path(site, request).open("ab") as raw:
                raw.write(b"unconfirmed tail")
        elif fault == "cancel-after-commit":
            stop.set()

    monkeypatch.setattr(heartbeat, "publish_heartbeat_test_history", publish_then_fault)
    cancelled = fault == "cancel-after-commit"
    with pytest.raises(heartbeat.HeartbeatLoopbackCancelled if cancelled else ValueError):
        heartbeat.capture_windows_test_integer_heartbeat(site, request, stop_event=stop)
    require_heartbeat_test_claim(
        site, request, HeartbeatClaim.CANCELLED if cancelled else HeartbeatClaim.FAILED,
    )
    assert _raw_path(site, request).read_bytes() == (
        before + b"unconfirmed tail" if fault == "changed-raw" else before
    )
    with pytest.raises(PermissionError):
        heartbeat.read_verified_integer_heartbeat_test_facts(site, request)


def test_missing_test_history_feature_fails_before_claim_or_raw(scope, monkeypatch):
    site, request = scope
    with closing(site._open("history", writable=True)) as db, db:
        db.execute("DROP TABLE heartbeat_test_facts_v1")
    _use_synthetic(monkeypatch, lambda *_a, **_kw: pytest.fail("unsupported History ran the capture"))
    with pytest.raises(ValueError, match="History feature"):
        heartbeat.capture_windows_test_integer_heartbeat(site, request)
    require_heartbeat_test_claim(site, request, HeartbeatClaim.ADMITTED)
    assert not _raw_path(site, request).exists()


def test_normal_default_four_store_builder_does_not_provision_test_heartbeat_facts(scope):
    site, _ = scope
    staged = site.root / "802"
    staged.mkdir()
    _build_integer_site(staged, 802)  # Same default arguments as the persistent stage operator.
    neighboring = IntegerSite(site.root, 802)
    with closing(neighboring._open("history")) as db:
        names = {name for (name,) in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    assert "device_events" in names
    assert "heartbeat_test_facts_v1" not in names


def test_heartbeat_history_distinguishes_timeout_and_rechecks_native_digest(scope, monkeypatch):
    site, request = scope
    first, last = _payload(0), _payload(2)
    data = json.loads(_payload(1))["resp"]
    del data["rtt"], data["size"]
    timeout = (json.dumps({"timeout": data}) + "\n").encode()

    def capture(persist, **_options):
        for raw in (first, timeout, last):
            persist(raw, _STAMP, 1000)

    _use_synthetic(monkeypatch, capture)
    replay = heartbeat.capture_windows_test_integer_heartbeat(site, request)
    facts = heartbeat.read_verified_integer_heartbeat_test_facts(site, request)
    assert [row[4] for row in facts] == ["REPLY", "TIMEOUT", "REPLY"]
    assert facts[1][5] is None and facts[1][1] == sha256(timeout).hexdigest()
    with closing(site._open("history", writable=True)) as db, db:
        db.execute("UPDATE heartbeat_test_facts_v1 SET event_ns=event_ns+1 WHERE probe_sequence=1")
    assert read_integer_heartbeat_test_raw(site, request) == replay
    with pytest.raises(ValueError, match="do not match verified Raw"):
        heartbeat.read_verified_integer_heartbeat_test_facts(site, request)


@pytest.mark.skipif(
    os.name != "nt" or os.environ.get("NETCONSOLE_TEST_WINDOWS_HEARTBEAT_BUNDLED_FPING") != "1",
    reason="explicit native Windows bundled loopback Heartbeat test",
)
def test_actual_native_integer_heartbeat_reopens_exact_timed_receipts(scope):
    site, request = scope
    observed = []
    replay = heartbeat.capture_windows_test_integer_heartbeat(site, request, process_observer=observed.append)
    assert len(observed) == 1 and observed[0].poll() == 0
    assert read_integer_heartbeat_test_raw(site, request) == replay
    assert len(replay.receipts) >= 3
    assert all(receipt.timeout_ms == 1000 for receipt in replay.receipts)
    assert b'"probe_timing"' in replay.raw
    facts = heartbeat.read_verified_integer_heartbeat_test_facts(site, request)
    assert [fact[4] for fact in facts] == ["REPLY"] * 3
    assert [fact[3] for fact in facts] == [0, 1, 2]
    assert all(fact[1] == replay.receipts[fact[0] - 1].sha256 for fact in facts)



def test_heartbeat_child_reference_released_only_after_confirmed_exit(scope, monkeypatch):
    from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatTestApplication

    site, identity = scope
    launch = "a" * 32
    manifest = {**asdict(identity), "task": "heartbeat", "profile": "heartbeat",
                "launch_id": launch, "start_capability": "c" * 48}
    monkeypatch.setattr(heartbeat, "_require_windows_loopback_runner", lambda: None)
    owner = IntegerHeartbeatTestApplication(
        manifest, site=site, launch_id=launch, session_token="different synthetic desktop session",
    )

    class Child:
        returncode = None
        missing_probe = False

        def poll(self):
            if self.missing_probe:
                raise OSError("terminal observation unavailable")
            return self.returncode

    assert owner._exit_confirmed() is True
    child = Child()
    owner._observe_child(child)
    observed = ref(child)
    del child
    assert owner._exit_confirmed() is False
    assert observed() is not None

    observed().missing_probe = True
    with pytest.raises(OSError, match="terminal observation"):
        owner._exit_confirmed()
    assert observed() is not None

    observed().missing_probe = False
    observed().returncode = -1
    assert owner._exit_confirmed() is True
    assert observed() is None
    assert owner._exit_confirmed() is True
