"""Exact AP observation bindings on an ordinary AC collection admission.

DDL is owned by foundation initialization, not created or repaired here.
"""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json

from netconsole.core.v2_collection_targets import (
    DeviceExecutionTarget, FitApObservationSubject, require_ac_observation_subject,
)
from netconsole.core.v2_integer_identity import require_id


_COLUMNS = "task_id,session_id,observation_kind,observation_ordinal,entity_kind,fit_ap_id,ac_id"
_MAX_SUBJECTS = 5000


@dataclass(frozen=True, slots=True)
class VerifiedAcInventoryRow:
    """Original evidence only: intentionally has no newly allocated AP identity."""

    site_id: int
    task_id: int
    session_id: int
    source_id: int
    generation_id: int
    ac_id: int
    execution_address_id: int
    execution_role: str
    observation_kind: str
    observation_ordinal: int
    observed_at_ns: int
    receipt_sha256: str
    raw_sha256: str
    command_sha256: str
    line_sha256: str
    original_line: str


@dataclass(frozen=True, slots=True)
class VerifiedFitApHistoryRow(VerifiedAcInventoryRow):
    """Receipt-bound historical subject and the exact same original inventory row."""

    fit_ap_id: int
    entity_kind: str = "FIT_AP"

    @property
    def raw_receipt_sha256(self):
        return self.receipt_sha256


