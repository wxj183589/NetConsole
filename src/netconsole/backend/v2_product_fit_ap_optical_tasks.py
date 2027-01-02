"""Isolated split FIT-AP task allocation and Raw-only terminal coordination.

No product caller exists: trusted Host approval, native writable custody and
an atomic typed Facts/Current contract are prerequisites to production wiring.
"""
from hashlib import sha256
from time import time_ns

from netconsole.application.rail_transit.v2_persistent_fit_ap import _MAX_OPTICAL_BYTES
from netconsole.backend.v2_product_fit_ap_optical_binding import (
    _OpticalCaptureSeal, _OpticalOperation, _split_optical_receipt_bytes,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_integer_foundation import _verify_fit_ap_subjects_for_site_schema
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _commit_collection_finish, _insert_collection_admission,
    _prepare_collection_finish, _require_committed_admission, _tasks_history_transaction, _tasks_transaction,
    _transition_collection_task_in_transaction, _validate_scope,
)
from netconsole.repositories.v2_typed_fit_ap_target import TypedFitApTargetRequest, read_typed_fit_ap_target

_VERSION = FIT_AP_SPLIT_SITE_VERSION
_KIND = "optical-raw"


def _require_isolated_site(site, target):
    if (runtime_mode() is not RuntimeMode.TEST or type(site) is not _ReadOnlySite
            or not site.active() or site.site_schema != _VERSION
            or type(target) is not TypedFitApTargetRequest or target.site_id != site.site_id):
        raise PermissionError("split optical task writes require an isolated TEST site")
    from netconsole.repositories.v2_integer_foundation import _scoped

    if site.directory != _scoped(site.directory.parent) / str(site.site_id):
        raise PermissionError("split optical task writes require the canonical TEST site")


def _allocate_split_optical_task(site, target, *, authorize):
    """Use the unified allocator; independent approval is never inferred from Static."""
    _require_isolated_site(site, target)
    if authorize is None or authorize(target) is not True:
        raise PermissionError("split optical task allocation lacks verified approval")
    if read_typed_fit_ap_target(site, target) is None:
        raise PermissionError("split optical typed target unavailable")
    # The legacy parent device column holds the actual controller ID; the
    # independent FIT_AP identity belongs only in the typed child reference.
    values = _validate_scope(site, "FIT_AP_OPTICAL", None, target.target.source_id,
                             target.target.generation_id, target.ac_id, target.address_id, target.role)
    with _tasks_transaction(site, _expected_version=_VERSION) as db:
        _verify_fit_ap_subjects_for_site_schema(db, "tasks", version=_VERSION)
        admission = _insert_collection_admission(db, values, "FIT_AP_OPTICAL", target.role, time_ns())
        db.execute("INSERT INTO collection_fit_ap_subjects VALUES(?,?,?,1,'FIT_AP',?,?)",
                   (admission.task_id, admission.session_id, _KIND, target.fit_ap_id, target.ac_id))
        _transition_collection_task_in_transaction(db, admission, "ADMITTED", "DISPATCH_CLAIMED")
        _transition_collection_task_in_transaction(db, admission, "DISPATCH_CLAIMED", "RUNNING")
    return admission


