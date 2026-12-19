"""Development child enrollment from a writer pin over the private startup pipe."""

from dataclasses import fields
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as RoutePath

from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.models.api.ground_unattended import (
    GROUND_V2_RUN_ID_PATTERN,
    GroundModeRunStatusDTO,
)
from netconsole.services.ground_unattended.application_service import (
    GroundUnattendedError,
)
from netconsole.services.v2_ground_run_registry import (
    GroundTerminalRunPin,
    GroundTerminalRunReader,
)

_NO_STORE = {"Cache-Control": "no-store"}
_IDENTITY_KEYS = ("directory_identity", "lock_identity", "ledger_identity")


def register_terminal_receipt(
    app: FastAPI, *, active: Path, authority_site: str, payload: object,
) -> None:
    """Expose one writer-pinned terminal run, not a registry or recovery service."""
    if not isinstance(payload, dict) or set(payload) != {field.name for field in fields(GroundTerminalRunPin)}:
        raise ValueError("invalid writer terminal pin")
    if payload["authority_site"] != authority_site:
        raise ValueError("terminal pin differs from the enrolled repository")
    if any(not isinstance(payload[key], list) for key in _IDENTITY_KEYS):
        raise ValueError("invalid terminal file identity")
    pin = GroundTerminalRunPin(**{
        **payload,
        "mode": CollectionMode(payload["mode"]),
        **{key: tuple(payload[key]) for key in _IDENTITY_KEYS},
    })
    reader = GroundTerminalRunReader(active.parent / "ground-run-ledger", active, pin)
    # A stale pin, open writer, incomplete row, or substituted ledger must
    # fail startup, not become a newly admitted (or recovered) receipt.
    reader.status(pin.site, pin.mode, pin.run_id)

    @app.get("/api/rail-transit/ground-unattended/execution-runs/{run_id}")
    def terminal_receipt(
        request: Request,
        response: Response,
        run_id: str = RoutePath(pattern=GROUND_V2_RUN_ID_PATTERN),
        mode: Literal[CollectionMode.COLLECT_ONLY, CollectionMode.OFFLINE_REPLAY] = Query(),
        expected_site_id: str = Query(min_length=1, max_length=96),
    ) -> GroundModeRunStatusDTO:
        if sorted(key for key, _ in request.query_params.multi_items()) != ["expected_site_id", "mode"]:
            raise HTTPException(422, "expected one site and mode", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        try:
            return reader.status(expected_site_id, mode, run_id)
        except GroundUnattendedError as exc:
            raise HTTPException(
                exc.status_code,
                {"code": exc.code, "message": exc.message},
                headers=_NO_STORE,
            ) from exc
