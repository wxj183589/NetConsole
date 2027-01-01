"""Validate a new AP inventory subject; never reinterpret historical ownership."""

from contextlib import closing

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _require_committed_admission,
)


def require_live_fit_ap_subject(site, tasks_db, admission, *, ac_id, fit_ap_id):
    """Caller holds the admitted site lease, shared Static gate and Tasks transaction.

    This checks identity and ownership only; it neither binds Raw nor writes a subject.
    The caller must keep the same gate through any subsequent insertion.
    """
    ac_id, fit_ap_id = require_id(ac_id), require_id(fit_ap_id)
    if not site.active() or site.site_schema != FIT_AP_SPLIT_SITE_VERSION or not site.runtime_shared:
        raise PermissionError("live split FIT-AP transaction scope required")
    if not tasks_db.in_transaction or tasks_db.execute(
        "SELECT site_id,domain,version FROM site_meta LIMIT 2"
    ).fetchall() != [(site.site_id, "tasks", FIT_AP_SPLIT_SITE_VERSION)]:
        raise PermissionError("live split FIT-AP Tasks transaction required")
    if (type(admission) is not CollectionAdmission or admission.site_id != site.site_id
            or admission.operation != "AC_FIT_AP_RESOURCES" or require_id(admission.device_id) != ac_id
            or admission.role not in {"PRIMARY", "BACKUP"}):
        raise ValueError("FIT-AP subject requires its original AC inventory admission")
    for value in (admission.site_id, admission.task_id, admission.session_id, admission.source_id,
                  admission.generation_id, admission.address_id):
        require_id(value)
    _require_committed_admission(tasks_db, admission)
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        target = db.execute(
            "SELECT ap.ac_id,ap.retired,ac.kind,ac.retired,a.device_id,a.role "
            "FROM fit_ap_devices ap JOIN devices ac ON ac.device_id=ap.ac_id "
            "JOIN management_addresses a ON a.address_id=? WHERE ap.fit_ap_id=?",
            (admission.address_id, fit_ap_id),
        ).fetchone()
    if target != (ac_id, 0, "ac", 0, ac_id, admission.role) or not site.active():
        raise ValueError("FIT-AP ownership or original AC endpoint changed")
