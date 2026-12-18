from __future__ import annotations

import threading

from netconsole.services.device_connection_health_application_service import (
    DeviceConnectionHealthCheckApplicationService,
)


def test_terminal_connection_health_states_are_bounded() -> None:
    service = DeviceConnectionHealthCheckApplicationService.__new__(
        DeviceConnectionHealthCheckApplicationService
    )
    service._lock = threading.RLock()
    service._states = {
        f"task-{index}": {"status": "COMPLETED", "terminal_at": index}
        for index in range(129)
    }
    service._cancel_events = {}

    service._prune_terminal_states()

    assert len(service._states) == 128
    assert "task-0" not in service._states
    assert "task-128" in service._states
