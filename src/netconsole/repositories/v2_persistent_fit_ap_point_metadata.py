"""User-confirmed point location for a registered native FIT-AP."""

from contextlib import closing, nullcontext
from dataclasses import dataclass
from time import time_ns

from netconsole.core.v2_fit_ap_point_metadata import validate_fit_ap_point_fields
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_static_snapshot_validation import (
    FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA, FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA, FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA,
)
from netconsole.repositories.v2_integer_foundation import (
    FIT_AP_POINT_DIRECTION_COLUMN, FIT_AP_POINT_METADATA_SCHEMAS, FIT_AP_STATION_OVERRIDE_COLUMN,
    fit_ap_point_metadata_schema, read_fit_ap_assignment_periods,
)
from netconsole.repositories.v2_persistent_rail_placement import _active_station_ids


class FitApPointConflict(ValueError):
    """The selected FIT-AP scope or point metadata revision changed."""


class FitApPointSchemaRequired(ValueError):
    """A point schema change requires the native writer's exact Static backup."""

    def __init__(self, schema: int):
        super().__init__("FIT-AP point metadata schema change requires Catalog backup")
        self.schema = schema


@dataclass(frozen=True, slots=True)
class FitApPointMetadata:
    assignment_period: int
    mileage: str | None = None
    location_note: str | None = None
    updated_at_ns: int | None = None
    station_override: tuple[int, str] | None = None
    registered_station: tuple[int, str] | None = None
    direction: str | None = None


def _active_station(db, station_id: int | None) -> tuple[int, str] | None:
    if station_id is None:
        return None
    row = db.execute("SELECT org_id,name FROM organizations WHERE org_id=? AND kind='station'", (station_id,)).fetchone()
    return row if row is not None and _active_station_ids(db, (station_id,)) else None


def _read_point(db, fit_ap_id: int, ac_id: int, schema: int) -> FitApPointMetadata:
    matched = db.execute(
        """SELECT ap.org_id FROM fit_ap_ac link
           JOIN devices ap ON ap.device_id=link.fit_ap_id AND ap.kind='fit_ap' AND ap.retired=0
           JOIN devices ac ON ac.device_id=link.ac_id AND ac.kind='ac' AND ac.retired=0
           WHERE link.fit_ap_id=? AND link.ac_id=?""", (fit_ap_id, ac_id),
    ).fetchone()
    if matched is None:
        raise FitApPointConflict("active FIT-AP and controller binding changed")
    period = read_fit_ap_assignment_periods(db, (fit_ap_id,)).get(fit_ap_id, 0)
    registered = _active_station(db, matched[0])
    if schema:
        station_column = "station_org_id" if schema >= FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA else "NULL"
        direction_column = "direction" if schema >= FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA else "NULL"
        row = db.execute(
            f"SELECT mileage,location_note,updated_at_ns,{station_column},{direction_column} "
            "FROM fit_ap_point_metadata WHERE fit_ap_id=?", (fit_ap_id,),
        ).fetchone()
        if row is not None:
            mileage, note, stamp, station_id, direction = row
            fields = {"mileage": mileage, "location_note": note, "direction": direction}
            if validate_fit_ap_point_fields(fields) != fields:
                raise ValueError("persisted FIT-AP point metadata is not canonical")
            override = _active_station(db, station_id)
            if station_id is not None and override is None:
                raise ValueError("persisted FIT-AP station override is unavailable")
            return FitApPointMetadata(period, mileage, note, require_id(stamp), override, registered, direction)
    return FitApPointMetadata(period, registered_station=registered)


def read_fit_ap_point_metadata(site, fit_ap_id: int, ac_id: int) -> FitApPointMetadata:
    guard = getattr(site, "transaction_guard", nullcontext)
    with guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return _read_point(db, require_id(fit_ap_id), require_id(ac_id), fit_ap_point_metadata_schema(db))


def write_fit_ap_point_metadata(
    site, fit_ap_id: int, ac_id: int, *, expected_assignment_period: int,
    expected_updated_at_ns: int | None, fields: object, allow_point_schema: bool = False,
) -> FitApPointMetadata:
    fit_ap_id, ac_id = require_id(fit_ap_id), require_id(ac_id)
    if type(expected_assignment_period) is not int or expected_assignment_period != 0:
        require_id(expected_assignment_period)
    if expected_updated_at_ns is not None:
        require_id(expected_updated_at_ns)
    if type(fields) is not dict or not fields:
        raise ValueError("expected a FIT-AP point metadata patch")
    text_fields = {key: value for key, value in fields.items() if key != "station_org_id"}
    patch = validate_fit_ap_point_fields(text_fields) if text_fields else {}
    if fields.get("station_org_id") is not None:
        require_id(fields["station_org_id"])
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("FIT-AP point metadata requires rollback-format Static")
        db.execute("BEGIN IMMEDIATE")
        schema = fit_ap_point_metadata_schema(db)
        before = _read_point(db, fit_ap_id, ac_id, schema)
        if (before.assignment_period, before.updated_at_ns) != (expected_assignment_period, expected_updated_at_ns):
            raise FitApPointConflict("FIT-AP point metadata or controller assignment changed")
        mileage = patch.get("mileage", before.mileage)
        note = patch.get("location_note", before.location_note)
        previous_station = before.station_override[0] if before.station_override else None
        station_id = fields.get("station_org_id", previous_station)
        direction = patch.get("direction", before.direction)
        if (mileage, note, station_id, direction) == (before.mileage, before.location_note, previous_station, before.direction):
            return before
        override = _active_station(db, station_id)
        if station_id is not None and override is None:
            raise FitApPointConflict("FIT-AP station override requires an active registered station")
        target_schema = schema or FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA
        if station_id is not None:
            target_schema = max(target_schema, FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA)
        if direction is not None:
            target_schema = FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA
        if schema != target_schema:
            if not allow_point_schema:
                raise FitApPointSchemaRequired(target_schema)
            if not schema:
                db.execute(FIT_AP_POINT_METADATA_SCHEMAS[target_schema])
            else:
                if schema < FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA <= target_schema:
                    db.execute(f"ALTER TABLE fit_ap_point_metadata ADD COLUMN {FIT_AP_STATION_OVERRIDE_COLUMN}")
                if target_schema == FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA:
                    db.execute(f"ALTER TABLE fit_ap_point_metadata ADD COLUMN {FIT_AP_POINT_DIRECTION_COLUMN}")
            if fit_ap_point_metadata_schema(db) != target_schema:
                raise ValueError("FIT-AP point metadata schema changed unexpectedly")
        stamp = require_id(max(time_ns(), (before.updated_at_ns or 0) + 1))
        columns = ("mileage", "location_note", "updated_at_ns")
        values = (mileage, note, stamp)
        if target_schema >= FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA:
            columns += ("station_org_id",)
            values += (station_id,)
        if target_schema >= FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA:
            columns += ("direction",)
            values += (direction,)
        names = ",".join(columns)
        placeholders = ",".join("?" for _ in columns)
        updates = ",".join(f"{column}=excluded.{column}" for column in columns)
        db.execute(
            f"INSERT INTO fit_ap_point_metadata(fit_ap_id,{names}) VALUES (?,{placeholders}) "
            f"ON CONFLICT(fit_ap_id) DO UPDATE SET {updates}", (fit_ap_id, *values),
        )
        result = FitApPointMetadata(before.assignment_period, mileage, note, stamp, override, before.registered_station, direction)
        if _read_point(db, fit_ap_id, ac_id, target_schema) != result:
            raise ValueError("FIT-AP point metadata failed transactional readback")
        site._export_complete_static_snapshot(connection=db)
        return result
