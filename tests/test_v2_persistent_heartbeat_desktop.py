"""Bounded Desktop-to-native Raw and History run chain with synthetic fping output."""

from contextlib import ExitStack, closing
from dataclasses import replace
import os
import sqlite3
import time

import pytest

from netconsole.application.rail_transit import v2_persistent_heartbeat as hb
from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.job_center.local_process_adapter import ProcessBudget
from test_v2_persistent_heartbeat import _fixture, _REPLY, _STAMP, _TIMEOUT


class _Child:
    status = 0

    def poll(self):
        return self.status


def _wait(predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate()


def _run_fixture(monkeypatch, tmp_path, *, native=False, retained=True):
    first, driver, folder, directory = _fixture(monkeypatch, tmp_path, native=native)
    ids = []
    for suffix in ("raw", "receipt"):
        path = folder / f"2.{suffix}"
        path.touch()
        if native:
            with ExitStack() as held:
                _, identity = driver.open_checked(path, held, directory=False, snapshot_reader=True)
                ids.append(bytes(identity.file_id).hex())
        else:
            ids.append(driver.ids.setdefault(path, (len(driver.ids) + 123).to_bytes(16, "little")).hex())
    second = replace(first, sequence=2, raw_file_id=ids[0], receipt_file_id=ids[1])
    seals = []
    closed_tools = []

    def retain(slot, seal):
        # Synthetic independent retainer: verify both immutable bytes already
        # exist while the fact is not yet committed; no write grant is issued.
        assert (folder / f"{slot.sequence}.raw").read_bytes()
        assert (folder / f"{slot.sequence}.receipt").read_bytes()
        with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
            assert db.execute(
                "SELECT 1 FROM heartbeat_facts WHERE run_id=? AND sequence=?", slot.scope()[:2],
            ).fetchone() is None
        seals.append((slot, seal))
        return retained

    plan = adapter.TrustedHeartbeatNativeRun((first, second), 200, 100, 3000, retain)
    monkeypatch.setattr(adapter, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(
        "netconsole.application.rail_transit.v2_integer_heartbeat_desktop.runtime_mode",
        lambda: RuntimeMode.DESKTOP,
    )

    def pin_tools(held):
        held.callback(closed_tools.append, "released")
        return tmp_path / "synthetic-fping.exe"

    monkeypatch.setattr(adapter, "_pin_tools", pin_tools)
    return plan, seals, folder, directory, closed_tools


@pytest.mark.parametrize("native", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.name != "nt", reason="requires true Windows native Raw handles"))])
def test_native_desktop_bounded_run_and_independent_cold_read(monkeypatch, tmp_path, native):
    approval, seals, folder, _, closed_tools = _run_fixture(monkeypatch, tmp_path, native=native)
    invoked = []

    def fping(**kwargs):
        invoked.append(kwargs)
        assert kwargs["count_json"] is None and kwargs["parse_output"] is False
        assert kwargs["period_ms"] == 200 and kwargs["timeout_ms"] == 100 and kwargs["target"] == "192.0.2.9"
        assert not kwargs["stop_event"].is_set()
        kwargs["process_observer"](_Child())
        for frame in (_REPLY, _TIMEOUT):
            kwargs["persist_timed_output"](frame, _STAMP, kwargs["timeout_ms"])
        assert kwargs["stop_event"].is_set()
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    budget = ProcessBudget(1)
    app = IntegerHeartbeatDesktopApplication.from_native_run(approval, process_budget=budget)
    assert app.state == "READY" and not invoked
    app.start()
    _wait(lambda: budget.snapshot().active == 0)
    assert app.state == "STOPPED" and app.stop()
    assert closed_tools == ["released"]
    assert [fact["outcome"] for fact in app.readback()] == ["REPLY", "NO_REPLY"]
    assert (folder / "1.raw").read_bytes() == _REPLY
    assert (folder / "2.raw").read_bytes() == _TIMEOUT
    assert len(seals) == 2
    for slot, seal in seals:
        rows = hb.read_heartbeat_native_slot(hb.TrustedHeartbeatNativeRead(slot, seal))
        assert rows[0][1] == slot.sequence and rows[0][-1] == seal.receipt_sha256
    with pytest.raises(RuntimeError, match="one-use"):
        app.start()


