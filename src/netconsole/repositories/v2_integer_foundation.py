"""Fresh four-store V2 foundation; isolated TEST creation only, no old schema."""

from contextlib import ExitStack, closing, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from ipaddress import ip_address
import json
from pathlib import Path
import os
import re
import sqlite3

from netconsole.core.runtime_environment import runtime_mode, test_data_root_base
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import SourceDeviceKey, encode_id, require_id
from netconsole.core.v2_integer_light_pack import decode_device_light_pack, device_light_pack_digest
from netconsole.core.v2_static_snapshot_validation import (
    AC_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA, FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA,
    DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_CONTROLLER_HISTORY_SNAPSHOT_SCHEMA, FIT_AP_MAC_PERIOD_SNAPSHOT_SCHEMA,
    FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA, FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA, FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA,
    MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA, MANAGEMENT_ADDRESS_ROLE_SWAP_SNAPSHOT_SCHEMA,
    MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA,
    MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE, MAX_SNAPSHOT_BYTES, MAX_SNAPSHOT_ROWS, PLAN_GENERATION_SNAPSHOT_SCHEMA,
    SWITCH_UNATTENDED_SNAPSHOT_SCHEMA, StaticSnapshotPreflight,
    DEVICE_ORGANIZATION_PERIOD_SNAPSHOT_SCHEMA, VEHICLE_OPERATING_SCOPE_FIELDS, VEHICLE_OPERATING_SCOPE_SNAPSHOT_SCHEMA,
    preflight_static_snapshot, validate_syslog_snapshot_settings,
)
from netconsole.core.v2_unattended_plan_contract import MR_RADIO_PLAN_TABLE, PLAN_GENERATION_TABLE
from netconsole.repositories.v2_persistent_device_organization_periods import (
    DEVICE_ORGANIZATION_PERIOD_PROJECTIONS, create_device_organization_period_schema,
    device_organization_period_schema_present, record_device_organization_periods,
)
from netconsole.repositories.v2_persistent_device_replacement import (
    DEVICE_REPLACEMENTS_DDL, DEVICE_REPLACEMENT_PROJECTIONS, replacement_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_controller_history import (
    FIT_AP_CONTROLLER_TRANSITION_DDL, FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS, fit_ap_controller_history_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
    FIT_AP_MAC_PERIODS_DDL, FIT_AP_MAC_PERIOD_PROJECTIONS, fit_ap_mac_period_schema_present,
    record_fit_ap_mac_device_retirement,
)
from netconsole.repositories.v2_persistent_management_address import (
    MANAGEMENT_ADDRESS_PERIODS_DDL, MANAGEMENT_ADDRESS_PERIOD_PROJECTIONS,
    MANAGEMENT_ADDRESS_ROLE_SWAPS_DDL, MANAGEMENT_ADDRESS_ROLE_SWAP_PROJECTIONS, active_management_address_filter,
    management_address_role_swap_schema_present,
    management_address_is_closed, management_address_period_schema_present,
)
from netconsole.repositories.v2_persistent_unattended_plan import (
    _STATIC_UNATTENDED_PLAN_PROJECTIONS, _STATIC_UNATTENDED_MESH_PROJECTION, _unattended_schema_present, _create_unattended_plan_schema, _read_plan,
    DEDICATED_PLAN_TABLE, _STATIC_UNATTENDED_AC_PROJECTION, _STATIC_UNATTENDED_DEDICATED_PROJECTION,
    _STATIC_UNATTENDED_GENERATION_PROJECTION, _plan_generation_schema_present,
    _STATIC_UNATTENDED_RADIO_PROJECTION, _radio_plan_schema_present,
    _STATIC_UNATTENDED_SWITCH_PROJECTION, _ac_plan_schema_present, _dedicated_plan_schema_present, _switch_plan_schema_present,
)

_SCHEMA_VERSION = 3
FIT_AP_SPLIT_SITE_VERSION = 4

VEHICLE_OPERATING_SCOPE_PROJECTIONS = tuple(
    (table, columns, (0, 1)) for table, columns in VEHICLE_OPERATING_SCOPE_FIELDS.items()
)
_VEHICLE_OPERATING_SCOPE_DDL = {
    "vehicle_operating_stations": """CREATE TABLE vehicle_operating_stations (
        vehicle_id INTEGER NOT NULL REFERENCES vehicles(vehicle_id),
        station_org_id INTEGER NOT NULL REFERENCES organizations(org_id),
        PRIMARY KEY(vehicle_id, station_org_id)
    ) STRICT, WITHOUT ROWID""",
    "vehicle_operating_segments": """CREATE TABLE vehicle_operating_segments (
        vehicle_id INTEGER NOT NULL REFERENCES vehicles(vehicle_id),
        segment_id INTEGER NOT NULL REFERENCES rail_segments(segment_id),
        PRIMARY KEY(vehicle_id, segment_id)
    ) STRICT, WITHOUT ROWID""",
}


def vehicle_operating_scope_schema_present(db: sqlite3.Connection) -> bool:
    tables = {name for name, in db.execute(
        "SELECT name FROM sqlite_schema WHERE name IN ('vehicle_operating_stations','vehicle_operating_segments')"
    )}
    if not tables:
        return False
    if tables != _VEHICLE_OPERATING_SCOPE_DDL.keys():
        raise ValueError("Static vehicle operating scope schema is incomplete")
    for table, ddl in _VEHICLE_OPERATING_SCOPE_DDL.items():
        _verify_exact_table(db, table, ddl, "Static vehicle operating scope")
    return True


def create_vehicle_operating_scope_schema(db: sqlite3.Connection) -> None:
    for ddl in _VEHICLE_OPERATING_SCOPE_DDL.values():
        db.execute(ddl)

# Additive capabilities for new operator-built sites, not a version migration.
_QUICK_PING_ADMISSION_DDL = """CREATE TABLE quick_ping_admissions (
    admission_id INTEGER PRIMARY KEY CHECK(admission_id > 0),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP'))
) STRICT"""
# Optional, independently published V2 Static extension. Never auto-create on startup.
_DEVICE_METADATA_DDL = """CREATE TABLE device_metadata (
    device_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
    vendor TEXT CHECK(vendor IS NULL OR length(vendor) BETWEEN 1 AND 255),
    model TEXT CHECK(model IS NULL OR length(model) BETWEEN 1 AND 255),
    serial TEXT CHECK(serial IS NULL OR length(serial) BETWEEN 1 AND 255),
    source TEXT NOT NULL CHECK(source='USER_CONFIRMED'),
    updated_at_ns INTEGER NOT NULL CHECK(updated_at_ns>0)
) STRICT"""
_DEVICE_ENGINEERING_DDL = """CREATE TABLE device_engineering_attributes (
    device_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
    project_phase TEXT NOT NULL CHECK(project_phase IN ('phase_1','phase_2','phase_3','other','unspecified')),
    debugging_status TEXT NOT NULL CHECK(debugging_status IN ('included','excluded','unspecified')),
    work_scope_status TEXT NOT NULL CHECK(work_scope_status IN ('included','excluded')),
    updated_at_ns INTEGER NOT NULL CHECK(updated_at_ns>0)
) STRICT"""
_DEVICE_ENGINEERING_REASON_DDL = """CREATE TABLE device_engineering_reasons (
    device_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
    work_scope_reason TEXT NOT NULL CHECK(length(work_scope_reason) <= 2000 AND instr(work_scope_reason, char(0)) = 0),
    updated_at_ns INTEGER NOT NULL CHECK(updated_at_ns > 0)
) STRICT"""
FIT_AP_POINT_METADATA_DDL = """CREATE TABLE fit_ap_point_metadata (
    fit_ap_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
    mileage TEXT CHECK(mileage IS NULL OR (length(mileage) BETWEEN 1 AND 64 AND instr(mileage, char(0)) = 0)),
    location_note TEXT CHECK(location_note IS NULL OR (length(location_note) BETWEEN 1 AND 2000 AND instr(location_note, char(0)) = 0)),
    updated_at_ns INTEGER NOT NULL CHECK(updated_at_ns > 0)
) STRICT"""
FIT_AP_STATION_OVERRIDE_COLUMN = "station_org_id INTEGER REFERENCES organizations(org_id)"
# SQLite appends the column before the closing parenthesis on ALTER TABLE.
FIT_AP_STATION_OVERRIDE_DDL = FIT_AP_POINT_METADATA_DDL.removesuffix(") STRICT") + f", {FIT_AP_STATION_OVERRIDE_COLUMN}) STRICT"
FIT_AP_POINT_DIRECTION_COLUMN = "direction TEXT CHECK(direction IS NULL OR direction IN ('UP', 'DOWN'))"
FIT_AP_POINT_DIRECTION_DDL = FIT_AP_STATION_OVERRIDE_DDL.removesuffix(") STRICT") + f", {FIT_AP_POINT_DIRECTION_COLUMN}) STRICT"
FIT_AP_POINT_METADATA_SCHEMAS = {
    FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA: FIT_AP_POINT_METADATA_DDL,
    FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA: FIT_AP_STATION_OVERRIDE_DDL,
    FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA: FIT_AP_POINT_DIRECTION_DDL,
}


def fit_ap_point_metadata_schema(db: sqlite3.Connection) -> int:
    table = "fit_ap_point_metadata"
    row = db.execute("SELECT sql FROM sqlite_schema WHERE name=?", (table,)).fetchone()
    if row is None:
        return 0
    actual = " ".join((row[0] or "").split())
    for version, ddl in FIT_AP_POINT_METADATA_SCHEMAS.items():
        if actual == " ".join(ddl.split()):
            _verify_exact_table(db, table, ddl, "Static FIT-AP point metadata")
            return version
    raise ValueError("unexpected Static FIT-AP point metadata schema")


def fit_ap_point_metadata_projections(schema: int):
    if schema < FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA:
        return ()
    fields = ("fit_ap_id", "mileage", "location_note", "updated_at_ns")
    ids = (0, 3)
    if schema >= FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA:
        fields += ("station_org_id",)
        ids += (4,)
    if schema >= FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA:
        fields += ("direction",)
    return (("fit_ap_point_metadata", fields, ids),)


_VEHICLE_DEVICE_ADDRESS_ASSIGNMENTS_DDL = """CREATE TABLE vehicle_device_address_assignments (
    assignment_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(assignment_id > 0),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(vehicle_id),
    device_id INTEGER NOT NULL REFERENCES devices(device_id),
    address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    effective_from TEXT NOT NULL CHECK(length(effective_from) = 24 AND substr(effective_from,24,1) = 'Z'),
    effective_until TEXT CHECK(effective_until IS NULL OR (length(effective_until) = 24 AND substr(effective_until,24,1) = 'Z' AND effective_until > effective_from)),
    CHECK(effective_until IS NULL OR effective_from < effective_until)
) STRICT"""
_VEHICLE_ASSIGNMENT_RANGE_DDL = (
    "CREATE INDEX vehicle_assignment_range ON vehicle_device_address_assignments("
    "device_id,address_id,role,effective_from,effective_until,vehicle_id)"
)
_ORGANIZATION_RETIREMENT_DDL = """CREATE TABLE organization_retirements (
    org_id INTEGER PRIMARY KEY REFERENCES organizations(org_id),
    retired_at_ns INTEGER NOT NULL CHECK(retired_at_ns>0)
) STRICT"""
_STATIC_ORG_RETIREMENT_PROJECTIONS = (
    ("organization_retirements",("org_id","retired_at_ns"),(0,1)),
)
# Native constraints protect every writer, including imports and new direct
# rail engineering commands, not only the user-facing organization endpoint.
_ORGANIZATION_RETIREMENT_REFERENCES = {
    "organizations":("parent_org_id",), "devices":("org_id",),
    "rail_segments":("from_org_id","to_org_id"), "vehicles":("home_org_id",),
    "site_profile":("line_org_id",),
}
def _organization_retirement_triggers():
    yield "org_retire_guard_identity_update", ("CREATE TRIGGER org_retire_guard_identity_update BEFORE UPDATE ON organizations "
        "WHEN EXISTS(SELECT 1 FROM organization_retirements WHERE org_id=OLD.org_id) "
        "BEGIN SELECT RAISE(ABORT,'retired organization identity cannot change'); END")
    for table, columns in _ORGANIZATION_RETIREMENT_REFERENCES.items():
        condition=" OR ".join(f"org_id=NEW.{column}" for column in columns)
        for event in ("INSERT","UPDATE"):
            name=f"org_retire_guard_{table}_{event.lower()}"
            yield name, (f"CREATE TRIGGER {name} BEFORE {event} ON {table} "
                f"WHEN EXISTS(SELECT 1 FROM organization_retirements WHERE {condition}) "
                "BEGIN SELECT RAISE(ABORT,'retired organization cannot receive a new association'); END")

def _verify_org_retirement_schema(db):
    _verify_exact_table(db,"organization_retirements",_ORGANIZATION_RETIREMENT_DDL,"Static organization retirement")
    for name, ddl in _organization_retirement_triggers():
        row=db.execute("SELECT sql FROM sqlite_schema WHERE type='trigger' AND name=?",(name,)).fetchone()
        if row != (ddl,):
            raise ValueError("Static organization retirement guard differs")

def _create_org_retirement_schema(db):
    db.execute(_ORGANIZATION_RETIREMENT_DDL)
    for _, ddl in _organization_retirement_triggers():
        db.execute(ddl)
    _verify_org_retirement_schema(db)

_STATIC_METADATA_PROJECTIONS = (
    ("device_metadata",("device_id","vendor","model","serial","source","updated_at_ns"),(0,5)),
)
_STATIC_ENGINEERING_PROJECTIONS = (
    ("device_engineering_attributes",("device_id","project_phase","debugging_status","work_scope_status","updated_at_ns"),(0,4)),
)
_STATIC_ENGINEERING_REASON_PROJECTIONS = (
    ("device_engineering_reasons", ("device_id", "work_scope_reason", "updated_at_ns"), (0, 2)),
)
_STATIC_VEHICLE_ASSIGNMENT_PROJECTIONS = (
    ("vehicle_device_address_assignments", ("assignment_id","vehicle_id","device_id","address_id","role","effective_from","effective_until"), (0,1,2,3)),
)

def _create_vehicle_assignment_schema(db):
    db.execute(_VEHICLE_DEVICE_ADDRESS_ASSIGNMENTS_DDL)
    db.execute(_VEHICLE_ASSIGNMENT_RANGE_DDL)

def _verify_vehicle_assignment_schema(db):
    _verify_exact_table(db, "vehicle_device_address_assignments", _VEHICLE_DEVICE_ADDRESS_ASSIGNMENTS_DDL, "vehicle address assignments")
    for name, ddl in (("vehicle_assignment_range", _VEHICLE_ASSIGNMENT_RANGE_DDL),):
        kind = "index"
        row = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (name,)).fetchone()
        if row is None or row[:2] != (kind, "vehicle_device_address_assignments") or re.sub(r"\s+", " ", row[2] or "") != re.sub(r"\s+", " ", ddl):
            raise ValueError("vehicle address assignment schema differs")

_QUICK_PING_FACTS_DDL = """CREATE TABLE quick_ping_facts (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    probe_sequence INTEGER NOT NULL CHECK(probe_sequence BETWEEN 0 AND 2),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    received_at TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('REPLY','NO_REPLY')),
    rtt_ms REAL,
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256) = 64),
    run_sha256 TEXT NOT NULL CHECK(length(run_sha256) = 64),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32),
    CHECK((outcome='REPLY' AND rtt_ms IS NOT NULL AND rtt_ms BETWEEN 0 AND 60000)
       OR (outcome='NO_REPLY' AND rtt_ms IS NULL)),
    PRIMARY KEY(session_id, probe_sequence)
) STRICT, WITHOUT ROWID"""
_QUICK_PING_COMPLETION_EVIDENCE_DDL = """CREATE TABLE quick_ping_completion_evidence (
    session_id INTEGER PRIMARY KEY CHECK(session_id > 0),
    task_id INTEGER NOT NULL UNIQUE CHECK(task_id > 0),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32),
    facts_sha256 TEXT NOT NULL CHECK(length(facts_sha256) = 64),
    proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256) = 64),
    proof BLOB NOT NULL CHECK(length(proof) BETWEEN 1 AND 16384)
) STRICT"""
# The original receipt retains its offset; this separate deterministic
# expression orders only metadata by absolute UTC milliseconds.
# Exact integer milliseconds from offset-aware, millisecond-resolution stamps.
# Keep NULL for unsupported times rather than rounding or inventing a zone.
_HISTORY_RECEIVED_MS = (
    "(CAST(strftime('%s', received_at) AS INTEGER)*1000"
    "+CAST(substr(strftime('%f', received_at),4,3) AS INTEGER))"
)
_QUICK_PING_HISTORY_RANGE_DDL = (
    "CREATE INDEX quick_ping_history_range ON quick_ping_facts("
    "device_id,address_id,role," + _HISTORY_RECEIVED_MS + ",session_id,probe_sequence)"
)
_HEARTBEAT_HISTORY_RANGE_DDL = (
    "CREATE INDEX heartbeat_history_range ON heartbeat_facts("
    "device_id,address_id,role," + _HISTORY_RECEIVED_MS + ",run_id,sequence)"
)
_FORMAL_QUICK_PING_SCHEMA = {
    "tasks": ("quick_ping_admissions", _QUICK_PING_ADMISSION_DDL),
    "history": ("quick_ping_facts", _QUICK_PING_FACTS_DDL),
}

# One shared admission/index for product collectors. Business operations bind
# to the same Tasks and History rows; they do not get separate task engines.
_PRE_CONFIG_ADMISSION_DDL = """CREATE TABLE collection_admissions (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    operation TEXT NOT NULL CHECK(operation IN ('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT','SYSLOG','AC_FIT_AP_RESOURCES','SWITCH_PORT_INVENTORY')),
    source_id INTEGER CHECK(source_id IS NULL OR source_id > 0),
    generation_id INTEGER CHECK(generation_id IS NULL OR generation_id > 0),
    device_id INTEGER CHECK(device_id IS NULL OR device_id > 0),
    address_id INTEGER CHECK(address_id IS NULL OR address_id > 0),
    role TEXT CHECK(role IS NULL OR role IN ('PRIMARY','BACKUP')),
    admitted_at_ns INTEGER NOT NULL CHECK(admitted_at_ns > 0),
    started_at_ns INTEGER CHECK(started_at_ns IS NULL OR started_at_ns > 0),
    completed_at_ns INTEGER CHECK(completed_at_ns IS NULL OR completed_at_ns > 0),
    outcome TEXT CHECK(outcome IS NULL OR outcome IN ('OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED')),
    fact_count INTEGER CHECK(fact_count IS NULL OR fact_count >= 0),
    raw_receipt_sha256 TEXT CHECK(raw_receipt_sha256 IS NULL OR length(raw_receipt_sha256) = 64),
    raw_file_id TEXT CHECK(raw_file_id IS NULL OR length(raw_file_id) = 32),
    receipt_file_id TEXT CHECK(receipt_file_id IS NULL OR length(receipt_file_id) = 32),
    raw_locator TEXT CHECK(raw_locator IS NULL OR length(raw_locator) BETWEEN 1 AND 255),
    error_code TEXT,
    CHECK((operation='SYSLOG' AND source_id IS NULL AND generation_id IS NULL AND device_id IS NULL AND address_id IS NULL AND role IS NULL)
       OR (operation<>'SYSLOG' AND source_id IS NOT NULL AND generation_id IS NOT NULL AND device_id IS NOT NULL AND address_id IS NOT NULL AND role IS NOT NULL))
) STRICT"""

_PRE_CONFIG_HISTORY_DDL = """CREATE TABLE collection_history_index (
    task_id INTEGER PRIMARY KEY CHECK(task_id > 0),
    session_id INTEGER NOT NULL UNIQUE CHECK(session_id > 0),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    operation TEXT NOT NULL CHECK(operation IN ('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT','SYSLOG','AC_FIT_AP_RESOURCES','SWITCH_PORT_INVENTORY')),
    source_id INTEGER CHECK(source_id IS NULL OR source_id > 0),
    generation_id INTEGER CHECK(generation_id IS NULL OR generation_id > 0),
    device_id INTEGER CHECK(device_id IS NULL OR device_id > 0),
    address_id INTEGER CHECK(address_id IS NULL OR address_id > 0),
    role TEXT CHECK(role IS NULL OR role IN ('PRIMARY','BACKUP')),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    outcome TEXT NOT NULL CHECK(outcome IN ('OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED')),
    fact_count INTEGER CHECK(fact_count IS NULL OR fact_count >= 0),
    raw_receipt_sha256 TEXT CHECK(raw_receipt_sha256 IS NULL OR length(raw_receipt_sha256) = 64),
    raw_file_id TEXT CHECK(raw_file_id IS NULL OR length(raw_file_id) = 32),
    receipt_file_id TEXT CHECK(receipt_file_id IS NULL OR length(receipt_file_id) = 32),
    raw_locator TEXT CHECK(raw_locator IS NULL OR length(raw_locator) BETWEEN 1 AND 255),
    CHECK((operation='SYSLOG' AND source_id IS NULL AND generation_id IS NULL AND device_id IS NULL AND address_id IS NULL AND role IS NULL)
       OR (operation<>'SYSLOG' AND source_id IS NOT NULL AND generation_id IS NOT NULL AND device_id IS NOT NULL AND address_id IS NOT NULL AND role IS NOT NULL))
) STRICT"""
# This is an explicit additive V2 schema evolution, not V1 compatibility.
# Old exact V2 stores can keep serving their existing operations pending a
# separately backed-up stopped maintenance upgrade.
_COLLECTION_ADMISSION_DDL = _PRE_CONFIG_ADMISSION_DDL.replace(
    "'SWITCH_PORT_INVENTORY'))", "'SWITCH_PORT_INVENTORY','CONFIG_SNAPSHOT'))",
)
_COLLECTION_HISTORY_INDEX_DDL = _PRE_CONFIG_HISTORY_DDL.replace(
    "'SWITCH_PORT_INVENTORY'))", "'SWITCH_PORT_INVENTORY','CONFIG_SNAPSHOT'))",
)
_COLLECTION_CHANNEL_BUSY_ADMISSION_DDL = _COLLECTION_ADMISSION_DDL.replace(
    "'CONFIG_SNAPSHOT'))", "'CONFIG_SNAPSHOT','MR_CHANNEL_BUSY'))",
)
_COLLECTION_CHANNEL_BUSY_HISTORY_INDEX_DDL = _COLLECTION_HISTORY_INDEX_DDL.replace(
    "'CONFIG_SNAPSHOT'))", "'CONFIG_SNAPSHOT','MR_CHANNEL_BUSY'))",
)
# Independently provisioned native MR switch history: no startup migration.
_MR_SWITCH_HISTORY_ADMISSION_DDL = _COLLECTION_ADMISSION_DDL.replace(
    "'CONFIG_SNAPSHOT'))", "'CONFIG_SNAPSHOT','MR_MESH_SWITCH_HISTORY'))",
)
_MR_SWITCH_HISTORY_INDEX_DDL = _COLLECTION_HISTORY_INDEX_DDL.replace(
    "'CONFIG_SNAPSHOT'))", "'CONFIG_SNAPSHOT','MR_MESH_SWITCH_HISTORY'))",
)
_MR_SWITCH_CHANNEL_BUSY_ADMISSION_DDL = _MR_SWITCH_HISTORY_ADMISSION_DDL.replace(
    "'MR_MESH_SWITCH_HISTORY'))", "'MR_MESH_SWITCH_HISTORY','MR_CHANNEL_BUSY'))",
)
_MR_SWITCH_CHANNEL_BUSY_HISTORY_INDEX_DDL = _MR_SWITCH_HISTORY_INDEX_DDL.replace(
    "'MR_MESH_SWITCH_HISTORY'))", "'MR_MESH_SWITCH_HISTORY','MR_CHANNEL_BUSY'))",
)
# Quick Ping keeps its dedicated admission, Facts, and completion-proof tables.
# The shared task/index rows provide one cross-collector history identity while
# their Raw fields remain NULL because each run has three independently bound
# receipts rather than one collection Raw file.
_QUICK_PING_ADMISSION_DDL = _COLLECTION_ADMISSION_DDL.replace(
    "'CONFIG_SNAPSHOT'))", "'CONFIG_SNAPSHOT','QUICK_PING'))",
)
_QUICK_PING_HISTORY_INDEX_DDL = _COLLECTION_HISTORY_INDEX_DDL.replace(
    "'CONFIG_SNAPSHOT'))", "'CONFIG_SNAPSHOT','QUICK_PING'))",
)
_MR_SWITCH_QUICK_PING_ADMISSION_DDL = _MR_SWITCH_HISTORY_ADMISSION_DDL.replace(
    "'MR_MESH_SWITCH_HISTORY'))", "'MR_MESH_SWITCH_HISTORY','QUICK_PING'))",
)
_MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL = _MR_SWITCH_HISTORY_INDEX_DDL.replace(
    "'MR_MESH_SWITCH_HISTORY'))", "'MR_MESH_SWITCH_HISTORY','QUICK_PING'))",
)
# One native MR Channel Busy command is a distinct Tasks/History operation.
# Existing sites acquire it only through the stopped, backed-up schema upgrade.
_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL = _QUICK_PING_ADMISSION_DDL.replace(
    "'QUICK_PING'))", "'QUICK_PING','MR_CHANNEL_BUSY'))",
)
_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL = _QUICK_PING_HISTORY_INDEX_DDL.replace(
    "'QUICK_PING'))", "'QUICK_PING','MR_CHANNEL_BUSY'))",
)
_MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL = _MR_SWITCH_QUICK_PING_ADMISSION_DDL.replace(
    "'QUICK_PING'))", "'QUICK_PING','MR_CHANNEL_BUSY'))",
)
_MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL = _MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL.replace(
    "'QUICK_PING'))", "'QUICK_PING','MR_CHANNEL_BUSY'))",
)

