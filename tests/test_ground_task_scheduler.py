from __future__ import annotations

import threading

from netconsole.services.ground_unattended.task_scheduler import GroundTaskScheduler


def test_terminal_tasks_release_scheduler_references_and_keep_counters() -> None:
    scheduler = GroundTaskScheduler(capacities={"ARP_REFRESH": 1})

    for _ in range(500):
        task_id = scheduler.submit("ARP_REFRESH", lambda: None)
        assert scheduler.run_once("ARP_REFRESH") == task_id

    cancelled = scheduler.submit("ARP_REFRESH", lambda: None)
    assert scheduler.cancel(cancelled)
    assert scheduler.submit("ARP_REFRESH", lambda: None)

    snapshot = scheduler.snapshot()
    assert snapshot["queue_lengths"]["ARP_REFRESH"] == 1
    assert snapshot["completed_tasks"] == 500
    assert snapshot["cancelled_tasks"] == 1
    assert len(scheduler._tasks) == 1
    assert len(scheduler._queues["ARP_REFRESH"]) == 1


def test_failed_scheduler_task_releases_callback_reference() -> None:
    scheduler = GroundTaskScheduler()

    def fail() -> None:
        raise RuntimeError("expected test failure")

    task_id = scheduler.submit("ARP_REFRESH", fail)
    assert scheduler.run_once("ARP_REFRESH") == task_id

    assert scheduler.snapshot()["failed_tasks"] == 1
    assert scheduler._tasks == {}


def test_running_scheduler_task_cannot_be_reported_as_cancelled() -> None:
    scheduler = GroundTaskScheduler()
    callback_started = threading.Event()
    allow_callback_to_finish = threading.Event()

    def wait_for_release() -> None:
        callback_started.set()
        assert allow_callback_to_finish.wait(timeout=5)

    task_id = scheduler.submit("ARP_REFRESH", wait_for_release)
    worker = threading.Thread(target=scheduler.run_once, args=("ARP_REFRESH",))
    worker.start()
    try:
        assert callback_started.wait(timeout=5)
        assert scheduler.cancel(task_id) is False
        snapshot = scheduler.snapshot()
        assert snapshot["active_tasks"] == 1
        assert snapshot["cancelled_tasks"] == 0
    finally:
        allow_callback_to_finish.set()
        worker.join(timeout=5)

    assert not worker.is_alive()
    assert scheduler.snapshot()["completed_tasks"] == 1
