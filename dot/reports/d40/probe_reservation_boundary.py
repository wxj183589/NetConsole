"""Synthetic Scheduler reservation boundary: no real SSH, filesystem or Product.
Default characterizes the fixed baseline; --require-responsive is a RED/GREEN
gate for a future authorized two-stage reservation change.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from time import monotonic

from netconsole.core import v2_collection_scheduler as module

BASELINE_SHA256 = "0ea8b11d7483c79a1fb3cd6a15c1cfb5658f7ae0bc08acc231fc4b56f76c0ee6"


def run():
    entered = Event()
    release = Event()
    marks = []
    scheduler = module.CollectionScheduler(max_active=1, max_queue=4, raw_budget_bytes=1024)

    @contextmanager
    def lease():
        marks.append("lease_enter")
        try:
            yield
        finally:
            marks.append("lease_release")

    def reserve(stop):
        marks.append("reserve_enter")
        entered.set()
        if not release.wait(5):
            raise TimeoutError("synthetic reservation barrier timed out")
        marks.append("reserve_return")
        return lease()

    def original(stop):
        marks.append("original_owner")
        return "original synthetic"

    def independent(stop):
        marks.append("independent_owner")
        return "independent synthetic"

    def observed_call(start, finished, operation):
        start.set()
        before = monotonic()
        result = operation()
        finished.set()
        return result, monotonic() - before

    try:
        admission, pending = scheduler.submit(
            "old", "device-old", original, estimated_raw_bytes=32, reserve_dispatch=reserve
        )
        assert admission == module.ScheduleAdmission.ACCEPTED and pending is not None
        assert entered.wait(3), "reservation never entered"
        # The barrier is inside the injected reserve callable. This is not a
        # timing-based guess at whether Scheduler owns the condition lock.
        condition_available = scheduler._condition.acquire(blocking=False)
        if condition_available:
            scheduler._condition.release()
        ops = {
            "cancel": lambda: scheduler.cancel_pending("old", pending),
            "submit": lambda: scheduler.submit(
                "new", "device-new", independent, estimated_raw_bytes=16
            ),
            "snapshot": scheduler.budget_snapshot,
        }
        starts = {name: Event() for name in ops}
        finishes = {name: Event() for name in ops}
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {
                name: pool.submit(observed_call, starts[name], finishes[name], op)
                for name, op in ops.items()
            }
            try:
                assert all(event.wait(2) for event in starts.values())
                finished_before_release = {
                    name: finishes[name].wait(0.20) for name in ops
                }
            finally:
                release.set()
            completed = {name: future.result(timeout=3) for name, future in futures.items()}
        cancel, cancel_elapsed = completed["cancel"]
        (new_admission, independent_future), submit_elapsed = completed["submit"]
        _, snapshot_elapsed = completed["snapshot"]
        assert new_admission == module.ScheduleAdmission.ACCEPTED
        assert independent_future.result(timeout=3) == "independent synthetic"
        if not pending.cancelled():
            assert pending.result(timeout=3) == "original synthetic"
        final = scheduler.budget_snapshot()
        assert all(final[key] == 0 for key in (
            "dispatched_slots", "pending_tickets", "parked_native_slots", "reserved_raw_bytes"
        )), final
        assert marks.count("lease_release") == 1, marks
        return {
            "module_sha256": hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest(),
            "condition_available_during_reserve": condition_available,
            "finished_before_release": finished_before_release,
            "cancel_pending_result": cancel,
            "old_future_cancelled": pending.cancelled(),
            "original_owner_callbacks": marks.count("original_owner"),
            "independent_owner_callbacks": marks.count("independent_owner"),
            "lease_release_count": marks.count("lease_release"),
            "elapsed_s": {"cancel": cancel_elapsed, "submit": submit_elapsed,
                          "snapshot": snapshot_elapsed},
            "final_budget": final, "trace": marks,
        }
    finally:
        release.set()
        scheduler.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-responsive", action="store_true")
    args = parser.parse_args()
    result = run()
    print(json.dumps(result, sort_keys=True), flush=True)
    if args.require_responsive:
        assert result["condition_available_during_reserve"], "reservation holds Scheduler condition"
        assert all(result["finished_before_release"].values()), "control paths wait for reservation"
        assert result["cancel_pending_result"] and result["old_future_cancelled"]
        assert result["original_owner_callbacks"] == 0
    else:
        assert result["module_sha256"] == BASELINE_SHA256
        assert not result["condition_available_during_reserve"]
        assert not any(result["finished_before_release"].values())
        assert result["cancel_pending_result"] is False
        assert result["original_owner_callbacks"] == 1
    print("Synthetic characterization PASS" if not args.require_responsive else "Responsive gate PASS")


if __name__ == "__main__":
    main()
