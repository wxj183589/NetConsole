"""Canonical, additive site schema for rail engineering relationships."""

RAIL_INFRASTRUCTURE_SCHEMA_VERSION = "9"

RAIL_DEVICE_ENGINEERING_REVISION_SCHEMA = """
CREATE TRIGGER IF NOT EXISTS trg_rail_device_engineering_revision_insert
AFTER INSERT ON rail_device_engineering BEGIN
    UPDATE schema_metadata SET value=CAST(value AS INTEGER)+1, updated_at=NEW.updated_at
        WHERE key='base_data_revision';
    UPDATE ap_identity_source_state SET revision=revision+1, updated_at=NEW.updated_at
        WHERE site_id='current';
END;
CREATE TRIGGER IF NOT EXISTS trg_rail_device_engineering_revision_update
AFTER UPDATE ON rail_device_engineering BEGIN
    UPDATE schema_metadata SET value=CAST(value AS INTEGER)+1, updated_at=NEW.updated_at
        WHERE key='base_data_revision';
    UPDATE ap_identity_source_state SET revision=revision+1, updated_at=NEW.updated_at
        WHERE site_id='current';
END;
"""

RAIL_INFRASTRUCTURE_SCHEMA = """
CREATE TABLE IF NOT EXISTS rail_ap_engineering (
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
CREATE TRIGGER IF NOT EXISTS trg_rail_ap_engineering_revision_insert AFTER INSERT ON rail_ap_engineering BEGIN
    UPDATE schema_metadata SET value = CAST(value AS INTEGER) + 1, updated_at = NEW.updated_at WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_rail_ap_engineering_revision_update AFTER UPDATE ON rail_ap_engineering BEGIN
    UPDATE schema_metadata SET value = CAST(value AS INTEGER) + 1, updated_at = NEW.updated_at WHERE key = 'base_data_revision';
END;
CREATE TABLE IF NOT EXISTS rail_device_engineering (
    device_uuid TEXT PRIMARY KEY NOT NULL REFERENCES devices(device_uuid) ON DELETE CASCADE,
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT NOT NULL DEFAULT '',
    project_phase TEXT NOT NULL DEFAULT 'unspecified'
        CHECK(project_phase IN ('phase_1', 'phase_2', 'phase_3', 'other', 'unspecified')),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rail_infra_node (
    node_uid TEXT PRIMARY KEY NOT NULL CHECK (length(trim(node_uid)) > 0),
    node_type TEXT NOT NULL CHECK (node_type IN ('station', 'depot', 'parking_yard', 'cocc', 'bocc')),
    code TEXT NOT NULL DEFAULT '',
    official_name TEXT NOT NULL CHECK (length(trim(official_name)) > 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_rail_infra_station_code
    ON rail_infra_node(code) WHERE node_type = 'station' AND code <> '';
CREATE TABLE IF NOT EXISTS rail_infra_node_layout (
    node_uid TEXT PRIMARY KEY NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE CASCADE,
    parent_uid TEXT REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    display_name TEXT NOT NULL DEFAULT '',
    display_code TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    custom INTEGER NOT NULL DEFAULT 0 CHECK (custom IN (0, 1)),
    CHECK (parent_uid IS NULL OR parent_uid <> node_uid)
);
CREATE TABLE IF NOT EXISTS rail_infra_node_name (
    name_id TEXT PRIMARY KEY NOT NULL,
    node_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    name_type TEXT NOT NULL CHECK (name_type IN ('engineering', 'historical')),
    source TEXT NOT NULL,
    valid_from TEXT,
    valid_to TEXT,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from)
);
CREATE INDEX IF NOT EXISTS ix_rail_infra_node_name ON rail_infra_node_name(node_uid);
CREATE TABLE IF NOT EXISTS rail_infra_project (
    project_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    stage TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rail_infra_node_project (
    node_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    project_id TEXT NOT NULL REFERENCES rail_infra_project(project_id) ON DELETE RESTRICT,
    PRIMARY KEY (node_uid, project_id)
);
CREATE TABLE IF NOT EXISTS rail_infra_device_project (
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    project_id TEXT NOT NULL REFERENCES rail_infra_project(project_id) ON DELETE RESTRICT,
    commissioning_stage TEXT NOT NULL DEFAULT '',
    engineering_status TEXT NOT NULL DEFAULT '',
    collect_enabled INTEGER CHECK (collect_enabled IN (0, 1)),
    statistics_enabled INTEGER CHECK (statistics_enabled IN (0, 1)),
    PRIMARY KEY (device_uuid, project_id)
);
CREATE TABLE IF NOT EXISTS rail_device_interface_engineering (
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE CASCADE,
    interface_name TEXT NOT NULL CHECK (length(trim(interface_name)) > 0),
    interface_key TEXT NOT NULL CHECK (length(trim(interface_key)) > 0),
    project_phase_override TEXT CHECK (
        project_phase_override IS NULL OR project_phase_override IN
        ('phase_1', 'phase_2', 'phase_3', 'other', 'unspecified')
    ),
    debugging_status_override TEXT CHECK (
        debugging_status_override IS NULL OR debugging_status_override IN
        ('included', 'excluded', 'unspecified')
    ),
    collect_enabled_override INTEGER CHECK (collect_enabled_override IS NULL OR collect_enabled_override IN (0, 1)),
    reason TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (device_uuid, interface_key)
);
CREATE INDEX IF NOT EXISTS ix_rail_device_interface_engineering_device
    ON rail_device_interface_engineering(device_uuid, interface_key);
CREATE TABLE IF NOT EXISTS rail_infra_device_link (
    node_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    engineering_role TEXT NOT NULL DEFAULT '',
    section_uid TEXT,
    PRIMARY KEY (node_uid, device_uuid)
);
CREATE TABLE IF NOT EXISTS rail_infra_device_section (
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    section_uid TEXT NOT NULL,
    engineering_role TEXT NOT NULL DEFAULT '',
    installation_location TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (device_uuid, section_uid)
);
CREATE INDEX IF NOT EXISTS ix_rail_infra_device_section_section
    ON rail_infra_device_section(section_uid);
CREATE TABLE IF NOT EXISTS rail_infra_ac_service (
    ac_device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    node_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    PRIMARY KEY (ac_device_uuid, node_uid)
);
CREATE TABLE IF NOT EXISTS rail_infra_train (
    train_uid TEXT PRIMARY KEY NOT NULL,
    train_no TEXT NOT NULL UNIQUE CHECK (length(trim(train_no)) > 0),
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rail_infra_train_mr (
    assignment_id TEXT PRIMARY KEY NOT NULL,
    train_uid TEXT NOT NULL REFERENCES rail_infra_train(train_uid) ON DELETE RESTRICT,
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    position TEXT NOT NULL CHECK (position IN ('CT', 'CW')),
    active_from TEXT NOT NULL,
    active_to TEXT,
    CHECK (active_to IS NULL OR active_to > active_from)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_rail_infra_active_train_position
    ON rail_infra_train_mr(train_uid, position) WHERE active_to IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_rail_infra_active_mr
    ON rail_infra_train_mr(device_uuid) WHERE active_to IS NULL;
CREATE TABLE IF NOT EXISTS rail_infra_ap_assignment (
    ap_identity_entity_id TEXT PRIMARY KEY NOT NULL CHECK (length(trim(ap_identity_entity_id)) > 0),
    station_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    direction TEXT NOT NULL DEFAULT 'unspecified'
        CHECK (direction IN ('up', 'down', 'not_applicable', 'unspecified')),
    section_uid TEXT NOT NULL DEFAULT '',
    area_type TEXT NOT NULL DEFAULT 'unspecified'
        CHECK (area_type IN (
            'section', 'stabling', 'access_line', 'turnback_track', 'crossover',
            'tail_track', 'loop', 'siding', 'other', 'unspecified'
        )),
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rail_infra_ap_assignment_station
    ON rail_infra_ap_assignment(station_uid, area_type, direction, section_uid);
CREATE TABLE IF NOT EXISTS rail_infra_relation_history (
    event_id TEXT PRIMARY KEY NOT NULL,
    relation_type TEXT NOT NULL,
    relation_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('create', 'update', 'terminate', 'replace')),
    source_uid TEXT NOT NULL DEFAULT '',
    target_uid TEXT NOT NULL DEFAULT '',
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    effective_from TEXT,
    effective_to TEXT,
    reason TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL,
    revision TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_rail_infra_relation_history_lookup
    ON rail_infra_relation_history(relation_type, relation_id, changed_at DESC);
CREATE TABLE IF NOT EXISTS rail_infra_relation_audit (
    audit_id TEXT PRIMARY KEY NOT NULL,
    event_id TEXT REFERENCES rail_infra_relation_history(event_id) ON DELETE RESTRICT,
    site_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    response_json TEXT NOT NULL DEFAULT '{}',
    request_hash TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rail_infra_relation_state (
    relation_id TEXT PRIMARY KEY NOT NULL,
    relation_type TEXT NOT NULL,
    source_uid TEXT NOT NULL,
    target_uid TEXT NOT NULL,
    state_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rail_infra_relation_state_type_source
    ON rail_infra_relation_state(relation_type, source_uid);
CREATE TABLE IF NOT EXISTS device_deletion_audit (
    audit_id TEXT PRIMARY KEY NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    device_uuid TEXT NOT NULL,
    device_name TEXT NOT NULL DEFAULT '',
    primary_address TEXT NOT NULL DEFAULT '',
    device_vendor TEXT NOT NULL DEFAULT '',
    device_model TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    snapshot_json TEXT NOT NULL,
    relationship_snapshot_json TEXT NOT NULL DEFAULT '{}',
    history_counts_json TEXT NOT NULL DEFAULT '{}',
    base_revision TEXT NOT NULL DEFAULT '',
    deleted_by TEXT NOT NULL DEFAULT '',
    deleted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_device_deletion_audit_device_time
    ON device_deletion_audit(device_uuid, deleted_at DESC);
CREATE TRIGGER IF NOT EXISTS trg_device_deletion_audit_immutable_update
BEFORE UPDATE ON device_deletion_audit BEGIN
    SELECT RAISE(ABORT, 'DEVICE_DELETION_AUDIT_IMMUTABLE');
END;
CREATE TRIGGER IF NOT EXISTS trg_device_deletion_audit_immutable_delete
BEFORE DELETE ON device_deletion_audit BEGIN
    SELECT RAISE(ABORT, 'DEVICE_DELETION_AUDIT_IMMUTABLE');
END;
CREATE TABLE IF NOT EXISTS device_maintenance_audit (
    audit_id TEXT PRIMARY KEY NOT NULL,
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    device_uuid TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    attempted_fields_json TEXT NOT NULL DEFAULT '{}',
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    result TEXT NOT NULL,
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    attempt INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_device_maintenance_audit_batch_device
    ON device_maintenance_audit(batch_id, device_uuid, attempt);
CREATE TRIGGER IF NOT EXISTS trg_device_maintenance_audit_immutable_update
BEFORE UPDATE ON device_maintenance_audit BEGIN
    SELECT RAISE(ABORT, 'DEVICE_MAINTENANCE_AUDIT_IMMUTABLE');
END;
CREATE TRIGGER IF NOT EXISTS trg_device_maintenance_audit_immutable_delete
BEFORE DELETE ON device_maintenance_audit BEGIN
    SELECT RAISE(ABORT, 'DEVICE_MAINTENANCE_AUDIT_IMMUTABLE');
END;
CREATE TABLE IF NOT EXISTS device_maintenance_batch (
    batch_id TEXT PRIMARY KEY NOT NULL,
    site_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    request_json TEXT NOT NULL,
    patch_json TEXT NOT NULL DEFAULT '{}',
    relationship_json TEXT NOT NULL DEFAULT '{}',
    items_json TEXT NOT NULL DEFAULT '[]',
    base_revision TEXT NOT NULL,
    current_revision TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('preview', 'running', 'completed', 'partial', 'failed')),
    actor TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (site_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS ix_device_maintenance_batch_site_time
    ON device_maintenance_batch(site_id, created_at DESC);
DROP TRIGGER IF EXISTS trg_rail_history_protect_devices;
INSERT OR REPLACE INTO schema_metadata(key, value, created_at, updated_at)
VALUES ('rail_infrastructure_schema_version', '9', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_node_project_insert
AFTER INSERT ON rail_infra_node_project BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_node_project_delete
AFTER DELETE ON rail_infra_node_project BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_device_link_insert
AFTER INSERT ON rail_infra_device_link BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_device_link_update
AFTER UPDATE ON rail_infra_device_link BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_device_link_delete
AFTER DELETE ON rail_infra_device_link BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_device_section_insert
AFTER INSERT ON rail_infra_device_section BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_device_section_update
AFTER UPDATE ON rail_infra_device_section BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_device_section_delete
AFTER DELETE ON rail_infra_device_section BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_ac_service_insert
AFTER INSERT ON rail_infra_ac_service BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_ac_service_delete
AFTER DELETE ON rail_infra_ac_service BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_train_mr_insert
AFTER INSERT ON rail_infra_train_mr BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_train_mr_update
AFTER UPDATE ON rail_infra_train_mr BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_base_revision_rail_infra_relation_history_insert
AFTER INSERT ON rail_infra_relation_history BEGIN
    UPDATE schema_metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE key = 'base_data_revision';
END;
"""

