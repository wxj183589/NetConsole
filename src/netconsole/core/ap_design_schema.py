"""Additive AP design tables in the existing site database."""

AP_DESIGN_SCHEMA_VERSION = 1
AP_DESIGN_SCHEMA = (
    """CREATE TABLE rail_ap_design_schema (
        version INTEGER PRIMARY KEY CHECK (version > 0)
    )""",
    """CREATE TABLE rail_ap_design_project (
        id TEXT PRIMARY KEY NOT NULL,
        name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
        published_version_id TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY (published_version_id, id) REFERENCES rail_ap_design_version(id, project_id)
    )""",
    """CREATE TABLE rail_ap_design_version (
        id TEXT PRIMARY KEY NOT NULL,
        project_id TEXT NOT NULL REFERENCES rail_ap_design_project(id),
        number INTEGER NOT NULL CHECK (number > 0),
        status TEXT NOT NULL CHECK (status IN ('draft', 'published', 'archived')),
        revision INTEGER NOT NULL CHECK (revision >= 0),
        data_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (project_id, number),
        UNIQUE (id, project_id)
    )""",
    """CREATE TABLE rail_ap_design_baseline (
        project_id TEXT PRIMARY KEY NOT NULL REFERENCES rail_ap_design_project(id),
        version_id TEXT NOT NULL,
        confirmed_at TEXT NOT NULL,
        FOREIGN KEY (version_id, project_id) REFERENCES rail_ap_design_version(id, project_id)
    )""",
    """CREATE TABLE rail_ap_design_baseline_audit (
        id INTEGER PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES rail_ap_design_project(id),
        version_id TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('confirm', 'replace')),
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (version_id, project_id) REFERENCES rail_ap_design_version(id, project_id)
    )""",
    """CREATE UNIQUE INDEX uq_rail_ap_design_published
        ON rail_ap_design_version(project_id) WHERE status = 'published'""",
    """CREATE TABLE rail_ap_design_point_identity (
        id TEXT PRIMARY KEY NOT NULL,
        project_id TEXT NOT NULL REFERENCES rail_ap_design_project(id),
        UNIQUE (id, project_id)
    )""",
    """CREATE TABLE rail_ap_design_point (
        version_id TEXT NOT NULL,
        point_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        position INTEGER NOT NULL,
        data_json TEXT NOT NULL,
        PRIMARY KEY (version_id, point_id),
        FOREIGN KEY (version_id, project_id) REFERENCES rail_ap_design_version(id, project_id),
        FOREIGN KEY (point_id, project_id) REFERENCES rail_ap_design_point_identity(id, project_id)
    )""",
    """CREATE TABLE rail_ap_design_audit (
        id INTEGER PRIMARY KEY,
        version_id TEXT NOT NULL REFERENCES rail_ap_design_version(id),
        action TEXT NOT NULL CHECK (action IN ('create', 'fork', 'save', 'publish')),
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE rail_ap_design_association (
        id TEXT PRIMARY KEY NOT NULL,
        point_id TEXT NOT NULL REFERENCES rail_ap_design_point_identity(id),
        version_id TEXT NOT NULL,
        ap_uuid TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('active', 'replaced', 'closed', 'unlinked')),
        review_required INTEGER NOT NULL DEFAULT 0 CHECK (review_required IN (0, 1)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (version_id, point_id) REFERENCES rail_ap_design_point(version_id, point_id)
    )""",
    """CREATE UNIQUE INDEX uq_rail_ap_design_active_point
        ON rail_ap_design_association(point_id) WHERE status = 'active'""",
    """CREATE UNIQUE INDEX uq_rail_ap_design_active_ap
        ON rail_ap_design_association(ap_uuid) WHERE status = 'active'""",
    """CREATE TABLE rail_ap_design_association_history (
        id INTEGER PRIMARY KEY,
        ap_uuid TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('link', 'replace', 'close', 'unlink')),
        before_json TEXT,
        after_json TEXT,
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX ix_rail_ap_design_association_history_ap
        ON rail_ap_design_association_history(ap_uuid, id)""",
)

AP_DESIGN_BASELINE_SCHEMA = AP_DESIGN_SCHEMA[3:5]
