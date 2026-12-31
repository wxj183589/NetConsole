from threading import Event
from time import monotonic, sleep

from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission


def test_shared_catalog_budget_isolated_source_stop_and_global_close():
    scheduler = CollectionScheduler(max_active=1, max_queue=3)
    quick_ping_token = object()
    heartbeat_token = object()
    shutdown_token = object()
    quick_ping_started = Event()
    release_quick_ping = Event()
    heartbeat_started = Event()
    release_heartbeat = Event()

    def run_until_released(started, release):
        started.set()
        assert release.wait(3)
        return "finished"

    try:
        quick_admission, quick_future = scheduler.submit(
            "QUICK_PING:7:11", "7:11",
            lambda stop: run_until_released(quick_ping_started, release_quick_ping),
            owner_token=quick_ping_token,
        )
        assert quick_admission == ScheduleAdmission.ACCEPTED
        assert quick_future is not None
        assert quick_ping_started.wait(3)

        heartbeat_admission, heartbeat_future = scheduler.submit(
            "HEARTBEAT:7:13", "7:13",
            lambda stop: run_until_released(heartbeat_started, release_heartbeat),
            owner_token=heartbeat_token,
        )
        assert heartbeat_admission == ScheduleAdmission.ACCEPTED
        assert heartbeat_future is not None
        assert scheduler.active_count == 1
        assert scheduler.pending_count == 1
        assert scheduler.budget_snapshot()["max_active_slots"] == 1

        assert scheduler.cancel_owned("QUICK_PING:7:11", quick_ping_token)
        assert scheduler.job_state("HEARTBEAT:7:13") == "QUEUED"
        release_quick_ping.set()
        assert quick_future.result(timeout=3) == "finished"
        assert heartbeat_started.wait(3)

        shutdown_admission, shutdown_future = scheduler.submit(
            "MR_MESH:7:17", "7:17",
            lambda stop: "must not run after scheduler shutdown",
            owner_token=shutdown_token,
        )
        assert shutdown_admission == ScheduleAdmission.ACCEPTED
        assert shutdown_future is not None
        assert scheduler.pending_count == 1

        scheduler.shutdown(wait=False)
        assert scheduler.admission_closed
        assert shutdown_future.cancelled()
        release_heartbeat.set()
        assert heartbeat_future.result(timeout=3) == "finished"

        scheduler.shutdown(wait=True)
        budget = scheduler.budget_snapshot()
        assert budget["dispatched_slots"] == 0
        assert budget["pending_tickets"] == 0
        assert budget["parked_native_slots"] == 0
        assert budget["reserved_raw_bytes"] == 0
    finally:
        release_quick_ping.set()
        release_heartbeat.set()
        scheduler.shutdown(wait=True)
