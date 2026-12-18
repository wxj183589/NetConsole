"""Read-only views on the site's V2 authorities. No client-selected storage paths."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from netconsole.core.v2_identity_contract import BatchKey, ObservationKey, StreamKey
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


def _lookup(read, *args):
    try:
        result = read(*args)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Invalid V2 identity or selector"
        ) from exc
    except RepositoryUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="V2 repository unavailable"
        ) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="No matching V2 evidence")
    return result


@router.get("/bindings/{authority}/{incarnation}/{domain}/{local_id}")
def binding(
    request: Request,
    site_uuid: str,
    authority: str,
    incarnation: str,
    domain: str,
    local_id: int,
) -> dict:
    reader = _reader(request, site_uuid)
    return _lookup(reader.device_binding, authority, incarnation, domain, local_id)


@router.get("/streams/{source}/{session}/{generation}/batches/{first}/{last}/receipts")
def receipts(
    request: Request,
    site_uuid: str,
    source: str,
    session: str,
    generation: str,
    first: int,
    last: int,
) -> dict:
    reader = _reader(request, site_uuid)

    def read():
        return reader.receipts(
            BatchKey(StreamKey(site_uuid, source, session, generation), first, last)
        )

    return _lookup(read)


@router.get(
    "/streams/{source}/{session}/{generation}/current/{kind}/{subject}/{parser}"
)
def current(
    request: Request,
    site_uuid: str,
    source: str,
    session: str,
    generation: str,
    kind: str,
    subject: str,
    parser: str,
) -> dict:
    reader = _reader(request, site_uuid)

    def read():
        return reader.current_projection(
            StreamKey(site_uuid, source, session, generation), kind, subject, parser
        )

    return _lookup(read)
