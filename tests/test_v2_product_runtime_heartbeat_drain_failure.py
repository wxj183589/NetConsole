"""Drain acknowledgement failure must not starve independent parked owners."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from netconsole.backend.v2_product_runtime_heartbeat_batch import ProductHeartbeatBatch


@pytest.mark.parametrize("failure_at", ["close", "release"])
def test_drain_failure_retains_exact_owner_and_continues_siblings(failure_at):
    failure = OSError("synthetic drain acknowledgement failure")
    class Owner:
        def __init__(self):
            self.close = Mock(return_value=True)
    first, second = Owner(), Owner()
    first_row = {"run_id": "11", "reason": "NATIVE_EXIT_UNCONFIRMED"}
    second_row = {"run_id": "12", "reason": "NATIVE_EXIT_UNCONFIRMED"}
    scheduler = SimpleNamespace(release_parked_device=Mock(return_value=True))
    batch = ProductHeartbeatBatch(SimpleNamespace(enrollment=SimpleNamespace(site_id=8)), scheduler, lambda: True)
    batch._owners = {(1, 1): (first, first_row), (2, 2): (second, second_row)}
    batch._record = Mock(return_value=True)
    if failure_at == "close":
        first.close.side_effect = failure
    else:
        scheduler.release_parked_device.side_effect = [failure, True]

    with pytest.raises(OSError) as raised:
        batch.shutdown_drained()

    assert raised.value is failure
    first.close.assert_called_once_with()
    second.close.assert_called_once_with()
    assert batch._owners == {(1, 1): (first, first_row)}
    assert batch._drained_runs == {12}
    assert batch.busy
    first.close.side_effect = None
    scheduler.release_parked_device.side_effect = None
    assert batch.shutdown_drained() is True
    assert not batch._owners and batch._drained_runs == {11, 12}
    assert second.close.call_count == 1
