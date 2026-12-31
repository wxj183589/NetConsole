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
