from concurrent.futures import Future
from time import monotonic
from types import SimpleNamespace

import pytest

from netconsole.backend.v2_product_ac_resource_batch import AcResourceBatchTarget, ProductAcResourceBatch
from netconsole.backend.v2_product_optical_batch import OpticalGroupTarget, ProductOpticalBatch


class _Scheduler:
    max_active = 2


@pytest.mark.parametrize(
    ("batch_type", "target_type", "first_key"),
    [
        (ProductAcResourceBatch, AcResourceBatchTarget, "ac_id"),
        (ProductOpticalBatch, OpticalGroupTarget, "device_id"),
    ],
)
def test_one_scheduler_rejection_does_not_halt_independent_batch_target(batch_type, target_type, first_key):
    batch = batch_type(SimpleNamespace(_admission=object()), _Scheduler(), lambda: True)
    batch._rows = [{"state": "waiting"}, {"state": "waiting"}]
    targets = (
        target_type("11", "12", "PRIMARY", "192.0.2.11")
        if first_key == "ac_id" else
        target_type("11", "12", "21", "PRIMARY", "192.0.2.11"),
        target_type("13", "14", "PRIMARY", "192.0.2.13")
        if first_key == "ac_id" else
        target_type("13", "14", "23", "PRIMARY", "192.0.2.13"),
    )

    def submit(index, target, key, store):
        if index == 0:
            batch._change(index, state="not_submitted", reason="scheduler_unavailable")
            return None
        future = Future()
        batch._change(index, state="observed")
        future.set_result(True)
        return f"job-{index}", future, monotonic() + 5

    if batch_type is ProductAcResourceBatch:
        batch._run_target = lambda index, target, key, store, _origin: submit(index, target, key, store)
        batch._run_waves(targets, ("scope-1", "scope-2"), None, None)
    else:
        batch._submit = submit
        batch._run_waves(targets, ("scope-1", "scope-2"), None)

    assert batch._rows[0]["state"] == "not_submitted"
    assert batch._rows[1]["state"] == "observed"
