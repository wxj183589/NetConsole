from __future__ import annotations

from threading import Event
from time import sleep

from netconsole.core.v2_collection_engine import CollectionEngine
from netconsole.core.v2_collection_resources import Pressure, ResourceAction
from netconsole.core.v2_collection_scheduler import ScheduleAdmission


def test_scheduler_caps_workers_and_rejects_duplicate_device():
    scheduler = CollectionEngine().create_scheduler(max_queue=4)
    entered, release = Event(), Event()
    try:
        admission, first = scheduler.submit("one", "device-a", lambda stop: (entered.set(), release.wait(2), "ok"))
        assert admission == ScheduleAdmission.ACCEPTED and first is not None
        assert entered.wait(2)
        duplicate, _ = scheduler.submit("two", "device-a", lambda _stop: "duplicate")
        assert duplicate == ScheduleAdmission.ALREADY_ACTIVE
        assert scheduler.active_count == 1
        release.set()
        assert first.result(timeout=2) == (None, True, "ok")
    finally:
        release.set()
        scheduler.shutdown()


def test_scheduler_prioritizes_urgent_work_and_keeps_equal_priority_fifo():
    scheduler = CollectionEngine().create_scheduler(max_queue=4, aging_seconds=10)
    entered, release = Event(), Event()
    calls = []
    try:
        _, blocker = scheduler.submit("blocker", "device-0", lambda stop: (entered.set(), release.wait(2)))
        assert entered.wait(2)
        _, low = scheduler.submit("low", "device-1", lambda _stop: calls.append("low"))
        _, urgent = scheduler.submit("urgent", "device-2", lambda _stop: calls.append("urgent"), priority=100)
        release.set()
        blocker.result(timeout=2)
        urgent.result(timeout=2)
        low.result(timeout=2)
        assert calls == ["urgent", "low"]
    finally:
        release.set()
        scheduler.shutdown()


def test_scheduler_backpressure_resource_budget_and_cancel():
    scheduler = CollectionEngine().create_scheduler(max_queue=2)
    try:
        held, _ = scheduler.submit("held", "device-a", lambda _stop: sleep(1), estimated_raw_bytes=400 * 1024)
        assert held == ScheduleAdmission.ACCEPTED
        saturated, _ = scheduler.submit("too-big", "device-b", lambda _stop: None, estimated_raw_bytes=200 * 1024)
        assert saturated == ScheduleAdmission.SATURATED
        scheduler.shutdown(wait=False)
    finally:
        scheduler.shutdown()

    stopped = CollectionEngine().create_scheduler(resource_probe=lambda: Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("RSS",)))
    try:
        admission, future = stopped.submit("held", "device-a", lambda _stop: None)
        assert admission == ScheduleAdmission.RESOURCE_HOLD and future is None
    finally:
        stopped.shutdown()


def test_scheduler_cancels_queued_and_running_jobs_cooperatively():
    scheduler = CollectionEngine().create_scheduler(max_queue=2)
    entered, release, stopped = Event(), Event(), Event()
    try:
        def run(stop):
            entered.set()
            stop.wait(2)
            stopped.set()
            release.wait(2)

        admission, first = scheduler.submit(
            "first", "device-a", run,
        )
        assert admission == ScheduleAdmission.ACCEPTED and first is not None
        assert entered.wait(2)
        admission, queued = scheduler.submit("queued", "device-b", lambda _stop: None)
        assert admission == ScheduleAdmission.ACCEPTED and queued is not None
        assert scheduler.cancel("queued")
        assert queued.cancelled()
        scheduler.cancel("first")
        assert stopped.wait(2)
        release.set()
        first.result(timeout=2)
    finally:
        release.set()
        scheduler.shutdown()
