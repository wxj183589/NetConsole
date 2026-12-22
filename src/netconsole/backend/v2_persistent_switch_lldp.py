"""Bounded current switch LLDP route on an authenticated closed integer Catalog."""

import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Response

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_switch_lldp import SwitchLldpPageChanged, read_switch_lldp_current

_NO_STORE = {"Cache-Control": "no-store"}


def _id(value: str) -> int:
    try:
        if re.fullmatch("[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer switch LLDP identity", headers=_NO_STORE) from None


def install_persistent_switch_lldp_route(app: FastAPI, site, launch_id: str) -> None:
    @app.get("/api/v2/integer/catalog/switch-lldp")
    def switch_lldp(
        response: Response, site_id: str, requested_launch_id: str, device_id: str, address_id: str,
        cursor: str | None = Query(None, max_length=68), limit: int = Query(40, ge=1, le=100),
    ) -> dict:
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch LLDP scope changed", headers=_NO_STORE)
        switch, address = _id(device_id), _id(address_id)
        if cursor is not None and re.fullmatch(r"[a-f0-9]{64}:[1-9][0-9]{0,2}", cursor) is None:
            raise HTTPException(400, "invalid switch LLDP cursor", headers=_NO_STORE)
        try:
            page = read_switch_lldp_current(site, device_id=switch, address_id=address, limit=limit, cursor=cursor)
        except LookupError:
            raise HTTPException(404, "switch LLDP target is not enrolled", headers=_NO_STORE) from None
        except SwitchLldpPageChanged:
            raise HTTPException(409, "switch LLDP observation changed", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError):
            raise HTTPException(503, "switch LLDP current data unavailable", headers=_NO_STORE) from None
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id, "device_id": encode_id(switch),
            "address_id": encode_id(address), **page,
        }
