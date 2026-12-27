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


def _service(
    action: str, *, cas_result: bool = False
) -> tuple[GroundUnattendedApplicationService, _FullOrchestrationQueue]:
    supervisor = _FullOrchestrationQueue()
    supervisor.profile_updated = lambda: None
    run_state = {"start": None, "pause": "RUNNING", "resume": "PAUSED"}[action]
    repository = SimpleNamespace(
        get_profile=lambda: SimpleNamespace(enabled=True),
        get_active_run=lambda: (
            None if run_state is None else {"run_id": "run-1", "state": run_state}
        ),
        set_run_scheduling_paused=lambda *_args, **_kwargs: cas_result,
    )
    service = object.__new__(GroundUnattendedApplicationService)
    service.site_id = "site-1"
    service.repository = repository
    service.supervisor = supervisor
    service._legacy_collection_is_blocked = lambda: False
    service._validate_network_profile = lambda *_args, **_kwargs: None
    return service, supervisor


def test_full_ground_command_queue_returns_retryable_start_admission_error() -> None:
    service, supervisor = _service("start")

    with pytest.raises(GroundUnattendedError) as failure:
        service.start_now("site-1")

    assert failure.value.code == "GROUND_ORCHESTRATION_QUEUE_FULL"
    assert failure.value.status_code == 503
    assert supervisor.actions == ["start"]


@pytest.mark.parametrize(
    ("action", "expected_code"),
    [("pause", "RUN_NOT_PAUSABLE"), ("resume", "RUN_NOT_RESUMABLE")],
)
def test_pause_and_resume_report_transactional_state_conflict(
    action: str, expected_code: str
) -> None:
    service, supervisor = _service(action, cas_result=False)

    with pytest.raises(GroundUnattendedError) as failure:
        getattr(service, action)("site-1")

    assert failure.value.code == expected_code
    assert failure.value.status_code == 409
    assert supervisor.actions == []


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_pause_and_resume_do_not_depend_on_command_queue_capacity(action: str) -> None:
    service, supervisor = _service(action, cas_result=True)

    response = getattr(service, action)("site-1")

    assert response.state == ("PAUSED" if action == "pause" else "RUNNING")
    assert supervisor.actions == []