RAIL_INFRASTRUCTURE_TABLES = frozenset(
    (
        "rail_ap_engineering",
        "rail_device_engineering",
        "rail_infra_node",
        "rail_infra_node_layout",
        "rail_infra_node_name",
        "rail_infra_project",
        "rail_infra_node_project",
        "rail_infra_device_project",
        "rail_device_interface_engineering",
        "rail_infra_device_link",
        "rail_infra_device_section",
        "rail_infra_ac_service",
        "rail_infra_train",
        "rail_infra_train_mr",
        "rail_infra_ap_assignment",
        "rail_infra_relation_history",
        "rail_infra_relation_audit",
        "rail_infra_relation_state",
        "device_deletion_audit",
        "device_maintenance_audit",
        "device_maintenance_batch",
    )
)

# Engineering changes invalidate the same revision consumers already observe.
for _table in ("rail_infra_node", "rail_infra_project", "rail_infra_train", "rail_infra_node_layout", "rail_infra_device_project", "rail_infra_ap_assignment", "rail_device_interface_engineering"):
    for _operation in ("INSERT", "UPDATE", "DELETE"):
        RAIL_INFRASTRUCTURE_SCHEMA += (
            f"CREATE TRIGGER IF NOT EXISTS trg_base_revision_{_table}_{_operation.lower()} "
            f"AFTER {_operation} ON {_table} BEGIN "
            "UPDATE schema_metadata SET value=CAST(CAST(value AS INTEGER)+1 AS TEXT), "
            "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE key='base_data_revision'; END;\n"
        )