def _with_device_diagnostic(ddl: str) -> str:
    marker = "operation TEXT NOT NULL CHECK(operation IN ("
    start = ddl.index(marker) + len(marker)
    end = ddl.index("))", start)
    return ddl[:end] + ", 'DEVICE_DIAGNOSTIC'" + ddl[end:]


def _with_config_save_force(ddl: str) -> str:
    marker = "operation TEXT NOT NULL CHECK(operation IN ("
    start = ddl.index(marker) + len(marker)
    end = ddl.index("))", start)
    ddl = ddl[:end] + ", 'CONFIG_SAVE_FORCE'" + ddl[end:]
    return ddl.replace(
        "'DRAIN_UNCONFIRMED'))", "'DRAIN_UNCONFIRMED','UNCONFIRMED'))",
    ).replace(
        "    CHECK((operation='SYSLOG'",
        "    CHECK(outcome IS NOT 'UNCONFIRMED' OR (operation='CONFIG_SAVE_FORCE' AND fact_count IS NULL "
        "AND raw_receipt_sha256 IS NOT NULL AND raw_file_id IS NOT NULL "
        "AND receipt_file_id IS NOT NULL AND raw_locator IS NOT NULL)),\n"
        "    CHECK((operation='SYSLOG'",
    )

_COLLECTION_ADMISSION_VARIANTS = (
    _COLLECTION_ADMISSION_DDL, _COLLECTION_CHANNEL_BUSY_ADMISSION_DDL,
    _MR_SWITCH_HISTORY_ADMISSION_DDL, _MR_SWITCH_CHANNEL_BUSY_ADMISSION_DDL,
    _QUICK_PING_ADMISSION_DDL, _MR_SWITCH_QUICK_PING_ADMISSION_DDL,
    _QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL, _MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
)
_COLLECTION_HISTORY_VARIANTS = (
    _COLLECTION_HISTORY_INDEX_DDL, _COLLECTION_CHANNEL_BUSY_HISTORY_INDEX_DDL,
    _MR_SWITCH_HISTORY_INDEX_DDL, _MR_SWITCH_CHANNEL_BUSY_HISTORY_INDEX_DDL,
    _QUICK_PING_HISTORY_INDEX_DDL, _MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL,
    _QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL, _MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL,
)
_DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS = tuple(_with_device_diagnostic(ddl) for ddl in _COLLECTION_ADMISSION_VARIANTS)
_DEVICE_DIAGNOSTIC_HISTORY_VARIANTS = tuple(_with_device_diagnostic(ddl) for ddl in _COLLECTION_HISTORY_VARIANTS)
_DEVICE_DIAGNOSTIC_ADMISSION_DDL = _DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[0]
_DEVICE_DIAGNOSTIC_HISTORY_INDEX_DDL = _DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[0]
_DEVICE_DIAGNOSTIC_QUICK_PING_ADMISSION_DDL = _DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[4]
_DEVICE_DIAGNOSTIC_QUICK_PING_HISTORY_INDEX_DDL = _DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[4]
_CONFIG_SAVE_FORCE_PRE_ADMISSION_DDL = _with_config_save_force(_PRE_CONFIG_ADMISSION_DDL)
_CONFIG_SAVE_FORCE_PRE_HISTORY_DDL = _with_config_save_force(_PRE_CONFIG_HISTORY_DDL)
_CONFIG_SAVE_FORCE_ADMISSION_VARIANTS = tuple(
    _with_config_save_force(ddl)
    for ddl in (*_COLLECTION_ADMISSION_VARIANTS, *_DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS)
)
_CONFIG_SAVE_FORCE_HISTORY_VARIANTS = tuple(
    _with_config_save_force(ddl)
    for ddl in (*_COLLECTION_HISTORY_VARIANTS, *_DEVICE_DIAGNOSTIC_HISTORY_VARIANTS)
)
_DEVICE_DIAGNOSTIC_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL = _DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[6]
_DEVICE_DIAGNOSTIC_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL = _DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[6]
_DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_ADMISSION_DDL = _DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[5]
_DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL = _DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[5]
_DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL = _DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[7]
_DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL = _DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[7]
def _with_mr_radio_statistics(ddl: str) -> str:
    return ddl.replace("'MR_MESH_LINK'", "'MR_MESH_LINK','MR_RADIO_STATISTICS'", 1)


_MR_RADIO_STATISTICS_ADMISSION_VARIANTS = tuple(
    _with_mr_radio_statistics(ddl) for ddl in _CONFIG_SAVE_FORCE_ADMISSION_VARIANTS
)
_MR_RADIO_STATISTICS_HISTORY_VARIANTS = tuple(
    _with_mr_radio_statistics(ddl) for ddl in _CONFIG_SAVE_FORCE_HISTORY_VARIANTS
)
_MR_RADIO_STATISTICS_FACTS_DDL = """CREATE TABLE mr_radio_statistics_facts (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    ordinal INTEGER NOT NULL CHECK(ordinal > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    received_ns INTEGER NOT NULL CHECK(received_ns > 0),
    radio INTEGER NOT NULL CHECK(radio IN (1,2,3)),
    raw_line_number INTEGER NOT NULL CHECK(raw_line_number > 0),
    counter TEXT NOT NULL CHECK(counter IN ('TxFrameAllCnt','TxFrameAllBytes','RxFrameAllCnt','RxFrameAllBytes',
        'TxRetryFrmCnt','TxErrFrmCnt','TxDiscardFrmCnt')),
    component INTEGER CHECK(component BETWEEN 1 AND 4),
    value INTEGER NOT NULL CHECK(value >= 0),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256) = 64),
    PRIMARY KEY(session_id,sequence,ordinal)
) STRICT, WITHOUT ROWID"""
_MR_CHANNEL_BUSY_FACTS_DDL = """CREATE TABLE mr_channel_busy_facts (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    ordinal INTEGER NOT NULL CHECK(ordinal > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    received_ns INTEGER NOT NULL CHECK(received_ns > 0),
    radio INTEGER NOT NULL CHECK(radio BETWEEN 1 AND 3),
    row_index INTEGER NOT NULL CHECK(row_index BETWEEN 1 AND 999),
    device_time TEXT NOT NULL CHECK(length(device_time) = 8),
    ctl_busy INTEGER CHECK(ctl_busy IS NULL OR ctl_busy BETWEEN 0 AND 100),
    tx_busy INTEGER CHECK(tx_busy IS NULL OR tx_busy BETWEEN 0 AND 100),
    rx_busy INTEGER CHECK(rx_busy IS NULL OR rx_busy BETWEEN 0 AND 100),
    ext_busy INTEGER CHECK(ext_busy IS NULL OR ext_busy BETWEEN 0 AND 100),
    ctl_channel INTEGER NOT NULL CHECK(ctl_channel BETWEEN 1 AND 233),
    channel_band TEXT NOT NULL CHECK(length(channel_band) BETWEEN 1 AND 16),
    bandwidth_mhz REAL NOT NULL CHECK(bandwidth_mhz BETWEEN 1 AND 1000),
    record_interval_seconds INTEGER NOT NULL CHECK(record_interval_seconds BETWEEN 1 AND 3600),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256) = 64),
    PRIMARY KEY(session_id,sequence,ordinal)
) STRICT, WITHOUT ROWID"""
_MR_CHANNEL_BUSY_RANGE_DDL = (
    "CREATE INDEX mr_channel_busy_history_range ON mr_channel_busy_facts("
    "device_id,address_id,source_id,generation_id,radio,received_ns,session_id,sequence,ordinal)"
)
_MR_SWITCH_HISTORY_FACTS_DDL = """CREATE TABLE mr_mesh_switch_history_facts (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    ordinal INTEGER NOT NULL CHECK(ordinal > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    received_ns INTEGER NOT NULL CHECK(received_ns > 0),
    peer_name TEXT NOT NULL CHECK(length(peer_name) <= 17),
    peer_mac TEXT NOT NULL CHECK(length(peer_mac) BETWEEN 1 AND 17),
    reported_role TEXT NOT NULL CHECK(length(reported_role) <= 32),
    reported_reason TEXT NOT NULL CHECK(length(reported_reason) BETWEEN 1 AND 256),
    in_rssi INTEGER NOT NULL,
    out_rssi INTEGER NOT NULL,
    reported_switched_at TEXT NOT NULL CHECK(length(reported_switched_at) BETWEEN 14 AND 20),
    reported_active_time TEXT NOT NULL CHECK(length(reported_active_time) <= 20),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256) = 64),
    PRIMARY KEY(session_id,sequence,ordinal)
) STRICT, WITHOUT ROWID"""
_MR_SWITCH_HISTORY_RANGE_DDL = (
    "CREATE INDEX mr_mesh_switch_history_range ON mr_mesh_switch_history_facts("
    "device_id,address_id,source_id,generation_id,received_ns,session_id,sequence,ordinal)"
)

_CONFIG_SNAPSHOT_FACTS_DDL = """CREATE TABLE config_snapshot_facts (
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    config_type TEXT NOT NULL CHECK(config_type IN ('running','saved')),
    raw_sha256 TEXT NOT NULL CHECK(length(raw_sha256) = 64),
    body_sha256 TEXT NOT NULL CHECK(length(body_sha256) = 64),
    body_bytes INTEGER NOT NULL CHECK(body_bytes > 0),
    body_lines INTEGER NOT NULL CHECK(body_lines > 0),
    PRIMARY KEY(task_id,config_type)
) STRICT, WITHOUT ROWID"""
_DEVICE_SOFTWARE_VERSION_CURRENT_DDL = """CREATE TABLE device_software_version_current (
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    software_version TEXT NOT NULL CHECK(length(software_version) BETWEEN 1 AND 512),
    software_major TEXT CHECK(software_major IS NULL OR length(software_major) BETWEEN 1 AND 32),
    software_release TEXT CHECK(software_release IS NULL OR length(software_release) BETWEEN 1 AND 64),
    PRIMARY KEY(device_id,address_id)
) STRICT, WITHOUT ROWID"""
_DEVICE_SOFTWARE_VERSION_FACTS_DDL = """CREATE TABLE device_software_version_facts (
    task_id INTEGER PRIMARY KEY CHECK(task_id > 0),
    session_id INTEGER NOT NULL UNIQUE CHECK(session_id > 0),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    software_version TEXT NOT NULL CHECK(length(software_version) BETWEEN 1 AND 512),
    software_major TEXT CHECK(software_major IS NULL OR length(software_major) BETWEEN 1 AND 32),
    software_release TEXT CHECK(software_release IS NULL OR length(software_release) BETWEEN 1 AND 64)
) STRICT"""
_COLLECTION_HISTORY_LOOKUP_DDL = (
    "CREATE INDEX collection_history_target_time ON collection_history_index("
    "operation,device_id,address_id,observed_at_ns,task_id)"
)
_COLLECTION_HISTORY_RAW_LOCATOR_DDL = (
    "CREATE INDEX collection_history_raw_locator ON collection_history_index(raw_locator) "
    "WHERE raw_locator IS NOT NULL"
)
_COLLECTION_SESSIONS_DDL = """CREATE TABLE sessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(session_id > 0),
    task_id INTEGER NOT NULL REFERENCES tasks(task_id),
    source_id INTEGER CHECK(source_id IS NULL OR source_id > 0),
    generation_id INTEGER CHECK(generation_id IS NULL OR generation_id > 0),
    CHECK((source_id IS NULL AND generation_id IS NULL) OR (source_id IS NOT NULL AND generation_id IS NOT NULL))
) STRICT"""
_QUICK_PING_RUNTIME_ORIGINS_DDL = """CREATE TABLE quick_ping_runtime_origins (
    task_id INTEGER PRIMARY KEY CHECK(task_id > 0) REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE CHECK(session_id > 0) REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*' AND launch_id <> '00000000000000000000000000000000')
) STRICT"""
_CONFIG_READ_RUNTIME_ORIGINS_DDL = """CREATE TABLE config_read_runtime_origins (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256) = 64 AND proof_sha256 NOT GLOB '*[^0-9a-f]*')
) STRICT"""
_AC_RESOURCE_BATCH_ORIGINS_DDL = """CREATE TABLE ac_resource_batch_origins (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    batch_id TEXT NOT NULL CHECK(length(batch_id) = 32 AND batch_id NOT GLOB '*[^0-9a-f]*'),
    position INTEGER NOT NULL CHECK(position BETWEEN 1 AND selected_count),
    selected_count INTEGER NOT NULL CHECK(selected_count BETWEEN 1 AND 1000),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45),
    proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256) = 64 AND proof_sha256 NOT GLOB '*[^0-9a-f]*'),
    UNIQUE(launch_id, batch_id, position),
    UNIQUE(launch_id, batch_id, device_id)
) STRICT"""
_OPTICAL_BATCH_ORIGINS_DDL = """CREATE TABLE fit_ap_optical_batch_origins (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    batch_id TEXT NOT NULL CHECK(length(batch_id) = 32 AND batch_id NOT GLOB '*[^0-9a-f]*'),
    position INTEGER NOT NULL CHECK(position BETWEEN 1 AND selected_count),
    selected_count INTEGER NOT NULL CHECK(selected_count BETWEEN 1 AND 1000),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0 AND ac_id != device_id),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45),
    proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256) = 64 AND proof_sha256 NOT GLOB '*[^0-9a-f]*'),
    UNIQUE(launch_id, batch_id, position),
    UNIQUE(launch_id, batch_id, device_id)
) STRICT"""
_MR_RUNTIME_DISPATCH_ORIGINS_DDL = """CREATE TABLE mr_runtime_dispatch_origins (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 2 AND 45),
    local_device_id INTEGER NOT NULL CHECK(local_device_id > 0),
    directory_id TEXT NOT NULL CHECK(length(directory_id) = 32 AND directory_id NOT GLOB '*[^0-9a-f]*'),
    raw_file_id TEXT NOT NULL CHECK(length(raw_file_id) = 32 AND raw_file_id NOT GLOB '*[^0-9a-f]*'),
    receipt_file_id TEXT NOT NULL CHECK(length(receipt_file_id) = 32 AND receipt_file_id NOT GLOB '*[^0-9a-f]*'),
    scope_sha256 TEXT NOT NULL CHECK(length(scope_sha256) = 64 AND scope_sha256 NOT GLOB '*[^0-9a-f]*')
) STRICT"""
_MR_CHANNEL_BUSY_DISPATCH_RADIOS_DDL = """CREATE TABLE mr_channel_busy_dispatch_radios (
    task_id INTEGER PRIMARY KEY REFERENCES mr_runtime_dispatch_origins(task_id),
    radio INTEGER NOT NULL CHECK(radio IN (1,2,3))
) STRICT"""
_MR_RADIO_STATISTICS_DISPATCH_RADIOS_DDL = _MR_CHANNEL_BUSY_DISPATCH_RADIOS_DDL.replace(
    "mr_channel_busy_dispatch_radios", "mr_radio_statistics_dispatch_radios", 1,
)
# Stopped collector upgrades rebuild collection_admissions. The Ground reader
# verifies the original admission against this origin and its stable Task and Session.
_GROUND_SWITCH_DISPATCH_ORIGINS_DDL = """CREATE TABLE ground_switch_dispatch_origins (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    cycle_id TEXT NOT NULL CHECK(length(cycle_id) = 32 AND cycle_id NOT GLOB '*[^0-9a-f]*'),
    round_number INTEGER NOT NULL CHECK(round_number > 0),
    position INTEGER NOT NULL CHECK(position BETWEEN 1 AND 4),
    dispatch_id TEXT NOT NULL UNIQUE CHECK(length(dispatch_id) = 32 AND dispatch_id NOT GLOB '*[^0-9a-f]*'),
    operation TEXT NOT NULL CHECK(operation IN ('SWITCH_LLDP', 'SWITCH_PORT_INVENTORY')),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY', 'BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45),
    UNIQUE(launch_id, cycle_id, round_number, position)
) STRICT"""
_GROUND_SWITCH_CYCLE_ORIGINS_DDL = """CREATE TABLE ground_switch_cycle_origins (
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    cycle_id TEXT NOT NULL CHECK(length(cycle_id) = 32 AND cycle_id NOT GLOB '*[^0-9a-f]*'),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    targets_json TEXT NOT NULL CHECK(length(targets_json) BETWEEN 2 AND 1024),
    rounds_started INTEGER NOT NULL CHECK(rounds_started >= 0),
    rounds_completed INTEGER NOT NULL CHECK(rounds_completed BETWEEN 0 AND rounds_started),
    created_at_ns INTEGER NOT NULL CHECK(created_at_ns > 0),
    closed_at_ns INTEGER CHECK(closed_at_ns >= created_at_ns),
    PRIMARY KEY(launch_id, cycle_id),
    CHECK(rounds_started - rounds_completed <= 1)
) STRICT, WITHOUT ROWID"""
_GROUND_SWITCH_ROUND_MEMBERS_DDL = """CREATE TABLE ground_switch_round_members (
    launch_id TEXT NOT NULL,
    cycle_id TEXT NOT NULL,
    round_number INTEGER NOT NULL CHECK(round_number > 0),
    members_json TEXT NOT NULL CHECK(length(members_json) BETWEEN 2 AND 512),
    PRIMARY KEY(launch_id, cycle_id),
    FOREIGN KEY(launch_id, cycle_id) REFERENCES ground_switch_cycle_origins(launch_id, cycle_id)
) STRICT, WITHOUT ROWID"""
_GROUND_SWITCH_AC_ROUND_BATCHES_DDL = """CREATE TABLE ground_switch_ac_round_batches (
    launch_id TEXT NOT NULL,
    cycle_id TEXT NOT NULL,
    round_number INTEGER NOT NULL CHECK(round_number > 0),
    activation_sha256 TEXT NOT NULL CHECK(length(activation_sha256) = 64 AND activation_sha256 NOT GLOB '*[^0-9a-f]*'),
    batch_id TEXT NOT NULL UNIQUE CHECK(length(batch_id) = 32 AND batch_id NOT GLOB '*[^0-9a-f]*'),
    PRIMARY KEY(launch_id, cycle_id, round_number),
    FOREIGN KEY(launch_id, cycle_id) REFERENCES ground_switch_cycle_origins(launch_id, cycle_id)
) STRICT, WITHOUT ROWID"""

_MR_ONLINE_SESSION_TABLES = {
    "mr_online_sessions": """CREATE TABLE mr_online_sessions (
    online_session_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(online_session_id > 0),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 2 AND 64),
    period_seconds INTEGER NOT NULL CHECK(period_seconds BETWEEN 5 AND 3600),
    state TEXT NOT NULL CHECK(state IN ('RUNNING','STOPPED','PARTIAL','FAILED','DRAIN_UNCONFIRMED','ROUND_LIMIT')),
    created_at_ns INTEGER NOT NULL CHECK(created_at_ns > 0),
    closed_at_ns INTEGER CHECK(closed_at_ns >= created_at_ns),
    CHECK((state = 'RUNNING') = (closed_at_ns IS NULL))
) STRICT""",
    "mr_online_session_rounds": """CREATE TABLE mr_online_session_rounds (
    online_session_id INTEGER NOT NULL REFERENCES mr_online_sessions(online_session_id),
    round_number INTEGER NOT NULL CHECK(round_number BETWEEN 1 AND 100000),
    task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(task_id) CHECK(task_id > 0),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id) CHECK(session_id > 0),
    confirmed INTEGER NOT NULL DEFAULT 0 CHECK(confirmed IN (0,1)),
    PRIMARY KEY(online_session_id,round_number)
) STRICT, WITHOUT ROWID""",
}

