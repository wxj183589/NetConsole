"""Run D41's existing counterexample against B task-61's exact new variant."""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

# Reuse the original fixture, not its old expected-failure assertion block.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "d41"))
from probe_two_worker import BASE_BLOB, RESOURCE_BLOB, blob, probe

NEW_VARIANT = "e9cf5ae9310f193a39e72d688811c04676b0e791"


def exact_new_variant():
    core = Path(__file__).resolve().parents[3] / "src/netconsole/core"
    raw = (core / "v2_collection_scheduler.py").read_bytes()
    assert blob(raw) == BASE_BLOB
    assert blob((core / "v2_collection_resources.py").read_bytes()) == RESOURCE_BLOB
    # Literal task-61 source construction, B public handoff event 4813/4818.
    src = raw.decode()
    x = src.index('            scope = nullcontext()\n', src.index('    def _pick('))
    y = src.index('        return None\n\n    def _worker', x)
    src = src[:x] + '''            if candidate.exclusive and (self._active_devices or self._parked_devices):
                return None
            return candidate
''' + src[y:]
    x = src.index('                job, scope, reservation_error = selected')
    y = src.index('            failure = None', x)
    new = src[:x] + '''                job = selected
                ticket, generation = job.ticket, job.owner_token
                reservation = object()
                self._reserving[ticket] = reservation
            scope, reservation_error = nullcontext(), None
            try:
                if job.reserve_dispatch is not None:
                    scope = job.reserve_dispatch(job.stop)
            except BaseException as error:
                scope, reservation_error = nullcontext(), error
            with self._condition:
                queue = self._queues.get(job.device_key)
                valid = (self._reserving.get(ticket) is reservation
                         and self._jobs.get(job.job_id) is job and bool(queue) and queue[0] is job
                         and job.ticket == ticket and job.owner_token is generation
                         and not self._closed and not job.stop.is_set()
                         and generation not in self._experiment_stopped)
                capacity = (self._exclusive_device is None
                            and job.device_key not in self._active_devices
                            and len(self._active_devices) + len(self._parked_idle_locked()) < self.max_active
                            and not any(set((job.device_key, *job.dependency_keys)).intersection(p[2])
                                        for p in self._parked_devices.values())
                            and (not job.exclusive or not (self._active_devices or self._parked_devices)))
                claim = valid and capacity and scope is not None
                if valid and scope is None:
                    job.waited_for_dispatch = True
                    job.retry_dispatch_at = monotonic() + _DISPATCH_RETRY_SECONDS
                if claim:
                    self._queues.pop(job.device_key).popleft()
                    self._active_devices.add(job.device_key)
                    if job.exclusive:
                        self._exclusive_device = job.device_key
                    del self._reserving[ticket]
            if not claim:
                try:
                    if scope is not None:
                        with scope:
                            pass
                finally:
                    with self._condition:
                        if self._reserving.get(ticket) is reservation:
                            del self._reserving[ticket]
                            self._condition.notify_all()
                continue
''' + src[y:]
    for a, b in [
        ('        self._ticket = 0\n', '        self._ticket = 0\n        self._reserving: dict[int, object] = {}\n'),
        ('            if now < candidate.retry_dispatch_at:\n',
         '            if candidate.ticket in self._reserving or now < candidate.retry_dispatch_at:\n'),
    ]:
        assert new.count(a) == 1
        new = new.replace(a, b)
    assert blob(new.encode()) == NEW_VARIANT
    name = "netconsole.core._d42_verified_task61"
    module = types.ModuleType(name)
    sys.modules[name] = module
    exec(compile(new, "<verified task-61 source>", "exec"), module.__dict__)
    return module


if __name__ == "__main__":
    result = probe(exact_new_variant())
    result["prior_candidate_blob"] = result["candidate_blob"]
    result["candidate_blob"] = NEW_VARIANT
    print(json.dumps(result, sort_keys=True), flush=True)
    assert result["old_pending_cancelled"]
    assert not result["before_release"]["second_old_reservation"]
    assert result["before_release"]["new_owner_before_old_release"]
    assert result["old_reservations"] == result["lease_releases"] == 1
    assert result["old_owner_callbacks"] == 0 and result["new_owner_callbacks"] == 1
    assert not result["leases_released_under_condition"] and not result["surviving_workers"]
    assert all(result["final_budget"][k] == 0 for k in (
        "dispatched_slots", "pending_tickets", "parked_native_slots", "reserved_raw_bytes"))
