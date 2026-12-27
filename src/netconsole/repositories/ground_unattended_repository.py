from __future__ import annotations

import json
import hashlib
import logging
import os
import sqlite3
import sys
import threading
import time
from collections import Counter, deque
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from netconsole.core.model_projection import project_row_for_model
from netconsole.models.api.ground_unattended import GroundUnattendedProfileDTO, HeartbeatConfigDTO
from netconsole.core.database import Database
from netconsole.core.sqlite_utils import configure_sqlite_connection, initialize_sqlite_wal
from netconsole.models.ground_inventory import SiteInventorySnapshot, freeze_inventory


_LOGGER = logging.getLogger(__name__)
_SLOW_TRANSACTION_MS = 100


def _filter_values(value: str | Iterable[str]) -> tuple[str, ...]:
    values = (value,) if isinstance(value, str) else value
    return tuple(dict.fromkeys(str(item).strip().casefold() for item in values if str(item).strip()))


SCHEMA = """
CREATE TABLE IF NOT EXISTS ground_unattended_heartbeat_config (
    site_id TEXT PRIMARY KEY,
    config_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ground_unattended_schema (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ground_unattended_profiles (
    site_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    schedule_start_time TEXT NOT NULL DEFAULT '07:00',
    schedule_end_time TEXT NOT NULL DEFAULT '23:00',
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    ac_poll_interval_seconds INTEGER NOT NULL DEFAULT 300,
    ac_mesh_link_poll_interval_seconds INTEGER NOT NULL DEFAULT 300,
    stationary_exclusion_minutes INTEGER NOT NULL DEFAULT 10,
    ac_stale_grace_seconds INTEGER NOT NULL DEFAULT 120,
    ac_ping_correlation_tolerance_seconds INTEGER NOT NULL DEFAULT 15,
    ap_switch_before_seconds INTEGER NOT NULL DEFAULT 5,
    ap_switch_after_seconds INTEGER NOT NULL DEFAULT 5,
    max_active_trains INTEGER NOT NULL DEFAULT 2,
    max_active_mrs INTEGER NOT NULL DEFAULT 4,
    max_starting_mrs INTEGER NOT NULL DEFAULT 2,
    max_finalizing_mrs INTEGER NOT NULL DEFAULT 2,
    deep_collection_master_enabled INTEGER NOT NULL DEFAULT 0,
    deep_fping_required INTEGER NOT NULL DEFAULT 1,
    deep_fping TEXT NOT NULL DEFAULT '{}',
    fleet_ping_interval_ms INTEGER NOT NULL DEFAULT 1000,
    fleet_ping_timeout_ms INTEGER NOT NULL DEFAULT 4000,
    fleet_ping_packet_size INTEGER NOT NULL DEFAULT 64,
    fleet_ping_shard_size INTEGER NOT NULL DEFAULT 12,
    fleet_ping_warmup_seconds INTEGER NOT NULL DEFAULT 10,
    ping_depot_trains_enabled INTEGER NOT NULL DEFAULT 0,
    udp_listen_host TEXT NOT NULL DEFAULT '0.0.0.0',
    udp_listen_port INTEGER NOT NULL DEFAULT 514,
    udp_queue_capacity INTEGER NOT NULL DEFAULT 20000,
    raw_flush_interval_seconds REAL NOT NULL DEFAULT 1.0,
    raw_flush_record_count INTEGER NOT NULL DEFAULT 100,
    event_batch_size INTEGER NOT NULL DEFAULT 100,
    event_batch_interval_seconds REAL NOT NULL DEFAULT 1.0,
    boot_time_tolerance_seconds INTEGER NOT NULL DEFAULT 120,
    config_check_cooldown_seconds INTEGER NOT NULL DEFAULT 1800,
    syslog_server_ip TEXT NOT NULL DEFAULT '',
    syslog_server_port INTEGER NOT NULL DEFAULT 514,
    syslog_transport TEXT NOT NULL DEFAULT 'UDP',
    syslog_receiver_auto_start_enabled INTEGER NOT NULL DEFAULT 0,
    boot_check_auto_start_enabled INTEGER NOT NULL DEFAULT 0,
    syslog_auto_repair_enabled INTEGER NOT NULL DEFAULT 0,
    ac_mesh_link_auto_collection_enabled INTEGER NOT NULL DEFAULT 0,
    allow_external_syslog_address INTEGER NOT NULL DEFAULT 0,
    ping_raw_retention_days INTEGER NOT NULL DEFAULT 30,
    syslog_raw_retention_days INTEGER NOT NULL DEFAULT 30,
    minimum_valid_collection_minutes INTEGER NOT NULL DEFAULT 10,
    preferred_collection_minutes INTEGER NOT NULL DEFAULT 20,
    maximum_collection_minutes INTEGER NOT NULL DEFAULT 30,
    start_jitter_seconds INTEGER NOT NULL DEFAULT 3,
    start_batch_size INTEGER NOT NULL DEFAULT 1,
    detail_retention_days INTEGER NOT NULL DEFAULT 30,
    summary_retention_days INTEGER NOT NULL DEFAULT 180,
    storage_warning_free_gb REAL NOT NULL DEFAULT 5.0,
    storage_critical_free_gb REAL NOT NULL DEFAULT 1.0,
    storage_io_profile TEXT NOT NULL DEFAULT 'AUTO',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ground_unattended_ac_basic_controls (
    device_uuid TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'STOPPED',
    last_success_at TEXT NOT NULL DEFAULT '',
    last_failure_at TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    poll_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    failure_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ground_unattended_priority_trains (
    site_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, train_id)
);

CREATE TABLE IF NOT EXISTS ground_unattended_runs (
    run_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_date TEXT NOT NULL,
    state TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    requested_action TEXT NOT NULL DEFAULT '',
    scheduled_start_at TEXT NOT NULL DEFAULT '',
    scheduled_end_at TEXT NOT NULL DEFAULT '',
    actual_started_at TEXT NOT NULL DEFAULT '',
    actual_ended_at TEXT NOT NULL DEFAULT '',
    ac_last_updated_at TEXT NOT NULL DEFAULT '',
    ac_freshness_status TEXT NOT NULL DEFAULT 'NO_DATA',
    ping_sample_count INTEGER NOT NULL DEFAULT 0,
    summary_json TEXT NOT NULL DEFAULT '{}',
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ground_runs_site_state
ON ground_unattended_runs(site_id, state, updated_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_run_sessions (
    session_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    run_date TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'RUNNING',
    stop_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ground_run_sessions_day
ON ground_unattended_run_sessions(site_id, run_date, started_at);
CREATE INDEX IF NOT EXISTS idx_ground_run_sessions_run
ON ground_unattended_run_sessions(site_id, run_id, started_at);

CREATE TABLE IF NOT EXISTS ground_unattended_train_runs (
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    run_date TEXT NOT NULL,
    train_id TEXT NOT NULL,
    train_no TEXT NOT NULL DEFAULT '',
    train_name TEXT NOT NULL DEFAULT '',
    location_class TEXT NOT NULL DEFAULT 'UNKNOWN',
    location_class_source TEXT NOT NULL DEFAULT 'UNDETERMINED',
    participates_in_mainline INTEGER NOT NULL DEFAULT 0,
    mainline_eligible INTEGER NOT NULL DEFAULT 0,
    mainline_reason_code TEXT NOT NULL DEFAULT 'NOT_EVALUATED',
    mainline_reason_text TEXT NOT NULL DEFAULT '未评估',
    coverage_status TEXT NOT NULL DEFAULT 'NOT_SEEN',
    priority INTEGER NOT NULL DEFAULT 0,
    ping_eligible INTEGER NOT NULL DEFAULT 0,
    ping_reason_code TEXT NOT NULL DEFAULT 'NOT_EVALUATED',
    ping_reason_text TEXT NOT NULL DEFAULT '未评估',
    deep_collection_eligible INTEGER NOT NULL DEFAULT 0,
    deep_collection_reason_code TEXT NOT NULL DEFAULT 'NOT_EVALUATED',
    deep_collection_reason_text TEXT NOT NULL DEFAULT '未评估',
    decision_revision INTEGER NOT NULL DEFAULT 0,
    decision_source TEXT NOT NULL DEFAULT 'NOT_EVALUATED',
    ping_inclusion_reason TEXT NOT NULL DEFAULT '',
    ping_exclusion_reason TEXT NOT NULL DEFAULT '',
    deep_exclusion_reason TEXT NOT NULL DEFAULT '',
    eligibility_status TEXT NOT NULL DEFAULT 'AC_UNKNOWN',
    exclusion_reason TEXT NOT NULL DEFAULT '',
    location_match_level TEXT NOT NULL DEFAULT 'UNMATCHED',
    location_match_reason TEXT NOT NULL DEFAULT '',
    resolved_ap_id TEXT NOT NULL DEFAULT '',
    resolved_ap_name TEXT NOT NULL DEFAULT '',
    raw_peer_ap_name TEXT NOT NULL DEFAULT '',
    raw_peer_ap_mac TEXT NOT NULL DEFAULT '',
    canonical_station_name TEXT NOT NULL DEFAULT '',
    current_ap_identity TEXT NOT NULL DEFAULT '',
    current_ap_name TEXT NOT NULL DEFAULT '',
    current_ap_mac TEXT NOT NULL DEFAULT '',
    station TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL DEFAULT '',
    mileage TEXT NOT NULL DEFAULT '',
    rssi INTEGER,
    same_ap_since TEXT NOT NULL DEFAULT '',
    same_ap_duration_seconds INTEGER NOT NULL DEFAULT 0,
    ac_snapshot_id INTEGER,
    ac_received_at TEXT NOT NULL DEFAULT '',
    endpoints_json TEXT NOT NULL DEFAULT '[]',
    ap_identity_diagnostics_json TEXT NOT NULL DEFAULT '{}',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    covered_rounds INTEGER NOT NULL DEFAULT 0,
    selection_reason TEXT NOT NULL DEFAULT '',
    failure_reason TEXT NOT NULL DEFAULT '',
    collection_started_at TEXT NOT NULL DEFAULT '',
    valid_duration_minutes REAL NOT NULL DEFAULT 0,
    operations_json TEXT NOT NULL DEFAULT '{}',
    sessions_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id, train_id)
);
CREATE INDEX IF NOT EXISTS idx_ground_train_runs_coverage
ON ground_unattended_train_runs(site_id, run_id, coverage_status, priority DESC, attempt_count);

CREATE TABLE IF NOT EXISTS ground_unattended_daily_queues (
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    run_date TEXT NOT NULL,
    random_seed INTEGER NOT NULL,
    generated_at TEXT NOT NULL,
    candidate_train_ids_json TEXT NOT NULL,
    queue_order_json TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id)
);

CREATE TABLE IF NOT EXISTS ground_unattended_ac_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ac_device_id TEXT NOT NULL DEFAULT '',
    source_snapshot_id INTEGER,
    device_time TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL,
    train_id TEXT NOT NULL DEFAULT '',
    train_no TEXT NOT NULL DEFAULT '',
    mr_id TEXT NOT NULL DEFAULT '',
    mr_position_code TEXT NOT NULL DEFAULT '',
    mr_online_status TEXT NOT NULL DEFAULT 'unknown',
    peer_ap_name TEXT NOT NULL DEFAULT '',
    peer_ap_mac TEXT NOT NULL DEFAULT '',
    station TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL DEFAULT '',
    mileage TEXT NOT NULL DEFAULT '',
    rssi INTEGER,
    freshness_status TEXT NOT NULL DEFAULT 'no_data',
    raw_source_reference TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ground_ac_received
ON ground_unattended_ac_snapshots(site_id, run_id, received_at, train_id, mr_id);

CREATE TABLE IF NOT EXISTS ground_unattended_ac_deltas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    controller_id TEXT NOT NULL DEFAULT '',
    snapshot_id TEXT NOT NULL DEFAULT '',
    entity_key TEXT NOT NULL DEFAULT '',
    change_type TEXT NOT NULL DEFAULT 'UNKNOWN',
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    source_device_time TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL DEFAULT '',
    freshness_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    safe_to_apply INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(site_id, snapshot_id, entity_key, change_type)
);
CREATE INDEX IF NOT EXISTS idx_ground_ac_deltas_run
ON ground_unattended_ac_deltas(site_id, run_id, controller_id, created_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_position_reconciliations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    mr_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'UNKNOWN',
    syslog_identity TEXT NOT NULL DEFAULT '',
    ac_identity TEXT NOT NULL DEFAULT '',
    syslog_event_time TEXT NOT NULL DEFAULT '',
    syslog_receive_time TEXT NOT NULL DEFAULT '',
    ac_event_time TEXT NOT NULL DEFAULT '',
    ac_received_at TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    observed_at TEXT NOT NULL,
    UNIQUE(site_id, run_id, mr_id)
);
CREATE INDEX IF NOT EXISTS idx_ground_position_reconciliation_run
ON ground_unattended_position_reconciliations(site_id, run_id, state, observed_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_ping_segments (
    segment_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    shard_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL DEFAULT '',
    target_count INTEGER NOT NULL DEFAULT 0,
    sample_count INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'OPEN',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ground_ping_segments_run
ON ground_unattended_ping_segments(site_id, run_id, started_at);

CREATE TABLE IF NOT EXISTS ground_unattended_ping_target_activations (
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    target_ip TEXT NOT NULL,
    activated_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    removed_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id, target_ip)
);
CREATE INDEX IF NOT EXISTS idx_ground_ping_target_activations
ON ground_unattended_ping_target_activations(site_id, run_id, active, updated_at);

CREATE TABLE IF NOT EXISTS ground_unattended_ping_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    bucket_kind TEXT NOT NULL,
    bucket_start TEXT NOT NULL,
    bucket_end TEXT NOT NULL,
    target_ip TEXT NOT NULL DEFAULT '',
    train_id TEXT NOT NULL DEFAULT '',
    train_no TEXT NOT NULL DEFAULT '',
    mr_id TEXT NOT NULL DEFAULT '',
    mr_position_code TEXT NOT NULL DEFAULT '',
    ac_snapshot_id INTEGER,
    ap_identity TEXT NOT NULL DEFAULT '',
    raw_sample_count INTEGER NOT NULL DEFAULT 0,
    warmup_ignored_count INTEGER NOT NULL DEFAULT 0,
    sent_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    loss_count INTEGER NOT NULL DEFAULT 0,
    loss_rate_percent REAL NOT NULL DEFAULT 0,
    min_rtt_ms REAL,
    avg_rtt_ms REAL,
    max_rtt_ms REAL,
    continuous_loss_max_count INTEGER NOT NULL DEFAULT 0,
    continuous_loss_max_seconds REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE (site_id, run_id, bucket_kind, bucket_start, target_ip, ap_identity)
);
CREATE INDEX IF NOT EXISTS idx_ground_ping_summary_query
ON ground_unattended_ping_summaries(site_id, run_id, bucket_kind, train_id, mr_id, bucket_start DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_deep_operations (
    operation_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    mr_id TEXT NOT NULL,
    mr_position_code TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'STARTING',
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL DEFAULT '',
    stop_reason TEXT NOT NULL DEFAULT '',
    error_summary TEXT NOT NULL DEFAULT '',
    finalization_complete INTEGER NOT NULL DEFAULT 0,
    package_verified INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ground_deep_active
ON ground_unattended_deep_operations(site_id, run_id, state, train_id);

CREATE TABLE IF NOT EXISTS ground_unattended_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    ts TEXT NOT NULL,
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    train_id TEXT NOT NULL DEFAULT '',
    mr_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    dedup_key TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ground_events_timeline
ON ground_unattended_events(site_id, run_id, ts DESC, event_type);

CREATE TABLE IF NOT EXISTS ground_unattended_archives (
    archive_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    run_date TEXT NOT NULL,
    relative_path TEXT NOT NULL DEFAULT '',
    archive_status TEXT NOT NULL DEFAULT 'PENDING',
    archive_size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    manifest_sha256 TEXT NOT NULL DEFAULT '',
    retention_until TEXT NOT NULL DEFAULT '',
    active_cleanup_pending INTEGER NOT NULL DEFAULT 0,
    summary_json TEXT NOT NULL DEFAULT '{}',
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (site_id, run_id)
);
CREATE INDEX IF NOT EXISTS idx_ground_archives_site_date
ON ground_unattended_archives(site_id, run_date DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_operations (
    operation_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    operation_type TEXT NOT NULL,
    operation_state TEXT NOT NULL DEFAULT 'PENDING',
    operation_stage TEXT NOT NULL DEFAULT 'STOP_REQUESTED',
    progress_percent INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT '',
    failure_code TEXT NOT NULL DEFAULT '',
    failure_reason TEXT NOT NULL DEFAULT '',
    stop_trigger TEXT NOT NULL DEFAULT 'UNKNOWN',
    stop_reason TEXT NOT NULL DEFAULT '',
    requested_by TEXT NOT NULL DEFAULT '',
    request_id TEXT NOT NULL DEFAULT '',
    previous_state TEXT NOT NULL DEFAULT '',
    next_state TEXT NOT NULL DEFAULT '',
    triggered_at TEXT NOT NULL DEFAULT '',
    result_summary_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_ground_operations_active
ON ground_unattended_operations(site_id, run_id, operation_state, updated_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_train_inventory (
    site_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    train_no TEXT NOT NULL DEFAULT '',
    train_name TEXT NOT NULL DEFAULT '',
    inventory_status TEXT NOT NULL DEFAULT 'ACTIVE',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    removed_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, train_id)
);
CREATE INDEX IF NOT EXISTS idx_ground_inventory_site_status
ON ground_unattended_train_inventory(site_id, inventory_status, train_no);

CREATE TABLE IF NOT EXISTS ground_unattended_train_endpoints (
    site_id TEXT NOT NULL,
    device_uuid TEXT NOT NULL,
    device_id INTEGER,
    train_id TEXT NOT NULL,
    mr_role TEXT NOT NULL,
    device_name TEXT NOT NULL DEFAULT '',
    management_ip TEXT NOT NULL DEFAULT '',
    backup_management_ip TEXT NOT NULL DEFAULT '',
    management_ip_role TEXT NOT NULL DEFAULT 'PRIMARY',
    backup_management_ip_role TEXT NOT NULL DEFAULT 'BACKUP',
    backup_monitoring_strategy TEXT NOT NULL DEFAULT 'MONITOR',
    protocol TEXT NOT NULL DEFAULT '',
    port INTEGER,
    source_hostname TEXT NOT NULL DEFAULT '',
    last_syslog_source_ip TEXT NOT NULL DEFAULT '',
    syslog_hostname TEXT NOT NULL DEFAULT '',
    last_syslog_identity_verified_at TEXT NOT NULL DEFAULT '',
    binding_status TEXT NOT NULL DEFAULT 'ACTIVE',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    removed_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, device_uuid)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ground_endpoints_active_role
ON ground_unattended_train_endpoints(site_id, train_id, mr_role)
WHERE binding_status='ACTIVE';
CREATE INDEX IF NOT EXISTS idx_ground_endpoints_ip
ON ground_unattended_train_endpoints(site_id, management_ip, binding_status);

CREATE TABLE IF NOT EXISTS ground_unattended_train_policies (
    site_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 0,
    scheduling_priority INTEGER NOT NULL DEFAULT 0,
    deep_collection_enabled INTEGER NOT NULL DEFAULT 1,
    monitor_only INTEGER NOT NULL DEFAULT 0,
    remark TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, train_id)
);

CREATE TABLE IF NOT EXISTS ground_unattended_boot_sessions (
    boot_session_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    device_uuid TEXT NOT NULL,
    device_id INTEGER,
    train_id TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    first_detected_at TEXT NOT NULL,
    last_checked_at TEXT NOT NULL,
    estimated_boot_time TEXT NOT NULL,
    first_uptime_seconds INTEGER NOT NULL,
    last_uptime_seconds INTEGER NOT NULL,
    device_clock_before TEXT NOT NULL DEFAULT '',
    device_clock_after TEXT NOT NULL DEFAULT '',
    boot_time_uncertainty_seconds INTEGER NOT NULL DEFAULT 60,
    reboot_reason TEXT NOT NULL DEFAULT '',
    timezone_name TEXT NOT NULL DEFAULT '',
    utc_offset_seconds INTEGER,
    time_quality TEXT NOT NULL DEFAULT 'LOCAL_FALLBACK',
    clock_jump_seconds REAL,
    version_evidence_path TEXT NOT NULL DEFAULT '',
    config_status TEXT NOT NULL DEFAULT 'NOT_CHECKED',
    config_checked_at TEXT NOT NULL DEFAULT '',
    config_applied_at TEXT NOT NULL DEFAULT '',
    first_syslog_received_at TEXT NOT NULL DEFAULT '',
    last_syslog_received_at TEXT NOT NULL DEFAULT '',
    config_fingerprint TEXT NOT NULL DEFAULT '',
    info_center_metrics_json TEXT NOT NULL DEFAULT '{}',
    expected_change_operation_id TEXT NOT NULL DEFAULT '',
    expected_change_started_at TEXT NOT NULL DEFAULT '',
    expected_change_until TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ground_boot_device
ON ground_unattended_boot_sessions(site_id, device_uuid, last_checked_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_syslog_config_audits (
    audit_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    boot_session_id TEXT NOT NULL DEFAULT '',
    device_uuid TEXT NOT NULL,
    train_id TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL,
    target_ip TEXT NOT NULL DEFAULT '',
    target_port INTEGER,
    target_transport TEXT NOT NULL DEFAULT 'UDP',
    status TEXT NOT NULL,
    missing_commands_json TEXT NOT NULL DEFAULT '[]',
    applied_commands_json TEXT NOT NULL DEFAULT '[]',
    evidence_path TEXT NOT NULL DEFAULT '',
    evidence_sha256 TEXT NOT NULL DEFAULT '',
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    managed_profile_version INTEGER NOT NULL DEFAULT 2,
    managed_by_netconsole INTEGER NOT NULL DEFAULT 0,
    created_by_netconsole INTEGER NOT NULL DEFAULT 0,
    managed_target_ip TEXT NOT NULL DEFAULT '',
    managed_target_port INTEGER,
    ownership_audit_id TEXT NOT NULL DEFAULT '',
    ownership_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    revoked_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ground_config_audit_device
ON ground_unattended_syslog_config_audits(site_id, device_uuid, checked_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_wmesh_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    device_uuid TEXT NOT NULL DEFAULT '',
    device_id INTEGER,
    train_id TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,
    device_time TEXT NOT NULL DEFAULT '',
    receive_time TEXT NOT NULL,
    source_ip TEXT NOT NULL DEFAULT '',
    hostname TEXT NOT NULL DEFAULT '',
    peer_name TEXT NOT NULL DEFAULT '',
    peer_mac TEXT NOT NULL DEFAULT '',
    previous_peer_name TEXT NOT NULL DEFAULT '',
    previous_peer_mac TEXT NOT NULL DEFAULT '',
    station TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL DEFAULT '',
    data_quality TEXT NOT NULL DEFAULT 'COMPLETE',
    receive_delay_ms REAL,
    clock_offset_ms REAL,
    raw_file_id TEXT NOT NULL DEFAULT '',
    raw_line_number INTEGER,
    event_family TEXT NOT NULL DEFAULT '',
    event_time TEXT NOT NULL DEFAULT '',
    event_time_source TEXT NOT NULL DEFAULT 'RECEIVE_TIME',
    dedup_key TEXT NOT NULL DEFAULT '',
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    interface_name TEXT NOT NULL DEFAULT '',
    interface_type TEXT NOT NULL DEFAULT '',
    physical_state TEXT NOT NULL DEFAULT '',
    cfg_event_index TEXT NOT NULL DEFAULT '',
    cfg_command_source TEXT NOT NULL DEFAULT '',
    cfg_source TEXT NOT NULL DEFAULT '',
    cfg_destination TEXT NOT NULL DEFAULT '',
    expected_internal_change INTEGER NOT NULL DEFAULT 0,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ground_wmesh_timeline
ON ground_unattended_wmesh_events(site_id, run_id, receive_time DESC, train_id);
CREATE INDEX IF NOT EXISTS idx_ground_wmesh_device_latest
ON ground_unattended_wmesh_events(site_id, device_uuid, receive_time DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_syslog_position_states (
    site_id TEXT NOT NULL,
    device_uuid TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    train_id TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    current_ap_id TEXT NOT NULL DEFAULT '',
    current_ap_name TEXT NOT NULL DEFAULT '',
    current_ap_mac TEXT NOT NULL DEFAULT '',
    previous_ap_id TEXT NOT NULL DEFAULT '',
    previous_ap_name TEXT NOT NULL DEFAULT '',
    previous_ap_mac TEXT NOT NULL DEFAULT '',
    station TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL DEFAULT '',
    rssi INTEGER,
    position_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    position_quality TEXT NOT NULL DEFAULT 'UNKNOWN',
    position_source TEXT NOT NULL DEFAULT 'SYSLOG',
    last_event_type TEXT NOT NULL DEFAULT '',
    last_event_time TEXT NOT NULL DEFAULT '',
    last_event_time_source TEXT NOT NULL DEFAULT 'RECEIVE_TIME',
    last_event_time_precision TEXT NOT NULL DEFAULT 'RECEIVE_TIME_ONLY',
    last_receive_time TEXT NOT NULL DEFAULT '',
    last_raw_persist_time TEXT NOT NULL DEFAULT '',
    last_parse_complete_time TEXT NOT NULL DEFAULT '',
    last_switch_time TEXT NOT NULL DEFAULT '',
    last_position_commit_time TEXT NOT NULL DEFAULT '',
    last_position_latency_ms REAL,
    last_position_dedup_key TEXT NOT NULL DEFAULT '',
    recent_position_dedup_keys_json TEXT NOT NULL DEFAULT '[]',
    last_position_sequence INTEGER NOT NULL DEFAULT 0,
    last_observed_identity_status TEXT NOT NULL DEFAULT '',
    last_observed_ap_name TEXT NOT NULL DEFAULT '',
    last_observed_ap_mac TEXT NOT NULL DEFAULT '',
    position_event_count INTEGER NOT NULL DEFAULT 0,
    duplicate_event_count INTEGER NOT NULL DEFAULT 0,
    out_of_order_event_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, device_uuid)
);
CREATE INDEX IF NOT EXISTS idx_ground_syslog_position_train
ON ground_unattended_syslog_position_states(site_id, train_id, mr_role, updated_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_radio_interface_states (
    site_id TEXT NOT NULL,
    device_uuid TEXT NOT NULL,
    train_id TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    interface_name TEXT NOT NULL,
    current_state TEXT NOT NULL DEFAULT 'UNKNOWN',
    stable_state TEXT NOT NULL DEFAULT 'UNKNOWN',
    previous_state TEXT NOT NULL DEFAULT 'UNKNOWN',
    last_changed_at TEXT NOT NULL DEFAULT '',
    down_since TEXT NOT NULL DEFAULT '',
    last_up_at TEXT NOT NULL DEFAULT '',
    last_down_at TEXT NOT NULL DEFAULT '',
    latest_outage_duration_ms INTEGER,
    transition_count_5m INTEGER NOT NULL DEFAULT 0,
    snmp_related_transition_count_5m INTEGER NOT NULL DEFAULT 0,
    transition_times_json TEXT NOT NULL DEFAULT '[]',
    snmp_transition_times_json TEXT NOT NULL DEFAULT '[]',
    snmp_transition_event_ids_json TEXT NOT NULL DEFAULT '[]',
    last_cfg_event_index TEXT NOT NULL DEFAULT '',
    last_command_source TEXT NOT NULL DEFAULT '',
    correlation_confidence TEXT NOT NULL DEFAULT 'UNCONFIRMED',
    last_event_id INTEGER,
    last_down_event_id INTEGER,
    last_up_event_id INTEGER,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, device_uuid, interface_name)
);
CREATE INDEX IF NOT EXISTS idx_ground_radio_state_query
ON ground_unattended_radio_interface_states(site_id, current_state, updated_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_mr_runtime_states (
    site_id TEXT NOT NULL,
    device_uuid TEXT NOT NULL,
    train_id TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    radio_overall_state TEXT NOT NULL DEFAULT 'UNKNOWN',
    snmp_radio_control_state TEXT NOT NULL DEFAULT 'NONE',
    last_radio_event_at TEXT NOT NULL DEFAULT '',
    last_cfg_event_at TEXT NOT NULL DEFAULT '',
    last_cfg_event_index TEXT NOT NULL DEFAULT '',
    last_command_source TEXT NOT NULL DEFAULT '',
    last_config_source TEXT NOT NULL DEFAULT '',
    last_config_destination TEXT NOT NULL DEFAULT '',
    last_cfg_event_id INTEGER,
    last_correlation_confidence TEXT NOT NULL DEFAULT 'UNCONFIRMED',
    last_snmp_control_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, device_uuid)
);
CREATE INDEX IF NOT EXISTS idx_ground_mr_runtime_query
ON ground_unattended_mr_runtime_states(site_id, radio_overall_state, updated_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_radio_correlations (
    correlation_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    device_uuid TEXT NOT NULL,
    train_id TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    interface_name TEXT NOT NULL,
    cfg_event_id INTEGER NOT NULL,
    ifnet_event_id INTEGER NOT NULL,
    delta_ms INTEGER NOT NULL,
    confidence TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (site_id, cfg_event_id, ifnet_event_id)
);
CREATE INDEX IF NOT EXISTS idx_ground_radio_correlations_device
ON ground_unattended_radio_correlations(site_id, device_uuid, created_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_ping_loss_intervals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    target_ip TEXT NOT NULL,
    train_id TEXT NOT NULL DEFAULT '',
    mr_id TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    event_key TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'OPEN',
    observed_at TEXT NOT NULL DEFAULT '',
    recovered_at TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    station TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL DEFAULT '',
    last_success_ap_name TEXT NOT NULL DEFAULT '',
    last_success_station TEXT NOT NULL DEFAULT '',
    last_success_section TEXT NOT NULL DEFAULT '',
    sent_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL DEFAULT '',
    loss_count INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ground_ping_loss_intervals_query
ON ground_unattended_ping_loss_intervals(site_id, run_id, started_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_raw_files (
    file_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    train_id TEXT NOT NULL DEFAULT '',
    device_id INTEGER,
    device_uuid TEXT NOT NULL DEFAULT '',
    mr_role TEXT NOT NULL DEFAULT '',
    data_type TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    record_count INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'OPEN',
    archive_status TEXT NOT NULL DEFAULT 'PENDING',
    parse_status TEXT NOT NULL DEFAULT 'PENDING',
    compressed_path TEXT NOT NULL DEFAULT '',
    gzip_path TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (site_id, relative_path)
);
CREATE INDEX IF NOT EXISTS idx_ground_raw_files_query
ON ground_unattended_raw_files(site_id, data_type, start_time DESC, status);
CREATE INDEX IF NOT EXISTS idx_ground_raw_files_run_query
ON ground_unattended_raw_files(
    site_id, run_id, data_type, train_id, device_uuid, mr_role, start_time, end_time
);

CREATE TABLE IF NOT EXISTS ground_unattended_delete_operations (
    operation_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    filters_json TEXT NOT NULL DEFAULT '{}',
    selected_count INTEGER NOT NULL DEFAULT 0,
    matched_count INTEGER NOT NULL DEFAULT 0,
    affected_file_count INTEGER NOT NULL DEFAULT 0,
    deleted_record_count INTEGER NOT NULL DEFAULT 0,
    deleted_event_count INTEGER NOT NULL DEFAULT 0,
    revision_before_json TEXT NOT NULL DEFAULT '{}',
    revision_after_json TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'PREVIEWED',
    failure_code TEXT NOT NULL DEFAULT '',
    failure_message TEXT NOT NULL DEFAULT '',
    confirmation_source TEXT NOT NULL DEFAULT '',
    task_id TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ground_delete_operations_run
ON ground_unattended_delete_operations(site_id, run_id, started_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_health_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    ts TEXT NOT NULL,
    component TEXT NOT NULL,
    severity TEXT NOT NULL,
    code TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_ground_health_events
ON ground_unattended_health_events(site_id, ts DESC, severity);

CREATE TABLE IF NOT EXISTS ground_unattended_heartbeat_inventory_state (
    site_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    revision INTEGER NOT NULL DEFAULT 0,
    data_cleared_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ground_unattended_heartbeat_states (
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'UNKNOWN',
    engine_state TEXT NOT NULL DEFAULT 'STOPPED',
    snapshot_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id, entity_type, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_ground_heartbeat_states_query
ON ground_unattended_heartbeat_states(site_id, run_id, entity_type, updated_at DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_heartbeat_projection (
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    line_number INTEGER NOT NULL,
    byte_offset INTEGER NOT NULL DEFAULT 0,
    last_sample_id TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id, file_id)
);

-- Quick Ping keeps run indexes and bounded aggregates in SQLite. Individual
-- probe samples remain in the run-owned NDJSON segments.
CREATE TABLE IF NOT EXISTS ground_unattended_quick_ping_ip_reservations (
    lock_key TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    target_ip TEXT NOT NULL,
    owner_pid INTEGER NOT NULL,
    owner_identity TEXT NOT NULL,
    child_pid INTEGER NOT NULL DEFAULT 0,
    child_identity TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'QUEUED'
);
CREATE TABLE IF NOT EXISTS ground_unattended_quick_ping_target_runtime (
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    target_ip TEXT NOT NULL,
    runtime_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (site_id, run_id, target_ip)
);
CREATE TABLE IF NOT EXISTS ground_unattended_quick_ping_runs (
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    run_date TEXT NOT NULL,
    state TEXT NOT NULL,
    targets_json TEXT NOT NULL DEFAULT '[]',
    config_json TEXT NOT NULL DEFAULT '{}',
    segment_paths_json TEXT NOT NULL DEFAULT '[]',
    started_at TEXT NOT NULL DEFAULT '',
    ended_at TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id)
);
CREATE INDEX IF NOT EXISTS idx_ground_quick_ping_runs_list
ON ground_unattended_quick_ping_runs(site_id, started_at DESC, run_id DESC);

CREATE TABLE IF NOT EXISTS ground_unattended_quick_ping_stats (
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    target_ip TEXT NOT NULL DEFAULT '',
    raw_samples INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    received INTEGER NOT NULL DEFAULT 0,
    lost INTEGER NOT NULL DEFAULT 0,
    rtt_sum_ms REAL NOT NULL DEFAULT 0,
    min_rtt_ms REAL,
    max_rtt_ms REAL,
    jitter_sum_ms REAL NOT NULL DEFAULT 0,
    jitter_count INTEGER NOT NULL DEFAULT 0,
    previous_success_rtt REAL,
    current_consecutive_loss INTEGER NOT NULL DEFAULT 0,
    max_consecutive_loss INTEGER NOT NULL DEFAULT 0,
    last_sample_at TEXT NOT NULL DEFAULT '',
    last_success_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id, target_ip)
);
CREATE INDEX IF NOT EXISTS idx_ground_quick_ping_stats_run
ON ground_unattended_quick_ping_stats(site_id, run_id, target_ip);

CREATE TABLE IF NOT EXISTS ground_unattended_quick_ping_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT '',
    ts TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_ground_quick_ping_events_run
ON ground_unattended_quick_ping_events(site_id, run_id, ts DESC, id DESC);
"""


