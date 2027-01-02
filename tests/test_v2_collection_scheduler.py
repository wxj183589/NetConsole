from __future__ import annotations

from threading import Event
from time import monotonic, sleep
from weakref import ref

import pytest

from netconsole.core.v2_collection_engine import CollectionEngine
from netconsole.core.v2_collection_resources import Pressure, ResourceAction
from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission


def test_scheduler_constructor_rolls_back_started_workers_when_later_start_fails(monkeypatch):
    from threading import Thread

    import pytest

    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
    from netconsole.core.v2_collection_scheduler import CollectionScheduler

    entered = Event()
    captured: list[CollectionScheduler] = []
    started: list[Thread] = []
    original_start = Thread.start
    original_worker = CollectionScheduler._worker

    def observe_worker(scheduler):
        captured.append(scheduler)
        entered.set()
        original_worker(scheduler)

    def fail_second(worker):
        if len(started) == 1:
            assert entered.wait(2)
            raise RuntimeError("synthetic worker start failure")
        original_start(worker)
        started.append(worker)

    try:
        with monkeypatch.context() as failure:
            failure.setattr(Thread, "start", fail_second)
            failure.setattr(CollectionScheduler, "_worker", observe_worker)
            with pytest.raises(RuntimeError, match="synthetic worker start failure"):
                with open_catalog_collection_scheduler(runtime_shared=True):
                    pytest.fail("partially started scheduler entered the catalog")
        assert len(started) == 1 and not started[0].is_alive()
        budget = captured[0].budget_snapshot()
        assert budget["admission_closed"] and budget["dispatched_slots"] == budget["pending_tickets"] == 0
    finally:
        # Also drain the original implementation when reproducing the bug.
        if captured:
            captured[0].shutdown(wait=False)
        for worker in started:
            worker.join(timeout=2)

    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        admission, future = scheduler.submit("restart", "device-restart", lambda _stop: "ok")
        assert admission == ScheduleAdmission.ACCEPTED and future is not None
        assert future.result(timeout=2) == "ok"


@pytest.mark.parametrize("prime_worker", [False, True])
def test_scheduler_preserves_failure_when_dispatch_scope_suppresses_exception(prime_worker):
    from contextlib import contextmanager

    @contextmanager
    def reservation(_stop):
        try:
            yield
        except RuntimeError:
            pass

    failure = RuntimeError("capture failed inside dispatch reservation")

    def fail(_stop):
        raise failure

    scheduler = CollectionScheduler(max_active=1, raw_budget_bytes=10)
    try:
        if prime_worker:
            # A stale result must not masquerade as this failure.
            _, first = scheduler.submit("first", "device", lambda _stop: "old-result")
            assert first.result(timeout=2) == "old-result"
        _, failed = scheduler.submit("failed", "device", fail,
                                     estimated_raw_bytes=10, reserve_dispatch=reservation)
        with pytest.raises(RuntimeError, match="capture failed") as caught:
            failed.result(timeout=2)
        assert caught.value is failure
        assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0
        assert scheduler.active_count == scheduler.pending_count == 0
        _, following = scheduler.submit("following", "device", lambda _stop: "recovered",
                                        estimated_raw_bytes=10)
        assert following.result(timeout=2) == "recovered"
    finally:
        scheduler.shutdown()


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


def test_scheduler_preserves_fifo_at_equal_clock_without_retaining_completed_devices(monkeypatch):
    from netconsole.core import v2_collection_scheduler

    class DeviceKey(str):
        pass

    monkeypatch.setattr(v2_collection_scheduler, "monotonic", lambda: 1.0)
    scheduler = CollectionScheduler(max_active=1, max_queue=4)
    entered, release = Event(), Event()
    completed_devices = []
    ordered = []

    def occupy(_stop):
        entered.set()
        assert release.wait(2)

    try:
        for device_id in range(100):
            device_key = DeviceKey(f"site:{device_id}")
            completed_devices.append(ref(device_key))
            admission, future = scheduler.submit(f"task-{device_id}", device_key, lambda _stop: None)
            assert admission == ScheduleAdmission.ACCEPTED and future is not None
            future.result(timeout=2)
        del device_key

        _, blocker = scheduler.submit("blocker", "blocker", occupy)
        assert entered.wait(2)
        assert all(device() is None for device in completed_devices)
        _, first = scheduler.submit("first", "site:0", lambda _stop: ordered.append("first"))
        _, second = scheduler.submit("second", "site:new", lambda _stop: ordered.append("second"))
        release.set()
        for task in (blocker, first, second):
            task.result(timeout=2)
        assert ordered == ["first", "second"]
        assert scheduler.active_count == scheduler.pending_count == 0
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


