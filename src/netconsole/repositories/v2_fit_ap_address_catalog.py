"""Read-only management address data for an exact independent FIT-AP."""

from contextlib import closing
import ipaddress

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_fit_ap_catalog import _open_static, _require_scope
from netconsole.repositories.v2_typed_fit_ap_target import fit_ap_target_schema_present


def read_fit_ap_address_catalog(site, *, ac_id, fit_ap_id):
    """Return address roles as data, never as collection or writer authority."""
    ac_id, fit_ap_id = require_id(ac_id), require_id(fit_ap_id)
    with site.transaction_guard(), closing(_open_static(site)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _require_scope(db, site.site_id, ac_id)
        if db.execute(
            "SELECT 1 FROM fit_ap_devices WHERE ac_id=? AND fit_ap_id=?",
            (ac_id, fit_ap_id),
        ).fetchone() is None:
            raise LookupError("FIT-AP is not registered under the selected AC")
        if not fit_ap_target_schema_present(db):
            raise ValueError("independent FIT-AP address capability unavailable")
        rows = db.execute(
            "SELECT address_id,role,address,entity_kind FROM fit_ap_management_addresses "
            "WHERE fit_ap_id=? ORDER BY CASE role WHEN 'PRIMARY' THEN 0 ELSE 1 END,address_id",
            (fit_ap_id,),
        ).fetchall()
        items = []
        roles = set()
        for address_id, role, address, kind in rows:
            if (kind != "FIT_AP" or role not in {"PRIMARY", "BACKUP"} or role in roles
                    or str(ipaddress.ip_address(address)) != address):
                raise ValueError("invalid independent FIT-AP management address")
            roles.add(role)
            items.append({"entity_kind": "FIT_AP", "address_id": encode_id(require_id(address_id)),
                          "role": role, "address": address})
    if not site.active():
        raise PermissionError("FIT-AP site lease ended")
    return {"entity_kind": "FIT_AP", "ac_id": encode_id(ac_id),
            "fit_ap_id": encode_id(fit_ap_id), "items": items}