for _table, _key in (
    ("rail_infra_node", "node_uid"),
    ("rail_infra_train", "train_uid"),
    ("rail_infra_project", "project_id"),
):
    RAIL_INFRASTRUCTURE_SCHEMA += (
        f"CREATE TRIGGER IF NOT EXISTS trg_rail_history_protect_{_table} BEFORE DELETE ON {_table} "
        "WHEN EXISTS(SELECT 1 FROM rail_infra_relation_history "
        f"WHERE source_uid=OLD.{_key} OR target_uid=OLD.{_key}) "
        "BEGIN SELECT RAISE(ABORT,'RELATION_HISTORY_PROTECTED'); END;\n"
    )

# Organization nodes are physically removed after their current projections
# have been migrated or cleared.  History remains immutable and a deleted
# relation-state row is the durable tombstone that authorizes that one delete.
# Direct deletion without the tombstone is still rejected when history exists.
RAIL_INFRASTRUCTURE_SCHEMA += """
DROP TRIGGER IF EXISTS trg_rail_history_protect_rail_infra_node;
CREATE TRIGGER trg_rail_history_protect_rail_infra_node
BEFORE DELETE ON rail_infra_node
WHEN EXISTS(
    SELECT 1 FROM rail_infra_relation_history
    WHERE source_uid=OLD.node_uid OR target_uid=OLD.node_uid
)
AND NOT EXISTS(
    SELECT 1 FROM rail_infra_relation_state
    WHERE relation_type='organization_node'
      AND source_uid=OLD.node_uid
      AND json_valid(state_json)
      AND json_extract(state_json, '$.lifecycle_state')='deleted'
)
BEGIN
    SELECT RAISE(ABORT,'RELATION_HISTORY_PROTECTED');
END;
"""