_PROFILE_MIGRATION_COLUMNS = {
    "ac_poll_interval_seconds": "INTEGER NOT NULL DEFAULT 300",
    "ac_mesh_link_poll_interval_seconds": "INTEGER NOT NULL DEFAULT 300",
    "arp_collection_device_uuid": "TEXT NOT NULL DEFAULT ''",
    "arp_management_vlans": "TEXT NOT NULL DEFAULT '[]'",
    "arp_startup_collection_enabled": "INTEGER NOT NULL DEFAULT 1",
    "arp_auto_refresh_enabled": "INTEGER NOT NULL DEFAULT 0",
    "arp_auto_refresh_interval_seconds": "INTEGER NOT NULL DEFAULT 300",
    "deep_collection_master_enabled": "INTEGER NOT NULL DEFAULT 0",
    "deep_fping_required": "INTEGER NOT NULL DEFAULT 1",
    "deep_fping": "TEXT NOT NULL DEFAULT '{}'",
    "fleet_ping_warmup_seconds": "INTEGER NOT NULL DEFAULT 10",
    "ping_depot_trains_enabled": "INTEGER NOT NULL DEFAULT 0",
    "udp_listen_host": "TEXT NOT NULL DEFAULT '0.0.0.0'",
    "udp_listen_port": "INTEGER NOT NULL DEFAULT 514",
    "udp_queue_capacity": "INTEGER NOT NULL DEFAULT 20000",
    "raw_flush_interval_seconds": "REAL NOT NULL DEFAULT 1.0",
    "raw_flush_record_count": "INTEGER NOT NULL DEFAULT 100",
    "event_batch_size": "INTEGER NOT NULL DEFAULT 100",
    "event_batch_interval_seconds": "REAL NOT NULL DEFAULT 1.0",
    "boot_time_tolerance_seconds": "INTEGER NOT NULL DEFAULT 120",
    "config_check_cooldown_seconds": "INTEGER NOT NULL DEFAULT 1800",
    "syslog_server_ip": "TEXT NOT NULL DEFAULT ''",
    "syslog_server_port": "INTEGER NOT NULL DEFAULT 514",
    "syslog_transport": "TEXT NOT NULL DEFAULT 'UDP'",
    "syslog_receiver_auto_start_enabled": "INTEGER NOT NULL DEFAULT 0",
    "boot_check_auto_start_enabled": "INTEGER NOT NULL DEFAULT 0",
    "syslog_auto_repair_enabled": "INTEGER NOT NULL DEFAULT 0",
    "ac_mesh_link_auto_collection_enabled": "INTEGER NOT NULL DEFAULT 0",
    "allow_external_syslog_address": "INTEGER NOT NULL DEFAULT 0",
    "ping_raw_retention_days": "INTEGER NOT NULL DEFAULT 30",
    "syslog_raw_retention_days": "INTEGER NOT NULL DEFAULT 30",
    "storage_io_profile": "TEXT NOT NULL DEFAULT 'AUTO'",
}

_HISTORY_QUERY_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_ground_history_runs_time_desc "
    "ON ground_unattended_runs(site_id, julianday(COALESCE(NULLIF(actual_started_at,''),created_at)) DESC, run_id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_train_runs_time_desc "
    "ON ground_unattended_train_runs(site_id, julianday(updated_at) DESC, run_id || ':' || train_id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_ping_summaries_time_desc "
    "ON ground_unattended_ping_summaries(site_id, julianday(bucket_start) DESC, CAST(id AS TEXT) ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_heartbeat_states_time_desc "
    "ON ground_unattended_heartbeat_states(site_id, julianday(updated_at) DESC, run_id || ':' || entity_id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_quick_ping_runs_time_desc "
    "ON ground_unattended_quick_ping_runs(site_id, julianday(started_at) DESC, run_id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_raw_files_time_desc "
    "ON ground_unattended_raw_files(site_id, julianday(start_time) DESC, file_id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_wmesh_events_time_desc "
    "ON ground_unattended_wmesh_events(site_id, julianday(receive_time) DESC, CAST(id AS TEXT) ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_ac_snapshots_time_desc "
    "ON ground_unattended_ac_snapshots(site_id, julianday(received_at) DESC, CAST(id AS TEXT) ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_deep_operations_time_desc "
    "ON ground_unattended_deep_operations(site_id, julianday(started_at) DESC, operation_id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_events_time_desc "
    "ON ground_unattended_events(site_id, julianday(ts) DESC, CAST(id AS TEXT) ASC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_events_run_time_desc "
    "ON ground_unattended_events(site_id, run_id, julianday(ts) DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ground_history_quick_ping_runs_legacy_time_desc "
    "ON ground_unattended_quick_ping_runs(site_id, julianday(started_at) DESC, run_id DESC)",
)

_PING_LOSS_MIGRATION_COLUMNS = {
    "mr_role": "TEXT NOT NULL DEFAULT ''",
    "event_key": "TEXT NOT NULL DEFAULT ''",
    "state": "TEXT NOT NULL DEFAULT 'OPEN'",
    "observed_at": "TEXT NOT NULL DEFAULT ''",
    "recovered_at": "TEXT NOT NULL DEFAULT ''",
    "ap_name": "TEXT NOT NULL DEFAULT ''",
    "station": "TEXT NOT NULL DEFAULT ''",
    "section": "TEXT NOT NULL DEFAULT ''",
    "last_success_ap_name": "TEXT NOT NULL DEFAULT ''",
    "last_success_station": "TEXT NOT NULL DEFAULT ''",
    "last_success_section": "TEXT NOT NULL DEFAULT ''",
    "sent_count": "INTEGER NOT NULL DEFAULT 0",
    "success_count": "INTEGER NOT NULL DEFAULT 0",
    "updated_at": "TEXT NOT NULL DEFAULT ''",
}

_PING_SUMMARY_MIGRATION_COLUMNS = {
    "raw_sample_count": "INTEGER NOT NULL DEFAULT 0",
    "warmup_ignored_count": "INTEGER NOT NULL DEFAULT 0",
}

_TRAIN_RUN_MIGRATION_COLUMNS = {
    "location_class": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
    "location_class_source": "TEXT NOT NULL DEFAULT 'UNDETERMINED'",
    "participates_in_mainline": "INTEGER NOT NULL DEFAULT 0",
    "mainline_eligible": "INTEGER NOT NULL DEFAULT 0",
    "mainline_reason_code": "TEXT NOT NULL DEFAULT 'NOT_EVALUATED'",
    "mainline_reason_text": "TEXT NOT NULL DEFAULT '未评估'",
    "ping_reason_code": "TEXT NOT NULL DEFAULT 'NOT_EVALUATED'",
    "ping_reason_text": "TEXT NOT NULL DEFAULT '未评估'",
    "deep_collection_reason_code": "TEXT NOT NULL DEFAULT 'NOT_EVALUATED'",
    "deep_collection_reason_text": "TEXT NOT NULL DEFAULT '未评估'",
    "decision_revision": "INTEGER NOT NULL DEFAULT 0",
    "decision_source": "TEXT NOT NULL DEFAULT 'NOT_EVALUATED'",
    "ping_inclusion_reason": "TEXT NOT NULL DEFAULT ''",
    "ping_exclusion_reason": "TEXT NOT NULL DEFAULT ''",
    "deep_exclusion_reason": "TEXT NOT NULL DEFAULT ''",
    "location_match_level": "TEXT NOT NULL DEFAULT 'UNMATCHED'",
    "location_match_reason": "TEXT NOT NULL DEFAULT ''",
    "resolved_ap_id": "TEXT NOT NULL DEFAULT ''",
    "resolved_ap_name": "TEXT NOT NULL DEFAULT ''",
    "raw_peer_ap_name": "TEXT NOT NULL DEFAULT ''",
    "raw_peer_ap_mac": "TEXT NOT NULL DEFAULT ''",
    "canonical_station_name": "TEXT NOT NULL DEFAULT ''",
    "ap_identity_diagnostics_json": "TEXT NOT NULL DEFAULT '{}'",
}

_ENDPOINT_MIGRATION_COLUMNS = {
    "backup_management_ip": "TEXT NOT NULL DEFAULT ''",
    "management_ip_role": "TEXT NOT NULL DEFAULT 'PRIMARY'",
    "backup_management_ip_role": "TEXT NOT NULL DEFAULT 'BACKUP'",
    "backup_monitoring_strategy": "TEXT NOT NULL DEFAULT 'MONITOR'",
    "last_syslog_source_ip": "TEXT NOT NULL DEFAULT ''",
    "syslog_hostname": "TEXT NOT NULL DEFAULT ''",
    "last_syslog_identity_verified_at": "TEXT NOT NULL DEFAULT ''",
}

_BOOT_SESSION_MIGRATION_COLUMNS = {
    "device_clock_before": "TEXT NOT NULL DEFAULT ''",
    "device_clock_after": "TEXT NOT NULL DEFAULT ''",
    "boot_time_uncertainty_seconds": "INTEGER NOT NULL DEFAULT 60",
    "reboot_reason": "TEXT NOT NULL DEFAULT ''",
    "timezone_name": "TEXT NOT NULL DEFAULT ''",
    "utc_offset_seconds": "INTEGER",
    "time_quality": "TEXT NOT NULL DEFAULT 'LOCAL_FALLBACK'",
    "clock_jump_seconds": "REAL",
    "info_center_metrics_json": "TEXT NOT NULL DEFAULT '{}'",
    "expected_change_operation_id": "TEXT NOT NULL DEFAULT ''",
    "expected_change_started_at": "TEXT NOT NULL DEFAULT ''",
    "expected_change_until": "TEXT NOT NULL DEFAULT ''",
}

_WMESH_EVENT_MIGRATION_COLUMNS = {
    "clock_offset_ms": "REAL",
    "event_family": "TEXT NOT NULL DEFAULT ''",
    "event_time": "TEXT NOT NULL DEFAULT ''",
    "event_time_source": "TEXT NOT NULL DEFAULT 'RECEIVE_TIME'",
    "dedup_key": "TEXT NOT NULL DEFAULT ''",
    "duplicate_count": "INTEGER NOT NULL DEFAULT 0",
    "interface_name": "TEXT NOT NULL DEFAULT ''",
    "interface_type": "TEXT NOT NULL DEFAULT ''",
    "physical_state": "TEXT NOT NULL DEFAULT ''",
    "cfg_event_index": "TEXT NOT NULL DEFAULT ''",
    "cfg_command_source": "TEXT NOT NULL DEFAULT ''",
    "cfg_source": "TEXT NOT NULL DEFAULT ''",
    "cfg_destination": "TEXT NOT NULL DEFAULT ''",
    "expected_internal_change": "INTEGER NOT NULL DEFAULT 0",
}

_EVENT_MIGRATION_COLUMNS = {
    "dedup_key": "TEXT NOT NULL DEFAULT ''",
}

_CONFIG_AUDIT_MIGRATION_COLUMNS = {
    "target_transport": "TEXT NOT NULL DEFAULT 'UDP'",
    "managed_profile_version": "INTEGER NOT NULL DEFAULT 2",
    "managed_by_netconsole": "INTEGER NOT NULL DEFAULT 0",
    "created_by_netconsole": "INTEGER NOT NULL DEFAULT 0",
    "managed_target_ip": "TEXT NOT NULL DEFAULT ''",
    "managed_target_port": "INTEGER",
    "ownership_audit_id": "TEXT NOT NULL DEFAULT ''",
    "ownership_status": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
    "revoked_at": "TEXT NOT NULL DEFAULT ''",
}

_RAW_FILE_MIGRATION_COLUMNS = {
    "revision": "INTEGER NOT NULL DEFAULT 0",
    "gzip_path": "TEXT NOT NULL DEFAULT ''",
}

_OPERATION_MIGRATION_COLUMNS = {
    "stop_trigger": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
    "stop_reason": "TEXT NOT NULL DEFAULT ''",
    "requested_by": "TEXT NOT NULL DEFAULT ''",
    "request_id": "TEXT NOT NULL DEFAULT ''",
    "previous_state": "TEXT NOT NULL DEFAULT ''",
    "next_state": "TEXT NOT NULL DEFAULT ''",
    "triggered_at": "TEXT NOT NULL DEFAULT ''",
}

_POSITION_STATE_MIGRATION_COLUMNS = {
    "recent_position_dedup_keys_json": "TEXT NOT NULL DEFAULT '[]'",
}


_RUN_STATES_ACTIVE = {
    "STARTING",
    "RUNNING",
    "PAUSED",
    "STOPPING",
    "FINALIZING",
    "ARCHIVING",
    "ERROR",
}


class GroundRunNoLongerActiveError(RuntimeError):
    """The run selected by an HTTP stop request is no longer active."""