def read_verified_fit_ap_history_rows(site, *, task_id, session_id, receipt_sha256, ac_id,
                                      fit_ap_id, observation_kind="INVENTORY", after_ordinal=0, limit=100):
    """Read one bounded original Task slice, never current assignment or Current.

    The caller retains its admitted native lease. Request IDs are selectors,
    not proof: returned identities come from reconciled persisted subjects.
    A full page may be followed using its last ordinal; an empty page ends it.
    """
    from netconsole.application.rail_transit.v2_fit_ap_observation_rows import (
        INVENTORY_COMMAND, INVENTORY_KIND, original_inventory_rows,
    )
    from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw_evidence

    for identity in (task_id, session_id, ac_id, fit_ap_id):
        require_id(identity)
    if (observation_kind != INVENTORY_KIND or type(after_ordinal) is not int or after_ordinal < 0
            or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError("bounded original AP History selection required")
    with site.transaction_guard():
        subjects = read_history_subjects(site, task_id=task_id, session_id=session_id)
        item, payload, receipt = read_exact_persisted_task_raw_evidence(site, task_id, session_id, receipt_sha256)
        if (item.operation, item.outcome, item.device_id, item.raw_locator) != (
            "AC_FIT_AP_RESOURCES", "OBSERVED", ac_id, f"ac_fit_ap_resources/session-{session_id}/1.raw",
        ):
            raise ValueError("original AC execution differs from AP History selection")
        rows = [(item.task_id, item.session_id, s.observation_kind, s.observation_ordinal,
                 s.entity_kind, s.fit_ap_id, s.ac_id) for s in subjects]
        verify_ac_subject_raw(item, payload, receipt, rows)
        selected = [s for s in subjects if (s.ac_id, s.fit_ap_id, s.observation_kind) ==
                    (ac_id, fit_ap_id, observation_kind)]
        if not selected:
            raise LookupError("AP subject is not bound to the original Task")
        if after_ordinal and after_ordinal not in {s.observation_ordinal for s in selected}:
            raise ValueError("AP History cursor is outside original subject scope")
        locations = original_inventory_rows(payload)
        lines = json.loads(payload)[INVENTORY_COMMAND].splitlines()
        result = []
        for subject in selected:
            ordinal = subject.observation_ordinal
            if ordinal <= after_ordinal:
                continue
            location = locations[(subject.observation_kind, ordinal)]
            result.append(VerifiedFitApHistoryRow(
                item.site_id, item.task_id, item.session_id, item.source_id, item.generation_id,
                subject.ac_id, item.address_id, item.role, subject.observation_kind, ordinal,
                item.observed_at_ns, item.raw_receipt_sha256, sha256(payload).hexdigest(),
                location["command_sha256"], location["line_sha256"], lines[ordinal - 1],
                subject.fit_ap_id, subject.entity_kind,
            ))
            if len(result) == limit:
                break
        if not site.active():
            raise PermissionError("AP History lease ended during verification")
        return tuple(result)


def read_verified_ac_inventory_row(site, *, task_id, session_id, receipt_sha256,
                                   ac_id, observation_kind, observation_ordinal):
    """Registration/read seam: verify original AC and row without allocating an AP.

    Caller must retain the Product lease and writer gate through any subsequent
    registration. This does not prove physical identity, freshness, current
    assignment, or cross-command MAC/serial correspondence for the caller.
    """
    from netconsole.application.rail_transit.v2_fit_ap_observation_rows import (
        INVENTORY_COMMAND, INVENTORY_KIND, original_inventory_rows,
    )
    from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw_evidence

    for identity in (task_id, session_id, ac_id, observation_ordinal):
        require_id(identity)
    if observation_kind != INVENTORY_KIND:
        raise ValueError("unsupported original AC observation kind")
    with site.transaction_guard():
        item, payload, receipt = read_exact_persisted_task_raw_evidence(site, task_id, session_id, receipt_sha256)
        if (item.operation, item.outcome, item.device_id) != ("AC_FIT_AP_RESOURCES", "OBSERVED", ac_id):
            raise ValueError("original AC execution differs from requested observation")
        # The generic reader checks original Tasks/History and AC capture fields.
        # Require the local canonical envelope explicitly; machine-return
        # evidence needs its separately authorized provenance contract.
        if item.raw_locator != f"ac_fit_ap_resources/session-{session_id}/1.raw":
            raise ValueError("registration requires original local AC capture")
        metadata = json.loads(receipt)
        if metadata.get("fit_ap_subjects"):
            subjects = metadata["fit_ap_subjects"]
            if type(subjects) is not list or len(subjects) > _MAX_SUBJECTS:
                raise ValueError("original AC subject list exceeds bound")
            rows = [(task_id, session_id, subject["observation_kind"], subject["observation_ordinal"],
                     subject["entity_kind"], subject["fit_ap_id"], subject["ac_id"]) for subject in subjects]
            verify_ac_subject_raw(item, payload, receipt, rows)
        locations = original_inventory_rows(payload)
        key = (observation_kind, observation_ordinal)
        if key not in locations:
            raise ValueError("selected observation is not an original AC inventory row")
        location = locations[key]
        text = json.loads(payload)[INVENTORY_COMMAND]
        line = text.splitlines()[observation_ordinal - 1]
        if not site.active():
            raise PermissionError("original AC observation lease ended")
        return VerifiedAcInventoryRow(
            site.site_id, task_id, session_id, item.source_id, item.generation_id, ac_id,
            item.address_id, item.role, observation_kind, observation_ordinal, item.observed_at_ns,
            receipt_sha256, sha256(payload).hexdigest(), location["command_sha256"],
            location["line_sha256"], line,
        )


def _bounded_rows(db, schema, task_id, *, receipt=False):
    columns = _COLUMNS + (",raw_receipt_sha256" if receipt else "")
    rows = db.execute(
        f"SELECT {columns} FROM {schema}collection_fit_ap_subjects WHERE task_id=? "
        "ORDER BY observation_kind,observation_ordinal LIMIT 5001", (task_id,),
    ).fetchall()
    if len(rows) > _MAX_SUBJECTS:
        raise ValueError("AP observation subjects exceed bound")
    return rows


def verify_ac_subject_raw(item, payload, receipt, rows):
    """One strict contract for initial terminal commit and subsequent cold reads."""
    metadata = json.loads(receipt)
    expected_capture = {"site_id": item.site_id, "source_id": item.source_id,
                        "generation_id": item.generation_id, "ac_id": item.device_id,
                        "address_id": item.address_id, "role": item.role}
    expected = [{"entity_kind": row[4], "fit_ap_id": row[5], "ac_id": row[6],
                 "observation_kind": row[2], "observation_ordinal": row[3]} for row in rows]
    if (type(metadata) is not dict or metadata.get("kind") != "ac-fit-ap-resources"
            or type(metadata.get("schema")) is not int or metadata["schema"] != 1
            or type(metadata.get("task_id")) is not int or metadata["task_id"] != item.task_id
            or type(metadata.get("session_id")) is not int or metadata["session_id"] != item.session_id
            or type(metadata.get("observed_at_ns")) is not int or metadata["observed_at_ns"] != item.observed_at_ns
            or type(metadata.get("size")) is not int or metadata["size"] != len(payload)
            or metadata.get("raw_sha256") != sha256(payload).hexdigest()
            or item.raw_locator != f"ac_fit_ap_resources/session-{item.session_id}/1.raw"
            or type(metadata.get("capture")) is not dict
            or any(type(metadata["capture"].get(key)) is not type(value)
                   or metadata["capture"][key] != value for key, value in expected_capture.items())
            or metadata.get("fit_ap_subjects") != expected
            or any(row[0:2] != (item.task_id, item.session_id) or row[6] != item.device_id for row in rows)):
        raise ValueError("AP subjects differ from complete original AC Raw receipt")
    if rows and type(metadata.get("observation_locations")) is not list:
        raise ValueError("typed AP receipt requires original inventory row locations")
    if rows:
        from netconsole.application.rail_transit.v2_fit_ap_observation_rows import original_inventory_rows

        locations = original_inventory_rows(payload)
        expected_locations = [{"observation_kind": row[2], "observation_ordinal": row[3],
                               **locations[(row[2], row[3])]} for row in rows
                              if (row[2], row[3]) in locations]
        if len(expected_locations) != len(rows) or metadata["observation_locations"] != expected_locations:
            raise ValueError("AP subjects do not match original inventory row locations")


def capture_subject_receipt_fields(site, admission, payload):
    """Freeze pre-approved subjects and raw line positions, never resolve by name/IP."""
    from dataclasses import asdict
    from netconsole.application.rail_transit.v2_fit_ap_observation_rows import original_inventory_rows
    from netconsole.repositories.v2_persistent_collection_tasks import _require_committed_admission

    with closing(site._open("tasks")) as db:
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='collection_fit_ap_subjects'").fetchone() is None:
            return {}
        _require_committed_admission(db, admission)
        rows = _bounded_rows(db, "", admission.task_id)
    if not rows:
        return {}
    locations = original_inventory_rows(payload)
    subjects, located = [], []
    for row in rows:
        subject = FitApObservationSubject(row[5], row[6], row[2], row[3], row[4])
        require_current_subject(site, admission, subject)
        key = (subject.observation_kind, subject.observation_ordinal)
        if key not in locations:
            raise ValueError("approved AP observation is not an original inventory row")
        subjects.append(asdict(subject))
        located.append({"observation_kind": key[0], "observation_ordinal": key[1], **locations[key]})
    return {"task_id": admission.task_id, "fit_ap_subjects": subjects, "observation_locations": located}


def subjects_allow_current(db, site, admission):
    """Called under the original terminal gate; reassigned subjects stay History-only."""
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='collection_fit_ap_subjects'").fetchone() is None:
        return True
    rows = _bounded_rows(db, "", admission.task_id)
    for row in rows:
        subject = FitApObservationSubject(row[5], row[6], row[2], row[3], row[4])
        try:
            require_current_subject(site, admission, subject)
        except ValueError:
            return False
    return True


def require_current_subject(site, admission, subject):
    execution = DeviceExecutionTarget(admission.device_id, admission.address_id, admission.role)
    require_ac_observation_subject(execution, subject)
    if admission.operation != "AC_FIT_AP_RESOURCES":
        raise ValueError("AP observation subjects require an actual AC inventory execution")
    from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

    with closing(site._open("static")) as db:
        if site.site_schema != FIT_AP_SPLIT_SITE_VERSION:
            raise ValueError("FIT-AP subject requires the exact split Static site")
        row = db.execute(
            "SELECT ap.ac_id,ap.retired,ac.kind,ac.retired FROM fit_ap_devices ap "
            "JOIN devices ac ON ac.device_id=ap.ac_id WHERE ap.fit_ap_id=?", (subject.fit_ap_id,),
        ).fetchone()
        if row != (subject.ac_id, 0, "ac", 0):
            raise ValueError("FIT-AP subject is missing, retired or assigned to another AC")
        endpoint = db.execute(
            "SELECT device_id,role FROM management_addresses WHERE address_id=?", (execution.address_id,),
        ).fetchone()
        if endpoint != (execution.device_id, execution.role):
            raise ValueError("execution endpoint does not belong to the exact AC")


def subject_row(admission, subject):
    return (admission.task_id, admission.session_id, subject.observation_kind, subject.observation_ordinal,
            subject.entity_kind, subject.fit_ap_id, subject.ac_id)


def bind_subject_in_transaction(db, site, admission, subject):
    from netconsole.repositories.v2_persistent_collection_tasks import _require_committed_admission

    _require_committed_admission(db, admission)
    require_current_subject(site, admission, subject)
    expected = subject_row(admission, subject)
    old = db.execute(
        f"SELECT {_COLUMNS} FROM collection_fit_ap_subjects WHERE task_id=? AND observation_kind=? AND observation_ordinal=?",
        (admission.task_id, subject.observation_kind, subject.observation_ordinal),
    ).fetchone()
    if old is not None and old != expected:
        raise ValueError("original AP observation subject conflicts")
    if old is None:
        rows = _bounded_rows(db, "", admission.task_id)
        if len(rows) >= _MAX_SUBJECTS:
            raise ValueError("AP observation subjects exceed bound")
        db.execute(f"INSERT INTO collection_fit_ap_subjects({_COLUMNS}) VALUES (?,?,?,?,?,?,?)", expected)


def copy_subjects_to_history(db, admission, *, raw_receipt_sha256, verified=True):
    """Called in the same terminal transaction as the original History index."""
    rows = _bounded_rows(db, "", admission.task_id)
    history = _bounded_rows(db, "history_db.", admission.task_id, receipt=True)
    # Admission subjects are not verified observations until Raw is available.
    if raw_receipt_sha256 is None or not verified:
        if history:
            raise ValueError("unbacked AP terminal conflicts with verified History")
        return
    expected = [(*row, raw_receipt_sha256) for row in rows]
    if len(rows) > _MAX_SUBJECTS or len(history) > _MAX_SUBJECTS:
        raise ValueError("AP observation subjects exceed bound")
    if any(row[1] != admission.session_id for row in rows):
        raise ValueError("AP observation session differs from its original Task")
    if rows and (admission.operation != "AC_FIT_AP_RESOURCES" or raw_receipt_sha256 is None):
        raise ValueError("AP subjects require original AC Raw evidence")
    if history and history != expected:
        raise ValueError("AP History subjects differ from original task or Raw receipt")
    if not history:
        db.executemany(
            f"INSERT INTO history_db.collection_fit_ap_subjects({_COLUMNS},raw_receipt_sha256) VALUES (?,?,?,?,?,?,?,?)",
            expected,
        )


def verify_subject_receipt(db, site, admission, *, raw_locator, raw_receipt_sha256, completed):
    """An original receipt must freeze subjects, never today's AP assignment."""
    from netconsole.repositories.v2_persistent_collection_tasks import _read_committed_collection_raw_pair

    rows = _bounded_rows(db, "", admission.task_id)
    if not rows:
        return
    if raw_receipt_sha256 is None:
        return
    from types import SimpleNamespace

    payload, receipt = _read_committed_collection_raw_pair(site, raw_locator, raw_receipt_sha256)
    item = SimpleNamespace(site_id=admission.site_id, task_id=admission.task_id, session_id=admission.session_id,
                           source_id=admission.source_id, generation_id=admission.generation_id,
                           device_id=admission.device_id, address_id=admission.address_id, role=admission.role,
                           observed_at_ns=completed, raw_locator=raw_locator)
    verify_ac_subject_raw(item, payload, receipt, rows)


def read_history_subjects(site, *, task_id, session_id):
    """Do not join today's AP assignment to reinterpret an original subject."""
    require_id(task_id)
    require_id(session_id)
    with closing(site._open("history")) as db:
        terminal = db.execute(
            "SELECT session_id,operation,device_id,raw_receipt_sha256,outcome FROM collection_history_index WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if terminal is None or terminal[0] != session_id:
            raise ValueError("original task/session pair not found")
        rows = _bounded_rows(db, "", task_id, receipt=True)
    if any(row[1] != session_id or row[6] != terminal[2] or row[7] != terminal[3]
           or row[4] != "FIT_AP" or terminal[1] != "AC_FIT_AP_RESOURCES" for row in rows):
        raise ValueError("AP History subject does not match original execution and receipt")
    with closing(site._open("tasks")) as db:
        original = _bounded_rows(db, "", task_id)
    if not rows and (terminal[3] is None or terminal[4] != "OBSERVED"):
        return ()
    if original != [row[:7] for row in rows]:
        raise ValueError("AP History subjects differ from original Tasks subjects")
    if rows:
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

        item, payload, receipt = read_collection_raw_evidence(site, task_id)
        verify_ac_subject_raw(item, payload, receipt, [row[:7] for row in rows])
    return tuple(FitApObservationSubject(row[5], row[6], row[2], row[3], row[4]) for row in rows)