# A deletion audit is the durable tombstone for a physically deleted device.
# Legacy databases may contain current projections whose inventory row was never
# imported, so absence from devices alone cannot distinguish legacy data from a
# late writer racing a completed deletion.
for _table in (
    "device_facts",
    "device_interfaces",
    "device_optical_modules",
    "device_lldp_neighbors",
):
    RAIL_INFRASTRUCTURE_SCHEMA += (
        f"DROP TRIGGER IF EXISTS trg_{_table}_require_device_insert;\n"
        f"DROP TRIGGER IF EXISTS trg_{_table}_require_device_update;\n"
        f"CREATE TRIGGER trg_{_table}_require_device_insert "
        f"BEFORE INSERT ON {_table} WHEN NOT EXISTS(SELECT 1 FROM devices "
        "WHERE device_uuid=NEW.device_uuid) AND EXISTS(SELECT 1 FROM "
        "device_deletion_audit WHERE device_uuid=NEW.device_uuid) BEGIN "
        "SELECT RAISE(ABORT,'DEVICE_OWNER_NOT_FOUND'); END;\n"
        f"CREATE TRIGGER trg_{_table}_require_device_update "
        f"BEFORE UPDATE OF device_uuid ON {_table} WHEN NOT EXISTS(SELECT 1 FROM devices "
        "WHERE device_uuid=NEW.device_uuid) AND EXISTS(SELECT 1 FROM "
        "device_deletion_audit WHERE device_uuid=NEW.device_uuid) BEGIN "
        "SELECT RAISE(ABORT,'DEVICE_OWNER_NOT_FOUND'); END;\n"
    )


