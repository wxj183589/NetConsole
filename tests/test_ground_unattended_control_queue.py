from __future__ import annotations

from types import SimpleNamespace

import pytest

from netconsole.services.ground_unattended.application_service import (
    GroundUnattendedApplicationService,
    GroundUnattendedError,
)


class _FullOrchestrationQueue:
    def __init__(self) -> None:
        self.actions: list[str] = []

    def request(self, action: str) -> None:
        self.actions.append(action)
        raise RuntimeError("GROUND_ORCHESTRATION_QUEUE_FULL")


def _service(action: str) -> tuple[GroundUnattendedApplicationService, _FullOrchestrationQueue]:
    supervisor = _FullOrchestrationQueue()
    run_state = {"start": None, "pause": "RUNNING", "resume": "PAUSED"}[action]
    repository = SimpleNamespace(
        get_profile=lambda: SimpleNamespace(enabled=True),
        get_active_run=lambda: (
            None if run_state is None else {"run_id": "run-1", "state": run_state}
        ),
    )
    service = object.__new__(GroundUnattendedApplicationService)
    service.site_id = "site-1"
    service.repository = repository
    service.supervisor = supervisor
    service._legacy_collection_is_blocked = lambda: False
    service._validate_network_profile = lambda *_args, **_kwargs: None
    return service, supervisor


@pytest.mark.parametrize("action", ["start", "pause", "resume"])
def test_full_ground_command_queue_returns_retryable_admission_error(action: str) -> None:
    service, supervisor = _service(action)

    with pytest.raises(GroundUnattendedError) as failure:
        (service.start_now if action == "start" else getattr(service, action))("site-1")

    assert failure.value.code == "GROUND_ORCHESTRATION_QUEUE_FULL"
    assert failure.value.status_code == 503
    assert supervisor.actions == [action]