# Parent/child collection journals are additive Tasks-only persistence.  They
# are provisioned on first parent admission for existing sites and included in
# newly created sites.  Legacy task rows are never backfilled into these tables.
_PARENT_TASK_JOURNAL_DDL = """CREATE TABLE parent_task_journals (
    parent_task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    operation TEXT NOT NULL CHECK(length(operation) BETWEEN 1 AND 80),
    idempotency_key TEXT NOT NULL CHECK(length(idempotency_key) = 32),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256) = 64),
    scope_json TEXT NOT NULL CHECK(length(scope_json) BETWEEN 2 AND 1048576),
    scope_snapshot_id TEXT NOT NULL CHECK(length(scope_snapshot_id) = 64),
    static_revision TEXT NOT NULL CHECK(length(static_revision) = 64),
    address_role TEXT NOT NULL CHECK(address_role IN ('PRIMARY','BACKUP')),
    revision INTEGER NOT NULL CHECK(revision >= 0),
    cancel_intent INTEGER NOT NULL CHECK(cancel_intent IN (0,1)),
    aggregate_state TEXT NOT NULL CHECK(aggregate_state IN
        ('PENDING','RUNNING','SUCCEEDED','PARTIAL','FAILED','CANCELLED')),
    created_at_ns INTEGER NOT NULL CHECK(created_at_ns > 0),
    UNIQUE(site_id,idempotency_key)
) STRICT"""
_PARENT_CHILD_JOURNAL_DDL = """CREATE TABLE parent_child_journals (
    parent_task_id INTEGER NOT NULL REFERENCES parent_task_journals(parent_task_id),
    child_ref TEXT NOT NULL CHECK(length(child_ref) = 64),
    scope_snapshot_id TEXT NOT NULL CHECK(length(scope_snapshot_id) = 64),
    child_kind TEXT NOT NULL CHECK(length(child_kind) BETWEEN 1 AND 80),
    scope_target_id INTEGER NOT NULL CHECK(scope_target_id > 0),
    target_id INTEGER NOT NULL CHECK(target_id > 0),
    resource_id INTEGER CHECK(resource_id IS NULL OR resource_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    address_role TEXT NOT NULL CHECK(address_role IN ('PRIMARY','BACKUP')),
    state TEXT NOT NULL CHECK(state IN
        ('PENDING','RUNNING','OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED')),
    latest_attempt INTEGER NOT NULL DEFAULT 0 CHECK(latest_attempt >= 0),
    outcome TEXT CHECK(outcome IS NULL OR outcome IN
        ('OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED')),
    fact_count INTEGER CHECK(fact_count IS NULL OR fact_count >= 0),
    raw_receipt_sha256 TEXT CHECK(raw_receipt_sha256 IS NULL OR length(raw_receipt_sha256) = 64),
    receipt_refs_json TEXT CHECK(receipt_refs_json IS NULL OR length(receipt_refs_json) BETWEEN 2 AND 65536),
    PRIMARY KEY(parent_task_id,child_ref)
) STRICT, WITHOUT ROWID"""
_PARENT_CHILD_ATTEMPT_DDL = """CREATE TABLE parent_child_attempts (
    parent_task_id INTEGER NOT NULL,
    child_ref TEXT NOT NULL,
    attempt_number INTEGER NOT NULL CHECK(attempt_number > 0),
    owner_task_id INTEGER NOT NULL REFERENCES tasks(task_id),
    owner_session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    state TEXT NOT NULL CHECK(state IN
        ('RUNNING','OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED')),
    outcome TEXT CHECK(outcome IS NULL OR outcome IN
        ('OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED')),
    fact_count INTEGER CHECK(fact_count IS NULL OR fact_count >= 0),
    raw_receipt_sha256 TEXT CHECK(raw_receipt_sha256 IS NULL OR length(raw_receipt_sha256) = 64),
    receipt_refs_json TEXT CHECK(receipt_refs_json IS NULL OR length(receipt_refs_json) BETWEEN 2 AND 65536),
    started_at_ns INTEGER NOT NULL CHECK(started_at_ns > 0),
    completed_at_ns INTEGER CHECK(completed_at_ns IS NULL OR completed_at_ns > 0),
    PRIMARY KEY(parent_task_id,child_ref,attempt_number),
    UNIQUE(owner_task_id),
    UNIQUE(owner_session_id),
    FOREIGN KEY(parent_task_id,child_ref)
        REFERENCES parent_child_journals(parent_task_id,child_ref),
    CHECK((state='RUNNING' AND outcome IS NULL AND completed_at_ns IS NULL)
       OR (state<>'RUNNING' AND outcome=state AND completed_at_ns IS NOT NULL))
) STRICT, WITHOUT ROWID"""


def _verify_exact_table(
    connection: sqlite3.Connection, table: str, ddl: str, label: str, *, schema: str = "main",
) -> None:
    if schema not in {"main", "history_db", "dynamic_db"}:
        raise ValueError("unsupported SQLite schema name")
    row = connection.execute(
        f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name=?", (table,),
    ).fetchone()
    if row is None or " ".join(row[0].split()) != " ".join(ddl.split()):
        raise ValueError(f"{label} schema is missing or differs from the V2 contract")
    if connection.execute(
        f"SELECT 1 FROM {schema}.sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,),
    ).fetchone():
        raise ValueError(f"{label} schema cannot contain triggers")


def _collection_contract(connection, schema, table, previous, current, *extended):
    row = connection.execute(
        f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name=?", (table,),
    ).fetchone()
    variants = (previous, current, *extended)
    if table == "collection_admissions":
        radio_base, radio_extended = _CONFIG_SAVE_FORCE_ADMISSION_VARIANTS, _MR_RADIO_STATISTICS_ADMISSION_VARIANTS
    else:
        radio_base, radio_extended = _CONFIG_SAVE_FORCE_HISTORY_VARIANTS, _MR_RADIO_STATISTICS_HISTORY_VARIANTS
    variants += tuple(extension for base, extension in zip(radio_base, radio_extended) if base in variants)
    return next((ddl for ddl in variants if row and " ".join(row[0].split()) == " ".join(ddl.split())), current)


def _quick_ping_runtime_origin_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    return _finite_batch_origin_schema_ready(
        db, "quick_ping_runtime_origins", _QUICK_PING_RUNTIME_ORIGINS_DDL, "ordinary Quick Ping origin", create=create,
    )


def _config_read_runtime_origin_schema_ready(db: sqlite3.Connection) -> bool:
    table = "config_read_runtime_origins"
    objects = db.execute(
        "SELECT type,name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (table, table),
    ).fetchall()
    if not objects:
        return False
    if objects != [("table", table)]:
        raise ValueError("configuration read origin schema has unexpected objects")
    _verify_exact_table(db, table, _CONFIG_READ_RUNTIME_ORIGINS_DDL, "configuration read origin")
    return True


def _mr_runtime_dispatch_origin_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    return _finite_batch_origin_schema_ready(
        db, "mr_runtime_dispatch_origins", _MR_RUNTIME_DISPATCH_ORIGINS_DDL, "ordinary MR dispatch origin", create=create,
    )


def _mr_channel_busy_dispatch_radio_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    return _finite_batch_origin_schema_ready(
        db, "mr_channel_busy_dispatch_radios", _MR_CHANNEL_BUSY_DISPATCH_RADIOS_DDL,
        "MR Channel Busy dispatch radio", create=create,
    )


def _mr_radio_statistics_dispatch_radio_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    return _finite_batch_origin_schema_ready(
        db, "mr_radio_statistics_dispatch_radios", _MR_RADIO_STATISTICS_DISPATCH_RADIOS_DDL,
        "MR radio statistics dispatch radio", create=create,
    )


def _ground_switch_dispatch_origin_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    table = "ground_switch_dispatch_origins"
    objects = db.execute(
        "SELECT type,name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (table, table),
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(_GROUND_SWITCH_DISPATCH_ORIGINS_DDL)
    elif objects != [("table", table)]:
        raise ValueError("Ground switch dispatch origin schema has unexpected objects")
    _verify_exact_table(db, table, _GROUND_SWITCH_DISPATCH_ORIGINS_DDL, "Ground switch dispatch origin")
    if db.execute("SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN "
                  "('tasks', 'sessions', 'collection_admissions')").fetchone():
        raise ValueError("Ground switch dispatch requires unmodified admission writers")
    return True


def _ac_resource_batch_origin_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    return _finite_batch_origin_schema_ready(db, "ac_resource_batch_origins", _AC_RESOURCE_BATCH_ORIGINS_DDL,
                                             "ordinary AC batch origin", create=create)


def _optical_batch_origin_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    return _finite_batch_origin_schema_ready(db, "fit_ap_optical_batch_origins", _OPTICAL_BATCH_ORIGINS_DDL,
                                             "ordinary optical batch origin", create=create)


def _finite_batch_origin_schema_ready(db, table, ddl, description, *, create):
    objects = db.execute(
        "SELECT type,name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (table, table),
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(ddl)
    elif objects != [("table", table)]:
        raise ValueError(f"{description} schema has unexpected objects")
    _verify_exact_table(db, table, ddl, description)
    if db.execute("SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN "
                  "('tasks', 'sessions', 'collection_admissions')").fetchone():
        raise ValueError(f"{description} requires unmodified admission writers")
    return True


def _ground_switch_cycle_origin_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    table = "ground_switch_cycle_origins"
    objects = db.execute(
        "SELECT type,name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (table, table),
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(_GROUND_SWITCH_CYCLE_ORIGINS_DDL)
    elif objects != [("table", table)]:
        raise ValueError("Ground switch cycle origin schema has unexpected objects")
    _verify_exact_table(db, table, _GROUND_SWITCH_CYCLE_ORIGINS_DDL, "Ground switch cycle origin")
    return True


def _ground_switch_ac_round_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    table = "ground_switch_ac_round_batches"
    objects = db.execute(
        "SELECT type,name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (table, table),
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(_GROUND_SWITCH_AC_ROUND_BATCHES_DDL)
    elif objects != [("table", table)]:
        raise ValueError("Ground switch AC round schema has unexpected objects")
    _verify_exact_table(db, table, _GROUND_SWITCH_AC_ROUND_BATCHES_DDL, "Ground switch AC round")
    if not _ground_switch_cycle_origin_schema_ready(db):
        raise ValueError("Ground switch AC round schema lacks its native cycle")
    return True


def _ground_switch_round_members_schema_ready(db: sqlite3.Connection, *, create: bool = False) -> bool:
    ready = _finite_batch_origin_schema_ready(
        db, "ground_switch_round_members", _GROUND_SWITCH_ROUND_MEMBERS_DDL, "Ground switch round members",
        create=create,
    )
    if ready and not _ground_switch_cycle_origin_schema_ready(db):
        raise ValueError("Ground switch round members lack their native cycle schema")
    return ready


def _mr_online_session_schema_ready(db: sqlite3.Connection) -> bool:
    objects = tuple(db.execute(
        "SELECT type,name,tbl_name FROM sqlite_schema "
        "WHERE name IN ('mr_online_sessions','mr_online_session_rounds') "
        "OR (tbl_name IN ('mr_online_sessions','mr_online_session_rounds') AND sql IS NOT NULL)",
    ))
    if not objects:
        return False
    if set(objects) != {("table", name, name) for name in _MR_ONLINE_SESSION_TABLES}:
        raise ValueError("partial or unsupported Online MR Tasks schema")
    for table, ddl in _MR_ONLINE_SESSION_TABLES.items():
        _verify_exact_table(db, table, ddl, "Online MR Tasks")
    return True


def _verify_collection_schema(connection: sqlite3.Connection, domain: str, *, schema: str = "main") -> None:
    if schema not in {"main", "history_db"}:
        raise ValueError("unsupported SQLite schema name")
    if domain == "tasks":
        _verify_exact_table(
            connection, "collection_admissions", _collection_contract(connection, schema, "collection_admissions", _PRE_CONFIG_ADMISSION_DDL, *_COLLECTION_ADMISSION_VARIANTS, *_DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS, _CONFIG_SAVE_FORCE_PRE_ADMISSION_DDL, *_CONFIG_SAVE_FORCE_ADMISSION_VARIANTS, *_MR_RADIO_STATISTICS_ADMISSION_VARIANTS),
            "Tasks collection admission", schema=schema,
        )
    elif domain == "history":
        _verify_exact_table(
            connection, "collection_history_index", _collection_contract(connection, schema, "collection_history_index", _PRE_CONFIG_HISTORY_DDL, *_COLLECTION_HISTORY_VARIANTS, *_DEVICE_DIAGNOSTIC_HISTORY_VARIANTS, _CONFIG_SAVE_FORCE_PRE_HISTORY_DDL, *_CONFIG_SAVE_FORCE_HISTORY_VARIANTS, *_MR_RADIO_STATISTICS_HISTORY_VARIANTS),
            "History collection index", schema=schema,
        )
        row = connection.execute(
            f"SELECT type,tbl_name,sql FROM {schema}.sqlite_schema WHERE name=?",
            ("collection_history_target_time",),
        ).fetchone()
        if row is None or row[:2] != ("index", "collection_history_index") or " ".join(row[2].split()) != " ".join(_COLLECTION_HISTORY_LOOKUP_DDL.split()):
            raise ValueError("History collection index lookup differs from the V2 contract")


def _verify_formal_quick_ping_schema(connection: sqlite3.Connection, domain: str) -> None:
    table, ddl = _FORMAL_QUICK_PING_SCHEMA[domain]
    schema = connection.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,),
    ).fetchone()
    if schema is None or re.sub(r"\s+", " ", schema[0]) != re.sub(r"\s+", " ", ddl):
        raise ValueError(f"Quick Ping {domain} schema not independently provisioned; existing data was not upgraded")
    if connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,),
    ).fetchone():
        raise ValueError(f"Quick Ping {domain} schema cannot contain triggers")


_SYSLOG_FACTS_DDL = """CREATE TABLE syslog_facts (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    raw_stream_id INTEGER NOT NULL CHECK(raw_stream_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    run_id INTEGER NOT NULL CHECK(run_id > 0),
    segment_id INTEGER NOT NULL CHECK(segment_id > 0),
    transport TEXT NOT NULL CHECK(transport IN ('TCP','UDP')),
    source_ip TEXT NOT NULL CHECK(length(source_ip) BETWEEN 1 AND 64),
    source_port INTEGER NOT NULL CHECK(source_port BETWEEN 1 AND 65535),
    received_ns INTEGER NOT NULL CHECK(received_ns >= 0),
    raw_size INTEGER NOT NULL CHECK(raw_size >= 0),
    raw_sha256 TEXT NOT NULL CHECK(length(raw_sha256)=64),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256)=64),
    parser TEXT NOT NULL,
    parse_state TEXT NOT NULL CHECK(parse_state IN ('PARSED','UNINTERPRETED')),
    format TEXT,
    priority INTEGER CHECK(priority BETWEEN 0 AND 191),
    message TEXT,
    reported_time_text TEXT,
    device_time_with_offset TEXT,
    device_id INTEGER,
    address_id INTEGER,
    mapping_state TEXT NOT NULL CHECK(mapping_state IN ('MAPPED','UNMAPPED','AMBIGUOUS')),
    CHECK((mapping_state='MAPPED' AND device_id IS NOT NULL AND address_id IS NOT NULL
           AND device_id > 0 AND address_id > 0)
       OR (mapping_state IN ('UNMAPPED','AMBIGUOUS') AND device_id IS NULL AND address_id IS NULL)),
    PRIMARY KEY(session_id, raw_stream_id, sequence)
) STRICT, WITHOUT ROWID"""
_SYSLOG_HISTORY_RANGE_DDL = (
    "CREATE INDEX syslog_facts_mapped_history_range ON syslog_facts("
    "device_id,address_id,received_ns,session_id,raw_stream_id,sequence) WHERE mapping_state='MAPPED'"
)
_SYSLOG_SITE_RANGE_DDL = (
    "CREATE INDEX syslog_facts_site_history_range ON syslog_facts("
    "received_ns,session_id,raw_stream_id,sequence)"
)
_SYSLOG_UNASSOCIATED_RANGE_DDL = (
    "CREATE INDEX syslog_facts_unassociated_history_range ON syslog_facts("
    "source_ip,mapping_state,received_ns,session_id,raw_stream_id,sequence) "
    "WHERE device_id IS NULL AND address_id IS NULL"
)
_SYSLOG_BY_SEGMENT_DDL = "CREATE INDEX syslog_facts_segment ON syslog_facts(session_id,raw_stream_id,segment_id,sequence)"
_SYSLOG_ADDRESS_LOOKUP_DDL = "CREATE INDEX syslog_management_addr_lookup ON management_addresses(address)"
_SYSLOG_REPORTER_ROLE_DDL = """CREATE TABLE syslog_reporter_roles (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    raw_stream_id INTEGER NOT NULL CHECK(raw_stream_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256)=64),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    PRIMARY KEY(session_id, raw_stream_id, sequence),
    FOREIGN KEY(session_id, raw_stream_id, sequence) REFERENCES syslog_facts(session_id, raw_stream_id, sequence)
) STRICT, WITHOUT ROWID"""
_FORMAL_SYSLOG_SCHEMA = {
    "static": (("index", "syslog_management_addr_lookup", "management_addresses", _SYSLOG_ADDRESS_LOOKUP_DDL),),
    "history": (
        ("table", "syslog_facts", "syslog_facts", _SYSLOG_FACTS_DDL),
        ("index", "syslog_facts_segment", "syslog_facts", _SYSLOG_BY_SEGMENT_DDL),
    ),
}


def _syslog_reporter_role_schema_present(connection: sqlite3.Connection) -> bool:
    if connection.execute("SELECT 1 FROM sqlite_schema WHERE name='syslog_reporter_roles'").fetchone() is None:
        return False
    _verify_exact_table(connection, "syslog_reporter_roles", _SYSLOG_REPORTER_ROLE_DDL, "Syslog reporter role")
    return True


def _verify_formal_syslog_schema(connection: sqlite3.Connection, domain: str) -> None:
    for kind, name, table, ddl in _FORMAL_SYSLOG_SCHEMA[domain]:
        row = connection.execute(
            "SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (name,),
        ).fetchone()
        if row is None or row[:2] != (kind, table) or re.sub(r"\s+", " ", row[2] or "") != re.sub(r"\s+", " ", ddl):
            raise ValueError(f"Syslog {domain} schema not independently provisioned; existing data was not upgraded")
    if domain == "history" and connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='syslog_facts'",
    ).fetchone():
        raise ValueError("Syslog History schema cannot contain triggers")


_HEARTBEAT_FACTS_DDL = """CREATE TABLE heartbeat_facts (
    run_id INTEGER NOT NULL CHECK(run_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    target TEXT NOT NULL,
    received_at TEXT NOT NULL,
    probe_sequence INTEGER NOT NULL CHECK(probe_sequence >= 0),
    outcome TEXT NOT NULL CHECK(outcome IN ('REPLY','NO_REPLY')),
    rtt_ms REAL,
    timeout_ms INTEGER NOT NULL CHECK(timeout_ms BETWEEN 1 AND 60000),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256)=64),
    CHECK((outcome='REPLY' AND rtt_ms IS NOT NULL AND rtt_ms BETWEEN 0 AND 60000)
       OR (outcome='NO_REPLY' AND rtt_ms IS NULL)),
    PRIMARY KEY(run_id,sequence)
) STRICT, WITHOUT ROWID"""


_HEARTBEAT_CURRENT_DDL = """CREATE TABLE heartbeat_current (
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    run_id INTEGER NOT NULL CHECK(run_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    target TEXT NOT NULL,
    received_at TEXT NOT NULL,
    probe_sequence INTEGER NOT NULL CHECK(probe_sequence >= 0),
    outcome TEXT NOT NULL CHECK(outcome IN ('REPLY','NO_REPLY')),
    rtt_ms REAL,
    timeout_ms INTEGER NOT NULL CHECK(timeout_ms BETWEEN 1 AND 60000),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256)=64),
    CHECK((outcome='REPLY' AND rtt_ms IS NOT NULL AND rtt_ms BETWEEN 0 AND 60000)
       OR (outcome='NO_REPLY' AND rtt_ms IS NULL)),
    PRIMARY KEY(device_id,address_id,role)
) STRICT, WITHOUT ROWID"""


def _verify_formal_heartbeat_schema(connection: sqlite3.Connection) -> None:
    row = connection.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name='heartbeat_facts'",
    ).fetchone()
    if row is None or " ".join(row[0].split()) != " ".join(_HEARTBEAT_FACTS_DDL.split()):
        raise ValueError("Heartbeat History schema not independently provisioned; existing data was not upgraded")
    if connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='heartbeat_facts'",
    ).fetchone():
        raise ValueError("Heartbeat History schema cannot contain triggers")


_FIT_AP_OPTICAL_DDL = """CREATE TABLE fit_ap_optical_current (
    observation_id INTEGER PRIMARY KEY CHECK(observation_id > 0),
    fit_ap_id INTEGER NOT NULL CHECK(fit_ap_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    interface TEXT NOT NULL CHECK(length(interface) BETWEEN 1 AND 80),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    rx_dbm REAL,
    tx_dbm REAL,
    module_status TEXT CHECK(module_status IS NULL OR length(module_status) <= 80),
    optical_status TEXT CHECK(optical_status IS NULL OR length(optical_status) <= 80),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    CHECK(rx_dbm IS NOT NULL OR tx_dbm IS NOT NULL OR module_status IS NOT NULL OR optical_status IS NOT NULL),
    UNIQUE(fit_ap_id,address_id,interface)
) STRICT"""


_FIT_AP_OPTICAL_PERIOD_DDL = """CREATE TABLE fit_ap_optical_current_periods (
    fit_ap_id INTEGER NOT NULL,
    address_id INTEGER NOT NULL,
    interface TEXT NOT NULL,
    assignment_period INTEGER NOT NULL CHECK(assignment_period > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    PRIMARY KEY(fit_ap_id,address_id,interface),
    FOREIGN KEY(fit_ap_id,address_id,interface) REFERENCES fit_ap_optical_current(fit_ap_id,address_id,interface)
) STRICT"""

_FIT_AP_OPTICAL_CURRENT_V1_DDL = """CREATE TABLE fit_ap_optical_current (
    observation_id INTEGER PRIMARY KEY CHECK(observation_id > 0),
    fit_ap_id INTEGER NOT NULL CHECK(fit_ap_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    interface TEXT NOT NULL CHECK(length(interface) BETWEEN 1 AND 80),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    rx_dbm REAL,
    tx_dbm REAL,
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    CHECK(rx_dbm IS NOT NULL OR tx_dbm IS NOT NULL),
    UNIQUE(fit_ap_id,address_id,interface)
) STRICT"""