RAIL_DEVICE_ENGINEERING_PROJECTION_SCHEMA = """
CREATE TRIGGER IF NOT EXISTS trg_rail_device_engineering_projection_insert
AFTER INSERT ON rail_device_engineering BEGIN
    UPDATE devices SET station_id=NEW.station_id, station=NEW.station_name, project_phase=NEW.project_phase
        WHERE device_uuid=NEW.device_uuid;
    UPDATE schema_metadata SET value=CAST(value AS INTEGER)+1, updated_at=NEW.updated_at
        WHERE key='base_data_revision';
END;
CREATE TRIGGER IF NOT EXISTS trg_rail_device_engineering_projection_update
AFTER UPDATE ON rail_device_engineering BEGIN
    UPDATE devices SET station_id=NEW.station_id, station=NEW.station_name, project_phase=NEW.project_phase
        WHERE device_uuid=NEW.device_uuid;
    UPDATE schema_metadata SET value=CAST(value AS INTEGER)+1, updated_at=NEW.updated_at
        WHERE key='base_data_revision';
END;
"""


def rail_infrastructure_schema(*, retain_device_projection: bool = True) -> str:
    device_schema = (RAIL_DEVICE_ENGINEERING_PROJECTION_SCHEMA if retain_device_projection
                     else RAIL_DEVICE_ENGINEERING_REVISION_SCHEMA)
    return RAIL_INFRASTRUCTURE_SCHEMA + device_schema
