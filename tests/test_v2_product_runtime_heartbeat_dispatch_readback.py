"""A failed final Task read must retain the exact scheduler drain fence."""
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_runtime_heartbeat_batch as module
from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission


@pytest.mark.parametrize("failure_at", ["terminal", "cleanup"])
def test_dispatch_readback_exception_parks_owner_until_exact_retry(monkeypatch, failure_at):
    class Owner:
        pass

    owner = Owner()
    owner.__dict__.update(
        start=lambda *_args, **_kwargs: {"run_id": "17"},
        status=lambda: {"drained": True},
        close=lambda: True,
    )
    monkeypatch.setattr(module, "_HeartbeatProductOwner", lambda *_args: owner)
    scheduler = CollectionScheduler(max_active=1)
    batch = module.ProductHeartbeatBatch(
        SimpleNamespace(enrollment=SimpleNamespace(site_id=8)), scheduler, lambda: True,
    )
    row = {"device_id": "11", "address_id": "22", "run_id": None, "reason": None}
    reads = []
    recovered = Event()

    def record(*_args, **_kwargs):
        reads.append(1)
        if not recovered.is_set() and (failure_at == "terminal" or len(reads) > 1):
            raise OSError("synthetic final Task read unavailable")
        return recovered.is_set()

    monkeypatch.setattr(batch, "_record", record)
    target = SimpleNamespace(device_id=11, address_id=22)
    try:
        admission, future = scheduler.submit(
            "HEARTBEAT:8:11", "8:11", lambda stop: batch._dispatch(row, target, stop),
            estimated_raw_bytes=1024, owner_token=row,
        )
        assert admission == ScheduleAdmission.ACCEPTED
        future.result(timeout=3)
        assert batch.busy
        assert scheduler.owns_parked_device("8:11", owner)
        assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 1024
        assert row["state"] == "DRAIN_UNCONFIRMED"
        assert batch.shutdown_drained() is False
        assert batch._owners == {(11, 22): (owner, row)}
        recovered.set()
        assert batch.shutdown_drained() is True
        assert not batch.busy
        assert batch._drained_runs == {17}
        assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0
        assert not scheduler.owns_parked_device("8:11", owner)
    finally:
        recovered.set()
        batch.shutdown_drained()
        scheduler.shutdown()