def upgrade_dynamic_heartbeat_optical_schema(connection: sqlite3.Connection, *, schema: str = "main") -> None:
    """Idempotently upgrade only the reviewed Dynamic projection tables.

    This helper is called by new-site provisioning and by the explicit stopped
    site maintenance path. It never runs from ordinary runtime admission.
    """
    if schema not in {"main", "dynamic_db"}:
        raise ValueError("unsupported Dynamic schema attachment")
    heartbeat = connection.execute(
        f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name='heartbeat_current'",
    ).fetchone()
    if heartbeat is None:
        connection.execute(_HEARTBEAT_CURRENT_DDL.replace("CREATE TABLE ", f"CREATE TABLE {schema}.", 1))
    elif " ".join(heartbeat[0].split()) != " ".join(_HEARTBEAT_CURRENT_DDL.split()):
        raise ValueError("Heartbeat Current Dynamic schema is not an exact supported version")
    optical = connection.execute(
        f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name='fit_ap_optical_current'",
    ).fetchone()
    if optical is None:
        connection.execute(_FIT_AP_OPTICAL_DDL.replace("CREATE TABLE ", f"CREATE TABLE {schema}.", 1))
        return
    normalized = " ".join(optical[0].split())
    if normalized == " ".join(_FIT_AP_OPTICAL_DDL.split()):
        return
    if normalized != " ".join(_FIT_AP_OPTICAL_CURRENT_V1_DDL.split()):
        raise ValueError("FIT-AP optical Current Dynamic schema is not an exact supported version")
    if connection.execute(
        f"SELECT 1 FROM {schema}.sqlite_schema WHERE type='trigger' AND tbl_name='fit_ap_optical_current'",
    ).fetchone():
        raise ValueError("FIT-AP optical Current has an unsupported trigger")
    connection.execute(f"ALTER TABLE {schema}.fit_ap_optical_current RENAME TO fit_ap_optical_current__before_status")
    connection.execute(_FIT_AP_OPTICAL_DDL.replace("CREATE TABLE ", f"CREATE TABLE {schema}.", 1))
    connection.execute(
        f"""INSERT INTO {schema}.fit_ap_optical_current(
               observation_id,fit_ap_id,address_id,interface,ac_id,source_id,generation_id,
               observed_at_ns,rx_dbm,tx_dbm,module_status,optical_status,evidence)
           SELECT observation_id,fit_ap_id,address_id,interface,ac_id,source_id,generation_id,
                  observed_at_ns,rx_dbm,tx_dbm,'unknown','unknown',evidence
           FROM {schema}.fit_ap_optical_current__before_status""",
    )
    connection.execute(f"DROP TABLE {schema}.fit_ap_optical_current__before_status")


_FIT_AP_RESOURCE_CURRENT_DDL = """CREATE TABLE fit_ap_resource_current (
    observation_id INTEGER PRIMARY KEY CHECK(observation_id > 0),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    resources_json TEXT NOT NULL CHECK(length(resources_json) BETWEEN 2 AND 4194304),
    UNIQUE(ac_id,address_id)
) STRICT"""


_FIT_AP_RESOURCE_FACTS_DDL = """CREATE TABLE fit_ap_resource_facts (
    observation_id INTEGER PRIMARY KEY CHECK(observation_id > 0),
    task_id INTEGER NOT NULL UNIQUE CHECK(task_id > 0),
    session_id INTEGER NOT NULL UNIQUE CHECK(session_id > 0),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    resources_json TEXT NOT NULL CHECK(length(resources_json) BETWEEN 2 AND 4194304)
) STRICT"""


_SWITCH_LLDP_CURRENT_DDL = """CREATE TABLE switch_lldp_current (
    observation_id INTEGER PRIMARY KEY CHECK(observation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    neighbors_json TEXT NOT NULL CHECK(length(neighbors_json) BETWEEN 2 AND 1048576),
    UNIQUE(device_id, address_id)
) STRICT"""


_SWITCH_PORT_CURRENT_DDL = """CREATE TABLE switch_port_current (
    observation_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(observation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    ports_json TEXT NOT NULL CHECK(length(ports_json) BETWEEN 2 AND 1048576),
    UNIQUE(device_id, address_id)
) STRICT"""


_SWITCH_PORT_FACTS_DDL = """CREATE TABLE switch_port_facts (
    fact_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(fact_id > 0),
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    ports_json TEXT NOT NULL CHECK(length(ports_json) BETWEEN 2 AND 1048576),
    UNIQUE(task_id), UNIQUE(session_id)
) STRICT"""


_AC_MESH_LINK_DDL = """CREATE TABLE ac_mesh_link_observations (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    ordinal INTEGER NOT NULL CHECK(ordinal > 0),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    received_ns INTEGER NOT NULL CHECK(received_ns > 0),
    device_clock TEXT,
    local_ap_name TEXT NOT NULL CHECK(length(local_ap_name) BETWEEN 1 AND 256),
    peer_name TEXT NOT NULL CHECK(length(peer_name) <= 256),
    peer_mac TEXT NOT NULL CHECK(length(peer_mac) = 17),
    local_mac TEXT NOT NULL CHECK(length(local_mac) = 17),
    reported_state TEXT NOT NULL CHECK(length(reported_state) BETWEEN 1 AND 40),
    rssi INTEGER,
    rx_packets INTEGER NOT NULL CHECK(rx_packets >= 0),
    tx_packets INTEGER NOT NULL CHECK(tx_packets >= 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    PRIMARY KEY(session_id,sequence,ordinal)
) STRICT, WITHOUT ROWID"""


_MR_MESH_LINK_DDL = """CREATE TABLE mr_mesh_link_observations (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    ordinal INTEGER NOT NULL CHECK(ordinal > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    received_ns INTEGER NOT NULL CHECK(received_ns > 0),
    peer_name TEXT NOT NULL CHECK(length(peer_name) <= 256),
    peer_mac TEXT NOT NULL CHECK(length(peer_mac) <= 17),
    bssid TEXT NOT NULL CHECK(length(bssid) <= 17),
    interface TEXT NOT NULL CHECK(length(interface) BETWEEN 1 AND 80),
    reported_link_state TEXT NOT NULL CHECK(length(reported_link_state) BETWEEN 1 AND 80),
    reported_rssi INTEGER NOT NULL,
    radio_mode TEXT NOT NULL CHECK(length(radio_mode) <= 32),
    reported_online_time TEXT NOT NULL CHECK(length(reported_online_time) <= 80),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256) = 64),
    PRIMARY KEY(session_id,sequence,ordinal)
) STRICT, WITHOUT ROWID"""


_MR_MESH_LINK_CURRENT_DDL = """CREATE TABLE mr_mesh_link_current (
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    received_ns INTEGER NOT NULL CHECK(received_ns > 0),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256) = 64),
    observations_json TEXT NOT NULL CHECK(length(observations_json) BETWEEN 2 AND 1048576),
    PRIMARY KEY(device_id,address_id,role)
) STRICT, WITHOUT ROWID"""

_AC_MESH_HISTORY_RANGE_DDL = (
    "CREATE INDEX ac_mesh_link_history_range ON ac_mesh_link_observations("
    "ac_id,address_id,source_id,generation_id,received_ns,session_id,sequence,ordinal)"
)
_MR_MESH_HISTORY_RANGE_DDL = (
    "CREATE INDEX mr_mesh_link_history_range ON mr_mesh_link_observations("
    "device_id,address_id,source_id,generation_id,received_ns,session_id,sequence,ordinal)"
)


_STORES = {
    "static": """
        CREATE TABLE organizations (
            org_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(org_id > 0),
            parent_org_id INTEGER REFERENCES organizations(org_id),
            kind TEXT NOT NULL CHECK(kind IN ('line','station','depot','parking_yard','other')),
            name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 255)
        ) STRICT;
        CREATE TABLE devices (
            device_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(device_id > 0),
            name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 255),
            kind TEXT NOT NULL CHECK(kind IN ('switch','ac','fit_ap','mr','other')),
            org_id INTEGER REFERENCES organizations(org_id),
            retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0, 1))
        ) STRICT;
        CREATE TABLE management_addresses (
            address_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(address_id > 0),
            device_id INTEGER NOT NULL REFERENCES devices(device_id),
            role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
            address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45)
        ) STRICT;
        CREATE TABLE ports (
            port_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(port_id > 0),
            device_id INTEGER NOT NULL REFERENCES devices(device_id),
            name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 255),
            UNIQUE(device_id, name)
        ) STRICT;
        CREATE TABLE fit_ap_ac (
            fit_ap_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
            ac_id INTEGER NOT NULL REFERENCES devices(device_id),
            CHECK(fit_ap_id <> ac_id)
        ) STRICT;
        CREATE TABLE rail_segments (
            segment_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(segment_id > 0),
            from_org_id INTEGER NOT NULL REFERENCES organizations(org_id),
            to_org_id INTEGER NOT NULL REFERENCES organizations(org_id),
            direction TEXT NOT NULL CHECK(length(direction) BETWEEN 1 AND 32),
            CHECK(from_org_id <> to_org_id),
            UNIQUE(from_org_id, to_org_id, direction)
        ) STRICT;
        CREATE TABLE fit_ap_segments (
            fit_ap_id INTEGER NOT NULL REFERENCES devices(device_id),
            segment_id INTEGER NOT NULL REFERENCES rail_segments(segment_id),
            PRIMARY KEY(fit_ap_id, segment_id)
        ) STRICT, WITHOUT ROWID;
        CREATE TABLE site_profile (
            site_id INTEGER PRIMARY KEY CHECK(site_id > 0),
            display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 255),
            line_org_id INTEGER NOT NULL REFERENCES organizations(org_id)
        ) STRICT;
        CREATE TABLE vehicles (
            vehicle_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(vehicle_id > 0),
            fleet_code TEXT NOT NULL UNIQUE CHECK(length(fleet_code) BETWEEN 1 AND 80),
            home_org_id INTEGER REFERENCES organizations(org_id)
        ) STRICT;
        CREATE TABLE syslog_settings (
            site_id INTEGER PRIMARY KEY CHECK(site_id > 0),
            bind_address TEXT NOT NULL CHECK(length(bind_address) BETWEEN 1 AND 15),
            port INTEGER NOT NULL CHECK(port BETWEEN 1 AND 65535),
            tcp_enabled INTEGER NOT NULL CHECK(tcp_enabled IN (0, 1)),
            udp_enabled INTEGER NOT NULL CHECK(udp_enabled IN (0, 1)),
            CHECK(tcp_enabled = 1 OR udp_enabled = 1)
        ) STRICT;
        CREATE TABLE sources (
            source_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(source_id > 0),
            name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 255)
        ) STRICT;
        CREATE TABLE source_generations (
            source_id INTEGER NOT NULL REFERENCES sources(source_id),
            generation_id INTEGER NOT NULL CHECK(generation_id > 0),
            PRIMARY KEY(source_id, generation_id)
        ) STRICT, WITHOUT ROWID;
        CREATE TABLE source_device_bindings (
            source_id INTEGER NOT NULL,
            generation_id INTEGER NOT NULL,
            local_device_id INTEGER NOT NULL CHECK(local_device_id > 0),
            device_id INTEGER NOT NULL REFERENCES devices(device_id),
            PRIMARY KEY(source_id, generation_id, local_device_id),
            FOREIGN KEY(source_id,generation_id) REFERENCES source_generations(source_id,generation_id)
        ) STRICT, WITHOUT ROWID;
        CREATE INDEX source_device_bindings_by_device ON source_device_bindings(device_id);
        CREATE TABLE light_pack_receipts (
            source_id INTEGER NOT NULL,
            generation_id INTEGER NOT NULL,
            revision INTEGER NOT NULL CHECK(revision > 0),
            digest TEXT NOT NULL CHECK(length(digest) = 64),
            PRIMARY KEY(source_id, generation_id, revision),
            FOREIGN KEY(source_id,generation_id) REFERENCES source_generations(source_id,generation_id)
        ) STRICT, WITHOUT ROWID;
        CREATE TABLE light_pack_devices (
            source_id INTEGER NOT NULL,
            generation_id INTEGER NOT NULL,
            local_device_id INTEGER NOT NULL,
            revision INTEGER NOT NULL CHECK(revision > 0),
            name TEXT,
            PRIMARY KEY(source_id,generation_id,local_device_id),
            FOREIGN KEY(source_id,generation_id,local_device_id)
                REFERENCES source_device_bindings(source_id,generation_id,local_device_id)
        ) STRICT, WITHOUT ROWID;
    """,
    "dynamic": """
        CREATE TABLE device_state (
            device_id INTEGER PRIMARY KEY CHECK(device_id > 0),
            observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns >= 0),
            state TEXT NOT NULL
        ) STRICT;
    """,
    "tasks": """
        CREATE TABLE tasks (
            task_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(task_id > 0),
            parent_task_id INTEGER REFERENCES tasks(task_id),
            state TEXT NOT NULL
        ) STRICT;
    """ + _COLLECTION_SESSIONS_DDL + ";" + """
        """ + _DEVICE_DIAGNOSTIC_QUICK_PING_ADMISSION_DDL + ";" + _PARENT_TASK_JOURNAL_DDL + ";"
        + _PARENT_CHILD_JOURNAL_DDL + ";" + _PARENT_CHILD_ATTEMPT_DDL + ";"
        + _MR_ONLINE_SESSION_TABLES["mr_online_sessions"] + ";"
        + _MR_ONLINE_SESSION_TABLES["mr_online_session_rounds"] + """
    """,
    "history": """
        CREATE TABLE device_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(event_id > 0),
            device_id INTEGER NOT NULL CHECK(device_id > 0),
            session_id INTEGER NOT NULL CHECK(session_id > 0),
            observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns >= 0),
            event_kind TEXT NOT NULL
        ) STRICT;
        CREATE INDEX device_events_device_time ON device_events(device_id, observed_at_ns);
        CREATE TABLE quick_ping_test_samples_v1 (
            session_id INTEGER NOT NULL CHECK(session_id > 0),
            receipt_sequence INTEGER NOT NULL CHECK(receipt_sequence BETWEEN 1 AND 8),
            task_id INTEGER NOT NULL CHECK(task_id > 0),
            source_id INTEGER NOT NULL CHECK(source_id > 0),
            generation_id INTEGER NOT NULL CHECK(generation_id > 0),
            device_id INTEGER NOT NULL CHECK(device_id > 0),
            address_id INTEGER NOT NULL CHECK(address_id > 0),
            role TEXT NOT NULL CHECK(role IN ('PRIMARY', 'BACKUP')),
            receipt_digest TEXT NOT NULL CHECK(length(receipt_digest) = 64),
            received_at TEXT NOT NULL,
            probe_sequence INTEGER NOT NULL CHECK(probe_sequence >= 0),
            reply INTEGER NOT NULL CHECK(reply IN (0, 1)),
            rtt_ms REAL,
            CHECK((reply = 0 AND rtt_ms IS NULL) OR (reply = 1 AND rtt_ms IS NOT NULL AND rtt_ms >= 0)),
            PRIMARY KEY(session_id, receipt_sequence),
            UNIQUE(session_id, probe_sequence)
        ) STRICT;
        """ + _DEVICE_DIAGNOSTIC_QUICK_PING_HISTORY_INDEX_DDL + ";" + _COLLECTION_HISTORY_LOOKUP_DDL + ";" + _COLLECTION_HISTORY_RAW_LOCATOR_DDL + ";" + _CONFIG_SNAPSHOT_FACTS_DDL + """
    """,
}
# Provisioned by the isolated TEST initializer only, never the persistent
# operator's unchanged canonical default build.
_HEARTBEAT_TEST_HISTORY_DDL = """
CREATE TABLE heartbeat_test_facts_v1 (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    receipt_sequence INTEGER NOT NULL CHECK(receipt_sequence BETWEEN 1 AND 128),
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY', 'BACKUP')),
    receipt_digest TEXT NOT NULL CHECK(length(receipt_digest) = 64),
    host_read_time TEXT NOT NULL,
    probe_sequence INTEGER NOT NULL CHECK(probe_sequence BETWEEN 0 AND 2),
    outcome TEXT NOT NULL CHECK(outcome IN ('REPLY', 'TIMEOUT')),
    rtt_ms REAL,
    timeout_ms INTEGER NOT NULL CHECK(timeout_ms = 1000),
    planned_ns INTEGER NOT NULL CHECK(planned_ns > 0),
    send_started_ns INTEGER NOT NULL CHECK(send_started_ns > 0),
    send_returned_ns INTEGER NOT NULL CHECK(send_returned_ns > 0),
    deadline_ns INTEGER NOT NULL CHECK(deadline_ns - send_started_ns = 1000000000),
    event_ns INTEGER NOT NULL CHECK(event_ns > 0),
    skipped_slots INTEGER NOT NULL CHECK(skipped_slots >= 0),
    CHECK((outcome = 'TIMEOUT' AND rtt_ms IS NULL)
       OR (outcome = 'REPLY' AND rtt_ms IS NOT NULL AND rtt_ms BETWEEN 0 AND 1000)),
    PRIMARY KEY(session_id, receipt_sequence),
    UNIQUE(session_id, probe_sequence)
) STRICT
"""
_DATA_LAYERS = ("raw", "facts", "derived", "archive")
# An in-place correction is safe only before collection evidence exists. The
# current address_id is embedded in Facts and some readers join it to Static;
# changing a used ID would reinterpret old observations. An eventual address
# replacement needs a new ID and explicit retirement, not this correction.
_ADDRESS_CORRECTION_TABLES = {
    "dynamic": {
        "device_state": "SELECT 1 FROM device_state LIMIT 1",
        "device_software_version_current": "SELECT 1 FROM device_software_version_current LIMIT 1",
        "heartbeat_current": "SELECT 1 FROM heartbeat_current LIMIT 1",
        "mr_mesh_link_current": "SELECT 1 FROM mr_mesh_link_current LIMIT 1",
        "fit_ap_optical_current": "SELECT 1 FROM fit_ap_optical_current LIMIT 1",
        "fit_ap_optical_current_periods": "SELECT 1 FROM fit_ap_optical_current_periods LIMIT 1",
        "fit_ap_resource_current": "SELECT 1 FROM fit_ap_resource_current LIMIT 1",
        "switch_lldp_current": "SELECT 1 FROM switch_lldp_current LIMIT 1",
        "switch_port_current": "SELECT 1 FROM switch_port_current LIMIT 1",
        "sqlite_sequence": "SELECT 1 FROM sqlite_sequence LIMIT 1",
    },
    "tasks": {
        "tasks": "SELECT 1 FROM tasks LIMIT 1",
        "sessions": "SELECT 1 FROM sessions LIMIT 1",
        "collection_admissions": "SELECT 1 FROM collection_admissions LIMIT 1",
        "quick_ping_admissions": "SELECT 1 FROM quick_ping_admissions LIMIT 1",
        "quick_ping_runtime_origins": "SELECT 1 FROM quick_ping_runtime_origins LIMIT 1",
        # Additive V2 parent/child journals are permitted only while empty.
        # Older Tasks stores may not have these tables, so they are proof
        # entries rather than required schema objects.
        "parent_task_journals": "SELECT 1 FROM parent_task_journals LIMIT 1",
        "parent_child_journals": "SELECT 1 FROM parent_child_journals LIMIT 1",
        "parent_child_attempts": "SELECT 1 FROM parent_child_attempts LIMIT 1",
        "mr_online_sessions": "SELECT 1 FROM mr_online_sessions LIMIT 1",
        "mr_online_session_rounds": "SELECT 1 FROM mr_online_session_rounds LIMIT 1",
        "ac_mesh_runtime_origins": "SELECT 1 FROM ac_mesh_runtime_origins LIMIT 1",
        "ac_mesh_resident_rounds": "SELECT 1 FROM ac_mesh_resident_rounds LIMIT 1",
        "config_read_runtime_origins": "SELECT 1 FROM config_read_runtime_origins LIMIT 1",
        "ac_resource_batch_origins": "SELECT 1 FROM ac_resource_batch_origins LIMIT 1",
        "fit_ap_optical_batch_origins": "SELECT 1 FROM fit_ap_optical_batch_origins LIMIT 1",
        "fit_ap_optical_runtime_origins": "SELECT 1 FROM fit_ap_optical_runtime_origins LIMIT 1",
        "switch_runtime_origins": "SELECT 1 FROM switch_runtime_origins LIMIT 1",
        "mr_runtime_dispatch_origins": "SELECT 1 FROM mr_runtime_dispatch_origins LIMIT 1",
        "mr_channel_busy_dispatch_radios": "SELECT 1 FROM mr_channel_busy_dispatch_radios LIMIT 1",
        "mr_radio_statistics_dispatch_radios": "SELECT 1 FROM mr_radio_statistics_dispatch_radios LIMIT 1",
        "mr_radio_statistics_cycle_rounds": "SELECT 1 FROM mr_radio_statistics_cycle_rounds LIMIT 1",
        "mr_radio_statistics_resident_cycles": "SELECT 1 FROM mr_radio_statistics_resident_cycles LIMIT 1",
        "ground_switch_dispatch_origins": "SELECT 1 FROM ground_switch_dispatch_origins LIMIT 1",
        "ground_switch_cycle_origins": "SELECT 1 FROM ground_switch_cycle_origins LIMIT 1",
        "ground_switch_round_members": "SELECT 1 FROM ground_switch_round_members LIMIT 1",
        "ground_switch_ac_round_batches": "SELECT 1 FROM ground_switch_ac_round_batches LIMIT 1",
        "resident_probe_executions": "SELECT 1 FROM resident_probe_executions LIMIT 1",
        "sqlite_sequence": "SELECT 1 FROM sqlite_sequence LIMIT 1",
    },
    "history": {
        "device_events": "SELECT 1 FROM device_events LIMIT 1",
        "quick_ping_test_samples_v1": "SELECT 1 FROM quick_ping_test_samples_v1 LIMIT 1",
        "heartbeat_test_facts_v1": "SELECT 1 FROM heartbeat_test_facts_v1 LIMIT 1",
        "quick_ping_facts": "SELECT 1 FROM quick_ping_facts LIMIT 1",
        "quick_ping_completion_evidence": "SELECT 1 FROM quick_ping_completion_evidence LIMIT 1",
        "device_software_version_facts": "SELECT 1 FROM device_software_version_facts LIMIT 1",
        "heartbeat_facts": "SELECT 1 FROM heartbeat_facts LIMIT 1",
        "collection_history_index": "SELECT 1 FROM collection_history_index LIMIT 1",
        "config_snapshot_facts": "SELECT 1 FROM config_snapshot_facts LIMIT 1",
        "syslog_facts": "SELECT 1 FROM syslog_facts LIMIT 1",
        "fit_ap_resource_facts": "SELECT 1 FROM fit_ap_resource_facts LIMIT 1",
        "switch_port_facts": "SELECT 1 FROM switch_port_facts LIMIT 1",
        "ac_mesh_link_observations": "SELECT 1 FROM ac_mesh_link_observations LIMIT 1",
        "mr_mesh_link_observations": "SELECT 1 FROM mr_mesh_link_observations LIMIT 1",
        "mr_mesh_switch_history_facts": "SELECT 1 FROM mr_mesh_switch_history_facts LIMIT 1",
        "mr_channel_busy_facts": "SELECT 1 FROM mr_channel_busy_facts LIMIT 1",
        "mr_radio_statistics_facts": "SELECT 1 FROM mr_radio_statistics_facts LIMIT 1",
        "sqlite_sequence": "SELECT 1 FROM sqlite_sequence LIMIT 1",
    },
}
_ADDRESS_CORRECTION_REQUIRED = {
    "dynamic": {"device_state", "fit_ap_optical_current", "fit_ap_resource_current", "switch_lldp_current", "switch_port_current"},
    "tasks": {"tasks", "sessions", "sqlite_sequence"},
    "history": {"device_events", "quick_ping_test_samples_v1", "fit_ap_resource_facts", "switch_port_facts", "sqlite_sequence"},
}
_ADDRESS_CORRECTION_BLOCKED = (
    "management address correction requires no collection evidence, prior collection binding or saved address reference; "
    "used addresses require a new identity"
)