def _seal_split_optical_raw(site, operation, capture, *, read_verified_raw):
    """Bind one already retained Raw pair to its exact task, never to Current.

    The injected TEST port represents held, independently verified Raw custody;
    no default reads or authorizes a file. An exact committed retry is a no-op;
    partial terminal evidence is not repairable here. This does not consume
    operation authorization or publish OBSERVED.
    """
    if type(operation) is not _OpticalOperation or type(capture) is not _OpticalCaptureSeal:
        raise PermissionError("split optical sealing requires a verified operation and capture")
    target = operation.target
    _require_isolated_site(site, target)
    if (target, operation.session_id, operation.sequence) != (capture.target, capture.session_id, capture.sequence):
        raise PermissionError("split optical capture differs from its operation slot")
    if not operation.not_before_ns <= capture.observed_at_ns < operation.expires_ns:
        raise PermissionError("split optical observation is outside its approval window")
    if read_verified_raw is None:
        raise PermissionError("split optical Raw custody unavailable")
    payload, receipt = read_verified_raw(operation, capture)
    if (type(payload) is not bytes or not 0 < len(payload) <= _MAX_OPTICAL_BYTES
            or type(receipt) is not bytes or sha256(receipt).hexdigest() != capture.receipt_sha256
            or receipt != _split_optical_receipt_bytes(operation, task_id=capture.task_id,
                                                        observed_at_ns=capture.observed_at_ns, payload=payload)):
        raise PermissionError("split optical capture differs from its exact receipt")
    admission = CollectionAdmission(site.site_id, capture.task_id, capture.session_id, "FIT_AP_OPTICAL",
                                    target.target.source_id, target.target.generation_id, target.ac_id,
                                    target.address_id, target.role)
    binding = (capture.task_id, capture.session_id, _KIND, target.fit_ap_id, target.ac_id)
    prepared = _prepare_collection_finish(
        site, admission, outcome="RAW_ONLY", fact_count=0, raw_receipt_sha256=capture.receipt_sha256,
        raw_file_id=operation.raw_file_id, receipt_file_id=operation.receipt_file_id,
        raw_locator=f"fit_ap_optical/session-{capture.session_id}/{capture.sequence}.raw",
        observed_at_ns=capture.observed_at_ns,
    )
    with _tasks_history_transaction(site, _expected_version=_VERSION) as db:
        _verify_fit_ap_subjects_for_site_schema(db, "tasks", version=_VERSION)
        _verify_fit_ap_subjects_for_site_schema(db, "history", version=_VERSION, schema="history_db")
        if db.execute("""SELECT session_id,entity_kind,fit_ap_id,ac_id FROM collection_fit_ap_subjects
            WHERE task_id=? AND observation_kind=? AND observation_ordinal=1""",
            (capture.task_id, _KIND)).fetchone() != (capture.session_id, "FIT_AP", target.fit_ap_id, target.ac_id):
            raise PermissionError("split optical capture differs from the allocated task subject")
        _require_committed_admission(db, admission)
        persisted = db.execute("""SELECT t.state,ca.completed_at_ns,ca.outcome,ca.fact_count,
            ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator,ca.error_code
            FROM collection_admissions AS ca JOIN tasks AS t USING(task_id) WHERE ca.task_id=?""",
            (admission.task_id,)).fetchone()
        history = db.execute("""SELECT session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
            observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
            FROM history_db.collection_history_index WHERE task_id=?""", (admission.task_id,)).fetchone()
        subject = db.execute("""SELECT session_id,entity_kind,fit_ap_id,ac_id,raw_receipt_sha256
            FROM history_db.collection_fit_ap_subjects
            WHERE task_id=? AND observation_kind=? AND observation_ordinal=1""",
            (admission.task_id, _KIND)).fetchone()
        terminal = (prepared["completed"], prepared["outcome"], prepared["fact_count"], capture.receipt_sha256,
                    operation.raw_file_id, operation.receipt_file_id, prepared["raw_locator"])
        expected_history = (admission.session_id, site.site_id, admission.operation, admission.source_id,
                            admission.generation_id, admission.device_id, admission.address_id, admission.role, *terminal)
        expected_subject = (admission.session_id, "FIT_AP", target.fit_ap_id, target.ac_id, capture.receipt_sha256)
        if (persisted, history, subject) == (("RAW_ONLY", *terminal, None), expected_history, expected_subject):
            return
        if (persisted, history, subject) != (("RUNNING", None, None, None, None, None, None, None, None), None, None):
            raise PermissionError("split optical terminal evidence is partial or conflicts with the sealed capture")
        _commit_collection_finish(db, site, admission, **prepared)
        db.execute("""INSERT INTO history_db.collection_fit_ap_subjects
            VALUES(?,?,?,1,'FIT_AP',?,?,?)""",
            (*binding, capture.receipt_sha256))
