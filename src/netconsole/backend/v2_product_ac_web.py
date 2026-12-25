"""Read the selected AC Web target from the native product catalog."""

import json
import re
import sqlite3

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.core.feature_registry import FEATURE_BY_ID, FeatureStatus, ancestors_of
from netconsole.core.resources import package_resource_path
from netconsole.core.runtime_environment import app_root, is_packaged_runtime
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
from netconsole.services.device_web_service import DEFAULT_HTTPS_PORT, build_https_url


_FEATURE = "capability.ac.open_management"
_NO_STORE = {"Cache-Control": "no-store"}


def _ac_web_enabled() -> bool:
    # Read the same immutable product profile used at packaging. The V1 gate
    # initializes a logger through the machine data-root pointer, which is not
    # an authority in the native product process.
    path = (package_resource_path("assets", "runtime", "feature_flags.json") if is_packaged_runtime()
            else app_root() / "config" / "profiles" / "features" / "full.json")
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(profile, dict) or profile.get("schema_version") != 2:
            return False
        features = profile.get("features")
        item = FEATURE_BY_ID.get(_FEATURE)
        if item is None or item.status is not FeatureStatus.ENABLED or item.internal_only or not isinstance(features, dict):
            return False
        required = (_FEATURE, *ancestors_of(_FEATURE), *item.requires)
        return all(isinstance(state := features.get(key), dict)
                   and state.get("enabled") is True and state.get("visible") is True for key in required)
    except (OSError, ValueError):
        return False


def _integer_id(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value):
        raise ValueError("invalid management address identity")
    return require_id(int(value))


def install_ac_web_target(app: FastAPI, site, launch_id: str) -> None:
    @app.get("/api/v2/integer/catalog/ac-web-target")
    def ac_web_target(request: Request, response: Response, site_id: str, requested_launch_id: str,
                      ac_id: str, address_id: str) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "AC Web scope changed", headers=_NO_STORE)
        if sorted(key for key, _ in request.query_params.multi_items()) != ["ac_id", "address_id", "requested_launch_id", "site_id"]:
            raise HTTPException(400, "invalid AC Web identity query", headers=_NO_STORE)
        if not _ac_web_enabled():
            raise HTTPException(403, "AC Web feature unavailable", headers=_NO_STORE)
        try:
            device, address = _integer_id(ac_id), _integer_id(address_id)
        except ValueError:
            raise HTTPException(400, "invalid AC Web management identity", headers=_NO_STORE) from None
        try:
            target = preview_runtime_target(site, device, address)
        except (ValueError, PermissionError):
            raise HTTPException(404, "AC Web management address unavailable", headers=_NO_STORE) from None
        except (OSError, RuntimeError, sqlite3.Error):
            raise HTTPException(503, "AC Web catalog unavailable", headers=_NO_STORE) from None
        if target.kind != "ac" or target.role not in {"PRIMARY", "BACKUP"} or "%" in target.address:
            raise HTTPException(404, "AC Web management address unavailable", headers=_NO_STORE)
        url = build_https_url(target.address, DEFAULT_HTTPS_PORT)
        if url is None or not site.active():
            raise HTTPException(503, "AC Web catalog unavailable", headers=_NO_STORE)
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id,
                "ac_id": encode_id(device), "address_id": encode_id(address),
                "role": target.role, "address": target.address, "url": url}