def _require_unused_address_correction(
    site, static: sqlite3.Connection, targets: tuple[tuple[int, int], ...], held: ExitStack,
) -> None:
    """Conservative no-evidence proof, holding rollback read locks until Static commits.

    Unmapped Raw or an unknown domain schema could still refer to a target.
    Reject prior collection evidence and saved references to the affected IDs.
    """
    device_ids = tuple({device_id for device_id, _ in targets})
    address_ids = tuple(address_id for _, address_id in targets)
    if management_address_period_schema_present(static) and static.execute(
        "SELECT 1 FROM management_address_periods WHERE address_id IN (" + ",".join("?" for _ in address_ids) + ") LIMIT 1",
        address_ids,
    ).fetchone() is not None:
        raise ValueError(_ADDRESS_CORRECTION_BLOCKED)
    if management_address_role_swap_schema_present(static):
        ids = ",".join("?" for _ in address_ids)
        if static.execute(
            f"SELECT 1 FROM management_address_role_swaps WHERE primary_address_id IN ({ids}) "
            f"OR backup_address_id IN ({ids}) LIMIT 1", (*address_ids, *address_ids),
        ).fetchone() is not None:
            raise ValueError(_ADDRESS_CORRECTION_BLOCKED)
    for table, column, ids in (
        ("source_device_bindings", "device_id", device_ids),
        ("unattended_plan_targets", "address_id", address_ids),
        ("unattended_plan_mesh_targets", "address_id", address_ids),
        ("unattended_plan_ac_targets", "address_id", address_ids),
        ("unattended_plan_switch_targets", "address_id", address_ids),
        (DEDICATED_PLAN_TABLE, "address_id", address_ids),
        (DEDICATED_PLAN_TABLE, "ac_address_id", address_ids),
        (MR_RADIO_PLAN_TABLE, "address_id", address_ids),
        ("vehicle_device_address_assignments", "address_id", address_ids),
    ):
        if table != "source_device_bindings" and static.execute(
            "SELECT 1 FROM sqlite_schema WHERE name=?", (table,),
        ).fetchone() is None:
            continue
        placeholders = ",".join("?" for _ in ids)
        if static.execute(
            f"SELECT 1 FROM {table} WHERE {column} IN ({placeholders}) LIMIT 1", ids,
        ).fetchone() is not None:
            raise ValueError(_ADDRESS_CORRECTION_BLOCKED)
    _hold_no_collection_evidence(site, held)


def _hold_no_collection_evidence(site, held: ExitStack) -> None:
    """Hold rollback reader locks and prove all known evidence stores empty."""
    for store, proofs in _ADDRESS_CORRECTION_TABLES.items():
        location = site.directory / f"{store}.sqlite3"
        # WAL readers cannot block a concurrent writer's commit. Only
        # rollback-mode stores without journal sidecars are admissible.
        if any(os.path.lexists(location.with_name(location.name + suffix))
               for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError(_ADDRESS_CORRECTION_BLOCKED)
        db = held.enter_context(closing(site._open(store)))
        if db.execute("PRAGMA journal_mode").fetchone()[0].lower() not in {"delete", "truncate", "persist"}:
            raise ValueError(_ADDRESS_CORRECTION_BLOCKED)
        db.execute("BEGIN")
        schema = db.execute(
            "SELECT type,name FROM sqlite_schema WHERE type IN ('table','trigger','view')",
        ).fetchall()
        tables = {name for kind, name in schema if kind == "table"}
        if (
            any(kind != "table" for kind, _ in schema)
            or not (_ADDRESS_CORRECTION_REQUIRED[store] | {"site_meta"}) <= tables
            or not tables <= set(proofs) | {"site_meta"}
        ):
            raise ValueError(_ADDRESS_CORRECTION_BLOCKED)
        if store == "history" and "quick_ping_completion_evidence" in tables:
            try:
                _verify_exact_table(
                    db, "quick_ping_completion_evidence", _QUICK_PING_COMPLETION_EVIDENCE_DDL,
                    "Quick Ping completion evidence",
                )
            except ValueError as exc:
                raise ValueError(_ADDRESS_CORRECTION_BLOCKED) from exc
        if store == "tasks":
            from netconsole.repositories.v2_fit_ap_optical_runtime_origins import optical_runtime_origin_schema_ready
            from netconsole.repositories.v2_mr_runtime_dispatch_origins import _radio_cycle_schema, _resident_cycle_schema
            from netconsole.repositories.v2_switch_runtime_origins import switch_runtime_origin_schema_ready

            try:
                _quick_ping_runtime_origin_schema_ready(db)
                _config_read_runtime_origin_schema_ready(db)
                _mr_runtime_dispatch_origin_schema_ready(db)
                _mr_channel_busy_dispatch_radio_schema_ready(db)
                _mr_radio_statistics_dispatch_radio_schema_ready(db)
                _radio_cycle_schema(db)
                _resident_cycle_schema(db)
                _ground_switch_dispatch_origin_schema_ready(db)
                _ground_switch_cycle_origin_schema_ready(db)
                _ground_switch_round_members_schema_ready(db)
                _ground_switch_ac_round_schema_ready(db)
                optical_runtime_origin_schema_ready(db)
                switch_runtime_origin_schema_ready(db)
            except ValueError as exc:
                raise ValueError(_ADDRESS_CORRECTION_BLOCKED) from exc
        for table, query in proofs.items():
            if table in tables and db.execute(query).fetchone() is not None:
                raise ValueError(_ADDRESS_CORRECTION_BLOCKED)
    _require_empty_address_evidence_layers(site.directory)


def _require_empty_address_evidence_layers(directory: Path) -> None:
    for name in _DATA_LAYERS:
        layer = directory / name
        if safe_path(layer) != layer or not layer.is_dir() or next(layer.iterdir(), None) is not None:
            raise ValueError(_ADDRESS_CORRECTION_BLOCKED)


_STATIC_EXPORT_LIMIT = MAX_SNAPSHOT_ROWS
_STATIC_EXPORT_BYTES = MAX_SNAPSHOT_BYTES


class StaticSnapshotCapacityError(ValueError):
    """The complete Static snapshot cannot fit within its wire limits."""


_STATIC_EXPORT_PROJECTIONS = (
    ("organizations", ("org_id", "parent_org_id", "kind", "name"), (0, 1)),
    ("devices", ("device_id", "name", "kind", "org_id", "retired"), (0, 3)),
    ("management_addresses", ("address_id", "device_id", "role", "address"), (0, 1)),
    ("ports", ("port_id", "device_id", "name"), (0, 1)),
    ("fit_ap_ac", ("fit_ap_id", "ac_id"), (0, 1)),
)
_FIT_AP_ASSIGNMENT_PERIOD_DDL = """CREATE TABLE fit_ap_assignment_periods (
    fit_ap_id INTEGER PRIMARY KEY REFERENCES fit_ap_ac(fit_ap_id),
    assignment_period INTEGER NOT NULL CHECK(assignment_period > 0)
) STRICT"""
_STATIC_FIT_AP_ASSIGNMENT_PROJECTION = (
    ("fit_ap_assignment_periods", ("fit_ap_id", "assignment_period"), (0, 1)),
)
_FIT_AP_SEGMENT_PERIOD_DDL = """CREATE TABLE fit_ap_segment_assignment_periods (
    period_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(period_id > 0),
    fit_ap_id INTEGER NOT NULL REFERENCES devices(device_id),
    segment_id INTEGER NOT NULL REFERENCES rail_segments(segment_id),
    effective_from TEXT NOT NULL CHECK(length(effective_from)=24 AND substr(effective_from,24,1)='Z'),
    effective_until TEXT CHECK(effective_until IS NULL OR (length(effective_until)=24
        AND substr(effective_until,24,1)='Z' AND effective_until>effective_from)),
    UNIQUE(fit_ap_id,segment_id,effective_from)
) STRICT"""
_STATIC_FIT_AP_SEGMENT_PERIOD_PROJECTION = (
    ("fit_ap_segment_assignment_periods", ("period_id", "fit_ap_id", "segment_id", "effective_from", "effective_until"), (0, 1, 2)),
)


def fit_ap_segment_period_schema_present(db: sqlite3.Connection) -> bool:
    table = "fit_ap_segment_assignment_periods"
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (table,)).fetchone() is None:
        return False
    _verify_exact_table(db, table, _FIT_AP_SEGMENT_PERIOD_DDL, "Static FIT-AP segment periods")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (table,)).fetchone():
        raise ValueError("Static FIT-AP segment period schema contains unexpected indexes")
    return True


def _fit_ap_assignment_schema_present(db: sqlite3.Connection) -> bool:
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='fit_ap_assignment_periods'").fetchone() is None:
        return False
    _verify_exact_table(db, "fit_ap_assignment_periods", _FIT_AP_ASSIGNMENT_PERIOD_DDL, "Static FIT-AP assignment")
    return True


def read_fit_ap_assignment_periods(db: sqlite3.Connection, fit_ap_ids: tuple[int, ...]) -> dict[int, int]:
    """Read explicit replacement periods in the caller's Static snapshot."""
    if not fit_ap_ids or not _fit_ap_assignment_schema_present(db):
        return {}
    placeholders = ",".join("?" for _ in fit_ap_ids)
    return {ap_id: require_id(period) for ap_id, period in db.execute(
        f"SELECT fit_ap_id,assignment_period FROM fit_ap_assignment_periods WHERE fit_ap_id IN ({placeholders})",
        fit_ap_ids,
    )}

_STATIC_RAIL_PROJECTIONS = (
    ("rail_segments", ("segment_id", "from_org_id", "to_org_id", "direction"), (0, 1, 2)),
    ("fit_ap_segments", ("fit_ap_id", "segment_id"), (0, 1)),
)

_STATIC_SITE_PROJECTIONS = (
    ("site_profile", ("site_id", "display_name", "line_org_id"), (0, 2)),
    ("vehicles", ("vehicle_id", "fleet_code", "home_org_id"), (0, 2)),
)

_STATIC_COLLECTION_PROJECTIONS = (
    ("syslog_settings", ("site_id", "bind_address", "port", "tcp_enabled", "udp_enabled"), (0,)),
)

_UNCHANGED_ADDRESS = object()


class DeviceEditConflict(ValueError):
    """The editable device snapshot changed after the caller read it."""


@dataclass
class VehicleMrRetirementConflict(ValueError):
    assignment_id: int
    vehicle_id: int
    fleet_code: str
    device_id: int
    device_name: str
    address_id: int
    address: str
    role: str
    effective_from: str
    effective_until: str | None

    def __str__(self) -> str:
        return f"vehicle {self.fleet_code} MR assignment {self.assignment_id} must end before retirement"


def require_vehicle_mr_periods_ended(db: sqlite3.Connection, device_ids: tuple[int, ...]) -> None:
    """Check within the Static write transaction before changing retirement state."""
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='vehicle_device_address_assignments'").fetchone() is None:
        return
    _verify_vehicle_assignment_schema(db)
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    placeholders = ",".join("?" for _ in device_ids)
    row = db.execute(f"""
        SELECT a.assignment_id, a.vehicle_id, v.fleet_code, a.device_id, d.name, a.address_id, m.address,
               a.role, a.effective_from, a.effective_until
        FROM vehicle_device_address_assignments a
        JOIN devices d ON d.device_id = a.device_id AND d.retired = 0
        JOIN vehicles v ON v.vehicle_id = a.vehicle_id
        JOIN management_addresses m ON m.address_id = a.address_id AND m.device_id = a.device_id
        WHERE a.device_id IN ({placeholders}) AND (a.effective_until IS NULL OR a.effective_until > ?)
        ORDER BY a.device_id, a.effective_from, a.assignment_id
        LIMIT 1
        """, (*device_ids, now)).fetchone()
    if row is not None:
        raise VehicleMrRetirementConflict(*row)


class OrganizationParentConflict(ValueError):
    """The selected parent changed before the child could be registered."""


def _scoped(root: Path) -> Path:
    approved = safe_path(test_data_root_base() / "_runs")
    if (
        runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
        or not root.is_absolute() or safe_path(root) != root or not root.is_relative_to(approved)
        or len(root.relative_to(approved).parts) < 2 or not root.is_dir()
    ):
        raise ValueError("fresh V2 foundation requires an existing isolated TEST run")
    return root


def _name(name: str) -> str:
    if type(name) is not str or not 1 <= len(name.strip()) <= 255 or "\0" in name:
        raise ValueError("invalid resource name")
    return name.strip()


def _management_address(value: str | None) -> str | None:
    if value is None or (type(value) is str and not value.strip()):
        return None
    if type(value) is not str or "%" in value:
        raise ValueError("expected a concrete IP address")
    try:
        return str(ip_address(value.strip()))
    except ValueError as exc:
        raise ValueError("expected a concrete IP address") from exc


def _validate_managed_device_addresses(primary_address, backup_address):
    if primary_address is None:
        raise ValueError("ordinary device creation requires a primary management address")
    for address in (primary_address,backup_address):
        if address is not None:
            ip=ip_address(address)
            if ip.is_unspecified or ip.is_multicast or address=="255.255.255.255":
                raise ValueError("ordinary device creation requires usable management addresses")


def _installation_identity_role_filter(alias: str) -> str:
    # PRIMARY remains registered through address cutovers. BACKUP is an
    # installation identity only for devices without a registered PRIMARY.
    return (f"({alias}.role='PRIMARY' OR ({alias}.role='BACKUP' AND NOT EXISTS ("
            "SELECT 1 FROM management_addresses primary_endpoint "
            f"WHERE primary_endpoint.device_id={alias}.device_id AND primary_endpoint.role='PRIMARY')))")


def _validate_managed_device_target(connection,name,kind,org_id,primary_address,backup_address):
    _validate_managed_device_addresses(primary_address, backup_address)
    if connection.execute("""SELECT 1 FROM devices d JOIN management_addresses a USING(device_id)
        WHERE d.name=? AND d.kind=? AND d.org_id IS ? AND a.role='PRIMARY' AND a.address=? LIMIT 1""",
        (name,kind,org_id,primary_address)).fetchone():
        raise ValueError("ordinary device identity already exists; reconcile before new allocation")


def _insert_device_with_addresses(connection, name, kind, org_id, primary_address, backup_address):
    device_id = require_id(connection.execute(
        "INSERT INTO devices(name,kind,org_id) VALUES (?, ?, ?)", (name, kind, org_id),
    ).lastrowid)
    for role, address in (("PRIMARY", primary_address), ("BACKUP", backup_address)):
        if address is not None:
            connection.execute(
                "INSERT INTO management_addresses(device_id,role,address) VALUES (?, ?, ?)",
                (device_id, role, address),
            )
    return device_id


