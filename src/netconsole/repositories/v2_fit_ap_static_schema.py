"""Static schema components for newly built sites with independent FIT-AP identities."""

from netconsole.core.v2_integer_identity import require_id

# One candidate version for all four stores. The previous constant name is
# retained for the pending Static readers; it does not describe a mixed site.
FIT_AP_SPLIT_SITE_VERSION = 4
FIT_AP_SPLIT_STATIC_VERSION = FIT_AP_SPLIT_SITE_VERSION

FIT_AP_DEVICES_DDL = """
CREATE UNIQUE INDEX devices_identity_kind ON devices(device_id, kind);
CREATE TABLE fit_ap_devices (
    fit_ap_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(fit_ap_id > 0),
    ac_id INTEGER NOT NULL,
    ac_kind TEXT NOT NULL DEFAULT 'ac' CHECK(ac_kind = 'ac'),
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 255),
    retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0, 1)),
    FOREIGN KEY(ac_id, ac_kind) REFERENCES devices(device_id, kind)
) STRICT;
CREATE INDEX fit_ap_devices_by_ac ON fit_ap_devices(ac_id, retired, fit_ap_id);
CREATE TRIGGER fit_ap_devices_require_active_ac_insert
BEFORE INSERT ON fit_ap_devices WHEN NEW.retired = 0
AND NOT EXISTS (SELECT 1 FROM devices WHERE device_id = NEW.ac_id AND kind = 'ac' AND retired = 0)
BEGIN
    SELECT RAISE(ABORT, 'active FIT-AP requires an active AC');
END;
CREATE TRIGGER fit_ap_devices_require_active_ac_update
BEFORE UPDATE OF ac_id, retired ON fit_ap_devices WHEN NEW.retired = 0
AND NOT EXISTS (SELECT 1 FROM devices WHERE device_id = NEW.ac_id AND kind = 'ac' AND retired = 0)
BEGIN
    SELECT RAISE(ABORT, 'active FIT-AP requires an active AC');
END;
CREATE TRIGGER devices_require_fit_ap_retirement_or_reassignment
BEFORE UPDATE OF retired ON devices WHEN OLD.retired = 0 AND NEW.retired = 1
AND EXISTS (SELECT 1 FROM fit_ap_devices WHERE ac_id = OLD.device_id AND retired = 0)
BEGIN
    SELECT RAISE(ABORT, 'AC still owns active FIT-AP resources');
END;
CREATE TRIGGER fit_ap_devices_keep_identity
BEFORE UPDATE OF fit_ap_id ON fit_ap_devices WHEN NEW.fit_ap_id <> OLD.fit_ap_id
BEGIN
    SELECT RAISE(ABORT, 'FIT-AP identity cannot change');
END;
CREATE TRIGGER fit_ap_devices_require_retirement
BEFORE DELETE ON fit_ap_devices
BEGIN
    SELECT RAISE(ABORT, 'retire FIT-AP without deleting its identity');
END;
CREATE TABLE fit_ap_radios (
    fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_devices(fit_ap_id),
    radio_id INTEGER NOT NULL CHECK(radio_id > 0),
    PRIMARY KEY(fit_ap_id, radio_id)
) STRICT, WITHOUT ROWID;
CREATE TABLE fit_ap_wlans (
    fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_devices(fit_ap_id),
    wlan_id INTEGER NOT NULL CHECK(wlan_id > 0),
    PRIMARY KEY(fit_ap_id, wlan_id)
) STRICT, WITHOUT ROWID;
CREATE TABLE fit_ap_registration_observations (
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    ac_id INTEGER NOT NULL REFERENCES devices(device_id),
    observation_kind TEXT NOT NULL CHECK(length(observation_kind) BETWEEN 1 AND 64),
    observation_ordinal INTEGER NOT NULL CHECK(observation_ordinal > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    raw_receipt_sha256 TEXT NOT NULL CHECK(length(raw_receipt_sha256) = 64
        AND raw_receipt_sha256 NOT GLOB '*[^0-9a-f]*'),
    evidence_json TEXT NOT NULL CHECK(length(evidence_json) BETWEEN 1 AND 8192),
    fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_devices(fit_ap_id),
    PRIMARY KEY(task_id, observation_kind, observation_ordinal)
) STRICT, WITHOUT ROWID;
CREATE INDEX fit_ap_registration_observations_by_ap ON fit_ap_registration_observations(fit_ap_id);
CREATE TABLE fit_ap_registration_identities (
    fit_ap_id INTEGER PRIMARY KEY REFERENCES fit_ap_devices(fit_ap_id),
    vendor TEXT NOT NULL CHECK(length(vendor) BETWEEN 1 AND 64),
    serial_number TEXT NOT NULL CHECK(length(serial_number) BETWEEN 1 AND 128),
    base_mac TEXT NOT NULL CHECK(length(base_mac) = 12 AND base_mac NOT GLOB '*[^0-9a-f]*'),
    UNIQUE(vendor, serial_number),
    UNIQUE(base_mac)
) STRICT, WITHOUT ROWID;
"""


def split_fit_ap_static_schema(schema: str) -> str:
    """Use the fresh-site Static foundation without its mixed AP identity."""
    ordinary_kinds = "('switch','ac','mr','other')"
    mixed_kinds = "('switch','ac','fit_ap','mr','other')"
    legacy_assignment = """CREATE TABLE fit_ap_ac (
            fit_ap_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
            ac_id INTEGER NOT NULL REFERENCES devices(device_id),
            CHECK(fit_ap_id <> ac_id)
        ) STRICT;"""
    legacy_segment = "CREATE TABLE fit_ap_segments (\n            fit_ap_id INTEGER NOT NULL REFERENCES devices(device_id),"
    if any(schema.count(part) != 1 for part in (mixed_kinds, legacy_assignment, legacy_segment)):
        raise ValueError("FIT-AP split does not match the fresh Static foundation")
    return (schema.replace(mixed_kinds, ordinary_kinds)
            .replace(legacy_assignment, FIT_AP_DEVICES_DDL)
            .replace(legacy_segment, legacy_segment.replace("devices(device_id)", "fit_ap_devices(fit_ap_id)")))


def read_fit_ap_static_assignment(db, *, fit_ap_id: int, ac_id: int) -> tuple[int, int, str, bool] | None:
    """Read the exact AP in the caller's already-bound Static site transaction."""
    row = db.execute(
        "SELECT fit_ap_id, ac_id, name, retired FROM fit_ap_devices WHERE fit_ap_id=? AND ac_id=?",
        (require_id(fit_ap_id), require_id(ac_id)),
    ).fetchone()
    return (row[0], row[1], row[2], bool(row[3])) if row is not None else None
