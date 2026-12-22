"""Read-only optical route installed only inside the authenticated integer Catalog."""

import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Response

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current

_NO_STORE = {"Cache-Control": "no-store"}


def _id(value: str) -> int:
    try:
        if re.fullmatch("[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer FIT-AP optical identity", headers=_NO_STORE) from None


def install_persistent_fit_ap_optical_route(app: FastAPI, site, launch_id: str) -> None:
    """Attach to the existing Desktop-session middleware and parent-owned lease."""

    @app.get("/api/v2/integer/catalog/fit-ap-optical")
    def fit_ap_optical(
        response: Response, site_id: str, requested_launch_id: str, fit_ap_id: str, address_id: str,
        after: str = Query("", max_length=80), limit: int = Query(40, ge=1, le=100),
    ) -> dict:
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 optical scope changed", headers=_NO_STORE)
        ap, address = _id(fit_ap_id), _id(address_id)
        if any(ord(c) < 32 for c in after):
            raise HTTPException(400, "invalid optical cursor", headers=_NO_STORE)
        try:
            rows, cursor = read_fit_ap_optical_current(site, fit_ap_id=ap, address_id=address, after=after, limit=limit)
        except LookupError:
            raise HTTPException(404, "FIT-AP optical target is not enrolled", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError):
            raise HTTPException(503, "FIT-AP optical data is unavailable", headers=_NO_STORE) from None
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id, "fit_ap_id": encode_id(ap),
            "address_id": encode_id(address), "next_cursor": cursor, "items": [{
                "interface": interface, "ac_id": encode_id(ac), "source_id": encode_id(source),
                "generation_id": encode_id(generation), "observed_at_ns": str(stamp), "rx_dbm": rx, "tx_dbm": tx,
            } for interface, ac, source, generation, stamp, rx, tx in rows],
        }
