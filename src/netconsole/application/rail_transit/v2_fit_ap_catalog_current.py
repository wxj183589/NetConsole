"""AC-scoped detail consumer of verified Current; no public observation route."""

from netconsole.application.rail_transit.v2_fit_ap_current_observation import read_verified_fit_ap_current_observations
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_fit_ap_catalog import read_fit_ap_catalog_detail


def read_fit_ap_detail_current(site, root, *, ac_id, fit_ap_id, execution_address_id,
                             expected_task_id, expected_session_id, expected_receipt_sha256):
    """Require explicit batch proof; missing evidence never becomes AP Current.

    The public catalog DTO stays unchanged. Caller supplies the admitted native
    root/site lease and selected batch; this function does not select a batch by
    name, IP or serial, acquire write authority, or silently read History.
    """
    with site.transaction_guard():
        detail = read_fit_ap_catalog_detail(site, ac_id=ac_id, fit_ap_id=fit_ap_id)
        unknown = {"entity_kind": "FIT_AP", "fit_ap_id": encode_id(fit_ap_id),
                   "ac_id": encode_id(ac_id), "status": "unknown", "observations": ()}
        if detail["retired"]:
            return unknown
        try:
            rows = read_verified_fit_ap_current_observations(
                site, root, ac_id=ac_id, fit_ap_id=fit_ap_id, execution_address_id=execution_address_id,
                expected_task_id=expected_task_id, expected_session_id=expected_session_id,
                expected_receipt_sha256=expected_receipt_sha256,
            )
        except (ValueError, LookupError, PermissionError):
            return unknown
        # Do not present a bounded partial page as a complete AP detail.
        if len(rows) != 1:
            return unknown
        row, = rows
        if (row.site_id, row.entity_kind, row.fit_ap_id, row.ac_id) != (site.site_id, "FIT_AP", fit_ap_id, ac_id):
            return unknown
        if read_fit_ap_catalog_detail(site, ac_id=ac_id, fit_ap_id=fit_ap_id) != detail:
            return unknown
        return {**unknown, "status": "observed", "observations": tuple(rows)}
