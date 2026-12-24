from __future__ import annotations

from concurrent.futures import Future
from threading import Event, Lock
from time import monotonic

from netconsole.backend.v2_product_quick_ping_batch import ProductQuickPingBatch


def test_batch_continues_after_one_scheduler_admission_rejection(monkeypatch):
    batch = object.__new__(ProductQuickPingBatch)
    batch._runtime = object()
    batch._scheduler = type("Scheduler", (), {"max_active": 1})()
    batch._lease_active = lambda: True
    batch._lock = Lock()
    batch._drain_lock = Lock()
    batch._stop = Event()
    batch._closed = False
    batch._running = False
    batch._sequence = 0
    batch._state = "READY"
    batch._rows = []
    batch._pending = {}
    batch._active = {}
    submitted = []

    def submit(row, *, immediate_slot):
        assert immediate_slot is False
        submitted.append(row.device_id)
        if row.device_id == 1:
            batch._update(row, state="NOT_STARTED", admission="SATURATED", reason="ADMISSION_REJECTED")
            return None
        future = Future()
        future.set_result(None)
        return row, "job-2", future, monotonic() + 1

    monkeypatch.setattr(batch, "_submit_one", submit)

    result = batch.start({"targets": [
        {"device_id": "1", "address_id": "11"},
        {"device_id": "2", "address_id": "22"},
    ]})

    assert submitted == [1, 2]
    assert result["status"] == "partial"
    assert result["items"][0]["reason"] == "ADMISSION_REJECTED"
    assert result["items"][1]["state"] == "NOT_STARTED"
