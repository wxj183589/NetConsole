"""Internal read-only Current seam, requiring native AC evidence and typed subjects."""

from contextlib import ExitStack, closing

from netconsole.application.rail_transit.v2_persistent_ac_resources import (
    _current_ac_history_item, verify_native_ac_current,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current
from netconsole.repositories.v2_persistent_fit_ap_subjects import read_verified_fit_ap_history_rows
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target


def read_verified_fit_ap_current_observations(site, root, *, ac_id, execution_address_id, fit_ap_id,
                                              expected_task_id, expected_session_id, expected_receipt_sha256,
                                              after_ordinal=0, limit=100):
    """Return only a selected current batch, never silently substitute newer History.

    Caller retains the admitted native site/root lease and shared transaction
    gate. No binding is inferred and no IDs or Current rows are written here.
    """
    for identity in (ac_id, execution_address_id, fit_ap_id, expected_task_id, expected_session_id):
        require_id(identity)
    with site.transaction_guard(), ExitStack() as held:
        with closing(site._open("static")) as db:
            owner = db.execute(
                "SELECT ap.ac_id,ap.retired,ac.kind,ac.retired FROM fit_ap_devices ap "
                "JOIN devices ac ON ac.device_id=ap.ac_id WHERE ap.fit_ap_id=?", (fit_ap_id,),
            ).fetchone()
        if owner != (ac_id, 0, "ac", 0):
            raise ValueError("AP Current ownership is unavailable or changed")
        target = preview_runtime_target(site, ac_id, execution_address_id)
        if target.kind != "ac":
            raise ValueError("Current execution endpoint is not an AC")
        current = read_fit_ap_resource_current(site, ac_id=ac_id, address_id=execution_address_id)
        if current.get("status") != "observed":
            raise LookupError("verified AC Current is unavailable")
        item = _current_ac_history_item(site, current, role=target.role)
        if item is None or (item.task_id, item.session_id, item.raw_receipt_sha256) != (
            expected_task_id, expected_session_id, expected_receipt_sha256,
        ):
            raise ValueError("selected AC Current batch is stale or changed")
        verify_native_ac_current(site, root, held, current, role=target.role, address=target.address)
        rows = read_verified_fit_ap_history_rows(
            site, task_id=item.task_id, session_id=item.session_id,
            receipt_sha256=item.raw_receipt_sha256, ac_id=ac_id, fit_ap_id=fit_ap_id,
            after_ordinal=after_ordinal, limit=limit,
        )
        # Defend against consumers without a shared runtime gate as well: a
        # second exact read may reject a race, never repair or promote it.
        if read_fit_ap_resource_current(site, ac_id=ac_id, address_id=execution_address_id) != current:
            raise ValueError("AC Current changed during verification")
        with closing(site._open("static")) as db:
            if db.execute("SELECT ac_id,retired FROM fit_ap_devices WHERE fit_ap_id=?", (fit_ap_id,)).fetchone() != (ac_id, 0):
                raise ValueError("AP ownership changed during Current verification")
        if not site.active():
            raise PermissionError("AP Current lease ended")
        return rows
