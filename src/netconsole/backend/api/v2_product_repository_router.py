"""Read-only views on the site's V2 authorities. No client-selected storage paths."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from netconsole.core.v2_identity_contract import ObservationKey, StreamKey
from netconsole.services.v2_product_repository import (
    ProductRepositoryReader,
    RepositoryUnavailable,
)

router = APIRouter(prefix="/v2/sites/{site_uuid}", tags=["v2-repository"])


def _reader(request: Request, site_uuid: str) -> ProductRepositoryReader:
    reader = request.app.state.v2_repository_reader
    if site_uuid != reader.site:
        raise HTTPException(status_code=404, detail="Unknown V2 site")
    return reader


@router.get("/repository")
def repository(request: Request, site_uuid: str) -> dict:
    reader = _reader(request, site_uuid)
    try:
        return reader.domains()
    except RepositoryUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="V2 repository unavailable"
        ) from exc


@router.get("/observations/{source}/{session}/{generation}/{sequence}")
def observation(
    request: Request,
    site_uuid: str,
    source: str,
    session: str,
    generation: str,
    sequence: int,
) -> dict:
    reader = _reader(request, site_uuid)
    try:
        key = ObservationKey(
            StreamKey(site_uuid, source, session, generation), sequence
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Invalid V2 observation identity"
        ) from exc
    try:
        result = reader.observation(key)
    except RepositoryUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="V2 repository unavailable"
        ) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Unknown V2 observation")
    return result
