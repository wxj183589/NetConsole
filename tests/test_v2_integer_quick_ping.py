"""ROG C9 integer Quick Ping: real bundled Windows loopback only."""

from contextlib import closing
from dataclasses import replace
import os
from queue import Queue
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_integer_quick_ping as runtime
from netconsole.application.rail_transit.v2_integer_quick_ping import IntegerQuickPingOwner
from netconsole.core.shutdown_manager import shutdown_manager
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_integer_quick_ping import (
    TEST_CANCELLED, TEST_COMPLETED, TEST_FAILED, TEST_RUNNING,
    IntegerQuickPingRequest, resolve_integer_quick_ping_target,
)
from netconsole.storage.v2_integer_quick_ping import IntegerQuickPingRawStore


@pytest.fixture
def admitted(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    site = foundation.initialize_integer_site(tmp_path, 9001)
    device_id = site.register_device("ROG C9 loopback", kind="switch")
    address_id = site.register_management_address(device_id, "PRIMARY", "127.0.0.1")
    source_id = site.register_source("rog-c9-fping")
    generation_id = site.enroll_source_generation(source_id)
    site.bind_source_device(SourceDeviceKey(source_id, generation_id, 1), device_id)
    with closing(site._open("tasks", writable=True)) as tasks, tasks:
        tasks.execute("BEGIN IMMEDIATE")
        task_id = tasks.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid
        session_id = tasks.execute(
            "INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,?)",
            (task_id, source_id, generation_id),
        ).lastrowid
    request = IntegerQuickPingRequest(
        site.site_id, task_id, session_id, source_id, generation_id,
        device_id, address_id, "PRIMARY",
    )
    return site, request


def test_admission_resolves_persisted_integer_relations_without_caller_endpoint(admitted):
    site, request = admitted
    target = resolve_integer_quick_ping_target(site, request)
    assert target.address == "127.0.0.1"
    assert all(type(value) is int for value in (
        target.site_id, target.task_id, target.session_id, target.source_id,
        target.generation_id, target.device_id, target.address_id,
    ))
    assert not hasattr(request, "address")


def test_invalid_relation_rejects_before_runner_or_raw_store(admitted, monkeypatch):
    site, request = admitted
    called = False

    def unexpected(*_args, **_kwargs):
        nonlocal called
        called = True
        pytest.fail("runner must not be reached before integer authorization")

    monkeypatch.setattr(
        "netconsole.application.rail_transit.v2_integer_quick_ping.run_fping_v5_json",
        unexpected,
    )
    invalid = IntegerQuickPingRequest(
        request.site_id, request.task_id, request.session_id, request.source_id,
        request.generation_id, request.device_id, request.address_id, "BACKUP",
    )
    with pytest.raises(PermissionError, match="authorized TEST loopback"):
        IntegerQuickPingOwner(site, invalid).capture()
    assert not called
    assert not (site.directory / "raw" / "quick_ping").exists()


@pytest.mark.skipif(os.name != "nt", reason="native bundled fping is Windows-only")
def test_bounded_real_loopback_preserves_exact_raw_receipts_and_cold_reopens(admitted):
    site, request = admitted
    shutdown_manager.reset_for_tests()
    result = IntegerQuickPingOwner(site, request).capture()
    assert len(result.samples) == 3
    assert result.target.address == "127.0.0.1"
    assert result.replay.raw
    assert result.replay.raw == b"".join(
        result.replay.raw[receipt.offset:receipt.offset + receipt.size]
        for receipt in result.replay.receipts
    )
    reopened = IntegerQuickPingRawStore.read_sealed(site, result.target)
    assert reopened == result.replay
    assert shutdown_manager.snapshot().process_count == 0


def _state(site, request):
    with closing(site._open("tasks")) as db:
        return db.execute("SELECT state FROM tasks WHERE task_id=?", (request.task_id,)).fetchone()[0]


@pytest.mark.parametrize("state", ("", "RUNNING", "CANCELLED", "FAILED", "COMPLETED", "UNKNOWN"))
def test_inactive_state_refuses_before_raw_or_runner(admitted, monkeypatch, state):
    site, request = admitted
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state=? WHERE task_id=?", (state, request.task_id))
    monkeypatch.setattr(runtime, "run_fping_v5_json", lambda **_kw: pytest.fail("inactive task started"))
    with pytest.raises(PermissionError, match="required TEST state"):
        IntegerQuickPingOwner(site, request).capture()
    assert _state(site, request) == state
    assert not (site.directory / "raw" / "quick_ping").exists()


def test_two_registered_addresses_cannot_spawn_same_session_twice(admitted, monkeypatch):
    site, first = admitted
    second = replace(first, address_id=site.register_management_address(first.device_id, "BACKUP", "127.0.0.1"), role="BACKUP")
    backup = resolve_integer_quick_ping_target(site, second)
    owner = IntegerQuickPingOwner(site, first)
    entered, release = Event(), Event()
    outcome = Queue()
    called = []

    def runner(**options):
        called.append(options["target"])
        assert _state(site, first) == TEST_RUNNING
        options["persist_timed_output"](b"bounded exact raw", "2026-01-01T00:00:00.000+00:00", 100)
        entered.set()
        assert release.wait(5)
        assert options["stop_event"].is_set()
        return iter(())

    def start():
        try:
            outcome.put(owner.capture())
        except Exception as error:
            outcome.put(error)

    monkeypatch.setattr(runtime, "run_fping_v5_json", runner)
    thread = Thread(target=start)
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(PermissionError, match="required TEST state"):
            IntegerQuickPingOwner(site, second).capture()
        with pytest.raises(ValueError, match="already exists"):
            IntegerQuickPingRawStore.open_for_capture(site, backup)
    finally:
        owner.stop()
        release.set()
        thread.join(5)
    assert not thread.is_alive() and isinstance(outcome.get_nowait(), TimeoutError)
    assert _state(site, first) == TEST_CANCELLED and called == ["127.0.0.1"]
    with pytest.raises(PermissionError, match="required TEST state"):
        IntegerQuickPingOwner(site, second).capture()
    assert next((site.directory / "raw" / "quick_ping").glob("*/capture.raw")).read_bytes() == b"bounded exact raw"


def test_post_claim_generation_change_refuses_before_spawn_and_consumes_task(admitted, monkeypatch):
    site, request = admitted
    reserve = runtime.reserve_integer_quick_ping_target

    def claim_then_change(admitted_site, authority):
        target = reserve(admitted_site, authority)
        admitted_site.enroll_source_generation(authority.source_id)
        return target

    monkeypatch.setattr(runtime, "reserve_integer_quick_ping_target", claim_then_change)
    monkeypatch.setattr(runtime, "run_fping_v5_json", lambda **_kw: pytest.fail("stale task started"))
    with pytest.raises(PermissionError, match="current source generation"):
        IntegerQuickPingOwner(site, request).capture()
    assert _state(site, request) == TEST_FAILED
    with pytest.raises(PermissionError, match="required TEST state"):
        IntegerQuickPingOwner(site, request).capture()


def test_completed_claim_requires_closed_receipt_proof(admitted, monkeypatch):
    site, request = admitted
    rows = _sample_rows()

    def runner(**options):
        assert _state(site, request) == TEST_RUNNING
        for row in rows:
            options["persist_timed_output"](row, "2026-01-01T00:00:00.000+00:00", 100)
            yield SimpleNamespace(target="127.0.0.1")

    monkeypatch.setattr(runtime, "run_fping_v5_json", runner)
    outcome = IntegerQuickPingOwner(site, request).capture()
    assert _state(site, request) == TEST_COMPLETED
    assert outcome.replay.raw == b"".join(rows)
    assert IntegerQuickPingRawStore.read_sealed(site, outcome.target) == outcome.replay
    with pytest.raises(PermissionError, match="required TEST state"):
        IntegerQuickPingOwner(site, request).capture()


def _sample_rows():
    return tuple(
        ('{"resp":{"host":"127.0.0.1","seq":%d,"rtt":0.125}}\n' % seq).encode()
        for seq in range(3)
    )


def test_history_commit_without_task_completion_hides_facts_and_preserves_raw(admitted, monkeypatch):
    site, request = admitted
    target = resolve_integer_quick_ping_target(site, request)
    finish = runtime.finish_integer_quick_ping_target

    def runner(**options):
        for row in _sample_rows():
            options["persist_timed_output"](row, "2026-01-01T00:00:00.000+00:00", 100)
            yield SimpleNamespace(target=target.address)

    def fail_completion(site, request, state):
        if state == TEST_COMPLETED:
            raise RuntimeError("injected final Tasks commit failure")
        finish(site, request, state)

    monkeypatch.setattr(runtime, "run_fping_v5_json", runner)
    monkeypatch.setattr(runtime, "finish_integer_quick_ping_target", fail_completion)
    with pytest.raises(RuntimeError, match="final Tasks commit"):
        IntegerQuickPingOwner(site, request).capture()
    assert _state(site, request) == TEST_FAILED
    with closing(site._open("history")) as db:
        assert db.execute("SELECT COUNT(*) FROM quick_ping_test_samples_v1").fetchone() == (3,)
    with pytest.raises(PermissionError):
        runtime.read_verified_integer_quick_ping_facts(site, target)
    with pytest.raises(PermissionError):
        IntegerQuickPingOwner(site, request).capture()
    assert next((site.directory / "raw" / "quick_ping").glob("*/capture.raw")).read_bytes() == b"".join(_sample_rows())


def test_missing_history_feature_refuses_before_claim_or_raw(admitted, monkeypatch):
    site, request = admitted
    with closing(site._open("history", writable=True)) as db:
        db.execute("DROP TABLE quick_ping_test_samples_v1")
    monkeypatch.setattr(runtime, "run_fping_v5_json", lambda **_kw: pytest.fail("unsupported History started a runner"))
    with pytest.raises(ValueError, match="History feature"):
        IntegerQuickPingOwner(site, request).capture()
    assert _state(site, request) == "ADMITTED"
    assert not (site.directory / "raw" / "quick_ping").exists()
