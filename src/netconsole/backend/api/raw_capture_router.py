from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from netconsole.backend.api.site_storage_router import _desktop
from netconsole.services.raw_capture import RawCaptureError, RawCaptureStore
from netconsole.services.site_manager import SiteManager


class RawCaptureClearRequest(BaseModel):
    task_id: str = Field(default="", max_length=128)
    task_type: str = Field(default="", max_length=128)
    before: str = Field(default="", max_length=64)


router = APIRouter(
    prefix="/diagnostic/raw-captures",
    tags=["diagnostic-raw-capture"],
    dependencies=[Depends(_desktop)],
)


def _site_name(request: Request) -> str:
    query = getattr(request.app.state, "trackside_ap_business_query_service", None)
    try:
        candidate = query.current_site_id() if query is not None else SiteManager(request.app.state.paths).get_current_site()
        return SiteManager(request.app.state.paths).validate_site_name(candidate)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="当前局点无效") from exc


def _store(request: Request) -> RawCaptureStore:
    return RawCaptureStore(request.app.state.paths)


@router.get("")
def list_raw_captures(request: Request) -> dict[str, object]:
    site = _site_name(request)
    store = _store(request)
    return {"site_id": site, "settings": store.settings(), "items": store.list(site), "usage": store.usage(site)}


@router.get("/usage")
def raw_capture_usage(request: Request) -> dict[str, object]:
    site = _site_name(request)
    store = _store(request)
    return {"site_id": site, "settings": store.settings(), "usage": store.usage(site)}


@router.get("/{capture_id}/download")
def download_raw_capture(request: Request, capture_id: str) -> FileResponse:
    site = _site_name(request)
    store = _store(request)
    if not any(str(item.get("capture_id") or "") == capture_id for item in store.list(site)):
        raise HTTPException(status_code=404, detail="原始采集批次不存在")
    path = store.root(site) / f"{capture_id}.zip"
    return FileResponse(path, media_type="application/zip", filename=f"netconsole-raw-capture-{capture_id}.zip")


@router.delete("/{capture_id}")
def delete_raw_capture(request: Request, capture_id: str) -> dict[str, object]:
    site = _site_name(request)
    try:
        deleted = _store(request).delete(site, capture_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="原始采集批次不存在")
    return {"deleted": 1, "capture_id": capture_id, "usage": _store(request).usage(site)}


@router.post("/clear")
def clear_raw_captures(request: Request, payload: RawCaptureClearRequest) -> dict[str, object]:
    site = _site_name(request)
    try:
        result = _store(request).clear(site, task_id=payload.task_id.strip(), task_type=payload.task_type.strip(), before=payload.before.strip())
    except RawCaptureError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {**result, "usage": _store(request).usage(site)}


__all__ = ["router"]