def test_scheduler_completion_releases_device_and_raw_budget_before_callback():
    scheduler = CollectionEngine().create_scheduler(max_queue=2)
    entered, release, callback = Event(), Event(), Event()
    following = []

    def run(_stop):
        entered.set()
        release.wait(2)
        return "first"

    def after_completion(_future):
        following.append((scheduler.active_count, scheduler.submit(
            "second", "same-device", lambda _stop: "second",
            estimated_raw_bytes=scheduler.raw_budget_bytes,
        )))
        callback.set()

    try:
        first_admission, first = scheduler.submit(
            "first", "same-device", run, estimated_raw_bytes=scheduler.raw_budget_bytes,
        )
        assert first_admission == ScheduleAdmission.ACCEPTED and first is not None
        assert entered.wait(2)
        first.add_done_callback(after_completion)
        release.set()
        assert first.result(timeout=2) == "first"
        assert callback.wait(2)
        active, (admission, second) = following[0]
        assert active == 0
        assert admission == ScheduleAdmission.ACCEPTED and second is not None
        assert second.result(timeout=2) == "second"
    finally:
        release.set()
        scheduler.shutdown()


@pytest.mark.parametrize("action", ["cancel-owned", "shutdown"])
def test_stop_during_worker_preflight_never_starts_owner(action):
    from concurrent.futures import CancelledError
    from threading import current_thread

    probing, release, started = Event(), Event(), Event()
    owner = object()

    def pressure():
        if current_thread().name.startswith("v2-collection-"):
            probing.set()
            assert release.wait(3)
        return Pressure(ResourceAction.NORMAL, ())

    scheduler = CollectionScheduler(max_active=1, resource_probe=pressure)
    try:
        _, future = scheduler.submit("stopping", "device", lambda stop: started.set(),
                                     owner_token=owner, estimated_raw_bytes=10)
        assert probing.wait(2)
        if action == "cancel-owned":
            assert scheduler.cancel_owned("stopping", owner)
        else:
            scheduler.shutdown(wait=False)
        release.set()
        with pytest.raises(CancelledError):
            future.result(timeout=2)
        assert not started.is_set()
        budget = scheduler.budget_snapshot()
        assert budget["reserved_raw_bytes"] == 0
        assert scheduler.active_count == scheduler.pending_count == 0
        if action == "cancel-owned":
            _, following = scheduler.submit("following", "device", lambda stop: "recovered")
            assert following.result(timeout=2) == "recovered"
    finally:
        release.set()
        scheduler.shutdown()


def test_scheduler_shutdown_stops_admission_and_waits_for_running_drain():
    scheduler = CollectionEngine().create_scheduler(max_queue=2)
    entered, drained, release = Event(), Event(), Event()

    def run(stop):
        entered.set()
        if not stop.wait(2):
            raise RuntimeError("shutdown did not request cooperative stop")
        drained.set()
        if not release.wait(2):
            raise RuntimeError("synthetic drain deadline exceeded")
        return "durable"

    try:
        _, active = scheduler.submit("first", "device-a", run)
        assert entered.wait(2)
        _, queued = scheduler.submit("queued", "device-b", lambda _stop: "must not execute")
        scheduler.shutdown(wait=False)
        assert queued.cancelled()
        assert drained.wait(2) and not active.done()
        assert scheduler.submit("late", "device-c", lambda _stop: None) == (ScheduleAdmission.STOPPED, None)
        release.set()
        assert active.result(timeout=2) == "durable"
    finally:
        release.set()
        scheduler.shutdown()


