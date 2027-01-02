"""Frozen 8.6 legacy 54-column SQLite value contract; no filesystem or SQL."""

from hashlib import sha256

FROZEN_REPLAY_COMMIT = "b8ae8de960804b4803470a5e04c9ada31eda036c"
FROZEN_REPLAY_TABLE = "replay_observations"

# Ordered exactly as in 8.6 collection_legacy_replay.py _SCHEMA. Type, not
# SQLite affinity, is part of this comparison; '?' means nullable.
FROZEN_REPLAY_SCHEMA = (
    ("source_rank", "INTEGER"),
    ("archive_ordinal", "INTEGER"),
    ("source_file", "TEXT"),
    ("line_number", "INTEGER"),
    ("evidence_type", "TEXT"),
    ("archive_line", "BLOB"),
    ("archive_line_sha256", "TEXT"),
    ("sample_raw_json", "TEXT?"),
    ("wire_payload", "BLOB?"),
    ("wire_sha256", "TEXT?"),
    ("target", "TEXT?"),
    ("address_role", "TEXT?"),
    ("peer_port", "INTEGER?"),
    ("transport", "TEXT?"),
    ("received_time", "TEXT?"),
    ("received_timezone", "TEXT?"),
    ("source_time", "TEXT?"),
    ("source_timezone", "TEXT?"),
    ("source_time_origin", "TEXT?"),
    ("sample_time", "TEXT?"),
    ("sample_time_timezone", "TEXT?"),
    ("native_sequence", "INTEGER?"),
    ("peer_sequence", "INTEGER?"),
    ("native_run_id", "TEXT?"),
    ("device_id", "ANY?"),
    ("device_uuid", "TEXT?"),
    ("device_confidence", "TEXT?"),
    ("identity_status", "TEXT?"),
    ("mr_id", "TEXT?"),
    ("report_schema", "INTEGER?"),
    ("archival_parse_status", "TEXT?"),
    ("archival_status", "TEXT?"),
    ("sample_raw_type", "TEXT?"),
    ("backend", "TEXT?"),
    ("truncated", "INTEGER?"),
    ("ok", "INTEGER?"),
    ("observed_rtt_ms", "REAL?"),
    ("observed_loss_percent", "REAL?"),
    ("observation_error", "TEXT?"),
    ("ping_status", "TEXT?"),
    ("rtt_display_ms", "REAL?"),
    ("loss_percent", "REAL?"),
    ("syslog_projection_status", "TEXT?"),
    ("syslog_projection_error", "TEXT?"),
    ("syslog_format", "TEXT?"),
    ("declared_timestamp", "TEXT?"),
    ("declared_epoch_us", "INTEGER?"),
    ("declared_time_quality", "TEXT?"),
    ("syslog_facility", "INTEGER?"),
    ("syslog_severity", "INTEGER?"),
    ("syslog_hostname", "TEXT?"),
    ("syslog_app_name", "TEXT?"),
    ("syslog_message", "TEXT?"),
    ("syslog_projection_input_truncated", "INTEGER?"),
)
FROZEN_REPLAY_COLUMNS = tuple(name for name, _ in FROZEN_REPLAY_SCHEMA)
FROZEN_READBACK_DOMAIN = b"netconsole:v2:legacy54-sqlite-readback:v1\0"
FROZEN_SCHEMA_SHA256 = sha256(
    FROZEN_READBACK_DOMAIN + FROZEN_REPLAY_COMMIT.encode("ascii") + b"\0"
    + "\n".join(f"{name}:{kind}" for name, kind in FROZEN_REPLAY_SCHEMA).encode("ascii"),
).hexdigest()
