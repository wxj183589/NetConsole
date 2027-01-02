"""AC/FIT-AP batch contract stays integer-only and private-parent scoped."""

from io import StringIO
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from netconsole.backend.v2_product_ac_resource_batch import (
    AcResourceBatchTarget, ProductAcResourceBatch, _ActiveTarget, ac_resource_batch_private_command, parse_targets,
)


def _target(ac_id="11", address_id="12", address="192.0.2.11"):
    return {"ac_id": ac_id, "address_id": address_id, "role": "PRIMARY", "address": address}


def test_ac_resource_batch_targets_are_exact_and_one_per_ac():
    assert parse_targets([_target()])[0].ac_id == "11"
    with pytest.raises(ValueError, match="one AC resource task"):
        parse_targets([_target(), _target(address_id="13", address="192.0.2.12")])
    with pytest.raises(ValueError, match="exact AC management address"):
        parse_targets([_target(address="192.0.2.011")])


def test_ac_resource_batch_private_command_clears_input_and_returns_only_status():
    class Coordinator:
        def __init__(self):
            self.calls = []

        def start_batch(self, request_id, targets):
            self.calls.append((request_id, targets))

    coordinator = Coordinator()
    output = StringIO()
    message = {
        "command": "start-ac-resource-batch", "request_id": "a" * 32,
        "site_id": "7", "launch_id": "b" * 32, "targets": [_target()],
    }
    assert ac_resource_batch_private_command(message, coordinator=coordinator, site_id=7,
        launch_id="b" * 32, running=lambda: True, output=output)
    assert message == {}
    assert json.loads(output.getvalue()) == {"event": "ac-resource-batch-start", "request_id": "a" * 32, "status": "accepted"}
    assert coordinator.calls[0][0] == "a" * 32


def test_ac_resource_batch_owner_rejects_untyped_targets_before_thread_start():
    batch = ProductAcResourceBatch(None, None, lambda: True)
    with pytest.raises(ValueError, match="typed AC resource batch targets"):
        batch.start("a" * 32, [_target()])
    with pytest.raises(ValueError, match="exact AC management address"):
        batch.start("a" * 32, (AcResourceBatchTarget("11", "12", "PRIMARY", "192.0.2.011"),))


def test_ac_resource_batch_wave_limit_follows_scheduler_capacity(monkeypatch):
    class Scheduler:
        max_active = 3

    batch = ProductAcResourceBatch(None, Scheduler(), lambda: True)
    lock = Lock()
    full, release = Event(), Event()
    entered = []

    def run(index, *_args):
        with lock:
            entered.append(index)
            if len(entered) == Scheduler.max_active:
                full.set()
        assert release.wait(5)

    monkeypatch.setattr(batch, "_run_target", run)
    targets = tuple(AcResourceBatchTarget(str(i + 1), str(i + 11), "PRIMARY", f"192.0.2.{i + 1}") for i in range(4))
    with ThreadPoolExecutor(max_workers=1) as executor:
        finished = executor.submit(batch._run_waves, targets, (None,) * 4, None, None)
        try:
            assert full.wait(5)
            with lock:
                assert sorted(entered) == [0, 1, 2]
        finally:
            release.set()
        finished.result(timeout=5)
    assert sorted(entered) == [0, 1, 2, 3]


def test_ac_resource_batch_reads_terminal_task_after_confirmed_cancel():
    target = AcResourceBatchTarget("11", "12", "PRIMARY", "192.0.2.11")
    state = {"cancelled": False}
    active = _ActiveTarget("a" * 32, 11, owner=object())

    class Coordinator:
        _admission = SimpleNamespace(enrollment=SimpleNamespace(site_id=7))

        def provide(self, *_args):
            pass

        def run(self, *_args, **_kwargs):
            active.stop.set()
            raise RuntimeError("native operation stopped")

        def cancel(self, _dispatch):
            state["cancelled"] = True
            return True

        def batch_task_snapshot(self, _dispatch):
            assert state["cancelled"] is True
            task_state = "CANCELLED" if state["cancelled"] else "RUNNING"
            return {"status": "READ", "tasks": [{
                "task_id": "21", "session_id": "22",
                "state": task_state, "outcome": task_state,
            }]}

    class Scheduler:
        def park_device(self, *_args):
            pytest.fail("confirmed cancellation must not park the device")

    class Store:
        def resolve(self, *_args, **_kwargs):
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    batch = ProductAcResourceBatch(Coordinator(), Scheduler(), lambda: True)
    batch._rows = [{"state": "running"}]
    batch._credential_key = lambda *_args, **_kwargs: ("scope", "AC-11")
    batch._capture(0, target, "scope", Store(), active, _target())

    assert batch._rows[0]["state"] == "cancelled"
    assert batch._rows[0]["task_id"] == "21"
    assert batch._rows[0]["session_id"] == "22"
