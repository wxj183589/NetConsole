from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import Field

from netconsole.core.runtime_environment import desktop_storage_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.models.api.common import ApiModel
from netconsole.services.online_mr.synthetic_test_source import SyntheticOnlineMrTestSource


router = APIRouter(prefix="/dev/online-mr-synthetic", tags=["development"])


class CreateSyntheticSessionRequest(ApiModel):
    site_id: str = Field(min_length=1, max_length=120)
    session_id: str = Field(min_length=1, max_length=120)
    mr_name: str = Field(min_length=1, max_length=120)
    device_id: int | str
    device_name: str = Field(min_length=1, max_length=160)


class AppendSyntheticSampleRequest(ApiModel):
    timestamp: str = Field(min_length=1, max_length=40)
    metrics: dict[str, float | None]
    radio: int = Field(default=1, ge=1, le=16)


class SyntheticMetricFailuresRequest(ApiModel):
    statuses: list[int] = Field(min_length=1, max_length=20)


@router.post("/sessions")
def create_session(request: Request, payload: CreateSyntheticSessionRequest) -> dict[str, object]:
    source = _source(request)
    try:
        return source.create_session(**payload.model_dump())
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/samples")
def append_sample(
    request: Request,
    session_id: str,
    payload: AppendSyntheticSampleRequest,
) -> dict[str, object]:
    source = _source(request)
    try:
        return source.append_sample(session_id, **payload.model_dump())
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/actions/{action}")
def transition(request: Request, session_id: str, action: str) -> dict[str, object]:
    try:
        return _source(request).transition(session_id, action)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/failures")
def fail_next_metrics(
    request: Request,
    session_id: str,
    payload: SyntheticMetricFailuresRequest,
) -> dict[str, object]:
    try:
        return _source(request).fail_next_metrics(session_id, payload.statuses)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/sessions/{session_id}")
def session_status(request: Request, session_id: str) -> dict[str, object]:
    try:
        return _source(request).session_status(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def cleanup_session(request: Request, session_id: str) -> None:
    try:
        _source(request).cleanup(session_id)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


def _source(request: Request) -> SyntheticOnlineMrTestSource:
    host = request.client.host if request.client is not None else ""
    isolated_test_runtime = (
        request.app.state.runtime_mode is RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_RUNTIME_MODE", "").strip().casefold() == RuntimeMode.TEST.value
    )
    if (
        not isolated_test_runtime
        or desktop_storage_mode() != "isolated_test"
        or request.url.hostname not in {"127.0.0.1", "localhost", "::1"}
        or host not in {"127.0.0.1", "::1", "testclient"}
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="isolated test runtime required")
    source = getattr(request.app.state, "online_mr_synthetic_test_source", None)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="synthetic source is disabled")
    return source


__all__ = ["router"]