class GroundUnattendedRepository:
    def __init__(self, db_path: Path, *, site_id: str, read_only: bool = False) -> None:
        self.db_path = Path(db_path)
        self.site_id = str(site_id)
        self.read_only = read_only
        self._inventory_lock = threading.RLock()
        self._inventory_snapshot: SiteInventorySnapshot | None = None
        self._inventory_loaded_at = 0.0
        self.inventory_snapshot_ttl = 1.0
        self._observe_transactions = False
        self._diagnose_transactions = os.environ.get("NETCONSOLE_GROUND_SQLITE_DIAGNOSTICS") == "1"
        self._transaction_metrics: Counter[str] = Counter()
        self._transaction_durations_ms: deque[float] = deque(maxlen=5000)
        self._transaction_metrics_lock = threading.Lock()
        if not self.read_only:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.initialize()

    def set_transaction_observability(self, enabled: bool) -> None:
        """Enable bounded, in-memory SQL and transaction counters for profiling."""
        self._observe_transactions = enabled

    def transaction_metrics_snapshot(self) -> dict[str, Any]:
        with self._transaction_metrics_lock:
            return {
                **{
                    key: self._transaction_metrics[key]
                    for key in (
                        "connection_count", "sql_total", "select_count", "insert_count",
                        "update_count", "delete_count", "upsert_count", "commit_count",
                        "rollback_count", "transaction_begin", "transaction_commit",
                        "transaction_rollback", "transaction_failure", "transaction_retry",
                        "transaction_rows_affected", "no_op_update_count",
                    )
                },
                "transaction_duration_ms": tuple(self._transaction_durations_ms),
            }

    def _trace_transaction_sql(self, statement: str) -> None:
        keyword = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else ""
        if keyword not in {"SELECT", "INSERT", "UPDATE", "DELETE", "REPLACE", "COMMIT", "ROLLBACK"}:
            return
        with self._transaction_metrics_lock:
            self._transaction_metrics["sql_total"] += 1
            self._transaction_metrics[f"{keyword.lower()}_count"] += 1
            if keyword == "INSERT" and "ON CONFLICT" in statement.upper():
                self._transaction_metrics["upsert_count"] += 1

    @staticmethod
    def find_task_references_readonly(db_path: Path, task_id: str) -> list[str]:
        """Find Ground task references without opening the writable repository.

        Cleanup decisions must inspect Ground state but must never initialize or
        mutate the Ground database as a side effect of a Task Center action.
        """

        path = Path(db_path)
        if not path.is_file():
            return []
        uri = f"{path.resolve().as_uri()}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=2) as conn:
            names = [
                str(item[0])
                for item in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            ]
            refs: list[str] = []
            for table in names:
                quoted_table = table.replace(chr(34), chr(34) * 2)
                columns = {
                    str(item[1])
                    for item in conn.execute(
                        f'PRAGMA table_info("{quoted_table}")'
                    ).fetchall()
                }
                for column in sorted(columns & {"task_id", "controller_task_id"}):
                    quoted_column = column.replace(chr(34), chr(34) * 2)
                    hit = conn.execute(
                        f'SELECT 1 FROM "{quoted_table}" '
                        f'WHERE "{quoted_column}"=? LIMIT 1',
                        (str(task_id),),
                    ).fetchone()
                    if hit is not None:
                        refs.append(f"{table}.{column}")
            return refs

    def initialize(self) -> None:
        with self._connection() as conn:
            initialize_sqlite_wal(conn)
            conn.executescript(SCHEMA)
            self._migrate_multiple_same_day_runs(conn)
            self._ensure_columns(conn, "ground_unattended_profiles", _PROFILE_MIGRATION_COLUMNS)
            self._migrate_legacy_ac_poll_interval(conn)
            self._ensure_columns(
                conn,
                "ground_unattended_ping_summaries",
                _PING_SUMMARY_MIGRATION_COLUMNS,
            )
            self._ensure_columns(
                conn, "ground_unattended_train_runs", _TRAIN_RUN_MIGRATION_COLUMNS
            )
            self._migrate_train_run_location_decisions(conn)
            self._ensure_columns(conn, "ground_unattended_train_endpoints", _ENDPOINT_MIGRATION_COLUMNS)
            self._ensure_columns(conn, "ground_unattended_boot_sessions", _BOOT_SESSION_MIGRATION_COLUMNS)
            self._ensure_columns(conn, "ground_unattended_wmesh_events", _WMESH_EVENT_MIGRATION_COLUMNS)
            # Raw replay checks every incoming line inside the projection write
            # transaction. A site-only scan grows with the day's full history
            # and can starve Ping/stop writers under sustained Syslog ingress.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ground_wmesh_raw_line "
                "ON ground_unattended_wmesh_events(site_id, raw_file_id, raw_line_number)"
            )
            self._ensure_columns(
                conn,
                "ground_unattended_raw_files",
                _RAW_FILE_MIGRATION_COLUMNS,
            )
            self._ensure_columns(conn, "ground_unattended_events", _EVENT_MIGRATION_COLUMNS)
            self._ensure_columns(conn, "ground_unattended_ping_loss_intervals", _PING_LOSS_MIGRATION_COLUMNS)
            self._ensure_columns(
                conn,
                "ground_unattended_operations",
                _OPERATION_MIGRATION_COLUMNS,
            )
            self._ensure_columns(
                conn,
                "ground_unattended_syslog_position_states",
                _POSITION_STATE_MIGRATION_COLUMNS,
            )
            self._ensure_columns(
                conn,
                "ground_unattended_syslog_config_audits",
                _CONFIG_AUDIT_MIGRATION_COLUMNS,
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_ground_syslog_control_events
                ON ground_unattended_wmesh_events(
                    site_id, device_uuid, event_family, event_time DESC
                )
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_ground_syslog_event_dedup
                ON ground_unattended_wmesh_events(site_id, dedup_key)
                WHERE dedup_key <> ''
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_ground_events_dedup
                ON ground_unattended_events(site_id, dedup_key)
                WHERE dedup_key <> ''
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_ground_ping_loss_event_key
                ON ground_unattended_ping_loss_intervals(site_id, run_id, event_key)
                WHERE event_key <> ''
                """
            )
            conn.execute(
                """
                INSERT INTO ground_unattended_schema(key, value, updated_at)
                VALUES('schema_version', '16', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (_now(),),
            )
            conn.execute(
                """
                INSERT INTO ground_unattended_schema(key, value, updated_at)
                VALUES('ping_loss_intervals_version', '1', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (_now(),),
            )
            conn.execute(
                """
                UPDATE ground_unattended_profiles
                SET timezone='Asia/Shanghai', updated_at=?
                WHERE TRIM(timezone)='' OR LOWER(TRIM(timezone))='system'
                """,
                (_now(),),
            )
            for statement in _HISTORY_QUERY_INDEXES:
                conn.execute(statement)

    @staticmethod
    def _migrate_legacy_ac_poll_interval(conn: sqlite3.Connection) -> None:
        """Copy the legacy AC cadence once, without overwriting later edits."""

        marker = "ac_mesh_link_poll_interval_v1"
        if conn.execute(
            "SELECT 1 FROM ground_unattended_schema WHERE key=?", (marker,)
        ).fetchone():
            return
        conn.execute(
            "UPDATE ground_unattended_profiles "
            "SET ac_mesh_link_poll_interval_seconds=ac_poll_interval_seconds "
            "WHERE ac_mesh_link_poll_interval_seconds=300 "
            "AND ac_poll_interval_seconds BETWEEN 3 AND 3600"
        )
        conn.execute(
            "INSERT INTO ground_unattended_schema(key, value, updated_at) "
            "VALUES(?, '1', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (marker, _now()),
        )

    @staticmethod
    def _ensure_columns(
        conn: sqlite3.Connection, table: str, columns: dict[str, str]
    ) -> None:
        existing = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")

    @staticmethod
    def _migrate_multiple_same_day_runs(conn: sqlite3.Connection) -> None:
        """Remove the legacy day-wide uniqueness without losing run facts.

        v1.5.14 used an inline UNIQUE(site_id, run_date) constraint.  SQLite
        cannot drop that constraint in place, so rebuild only this table in the
        same startup transaction.  The run_id primary key and every historical
        row remain unchanged; the marker makes the migration idempotent.
        """

        marker = "multiple_same_day_runs_v1"
        if conn.execute(
            "SELECT 1 FROM ground_unattended_schema WHERE key=?", (marker,)
        ).fetchone():
            return
        table_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='ground_unattended_runs'"
        ).fetchone()
        sql_text = str(table_sql[0] or "") if table_sql else ""
        has_legacy_unique = "site_id,run_date" in "".join(sql_text.split())
        if has_legacy_unique:
            conn.execute(
                """
                CREATE TABLE ground_unattended_runs_v17 (
                    run_id TEXT PRIMARY KEY,
                    site_id TEXT NOT NULL,
                    run_date TEXT NOT NULL,
                    state TEXT NOT NULL,
                    paused INTEGER NOT NULL DEFAULT 0,
                    requested_action TEXT NOT NULL DEFAULT '',
                    scheduled_start_at TEXT NOT NULL DEFAULT '',
                    scheduled_end_at TEXT NOT NULL DEFAULT '',
                    actual_started_at TEXT NOT NULL DEFAULT '',
                    actual_ended_at TEXT NOT NULL DEFAULT '',
                    ac_last_updated_at TEXT NOT NULL DEFAULT '',
                    ac_freshness_status TEXT NOT NULL DEFAULT 'NO_DATA',
                    ping_sample_count INTEGER NOT NULL DEFAULT 0,
                    summary_json TEXT NOT NULL DEFAULT '{}',
                    error_code TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "INSERT INTO ground_unattended_runs_v17 "
                "SELECT run_id, site_id, run_date, state, paused, requested_action, "
                "scheduled_start_at, scheduled_end_at, actual_started_at, actual_ended_at, "
                "ac_last_updated_at, ac_freshness_status, ping_sample_count, summary_json, "
                "error_code, error_message, created_at, updated_at "
                "FROM ground_unattended_runs"
            )
            conn.execute("DROP TABLE ground_unattended_runs")
            conn.execute(
                "ALTER TABLE ground_unattended_runs_v17 RENAME TO ground_unattended_runs"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ground_runs_site_state "
                "ON ground_unattended_runs(site_id, state, updated_at DESC)"
            )
        conn.execute(
            "INSERT INTO ground_unattended_schema(key, value, updated_at) "
            "VALUES(?, '1', ?)"
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (marker, _now()),
        )

    @staticmethod
    def _migrate_train_run_location_decisions(
        conn: sqlite3.Connection,
    ) -> None:
        conn.execute(
            """
            UPDATE ground_unattended_train_runs
            SET location_class = CASE eligibility_status
                    WHEN 'MAINLINE' THEN 'MAINLINE'
                    WHEN 'MAINLINE_STATIONARY' THEN 'MAINLINE'
                    WHEN 'DEPOT' THEN 'DEPOT'
                    WHEN 'PARKING_LOT' THEN 'PARKING_YARD'
                    WHEN 'STORAGE_TRACK' THEN 'STABLING'
                    WHEN 'DEPOT_CONNECTION' THEN 'DEPOT_CONNECTION'
                    WHEN 'NON_MAIN_PATH' THEN 'NON_MAINLINE'
                    WHEN 'OFFLINE' THEN 'OFFLINE'
                    ELSE location_class
                END,
                mainline_eligible = CASE
                    WHEN eligibility_status IN (
                        'MAINLINE',
                        'MAINLINE_STATIONARY'
                    ) THEN 1
                    ELSE mainline_eligible
                END
            WHERE location_class = 'UNKNOWN'
              AND eligibility_status IN (
                    'MAINLINE',
                    'MAINLINE_STATIONARY',
                    'DEPOT',
                    'PARKING_LOT',
                    'STORAGE_TRACK',
                    'DEPOT_CONNECTION',
                    'NON_MAIN_PATH',
                    'OFFLINE'
              )
            """
        )
        conn.execute(
            """
            UPDATE ground_unattended_train_runs
            SET location_class_source = CASE
                    WHEN location_class <> 'UNKNOWN'
                        THEN 'LEGACY_ELIGIBILITY_STATUS'
                    ELSE location_class_source
                END,
                participates_in_mainline = CASE
                    WHEN location_class = 'MAINLINE' THEN 1
                    ELSE 0
                END,
                mainline_reason_code = CASE
                    WHEN eligibility_status IN ('MAINLINE', 'MAINLINE_STATIONARY')
                        THEN 'MAINLINE_LEGACY_SNAPSHOT'
                    ELSE eligibility_status
                END,
                mainline_reason_text = COALESCE(
                    NULLIF(exclusion_reason, ''),
                    '历史快照已执行正线资格判定'
                ),
                ping_reason_code = CASE
                    WHEN ping_eligible = 1 THEN 'LEGACY_PING_ELIGIBLE'
                    ELSE eligibility_status
                END,
                ping_reason_text = COALESCE(
                    NULLIF(ping_inclusion_reason, ''),
                    NULLIF(ping_exclusion_reason, ''),
                    NULLIF(exclusion_reason, ''),
                    '历史快照已执行 Ping 资格判定'
                ),
                deep_collection_reason_code = CASE
                    WHEN deep_collection_eligible = 1 THEN 'LEGACY_DEEP_ELIGIBLE'
                    ELSE eligibility_status
                END,
                deep_collection_reason_text = COALESCE(
                    NULLIF(deep_exclusion_reason, ''),
                    NULLIF(exclusion_reason, ''),
                    CASE
                        WHEN deep_collection_eligible = 1
                            THEN '历史快照符合深度采集资格'
                        ELSE '历史快照已执行深度采集资格判定'
                    END
                ),
                decision_revision = 1,
                decision_source = 'LEGACY_ELIGIBILITY_SNAPSHOT'
            WHERE decision_revision = 0
              AND (
                    eligibility_status <> 'AC_UNKNOWN'
                    OR exclusion_reason <> ''
                    OR ping_inclusion_reason <> ''
                    OR ping_exclusion_reason <> ''
                    OR deep_exclusion_reason <> ''
              )
            """
        )

    def get_profile(self) -> GroundUnattendedProfileDTO:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_profiles WHERE site_id=?",
                (self.site_id,),
            ).fetchone()
        if row is None:
            profile = GroundUnattendedProfileDTO(site_id=self.site_id)
            payload = profile.model_dump(mode="json")
            payload["deep_fping"] = json.dumps(
                payload.get("deep_fping") or {}, ensure_ascii=False
            )
            payload["arp_management_vlans"] = json.dumps(
                payload.get("arp_management_vlans") or [], ensure_ascii=False
            )
            fields = tuple(payload)
            values = [
                int(value) if isinstance(value, bool) else value
                for value in payload.values()
            ]
            with self._transaction() as conn:
                conn.execute(
                    f"INSERT INTO ground_unattended_profiles ({', '.join(fields)}) "
                    f"VALUES ({', '.join('?' for _ in fields)}) "
                    "ON CONFLICT(site_id) DO NOTHING",
                    values,
                )
                row = conn.execute(
                    "SELECT * FROM ground_unattended_profiles WHERE site_id=?",
                    (self.site_id,),
                ).fetchone()
            if row is None:
                raise RuntimeError("ground unattended profile was not created")
        projected = project_row_for_model(row, GroundUnattendedProfileDTO)
        deep_fping = projected.get("deep_fping")
        if isinstance(deep_fping, str):
            try:
                projected["deep_fping"] = json.loads(deep_fping or "{}")
            except json.JSONDecodeError:
                projected["deep_fping"] = {}
        arp_vlans = projected.get("arp_management_vlans")
        if isinstance(arp_vlans, str):
            try:
                projected["arp_management_vlans"] = json.loads(arp_vlans or "[]")
            except json.JSONDecodeError:
                projected["arp_management_vlans"] = []
        return GroundUnattendedProfileDTO.model_validate(projected)

    def list_ac_basic_controls(self) -> list[dict[str, Any]]:
        with self._read_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_ac_basic_controls "
                "ORDER BY device_uuid"
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def get_ac_basic_control(self, device_uuid: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_ac_basic_controls WHERE device_uuid=?",
                (str(device_uuid),),
            ).fetchone()
        return _decode_row(row) if row else None

    def save_ac_basic_control(
        self,
        device_uuid: str,
        *,
        enabled: bool | None = None,
        state: str | None = None,
        last_success_at: str | None = None,
        last_failure_at: str | None = None,
        last_error: str | None = None,
        poll_count: int | None = None,
        success_count: int | None = None,
        failure_count: int | None = None,
    ) -> dict[str, Any]:
        key = str(device_uuid or "").strip()
        if not key:
            raise ValueError("AC device_uuid is required")
        current = self.get_ac_basic_control(key) or {
            "device_uuid": key,
            "enabled": False,
            "state": "STOPPED",
            "last_success_at": "",
            "last_failure_at": "",
            "last_error": "",
            "poll_count": 0,
            "success_count": 0,
            "failure_count": 0,
        }
        values = {
            "device_uuid": key,
            "enabled": bool(current.get("enabled", False)) if enabled is None else bool(enabled),
            "state": str(current.get("state") or "STOPPED") if state is None else str(state),
            "last_success_at": str(current.get("last_success_at") or "") if last_success_at is None else str(last_success_at),
            "last_failure_at": str(current.get("last_failure_at") or "") if last_failure_at is None else str(last_failure_at),
            "last_error": str(current.get("last_error") or "") if last_error is None else str(last_error),
            "poll_count": int(current.get("poll_count") or 0) if poll_count is None else int(poll_count),
            "success_count": int(current.get("success_count") or 0) if success_count is None else int(success_count),
            "failure_count": int(current.get("failure_count") or 0) if failure_count is None else int(failure_count),
            "updated_at": _now(),
        }
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO ground_unattended_ac_basic_controls(
                    device_uuid, enabled, state, last_success_at, last_failure_at,
                    last_error, poll_count, success_count, failure_count, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_uuid) DO UPDATE SET
                    enabled=excluded.enabled,
                    state=excluded.state,
                    last_success_at=excluded.last_success_at,
                    last_failure_at=excluded.last_failure_at,
                    last_error=excluded.last_error,
                    poll_count=excluded.poll_count,
                    success_count=excluded.success_count,
                    failure_count=excluded.failure_count,
                    updated_at=excluded.updated_at
                """,
                tuple(values.values()),
            )
        return self.get_ac_basic_control(key) or values

    def save_profile(
        self, profile: GroundUnattendedProfileDTO
    ) -> GroundUnattendedProfileDTO:
        profile = GroundUnattendedProfileDTO.model_validate(
            profile.model_dump(mode="python")
        )
        if profile.site_id != self.site_id:
            raise ValueError("profile site_id mismatch")
        now = _now()
        payload = profile.model_copy(
            update={"created_at": profile.created_at or now, "updated_at": now}
        ).model_dump(mode="json")
        payload["deep_fping"] = json.dumps(
            payload.get("deep_fping") or {}, ensure_ascii=False
        )
        payload["arp_management_vlans"] = json.dumps(
            payload.get("arp_management_vlans") or [], ensure_ascii=False
        )
        fields = tuple(payload)
        values = [
            int(value) if isinstance(value, bool) else value
            for value in payload.values()
        ]
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"site_id", "created_at"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_profiles ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(site_id) DO UPDATE SET {updates}",
                values,
            )
        payload["deep_fping"] = json.loads(str(payload["deep_fping"]))
        payload["arp_management_vlans"] = json.loads(str(payload["arp_management_vlans"]))
        return GroundUnattendedProfileDTO.model_validate(payload)

    def list_priority_train_ids(self) -> set[str]:
        with self._read_connection() as conn:
            rows = conn.execute(
                "SELECT train_id FROM ground_unattended_priority_trains WHERE site_id=? AND priority=1 "
                "UNION SELECT train_id FROM ground_unattended_train_policies WHERE site_id=? AND priority=1",
                (self.site_id, self.site_id),
            ).fetchall()
        return {str(row[0]) for row in rows}

    def set_priority(self, train_id: str, priority: bool) -> None:
        now = _now()
        with self._inventory_transaction() as conn:
            if priority:
                conn.execute(
                    """
                    INSERT INTO ground_unattended_priority_trains(site_id, train_id, priority, updated_at)
                    VALUES(?, ?, 1, ?)
                    ON CONFLICT(site_id, train_id) DO UPDATE SET priority=1, updated_at=excluded.updated_at
                    """,
                    (self.site_id, train_id, now),
                )
            else:
                conn.execute(
                    "DELETE FROM ground_unattended_priority_trains WHERE site_id=? AND train_id=?",
                    (self.site_id, train_id),
                )
            conn.execute(
                """
                INSERT INTO ground_unattended_train_policies(
                    site_id, train_id, priority, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(site_id, train_id) DO UPDATE SET
                    priority=excluded.priority, updated_at=excluded.updated_at
                """,
                (self.site_id, train_id, int(priority), now, now),
            )

    def sync_inventory(
        self,
        *,
        trains: list[dict[str, Any]],
        endpoints: list[dict[str, Any]],
        heartbeat_revision: int | None = None,
    ) -> dict[str, int]:
        """增量保存设备绑定快照；设备凭据和设备主体始终不进入本库。"""

        now = _now()
        active_train_ids = {str(row["train_id"]) for row in trains}
        active_device_ids = {str(row["device_uuid"]) for row in endpoints}
        with self._inventory_transaction() as conn:
            if heartbeat_revision is not None:
                state = conn.execute(
                    "SELECT revision FROM ground_unattended_heartbeat_inventory_state WHERE site_id=?",
                    (self.site_id,),
                ).fetchone()
                if (int(state["revision"]) if state else 0) != heartbeat_revision:
                    raise ValueError("HEARTBEAT_PREVIEW_STALE")
            previous_endpoints = {
                str(row["device_uuid"]): dict(row)
                for row in conn.execute(
                    "SELECT * FROM ground_unattended_train_endpoints WHERE site_id=?",
                    (self.site_id,),
                ).fetchall()
            }
            previous_trains = {
                str(row["train_id"]): dict(row)
                for row in conn.execute(
                    "SELECT * FROM ground_unattended_train_inventory WHERE site_id=?",
                    (self.site_id,),
                ).fetchall()
            }
            conn.execute(
                "UPDATE ground_unattended_train_endpoints SET binding_status='REMOVED', "
                "removed_at=?, updated_at=? WHERE site_id=? AND binding_status='ACTIVE'",
                (now, now, self.site_id),
            )
            for train in trains:
                train_id = str(train["train_id"])
                conn.execute(
                    """
                    INSERT INTO ground_unattended_train_inventory(
                        site_id, train_id, train_no, train_name, inventory_status,
                        first_seen_at, last_seen_at, removed_at, updated_at
                    ) VALUES(?, ?, ?, ?, 'ACTIVE', ?, ?, '', ?)
                    ON CONFLICT(site_id, train_id) DO UPDATE SET
                        train_no=excluded.train_no,
                        train_name=excluded.train_name,
                        inventory_status='ACTIVE',
                        last_seen_at=excluded.last_seen_at,
                        removed_at='',
                        updated_at=excluded.updated_at
                    """,
                    (
                        self.site_id,
                        train_id,
                        str(train.get("train_no") or ""),
                        str(train.get("train_name") or train_id),
                        now,
                        now,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO ground_unattended_train_policies(
                        site_id, train_id, created_at, updated_at
                    ) VALUES(?, ?, ?, ?)
                    ON CONFLICT(site_id, train_id) DO NOTHING
                    """,
                    (self.site_id, train_id, now, now),
                )
            for endpoint in endpoints:
                conn.execute(
                    """
                    INSERT INTO ground_unattended_train_endpoints(
                        site_id, device_uuid, device_id, train_id, mr_role,
                        device_name, management_ip, backup_management_ip,
                        management_ip_role, backup_management_ip_role,
                        backup_monitoring_strategy, protocol, port, source_hostname,
                        binding_status, first_seen_at, last_seen_at, removed_at, updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, '', ?)
                    ON CONFLICT(site_id, device_uuid) DO UPDATE SET
                        device_id=excluded.device_id,
                        train_id=excluded.train_id,
                        mr_role=excluded.mr_role,
                        device_name=excluded.device_name,
                        management_ip=excluded.management_ip,
                        backup_management_ip=excluded.backup_management_ip,
                        management_ip_role=excluded.management_ip_role,
                        backup_management_ip_role=excluded.backup_management_ip_role,
                        backup_monitoring_strategy=excluded.backup_monitoring_strategy,
                        protocol=excluded.protocol,
                        port=excluded.port,
                        source_hostname=excluded.source_hostname,
                        binding_status='ACTIVE',
                        last_seen_at=excluded.last_seen_at,
                        removed_at='',
                        updated_at=excluded.updated_at
                    """,
                    (
                        self.site_id,
                        str(endpoint["device_uuid"]),
                        endpoint.get("device_id"),
                        str(endpoint["train_id"]),
                        str(endpoint["mr_role"]),
                        str(endpoint.get("device_name") or ""),
                        str(endpoint.get("management_ip") or ""),
                        str(endpoint.get("backup_management_ip") or ""),
                        str(endpoint.get("management_ip_role") or "PRIMARY"),
                        str(endpoint.get("backup_management_ip_role") or "BACKUP"),
                        str(endpoint.get("backup_monitoring_strategy") or "MONITOR"),
                        str(endpoint.get("protocol") or ""),
                        endpoint.get("port"),
                        str(endpoint.get("source_hostname") or ""),
                        now,
                        now,
                        now,
                    ),
                )
            if active_train_ids:
                placeholders = ",".join("?" for _ in active_train_ids)
                conn.execute(
                    f"UPDATE ground_unattended_train_inventory SET inventory_status='REMOVED', "
                    f"removed_at=?, updated_at=? WHERE site_id=? AND train_id NOT IN ({placeholders}) "
                    "AND inventory_status='ACTIVE'",
                    (now, now, self.site_id, *sorted(active_train_ids)),
                )
            else:
                conn.execute(
                    "UPDATE ground_unattended_train_inventory SET inventory_status='REMOVED', "
                    "removed_at=?, updated_at=? WHERE site_id=? AND inventory_status='ACTIVE'",
                    (now, now, self.site_id),
                )
            added = sum(key not in previous_endpoints for key in active_device_ids)
            updated = sum(
                key in previous_endpoints
                and any(
                    str(previous_endpoints[key].get(field) or "")
                    != str(next(row for row in endpoints if str(row["device_uuid"]) == key).get(field) or "")
                    for field in (
                        "train_id",
                        "mr_role",
                        "management_ip",
                        "backup_management_ip",
                        "backup_monitoring_strategy",
                        "device_name",
                    )
                )
                for key in active_device_ids
            )
            removed = sum(
                key not in active_device_ids and row.get("binding_status") == "ACTIVE"
                for key, row in previous_endpoints.items()
            )
            removed_trains = sum(
                key not in active_train_ids and row.get("inventory_status") == "ACTIVE"
                for key, row in previous_trains.items()
            )
            if heartbeat_revision is not None:
                # Enable the heartbeat selection only when its exact inventory
                # reconciliation commits successfully in this transaction.
                conn.execute(
                    "INSERT INTO ground_unattended_heartbeat_inventory_state "
                    "(site_id, enabled, revision, updated_at) VALUES(?, 1, ?, ?) "
                    "ON CONFLICT(site_id) DO UPDATE SET enabled=1, "
                    "revision=excluded.revision, updated_at=excluded.updated_at",
                    (self.site_id, heartbeat_revision + 1, now),
                )
        return {
            "added_endpoint_count": added,
            "updated_endpoint_count": updated,
            "removed_endpoint_count": removed,
            "removed_train_count": removed_trains,
        }

    def list_inventory(self, *, include_removed: bool = True) -> list[dict[str, Any]]:
        # Keep the legacy API fresh and independently mutable.
        with self._read_connection() as conn:
            conn.execute("BEGIN")
            return self._list_inventory(conn, include_removed=include_removed)

    def _list_inventory(self, conn, *, include_removed: bool) -> list[dict[str, Any]]:
        where = "" if include_removed else "AND i.inventory_status='ACTIVE'"
        trains = conn.execute(
            f"""
            SELECT i.*, p.enabled, p.priority, p.scheduling_priority,
                   p.deep_collection_enabled, p.monitor_only, p.remark
            FROM ground_unattended_train_inventory i
            LEFT JOIN ground_unattended_train_policies p
              ON p.site_id=i.site_id AND p.train_id=i.train_id
            WHERE i.site_id=? {where}
            ORDER BY COALESCE(p.priority, 0) DESC,
                     COALESCE(p.scheduling_priority, 0) DESC,
                     i.train_no, i.train_id
            """,
            (self.site_id,),
        ).fetchall()
        endpoints = conn.execute(
            "SELECT * FROM ground_unattended_train_endpoints WHERE site_id=? "
            + ("AND binding_status='ACTIVE' " if not include_removed else "")
            +
            "ORDER BY train_id, mr_role",
            (self.site_id,),
        ).fetchall()
        by_train: dict[str, list[dict[str, Any]]] = {}
        for row in endpoints:
            by_train.setdefault(str(row["train_id"]), []).append(_decode_row(row))
        result = []
        for row in trains:
            item = _decode_row(row)
            item["endpoints"] = by_train.get(str(item["train_id"]), [])
            result.append(item)
        return result

    def inventory_snapshot(self, *, force: bool = False) -> SiteInventorySnapshot:
        """One immutable Site view; external writers are observed within one second.

        The lock covers only this instance's short static load/publication and
        inventory commits. Connections remain local to each calling thread.
        Dynamic heartbeat/syslog facts never enter this cache.
        """
        with self._inventory_lock:
            now = time.monotonic()
            if (not force and self._inventory_snapshot is not None
                    and now - self._inventory_loaded_at < self.inventory_snapshot_ttl):
                return self._inventory_snapshot
            with self._read_connection() as conn:
                conn.execute("BEGIN")
                trains = self._list_inventory(conn, include_removed=True)
                state = self._heartbeat_inventory_state(conn)
            active = [
                {**train, "endpoints": [endpoint for endpoint in train["endpoints"]
                                       if endpoint["binding_status"] == "ACTIVE"]}
                for train in trains if train["inventory_status"] == "ACTIVE"
            ]
            revision = hashlib.sha256(json.dumps(
                {"trains": trains, "state": state}, sort_keys=True, ensure_ascii=False,
            ).encode("utf-8")).hexdigest()
            snapshot = SiteInventorySnapshot(
                site_id=self.site_id, trains=freeze_inventory(trains),
                active_trains=freeze_inventory(active), state=freeze_inventory(state),
                revision=revision, generated_at=_now(), loaded_at=time.monotonic(),
            )
            self._inventory_snapshot = snapshot
            self._inventory_loaded_at = time.monotonic()
            return snapshot

    @contextmanager
    def _inventory_transaction(self):
        # Invalidate only after a successful commit. Serialize with publication
        # so an older in-flight load cannot overwrite the new invalidation.
        with self._inventory_lock:
            with self._transaction() as conn:
                yield conn
            self._inventory_snapshot = None

    def get_heartbeat_config(self) -> HeartbeatConfigDTO:
        with self._read_connection() as conn:
            row = conn.execute(
                "SELECT config_json FROM ground_unattended_heartbeat_config WHERE site_id=?",
                (self.site_id,),
            ).fetchone()
        if row:
            return HeartbeatConfigDTO.model_validate_json(row["config_json"])
        # Preserve saved Fleet tuning, while using the resident timeout default
        # when the site still has the old generic Fleet default.
        profile = self.get_profile()
        return HeartbeatConfigDTO(
            interval_ms=profile.fleet_ping_interval_ms,
            timeout_ms=(
                profile.fleet_ping_timeout_ms
                if profile.fleet_ping_timeout_ms != GroundUnattendedProfileDTO.model_fields["fleet_ping_timeout_ms"].default
                else HeartbeatConfigDTO.model_fields["timeout_ms"].default
            ),
            packet_size=profile.fleet_ping_packet_size,
            shard_size=profile.fleet_ping_shard_size,
            warmup_seconds=profile.fleet_ping_warmup_seconds,
        )

    def save_heartbeat_config(self, config: HeartbeatConfigDTO) -> HeartbeatConfigDTO:
        config = HeartbeatConfigDTO.model_validate(config.model_dump())
        with self._transaction() as conn:
            conn.execute(
                "INSERT INTO ground_unattended_heartbeat_config(site_id, config_json, updated_at) "
                "VALUES(?, ?, ?) ON CONFLICT(site_id) DO UPDATE SET "
                "config_json=excluded.config_json, updated_at=excluded.updated_at",
                (self.site_id, config.model_dump_json(), datetime.now().astimezone().isoformat()),
            )
        return config

    def initialize_heartbeat_config(self) -> HeartbeatConfigDTO:
        """Freeze legacy defaults once without overwriting a concurrent save."""
        config = self.get_heartbeat_config()
        with self._transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO ground_unattended_heartbeat_config "
                "(site_id, config_json, updated_at) VALUES(?, ?, ?)",
                (self.site_id, config.model_dump_json(), _now()),
            )
        return self.get_heartbeat_config()

    def heartbeat_inventory_state(self) -> dict[str, Any]:
        """Heartbeat selection is independent from the shared asset inventory."""
        with self._read_connection() as conn:
            return self._heartbeat_inventory_state(conn)

    def _heartbeat_inventory_state(self, conn) -> dict[str, Any]:
        row = conn.execute(
            "SELECT * FROM ground_unattended_heartbeat_inventory_state WHERE site_id=?",
            (self.site_id,),
        ).fetchone()
        return dict(row) if row else {
            "site_id": self.site_id, "enabled": True, "revision": 0,
            "data_cleared_at": "", "updated_at": "",
        }

    def heartbeat_history_counts(self) -> dict[str, int]:
        # These are Fleet heartbeat indexes only. Quick Ping, syslog, deep
        # collection, archives and raw/segment files are separate authorities.
        with self._connection() as conn:
            counts = {
                table: int(conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE site_id=?", (self.site_id,),
                ).fetchone()[0])
                for table in (
                    "ground_unattended_heartbeat_states",
                    "ground_unattended_ping_summaries",
                    "ground_unattended_ping_loss_intervals",
                )
            }
            counts["heartbeat_events"] = int(conn.execute(
                "SELECT COUNT(*) FROM ground_unattended_events WHERE site_id=? "
                "AND dedup_key LIKE 'heartbeat:%'", (self.site_id,),
            ).fetchone()[0])
        return counts

    def apply_heartbeat_inventory_action(self, action: str, *, expected_revision: int) -> None:
        """Apply the Site selection/clear atomically, preserving shared assets/raw.

        The nonterminal-run check is repeated inside the write transaction so
        a concurrent run start cannot race a destructive operation.
        """
        with self._inventory_transaction() as conn:
            state = conn.execute(
                "SELECT * FROM ground_unattended_heartbeat_inventory_state WHERE site_id=?",
                (self.site_id,),
            ).fetchone()
            revision = int(state["revision"]) if state else 0
            if revision != expected_revision:
                raise ValueError("HEARTBEAT_PREVIEW_STALE")
            if action not in {"SYNC", "CLEAR_DEVICES", "CLEAR_DATA"}:
                raise ValueError("HEARTBEAT_ACTION_INVALID")
            if action != "SYNC" and conn.execute(
                "SELECT 1 FROM ground_unattended_runs WHERE site_id=? "
                "AND state NOT IN ('COMPLETED', 'ERROR') LIMIT 1", (self.site_id,),
            ).fetchone():
                raise ValueError("HEARTBEAT_RUN_ACTIVE")
            enabled = bool(state["enabled"]) if state else True
            cleared_at = str(state["data_cleared_at"]) if state else ""
            if action == "CLEAR_DATA":
                conn.execute(
                    "DELETE FROM ground_unattended_heartbeat_states WHERE site_id=?",
                    (self.site_id,),
                )
                conn.execute(
                    "DELETE FROM ground_unattended_events WHERE site_id=? "
                    "AND dedup_key LIKE 'heartbeat:%'", (self.site_id,),
                )
                # Fleet summaries/loss indexes, raw NDJSON and segments also
                # serve deep-collection eligibility, history and archives.
                # Preserve these shared facts; heartbeat reads enforce the
                # logical sample boundary without altering other consumers.
                cleared_at = _now()
            elif action == "CLEAR_DEVICES":
                enabled = False
            else:
                enabled = True
            conn.execute(
                "INSERT INTO ground_unattended_heartbeat_inventory_state "
                "(site_id, enabled, revision, data_cleared_at, updated_at) VALUES(?, ?, ?, ?, ?) "
                "ON CONFLICT(site_id) DO UPDATE SET enabled=excluded.enabled, "
                "revision=excluded.revision, data_cleared_at=excluded.data_cleared_at, "
                "updated_at=excluded.updated_at",
                (self.site_id, int(enabled), revision + 1, cleared_at, _now()),
            )

    def get_inventory_endpoint(self, device_uuid: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_train_endpoints "
                "WHERE site_id=? AND device_uuid=?",
                (self.site_id, device_uuid),
            ).fetchone()
        return _decode_row(row) if row else None

    def save_train_policy(self, train_id: str, values: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "enabled",
            "priority",
            "scheduling_priority",
            "deep_collection_enabled",
            "monitor_only",
            "remark",
        }
        payload = {key: values[key] for key in allowed if key in values}
        now = _now()
        defaults = {
            "enabled": True,
            "priority": False,
            "scheduling_priority": 0,
            "deep_collection_enabled": True,
            "monitor_only": False,
            "remark": "",
        }
        current = self.get_train_policy(train_id) or defaults
        current.update(payload)
        with self._inventory_transaction() as conn:
            conn.execute(
                """
                INSERT INTO ground_unattended_train_policies(
                    site_id, train_id, enabled, priority, scheduling_priority,
                    deep_collection_enabled, monitor_only, remark, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(site_id, train_id) DO UPDATE SET
                    enabled=excluded.enabled,
                    priority=excluded.priority,
                    scheduling_priority=excluded.scheduling_priority,
                    deep_collection_enabled=excluded.deep_collection_enabled,
                    monitor_only=excluded.monitor_only,
                    remark=excluded.remark,
                    updated_at=excluded.updated_at
                """,
                (
                    self.site_id,
                    train_id,
                    int(bool(current["enabled"])),
                    int(bool(current["priority"])),
                    int(current["scheduling_priority"]),
                    int(bool(current["deep_collection_enabled"])),
                    int(bool(current["monitor_only"])),
                    str(current["remark"]),
                    now,
                    now,
                ),
            )
        return self.get_train_policy(train_id) or {}

    def get_train_policy(self, train_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_train_policies WHERE site_id=? AND train_id=?",
                (self.site_id, train_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def create_or_get_run(
        self,
        *,
        run_id: str,
        run_date: str,
        scheduled_start_at: str,
        scheduled_end_at: str,
        state: str = "STARTING",
    ) -> dict[str, Any]:
        now = _now()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO ground_unattended_runs(
                    run_id, site_id, run_date, state, scheduled_start_at, scheduled_end_at,
                    actual_started_at, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO NOTHING
                """,
                (
                    run_id,
                    self.site_id,
                    run_date,
                    state,
                    scheduled_start_at,
                    scheduled_end_at,
                    now,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM ground_unattended_runs WHERE site_id=? AND run_id=?",
                (self.site_id, run_id),
            ).fetchone()
        if row is None:
            raise RuntimeError("ground unattended run was not created")
        return _decode_row(row)

    def create_manual_start_intent(
        self,
        *,
        run_id: str,
        run_date: str,
        scheduled_start_at: str,
        scheduled_end_at: str,
    ) -> tuple[dict[str, Any], bool]:
        """Persist an accepted manual start before waking the supervisor."""
        now = _now()
        with self._transaction() as conn:
            placeholders = ",".join("?" for _ in _RUN_STATES_ACTIVE)
            existing = conn.execute(
                f"SELECT * FROM ground_unattended_runs WHERE site_id=? "
                f"AND UPPER(state) IN ({placeholders}) ORDER BY updated_at DESC LIMIT 1",
                (self.site_id, *sorted(_RUN_STATES_ACTIVE)),
            ).fetchone()
            if existing is not None:
                return _decode_row(existing), False
            conn.execute(
                "INSERT INTO ground_unattended_runs("
                "run_id, site_id, run_date, state, paused, requested_action, "
                "scheduled_start_at, scheduled_end_at, actual_started_at, "
                "created_at, updated_at) "
                "VALUES(?, ?, ?, 'STARTING', 0, 'manual_start', ?, ?, ?, ?, ?)",
                (
                    str(run_id),
                    self.site_id,
                    str(run_date),
                    str(scheduled_start_at),
                    str(scheduled_end_at),
                    now,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM ground_unattended_runs WHERE site_id=? AND run_id=?",
                (self.site_id, str(run_id)),
            ).fetchone()
        if row is None:
            raise RuntimeError("ground unattended manual start intent was not created")
        return _decode_row(row), True

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_runs WHERE site_id=? AND run_id=?",
                (self.site_id, run_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def get_active_run(self) -> dict[str, Any] | None:
        placeholders = ",".join("?" for _ in _RUN_STATES_ACTIVE)
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT * FROM ground_unattended_runs WHERE site_id=? AND UPPER(state) IN ({placeholders}) "
                "ORDER BY updated_at DESC LIMIT 1",
                (self.site_id, *sorted(_RUN_STATES_ACTIVE)),
            ).fetchone()
        return _decode_row(row) if row else None

    def create_run_session(
        self,
        *,
        session_id: str,
        run_id: str,
        run_date: str,
        started_at: str,
    ) -> dict[str, Any]:
        now = _now()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO ground_unattended_run_sessions(
                    session_id, site_id, run_id, run_date, started_at,
                    state, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, 'RUNNING', ?, ?)
                """,
                (session_id, self.site_id, run_id, run_date, started_at, now, now),
            )
            row = conn.execute(
                "SELECT * FROM ground_unattended_run_sessions "
                "WHERE site_id=? AND session_id=?",
                (self.site_id, session_id),
            ).fetchone()
        if row is None:
            raise RuntimeError("ground unattended run session was not created")
        return _decode_row(row)

    def latest_open_run_session(self, run_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_run_sessions "
                "WHERE site_id=? AND run_id=? AND ended_at='' "
                "ORDER BY started_at DESC LIMIT 1",
                (self.site_id, run_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def list_run_sessions(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_run_sessions "
                "WHERE site_id=? AND run_id=? ORDER BY started_at, session_id",
                (self.site_id, run_id),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def close_run_session(
        self,
        session_id: str,
        *,
        ended_at: str,
        state: str = "COMPLETED",
        stop_reason: str = "",
    ) -> None:
        with self._transaction() as conn:
            conn.execute(
                "UPDATE ground_unattended_run_sessions SET ended_at=?, state=?, "
                "stop_reason=?, updated_at=? WHERE site_id=? AND session_id=?",
                (ended_at, state, stop_reason, _now(), self.site_id, session_id),
            )

    def latest_event_timestamp(self, run_id: str) -> str:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT ts FROM ground_unattended_events WHERE site_id=? AND run_id=? "
                "AND event_type NOT IN ('run_completed', 'archive_delete_requested', "
                "'archive_deleted', 'archive_delete_failed') "
                "ORDER BY ts DESC, id DESC LIMIT 1",
                (self.site_id, run_id),
            ).fetchone()
        return str(row[0] or "") if row else ""

    def latest_run(self) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_runs WHERE site_id=? ORDER BY run_date DESC, updated_at DESC LIMIT 1",
                (self.site_id,),
            ).fetchone()
        return _decode_row(row) if row else None

    def list_runs(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT r.*, a.archive_id, a.archive_status, a.relative_path AS archive_relative_path,
                       (
                         SELECT CASE WHEN json_valid(o.result_summary_json)
                           THEN json_extract(o.result_summary_json, '$.archive_ownership_conflict')
                           ELSE NULL END
                         FROM ground_unattended_operations o
                         WHERE o.site_id=r.site_id AND o.run_id=r.run_id
                           AND o.operation_type='STOP_AND_ARCHIVE' AND o.operation_state='FAILED'
                         ORDER BY o.updated_at DESC, o.operation_id DESC LIMIT 1
                       ) AS archive_ownership_conflict_json
                FROM ground_unattended_runs r
                LEFT JOIN ground_unattended_archives a
                  ON a.site_id=r.site_id AND a.run_id=r.run_id
                WHERE r.site_id=?
                ORDER BY r.run_date DESC, r.updated_at DESC
                LIMIT ? OFFSET ?
                """,
                (
                    self.site_id,
                    max(1, min(int(limit), 500)),
                    max(0, int(offset)),
                ),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def count_runs(self) -> int:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM ground_unattended_runs WHERE site_id=?",
                (self.site_id,),
            ).fetchone()
        return int(row[0] if row else 0)

    def delete_run_history(self, run_id: str) -> dict[str, int]:
        tables = (
            "ground_unattended_train_runs",
            "ground_unattended_daily_queues",
            "ground_unattended_ac_snapshots",
            "ground_unattended_ping_segments",
            "ground_unattended_ping_target_activations",
            "ground_unattended_ping_summaries",
            "ground_unattended_deep_operations",
            "ground_unattended_events",
            "ground_unattended_operations",
            "ground_unattended_wmesh_events",
            "ground_unattended_radio_correlations",
            "ground_unattended_ping_loss_intervals",
            "ground_unattended_raw_files",
            "ground_unattended_delete_operations",
            "ground_unattended_health_events",
        )
        deleted: dict[str, int] = {}
        with self._transaction() as conn:
            for table in tables:
                cursor = conn.execute(
                    f"DELETE FROM {table} WHERE site_id=? AND run_id=?",
                    (self.site_id, run_id),
                )
                deleted[table] = int(cursor.rowcount or 0)
            cursor = conn.execute(
                "DELETE FROM ground_unattended_runs WHERE site_id=? AND run_id=?",
                (self.site_id, run_id),
            )
            deleted["ground_unattended_runs"] = int(cursor.rowcount or 0)
        return deleted

    def update_run(self, run_id: str, **values: Any) -> None:
        allowed = {
            "state",
            "paused",
            "requested_action",
            "scheduled_start_at",
            "scheduled_end_at",
            "actual_started_at",
            "actual_ended_at",
            "ac_last_updated_at",
            "ac_freshness_status",
            "ping_sample_count",
            "summary_json",
            "error_code",
            "error_message",
        }
        payload = {key: value for key, value in values.items() if key in allowed}
        if not payload:
            return
        payload["updated_at"] = _now()
        params = [
            json.dumps(value, ensure_ascii=False)
            if key == "summary_json" and not isinstance(value, str)
            else int(value)
            if isinstance(value, bool)
            else value
            for key, value in payload.items()
        ]
        with self._transaction() as conn:
            conn.execute(
                f"UPDATE ground_unattended_runs SET {', '.join(f'{key}=?' for key in payload)} "
                "WHERE site_id=? AND run_id=?",
                (*params, self.site_id, run_id),
            )

    def set_run_scheduling_paused(
        self, run_id: str, *, expected_state: str, paused: bool
    ) -> bool:
        if (expected_state, paused) not in {("RUNNING", True), ("PAUSED", False)}:
            raise ValueError("invalid ground scheduling state transition")
        next_state = "PAUSED" if paused else "RUNNING"
        event_type = "scheduling_paused" if paused else "scheduling_resumed"
        title = "深度采集调度已暂停" if paused else "深度采集调度已继续"
        message = "全车心跳检测与 AC 轮询继续运行。" if paused else ""
        now = _now()
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE ground_unattended_runs "
                "SET state=?, paused=?, updated_at=? "
                "WHERE site_id=? AND run_id=? AND UPPER(state)=? "
                "AND NOT EXISTS ("
                "SELECT 1 FROM ground_unattended_operations "
                "WHERE site_id=? AND run_id=? "
                "AND UPPER(operation_state) IN ('PENDING','RUNNING')"
                ")",
                (
                    next_state, int(paused), now, self.site_id, run_id,
                    expected_state, self.site_id, run_id,
                ),
            )
            if cursor.rowcount != 1:
                return False
            conn.execute(
                "INSERT INTO ground_unattended_events("
                "site_id, run_id, ts, event_type, severity, train_id, mr_id, "
                "title, message, details_json"
                ") VALUES(?, ?, ?, ?, 'info', '', '', ?, ?, '{}')",
                (self.site_id, run_id, now, event_type, title, message),
            )
        return True

    def upsert_train_state(
        self,
        run_id: str,
        run_date: str,
        values: dict[str, Any],
        *,
        ap_identity: str,
        same_ap_since: str,
    ) -> None:
        now = _now()
        priority = values.get("priority", False)
        endpoints = values.get("endpoints", [])
        row = {
            "site_id": self.site_id,
            "run_id": run_id,
            "run_date": run_date,
            "train_id": values["train_id"],
            "train_no": values.get("train_no", ""),
            "train_name": values.get("train_name", ""),
            "location_class": values.get("location_class", "UNKNOWN"),
            "location_class_source": values.get(
                "location_class_source", "UNDETERMINED"
            ),
            "participates_in_mainline": int(
                bool(values.get("participates_in_mainline"))
            ),
            "mainline_eligible": int(bool(values.get("mainline_eligible"))),
            "mainline_reason_code": values.get(
                "mainline_reason_code", "NOT_EVALUATED"
            ),
            "mainline_reason_text": values.get(
                "mainline_reason_text", "未评估"
            ),
            "coverage_status": values.get("coverage_status", "NOT_SEEN"),
            "priority": int(bool(priority)),
            "ping_eligible": int(bool(values.get("ping_eligible"))),
            "ping_reason_code": values.get(
                "ping_reason_code", "NOT_EVALUATED"
            ),
            "ping_reason_text": values.get("ping_reason_text", "未评估"),
            "deep_collection_eligible": int(
                bool(values.get("deep_collection_eligible"))
            ),
            "deep_collection_reason_code": values.get(
                "deep_collection_reason_code", "NOT_EVALUATED"
            ),
            "deep_collection_reason_text": values.get(
                "deep_collection_reason_text", "未评估"
            ),
            "decision_revision": int(values.get("decision_revision") or 0),
            "decision_source": values.get(
                "decision_source", "NOT_EVALUATED"
            ),
            "ping_inclusion_reason": values.get("ping_inclusion_reason", ""),
            "ping_exclusion_reason": values.get("ping_exclusion_reason", ""),
            "deep_exclusion_reason": values.get("deep_exclusion_reason", ""),
            "eligibility_status": values.get("eligibility_status", "AC_UNKNOWN"),
            "exclusion_reason": values.get("exclusion_reason", ""),
            "location_match_level": values.get(
                "location_match_level", "UNMATCHED"
            ),
            "location_match_reason": values.get("location_match_reason", ""),
            "resolved_ap_id": values.get("resolved_ap_id", ""),
            "resolved_ap_name": values.get("resolved_ap_name", ""),
            "raw_peer_ap_name": values.get("raw_peer_ap_name", ""),
            "raw_peer_ap_mac": values.get("raw_peer_ap_mac", ""),
            "canonical_station_name": values.get("canonical_station_name", ""),
            "current_ap_identity": ap_identity,
            "current_ap_name": values.get("current_ap_name", ""),
            "current_ap_mac": values.get("current_ap_mac", ""),
            "station": values.get("station", ""),
            "section": values.get("section", ""),
            "mileage": values.get("mileage", ""),
            "rssi": values.get("rssi"),
            "same_ap_since": same_ap_since,
            "same_ap_duration_seconds": values.get("same_ap_duration_seconds", 0),
            "ac_snapshot_id": values.get("ac_snapshot_id"),
            "ac_received_at": values.get("ac_received_at", ""),
            "endpoints_json": json.dumps(endpoints, ensure_ascii=False),
            "ap_identity_diagnostics_json": json.dumps(
                values.get("ap_identity_diagnostics", {}),
                ensure_ascii=False,
            ),
            "created_at": now,
            "updated_at": now,
        }
        fields = tuple(row)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"site_id", "run_id", "train_id", "run_date", "created_at"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_train_runs ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(site_id, run_id, train_id) DO UPDATE SET {updates}",
                tuple(row.values()),
            )

    def list_train_runs(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_train_runs WHERE site_id=? AND run_id=? "
                "ORDER BY priority DESC, train_no, train_id",
                (self.site_id, run_id),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def get_train_run(self, run_id: str, train_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_train_runs WHERE site_id=? AND run_id=? AND train_id=?",
                (self.site_id, run_id, train_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def update_train_run(self, run_id: str, train_id: str, **values: Any) -> None:
        allowed = {
            "coverage_status",
            "priority",
            "attempt_count",
            "covered_rounds",
            "selection_reason",
            "failure_reason",
            "collection_started_at",
            "valid_duration_minutes",
            "operations_json",
            "sessions_json",
        }
        payload = {key: value for key, value in values.items() if key in allowed}
        if not payload:
            return
        payload["updated_at"] = _now()
        params = []
        for key, value in payload.items():
            if key in {"operations_json", "sessions_json"} and not isinstance(
                value, str
            ):
                value = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, bool):
                value = int(value)
            params.append(value)
        with self._transaction() as conn:
            conn.execute(
                f"UPDATE ground_unattended_train_runs SET {', '.join(f'{key}=?' for key in payload)} "
                "WHERE site_id=? AND run_id=? AND train_id=?",
                (*params, self.site_id, run_id, train_id),
            )

    def save_daily_queue(
        self,
        *,
        run_id: str,
        run_date: str,
        random_seed: int,
        candidate_train_ids: list[str],
        queue_order: list[str],
    ) -> None:
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO ground_unattended_daily_queues(
                    site_id, run_id, run_date, random_seed, generated_at,
                    candidate_train_ids_json, queue_order_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(site_id, run_id) DO UPDATE SET
                    generated_at=excluded.generated_at,
                    candidate_train_ids_json=excluded.candidate_train_ids_json,
                    queue_order_json=excluded.queue_order_json
                """,
                (
                    self.site_id,
                    run_id,
                    run_date,
                    int(random_seed),
                    _now(),
                    json.dumps(candidate_train_ids, ensure_ascii=False),
                    json.dumps(queue_order, ensure_ascii=False),
                ),
            )

    def get_daily_queue(self, run_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_daily_queues WHERE site_id=? AND run_id=?",
                (self.site_id, run_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def insert_ac_rows(
        self, rows: Iterable[dict[str, Any]]
    ) -> dict[tuple[str, str], int]:
        ids: dict[tuple[str, str], int] = {}
        with self._transaction() as conn:
            for row in rows:
                fields = tuple(row)
                cursor = conn.execute(
                    f"INSERT INTO ground_unattended_ac_snapshots ({', '.join(fields)}) "
                    f"VALUES ({', '.join('?' for _ in fields)})",
                    tuple(row.values()),
                )
                ids[(str(row.get("train_id") or ""), str(row.get("mr_id") or ""))] = (
                    int(cursor.lastrowid)
                )
        return ids

    def latest_ac_snapshot(
        self, run_id: str, train_id: str = "", mr_id: str = ""
    ) -> dict[str, Any] | None:
        where = ["site_id=?", "run_id=?"]
        params: list[Any] = [self.site_id, run_id]
        if train_id:
            where.append("train_id=?")
            params.append(train_id)
        if mr_id:
            where.append("mr_id=?")
            params.append(mr_id)
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT * FROM ground_unattended_ac_snapshots WHERE {' AND '.join(where)} "
                "ORDER BY received_at DESC, id DESC LIMIT 1",
                params,
            ).fetchone()
        return _decode_row(row) if row else None

    def latest_ac_snapshot_for_controller(
        self, run_id: str, controller_id: str
    ) -> dict[str, Any] | None:
        """Return the latest row for one controller without mixing controllers."""

        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM ground_unattended_ac_snapshots
                WHERE site_id=? AND run_id=? AND ac_device_id=?
                ORDER BY received_at DESC, id DESC LIMIT 1
                """,
                (self.site_id, str(run_id), str(controller_id)),
            ).fetchone()
        return _decode_row(row) if row else None

    def list_ac_snapshot_rows(
        self, snapshot_id: str, *, run_id: str = ""
    ) -> list[dict[str, Any]]:
        where = ["site_id=?", "snapshot_id=?"]
        params: list[Any] = [self.site_id, str(snapshot_id)]
        if run_id:
            where.append("run_id=?")
            params.append(str(run_id))
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_ac_snapshots "
                f"WHERE {' AND '.join(where)} ORDER BY id",
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def insert_ac_delta_rows(self, rows: Iterable[dict[str, Any]]) -> int:
        values = list(rows)
        if not values:
            return 0
        fields = (
            "site_id", "run_id", "controller_id", "snapshot_id", "entity_key",
            "change_type", "before_json", "after_json", "source_device_time",
            "received_at", "freshness_status", "safe_to_apply", "reason", "created_at",
        )
        with self._transaction() as conn:
            cursor = conn.executemany(
                f"INSERT OR IGNORE INTO ground_unattended_ac_deltas"
                f" ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                [
                    tuple(
                        json.dumps(row.get(field.removesuffix("_json"), {}), ensure_ascii=False)
                        if field.endswith("_json") and not isinstance(row.get(field), str)
                        else row.get(field, "")
                        for field in fields
                    )
                    for row in values
                ],
            )
        return int(cursor.rowcount if cursor.rowcount >= 0 else 0)

    def list_ac_deltas(
        self, run_id: str, *, controller_id: str = "", limit: int = 5000
    ) -> list[dict[str, Any]]:
        where = ["site_id=?", "run_id=?"]
        params: list[Any] = [self.site_id, str(run_id)]
        if controller_id:
            where.append("controller_id=?")
            params.append(str(controller_id))
        params.append(max(1, min(int(limit), 50_000)))
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_ac_deltas "
                f"WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def upsert_position_reconciliations(
        self, rows: Iterable[dict[str, Any]]
    ) -> int:
        values = list(rows)
        if not values:
            return 0
        fields = (
            "site_id", "run_id", "mr_id", "state", "syslog_identity",
            "ac_identity", "syslog_event_time", "syslog_receive_time",
            "ac_event_time", "ac_received_at", "reason", "observed_at",
        )
        updates = ", ".join(
            f"{field}=excluded.{field}" for field in fields
            if field not in {"site_id", "run_id", "mr_id"}
        )
        with self._transaction() as conn:
            cursor = conn.executemany(
                f"""
                INSERT INTO ground_unattended_position_reconciliations
                    ({', '.join(fields)})
                VALUES ({', '.join('?' for _ in fields)})
                ON CONFLICT(site_id, run_id, mr_id) DO UPDATE SET {updates}
                """,
                [tuple(row.get(field, "") for field in fields) for row in values],
            )
        return int(cursor.rowcount if cursor.rowcount >= 0 else 0)

    def get_position_reconciliation(
        self, run_id: str, mr_id: str
    ) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM ground_unattended_position_reconciliations
                WHERE site_id=? AND run_id=? AND mr_id=?
                """,
                (self.site_id, str(run_id), str(mr_id)),
            ).fetchone()
        return _decode_row(row) if row else None

    def list_position_reconciliations(
        self, run_id: str, *, limit: int = 5000
    ) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ground_unattended_position_reconciliations
                WHERE site_id=? AND run_id=?
                ORDER BY observed_at DESC, id DESC LIMIT ?
                """,
                (self.site_id, str(run_id), max(1, min(int(limit), 50_000))),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def upsert_ping_segment(self, values: dict[str, Any]) -> None:
        fields = tuple(values)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"segment_id", "created_at"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_ping_segments ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(segment_id) DO UPDATE SET {updates}",
                tuple(values.values()),
            )

    def list_open_ping_segments(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_ping_segments WHERE site_id=? AND run_id=? AND status='OPEN'",
                (self.site_id, run_id),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def ensure_ping_target_activation(
        self, run_id: str, target_ip: str, activated_at: str
    ) -> str:
        now = _now()
        with self._transaction() as conn:
            row = conn.execute(
                """
                SELECT activated_at, active
                FROM ground_unattended_ping_target_activations
                WHERE site_id=? AND run_id=? AND target_ip=?
                """,
                (self.site_id, run_id, target_ip),
            ).fetchone()
            if row is not None and bool(row["active"]):
                return str(row["activated_at"])
            conn.execute(
                """
                INSERT INTO ground_unattended_ping_target_activations(
                    site_id, run_id, target_ip, activated_at, active, removed_at, updated_at
                ) VALUES(?, ?, ?, ?, 1, '', ?)
                ON CONFLICT(site_id, run_id, target_ip) DO UPDATE SET
                    activated_at=excluded.activated_at,
                    active=1,
                    removed_at='',
                    updated_at=excluded.updated_at
                """,
                (self.site_id, run_id, target_ip, activated_at, now),
            )
        return activated_at

    def deactivate_ping_targets(
        self, run_id: str, target_ips: Iterable[str], *, removed_at: str
    ) -> int:
        targets = tuple({str(value) for value in target_ips if str(value)})
        if not targets:
            return 0
        placeholders = ", ".join("?" for _ in targets)
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE ground_unattended_ping_target_activations "
                "SET active=0, removed_at=?, updated_at=? "
                f"WHERE site_id=? AND run_id=? AND target_ip IN ({placeholders}) AND active=1",
                (removed_at, _now(), self.site_id, run_id, *targets),
            )
        return int(cursor.rowcount)

    def upsert_ping_summary(self, values: dict[str, Any]) -> None:
        self.upsert_ping_summaries([values])

    def upsert_ping_summaries(self, rows: Iterable[Mapping[str, Any]]) -> None:
        """Persist one sampler flush atomically, without a connection per bucket."""
        values = [dict(row) for row in rows]
        if not values:
            return
        with self._transaction() as conn:
            for row in values:
                self._upsert_ping_summary(conn, row)

    @staticmethod
    def _upsert_ping_summary(
        conn: sqlite3.Connection, values: dict[str, Any]
    ) -> None:
        fields = tuple(values)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field
            not in {
                "id",
                "site_id",
                "run_id",
                "bucket_kind",
                "bucket_start",
                "target_ip",
                "ap_identity",
            }
        )
        conn.execute(
            f"INSERT INTO ground_unattended_ping_summaries ({', '.join(fields)}) "
            f"VALUES ({', '.join('?' for _ in fields)}) "
            "ON CONFLICT(site_id, run_id, bucket_kind, bucket_start, target_ip, ap_identity) "
            f"DO UPDATE SET {updates}",
            tuple(values.values()),
        )

    def list_ping_summaries(
        self, run_id: str, *, bucket_kind: str | None = "daily"
    ) -> list[dict[str, Any]]:
        where = "WHERE site_id=? AND run_id=?"
        params: list[Any] = [self.site_id, run_id]
        if bucket_kind:
            where += " AND bucket_kind=?"
            params.append(bucket_kind)
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_ping_summaries "
                f"{where} ORDER BY bucket_start, train_no, mr_position_code",
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def ping_summary_totals(self, stream_id: str, *, target_ips: Iterable[str] | None = None) -> list[dict[str, Any]]:
        """Aggregate daily facts in SQLite; resident recovery stays bounded per IP."""
        params: list[Any] = [self.site_id, stream_id]
        where = ""
        if target_ips is not None:
            addresses = tuple(target_ips)
            if not addresses:
                return []
            where = " AND target_ip IN (" + ",".join("?" for _ in addresses) + ")"
            params.extend(addresses)
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT target_ip, SUM(raw_sample_count) AS raw_sample_count, "
                "SUM(warmup_ignored_count) AS warmup_ignored_count, "
                "SUM(sent_count) AS sent_count, SUM(success_count) AS success_count, "
                "SUM(loss_count) AS loss_count, MIN(min_rtt_ms) AS min_rtt_ms, "
                "MAX(max_rtt_ms) AS max_rtt_ms, "
                "SUM(avg_rtt_ms * success_count) / NULLIF(SUM(success_count), 0) AS avg_rtt_ms, "
                "MAX(continuous_loss_max_count) AS continuous_loss_max_count "
                "FROM ground_unattended_ping_summaries "
                f"WHERE site_id=? AND run_id=? AND bucket_kind='daily'{where} GROUP BY target_ip",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def save_deep_operation(self, values: dict[str, Any]) -> None:
        fields = tuple(values)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"operation_id", "started_at"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_deep_operations ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(operation_id) DO UPDATE SET {updates}",
                tuple(values.values()),
            )

    def list_deep_operations(
        self, run_id: str, *, active_only: bool = False
    ) -> list[dict[str, Any]]:
        clause = (
            " AND state NOT IN ('COMPLETED','PARTIAL','FAILED')" if active_only else ""
        )
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_deep_operations WHERE site_id=? AND run_id=?"
                + clause
                + " ORDER BY started_at",
                (self.site_id, run_id),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def get_deep_operation(self, operation_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_deep_operations WHERE site_id=? AND operation_id=?",
                (self.site_id, operation_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def deep_task_page(
        self, *, run_id: str, train_id: str = "", mr_role: str = "",
        state: str = "", query: str = "", start_at: str = "", end_at: str = "",
        page: int = 1, page_size: int = 50, ascending: bool = False,
    ) -> dict[str, Any]:
        where = ["site_id=?", "run_id=?"]
        params: list[Any] = [self.site_id, run_id]
        for column, value in (("train_id", train_id), ("mr_position_code", mr_role), ("state", state)):
            if value:
                where.append(f"{column}=?")
                params.append(value)
        if query:
            where.append("""(instr(lower(train_id),lower(?))
                OR instr(lower(mr_id),lower(?)) OR instr(lower(operation_id),lower(?))
                OR EXISTS (SELECT 1 FROM ground_unattended_train_runs t
                    WHERE t.site_id=ground_unattended_deep_operations.site_id
                    AND t.run_id=ground_unattended_deep_operations.run_id
                    AND t.train_id=ground_unattended_deep_operations.train_id
                    AND (instr(lower(t.train_no),lower(?)) OR EXISTS (
                        SELECT 1 FROM json_each(t.endpoints_json) e
                        WHERE json_extract(e.value,'$.mr_id')=ground_unattended_deep_operations.mr_id
                        AND (instr(lower(COALESCE(json_extract(e.value,'$.management_ip'),'')),lower(?))
                            OR instr(lower(COALESCE(json_extract(e.value,'$.name'),'')),lower(?))))))
            )""")
            params.extend([query] * 6)
        for op, value in ((">=", start_at), ("<=", end_at)):
            if value:
                where.append(f"julianday(started_at){op}julianday(?)")
                params.append(value)
        clause = " AND ".join(where)
        with self._connection() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM ground_unattended_deep_operations WHERE {clause}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_deep_operations WHERE {clause} "
                f"ORDER BY started_at {'ASC' if ascending else 'DESC'}, operation_id LIMIT ? OFFSET ?",
                (*params, max(1, min(page_size, 200)), (max(1, page) - 1) * max(1, min(page_size, 200))),
            ).fetchall()
            statistics = dict(conn.execute(
                "SELECT COUNT(*) AS task_count, "
                "COALESCE(SUM(state IN ('STARTING','RUNNING','FINALIZING')),0) AS running, "
                "COALESCE(SUM(state='COMPLETED' AND finalization_complete=1),0) AS completed, "
                "COALESCE(SUM(state='FAILED'),0) AS failed, "
                "COALESCE(SUM(state='PARTIAL'),0) AS partial "
                "FROM ground_unattended_deep_operations WHERE site_id=? AND run_id=?",
                (self.site_id, run_id),
            ).fetchone())
        return {"items": [_decode_row(row) for row in rows], "total": total, "statistics": statistics}

    def add_event(
        self,
        *,
        run_id: str = "",
        event_type: str,
        title: str,
        message: str = "",
        severity: str = "info",
        train_id: str = "",
        mr_id: str = "",
        details: dict[str, Any] | None = None,
        ts: str | None = None,
    ) -> int:
        with self._transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO ground_unattended_events(
                    site_id, run_id, ts, event_type, severity, train_id, mr_id,
                    title, message, details_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.site_id,
                    run_id,
                    ts or _now(),
                    event_type,
                    severity,
                    train_id,
                    mr_id,
                    title,
                    message,
                    json.dumps(details or {}, ensure_ascii=False),
                ),
            )
            return int(cursor.lastrowid)

    def add_event_once(
        self,
        *,
        dedup_key: str,
        run_id: str = "",
        event_type: str,
        title: str,
        message: str = "",
        severity: str = "info",
        train_id: str = "",
        mr_id: str = "",
        details: dict[str, Any] | None = None,
        ts: str | None = None,
    ) -> tuple[int, bool]:
        key = str(dedup_key or "")
        if not key:
            raise ValueError("timeline event requires dedup_key")
        with self._transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO ground_unattended_events(
                    site_id, run_id, ts, event_type, severity, train_id, mr_id,
                    title, message, details_json, dedup_key
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(site_id, dedup_key) WHERE dedup_key <> '' DO NOTHING
                """,
                (
                    self.site_id,
                    run_id,
                    ts or _now(),
                    event_type,
                    severity,
                    train_id,
                    mr_id,
                    title,
                    message,
                    json.dumps(details or {}, ensure_ascii=False),
                    key,
                ),
            )
            row = conn.execute(
                """
                SELECT id FROM ground_unattended_events
                WHERE site_id=? AND dedup_key=? AND dedup_key <> ''
                """,
                (self.site_id, key),
            ).fetchone()
        if row is None:
            raise RuntimeError("timeline projection was not saved")
        return int(row["id"]), bool(cursor.rowcount)

    def migrate_resident_heartbeat(self, stream_id: str) -> None:
        """Seed the resident stream once, preserving all original Run facts.

        Only heartbeat episodes are copied; Quick Ping and Syslog are excluded.
        The marker and data commit atomically so retries cannot reset counters.
        """
        marker = f"heartbeat_resident_v1:{self.site_id}"
        with self._transaction() as conn:
            if conn.execute("SELECT 1 FROM ground_unattended_schema WHERE key=?", (marker,)).fetchone():
                return
            conn.execute(
                """
                INSERT OR IGNORE INTO ground_unattended_heartbeat_states
                    (site_id, run_id, entity_type, entity_id, status, engine_state, snapshot_json, updated_at)
                SELECT site_id, ?, entity_type, entity_id, status, engine_state, snapshot_json, updated_at
                FROM (
                    SELECT *, ROW_NUMBER() OVER (
                        PARTITION BY entity_type, entity_id ORDER BY updated_at DESC, run_id DESC
                    ) AS rn FROM ground_unattended_heartbeat_states
                    WHERE site_id=? AND run_id<>?
                ) WHERE rn=1
                """, (stream_id, self.site_id, stream_id),
            )
            columns = [row["name"] for row in conn.execute(
                "PRAGMA table_info(ground_unattended_ping_loss_intervals)"
            ) if row["name"] not in {"id", "run_id"}]
            names = ", ".join(columns)
            conn.execute(
                f"INSERT OR IGNORE INTO ground_unattended_ping_loss_intervals (run_id, {names}) "
                f"SELECT ?, {names} FROM ground_unattended_ping_loss_intervals "
                "WHERE site_id=? AND run_id<>? AND event_key LIKE 'heartbeat:%' ORDER BY updated_at DESC",
                (stream_id, self.site_id, stream_id),
            )
            conn.execute(
                "INSERT INTO ground_unattended_schema(key, value, updated_at) VALUES(?, '1', ?)",
                (marker, _now()),
            )

    def upsert_heartbeat_snapshot(
        self,
        run_id: str,
        snapshot: Mapping[str, Any],
        *,
        entity_type: str,
        entity_id: str,
        updated_at: str | None = None,
    ) -> None:
        """保存心跳 MR/整车的最新状态快照，不保存逐秒采样。"""
        self.upsert_heartbeat_snapshots(
            run_id,
            [{"snapshot": snapshot, "entity_type": entity_type, "entity_id": entity_id}],
            updated_at=updated_at,
        )

    def upsert_heartbeat_snapshots(
        self,
        run_id: str,
        snapshots: Iterable[Mapping[str, Any]],
        *,
        updated_at: str | None = None,
    ) -> None:
        """Save a bounded batch of dirty heartbeat snapshots in one transaction."""
        snapshots = list(snapshots)
        if snapshots:
            with self._transaction() as conn:
                self._write_heartbeat_snapshots(conn, run_id, snapshots, updated_at=updated_at)

    def _write_heartbeat_snapshots(
        self, conn: sqlite3.Connection, run_id: str, snapshots: Iterable[Mapping[str, Any]],
        *, updated_at: str | None = None, ordered: bool = False,
    ) -> None:
        rows: list[tuple[Any, ...]] = []
        for item in snapshots:
            snapshot = item.get("snapshot")
            if not isinstance(snapshot, Mapping):
                raise ValueError("heartbeat snapshot payload is invalid")
            normalized_type = str(item.get("entity_type") or "MR").strip().upper()
            normalized_id = str(item.get("entity_id") or "").strip()
            if normalized_type not in {"MR", "TRAIN"} or not normalized_id:
                raise ValueError("heartbeat snapshot entity is invalid")
            payload = dict(snapshot)
            rows.append(
                (
                    self.site_id,
                    str(run_id),
                    normalized_type,
                    normalized_id,
                    str(payload.get("status") or "UNKNOWN"),
                    str(payload.get("engine_state") or "STOPPED"),
                    json.dumps(payload, ensure_ascii=False),
                    updated_at or _now(),
                )
            )
        # Projection batches may replay older segments after a newer state was saved.
        order_guard = """
            WHERE COALESCE(json_extract(excluded.snapshot_json, '$.projection_order'), 0)
                >= COALESCE(json_extract(snapshot_json, '$.projection_order'), 0)
        """ if ordered else ""
        conn.executemany(
                """
                INSERT INTO ground_unattended_heartbeat_states(
                    site_id, run_id, entity_type, entity_id, status,
                    engine_state, snapshot_json, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(site_id, run_id, entity_type, entity_id) DO UPDATE SET
                    status=excluded.status,
                    engine_state=excluded.engine_state,
                    snapshot_json=excluded.snapshot_json,
                    updated_at=excluded.updated_at
                """ + order_guard,
                rows,
        )

    def heartbeat_projection_checkpoints(self, run_id: str) -> dict[str, tuple[int, int]]:
        with self._read_connection() as conn:
            rows = conn.execute(
                "SELECT file_id, line_number, byte_offset FROM ground_unattended_heartbeat_projection "
                "WHERE site_id=? AND run_id=?", (self.site_id, run_id),
            )
            return {str(row["file_id"]): (int(row["line_number"]), int(row["byte_offset"])) for row in rows}

    def latest_heartbeat_projection_order(self, run_id: str) -> int:
        with self._read_connection() as conn:
            row = conn.execute(
                "SELECT MAX(json_extract(snapshot_json, '$.projection_order')) AS projection_order "
                "FROM ground_unattended_heartbeat_states WHERE site_id=? AND run_id=?",
                (self.site_id, run_id),
            ).fetchone()
        return int(row["projection_order"] or 0)

    def apply_heartbeat_projections(self, run_id: str, rows: Iterable[Mapping[str, Any]]) -> int:
        """Commit derived state, events and Raw cursors together."""
        applied = 0
        with self._transaction() as conn:
            cursors: dict[str, tuple[int, int, str]] = {}
            advanced_files: set[str] = set()
            snapshots: dict[tuple[str, str], dict[str, Any]] = {}
            events: list[dict[str, Any]] = []
            loss: list[dict[str, Any]] = []
            for row in rows:
                file_id = str(row["file_id"])
                line_number = int(row["line_number"])
                if file_id not in cursors:
                    previous = conn.execute(
                        "SELECT line_number, byte_offset, last_sample_id "
                        "FROM ground_unattended_heartbeat_projection WHERE site_id=? AND run_id=? AND file_id=?",
                        (self.site_id, run_id, file_id),
                    ).fetchone()
                    cursors[file_id] = tuple(previous) if previous else (0, 0, "")
                if line_number <= cursors[file_id][0]:
                    continue
                if line_number != cursors[file_id][0] + 1:
                    raise ValueError(f"Non-contiguous heartbeat Raw checkpoint: {file_id}:{line_number}")
                sample_id = str(row.get("sample_id") or "")
                cursors[file_id] = (line_number, int(row.get("byte_offset") or 0), sample_id)
                advanced_files.add(file_id)
                payload = row.get("projection") or {}
                for item in payload.get("snapshots", ()):
                    key = (item["entity_type"], item["entity_id"])
                    prior = snapshots.get(key)
                    if prior is None or prior["snapshot"]["projection_order"] <= item["snapshot"]["projection_order"]:
                        snapshots[key] = item
                events.extend(payload.get("events", ()))
                loss.extend(payload.get("loss", ()))
                if row.get("issue"):
                    events.append({
                        "run_id": run_id, "event_type": "heartbeat_projection_input_invalid",
                        "severity": "warning", "title": "心跳恢复原始记录无效",
                        "message": str(row["issue"]),
                        "details": {"raw_file_id": file_id, "raw_line_number": line_number, "sample_id": sample_id},
                        "dedup_key": f"heartbeat:projection-error:{file_id}:{line_number}",
                    })
                applied += 1
            if not applied:
                return 0
            self._write_heartbeat_snapshots(conn, run_id, snapshots.values(), ordered=True)
            self._insert_timeline_events(conn, events)
            self._apply_ping_loss_events(conn, loss, replayable=True)
            conn.executemany(
                "INSERT INTO ground_unattended_heartbeat_projection "
                "(site_id, run_id, file_id, line_number, byte_offset, last_sample_id) VALUES(?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(site_id, run_id, file_id) DO UPDATE SET line_number=excluded.line_number, "
                "byte_offset=excluded.byte_offset, last_sample_id=excluded.last_sample_id",
                [(self.site_id, run_id, file_id, *cursors[file_id]) for file_id in advanced_files],
            )
        return applied

    def list_heartbeat_snapshots(
        self,
        run_id: str,
        *,
        entity_type: str | None = None,
    ) -> list[dict[str, Any]]:
        where = ["site_id=?", "run_id=?"]
        params: list[Any] = [self.site_id, str(run_id)]
        if entity_type:
            where.append("entity_type=?")
            params.append(str(entity_type).strip().upper())
        with self._read_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_heartbeat_states WHERE "
                + " AND ".join(where)
                + " ORDER BY entity_type, entity_id",
                params,
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = _decode_row(row)
            payload = item.get("snapshot")
            if isinstance(payload, dict):
                payload.pop("projection_order", None)
            item["snapshot"] = payload if isinstance(payload, dict) else {}
            result.append(item)
        return result

    def apply_ping_loss_events(
        self,
        rows: Iterable[Mapping[str, Any]],
    ) -> int:
        """Apply loss episode commands in one transaction.

        The table is the shared event authority for Fleet Ping and Quick Ping;
        callers may safely retry a batch after a database busy/error.
        """
        values = [dict(row) for row in rows if str(row.get("event_key") or "").strip()]
        if not values:
            return 0
        with self._transaction() as conn:
            self._apply_ping_loss_events(conn, values)
        return len(values)

    def _apply_ping_loss_events(
        self, conn: sqlite3.Connection, values: Iterable[Mapping[str, Any]], *, replayable: bool = False,
    ) -> None:
        for row in values:
            key = str(row["event_key"])
            action = str(row.get("action") or "UPDATE").upper()
            run_id = str(row.get("run_id") or "")
            if action == "RECOVER" and not replayable:
                conn.execute(
                    """
                    UPDATE ground_unattended_ping_loss_intervals
                    SET state='RECOVERED', ended_at=?, recovered_at=?,
                        observed_at=?, duration_seconds=?, loss_count=?,
                        sent_count=?, success_count=?, last_success_ap_name=?,
                        last_success_station=?, last_success_section=?,
                        updated_at=?
                    WHERE site_id=? AND run_id=? AND event_key=?
                    """,
                    (
                        str(row.get("ended_at") or row.get("observed_at") or _now()),
                        str(row.get("recovered_at") or row.get("ended_at") or _now()),
                        str(row.get("observed_at") or row.get("ended_at") or _now()),
                        float(row.get("duration_seconds") or 0),
                        int(row.get("loss_count") or 0),
                        int(row.get("sent_count") or 0),
                        int(row.get("success_count") or 0),
                        str(row.get("last_success_ap_name") or ""),
                        str(row.get("last_success_station") or ""),
                        str(row.get("last_success_section") or ""),
                        _now(), self.site_id, run_id, key,
                    ),
                )
                continue
            now = _now()
            conn.execute(
                """
                INSERT INTO ground_unattended_ping_loss_intervals(
                    site_id, run_id, target_ip, train_id, mr_id, mr_role,
                    event_key, state, observed_at, recovered_at, ap_name,
                    station, section, last_success_ap_name,
                    last_success_station, last_success_section, sent_count,
                    success_count, started_at, ended_at, loss_count,
                    duration_seconds, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                          ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO UPDATE SET
                    state=CASE WHEN excluded.state='RECOVERED' THEN excluded.state
                               ELSE ground_unattended_ping_loss_intervals.state END,
                    recovered_at=CASE WHEN excluded.state='RECOVERED' THEN excluded.recovered_at
                                      ELSE ground_unattended_ping_loss_intervals.recovered_at END,
                    ended_at=CASE WHEN excluded.state='RECOVERED' THEN excluded.ended_at
                                  ELSE ground_unattended_ping_loss_intervals.ended_at END,
                    observed_at=excluded.observed_at,
                    ap_name=excluded.ap_name,
                    station=excluded.station,
                    section=excluded.section,
                    last_success_ap_name=excluded.last_success_ap_name,
                    last_success_station=excluded.last_success_station,
                    last_success_section=excluded.last_success_section,
                    sent_count=excluded.sent_count,
                    success_count=excluded.success_count,
                    loss_count=excluded.loss_count,
                    duration_seconds=excluded.duration_seconds,
                    updated_at=excluded.updated_at
                WHERE ?=0 OR (
                    excluded.sent_count >= ground_unattended_ping_loss_intervals.sent_count
                    AND (ground_unattended_ping_loss_intervals.state<>'RECOVERED' OR excluded.state='RECOVERED')
                )
                """,
                (
                    self.site_id, run_id, str(row.get("target_ip") or ""),
                    str(row.get("train_id") or ""), str(row.get("mr_id") or ""),
                    str(row.get("mr_role") or ""), key,
                    "RECOVERED" if action == "RECOVER" else "OPEN",
                    str(row.get("observed_at") or now), str(row.get("recovered_at") or ""),
                    str(row.get("ap_name") or ""),
                    str(row.get("station") or ""), str(row.get("section") or ""),
                    str(row.get("last_success_ap_name") or ""),
                    str(row.get("last_success_station") or ""),
                    str(row.get("last_success_section") or ""),
                    int(row.get("sent_count") or 0), int(row.get("success_count") or 0),
                    str(row.get("started_at") or row.get("observed_at") or now),
                    str(row.get("ended_at") or ""),
                    int(row.get("loss_count") or 0), float(row.get("duration_seconds") or 0),
                    now, now, int(replayable),
                ),
            )

    def list_ping_loss_intervals(
        self,
        run_id: str,
        *,
        target_ip: str = "",
        mr_id: str = "",
        state: str = "",
        limit: int = 500,
        offset: int = 0,
        started_after: str = "",
        window_start: str = "",
        window_end: str = "",
    ) -> list[dict[str, Any]]:
        where = ["site_id=?", "run_id=?"]
        params: list[Any] = [self.site_id, str(run_id)]
        if target_ip:
            where.append("target_ip=?")
            params.append(str(target_ip))
        if mr_id:
            where.append("mr_id=?")
            params.append(str(mr_id))
        if state:
            where.append("state=?")
            params.append(str(state).upper())
        if started_after:
            where.append("julianday(started_at) > julianday(?)")
            params.append(started_after)
        if window_start:
            where.append("(ended_at='' OR julianday(ended_at)>=julianday(?))")
            params.append(window_start)
        if window_end:
            where.append("julianday(started_at)<=julianday(?)")
            params.append(window_end)
        bounded_limit = max(1, min(int(limit), 5000))
        bounded_offset = max(0, int(offset))
        params.extend((bounded_limit, bounded_offset))
        with self._read_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_ping_loss_intervals WHERE "
                + " AND ".join(where)
                + " ORDER BY started_at DESC, id DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def count_ping_loss_intervals(
        self,
        run_id: str,
        *,
        mr_id: str = "",
        started_after: str = "",
        window_start: str = "",
        window_end: str = "",
    ) -> int:
        where = ["site_id=?", "run_id=?"]
        params: list[Any] = [self.site_id, str(run_id)]
        if mr_id:
            where.append("mr_id=?")
            params.append(str(mr_id))
        if started_after:
            where.append("julianday(started_at) > julianday(?)")
            params.append(started_after)
        if window_start:
            where.append("(ended_at='' OR julianday(ended_at)>=julianday(?))")
            params.append(window_start)
        if window_end:
            where.append("julianday(started_at)<=julianday(?)")
            params.append(window_end)
        with self._read_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM ground_unattended_ping_loss_intervals WHERE "
                + " AND ".join(where),
                params,
            ).fetchone()
        return int(row[0] if row else 0)

    def list_ping_loss_intervals_by_mr(
        self,
        run_id: str,
        mr_ids: Iterable[str],
        *,
        limit_per_mr: int = 200,
        started_after: str = "",
    ) -> dict[str, list[dict[str, Any]]]:
        """Read bounded loss-event history for all visible MRs in one query."""
        ids = tuple(dict.fromkeys(str(value) for value in mr_ids if str(value)))
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        bounded = max(1, min(int(limit_per_mr), 5000))
        boundary = " AND julianday(started_at) > julianday(?)" if started_after else ""
        params = (self.site_id, str(run_id), *ids, *([started_after] if started_after else []), bounded)
        with self._read_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM (
                    SELECT interval_rows.*, ROW_NUMBER() OVER (
                        PARTITION BY mr_id ORDER BY started_at DESC, id DESC
                    ) AS row_number
                    FROM ground_unattended_ping_loss_intervals AS interval_rows
                    WHERE site_id=? AND run_id=? AND mr_id IN ({placeholders}){boundary}
                )
                WHERE row_number <= ?
                ORDER BY started_at DESC, id DESC
                """,
                params,
            ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            decoded = _decode_row(row)
            decoded.pop("row_number", None)
            grouped.setdefault(str(decoded.get("mr_id") or ""), []).append(decoded)
        return grouped

    def list_open_ping_loss_intervals(
        self, run_id: str, *, target_ip: str = "", mr_id: str = "", started_after: str = ""
    ) -> list[dict[str, Any]]:
        return self.list_ping_loss_intervals(
            run_id,
            target_ip=target_ip,
            mr_id=mr_id,
            state="OPEN",
            limit=5000,
            started_after=started_after,
        )

    def radio_runtime_statistics(
        self, *, run_id: str = "", day_start: str = ""
    ) -> dict[str, Any]:
        where = ["site_id=?"]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if day_start:
            where.append("ts>=?")
            params.append(day_start)
        with self._connection() as conn:
            radio_down = conn.execute(
                """
                SELECT COUNT(DISTINCT device_uuid)
                FROM ground_unattended_radio_interface_states
                WHERE site_id=? AND stable_state='DOWN'
                """,
                (self.site_id,),
            ).fetchone()
            flapping = conn.execute(
                """
                SELECT COUNT(DISTINCT device_uuid)
                FROM ground_unattended_radio_interface_states
                WHERE site_id=? AND current_state='FLAPPING'
                """,
                (self.site_id,),
            ).fetchone()
            counts = {
                str(row["event_type"]): int(row["count"])
                for row in conn.execute(
                    f"""
                    SELECT event_type, COUNT(*) AS count
                    FROM ground_unattended_events
                    WHERE {' AND '.join(where)}
                      AND event_type IN (
                        'radio_interface_bounce'
                      )
                    GROUP BY event_type
                    """,
                    params,
                ).fetchall()
            }
            correlation_where = ["c.site_id=?"]
            correlation_params: list[Any] = [self.site_id]
            if run_id:
                correlation_where.append("c.run_id=?")
                correlation_params.append(run_id)
            if day_start:
                correlation_where.append("cfg.event_time>=?")
                correlation_params.append(day_start)
            snmp_controls = conn.execute(
                f"""
                SELECT COUNT(DISTINCT c.cfg_event_id)
                FROM ground_unattended_radio_correlations AS c
                JOIN ground_unattended_wmesh_events AS cfg
                  ON cfg.id=c.cfg_event_id AND cfg.site_id=c.site_id
                WHERE {' AND '.join(correlation_where)}
                """,
                correlation_params,
            ).fetchone()
            unrecovered = conn.execute(
                """
                SELECT COUNT(*)
                FROM ground_unattended_mr_runtime_states
                WHERE site_id=? AND snmp_radio_control_state='RADIO_DOWN'
                """,
                (self.site_id,),
            ).fetchone()
            latest = conn.execute(
                """
                SELECT MAX(last_snmp_control_at)
                FROM ground_unattended_mr_runtime_states
                WHERE site_id=?
                """,
                (self.site_id,),
            ).fetchone()
        return {
            "radio_down_mr_count": int(radio_down[0] if radio_down else 0),
            "radio_flapping_mr_count": int(flapping[0] if flapping else 0),
            "radio_bounce_today_count": counts.get(
                "radio_interface_bounce", 0
            ),
            "snmp_radio_control_today_count": int(
                snmp_controls[0] if snmp_controls else 0
            ),
            "snmp_unrecovered_count": int(
                unrecovered[0] if unrecovered else 0
            ),
            "last_snmp_radio_control_at": str(
                latest[0] if latest and latest[0] else ""
            ),
        }

    def list_events(
        self,
        run_id: str,
        *,
        train_id: str = "",
        event_type: str = "",
        query: str = "",
        mr_id: str = "",
        mr_role: str = "",
        start_at: str = "",
        end_at: str = "",
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where = ["site_id=?", "run_id=?"]
        params: list[Any] = [self.site_id, run_id]
        if train_id:
            where.append("train_id=?")
            params.append(train_id)
        if event_type:
            where.append("event_type=?")
            params.append(event_type)
        if mr_id:
            where.append("mr_id=?")
            params.append(mr_id)
        if mr_role:
            where.append(
                "COALESCE(NULLIF(json_extract(details_json, '$.mr_role'), ''), "
                "NULLIF(json_extract(details_json, '$.mr_position_code'), ''), "
                "(SELECT mr_role FROM ground_unattended_train_endpoints e "
                "WHERE e.site_id=ground_unattended_events.site_id "
                "AND e.device_uuid=ground_unattended_events.mr_id))=?"
            )
            params.append(mr_role.upper())
        if start_at:
            where.append("julianday(ts)>=julianday(?)")
            params.append(start_at)
        if end_at:
            where.append("julianday(ts)<=julianday(?)")
            params.append(end_at)
        if query:
            where.append(
                "LOWER(train_id || ' ' || mr_id || ' ' || title || ' ' || "
                "message || ' ' || details_json) LIKE ?"
            )
            params.append(f"%{query.casefold()}%")
        params.extend(
            [max(1, min(int(limit), 500)), max(0, int(offset))]
        )
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_events WHERE {' AND '.join(where)} "
                "ORDER BY julianday(ts) DESC, id DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def count_events(
        self,
        run_id: str,
        *,
        train_id: str = "",
        event_type: str = "",
        query: str = "",
        mr_id: str = "",
        mr_role: str = "",
        start_at: str = "",
        end_at: str = "",
    ) -> int:
        where = ["site_id=?", "run_id=?"]
        params: list[Any] = [self.site_id, run_id]
        if train_id:
            where.append("train_id=?")
            params.append(train_id)
        if event_type:
            where.append("event_type=?")
            params.append(event_type)
        if mr_id:
            where.append("mr_id=?")
            params.append(mr_id)
        if mr_role:
            where.append(
                "COALESCE(NULLIF(json_extract(details_json, '$.mr_role'), ''), "
                "NULLIF(json_extract(details_json, '$.mr_position_code'), ''), "
                "(SELECT mr_role FROM ground_unattended_train_endpoints e "
                "WHERE e.site_id=ground_unattended_events.site_id "
                "AND e.device_uuid=ground_unattended_events.mr_id))=?"
            )
            params.append(mr_role.upper())
        if start_at:
            where.append("julianday(ts)>=julianday(?)")
            params.append(start_at)
        if end_at:
            where.append("julianday(ts)<=julianday(?)")
            params.append(end_at)
        if query:
            where.append(
                "LOWER(train_id || ' ' || mr_id || ' ' || title || ' ' || "
                "message || ' ' || details_json) LIKE ?"
            )
            params.append(f"%{query.casefold()}%")
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) FROM ground_unattended_events WHERE {' AND '.join(where)}",
                params,
            ).fetchone()
        return int(row[0] if row else 0)

    def upsert_archive(self, values: dict[str, Any]) -> None:
        fields = tuple(values)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"archive_id", "created_at"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_archives ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(archive_id) DO UPDATE SET {updates}",
                tuple(values.values()),
            )

    def list_archives(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT a.*, r.actual_started_at, r.actual_ended_at
                FROM ground_unattended_archives a
                LEFT JOIN ground_unattended_runs r ON r.run_id=a.run_id AND r.site_id=a.site_id
                WHERE a.site_id=? ORDER BY a.run_date DESC
                """,
                (self.site_id,),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def get_archive(self, archive_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT a.*, r.actual_started_at, r.actual_ended_at
                FROM ground_unattended_archives a
                LEFT JOIN ground_unattended_runs r ON r.run_id=a.run_id AND r.site_id=a.site_id
                WHERE a.site_id=? AND a.archive_id=?
                """,
                (self.site_id, archive_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def get_archive_by_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT a.*, r.actual_started_at, r.actual_ended_at
                FROM ground_unattended_archives a
                LEFT JOIN ground_unattended_runs r ON r.run_id=a.run_id AND r.site_id=a.site_id
                WHERE a.site_id=? AND a.run_id=?
                """,
                (self.site_id, run_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def save_operation(self, values: dict[str, Any]) -> dict[str, Any]:
        row = dict(values)
        row.setdefault("site_id", self.site_id)
        row.setdefault("started_at", _now())
        row.setdefault("updated_at", _now())
        if "result_summary_json" not in row:
            row["result_summary_json"] = json.dumps(
                row.pop("result_summary", {}), ensure_ascii=False
            )
        fields = tuple(row)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"operation_id", "site_id", "started_at"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_operations ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(operation_id) DO UPDATE SET {updates}",
                tuple(row[field] for field in fields),
            )
        saved = self.get_operation(str(row["operation_id"]))
        if saved is None:
            raise RuntimeError("ground unattended operation was not saved")
        return saved

    def create_active_operation_if_absent(
        self,
        values: dict[str, Any],
        *,
        run_state: str | None = None,
        requested_action: str | None = None,
        require_active_run: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """Atomically claim the single active stop-operation slot for one run."""

        row = dict(values)
        row.setdefault("site_id", self.site_id)
        row.setdefault("started_at", _now())
        row.setdefault("updated_at", _now())
        if "result_summary_json" not in row:
            row["result_summary_json"] = json.dumps(
                row.pop("result_summary", {}), ensure_ascii=False
            )
        run_id = str(row.get("run_id") or "")
        with self._transaction() as conn:
            if require_active_run:
                # The service's earlier active-run read can outlive a completed
                # stop. Validate the same run under this write transaction.
                run = conn.execute(
                    "SELECT state FROM ground_unattended_runs WHERE site_id=? AND run_id=?",
                    (self.site_id, run_id),
                ).fetchone()
                if run is None or str(run["state"]).upper() not in _RUN_STATES_ACTIVE:
                    raise GroundRunNoLongerActiveError
            existing = conn.execute(
                "SELECT * FROM ground_unattended_operations "
                "WHERE site_id=? AND run_id=? "
                "AND UPPER(operation_state) IN ('PENDING','RUNNING') "
                "ORDER BY updated_at DESC, operation_id DESC LIMIT 1",
                (self.site_id, run_id),
            ).fetchone()
            if existing is not None:
                return _decode_row(existing), False
            fields = tuple(row)
            conn.execute(
                f"INSERT INTO ground_unattended_operations ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)})",
                tuple(row[field] for field in fields),
            )
            if run_state is not None or requested_action is not None:
                assignments: list[str] = ["updated_at=?"]
                params: list[Any] = [_now()]
                if run_state is not None:
                    assignments.append("state=?")
                    params.append(run_state)
                if requested_action is not None:
                    assignments.append("requested_action=?")
                    params.append(requested_action)
                params.extend((self.site_id, run_id))
                conn.execute(
                    "UPDATE ground_unattended_runs "
                    f"SET {', '.join(assignments)} WHERE site_id=? AND run_id=?",
                    params,
                )
            saved = conn.execute(
                "SELECT * FROM ground_unattended_operations "
                "WHERE site_id=? AND operation_id=?",
                (self.site_id, str(row["operation_id"])),
            ).fetchone()
            if saved is None:
                raise RuntimeError("ground unattended operation was not saved")
            return _decode_row(saved), True

    def get_operation(self, operation_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_operations "
                "WHERE site_id=? AND operation_id=?",
                (self.site_id, operation_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def reject_stop_operation(self, operation_id: str, *, reason: str) -> bool:
        """Close a stop operation rejected before supervisor queue admission."""
        now = _now()
        with self._transaction() as conn:
            operation = conn.execute(
                "SELECT run_id, previous_state FROM ground_unattended_operations "
                "WHERE site_id=? AND operation_id=? AND UPPER(operation_state)='PENDING'",
                (self.site_id, operation_id),
            ).fetchone()
            if operation is None:
                return False
            cursor = conn.execute(
                "UPDATE ground_unattended_operations SET operation_state='FAILED', "
                "operation_stage='QUEUE_REJECTED', failure_code='GROUND_ORCHESTRATION_QUEUE_FULL', "
                "failure_reason=?, message=?, completed_at=?, updated_at=? "
                "WHERE site_id=? AND operation_id=? AND UPPER(operation_state)='PENDING'",
                (reason, reason, now, now, self.site_id, operation_id),
            )
            if not cursor.rowcount:
                return False
            conn.execute(
                "UPDATE ground_unattended_runs SET state=?, requested_action='', updated_at=? "
                "WHERE site_id=? AND run_id=? AND UPPER(state)='STOPPING'",
                (str(operation["previous_state"] or "RUNNING"), now, self.site_id, str(operation["run_id"])),
            )
            return True

    def latest_operation(
        self, *, run_id: str = "", active_only: bool = False
    ) -> dict[str, Any] | None:
        where = ["site_id=?"]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if active_only:
            where.append("UPPER(operation_state) IN ('PENDING','RUNNING')")
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT * FROM ground_unattended_operations WHERE {' AND '.join(where)} "
                "ORDER BY updated_at DESC LIMIT 1",
                params,
            ).fetchone()
        return _decode_row(row) if row else None

    def latest_terminal_operation(
        self, *, run_id: str = ""
    ) -> dict[str, Any] | None:
        where = [
            "site_id=?",
            "UPPER(operation_state) IN ('COMPLETED','FAILED')",
        ]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT * FROM ground_unattended_operations WHERE {' AND '.join(where)} "
                "ORDER BY updated_at DESC LIMIT 1",
                params,
            ).fetchone()
        return _decode_row(row) if row else None

    def list_operations(
        self,
        *,
        run_id: str = "",
        active_only: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        where = ["site_id=?"]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if active_only:
            where.append("UPPER(operation_state) IN ('PENDING','RUNNING')")
        params.append(max(1, min(int(limit), 500)))
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_operations WHERE {' AND '.join(where)} "
                "ORDER BY updated_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def update_operation(self, operation_id: str, **values: Any) -> dict[str, Any]:
        if not values:
            current = self.get_operation(operation_id)
            if current is None:
                raise ValueError("ground unattended operation not found")
            return current
        row = dict(values)
        if "result_summary" in row:
            row["result_summary_json"] = json.dumps(
                row.pop("result_summary"), ensure_ascii=False
            )
        row["updated_at"] = _now()
        assignments = ", ".join(f"{field}=?" for field in row)
        with self._transaction() as conn:
            cursor = conn.execute(
                f"UPDATE ground_unattended_operations SET {assignments} "
                "WHERE site_id=? AND operation_id=?",
                (*row.values(), self.site_id, operation_id),
            )
            if not cursor.rowcount:
                raise ValueError("ground unattended operation not found")
        current = self.get_operation(operation_id)
        if current is None:
            raise RuntimeError("ground unattended operation disappeared")
        return current

    def delete_archive_record(self, archive_id: str) -> None:
        with self._transaction() as conn:
            conn.execute(
                "DELETE FROM ground_unattended_archives WHERE site_id=? AND archive_id=?",
                (self.site_id, archive_id),
            )

    def upsert_raw_file(self, values: dict[str, Any]) -> None:
        self._store_raw_file(values, unregistered_only=False)

    def insert_unregistered_raw_file(self, values: dict[str, Any]) -> bool:
        # Disk recovery may discover a file but may not reassign an existing
        # registration, even if a writer registered it after the scan began.
        return self._store_raw_file(values, unregistered_only=True)

    def _store_raw_file(self, values: dict[str, Any], *, unregistered_only: bool) -> bool:
        allowed = {
            "file_id",
            "site_id",
            "run_id",
            "train_id",
            "device_id",
            "device_uuid",
            "mr_role",
            "data_type",
            "relative_path",
            "start_time",
            "end_time",
            "record_count",
            "size_bytes",
            "sha256",
            "status",
            "archive_status",
            "parse_status",
            "compressed_path",
            "gzip_path",
            "created_at",
            "updated_at",
        }
        row = {key: value for key, value in values.items() if key in allowed}
        row.setdefault("site_id", self.site_id)
        now = _now()
        row.setdefault("created_at", now)
        row["updated_at"] = now
        fields = tuple(row)
        if unregistered_only:
            with self._transaction() as conn:
                cursor = conn.execute(
                    f"INSERT INTO ground_unattended_raw_files ({', '.join(fields)}) "
                    f"SELECT {', '.join('?' for _ in fields)} WHERE NOT EXISTS ("
                    "SELECT 1 FROM ground_unattended_raw_files WHERE site_id=? AND relative_path=?"
                    ") ON CONFLICT(file_id) DO NOTHING",
                    (*tuple(row[field] for field in fields), row["site_id"], row["relative_path"]),
                )
                return cursor.rowcount == 1
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"file_id", "site_id", "created_at", "parse_status"}
        )
        if "parse_status" in row:
            updates += """, parse_status=CASE
                WHEN excluded.status='CLOSED' AND excluded.data_type='syslog'
                    AND excluded.parse_status='PENDING_RECOVERY'
                    AND ground_unattended_raw_files.parse_status LIKE 'STREAMING@%'
                THEN CASE
                    WHEN CAST(substr(ground_unattended_raw_files.parse_status, 11) AS INTEGER)
                        >= excluded.record_count THEN 'PARSED'
                    ELSE 'PENDING_RECOVERY@' || substr(ground_unattended_raw_files.parse_status, 11)
                END
                ELSE excluded.parse_status END"""
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_raw_files ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(file_id) DO UPDATE SET {updates}",
                tuple(row[field] for field in fields),
            )
        return True

    def syslog_ui_statistics(self, *, run_id: str = "", day_start: str, day_end: str) -> dict[str, Any]:
        """Aggregate the registration index only; never read raw logs for cards.

        A segment crossing midnight cannot supply an exact per-day count. Keep
        that value unknown instead of treating its whole count as today's logs.
        Missing files here are registered failures, not a filesystem audit.
        """
        where = "site_id=? AND data_type='syslog'"
        params: list[Any] = [day_start, day_end, day_start, day_start, self.site_id]
        if run_id:
            where += " AND run_id=?"
            params.append(run_id)
        with self._read_connection() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN julianday(start_time)>=julianday(?) "
                "AND julianday(start_time)<julianday(?) THEN record_count ELSE 0 END),0) AS today_count, "
                "COALESCE(SUM(CASE WHEN julianday(start_time)<julianday(?) "
                "AND (end_time='' OR julianday(end_time)>=julianday(?)) THEN 1 ELSE 0 END),0) AS crossing, "
                "COALESCE(SUM(status='OPEN'),0) AS active_files, "
                "COALESCE(SUM(UPPER(parse_status) IN ('FAILED','ERROR')),0) AS parse_failed_files, "
                "COALESCE(SUM(UPPER(status) IN ('MISSING','RAW_DATA_MISSING')),0) AS raw_missing_files, "
                "COALESCE(SUM(UPPER(parse_status) NOT IN ('PARSED','IGNORED','COMPLETE','COMPLETED','READY')),0) AS pending_files "
                f"FROM ground_unattended_raw_files WHERE {where}", params,
            ).fetchone()
            event_where = "site_id=?"
            event_params: list[Any] = [self.site_id]
            if run_id:
                event_where += " AND run_id=?"
                event_params.append(run_id)
            event_count = conn.execute(
                f"SELECT COUNT(*) FROM ground_unattended_wmesh_events WHERE {event_where} "
                "AND event_type LIKE 'MESH_%'", event_params,
            ).fetchone()[0]
        result = dict(row)
        result["today_received"] = None if result.pop("crossing") else result.pop("today_count")
        result.pop("today_count", None)
        result["wmesh_events"] = event_count
        result["scope"] = "RUN_REGISTERED_INDEX" if run_id else "SITE_REGISTERED_INDEX"
        result["data_status"] = (
            "INCOMPLETE" if result["parse_failed_files"] or result["raw_missing_files"]
            else "PENDING" if result["pending_files"] else "REGISTERED"
        )
        return result

    def register_raw_gzip(self, file_id: str, relative_path: str) -> bool:
        with self._transaction(busy_timeout_ms=500) as conn:
            cursor = conn.execute(
                "UPDATE ground_unattended_raw_files SET gzip_path=?, updated_at=? "
                "WHERE site_id=? AND file_id=? "
                "AND status IN ('CLOSED','RECOVERED','RAW_DELETE_PENDING') "
                "AND archive_status!='ARCHIVED'",
                (relative_path, _now(), self.site_id, file_id),
            )
            return cursor.rowcount == 1

    def mark_raw_file_delete_pending(
        self, file_id: str, relative_path: str
    ) -> bool:
        """Move a verified gzip registration into the safe raw-delete phase."""
        with self._transaction(busy_timeout_ms=500) as conn:
            cursor = conn.execute(
                "UPDATE ground_unattended_raw_files SET status='RAW_DELETE_PENDING', updated_at=? "
                "WHERE site_id=? AND file_id=? AND gzip_path=? "
                "AND archive_status!='ARCHIVED' "
                "AND status IN ('CLOSED','RECOVERED','RAW_DELETE_PENDING')",
                (_now(), self.site_id, file_id, relative_path),
            )
            return cursor.rowcount == 1

    def update_raw_gzip_identity(
        self, file_id: str, *, size_bytes: int, sha256: str
    ) -> bool:
        with self._transaction(busy_timeout_ms=500) as conn:
            cursor = conn.execute(
                "UPDATE ground_unattended_raw_files SET size_bytes=?, sha256=?, updated_at=? "
                "WHERE site_id=? AND file_id=? AND gzip_path!='' "
                "AND archive_status!='ARCHIVED'",
                (
                    max(0, int(size_bytes)),
                    str(sha256),
                    _now(),
                    self.site_id,
                    file_id,
                ),
            )
            return cursor.rowcount == 1

    def mark_raw_file_purged(self, file_id: str, relative_path: str) -> bool:
        """Record that the verified raw NDJSON no longer exists."""
        with self._transaction(busy_timeout_ms=500) as conn:
            cursor = conn.execute(
                "UPDATE ground_unattended_raw_files SET status='RAW_PURGED', updated_at=? "
                "WHERE site_id=? AND file_id=? AND gzip_path=? "
                "AND status='RAW_DELETE_PENDING'",
                (_now(), self.site_id, file_id, relative_path),
            )
            return cursor.rowcount == 1

    def list_pending_raw_cleanup(
        self,
        *,
        run_id: str = "",
        data_type: str = "",
        limit: int = 128,
        exclude_file_ids: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        """Return gzip-registered files whose raw copy still needs deletion."""
        where = [
            "site_id=?",
            "status='RAW_DELETE_PENDING'",
            "gzip_path!=''",
            "archive_status!='ARCHIVED'",
        ]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if data_type:
            where.append("data_type=?")
            params.append(data_type)
        excluded = tuple(
            dict.fromkeys(
                str(file_id).strip()
                for file_id in exclude_file_ids
                if str(file_id).strip()
            )
        )
        if excluded:
            placeholders = ", ".join("?" for _ in excluded)
            where.append(f"file_id NOT IN ({placeholders})")
            params.extend(excluded)
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_raw_files "
                f"WHERE {' AND '.join(where)} "
                "ORDER BY start_time, created_at, file_id LIMIT ?",
                (*params, max(1, min(int(limit), 1000))),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def count_pending_raw_cleanup(
        self, *, run_id: str = "", data_type: str = ""
    ) -> int:
        where = [
            "site_id=?",
            "status='RAW_DELETE_PENDING'",
            "gzip_path!=''",
            "archive_status!='ARCHIVED'",
        ]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if data_type:
            where.append("data_type=?")
            params.append(data_type)
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM ground_unattended_raw_files "
                f"WHERE {' AND '.join(where)}",
                params,
            ).fetchone()
        return int(row[0] if row else 0)

    def list_pending_raw_compression(
        self,
        *,
        run_id: str = "",
        data_type: str = "syslog",
        limit: int = 128,
        exclude_file_ids: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        """Return closed raw files that still need gzip registration.

        The raw-file registry is the durable recovery index for compression.
        A bounded caller can rediscover work after an in-memory compression
        queue was full without keeping an unbounded overflow queue.
        """
        where = [
            "site_id=?",
            "status IN ('CLOSED','RECOVERED')",
            "archive_status!='ARCHIVED'",
            "(gzip_path IS NULL OR gzip_path='')",
        ]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if data_type:
            where.append("data_type=?")
            params.append(data_type)
        excluded = tuple(
            dict.fromkeys(
                str(file_id).strip()
                for file_id in exclude_file_ids
                if str(file_id).strip()
            )
        )
        if excluded:
            placeholders = ", ".join("?" for _ in excluded)
            where.append(f"file_id NOT IN ({placeholders})")
            params.extend(excluded)
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_raw_files "
                f"WHERE {' AND '.join(where)} "
                "ORDER BY start_time, created_at, file_id LIMIT ?",
                (*params, max(1, min(int(limit), 1000))),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def count_pending_raw_compression(
        self, *, run_id: str = "", data_type: str = "syslog"
    ) -> int:
        where = [
            "site_id=?",
            "status IN ('CLOSED','RECOVERED')",
            "archive_status!='ARCHIVED'",
            "(gzip_path IS NULL OR gzip_path='')",
        ]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if data_type:
            where.append("data_type=?")
            params.append(data_type)
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM ground_unattended_raw_files "
                f"WHERE {' AND '.join(where)}",
                params,
            ).fetchone()
        return int(row[0] if row else 0)

    def list_raw_files(
        self,
        *,
        data_type: str = "",
        status: str = "",
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where = ["site_id=?"]
        params: list[Any] = [self.site_id]
        if data_type:
            where.append("data_type=?")
            params.append(data_type)
        if status:
            where.append("status=?")
            params.append(status)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_raw_files WHERE {' AND '.join(where)} "
                "ORDER BY start_time DESC, created_at DESC LIMIT ? OFFSET ?",
                (*params, max(1, min(int(limit), 1000)), max(0, int(offset))),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def list_raw_files_for_query(
        self,
        *,
        data_type: str,
        start_time: str,
        end_time: str,
        run_id: str = "",
        train_id: str = "",
        device_uuid: str = "",
        mr_role: str | Iterable[str] = "",
        limit: int = 256,
        newest_first: bool = False,
    ) -> list[dict[str, Any]]:
        where = ["site_id=?", "data_type=?"]
        params: list[Any] = [self.site_id, data_type]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if train_id:
            where.append("train_id=?")
            params.append(train_id)
        if device_uuid:
            where.append("device_uuid=?")
            params.append(device_uuid)
        role_values = _filter_values(mr_role)
        if role_values:
            placeholders = ", ".join("?" for _ in role_values)
            where.append(f"UPPER(COALESCE(mr_role, '')) IN ({placeholders})")
            params.extend(value.upper() for value in role_values)
        if start_time:
            where.append(
                "(end_time='' OR julianday(end_time) IS NULL "
                "OR julianday(end_time)>=julianday(?))"
            )
            params.append(start_time)
        if end_time:
            where.append(
                "(start_time='' OR julianday(start_time) IS NULL "
                "OR julianday(start_time)<=julianday(?))"
            )
            params.append(end_time)
        with self._read_connection() as conn:
            order = (
                "COALESCE(NULLIF(end_time, ''), start_time) DESC, "
                "start_time DESC, created_at DESC"
                if newest_first
                else "start_time, created_at"
            )
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_raw_files WHERE {' AND '.join(where)} "
                f"ORDER BY {order} LIMIT ?",
                (*params, max(1, min(int(limit), 1000))),
            ).fetchall()
        result = []
        for row in rows:
            decoded = _decode_row(row)
            if _raw_file_overlaps(
                decoded, start_time=start_time, end_time=end_time
            ):
                result.append(decoded)
        return result

    def list_raw_files_for_run(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ground_unattended_raw_files
                WHERE site_id=? AND run_id=?
                ORDER BY start_time, created_at
                """,
                (self.site_id, run_id),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def registered_run_raw_paths_under(
        self, run_id: str, relative_directory: str, *, foreign: bool,
    ) -> set[tuple[str, str]]:
        # The date directory is shared only by the old STANDARD lifecycle.
        # Use a literal path prefix, not LIKE patterns supplied by a run.
        prefix = relative_directory.rstrip("/") + "/"
        if prefix == "/":
            raise ValueError("raw directory scope is required")
        relation = "<>" if foreign else "="
        with self._read_connection() as conn:
            rows = conn.execute(
                "SELECT run_id, relative_path, gzip_path FROM ground_unattended_raw_files "
                f"WHERE site_id=? AND run_id{relation}? AND "
                "(substr(relative_path,1,length(?))=? OR substr(gzip_path,1,length(?))=?)",
                (self.site_id, run_id, prefix, prefix, prefix, prefix),
            ).fetchall()
        return {
            (str(row["run_id"]), str(path)) for row in rows for path in (row["relative_path"], row["gzip_path"])
            if str(path or "").startswith(prefix)
        }

    def raw_registration_states_for_run(self, run_id: str) -> dict[str, tuple[str, str, str]]:
        """Read-only registration index used by exceptional Raw writer recovery."""
        with self._read_connection() as conn:
            rows = conn.execute(
                "SELECT file_id, relative_path, data_type, status "
                "FROM ground_unattended_raw_files WHERE site_id=? AND run_id=?",
                (self.site_id, run_id),
            ).fetchall()
        return {
            str(row["file_id"]): (
                str(row["relative_path"] or ""),
                str(row["data_type"] or ""),
                str(row["status"] or ""),
            )
            for row in rows
        }

    def get_ping_summary(
        self,
        run_id: str,
        *,
        bucket_kind: str,
        bucket_start: str,
        target_ip: str,
        ap_identity: str = "",
    ) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_ping_summaries "
                "WHERE site_id=? AND run_id=? AND bucket_kind=? AND bucket_start=? "
                "AND target_ip=? AND ap_identity=?",
                (
                    self.site_id,
                    run_id,
                    bucket_kind,
                    bucket_start,
                    target_ip,
                    ap_identity,
                ),
            ).fetchone()
        return _decode_row(row) if row else None

    def get_raw_file(self, file_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_raw_files "
                "WHERE site_id=? AND file_id=?",
                (self.site_id, file_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def get_raw_files_by_ids(self, file_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        ids = tuple(file_ids)
        if not ids:
            return {}
        placeholders = ", ".join("?" for _ in ids)
        with self._read_connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_raw_files WHERE site_id=? AND file_id IN ({placeholders})",
                (self.site_id, *ids),
            ).fetchall()
        return {str(row["file_id"]): _decode_row(row) for row in rows}

    def count_raw_files(self, *, data_type: str = "", status: str = "") -> int:
        where = ["site_id=?"]
        params: list[Any] = [self.site_id]
        if data_type:
            where.append("data_type=?")
            params.append(data_type)
        if status:
            where.append("status=?")
            params.append(status)
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) FROM ground_unattended_raw_files WHERE {' AND '.join(where)}",
                params,
            ).fetchone()
        return int(row[0] if row else 0)

    def list_open_raw_files(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ground_unattended_raw_files
                WHERE site_id=? AND run_id=? AND status='OPEN'
                ORDER BY start_time, created_at
                """,
                (self.site_id, run_id),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def count_unarchived_raw_files(self, run_id: str) -> int:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM ground_unattended_raw_files
                WHERE site_id=? AND run_id=? AND archive_status!='ARCHIVED'
                """,
                (self.site_id, run_id),
            ).fetchone()
        return int(row[0] if row else 0)

    def mark_raw_files_archived(self, run_id: str, compressed_path: str) -> int:
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE ground_unattended_raw_files SET archive_status='ARCHIVED', "
                "compressed_path=?, gzip_path='', updated_at=? WHERE site_id=? AND run_id=? "
                "AND status IN ('CLOSED','RECOVERED','RAW_DELETE_PENDING','RAW_PURGED')",
                (compressed_path, _now(), self.site_id, run_id),
            )
        return int(cursor.rowcount)

    def update_raw_file_after_rewrite(
        self,
        file_id: str,
        *,
        base_revision: int,
        record_count: int,
        size_bytes: int,
        sha256: str,
        start_time: str,
        end_time: str,
    ) -> int:
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE ground_unattended_raw_files SET "
                "record_count=?, size_bytes=?, sha256=?, start_time=?, "
                "end_time=?, revision=revision+1, updated_at=? "
                "WHERE site_id=? AND file_id=? AND revision=?",
                (
                    max(0, int(record_count)),
                    max(0, int(size_bytes)),
                    str(sha256 or ""),
                    str(start_time or ""),
                    str(end_time or ""),
                    _now(),
                    self.site_id,
                    file_id,
                    int(base_revision),
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("RAW_FILE_REVISION_CONFLICT")
        return int(base_revision) + 1

    def save_delete_operation(self, values: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "operation_id",
            "site_id",
            "run_id",
            "mode",
            "filters_json",
            "selected_count",
            "matched_count",
            "affected_file_count",
            "deleted_record_count",
            "deleted_event_count",
            "revision_before_json",
            "revision_after_json",
            "started_at",
            "completed_at",
            "status",
            "failure_code",
            "failure_message",
            "confirmation_source",
            "task_id",
            "updated_at",
        }
        row = {key: value for key, value in values.items() if key in allowed}
        row.setdefault("site_id", self.site_id)
        row.setdefault("started_at", _now())
        row["updated_at"] = _now()
        fields = tuple(row)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"operation_id", "site_id", "started_at"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_delete_operations "
                f"({', '.join(fields)}) VALUES "
                f"({', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(operation_id) DO UPDATE SET {updates}",
                tuple(row[field] for field in fields),
            )
        saved = self.get_delete_operation(str(row["operation_id"]))
        if saved is None:
            raise RuntimeError("Syslog 删除操作审计未保存")
        return saved

    def get_delete_operation(
        self, operation_id: str
    ) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_delete_operations "
                "WHERE site_id=? AND operation_id=?",
                (self.site_id, operation_id),
            ).fetchone()
        return _decode_row(row) if row else None

    def update_delete_operation(
        self, operation_id: str, **values: Any
    ) -> dict[str, Any]:
        current = self.get_delete_operation(operation_id)
        if current is None:
            raise ValueError("Syslog 删除操作不存在")
        merged = {
            **current,
            **values,
            "operation_id": operation_id,
            "site_id": self.site_id,
            "filters_json": json.dumps(
                values.get("filters", current.get("filters", {})),
                ensure_ascii=False,
            ),
            "revision_before_json": json.dumps(
                values.get(
                    "revision_before",
                    current.get("revision_before", {}),
                ),
                ensure_ascii=False,
            ),
            "revision_after_json": json.dumps(
                values.get(
                    "revision_after",
                    current.get("revision_after", {}),
                ),
                ensure_ascii=False,
            ),
        }
        return self.save_delete_operation(merged)

    def syslog_derived_effects(
        self,
        run_id: str,
        record_refs: Iterable[dict[str, Any]],
        *,
        apply: bool,
        include_derived_events: bool,
    ) -> dict[str, int]:
        references = list(record_refs)
        if not references:
            return {"wmesh": 0, "timeline": 0}
        wmesh_count = 0
        timeline_count = 0
        with self._transaction() as conn:
            wmesh_ids, timeline_ids = _find_syslog_derived_ids(
                conn,
                site_id=self.site_id,
                run_id=run_id,
                references=references,
            )
            wmesh_count = len(wmesh_ids)
            timeline_count = len(timeline_ids)
            if not apply:
                return {
                    "wmesh": wmesh_count,
                    "timeline": timeline_count,
                }
            if include_derived_events:
                _delete_ids(
                    conn,
                    "ground_unattended_wmesh_events",
                    wmesh_ids,
                )
                _delete_ids(
                    conn,
                    "ground_unattended_events",
                    timeline_ids,
                )
            else:
                _mark_source_deleted(
                    conn,
                    "ground_unattended_wmesh_events",
                    wmesh_ids,
                )
                _mark_source_deleted(
                    conn,
                    "ground_unattended_events",
                    timeline_ids,
                )
        return {"wmesh": wmesh_count, "timeline": timeline_count}

    def apply_syslog_deletion_metadata(
        self,
        run_id: str,
        *,
        file_updates: Iterable[dict[str, Any]],
        record_refs: Iterable[dict[str, Any]],
        include_derived_events: bool,
    ) -> dict[str, Any]:
        updates = list(file_updates)
        references = list(record_refs)
        revision_after: dict[str, int] = {}
        with self._transaction() as conn:
            for update in updates:
                file_id = str(update.get("file_id") or "")
                base_revision = int(update.get("base_revision") or 0)
                cursor = conn.execute(
                    "UPDATE ground_unattended_raw_files SET "
                    "record_count=?, size_bytes=?, sha256=?, start_time=?, "
                    "end_time=?, revision=revision+1, updated_at=? "
                    "WHERE site_id=? AND run_id=? AND data_type='syslog' "
                    "AND file_id=? AND revision=?",
                    (
                        max(0, int(update.get("record_count") or 0)),
                        max(0, int(update.get("size_bytes") or 0)),
                        str(update.get("sha256") or ""),
                        str(update.get("start_time") or ""),
                        str(update.get("end_time") or ""),
                        _now(),
                        self.site_id,
                        run_id,
                        file_id,
                        base_revision,
                    ),
                )
                if cursor.rowcount != 1:
                    raise ValueError("RAW_FILE_REVISION_CONFLICT")
                revision_after[file_id] = base_revision + 1
            wmesh_ids, timeline_ids = _find_syslog_derived_ids(
                conn,
                site_id=self.site_id,
                run_id=run_id,
                references=references,
            )
            if include_derived_events:
                _delete_ids(
                    conn,
                    "ground_unattended_wmesh_events",
                    wmesh_ids,
                )
                _delete_ids(
                    conn,
                    "ground_unattended_events",
                    timeline_ids,
                )
            else:
                _mark_source_deleted(
                    conn,
                    "ground_unattended_wmesh_events",
                    wmesh_ids,
                )
                _mark_source_deleted(
                    conn,
                    "ground_unattended_events",
                    timeline_ids,
                )
        return {
            "revision_after": revision_after,
            "wmesh": len(wmesh_ids),
            "timeline": len(timeline_ids),
        }

    def insert_wmesh_events(self, rows: Iterable[dict[str, Any]]) -> int:
        values = list(rows)
        if not values:
            return 0
        with self._transaction() as conn:
            return self._insert_wmesh_events(conn, values)

    def commit_wmesh_projection_batch(
        self,
        events: Iterable[dict[str, Any]],
        timeline: Iterable[dict[str, Any]],
        *,
        position_states: Iterable[dict[str, Any]] = (),
        raw_checkpoints: Mapping[str, int] | None = None,
        completed_raw_file_ids: Iterable[str] = (),
        complete_closed_files: bool = False,
    ) -> int:
        """Atomically persist WMESH projections and their raw scan checkpoints."""

        event_values = list(events)
        timeline_values = list(timeline)
        position_values = list(position_states)
        checkpoints = {
            str(file_id): max(0, int(line_number))
            for file_id, line_number in dict(raw_checkpoints or {}).items()
            if str(file_id)
        }
        completed = {str(file_id) for file_id in completed_raw_file_ids if str(file_id)}
        if not event_values and not timeline_values and not position_values and not checkpoints:
            return 0
        with self._transaction() as conn:
            inserted = self._insert_wmesh_events(conn, event_values)
            self._insert_timeline_events(conn, timeline_values)
            self._upsert_syslog_position_states(conn, position_values)
            now = _now()
            for file_id, line_number in checkpoints.items():
                row = conn.execute(
                    "SELECT status, record_count, parse_status FROM ground_unattended_raw_files "
                    "WHERE site_id=? AND file_id=?",
                    (self.site_id, file_id),
                ).fetchone()
                if row is None:
                    raise ValueError("ground unattended raw file not found")
                is_complete = file_id in completed or (
                    complete_closed_files
                    and
                    str(row["status"] or "").upper() != "OPEN"
                    and line_number >= max(0, int(row["record_count"] or 0))
                )
                parse_status = (
                    "PARSED"
                    if is_complete
                    else f"STREAMING@{line_number}"
                    if str(row["status"] or "").upper() == "OPEN"
                    else f"PENDING_RECOVERY@{line_number}"
                )
                if str(row["parse_status"] or "") != parse_status:
                    conn.execute(
                        "UPDATE ground_unattended_raw_files "
                        "SET parse_status=?, updated_at=? WHERE site_id=? AND file_id=?",
                        (parse_status, now, self.site_id, file_id),
                    )
                elif self._observe_transactions:
                    with self._transaction_metrics_lock:
                        self._transaction_metrics["no_op_update_count"] += 1
        return inserted

    def _upsert_syslog_position_states(
        self,
        conn: sqlite3.Connection,
        values: list[dict[str, Any]],
    ) -> None:
        if not values:
            return
        fields = (
            "site_id",
            "device_uuid",
            "run_id",
            "train_id",
            "mr_role",
            "current_ap_id",
            "current_ap_name",
            "current_ap_mac",
            "previous_ap_id",
            "previous_ap_name",
            "previous_ap_mac",
            "station",
            "section",
            "rssi",
            "position_status",
            "position_quality",
            "position_source",
            "last_event_type",
            "last_event_time",
            "last_event_time_source",
            "last_event_time_precision",
            "last_receive_time",
            "last_raw_persist_time",
            "last_parse_complete_time",
            "last_switch_time",
            "last_position_commit_time",
            "last_position_latency_ms",
            "last_position_dedup_key",
            "recent_position_dedup_keys_json",
            "last_position_sequence",
            "last_observed_identity_status",
            "last_observed_ap_name",
            "last_observed_ap_mac",
            "position_event_count",
            "duplicate_event_count",
            "out_of_order_event_count",
            "updated_at",
        )
        rows: list[tuple[Any, ...]] = []
        now = _now()
        for source in values:
            row = dict(source)
            device_uuid = str(row.get("device_uuid") or "").strip()
            if not device_uuid:
                continue
            row.setdefault("site_id", self.site_id)
            row.setdefault("updated_at", now)
            values: list[Any] = []
            for field in fields:
                if field == "recent_position_dedup_keys_json":
                    history = row.get("recent_position_dedup_keys", [])
                    values.append(
                        history
                        if isinstance(history, str)
                        else json.dumps(history if isinstance(history, list) else [], ensure_ascii=False)
                    )
                else:
                    values.append(
                        row.get(
                            field,
                            self.site_id
                            if field == "site_id"
                            else now
                            if field == "updated_at"
                            else "",
                        )
                    )
            rows.append(tuple(values))
        if not rows:
            return
        update_fields = ", ".join(
            f"{field}=excluded.{field}" for field in fields if field not in {"site_id", "device_uuid"}
        )
        conn.executemany(
            f"""
            INSERT INTO ground_unattended_syslog_position_states
                ({', '.join(fields)})
            VALUES ({', '.join('?' for _ in fields)})
            ON CONFLICT(site_id, device_uuid) DO UPDATE SET {update_fields}
            """,
            rows,
        )

    def _insert_wmesh_events(
        self,
        conn: sqlite3.Connection,
        values: list[dict[str, Any]],
    ) -> int:
        if not values:
            return 0
        fields = (
            "site_id",
            "run_id",
            "device_uuid",
            "device_id",
            "train_id",
            "mr_role",
            "event_type",
            "device_time",
            "receive_time",
            "source_ip",
            "hostname",
            "peer_name",
            "peer_mac",
            "previous_peer_name",
            "previous_peer_mac",
            "station",
            "section",
            "data_quality",
            "receive_delay_ms",
            "clock_offset_ms",
            "raw_file_id",
            "raw_line_number",
            "event_family",
            "event_time",
            "event_time_source",
            "dedup_key",
            "duplicate_count",
            "interface_name",
            "interface_type",
            "physical_state",
            "cfg_event_index",
            "cfg_command_source",
            "cfg_source",
            "cfg_destination",
            "expected_internal_change",
            "details_json",
            "created_at",
        )
        now = _now()
        inserted = 0
        for row in values:
            raw_file_id = str(row.get("raw_file_id") or "")
            raw_line_number = row.get("raw_line_number")
            existing = None
            duplicate_by_dedup_key = False
            if raw_file_id and raw_line_number not in {None, ""}:
                existing = conn.execute(
                    "SELECT id FROM ground_unattended_wmesh_events "
                    "WHERE site_id=? AND raw_file_id=? AND raw_line_number=? "
                    "LIMIT 1",
                    (self.site_id, raw_file_id, int(raw_line_number)),
                ).fetchone()
            if existing is None and row.get("dedup_key"):
                existing = conn.execute(
                    "SELECT id FROM ground_unattended_wmesh_events "
                    "WHERE site_id=? AND dedup_key=? AND dedup_key <> '' LIMIT 1",
                    (self.site_id, str(row["dedup_key"])),
                ).fetchone()
                duplicate_by_dedup_key = existing is not None
            if existing is not None:
                if duplicate_by_dedup_key:
                    conn.execute(
                        "UPDATE ground_unattended_wmesh_events "
                        "SET duplicate_count=duplicate_count+1 WHERE id=?",
                        (int(existing["id"]),),
                    )
                continue
            conn.execute(
                f"INSERT INTO ground_unattended_wmesh_events ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)})",
                tuple(
                    json.dumps(row.get("details") or {}, ensure_ascii=False)
                    if field == "details_json"
                    else int(bool(row.get(field)))
                    if field == "expected_internal_change"
                    else int(row.get(field) or 0)
                    if field == "duplicate_count"
                    else row.get(
                        field,
                        self.site_id
                        if field == "site_id"
                        else now
                        if field == "created_at"
                        else "",
                    )
                    for field in fields
                ),
            )
            inserted += 1
        return inserted

    def record_control_syslog_event(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        """Persist one deduplicated IFNET/CFGMAN event.

        Raw NDJSON is written before this call. A duplicate therefore increments
        only the structured projection counter and never removes source evidence.
        """

        row = dict(values)
        dedup_key = str(row.get("dedup_key") or "")
        if not dedup_key:
            raise ValueError("structured Syslog event requires dedup_key")
        now = _now()
        fields = (
            "site_id",
            "run_id",
            "device_uuid",
            "device_id",
            "train_id",
            "mr_role",
            "event_type",
            "device_time",
            "receive_time",
            "source_ip",
            "hostname",
            "peer_name",
            "peer_mac",
            "previous_peer_name",
            "previous_peer_mac",
            "station",
            "section",
            "data_quality",
            "receive_delay_ms",
            "clock_offset_ms",
            "raw_file_id",
            "raw_line_number",
            "event_family",
            "event_time",
            "event_time_source",
            "dedup_key",
            "duplicate_count",
            "interface_name",
            "interface_type",
            "physical_state",
            "cfg_event_index",
            "cfg_command_source",
            "cfg_source",
            "cfg_destination",
            "expected_internal_change",
            "details_json",
            "created_at",
        )
        row.setdefault("site_id", self.site_id)
        row.setdefault("created_at", now)
        row.setdefault("duplicate_count", 0)
        row["expected_internal_change"] = int(
            bool(row.get("expected_internal_change"))
        )
        row["details_json"] = json.dumps(
            row.pop("details", row.get("details_json") or {}),
            ensure_ascii=False,
        )
        with self._transaction() as conn:
            existing = conn.execute(
                """
                SELECT * FROM ground_unattended_wmesh_events
                WHERE site_id=? AND dedup_key=? AND dedup_key <> ''
                """,
                (self.site_id, dedup_key),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    """
                    UPDATE ground_unattended_wmesh_events
                    SET duplicate_count=duplicate_count+1
                    WHERE id=?
                    """,
                    (int(existing["id"]),),
                )
                saved = conn.execute(
                    "SELECT * FROM ground_unattended_wmesh_events WHERE id=?",
                    (int(existing["id"]),),
                ).fetchone()
                if saved is None:
                    raise RuntimeError("structured Syslog event disappeared")
                return _decode_row(saved), False
            cursor = conn.execute(
                f"INSERT INTO ground_unattended_wmesh_events ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)})",
                tuple(row.get(field, "") for field in fields),
            )
            saved = conn.execute(
                "SELECT * FROM ground_unattended_wmesh_events WHERE id=?",
                (int(cursor.lastrowid),),
            ).fetchone()
        if saved is None:
            raise RuntimeError("structured Syslog event was not saved")
        return _decode_row(saved), True

    def get_structured_syslog_event(self, event_id: int) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_wmesh_events WHERE site_id=? AND id=?",
                (self.site_id, int(event_id)),
            ).fetchone()
        return _decode_row(row) if row else None

    def find_control_events(
        self,
        *,
        device_uuid: str,
        event_family: str,
        event_time: str,
        window_seconds: float,
        interface_name: str = "",
        exclude_event_id: int | None = None,
    ) -> list[dict[str, Any]]:
        where = [
            "site_id=?",
            "device_uuid=?",
            "event_family=?",
            "event_time<>''",
            "ABS((julianday(event_time)-julianday(?))*86400.0)<=?",
        ]
        params: list[Any] = [
            self.site_id,
            device_uuid,
            event_family,
            event_time,
            max(0.0, float(window_seconds)),
        ]
        if interface_name:
            where.append("interface_name=?")
            params.append(interface_name)
        if exclude_event_id is not None:
            where.append("id<>?")
            params.append(int(exclude_event_id))
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM ground_unattended_wmesh_events
                WHERE {' AND '.join(where)}
                ORDER BY ABS((julianday(event_time)-julianday(?))*86400.0), id
                """,
                (*params, event_time),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def list_control_events(
        self, *, device_uuid: str = "", run_id: str = ""
    ) -> list[dict[str, Any]]:
        where = ["site_id=?", "event_family IN ('IFNET','CFGMAN')"]
        params: list[Any] = [self.site_id]
        if device_uuid:
            where.append("device_uuid=?")
            params.append(device_uuid)
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM ground_unattended_wmesh_events
                WHERE {' AND '.join(where)}
                ORDER BY event_time, receive_time, id
                """,
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def insert_radio_correlation(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        row = dict(values)
        row.setdefault("site_id", self.site_id)
        row.setdefault("created_at", _now())
        fields = (
            "correlation_id",
            "site_id",
            "run_id",
            "device_uuid",
            "train_id",
            "mr_role",
            "interface_name",
            "cfg_event_id",
            "ifnet_event_id",
            "delta_ms",
            "confidence",
            "created_at",
        )
        with self._transaction() as conn:
            cursor = conn.execute(
                f"""
                INSERT INTO ground_unattended_radio_correlations
                    ({', '.join(fields)})
                VALUES ({', '.join('?' for _ in fields)})
                ON CONFLICT(site_id, cfg_event_id, ifnet_event_id) DO NOTHING
                """,
                tuple(row.get(field, "") for field in fields),
            )
            saved = conn.execute(
                """
                SELECT * FROM ground_unattended_radio_correlations
                WHERE site_id=? AND cfg_event_id=? AND ifnet_event_id=?
                """,
                (
                    self.site_id,
                    int(row["cfg_event_id"]),
                    int(row["ifnet_event_id"]),
                ),
            ).fetchone()
        if saved is None:
            raise RuntimeError("radio correlation was not saved")
        return _decode_row(saved), bool(cursor.rowcount)

    def list_radio_correlations(
        self, *, event_ids: Iterable[int]
    ) -> list[dict[str, Any]]:
        values = tuple(sorted({int(value) for value in event_ids}))
        if not values:
            return []
        placeholders = ", ".join("?" for _ in values)
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM ground_unattended_radio_correlations
                WHERE site_id=?
                  AND (cfg_event_id IN ({placeholders})
                       OR ifnet_event_id IN ({placeholders}))
                ORDER BY created_at, correlation_id
                """,
                (self.site_id, *values, *values),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def structured_syslog_events_by_raw_files(
        self, raw_file_ids: Iterable[str]
    ) -> list[dict[str, Any]]:
        values = tuple(sorted({str(value) for value in raw_file_ids if str(value)}))
        if not values:
            return []
        placeholders = ", ".join("?" for _ in values)
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM ground_unattended_wmesh_events
                WHERE site_id=? AND raw_file_id IN ({placeholders})
                """,
                (self.site_id, *values),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def control_event_raw_positions(
        self,
        *,
        correlation_status: str | Iterable[str] = "",
        correlation_confidence: str | Iterable[str] = "",
    ) -> set[tuple[str, int]]:
        statuses = _filter_values(correlation_status)
        confidences = _filter_values(correlation_confidence)
        if len(statuses) > 1 or len(confidences) > 1:
            status_values = statuses or ("",)
            confidence_values = confidences or ("",)
            positions: set[tuple[str, int]] = set()
            for selected_status in status_values:
                for selected_confidence in confidence_values:
                    positions.update(
                        self.control_event_raw_positions(
                            correlation_status=selected_status,
                            correlation_confidence=selected_confidence,
                        )
                    )
            return positions
        status = str(next(iter(statuses), "")).strip().upper()
        confidence = str(next(iter(confidences), "")).strip().upper()
        if status not in {"", "CORRELATED", "UNCORRELATED"}:
            return set()
        if confidence not in {"", "HIGH", "MEDIUM"}:
            return set()
        if status == "UNCORRELATED" and confidence:
            return set()
        where = [
            "event.site_id=?",
            "event.event_family IN ('IFNET','CFGMAN')",
            "event.raw_file_id<>''",
            "event.raw_line_number IS NOT NULL",
        ]
        params: list[Any] = [self.site_id]
        correlation_exists = """
            EXISTS (
                SELECT 1
                FROM ground_unattended_radio_correlations AS correlation
                WHERE correlation.site_id=event.site_id
                  AND (
                    correlation.cfg_event_id=event.id
                    OR correlation.ifnet_event_id=event.id
                  )
        """
        if confidence:
            correlation_exists += " AND correlation.confidence=?)"
            params.append(confidence)
            where.append(correlation_exists)
        elif status == "CORRELATED":
            where.append(correlation_exists + ")")
        elif status == "UNCORRELATED":
            where.append("NOT " + correlation_exists + ")")
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT event.raw_file_id, event.raw_line_number
                FROM ground_unattended_wmesh_events AS event
                WHERE {' AND '.join(where)}
                """,
                params,
            ).fetchall()
        return {
            (str(row["raw_file_id"]), int(row["raw_line_number"]))
            for row in rows
        }

    def get_radio_interface_state(
        self, device_uuid: str, interface_name: str
    ) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM ground_unattended_radio_interface_states
                WHERE site_id=? AND device_uuid=? AND interface_name=?
                """,
                (self.site_id, device_uuid, interface_name),
            ).fetchone()
        return _decode_row(row) if row else None

    def upsert_radio_interface_state(self, values: dict[str, Any]) -> dict[str, Any]:
        row = dict(values)
        row.setdefault("site_id", self.site_id)
        row["updated_at"] = _now()
        for field in (
            "transition_times_json",
            "snmp_transition_times_json",
            "snmp_transition_event_ids_json",
        ):
            source = field.removesuffix("_json")
            if source in row and field not in row:
                row[field] = json.dumps(row.pop(source), ensure_ascii=False)
            elif isinstance(row.get(field), (list, dict)):
                row[field] = json.dumps(row[field], ensure_ascii=False)
        fields = tuple(row)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"site_id", "device_uuid", "interface_name"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"""
                INSERT INTO ground_unattended_radio_interface_states
                    ({', '.join(fields)})
                VALUES ({', '.join('?' for _ in fields)})
                ON CONFLICT(site_id, device_uuid, interface_name)
                DO UPDATE SET {updates}
                """,
                tuple(row.values()),
            )
        saved = self.get_radio_interface_state(
            str(row["device_uuid"]), str(row["interface_name"])
        )
        if saved is None:
            raise RuntimeError("radio interface projection was not saved")
        return saved

    def list_radio_interface_states(
        self, *, device_uuid: str = ""
    ) -> list[dict[str, Any]]:
        where = ["site_id=?"]
        params: list[Any] = [self.site_id]
        if device_uuid:
            where.append("device_uuid=?")
            params.append(device_uuid)
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM ground_unattended_radio_interface_states
                WHERE {' AND '.join(where)}
                ORDER BY device_uuid, interface_name
                """,
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def get_mr_runtime_state(self, device_uuid: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM ground_unattended_mr_runtime_states
                WHERE site_id=? AND device_uuid=?
                """,
                (self.site_id, device_uuid),
            ).fetchone()
        return _decode_row(row) if row else None

    def upsert_mr_runtime_state(self, values: dict[str, Any]) -> dict[str, Any]:
        row = dict(values)
        row.setdefault("site_id", self.site_id)
        row["updated_at"] = _now()
        fields = tuple(row)
        updates = ", ".join(
            f"{field}=excluded.{field}"
            for field in fields
            if field not in {"site_id", "device_uuid"}
        )
        with self._transaction() as conn:
            conn.execute(
                f"""
                INSERT INTO ground_unattended_mr_runtime_states
                    ({', '.join(fields)})
                VALUES ({', '.join('?' for _ in fields)})
                ON CONFLICT(site_id, device_uuid)
                DO UPDATE SET {updates}
                """,
                tuple(row.values()),
            )
        saved = self.get_mr_runtime_state(str(row["device_uuid"]))
        if saved is None:
            raise RuntimeError("MR runtime projection was not saved")
        return saved

    def list_mr_runtime_states(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ground_unattended_mr_runtime_states
                WHERE site_id=? ORDER BY train_id, mr_role, device_uuid
                """,
                (self.site_id,),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def clear_radio_projections(self, *, device_uuid: str = "") -> None:
        with self._transaction() as conn:
            if device_uuid:
                conn.execute(
                    """
                    DELETE FROM ground_unattended_radio_correlations
                    WHERE site_id=? AND device_uuid=?
                    """,
                    (self.site_id, device_uuid),
                )
                conn.execute(
                    """
                    DELETE FROM ground_unattended_radio_interface_states
                    WHERE site_id=? AND device_uuid=?
                    """,
                    (self.site_id, device_uuid),
                )
                conn.execute(
                    """
                    DELETE FROM ground_unattended_mr_runtime_states
                    WHERE site_id=? AND device_uuid=?
                    """,
                    (self.site_id, device_uuid),
                )
            else:
                for table in (
                    "ground_unattended_radio_correlations",
                    "ground_unattended_radio_interface_states",
                    "ground_unattended_mr_runtime_states",
                ):
                    conn.execute(
                        f"DELETE FROM {table} WHERE site_id=?", (self.site_id,)
                    )

    def mark_expected_config_change(
        self,
        *,
        device_uuid: str,
        operation_id: str,
        expected_started_at: str = "",
        expected_until: str,
    ) -> None:
        started_at = expected_started_at or _now()
        with self._transaction() as conn:
            conn.execute(
                """
                UPDATE ground_unattended_boot_sessions
                SET expected_change_operation_id=?,
                    expected_change_started_at=?,
                    expected_change_until=?,
                    updated_at=?
                WHERE boot_session_id=(
                    SELECT boot_session_id
                    FROM ground_unattended_boot_sessions
                    WHERE site_id=? AND device_uuid=?
                    ORDER BY last_checked_at DESC LIMIT 1
                )
                """,
                (
                    operation_id,
                    started_at,
                    expected_until,
                    started_at,
                    self.site_id,
                    device_uuid,
                ),
            )

    def expected_config_change_at(
        self, *, device_uuid: str, event_time: str
    ) -> bool:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT expected_change_started_at, expected_change_until
                FROM ground_unattended_boot_sessions
                WHERE site_id=? AND device_uuid=?
                ORDER BY last_checked_at DESC LIMIT 1
                """,
                (self.site_id, device_uuid),
            ).fetchone()
        if row is None or not str(row["expected_change_until"] or ""):
            return False
        event = _parse_datetime(event_time)
        expected_started_at = _parse_datetime(
            str(row["expected_change_started_at"] or "")
        )
        expected_until = _parse_datetime(str(row["expected_change_until"]))
        return bool(
            event
            and expected_started_at
            and expected_until
            and expected_started_at <= event <= expected_until
        )

    def list_wmesh_events(
        self,
        *,
        run_id: str = "",
        train_id: str = "",
        mr_id: str = "",
        mr_role: str = "",
        source_ip: str = "",
        event_type: str = "",
        start_time: str = "",
        end_time: str = "",
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where = [
            "site_id=?",
            "(event_family='WMESH' OR (event_family='' AND event_type LIKE 'MESH_%'))",
        ]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if train_id:
            where.append("train_id=?")
            params.append(train_id)
        if mr_id:
            where.append("device_uuid=?")
            params.append(mr_id)
        if mr_role:
            where.append("UPPER(mr_role)=UPPER(?)")
            params.append(mr_role)
        if source_ip:
            where.append("source_ip=?")
            params.append(source_ip)
        if event_type:
            where.append("event_type=?")
            params.append(event_type)
        if start_time:
            where.append("receive_time>=?")
            params.append(start_time)
        if end_time:
            where.append("receive_time<=?")
            params.append(end_time)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_wmesh_events WHERE {' AND '.join(where)} "
                "ORDER BY receive_time DESC LIMIT ? OFFSET ?",
                (*params, max(1, min(int(limit), 20_000)), max(0, int(offset))),
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def list_wmesh_events_for_identity(
        self,
        *,
        run_id: str = "",
        train_id: str = "",
        mr_id: str = "",
        mr_role: str = "",
        source_ip: str = "",
        start_time: str = "",
        end_time: str = "",
    ) -> list[dict[str, Any]]:
        """Read every matching identity form in one SQLite snapshot.

        Older WMESH rows may lack ``device_uuid`` while retaining source IP or
        train/role evidence.  The disjunction preserves those rows and the
        single SELECT avoids cross-connection OFFSET drift during live writes.
        """

        where = [
            "site_id=?",
            "(event_family='WMESH' OR (event_family='' AND event_type LIKE 'MESH_%'))",
        ]
        params: list[Any] = [self.site_id]
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        identity_where: list[str] = []
        if mr_id:
            identity_where.append("device_uuid=?")
            params.append(mr_id)
        if source_ip:
            identity_where.append("source_ip=?")
            params.append(source_ip)
        if train_id and mr_role:
            identity_where.append("(train_id=? AND UPPER(mr_role)=UPPER(?))")
            params.extend((train_id, mr_role))
        if identity_where:
            where.append(f"({' OR '.join(identity_where)})")
        if start_time:
            where.append("receive_time>=?")
            params.append(start_time)
        if end_time:
            where.append("receive_time<=?")
            params.append(end_time)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_wmesh_events WHERE {' AND '.join(where)} "
                "ORDER BY receive_time DESC, id DESC",
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def latest_wmesh_event(self, device_uuid: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_wmesh_events "
                "WHERE site_id=? AND device_uuid=? "
                "AND (event_family='WMESH' "
                "OR (event_family='' AND event_type LIKE 'MESH_%')) "
                "ORDER BY receive_time DESC LIMIT 1",
                (self.site_id, device_uuid),
            ).fetchone()
        return _decode_row(row) if row else None

    def list_syslog_position_states(
        self,
        device_uuids: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        targets = sorted({str(value).strip() for value in device_uuids if str(value).strip()})
        where = ["site_id=?"]
        params: list[Any] = [self.site_id]
        if targets:
            placeholders = ",".join("?" for _ in targets)
            where.append(f"device_uuid IN ({placeholders})")
            params.extend(targets)
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ground_unattended_syslog_position_states "
                f"WHERE {' AND '.join(where)} ORDER BY train_id, mr_role, device_uuid",
                params,
            ).fetchall()
        return [_decode_row(row) for row in rows]

    def get_syslog_position_state(self, device_uuid: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_syslog_position_states "
                "WHERE site_id=? AND device_uuid=?",
                (self.site_id, str(device_uuid)),
            ).fetchone()
        return _decode_row(row) if row else None

    def latest_boot_session(self, device_uuid: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_boot_sessions WHERE site_id=? AND device_uuid=? "
                "ORDER BY last_checked_at DESC LIMIT 1",
                (self.site_id, device_uuid),
            ).fetchone()
        return _decode_row(row) if row else None

    def upsert_boot_session(self, values: dict[str, Any]) -> None:
        fields = (
            "boot_session_id",
            "site_id",
            "device_uuid",
            "device_id",
            "train_id",
            "mr_role",
            "first_detected_at",
            "last_checked_at",
            "estimated_boot_time",
            "first_uptime_seconds",
            "last_uptime_seconds",
            "device_clock_before",
            "device_clock_after",
            "boot_time_uncertainty_seconds",
            "reboot_reason",
            "timezone_name",
            "utc_offset_seconds",
            "time_quality",
            "clock_jump_seconds",
            "version_evidence_path",
            "config_status",
            "config_checked_at",
            "config_applied_at",
            "first_syslog_received_at",
            "last_syslog_received_at",
            "config_fingerprint",
            "info_center_metrics_json",
            "expected_change_operation_id",
            "expected_change_started_at",
            "expected_change_until",
            "created_at",
            "updated_at",
        )
        now = _now()
        row = dict(values)
        row.setdefault("site_id", self.site_id)
        row.setdefault("created_at", now)
        row["updated_at"] = now
        if "info_center_metrics" in row and "info_center_metrics_json" not in row:
            row["info_center_metrics_json"] = json.dumps(
                row.pop("info_center_metrics") or {}, ensure_ascii=False
            )
        elif isinstance(row.get("info_center_metrics_json"), (dict, list)):
            row["info_center_metrics_json"] = json.dumps(
                row["info_center_metrics_json"], ensure_ascii=False
            )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_boot_sessions ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)}) "
                "ON CONFLICT(boot_session_id) DO UPDATE SET "
                + ", ".join(
                    f"{field}=excluded.{field}"
                    for field in fields
                    if field not in {"boot_session_id", "site_id", "created_at"}
                ),
                tuple(row.get(field, "") for field in fields),
            )

    def save_syslog_config_audit(self, values: dict[str, Any]) -> None:
        fields = (
            "audit_id",
            "site_id",
            "boot_session_id",
            "device_uuid",
            "train_id",
            "mr_role",
            "checked_at",
            "target_ip",
            "target_port",
            "target_transport",
            "status",
            "missing_commands_json",
            "applied_commands_json",
            "evidence_path",
            "evidence_sha256",
            "error_code",
            "error_message",
            "managed_profile_version",
            "managed_by_netconsole",
            "created_by_netconsole",
            "managed_target_ip",
            "managed_target_port",
            "ownership_audit_id",
            "ownership_status",
            "revoked_at",
            "created_at",
        )
        row = dict(values)
        now = _now()
        row.setdefault("site_id", self.site_id)
        row.setdefault("created_at", now)
        row.setdefault("managed_profile_version", 2)
        for field in ("missing_commands_json", "applied_commands_json"):
            if field not in row:
                row[field] = json.dumps(
                    row.get(field.removesuffix("_json"), []), ensure_ascii=False
                )
        with self._transaction() as conn:
            conn.execute(
                f"INSERT INTO ground_unattended_syslog_config_audits ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)})",
                tuple(row.get(field, "") for field in fields),
            )

    def latest_syslog_config_audit(self, device_uuid: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_syslog_config_audits "
                "WHERE site_id=? AND device_uuid=? ORDER BY checked_at DESC LIMIT 1",
                (self.site_id, device_uuid),
            ).fetchone()
        return _decode_row(row) if row else None

    def active_syslog_config_ownership(
        self, device_uuid: str, target_ip: str, target_port: int
    ) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_syslog_config_audits "
                "WHERE site_id=? AND device_uuid=? AND ownership_status='ACTIVE' "
                "AND managed_by_netconsole=1 AND managed_target_ip=? "
                "AND managed_target_port=? AND created_by_netconsole=1 "
                "ORDER BY checked_at DESC, audit_id DESC LIMIT 1",
                (self.site_id, device_uuid, target_ip, int(target_port)),
            ).fetchone()
        return _decode_row(row) if row else None

    def latest_syslog_config_audits(self, device_uuids: Iterable[str]) -> dict[str, dict[str, Any]]:
        targets = sorted({str(value).strip() for value in device_uuids if str(value).strip()})
        if not targets:
            return {}
        result: dict[str, dict[str, Any]] = {}
        with self._connection() as conn:
            for offset in range(0, len(targets), 500):
                batch = targets[offset : offset + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(
                    "SELECT a.* FROM ground_unattended_syslog_config_audits a "
                    "JOIN (SELECT device_uuid, MAX(checked_at) AS checked_at "
                    "FROM ground_unattended_syslog_config_audits WHERE site_id=? "
                    f"AND device_uuid IN ({placeholders}) GROUP BY device_uuid) latest "
                    "ON latest.device_uuid=a.device_uuid AND latest.checked_at=a.checked_at "
                    "WHERE a.site_id=?",
                    (self.site_id, *batch, self.site_id),
                ).fetchall()
                for row in rows:
                    decoded = _decode_row(row)
                    result[str(decoded.get("device_uuid") or "")] = decoded
        return result

    def train_endpoint_snapshot(
        self, device_uuids: Iterable[str], *, run_id: str = ""
    ) -> dict[str, Any]:
        """Read endpoint projections in one short SQLite snapshot.

        The train page used to open five connections per MR endpoint. During
        stop/finalize writes that multiplied a single busy wait into an HTTP
        timeout. Keep this read independent from the Supervisor lifecycle lock
        and project the latest rows in one connection instead.
        """

        targets = sorted({str(value).strip() for value in device_uuids if str(value).strip()})
        if not targets:
            return {
                "boot_by_device": {},
                "wmesh_by_device": {},
                "position_by_device": {},
                "reconciliation_by_device": {},
                "runtime_by_device": {},
                "radio_by_device": {},
                "audit_by_device": {},
            }
        placeholders = ",".join("?" for _ in targets)
        params = (self.site_id, *targets)
        wmesh_run_clause = " AND run_id=?" if run_id else ""
        wmesh_params = (*params, run_id) if run_id else params
        with self._connection() as conn:
            conn.execute("BEGIN")
            boot_rows = conn.execute(
                f"""
                SELECT * FROM (
                    SELECT b.*, ROW_NUMBER() OVER (
                        PARTITION BY device_uuid ORDER BY last_checked_at DESC
                    ) AS _rank
                    FROM ground_unattended_boot_sessions b
                    WHERE site_id=? AND device_uuid IN ({placeholders})
                ) WHERE _rank=1
                """,
                params,
            ).fetchall()
            wmesh_rows = conn.execute(
                f"""
                SELECT * FROM (
                    SELECT e.*, ROW_NUMBER() OVER (
                        PARTITION BY device_uuid ORDER BY receive_time DESC
                    ) AS _rank
                    FROM ground_unattended_wmesh_events e
                    WHERE site_id=? AND device_uuid IN ({placeholders}) AND (
                        event_family='WMESH'
                        OR (event_family='' AND event_type LIKE 'MESH_%')
                    ){wmesh_run_clause}
                ) WHERE _rank=1
                """,
                wmesh_params,
            ).fetchall()
            position_rows = conn.execute(
                "SELECT * FROM ground_unattended_syslog_position_states "
                f"WHERE site_id=? AND device_uuid IN ({placeholders})",
                params,
            ).fetchall()
            reconciliation_rows = conn.execute(
                f"""
                SELECT * FROM (
                    SELECT r.*, ROW_NUMBER() OVER (
                        PARTITION BY mr_id ORDER BY observed_at DESC, id DESC
                    ) AS _rank
                    FROM ground_unattended_position_reconciliations r
                    WHERE site_id=? AND mr_id IN ({placeholders})
                    {"AND run_id=?" if run_id else ""}
                ) WHERE _rank=1
                """,
                (*params, run_id) if run_id else params,
            ).fetchall()
            runtime_rows = conn.execute(
                "SELECT * FROM ground_unattended_mr_runtime_states "
                f"WHERE site_id=? AND device_uuid IN ({placeholders})",
                params,
            ).fetchall()
            radio_rows = conn.execute(
                "SELECT * FROM ground_unattended_radio_interface_states "
                f"WHERE site_id=? AND device_uuid IN ({placeholders}) "
                "ORDER BY device_uuid, interface_name",
                params,
            ).fetchall()
            audit_rows = conn.execute(
                f"""
                SELECT * FROM (
                    SELECT a.*, ROW_NUMBER() OVER (
                        PARTITION BY device_uuid ORDER BY checked_at DESC
                    ) AS _rank
                    FROM ground_unattended_syslog_config_audits a
                    WHERE site_id=? AND device_uuid IN ({placeholders})
                ) WHERE _rank=1
                """,
                params,
            ).fetchall()

        radio_by_device: dict[str, list[dict[str, Any]]] = {}
        for row in radio_rows:
            decoded = _decode_row(row)
            radio_by_device.setdefault(str(decoded.get("device_uuid") or ""), []).append(
                decoded
            )
        return {
            "boot_by_device": {
                str(row["device_uuid"]): _decode_row(row) for row in boot_rows
            },
            "wmesh_by_device": {
                str(row["device_uuid"]): _decode_row(row) for row in wmesh_rows
            },
            "position_by_device": {
                str(row["device_uuid"]): _decode_row(row) for row in position_rows
            },
            "reconciliation_by_device": {
                str(row["mr_id"]): _decode_row(row) for row in reconciliation_rows
            },
            "runtime_by_device": {
                str(row["device_uuid"]): _decode_row(row) for row in runtime_rows
            },
            "radio_by_device": radio_by_device,
            "audit_by_device": {
                str(row["device_uuid"]): _decode_row(row) for row in audit_rows
            },
        }

    def confirm_syslog_identity(
        self,
        *,
        device_uuid: str,
        source_ip: str,
        hostname: str,
        verified_at: str,
    ) -> None:
        with self._inventory_transaction() as conn:
            conn.execute(
                "UPDATE ground_unattended_train_endpoints SET last_syslog_source_ip=?, "
                "syslog_hostname=?, last_syslog_identity_verified_at=?, updated_at=? "
                "WHERE site_id=? AND device_uuid=?",
                (source_ip, hostname, verified_at, _now(), self.site_id, device_uuid),
            )

    def touch_boot_syslog(
        self,
        device_uuid: str,
        received_at: str,
        *,
        source_ip: str = "",
        hostname: str = "",
        identity_verified: bool = False,
    ) -> None:
        if not identity_verified:
            return
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT boot_session_id, first_syslog_received_at, config_status FROM ground_unattended_boot_sessions "
                "WHERE site_id=? AND device_uuid=? ORDER BY last_checked_at DESC LIMIT 1",
                (self.site_id, device_uuid),
            ).fetchone()
            if row is None:
                return
            if str(row["config_status"] or "") not in {"WAITING_FIRST_LOG", "LOG_ACTIVE"}:
                return
            first = str(row["first_syslog_received_at"] or received_at)
            conn.execute(
                "UPDATE ground_unattended_boot_sessions SET first_syslog_received_at=?, "
                "last_syslog_received_at=?, config_status='LOG_ACTIVE', updated_at=? "
                "WHERE boot_session_id=?",
                (first, received_at, _now(), str(row["boot_session_id"])),
            )
        self.confirm_syslog_identity(
            device_uuid=device_uuid,
            source_ip=source_ip,
            hostname=hostname,
            verified_at=received_at,
        )

    def add_health_event(
        self,
        *,
        run_id: str = "",
        component: str,
        severity: str,
        code: str,
        message: str = "",
        details: dict[str, Any] | None = None,
        busy_timeout_ms: int = 10_000,
    ) -> None:
        with self._transaction(busy_timeout_ms=busy_timeout_ms) as conn:
            conn.execute(
                "INSERT INTO ground_unattended_health_events(site_id, run_id, ts, component, "
                "severity, code, message, details_json) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self.site_id,
                    run_id,
                    _now(),
                    component,
                    severity,
                    code,
                    message,
                    json.dumps(details or {}, ensure_ascii=False),
                ),
            )

    def add_events_batch(self, rows: Iterable[dict[str, Any]]) -> int:
        values = list(rows)
        if not values:
            return 0
        with self._transaction() as conn:
            self._insert_timeline_events(conn, values)
        return len(values)

    def _insert_timeline_events(
        self,
        conn: sqlite3.Connection,
        values: list[dict[str, Any]],
    ) -> None:
        if not values:
            return
        conn.executemany(
            """
            INSERT OR IGNORE INTO ground_unattended_events(
                site_id, run_id, ts, event_type, severity, train_id, mr_id,
                title, message, details_json, dedup_key
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    self.site_id,
                    str(row.get("run_id") or ""),
                    str(row.get("ts") or _now()),
                    str(row.get("event_type") or "event"),
                    str(row.get("severity") or "info"),
                    str(row.get("train_id") or ""),
                    str(row.get("mr_id") or ""),
                    str(row.get("title") or ""),
                    str(row.get("message") or ""),
                    json.dumps(row.get("details") or {}, ensure_ascii=False),
                    str(row.get("dedup_key") or ""),
                )
                for row in values
            ],
        )

    def latest_health_event(self) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_health_events WHERE site_id=? "
                "ORDER BY ts DESC LIMIT 1",
                (self.site_id,),
            ).fetchone()
        return _decode_row(row) if row else None

    def purge_run_details(self, run_id: str) -> None:
        with self._transaction() as conn:
            for table in (
                "ground_unattended_ac_snapshots",
                "ground_unattended_ac_deltas",
                "ground_unattended_position_reconciliations",
                "ground_unattended_ping_segments",
                "ground_unattended_deep_operations",
                "ground_unattended_events",
            ):
                conn.execute(
                    f"DELETE FROM {table} WHERE site_id=? AND run_id=?",
                    (self.site_id, run_id),
                )
            conn.execute(
                "DELETE FROM ground_unattended_ping_summaries "
                "WHERE site_id=? AND run_id=? AND bucket_kind!='daily'",
                (self.site_id, run_id),
            )

    def delete_summaries_before(self, cutoff: str) -> int:
        with self._transaction() as conn:
            cursor = conn.execute(
                """
                DELETE FROM ground_unattended_ping_summaries
                WHERE site_id=? AND run_id IN (
                    SELECT run_id FROM ground_unattended_runs WHERE site_id=? AND run_date < ?
                )
                """,
                (self.site_id, self.site_id, cutoff),
            )
            old_runs = [
                str(row[0])
                for row in conn.execute(
                    "SELECT run_id FROM ground_unattended_runs WHERE site_id=? AND run_date < ?",
                    (self.site_id, cutoff),
                ).fetchall()
            ]
            for run_id in old_runs:
                conn.execute(
                    "DELETE FROM ground_unattended_train_runs WHERE site_id=? AND run_id=?",
                    (self.site_id, run_id),
                )
                conn.execute(
                    "DELETE FROM ground_unattended_daily_queues WHERE site_id=? AND run_id=?",
                    (self.site_id, run_id),
                )
                conn.execute(
                    "DELETE FROM ground_unattended_runs WHERE site_id=? AND run_id=? "
                    "AND NOT EXISTS(SELECT 1 FROM ground_unattended_archives WHERE site_id=? AND run_id=?)",
                    (self.site_id, run_id, self.site_id, run_id),
                )
            return int(cursor.rowcount)

    def delete_terminal_quick_ping_summary(self, run_id: str, *, ended_at: str, cutoff: str) -> bool:
        """Expire one exact terminal summary; retain its problem/lifecycle events."""
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT 1 FROM ground_unattended_quick_ping_runs WHERE site_id=? AND run_id=? "
                "AND ended_at=? AND state IN ('COMPLETED','FAILED','CANCELLED','TIME_LIMIT','INTERRUPTED') "
                "AND julianday(ended_at)<julianday(?)",
                (self.site_id, run_id, ended_at, cutoff),
            ).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM ground_unattended_quick_ping_target_runtime WHERE site_id=? AND run_id=?", (self.site_id, run_id))
            conn.execute("DELETE FROM ground_unattended_quick_ping_stats WHERE site_id=? AND run_id=?", (self.site_id, run_id))
            conn.execute("DELETE FROM ground_unattended_quick_ping_runs WHERE site_id=? AND run_id=?", (self.site_id, run_id))
            return True

    def quick_ping_reservations(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            if self.read_only and conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='ground_unattended_quick_ping_ip_reservations'"
            ).fetchone() is None:
                # Older read-only Ground databases predate Quick Ping
                # reservations.  Playback has no writer that could create the
                # optional table, so absence means there are no reservations.
                return []
            return [dict(row) for row in conn.execute("SELECT * FROM ground_unattended_quick_ping_ip_reservations").fetchall()]

    def reserve_quick_ping_ips(self, run_id: str, target_ips: list[str], *, owner_pid: int, owner_identity: str, max_active_runs: int) -> dict[str, Any] | None:
        """All-or-nothing IP reservation, serialized across connections/processes."""
        with self._transaction() as conn:
            for ip in target_ips:
                row = conn.execute("SELECT * FROM ground_unattended_quick_ping_ip_reservations WHERE lock_key=?", (f"quick_ping:ip:{ip}",)).fetchone()
                if row is not None:
                    return dict(row)
            count = conn.execute("SELECT COUNT(DISTINCT run_id) FROM ground_unattended_quick_ping_ip_reservations").fetchone()[0]
            if count >= max_active_runs:
                return {"limit": True}
            conn.executemany("INSERT INTO ground_unattended_quick_ping_ip_reservations(lock_key, site_id, run_id, target_ip, owner_pid, owner_identity) VALUES(?, ?, ?, ?, ?, ?)",
                             [(f"quick_ping:ip:{ip}", self.site_id, run_id, ip, owner_pid, owner_identity) for ip in target_ips])
        return None

    def claim_quick_ping_ip(self, run_id: str, target_ip: str) -> bool:
        with self._transaction() as conn:
            count = conn.execute("SELECT COUNT(*) FROM ground_unattended_quick_ping_ip_reservations WHERE state='RUNNING'").fetchone()[0]
            if count >= 4:
                return False
            return bool(conn.execute("UPDATE ground_unattended_quick_ping_ip_reservations SET state='RUNNING' WHERE site_id=? AND run_id=? AND target_ip=? AND state='QUEUED'", (self.site_id, run_id, target_ip)).rowcount)

    def record_quick_ping_child(self, run_id: str, target_ip: str, pid: int, identity: str) -> None:
        with self._transaction() as conn:
            conn.execute("UPDATE ground_unattended_quick_ping_ip_reservations SET child_pid=?, child_identity=? WHERE site_id=? AND run_id=? AND target_ip=?", (pid, identity, self.site_id, run_id, target_ip))

    def release_quick_ping_ip(self, run_id: str, target_ip: str) -> None:
        with self._transaction() as conn:
            conn.execute("DELETE FROM ground_unattended_quick_ping_ip_reservations WHERE site_id=? AND run_id=? AND target_ip=?", (self.site_id, run_id, target_ip))

    def save_quick_ping_state(
        self,
        run: Mapping[str, Any],
        stats: Mapping[str, Mapping[str, Any]],
        accumulators: Mapping[str, Mapping[str, Any]],
        *,
        event: Mapping[str, Any] | None = None,
    ) -> None:
        """Persist Quick Ping run metadata and bounded aggregates, never samples."""

        run_id = str(run.get("run_id") or "").strip()
        if not run_id:
            raise ValueError("Quick Ping run id is required")
        run_site_id = str(run.get("site_id") or self.site_id)
        if run_site_id != self.site_id:
            raise ValueError("Quick Ping run belongs to another site")
        now = _now()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO ground_unattended_quick_ping_runs(
                    site_id, run_id, run_date, state, targets_json, config_json,
                    segment_paths_json, started_at, ended_at, error, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(site_id, run_id) DO UPDATE SET
                    run_date=excluded.run_date,
                    state=excluded.state,
                    targets_json=excluded.targets_json,
                    config_json=excluded.config_json,
                    segment_paths_json=excluded.segment_paths_json,
                    started_at=excluded.started_at,
                    ended_at=excluded.ended_at,
                    error=excluded.error,
                    updated_at=excluded.updated_at
                """,
                (
                    self.site_id,
                    run_id,
                    str(run.get("run_date") or ""),
                    str(run.get("state") or "UNKNOWN"),
                    json.dumps(run.get("targets") or [], ensure_ascii=False),
                    json.dumps(run.get("config") or {}, ensure_ascii=False),
                    json.dumps(run.get("segment_paths") or [], ensure_ascii=False),
                    str(run.get("started_at") or ""),
                    str(run.get("ended_at") or ""),
                    str(run.get("error") or ""),
                    now,
                ),
            )
            for target_ip, runtime in (run.get("target_runtime") or {}).items():
                conn.execute("INSERT INTO ground_unattended_quick_ping_target_runtime(site_id, run_id, target_ip, runtime_json) VALUES(?, ?, ?, ?) ON CONFLICT(site_id, run_id, target_ip) DO UPDATE SET runtime_json=excluded.runtime_json", (self.site_id, run_id, target_ip, json.dumps(runtime, ensure_ascii=False)))
            for target_ip, summary in stats.items():
                aggregate = accumulators.get(target_ip, {})
                received = int(summary.get("received") or 0)
                avg_rtt = summary.get("avg_rtt_ms")
                jitter = summary.get("jitter_ms")
                conn.execute(
                    """
                    INSERT INTO ground_unattended_quick_ping_stats(
                        site_id, run_id, target_ip, raw_samples, sent, received, lost,
                        rtt_sum_ms, min_rtt_ms, max_rtt_ms, jitter_sum_ms, jitter_count,
                        previous_success_rtt, current_consecutive_loss,
                        max_consecutive_loss, last_sample_at, last_success_at, updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(site_id, run_id, target_ip) DO UPDATE SET
                        raw_samples=excluded.raw_samples,
                        sent=excluded.sent,
                        received=excluded.received,
                        lost=excluded.lost,
                        rtt_sum_ms=excluded.rtt_sum_ms,
                        min_rtt_ms=excluded.min_rtt_ms,
                        max_rtt_ms=excluded.max_rtt_ms,
                        jitter_sum_ms=excluded.jitter_sum_ms,
                        jitter_count=excluded.jitter_count,
                        previous_success_rtt=excluded.previous_success_rtt,
                        current_consecutive_loss=excluded.current_consecutive_loss,
                        max_consecutive_loss=excluded.max_consecutive_loss,
                        last_sample_at=excluded.last_sample_at,
                        last_success_at=excluded.last_success_at,
                        updated_at=excluded.updated_at
                    """,
                    (
                        self.site_id,
                        run_id,
                        str(target_ip),
                        int(summary.get("raw_samples") or 0),
                        int(summary.get("sent") or 0),
                        received,
                        int(summary.get("lost") or 0),
                        float(aggregate.get("rtt_sum_ms") or (float(avg_rtt) * received if avg_rtt is not None else 0.0)),
                        summary.get("min_rtt_ms"),
                        summary.get("max_rtt_ms"),
                        float(aggregate.get("jitter_sum_ms") or (float(jitter) if jitter is not None else 0.0)),
                        int(aggregate.get("jitter_count") or (1 if jitter is not None else 0)),
                        aggregate.get("previous_success_rtt"),
                        int(summary.get("current_consecutive_loss") or 0),
                        int(summary.get("max_consecutive_loss") or 0),
                        str(summary.get("last_sample_at") or ""),
                        str(summary.get("last_success_at") or ""),
                        now,
                    ),
                )
            if event is not None:
                conn.execute(
                    """
                    INSERT INTO ground_unattended_quick_ping_events(
                        site_id, run_id, event_type, state, ts, details_json
                    ) VALUES(?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.site_id,
                        run_id,
                        str(event.get("event_type") or "STATE_CHANGED"),
                        str(event.get("state") or run.get("state") or ""),
                        str(event.get("ts") or now),
                        json.dumps(event.get("details") or {}, ensure_ascii=False),
                    ),
                )

    def get_quick_ping_run(self, run_id: str) -> dict[str, Any] | None:
        with self._read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM ground_unattended_quick_ping_runs WHERE site_id=? AND run_id=?",
                (self.site_id, run_id),
            ).fetchone()
            return self._quick_ping_payloads(conn, [row])[0] if row is not None else None

    def list_quick_ping_runs(self, *, limit: int = 100) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self._read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ground_unattended_quick_ping_runs
                WHERE site_id=?
                ORDER BY started_at DESC, run_id DESC
                LIMIT ?
                """,
                (self.site_id, safe_limit),
            ).fetchall()
            return self._quick_ping_payloads(conn, rows)

    def query_quick_ping_runs(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        start_time: str = "",
        end_time: str = "",
        query: str = "",
        state: str = "",
        train_id: str = "",
        mr_id: str = "",
        mr_role: str = "",
    ) -> tuple[list[dict[str, Any]], int]:
        """Query the durable run index, including runs evicted from runtime memory."""
        clauses = ["site_id=?"]
        params: list[Any] = [self.site_id]
        if start_time:
            clauses.append("julianday(started_at)>=julianday(?)")
            params.append(start_time)
        if end_time:
            clauses.append("julianday(started_at)<=julianday(?)")
            params.append(end_time)
        if state:
            clauses.append("state=?")
            params.append(state)
        if query:
            clauses.append("instr(lower(run_id || ' ' || started_at || ' ' || targets_json), lower(?))>0")
            params.append(query)
        target_clauses: list[str] = []
        for key, value in (("train_id", train_id), ("mr_id", mr_id), ("mr_role", mr_role)):
            if value:
                target_clauses.append(f"json_extract(target.value, '$.{key}')=?")
                params.append(value)
        if target_clauses:
            clauses.append("EXISTS (SELECT 1 FROM json_each(targets_json) AS target WHERE " + " AND ".join(target_clauses) + ")")
        where = " AND ".join(clauses)
        with self._read_connection() as conn:
            total = int(conn.execute(
                f"SELECT COUNT(*) FROM ground_unattended_quick_ping_runs WHERE {where}", params,
            ).fetchone()[0])
            rows = conn.execute(
                f"SELECT * FROM ground_unattended_quick_ping_runs WHERE {where} "
                "ORDER BY julianday(started_at) DESC, run_id DESC LIMIT ? OFFSET ?",
                (*params, max(1, min(int(limit), 500)), max(0, int(offset))),
            ).fetchall()
            return self._quick_ping_payloads(conn, rows), total

    def list_quick_ping_events(self, run_id: str, *, limit: int = 500) -> list[dict[str, Any]]:
        with self._read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ground_unattended_quick_ping_events
                WHERE site_id=? AND run_id=?
                ORDER BY ts, id
                LIMIT ?
                """,
                (self.site_id, run_id, max(1, min(int(limit), 5000))),
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "site_id": str(row["site_id"]),
                "run_id": str(row["run_id"]),
                "event_type": str(row["event_type"]),
                "state": str(row["state"]),
                "ts": str(row["ts"]),
                "details": _json_object(row["details_json"]),
            }
            for row in rows
        ]

    @classmethod
    def _quick_ping_payloads(
        cls,
        conn: sqlite3.Connection,
        rows: Iterable[sqlite3.Row],
    ) -> list[dict[str, Any]]:
        """Project many runs with one stats query and one runtime query.

        The old implementation called two child queries for every run after
        loading the page. A 20-run page therefore performed 41+ SQL calls
        before the HTTP response was encoded. Keep the same DTO projection,
        but batch the child tables by run_id in the same read snapshot.
        """

        rows = list(rows)
        if not rows:
            return []
        run_ids = [str(row["run_id"]) for row in rows]
        placeholders = ",".join("?" for _ in run_ids)
        params = (cls._site_id_from_row(rows[0]), *run_ids)
        stat_rows = conn.execute(
            "SELECT * FROM ground_unattended_quick_ping_stats "
            f"WHERE site_id=? AND run_id IN ({placeholders})",
            params,
        ).fetchall()
        runtime_rows = conn.execute(
            "SELECT run_id, target_ip, runtime_json "
            "FROM ground_unattended_quick_ping_target_runtime "
            f"WHERE site_id=? AND run_id IN ({placeholders})",
            params,
        ).fetchall()
        stats_by_run: dict[str, list[sqlite3.Row]] = {}
        for row in stat_rows:
            stats_by_run.setdefault(str(row["run_id"]), []).append(row)
        runtime_by_run: dict[str, list[sqlite3.Row]] = {}
        for row in runtime_rows:
            runtime_by_run.setdefault(str(row["run_id"]), []).append(row)
        return [
            cls._assemble_quick_ping_payload(
                row,
                stats_by_run.get(str(row["run_id"]), ()),
                runtime_by_run.get(str(row["run_id"]), ()),
            )
            for row in rows
        ]

    @staticmethod
    def _site_id_from_row(row: sqlite3.Row) -> str:
        return str(row["site_id"] or "")

    @staticmethod
    def _assemble_quick_ping_payload(
        row: sqlite3.Row,
        stat_rows: Iterable[sqlite3.Row],
        runtime_rows: Iterable[sqlite3.Row],
    ) -> dict[str, Any]:
        payload = {
            "run_id": str(row["run_id"]),
            "site_id": str(row["site_id"]),
            "run_date": str(row["run_date"]),
            "state": str(row["state"]),
            "targets": _json_array(row["targets_json"]),
            "config": _json_object(row["config_json"]),
            "segment_paths": _json_array(row["segment_paths_json"]),
            "started_at": str(row["started_at"]),
            "ended_at": str(row["ended_at"]),
            "error": str(row["error"]),
            "recent_samples": [],
        }
        payload["target_runtime"] = {
            str(item["target_ip"]): _json_object(item["runtime_json"])
            for item in runtime_rows
        }
        accumulators: dict[str, dict[str, Any]] = {}
        decoded: dict[str, dict[str, Any]] = {}
        for stat in stat_rows:
            target_ip = str(stat["target_ip"])
            received = int(stat["received"])
            sent = int(stat["sent"])
            lost = int(stat["lost"])
            jitter_count = int(stat["jitter_count"])
            rtt_sum = float(stat["rtt_sum_ms"])
            jitter_sum = float(stat["jitter_sum_ms"])
            decoded[target_ip] = {
                "raw_samples": int(stat["raw_samples"]),
                "sent": sent,
                "received": received,
                "lost": lost,
                "loss_rate_percent": (lost * 100.0 / sent) if sent else 0.0,
                "min_rtt_ms": stat["min_rtt_ms"],
                "avg_rtt_ms": (rtt_sum / received) if received else None,
                "max_rtt_ms": stat["max_rtt_ms"],
                "jitter_ms": (jitter_sum / jitter_count) if jitter_count else None,
                "current_consecutive_loss": int(stat["current_consecutive_loss"]),
                "max_consecutive_loss": int(stat["max_consecutive_loss"]),
                "last_sample_at": str(stat["last_sample_at"]),
                "last_success_at": str(stat["last_success_at"]),
                "current_rtt_ms": payload["target_runtime"].get(target_ip, {}).get("current_rtt_ms"),
            }
            accumulators[target_ip] = {
                "rtt_sum_ms": rtt_sum,
                "jitter_sum_ms": jitter_sum,
                "jitter_count": jitter_count,
                "previous_success_rtt": stat["previous_success_rtt"],
            }
        overall = decoded.pop("", _empty_quick_ping_stats())
        overall_accumulator = accumulators.pop("", _empty_quick_ping_accumulator())
        payload["stats"] = overall
        payload["target_stats"] = decoded
        payload["_stats_accumulators"] = {
            "overall": overall_accumulator,
            "targets": accumulators,
        }
        return payload

    @contextmanager
    def _connection(self, *, busy_timeout_ms: int = 10_000) -> Iterator[sqlite3.Connection]:
        if self.read_only:
            with self._read_connection() as conn:
                yield conn
            return
        conn = Database(self.db_path).connect()
        if self._observe_transactions:
            with self._transaction_metrics_lock:
                self._transaction_metrics["connection_count"] += 1
            conn.set_trace_callback(self._trace_transaction_sql)
        configure_sqlite_connection(
            conn,
            busy_timeout_ms=busy_timeout_ms,
            foreign_keys=True,
            temp_store_memory=True,
        )
        try:
            conn.execute("PRAGMA synchronous = NORMAL")
            yield conn
            conn.commit()
        finally:
            conn.close()

    @contextmanager
    def _read_connection(self) -> Iterator[sqlite3.Connection]:
        """Use a true read-only connection for query paths.

        Read endpoints must not initialize a missing database, change journal
        mode, or commit a transaction merely by projecting current state.
        """
        conn = Database(self.db_path).connect_readonly()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _transaction(self, *, busy_timeout_ms: int = 10_000) -> Iterator[sqlite3.Connection]:
        observed = self._observe_transactions
        diagnose = self._diagnose_transactions
        started = time.perf_counter() if observed or diagnose else 0.0
        if diagnose:
            writer = sys._getframe(2).f_code.co_name
            connection_id = 0
            begin_started = acquired = commit_started = 0.0
            error_name = ""
        changed = 0
        rolled_back = False
        try:
            with self._connection(busy_timeout_ms=busy_timeout_ms) as conn:
                if diagnose:
                    connection_id = id(conn)
                    begin_started = time.perf_counter()
                conn.execute("BEGIN IMMEDIATE")
                if diagnose:
                    acquired = time.perf_counter()
                changed_before = conn.total_changes
                if observed:
                    with self._transaction_metrics_lock:
                        self._transaction_metrics["transaction_begin"] += 1
                try:
                    yield conn
                except Exception:
                    conn.rollback()
                    rolled_back = True
                    raise
                changed = conn.total_changes - changed_before
                if diagnose:
                    commit_started = time.perf_counter()
                    conn.commit()
        except Exception as exc:
            if diagnose:
                error_name = getattr(exc, "sqlite_errorname", type(exc).__name__)
            if observed:
                with self._transaction_metrics_lock:
                    if rolled_back:
                        self._transaction_metrics["transaction_rollback"] += 1
                    self._transaction_metrics["transaction_failure"] += 1
                    self._transaction_durations_ms.append((time.perf_counter() - started) * 1000)
            raise
        else:
            if observed:
                with self._transaction_metrics_lock:
                    self._transaction_metrics["transaction_commit"] += 1
                    self._transaction_metrics["transaction_rows_affected"] += changed
                    self._transaction_durations_ms.append((time.perf_counter() - started) * 1000)
        finally:
            if diagnose:
                ended = time.perf_counter()
                duration_ms = (ended - started) * 1000
                if error_name or duration_ms >= _SLOW_TRANSACTION_MS:
                    _LOGGER.warning(
                        "GROUND_SQLITE_TRANSACTION writer_name=%s connection_id=%x pid=%d thread_id=%d "
                        "operation=BEGIN_IMMEDIATE database_path=%s started_monotonic=%.6f "
                        "transaction_duration_ms=%.2f lock_wait_ms=%.2f lock_held_ms=%.2f "
                        "commit_and_close_ms=%.2f retry_count=0 error=%s",
                        writer, connection_id, os.getpid(), threading.get_ident(), self.db_path,
                        started, duration_ms,
                        ((acquired or ended) - begin_started) * 1000 if begin_started else 0.0,
                        (ended - acquired) * 1000 if acquired else 0.0,
                        (ended - commit_started) * 1000 if commit_started else 0.0,
                        error_name or "none",
                    )


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _raw_file_overlaps(
    row: dict[str, Any], *, start_time: str, end_time: str
) -> bool:
    query_start = _parse_datetime(start_time)
    query_end = _parse_datetime(end_time)
    file_start = _parse_datetime(str(row.get("start_time") or ""))
    file_end = _parse_datetime(str(row.get("end_time") or ""))
    if query_end is not None and file_start is not None and file_start > query_end:
        return False
    if query_start is not None and file_end is not None and file_end < query_start:
        return False
    return True


