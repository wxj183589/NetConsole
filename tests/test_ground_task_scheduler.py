from __future__ import annotations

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
