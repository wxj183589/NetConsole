from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from time import monotonic
import traceback
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from netconsole.core.device_credential_store import (
    DEVICE_CREDENTIAL_STATE_SCHEMA,
    credential_is_complete,
    repair_device_credential_states,
)
from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.core.storage.lldp_incidents import LLDP_INCIDENT_SCHEMA, backfill_missing_incidents
from netconsole.core.rail_infrastructure_schema import (
    rail_infrastructure_schema,
    RAIL_INFRASTRUCTURE_SCHEMA_VERSION,
    RAIL_INFRASTRUCTURE_TABLES,
)
from netconsole.core.sqlite_utils import (
    DEFAULT_SQLITE_BUSY_TIMEOUT_MS,
    DEFAULT_SQLITE_TIMEOUT_SECONDS,
    configure_sqlite_connection,
    connect_sqlite,
    initialize_sqlite_wal,
)
from netconsole.core.startup_detailed_profile import startup_profile
from netconsole.models.device_address import InvalidDeviceAddressError, normalize_ip_address
from netconsole.utils.interface_normalize import normalize_interface_name


CURRENT_SCHEMA_VERSION = "2026.12.22.fit_ap_query_indexes_v1"

DEVICE_CLASSIFICATION_COLUMNS = (
    "project_phase",
    "work_scope_status",
    "work_scope_reason",
    "work_scope_updated_at",
    "work_scope_updated_by",
)
DEVICE_CLASSIFICATION_INDEXES = (
    "idx_devices_work_scope_status",
    "idx_devices_project_phase",
)
TRACKSIDE_AP_LOCATION_COLUMNS = (
    "location_class",
    "participates_in_mainline",
    "location_class_source",
)
TRACKSIDE_AP_LOCATION_CLASSES = (
    "MAINLINE",
    "DEPOT",
    "PARKING_YARD",
    "STABLING",
    "DEPOT_CONNECTION",
    "TEST_TRACK",
    "NON_MAINLINE",
    "UNKNOWN",
)
LEGACY_OPERATION_STATUS_VALUES = (
    "in_service",
    "not_integrated",
    "commissioning",
    "suspended",
    "retired",
)

_DATABASE_INITIALIZE_LOCKS: dict[str, threading.RLock] = {}
_DATABASE_INITIALIZE_LOCKS_GUARD = threading.Lock()


def _execute_sql_script_in_transaction(
    conn: sqlite3.Connection,
    script: str,
) -> None:
    """Execute a schema script without executescript's implicit pre-commit."""

    pending: list[str] = []
    for line in str(script or "").splitlines(keepends=True):
        pending.append(line)
        statement = "".join(pending)
        if sqlite3.complete_statement(statement):
            if statement.strip():
                conn.execute(statement)
            pending.clear()
    trailing = "".join(pending).strip()
    if trailing:
        conn.execute(trailing)


class DatabaseSchemaMismatchError(RuntimeError):
    """Raised when an existing database is not safe for additive schema updates."""


class DatabaseMaintenanceRequiredError(RuntimeError):
    """Raised when startup would need an explicit maintenance migration."""


class DeviceAddressMigrationError(RuntimeError):
    """Raised when historical device addresses prevent a safe additive migration."""


class FitApSerialGlobalConflictError(DatabaseSchemaMismatchError):
    """Raised when existing FIT-AP resources block global serial uniqueness."""


SCHEMA_METADATA_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# Base-data optimistic locking must not hash the complete device database.  The
# counter is changed by SQLite triggers so direct writers and application
# transactions share the same revision boundary.
BASE_DATA_REVISION_SCHEMA = """
INSERT OR IGNORE INTO schema_metadata (key, value, created_at, updated_at)
VALUES (
    'base_data_revision',
    '0',
    strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
    strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
);

CREATE TRIGGER IF NOT EXISTS trg_base_revision_ap_extension_points_insert
AFTER INSERT ON ap_extension_points
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_ap_extension_points_update
AFTER UPDATE ON ap_extension_points
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_ap_extension_points_delete
AFTER DELETE ON ap_extension_points
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_devices_insert
AFTER INSERT ON devices
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_devices_update
AFTER UPDATE ON devices
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_devices_delete
AFTER DELETE ON devices
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_device_groups_insert
AFTER INSERT ON device_groups
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_device_groups_update
AFTER UPDATE ON device_groups
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_device_groups_delete
AFTER DELETE ON device_groups
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_ac_trackside_ap_plan_insert
AFTER INSERT ON ac_trackside_ap_plan
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_ac_trackside_ap_plan_update
AFTER UPDATE ON ac_trackside_ap_plan
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_ac_trackside_ap_plan_delete
AFTER DELETE ON ac_trackside_ap_plan
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_ac_trackside_ap_plan_settings_insert
AFTER INSERT ON ac_trackside_ap_plan_settings
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_ac_trackside_ap_plan_settings_update
AFTER UPDATE ON ac_trackside_ap_plan_settings
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_ac_trackside_ap_plan_settings_delete
AFTER DELETE ON ac_trackside_ap_plan_settings
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_plans_insert
AFTER INSERT ON rail_ap_vlan_plans
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_plans_update
AFTER UPDATE ON rail_ap_vlan_plans
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_plans_delete
AFTER DELETE ON rail_ap_vlan_plans
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_groups_insert
AFTER INSERT ON rail_ap_vlan_groups
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_groups_update
AFTER UPDATE ON rail_ap_vlan_groups
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_groups_delete
AFTER DELETE ON rail_ap_vlan_groups
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_group_members_insert
AFTER INSERT ON rail_ap_vlan_group_members
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_group_members_update
AFTER UPDATE ON rail_ap_vlan_group_members
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_group_members_delete
AFTER DELETE ON rail_ap_vlan_group_members
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_group_assignments_insert
AFTER INSERT ON rail_ap_vlan_assignments
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_group_assignments_update
AFTER UPDATE ON rail_ap_vlan_assignments
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_group_assignments_delete
AFTER DELETE ON rail_ap_vlan_assignments
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;

CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_allocations_insert
AFTER INSERT ON rail_ap_vlan_allocations
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_allocations_update
AFTER UPDATE ON rail_ap_vlan_allocations
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_ap_vlan_allocations_delete
AFTER DELETE ON rail_ap_vlan_allocations
BEGIN
    UPDATE schema_metadata
    SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE key = 'base_data_revision';
END;
"""


def _trackside_ap_revision_schema(*, include_legacy_ap_metadata: bool = True) -> str:
    """Maintain cheap semantic counters for Trackside AP snapshots.

    Snapshot reads must not fingerprint every fact row.  These triggers keep
    the revision boundary in the same SQLite transaction as direct writers.
    """

    groups = {
        "trackside_ap_switch_facts_revision": (
            "device_facts",
            "device_interfaces",
            "device_optical_modules",
        ),
        "trackside_ap_lldp_revision": ("device_lldp_neighbors",),
        "trackside_ap_fit_ap_resource_revision": (
            "ac_fit_ap_resources",
            "ac_fit_ap_metadata",
            "rail_ap_engineering",
            "ac_fit_ap_unauthenticated",
        ),
        "trackside_ap_optical_revision": ("ac_fit_ap_optical",),
        "trackside_ap_optical_lifecycle_revision": (
            "trackside_ap_optical_lifecycle",
        ),
        "trackside_ap_history_revision": (
            "ap_lldp_history",
            "ac_fit_ap_lldp_history",
            "ac_fit_ap_unauthenticated_history",
            "fit_ap_lldp_current",
            "fit_ap_lldp_history",
            "optical_current",
            "optical_history",
            "ap_optical_treatment",
            "trackside_ap_optical_lifecycle",
        ),
        "trackside_ap_export_history_revision": (
            "ac_fit_ap_resource_history",
            "ac_fit_ap_optical_history",
            "device_optical_modules_history",
        ),
        "trackside_ap_treatment_event_revision": (
            "ap_optical_treatment_events",
        ),
    }
    statements = [
        "INSERT OR IGNORE INTO schema_metadata (key, value, created_at, updated_at) "
        "VALUES ('trackside_ap_business_revision', '0', "
        "strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
        "strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));"
    ]
    for key, tables in groups.items():
        statements.append(
            "INSERT OR IGNORE INTO schema_metadata (key, value, created_at, updated_at) "
            f"VALUES ('{key}', '0', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
            "strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));"
        )
        for table in tables:
            if table == "ac_fit_ap_metadata" and not include_legacy_ap_metadata:
                continue
            for operation in ("INSERT", "UPDATE", "DELETE"):
                suffix = operation.casefold()
                statements.append(
                    f"CREATE TRIGGER IF NOT EXISTS trg_{key}_{table}_{suffix} "
                    f"AFTER {operation} ON {table} BEGIN "
                    "UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), "
                    "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                    f"WHERE key IN ('{key}', 'trackside_ap_business_revision'); END;"
                )
    return "\n".join(statements)

DEVICES_SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    system_name TEXT,
    mac_address TEXT,
    station TEXT,
    station_id TEXT NOT NULL DEFAULT '',
    location TEXT,
    group_id INTEGER,
    device_vendor TEXT NOT NULL DEFAULT 'H3C',
    device_type TEXT,
    project_phase TEXT NOT NULL DEFAULT 'unspecified'
        CHECK(project_phase IN ('phase_1', 'phase_2', 'phase_3', 'other', 'unspecified')),
    work_scope_status TEXT NOT NULL DEFAULT 'included'
        CHECK(work_scope_status IN ('included', 'excluded')),
    debugging_status TEXT NOT NULL DEFAULT 'included'
        CHECK(debugging_status IN ('included', 'excluded', 'unspecified')),
    work_scope_reason TEXT,
    work_scope_updated_at TEXT,
    work_scope_updated_by TEXT,
    primary_address TEXT NOT NULL,
    normalized_primary_address TEXT,
    backup_address TEXT,
    protocol TEXT DEFAULT 'SSH',
    port INTEGER DEFAULT 22,
    username TEXT,
    password TEXT,
    ssh_enabled INTEGER DEFAULT 1,
    ssh_port INTEGER DEFAULT 22,
    telnet_enabled INTEGER DEFAULT 0,
    telnet_port INTEGER DEFAULT 23,
    ssh_username TEXT,
    ssh_password TEXT,
    telnet_username TEXT,
    telnet_password TEXT,
    snmp_enabled INTEGER DEFAULT 1,
    snmp_v1_enabled INTEGER DEFAULT 0,
    snmp_v2c_enabled INTEGER DEFAULT 1,
    snmp_port INTEGER DEFAULT 161,
    snmp_ro_community TEXT,
    snmp_timeout_ms INTEGER DEFAULT 2000,
    snmp_retries INTEGER DEFAULT 1,
    https_port INTEGER,
    tunnel_enabled INTEGER DEFAULT 0,
    tunnel1_enabled INTEGER DEFAULT 0,
    tunnel1_host TEXT,
    tunnel1_port INTEGER DEFAULT 22,
    tunnel1_username TEXT,
    tunnel1_password TEXT,
    tunnel1_local_port_mode TEXT DEFAULT 'auto',
    tunnel1_local_port INTEGER,
    tunnel2_enabled INTEGER DEFAULT 0,
    tunnel2_host TEXT,
    tunnel2_port INTEGER DEFAULT 22,
    tunnel2_username TEXT,
    tunnel2_password TEXT,
    tunnel2_local_port_mode TEXT DEFAULT 'auto',
    tunnel2_local_port INTEGER,
    remark TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

DEVICE_PRIMARY_ADDRESS_INDEX_SCHEMA = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_normalized_primary_address
    ON devices(normalized_primary_address)
    WHERE normalized_primary_address IS NOT NULL
      AND normalized_primary_address <> '';
CREATE INDEX IF NOT EXISTS idx_devices_mac_norm
    ON devices(lower(replace(replace(replace(replace(COALESCE(mac_address, ''),
    ':', ''), '-', ''), '.', ''), ' ', '')));
"""

COLLECT_RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS collect_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collect_run_uuid TEXT NOT NULL UNIQUE,
    collect_type TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    raw_log_dir TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL
);
"""

DEVICE_FACTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL UNIQUE,
    sysname TEXT,
    model TEXT,
    serial_number TEXT,
    mac_address TEXT,
    software_version TEXT,
    bootrom_version TEXT,
    vendor TEXT,
    uptime TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_device_facts_mac_norm
    ON device_facts(lower(replace(replace(replace(replace(COALESCE(mac_address, ''),
    ':', ''), '-', ''), '.', ''), ' ', '')));
"""

DEVICE_INTERFACES_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_interfaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    interface_name TEXT NOT NULL,
    link_status TEXT,
    admin_status TEXT,
    physical_status TEXT,
    protocol_status TEXT,
    media_attribute TEXT,
    media_type TEXT,
    category TEXT,
    speed TEXT,
    duplex TEXT,
    interface_type TEXT,
    port_status TEXT,
    port_mode TEXT,
    pvid TEXT,
    native_vlan TEXT,
    tagged_vlans TEXT,
    untagged_vlans TEXT,
    pvid_source TEXT,
    pvid_verified INTEGER,
    vlan_config_status TEXT,
    vlan_config_collected_at TEXT,
    vlan_warnings TEXT,
    description TEXT,
    ip_address TEXT,
    mac_address TEXT,
    vlan TEXT,
    last_change TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    UNIQUE(device_uuid, interface_name)
);
CREATE INDEX IF NOT EXISTS idx_device_interfaces_mac_norm
    ON device_interfaces(lower(replace(replace(replace(replace(COALESCE(mac_address, ''),
    ':', ''), '-', ''), '.', ''), ' ', '')));
"""

DEVICE_OPTICAL_MODULES_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_optical_modules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    interface_name TEXT NOT NULL,
    rx_power TEXT,
    tx_power TEXT,
    temperature TEXT,
    voltage TEXT,
    bias_current TEXT,
    module_model TEXT,
    module_serial_number TEXT,
    module_vendor TEXT,
    wavelength TEXT,
    transmission_distance TEXT,
    connector_type TEXT,
    device_vendor TEXT,
    device_reported_status TEXT,
    threshold_source TEXT,
    transceiver_mode TEXT,
    vendor_part_number TEXT,
    vendor_revision TEXT,
    vendor_serial_number TEXT,
    rx_low_alarm TEXT,
    rx_high_alarm TEXT,
    tx_low_alarm TEXT,
    tx_high_alarm TEXT,
    rx_low_warning TEXT,
    rx_high_warning TEXT,
    tx_low_warning TEXT,
    tx_high_warning TEXT,
    status TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    previous_collected_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_device_optical_modules_device_interface
    ON device_optical_modules(device_uuid, interface_name);
"""

DEVICE_LLDP_NEIGHBORS_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_lldp_neighbors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    local_interface TEXT NOT NULL,
    scope TEXT,
    chassis_type TEXT,
    chassis_id TEXT,
    neighbor_sysname TEXT,
    neighbor_mac TEXT,
    port_id_type TEXT,
    neighbor_interface TEXT,
    neighbor_ip TEXT,
    holdtime INTEGER,
    ttl INTEGER,
    port_description TEXT,
    system_description TEXT,
    system_capabilities TEXT,
    pvid INTEGER,
    operational_mau TEXT,
    max_frame_size INTEGER,
    neighbor_device_uuid TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    previous_collected_at TEXT NOT NULL DEFAULT '',
    neighbor_present INTEGER NOT NULL DEFAULT 1,
    last_poll_at TEXT NOT NULL DEFAULT '',
    first_missing_at TEXT NOT NULL DEFAULT '',
    recovered_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_device_lldp_neighbors_device
    ON device_lldp_neighbors(device_uuid, local_interface);
CREATE INDEX IF NOT EXISTS idx_device_lldp_neighbors_neighbor_mac_norm
    ON device_lldp_neighbors(lower(replace(replace(replace(neighbor_mac, ':', ''),
    '-', ''), '.', '')))
    WHERE neighbor_present = 1;
"""

DEVICE_FACTS_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_facts_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    sysname TEXT,
    model TEXT,
    serial_number TEXT,
    mac_address TEXT,
    software_version TEXT,
    bootrom_version TEXT,
    vendor TEXT,
    uptime TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT,
    created_at TEXT NOT NULL
);
"""

DEVICE_INTERFACES_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_interfaces_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    interface_name TEXT NOT NULL,
    link_status TEXT,
    admin_status TEXT,
    physical_status TEXT,
    protocol_status TEXT,
    media_attribute TEXT,
    media_type TEXT,
    category TEXT,
    speed TEXT,
    duplex TEXT,
    interface_type TEXT,
    port_status TEXT,
    port_mode TEXT,
    pvid TEXT,
    native_vlan TEXT,
    tagged_vlans TEXT,
    untagged_vlans TEXT,
    pvid_source TEXT,
    pvid_verified INTEGER,
    vlan_config_status TEXT,
    vlan_config_collected_at TEXT,
    vlan_warnings TEXT,
    description TEXT,
    ip_address TEXT,
    mac_address TEXT,
    vlan TEXT,
    last_change TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT,
    created_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change'
);
CREATE INDEX IF NOT EXISTS idx_device_interfaces_history_device_interface_time
    ON device_interfaces_history(device_uuid, interface_name, collected_at DESC, id DESC);
"""

DEVICE_INTERFACE_BOUNDED_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_interface_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO device_interface_retention_meta(key, value)
VALUES ('authority', 'legacy');
"""

DEVICE_OPTICAL_MODULES_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_optical_modules_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    interface_name TEXT NOT NULL,
    rx_power TEXT,
    tx_power TEXT,
    temperature TEXT,
    voltage TEXT,
    bias_current TEXT,
    module_model TEXT,
    module_serial_number TEXT,
    module_vendor TEXT,
    wavelength TEXT,
    transmission_distance TEXT,
    connector_type TEXT,
    device_vendor TEXT,
    device_reported_status TEXT,
    threshold_source TEXT,
    transceiver_mode TEXT,
    vendor_part_number TEXT,
    vendor_revision TEXT,
    vendor_serial_number TEXT,
    rx_low_alarm TEXT,
    rx_high_alarm TEXT,
    tx_low_alarm TEXT,
    tx_high_alarm TEXT,
    rx_low_warning TEXT,
    rx_high_warning TEXT,
    tx_low_warning TEXT,
    tx_high_warning TEXT,
    status TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT,
    created_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change'
);
CREATE INDEX IF NOT EXISTS idx_device_optical_history_device_interface_time
    ON device_optical_modules_history(device_uuid, interface_name, collected_at DESC, id DESC);
"""

DEVICE_LLDP_NEIGHBORS_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_lldp_neighbors_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    local_interface TEXT NOT NULL,
    scope TEXT,
    chassis_type TEXT,
    chassis_id TEXT,
    neighbor_sysname TEXT,
    neighbor_mac TEXT,
    port_id_type TEXT,
    neighbor_interface TEXT,
    neighbor_ip TEXT,
    holdtime INTEGER,
    ttl INTEGER,
    port_description TEXT,
    system_description TEXT,
    system_capabilities TEXT,
    pvid INTEGER,
    operational_mau TEXT,
    max_frame_size INTEGER,
    neighbor_device_uuid TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT,
    created_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change'
);
CREATE INDEX IF NOT EXISTS idx_device_lldp_history_device_interface_time
    ON device_lldp_neighbors_history(device_uuid, local_interface, collected_at DESC, id DESC);
"""

DEVICE_LLDP_BOUNDED_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_lldp_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO device_lldp_retention_meta(key, value)
VALUES ('authority', 'legacy');
"""

DEVICE_LLDP_CHASSIS_BINDINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_lldp_chassis_bindings (
    chassis_type TEXT NOT NULL,
    chassis_value TEXT NOT NULL,
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE CASCADE,
    PRIMARY KEY (chassis_type, chassis_value, device_uuid)
);
"""

DEVICE_OPTICAL_BOUNDED_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_optical_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO device_optical_retention_meta(key, value)
VALUES ('authority', 'legacy');
"""

AC_AP_SUMMARY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_ap_summary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL UNIQUE,
    total_aps INTEGER,
    online_aps INTEGER,
    offline_aps INTEGER,
    total_ap_licenses INTEGER,
    local_ap_licenses INTEGER,
    remaining_local_ap_licenses INTEGER,
    cpu_usage TEXT,
    cpu_5s INTEGER,
    cpu_1m INTEGER,
    cpu_5m INTEGER,
    memory_usage TEXT,
    memory_total INTEGER,
    memory_used INTEGER,
    memory_free INTEGER,
    memory_free_ratio REAL,
    model TEXT,
    serial_number TEXT,
    software_version TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL
);
"""

AC_FIT_AP_RESOURCES_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_resources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    apid TEXT,
    ap_ip TEXT,
    ap_mac TEXT,
    model TEXT,
    serial_number TEXT,
    serial_identity_key TEXT,
    state TEXT,
    state_raw TEXT,
    state_display TEXT,
    group_name TEXT,
    online_time TEXT,
    connection_ip TEXT,
    connection_state TEXT,
    connection_time TEXT,
    site_key TEXT,
    connection_record_raw_time TEXT,
    connection_record_resolved_time TEXT,
    connection_record_collected_at TEXT,
    site TEXT,
    mileage TEXT,
    location_note TEXT,
    direction TEXT,
    rid1_status TEXT,
    rid1_mode TEXT,
    rid1_band TEXT,
    rid1_channel TEXT,
    rid1_bandwidth TEXT,
    rid1_usage TEXT,
    rid1_tx_power TEXT,
    rid1_clients INTEGER,
    rid2_status TEXT,
    rid2_mode TEXT,
    rid2_band TEXT,
    rid2_channel TEXT,
    rid2_bandwidth TEXT,
    rid2_usage TEXT,
    rid2_tx_power TEXT,
    rid2_clients INTEGER,
    rid3_status TEXT,
    rid3_mode TEXT,
    rid3_band TEXT,
    rid3_channel TEXT,
    rid3_bandwidth TEXT,
    rid3_usage TEXT,
    rid3_tx_power TEXT,
    rid3_clients INTEGER,
    rid1_bbssid TEXT,
    rid2_bbssid TEXT,
    rid3_bbssid TEXT,
    lldp_neighbor TEXT,
    lldp_source TEXT,
    lldp_confidence INTEGER,
    lldp_collected_at TEXT,
    lldp_local_interface TEXT,
    lldp_local_interface_normalized TEXT,
    lldp_neighbor_name TEXT,
    lldp_neighbor_mac TEXT,
    lldp_neighbor_mac_normalized TEXT,
    lldp_neighbor_interface TEXT,
    lldp_match_status TEXT,
    optical_interface TEXT,
    optical_interface_normalized TEXT,
    optical_rx_power REAL,
    optical_tx_power REAL,
    optical_collected_at TEXT,
    optical_match_status TEXT,
    ap_optical_power TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(ac_device_uuid, ap_uuid)
);
"""

RAIL_AP_ENGINEERING_READ_VIEW = """
CREATE VIEW IF NOT EXISTS rail_ap_engineering_read AS
SELECT id, ap_uuid, ap_name, site_name, station_id, station_override_enabled, station_override_source, belong_type, belong_section, section_start_station, section_end_station, yard_name, area_name, mileage, location_note, direction, created_at, updated_at FROM rail_ap_engineering
UNION ALL
SELECT id, ap_uuid, ap_name, site_name, station_id, station_override_enabled, station_override_source, belong_type, belong_section, section_start_station, section_end_station, yard_name, area_name, mileage, location_note, direction, created_at, updated_at FROM ac_fit_ap_metadata legacy
WHERE NOT EXISTS (SELECT 1 FROM rail_ap_engineering r WHERE r.ap_uuid = legacy.ap_uuid);
"""