def _parse_datetime(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.astimezone()


def _syslog_reference_matches(
    references: list[dict[str, Any]],
    *,
    raw_file_id: str = "",
    raw_line_number: object = None,
    details_json: str,
) -> bool:
    try:
        details = json.loads(details_json or "{}")
    except json.JSONDecodeError:
        details = {}
    if not isinstance(details, dict):
        details = {}
    candidate_file_id = str(
        raw_file_id or details.get("raw_file_id") or ""
    )
    candidate_line = _optional_int(
        raw_line_number
        if raw_line_number not in {None, ""}
        else details.get("raw_line_number")
    )
    candidate_global = _optional_int(
        details.get("global_receive_sequence")
    )
    candidate_source = _optional_int(
        details.get("source_receive_sequence")
    )
    for reference in references:
        expected_file_id = str(reference.get("raw_file_id") or "")
        if expected_file_id and candidate_file_id != expected_file_id:
            continue
        matched_discriminator = False
        mismatch = False
        for expected, candidate in (
            (
                _optional_int(reference.get("raw_line_number")),
                candidate_line,
            ),
            (
                _optional_int(
                    reference.get("global_receive_sequence")
                ),
                candidate_global,
            ),
            (
                _optional_int(
                    reference.get("source_receive_sequence")
                ),
                candidate_source,
            ),
        ):
            if expected is None or candidate is None:
                continue
            if expected != candidate:
                mismatch = True
                break
            matched_discriminator = True
        if not mismatch and matched_discriminator:
            return True
    return False


def _find_syslog_derived_ids(
    conn: sqlite3.Connection,
    *,
    site_id: str,
    run_id: str,
    references: list[dict[str, Any]],
) -> tuple[list[int], list[int]]:
    wmesh_rows = conn.execute(
        "SELECT id, raw_file_id, raw_line_number, details_json "
        "FROM ground_unattended_wmesh_events "
        "WHERE site_id=? AND run_id=?",
        (site_id, run_id),
    ).fetchall()
    wmesh_ids = [
        int(row["id"])
        for row in wmesh_rows
        if _syslog_reference_matches(
            references,
            raw_file_id=str(row["raw_file_id"] or ""),
            raw_line_number=row["raw_line_number"],
            details_json=str(row["details_json"] or "{}"),
        )
    ]
    timeline_rows = conn.execute(
        "SELECT id, event_type, details_json "
        "FROM ground_unattended_events "
        "WHERE site_id=? AND run_id=? AND event_type IN "
        "('mesh_linkup', 'mesh_linkdown', "
        "'mesh_activelink_switch', 'ifnet_phy_updown')",
        (site_id, run_id),
    ).fetchall()
    timeline_ids = [
        int(row["id"])
        for row in timeline_rows
        if _syslog_reference_matches(
            references,
            details_json=str(row["details_json"] or "{}"),
        )
    ]
    return wmesh_ids, timeline_ids


def _delete_ids(
    conn: sqlite3.Connection,
    table: str,
    ids: list[int],
) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    conn.execute(
        f"DELETE FROM {table} WHERE id IN ({placeholders})",
        ids,
    )


def _mark_source_deleted(
    conn: sqlite3.Connection,
    table: str,
    ids: list[int],
) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT id, details_json FROM {table} "
        f"WHERE id IN ({placeholders})",
        ids,
    ).fetchall()
    for row in rows:
        try:
            details = json.loads(str(row["details_json"] or "{}"))
        except json.JSONDecodeError:
            details = {}
        if not isinstance(details, dict):
            details = {}
        details["source_deleted"] = True
        details["source_deleted_reason"] = "SYSLOG_RAW_DELETED"
        conn.execute(
            f"UPDATE {table} SET details_json=? WHERE id=?",
            (json.dumps(details, ensure_ascii=False), int(row["id"])),
        )


