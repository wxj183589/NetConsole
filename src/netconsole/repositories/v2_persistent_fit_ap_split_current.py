"""Exact, read-only access to the independent FIT-AP optical projection."""

from contextlib import closing
from dataclasses import dataclass

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_integer_foundation import _FIT_AP_SPLIT_OPTICAL_CURRENT_DDL, _verify_exact_table
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite


class FitApCurrentUnavailable(LookupError):
    """The leased split site predates this projection; not an empty result."""


@dataclass(frozen=True, slots=True)
class FitApOpticalCurrent:
    source_id: int
    generation_id: int
    observed_at_ns: int
    task_id: int
    session_id: int
    observation_ordinal: int
    raw_receipt_sha256: str
    rx_dbm: float | None
    tx_dbm: float | None
    module_status: str | None
    optical_status: str | None


def read_fit_ap_split_optical_current(
    site: _ReadOnlySite, *, site_id: int, ac_id: int, fit_ap_id: int, interface: str,
) -> FitApOpticalCurrent | None:
    """Read one exact, already-normalized interface. None means no observation.

    Unknown, retired, or differently assigned subjects raise LookupError.
    Invalid lease/scope raises PermissionError. Invalid DDL fails closed.
    """
    site_id, ac_id, fit_ap_id = map(require_id, (site_id, ac_id, fit_ap_id))
    if type(interface) is not str or not 1 <= len(interface) <= 80 or interface != interface.strip():
        raise ValueError("an exact FIT-AP interface is required")
    if (type(site) is not _ReadOnlySite or not site.active() or site.site_id != site_id
            or site.site_schema != FIT_AP_SPLIT_SITE_VERSION or not {"static", "dynamic"}.issubset(site.domains)):
        raise PermissionError("independent FIT-AP Current lease unavailable")
    with site.transaction_guard(), closing(site._open("static")) as static:
        static.execute("BEGIN")
        if static.execute(
            "SELECT 1 FROM fit_ap_devices ap JOIN devices ac ON ac.device_id=ap.ac_id "
            "WHERE ap.ac_id=? AND ap.fit_ap_id=? AND ap.retired=0 AND ac.kind='ac' AND ac.retired=0",
            (ac_id, fit_ap_id),
        ).fetchone() is None:
            raise LookupError("active FIT-AP is not registered under the selected AC")
        with closing(site._open("dynamic")) as db:
            db.execute("BEGIN")
            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='fit_ap_split_optical_current'",
            ).fetchone() is None:
                raise FitApCurrentUnavailable("independent FIT-AP Current is not provisioned")
            _verify_exact_table(db, "fit_ap_split_optical_current", _FIT_AP_SPLIT_OPTICAL_CURRENT_DDL,
                                "independent FIT-AP Current")
            row = db.execute(
                "SELECT source_id,generation_id,observed_at_ns,task_id,session_id,observation_ordinal,"
                "raw_receipt_sha256,rx_dbm,tx_dbm,module_status,optical_status FROM fit_ap_split_optical_current "
                "WHERE ac_id=? AND fit_ap_id=? AND interface=?", (ac_id, fit_ap_id, interface),
            ).fetchone()
        if not site.active():
            raise PermissionError("independent FIT-AP Current lease ended")
    return FitApOpticalCurrent(*row) if row is not None else None
