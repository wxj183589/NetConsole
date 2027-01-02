"""Bounded Static Radio/WLAN identities, never ordinary-device observations."""
from contextlib import closing

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_fit_ap_catalog import _open_static, _require_scope


def read_fit_ap_subresources(site, *, ac_id, fit_ap_id, resource_kind, after_id=None, limit=100):
    ac_id, fit_ap_id = require_id(ac_id), require_id(fit_ap_id)
    after = 0 if after_id is None else require_id(after_id)
    if resource_kind not in ("radios", "wlans") or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid FIT-AP subresource page")
    table, column = {"radios": ("fit_ap_radios", "radio_id"), "wlans": ("fit_ap_wlans", "wlan_id")}[resource_kind]
    with site.transaction_guard(), closing(_open_static(site)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _require_scope(db, site.site_id, ac_id)
        if db.execute("SELECT 1 FROM fit_ap_devices WHERE ac_id=? AND fit_ap_id=?", (ac_id, fit_ap_id)).fetchone() is None:
            raise LookupError("FIT-AP is not registered under the selected AC")
        rows = db.execute(f"SELECT {column} FROM {table} WHERE fit_ap_id=? AND {column}>? ORDER BY {column} LIMIT ?",
                          (fit_ap_id, after, limit + 1)).fetchall()
    if not site.active():
        raise PermissionError("FIT-AP site lease ended")
    more, rows = len(rows) > limit, rows[:limit]
    return {"entity_kind": "FIT_AP", "ac_id": encode_id(ac_id), "fit_ap_id": encode_id(fit_ap_id),
            "resource_kind": resource_kind, "items": [encode_id(row[0]) for row in rows],
            "next_after_id": encode_id(rows[-1][0]) if more else None}