def _optional_int(value: object) -> int | None:
    if value in {None, ""}:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _decode_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    result = dict(row)
    for key in tuple(result):
        if key.endswith("_json"):
            value = result.pop(key)
            try:
                result[key.removesuffix("_json")] = json.loads(str(value or "{}"))
            except json.JSONDecodeError:
                result[key.removesuffix("_json")] = (
                    {} if str(value).startswith("{") else []
                )
    for key in (
        "enabled",
        "paused",
        "priority",
        "mainline_eligible",
        "ping_eligible",
        "deep_collection_eligible",
        "finalization_complete",
        "package_verified",
        "active_cleanup_pending",
        "deep_collection_enabled",
        "deep_collection_master_enabled",
        "ping_depot_trains_enabled",
        "monitor_only",
        "syslog_receiver_auto_start_enabled",
        "boot_check_auto_start_enabled",
        "syslog_auto_repair_enabled",
        "ac_mesh_link_auto_collection_enabled",
        "expected_internal_change",
        "safe_to_apply",
    ):
        if key in result:
            result[key] = bool(result[key])
    return result


def _json_object(value: object) -> dict[str, Any]:
    try:
        decoded = json.loads(str(value or "{}"))
    except (TypeError, ValueError):
        decoded = {}
    return decoded if isinstance(decoded, dict) else {}


def _json_array(value: object) -> list[Any]:
    try:
        decoded = json.loads(str(value or "[]"))
    except (TypeError, ValueError):
        decoded = []
    return decoded if isinstance(decoded, list) else []


def _empty_quick_ping_stats() -> dict[str, Any]:
    return {
        "raw_samples": 0,
        "sent": 0,
        "received": 0,
        "lost": 0,
        "loss_rate_percent": 0.0,
        "min_rtt_ms": None,
        "avg_rtt_ms": None,
        "max_rtt_ms": None,
        "jitter_ms": None,
        "current_consecutive_loss": 0,
        "max_consecutive_loss": 0,
        "last_sample_at": "",
        "last_success_at": "",
    }


def _empty_quick_ping_accumulator() -> dict[str, Any]:
    return {
        "rtt_sum_ms": 0.0,
        "jitter_sum_ms": 0.0,
        "jitter_count": 0,
        "previous_success_rtt": None,
    }


__all__ = ["GroundUnattendedRepository"]
