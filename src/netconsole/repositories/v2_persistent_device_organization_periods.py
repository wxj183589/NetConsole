"""Recorded station membership of an ordinary V2 device over time."""

from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_static_snapshot_validation import DEVICE_ORGANIZATION_PERIOD_FIELDS


_TABLE = "device_organization_periods"
DEVICE_ORGANIZATION_PERIOD_DDL = """CREATE TABLE device_organization_periods (
    period_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(period_id > 0),
    device_id INTEGER NOT NULL REFERENCES devices(device_id),
    org_id INTEGER NOT NULL REFERENCES organizations(org_id),
    station_org_id INTEGER NOT NULL REFERENCES organizations(org_id),
    effective_from_ns INTEGER NOT NULL CHECK(effective_from_ns > 0),
    effective_until_ns INTEGER CHECK(effective_until_ns > effective_from_ns)
) STRICT"""
_DEVICE_INDEX_DDL = ("CREATE UNIQUE INDEX device_organization_period_open "
                     "ON device_organization_periods(device_id,station_org_id) WHERE effective_until_ns IS NULL")
_STATION_INDEX_DDL = ("CREATE INDEX device_organization_period_station "
                      "ON device_organization_periods(station_org_id,effective_from_ns,device_id)")
DEVICE_ORGANIZATION_PERIOD_PROJECTIONS = (
    (_TABLE, DEVICE_ORGANIZATION_PERIOD_FIELDS, tuple(range(len(DEVICE_ORGANIZATION_PERIOD_FIELDS)))),
)


class DeviceOrganizationPeriodSchemaRequired(ValueError):
    """The first witnessed placement requires the native writer's Static backup."""


def create_device_organization_period_schema(db):
    db.execute(DEVICE_ORGANIZATION_PERIOD_DDL)
    db.execute(_DEVICE_INDEX_DDL)
    db.execute(_STATION_INDEX_DDL)


def device_organization_period_schema_present(db):
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table

    if db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (_TABLE,)).fetchone() is None:
        return False
    _verify_exact_table(db, _TABLE, DEVICE_ORGANIZATION_PERIOD_DDL, "Static device organization periods")
    indexes = {row[0] for row in db.execute(
        "SELECT sql FROM sqlite_schema WHERE type='index' AND tbl_name=?", (_TABLE,),
    )}
    if indexes != {_DEVICE_INDEX_DDL, _STATION_INDEX_DDL}:
        raise ValueError("Static device organization periods have unexpected indexes")
    return True


def record_device_organization_periods(site, db, *, device_ids=(), subtree_id=None, allow_schema=None):
    """Publish current membership for changed devices inside their Static mutation.

    Before the first witnessed placement, older membership remains unknown. The
    current parent chain is materialized at each witnessed change, so later
    parent moves do not change the meaning of a closed period.
    """
    if not device_ids and subtree_id is None:
        return
    present = device_organization_period_schema_present(db)
    if not present and allow_schema is None:
        return
    if subtree_id is not None:
        select = """subtree(org_id) AS (SELECT ? UNION SELECT o.org_id FROM organizations o
            JOIN subtree t ON o.parent_org_id=t.org_id),
            selected AS (SELECT device_id,org_id,kind,retired FROM devices WHERE org_id IN (SELECT org_id FROM subtree))"""
        arguments = (subtree_id,)
    else:
        device_marks = ",".join("?" for _ in device_ids)
        select = f"selected AS (SELECT device_id,org_id,kind,retired FROM devices WHERE device_id IN ({device_marks}))"
        arguments = device_ids
    ancestry = f"""WITH RECURSIVE {select}, ancestors(device_id,org_id,ancestor_id) AS (
        SELECT device_id,org_id,org_id FROM selected WHERE org_id IS NOT NULL AND kind<>'fit_ap' AND retired=0
        UNION SELECT a.device_id,a.org_id,o.parent_org_id FROM ancestors a
        JOIN organizations o ON o.org_id=a.ancestor_id WHERE o.parent_org_id IS NOT NULL)
        SELECT a.device_id,a.org_id,o.org_id FROM ancestors a JOIN organizations o ON o.org_id=a.ancestor_id
        WHERE o.kind='station'"""
    current = set(db.execute(ancestry, arguments))
    if not present:
        if not current:
            return
        if not allow_schema:
            raise DeviceOrganizationPeriodSchemaRequired()
        create_device_organization_period_schema(db)
    opened = {
        (device_id, org_id, station_id): (period_id, started)
        for period_id, device_id, org_id, station_id, started in db.execute(
            f"""WITH RECURSIVE {select}
                SELECT p.period_id,p.device_id,p.org_id,p.station_org_id,p.effective_from_ns
                FROM device_organization_periods p JOIN selected d USING(device_id)
                WHERE p.effective_until_ns IS NULL""", arguments,
        )
    }
    closing = opened.keys() - current
    opening = current - opened.keys()
    if not closing and not opening:
        return
    changed_at = require_id(time_ns())
    if any(changed_at <= opened[key][1] for key in closing):
        raise ValueError("device organization change time must follow the existing placement")
    db.executemany("UPDATE device_organization_periods SET effective_until_ns=? WHERE period_id=?",
                   ((changed_at, opened[key][0]) for key in sorted(closing)))
    db.executemany("""INSERT INTO device_organization_periods(device_id,org_id,station_org_id,effective_from_ns)
        VALUES (?,?,?,?)""", ((*key, changed_at) for key in sorted(opening)))
    site._export_complete_static_snapshot(connection=db)