AC_FIT_AP_METADATA_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_metadata (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ap_uuid TEXT NOT NULL UNIQUE,
    ap_name TEXT,
    site_name TEXT,
    station_id TEXT NOT NULL DEFAULT '',
    station_override_enabled INTEGER NOT NULL DEFAULT 0,
    station_override_source TEXT NOT NULL DEFAULT '',
    belong_type TEXT,
    belong_section TEXT,
    section_start_station TEXT,
    section_end_station TEXT,
    yard_name TEXT,
    area_name TEXT,
    mileage TEXT,
    location_note TEXT,
    direction TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

AC_FIT_AP_DETAILS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_details (
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    ap_group_name TEXT,
    backup_type TEXT,
    ready_for_switchover TEXT,
    system_uptime TEXT,
    region_code TEXT,
    region_code_lock TEXT,
    hardware_version TEXT,
    software_version TEXT,
    boot_version TEXT,
    map_file TEXT,
    forwarding_mode TEXT,
    power_level TEXT,
    power_info TEXT,
    capwap_data_tunnel_status TEXT,
    discovery_type TEXT,
    last_reboot_reason TEXT,
    latest_ip_address TEXT,
    current_ac_ip TEXT,
    tunnel_down_reason TEXT,
    connection_count TEXT,
    control_tunnel_encryption_state TEXT,
    data_tunnel_encryption_state TEXT,
    remote_configuration TEXT,
    energy_saving_level TEXT,
    ap_type TEXT,
    extra_fields_json TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(ac_device_uuid, ap_uuid)
);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_details_ac ON ac_fit_ap_details(ac_device_uuid, updated_at DESC);
"""

AC_FIT_AP_RADIO_DETAILS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_radio_details (
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    radio_id INTEGER NOT NULL,
    base_bssid TEXT,
    state TEXT,
    radio_type TEXT,
    antenna_type TEXT,
    channel_bandwidth TEXT,
    operating_bandwidth TEXT,
    secondary_channel_mode TEXT,
    mimo TEXT,
    channel TEXT,
    channel_mode TEXT,
    channel_usage TEXT,
    max_power TEXT,
    noise_floor TEXT,
    distance TEXT,
    beacon_interval TEXT,
    protection_mode TEXT,
    twt_negotiation TEXT,
    radar_detect TEXT,
    extra_fields_json TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(ac_device_uuid, ap_uuid, radio_id)
);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_radio_details_ap ON ac_fit_ap_radio_details(ac_device_uuid, ap_uuid, radio_id);
"""

AC_FIT_AP_RESOURCE_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_resource_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    ap_mac TEXT,
    ap_ip TEXT,
    serial_number TEXT,
    state_raw TEXT,
    state_display TEXT,
    site_name TEXT,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_resource_history_ac_time
    ON ac_fit_ap_resource_history(ac_device_uuid, collected_at DESC, id DESC);
"""

AP_EXTENSION_POINTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ap_extension_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT,
    line_name TEXT,
    system_type TEXT,
    network_domain TEXT,
    belong_type TEXT,
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT,
    section_id TEXT NOT NULL DEFAULT '',
    section_name TEXT,
    section_start_station TEXT,
    section_end_station TEXT,
    yard_name TEXT,
    area_name TEXT,
    line_side TEXT,
    direction TEXT,
    location_class TEXT NOT NULL DEFAULT 'MAINLINE',
    participates_in_mainline INTEGER NOT NULL DEFAULT 1,
    location_class_source TEXT NOT NULL DEFAULT 'DEFAULT_MAINLINE',
    mileage_text TEXT,
    mileage_m REAL,
    distance_to_prev_m REAL,
    ap_point_code TEXT,
    ap_name TEXT,
    ap_vendor TEXT,
    ap_mac_norm TEXT,
    ap_mac_display TEXT,
    curve_radius_m REAL,
    curve_start_text TEXT,
    curve_start_m REAL,
    curve_end_text TEXT,
    curve_end_m REAL,
    curve_flag INTEGER DEFAULT 0,
    curve_impact_level TEXT,
    interval_risk_level TEXT,
    interval_risk_reason TEXT,
    install_scene TEXT,
    power_station TEXT,
    power_distribution TEXT,
    fiber_access_station TEXT,
    fiber_distribution TEXT,
    uplink_switch TEXT,
    uplink_port TEXT,
    optical_port TEXT,
    location_desc TEXT,
    remark TEXT,
    source_file TEXT,
    source_sheet TEXT,
    source_row INTEGER,
    import_batch_id TEXT,
    raw_payload_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ap_extension_points_mac
    ON ap_extension_points(ap_mac_norm);
CREATE INDEX IF NOT EXISTS idx_ap_extension_points_station
    ON ap_extension_points(station_name, line_side, mileage_m);
CREATE INDEX IF NOT EXISTS idx_ap_extension_points_section
    ON ap_extension_points(section_name);
CREATE INDEX IF NOT EXISTS idx_ap_extension_points_name
    ON ap_extension_points(ap_name);
"""

AP_EXTENSION_IMPORT_BATCHES_SCHEMA = """
CREATE TABLE IF NOT EXISTS ap_extension_import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT,
    source_file TEXT,
    template_type TEXT,
    system_type TEXT,
    network_domain TEXT,
    import_time TEXT NOT NULL,
    total_rows INTEGER DEFAULT 0,
    success_rows INTEGER DEFAULT 0,
    updated_rows INTEGER DEFAULT 0,
    skipped_rows INTEGER DEFAULT 0,
    error_rows INTEGER DEFAULT 0,
    operator TEXT,
    remark TEXT
);
"""

AC_FIT_AP_UNAUTHENTICATED_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_unauthenticated (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_name TEXT,
    apid TEXT,
    state TEXT,
    state_raw TEXT,
    state_display TEXT,
    model TEXT,
    serial_number TEXT,
    dev_type TEXT,
    work_mode TEXT,
    ap_mac TEXT,
    site_key TEXT,
    inferred_ap_mac TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    collected_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_unauth_ac
    ON ac_fit_ap_unauthenticated(ac_device_uuid);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_unauth_serial
    ON ac_fit_ap_unauthenticated(serial_number);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_unauth_mac
    ON ac_fit_ap_unauthenticated(inferred_ap_mac);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_unauth_name
    ON ac_fit_ap_unauthenticated(ap_name);
"""

AC_FIT_AP_UNAUTHENTICATED_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_unauthenticated_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_name TEXT,
    apid TEXT,
    state TEXT,
    state_raw TEXT,
    state_display TEXT,
    model TEXT,
    serial_number TEXT,
    dev_type TEXT,
    work_mode TEXT,
    ap_mac TEXT,
    site_key TEXT,
    inferred_ap_mac TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    collected_at TEXT NOT NULL,
    updated_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_unauth_history_ac
    ON ac_fit_ap_unauthenticated_history(ac_device_uuid, collected_at);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_unauth_history_serial
    ON ac_fit_ap_unauthenticated_history(serial_number);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_unauth_history_mac
    ON ac_fit_ap_unauthenticated_history(inferred_ap_mac);
"""

AC_FIT_AP_UNAUTHENTICATED_SUMMARY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_unauthenticated_summary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL UNIQUE,
    total_aps INTEGER,
    connected_aps INTEGER,
    connected_manual_aps INTEGER,
    connected_auto_aps INTEGER,
    connected_common_aps INTEGER,
    connected_wtus INTEGER,
    inside_aps INTEGER,
    maximum_supported_aps INTEGER,
    remaining_aps INTEGER,
    total_ap_licenses INTEGER,
    local_ap_licenses INTEGER,
    server_ap_licenses INTEGER,
    remaining_local_ap_licenses INTEGER,
    sync_ap_licenses INTEGER,
    snapshot_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    collected_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

AC_FIT_AP_OPTICAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_optical (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL,
    ap_mac TEXT,
    ap_ip TEXT,
    site TEXT,
    lldp_neighbor TEXT,
    lldp_source TEXT,
    lldp_confidence INTEGER,
    lldp_collected_at TEXT,
    lldp_local_interface TEXT,
    lldp_local_interface_normalized TEXT,
    lldp_neighbor_name TEXT,
    lldp_neighbor_mac TEXT,
    lldp_neighbor_mac_normalized TEXT,
    lldp_neighbor_interface TEXT,
    lldp_match_status TEXT,
    neighbor_interface TEXT,
    neighbor_mac TEXT,
    neighbor_device_name TEXT,
    optical_interface TEXT,
    optical_interface_normalized TEXT,
    link_match_status TEXT,
    source TEXT,
    neighbor_name TEXT,
    neighbor_rx_power TEXT,
    interface_name TEXT,
    temperature TEXT,
    voltage TEXT,
    bias_current TEXT,
    tx_power TEXT,
    rx_power TEXT,
    rx_low_alarm TEXT,
    rx_high_alarm TEXT,
    tx_low_alarm TEXT,
    tx_high_alarm TEXT,
    rx_low_warning TEXT,
    rx_high_warning TEXT,
    tx_low_warning TEXT,
    tx_high_warning TEXT,
    optical_alarm_status TEXT,
    status TEXT,
    error_message TEXT,
    module_model TEXT,
    module_serial_number TEXT,
    module_vendor TEXT,
    wavelength TEXT,
    transmission_distance TEXT,
    connector_type TEXT,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_optical_mac_lookup
    ON ac_fit_ap_optical(
        replace(replace(replace(lower(COALESCE(ap_mac, '')), ':', ''), '-', ''), ' ', '')
    );
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_optical_ac_name_id
    ON ac_fit_ap_optical(ac_device_uuid, ap_name, id);
CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_optical_ac_ap_id
    ON ac_fit_ap_optical(ac_device_uuid, ap_uuid, id);
"""

AC_STATION_AP_CAPACITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_station_ap_capacity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_name TEXT NOT NULL UNIQUE,
    ap_total INTEGER NOT NULL,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT
);
"""

AC_TRACKSIDE_AP_PLAN_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_trackside_ap_plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,
    station_id TEXT NOT NULL DEFAULT '',
    sequence_no INTEGER NOT NULL DEFAULT 0,
    planning_order INTEGER,
    station_name TEXT NOT NULL,
    ap_count INTEGER NOT NULL DEFAULT 0,
    ap_start_address TEXT,
    subnet_mask TEXT NOT NULL DEFAULT '',
    mask_length INTEGER,
    ap_gateway TEXT,
    management_vlan INTEGER,
    ap_management_vlans TEXT NOT NULL,
    remark TEXT,
    sort_order INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(mode, station_name),
    CHECK (sequence_no >= 0),
    CHECK (management_vlan IS NULL OR management_vlan BETWEEN 1 AND 4094)
);
"""

AC_TRACKSIDE_AP_PLAN_SETTINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_trackside_ap_plan_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

AP_MANAGEMENT_VLAN_PLANNING_SCHEMA = """
CREATE TABLE IF NOT EXISTS rail_ap_vlan_plans (
    line_id TEXT PRIMARY KEY,
    planning_mode TEXT NOT NULL,
    auto_group_station_count INTEGER NOT NULL DEFAULT 1,
    address_allocation_strategy TEXT NOT NULL DEFAULT 'station_then_point',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (planning_mode IN ('line_single', 'station_independent', 'station_grouped')),
    CHECK (auto_group_station_count BETWEEN 1 AND 4),
    CHECK (revision >= 1)
);
"""

AP_MANAGEMENT_VLAN_GROUP_SCHEMA = """
CREATE TABLE IF NOT EXISTS rail_ap_vlan_groups (
    group_id TEXT PRIMARY KEY,
    line_id TEXT NOT NULL,
    group_code TEXT NOT NULL,
    group_name TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    management_vlan INTEGER,
    legacy_management_vlans TEXT NOT NULL DEFAULT '',
    network_address TEXT NOT NULL DEFAULT '',
    prefix_length INTEGER,
    subnet_mask TEXT NOT NULL DEFAULT '',
    default_gateway TEXT NOT NULL DEFAULT '',
    ap_start_ip TEXT NOT NULL DEFAULT '',
    ap_end_ip TEXT NOT NULL DEFAULT '',
    address_allocation_strategy TEXT NOT NULL DEFAULT 'station_then_point',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (line_id) REFERENCES rail_ap_vlan_plans(line_id) ON DELETE CASCADE,
    UNIQUE (line_id, group_code),
    UNIQUE (line_id, sequence),
    CHECK (management_vlan IS NULL OR management_vlan BETWEEN 1 AND 4094),
    CHECK (prefix_length IS NULL OR prefix_length BETWEEN 0 AND 32)
);
CREATE INDEX IF NOT EXISTS idx_rail_ap_vlan_groups_line_sequence
    ON rail_ap_vlan_groups(line_id, sequence);
"""

AP_MANAGEMENT_VLAN_GROUP_MEMBER_SCHEMA = """
CREATE TABLE IF NOT EXISTS rail_ap_vlan_group_members (
    group_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    station_name TEXT NOT NULL,
    station_sequence INTEGER NOT NULL,
    ap_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (group_id, station_id),
    FOREIGN KEY (group_id) REFERENCES rail_ap_vlan_groups(group_id) ON DELETE CASCADE,
    UNIQUE (station_id),
    CHECK (ap_count >= 0)
);
CREATE INDEX IF NOT EXISTS idx_rail_ap_vlan_members_station_name
    ON rail_ap_vlan_group_members(station_name);
"""

AP_MANAGEMENT_VLAN_ASSIGNMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS rail_ap_vlan_assignments (
    assignment_id TEXT PRIMARY KEY,
    assignment_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (group_id) REFERENCES rail_ap_vlan_groups(group_id) ON DELETE CASCADE,
    UNIQUE (assignment_type, target_id),
    CHECK (assignment_type IN ('section_default', 'interval_default', 'ap_override'))
);
CREATE INDEX IF NOT EXISTS idx_rail_ap_vlan_assignments_target
    ON rail_ap_vlan_assignments(target_id);
"""

AP_MANAGEMENT_VLAN_ALLOCATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS rail_ap_vlan_allocations (
    ap_id TEXT PRIMARY KEY,
    ap_name TEXT NOT NULL DEFAULT '',
    point_code TEXT NOT NULL DEFAULT '',
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT NOT NULL DEFAULT '',
    section_name TEXT NOT NULL DEFAULT '',
    group_id TEXT NOT NULL,
    planned_ip TEXT NOT NULL,
    allocation_order INTEGER NOT NULL,
    is_manual INTEGER NOT NULL DEFAULT 0,
    is_locked INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    group_source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (group_id) REFERENCES rail_ap_vlan_groups(group_id) ON DELETE CASCADE,
    CHECK (is_manual IN (0, 1)),
    CHECK (is_locked IN (0, 1))
);
CREATE INDEX IF NOT EXISTS idx_rail_ap_vlan_allocations_group_order
    ON rail_ap_vlan_allocations(group_id, allocation_order);
"""

AC_STATION_ONLINE_SUMMARY_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_station_online_summary_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_name TEXT NOT NULL,
    ap_total INTEGER NOT NULL,
    online_count INTEGER NOT NULL,
    offline_count INTEGER NOT NULL,
    online_rate TEXT,
    remark TEXT,
    collected_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

CURRENT_RECENT10_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_fact_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS device_fact_recent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_device_fact_recent_key_time
    ON device_fact_recent(device_uuid, changed_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS fit_ap_resource_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fit_ap_resource_recent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_resource_recent_key_time
    ON fit_ap_resource_recent(ac_device_uuid, ap_uuid, changed_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS fit_ap_unauthenticated_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fit_ap_unauthenticated_recent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    identity_key TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_unauth_recent_key_time
    ON fit_ap_unauthenticated_recent(ac_device_uuid, identity_key, changed_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS station_online_summary_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS station_online_summary_current (
    site_name TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS station_online_summary_recent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_name TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_station_online_summary_recent_key_time
    ON station_online_summary_recent(site_name, changed_at DESC, id DESC);

INSERT OR IGNORE INTO device_fact_retention_meta(key, value)
VALUES ('authority', 'bounded_v1');
INSERT OR IGNORE INTO fit_ap_resource_retention_meta(key, value)
VALUES ('authority', 'bounded_v1');
INSERT OR IGNORE INTO fit_ap_unauthenticated_retention_meta(key, value)
VALUES ('authority', 'bounded_v1');
INSERT OR IGNORE INTO station_online_summary_retention_meta(key, value)
VALUES ('authority', 'bounded_v1');
"""

AC_FIT_AP_OPTICAL_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_optical_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    ap_mac TEXT,
    ap_ip TEXT,
    site TEXT,
    lldp_neighbor TEXT,
    lldp_local_interface TEXT,
    lldp_local_interface_normalized TEXT,
    lldp_neighbor_name TEXT,
    lldp_neighbor_mac TEXT,
    lldp_neighbor_mac_normalized TEXT,
    lldp_neighbor_interface TEXT,
    link_match_status TEXT,
    source TEXT,
    session_id TEXT,
    neighbor_interface TEXT,
    neighbor_mac TEXT,
    neighbor_device_name TEXT,
    neighbor_rx_power TEXT,
    interface_name TEXT,
    temperature TEXT,
    voltage TEXT,
    bias_current TEXT,
    tx_power TEXT,
    rx_power TEXT,
    rx_low_alarm TEXT,
    rx_high_alarm TEXT,
    tx_low_alarm TEXT,
    tx_high_alarm TEXT,
    rx_low_warning TEXT,
    rx_high_warning TEXT,
    tx_low_warning TEXT,
    tx_high_warning TEXT,
    optical_alarm_status TEXT,
    status TEXT,
    error_message TEXT,
    module_model TEXT,
    module_serial_number TEXT,
    module_vendor TEXT,
    wavelength TEXT,
    transmission_distance TEXT,
    connector_type TEXT,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_optical_history_ap_time
    ON ac_fit_ap_optical_history(ap_uuid, collected_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_fit_ap_optical_history_ac_ap_time
    ON ac_fit_ap_optical_history(ac_device_uuid, ap_uuid, collected_at DESC, id DESC);
"""

AC_FIT_AP_LLDP_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_lldp_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    ap_mac TEXT,
    source TEXT,
    local_interface TEXT,
    local_interface_normalized TEXT,
    lldp_neighbor TEXT,
    neighbor_interface TEXT,
    neighbor_mac TEXT,
    neighbor_mac_normalized TEXT,
    neighbor_device_name TEXT,
    neighbor_name TEXT,
    session_id TEXT,
    is_changed INTEGER DEFAULT 1,
    conflict_flag INTEGER DEFAULT 0,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_lldp_history_ap_time
    ON ac_fit_ap_lldp_history(ap_uuid, collected_at DESC, id DESC);
"""

FIT_AP_LLDP_BOUNDED_SCHEMA = """
CREATE TABLE IF NOT EXISTS fit_ap_lldp_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO fit_ap_lldp_retention_meta(key, value)
VALUES ('authority', 'legacy');

CREATE TABLE IF NOT EXISTS fit_ap_lldp_current (
    resource_key TEXT NOT NULL,
    ac_device_uuid TEXT NOT NULL DEFAULT '',
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    lldp_confidence INTEGER NOT NULL DEFAULT 0,
    local_interface TEXT NOT NULL DEFAULT '',
    local_interface_normalized TEXT NOT NULL DEFAULT '',
    lldp_neighbor TEXT NOT NULL DEFAULT '',
    neighbor_interface TEXT NOT NULL DEFAULT '',
    neighbor_interface_normalized TEXT NOT NULL DEFAULT '',
    neighbor_mac TEXT NOT NULL DEFAULT '',
    neighbor_mac_normalized TEXT NOT NULL DEFAULT '',
    neighbor_device_name TEXT NOT NULL DEFAULT '',
    neighbor_name TEXT NOT NULL DEFAULT '',
    lldp_match_status TEXT NOT NULL DEFAULT '',
    conflict_flag INTEGER NOT NULL DEFAULT 0,
    collected_at TEXT NOT NULL DEFAULT '',
    collect_run_uuid TEXT NOT NULL DEFAULT '',
    raw_log_path TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(ac_device_uuid, ap_uuid)
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_lldp_current_mac
    ON fit_ap_lldp_current(ap_mac_normalized);
CREATE INDEX IF NOT EXISTS idx_fit_ap_lldp_current_interface
    ON fit_ap_lldp_current(local_interface_normalized);

CREATE TABLE IF NOT EXISTS fit_ap_lldp_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_key TEXT NOT NULL,
    ac_device_uuid TEXT NOT NULL DEFAULT '',
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    lldp_confidence INTEGER NOT NULL DEFAULT 0,
    local_interface TEXT NOT NULL DEFAULT '',
    local_interface_normalized TEXT NOT NULL DEFAULT '',
    lldp_neighbor TEXT NOT NULL DEFAULT '',
    neighbor_interface TEXT NOT NULL DEFAULT '',
    neighbor_interface_normalized TEXT NOT NULL DEFAULT '',
    neighbor_mac TEXT NOT NULL DEFAULT '',
    neighbor_mac_normalized TEXT NOT NULL DEFAULT '',
    neighbor_device_name TEXT NOT NULL DEFAULT '',
    neighbor_name TEXT NOT NULL DEFAULT '',
    lldp_match_status TEXT NOT NULL DEFAULT '',
    conflict_flag INTEGER NOT NULL DEFAULT 0,
    collected_at TEXT NOT NULL DEFAULT '',
    collect_run_uuid TEXT NOT NULL DEFAULT '',
    raw_log_path TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL DEFAULT '',
    source_revision TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_lldp_history_resource_time
    ON fit_ap_lldp_history(resource_key, changed_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_fit_ap_lldp_history_ap_time
    ON fit_ap_lldp_history(ap_uuid, changed_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_fit_ap_lldp_history_ac_resource_time
    ON fit_ap_lldp_history(ac_device_uuid, resource_key, changed_at DESC, id DESC);
"""

OPTICAL_BOUNDED_SCHEMA = """
CREATE TABLE IF NOT EXISTS optical_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO optical_retention_meta(key, value)
VALUES ('authority', 'bounded_v1');

CREATE TABLE IF NOT EXISTS optical_current (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    side TEXT NOT NULL,
    switch_device_id TEXT NOT NULL DEFAULT '',
    switch_name TEXT NOT NULL DEFAULT '',
    switch_interface TEXT NOT NULL DEFAULT '',
    rx_dbm TEXT NOT NULL DEFAULT '',
    tx_dbm TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unknown',
    source TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source_revision TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    previous_collected_at TEXT NOT NULL DEFAULT '',
    last_changed_at TEXT NOT NULL DEFAULT '',
    endpoint_id TEXT NOT NULL DEFAULT '',
    UNIQUE(site_id, ap_identity, side),
    CHECK (side IN ('AP', 'SWITCH'))
);
CREATE INDEX IF NOT EXISTS idx_optical_current_ap
    ON optical_current(site_id, ap_identity, side);
CREATE INDEX IF NOT EXISTS idx_optical_current_status
    ON optical_current(site_id, status, side);
CREATE INDEX IF NOT EXISTS idx_optical_current_ap_uuid
    ON optical_current(ap_uuid, site_id, side);

CREATE TABLE IF NOT EXISTS optical_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    side TEXT NOT NULL,
    switch_device_id TEXT NOT NULL DEFAULT '',
    switch_name TEXT NOT NULL DEFAULT '',
    switch_interface TEXT NOT NULL DEFAULT '',
    rx_dbm TEXT NOT NULL DEFAULT '',
    tx_dbm TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unknown',
    source TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source_revision TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL DEFAULT '',
    endpoint_id TEXT NOT NULL DEFAULT '',
    CHECK (side IN ('AP', 'SWITCH'))
);
CREATE INDEX IF NOT EXISTS idx_optical_history_resource_time
    ON optical_history(site_id, ap_identity, side, changed_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_optical_history_ap_uuid
    ON optical_history(ap_uuid, changed_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS ap_optical_treatment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    ap_id TEXT NOT NULL DEFAULT '',
    section_name TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT '',
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT NOT NULL DEFAULT '',
    switch_device_id TEXT NOT NULL DEFAULT '',
    switch_name TEXT NOT NULL DEFAULT '',
    switch_interface TEXT NOT NULL DEFAULT '',
    first_detected_at TEXT NOT NULL DEFAULT '',
    last_abnormal_at TEXT NOT NULL DEFAULT '',
    first_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    first_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    current_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    current_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    current_ap_tx_dbm TEXT NOT NULL DEFAULT '',
    current_switch_tx_dbm TEXT NOT NULL DEFAULT '',
    recovered_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    recovered_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    first_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    current_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    current_ap_status TEXT NOT NULL DEFAULT 'unknown',
    current_switch_status TEXT NOT NULL DEFAULT 'unknown',
    current_status TEXT NOT NULL DEFAULT 'ABNORMAL',
    treatment_status TEXT NOT NULL DEFAULT 'PENDING',
    first_resolved_at TEXT NOT NULL DEFAULT '',
    last_resolved_at TEXT NOT NULL DEFAULT '',
    recurrence_count INTEGER NOT NULL DEFAULT 0,
    last_collected_at TEXT NOT NULL DEFAULT '',
    remark TEXT NOT NULL DEFAULT '',
    source_revision TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE(site_id, ap_identity)
);
CREATE INDEX IF NOT EXISTS idx_ap_optical_treatment_status
    ON ap_optical_treatment(site_id, current_status, treatment_status);

CREATE TABLE IF NOT EXISTS ap_optical_treatment_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_uuid TEXT NOT NULL UNIQUE,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    ap_id TEXT NOT NULL DEFAULT '',
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT NOT NULL DEFAULT '',
    section_name TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT '',
    first_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    worst_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    last_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    switch_device_id TEXT NOT NULL DEFAULT '',
    switch_name TEXT NOT NULL DEFAULT '',
    switch_interface TEXT NOT NULL DEFAULT '',
    issue_type TEXT NOT NULL DEFAULT '',
    initial_severity TEXT NOT NULL DEFAULT '',
    worst_severity TEXT NOT NULL DEFAULT '',
    first_detected_at TEXT NOT NULL DEFAULT '',
    last_abnormal_at TEXT NOT NULL DEFAULT '',
    resolved_at TEXT NOT NULL DEFAULT '',
    first_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    worst_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    recovered_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    first_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    worst_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    recovered_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    first_rx_dbm TEXT NOT NULL DEFAULT '',
    worst_rx_dbm TEXT NOT NULL DEFAULT '',
    recovered_rx_dbm TEXT NOT NULL DEFAULT '',
    event_status TEXT NOT NULL DEFAULT 'OPEN'
        CHECK (event_status IN ('OPEN', 'RESOLVED')),
    treatment_status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (treatment_status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'IGNORED')),
    remark TEXT NOT NULL DEFAULT '',
    source_revision_first TEXT NOT NULL DEFAULT '',
    source_revision_last TEXT NOT NULL DEFAULT '',
    backfill_key TEXT NOT NULL DEFAULT '',
    backfill_source TEXT NOT NULL DEFAULT '',
    evidence_quality TEXT NOT NULL DEFAULT 'RUNTIME',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    last_observation_fingerprint TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ap_optical_treatment_events_identity_time
    ON ap_optical_treatment_events(site_id, ap_identity, first_detected_at, id);
CREATE INDEX IF NOT EXISTS idx_ap_optical_treatment_events_status
    ON ap_optical_treatment_events(site_id, event_status);
CREATE INDEX IF NOT EXISTS idx_ap_optical_treatment_events_treatment
    ON ap_optical_treatment_events(site_id, treatment_status);
CREATE INDEX IF NOT EXISTS idx_ap_optical_treatment_events_ap_uuid
    ON ap_optical_treatment_events(ap_uuid);
CREATE INDEX IF NOT EXISTS idx_ap_optical_treatment_events_serial
    ON ap_optical_treatment_events(serial_number);
CREATE INDEX IF NOT EXISTS idx_ap_optical_treatment_events_switch
    ON ap_optical_treatment_events(switch_device_id, switch_interface);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ap_optical_treatment_events_backfill_key
    ON ap_optical_treatment_events(site_id, backfill_key)
    WHERE trim(backfill_key) <> '';
CREATE UNIQUE INDEX IF NOT EXISTS idx_ap_optical_treatment_events_one_open
    ON ap_optical_treatment_events(site_id, ap_identity)
    WHERE event_status = 'OPEN';

CREATE TABLE IF NOT EXISTS trackside_ap_optical_lifecycle (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    optical_interface TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('ACTIVE', 'RECOVERED')),
    first_attenuation_at TEXT NOT NULL DEFAULT '',
    last_attenuation_at TEXT NOT NULL DEFAULT '',
    last_recovered_at TEXT NOT NULL DEFAULT '',
    severity TEXT NOT NULL DEFAULT '',
    threshold_dbm TEXT NOT NULL DEFAULT '',
    threshold_basis TEXT NOT NULL DEFAULT '',
    current_rx_dbm TEXT NOT NULL DEFAULT '',
    device_uid TEXT NOT NULL DEFAULT '',
    device_name TEXT NOT NULL DEFAULT '',
    interface_identity TEXT NOT NULL DEFAULT '',
    source_revision TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE(site_id, ap_uuid, optical_interface)
);
CREATE INDEX IF NOT EXISTS idx_trackside_ap_optical_lifecycle_status
    ON trackside_ap_optical_lifecycle(site_id, status);
CREATE INDEX IF NOT EXISTS idx_trackside_ap_optical_lifecycle_ap
    ON trackside_ap_optical_lifecycle(site_id, ap_uuid, optical_interface);
CREATE INDEX IF NOT EXISTS idx_trackside_ap_optical_lifecycle_device
    ON trackside_ap_optical_lifecycle(site_id, device_uid, optical_interface);
"""

AC_FIT_AP_RADIO_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ac_fit_ap_radio_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    rid INTEGER,
    status TEXT,
    mode TEXT,
    band TEXT,
    channel TEXT,
    bandwidth TEXT,
    usage TEXT,
    tx_power TEXT,
    clients INTEGER,
    bbssid TEXT,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_radio_history_ap_time
    ON ac_fit_ap_radio_history(ap_uuid, collected_at DESC, id DESC);
"""

FIT_AP_RADIO_BOUNDED_SCHEMA = """
CREATE TABLE IF NOT EXISTS fit_ap_radio_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO fit_ap_radio_retention_meta(key, value)
VALUES ('authority', 'legacy');

CREATE TABLE IF NOT EXISTS fit_ap_radio_current (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    radio_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT '',
    band TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    bandwidth TEXT NOT NULL DEFAULT '',
    usage TEXT NOT NULL DEFAULT '',
    tx_power TEXT NOT NULL DEFAULT '',
    clients INTEGER,
    bbssid TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source_revision TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE(site_id, ap_identity, radio_id)
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_radio_current_ap
    ON fit_ap_radio_current(site_id, ap_identity, radio_id);

CREATE TABLE IF NOT EXISTS fit_ap_radio_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    radio_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT '',
    band TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    bandwidth TEXT NOT NULL DEFAULT '',
    usage TEXT NOT NULL DEFAULT '',
    tx_power TEXT NOT NULL DEFAULT '',
    clients INTEGER,
    bbssid TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source_revision TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_fit_ap_radio_history_key_time
    ON fit_ap_radio_history(site_id, ap_identity, radio_id, changed_at DESC, id DESC);
"""

AP_ENTITIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS ap_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ap_uuid TEXT NOT NULL UNIQUE,
    site_id TEXT,
    site_key TEXT,
    ac_device_uuid TEXT,
    ap_name TEXT,
    ap_mac TEXT,
    ap_id TEXT,
    ap_ip TEXT,
    serial_number TEXT,
    serial_identity_key TEXT,
    model TEXT,
    group_name TEXT,
    mode TEXT,
    state TEXT,
    state_raw TEXT,
    state_display TEXT,
    station TEXT,
    milestone TEXT,
    direction TEXT,
    location_note TEXT,
    first_seen_at TEXT,
    last_seen_at TEXT,
    last_online_at TEXT,
    last_resource_update_at TEXT,
    connection_state TEXT,
    connection_record_raw_time TEXT,
    connection_record_resolved_time TEXT,
    connection_record_collected_at TEXT,
    last_online_time TEXT,
    offline_time TEXT,
    last_state_change_at TEXT,
    last_connection_record_seen_at TEXT,
    connection_reonline_count INTEGER NOT NULL DEFAULT 0,
    is_offline INTEGER DEFAULT 0,
    source TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ap_entities_site_mac
    ON ap_entities(site_id, ap_mac)
    WHERE ap_mac IS NOT NULL AND trim(ap_mac) != '';
DROP INDEX IF EXISTS idx_ap_entities_site_ac_apid;
DROP INDEX IF EXISTS idx_ap_entities_site_ac_name;
CREATE INDEX IF NOT EXISTS idx_ap_entities_site_ac_apid_lookup
    ON ap_entities(site_id, ac_device_uuid, ap_id);
CREATE INDEX IF NOT EXISTS idx_ap_entities_site_ac_name_lookup
    ON ap_entities(site_id, ac_device_uuid, ap_name);
"""

AP_IDENTITY_INDEX_SCHEMA = """
CREATE TABLE IF NOT EXISTS ap_identity_entities (
    entity_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL DEFAULT 'current',
    effective_ap_name TEXT,
    effective_ap_mac_key TEXT,
    effective_ap_mac_display TEXT,
    effective_station TEXT,
    effective_section TEXT,
    effective_point_code TEXT,
    effective_serial_number TEXT,
    effective_location TEXT,
    effective_mileage TEXT,
    effective_direction TEXT,
    effective_belong_type TEXT,
    station_source TEXT NOT NULL DEFAULT 'unresolved',
    section_source TEXT NOT NULL DEFAULT 'unresolved',
    location_source TEXT NOT NULL DEFAULT 'unresolved',
    mileage_source TEXT NOT NULL DEFAULT 'unresolved',
    direction_source TEXT NOT NULL DEFAULT 'unresolved',
    belong_type_source TEXT NOT NULL DEFAULT 'unresolved',
    topology_warning TEXT,
    ac_ap_uuid TEXT,
    ac_device_uuid TEXT,
    ac_ap_name TEXT,
    ac_ap_mac_key TEXT,
    ac_station TEXT,
    ac_section TEXT,
    ac_updated_at TEXT,
    base_record_id TEXT,
    base_ap_name TEXT,
    base_ap_mac_key TEXT,
    base_station TEXT,
    base_section TEXT,
    base_updated_at TEXT,
    effective_source TEXT NOT NULL,
    identity_status TEXT NOT NULL,
    data_quality_warning TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ap_identity_entities_site_name
    ON ap_identity_entities(site_id, effective_ap_name);
CREATE INDEX IF NOT EXISTS idx_ap_identity_entities_site_mac
    ON ap_identity_entities(site_id, effective_ap_mac_key);
CREATE INDEX IF NOT EXISTS idx_ap_identity_entities_site_station
    ON ap_identity_entities(site_id, effective_station);
CREATE INDEX IF NOT EXISTS idx_ap_identity_entities_ac_ap_uuid
    ON ap_identity_entities(ac_ap_uuid);

CREATE TABLE IF NOT EXISTS ap_identity_mac_aliases (
    alias_id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL DEFAULT 'current',
    entity_id TEXT NOT NULL,
    mac_key TEXT NOT NULL,
    mac_display TEXT NOT NULL,
    alias_type TEXT NOT NULL,
    source TEXT NOT NULL,
    match_priority INTEGER NOT NULL,
    confidence INTEGER NOT NULL,
    radio_id INTEGER,
    derivation_rule TEXT,
    is_exact INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(entity_id) REFERENCES ap_identity_entities(entity_id) ON DELETE CASCADE,
    UNIQUE(site_id, entity_id, mac_key, alias_type, source)
);
CREATE INDEX IF NOT EXISTS idx_ap_identity_mac_alias_lookup
    ON ap_identity_mac_aliases(site_id, mac_key, is_active, match_priority DESC);

CREATE TABLE IF NOT EXISTS ap_identity_h3c_prefixes (
    prefix_id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL DEFAULT 'current',
    entity_id TEXT NOT NULL,
    base_mac_key TEXT NOT NULL,
    prefix_key TEXT NOT NULL,
    prefix_bits INTEGER NOT NULL DEFAULT 36,
    derivation_rule TEXT NOT NULL,
    source TEXT NOT NULL,
    match_priority INTEGER NOT NULL,
    confidence INTEGER NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(entity_id) REFERENCES ap_identity_entities(entity_id) ON DELETE CASCADE,
    UNIQUE(site_id, entity_id, base_mac_key, prefix_bits, source)
);
CREATE INDEX IF NOT EXISTS idx_ap_identity_h3c_prefix_lookup
    ON ap_identity_h3c_prefixes(
        site_id,
        prefix_bits,
        prefix_key,
        is_active,
        match_priority DESC
    );

CREATE TABLE IF NOT EXISTS ap_identity_conflicts (
    conflict_id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL DEFAULT 'current',
    entity_id TEXT NOT NULL,
    conflict_type TEXT NOT NULL,
    ac_value TEXT,
    base_value TEXT,
    effective_source TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    resolved_at TEXT,
    details_json TEXT,
    FOREIGN KEY(entity_id) REFERENCES ap_identity_entities(entity_id) ON DELETE CASCADE,
    UNIQUE(site_id, entity_id, conflict_type)
);
CREATE INDEX IF NOT EXISTS idx_ap_identity_conflicts_site_active
    ON ap_identity_conflicts(site_id, resolved_at, conflict_type);

CREATE TABLE IF NOT EXISTS ap_identity_index_state (
    site_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 0,
    source_revision INTEGER NOT NULL DEFAULT -1,
    base_record_count INTEGER NOT NULL DEFAULT 0,
    ac_record_count INTEGER NOT NULL DEFAULT 0,
    entity_count INTEGER NOT NULL DEFAULT 0,
    alias_count INTEGER NOT NULL DEFAULT 0,
    prefix_count INTEGER NOT NULL DEFAULT 0,
    conflict_count INTEGER NOT NULL DEFAULT 0,
    actual_radio_alias_count INTEGER NOT NULL DEFAULT 0,
    actual_bssid_alias_count INTEGER NOT NULL DEFAULT 0,
    actual_bbssid_alias_count INTEGER NOT NULL DEFAULT 0,
    derived_alias_count INTEGER NOT NULL DEFAULT 0,
    ambiguous_alias_count INTEGER NOT NULL DEFAULT 0,
    build_duration_ms REAL NOT NULL DEFAULT 0,
    diagnostics_json TEXT,
    build_reason TEXT,
    built_at TEXT NOT NULL
);
INSERT OR IGNORE INTO ap_identity_index_state (
    site_id, revision, base_record_count, ac_record_count,
    entity_count, alias_count, prefix_count, conflict_count,
    build_reason, built_at
)
VALUES ('current', 0, 0, 0, 0, 0, 0, 0, 'schema_initialized', '');

CREATE TABLE IF NOT EXISTS ap_identity_radio_evidence (
    ap_uuid TEXT NOT NULL,
    rid INTEGER NOT NULL,
    bbssid TEXT NOT NULL,
    collected_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(ap_uuid, rid)
);
"""

AP_RESOURCE_SNAPSHOTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ap_resource_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_uuid TEXT NOT NULL UNIQUE,
    ap_uuid TEXT NOT NULL,
    ac_device_uuid TEXT,
    collected_at TEXT,
    ap_name TEXT,
    ap_mac TEXT,
    ap_id TEXT,
    ap_ip TEXT,
    serial_number TEXT,
    model TEXT,
    group_name TEXT,
    state TEXT,
    state_raw TEXT,
    online_time TEXT,
    clients TEXT,
    mode TEXT,
    station TEXT,
    raw_source_type TEXT,
    created_at TEXT NOT NULL
);
"""


def _ap_identity_source_revision_schema(*, include_legacy_ap_metadata: bool = True) -> str:
    tables = (
        "ap_extension_points",
        "ac_fit_ap_resources",
        "ap_identity_radio_evidence",
        "ac_fit_ap_metadata",
        "rail_ap_engineering",
        "ap_entities",
        "ac_fit_ap_optical",
        "trackside_ap_view_cache",
    )
    statements = [
        """
CREATE TABLE IF NOT EXISTS ap_identity_source_state (
    site_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
INSERT OR IGNORE INTO ap_identity_source_state(site_id, revision, updated_at)
VALUES ('current', 0, '');
"""
    ]
    for table in tables:
        if table == "ac_fit_ap_metadata" and not include_legacy_ap_metadata:
            continue
        safe_name = table.replace("_", "")
        for action in ("INSERT", "UPDATE", "DELETE"):
            statements.append(
                f"""
CREATE TRIGGER IF NOT EXISTS trg_ap_identity_source_{safe_name}_{action.lower()}
AFTER {action} ON {table}
BEGIN
    UPDATE ap_identity_source_state
    SET revision = revision + 1,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE site_id = 'current';
END;
"""
            )
    statements.append(
        """
DROP TRIGGER IF EXISTS trg_ap_identity_source_acfitapradiohistory_insert;
DROP TRIGGER IF EXISTS trg_ap_identity_source_acfitapradiohistory_update;
DROP TRIGGER IF EXISTS trg_ap_identity_source_acfitapradiohistory_delete;
DROP TRIGGER IF EXISTS trg_ap_identity_source_acfitaplldphistory_insert;
DROP TRIGGER IF EXISTS trg_ap_identity_source_acfitaplldphistory_update;
DROP TRIGGER IF EXISTS trg_ap_identity_source_acfitaplldphistory_delete;

DROP TRIGGER IF EXISTS trg_ap_identity_source_devices_insert;
DROP TRIGGER IF EXISTS trg_ap_identity_source_devices_update;
DROP TRIGGER IF EXISTS trg_ap_identity_source_devices_delete;
DROP TRIGGER IF EXISTS trg_ap_identity_source_devicefacts_insert;
DROP TRIGGER IF EXISTS trg_ap_identity_source_devicefacts_update;
DROP TRIGGER IF EXISTS trg_ap_identity_source_devicefacts_delete;

CREATE TRIGGER trg_ap_identity_source_devices_insert
AFTER INSERT ON devices
WHEN EXISTS (
    SELECT 1
    FROM ac_fit_ap_resources
    WHERE ac_device_uuid = NEW.device_uuid
)
BEGIN
    UPDATE ap_identity_source_state
    SET revision = revision + 1,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE site_id = 'current';
END;

CREATE TRIGGER trg_ap_identity_source_devices_update
AFTER UPDATE OF device_uuid, device_vendor, station_id, station, device_type, group_id, work_scope_status ON devices
WHEN EXISTS (
    SELECT 1
    FROM ac_fit_ap_resources
    WHERE ac_device_uuid IN (OLD.device_uuid, NEW.device_uuid)
)
BEGIN
    UPDATE ap_identity_source_state
    SET revision = revision + 1,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE site_id = 'current';
END;

CREATE TRIGGER trg_ap_identity_source_devices_delete
AFTER DELETE ON devices
WHEN EXISTS (
    SELECT 1
    FROM ac_fit_ap_resources
    WHERE ac_device_uuid = OLD.device_uuid
)
BEGIN
    UPDATE ap_identity_source_state
    SET revision = revision + 1,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE site_id = 'current';
END;

DROP TRIGGER IF EXISTS trg_ap_identity_source_device_lldp_neighbors_insert;
DROP TRIGGER IF EXISTS trg_ap_identity_source_device_lldp_neighbors_update;
DROP TRIGGER IF EXISTS trg_ap_identity_source_device_lldp_neighbors_delete;

CREATE TRIGGER trg_ap_identity_source_device_lldp_neighbors_insert
AFTER INSERT ON device_lldp_neighbors
BEGIN
    UPDATE ap_identity_source_state
    SET revision = revision + 1,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE site_id = 'current';
END;

CREATE TRIGGER trg_ap_identity_source_device_lldp_neighbors_update
AFTER UPDATE ON device_lldp_neighbors
BEGIN
    UPDATE ap_identity_source_state
    SET revision = revision + 1,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE site_id = 'current';
END;

CREATE TRIGGER trg_ap_identity_source_device_lldp_neighbors_delete
AFTER DELETE ON device_lldp_neighbors
BEGIN
    UPDATE ap_identity_source_state
    SET revision = revision + 1,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE site_id = 'current';
END;
"""
    )
    return "\n".join(statements)

AP_LLDP_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ap_lldp_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    history_uuid TEXT NOT NULL UNIQUE,
    ap_uuid TEXT NOT NULL,
    ap_mac TEXT,
    ap_name TEXT,
    serial_number TEXT,
    neighbor_switch_uuid TEXT,
    neighbor_switch_name TEXT,
    neighbor_switch_sysname TEXT,
    neighbor_switch_ip TEXT,
    neighbor_interface TEXT,
    collected_at TEXT,
    source_device_uuid TEXT,
    is_latest INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ap_lldp_history_latest
    ON ap_lldp_history(ap_uuid, is_latest, collected_at);
"""

AP_OPTICAL_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ap_optical_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    history_uuid TEXT NOT NULL UNIQUE,
    ap_uuid TEXT NOT NULL,
    side TEXT,
    device_uuid TEXT,
    interface_name TEXT,
    rx_power TEXT,
    tx_power TEXT,
    alarm_status TEXT,
    collected_at TEXT,
    data_source TEXT,
    is_latest INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ap_optical_history_latest
    ON ap_optical_history(ap_uuid, side, is_latest, collected_at);
"""

TRACKSIDE_AP_VIEW_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS trackside_ap_view_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_uuid TEXT NOT NULL UNIQUE,
    site_id TEXT,
    station TEXT,
    switch_uuid TEXT,
    switch_name TEXT,
    switch_sysname TEXT,
    interface_name TEXT,
    port_type TEXT,
    port_description TEXT,
    pvid TEXT,
    vlan_list TEXT,
    switch_rx_power TEXT,
    switch_alarm_status TEXT,
    ap_uuid TEXT,
    ap_name TEXT,
    ap_mac TEXT,
    ap_rx_power TEXT,
    ap_alarm_status TEXT,
    ap_state TEXT,
    last_collected_at TEXT,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_trackside_ap_view_cache_interface
    ON trackside_ap_view_cache(site_id, switch_uuid, interface_name);
"""

DEVICE_GROUPS_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    name TEXT NOT NULL,
    sort_order INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(site_id, name)
);
"""

CONFIG_SNAPSHOTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS config_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER,
    device_uuid TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    type TEXT NOT NULL,
    file_path TEXT NOT NULL UNIQUE,
    hash TEXT NOT NULL,
    raw_log_path TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_config_snapshots_device_time
ON config_snapshots(device_uuid, timestamp DESC, id DESC, type);
"""


def _normalized_trackside_ap_location_class(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    aliases = {
        "MAINLINE": "MAINLINE",
        "正线": "MAINLINE",
        "DEPOT": "DEPOT",
        "车辆段": "DEPOT",
        "场段": "DEPOT",
        "PARKING_YARD": "PARKING_YARD",
        "PARKING_LOT": "PARKING_YARD",
        "停车场": "PARKING_YARD",
        "STABLING": "STABLING",
        "STORAGE_TRACK": "STABLING",
        "存车线": "STABLING",
        "DEPOT_CONNECTION": "DEPOT_CONNECTION",
        "出入段线": "DEPOT_CONNECTION",
        "出段线": "DEPOT_CONNECTION",
        "入段线": "DEPOT_CONNECTION",
        "TEST_TRACK": "TEST_TRACK",
        "试车线": "TEST_TRACK",
        "NON_MAINLINE": "NON_MAINLINE",
        "非正线": "NON_MAINLINE",
        "UNKNOWN": "UNKNOWN",
        "未知": "UNKNOWN",
    }
    return aliases.get(text.upper(), aliases.get(text, "UNKNOWN"))


def _legacy_trackside_ap_location_class(row: dict[str, object]) -> str:
    belong_type = str(row.get("belong_type") or "").strip()
    explicit = _normalized_trackside_ap_location_class(belong_type)
    if belong_type.casefold() in {
        "depot",
        "parking_yard",
        "parking_lot",
        "stabling",
        "storage_track",
        "depot_connection",
        "test_track",
        "non_mainline",
    }:
        return explicit
    text = " ".join(
        str(row.get(field) or "").strip()
        for field in (
            "yard_name",
            "area_name",
            "station_name",
            "section_name",
            "install_scene",
            "location_desc",
        )
    )
    if any(token in text for token in ("出入段线", "出段线", "入段线", "出场线", "入场线")):
        return "DEPOT_CONNECTION"
    if "试车线" in text:
        return "TEST_TRACK"
    if "存车线" in text or "存车场" in text:
        return "STABLING"
    if "停车场" in text:
        return "PARKING_YARD"
    if "车辆段" in text:
        return "DEPOT"
    if "非正线" in text:
        return "NON_MAINLINE"
    return "MAINLINE"


class Database:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.exists()

    def connect(self) -> sqlite3.Connection:
        connection = connect_sqlite(self.path, foreign_keys=True)
        startup_profile().increment("sqlite_connection_open")
        return connection

    def connect_readonly(self) -> sqlite3.Connection:
        """Open an existing database through SQLite's read-only URI mode.

        Read endpoints must not create a missing database or accidentally
        acquire a write transaction while projecting legacy data.
        """
        if not self.path.is_file():
            raise sqlite3.OperationalError(f"unable to open database file: {self.path}")
        uri = f"{self.path.resolve().as_uri()}?mode=ro"
        from netconsole.core.performance_profiling import ProfilingConnection

        connection = sqlite3.connect(
            uri,
            uri=True,
            timeout=DEFAULT_SQLITE_TIMEOUT_SECONDS,
            factory=ProfilingConnection,
        )
        connection.row_factory = sqlite3.Row
        configure_sqlite_connection(
            connection,
            busy_timeout_ms=DEFAULT_SQLITE_BUSY_TIMEOUT_MS,
            foreign_keys=True,
        )
        connection.execute("PRAGMA query_only = ON")
        startup_profile().increment("sqlite_readonly_connection_open")
        return connection

    def initialize(self, *, startup_policy: str = "default") -> None:
        if startup_policy not in {"default", "production_safe"}:
            raise ValueError(f"unknown database startup policy: {startup_policy}")
        with _database_initialize_lock(self.path):
            existed = self.exists()
            conn: sqlite3.Connection | None = None
            stage = "connect"
            backup_path: Path | None = None
            schema_version_before = ""
            address_migration = False
            classification_migration = False
            identity_schema_migration = False
            fit_ap_entity_resource_scope_migration = False
            trackside_ap_location_migration = False
            trackside_ap_optical_lifecycle_migration = False
            rail_base_identity_migration = False
            device_deletion_policy_migration = False
            maintenance_required = True
            initialize_started = monotonic()
            profiler = startup_profile()

            def set_stage(value: str) -> None:
                nonlocal stage
                stage = value
                profiler.mark(f"devices.database_initialize.{value}")

            try:
                profiler.mark(
                    "devices.database_initialize.start",
                    existed=existed,
                    startup_policy=startup_policy,
                )
                set_stage("connect")
                if startup_policy == "production_safe" and not existed:
                    raise DatabaseMaintenanceRequiredError(
                        "Production startup requires an existing canonical database"
                    )
                conn = self.connect()
                set_stage("configure")
                if existed:
                    set_stage("inspect")
                    schema_version_before = self._safe_schema_version(conn)
                    address_migration = self._requires_device_address_migration(conn)
                    classification_migration = self._requires_device_classification_migration(
                        conn
                    )
                    identity_schema_migration = self._requires_ap_identity_schema_migration(
                        conn
                    )
                    fit_ap_entity_resource_scope_migration = (
                        self._requires_fit_ap_serial_unique_migration(conn)
                    )
                    trackside_ap_location_migration = (
                        self._requires_trackside_ap_location_migration(conn)
                    )
                    trackside_ap_optical_lifecycle_migration = not self._table_exists(
                        conn, "trackside_ap_optical_lifecycle"
                    )
                    rail_base_identity_migration = (
                        self._requires_rail_base_identity_migration(conn)
                    )
                    rail_version = (
                        conn.execute(
                            "SELECT value FROM schema_metadata "
                            "WHERE key='rail_infrastructure_schema_version'"
                        ).fetchone()
                        if self._table_exists(conn, "schema_metadata")
                        else None
                    )
                    device_deletion_policy_migration = (
                        not rail_version
                        or str(rail_version[0]) != RAIL_INFRASTRUCTURE_SCHEMA_VERSION
                    )
                    maintenance_required = (
                        schema_version_before != CURRENT_SCHEMA_VERSION
                        or address_migration
                        or classification_migration
                        or identity_schema_migration
                        or fit_ap_entity_resource_scope_migration
                        or trackside_ap_location_migration
                        or trackside_ap_optical_lifecycle_migration
                        or rail_base_identity_migration
                        or device_deletion_policy_migration
                        or self._requires_legacy_schema_compatibility_repair(conn)
                        or self._requires_device_credential_state_repair(conn)
                    )
                    if not maintenance_required:
                        mode = "fast_path"
                        rail_version = conn.execute(
                            "SELECT value FROM schema_metadata WHERE key='rail_infrastructure_schema_version'"
                        ).fetchone()
                        if rail_version and rail_version[0] not in {
                            "1",
                            "2",
                            "3",
                            RAIL_INFRASTRUCTURE_SCHEMA_VERSION,
                        }:
                            raise DatabaseMaintenanceRequiredError("Unsupported rail infrastructure schema version")
                        if startup_policy == "default" and (
                            not rail_version
                            or rail_version[0] != RAIL_INFRASTRUCTURE_SCHEMA_VERSION
                            or any(
                                not self._table_exists(conn, table) for table in RAIL_INFRASTRUCTURE_TABLES
                            )
                        ):
                            set_stage("rail_infrastructure_schema")
                            with conn:
                                conn.execute("BEGIN IMMEDIATE")
                                _execute_sql_script_in_transaction(conn, rail_infrastructure_schema(retain_device_projection=not self._device_engineering_retired(conn)))
                                if conn.execute("PRAGMA foreign_key_check").fetchone():
                                    raise sqlite3.IntegrityError("rail infrastructure migration foreign key check failed")
                                if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                                    raise sqlite3.IntegrityError("rail infrastructure migration integrity check failed")
                            mode = "rail_infrastructure_additive"
                        self._log_startup_maintenance(
                            mode=mode,
                            elapsed_ms=(monotonic() - initialize_started) * 1000,
                            checkpoint=False,
                        )
                        return
                    if startup_policy == "production_safe" and not (
                        schema_version_before == CURRENT_SCHEMA_VERSION
                        and self._production_safe_identity_schema_transition(
                            conn,
                            identity_schema_migration=identity_schema_migration,
                            address_migration=address_migration,
                            classification_migration=classification_migration,
                            fit_ap_entity_resource_scope_migration=(
                                fit_ap_entity_resource_scope_migration
                            ),
                            trackside_ap_location_migration=trackside_ap_location_migration,
                            rail_base_identity_migration=rail_base_identity_migration,
                        )
                    ):
                        raise DatabaseMaintenanceRequiredError(
                            "Production startup requires explicit database maintenance"
                        )
                    if (
                        address_migration
                        or classification_migration
                        or fit_ap_entity_resource_scope_migration
                        or trackside_ap_location_migration
                        or trackside_ap_optical_lifecycle_migration
                        or rail_base_identity_migration
                        or device_deletion_policy_migration
                    ):
                        set_stage("backup")
                        backup_path = self._backup_before_device_migration(
                            conn,
                            "device-deletion-policy"
                            if device_deletion_policy_migration
                            else "primary-address"
                            if address_migration
                            else "work-scope-status"
                            if classification_migration
                            else "fit-ap-entity-resource-scope"
                            if fit_ap_entity_resource_scope_migration
                            else "trackside-ap-location"
                            if trackside_ap_location_migration
                            else "trackside-ap-optical-lifecycle"
                            if trackside_ap_optical_lifecycle_migration
                            else "rail-base-identity-relations",
                        )
                initialize_sqlite_wal(conn)
                set_stage("schema")
                schema_scripts = (
                    self._schema_scripts_for_existing_database(conn)
                    if existed
                    else self._all_schema_scripts(include_legacy_ap_metadata=False, retain_device_projection=False)
                )
                conn.execute("BEGIN IMMEDIATE")
                had_lldp_incidents = self._table_exists(conn, "device_lldp_incidents")
                self._prepare_legacy_schema_compatibility(conn)
                for schema_script in schema_scripts:
                    _execute_sql_script_in_transaction(conn, schema_script)
                set_stage("additive_updates")
                self._apply_additive_schema_updates(conn)
                if existed and not had_lldp_incidents:
                    set_stage("lldp_incident_backfill")
                    site_id = self.path.parent.parent.name or self.path.parent.name
                    backfill_missing_incidents(conn, site_id)
                if self._table_exists(conn, "ac_fit_ap_metadata"):
                    conn.execute(RAIL_AP_ENGINEERING_READ_VIEW)
                set_stage("fit_ap_entity_resource_scope_migration")
                self._apply_fit_ap_serial_unique_migration(conn)
                set_stage("ap_identity_radio_evidence_backfill")
                self._backfill_ap_identity_radio_evidence(conn)
                set_stage("ap_optical_treatment_serial_backfill")
                self._backfill_ap_optical_treatment_serial_numbers(conn)
                set_stage("trackside_ap_optical_lifecycle_backfill")
                self._backfill_trackside_ap_optical_lifecycle(conn)
                set_stage("rail_base_master_identity_backfill")
                self._backfill_rail_base_master_ids(conn)
                set_stage("classification_validation")
                self._validate_device_classification_migration(conn)
                set_stage("trackside_ap_location_validation")
                self._validate_trackside_ap_location_migration(conn)
                set_stage("rail_base_identity_validation")
                self._validate_rail_base_identity_migration(conn)
                set_stage("ap_vlan_reference_migration")
                self._migrate_trackside_ap_vlan_allocation_references(conn)
                set_stage("credential_state_repair")
                repair_device_credential_states(conn)
                set_stage("integrity_check")
                requires_integrity_check = (
                    not existed
                    or address_migration
                    or classification_migration
                    or identity_schema_migration
                    or fit_ap_entity_resource_scope_migration
                    or trackside_ap_location_migration
                    or trackside_ap_optical_lifecycle_migration
                    or rail_base_identity_migration
                    or device_deletion_policy_migration
                    or schema_version_before != CURRENT_SCHEMA_VERSION
                )
                if requires_integrity_check:
                    self._assert_integrity(conn, "设备数据库迁移后完整性校验失败")
                set_stage("schema_version")
                if not existed:
                    # Only new empty stores enter the split domain model here.
                    conn.execute("DROP INDEX IF EXISTS idx_devices_station_id")
                    conn.execute("DROP INDEX IF EXISTS idx_devices_project_phase")
                    for table, fields in (
                        ("devices", ("station", "station_id", "project_phase")),
                        ("ac_fit_ap_resources", ("mileage", "location_note", "direction")),
                        ("ap_entities", ("milestone", "location_note", "direction")),
                    ):
                        for field in fields:
                            if self._column_exists(conn, table, field):
                                conn.execute(f"ALTER TABLE {table} DROP COLUMN {field}")
                    conn.executemany(
                        "INSERT INTO schema_metadata(key,value,created_at,updated_at) "
                        "VALUES (?,'1',datetime('now'),datetime('now'))",
                        [(k,) for k in ("legacy_device_engineering_retired", "legacy_ap_metadata_retired")],
                    )
                self._write_schema_version(conn)
                set_stage("commit")
                conn.commit()
                # 初始化阶段产生的 WAL 必须在 Backend 对外提供只读 API 前落盘；
                # 否则首个 GET 关闭连接时可能触发延迟 checkpoint，表现为只读请求改写数据库文件。
                set_stage("checkpoint")
                self._checkpoint_wal(conn)
                if existed and (
                    address_migration
                    or classification_migration
                    or fit_ap_entity_resource_scope_migration
                    or trackside_ap_location_migration
                    or trackside_ap_optical_lifecycle_migration
                    or rail_base_identity_migration
                    or device_deletion_policy_migration
                ):
                    self._log_migration_completed(
                        schema_version_before=schema_version_before,
                        backup_path=backup_path,
                        address_migration=address_migration,
                        classification_migration=classification_migration,
                        fit_ap_entity_resource_scope_migration=fit_ap_entity_resource_scope_migration,
                        trackside_ap_location_migration=(
                            trackside_ap_location_migration
                        ),
                        trackside_ap_optical_lifecycle_migration=(
                            trackside_ap_optical_lifecycle_migration
                        ),
                        rail_base_identity_migration=rail_base_identity_migration,
                        legacy_operation_status_counts=(
                            self._legacy_operation_status_counts(conn)
                            if classification_migration
                            else {}
                        ),
                    )
                self._log_startup_maintenance(
                    mode="maintenance",
                    elapsed_ms=(monotonic() - initialize_started) * 1000,
                    checkpoint=True,
                )
            except Exception as exc:
                if conn is not None:
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
                self._log_initialize_failure(
                    exc,
                    conn=conn,
                    stage=stage,
                    backup_path=backup_path,
                    schema_version_before=schema_version_before,
                )
                raise
            finally:
                if conn is not None:
                    conn.close()

    def _production_safe_identity_schema_transition(
        self,
        conn: sqlite3.Connection,
        *,
        identity_schema_migration: bool,
        address_migration: bool,
        classification_migration: bool,
        fit_ap_entity_resource_scope_migration: bool,
        trackside_ap_location_migration: bool,
        rail_base_identity_migration: bool,
    ) -> bool:
        """Allow only empty-source, additive Identity schema bootstrap at startup."""

        if not identity_schema_migration or any(
            (
                address_migration,
                classification_migration,
                fit_ap_entity_resource_scope_migration,
                trackside_ap_location_migration,
                rail_base_identity_migration,
                self._requires_legacy_schema_compatibility_repair(conn),
                self._requires_device_credential_state_repair(conn),
            )
        ):
            return False
        for table in (
            "ap_extension_points",
            "ac_fit_ap_resources",
            "ap_entities",
            "trackside_ap_view_cache",
            "ac_fit_ap_radio_history",
            "ac_fit_ap_lldp_history",
        ):
            if self._table_exists(conn, table) and conn.execute(
                f"SELECT 1 FROM {self._quote_identifier(table)} LIMIT 1"
            ).fetchone():
                return False
        return True

    def _schema_scripts_for_existing_database(self, conn: sqlite3.Connection) -> tuple[str, ...]:
        if not self._table_exists(conn, "schema_metadata"):
            raise DatabaseSchemaMismatchError(self._schema_mismatch_message())
        retired_ap_metadata = conn.execute(
            "SELECT 1 FROM schema_metadata WHERE key='legacy_ap_metadata_retired' AND value='1'"
        ).fetchone() is not None
        if (
            self._schema_version(conn) == CURRENT_SCHEMA_VERSION
            and not self._requires_device_address_migration(conn)
        ):
            return self._all_schema_scripts(include_legacy_ap_metadata=not retired_ap_metadata, retain_device_projection=not self._device_engineering_retired(conn))
        self._assert_additive_update_safe(conn)
        return self._all_schema_scripts(
            include_legacy_ap_metadata=not retired_ap_metadata,
            retain_device_projection=not self._device_engineering_retired(conn),
            include_device_address_index=not self._requires_device_address_migration(
                conn
            )
        )

    def _assert_additive_update_safe(self, conn: sqlite3.Connection) -> None:
        required_tables = {
            "devices",
            "device_groups",
            "ac_fit_ap_resources",
            "ap_entities",
            "schema_metadata",
        }
        missing = sorted(table for table in required_tables if not self._table_exists(conn, table))
        if missing:
            raise DatabaseSchemaMismatchError(self._schema_mismatch_message())

    def _prepare_legacy_schema_compatibility(self, conn: sqlite3.Connection) -> None:
        """Repair only empty, clearly incomplete legacy tables before triggers/indexes run."""

        legacy_tables = (
            (
                "ac_fit_ap_resources",
                {"ac_device_uuid", "ap_uuid"},
                AC_FIT_AP_RESOURCES_SCHEMA,
            ),
            ("ap_entities", {"ap_uuid"}, AP_ENTITIES_SCHEMA),
        )
        for table_name, required, target_schema in legacy_tables:
            if not self._table_exists(conn, table_name):
                continue
            columns = {
                str(row["name"])
                for row in conn.execute(
                    f"PRAGMA table_info({self._quote_identifier(table_name)})"
                ).fetchall()
            }
            if required.issubset(columns):
                continue
            if table_name == "ac_fit_ap_resources":
                row = conn.execute(
                    "SELECT COUNT(*) AS count FROM ac_fit_ap_resources"
                ).fetchone()
            else:
                row = conn.execute(
                    f"SELECT COUNT(*) AS count FROM {self._quote_identifier(table_name)}"
                ).fetchone()
            if row is None or int(row["count"] or 0) != 0:
                if table_name == "ac_fit_ap_resources":
                    raise DatabaseSchemaMismatchError(
                        "旧 ac_fit_ap_resources 表缺少身份字段，且包含数据，拒绝无损迁移"
                    )
                raise DatabaseSchemaMismatchError(
                    f"旧 {table_name} 表缺少身份字段，且包含数据，拒绝无损迁移"
                )
            if table_name == "ac_fit_ap_resources":
                conn.execute("DROP TABLE ac_fit_ap_resources")
            else:
                conn.execute(
                    "DROP " + "TABLE " + self._quote_identifier(table_name)
                )
            _execute_sql_script_in_transaction(conn, target_schema)

    def _requires_legacy_schema_compatibility_repair(
        self, conn: sqlite3.Connection
    ) -> bool:
        for table_name, required in (
            ("ac_fit_ap_resources", {"ac_device_uuid", "ap_uuid"}),
            ("ap_entities", {"ap_uuid"}),
        ):
            if not self._table_exists(conn, table_name):
                return True
            columns = {
                str(row["name"])
                for row in conn.execute(
                    f"PRAGMA table_info({self._quote_identifier(table_name)})"
                ).fetchall()
            }
            if not required.issubset(columns):
                return True
        return False

    @staticmethod
    def _requires_device_credential_state_repair(conn: sqlite3.Connection) -> bool:
        if not Database._table_exists(conn, "device_credential_states"):
            return True
        rows = conn.execute(
            "SELECT device_uuid, credential_field FROM device_credential_states "
            "WHERE status = 'needs_reentry'"
        ).fetchall()
        if not rows or not Database._table_exists(conn, "devices"):
            return False
        device_uuids = {str(row["device_uuid"] or "") for row in rows}
        device_columns = {
            str(row["name"]) for row in conn.execute("PRAGMA table_info(devices)")
        }
        selected = [
            field
            for field in (
                "device_uuid",
                "username",
                "password",
                "ssh_username",
                "ssh_password",
                "telnet_username",
                "telnet_password",
                "tunnel1_username",
                "tunnel1_password",
                "tunnel2_username",
                "tunnel2_password",
                "snmp_ro_community",
            )
            if field in device_columns
        ]
        if "device_uuid" not in selected:
            return False
        placeholders = ", ".join("?" for _ in device_uuids)
        device_rows = conn.execute(
            f"SELECT {', '.join(selected)} FROM devices "
            f"WHERE device_uuid IN ({placeholders})",
            tuple(device_uuids),
        ).fetchall()
        values_by_uuid = {
            str(row["device_uuid"] or ""): dict(row) for row in device_rows
        }
        return any(
            credential_is_complete(
                values_by_uuid.get(str(row["device_uuid"] or ""), {}),
                str(row["credential_field"] or ""),
            )
            for row in rows
        )

    @staticmethod
    def _checkpoint_wal(conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def _apply_additive_schema_updates(self, conn: sqlite3.Connection) -> None:
        for column, definition in (
            ("actor", "TEXT"),
            ("actor_source", "TEXT NOT NULL DEFAULT 'unavailable'"),
        ):
            if not self._column_exists(conn, "device_lldp_incident_actions", column):
                conn.execute(f"ALTER TABLE device_lldp_incident_actions ADD COLUMN {column} {definition}")

        if self._requires_device_address_migration(conn):
            self._apply_device_address_migration(conn)

        interface_retention_columns = {
            "site_id": "TEXT NOT NULL DEFAULT ''",
            "state_json": "TEXT NOT NULL DEFAULT '{}'",
            "state_fingerprint": "TEXT NOT NULL DEFAULT ''",
            "first_seen_at": "TEXT NOT NULL DEFAULT ''",
            "last_seen_at": "TEXT NOT NULL DEFAULT ''",
            "changed_at": "TEXT",
            "source_revision": "TEXT NOT NULL DEFAULT ''",
        }
        for column, definition in interface_retention_columns.items():
            if self._table_exists(conn, "device_interfaces") and not self._column_exists(
                conn, "device_interfaces", column
            ):
                conn.execute(
                    f"ALTER TABLE device_interfaces ADD COLUMN {column} {definition}"
                )
            if self._table_exists(conn, "device_interfaces_history") and not self._column_exists(
                conn, "device_interfaces_history", column
            ):
                conn.execute(
                    f"ALTER TABLE device_interfaces_history ADD COLUMN {column} {definition}"
                )
        interface_history_columns = {
            "previous_state_json": "TEXT NOT NULL DEFAULT '{}'",
            "change_kind": "TEXT NOT NULL DEFAULT 'change'",
        }
        for column, definition in interface_history_columns.items():
            if self._table_exists(conn, "device_interfaces_history") and not self._column_exists(
                conn, "device_interfaces_history", column
            ):
                conn.execute(
                    "ALTER TABLE device_interfaces_history ADD COLUMN "
                    f"{column} {definition}"
                )
        if self._table_exists(conn, "device_interfaces_history"):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_device_interfaces_bounded_history_key_time "
                "ON device_interfaces_history(site_id, device_uuid, interface_name, changed_at DESC, id DESC)"
            )

        for table in ("device_lldp_neighbors", "device_optical_modules"):
            for column, definition in interface_retention_columns.items():
                if self._table_exists(conn, table) and not self._column_exists(conn, table, column):
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        optical_snapshot_columns = {
            "previous_state_json": "TEXT NOT NULL DEFAULT '{}'",
            "previous_collected_at": "TEXT NOT NULL DEFAULT ''",
        }
        for table in ("device_optical_modules",):
            for column, definition in optical_snapshot_columns.items():
                if self._table_exists(conn, table) and not self._column_exists(conn, table, column):
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        lldp_snapshot_columns = {
            **optical_snapshot_columns,
            "neighbor_present": "INTEGER NOT NULL DEFAULT 1",
            "last_poll_at": "TEXT NOT NULL DEFAULT ''",
            "first_missing_at": "TEXT NOT NULL DEFAULT ''",
            "recovered_at": "TEXT NOT NULL DEFAULT ''",
        }
        for column, definition in lldp_snapshot_columns.items():
            if self._table_exists(conn, "device_lldp_neighbors") and not self._column_exists(conn, "device_lldp_neighbors", column):
                conn.execute(f"ALTER TABLE device_lldp_neighbors ADD COLUMN {column} {definition}")
        optical_current_columns = {
            "previous_state_json": "TEXT NOT NULL DEFAULT '{}'",
            "previous_collected_at": "TEXT NOT NULL DEFAULT ''",
            "last_changed_at": "TEXT NOT NULL DEFAULT ''",
            "endpoint_id": "TEXT NOT NULL DEFAULT ''",
        }
        for column, definition in optical_current_columns.items():
            if self._table_exists(conn, "optical_current") and not self._column_exists(conn, "optical_current", column):
                conn.execute(f"ALTER TABLE optical_current ADD COLUMN {column} {definition}")
        if self._table_exists(conn, "optical_history") and not self._column_exists(
            conn, "optical_history", "endpoint_id"
        ):
            conn.execute(
                "ALTER TABLE optical_history ADD COLUMN endpoint_id TEXT NOT NULL DEFAULT ''"
            )
        for table in ("device_lldp_neighbors_history", "device_optical_modules_history"):
            for column, definition in interface_retention_columns.items():
                if self._table_exists(conn, table) and not self._column_exists(conn, table, column):
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            for column, definition in interface_history_columns.items():
                if self._table_exists(conn, table) and not self._column_exists(conn, table, column):
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        if self._table_exists(conn, "device_lldp_neighbors_history"):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_device_lldp_bounded_history_key_time "
                "ON device_lldp_neighbors_history(site_id, device_uuid, local_interface, changed_at DESC, id DESC)"
            )
        if self._table_exists(conn, "device_optical_modules_history"):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_device_optical_bounded_history_key_time "
                "ON device_optical_modules_history(site_id, device_uuid, interface_name, changed_at DESC, id DESC)"
            )

        # FIT-AP per-AP lookup indexes (N16/N04): key the hot paths that used
        # to full-scan optical_current / device_lldp_neighbors /
        # device_optical_modules / device MAC tables on every AP.
        if self._table_exists(conn, "optical_current") and self._column_exists(
            conn, "optical_current", "ap_uuid"
        ):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_optical_current_ap_uuid "
                "ON optical_current(ap_uuid, site_id, side)"
            )
        if self._table_exists(conn, "optical_history") and self._column_exists(
            conn, "optical_history", "ap_uuid"
        ):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_optical_history_ap_uuid "
                "ON optical_history(ap_uuid, changed_at DESC, id DESC)"
            )
        if self._table_exists(conn, "device_lldp_neighbors"):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_device_lldp_neighbors_device "
                "ON device_lldp_neighbors(device_uuid, local_interface)"
            )
            if self._column_exists(conn, "device_lldp_neighbors", "neighbor_present"):
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_device_lldp_neighbors_neighbor_mac_norm "
                    "ON device_lldp_neighbors(lower(replace(replace(replace(neighbor_mac, ':', ''), '-', ''), '.', ''))) "
                    "WHERE neighbor_present = 1"
                )
        if self._table_exists(conn, "device_optical_modules"):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_device_optical_modules_device_interface "
                "ON device_optical_modules(device_uuid, interface_name)"
            )
        if self._table_exists(conn, "ap_identity_entities") and self._column_exists(
            conn, "ap_identity_entities", "ac_ap_uuid"
        ):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ap_identity_entities_ac_ap_uuid "
                "ON ap_identity_entities(ac_ap_uuid)"
            )
        if self._table_exists(conn, "devices") and self._column_exists(conn, "devices", "mac_address"):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_devices_mac_norm "
                "ON devices(lower(replace(replace(replace(replace(COALESCE(mac_address, ''), ':', ''), '-', ''), '.', ''), ' ', '')))"
            )
        if self._table_exists(conn, "device_interfaces") and self._column_exists(
            conn, "device_interfaces", "mac_address"
        ):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_device_interfaces_mac_norm "
                "ON device_interfaces(lower(replace(replace(replace(replace(COALESCE(mac_address, ''), ':', ''), '-', ''), '.', ''), ' ', '')))"
            )
        if self._table_exists(conn, "device_facts") and self._column_exists(
            conn, "device_facts", "mac_address"
        ):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_device_facts_mac_norm "
                "ON device_facts(lower(replace(replace(replace(replace(COALESCE(mac_address, ''), ':', ''), '-', ''), '.', ''), ' ', '')))"
            )

        if self._table_exists(conn, "ac_fit_ap_metadata"):
            metadata_columns = {
                "station_id": "TEXT NOT NULL DEFAULT ''",
                "station_override_enabled": "INTEGER NOT NULL DEFAULT 0",
                "station_override_source": "TEXT NOT NULL DEFAULT ''",
            }
            for column, definition in metadata_columns.items():
                if not self._column_exists(conn, "ac_fit_ap_metadata", column):
                    conn.execute(
                        f"ALTER TABLE ac_fit_ap_metadata ADD COLUMN {column} {definition}"
                    )
            # Historical values came through the old free-text editor. Keep them
            # as explicit legacy manual data; never reinterpret them as auto links.
            conn.execute(
                """
                UPDATE ac_fit_ap_metadata
                SET station_override_enabled = 1,
                    station_override_source = 'legacy_manual'
                WHERE COALESCE(TRIM(site_name), '') != ''
                  AND COALESCE(TRIM(station_override_source), '') = ''
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_metadata_station_id "
                "ON ac_fit_ap_metadata(station_id)"
            )

        if not self._device_engineering_retired(conn) and not self._column_exists(conn, "devices", "station_id"):
            conn.execute(
                "ALTER TABLE devices ADD COLUMN station_id TEXT NOT NULL DEFAULT ''"
            )
        if not self._device_engineering_retired(conn):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_devices_station_id ON devices(station_id)"
            )

        if self._table_exists(conn, "ap_extension_points"):
            for column in ("station_id", "section_id"):
                if not self._column_exists(conn, "ap_extension_points", column):
                    conn.execute(
                        f"ALTER TABLE ap_extension_points ADD COLUMN {column} "
                        "TEXT NOT NULL DEFAULT ''"
                    )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ap_extension_points_station_id "
                "ON ap_extension_points(station_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ap_extension_points_section_id "
                "ON ap_extension_points(section_id)"
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_base_station_id_unique "
                "ON ap_extension_points(station_id) "
                "WHERE belong_type = '__base_station__' AND station_id != ''"
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_base_section_id_unique "
                "ON ap_extension_points(section_id) "
                "WHERE belong_type = '__base_section__' AND section_id != ''"
            )

        optical_columns = {
            "device_vendor": "TEXT",
            "device_reported_status": "TEXT",
            "threshold_source": "TEXT",
            "transceiver_mode": "TEXT",
            "vendor_part_number": "TEXT",
            "vendor_revision": "TEXT",
            "vendor_serial_number": "TEXT",
        }
        for table in ("device_optical_modules", "device_optical_modules_history"):
            for column, column_type in optical_columns.items():
                if self._table_exists(conn, table) and not self._column_exists(
                    conn, table, column
                ):
                    conn.execute(
                        f"ALTER {'TABLE'} {table} ADD COLUMN {column} {column_type}"
                    )

        work_scope_status_existed = self._column_exists(
            conn, "devices", "work_scope_status"
        )
        device_classification_columns = {
            "project_phase": (
                "TEXT NOT NULL DEFAULT 'unspecified' "
                "CHECK(project_phase IN ('phase_1', 'phase_2', 'phase_3', 'other', 'unspecified'))"
            ),
            "work_scope_status": (
                "TEXT NOT NULL DEFAULT 'included' "
                "CHECK(work_scope_status IN ('included', 'excluded'))"
            ),
            "work_scope_reason": "TEXT",
            "work_scope_updated_at": "TEXT",
            "work_scope_updated_by": "TEXT",
            "debugging_status": (
                "TEXT NOT NULL DEFAULT 'included' "
                "CHECK(debugging_status IN ('included', 'excluded', 'unspecified'))"
            ),
        }
        if self._device_engineering_retired(conn):
            device_classification_columns.pop("project_phase")
        for column, definition in device_classification_columns.items():
            if not self._column_exists(conn, "devices", column):
                conn.execute(f"ALTER TABLE devices ADD COLUMN {column} {definition}")
        if not self._device_engineering_retired(conn):
            conn.execute(
                "UPDATE devices SET project_phase = 'unspecified' "
                "WHERE project_phase IS NULL OR TRIM(project_phase) = ''"
            )
        if (
            not work_scope_status_existed
            and self._column_exists(conn, "devices", "operation_status")
        ):
            self._validate_legacy_operation_status_values(conn)
            conn.execute(
                """
                UPDATE devices
                SET work_scope_status =
                    CASE LOWER(TRIM(COALESCE(operation_status, '')))
                        WHEN 'in_service' THEN 'included'
                        WHEN 'not_integrated' THEN 'excluded'
                        WHEN 'commissioning' THEN 'excluded'
                        WHEN 'suspended' THEN 'excluded'
                        WHEN 'retired' THEN 'excluded'
                        ELSE 'included'
                    END
                """
            )
            for current, legacy in (
                ("work_scope_reason", "operation_status_reason"),
                ("work_scope_updated_at", "operation_status_updated_at"),
                ("work_scope_updated_by", "operation_status_updated_by"),
            ):
                if self._column_exists(conn, "devices", legacy):
                    conn.execute(
                        f"UPDATE devices SET {current} = {legacy} "
                        f"WHERE {current} IS NULL"
                    )
        conn.execute(
            "UPDATE devices SET work_scope_status = 'included' "
            "WHERE work_scope_status IS NULL OR TRIM(work_scope_status) = ''"
        )
        conn.execute(
            "UPDATE devices SET debugging_status = 'included' "
            "WHERE debugging_status IS NULL OR TRIM(debugging_status) = ''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_devices_debugging_status "
            "ON devices(debugging_status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_devices_work_scope_status "
            "ON devices(work_scope_status)"
        )
        if not self._device_engineering_retired(conn):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_devices_project_phase "
                "ON devices(project_phase)"
            )
        interface_columns = {
            "admin_status": "TEXT",
            "physical_status": "TEXT",
            "media_attribute": "TEXT",
            "media_type": "TEXT",
            "category": "TEXT",
            "port_mode": "TEXT",
            "native_vlan": "TEXT",
            "tagged_vlans": "TEXT",
            "untagged_vlans": "TEXT",
            "pvid_source": "TEXT",
            "pvid_verified": "INTEGER",
            "vlan_config_status": "TEXT",
            "vlan_config_collected_at": "TEXT",
            "vlan_warnings": "TEXT",
        }
        for table in ("device_interfaces", "device_interfaces_history"):
            for column, column_type in interface_columns.items():
                if self._table_exists(conn, table) and not self._column_exists(
                    conn, table, column
                ):
                    conn.execute(
                        f"ALTER {'TABLE'} {table} ADD COLUMN {column} {column_type}"
                    )
        lldp_columns = {
            "scope": "TEXT",
            "chassis_type": "TEXT",
            "chassis_id": "TEXT",
            "port_id_type": "TEXT",
            "holdtime": "INTEGER",
            "ttl": "INTEGER",
            "port_description": "TEXT",
            "system_description": "TEXT",
            "system_capabilities": "TEXT",
            "pvid": "INTEGER",
            "operational_mau": "TEXT",
            "max_frame_size": "INTEGER",
        }
        for table in ("device_lldp_neighbors", "device_lldp_neighbors_history"):
            for column, column_type in lldp_columns.items():
                if self._table_exists(conn, table) and not self._column_exists(
                    conn, table, column
                ):
                    conn.execute(
                        f"ALTER {'TABLE'} {table} ADD COLUMN {column} {column_type}"
                    )
        if self._table_exists(conn, "ac_trackside_ap_plan") and not self._column_exists(conn, "ac_trackside_ap_plan", "remark"):
            conn.execute("ALTER TABLE ac_trackside_ap_plan ADD COLUMN remark TEXT")
        trackside_plan_columns = {
            "station_id": "TEXT NOT NULL DEFAULT ''",
            "sequence_no": "INTEGER NOT NULL DEFAULT 0",
            "planning_order": "INTEGER",
            "subnet_mask": "TEXT NOT NULL DEFAULT ''",
            "management_vlan": "INTEGER",
        }
        if self._table_exists(conn, "ac_trackside_ap_plan"):
            planning_order_added = False
            for column, definition in trackside_plan_columns.items():
                if not self._column_exists(conn, "ac_trackside_ap_plan", column):
                    conn.execute(
                        f"ALTER TABLE ac_trackside_ap_plan ADD COLUMN {column} {definition}"
                    )
                    planning_order_added = planning_order_added or column == "planning_order"
            if planning_order_added:
                station_metadata: dict[str, dict[str, object]] = {}
                for station_row in conn.execute(
                    """
                    SELECT station_id, station_name, raw_payload_json
                    FROM ap_extension_points
                    WHERE belong_type = '__base_station__'
                    """
                ).fetchall():
                    try:
                        metadata = json.loads(str(station_row["raw_payload_json"] or "{}"))
                    except (TypeError, json.JSONDecodeError):
                        metadata = {}
                    if not isinstance(metadata, dict):
                        metadata = {}
                    station_id = str(station_row["station_id"] or "").strip()
                    if station_id:
                        station_metadata[station_id] = {
                            **metadata,
                            "station_name": str(station_row["station_name"] or ""),
                        }
                mainline_orders = [
                    int(metadata["sort_order"])
                    for metadata in station_metadata.values()
                    if str(metadata.get("node_type") or "station") not in {"depot", "parking_lot", "connection_point", "other"}
                    and metadata.get("sort_order") not in (None, "")
                    and str(metadata.get("sort_order")).strip().lstrip("-").isdigit()
                    and int(metadata["sort_order"]) >= 0
                ]
                max_mainline_order = max(mainline_orders, default=0)
                for plan_row in conn.execute(
                    """
                    SELECT id, station_id, sequence_no
                    FROM ac_trackside_ap_plan
                    WHERE planning_order IS NULL
                    """
                ).fetchall():
                    sequence_no = int(plan_row["sequence_no"] or 0)
                    if sequence_no <= 0:
                        continue
                    if max_mainline_order <= 0 or sequence_no > max_mainline_order:
                        conn.execute(
                            "UPDATE ac_trackside_ap_plan SET planning_order = ? WHERE id = ?",
                            (sequence_no, int(plan_row["id"])),
                        )
            sequence_rows = conn.execute(
                """
                SELECT id, sequence_no, sort_order, station_name
                FROM ac_trackside_ap_plan
                WHERE mode = 'unified'
                ORDER BY
                    CASE WHEN sequence_no > 0 THEN sequence_no ELSE sort_order + 1 END,
                    sort_order,
                    station_name,
                    id
                """
            ).fetchall()
            sequence_numbers = [int(row["sequence_no"] or 0) for row in sequence_rows]
            if any(value <= 0 for value in sequence_numbers) or len(
                sequence_numbers
            ) != len(set(sequence_numbers)):
                conn.execute(
                    """
                    UPDATE ac_trackside_ap_plan
                    SET sequence_no = 0
                    WHERE mode = 'unified'
                    """
                )
                for sequence_no, row in enumerate(sequence_rows, start=1):
                    conn.execute(
                        """
                        UPDATE ac_trackside_ap_plan
                        SET sequence_no = ?, sort_order = ?
                        WHERE id = ?
                        """,
                        (sequence_no, sequence_no - 1, int(row["id"])),
                    )
            conn.execute(
                """
                UPDATE ac_trackside_ap_plan
                SET subnet_mask = CASE
                    WHEN mask_length IS NULL THEN ''
                    ELSE CAST(mask_length AS TEXT)
                END
                WHERE mode = 'unified' AND TRIM(COALESCE(subnet_mask, '')) = ''
                """
            )
            conn.execute(
                """
                UPDATE ac_trackside_ap_plan
                SET management_vlan = CAST(ap_management_vlans AS INTEGER)
                WHERE mode = 'unified'
                  AND management_vlan IS NULL
                  AND TRIM(ap_management_vlans) GLOB '[0-9]*'
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_trackside_plan_sequence
                ON ac_trackside_ap_plan(mode, sequence_no)
                WHERE mode = 'unified' AND sequence_no > 0
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_trackside_plan_station_id
                ON ac_trackside_ap_plan(mode, station_id)
                WHERE mode = 'unified' AND station_id != ''
                """
            )
        fit_ap_resource_columns = {
            "serial_identity_key": "TEXT",
            "connection_ip": "TEXT",
            "connection_state": "TEXT",
            "connection_time": "TEXT",
            "site_key": "TEXT",
            "connection_record_raw_time": "TEXT",
            "connection_record_resolved_time": "TEXT",
            "connection_record_collected_at": "TEXT",
            "rid1_status": "TEXT",
            "rid1_mode": "TEXT",
            "rid1_band": "TEXT",
            "rid1_usage": "TEXT",
            "rid1_clients": "INTEGER",
            "rid2_status": "TEXT",
            "rid2_mode": "TEXT",
            "rid2_band": "TEXT",
            "rid2_usage": "TEXT",
            "rid2_clients": "INTEGER",
            "rid3_status": "TEXT",
            "rid3_mode": "TEXT",
            "rid3_band": "TEXT",
            "rid3_usage": "TEXT",
            "rid3_clients": "INTEGER",
            "rid1_bbssid": "TEXT",
            "rid2_bbssid": "TEXT",
            "rid3_bbssid": "TEXT",
            "lldp_source": "TEXT",
            "lldp_confidence": "INTEGER",
            "lldp_collected_at": "TEXT",
            "lldp_local_interface": "TEXT",
            "lldp_local_interface_normalized": "TEXT",
            "lldp_neighbor_name": "TEXT",
            "lldp_neighbor_mac": "TEXT",
            "lldp_neighbor_mac_normalized": "TEXT",
            "lldp_neighbor_interface": "TEXT",
            "lldp_match_status": "TEXT",
            "optical_interface": "TEXT",
            "optical_interface_normalized": "TEXT",
            "optical_rx_power": "REAL",
            "optical_tx_power": "REAL",
            "optical_collected_at": "TEXT",
            "optical_match_status": "TEXT",
        }
        for column, column_type in fit_ap_resource_columns.items():
            if self._table_exists(conn, "ac_fit_ap_resources") and not self._column_exists(conn, "ac_fit_ap_resources", column):
                conn.execute(f"ALTER {'TABLE'} ac_fit_ap_resources ADD COLUMN {column} {column_type}")
        if self._table_exists(conn, "ac_fit_ap_resources") and self._column_exists(conn, "ac_fit_ap_resources", "ap_mac"):
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_resources_mac_lookup
                    ON ac_fit_ap_resources(
                        replace(replace(replace(lower(COALESCE(ap_mac, '')), ':', ''), '-', ''), ' ', '')
                    )
                """
            )
        fit_ap_unauthenticated_columns = {
            "ap_mac": "TEXT",
            "site_key": "TEXT",
        }
        for table in ("ac_fit_ap_unauthenticated", "ac_fit_ap_unauthenticated_history"):
            for column, column_type in fit_ap_unauthenticated_columns.items():
                if self._table_exists(conn, table) and not self._column_exists(conn, table, column):
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")
        if self._table_exists(conn, "ac_fit_ap_unauthenticated_summary") and not self._column_exists(
            conn, "ac_fit_ap_unauthenticated_summary", "snapshot_status"
        ):
            conn.execute(
                "ALTER TABLE ac_fit_ap_unauthenticated_summary "
                "ADD COLUMN snapshot_status TEXT NOT NULL DEFAULT 'UNKNOWN'"
            )
        if self._table_exists(conn, "ac_fit_ap_unauthenticated"):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_unauth_site_mac "
                "ON ac_fit_ap_unauthenticated(site_key, ap_mac)"
            )

        if self._table_exists(conn, "ap_optical_treatment"):
            for column, definition in {
                "serial_number": "TEXT NOT NULL DEFAULT ''",
                "ap_id": "TEXT NOT NULL DEFAULT ''",
                "section_name": "TEXT NOT NULL DEFAULT ''",
                "direction": "TEXT NOT NULL DEFAULT ''",
            }.items():
                if not self._column_exists(conn, "ap_optical_treatment", column):
                    conn.execute(
                        f"ALTER TABLE ap_optical_treatment ADD COLUMN {column} {definition}"
                    )

        if self._table_exists(conn, "ap_optical_treatment_events"):
            for column, definition in {
                "ap_id": "TEXT NOT NULL DEFAULT ''",
                "station_id": "TEXT NOT NULL DEFAULT ''",
                "station_name": "TEXT NOT NULL DEFAULT ''",
                "section_name": "TEXT NOT NULL DEFAULT ''",
                "direction": "TEXT NOT NULL DEFAULT ''",
                "first_abnormal_side": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
                "worst_abnormal_side": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
                "last_abnormal_side": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
                "issue_type": "TEXT NOT NULL DEFAULT ''",
                "initial_severity": "TEXT NOT NULL DEFAULT ''",
                "worst_severity": "TEXT NOT NULL DEFAULT ''",
                "first_detected_at": "TEXT NOT NULL DEFAULT ''",
                "last_abnormal_at": "TEXT NOT NULL DEFAULT ''",
                "resolved_at": "TEXT NOT NULL DEFAULT ''",
                "first_ap_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "worst_ap_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "recovered_ap_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "first_switch_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "worst_switch_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "recovered_switch_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "first_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "worst_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "recovered_rx_dbm": "TEXT NOT NULL DEFAULT ''",
                "backfill_key": "TEXT NOT NULL DEFAULT ''",
                "backfill_source": "TEXT NOT NULL DEFAULT ''",
                "evidence_quality": "TEXT NOT NULL DEFAULT 'RUNTIME'",
                "evidence_json": "TEXT NOT NULL DEFAULT '{}'",
                "last_observation_fingerprint": "TEXT NOT NULL DEFAULT ''",
            }.items():
                if not self._column_exists(conn, "ap_optical_treatment_events", column):
                    conn.execute(
                        "ALTER TABLE ap_optical_treatment_events "
                        f"ADD COLUMN {column} {definition}"
                    )

        ap_entity_columns = {
            "serial_identity_key": "TEXT",
            "site_key": "TEXT",
            "connection_state": "TEXT",
            "connection_record_raw_time": "TEXT",
            "connection_record_resolved_time": "TEXT",
            "connection_record_collected_at": "TEXT",
            "last_online_time": "TEXT",
            "offline_time": "TEXT",
            "last_state_change_at": "TEXT",
            "last_connection_record_seen_at": "TEXT",
            "connection_reonline_count": "INTEGER NOT NULL DEFAULT 0",
        }
        if self._table_exists(conn, "ap_entities"):
            for column, column_type in ap_entity_columns.items():
                if not self._column_exists(conn, "ap_entities", column):
                    conn.execute(f"ALTER TABLE ap_entities ADD COLUMN {column} {column_type}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ap_entities_site_connection_state "
                "ON ap_entities(site_id, connection_state)"
            )
        fit_ap_metadata_columns = {
            "belong_type": "TEXT",
            "belong_section": "TEXT",
            "section_start_station": "TEXT",
            "section_end_station": "TEXT",
            "yard_name": "TEXT",
            "area_name": "TEXT",
        }
        for column, column_type in fit_ap_metadata_columns.items():
            if self._table_exists(conn, "ac_fit_ap_metadata") and not self._column_exists(conn, "ac_fit_ap_metadata", column):
                conn.execute(f"ALTER {'TABLE'} ac_fit_ap_metadata ADD COLUMN {column} {column_type}")
        ap_extension_point_columns = {
            "ap_vendor": "TEXT",
            "belong_type": "TEXT",
            "section_start_station": "TEXT",
            "section_end_station": "TEXT",
            "yard_name": "TEXT",
            "area_name": "TEXT",
            "location_class": "TEXT NOT NULL DEFAULT 'MAINLINE'",
            "participates_in_mainline": "INTEGER NOT NULL DEFAULT 1",
            "location_class_source": (
                "TEXT NOT NULL DEFAULT 'DEFAULT_MAINLINE'"
            ),
        }
        trackside_location_columns_before = {
            column: self._column_exists(conn, "ap_extension_points", column)
            for column in TRACKSIDE_AP_LOCATION_COLUMNS
        }
        for column, column_type in ap_extension_point_columns.items():
            if self._table_exists(conn, "ap_extension_points") and not self._column_exists(conn, "ap_extension_points", column):
                conn.execute(f"ALTER {'TABLE'} ap_extension_points ADD COLUMN {column} {column_type}")
        ap_identity_state_columns = {
            "source_revision": "INTEGER NOT NULL DEFAULT -1",
            "actual_radio_alias_count": "INTEGER NOT NULL DEFAULT 0",
            "actual_bssid_alias_count": "INTEGER NOT NULL DEFAULT 0",
            "actual_bbssid_alias_count": "INTEGER NOT NULL DEFAULT 0",
            "derived_alias_count": "INTEGER NOT NULL DEFAULT 0",
            "ambiguous_alias_count": "INTEGER NOT NULL DEFAULT 0",
            "build_duration_ms": "REAL NOT NULL DEFAULT 0",
            "diagnostics_json": "TEXT",
        }
        for column, column_type in ap_identity_state_columns.items():
            if self._table_exists(conn, "ap_identity_index_state") and not self._column_exists(conn, "ap_identity_index_state", column):
                conn.execute(
                    f"ALTER {'TABLE'} ap_identity_index_state ADD COLUMN {column} {column_type}"
                )
        ap_identity_entity_columns = {
            "station_source": "TEXT NOT NULL DEFAULT 'unresolved'",
            "section_source": "TEXT NOT NULL DEFAULT 'unresolved'",
            "location_source": "TEXT NOT NULL DEFAULT 'unresolved'",
            "mileage_source": "TEXT NOT NULL DEFAULT 'unresolved'",
            "direction_source": "TEXT NOT NULL DEFAULT 'unresolved'",
            "belong_type_source": "TEXT NOT NULL DEFAULT 'unresolved'",
            "topology_warning": "TEXT",
        }
        for column, column_type in ap_identity_entity_columns.items():
            if self._table_exists(conn, "ap_identity_entities") and not self._column_exists(
                conn, "ap_identity_entities", column
            ):
                conn.execute(
                    f"ALTER TABLE ap_identity_entities ADD COLUMN {column} {column_type}"
                )
        if self._table_exists(conn, "ap_extension_points"):
            self._migrate_trackside_ap_locations(
                conn,
                location_column_existed=trackside_location_columns_before[
                    "location_class"
                ],
                participation_column_existed=trackside_location_columns_before[
                    "participates_in_mainline"
                ],
                source_column_existed=trackside_location_columns_before[
                    "location_class_source"
                ],
            )
        fit_ap_optical_columns = {
            "lldp_source": "TEXT",
            "lldp_confidence": "INTEGER",
            "lldp_collected_at": "TEXT",
            "lldp_local_interface": "TEXT",
            "lldp_local_interface_normalized": "TEXT",
            "lldp_neighbor_name": "TEXT",
            "lldp_neighbor_mac": "TEXT",
            "lldp_neighbor_mac_normalized": "TEXT",
            "lldp_neighbor_interface": "TEXT",
            "lldp_match_status": "TEXT",
            "optical_interface": "TEXT",
            "optical_interface_normalized": "TEXT",
            "link_match_status": "TEXT",
            "source": "TEXT",
        }
        for column, column_type in fit_ap_optical_columns.items():
            if self._table_exists(conn, "ac_fit_ap_optical") and not self._column_exists(conn, "ac_fit_ap_optical", column):
                conn.execute(f"ALTER {'TABLE'} ac_fit_ap_optical ADD COLUMN {column} {column_type}")
        fit_ap_optical_history_columns = {
            "lldp_local_interface": "TEXT",
            "lldp_local_interface_normalized": "TEXT",
            "lldp_neighbor_name": "TEXT",
            "lldp_neighbor_mac": "TEXT",
            "lldp_neighbor_mac_normalized": "TEXT",
            "lldp_neighbor_interface": "TEXT",
            "link_match_status": "TEXT",
            "source": "TEXT",
            "session_id": "TEXT",
        }
        for column, column_type in fit_ap_optical_history_columns.items():
            if self._table_exists(conn, "ac_fit_ap_optical_history") and not self._column_exists(conn, "ac_fit_ap_optical_history", column):
                conn.execute(f"ALTER {'TABLE'} ac_fit_ap_optical_history ADD COLUMN {column} {column_type}")
        fit_ap_radio_history_columns = {
            "status": "TEXT",
            "mode": "TEXT",
            "band": "TEXT",
            "usage": "TEXT",
            "clients": "INTEGER",
            "bbssid": "TEXT",
        }
        for column, column_type in fit_ap_radio_history_columns.items():
            if self._table_exists(conn, "ac_fit_ap_radio_history") and not self._column_exists(conn, "ac_fit_ap_radio_history", column):
                conn.execute(f"ALTER {'TABLE'} ac_fit_ap_radio_history ADD COLUMN {column} {column_type}")
        fit_ap_lldp_history_columns = {
            "source": "TEXT",
            "local_interface_normalized": "TEXT",
            "neighbor_mac_normalized": "TEXT",
            "neighbor_name": "TEXT",
            "session_id": "TEXT",
            "is_changed": "INTEGER",
            "conflict_flag": "INTEGER",
        }
        for column, column_type in fit_ap_lldp_history_columns.items():
            if self._table_exists(conn, "ac_fit_ap_lldp_history") and not self._column_exists(conn, "ac_fit_ap_lldp_history", column):
                conn.execute(f"ALTER {'TABLE'} ac_fit_ap_lldp_history ADD COLUMN {column} {column_type}")
        device_snmp_columns = {
            "snmp_enabled": "INTEGER DEFAULT 1",
            "snmp_v1_enabled": "INTEGER DEFAULT 0",
            "snmp_v2c_enabled": "INTEGER DEFAULT 1",
            "snmp_port": "INTEGER DEFAULT 161",
            "snmp_ro_community": "TEXT",
            "snmp_timeout_ms": "INTEGER DEFAULT 2000",
            "snmp_retries": "INTEGER DEFAULT 1",
        }
        for column, column_type in device_snmp_columns.items():
            if self._table_exists(conn, "devices") and not self._column_exists(conn, "devices", column):
                conn.execute(f"ALTER {'TABLE'} devices ADD COLUMN {column} {column_type}")

    def _apply_fit_ap_serial_unique_migration(self, conn: sqlite3.Connection) -> None:
        """Migrate serial identity from a resource-global to entity-global scope."""

        if not self._table_exists(conn, "ac_fit_ap_resources"):
            return
        if not self._column_exists(conn, "ac_fit_ap_resources", "serial_identity_key"):
            conn.execute(
                "ALTER TABLE ac_fit_ap_resources ADD COLUMN serial_identity_key TEXT"
            )
        if self._table_exists(conn, "ap_entities") and not self._column_exists(
            conn, "ap_entities", "serial_identity_key"
        ):
            conn.execute("ALTER TABLE ap_entities ADD COLUMN serial_identity_key TEXT")

        conn.execute(
            """
            UPDATE ac_fit_ap_resources
            SET serial_identity_key = netconsole_fit_ap_serial_identity(serial_number)
            WHERE serial_identity_key IS NOT netconsole_fit_ap_serial_identity(serial_number)
            """
        )
        if self._table_exists(conn, "ap_entities"):
            conn.execute(
                """
                UPDATE ap_entities
                SET serial_identity_key = netconsole_fit_ap_serial_identity(serial_number)
                WHERE serial_identity_key IS NOT netconsole_fit_ap_serial_identity(serial_number)
                """
            )

        self._validate_fit_ap_serial_identity_scope(conn)
        self._backfill_fit_ap_entity_serial_numbers_from_resources(conn)
        if self._table_exists(conn, "ap_entities"):
            conn.execute(
                """
                UPDATE ap_entities
                SET serial_identity_key = netconsole_fit_ap_serial_identity(serial_number)
                WHERE serial_identity_key IS NOT netconsole_fit_ap_serial_identity(serial_number)
                """
            )
        self._validate_fit_ap_serial_identity_scope(conn)

        if self._fit_ap_resource_table_requires_rebuild(conn):
            self._rebuild_fit_ap_resource_table(conn)
        else:
            conn.execute(
                "DROP INDEX IF EXISTS idx_ac_fit_ap_resources_serial_identity_global"
            )
        self._apply_fit_ap_serial_identity_objects(conn)
        self._apply_fit_ap_scoped_current_migration(conn)

    def _validate_fit_ap_serial_identity_scope(self, conn: sqlite3.Connection) -> None:
        """Reject ambiguous physical serials and duplicate current AC resources."""

        by_identity: dict[str, list[tuple[str, str, str]]] = {}
        for table in ("ap_entities", "ac_fit_ap_resources"):
            if not self._table_exists(conn, table):
                continue
            select_ac = ", ac_device_uuid" if table == "ac_fit_ap_resources" else ", '' AS ac_device_uuid"
            rows = conn.execute(
                f"""
                SELECT ap_uuid, serial_number, serial_identity_key{select_ac}
                FROM {table}
                WHERE serial_identity_key IS NOT NULL
                  AND serial_identity_key <> ''
                ORDER BY serial_identity_key, ap_uuid
                """
            ).fetchall()
            for row in rows:
                identity_key = fit_ap_serial_identity_key(row["serial_number"])
                ap_uuid = str(row["ap_uuid"] or "").strip()
                if identity_key:
                    by_identity.setdefault(identity_key, []).append(
                        (table, ap_uuid, str(row["ac_device_uuid"] or ""))
                    )

        conflicts = {
            identity_key: values
            for identity_key, values in by_identity.items()
            if len({ap_uuid for _table, ap_uuid, _ac in values}) > 1
        }
        if conflicts:
            details = "; ".join(
                (
                    f"serial_identity_key={identity_key}, "
                    f"ap_uuids={sorted({ap_uuid for _table, ap_uuid, _ac in values})}, "
                    f"sources={len(values)}"
                )
                for identity_key, values in list(conflicts.items())[:20]
            )
            raise FitApSerialGlobalConflictError(
                "GLOBAL_SERIAL_CONFLICT: one valid serial maps to multiple "
                f"canonical physical AP UUIDs; {details}"
            )

        resource_duplicates = conn.execute(
            """
            SELECT ac_device_uuid, serial_identity_key, COUNT(*) AS row_count
            FROM ac_fit_ap_resources
            WHERE serial_identity_key IS NOT NULL
              AND serial_identity_key <> ''
            GROUP BY ac_device_uuid, serial_identity_key
            HAVING COUNT(*) > 1
            ORDER BY ac_device_uuid, serial_identity_key
            """
        ).fetchall()
        if resource_duplicates:
            details = "; ".join(
                (
                    f"ac_device_uuid={row['ac_device_uuid']}, "
                    f"serial_identity_key={row['serial_identity_key']}, "
                    f"rows={row['row_count']}"
                )
                for row in resource_duplicates[:20]
            )
            raise DatabaseSchemaMismatchError(
                "AC_RESOURCE_SERIAL_CONFLICT: one AC has multiple current "
                f"resources for one valid serial; {details}"
            )

    def _backfill_fit_ap_entity_serial_numbers_from_resources(
        self, conn: sqlite3.Connection
    ) -> None:
        """Fill missing entity serials without inventing physical entities."""

        if not self._table_exists(conn, "ap_entities"):
            return
        conn.execute(
            """
            UPDATE ap_entities
            SET serial_number = (
                    SELECT r.serial_number
                    FROM ac_fit_ap_resources r
                    WHERE r.ap_uuid = ap_entities.ap_uuid
                      AND r.serial_identity_key IS NOT NULL
                      AND r.serial_identity_key <> ''
                    ORDER BY r.id
                    LIMIT 1
                ),
                serial_identity_key = (
                    SELECT r.serial_identity_key
                    FROM ac_fit_ap_resources r
                    WHERE r.ap_uuid = ap_entities.ap_uuid
                      AND r.serial_identity_key IS NOT NULL
                      AND r.serial_identity_key <> ''
                    ORDER BY r.id
                    LIMIT 1
                )
            WHERE (serial_identity_key IS NULL OR serial_identity_key = '')
              AND EXISTS (
                    SELECT 1
                    FROM ac_fit_ap_resources r
                    WHERE r.ap_uuid = ap_entities.ap_uuid
                      AND r.serial_identity_key IS NOT NULL
                      AND r.serial_identity_key <> ''
                )
            """
        )

    def _apply_fit_ap_serial_identity_objects(self, conn: sqlite3.Connection) -> None:
        """Install the final entity-global and resource-AC-scoped constraints."""

        conn.execute("DROP INDEX IF EXISTS idx_ap_entities_site_serial")
        conn.execute("DROP INDEX IF EXISTS idx_ac_fit_ap_resources_serial_identity_global")
        for trigger_name in (
            "trg_ap_entities_serial_identity_insert",
            "trg_ap_entities_serial_identity_update",
            "trg_ac_fit_ap_resources_serial_identity_insert",
            "trg_ac_fit_ap_resources_serial_identity_update",
        ):
            conn.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")

        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_ap_entities_serial_identity_global
            ON ap_entities(serial_identity_key)
            WHERE serial_identity_key IS NOT NULL
              AND serial_identity_key <> ''
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_ac_fit_ap_resources_serial_identity_ac
            ON ac_fit_ap_resources(ac_device_uuid, serial_identity_key)
            WHERE serial_identity_key IS NOT NULL
              AND serial_identity_key <> ''
            """
        )
        conn.execute(
            """
            CREATE TRIGGER trg_ap_entities_serial_identity_insert
            AFTER INSERT ON ap_entities
            WHEN NEW.serial_identity_key IS NOT netconsole_fit_ap_serial_identity(NEW.serial_number)
            BEGIN
                UPDATE ap_entities
                SET serial_identity_key = netconsole_fit_ap_serial_identity(NEW.serial_number)
                WHERE id = NEW.id;
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER trg_ap_entities_serial_identity_update
            AFTER UPDATE OF serial_number, serial_identity_key ON ap_entities
            WHEN NEW.serial_identity_key IS NOT netconsole_fit_ap_serial_identity(NEW.serial_number)
            BEGIN
                UPDATE ap_entities
                SET serial_identity_key = netconsole_fit_ap_serial_identity(NEW.serial_number)
                WHERE id = NEW.id;
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER trg_ac_fit_ap_resources_serial_identity_insert
            AFTER INSERT ON ac_fit_ap_resources
            WHEN NEW.serial_identity_key IS NOT netconsole_fit_ap_serial_identity(NEW.serial_number)
            BEGIN
                UPDATE ac_fit_ap_resources
                SET serial_identity_key = netconsole_fit_ap_serial_identity(NEW.serial_number)
                WHERE id = NEW.id;
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER trg_ac_fit_ap_resources_serial_identity_update
            AFTER UPDATE OF serial_number, serial_identity_key ON ac_fit_ap_resources
            WHEN NEW.serial_identity_key IS NOT netconsole_fit_ap_serial_identity(NEW.serial_number)
            BEGIN
                UPDATE ac_fit_ap_resources
                SET serial_identity_key = netconsole_fit_ap_serial_identity(NEW.serial_number)
                WHERE id = NEW.id;
            END
            """
        )

    def _apply_fit_ap_scoped_current_migration(self, conn: sqlite3.Connection) -> None:
        """Scope detail/radio Current rows by the AC that produced them."""

        if self._fit_ap_current_table_requires_rebuild(
            conn, "ac_fit_ap_details", ("ac_device_uuid", "ap_uuid")
        ):
            self._rebuild_fit_ap_current_table(
                conn,
                table_name="ac_fit_ap_details",
                target_schema=AC_FIT_AP_DETAILS_SCHEMA,
            )
        if self._fit_ap_current_table_requires_rebuild(
            conn, "ac_fit_ap_radio_details", ("ac_device_uuid", "ap_uuid", "radio_id")
        ):
            self._rebuild_fit_ap_current_table(
                conn,
                table_name="ac_fit_ap_radio_details",
                target_schema=AC_FIT_AP_RADIO_DETAILS_SCHEMA,
            )
        if self._fit_ap_current_table_requires_rebuild(
            conn, "fit_ap_lldp_current", ("ac_device_uuid", "ap_uuid")
        ):
            self._rebuild_fit_ap_current_table(
                conn,
                table_name="fit_ap_lldp_current",
                target_schema=FIT_AP_LLDP_BOUNDED_SCHEMA,
            )

        if self._table_exists(conn, "ac_fit_ap_details"):
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_details_ac "
                "ON ac_fit_ap_details(ac_device_uuid, updated_at DESC)"
            )
        if self._table_exists(conn, "ac_fit_ap_radio_details"):
            conn.execute("DROP INDEX IF EXISTS idx_ac_fit_ap_radio_details_ap")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ac_fit_ap_radio_details_ap "
                "ON ac_fit_ap_radio_details(ac_device_uuid, ap_uuid, radio_id)"
            )

    def _fit_ap_current_table_requires_rebuild(
        self,
        conn: sqlite3.Connection,
        table_name: str,
        expected_columns: tuple[str, ...],
    ) -> bool:
        if not self._table_exists(conn, table_name):
            return False
        if any(
            not self._column_exists(conn, table_name, column)
            for column in expected_columns
        ):
            return True
        return not self._has_unique_index(conn, table_name, expected_columns)

    def _rebuild_fit_ap_current_table(
        self,
        conn: sqlite3.Connection,
        *,
        table_name: str,
        target_schema: str,
    ) -> None:
        """Rebuild a legacy current table without dropping its observations."""

        source_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name = ?",
            (table_name,),
        ).fetchone()
        source_sql = str(source_row["sql"] or "") if source_row else ""
        if not source_sql:
            raise DatabaseSchemaMismatchError(
                f"无法读取 {table_name} 表结构，拒绝重建"
            )
        temporary_name = f"{table_name}__scope_migration"
        if self._table_exists(conn, temporary_name):
            raise DatabaseSchemaMismatchError(
                f"发现未完成的 {table_name} 迁移临时表，拒绝覆盖"
            )

        index_rows = conn.execute(
            """
            SELECT name, sql
            FROM sqlite_master
            WHERE type='index' AND tbl_name=? AND sql IS NOT NULL
            ORDER BY name
            """,
            (table_name,),
        ).fetchall()
        trigger_rows = conn.execute(
            """
            SELECT name, sql
            FROM sqlite_master
            WHERE type='trigger' AND sql IS NOT NULL
            ORDER BY name
            """
        ).fetchall()
        trigger_rows = [
            row
            for row in trigger_rows
            if table_name.casefold() in str(row["sql"] or "").casefold()
        ]
        rebuilt_index_names = {
            "idx_ac_fit_ap_radio_details_ap",
        }
        preserved_indexes = [
            dict(row)
            for row in index_rows
            if str(row["name"]) not in rebuilt_index_names
        ]

        for row in trigger_rows:
            conn.execute(f"DROP TRIGGER IF EXISTS {self._quote_identifier(row['name'])}")
        for row in index_rows:
            conn.execute(f"DROP INDEX IF EXISTS {self._quote_identifier(row['name'])}")
        conn.execute(
            f"ALTER TABLE {self._quote_identifier(table_name)} "
            f"RENAME TO {self._quote_identifier(temporary_name)}"
        )

        target_create_sql = self._extract_create_table_sql(target_schema, table_name)
        conn.execute(target_create_sql)
        old_columns = {
            str(row["name"])
            for row in conn.execute(
                f"PRAGMA table_info({self._quote_identifier(temporary_name)})"
            ).fetchall()
        }
        target_columns = [
            str(row["name"])
            for row in conn.execute(
                f"PRAGMA table_info({self._quote_identifier(table_name)})"
            ).fetchall()
        ]
        source_expressions: list[str] = []
        for column in target_columns:
            if column in old_columns:
                source_expressions.append(self._quote_identifier(column))
            elif table_name == "ac_fit_ap_radio_details" and column == "ac_device_uuid":
                source_expressions.append(
                    "COALESCE((SELECT r.ac_device_uuid "
                    f"FROM ac_fit_ap_resources r WHERE r.ap_uuid = "
                    f"{self._quote_identifier(temporary_name)}.ap_uuid "
                    "ORDER BY r.id DESC LIMIT 1), '')"
                )
            else:
                raise DatabaseSchemaMismatchError(
                    f"{table_name} 缺少可安全回填的列：{column}"
                )
        quoted_target_columns = ", ".join(
            self._quote_identifier(column) for column in target_columns
        )
        conn.execute(
            f"INSERT INTO {self._quote_identifier(table_name)} "
            f"({quoted_target_columns}) SELECT {', '.join(source_expressions)} "
            f"FROM {self._quote_identifier(temporary_name)}"
        )
        conn.execute(f"DROP TABLE {self._quote_identifier(temporary_name)}")

        for row in preserved_indexes:
            conn.execute(str(row["sql"]))
        for row in trigger_rows:
            conn.execute(str(row["sql"]))

    @staticmethod
    def _extract_create_table_sql(schema: str, table_name: str) -> str:
        match = re.search(
            rf"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+"
            rf"{re.escape(table_name)}\s*\(.*?\)\s*;",
            schema,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not match:
            raise DatabaseSchemaMismatchError(
                f"无法读取 {table_name} 目标表结构，拒绝重建"
            )
        return match.group(0)

    def _fit_ap_resource_table_requires_rebuild(self, conn: sqlite3.Connection) -> bool:
        """Return whether the resource table still carries legacy UNIQUE clauses."""

        if not self._has_unique_index(conn, "ac_fit_ap_resources", ("ac_device_uuid", "ap_uuid")):
            return True
        if self._has_unique_index(conn, "ac_fit_ap_resources", ("ap_uuid",)):
            return True
        if self._has_unique_index(
            conn, "ac_fit_ap_resources", ("ac_device_uuid", "serial_number")
        ):
            return True
        return False

    def _rebuild_fit_ap_resource_table(self, conn: sqlite3.Connection) -> None:
        """Rebuild only the legacy resource table while preserving data and dependents."""

        table_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'ac_fit_ap_resources'"
        ).fetchone()
        create_sql = str(table_row["sql"] or "") if table_row else ""
        if not create_sql:
            raise DatabaseSchemaMismatchError("无法读取 ac_fit_ap_resources 表结构，拒绝重建")

        table_name = "ac_fit_ap_resources"
        temporary_name = "ac_fit_ap_resources__entity_scope_migration"
        if self._table_exists(conn, temporary_name):
            raise DatabaseSchemaMismatchError(
                "发现未完成的 ac_fit_ap_resources 迁移临时表，拒绝覆盖"
            )

        index_rows = conn.execute(
            """
            SELECT name, sql
            FROM sqlite_master
            WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL
            ORDER BY name
            """,
            (table_name,),
        ).fetchall()
        trigger_rows = conn.execute(
            """
            SELECT name, sql
            FROM sqlite_master
            WHERE type = 'trigger' AND sql IS NOT NULL
            ORDER BY name
            """,
        ).fetchall()
        trigger_rows = [
            row
            for row in trigger_rows
            if table_name.casefold() in str(row["sql"] or "").casefold()
        ]
        preserved_indexes = [
            dict(row)
            for row in index_rows
            if row["name"]
            not in {
                "idx_ac_fit_ap_resources_serial_identity_global",
                "idx_ac_fit_ap_resources_serial_identity_ac",
            }
            and tuple(self._index_columns(conn, str(row["name"])))
            != ("ac_device_uuid", "serial_number")
        ]
        preserved_triggers = [
            dict(row)
            for row in trigger_rows
            if row["name"]
            not in {
                "trg_ac_fit_ap_resources_serial_identity_insert",
                "trg_ac_fit_ap_resources_serial_identity_update",
            }
        ]

        for row in trigger_rows:
            conn.execute(f"DROP TRIGGER IF EXISTS {self._quote_identifier(row['name'])}")
        for row in index_rows:
            conn.execute(f"DROP INDEX IF EXISTS {self._quote_identifier(row['name'])}")

        conn.execute(
            f"ALTER TABLE {self._quote_identifier(table_name)} "
            f"RENAME TO {self._quote_identifier(temporary_name)}"
        )
        create_sql = re.sub(
            r"(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)[`\"\[]?"
            r"ac_fit_ap_resources[`\"\]]?",
            r"\1ac_fit_ap_resources",
            create_sql,
            count=1,
            flags=re.IGNORECASE,
        )
        create_sql = re.sub(
            r"\s+UNIQUE\s*$", "", create_sql, flags=re.IGNORECASE
        )
        create_sql = re.sub(
            r",\s*UNIQUE\s*\(\s*ac_device_uuid\s*,\s*serial_number\s*\)",
            "",
            create_sql,
            flags=re.IGNORECASE,
        )
        create_sql = re.sub(
            r",\s*UNIQUE\s*\(\s*ap_uuid\s*\)",
            "",
            create_sql,
            flags=re.IGNORECASE,
        )
        create_sql = re.sub(
            r"(\bap_uuid\s+TEXT\s+NOT\s+NULL)\s+UNIQUE\b",
            r"\1",
            create_sql,
            flags=re.IGNORECASE,
        )
        create_sql = create_sql.rstrip().rstrip(";").rstrip()
        if not re.search(
            r"UNIQUE\s*\(\s*ac_device_uuid\s*,\s*ap_uuid\s*\)",
            create_sql,
            flags=re.IGNORECASE,
        ):
            closing = create_sql.rfind(")")
            if closing < 0:
                raise DatabaseSchemaMismatchError("无法解析 ac_fit_ap_resources 表结构，拒绝重建")
            create_sql = (
                f"{create_sql[:closing]},\n    UNIQUE(ac_device_uuid, ap_uuid)"
                f"{create_sql[closing:]}"
            )
        conn.execute(create_sql)

        columns = [
            str(row["name"])
            for row in conn.execute(
                f"PRAGMA table_info({self._quote_identifier(temporary_name)})"
            ).fetchall()
        ]
        quoted_columns = ", ".join(self._quote_identifier(column) for column in columns)
        conn.execute(
            f"INSERT INTO {self._quote_identifier(table_name)} ({quoted_columns}) "
            f"SELECT {quoted_columns} FROM {self._quote_identifier(temporary_name)}"
        )
        conn.execute(f"DROP TABLE {self._quote_identifier(temporary_name)}")

        for row in preserved_indexes:
            conn.execute(str(row["sql"]))
        for row in preserved_triggers:
            conn.execute(str(row["sql"]))

    @staticmethod
    def _has_unique_index(
        conn: sqlite3.Connection, table_name: str, expected_columns: tuple[str, ...]
    ) -> bool:
        return any(
            bool(row["unique"])
            and tuple(Database._index_columns(conn, str(row["name"]))) == expected_columns
            for row in conn.execute(
                f"PRAGMA index_list({Database._quote_identifier(table_name)})"
            ).fetchall()
        )

    @staticmethod
    def _index_columns(conn: sqlite3.Connection, index_name: str) -> list[str]:
        return [
            str(row["name"])
            for row in conn.execute(
                f"PRAGMA index_info({Database._quote_identifier(index_name)})"
            ).fetchall()
            if row["name"] is not None
        ]

    @staticmethod
    def _quote_identifier(value: object) -> str:
        return '"' + str(value).replace('"', '""') + '"'

    def _requires_fit_ap_serial_unique_migration(
        self, conn: sqlite3.Connection
    ) -> bool:
        if not self._table_exists(conn, "ac_fit_ap_resources") or not self._table_exists(
            conn, "ap_entities"
        ):
            return False
        if not self._column_exists(
            conn, "ac_fit_ap_resources", "serial_identity_key"
        ) or not self._column_exists(conn, "ap_entities", "serial_identity_key"):
            return True
        expected_objects = {
            "idx_ap_entities_serial_identity_global",
            "idx_ac_fit_ap_resources_serial_identity_ac",
            "trg_ap_entities_serial_identity_insert",
            "trg_ap_entities_serial_identity_update",
            "trg_ac_fit_ap_resources_serial_identity_insert",
            "trg_ac_fit_ap_resources_serial_identity_update",
        }
        objects = {
            str(row["name"])
            for row in conn.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE name IN (?, ?, ?, ?, ?, ?)
                """,
                tuple(expected_objects),
            ).fetchall()
        }
        if objects != expected_objects:
            return True
        if self._table_exists(conn, "ap_entities") and self._has_unique_index(
            conn, "ap_entities", ("site_id", "serial_number")
        ):
            return True
        return self._fit_ap_resource_table_requires_rebuild(
            conn
        ) or self._fit_ap_current_table_requires_rebuild(
            conn, "ac_fit_ap_details", ("ac_device_uuid", "ap_uuid")
        ) or self._fit_ap_current_table_requires_rebuild(
            conn, "ac_fit_ap_radio_details", ("ac_device_uuid", "ap_uuid", "radio_id")
        ) or self._fit_ap_current_table_requires_rebuild(
            conn, "fit_ap_lldp_current", ("ac_device_uuid", "ap_uuid")
        )

    def _backfill_ap_optical_treatment_serial_numbers(self, conn: sqlite3.Connection) -> None:
        """Backfill only uniquely resolvable treatment serial numbers.

        Treatment rows are historical business records, while FIT-AP resources
        and AP entities are the current identity authority. UUID and explicit
        MAC matches are safe; AP names are intentionally never used here.
        """

        counts = {"MATCHED": 0, "UNMATCHED": 0, "AMBIGUOUS": 0}
        if not self._table_exists(conn, "ap_optical_treatment"):
            return

        source_rows: list[sqlite3.Row] = []
        for table in ("ac_fit_ap_resources", "ap_entities"):
            if not (
                self._table_exists(conn, table)
                and self._column_exists(conn, table, "ap_uuid")
                and self._column_exists(conn, table, "serial_number")
            ):
                continue
            source_rows.extend(
                conn.execute(
                    f"SELECT ap_uuid, ap_mac, serial_number FROM {table}"
                ).fetchall()
            )

        by_uuid: dict[str, set[str]] = {}
        by_mac: dict[str, set[str]] = {}
        for source in source_rows:
            serial = self._clean_migration_identity_value(source["serial_number"])
            if not serial:
                continue
            ap_uuid = self._clean_migration_identity_value(source["ap_uuid"])
            if ap_uuid:
                by_uuid.setdefault(ap_uuid.casefold(), set()).add(serial)
            ap_mac = self._normalize_migration_mac(source["ap_mac"])
            if ap_mac:
                by_mac.setdefault(ap_mac, set()).add(serial)

        for treatment in conn.execute(
            "SELECT id, ap_uuid, ap_identity, ap_mac, serial_number "
            "FROM ap_optical_treatment WHERE trim(coalesce(serial_number, '')) = ''"
        ).fetchall():
            candidate_sets: list[set[str]] = []
            ap_uuid = self._clean_migration_identity_value(
                treatment["ap_uuid"] or treatment["ap_identity"]
            )
            if ap_uuid and by_uuid.get(ap_uuid.casefold()):
                candidate_sets.append(by_uuid[ap_uuid.casefold()])
            ap_mac = self._normalize_migration_mac(treatment["ap_mac"])
            if ap_mac and by_mac.get(ap_mac):
                candidate_sets.append(by_mac[ap_mac])
            candidates = set().union(*candidate_sets) if candidate_sets else set()
            if len(candidates) == 1:
                serial = next(iter(candidates))
                conn.execute(
                    "UPDATE ap_optical_treatment SET serial_number = ? WHERE id = ?",
                    (serial, treatment["id"]),
                )
                counts["MATCHED"] += 1
            elif len(candidates) > 1:
                counts["AMBIGUOUS"] += 1
            else:
                counts["UNMATCHED"] += 1

        now = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            """
            INSERT INTO schema_metadata (key, value, created_at, updated_at)
            VALUES ('ap_optical_treatment_serial_backfill', ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (json.dumps(counts, ensure_ascii=True, sort_keys=True), now, now),
        )
        try:
            from netconsole.core import app_logger

            app_logger.log_info(
                "AP_OPTICAL_TREATMENT_SERIAL_BACKFILL",
                " ".join(f"{key.lower()}={value}" for key, value in counts.items()),
            )
        except Exception:
            pass

    def _backfill_trackside_ap_optical_lifecycle(self, conn: sqlite3.Connection) -> None:
        """Seed the independent lifecycle from the legacy AP treatment summary."""

        if not self._table_exists(conn, "trackside_ap_optical_lifecycle") or not self._table_exists(
            conn, "ap_optical_treatment"
        ):
            return
        rows = conn.execute("SELECT * FROM ap_optical_treatment").fetchall()
        for row in rows:
            item = dict(row)
            site_id = str(item.get("site_id") or "").strip()
            ap_uuid = str(item.get("ap_uuid") or "").strip()
            optical_interface = normalize_interface_name(item.get("switch_interface"))
            first_at = str(item.get("first_detected_at") or "").strip()
            if (
                not site_id
                or not ap_uuid
                or not optical_interface
                or not first_at
                or not self._is_trackside_ap_identity(conn, site_id=site_id, ap_uuid=ap_uuid)
            ):
                continue
            status = "ACTIVE" if str(item.get("current_status") or "").upper() == "ABNORMAL" else "RECOVERED"
            last_attenuation = str(item.get("last_abnormal_at") or "").strip() or first_at
            last_recovered = str(item.get("last_resolved_at") or "").strip() if status == "RECOVERED" else ""
            device_uid = str(item.get("switch_device_id") or "").strip()
            now = str(item.get("updated_at") or item.get("created_at") or datetime.now().isoformat(timespec="seconds"))
            conn.execute(
                """
                INSERT OR IGNORE INTO trackside_ap_optical_lifecycle (
                    site_id, ap_uuid, optical_interface, status,
                    first_attenuation_at, last_attenuation_at, last_recovered_at,
                    severity, threshold_dbm, threshold_basis, current_rx_dbm,
                    device_uid, device_name, interface_identity, source_revision,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 'legacy_ap_optical_treatment', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    site_id,
                    ap_uuid,
                    optical_interface,
                    status,
                    first_at,
                    last_attenuation,
                    last_recovered,
                    str(
                        item.get("current_abnormal_side")
                        or item.get("first_abnormal_side")
                        or ""
                    ).strip(),
                    str(item.get("current_switch_rx_dbm") or item.get("current_ap_rx_dbm") or "").strip(),
                    device_uid,
                    str(item.get("switch_name") or "").strip(),
                    f"{device_uid}:{optical_interface}" if device_uid else optical_interface,
                    str(item.get("source_revision") or "").strip(),
                    now,
                    now,
                ),
            )

    @staticmethod
    def _is_trackside_ap_identity(
        conn: sqlite3.Connection, *, site_id: str, ap_uuid: str
    ) -> bool:
        try:
            return conn.execute(
                """
                SELECT 1
                FROM ap_identity_entities e
                JOIN ap_extension_points p
                  ON p.id = CAST(REPLACE(e.base_record_id, 'ap:', '') AS INTEGER)
                WHERE e.ac_ap_uuid = ?
                  AND e.site_id IN (?, 'current')
                  AND COALESCE(p.site_id, '') IN ('', ?)
                LIMIT 1
                """,
                (ap_uuid, site_id, site_id),
            ).fetchone() is not None
        except sqlite3.Error:
            return False

    @staticmethod
    def _clean_migration_identity_value(value: object) -> str:
        text = str(value or "").strip()
        return "" if text.casefold() in {"", "-", "--", "n/a", "na", "none", "null", "unknown"} else text

    @staticmethod
    def _normalize_migration_mac(value: object) -> str:
        text = str(value or "").strip().casefold()
        if not re.fullmatch(
            r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}"
            r"|(?:[0-9a-f]{4}[.-]){2}[0-9a-f]{4}"
            r"|[0-9a-f]{12}",
            text,
        ):
            return ""
        return re.sub(r"[-:.]", "", text)

    def _apply_device_address_migration(self, conn: sqlite3.Connection) -> None:
        if not self._table_exists(conn, "devices"):
            return
        if not self._column_exists(conn, "devices", "normalized_primary_address"):
            conn.execute(
                "ALTER TABLE devices ADD COLUMN normalized_primary_address TEXT"
            )
        rows = conn.execute(
            """
            SELECT id, name, primary_address
            FROM devices
            ORDER BY id
            """
        ).fetchall()
        normalized_rows: list[tuple[str | None, str, int]] = []
        by_address: dict[str, list[sqlite3.Row]] = {}
        invalid: list[sqlite3.Row] = []
        for row in rows:
            raw_address = str(row["primary_address"] or "")
            try:
                normalized = normalize_ip_address(raw_address)
            except InvalidDeviceAddressError:
                invalid.append(row)
                continue
            if normalized:
                by_address.setdefault(normalized, []).append(row)
            normalized_rows.append((normalized, normalized or "", int(row["id"])))
        conflicts = {
            address: values
            for address, values in by_address.items()
            if len(values) > 1
        }
        if invalid or conflicts:
            parts: list[str] = []
            site_name = self._site_name()
            for row in invalid:
                parts.append(
                    f"局点={site_name} 主地址={row['primary_address']} "
                    f"设备ID={row['id']} 设备名称={row['name']}（非法地址）"
                )
            for address, values in conflicts.items():
                devices = "；".join(
                    f"设备ID={row['id']} 设备名称={row['name']}" for row in values
                )
                parts.append(f"局点={site_name} 主地址={address} {devices}")
            raise DeviceAddressMigrationError(
                "设备主地址迁移被历史数据阻止，原数据库未修改："
                + " | ".join(parts)
            )
        conn.executemany(
            """
            UPDATE devices
            SET normalized_primary_address = ?,
                primary_address = ?
            WHERE id = ?
            """,
            normalized_rows,
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_normalized_primary_address
            ON devices(normalized_primary_address)
            WHERE normalized_primary_address IS NOT NULL
              AND normalized_primary_address <> ''
            """
        )
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or str(integrity[0]).casefold() != "ok":
            raise sqlite3.DatabaseError("设备数据库迁移后完整性校验失败")

    def _requires_device_address_migration(self, conn: sqlite3.Connection) -> bool:
        if not self._table_exists(conn, "devices"):
            return False
        if not self._column_exists(conn, "devices", "normalized_primary_address"):
            return True
        index = conn.execute(
            """
            SELECT 1
            FROM sqlite_master
            WHERE type = 'index'
              AND name = 'uq_devices_normalized_primary_address'
            LIMIT 1
            """
        ).fetchone()
        if index is None:
            return True
        return conn.execute(
            """
            SELECT 1
            FROM devices
            WHERE COALESCE(normalized_primary_address, '') <>
                  CASE
                      WHEN TRIM(COALESCE(primary_address, '')) = '' THEN ''
                      ELSE TRIM(primary_address)
                  END
            LIMIT 1
            """
        ).fetchone() is not None

    def _device_engineering_retired(self, conn: sqlite3.Connection) -> bool:
        return self._table_exists(conn, "schema_metadata") and conn.execute(
            "SELECT 1 FROM schema_metadata WHERE key='legacy_device_engineering_retired' AND value='1'"
        ).fetchone() is not None

    def _requires_device_classification_migration(
        self, conn: sqlite3.Connection
    ) -> bool:
        if not self._table_exists(conn, "devices"):
            return False
        missing_columns = self._missing_device_classification_columns(conn)
        if missing_columns:
            return True
        indexes = {
            str(row["name"])
            for row in conn.execute("PRAGMA index_list(devices)").fetchall()
        }
        if any(index not in indexes for index in self._required_classification_indexes(conn)):
            return True
        return (
            conn.execute(
                f"""
                SELECT 1
                FROM devices
                WHERE {self._legacy_phase_invalid_sql(conn)}
                   work_scope_status IS NULL
                   OR TRIM(work_scope_status) = ''
                LIMIT 1
                """
            ).fetchone()
            is not None
        )

    def _requires_ap_identity_schema_migration(self, conn: sqlite3.Connection) -> bool:
        if not self._table_exists(conn, "ap_identity_index_state"):
            return True
        if not self._table_exists(conn, "ap_identity_radio_evidence"):
            return True
        required_columns = {
            "source_revision",
            "actual_radio_alias_count",
            "actual_bssid_alias_count",
            "actual_bbssid_alias_count",
            "derived_alias_count",
            "ambiguous_alias_count",
            "build_duration_ms",
            "diagnostics_json",
        }
        columns = {
            str(row["name"])
            for row in conn.execute(
                "PRAGMA table_info(ap_identity_index_state)"
            ).fetchall()
        }
        return not required_columns <= columns

    def _backfill_ap_identity_radio_evidence(
        self,
        conn: sqlite3.Connection,
    ) -> None:
        """Preserve latest BBSSID identity evidence outside legacy history."""

        if not self._table_exists(conn, "ap_identity_radio_evidence"):
            return
        source_state = (
            conn.execute(
                """
                SELECT revision, updated_at
                FROM ap_identity_source_state
                WHERE site_id='current'
                """
            ).fetchone()
            if self._table_exists(conn, "ap_identity_source_state")
            else None
        )
        if self._table_exists(conn, "ac_fit_ap_radio_history"):
            conn.execute(
                """
                INSERT OR IGNORE INTO ap_identity_radio_evidence (
                    ap_uuid, rid, bbssid, collected_at, updated_at
                )
                SELECT h.ap_uuid,
                       h.rid,
                       trim(h.bbssid),
                       h.collected_at,
                       COALESCE(
                           NULLIF(h.created_at, ''),
                           NULLIF(h.collected_at, ''),
                           strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                       )
                FROM ac_fit_ap_radio_history h
                JOIN (
                    SELECT ap_uuid, rid, MAX(id) AS latest_id
                    FROM ac_fit_ap_radio_history
                    WHERE ap_uuid IS NOT NULL
                      AND trim(ap_uuid) != ''
                      AND rid BETWEEN 1 AND 3
                      AND bbssid IS NOT NULL
                      AND trim(bbssid) != ''
                    GROUP BY ap_uuid, rid
                ) latest ON latest.latest_id = h.id
                """
            )
        if not (
            self._table_exists(conn, "ap_identity_mac_aliases")
            and self._table_exists(conn, "ap_identity_entities")
        ):
            self._restore_ap_identity_source_state(conn, source_state)
            return
        conn.execute(
            """
            INSERT OR IGNORE INTO ap_identity_radio_evidence (
                ap_uuid, rid, bbssid, collected_at, updated_at
            )
            SELECT e.ac_ap_uuid,
                   a.radio_id,
                   COALESCE(NULLIF(trim(a.mac_display), ''), a.mac_key),
                   NULL,
                   COALESCE(
                       NULLIF(a.updated_at, ''),
                       NULLIF(a.created_at, ''),
                       strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                   )
            FROM ap_identity_mac_aliases a
            JOIN (
                SELECT entity_id, radio_id, MAX(alias_id) AS latest_alias_id
                FROM ap_identity_mac_aliases
                WHERE site_id = 'current'
                  AND alias_type = 'ac_bbssid'
                  AND source = 'ac_runtime'
                  AND is_active = 1
                  AND radio_id BETWEEN 1 AND 3
                GROUP BY entity_id, radio_id
            ) latest ON latest.latest_alias_id = a.alias_id
            JOIN ap_identity_entities e ON e.entity_id = a.entity_id
            WHERE e.site_id = 'current'
              AND e.ac_ap_uuid IS NOT NULL
              AND trim(e.ac_ap_uuid) != ''
              AND COALESCE(NULLIF(trim(a.mac_display), ''), trim(a.mac_key)) != ''
            """
        )

        self._restore_ap_identity_source_state(conn, source_state)

    @staticmethod
    def _restore_ap_identity_source_state(
        conn: sqlite3.Connection,
        source_state: sqlite3.Row | None,
    ) -> None:
        """Do not treat an authority-preserving backfill as a source change."""

        if source_state is None:
            return
        conn.execute(
            """
            UPDATE ap_identity_source_state
            SET revision=?, updated_at=?
            WHERE site_id='current'
            """,
            (int(source_state["revision"]), str(source_state["updated_at"] or "")),
        )

    def _requires_trackside_ap_location_migration(
        self, conn: sqlite3.Connection
    ) -> bool:
        if not self._table_exists(conn, "ap_extension_points"):
            return False
        if any(
            not self._column_exists(conn, "ap_extension_points", column)
            for column in TRACKSIDE_AP_LOCATION_COLUMNS
        ):
            return True
        placeholders = ", ".join("?" for _ in TRACKSIDE_AP_LOCATION_CLASSES)
        return (
            conn.execute(
                f"""
                SELECT 1
                FROM ap_extension_points
                WHERE location_class IS NULL
                   OR TRIM(location_class) = ''
                   OR UPPER(TRIM(location_class)) NOT IN ({placeholders})
                   OR participates_in_mainline IS NULL
                   OR location_class_source IS NULL
                   OR TRIM(location_class_source) = ''
                LIMIT 1
                """,
                TRACKSIDE_AP_LOCATION_CLASSES,
            ).fetchone()
            is not None
        )

    def _requires_rail_base_identity_migration(
        self, conn: sqlite3.Connection
    ) -> bool:
        required = (
            ("ap_extension_points", "station_id"),
            ("ap_extension_points", "section_id"),
        )
        if not self._device_engineering_retired(conn):
            required += (("devices", "station_id"),)
        if any(
            self._table_exists(conn, table)
            and not self._column_exists(conn, table, column)
            for table, column in required
        ):
            return True
        if not self._table_exists(conn, "ap_extension_points"):
            return False
        return conn.execute(
            """
            SELECT 1 FROM ap_extension_points
            WHERE belong_type IN ('__base_station__', '__base_section__')
              AND (
                (belong_type = '__base_station__' AND TRIM(COALESCE(station_id, '')) = '')
                OR
                (belong_type = '__base_section__' AND TRIM(COALESCE(section_id, '')) = '')
              )
            LIMIT 1
            """
        ).fetchone() is not None

    @staticmethod
    def _backfill_rail_base_master_ids(conn: sqlite3.Connection) -> None:
        if not Database._table_exists(conn, "ap_extension_points"):
            return
        rows = conn.execute(
            """
            SELECT id, site_id, belong_type, station_id, section_id, raw_payload_json
            FROM ap_extension_points
            WHERE belong_type IN ('__base_station__', '__base_section__')
            """
        ).fetchall()
        for row in rows:
            try:
                metadata = json.loads(str(row["raw_payload_json"] or "{}"))
            except (TypeError, ValueError, json.JSONDecodeError):
                metadata = {}
            if row["belong_type"] == "__base_station__" and not str(
                row["station_id"] or ""
            ).strip():
                node_uid = str(metadata.get("node_uid") or "").strip() or str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"netconsole:{row['site_id']}:station:ap:{row['id']}",
                    )
                )
                station_id = (
                    "station:"
                    + hashlib.sha1(node_uid.encode("utf-8")).hexdigest()[:12]
                )
                conn.execute(
                    "UPDATE ap_extension_points SET station_id = ? WHERE id = ?",
                    (station_id, int(row["id"])),
                )
            elif row["belong_type"] == "__base_section__" and not str(
                row["section_id"] or ""
            ).strip():
                identity = str(metadata.get("generation_key") or f"ap:{row['id']}")
                section_id = (
                    "section:"
                    + hashlib.sha1(identity.encode("utf-8")).hexdigest()[:12]
                )
                conn.execute(
                    "UPDATE ap_extension_points SET section_id = ? WHERE id = ?",
                    (section_id, int(row["id"])),
                )

    def _validate_rail_base_identity_migration(
        self, conn: sqlite3.Connection
    ) -> None:
        required = (
            ("ap_extension_points", "station_id"),
            ("ap_extension_points", "section_id"),
        )
        if not self._device_engineering_retired(conn):
            required += (("devices", "station_id"),)
        missing = [
            f"{table}.{column}"
            for table, column in required
            if not self._table_exists(conn, table)
            or not self._column_exists(conn, table, column)
        ]
        if missing:
            raise sqlite3.DatabaseError(
                "轨道基础资料稳定关联字段迁移不完整: " + ",".join(missing)
            )
        blank_master = conn.execute(
            """
            SELECT belong_type FROM ap_extension_points
            WHERE (belong_type = '__base_station__' AND TRIM(station_id) = '')
               OR (belong_type = '__base_section__' AND TRIM(section_id) = '')
            LIMIT 1
            """
        ).fetchone()
        if blank_master is not None:
            raise sqlite3.DatabaseError("轨道基础资料主记录稳定 ID 迁移不完整")
        expected_indexes = {
            "devices": {"idx_devices_station_id"},
            "ap_extension_points": {
                "idx_ap_extension_points_station_id",
                "idx_ap_extension_points_section_id",
                "idx_base_station_id_unique",
                "idx_base_section_id_unique",
            },
        }
        if self._device_engineering_retired(conn):
            expected_indexes.pop("devices")
        for table, names in expected_indexes.items():
            actual = {
                str(row["name"])
                for row in conn.execute(f"PRAGMA index_list({table})").fetchall()
            }
            if not names <= actual:
                raise sqlite3.DatabaseError(
                    "轨道基础资料稳定关联索引迁移不完整: "
                    + ",".join(sorted(names - actual))
                )

    def _migrate_trackside_ap_locations(
        self,
        conn: sqlite3.Connection,
        *,
        location_column_existed: bool,
        participation_column_existed: bool,
        source_column_existed: bool,
    ) -> None:
        rows = conn.execute(
            """
            SELECT id, belong_type, station_name, section_name, yard_name,
                   area_name, install_scene, location_desc, location_class,
                   participates_in_mainline, location_class_source
            FROM ap_extension_points
            """
        ).fetchall()
        for row in rows:
            raw_class = (
                str(row["location_class"] or "").strip()
                if location_column_existed
                else ""
            )
            normalized = _normalized_trackside_ap_location_class(raw_class)
            inferred = False
            if not normalized:
                normalized = _legacy_trackside_ap_location_class(dict(row))
                inferred = True

            raw_source = (
                str(row["location_class_source"] or "").strip()
                if source_column_existed
                else ""
            )
            if raw_source:
                source = raw_source
            elif inferred:
                source = (
                    "DEFAULT_MAINLINE"
                    if normalized == "MAINLINE"
                    else "LEGACY_INFERRED"
                )
            else:
                source = (
                    "DEFAULT_MAINLINE"
                    if normalized == "MAINLINE"
                    else "EXPLICIT"
                )

            participates = (
                bool(row["participates_in_mainline"])
                if participation_column_existed
                and row["participates_in_mainline"] is not None
                else normalized == "MAINLINE"
            )
            if (
                raw_class == normalized
                and raw_source == source
                and participation_column_existed
                and row["participates_in_mainline"] is not None
                and bool(row["participates_in_mainline"]) == participates
            ):
                continue
            conn.execute(
                """
                UPDATE ap_extension_points
                SET location_class = ?,
                    participates_in_mainline = ?,
                    location_class_source = ?
                WHERE id = ?
                """,
                (normalized, int(participates), source, int(row["id"])),
            )

    def _validate_trackside_ap_location_migration(
        self, conn: sqlite3.Connection
    ) -> None:
        if not self._table_exists(conn, "ap_extension_points"):
            raise sqlite3.DatabaseError("轨旁 AP 表缺失")
        missing = [
            column
            for column in TRACKSIDE_AP_LOCATION_COLUMNS
            if not self._column_exists(conn, "ap_extension_points", column)
        ]
        if missing:
            raise sqlite3.DatabaseError(
                "轨旁 AP 位置字段迁移不完整: " + ",".join(missing)
            )
        placeholders = ", ".join("?" for _ in TRACKSIDE_AP_LOCATION_CLASSES)
        invalid = conn.execute(
            f"""
            SELECT COUNT(*)
            FROM ap_extension_points
            WHERE location_class IS NULL
               OR UPPER(TRIM(location_class)) NOT IN ({placeholders})
               OR participates_in_mainline IS NULL
               OR location_class_source IS NULL
               OR TRIM(location_class_source) = ''
            """,
            TRACKSIDE_AP_LOCATION_CLASSES,
        ).fetchone()
        if invalid and int(invalid[0]) > 0:
            raise sqlite3.DatabaseError("轨旁 AP 位置分类迁移不完整")

    def _validate_device_classification_migration(
        self, conn: sqlite3.Connection
    ) -> None:
        missing_columns = self._missing_device_classification_columns(conn)
        if missing_columns:
            raise sqlite3.DatabaseError(
                "设备分类字段迁移不完整: " + ",".join(missing_columns)
            )
        indexes = {
            str(row["name"])
            for row in conn.execute("PRAGMA index_list(devices)").fetchall()
        }
        missing_indexes = [
            index for index in self._required_classification_indexes(conn) if index not in indexes
        ]
        if missing_indexes:
            raise sqlite3.DatabaseError(
                "设备分类索引迁移不完整: " + ",".join(missing_indexes)
            )
        invalid_defaults = conn.execute(
            f"""
            SELECT COUNT(*)
            FROM devices
            WHERE {self._legacy_phase_invalid_sql(conn)}
               work_scope_status IS NULL
               OR TRIM(work_scope_status) = ''
               OR work_scope_status NOT IN ('included', 'excluded')
            """
        ).fetchone()
        if invalid_defaults and int(invalid_defaults[0]) > 0:
            raise sqlite3.DatabaseError("设备分类默认值迁移不完整")

    def _required_classification_indexes(self, conn: sqlite3.Connection) -> tuple[str, ...]:
        return tuple(index for index in DEVICE_CLASSIFICATION_INDEXES
                     if index != "idx_devices_project_phase" or not self._device_engineering_retired(conn))

    def _legacy_phase_invalid_sql(self, conn: sqlite3.Connection) -> str:
        if self._device_engineering_retired(conn):
            return ""
        return "project_phase IS NULL OR TRIM(project_phase) = '' OR project_phase NOT IN ('phase_1', 'phase_2', 'phase_3', 'other', 'unspecified') OR"

    def _missing_device_classification_columns(
        self, conn: sqlite3.Connection
    ) -> list[str]:
        return [
            column
            for column in DEVICE_CLASSIFICATION_COLUMNS
            if (column != "project_phase" or not self._device_engineering_retired(conn))
            and not self._column_exists(conn, "devices", column)
        ]

    def _validate_legacy_operation_status_values(
        self, conn: sqlite3.Connection
    ) -> None:
        placeholders = ", ".join("?" for _ in LEGACY_OPERATION_STATUS_VALUES)
        rows = conn.execute(
            f"""
            SELECT operation_status, COUNT(*) AS count
            FROM devices
            WHERE TRIM(COALESCE(operation_status, '')) <> ''
              AND LOWER(TRIM(operation_status)) NOT IN ({placeholders})
            GROUP BY operation_status
            ORDER BY operation_status
            """,
            LEGACY_OPERATION_STATUS_VALUES,
        ).fetchall()
        if rows:
            values = ", ".join(
                f"{row['operation_status']}={int(row['count'])}" for row in rows
            )
            raise DatabaseSchemaMismatchError(
                "旧投运状态存在无法安全映射的值，原数据库未修改：" + values
            )

    def _legacy_operation_status_counts(
        self, conn: sqlite3.Connection
    ) -> dict[str, int]:
        if not self._column_exists(conn, "devices", "operation_status"):
            return {}
        return {
            str(row["operation_status"] or "<empty>"): int(row["count"])
            for row in conn.execute(
                """
                SELECT operation_status, COUNT(*) AS count
                FROM devices
                GROUP BY operation_status
                ORDER BY operation_status
                """
            ).fetchall()
        }

    def _backup_before_device_migration(
        self, source: sqlite3.Connection, migration_name: str
    ) -> Path:
        if self.path.parent.name.casefold() == "db":
            backup_dir = (
                self.path.parent.parent
                / "files"
                / "backups"
                / "database-migrations"
            )
        else:
            backup_dir = self.path.parent / "backups" / "database-migrations"
        backup_dir.mkdir(parents=True, exist_ok=True)
        site_key = hashlib.sha256(
            self._site_name().encode("utf-8")
        ).hexdigest()[:10]
        fingerprint = self._device_migration_fingerprint(source)
        reusable = sorted(
            backup_dir.glob(
                f"devices-site-{site_key}-before-{migration_name}-*-{fingerprint}.sqlite"
            ),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for candidate in reusable:
            if self._backup_integrity_ok(candidate):
                self._log_backup_event(
                    "DATABASE_MIGRATION_BACKUP_REUSED",
                    candidate,
                    migration_name,
                    fingerprint,
                )
                return candidate
        target = backup_dir / (
            f"devices-site-{site_key}-before-{migration_name}-"
            f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-"
            f"{uuid.uuid4().hex[:8]}-{fingerprint}.sqlite"
        )
        try:
            with closing(connect_sqlite(target, foreign_keys=True)) as destination:
                source.backup(destination)
                self._assert_integrity(
                    destination, "设备数据库迁移备份完整性校验失败"
                )
                destination.commit()
        except Exception:
            target.unlink(missing_ok=True)
            raise
        self._log_backup_event(
            "DATABASE_MIGRATION_BACKUP_CREATED",
            target,
            migration_name,
            fingerprint,
        )
        return target

    def _device_migration_fingerprint(
        self, source: sqlite3.Connection
    ) -> str:
        columns = [
            str(row["name"])
            for row in source.execute("PRAGMA table_info(devices)").fetchall()
        ]
        indexes = sorted(
            str(row["name"])
            for row in source.execute("PRAGMA index_list(devices)").fetchall()
        )
        summary = source.execute(
            """
            SELECT COUNT(*) AS device_count,
                   COALESCE(MAX(updated_at), '') AS latest_update
            FROM devices
            """
        ).fetchone()
        payload = {
            "schema_version": self._safe_schema_version(source),
            "columns": columns,
            "indexes": indexes,
            "device_count": int(summary["device_count"]) if summary else 0,
            "latest_update": str(summary["latest_update"]) if summary else "",
        }
        serialized = json.dumps(
            payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(serialized.encode("ascii")).hexdigest()[:16]

    @staticmethod
    def _backup_integrity_ok(path: Path) -> bool:
        try:
            uri = f"{path.resolve().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as conn:
                integrity = conn.execute("PRAGMA integrity_check").fetchone()
            return bool(
                integrity and str(integrity[0]).casefold() == "ok"
            )
        except sqlite3.Error:
            return False

    def _log_backup_event(
        self,
        event: str,
        path: Path,
        migration_name: str,
        fingerprint: str,
    ) -> None:
        try:
            from netconsole.core import app_logger

            app_logger.log_info(
                event,
                (
                    f"site={self._site_name()} database_path={self.path} "
                    f"migration={migration_name} backup_path={path} "
                    f"fingerprint={fingerprint}"
                ),
            )
        except Exception:
            pass

    def _site_name(self) -> str:
        try:
            return self.path.parent.parent.name or "unknown"
        except IndexError:
            return "unknown"

    @staticmethod
    def _all_schema_scripts(
        *, include_device_address_index: bool = True, include_legacy_ap_metadata: bool = True, retain_device_projection: bool = True
    ) -> tuple[str, ...]:
        scripts = [
            SCHEMA_METADATA_SCHEMA,
            DEVICES_SCHEMA,
            DEVICE_CREDENTIAL_STATE_SCHEMA,
            DEVICE_GROUPS_SCHEMA,
            COLLECT_RUNS_SCHEMA,
            DEVICE_FACTS_SCHEMA,
            DEVICE_INTERFACES_SCHEMA,
            DEVICE_OPTICAL_MODULES_SCHEMA,
            DEVICE_LLDP_NEIGHBORS_SCHEMA,
            rail_infrastructure_schema(retain_device_projection=retain_device_projection),
            DEVICE_FACTS_HISTORY_SCHEMA,
            DEVICE_INTERFACES_HISTORY_SCHEMA,
            DEVICE_INTERFACE_BOUNDED_SCHEMA,
            DEVICE_OPTICAL_MODULES_HISTORY_SCHEMA,
            DEVICE_LLDP_NEIGHBORS_HISTORY_SCHEMA,
            DEVICE_LLDP_BOUNDED_SCHEMA,
            DEVICE_LLDP_CHASSIS_BINDINGS_SCHEMA,
            LLDP_INCIDENT_SCHEMA,
            DEVICE_OPTICAL_BOUNDED_SCHEMA,
            AC_AP_SUMMARY_SCHEMA,
            AC_FIT_AP_RESOURCES_SCHEMA,
            AC_FIT_AP_DETAILS_SCHEMA,
            AC_FIT_AP_RADIO_DETAILS_SCHEMA,
            AP_EXTENSION_POINTS_SCHEMA,
            AP_EXTENSION_IMPORT_BATCHES_SCHEMA,
            AC_FIT_AP_RESOURCE_HISTORY_SCHEMA,
            AC_FIT_AP_UNAUTHENTICATED_SCHEMA,
            AC_FIT_AP_UNAUTHENTICATED_HISTORY_SCHEMA,
            AC_FIT_AP_UNAUTHENTICATED_SUMMARY_SCHEMA,
            AC_FIT_AP_OPTICAL_SCHEMA,
            AP_ENTITIES_SCHEMA,
            AP_IDENTITY_INDEX_SCHEMA,
            AP_RESOURCE_SNAPSHOTS_SCHEMA,
            AP_LLDP_HISTORY_SCHEMA,
            AP_OPTICAL_HISTORY_SCHEMA,
            TRACKSIDE_AP_VIEW_CACHE_SCHEMA,
            AC_STATION_AP_CAPACITY_SCHEMA,
            AC_TRACKSIDE_AP_PLAN_SCHEMA,
            AC_TRACKSIDE_AP_PLAN_SETTINGS_SCHEMA,
            AP_MANAGEMENT_VLAN_PLANNING_SCHEMA,
            AP_MANAGEMENT_VLAN_GROUP_SCHEMA,
            AP_MANAGEMENT_VLAN_GROUP_MEMBER_SCHEMA,
            AP_MANAGEMENT_VLAN_ASSIGNMENT_SCHEMA,
            AP_MANAGEMENT_VLAN_ALLOCATION_SCHEMA,
            AC_STATION_ONLINE_SUMMARY_HISTORY_SCHEMA,
            CURRENT_RECENT10_HISTORY_SCHEMA,
            AC_FIT_AP_OPTICAL_HISTORY_SCHEMA,
            AC_FIT_AP_LLDP_HISTORY_SCHEMA,
            FIT_AP_LLDP_BOUNDED_SCHEMA,
            OPTICAL_BOUNDED_SCHEMA,
            AC_FIT_AP_RADIO_HISTORY_SCHEMA,
            FIT_AP_RADIO_BOUNDED_SCHEMA,
            CONFIG_SNAPSHOTS_SCHEMA,
            _ap_identity_source_revision_schema(include_legacy_ap_metadata=include_legacy_ap_metadata),
            BASE_DATA_REVISION_SCHEMA,
            _trackside_ap_revision_schema(include_legacy_ap_metadata=include_legacy_ap_metadata),
        ]
        if include_legacy_ap_metadata:
            scripts.insert(scripts.index(AC_FIT_AP_RESOURCES_SCHEMA) + 1, AC_FIT_AP_METADATA_SCHEMA)
        if include_device_address_index:
            scripts.insert(2, DEVICE_PRIMARY_ADDRESS_INDEX_SCHEMA)
        return tuple(scripts)

    def _migrate_trackside_ap_vlan_allocation_references(
        self,
        conn: sqlite3.Connection,
    ) -> None:
        """移除参考 IP 唯一约束；事务由 initialize 统一提交或回滚。"""
        if not self._table_exists(conn, "rail_ap_vlan_allocations"):
            return
        row = conn.execute(
            """
            SELECT sql
            FROM sqlite_master
            WHERE type = 'table' AND name = 'rail_ap_vlan_allocations'
            """
        ).fetchone()
        if row is None:
            return
        definition = "".join(str(row["sql"] or "").upper().split())
        if "UNIQUE(PLANNED_IP)" not in definition:
            return
        conn.execute(
            """
            CREATE TABLE rail_ap_vlan_allocations_reference_migration (
                ap_id TEXT PRIMARY KEY,
                ap_name TEXT NOT NULL DEFAULT '',
                point_code TEXT NOT NULL DEFAULT '',
                station_id TEXT NOT NULL DEFAULT '',
                station_name TEXT NOT NULL DEFAULT '',
                section_name TEXT NOT NULL DEFAULT '',
                group_id TEXT NOT NULL,
                planned_ip TEXT NOT NULL,
                allocation_order INTEGER NOT NULL,
                is_manual INTEGER NOT NULL DEFAULT 0,
                is_locked INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL,
                group_source TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (group_id) REFERENCES rail_ap_vlan_groups(group_id) ON DELETE CASCADE,
                CHECK (is_manual IN (0, 1)),
                CHECK (is_locked IN (0, 1))
            )
            """
        )
        conn.execute(
            """
            INSERT INTO rail_ap_vlan_allocations_reference_migration (
                ap_id, ap_name, point_code, station_id, station_name,
                section_name, group_id, planned_ip, allocation_order,
                is_manual, is_locked, source, group_source, created_at, updated_at
            )
            SELECT
                ap_id, ap_name, point_code, station_id, station_name,
                section_name, group_id, planned_ip, allocation_order,
                is_manual, is_locked, source, group_source, created_at, updated_at
            FROM rail_ap_vlan_allocations
            """
        )
        conn.execute("DROP TABLE rail_ap_vlan_allocations")
        conn.execute(
            """
            ALTER TABLE rail_ap_vlan_allocations_reference_migration
            RENAME TO rail_ap_vlan_allocations
            """
        )
        conn.execute(
            """
            CREATE INDEX idx_rail_ap_vlan_allocations_group_order
            ON rail_ap_vlan_allocations(group_id, allocation_order)
            """
        )

    def _write_schema_version(self, conn: sqlite3.Connection) -> None:
        now = __import__("datetime").datetime.now().isoformat(timespec="seconds")
        conn.execute(
            """
            INSERT INTO schema_metadata (key, value, created_at, updated_at)
            VALUES ('schema_version', ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            WHERE schema_metadata.value != excluded.value
            """,
            (CURRENT_SCHEMA_VERSION, now, now),
        )

    @staticmethod
    def _schema_version(conn: sqlite3.Connection) -> str:
        row = conn.execute("SELECT value FROM schema_metadata WHERE key = 'schema_version'").fetchone()
        return str(row["value"]) if row is not None else ""

    def _safe_schema_version(self, conn: sqlite3.Connection) -> str:
        try:
            if not self._table_exists(conn, "schema_metadata"):
                return ""
            return self._schema_version(conn)
        except sqlite3.Error:
            return ""

    @staticmethod
    def _assert_integrity(conn: sqlite3.Connection, message: str) -> None:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or str(integrity[0]).casefold() != "ok":
            raise sqlite3.DatabaseError(message)

    def _log_migration_completed(
        self,
        *,
        schema_version_before: str,
        backup_path: Path | None,
        address_migration: bool,
        classification_migration: bool,
        fit_ap_entity_resource_scope_migration: bool,
        trackside_ap_location_migration: bool,
        trackside_ap_optical_lifecycle_migration: bool,
        rail_base_identity_migration: bool,
        legacy_operation_status_counts: dict[str, int],
    ) -> None:
        try:
            from netconsole.core import app_logger

            app_logger.log_info(
                "DATABASE_MIGRATION_COMPLETED",
                (
                    f"site={self._site_name()} database_path={self.path} "
                    f"schema_version_before={schema_version_before or '<missing>'} "
                    f"schema_version_after={CURRENT_SCHEMA_VERSION} "
                    f"address_migration={address_migration} "
                    f"classification_migration={classification_migration} "
                    "fit_ap_entity_resource_scope_migration="
                    f"{fit_ap_entity_resource_scope_migration} "
                    "trackside_ap_location_migration="
                    f"{trackside_ap_location_migration} "
                    "trackside_ap_optical_lifecycle_migration="
                    f"{trackside_ap_optical_lifecycle_migration} "
                    "rail_base_identity_migration="
                    f"{rail_base_identity_migration} "
                    "legacy_operation_status_counts="
                    f"{json.dumps(legacy_operation_status_counts, ensure_ascii=True, sort_keys=True)} "
                    f"backup_path={backup_path or '<none>'}"
                ),
            )
        except Exception:
            pass

    def _log_startup_maintenance(
        self, *, mode: str, elapsed_ms: float, checkpoint: bool
    ) -> None:
        try:
            from netconsole.core import app_logger

            app_logger.log_info(
                "DATABASE_STARTUP_MAINTENANCE",
                (
                    f"site={self._site_name()} database_path={self.path} "
                    f"mode={mode} elapsed_ms={round(elapsed_ms, 1)} "
                    f"checkpoint={checkpoint}"
                ),
            )
        except Exception:
            pass

    def _log_initialize_failure(
        self,
        exc: Exception,
        *,
        conn: sqlite3.Connection | None,
        stage: str,
        backup_path: Path | None,
        schema_version_before: str,
    ) -> None:
        missing_columns: list[str] = []
        missing_indexes: list[str] = []
        schema_version = schema_version_before
        diagnostic_error = ""
        try:
            if conn is not None:
                schema_version = self._safe_schema_version(conn) or schema_version
                if self._table_exists(conn, "devices"):
                    missing_columns = self._missing_device_classification_columns(conn)
                    indexes = {
                        str(row["name"])
                        for row in conn.execute(
                            "PRAGMA index_list(devices)"
                        ).fetchall()
                    }
                    missing_indexes = [
                        index
                        for index in DEVICE_CLASSIFICATION_INDEXES
                        if index not in indexes
                    ]
        except Exception as diagnostic_exc:
            diagnostic_error = (
                f"{diagnostic_exc.__class__.__name__}: {diagnostic_exc}"
            )
        try:
            from netconsole.core import app_logger

            app_logger.log_error(
                "DATABASE_INITIALIZE_FAILED",
                (
                    f"site={self._site_name()} database_path={self.path} "
                    f"stage={stage} backup_path={backup_path or '<none>'} "
                    f"exception_class={exc.__class__.__name__} "
                    f"sqlite_errorcode={getattr(exc, 'sqlite_errorcode', '')} "
                    f"sqlite_errorname={getattr(exc, 'sqlite_errorname', '')} "
                    f"error={exc} schema_version={schema_version or '<missing>'} "
                    f"missing_columns={','.join(missing_columns) or '<none>'} "
                    f"missing_indexes={','.join(missing_indexes) or '<none>'} "
                    f"diagnostic_error={diagnostic_error} "
                    f"traceback={''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))}"
                ),
            )
        except Exception:
            pass

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
            (table_name,),
        ).fetchone()
        return row is not None

    @staticmethod
    def _column_exists(conn: sqlite3.Connection, table_name: str, column_name: str) -> bool:
        return any(row["name"] == column_name for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall())

    @staticmethod
    def _schema_mismatch_message() -> str:
        return (
            "当前数据库结构缺少基础元数据，无法自动升级。"
            "原数据库未被自动修改，请使用已验证备份或受控迁移工具恢复。"
        )


def _database_initialize_lock(path: Path) -> threading.RLock:
    key = str(Path(path).resolve()).casefold()
    with _DATABASE_INITIALIZE_LOCKS_GUARD:
        return _DATABASE_INITIALIZE_LOCKS.setdefault(key, threading.RLock())