def test_preflight_all_pairs_before_start_and_alias_rejected(monkeypatch, tmp_path):
    approval, seals, folder, _, _ = _run_fixture(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="alias"):
        replace(approval, slots=(approval.slots[0], replace(
            approval.slots[1], raw_file_id=approval.slots[0].raw_file_id)))
    (folder / "2.raw").write_bytes(b"old")
    def must_not_spawn(**_kwargs):
        pytest.fail("occupied slot must reject before native start")
    monkeypatch.setattr(adapter, "run_fping_v5_json", must_not_spawn)
    budget = ProcessBudget(1)
    app = IntegerHeartbeatDesktopApplication.from_native_run(approval, process_budget=budget)
    with pytest.raises(ValueError):
        app.start()
    assert budget.snapshot().active == 0 and not seals
    assert (folder / "1.raw").read_bytes() == b"" and (folder / "2.raw").read_bytes() == b"old"
    with pytest.raises(RuntimeError, match="one-use"):
        app.start()


def test_seal_rejection_preserves_raw_and_stops_before_fact(monkeypatch, tmp_path):
    approval, seals, folder, directory, _ = _run_fixture(monkeypatch, tmp_path, retained=False)

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](_REPLY, _STAMP, 100)
        pytest.fail("unconfirmed independent seal accepted")
        yield  # generator shape

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    budget = ProcessBudget(1)
    app = IntegerHeartbeatDesktopApplication.from_native_run(approval, process_budget=budget)
    app.start()
    _wait(lambda: budget.snapshot().active == 0)
    assert app.state == "FAILED" and app.readback() == ()
    assert len(seals) == 1 and (folder / "1.raw").read_bytes() == _REPLY
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)


def test_unknown_exit_fences_lease_and_tool_pins(monkeypatch, tmp_path):
    approval, _, _, _, closed_tools = _run_fixture(monkeypatch, tmp_path)
    child = _Child()
    child.status = None

    def fping(**kwargs):
        kwargs["process_observer"](child)
        kwargs["persist_timed_output"](_REPLY, _STAMP, 100)
        raise RuntimeError("simulated runner failure")
        yield

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    budget = ProcessBudget(1)
    app = IntegerHeartbeatDesktopApplication.from_native_run(approval, process_budget=budget)
    app.start()
    _wait(lambda: app.state == "FAILED")
    assert budget.snapshot().active == 1 and closed_tools == []
    assert not app.release_after_confirmed_exit()
    child.status = 1
    assert app.release_after_confirmed_exit()
    assert budget.snapshot().active == 0 and closed_tools == ["released"]


def test_cancelled_or_unknown_before_spawn_is_not_false_release(monkeypatch, tmp_path):
    approval, _, _, _, closed_tools = _run_fixture(monkeypatch, tmp_path)

    def fping(**_kwargs):
        raise RuntimeError("unconfirmed process observer boundary")
        yield

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    budget = ProcessBudget(1)
    app = IntegerHeartbeatDesktopApplication.from_native_run(approval, process_budget=budget)
    app.start()
    _wait(lambda: app.state == "FAILED")
    assert budget.snapshot().active == 1 and closed_tools == []
    assert not app.release_after_confirmed_exit()


def test_elapsed_window_stops_without_claiming_complete_output(monkeypatch, tmp_path):
    approval, seals, _, _, closed_tools = _run_fixture(monkeypatch, tmp_path)
    approval = replace(approval, window_ms=30)

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        assert kwargs["stop_event"].wait(2)
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    budget = ProcessBudget(1)
    app = IntegerHeartbeatDesktopApplication.from_native_run(approval, process_budget=budget)
    app.start()
    _wait(lambda: budget.snapshot().active == 0)
    assert app.state == "STOPPED" and not seals and app.readback() == ()
    assert closed_tools == ["released"]


def test_failed_tool_preflight_never_attempts_native_start(monkeypatch, tmp_path):
    approval, _, _, _, _ = _run_fixture(monkeypatch, tmp_path)

    def bad_tool(_held):
        raise ValueError("pinned tool mismatch")

    monkeypatch.setattr(adapter, "_pin_tools", bad_tool)
    monkeypatch.setattr(adapter, "run_fping_v5_json", lambda **_: pytest.fail("native launch attempted"))
    budget = ProcessBudget(1)
    app = IntegerHeartbeatDesktopApplication.from_native_run(approval, process_budget=budget)
    app.start()
    _wait(lambda: budget.snapshot().active == 0)
    assert app.state == "FAILED" and app.readback() == ()
