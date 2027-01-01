"""Reproduce task-58's two-worker boundary on B's exact in-memory variant.
No production source modifications, real SSH, SQLite, Product or Windows.
"""
from __future__ import annotations

import hashlib
import json
import sys
import types
from pathlib import Path
from threading import Event, Lock

BASE_BLOB = "5922fdfee894dd4a63b4ed5a4e16501c68099e17"
VARIANT_BLOB = "a23ece25caeee8ac2eabf48e3de723279b851e19"
RESOURCE_BLOB = "8a560b531a0095d51d5c34a11448db20fcd471cc"


def blob(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def exact_variant():
    # Task-56 B event 4537, literal source replacement, not its external command.
    root = Path(__file__).resolve().parents[3]
    core = root / "src/netconsole/core"
    raw = (core / "v2_collection_scheduler.py").read_bytes()
    assert blob(raw) == BASE_BLOB
    assert blob((core / "v2_collection_resources.py").read_bytes()) == RESOURCE_BLOB
    src = raw.decode()
    x = src.index('            scope = nullcontext()\n', src.index('    def _pick('))
    y = src.index('        return None\n\n    def _worker', x)
    src = src[:x] + '''            if candidate.exclusive and (self._active_devices or self._parked_devices):
                return None
            return candidate
''' + src[y:]
    x = src.index('                job, scope, reservation_error = selected')
    y = src.index('            failure = None', x)
    src = src[:x] + '''                job = selected
                ticket, generation = job.ticket, job.owner_token
            scope, reservation_error = nullcontext(), None
            try:
                if job.reserve_dispatch is not None:
                    scope = job.reserve_dispatch(job.stop)
            except BaseException as error:
                scope, reservation_error = nullcontext(), error
            with self._condition:
                queue = self._queues.get(job.device_key)
                valid = (self._jobs.get(job.job_id) is job and bool(queue) and queue[0] is job
                         and job.ticket == ticket and job.owner_token is generation
                         and not self._closed and not job.stop.is_set()
                         and generation not in self._experiment_stopped)
                if valid and scope is None:
                    job.waited_for_dispatch = True
                    job.retry_dispatch_at = monotonic() + _DISPATCH_RETRY_SECONDS
                if valid and scope is not None:
                    self._queues.pop(job.device_key).popleft()
                    self._active_devices.add(job.device_key)
                    if job.exclusive:
                        self._exclusive_device = job.device_key
            if not valid or scope is None:
                if scope is not None:
                    with scope:
                        pass
                continue
''' + src[y:]
    assert blob(src.encode()) == VARIANT_BLOB
    name = "netconsole.core._d41_exact_scheduler_variant"
    module = types.ModuleType(name)
    sys.modules[name] = module
    exec(compile(src, "<verified task-56 source>", "exec"), module.__dict__)
    return module


def probe(module):
    q = module.CollectionScheduler(max_active=2, max_queue=4, raw_budget_bytes=64)
    q._experiment_stopped = set()  # exact author's experimental initialization
    first_reserve, second_reserve, resume = Event(), Event(), Event()
    new_owner, comparison_reached = Event(), Event()
    lock = Lock()
    records = []
    times = {"reserve": 0}

    def add(name, n=None):
        with lock:
            records.append((name, n, q._condition._is_owned(), not resume.is_set()))

    class Lease:
        def __init__(self, number):
            self.number = number
        def __enter__(self):
            add("lease-enter", self.number)
            return self
        def __exit__(self, *_):
            add("lease-release", self.number)

    def reserve(stop):
        with lock:
            times["reserve"] += 1
            number = times["reserve"]
        add("old-reserve", number)
        if number == 1:
            first_reserve.set()
        else:
            second_reserve.set()
            comparison_reached.set()
        if not resume.wait(5):
            raise TimeoutError("simulated reservation barrier")
        return Lease(number)

    def old_callback(stop):
        add("old-owner")
        return "old"

    def new_callback(stop):
        add("new-owner")
        new_owner.set()
        comparison_reached.set()
        return "new"

    token1, token2 = object(), object()
    try:
        st, old = q.submit("old", "dev-old", old_callback, priority=100,
                           estimated_raw_bytes=7, owner_token=token1, reserve_dispatch=reserve)
        assert st == module.ScheduleAdmission.ACCEPTED
        assert first_reserve.wait(2), "old worker did not begin reserve"
        st2, new = q.submit("new", "dev-new", new_callback, priority=1,
                            estimated_raw_bytes=11, owner_token=token2)
        assert st2 == module.ScheduleAdmission.ACCEPTED
        assert comparison_reached.wait(2), "neither duplicate reserve nor independent Owner reached"
        before = {
            "second_old_reservation": second_reserve.is_set(),
            "new_owner_before_old_release": new_owner.is_set(),
            "snapshot": q.budget_snapshot(),
        }
        cancelled = q.cancel_pending("old", old)
        assert cancelled and old.cancelled()
        resume.set()
        assert new.result(timeout=3) == "new"
    finally:
        resume.set()
        q.shutdown(wait=False)
        for worker in q._workers:
            worker.join(3)
    result = {
        "baseline_blob": BASE_BLOB,
        "candidate_blob": VARIANT_BLOB,
        "before_release": before,
        "old_pending_cancelled": cancelled and old.cancelled(),
        "old_reservations": sum(x[0] == "old-reserve" for x in records),
        "old_owner_callbacks": sum(x[0] == "old-owner" for x in records),
        "new_owner_callbacks": sum(x[0] == "new-owner" for x in records),
        "lease_releases": sum(x[0] == "lease-release" for x in records),
        "leases_released_under_condition": sum(x[0] == "lease-release" and x[2] for x in records),
        "final_budget": q.budget_snapshot(),
        "surviving_workers": sum(w.is_alive() for w in q._workers),
        "trace": records,
    }
    return result


if __name__ == "__main__":
    result = probe(exact_variant())
    print(json.dumps(result, sort_keys=True), flush=True)
    assert result["old_pending_cancelled"]
    assert result["old_owner_callbacks"] == 0
    assert result["new_owner_callbacks"] == 1
    assert not result["surviving_workers"]
    assert all(result["final_budget"][k] == 0 for k in (
        "dispatched_slots","pending_tickets","parked_native_slots","reserved_raw_bytes"))
    assert result["lease_releases"] == result["old_reservations"]
    assert result["leases_released_under_condition"] == 0
    assert result["before_release"]["second_old_reservation"]
    assert not result["before_release"]["new_owner_before_old_release"]
    print("Observed exact variant duplicate reservation and delayed unrelated owner; not a production fix.")