def test_scheduler_pending_cancellation_checks_exact_ticket_not_reused_job_id():
    scheduler = CollectionEngine().create_scheduler(max_queue=2)
    entered, release = Event(), Event()
    try:
        _, blocker = scheduler.submit("block", "device-a", lambda _stop: (entered.set(), release.wait(2)))
        assert entered.wait(2)
        _, first = scheduler.submit("reuse", "device-b", lambda _stop: "must not execute")
        assert scheduler.cancel_pending("reuse", first) and first.cancelled()
        admission, second = scheduler.submit("reuse", "device-b", lambda _stop: "new job")
        assert admission == ScheduleAdmission.ACCEPTED
        assert not scheduler.cancel_pending("reuse", first)
        assert not scheduler.cancel_pending("block", blocker)
        release.set()
        assert second.result(timeout=2) == "new job"
    finally:
        release.set()
        scheduler.shutdown()


def test_runtime_scheduler_two_devices_and_exclusive_barrier():
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler

    first_started, second_started, release = Event(), Event(), Event()
    exclusive_started, exclusive_release, later_started = Event(), Event(), Event()
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        def first(_):
            first_started.set()
            assert release.wait(3)

        def second(_):
            second_started.set()
            assert release.wait(3)

        def exclusive(_):
            exclusive_started.set()
            assert exclusive_release.wait(3)

        try:
            _, one = scheduler.submit("one", "site:1", first)
            _, two = scheduler.submit("two", "site:2", second)
            assert first_started.wait(2) and second_started.wait(2)
            assert scheduler.active_count == 2
            budget = scheduler.budget_snapshot()
            assert budget["dispatched_slots"] == budget["max_active_slots"] == 2
            assert budget["pending_tickets"] == 0 and not budget["admission_closed"]
            assert scheduler.submit("same-device", "site:1", lambda _: None)[0] == ScheduleAdmission.ALREADY_ACTIVE
            _, barrier = scheduler.submit("barrier", "site:3", exclusive, exclusive=True, priority=100)
            _, later = scheduler.submit("later", "site:4", lambda _: later_started.set())
            assert scheduler.budget_snapshot()["pending_tickets"] == 2 and not exclusive_started.is_set()
            release.set()
            one.result(2); two.result(2)
            assert exclusive_started.wait(2)
            assert scheduler.active_count == 1 and not later_started.is_set()
            exclusive_release.set()
            barrier.result(2); later.result(2)
            assert later_started.is_set()
            assert scheduler.budget_snapshot()["dispatched_slots"] == scheduler.budget_snapshot()["pending_tickets"] == 0
        finally:
            release.set()
            exclusive_release.set()


