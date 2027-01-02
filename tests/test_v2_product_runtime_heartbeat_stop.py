"""Deterministic in-memory stop fanout; no native process or network."""
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from netconsole.backend.v2_product_runtime_heartbeat_batch import ProductHeartbeatBatch


@pytest.mark.parametrize("failure_at", ["pending", "owner"])
@pytest.mark.parametrize("method", ["request_stop", "request_shutdown"])
def test_stop_failure_still_signals_every_pending_and_native_owner(failure_at, method):
    failure = OSError("synthetic stop acknowledgement failure")
    scheduler = SimpleNamespace(cancel_pending=Mock())
    # Native owners are dictionary keys in the production batch.
    class Owner:
        def __init__(self):
            self.request_shutdown = Mock()
    first, second, released = Owner(), Owner(), Owner()
    batch = ProductHeartbeatBatch(object(), scheduler, lambda: True)
    futures = object(), object()
    batch._pending = {"first": futures[0], "second": futures[1]}
    batch._owners = {(1, 1): (first, {}), (2, 2): (second, {}), (3, 3): (released, {})}
    batch._native_released.add(released)
    if failure_at == "pending":
        scheduler.cancel_pending.side_effect = [failure, True]
    else:
        first.request_shutdown.side_effect = failure

    with pytest.raises(OSError) as raised:
        getattr(batch, method)()

    assert raised.value is failure
    assert batch._stop.is_set()
    assert scheduler.cancel_pending.call_args_list == [
        call("first", futures[0]), call("second", futures[1]),
    ]
    first.request_shutdown.assert_called_once_with()
    second.request_shutdown.assert_called_once_with()
    released.request_shutdown.assert_not_called()
    assert len(batch._owners) == 3 and len(batch._pending) == 2
    assert batch._closed is (method == "request_shutdown")

    scheduler.cancel_pending.side_effect = None
    first.request_shutdown.side_effect = None
    getattr(batch, method)()
    assert first.request_shutdown.call_count == second.request_shutdown.call_count == 2
    assert scheduler.cancel_pending.call_count == 4
    released.request_shutdown.assert_not_called()
