from dataclasses import dataclass
from types import SimpleNamespace

from netconsole.backend.v2_product_runtime_heartbeat_batch import ProductHeartbeatBatch
from netconsole.core.v2_collection_scheduler import ScheduleAdmission


def test_heartbeat_batch_continues_after_one_scheduler_admission_rejection():
    calls = []

    @dataclass(frozen=True)
    class Target:
        device_id: int
        address_id: int

    class Scheduler:
        max_active = 1

        def budget_snapshot(self):
            return {"parked_native_slots": 0}

        def submit(self, job_id, _device_key, _run, **_kwargs):
            calls.append(job_id)
            return ScheduleAdmission.RESOURCE_HOLD, None

    class Runtime:
        enrollment = SimpleNamespace(site_id=8)

        def preview_target(self, device_id, address_id):
            return SimpleNamespace(address=f"192.0.2.{device_id}", role="PRIMARY")

    batch = ProductHeartbeatBatch(Runtime(), Scheduler(), lambda: True)
    first = Target(11, 21)
    second = Target(33, 23)

    result = batch.run((first, second))

    assert calls == ["HEARTBEAT:8:11", "HEARTBEAT:8:33"]
    assert result["state"] == "FAILED"
    assert all(row["reason"] == ScheduleAdmission.RESOURCE_HOLD for row in result["items"])
