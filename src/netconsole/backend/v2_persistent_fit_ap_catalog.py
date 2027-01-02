"""Authenticated AC-scoped reads for independent FIT-AP entities."""

import re
import sqlite3

from fastapi import HTTPException, Query, Request, Response

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_fit_ap_address_catalog import read_fit_ap_address_catalog
from netconsole.repositories.v2_persistent_fit_ap_subresources import read_fit_ap_subresources

from netconsole.repositories.v2_fit_ap_collection_subjects import read_fit_ap_collection_subjects
from netconsole.repositories.v2_persistent_fit_ap_catalog import (
    read_fit_ap_catalog,
    read_fit_ap_catalog_detail,
)

_NO_STORE = {"Cache-Control": "no-store"}


def _id(value):
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise HTTPException(400, "invalid FIT-AP integer identity", headers=_NO_STORE)
    try:
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid FIT-AP integer identity", headers=_NO_STORE) from None


def install_persistent_fit_ap_catalog_routes(app, site, launch_id):
    """Mount only the independent v4 directories on the pinned split lease."""
    if type(site) is not _ReadOnlySite or site.site_schema != FIT_AP_SPLIT_SITE_VERSION or not site.active():
        raise PermissionError("active split FIT-AP Catalog lease required")
    def check(request, response, site_id, requested_launch_id, allowed):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "FIT-AP catalog scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - allowed:
            raise HTTPException(400, "FIT-AP catalog accepts exact scope only", headers=_NO_STORE)

    def read(operation):
        try:
            result = operation(site)
            return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **result}
        except LookupError:
            raise HTTPException(404, "FIT-AP catalog target unavailable", headers=_NO_STORE) from None
        except PermissionError:
            raise HTTPException(409, "FIT-AP catalog lease unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError, TypeError):
            raise HTTPException(503, "independent FIT-AP catalog unavailable", headers=_NO_STORE) from None

    path = "/api/v2/integer/catalog/acs/{ac_id}/fit-aps"

    @app.get(path)
    def listing(request: Request, response: Response, ac_id: str, site_id: str, requested_launch_id: str,
                after_fit_ap_id: str | None = None, limit: int = Query(100, ge=1, le=500)):
        check(request, response, site_id, requested_launch_id,
              {"site_id", "requested_launch_id", "after_fit_ap_id", "limit"})
        ac = _id(ac_id)
        after = None if after_fit_ap_id is None else _id(after_fit_ap_id)
        return read(lambda owned: read_fit_ap_catalog(owned, ac_id=ac, after_fit_ap_id=after, limit=limit))

    @app.get(path + "/{fit_ap_id}")
    def detail(request: Request, response: Response, ac_id: str, fit_ap_id: str,
               site_id: str, requested_launch_id: str):
        check(request, response, site_id, requested_launch_id, {"site_id", "requested_launch_id"})
        ac, ap = _id(ac_id), _id(fit_ap_id)
        return read(lambda owned: read_fit_ap_catalog_detail(owned, ac_id=ac, fit_ap_id=ap))

    @app.get(path + "/{fit_ap_id}/management-addresses")
    def addresses(request: Request, response: Response, ac_id: str, fit_ap_id: str,
                  site_id: str, requested_launch_id: str):
        check(request, response, site_id, requested_launch_id, {"site_id", "requested_launch_id"})
        ac, ap = _id(ac_id), _id(fit_ap_id)
        return read(lambda owned: read_fit_ap_address_catalog(owned, ac_id=ac, fit_ap_id=ap))

    @app.get(path + "/{fit_ap_id}/subresources/{resource_kind}")
    def subresources(request: Request, response: Response, ac_id: str, fit_ap_id: str,
                     resource_kind: str, site_id: str, requested_launch_id: str,
                     after_id: str | None = None, limit: int = Query(100, ge=1, le=100)):
        check(request, response, site_id, requested_launch_id,
              {"site_id", "requested_launch_id", "after_id", "limit"})
        if resource_kind not in ("radios", "wlans"):
            raise HTTPException(400, "invalid FIT-AP subresource kind", headers=_NO_STORE)
        ac, ap = _id(ac_id), _id(fit_ap_id)
        after = None if after_id is None else _id(after_id)
        return read(lambda owned: read_fit_ap_subresources(owned, ac_id=ac, fit_ap_id=ap,
                    resource_kind=resource_kind, after_id=after, limit=limit))

    @app.get(path + "/{fit_ap_id}/collection-subjects/{domain}")
    def subjects(request: Request, response: Response, ac_id: str, fit_ap_id: str, domain: str,
                 site_id: str, requested_launch_id: str, task_id: str, session_id: str,
                 observation_kind: str = Query(min_length=1, max_length=64),
                 after_ordinal: str | None = None, limit: int = Query(100, ge=1, le=100)):
        check(request, response, site_id, requested_launch_id,
              {"site_id", "requested_launch_id", "task_id", "session_id", "observation_kind", "after_ordinal", "limit"})
        if domain not in ("tasks", "history"):
            raise HTTPException(400, "invalid FIT-AP subject domain", headers=_NO_STORE)
        ac, ap, task, session = _id(ac_id), _id(fit_ap_id), _id(task_id), _id(session_id)
        after = None if after_ordinal is None else _id(after_ordinal)
        return read(lambda owned: read_fit_ap_collection_subjects(owned, ac_id=ac, fit_ap_id=ap,
                    domain=domain, task_id=task, session_id=session, observation_kind=observation_kind,
                    after_ordinal=after, limit=limit))