def test_formal_disk_headroom_rejects_new_or_waiting_capture_without_interrupting_owner(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import pytest
    from netconsole.backend import v2_persistent_collection_admission as formal
    from netconsole.core.v2_collection_scheduler import CollectionPrelaunchResourceBlocked

    free = 2 * 1024**3
    measured = []

    def measure(path):
        assert path == tmp_path
        measured.append(path)
        return SimpleNamespace(free=free)

    monkeypatch.setattr(formal, "disk_usage", measure)
    entered, release, finished, queued_started = Event(), Event(), Event(), Event()
    with formal.open_catalog_collection_scheduler(runtime_shared=False, data_root=tmp_path) as scheduler:
        def running(stop):
            entered.set()
            assert release.wait(3)
            assert not stop.is_set()
            finished.set()

        try:
            _, owner = scheduler.submit("running", "site:1", running)
            assert entered.wait(2)
            accepted, queued = scheduler.submit("queued", "site:2", lambda _: queued_started.set())
            assert accepted == ScheduleAdmission.ACCEPTED
            # Space drops while the already accepted ticket is waiting.
            free = formal._DISK_BUDGET.disk_reserve_bytes + formal._RAW_BUDGET
            state = formal.catalog_disk_resource_status(tmp_path)
            assert state["free_bytes"] == free and state["reasons"] == ["DISK_RESERVE"]
            assert scheduler.submit("new", "site:3", lambda _: None)[0] == ScheduleAdmission.RESOURCE_STOP
            release.set()
            owner.result(2)
            assert finished.is_set()
            with pytest.raises(CollectionPrelaunchResourceBlocked) as exc:
                queued.result(2)
            assert exc.value.admission == ScheduleAdmission.RESOURCE_STOP
            assert not queued_started.is_set() and scheduler.active_count == scheduler.pending_count == 0
            free = 2 * 1024**3
            accepted, resumed = scheduler.submit("new", "site:3", lambda _: "resumed")
            assert accepted == ScheduleAdmission.ACCEPTED and resumed.result(2) == "resumed"
            assert measured
        finally:
            release.set()


def test_formal_collection_preserves_prelaunch_resource_admission(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from threading import Event, Thread
    from time import monotonic, sleep
    from netconsole.backend import v2_persistent_collection_admission as formal
    from netconsole.backend.v2_persistent_collection_admission import CatalogCollectionNotStarted

    free = {"bytes": 2 * 1024**3}
    monkeypatch.setattr(formal, "disk_usage", lambda root: SimpleNamespace(free=free["bytes"]))
    entered, release = Event(), Event()
    with formal.open_catalog_collection_scheduler(runtime_shared=False, data_root=tmp_path) as scheduler:
        _, first = scheduler.submit("blocker", "site:1", lambda stop: (entered.set(), release.wait(2)))
        assert entered.wait(2)
        errors = []
        def invoke():
            try:
                formal.run_catalog_collection(
                    scheduler, operation="QUICK_PING", site_id=1, device_id=2,
                    lease_active=lambda: True, run=lambda: None,
                )
            except CatalogCollectionNotStarted as exc:
                errors.append(exc)

        worker = Thread(target=invoke)
        worker.start()
        deadline = monotonic() + 2
        while scheduler.pending_count != 1 and monotonic() < deadline:
            sleep(.01)
        assert scheduler.pending_count == 1
        free["bytes"] = formal._DISK_BUDGET.disk_reserve_bytes + formal._RAW_BUDGET
        release.set()
        worker.join(2)
        assert not worker.is_alive()
        assert len(errors) == 1
        assert errors[0].admission == "RESOURCE_STOP"
        assert first.result(timeout=2) is not None


@pytest.mark.parametrize("phase", ["submission", "worker"])
@pytest.mark.parametrize("wake", ["capacity", "stop", "hard-pressure"])
def test_catalog_cycle_retries_exact_undispatched_owner_only_after_connection_hold(phase, wake):
    from concurrent.futures import ThreadPoolExecutor
    from netconsole.backend.v2_persistent_collection_admission import CatalogCollectionNotStarted, run_catalog_collection

    normal = Pressure(ResourceAction.NORMAL, ())
    held = Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("CONNECTION_LIMIT",))
    hard = Pressure(ResourceAction.STOP_CAPTURE, ("DISK_RESERVE",))
    pressure = held if phase == "submission" else normal
    stop, blocker_entered, release_blocker, waiting = Event(), Event(), Event(), Event()
    calls = []

    def resource_probe():
        if pressure is held:
            waiting.set()
        return pressure

    def capture():
        calls.append("exact owner")
        return {"status": "observed"}

    scheduler = CollectionScheduler(max_active=1, resource_probe=resource_probe)
    with ThreadPoolExecutor(max_workers=1) as worker:
        try:
            if phase == "worker":
                _, blocker = scheduler.submit(
                    "blocker", "1:1", lambda _: (blocker_entered.set(), release_blocker.wait(5)),
                )
                assert blocker_entered.wait(2)
            future = worker.submit(run_catalog_collection, scheduler, operation="MR_MESH_LINK", site_id=1,
                                   device_id=2, lease_active=lambda: True, run=capture, connection_hold_stop=stop)
            if phase == "worker":
                deadline = monotonic() + 2
                while not scheduler.pending_count and monotonic() < deadline:
                    sleep(.01)
                assert scheduler.pending_count == 1
                pressure = held
                release_blocker.set()
                blocker.result(2)
            assert waiting.wait(2) and not future.done() and not calls

            if wake == "capacity":
                pressure = normal
                assert future.result(2) == {"status": "observed"}
                assert calls == ["exact owner"]
            else:
                if wake == "stop":
                    stop.set()
                else:
                    pressure = hard
                with pytest.raises(CatalogCollectionNotStarted) as failure:
                    future.result(2)
                assert failure.value.admission == ("RESOURCE_STOP" if wake == "hard-pressure" else None)
                assert not calls
            assert scheduler.active_count == scheduler.pending_count == 0
        finally:
            release_blocker.set()
            stop.set()
            scheduler.shutdown()


def test_formal_resource_probe_labels_observed_cpu_rss_and_soft_pressure(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_collection_admission as formal

    monkeypatch.setattr(formal, "disk_usage", lambda root: SimpleNamespace(free=2 * 1024**3))
    ticks = iter(((1000, 800), (1100, 810), None))
    rss = iter((None, 600 * 1024**2, None))
    monkeypatch.setattr(formal, "_cpu_ticks", lambda: next(ticks))
    monkeypatch.setattr(formal, "_rss_bytes", lambda: next(rss))
    probe = formal.CatalogRuntimeResourceProbe(tmp_path)
    first, second, third = [probe.status() for _ in range(3)]
    assert first["host_cpu_percent"] is None and first["backend_rss_bytes"] is None
    assert second["host_cpu_percent"] == 90 and second["backend_rss_bytes"] == 600 * 1024**2
    assert second["action"] == "DEFER_ANALYSIS" and set(second["reasons"]) == {"CPU_SOFT", "RSS_SOFT"}
    assert third["host_cpu_percent"] is None and third["backend_rss_bytes"] is None


def test_formal_resource_probe_reads_current_backend_resident_and_host_counter(tmp_path):
    import sys
    import pytest
    from netconsole.backend import v2_persistent_collection_admission as formal
    if sys.platform not in ("linux", "win32"):
        pytest.skip("native current resident/CPU counters not supplied on this platform")
    probe = formal.CatalogRuntimeResourceProbe(tmp_path)
    first = probe.status()
    sleep(.15)
    second = probe.status()
    assert first["host_cpu_percent"] is None
    assert isinstance(second["host_cpu_percent"], (int, float)) and 0 <= second["host_cpu_percent"] <= 100
    assert type(second["backend_rss_bytes"]) is int and second["backend_rss_bytes"] > 0
    assert second["free_bytes"] > 0
    assert not list(tmp_path.iterdir())


def test_scheduler_fails_closed_when_resource_probe_raises_unexpected_exception():
    def broken_probe():
        raise TypeError("resource probe payload is malformed")

    scheduler = CollectionEngine().create_scheduler(resource_probe=broken_probe)
    try:
        admission, future = scheduler.submit("blocked", "device-a", lambda _stop: None)
        assert admission == ScheduleAdmission.RESOURCE_STOP and future is None
    finally:
        scheduler.shutdown()


def test_native_unconfirmed_owner_parks_device_dependency_and_raw_until_exact_confirmed_exit():
    from netconsole.core.v2_collection_scheduler import CollectionScheduler

    entered, park, exclusive_started = Event(), Event(), Event()
    token = object()
    scheduler = CollectionScheduler(max_active=2, max_queue=4, raw_budget_bytes=16)
    try:
        def run(_):
            entered.set()
            assert park.wait(3)
            scheduler.park_device("site:AP", token)

        _, owner = scheduler.submit("optical", "site:AP", run,
                                    dependency_keys=("site:AC",), estimated_raw_bytes=4)
        assert entered.wait(2)
        assert scheduler.submit("same-ap","site:AP",lambda _:None)[0] == ScheduleAdmission.ALREADY_ACTIVE
        assert scheduler.submit("same-ac","site:AC",lambda _:None)[0] == ScheduleAdmission.ALREADY_ACTIVE
        park.set()
        owner.result(2)
        snapshot = scheduler.budget_snapshot()
        assert snapshot["dispatched_slots"] == 0 and snapshot["parked_native_slots"] == 1
        assert snapshot["reserved_raw_bytes"] == 4
        assert scheduler.submit("same-ap","site:AP",lambda _:None)[0] == ScheduleAdmission.DRAIN_UNCONFIRMED
        assert scheduler.submit("same-ac","site:AC",lambda _:None)[0] == ScheduleAdmission.DRAIN_UNCONFIRMED
        assert not scheduler.release_parked_device("site:AC",token)
        assert not scheduler.release_parked_device("site:AP",object())
        # An unconfirmed owner does not stop other proven independent shared
        # work, even if an exclusive request must still wait for full drain.
        _, barrier=scheduler.submit("barrier","site:B",lambda _:exclusive_started.set(),exclusive=True,priority=100)
        _, independent=scheduler.submit("independent","site:C",lambda _:"done",estimated_raw_bytes=4)
        assert independent.result(2)=="done" and not exclusive_started.is_set()
        accepted, immediate=scheduler.submit("mixed-independent","site:D",lambda _:"done",estimated_raw_bytes=4,immediate_slot=True)
        assert accepted==ScheduleAdmission.ACCEPTED and immediate.result(2)=="done" and not exclusive_started.is_set()
        assert scheduler.submit("same-ap","site:AP",lambda _:None,immediate_slot=True)==(ScheduleAdmission.DRAIN_UNCONFIRMED,None)
        assert scheduler.release_parked_device("site:AP",token)
        barrier.result(2)
        assert exclusive_started.is_set()
        accepted, retry=scheduler.submit("retry","site:AC",lambda _:"confirmed")
        assert accepted==ScheduleAdmission.ACCEPTED and retry.result(2)=="confirmed"
        assert scheduler.budget_snapshot()["reserved_raw_bytes"]==0
    finally:
        park.set()
        scheduler.shutdown()


def test_catalog_exclusive_capture_keeps_independent_work_waiting_until_proven_exit():
    from concurrent.futures import ThreadPoolExecutor, TimeoutError

    import pytest

    from netconsole.backend.v2_persistent_collection_admission import (
        catalog_collection_job_id,
        open_catalog_collection_scheduler,
        run_catalog_collection,
    )

    started, cancelled = Event(), Event()
    owner = object()
    operation = "CONFIG_SAVE_FORCE"
    job_id = catalog_collection_job_id(operation, 1, 10)
    device_key = "1:10"
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        def native_capture():
            started.set()
            assert cancelled.wait(3)
            scheduler.park_device(device_key, owner)
            return {"state": "DRAIN_UNCONFIRMED"}

        with ThreadPoolExecutor(max_workers=1) as caller:
            try:
                active = caller.submit(
                    run_catalog_collection, scheduler, operation=operation, site_id=1, device_id=10,
                    lease_active=lambda: True, run=native_capture, runtime_shared_owner=True, owner_token=owner,
                )
                assert started.wait(2)
                assert scheduler.cancel_owned(job_id, owner)
                cancelled.set()
                assert active.result(timeout=2) == {"state": "DRAIN_UNCONFIRMED"}
                budget = scheduler.budget_snapshot()
                assert budget["dispatched_slots"] == 0 and budget["parked_native_slots"] == 1
                assert budget["reserved_raw_bytes"] > 0
                assert scheduler.submit("mixed", "1:11", lambda _: None, immediate_slot=True) == (
                    ScheduleAdmission.WAITING_CAPACITY, None,
                )
                assert scheduler.budget_snapshot() == budget

                admission, queued = scheduler.submit("ordinary", "1:12", lambda _: "collected")
                assert admission == ScheduleAdmission.ACCEPTED and queued is not None
                assert not scheduler.release_parked_device(device_key, object())
                with pytest.raises(TimeoutError):
                    queued.result(timeout=0.05)
                assert scheduler.job_state("ordinary") == "QUEUED"

                assert scheduler.release_parked_device(device_key, owner)
                assert queued.result(timeout=2) == "collected"
                budget = scheduler.budget_snapshot()
                assert budget["parked_native_slots"] == budget["reserved_raw_bytes"] == 0
            finally:
                cancelled.set()
                scheduler.release_parked_device(device_key, owner)


def test_cancel_owned_never_cancels_other_or_reused_scheduler_ticket():
    scheduler=CollectionEngine().create_scheduler(max_queue=3)
    entered,release=Event(),Event()
    first,second,unrelated=object(),object(),object()
    try:
        _,block=scheduler.submit("block","a",lambda stop:(entered.set(), release.wait(3),stop.is_set()),owner_token=unrelated)
        assert entered.wait(2)
        _,old=scheduler.submit("reuse","b",lambda stop:"old",owner_token=first)
        assert scheduler.cancel_owned("reuse",first) and old.cancelled()
        _,new=scheduler.submit("reuse","b",lambda stop:stop.is_set(),owner_token=second)
        assert not scheduler.cancel_owned("reuse",first)
        assert not scheduler.cancel_owned("block",first)
        release.set()
        assert new.result(timeout=2) is False and block.result(timeout=2)[2] is False
    finally:
        release.set();scheduler.shutdown()


def test_immediate_mixed_ticket_waits_outside_admission_and_never_overtakes_external_barrier():
    from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission
    from threading import Event
    scheduler=CollectionScheduler(max_active=2,max_queue=4,raw_budget_bytes=16)
    first_entered,first_done=Event(),Event()
    second_entered,second_done=Event(),Event()
    barrier_entered,barrier_done=Event(),Event()
    def native(entered,done):
        def run(_):
            entered.set()
            assert done.wait(5)
        return run
    try:
        a,first=scheduler.submit("first","site:1",native(first_entered,first_done),estimated_raw_bytes=4)
        assert a==ScheduleAdmission.ACCEPTED and first_entered.wait(2)
        a,second=scheduler.submit("second","site:2",native(second_entered,second_done),estimated_raw_bytes=4,immediate_slot=True)
        assert a==ScheduleAdmission.ACCEPTED and second_entered.wait(2)
        snap=scheduler.budget_snapshot()
        assert scheduler.submit("third","site:3",lambda _:None,estimated_raw_bytes=4,immediate_slot=True)==(ScheduleAdmission.WAITING_CAPACITY,None)
        assert scheduler.budget_snapshot()==snap
        # Existing owner gets its ordinary admitted ticket and exact deadline.
        a,barrier=scheduler.submit("barrier","site:4",native(barrier_entered,barrier_done),exclusive=True,estimated_raw_bytes=4)
        assert a==ScheduleAdmission.ACCEPTED
        first_done.set();first.result(2)
        snap=scheduler.budget_snapshot()
        assert snap["pending_tickets"]==1 and snap["dispatched_slots"]==1
        assert scheduler.submit("third","site:3",lambda _:None,estimated_raw_bytes=4,immediate_slot=True)==(ScheduleAdmission.WAITING_CAPACITY,None)
        assert scheduler.budget_snapshot()==snap
        second_done.set();second.result(2)
        assert barrier_entered.wait(2)
        assert scheduler.submit("third","site:3",lambda _:None,estimated_raw_bytes=4,immediate_slot=True)==(ScheduleAdmission.WAITING_CAPACITY,None)
        barrier_done.set();barrier.result(2)
        a,third=scheduler.submit("third","site:3",lambda _:"done",estimated_raw_bytes=4,immediate_slot=True)
        assert a==ScheduleAdmission.ACCEPTED and third.result(2)=="done"
        assert scheduler.budget_snapshot()["reserved_raw_bytes"]==0
    finally:
        first_done.set();second_done.set();barrier_done.set()
        scheduler.shutdown()
