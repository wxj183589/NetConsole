"""Read independent FIT-AP entities strictly within their selected AC."""

from contextlib import closing

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_STATIC_VERSION
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite


def _open_static(site):
    # Production supplies this view from the shared native four-store lease.
    # Never bypass its root/site/version verification with a path-only reader.
    if (type(site) is not _ReadOnlySite or not site.active() or "static" not in site.domains
            or site.site_schema != FIT_AP_SPLIT_STATIC_VERSION):
        raise PermissionError("FIT-AP Static lease unavailable")
    return site._open("static")


def _require_scope(db, site_id, ac_id):
    if db.execute("SELECT site_id,domain,version FROM site_meta").fetchall() != [
        (site_id, "static", FIT_AP_SPLIT_STATIC_VERSION),
    ]:
        raise ValueError("independent FIT-AP Static schema required")
    if db.execute("SELECT kind FROM devices WHERE device_id=?", (ac_id,)).fetchone() != ("ac",):
        raise LookupError("selected AC is not registered")


def _row(row):
    return {"entity_kind": "FIT_AP", "fit_ap_id": encode_id(row[0]), "ac_id": encode_id(row[1]),
            "name": row[2], "retired": bool(row[3])}


def read_fit_ap_catalog(site, *, ac_id, after_fit_ap_id=None, limit=100):
    ac_id = require_id(ac_id)
    after = 0 if after_fit_ap_id is None else require_id(after_fit_ap_id)
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("FIT-AP page limit must be between 1 and 500")
    if not site.active():
        raise PermissionError("FIT-AP site lease ended")
    with site.transaction_guard(), closing(_open_static(site)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _require_scope(db, site.site_id, ac_id)
        rows = db.execute(
            "SELECT fit_ap_id,ac_id,name,retired FROM fit_ap_devices "
            "WHERE ac_id=? AND fit_ap_id>? ORDER BY fit_ap_id LIMIT ?", (ac_id, after, limit + 1),
        ).fetchall()
    if not site.active():
        raise PermissionError("FIT-AP site lease ended")
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": [_row(row) for row in rows],
            "next_after_fit_ap_id": encode_id(rows[-1][0]) if more else None}


def read_fit_ap_catalog_detail(site, *, ac_id, fit_ap_id):
    ac_id, fit_ap_id = require_id(ac_id), require_id(fit_ap_id)
    if not site.active():
        raise PermissionError("FIT-AP site lease ended")
    with site.transaction_guard(), closing(_open_static(site)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _require_scope(db, site.site_id, ac_id)
        row = db.execute(
            "SELECT fit_ap_id,ac_id,name,retired FROM fit_ap_devices WHERE ac_id=? AND fit_ap_id=?",
            (ac_id, fit_ap_id),
        ).fetchone()
    if not site.active():
        raise PermissionError("FIT-AP site lease ended")
    if row is None:
        raise LookupError("FIT-AP is not registered under the selected AC")
    return _row(row)
