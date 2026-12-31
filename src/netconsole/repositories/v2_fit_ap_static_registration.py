"""Persist verified independent FIT-AP registrations inside an owned Static write."""

from collections.abc import Callable
from dataclasses import dataclass
import json
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION


@dataclass(frozen=True, slots=True)
class FitApRegistrationObservation:
    site_id: int
    task_id: int
    session_id: int
    source_id: int
    generation_id: int
    ac_id: int
    observation_kind: str
    observation_ordinal: int
    observed_at_ns: int
    receipt_sha256: str
    raw_sha256: str
    command_sha256: str
    line_sha256: str
    name: str
    vendor: str
    serial_number: str
    base_mac: str


@dataclass(frozen=True, slots=True)
class FitApRegistrationResult:
    fit_ap_id: int
    ac_id: int
    name: str


def _canonical_evidence(observation: FitApRegistrationObservation) -> str:
    for identity in (observation.site_id, observation.task_id, observation.session_id,
                     observation.source_id, observation.generation_id, observation.ac_id,
                     observation.observation_ordinal, observation.observed_at_ns):
        require_id(identity)
    for digest in (observation.receipt_sha256, observation.raw_sha256,
                   observation.command_sha256, observation.line_sha256):
        if type(digest) is not str or re.fullmatch(r"[a-f0-9]{64}", digest) is None:
            raise ValueError("FIT-AP registration requires original evidence digests")
    for value, limit in ((observation.name, 255), (observation.vendor, 64),
                         (observation.serial_number, 128), (observation.observation_kind, 64)):
        if (type(value) is not str or not 1 <= len(value) <= limit or value != value.strip()
                or any(ord(char) < 32 or ord(char) == 127 for char in value)):
            raise ValueError("FIT-AP registration requires bounded verified identity text")
    if (type(observation.base_mac) is not str or re.fullmatch(r"[a-f0-9]{12}", observation.base_mac) is None
            or observation.base_mac == "0" * 12 or int(observation.base_mac[:2], 16) & 1):
        raise ValueError("FIT-AP registration requires a verified unicast base MAC")
    return json.dumps({"raw_sha256": observation.raw_sha256, "command_sha256": observation.command_sha256,
                       "line_sha256": observation.line_sha256, "name": observation.name,
                       "vendor": observation.vendor, "serial_number": observation.serial_number,
                       "base_mac": observation.base_mac}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def register_verified_fit_ap(
    db: sqlite3.Connection, observation: FitApRegistrationObservation, *,
    verify_observation: Callable[[FitApRegistrationObservation, bool], FitApRegistrationObservation],
) -> FitApRegistrationResult:
    """Stage the entity and original observation without committing or publishing.

    The caller must already hold the managed v4 write lease and transaction
    through verification and publication. The callback must re-read original
    evidence and verify the strong identity; its second argument requests
    freshness/current admission for a new observation, not for exact replay.
    This primitive does not open a database or authorize a writer.
    """
    if not db.in_transaction or db.execute("PRAGMA foreign_keys").fetchone() != (1,):
        raise PermissionError("FIT-AP registration requires an owned Static write transaction")
    if type(observation) is not FitApRegistrationObservation or not callable(verify_observation):
        raise ValueError("exact FIT-AP registration observation and verifier required")
    evidence = _canonical_evidence(observation)
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (observation.site_id, "static", FIT_AP_SPLIT_SITE_VERSION),
    ]:
        raise PermissionError("FIT-AP registration site or version differs")
    key = (observation.task_id, observation.observation_kind, observation.observation_ordinal)
    binding = (observation.session_id, observation.source_id, observation.generation_id, observation.ac_id,
               observation.observed_at_ns, observation.receipt_sha256, evidence)
    prior = db.execute("""SELECT session_id,source_id,generation_id,ac_id,observed_at_ns,
                                raw_receipt_sha256,evidence_json,fit_ap_id
                          FROM fit_ap_registration_observations
                          WHERE task_id=? AND observation_kind=? AND observation_ordinal=?""", key).fetchone()
    if prior is not None and prior[:-1] != binding:
        raise ValueError("original FIT-AP observation was reused with different evidence")
    if verify_observation(observation, prior is None) != observation or not db.in_transaction:
        raise PermissionError("FIT-AP registration original observation or identity was not verified")
    if prior is not None:
        return FitApRegistrationResult(prior[-1], observation.ac_id, observation.name)
    if db.execute("SELECT kind,retired FROM devices WHERE device_id=?", (observation.ac_id,)).fetchone() != ("ac", 0):
        raise PermissionError("FIT-AP registration requires the active observed AC")

    db.execute("SAVEPOINT fit_ap_registration")
    try:
        candidates = db.execute("""SELECT i.fit_ap_id,i.vendor,i.serial_number,i.base_mac,a.ac_id,a.retired
                                 FROM fit_ap_registration_identities i JOIN fit_ap_devices a USING(fit_ap_id)
                                 WHERE (i.vendor=? AND i.serial_number=?) OR i.base_mac=?""",
                                (observation.vendor, observation.serial_number, observation.base_mac)).fetchall()
        if candidates:
            expected = (observation.vendor, observation.serial_number, observation.base_mac, observation.ac_id, 0)
            if len(candidates) != 1 or candidates[0][1:] != expected:
                raise ValueError("FIT-AP physical identity conflicts with an existing registration or AC")
            fit_ap_id = candidates[0][0]
        else:
            fit_ap_id = db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (?,?)",
                                   (observation.ac_id, observation.name)).lastrowid
            db.execute("INSERT INTO fit_ap_registration_identities VALUES (?,?,?,?)",
                       (fit_ap_id, observation.vendor, observation.serial_number, observation.base_mac))
        db.execute("""INSERT INTO fit_ap_registration_observations
                     (task_id,observation_kind,observation_ordinal,session_id,source_id,generation_id,ac_id,
                      observed_at_ns,raw_receipt_sha256,evidence_json,fit_ap_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                   (*key, *binding, fit_ap_id))
    except BaseException:
        db.execute("ROLLBACK TO fit_ap_registration")
        raise
    finally:
        db.execute("RELEASE fit_ap_registration")
    return FitApRegistrationResult(fit_ap_id, observation.ac_id, observation.name)