@dataclass(frozen=True, slots=True)
class IntegerSite:
    root: Path
    site_id: int

    @property
    def directory(self) -> Path:
        return _scoped(self.root) / str(require_id(self.site_id))

    def _open(self, store: str, *, writable: bool = False) -> sqlite3.Connection:
        folder = self.directory
        path = folder / f"{store}.sqlite3"
        ready = folder / "ready"
        if (
            store not in _STORES or safe_path(ready) != ready or not ready.is_file()
            or safe_path(path) != path or not path.is_file()
        ):
            raise ValueError("V2 site is not initialized")
        connection = sqlite3.connect(f"{path.as_uri()}?mode={'rw' if writable else 'ro'}", uri=True)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            if connection.execute("SELECT site_id, domain, version FROM site_meta").fetchall() != [
                (self.site_id, store, _SCHEMA_VERSION)
            ]:
                raise ValueError("V2 site domain or schema mismatch")
            return connection
        except BaseException:
            connection.close()
            raise

    def verify_ready(self) -> None:
        """Verify all domain identities without reopening them for write."""
        for domain in _STORES:
            self._open(domain).close()

    def _export_complete_static_snapshot(self, *, connection: sqlite3.Connection | None = None) -> bytes:
        """Read the exact Catalog snapshot, also from a caller's pending Static transaction."""
        with (closing(self._open("static")) if connection is None else nullcontext(connection)) as db:
            if connection is None:
                db.execute("BEGIN")
            elif not db.in_transaction:
                raise ValueError("complete Static snapshot requires an active transaction")
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            return self.export_static_snapshot(
                include_rail={"rail_segments", "fit_ap_segments"} <= names,
                include_site_profile={"site_profile", "vehicles"} <= names,
                include_collection_config="syslog_settings" in names,
                include_device_metadata="device_metadata" in names,
                include_organization_retirement="organization_retirements" in names,
                include_unattended_plan="unattended_plan_options" in names,
                include_unattended_mesh_plan="unattended_plan_mesh_targets" in names,
                include_device_engineering="device_engineering_attributes" in names,
                include_vehicle_assignments="vehicle_device_address_assignments" in names,
                _connection=db,
            )

    def export_static_snapshot(
        self, *, include_rail: bool = False, include_site_profile: bool = False, include_collection_config: bool = False,
        include_device_metadata: bool = False, include_organization_retirement: bool = False,
        include_unattended_plan: bool | None = None,
        include_unattended_mesh_plan: bool | None = None,
        include_device_engineering: bool | None = None,
        include_device_engineering_reason: bool | None = None,
        include_vehicle_assignments: bool | None = None,
        _connection: sqlite3.Connection | None = None,
    ) -> bytes:
        """Export a single Static transaction; include_rail selects the versioned rail extension.

        Source bindings/receipts and all other domains are deliberately excluded.
        The original five-table endpoint remains unchanged. The rail extension
        preserves explicit station and FIT-AP associations without inference.
        """
        if any(type(flag) is not bool for flag in (include_rail, include_site_profile, include_collection_config, include_device_metadata, include_organization_retirement)):
            raise ValueError("snapshot feature flags must be booleans")
        if (include_device_engineering is not None and type(include_device_engineering) is not bool
                or include_vehicle_assignments is not None and type(include_vehicle_assignments) is not bool
                or include_unattended_plan is not None and type(include_unattended_plan) is not bool
                or include_unattended_mesh_plan is not None and type(include_unattended_mesh_plan) is not bool
                or include_device_engineering_reason is not None and type(include_device_engineering_reason) is not bool):
            raise ValueError("snapshot extension flags must be booleans or omitted")
        # Writer approval digests bind canonical bytes, not an in-memory
        # record graph.  Emit exact sorted-key JSON in bounded row chunks,
        # retaining the one Static read transaction and all size/ID checks.
        output = BytesIO()
        remaining = _STATIC_EXPORT_LIMIT
        profile_ids = []
        settings_ids = []

        def append(data: bytes) -> None:
            if output.tell() + len(data) > _STATIC_EXPORT_BYTES:
                raise StaticSnapshotCapacityError("Static snapshot exceeds its byte limit")
            output.write(data)

        def canonical(value: object) -> bytes:
            return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()

        with (closing(self._open("static")) if _connection is None else nullcontext(_connection)) as db:
            if _connection is None:
                db.execute("BEGIN")
            if include_device_engineering is None:
                include_device_engineering = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_attributes'").fetchone() is not None
            if include_device_engineering_reason is None:
                include_device_engineering_reason = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_reasons'").fetchone() is not None
            if include_vehicle_assignments is None:
                include_vehicle_assignments = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'").fetchone() is not None
            if include_unattended_plan is None:
                include_unattended_plan = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_options'").fetchone() is not None
            if include_unattended_mesh_plan is None:
                include_unattended_mesh_plan=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone() is not None
            include_device_metadata = include_device_metadata or include_organization_retirement
            include_collection_config = include_collection_config or include_device_metadata or include_unattended_plan
            include_site_profile = include_site_profile or include_collection_config
            include_rail = include_rail or include_site_profile
            mesh_plan_present=include_unattended_mesh_plan
            if include_unattended_plan:
                if mesh_plan_present and not include_unattended_plan:raise ValueError("MR Mesh plan requires the unattended plan extension")
            schema = 11 if include_device_engineering_reason else 10 if mesh_plan_present else 9 if include_vehicle_assignments else 8 if include_device_engineering else 7 if include_unattended_plan else 6 if include_organization_retirement else 5 if include_device_metadata else (4 if include_collection_config else (3 if include_site_profile else (2 if include_rail else 1)))
            projections = _STATIC_EXPORT_PROJECTIONS + (_STATIC_RAIL_PROJECTIONS if include_rail else ())
            if include_site_profile:
                projections += _STATIC_SITE_PROJECTIONS
            if include_collection_config:
                projections += _STATIC_COLLECTION_PROJECTIONS
            if include_device_metadata:
                projections += _STATIC_METADATA_PROJECTIONS
            if include_organization_retirement:
                projections += _STATIC_ORG_RETIREMENT_PROJECTIONS
            if include_unattended_plan:
                projections += _STATIC_UNATTENDED_PLAN_PROJECTIONS
            if mesh_plan_present:projections += _STATIC_UNATTENDED_MESH_PROJECTION
            if include_device_engineering:
                projections += _STATIC_ENGINEERING_PROJECTIONS
            if include_device_engineering_reason:
                projections += _STATIC_ENGINEERING_REASON_PROJECTIONS
            if include_vehicle_assignments:
                projections += _STATIC_VEHICLE_ASSIGNMENT_PROJECTIONS
            if db.execute("SELECT site_id,domain,version FROM site_meta").fetchall() != [
                (self.site_id, "static", _SCHEMA_VERSION)
            ]:
                raise ValueError("Static snapshot site or schema mismatch")
            if include_rail and db.execute(
                "SELECT count(*) FROM sqlite_schema WHERE type='table' AND name IN ('rail_segments','fit_ap_segments')"
            ).fetchone() != (2,):
                raise ValueError("site does not have the rail snapshot schema")
            if include_site_profile and db.execute(
                "SELECT count(*) FROM sqlite_schema WHERE type='table' AND name IN ('site_profile','vehicles')"
            ).fetchone() != (2,):
                raise ValueError("site does not have the profile snapshot schema")
            if include_collection_config and db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='syslog_settings'"
            ).fetchone() != (1,):
                raise ValueError("site does not have the collection settings snapshot schema")
            metadata_present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_metadata'").fetchone() is not None
            if metadata_present != include_device_metadata:
                raise ValueError("Static device metadata extension requires exact schema-5 export scope")
            if metadata_present:
                _verify_exact_table(db,"device_metadata",_DEVICE_METADATA_DDL,"Static device metadata")
            retire_present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone() is not None
            if retire_present != include_organization_retirement:
                raise ValueError("Static organization retirement requires exact schema-6 export scope")
            if retire_present:
                _verify_org_retirement_schema(db)
            plan_present=_unattended_schema_present(db)
            if plan_present!=include_unattended_plan:
                raise ValueError("Static unattended plan requires exact schema-7 export scope")
            mesh_plan_actual=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone() is not None
            if mesh_plan_actual!=mesh_plan_present:raise ValueError("Static MR Mesh plan requires exact schema-10 export scope")
            if plan_present:
                _read_plan(db,self.site_id,present=True)
            engineering_present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_attributes'").fetchone() is not None
            if engineering_present != include_device_engineering:
                raise ValueError("Static engineering attributes require exact schema-8 export scope")
            if engineering_present:
                _verify_exact_table(db,"device_engineering_attributes",_DEVICE_ENGINEERING_DDL,"Static device engineering attributes")
            engineering_reason_present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_reasons'").fetchone() is not None
            if engineering_reason_present != include_device_engineering_reason:
                raise ValueError("Static engineering reasons require exact schema-11 export scope")
            if engineering_reason_present:
                _verify_exact_table(db,"device_engineering_reasons",_DEVICE_ENGINEERING_REASON_DDL,"Static device engineering reasons")
            assignments_present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'").fetchone() is not None
            if assignments_present != include_vehicle_assignments:
                raise ValueError("Static vehicle assignments require exact schema-9 export scope")
            if assignments_present:
                _verify_vehicle_assignment_schema(db)
            if replacement_schema_present(db):
                schema = 12
                projections += DEVICE_REPLACEMENT_PROJECTIONS
            if _ac_plan_schema_present(db):
                schema = AC_UNATTENDED_SNAPSHOT_SCHEMA
                projections += _STATIC_UNATTENDED_AC_PROJECTION
            if _fit_ap_assignment_schema_present(db):
                schema = FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA
                projections += _STATIC_FIT_AP_ASSIGNMENT_PROJECTION
            if _switch_plan_schema_present(db):
                schema = SWITCH_UNATTENDED_SNAPSHOT_SCHEMA
                projections += _STATIC_UNATTENDED_SWITCH_PROJECTION
            if include_rail and fit_ap_segment_period_schema_present(db):
                schema = FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA
                projections += _STATIC_FIT_AP_SEGMENT_PERIOD_PROJECTION
            if management_address_period_schema_present(db):
                schema = MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA
                projections += MANAGEMENT_ADDRESS_PERIOD_PROJECTIONS
            point_schema = fit_ap_point_metadata_schema(db)
            if point_schema:
                schema = point_schema
                projections += fit_ap_point_metadata_projections(point_schema)
            has_device_org_periods = device_organization_period_schema_present(db)
            if has_device_org_periods:
                projections += DEVICE_ORGANIZATION_PERIOD_PROJECTIONS
            has_vehicle_scope = vehicle_operating_scope_schema_present(db)
            if has_vehicle_scope:
                if not include_site_profile:
                    raise ValueError("vehicle operating scope requires the complete site profile")
                projections += VEHICLE_OPERATING_SCOPE_PROJECTIONS
            has_controller_history = fit_ap_controller_history_schema_present(db)
            if has_controller_history:
                projections += FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS
            has_mac_periods = fit_ap_mac_period_schema_present(db)
            if has_mac_periods:
                projections += FIT_AP_MAC_PERIOD_PROJECTIONS
            has_dedicated_plan = _dedicated_plan_schema_present(db)
            if has_dedicated_plan:
                projections += _STATIC_UNATTENDED_DEDICATED_PROJECTION
            has_plan_generation = _plan_generation_schema_present(db)
            if has_plan_generation:
                projections += _STATIC_UNATTENDED_GENERATION_PROJECTION
            has_radio_plan = _radio_plan_schema_present(db)
            if has_radio_plan:
                projections += _STATIC_UNATTENDED_RADIO_PROJECTION
            has_address_role_swaps = management_address_role_swap_schema_present(db)
            if has_address_role_swaps:
                projections += MANAGEMENT_ADDRESS_ROLE_SWAP_PROJECTIONS
            if (has_vehicle_scope or has_device_org_periods or has_controller_history or has_dedicated_plan
                    or has_mac_periods or has_plan_generation or has_address_role_swaps or has_radio_plan):
                append(b'{"base_schema":' + canonical(schema) + b',')
                schema = (MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA if has_radio_plan
                          else MANAGEMENT_ADDRESS_ROLE_SWAP_SNAPSHOT_SCHEMA if has_address_role_swaps
                          else PLAN_GENERATION_SNAPSHOT_SCHEMA if has_plan_generation
                          else FIT_AP_MAC_PERIOD_SNAPSHOT_SCHEMA if has_mac_periods
                          else DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA if has_dedicated_plan
                          else FIT_AP_CONTROLLER_HISTORY_SNAPSHOT_SCHEMA if has_controller_history
                          else DEVICE_ORGANIZATION_PERIOD_SNAPSHOT_SCHEMA if has_device_org_periods
                          else VEHICLE_OPERATING_SCOPE_SNAPSHOT_SCHEMA)
            else:
                append(b'{')
            append(b'"kind":"netconsole-v2-static-snapshot","records":{')
            for table_index, (table, columns, integer_ids) in enumerate(sorted(projections)):
                if table_index:
                    append(b",")
                append(canonical(table))
                append(b":[")
                order_by = ",".join(columns[:2]) if table in {"fit_ap_segments", "unattended_plan_targets",
                                                           DEDICATED_PLAN_TABLE, *VEHICLE_OPERATING_SCOPE_FIELDS} else columns[0]
                with closing(db.execute(
                    f"SELECT {','.join(columns)} FROM {table} ORDER BY {order_by} LIMIT ?", (remaining + 1,),
                )) as cursor:
                    emitted = False
                    while rows := cursor.fetchmany(256):
                        if len(rows) > remaining:
                            raise StaticSnapshotCapacityError("Static snapshot exceeds its total record limit")
                        remaining -= len(rows)
                        items = []
                        for row in rows:
                            payload = dict(zip(columns, row, strict=True))
                            for index in integer_ids:
                                if row[index] is not None and not (table in {"fit_ap_controller_transitions", "fit_ap_mac_periods"}
                                                                   and columns[index] == "assignment_period" and row[index] == 0):
                                    payload[columns[index]] = encode_id(row[index])
                            if table == "devices":
                                payload["retired"] = bool(payload["retired"])
                            if table == "syslog_settings":
                                for key in ("tcp_enabled", "udp_enabled"):
                                    payload[key] = bool(payload[key])
                                settings_ids.append(payload["site_id"])
                            if table == "unattended_plan_options":
                                payload["syslog_enabled"]=bool(payload["syslog_enabled"])
                            if table == "site_profile":
                                profile_ids.append(payload["site_id"])
                            items.append(payload)
                        if emitted:
                            append(b",")
                        # JSON list framing is fixed; concatenate only the
                        # independently canonicalized row payloads.
                        append(canonical(items)[1:-1])
                        emitted = True
                append(b"]")
        if include_site_profile and profile_ids != [encode_id(self.site_id)]:
            raise ValueError("site profile has not been initialized")
        if include_collection_config and settings_ids != [encode_id(self.site_id)]:
            raise ValueError("Syslog settings have not been initialized")
        append(b'},"schema":')
        append(canonical(schema))
        append(b',"site_id":')
        append(canonical(encode_id(self.site_id)))
        append(b"}")
        return output.getvalue()

    def set_syslog_settings(
        self, *, bind_address: str = "0.0.0.0", port: int = 514,
        tcp_enabled: bool = True, udp_enabled: bool = True,
    ) -> None:
        """Save startup configuration only; never starts or rebinds a listener."""
        settings = validate_syslog_snapshot_settings({
            "site_id": encode_id(self.site_id), "bind_address": bind_address, "port": port,
            "tcp_enabled": tcp_enabled, "udp_enabled": udp_enabled,
        })
        with closing(self._open("static", writable=True)) as db, db:
            db.execute(
                """INSERT INTO syslog_settings VALUES (:site_id,:bind_address,:port,:tcp_enabled,:udp_enabled)
                   ON CONFLICT(site_id) DO UPDATE SET bind_address=excluded.bind_address, port=excluded.port,
                   tcp_enabled=excluded.tcp_enabled, udp_enabled=excluded.udp_enabled""", settings,
            )

    def read_syslog_settings(self) -> dict[str, object] | None:
        """Read the saved site setting. Runtime admission remains separate."""
        with closing(self._open("static")) as db:
            row = db.execute(
                "SELECT bind_address,port,tcp_enabled,udp_enabled FROM syslog_settings WHERE site_id=?",
                (self.site_id,),
            ).fetchone()
        if row is None:
            return None
        return validate_syslog_snapshot_settings({
            "site_id": encode_id(self.site_id), "bind_address": row[0], "port": row[1],
            "tcp_enabled": bool(row[2]), "udp_enabled": bool(row[3]),
        })

    def rename_site_profile(self, name: str, *, expected_name: str) -> str:
        """Change the selected site's display label, not its integer identity."""
        if type(name) is not str or name!=_name(name) or any(ord(c)<32 or ord(c)==127 for c in name) or type(expected_name) is not str:
            raise ValueError("valid confirmed site display name required")
        with closing(self._open("static",writable=True)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            prior=db.execute("SELECT display_name,line_org_id FROM site_profile WHERE site_id=?",(self.site_id,)).fetchone()
            if prior is None or prior[0]!=expected_name:
                raise ValueError("site name changed; refresh before editing")
            if name!=expected_name:
                if db.execute("UPDATE site_profile SET display_name=? WHERE site_id=? AND display_name=?",
                              (name,self.site_id,expected_name)).rowcount!=1:
                    raise ValueError("site name changed before commit")
            return name

    def register_site_profile(self, display_name: str, line_org_id: int) -> None:
        line_org_id = require_id(line_org_id)
        with closing(self._open("static", writable=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT kind FROM organizations WHERE org_id=?", (line_org_id,)).fetchone() != ("line",):
                raise ValueError("site profile must identify a line organization")
            if db.execute("SELECT 1 FROM site_profile LIMIT 1").fetchone() is not None:
                raise ValueError("site profile already exists")
            db.execute("INSERT INTO site_profile VALUES (?, ?, ?)", (self.site_id, _name(display_name), line_org_id))

    def register_vehicle(
        self, fleet_code: str, *, home_org_id: int | None = None, _connection: sqlite3.Connection | None = None,
    ) -> int:
        code = _name(fleet_code)
        if len(code) > 80:
            raise ValueError("vehicle fleet code is too long")
        with ExitStack() as stack:
            if _connection is None:
                db = stack.enter_context(closing(self._open("static", writable=True)))
                stack.enter_context(db)
                db.execute("BEGIN IMMEDIATE")
            elif _connection.in_transaction:
                db = _connection
            else:
                raise ValueError("vehicle registration requires an active Static transaction")
            if home_org_id is not None and db.execute(
                "SELECT kind FROM organizations WHERE org_id=?", (require_id(home_org_id),),
            ).fetchone() not in (("depot",), ("parking_yard",)):
                raise ValueError("vehicle home must be a depot or a parking yard")
            return require_id(db.execute(
                "INSERT INTO vehicles(fleet_code,home_org_id) VALUES (?, ?)", (code, home_org_id),
            ).lastrowid)

    def register_rail_segment(self, start_org_id: int, end_org_id: int, direction: str) -> int:
        start, end = require_id(start_org_id), require_id(end_org_id)
        direction = _name(direction)
        if start == end or len(direction) > 32:
            raise ValueError("rail segment requires distinct stations and an explicit direction")
        with closing(self._open("static", writable=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            stations = db.execute(
                "SELECT count(*) FROM organizations WHERE org_id IN (?, ?) AND kind='station'", (start, end),
            ).fetchone()
            if stations != (2,):
                raise ValueError("rail segment requires two distinct station endpoints")
            return require_id(db.execute(
                "INSERT INTO rail_segments(from_org_id,to_org_id,direction) VALUES (?,?,?)",
                (start, end, direction),
            ).lastrowid)

    def assign_fit_ap_segment(self, fit_ap_id: int, segment_id: int) -> None:
        segment_id = require_id(segment_id)
        with closing(self._open("static", writable=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._require_current_device(db, fit_ap_id) != "fit_ap":
                raise ValueError("only FIT-AP devices can be assigned to a rail segment")
            db.execute("INSERT INTO fit_ap_segments VALUES (?, ?)", (fit_ap_id, segment_id))

    def register_managed_organization(
        self, name: str, kind: str, parent_id: int, *, expected_parent: tuple[str, str, int | None] | None = None,
    ) -> int:
        """Allocate a new ordinary organization under an exact existing parent."""
        if type(kind) is not str or kind not in {"station","depot","parking_yard","other"}:
            raise ValueError("ordinary organization creation requires an explicit business node kind")
        return self.register_organization(name, kind, require_id(parent_id), _ordinary_create=True, expected_parent=expected_parent)

    def register_organization(
        self, name: str, kind: str, parent_id: int | None = None, *, _ordinary_create=False,
        expected_parent: tuple[str, str, int | None] | None = None,
    ) -> int:
        name = _name(name)
        if kind not in {"line", "station", "depot", "parking_yard", "other"}:
            raise ValueError("invalid V2 organization kind")
        if parent_id is not None:
            require_id(parent_id)
        elif expected_parent is not None:
            raise ValueError("expected organization metadata requires a parent identity")
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if parent_id is not None:
                parent = connection.execute(
                    "SELECT name,kind,parent_org_id FROM organizations WHERE org_id = ?", (parent_id,),
                ).fetchone()
                if expected_parent is not None:
                    has_retirements = connection.execute(
                        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'",
                    ).fetchone()
                    retired = has_retirements and connection.execute(
                        "SELECT 1 FROM organization_retirements WHERE org_id=?", (parent_id,),
                    ).fetchone()
                    if parent != expected_parent or retired:
                        raise OrganizationParentConflict("organization parent changed; refresh before creating")
                elif parent is None:
                    raise ValueError("organization parent does not exist")
            existing = connection.execute(
                """SELECT org_id FROM organizations
                   WHERE name = ? AND kind = ?
                     AND ((parent_org_id = ?) OR (parent_org_id IS NULL AND ? IS NULL))""",
                (name, kind, parent_id, parent_id),
            ).fetchone()
            if existing is not None:
                if connection.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone() and connection.execute("SELECT 1 FROM organization_retirements WHERE org_id=?",(existing[0],)).fetchone():
                    raise ValueError("retired organization identity cannot be reused")
                if _ordinary_create:
                    raise ValueError("duplicate organization under selected parent")
                return require_id(existing[0])
            org_id = require_id(connection.execute(
                "INSERT INTO organizations(name,kind,parent_org_id) VALUES (?, ?, ?)", (name, kind, parent_id),
            ).lastrowid)
            if _ordinary_create and isinstance(self, PersistentIntegerSite):
                self._export_complete_static_snapshot(connection=connection)
            return org_id

    def update_organization(self, org_id: int, name: str, parent_id: int | None = None, *,
                            expected_name: str | None = None, expected_kind: str | None = None,
                            expected_parent_id: int | None = None,
                            allow_organization_period_schema: bool | None = None) -> int:
        """Rename or move one organization without changing its stable identity."""
        org_id = require_id(org_id)
        name = _name(name)
        parent_id = None if parent_id is None else require_id(parent_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT name,kind,parent_org_id FROM organizations WHERE org_id = ?", (org_id,),
            ).fetchone()
            if row is None:
                raise ValueError("V2 organization does not exist")
            if expected_name is not None or expected_kind is not None:
                if (type(expected_name) is not str or type(expected_kind) is not str
                        or expected_parent_id != row[2] or (expected_name, expected_kind) != row[:2]):
                    raise ValueError("organization metadata changed; refresh before editing")
            if row[1] == "line" and parent_id is not None:
                raise ValueError("line organization must remain a root")
            if parent_id == org_id:
                raise ValueError("organization cannot be its own parent")
            seen = {org_id}
            current = parent_id
            while current is not None:
                if current in seen:
                    raise ValueError("organization parent cycle")
                seen.add(current)
                parent = connection.execute(
                    "SELECT parent_org_id FROM organizations WHERE org_id = ?", (current,),
                ).fetchone()
                if parent is None:
                    raise ValueError("organization parent does not exist")
                current = parent[0]
            duplicate = connection.execute(
                """SELECT 1 FROM organizations
                   WHERE org_id <> ? AND name = ? AND kind = ?
                     AND ((parent_org_id = ?) OR (parent_org_id IS NULL AND ? IS NULL))""",
                (org_id, name, row[1], parent_id, parent_id),
            ).fetchone()
            if duplicate is not None:
                raise ValueError("duplicate organization under the same parent")
            connection.execute(
                "UPDATE organizations SET name = ?, parent_org_id = ? WHERE org_id = ?",
                (name, parent_id, org_id),
            )
            if parent_id != row[2]:
                record_device_organization_periods(self, connection, subtree_id=org_id,
                                                   allow_schema=allow_organization_period_schema)
        return org_id

    def rename_organization(
        self, org_id: int, name: str, *, expected_name: str,
        expected_kind: str, expected_parent_id: int | None,
    ) -> int:
        """Rename exactly one witnessed same-site node; never move or rekey it.

        The enclosing persistent writer supplies native guard and generation
        publication. This transaction still verifies the selected node's exact
        metadata before any business mutation, not only at client preview.
        """
        org_id = require_id(org_id)
        name = _name(name)
        if expected_name != _name(expected_name) or type(expected_kind) is not str or expected_kind not in {
            "line", "station", "depot", "parking_yard", "other",
        }:
            raise ValueError("invalid expected organization metadata")
        if expected_parent_id is not None:
            expected_parent_id = require_id(expected_parent_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT name,kind,parent_org_id FROM organizations WHERE org_id=?", (org_id,),
            ).fetchone()
            if connection.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone() and connection.execute("SELECT 1 FROM organization_retirements WHERE org_id=?",(org_id,)).fetchone():
                raise ValueError("retired organization cannot be renamed")
            if row != (expected_name, expected_kind, expected_parent_id):
                raise ValueError("organization metadata changed; refresh before rename")
            if name == expected_name:
                return org_id
            duplicate = connection.execute(
                """SELECT 1 FROM organizations WHERE org_id<>? AND name=? AND kind=?
                   AND (parent_org_id=? OR (parent_org_id IS NULL AND ? IS NULL))""",
                (org_id, name, expected_kind, expected_parent_id, expected_parent_id),
            ).fetchone()
            if duplicate is not None:
                raise ValueError("duplicate organization under the same parent")
            connection.execute("UPDATE organizations SET name=? WHERE org_id=?", (name, org_id))
            if isinstance(self, PersistentIntegerSite):
                self._export_complete_static_snapshot(connection=connection)
        return org_id

    def retire_unused_organization(
        self, org_id: int, *, expected_name: str, expected_kind: str, expected_parent_id: int,
    ) -> int:
        """Retain a provably unused organization identity, preventing future references."""
        org_id, expected_parent_id = require_id(org_id), require_id(expected_parent_id)
        if expected_name != _name(expected_name) or expected_kind not in {"station", "depot", "parking_yard", "other"}:
            raise ValueError("invalid organization removal expectation")
        with ExitStack() as held, closing(self._open("static", writable=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT name,kind,parent_org_id FROM organizations WHERE org_id=?", (org_id,)).fetchone()
            if row != (expected_name, expected_kind, expected_parent_id):
                raise ValueError("organization metadata changed; refresh before removal")
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone():
                _verify_org_retirement_schema(db)
                if db.execute("SELECT 1 FROM organization_retirements WHERE org_id=?",(org_id,)).fetchone():
                    raise ValueError("organization is already retired")
            for query, params in (
                ("SELECT 1 FROM organizations WHERE parent_org_id=? LIMIT 1", (org_id,)),
                ("SELECT 1 FROM devices WHERE org_id=? LIMIT 1", (org_id,)),
                ("SELECT 1 FROM rail_segments WHERE from_org_id=? OR to_org_id=? LIMIT 1", (org_id, org_id)),
                ("SELECT 1 FROM site_profile WHERE line_org_id=? LIMIT 1", (org_id,)),
                ("SELECT 1 FROM vehicles WHERE home_org_id=? LIMIT 1", (org_id,)),
            ):
                if db.execute(query, params).fetchone() is not None:
                    raise ValueError("organization is referenced and must be retained")
            if (fit_ap_point_metadata_schema(db) >= FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA
                    and db.execute("SELECT 1 FROM fit_ap_point_metadata WHERE station_org_id=? LIMIT 1", (org_id,)).fetchone() is not None):
                raise ValueError("organization is referenced by a FIT-AP station override")
            if vehicle_operating_scope_schema_present(db) and db.execute(
                "SELECT 1 FROM vehicle_operating_stations WHERE station_org_id=? LIMIT 1", (org_id,),
            ).fetchone() is not None:
                raise ValueError("organization is referenced by a vehicle operating scope")
            try:
                self._hold_no_collection_evidence(held)
            except ValueError as exc:
                raise ValueError("organization removal requires a site without prior collection evidence") from exc
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_metadata'").fetchone() is None:
                db.execute(_DEVICE_METADATA_DDL)
            _verify_exact_table(db,"device_metadata",_DEVICE_METADATA_DDL,"Static device metadata")
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone() is None:
                _create_org_retirement_schema(db)
            from time import time_ns
            db.execute("INSERT INTO organization_retirements VALUES(?,?)",(org_id,require_id(time_ns())))
        return org_id

    def register_device(self, name: str, *, kind: str = "other", org_id: int | None = None) -> int:
        if org_id is not None:
            require_id(org_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            return require_id(connection.execute(
                "INSERT INTO devices(name,kind,org_id) VALUES (?, ?, ?)", (_name(name), kind, org_id),
            ).lastrowid)

    def _hold_no_collection_evidence(self, held: ExitStack) -> None:
        _hold_no_collection_evidence(self, held)

    def create_managed_device(
        self, name: str, *, kind: str, org_id: int | None,
        primary_address: str, backup_address: str | None = None,
        allow_organization_period_schema: bool | None = None,
    ) -> int:
        """Ordinary product enrollment; allocate IDs, never infer or reuse one.

        A literal IP is not a globally unique device key: distinct devices
        and PRIMARY/BACKUP roles may deliberately share it. An identical
        operator-visible name/kind/organization/primary target, including
        retired identities, needs explicit business reconciliation instead of
        allocating a duplicate or reviving the original.
        """
        return self.save_device(
            name, kind=kind, org_id=org_id, primary_address=primary_address,
            backup_address=backup_address, _ordinary_create=True,
            allow_organization_period_schema=allow_organization_period_schema,
        )

    def save_device(
        self,
        name: str,
        *,
        kind: str = "other",
        org_id: int | None = None,
        primary_address: str | None | object = _UNCHANGED_ADDRESS,
        backup_address: str | None | object = _UNCHANGED_ADDRESS,
        device_id: int | None = None,
        expected_metadata: tuple[str, str, int | None] | None = None,
        expected_addresses: tuple[str | None, str | None] | None = None,
        _ordinary_create: bool = False,
        allow_organization_period_schema: bool | None = None,
    ) -> int:
        """Create a device or safely edit metadata without changing address identity."""
        name = _name(name)
        if type(kind) is not str or kind not in {"switch", "ac", "fit_ap", "mr", "other"}:
            raise ValueError("invalid V2 device kind")
        if org_id is not None:
            org_id = require_id(org_id)
        if device_id is not None:
            device_id = require_id(device_id)
        if _ordinary_create and device_id is not None:
            raise ValueError("ordinary device creation cannot select an existing integer identity")
        with closing(self._open("static", writable=True)) as connection, ExitStack() as evidence, connection:
            connection.execute("BEGIN IMMEDIATE")
            if org_id is not None and connection.execute(
                "SELECT 1 FROM organizations WHERE org_id = ?", (org_id,),
            ).fetchone() is None:
                raise ValueError("device organization does not exist in this site")
            if device_id is None:
                primary_address = _management_address(None if primary_address is _UNCHANGED_ADDRESS else primary_address)
                backup_address = _management_address(None if backup_address is _UNCHANGED_ADDRESS else backup_address)
                if _ordinary_create:
                    _validate_managed_device_target(connection,name,kind,org_id,primary_address,backup_address)
                new_id = _insert_device_with_addresses(connection, name, kind, org_id, primary_address, backup_address)
                checked_snapshot = record_device_organization_periods(
                    self, connection, device_ids=(new_id,), allow_schema=allow_organization_period_schema,
                )
                if _ordinary_create and isinstance(self, PersistentIntegerSite) and not checked_snapshot:
                    self._export_complete_static_snapshot(connection=connection)
                return new_id
            else:
                row = connection.execute(
                    "SELECT retired, kind, name, org_id FROM devices WHERE device_id = ?", (device_id,),
                ).fetchone()
                if row is None:
                    raise ValueError("V2 device does not exist")
                if row[0]:
                    raise ValueError("retired V2 device cannot be edited")
                if expected_metadata is not None:
                    actual_metadata = connection.execute(
                        "SELECT name, kind, org_id FROM devices WHERE device_id = ?", (device_id,),
                    ).fetchone()
                    if actual_metadata is None or tuple(actual_metadata) != expected_metadata:
                        raise DeviceEditConflict("device metadata changed; refresh before editing")
                if kind != row[1] and connection.execute(
                    "SELECT 1 FROM fit_ap_ac WHERE fit_ap_id = ? OR ac_id = ? LIMIT 1",
                    (device_id, device_id),
                ).fetchone() is not None:
                    raise ValueError("device kind cannot change while an AC/FIT-AP relationship exists")
                if (primary_address is _UNCHANGED_ADDRESS) != (backup_address is _UNCHANGED_ADDRESS):
                    raise ValueError("both management addresses must be supplied together")
                active = active_management_address_filter(connection)
                if primary_address is not _UNCHANGED_ADDRESS:
                    requested_addresses = {
                        role: _management_address(address)
                        for role, address in (("PRIMARY", primary_address), ("BACKUP", backup_address))
                    }
                    current_addresses = connection.execute(
                        f"SELECT address_id, role, address FROM management_addresses a WHERE device_id=?{active}",
                        (device_id,),
                    ).fetchall()
                    if expected_addresses is not None:
                        actual_by_role = {role: None for role in ("PRIMARY", "BACKUP")}
                        for _, role, address in current_addresses:
                            if role in actual_by_role:
                                if actual_by_role[role] is not None:
                                    raise DeviceEditConflict("management address roles changed; refresh before editing")
                                actual_by_role[role] = address
                        expected_by_role = tuple(
                            _management_address(address)
                            for address in expected_addresses
                        )
                        if (actual_by_role["PRIMARY"], actual_by_role["BACKUP"]) != expected_by_role:
                            raise DeviceEditConflict("management addresses changed; refresh before editing")
                    by_role = {role: [] for role in requested_addresses}
                    for address_id, role, address in current_addresses:
                        if role in by_role:
                            by_role[role].append((address_id, address))
                    if any(
                        len(rows) > 1 or bool(rows) != (requested_addresses[role] is not None)
                        for role, rows in by_role.items()
                    ):
                        raise ValueError("management address roles cannot be added, removed, or ambiguous")
                    corrections = [
                        (by_role[role][0][0], requested)
                        for role, requested in requested_addresses.items()
                        if by_role[role] and by_role[role][0][1] != requested
                    ]
                    if corrections:
                        _require_unused_address_correction(
                            self, connection, tuple((device_id, address_id) for address_id, _ in corrections), evidence,
                        )
                        for address_id, requested in corrections:
                            connection.execute(
                                "UPDATE management_addresses SET address = ? WHERE address_id = ?",
                                (requested, address_id),
                            )
                        # Reject any newly materialized evidence before Static
                        # commits, while the cross-store read locks remain held.
                        _require_empty_address_evidence_layers(self.directory)
                if (name, kind, org_id) != (row[2], row[1], row[3]) and connection.execute(
                    f"""SELECT 1 FROM management_addresses a
                       JOIN devices peer ON peer.device_id <> a.device_id
                       JOIN management_addresses peer_address ON peer_address.device_id = peer.device_id
                       WHERE a.device_id=?{active} AND {_installation_identity_role_filter('a')}
                         AND peer.name = ? AND peer.kind = ? AND peer.org_id IS ?
                         AND peer_address.role = a.role AND peer_address.address = a.address
                         AND {_installation_identity_role_filter('peer_address')}
                       LIMIT 1""", (device_id, name, kind, org_id),
                ).fetchone():
                    raise DeviceEditConflict("device identity already exists; reconcile before editing")
                connection.execute(
                    "UPDATE devices SET name = ?, kind = ?, org_id = ? WHERE device_id = ?",
                    (name, kind, org_id, device_id),
                )
                checked_snapshot = (kind, org_id) != (row[1], row[3]) and record_device_organization_periods(
                    self, connection, device_ids=(device_id,), allow_schema=allow_organization_period_schema,
                )
                if (allow_organization_period_schema is not None and isinstance(self, PersistentIntegerSite)
                        and not checked_snapshot):
                    self._export_complete_static_snapshot(connection=connection)
                return device_id

    def register_port(self, device_id: int, name: str) -> int:
        device_id = require_id(device_id)
        name = _name(name)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_current_device(connection, device_id)
            existing = connection.execute(
                "SELECT port_id FROM ports WHERE device_id=? AND name=?", (device_id, name),
            ).fetchone()
            if existing is not None:
                return require_id(existing[0])
            return require_id(connection.execute(
                "INSERT INTO ports(device_id,name) VALUES (?, ?)", (device_id, name),
            ).lastrowid)

    def register_management_address(self, device_id: int, role: str, address: str) -> int:
        device_id = require_id(device_id)
        if role not in {"PRIMARY", "BACKUP"}:
            raise ValueError("invalid management address role")
        if type(address) is not str or "%" in address:
            raise ValueError("expected a concrete IP address")
        canonical = str(ip_address(address))
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_current_device(connection, device_id)
            existing = connection.execute(
                "SELECT address_id FROM management_addresses WHERE device_id=? AND role=? AND address=?",
                (device_id, role, canonical),
            ).fetchone()
            if existing is not None:
                if management_address_is_closed(connection, existing[0]):
                    raise DeviceEditConflict("closed management address cannot be registered again")
                return require_id(existing[0])
            if management_address_period_schema_present(connection) and connection.execute(
                """SELECT 1 FROM management_address_periods p JOIN management_addresses a USING(address_id)
                   WHERE a.device_id=? AND a.role=? LIMIT 1""",
                (device_id, role),
            ).fetchone() is not None:
                raise DeviceEditConflict("management address role already has a recorded lifecycle")
            if management_address_role_swap_schema_present(connection) and connection.execute(
                "SELECT 1 FROM management_address_role_swaps WHERE device_id=? LIMIT 1", (device_id,),
            ).fetchone() is not None:
                raise DeviceEditConflict("management address role already has a recorded lifecycle")
            return require_id(connection.execute(
                "INSERT INTO management_addresses(device_id,role,address) VALUES (?, ?, ?)", (device_id, role, canonical),
            ).lastrowid)

    def enroll_fit_ap(self, fit_ap_id: int, ac_id: int) -> None:
        """Record an explicit engineering association, not inferred AP identity."""
        fit_ap_id, ac_id = require_id(fit_ap_id), require_id(ac_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if (
                self._require_current_device(connection, fit_ap_id) != "fit_ap"
                or self._require_current_device(connection, ac_id) != "ac"
            ):
                raise ValueError("FIT-AP association needs a FIT-AP and an AC")
            existing = connection.execute(
                "SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (fit_ap_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] == ac_id:
                    return
                raise ValueError("FIT-AP is already associated with a different AC")
            connection.execute("INSERT INTO fit_ap_ac(fit_ap_id,ac_id) VALUES (?, ?)", (fit_ap_id, ac_id))

    @staticmethod
    def _require_current_device(connection: sqlite3.Connection, device_id: int) -> str:
        row = connection.execute(
            "SELECT kind FROM devices WHERE device_id=? AND retired=0", (require_id(device_id),),
        ).fetchone()
        if row is None:
            raise ValueError("expected a current V2 device")
        return row[0]

    def add_managed_device_backup(self, device_id: int, name: str, *, kind: str,
                                  org_id: int | None, primary_address: str,
                                  backup_address: str) -> int:
        """Add precisely a missing backup under the same native writer."""
        return self.add_managed_device_address(device_id,name,kind=kind,org_id=org_id,
            primary_address=primary_address,backup_address=backup_address,expected_role="BACKUP")

    def add_managed_device_address(self, device_id: int, name: str, *, kind: str,
                                   org_id: int | None, primary_address: str | None,
                                   backup_address: str | None, expected_role: str | None = None,
                                   expected_metadata: tuple[str, str, int | None] | None = None,
                                   allow_organization_period_schema: bool | None = None) -> int:
        """Add one missing role; preserve every existing address ID and literal."""
        expected_roles = None if expected_role is None else frozenset({expected_role})
        return self.add_managed_device_addresses(
            device_id, name, kind=kind, org_id=org_id,
            primary_address=primary_address, backup_address=backup_address,
            expected_roles=expected_roles, expected_metadata=expected_metadata,
            allow_organization_period_schema=allow_organization_period_schema,
        )

    def add_managed_device_addresses(self, device_id: int, name: str, *, kind: str,
                                     org_id: int | None, primary_address: str | None,
                                     backup_address: str | None,
                                     expected_roles: frozenset[str] | None = None,
                                     expected_metadata: tuple[str, str, int | None] | None = None,
                                     allow_organization_period_schema: bool | None = None) -> int:
        """Add the exact missing management roles in one native transaction."""

        device_id = require_id(device_id)
        name = _name(name)
        primary, backup = _management_address(primary_address), _management_address(backup_address)
        if primary is None:
            raise ValueError("ordinary address enrollment requires a concrete primary address")
        if expected_roles is not None and (
            type(expected_roles) is not frozenset or not expected_roles <= {"PRIMARY", "BACKUP"}
        ):
            raise ValueError("ordinary address enrollment expected roles are invalid")
        if org_id is not None:
            org_id = require_id(org_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._require_current_device(connection, device_id) != kind:
                raise ValueError("ordinary device edits cannot change device type")
            current_metadata = connection.execute(
                "SELECT name,kind,org_id FROM devices WHERE device_id=?", (device_id,),
            ).fetchone()
            if expected_metadata is not None and current_metadata != expected_metadata:
                raise DeviceEditConflict("device metadata changed; refresh before editing")
            if org_id is not None and connection.execute(
                "SELECT 1 FROM organizations WHERE org_id=?", (org_id,),
            ).fetchone() is None:
                raise ValueError("device organization does not exist in this site")
            active = active_management_address_filter(connection)
            rows = connection.execute(
                f"SELECT role,address FROM management_addresses a WHERE device_id=?{active}", (device_id,),
            ).fetchall()
            requested = {role:address for role,address in (("PRIMARY",primary),("BACKUP",backup)) if address is not None}
            current = dict(rows)
            missing = requested.keys() - current.keys()
            if (len(current)!=len(rows) or any(requested.get(role)!=address for role,address in rows)
                    or (expected_roles is None and len(missing)!=1)
                    or (expected_roles is not None and missing != expected_roles)):
                raise ValueError("ordinary address enrollment requires exact missing roles and unchanged existing addresses")
            if ("PRIMARY" in missing or current_metadata != (name, kind, org_id)) and connection.execute(
                """SELECT 1 FROM devices peer JOIN management_addresses address USING(device_id)
                   WHERE peer.device_id <> ? AND peer.name = ? AND peer.kind = ? AND peer.org_id IS ?
                     AND address.role = 'PRIMARY' AND address.address = ? LIMIT 1""",
                (device_id, name, kind, org_id, primary),
            ).fetchone():
                raise DeviceEditConflict("device identity already exists; reconcile before editing")
            for role in sorted(missing):
                address=requested[role]
                ip=ip_address(address)
                if ip.is_unspecified or ip.is_multicast or address=="255.255.255.255":
                    raise ValueError("ordinary address enrollment requires a usable new address")
                connection.execute(
                    "INSERT INTO management_addresses(device_id,role,address) VALUES (?,?,?)",
                    (device_id,role,address),
                )
            connection.execute("UPDATE devices SET name=?,org_id=? WHERE device_id=?", (name,org_id,device_id))
            checked_snapshot = org_id != current_metadata[2] and record_device_organization_periods(
                self, connection, device_ids=(device_id,), allow_schema=allow_organization_period_schema,
            )
            if (allow_organization_period_schema is not None and isinstance(self, PersistentIntegerSite)
                    and not checked_snapshot):
                self._export_complete_static_snapshot(connection=connection)
            return device_id

    def retire_managed_device(self, device_id: int) -> bool:
        """Retire without deleting identity, addresses, ports or collected evidence.

        A current AC cannot disappear underneath a current associated AP.
        The operator must first reconcile the current associations.
        """
        device_id = require_id(device_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute(
                """SELECT 1 FROM fit_ap_ac r JOIN devices d ON r.fit_ap_id=d.device_id
                   WHERE r.ac_id=? AND d.retired=0 LIMIT 1""", (device_id,),
            ).fetchone() is not None:
                raise ValueError("current FIT-AP association must be reconciled before retiring AC")
            require_vehicle_mr_periods_ended(connection, (device_id,))
            changed = bool(connection.execute(
                "UPDATE devices SET retired=1 WHERE device_id=? AND retired=0", (device_id,),
            ).rowcount)
            if changed:
                record_fit_ap_mac_device_retirement(self, connection, device_ids=(device_id,))
            return changed

    def retire_device(self, device_id: int, *, require_ended_vehicle_assignments: bool = False) -> bool:
        device_id = require_id(device_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            if require_ended_vehicle_assignments:
                connection.execute("BEGIN IMMEDIATE")
                require_vehicle_mr_periods_ended(connection, (device_id,))
            changed = bool(connection.execute(
                "UPDATE devices SET retired=1 WHERE device_id=? AND retired=0", (device_id,),
            ).rowcount)
            if changed:
                record_fit_ap_mac_device_retirement(self, connection, device_ids=(device_id,))
            return changed

    def device(self, device_id: int) -> tuple[int, str, bool] | None:
        with closing(self._open("static")) as connection:
            row = connection.execute(
                "SELECT device_id,name,retired FROM devices WHERE device_id=?", (require_id(device_id),),
            ).fetchone()
            return (row[0], row[1], bool(row[2])) if row is not None else None

    def register_source(self, name: str) -> int:
        with closing(self._open("static", writable=True)) as connection, connection:
            return require_id(connection.execute(
                "INSERT INTO sources(name) VALUES (?)", (_name(name),),
            ).lastrowid)

    def enroll_source_generation(self, source_id: int) -> int:
        source_id = require_id(source_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            high = connection.execute(
                "SELECT COALESCE(max(generation_id),0) FROM source_generations WHERE source_id=?", (source_id,),
            ).fetchone()[0]
            generation = require_id(high + 1)
            connection.execute("INSERT INTO source_generations VALUES (?, ?)", (source_id, generation))
            return generation

    def bind_source_device(self, key: SourceDeviceKey, device_id: int) -> None:
        """Record an explicitly matched host ID; never infer it from local numbers."""
        if type(key) is not SourceDeviceKey:
            raise ValueError("a scoped source device identity is required")
        device_id = require_id(device_id)
        scope = (key.source_id, key.generation_id, key.local_device_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                scope,
            ).fetchone()
            if existing == (device_id,):
                return
            if existing is not None:
                raise ValueError("source identity already belongs to a different device")
            live = connection.execute(
                "SELECT 1 FROM devices WHERE device_id=? AND retired=0", (device_id,),
            ).fetchone()
            if live is None:
                raise ValueError("only a current registered device can receive a new source binding")
            connection.execute("INSERT INTO source_device_bindings VALUES (?, ?, ?, ?)", (*scope, device_id))

    def apply_device_light_pack(self, data: bytes, *, source_id: int, generation_id: int) -> bool:
        """Apply one device revision from the caller's independently authorized source context.

        Returns False for an exact replay, True only after a newly committed change.
        This repository method does not authenticate remote senders or attach other domains.
        """
        pack = decode_device_light_pack(data)
        scope = (require_id(source_id), require_id(generation_id))
        if (pack.site_id, pack.source_id, pack.generation_id) != (self.site_id, *scope):
            raise ValueError("device pack outside the selected site or source generation")
        digest = device_light_pack_digest(pack)
        with closing(self._open("static", writable=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute(
                "SELECT max(generation_id) FROM source_generations WHERE source_id=?", (source_id,),
            ).fetchone()[0]
            if latest != generation_id:
                raise ValueError("device pack from an unenrolled or inactive generation")
            prior = db.execute(
                "SELECT digest FROM light_pack_receipts WHERE source_id=? AND generation_id=? AND revision=?",
                (*scope, pack.revision),
            ).fetchone()
            if prior is not None:
                if prior != (digest,):
                    raise ValueError("device pack revision was reused for different data")
                return False
            current = db.execute(
                "SELECT COALESCE(max(revision),0) FROM light_pack_receipts WHERE source_id=? AND generation_id=?",
                scope,
            ).fetchone()[0]
            if current != pack.base_revision:
                raise ValueError("device pack base does not match the accepted revision")
            for change in pack.changes:
                key = (*scope, change.local_device_id)
                row = db.execute(
                    """SELECT b.device_id,p.revision,p.name,d.name,d.retired
                       FROM source_device_bindings b
                       JOIN devices d USING(device_id)
                       LEFT JOIN light_pack_devices p USING(source_id,generation_id,local_device_id)
                       WHERE b.source_id=? AND b.generation_id=? AND b.local_device_id=?""", key,
                ).fetchone()
                if row is None:
                    if change.expected_revision != 0 or change.name is None:
                        raise ValueError("device pack references a missing object")
                    device_id = require_id(db.execute(
                        "INSERT INTO devices(name,kind) VALUES (?, 'other')", (change.name,),
                    ).lastrowid)
                    db.execute("INSERT INTO source_device_bindings VALUES (?, ?, ?, ?)", (*key, device_id))
                    db.execute("INSERT INTO light_pack_devices VALUES (?, ?, ?, ?, ?)",
                               (*key, pack.revision, change.name))
                    continue
                device_id, version, expected_name, current_name, retired = row
                if version != change.expected_revision or retired or expected_name != current_name:
                    raise ValueError("device pack conflicts with a local or earlier change")
                shared = db.execute(
                    """SELECT 1 FROM source_device_bindings WHERE device_id=?
                       AND (source_id,generation_id,local_device_id) <> (?, ?, ?) LIMIT 1""", (device_id, *key),
                ).fetchone()
                if shared is not None:
                    raise ValueError("device pack cannot change a shared device")
                if change.name is None:
                    db.execute("UPDATE devices SET retired=1 WHERE device_id=?", (device_id,))
                    record_fit_ap_mac_device_retirement(self, db, device_ids=(device_id,))
                else:
                    db.execute("UPDATE devices SET name=? WHERE device_id=?", (change.name, device_id))
                db.execute(
                    "UPDATE light_pack_devices SET revision=?,name=? "
                    "WHERE source_id=? AND generation_id=? AND local_device_id=?", (pack.revision, change.name, *key),
                )
            db.execute("INSERT INTO light_pack_receipts VALUES (?, ?, ?, ?)", (*scope, pack.revision, digest))
        return True

    def resolve_source_device(self, key: SourceDeviceKey) -> int | None:
        if type(key) is not SourceDeviceKey:
            raise ValueError("a scoped source device identity is required")
        with closing(self._open("static")) as connection:
            row = connection.execute(
                "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                (key.source_id, key.generation_id, key.local_device_id),
            ).fetchone()
            return require_id(row[0]) if row is not None else None


@dataclass(frozen=True, slots=True)
class PersistentIntegerSite(IntegerSite):
    """The same native four-store operations under an already-approved V2 root."""

    @property
    def directory(self) -> Path:
        if not isinstance(self.root, Path) or not self.root.is_absolute() or safe_path(self.root) != self.root:
            raise ValueError("persistent V2 site root must be canonical")
        return self.root / str(require_id(self.site_id))


def initialize_integer_site(root: Path, site_id: int) -> IntegerSite:
    """Initialize once. A failed partial folder is not opened or overwritten."""
    return _create_new_site(IntegerSite(root, require_id(site_id)))


def initialize_integer_site_from_snapshot(root: Path, site_id: int, data: bytes) -> IntegerSite:
    """First import into an absent TEST site. Existing sites are never overwritten."""
    requested_id = require_id(site_id)
    snapshot = preflight_static_snapshot(data, expected_site_id=requested_id)
    return _create_new_site(IntegerSite(root, requested_id), snapshot=snapshot)


FIT_AP_SUBJECTS_TABLE = "collection_fit_ap_subjects"


def _create_fit_ap_subjects_schema(db: sqlite3.Connection, domain: str) -> None:
    # Each database contains exactly one site. Use the original same-store
    # parent pair, not two independent foreign keys for task and session.
    parent = {"tasks": "collection_admissions", "history": "collection_history_index"}[domain]
    binding = "task_id, session_id"
    receipt_column = ""
    session_fk = ""
    if domain == "tasks":
        db.execute("CREATE UNIQUE INDEX sessions_task_session ON sessions(task_id, session_id)")
        session_fk = ", FOREIGN KEY(task_id, session_id) REFERENCES sessions(task_id, session_id)"
    else:
        binding += ", raw_receipt_sha256"
        receipt_column = """raw_receipt_sha256 TEXT NOT NULL CHECK(length(raw_receipt_sha256) = 64
            AND raw_receipt_sha256 NOT GLOB '*[^0-9a-f]*'),"""
    db.execute(f"CREATE UNIQUE INDEX {parent}_fit_ap_subject_binding ON {parent}({binding})")
    db.execute(f"""CREATE TABLE {FIT_AP_SUBJECTS_TABLE} (
        task_id INTEGER NOT NULL CHECK(task_id > 0),
        session_id INTEGER NOT NULL CHECK(session_id > 0),
        observation_kind TEXT NOT NULL CHECK(length(observation_kind) BETWEEN 1 AND 64),
        observation_ordinal INTEGER NOT NULL CHECK(observation_ordinal > 0),
        entity_kind TEXT NOT NULL CHECK(entity_kind = 'FIT_AP'),
        fit_ap_id INTEGER NOT NULL CHECK(fit_ap_id > 0),
        ac_id INTEGER NOT NULL CHECK(ac_id > 0),
        {receipt_column}
        PRIMARY KEY(task_id, observation_kind, observation_ordinal),
        FOREIGN KEY({binding}) REFERENCES {parent}({binding}){session_fk}
    ) STRICT, WITHOUT ROWID""")
    db.execute(f"CREATE INDEX {FIT_AP_SUBJECTS_TABLE}_by_ap ON {FIT_AP_SUBJECTS_TABLE}(ac_id, fit_ap_id, task_id)")


def _verify_fit_ap_subjects_for_site_schema(
    db: sqlite3.Connection, domain: str, *, version: int, schema: str = "main",
) -> None:
    if schema != "main" and (schema, domain) != ("history_db", "history"):
        raise ValueError("unsupported FIT-AP subject schema")
    if type(version) is not int:
        raise ValueError("unrecognized Catalog site schema")
    if version == _SCHEMA_VERSION:
        return
    from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

    if version != FIT_AP_SPLIT_SITE_VERSION:
        raise ValueError("unrecognized Catalog site schema")
    if domain not in {"tasks", "history"}:
        return
    # Compare canonical fresh-v4 DDL, not semantic equivalence of external SQL.
    parent = {"tasks": "collection_admissions", "history": "collection_history_index"}[domain]
    names = [FIT_AP_SUBJECTS_TABLE, FIT_AP_SUBJECTS_TABLE + "_by_ap", parent + "_fit_ap_subject_binding"]
    if domain == "tasks":
        names.append("sessions_task_session")
    query = (
        "SELECT type,name,tbl_name,sql FROM {schema}.sqlite_schema WHERE name IN ("
        + ",".join("?" for _ in names) + ") ORDER BY name"
    )
    with closing(sqlite3.connect(":memory:")) as expected:
        if domain == "tasks":
            expected.execute("CREATE TABLE sessions(task_id,session_id)")
            expected.execute("CREATE TABLE collection_admissions(task_id,session_id)")
        else:
            expected.execute("CREATE TABLE collection_history_index(task_id,session_id,raw_receipt_sha256)")
        _create_fit_ap_subjects_schema(expected, domain)
        actual = db.execute(query.format(schema=schema), names).fetchall()
        if actual != expected.execute(query.format(schema="main"), names).fetchall():
            raise ValueError(f"split FIT-AP {domain} subject schema mismatch")


def initialize_fit_ap_split_test_site(root: Path, site_id: int, *, static_snapshot: bytes | None = None) -> Path:
    """Build a fresh isolated site for Static/typed-store integration only."""
    site_id = require_id(site_id)
    root = _scoped(root)
    if any(root.iterdir()):
        raise FileExistsError("FIT-AP split requires an empty isolated TEST root")
    if static_snapshot is not None:
        with closing(sqlite3.connect(":memory:")) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            from netconsole.repositories.v2_fit_ap_static_schema import split_fit_ap_static_schema

            db.executescript(split_fit_ap_static_schema(_STORES["static"]))
            from netconsole.repositories.v2_typed_fit_ap_target import create_fit_ap_target_schema
            create_fit_ap_target_schema(db)
            _import_fit_ap_split_snapshot(db, site_id, static_snapshot)
    folder = root / str(site_id)
    folder.mkdir()
    _build_integer_site(folder, site_id, include_heartbeat_test_history=True, split_fit_ap_static=True)
    if static_snapshot is not None:
        with closing(sqlite3.connect((folder / "static.sqlite3").as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            _import_fit_ap_split_snapshot(db, site_id, static_snapshot)
    verify_fit_ap_split_test_site(root, site_id)
    return folder


def verify_fit_ap_split_test_site(root: Path, site_id: int) -> None:
    """Reopen the four candidate stores read-only; mixed versions are never admitted."""
    from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
        _verify_foundation_inventory, _verify_foundation_store,
    )
    from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

    site_id = require_id(site_id)
    folder = _scoped(root) / str(site_id)
    _verify_foundation_inventory(folder)
    for domain in _STORES:
        with closing(sqlite3.connect((folder / f"{domain}.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            _verify_foundation_store(db, site_id, domain, version=FIT_AP_SPLIT_SITE_VERSION)
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("FIT-AP split has inconsistent foundation references")
            if domain == "static":
                _verify_split_static_ddl(db)


def _verify_split_static_ddl(db: sqlite3.Connection) -> None:
    from netconsole.repositories.v2_fit_ap_static_schema import split_fit_ap_static_schema
    from netconsole.repositories.v2_typed_fit_ap_target import create_fit_ap_target_schema, fit_ap_target_schema_present

    query = ("SELECT type,name,tbl_name,sql FROM sqlite_schema "
             "WHERE name NOT IN ('site_meta','sqlite_sequence') ORDER BY type,name")
    with closing(sqlite3.connect(":memory:")) as expected:
        expected.executescript(split_fit_ap_static_schema(_STORES["static"]))
        if fit_ap_target_schema_present(db):
            create_fit_ap_target_schema(expected)
        if db.execute(query).fetchall() != expected.execute(query).fetchall():
            raise ValueError("split Static does not match the exact candidate DDL")


def _fit_ap_split_snapshot_tables(db: sqlite3.Connection):
    # Caller has already qualified the candidate or constructed trusted DDL.
    expected = {"organizations", "devices", "management_addresses", "ports", "rail_segments", "fit_ap_segments",
                "site_profile", "vehicles", "syslog_settings", "sources", "source_generations",
                "source_device_bindings", "light_pack_receipts", "light_pack_devices",
                "fit_ap_devices", "fit_ap_radios", "fit_ap_wlans"}
    from netconsole.repositories.v2_typed_fit_ap_target import fit_ap_target_schema_present, _DDL
    if fit_ap_target_schema_present(db):
        expected.update(_DDL)
    actual = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")} - {"sqlite_sequence", "site_meta"}
    if actual != expected:
        raise ValueError("unexpected split Static snapshot table inventory")
    for table in sorted(expected):
        layout = db.execute(f"PRAGMA table_info({table})").fetchall()
        columns = tuple(row[1] for row in layout)
        key = tuple(row[1] for row in sorted((row for row in layout if row[5]), key=lambda row: row[5]))
        yield table, columns, key


def _split_static_bytes(db: sqlite3.Connection, site_id: int) -> bytes:
    from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

    records = {}
    remaining = _STATIC_EXPORT_LIMIT
    for table, columns, key in _fit_ap_split_snapshot_tables(db):
        rows = db.execute(f"SELECT {','.join(columns)} FROM {table} ORDER BY {','.join(key)} LIMIT ?",
                          (remaining + 1,)).fetchall()
        remaining -= len(rows)
        if remaining < 0:
            raise StaticSnapshotCapacityError("split Static snapshot exceeds its row limit")
        records[table] = rows
    raw = json.dumps({"kind": "netconsole-v2-fit-ap-split-static", "site_schema": FIT_AP_SPLIT_SITE_VERSION,
                      "site_id": site_id, "records": records}, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False).encode()
    if len(raw) > _STATIC_EXPORT_BYTES:
        raise StaticSnapshotCapacityError("split Static snapshot exceeds its byte limit")
    return raw


def _import_fit_ap_split_snapshot(db: sqlite3.Connection, site_id: int, raw: bytes) -> None:
    from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

    if type(raw) is not bytes or not 0 < len(raw) <= _STATIC_EXPORT_BYTES:
        raise ValueError("invalid split Static snapshot size")
    value = json.loads(raw)
    if (type(value) is not dict or set(value) != {"kind", "site_schema", "site_id", "records"}
            or value["kind"] != "netconsole-v2-fit-ap-split-static"
            or type(value["site_schema"]) is not int or value["site_schema"] != FIT_AP_SPLIT_SITE_VERSION
            or type(value["site_id"]) is not int or value["site_id"] != site_id or type(value["records"]) is not dict):
        raise ValueError("invalid split Static snapshot identity")
    records = value["records"]
    tables = tuple(_fit_ap_split_snapshot_tables(db))
    # Old v4 exports lack the entire optional capability. Import as empty bindings,
    # never infer an AP address or source from ordinary devices.
    from netconsole.repositories.v2_typed_fit_ap_target import _DDL
    if set(records) == {table for table, _, _ in tables} - set(_DDL):
        if json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode() != raw:
            raise ValueError("split Static snapshot must be canonical")
        records = {**records, **{name: [] for name in _DDL}}
        value = {**value, "records": records}
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    if set(records) != {table for table, _, _ in tables}:
        raise ValueError("unexpected split Static snapshot records")
    remaining = _STATIC_EXPORT_LIMIT
    for table, columns, _ in tables:
        rows = records[table]
        if type(rows) is not list or len(rows) > remaining or any(type(row) is not list or len(row) != len(columns)
                or any(item is not None and type(item) not in {int, str} for item in row) for row in rows):
            raise ValueError("invalid split Static snapshot rows")
        remaining -= len(rows)
    db.execute("PRAGMA defer_foreign_keys=ON")
    layout = {table: columns for table, columns, _ in tables}
    # AC rows must precede AP rows because the active-owner trigger is immediate.
    for table in ("devices", *(name for name in layout if name != "devices")):
        columns = layout[table]
        db.executemany(f"INSERT INTO {table}({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                       records[table])
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None or _split_static_bytes(db, site_id) != raw:
        raise ValueError("split Static snapshot must round-trip canonically with exact references")


def export_fit_ap_split_test_snapshot(root: Path, site_id: int) -> bytes:
    """Test-only snapshot; the legacy Product importer must reject this format."""
    verify_fit_ap_split_test_site(root, site_id)
    uri = (_scoped(root) / str(site_id) / "static.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("BEGIN")
        return _split_static_bytes(db, site_id)


def _create_new_site(site: IntegerSite, *, snapshot: StaticSnapshotPreflight | None = None) -> IntegerSite:
    folder = site.directory
    folder.mkdir()
    _build_integer_site(folder, site.site_id, snapshot=snapshot, include_heartbeat_test_history=True)
    return site


def _build_integer_site(
    folder: Path, site_id: int, *, snapshot: StaticSnapshotPreflight | None = None,
    include_heartbeat_test_history: bool = False, include_formal_quick_ping: bool = False,
    include_formal_syslog: bool = False, include_formal_heartbeat: bool = False,
    include_formal_ac_mesh: bool = False, include_formal_mr_mesh: bool = False,
    include_formal_mr_switch_history: bool = False, include_formal_mr_channel_busy: bool = False,
    include_formal_mr_radio_statistics: bool = False, split_fit_ap_static: bool = False,
) -> None:
    """Build one already-admitted directory with the canonical V2 foundation."""
    site_id = require_id(site_id)
    if not isinstance(folder, Path) or not folder.is_dir():
        raise ValueError("integer site build directory must already exist")
    if split_fit_ap_static and (snapshot is not None or any(folder.iterdir())):
        raise ValueError("FIT-AP split requires a fresh site without a legacy snapshot")
    if (include_formal_quick_ping or include_formal_syslog or include_formal_heartbeat or include_formal_ac_mesh or include_formal_mr_mesh or include_formal_mr_switch_history or include_formal_mr_radio_statistics) and (
        include_heartbeat_test_history or any(folder.iterdir())
    ):
        capability = ("Quick Ping" if include_formal_quick_ping else "Syslog" if include_formal_syslog
                      else "Heartbeat" if include_formal_heartbeat else "AC Mesh-Link" if include_formal_ac_mesh else "MR Mesh-Link")
        raise ValueError(f"formal {capability} provisioning requires a fresh non-TEST stage")
    if include_heartbeat_test_history:
        _scoped(folder.parent)
        if folder.name != str(site_id) or safe_path(folder) != folder:
            raise ValueError("Heartbeat TEST History requires the canonical isolated integer site")
    for domain, schema in _STORES.items():
        version = _SCHEMA_VERSION
        if split_fit_ap_static:
            from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION, split_fit_ap_static_schema

            version = FIT_AP_SPLIT_SITE_VERSION
            if domain == "static":
                schema = split_fit_ap_static_schema(schema)
        if include_formal_mr_channel_busy:
            schema = schema.replace(_DEVICE_DIAGNOSTIC_QUICK_PING_ADMISSION_DDL, _DEVICE_DIAGNOSTIC_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL).replace(
                _DEVICE_DIAGNOSTIC_QUICK_PING_HISTORY_INDEX_DDL, _DEVICE_DIAGNOSTIC_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL,
            )
        if include_formal_mr_switch_history:
            prior_admission = _DEVICE_DIAGNOSTIC_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL if include_formal_mr_channel_busy else _DEVICE_DIAGNOSTIC_QUICK_PING_ADMISSION_DDL
            prior_history = _DEVICE_DIAGNOSTIC_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL if include_formal_mr_channel_busy else _DEVICE_DIAGNOSTIC_QUICK_PING_HISTORY_INDEX_DDL
            next_admission = _DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL if include_formal_mr_channel_busy else _DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_ADMISSION_DDL
            next_history = _DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL if include_formal_mr_channel_busy else _DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL
            schema = schema.replace(prior_admission, next_admission).replace(prior_history, next_history)
        if domain == "tasks":
            schema = next(schema.replace(ddl, _with_config_save_force(ddl))
                          for ddl in _DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS if ddl in schema)
        elif domain == "history":
            schema = next(schema.replace(ddl, _with_config_save_force(ddl))
                          for ddl in _DEVICE_DIAGNOSTIC_HISTORY_VARIANTS if ddl in schema)
        if include_formal_mr_radio_statistics and domain in {"tasks", "history"}:
            schema = _with_mr_radio_statistics(schema)
        location = folder / f"{domain}.sqlite3"
        with closing(sqlite3.connect(location)) as connection, connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.executescript(
                "CREATE TABLE site_meta(site_id INTEGER NOT NULL CHECK(site_id > 0), "
                "domain TEXT NOT NULL, version INTEGER NOT NULL) STRICT;" + schema,
            )
            connection.execute("INSERT INTO site_meta VALUES (?, ?, ?)", (site_id, domain, version))
            if split_fit_ap_static and domain == "static":
                from netconsole.repositories.v2_typed_fit_ap_target import create_fit_ap_target_schema
                create_fit_ap_target_schema(connection)
            if split_fit_ap_static and domain in {"tasks", "history"}:
                _create_fit_ap_subjects_schema(connection, domain)
            if domain == "tasks" and not include_heartbeat_test_history:
                from netconsole.repositories.v2_product_export_tasks import _check_product_export_tasks_schema
                _check_product_export_tasks_schema(connection, create=True)
            if domain == "dynamic":
                connection.execute(_FIT_AP_OPTICAL_DDL)
                connection.execute(_FIT_AP_RESOURCE_CURRENT_DDL)
                connection.execute(_SWITCH_LLDP_CURRENT_DDL)
                connection.execute(_SWITCH_PORT_CURRENT_DDL)
                connection.execute(_HEARTBEAT_CURRENT_DDL)
                connection.execute(_MR_MESH_LINK_CURRENT_DDL)
            if include_formal_quick_ping and domain in _FORMAL_QUICK_PING_SCHEMA:
                connection.execute(_FORMAL_QUICK_PING_SCHEMA[domain][1])
                if domain == "history":
                    connection.execute(_QUICK_PING_HISTORY_RANGE_DDL)
                    connection.execute(_QUICK_PING_COMPLETION_EVIDENCE_DDL)
            if include_formal_syslog and domain in _FORMAL_SYSLOG_SCHEMA and not (split_fit_ap_static and domain == "static"):
                for _kind, _name, _table, ddl in _FORMAL_SYSLOG_SCHEMA[domain]:
                    connection.execute(ddl)
                if domain == "history":
                    connection.execute(_SYSLOG_REPORTER_ROLE_DDL)
                    connection.execute(_SYSLOG_HISTORY_RANGE_DDL)
                    connection.execute(_SYSLOG_SITE_RANGE_DDL)
                    connection.execute(_SYSLOG_UNASSOCIATED_RANGE_DDL)
            if include_formal_mr_switch_history and domain == "history":
                connection.execute(_MR_SWITCH_HISTORY_FACTS_DDL)
                connection.execute(_MR_SWITCH_HISTORY_RANGE_DDL)
            if include_formal_mr_radio_statistics and domain == "history":
                connection.execute(_MR_RADIO_STATISTICS_FACTS_DDL)
            if include_formal_mr_channel_busy and domain == "history":
                connection.execute(_MR_CHANNEL_BUSY_FACTS_DDL)
                connection.execute(_MR_CHANNEL_BUSY_RANGE_DDL)
            if include_formal_mr_mesh and domain == "history":
                connection.execute(_MR_MESH_LINK_DDL)
                connection.execute(_MR_MESH_HISTORY_RANGE_DDL)
            if domain == "history":
                connection.execute(_FIT_AP_RESOURCE_FACTS_DDL)
                connection.execute(_SWITCH_PORT_FACTS_DDL)
            if include_formal_ac_mesh and domain == "history":
                connection.execute(_AC_MESH_LINK_DDL)
                connection.execute(_AC_MESH_HISTORY_RANGE_DDL)
            if include_formal_heartbeat and domain == "history":
                connection.execute(_HEARTBEAT_FACTS_DDL)
                connection.execute(_HEARTBEAT_HISTORY_RANGE_DDL)
            if include_heartbeat_test_history and domain == "history":
                connection.execute(_HEARTBEAT_TEST_HISTORY_DDL)
            if snapshot is not None and domain == "static":
                connection.execute("PRAGMA defer_foreign_keys=ON")
                if "device_metadata" in snapshot.records:
                    connection.execute(_DEVICE_METADATA_DDL)
                if "device_replacements" in snapshot.records:
                    connection.execute(DEVICE_REPLACEMENTS_DDL)
                if "fit_ap_assignment_periods" in snapshot.records:
                    connection.execute(_FIT_AP_ASSIGNMENT_PERIOD_DDL)
                if "fit_ap_controller_transitions" in snapshot.records:
                    connection.execute(FIT_AP_CONTROLLER_TRANSITION_DDL)
                if "fit_ap_mac_periods" in snapshot.records:
                    connection.execute(FIT_AP_MAC_PERIODS_DDL)
                if "fit_ap_segment_assignment_periods" in snapshot.records:
                    connection.execute(_FIT_AP_SEGMENT_PERIOD_DDL)
                if "management_address_periods" in snapshot.records:
                    connection.execute(MANAGEMENT_ADDRESS_PERIODS_DDL)
                if MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE in snapshot.records:
                    connection.execute(MANAGEMENT_ADDRESS_ROLE_SWAPS_DDL)
                if "fit_ap_point_metadata" in snapshot.records:
                    connection.execute(FIT_AP_POINT_METADATA_SCHEMAS[snapshot.base_schema])
                if "device_engineering_attributes" in snapshot.records:
                    connection.execute(_DEVICE_ENGINEERING_DDL)
                if "device_engineering_reasons" in snapshot.records:
                    connection.execute(_DEVICE_ENGINEERING_REASON_DDL)
                if "vehicle_device_address_assignments" in snapshot.records:
                    _create_vehicle_assignment_schema(connection)
                if "vehicle_operating_stations" in snapshot.records:
                    create_vehicle_operating_scope_schema(connection)
                if "device_organization_periods" in snapshot.records:
                    create_device_organization_period_schema(connection)
                if "organization_retirements" in snapshot.records:
                    _create_org_retirement_schema(connection)
                if "unattended_plan_options" in snapshot.records:
                    _create_unattended_plan_schema(connection, include_mesh="unattended_plan_mesh_targets" in snapshot.records,
                                                   include_ac="unattended_plan_ac_targets" in snapshot.records,
                                                   include_switch="unattended_plan_switch_targets" in snapshot.records,
                                                   include_dedicated=DEDICATED_PLAN_TABLE in snapshot.records,
                                                   include_generation=PLAN_GENERATION_TABLE in snapshot.records,
                                                   include_radio=MR_RADIO_PLAN_TABLE in snapshot.records)
                projections = (
                    _STATIC_EXPORT_PROJECTIONS + _STATIC_RAIL_PROJECTIONS
                    + _STATIC_SITE_PROJECTIONS + _STATIC_COLLECTION_PROJECTIONS + _STATIC_METADATA_PROJECTIONS + _STATIC_ORG_RETIREMENT_PROJECTIONS
                    + _STATIC_UNATTENDED_PLAN_PROJECTIONS
                    + _STATIC_UNATTENDED_MESH_PROJECTION
                    + _STATIC_UNATTENDED_AC_PROJECTION
                    + _STATIC_UNATTENDED_SWITCH_PROJECTION
                    + _STATIC_UNATTENDED_DEDICATED_PROJECTION
                    + _STATIC_UNATTENDED_GENERATION_PROJECTION
                    + _STATIC_UNATTENDED_RADIO_PROJECTION
                    + _STATIC_ENGINEERING_PROJECTIONS
                    + _STATIC_ENGINEERING_REASON_PROJECTIONS
                    + _STATIC_VEHICLE_ASSIGNMENT_PROJECTIONS
                    + DEVICE_REPLACEMENT_PROJECTIONS
                    + _STATIC_FIT_AP_ASSIGNMENT_PROJECTION
                    + FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS
                    + FIT_AP_MAC_PERIOD_PROJECTIONS
                    + _STATIC_FIT_AP_SEGMENT_PERIOD_PROJECTION
                    + MANAGEMENT_ADDRESS_PERIOD_PROJECTIONS
                    + MANAGEMENT_ADDRESS_ROLE_SWAP_PROJECTIONS
                    + fit_ap_point_metadata_projections(snapshot.base_schema)
                    + VEHICLE_OPERATING_SCOPE_PROJECTIONS
                    + DEVICE_ORGANIZATION_PERIOD_PROJECTIONS
                )
                for table, columns, _integer_ids in projections:
                    if table not in snapshot.records:
                        continue
                    placeholders = ",".join("?" for _ in columns)
                    connection.executemany(
                        f"INSERT INTO {table}({','.join(columns)}) VALUES ({placeholders})",
                        (tuple(row[column] for column in columns) for row in snapshot.records[table]),
                    )
                if "unattended_plan_options" in snapshot.records:
                    _read_plan(connection,site_id,present=True)
                if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise ValueError("imported V2 Static references are inconsistent")
            if include_formal_syslog and domain == "static" and not split_fit_ap_static and (
                snapshot is None or "syslog_settings" not in snapshot.records
            ):
                # Formal fresh sites have a saved listener configuration, not
                # runtime capture authority. An explicitly imported setting
                # remains authoritative; existing sites never enter this builder.
                settings = validate_syslog_snapshot_settings({
                    "site_id": encode_id(site_id), "bind_address": "0.0.0.0", "port": 514,
                    "tcp_enabled": True, "udp_enabled": True,
                })
                connection.execute(
                    """INSERT INTO syslog_settings(site_id,bind_address,port,tcp_enabled,udp_enabled)
                       VALUES (:site_id,:bind_address,:port,:tcp_enabled,:udp_enabled)""", settings,
                )
            if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("fresh V2 site failed its integrity check")
    for layer in _DATA_LAYERS:
        (folder / layer).mkdir()
    (folder / "ready").touch(exist_ok=False)
