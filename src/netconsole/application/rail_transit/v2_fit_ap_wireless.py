"""AC-scoped wireless consumption; membership is not a measured observation.

Readers are injected by the AC owner. They must verify original Task/Session,
subject and Raw receipt before returning observations. This module neither
opens a store nor resolves a physical AP by name, address or a naked integer.
"""

from copy import deepcopy

from netconsole.core.v2_integer_identity import encode_id, require_id


def read_fit_ap_wireless(site, *, ac_id, fit_ap_id, read_detail, read_members,
                         read_observations=None):
    """Project one already-authorized AP using existing owner read callbacks.

    The caller holds the native site lease; its transaction guard also fences
    reassignment while detail, membership and verified observations are read.
    A missing/failed observation source leaves measured values unknown. It
    never promotes Static membership to online, zero power or a Radio parent.
    """
    ac_id, fit_ap_id = require_id(ac_id), require_id(fit_ap_id)
    site_id = require_id(site.site_id)
    if not site.active():
        raise PermissionError("wireless site lease ended")
    with site.transaction_guard():
        detail = deepcopy(read_detail(site, ac_id=ac_id, fit_ap_id=fit_ap_id))
        expected = {"entity_kind": "FIT_AP", "fit_ap_id": encode_id(fit_ap_id), "ac_id": encode_id(ac_id)}
        if (type(detail) is not dict or not _same_scope(detail, expected)
                or detail.get("retired") is not False):
            raise PermissionError("wireless target is not an active AP of the selected AC")
        members = read_members(site, ac_id=ac_id, fit_ap_id=fit_ap_id)
        if type(members) is not dict or set(members) != {"radio_ids", "wlan_ids"}:
            raise ValueError("wireless member reader returned invalid scope")
        radio_ids, wlan_ids = (_member_ids(members[key]) for key in ("radio_ids", "wlan_ids"))
        observations = None
        if read_observations is not None:
            observations = read_observations(site, ac_id=ac_id, fit_ap_id=fit_ap_id)
            if observations is not None and (
                type(observations) is not dict
                or not _same_scope(observations, {"site_id": encode_id(site_id), **expected})
            ):
                raise PermissionError("wireless observation belongs to another typed target")
        # A concurrent retirement/reassignment must not return an old projection.
        if read_detail(site, ac_id=ac_id, fit_ap_id=fit_ap_id) != detail or not site.active():
            raise PermissionError("wireless AP scope changed during read")
    return {"site_id": encode_id(site_id), **expected,
            "radios": [{"radio_id": encode_id(key), "observation": None} for key in radio_ids],
            "wlans": [{"wlan_id": encode_id(key), "observation": None} for key in wlan_ids],
            "observations_status": "unavailable" if observations is None else "owner_verified",
            "observations": deepcopy(observations)}


def _member_ids(values):
    if type(values) is not tuple or len(values) > 1024:
        raise ValueError("wireless membership must be a bounded immutable sequence")
    for value in values:
        require_id(value)
    if len(set(values)) != len(values):
        raise ValueError("wireless membership is ambiguous")
    return sorted(values)


def _same_scope(actual, expected):
    return all(type(actual.get(key)) is type(value) and actual[key] == value for key, value in expected.items())


def read_current_fit_ap_wireless(site, root, *, ac_id, fit_ap_id, execution_address_id,
                                 expected_task_id, expected_session_id, expected_receipt_sha256):
    """Read a selected native-verified inventory; Radio/WLAN measures stay unknown.

    B owns the Current/Raw/subject verification. Only the bound original
    inventory row is parsed here: supplemental command rows cannot be joined
    by AP name/IP to invent wireless measurements or a WLAN-to-Radio edge.
    """
    from contextlib import closing
    from dataclasses import asdict

    from netconsole.application.rail_transit.v2_fit_ap_current_observation import (
        read_verified_fit_ap_current_observations,
    )
    from netconsole.parsers.h3c.ac.wlan_ap_parser import _parse_ap_row
    from netconsole.repositories.v2_persistent_fit_ap_catalog import read_fit_ap_catalog_detail

    def members(held_site, *, ac_id, fit_ap_id):
        # The preceding detail reader authorizes the same AC/AP under this gate.
        with closing(held_site._open("static")) as db:
            return {key: tuple(row[0] for row in db.execute(sql, (fit_ap_id,))) for key, sql in (
                ("radio_ids", "SELECT radio_id FROM fit_ap_radios WHERE fit_ap_id=? ORDER BY radio_id LIMIT 1025"),
                ("wlan_ids", "SELECT wlan_id FROM fit_ap_wlans WHERE fit_ap_id=? ORDER BY wlan_id LIMIT 1025"),
            )}

    def observations(held_site, *, ac_id, fit_ap_id):
        rows = read_verified_fit_ap_current_observations(
            held_site, root, ac_id=ac_id, fit_ap_id=fit_ap_id, execution_address_id=execution_address_id,
            expected_task_id=expected_task_id, expected_session_id=expected_session_id,
            expected_receipt_sha256=expected_receipt_sha256, limit=2,
        )
        if not rows:
            return None
        if len(rows) != 1:
            raise ValueError("wireless Current has ambiguous original AP observations")
        row = rows[0]
        parsed = _parse_ap_row(row.original_line.strip())
        if parsed is None:
            raise ValueError("wireless Current inventory row is not parseable")
        return {"site_id": encode_id(held_site.site_id), "entity_kind": row.entity_kind,
                "ac_id": encode_id(row.ac_id), "fit_ap_id": encode_id(row.fit_ap_id),
                "inventory": parsed, "evidence": asdict(row)}

    return read_fit_ap_wireless(site, ac_id=ac_id, fit_ap_id=fit_ap_id,
                               read_detail=read_fit_ap_catalog_detail, read_members=members,
                               read_observations=observations)
