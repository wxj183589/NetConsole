"""User-confirmed point location for a registered native FIT-AP."""

from contextlib import closing, nullcontext
from dataclasses import dataclass
from time import time_ns

from netconsole.core.v2_fit_ap_point_metadata import validate_fit_ap_point_fields
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    FIT_AP_POINT_METADATA_DDL, fit_ap_point_metadata_schema_present, read_fit_ap_assignment_periods,
)


class FitApPointConflict(ValueError):
    """The selected FIT-AP scope or point metadata revision changed."""


class FitApPointSchemaRequired(ValueError):
    """First write requires the native Catalog writer's exact Static backup."""


@dataclass(frozen=True, slots=True)
class FitApPointMetadata:
    assignment_period: int
    mileage: str | None = None
    location_note: str | None = None
    updated_at_ns: int | None = None


def _read_point(db, fit_ap_id: int, ac_id: int) -> FitApPointMetadata:
    matched = db.execute(
        """SELECT 1 FROM fit_ap_ac link
           JOIN devices ap ON ap.device_id=link.fit_ap_id AND ap.kind='fit_ap' AND ap.retired=0
           JOIN devices ac ON ac.device_id=link.ac_id AND ac.kind='ac' AND ac.retired=0
           WHERE link.fit_ap_id=? AND link.ac_id=?""", (fit_ap_id, ac_id),
    ).fetchone()
    if matched is None:
        raise FitApPointConflict("active FIT-AP and controller binding changed")
    period = read_fit_ap_assignment_periods(db, (fit_ap_id,)).get(fit_ap_id, 0)
    if fit_ap_point_metadata_schema_present(db):
        row = db.execute(
            "SELECT mileage,location_note,updated_at_ns FROM fit_ap_point_metadata WHERE fit_ap_id=?", (fit_ap_id,),
        ).fetchone()
        if row is not None:
            fields = {"mileage": row[0], "location_note": row[1]}
            if validate_fit_ap_point_fields(fields) != fields:
                raise ValueError("persisted FIT-AP point metadata is not canonical")
            return FitApPointMetadata(period, row[0], row[1], require_id(row[2]))
    return FitApPointMetadata(period)


def read_fit_ap_point_metadata(site, fit_ap_id: int, ac_id: int) -> FitApPointMetadata:
    guard = getattr(site, "transaction_guard", nullcontext)
    with guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return _read_point(db, require_id(fit_ap_id), require_id(ac_id))


def write_fit_ap_point_metadata(
    site, fit_ap_id: int, ac_id: int, *, expected_assignment_period: int,
    expected_updated_at_ns: int | None, fields: object, allow_point_schema: bool = False,
) -> FitApPointMetadata:
    fit_ap_id, ac_id = require_id(fit_ap_id), require_id(ac_id)
    if type(expected_assignment_period) is not int or expected_assignment_period != 0:
        require_id(expected_assignment_period)
    if expected_updated_at_ns is not None:
        require_id(expected_updated_at_ns)
    patch = validate_fit_ap_point_fields(fields)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("FIT-AP point metadata requires rollback-format Static")
        db.execute("BEGIN IMMEDIATE")
        before = _read_point(db, fit_ap_id, ac_id)
        if (before.assignment_period, before.updated_at_ns) != (expected_assignment_period, expected_updated_at_ns):
            raise FitApPointConflict("FIT-AP point metadata or controller assignment changed")
        mileage = patch.get("mileage", before.mileage)
        note = patch.get("location_note", before.location_note)
        if (mileage, note) == (before.mileage, before.location_note):
            return before
        if not fit_ap_point_metadata_schema_present(db):
            if not allow_point_schema:
                raise FitApPointSchemaRequired("first FIT-AP point metadata write requires Catalog backup")
            db.execute(FIT_AP_POINT_METADATA_DDL)
        stamp = require_id(max(time_ns(), (before.updated_at_ns or 0) + 1))
        db.execute(
            """INSERT INTO fit_ap_point_metadata(fit_ap_id,mileage,location_note,updated_at_ns) VALUES (?,?,?,?)
               ON CONFLICT(fit_ap_id) DO UPDATE SET mileage=excluded.mileage,location_note=excluded.location_note,
                 updated_at_ns=excluded.updated_at_ns""", (fit_ap_id, mileage, note, stamp),
        )
        result = FitApPointMetadata(before.assignment_period, mileage, note, stamp)
        if _read_point(db, fit_ap_id, ac_id) != result:
            raise ValueError("FIT-AP point metadata failed transactional readback")
        site._export_complete_static_snapshot(connection=db)
        return result
