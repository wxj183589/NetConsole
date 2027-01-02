"""Move an explicitly selected organization within its registered line."""
from contextlib import closing
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _verify_org_retirement_schema
from netconsole.repositories.v2_persistent_device_organization_periods import record_device_organization_periods


def move_organization(site, org_id, expected, target_id, expected_target, *, allow_organization_period_schema=None):
    org_id, target_id = require_id(org_id), require_id(target_id)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        retirement = bool(db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone())
        if retirement:
            _verify_org_retirement_schema(db)

        def active_node(identity):
            row = db.execute("SELECT name,kind,parent_org_id FROM organizations WHERE org_id=?", (identity,)).fetchone()
            if row is None or (retirement and db.execute("SELECT 1 FROM organization_retirements WHERE org_id=?", (identity,)).fetchone()):
                raise ValueError("organization does not exist or is retired")
            return row

        source = active_node(org_id)
        if source != expected or active_node(target_id) != expected_target:
            raise ValueError("organization metadata changed; refresh before move")
        if source[1] == "line" or source[2] is None or source[2] == target_id:
            raise ValueError("root organization or unchanged parent cannot be moved")

        def root(identity, excluded=None):
            seen = set()
            while True:
                if identity == excluded or identity in seen:
                    raise ValueError("organization parent cycle")
                seen.add(identity)
                row = active_node(identity)
                if row[2] is None:
                    if row[1] != "line":
                        raise ValueError("organization line root cannot be verified")
                    return identity
                identity = row[2]

        if root(source[2]) != root(target_id, org_id):
            raise ValueError("cross-line organization moves are not allowed")
        if db.execute("SELECT 1 FROM organizations WHERE org_id<>? AND name=? AND kind=? AND parent_org_id=?", (org_id, source[0], source[1], target_id)).fetchone():
            raise ValueError("duplicate organization under target parent")
        db.execute("UPDATE organizations SET parent_org_id=? WHERE org_id=?", (target_id, org_id))
        record_device_organization_periods(site, db, subtree_id=org_id, allow_schema=allow_organization_period_schema)
        site._export_complete_static_snapshot(connection=db)
        return org_id


def verify_organization_move(site, org_id, target_id):
    with closing(site._open("static")) as db:
        if db.execute("SELECT parent_org_id FROM organizations WHERE org_id=?", (org_id,)).fetchone() != (target_id,):
            raise ValueError("organization move readback mismatch")
