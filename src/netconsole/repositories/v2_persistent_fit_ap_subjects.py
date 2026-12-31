"""Exact AP observation bindings on an ordinary AC collection admission.

DDL is owned by foundation initialization, not created or repaired here.
"""

from contextlib import closing
import json
import sqlite3

from netconsole.core.v2_collection_targets import (
    DeviceExecutionTarget, FitApObservationSubject, require_ac_observation_subject,
)
from netconsole.core.v2_integer_identity import require_id


_COLUMNS = "task_id,session_id,observation_kind,observation_ordinal,entity_kind,fit_ap_id,ac_id"
_MAX_SUBJECTS = 5000


def require_current_subject(site, admission, subject):
    execution = DeviceExecutionTarget(admission.device_id, admission.address_id, admission.role)
    require_ac_observation_subject(execution, subject)
    if admission.operation != "AC_FIT_AP_RESOURCES":
        raise ValueError("AP observation subjects require an actual AC inventory execution")
    # This candidate supports only A192's explicit fresh-site Static version.
    # The caller still owns the admitted site/gate; no native root authority is issued here.
    from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_STATIC_VERSION
    from netconsole.repositories.v2_persistent_catalog import _no_live_journals

    path = site.directory / "static.sqlite3"
    _no_live_journals(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("SELECT site_id,domain,version FROM site_meta").fetchall() != [
            (site.site_id, "static", FIT_AP_SPLIT_STATIC_VERSION),
        ]:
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
        db.execute(f"INSERT INTO collection_fit_ap_subjects({_COLUMNS}) VALUES (?,?,?,?,?,?,?)", expected)


def copy_subjects_to_history(db, admission, *, raw_receipt_sha256):
    """Called in the same terminal transaction as the original History index."""
    rows = db.execute(
        f"SELECT {_COLUMNS} FROM collection_fit_ap_subjects WHERE task_id=? ORDER BY observation_kind,observation_ordinal LIMIT 5001",
        (admission.task_id,),
    ).fetchall()
    history = db.execute(
        f"SELECT {_COLUMNS},raw_receipt_sha256 FROM history_db.collection_fit_ap_subjects "
        "WHERE task_id=? ORDER BY observation_kind,observation_ordinal", (admission.task_id,),
    ).fetchall()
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


def verify_subject_receipt(db, site, admission, *, raw_locator, raw_receipt_sha256):
    """An original receipt must freeze subjects, never today's AP assignment."""
    from netconsole.repositories.v2_persistent_collection_tasks import _read_committed_collection_raw_pair

    rows = db.execute(
        f"SELECT {_COLUMNS} FROM collection_fit_ap_subjects WHERE task_id=? ORDER BY observation_kind,observation_ordinal",
        (admission.task_id,),
    ).fetchall()
    if not rows:
        return
    _, receipt = _read_committed_collection_raw_pair(site, raw_locator, raw_receipt_sha256)
    metadata = json.loads(receipt)
    expected = [{"entity_kind": row[4], "fit_ap_id": row[5], "ac_id": row[6],
                 "observation_kind": row[2], "observation_ordinal": row[3]} for row in rows]
    if (metadata.get("task_id") != admission.task_id or metadata.get("session_id") != admission.session_id
            or metadata.get("fit_ap_subjects") != expected):
        raise ValueError("AP subjects differ from original Raw receipt")


def read_history_subjects(site, *, task_id, session_id):
    """Do not join today's AP assignment to reinterpret an original subject."""
    require_id(task_id)
    require_id(session_id)
    with closing(site._open("history")) as db:
        terminal = db.execute(
            "SELECT session_id,operation,device_id,raw_receipt_sha256 FROM collection_history_index WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if terminal is None or terminal[0] != session_id:
            raise ValueError("original task/session pair not found")
        rows = db.execute(
            f"SELECT {_COLUMNS},raw_receipt_sha256 FROM collection_fit_ap_subjects "
            "WHERE task_id=? ORDER BY observation_kind,observation_ordinal LIMIT 5001", (task_id,),
        ).fetchall()
    if len(rows) > _MAX_SUBJECTS:
        raise ValueError("AP History subjects exceed bound")
    if any(row[1] != session_id or row[6] != terminal[2] or row[7] != terminal[3]
           or row[4] != "FIT_AP" or terminal[1] != "AC_FIT_AP_RESOURCES" for row in rows):
        raise ValueError("AP History subject does not match original execution and receipt")
    with closing(site._open("tasks")) as db:
        original = db.execute(
            f"SELECT {_COLUMNS} FROM collection_fit_ap_subjects WHERE task_id=? "
            "ORDER BY observation_kind,observation_ordinal", (task_id,),
        ).fetchall()
    if original != [row[:7] for row in rows]:
        raise ValueError("AP History subjects differ from original Tasks subjects")
    if rows:
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

        item, _, receipt = read_collection_raw_evidence(site, task_id)
        metadata = json.loads(receipt)
        expected = [{"entity_kind": row[4], "fit_ap_id": row[5], "ac_id": row[6],
                     "observation_kind": row[2], "observation_ordinal": row[3]} for row in rows]
        if (item.session_id != session_id or metadata.get("task_id") != task_id
                or metadata.get("fit_ap_subjects") != expected):
            raise ValueError("AP History subjects differ from original Raw receipt")
    return tuple(FitApObservationSubject(row[5], row[6], row[2], row[3], row[4]) for row in rows)
