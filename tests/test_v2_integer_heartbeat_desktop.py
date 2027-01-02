"""Focused proof for the formal Desktop Heartbeat adapter contract."""

from __future__ import annotations

from threading import Event
import time

import pytest

from netconsole.application.rail_transit.v2_integer_heartbeat_desktop import (
    HeartbeatDurableRawFacts,
    IntegerHeartbeatDesktopRuntime,
    TrustedIntegerHeartbeatDesktopApproval,
)
from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.job_center.local_process_adapter import ProcessBudget


class _Durable(HeartbeatDurableRawFacts):
    def __init__(self) -> None:
        self.admissions = []
        self.raw = []
        self.facts = []

    def admit(self, site_id: int, run_id: int, target: str) -> None:
        self.admissions.append((site_id, run_id, target))

    def persist_raw_fact(self, payload: bytes, received_at: str, timeout_ms: int) -> None:
        self.raw.append((payload, received_at, timeout_ms))
        self.facts.append({"payload": payload, "received_at": received_at, "timeout_ms": timeout_ms})

    def read_facts(self):
        return tuple(self.facts)


class _Child:
    def __init__(self, status: int | None = 0) -> None:
        self.status = status

    def poll(self):
        return self.status


def _approval(durable: HeartbeatDurableRawFacts | None = None):
    return TrustedIntegerHeartbeatDesktopApproval(
        site_id=801, run_id=17, target="192.0.2.7", period_ms=1000, timeout_ms=800,
        durable=durable or _Durable(),
    )


def _desktop(monkeypatch):
    monkeypatch.setattr(
        "netconsole.application.rail_transit.v2_integer_heartbeat_desktop.runtime_mode",
        lambda: RuntimeMode.DESKTOP,
    )


def _wait_for(predicate):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate()


def test_desktop_owner_persists_and_reads_facts_without_test_manifest(monkeypatch):
    _desktop(monkeypatch)
    durable = _Durable()
    child = _Child()

    def runner(approval, stop, observe, persist):
        assert approval.target == "192.0.2.7"
        observe(child)
        persist(b"heartbeat-raw", "2026-01-01T00:00:00+00:00", approval.timeout_ms)

    budget = ProcessBudget(limit=1)
    app = IntegerHeartbeatDesktopApplication(_approval(durable), runner=runner, process_budget=budget)
    app.start()
    _wait_for(lambda: app.state in {"COMPLETED", "STOPPED"})
    assert app.readback()[0]["payload"] == b"heartbeat-raw"
    assert durable.admissions == [(801, 17, "192.0.2.7")]
    assert budget.snapshot().active == 0
    assert app.stop()


def test_unknown_child_exit_keeps_budget_until_explicit_confirmation(monkeypatch):
    _desktop(monkeypatch)
    child = _Child(None)
    failed = Event()

    def runner(_approval, _stop, observe, _persist):
        observe(child)
        failed.set()
        raise RuntimeError("native exit was not confirmed")

    budget = ProcessBudget(limit=1)
    runtime = IntegerHeartbeatDesktopRuntime(_approval(), runner=runner, process_budget=budget)
    runtime.start()
    assert failed.wait(2)
    _wait_for(lambda: runtime.state == "FAILED")
    assert budget.snapshot().active == 1
    assert not runtime.release_after_confirmed_exit()
    child.status = 1
    assert runtime.release_after_confirmed_exit()
    assert budget.snapshot().active == 0


@pytest.mark.parametrize("observe_child", [False, True])
def test_budget_remains_reserved_until_runner_finishes_persisting(monkeypatch, observe_child):
    _desktop(monkeypatch)
    durable = _Durable()
    entered = Event()
    finish = Event()

    def runner(approval, _stop, observe, persist):
        if observe_child:
            observe(_Child(0))
        entered.set()
        assert finish.wait(2)
        persist(b"late-raw", "2026-01-01T00:00:00+00:00", approval.timeout_ms)

    budget = ProcessBudget(limit=1)
    runtime = IntegerHeartbeatDesktopRuntime(_approval(durable), runner=runner, process_budget=budget)
    runtime.start()
    try:
        assert entered.wait(2)
        assert not runtime.release_after_confirmed_exit()
        assert budget.snapshot().active == 1
        assert runtime.state == "RUNNING"
        assert runtime.readback() == ()
    finally:
        finish.set()
        runtime.stop()
    assert budget.snapshot().active == 0
    assert runtime.readback()[0]["payload"] == b"late-raw"


def test_desktop_mode_and_typed_durable_dependency_are_required(monkeypatch):
    monkeypatch.setattr(
        "netconsole.application.rail_transit.v2_integer_heartbeat_desktop.runtime_mode",
        lambda: RuntimeMode.TEST,
    )
    with pytest.raises(PermissionError, match="RuntimeMode.DESKTOP"):
        IntegerHeartbeatDesktopRuntime(_approval())
    with pytest.raises(TypeError, match="Raw/Facts"):
        TrustedIntegerHeartbeatDesktopApproval(801, 17, "192.0.2.7", 1000, 800, object())


def test_budget_rejection_happens_before_durable_admission(monkeypatch):
    _desktop(monkeypatch)
    durable = _Durable()
    budget = ProcessBudget(limit=1)
    held = budget.reserve()
    try:
        with pytest.raises(RuntimeError, match="预算已满"):
            IntegerHeartbeatDesktopRuntime(_approval(durable), process_budget=budget).start()
        assert durable.admissions == []
    finally:
        held.release()
