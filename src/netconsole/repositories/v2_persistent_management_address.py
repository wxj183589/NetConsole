"""Static identity and change records for an in-service management address."""

from contextlib import closing
from dataclasses import dataclass
from time import time_ns
from typing import TYPE_CHECKING

from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot

if TYPE_CHECKING:
    from netconsole.repositories.v2_integer_catalog import CatalogReadScope
    from netconsole.repositories.v2_integer_foundation import IntegerSite


MANAGEMENT_ADDRESS_PERIODS_DDL = """CREATE TABLE management_address_periods (
    address_id INTEGER PRIMARY KEY REFERENCES management_addresses(address_id),
    opened_at_ns INTEGER CHECK(opened_at_ns > 0),
    closed_at_ns INTEGER CHECK(closed_at_ns > 0),
    successor_address_id INTEGER UNIQUE REFERENCES management_addresses(address_id),
    CHECK(opened_at_ns IS NOT NULL OR closed_at_ns IS NOT NULL),
    CHECK(closed_at_ns IS NULL OR opened_at_ns IS NULL OR closed_at_ns > opened_at_ns),
    CHECK((closed_at_ns IS NULL) = (successor_address_id IS NULL)),
    CHECK(successor_address_id IS NULL OR successor_address_id > address_id)
) STRICT"""
MANAGEMENT_ADDRESSES_GENERATION_DDL = """CREATE TABLE management_addresses (
    address_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(address_id > 0),
    device_id INTEGER NOT NULL REFERENCES devices(device_id),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45)
) STRICT"""
MANAGEMENT_ADDRESS_PERIOD_PROJECTIONS = (
    ("management_address_periods", ("address_id", "opened_at_ns", "closed_at_ns", "successor_address_id"), (0, 1, 2, 3)),
)
MANAGEMENT_ADDRESS_ROLE_SWAPS_DDL = """CREATE TABLE management_address_role_swaps (
    changed_at_ns INTEGER PRIMARY KEY CHECK(changed_at_ns > 0),
    device_id INTEGER NOT NULL REFERENCES devices(device_id),
    primary_address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    backup_address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    CHECK(primary_address_id <> backup_address_id)
) STRICT"""
MANAGEMENT_ADDRESS_ROLE_SWAP_PROJECTIONS = (
    ("management_address_role_swaps", ("changed_at_ns", "device_id", "primary_address_id", "backup_address_id"), (0, 1, 2, 3)),
)


class ManagementAddressPeriodSchemaRequired(ValueError):
    """First change requires the Native Catalog writer's exact Static backup."""


def management_address_generation_schema_present(db) -> bool:
    """Return whether address generations may preserve a repeated historical IP."""
    for index in db.execute("PRAGMA index_list(management_addresses)").fetchall():
        if not index[2]:
            continue
        name = str(index[1]).replace("'", "''")
        columns = tuple(row[2] for row in db.execute(f"PRAGMA index_info('{name}')"))
        if columns == ("device_id", "role", "address"):
            return False
    return True


def upgrade_management_address_generation_schema(site) -> None:
    """Rebuild only the Static address table while preserving exact IDs and FKs."""
    with closing(site._open("static", writable=True)) as db:
        if management_address_generation_schema_present(db):
            return
        indexes = db.execute(
            "SELECT sql FROM sqlite_schema WHERE type='index' AND tbl_name='management_addresses' AND sql IS NOT NULL"
        ).fetchall()
        if any(type(row[0]) is not str or not row[0].startswith("CREATE INDEX ") for row in indexes):
            raise ValueError("management address generation migration found an unsupported index")
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("PRAGMA legacy_alter_table=ON")
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute("ALTER TABLE management_addresses RENAME TO management_addresses_before_generations")
            db.execute(MANAGEMENT_ADDRESSES_GENERATION_DDL)
            db.execute(
                "INSERT INTO management_addresses(address_id,device_id,role,address) "
                "SELECT address_id,device_id,role,address FROM management_addresses_before_generations ORDER BY address_id"
            )
            db.execute("DROP TABLE management_addresses_before_generations")
            for (statement,) in indexes:
                db.execute(statement)
            db.commit()
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.execute("PRAGMA legacy_alter_table=OFF")
            db.execute("PRAGMA foreign_keys=ON")
        if not management_address_generation_schema_present(db):
            raise ValueError("management address generation migration did not remove the historical uniqueness constraint")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("management address generation migration failed SQLite integrity checks")


def management_address_id_at(db, device_id: int, role: str, address: str, observed_at_ns: int) -> int:
    """Resolve one exact address generation at a source observation timestamp."""
    require_id(device_id)
    require_id(observed_at_ns)
    rows = db.execute(
        "SELECT address_id FROM management_addresses WHERE device_id=? AND role=? AND address=? ORDER BY address_id",
        (device_id, role, address),
    ).fetchall()
    matches = []
    for (address_id,) in rows:
        period = read_management_address_period(db, address_id)
        if period is None or (period[0] is None or period[0] <= observed_at_ns) and (
            period[1] is None or observed_at_ns < period[1]
        ):
            if management_address_role_at(db, address_id, role, observed_at_ns) == role:
                matches.append(require_id(address_id))
    if len(matches) != 1:
        raise ValueError("returned fact address generation is missing or ambiguous at its observation time")
    return matches[0]


class ManagementAddressRoleSwapSchemaRequired(ValueError):
    """First role swap requires the Native Catalog writer's exact Static backup."""


def management_address_role_swap_schema_present(db) -> bool:
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table

    table = "management_address_role_swaps"
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (table,)).fetchone() is None:
        return False
    _verify_exact_table(db, table, MANAGEMENT_ADDRESS_ROLE_SWAPS_DDL, "Static management address role swaps")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (table,)).fetchone():
        raise ValueError("Static management address role swap schema contains unexpected indexes")
    return True


def management_address_role_at(db, address_id: int, current_role: str, stamp_ns: int) -> str:
    """Resolve the role of an exact address at a historical instant."""
    if not management_address_role_swap_schema_present(db):
        return current_role
    next_swap = db.execute(
        """SELECT primary_address_id FROM management_address_role_swaps
           WHERE changed_at_ns>? AND (primary_address_id=? OR backup_address_id=?)
           ORDER BY changed_at_ns LIMIT 1""", (stamp_ns, address_id, address_id),
    ).fetchone()
    return current_role if next_swap is None else "PRIMARY" if next_swap[0] == address_id else "BACKUP"


def management_address_has_role(db, address_id: int, current_role: str, role: str) -> bool:
    """Allow an exact History filter for a role this stable address once held."""
    if current_role == role:
        return True
    return role in {"PRIMARY", "BACKUP"} and management_address_role_swap_schema_present(db) and db.execute(
        "SELECT 1 FROM management_address_role_swaps WHERE primary_address_id=? OR backup_address_id=? LIMIT 1",
        (address_id, address_id),
    ).fetchone() is not None


def read_management_address_role_revision(db, device_id: int, address_id: int) -> int | None:
    if not management_address_role_swap_schema_present(db):
        return None
    row = db.execute(
        """SELECT changed_at_ns FROM management_address_role_swaps
           WHERE device_id=? AND (primary_address_id=? OR backup_address_id=?)
           ORDER BY changed_at_ns DESC LIMIT 1""", (device_id, address_id, address_id),
    ).fetchone()
    return require_id(row[0]) if row else None


def management_address_period_schema_present(db) -> bool:
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table

    table = "management_address_periods"
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (table,)).fetchone() is None:
        return False
    _verify_exact_table(db, table, MANAGEMENT_ADDRESS_PERIODS_DDL, "Static management address periods")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (table,)).fetchone():
        raise ValueError("Static management address period schema contains unexpected indexes")
    return True


def management_address_is_closed(db, address_id: int) -> bool:
    """Check eligibility of an already matched address in the caller's Static snapshot."""
    period = read_management_address_period(db, address_id)
    return period is not None and period[1] is not None


def read_management_address_period(db, address_id: int) -> tuple[int | None, int | None] | None:
    if not management_address_period_schema_present(db):
        return None
    return db.execute(
        "SELECT opened_at_ns,closed_at_ns FROM management_address_periods WHERE address_id=?", (address_id,),
    ).fetchone()


def active_management_address_filter(db) -> str:
    """SQL predicate suffix for a management_addresses row aliased as a."""
    if not management_address_period_schema_present(db):
        return ""
    return (" AND NOT EXISTS (SELECT 1 FROM management_address_periods p "
            "WHERE p.address_id=a.address_id AND p.closed_at_ns IS NOT NULL)")


@dataclass(frozen=True, slots=True)
class ClosedManagementAddress:
    address_id: int
    role: str
    address: str
    opened_at_ns: int | None
    closed_at_ns: int


MANAGEMENT_ADDRESS_HISTORY_PAGE_SIZE = 20
MANAGEMENT_ADDRESS_CHANGE_KINDS = ("switch", "mr", "ac", "other")


def read_closed_management_addresses(
    site: "CatalogReadScope", device_id: int, *, before_address_id: int | None = None,
) -> tuple[list[ClosedManagementAddress], int | None] | None:
    """List old endpoints in one Static snapshot, newest address ID first."""
    from netconsole.repositories.v2_integer_foundation import _management_address

    require_id(device_id)
    if before_address_id is not None:
        require_id(before_address_id)
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        device = db.execute("SELECT kind FROM devices WHERE device_id=?", (device_id,)).fetchone()
        if device is None or device[0] not in MANAGEMENT_ADDRESS_CHANGE_KINDS:
            return None
        if not management_address_period_schema_present(db):
            return [], None
        params = [device_id]
        before = ""
        if before_address_id is not None:
            before = " AND a.address_id<?"
            params.append(before_address_id)
        params.append(MANAGEMENT_ADDRESS_HISTORY_PAGE_SIZE + 1)
        rows = db.execute(
            """SELECT a.address_id,a.role,a.address,p.opened_at_ns,p.closed_at_ns,
                      successor.device_id,successor.role,next_period.opened_at_ns,successor.address_id
               FROM management_addresses a
               JOIN management_address_periods p ON p.address_id=a.address_id
               LEFT JOIN management_addresses successor ON successor.address_id=p.successor_address_id
               LEFT JOIN management_address_periods next_period ON next_period.address_id=successor.address_id
               WHERE a.device_id=? AND p.closed_at_ns IS NOT NULL""" + before +
            " ORDER BY a.address_id DESC LIMIT ?", params,
        ).fetchall()
        entries = []
        for address_id, role, ip, opened, closed, successor_device, successor_role, successor_opened, successor_id in rows:
            role_at_close = management_address_role_at(db, address_id, role, closed)
            if (role_at_close not in {"PRIMARY", "BACKUP"} or not ip or _management_address(ip) != ip
                    or (successor_device, successor_opened) != (device_id, closed)
                    or management_address_role_at(db, successor_id, successor_role, closed) != role_at_close
                    or (opened is not None and require_id(opened) >= closed)):
                raise ValueError("closed management address relation differs")
            entries.append(ClosedManagementAddress(require_id(address_id), role_at_close, ip, opened, require_id(closed)))
    items = entries[:MANAGEMENT_ADDRESS_HISTORY_PAGE_SIZE]
    return items, items[-1].address_id if len(entries) > len(items) else None


def read_current_management_address_successor(
    site: "IntegerSite", device_id: int, *, role: str, expected_address_id: int, expected_address: str,
    replacement_address: str,
) -> int | None:
    """Prove this exact requested transition still has its original active successor."""
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        if not management_address_period_schema_present(db):
            return None
        rows = db.execute(
            f"""SELECT a.address_id FROM management_address_periods old
               JOIN management_addresses p ON p.address_id=old.address_id
               JOIN management_addresses a ON a.address_id=old.successor_address_id
               JOIN management_address_periods new ON new.address_id=a.address_id
               JOIN devices d ON d.device_id=a.device_id
               WHERE d.device_id=? AND d.kind IN ({','.join('?' for _ in MANAGEMENT_ADDRESS_CHANGE_KINDS)})
                 AND d.retired=0 AND p.device_id=d.device_id
                 AND p.address_id=? AND p.role=? AND p.address=? AND a.role=p.role AND a.address=?
                 AND old.closed_at_ns=new.opened_at_ns AND new.closed_at_ns IS NULL
                 AND NOT EXISTS (
                     SELECT 1 FROM management_addresses candidate
                     LEFT JOIN management_address_periods period USING(address_id)
                     WHERE candidate.device_id=d.device_id AND candidate.role=a.role
                       AND candidate.address_id<>a.address_id AND period.closed_at_ns IS NULL
                 )""",
            (device_id, *MANAGEMENT_ADDRESS_CHANGE_KINDS, expected_address_id, role, expected_address, replacement_address),
        ).fetchall()
        return require_id(rows[0][0]) if len(rows) == 1 else None


def read_current_primary_successor(
    site: "IntegerSite", device_id: int, *, expected_address_id: int, expected_address: str,
    replacement_address: str,
) -> int | None:
    return read_current_management_address_successor(
        site, device_id, role="PRIMARY", expected_address_id=expected_address_id,
        expected_address=expected_address, replacement_address=replacement_address,
    )


def _require_drained_management_address_tasks(tasks, device_id: int, site_id: int) -> None:
    from netconsole.repositories.v2_integer_foundation import (
        DeviceEditConflict, _SCHEMA_VERSION, _quick_ping_runtime_origin_schema_ready,
        _verify_collection_schema, _verify_formal_quick_ping_schema,
    )

    if tasks.execute("PRAGMA main.journal_mode").fetchone() != ("delete",):
        raise DeviceEditConflict("management address change requires rollback-format Tasks")
    if tasks.execute("PRAGMA history_db.journal_mode").fetchone() != ("delete",) or tasks.execute(
        "SELECT site_id,domain,version FROM history_db.site_meta LIMIT 2",
    ).fetchall() != [(site_id, "history", _SCHEMA_VERSION)]:
        raise DeviceEditConflict("management address change requires exact rollback-format History")
    _verify_collection_schema(tasks, "tasks")
    _verify_collection_schema(tasks, "history", schema="history_db")
    quick_ping = tasks.execute("SELECT 1 FROM sqlite_schema WHERE name='quick_ping_admissions'").fetchone() is not None
    if quick_ping:
        _verify_formal_quick_ping_schema(tasks, "tasks")
    # The dedicated preparation owner may abandon before dispatch. It leaves
    # the shared admission untouched and has no terminal History row to settle.
    skip_abandoned = """ AND NOT (
        t.state IS 'PREPARATION_ABANDONED' AND ca.operation='QUICK_PING'
        AND t.parent_task_id IS NULL AND h.task_id IS NULL
        AND ca.started_at_ns IS NULL AND ca.completed_at_ns IS NULL AND ca.outcome IS NULL
        AND ca.fact_count IS NULL AND ca.error_code IS NULL AND ca.raw_locator IS NULL
        AND ca.raw_receipt_sha256 IS NULL AND ca.raw_file_id IS NULL AND ca.receipt_file_id IS NULL
        AND s.task_id IS ca.task_id AND s.source_id IS ca.source_id AND s.generation_id IS ca.generation_id
        AND EXISTS (SELECT 1 FROM quick_ping_admissions a WHERE a.session_id=ca.session_id
                    AND a.device_id=ca.device_id AND a.address_id=ca.address_id AND a.role=ca.role)
    )""" if quick_ping else ""
    pending = tasks.execute(
        """SELECT 1 FROM collection_admissions AS ca
           LEFT JOIN tasks AS t ON t.task_id=ca.task_id
           LEFT JOIN sessions AS s ON s.session_id=ca.session_id
           LEFT JOIN history_db.collection_history_index AS h ON h.task_id=ca.task_id
           WHERE ca.device_id=? AND (
                t.state IS NULL OR t.state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED')
                OR s.task_id IS NOT ca.task_id OR s.source_id IS NOT ca.source_id
                OR s.generation_id IS NOT ca.generation_id OR ca.completed_at_ns IS NULL
                OR ca.outcome IS NOT CASE t.state WHEN 'COMPLETED' THEN 'OBSERVED' ELSE t.state END
                OR h.session_id IS NOT ca.session_id OR h.site_id IS NOT ? OR h.operation IS NOT ca.operation
                OR h.source_id IS NOT ca.source_id OR h.generation_id IS NOT ca.generation_id
                OR h.device_id IS NOT ca.device_id OR h.address_id IS NOT ca.address_id OR h.role IS NOT ca.role
                OR h.observed_at_ns IS NOT ca.completed_at_ns OR h.outcome IS NOT ca.outcome
                OR h.fact_count IS NOT ca.fact_count OR h.raw_locator IS NOT ca.raw_locator
                OR h.raw_receipt_sha256 IS NOT ca.raw_receipt_sha256
                OR h.raw_file_id IS NOT ca.raw_file_id OR h.receipt_file_id IS NOT ca.receipt_file_id
           )""" + skip_abandoned + " LIMIT 1",
        (device_id, site_id),
    ).fetchone()
    if pending is not None:
        raise DeviceEditConflict("management address change requires confirmed collection drain for this device")
    if not quick_ping:
        return
    # The shared drain above already verified this device's Tasks and History.
    # A native deadline may use that proof only through its original admission.
    drained_deadline = """ AND NOT (
        t.state IS 'FAILED' AND t.parent_task_id IS NULL AND EXISTS (
            SELECT 1 FROM collection_admissions AS ca
            JOIN quick_ping_runtime_origins AS o USING(task_id, session_id)
            WHERE ca.task_id=t.task_id AND ca.session_id=a.session_id
              AND ca.device_id=a.device_id AND ca.address_id=a.address_id AND ca.role=a.role
              AND ca.source_id=s.source_id AND ca.generation_id=s.generation_id
              AND ca.operation='QUICK_PING' AND ca.outcome='FAILED' AND ca.error_code='QUICK_PING_NATIVE_DEADLINE'
              AND COALESCE(ca.fact_count,ca.raw_locator,ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id) IS NULL
              AND NOT EXISTS (SELECT 1 FROM sessions AS other WHERE other.task_id=t.task_id AND other.session_id<>s.session_id)
        )
    )""" if _quick_ping_runtime_origin_schema_ready(tasks) else ""
    pending = tasks.execute(
        """SELECT 1 FROM quick_ping_admissions AS a
           LEFT JOIN sessions AS s USING(session_id) LEFT JOIN tasks AS t ON t.task_id=s.task_id
           WHERE a.device_id=? AND (
                t.state IS NULL OR t.state NOT IN ('COMPLETED','CANCELLED','PREPARATION_ABANDONED')
           )""" + drained_deadline + " LIMIT 1",
        (device_id,),
    ).fetchone()
    if pending is not None:
        raise DeviceEditConflict("management address change requires confirmed Quick Ping drain for this device")


def _hold_drained_device_tasks(site, tasks, device_id, kind):
    from netconsole.repositories.v2_integer_foundation import DeviceEditConflict, _mr_online_session_schema_ready

    tasks.execute("ATTACH DATABASE ? AS history_db", ((site.directory / "history.sqlite3").as_uri() + "?mode=ro",))
    tasks.execute("BEGIN")
    _require_drained_management_address_tasks(tasks, device_id, site.site_id)
    if kind == "mr" and _mr_online_session_schema_ready(tasks) and tasks.execute(
        "SELECT 1 FROM mr_online_sessions WHERE device_id=? AND state IN ('RUNNING','DRAIN_UNCONFIRMED') LIMIT 1",
        (device_id,),
    ).fetchone():
        raise DeviceEditConflict("management address change requires confirmed Online MR session drain")


@dataclass(frozen=True, slots=True)
class ManagementAddressRoles:
    revision: int | None
    primary: tuple[int, str]
    backup: tuple[int, str]


def _address_roles(db, device_id):
    from netconsole.repositories.v2_integer_foundation import DeviceEditConflict

    device = db.execute("SELECT kind,retired FROM devices WHERE device_id=?", (device_id,)).fetchone()
    if device is None or device[0] not in MANAGEMENT_ADDRESS_CHANGE_KINDS or device[1]:
        raise DeviceEditConflict("management address role swap requires an active device with a supported kind")
    active = active_management_address_filter(db)
    rows = db.execute(
        "SELECT role,address_id,address FROM management_addresses a WHERE device_id=?" + active + " ORDER BY role LIMIT 3",
        (device_id,),
    ).fetchall()
    if [row[0] for row in rows] != ["BACKUP", "PRIMARY"] or rows[0][2] == rows[1][2]:
        raise DeviceEditConflict("management address role swap requires one distinct active address in each role")
    history = db.execute(
        """SELECT changed_at_ns,primary_address_id,backup_address_id FROM management_address_role_swaps
           WHERE device_id=? ORDER BY changed_at_ns DESC LIMIT 2""", (device_id,),
    ).fetchall() if management_address_role_swap_schema_present(db) else []
    return device[0], ManagementAddressRoles(history[0][0] if history else None, rows[1][1:], rows[0][1:]), history


def read_management_address_roles(site, device_id, *, retry_of=None):
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        _, state, history = _address_roles(db, require_id(device_id))
        if retry_of is None:
            return state
        if (history and state.primary == retry_of.backup and state.backup == retry_of.primary
                and history[0][1:] == (retry_of.primary[0], retry_of.backup[0])
                and (history[1][0] if len(history) == 2 else None) == retry_of.revision):
            return state
        return None


def swap_management_address_roles(site, device_id, *, expected: ManagementAddressRoles,
                                  allow_role_swap_schema=False, before_commit=None):
    """Swap the two current roles while retaining their address IDs and IPs."""
    from netconsole.repositories.v2_integer_foundation import DeviceEditConflict, _management_address

    device_id = require_id(device_id)
    for address_id, ip in (expected.primary, expected.backup):
        require_id(address_id)
        if not ip or _management_address(ip) != ip:
            raise ValueError("management address role swap requires canonical addresses")
    with (
        closing(site._open("tasks")) as tasks,
        closing(site._open("history")),
        closing(site._open("static", writable=True)) as db,
        db,
    ):
        db.execute("BEGIN IMMEDIATE")
        kind, state, _ = _address_roles(db, device_id)
        if state != expected:
            raise DeviceEditConflict("management address roles changed; refresh before swapping")
        _hold_drained_device_tasks(site, tasks, device_id, kind)
        if not management_address_role_swap_schema_present(db):
            if not allow_role_swap_schema:
                raise ManagementAddressRoleSwapSchemaRequired("first role swap requires an approved Static backup")
            db.execute(MANAGEMENT_ADDRESS_ROLE_SWAPS_DDL)
        changed = require_id(time_ns())
        last_observed = tasks.execute(
            "SELECT max(completed_at_ns) FROM collection_admissions WHERE device_id=?", (device_id,),
        ).fetchone()[0]
        if changed <= max(state.revision or 0, last_observed or 0):
            raise DeviceEditConflict("role swap time must follow the prior role change and settled collections")
        primary_id, backup_id = state.primary[0], state.backup[0]
        db.execute(
            "UPDATE management_addresses SET role=CASE address_id WHEN ? THEN 'BACKUP' ELSE 'PRIMARY' END "
            "WHERE device_id=? AND address_id IN (?,?)", (primary_id, device_id, primary_id, backup_id),
        )
        db.execute("INSERT INTO management_address_role_swaps VALUES (?,?,?,?)", (changed, device_id, primary_id, backup_id))
        if kind == "mr":
            from netconsole.repositories.v2_persistent_rail_base_data import roll_vehicle_device_address_assignment

            roll_vehicle_device_address_assignment(db, device_id, "PRIMARY", primary_id, primary_id, changed, new_role="BACKUP")
            roll_vehicle_device_address_assignment(db, device_id, "BACKUP", backup_id, backup_id, changed, new_role="PRIMARY")
        snapshot = site._export_complete_static_snapshot(connection=db)
        preflight_static_snapshot(snapshot, expected_site_id=site.site_id)
        if before_commit is not None:
            before_commit(snapshot)
        return ManagementAddressRoles(changed, state.backup, state.primary)


def change_management_address(
    site: "IntegerSite", device_id: int, *, role: str, expected_address_id: int, expected_address: str,
    replacement_address: str, allow_period_schema: bool = False,
) -> int:
    """Write the Static change under the caller's exclusive Native Catalog guard."""
    from netconsole.repositories.v2_integer_foundation import (
        DeviceEditConflict, _management_address, _validate_managed_device_addresses,
    )

    device_id, expected_address_id = require_id(device_id), require_id(expected_address_id)
    if role not in {"PRIMARY", "BACKUP"}:
        raise ValueError("invalid management address role")
    old_address = _management_address(expected_address)
    new_address = _management_address(replacement_address)
    if old_address is None or old_address != expected_address or new_address != replacement_address:
        raise ValueError("management address change requires canonical old and new addresses")
    _validate_managed_device_addresses(new_address, None)
    if old_address == new_address:
        raise DeviceEditConflict(f"replacement management address must differ from the current {role.lower()}")

    with closing(site._open("static")) as current:
        generations_present = management_address_generation_schema_present(current)
        periods_present = management_address_period_schema_present(current)
        device = current.execute("SELECT kind,retired FROM devices WHERE device_id=?", (device_id,)).fetchone()
    if device is None or device[0] not in MANAGEMENT_ADDRESS_CHANGE_KINDS or device[1]:
        raise DeviceEditConflict("management address change requires an active device with a supported kind")
    if not generations_present or not periods_present:
        with closing(site._open("tasks")) as tasks:
            _hold_drained_device_tasks(site, tasks, device_id, device[0])
    if not generations_present or not periods_present:
        if not allow_period_schema:
            raise ManagementAddressPeriodSchemaRequired(
                "management address generations and periods require the Native Catalog writer's exact Static backup"
            )
        if not generations_present:
            upgrade_management_address_generation_schema(site)

    with (
        closing(site._open("tasks")) as tasks,
        closing(site._open("history")),
        closing(site._open("static", writable=True)) as db,
        db,
    ):
        db.execute("BEGIN IMMEDIATE")
        device = db.execute("SELECT kind,retired FROM devices WHERE device_id=?", (device_id,)).fetchone()
        if device is None or device[0] not in MANAGEMENT_ADDRESS_CHANGE_KINDS or device[1]:
            raise DeviceEditConflict("management address change requires an active device with a supported kind")
        active_filter = active_management_address_filter(db)
        addresses = ("SELECT address_id,address FROM management_addresses a WHERE device_id=? AND role=?"
                     + active_filter)
        if db.execute(addresses + " LIMIT 2", (device_id, role)).fetchall() != [(expected_address_id, old_address)]:
            raise DeviceEditConflict(f"expected exact sole active {role.lower()} management address")
        conflicts = db.execute(
            "SELECT device_id,role,address_id FROM management_addresses WHERE address=?", (new_address,),
        ).fetchall()
        if any(
            owner != device_id or owner_role != role or not management_address_is_closed(db, address_id)
            for owner, owner_role, address_id in conflicts
        ):
            raise DeviceEditConflict("replacement management address already belongs to another address identity")
        _hold_drained_device_tasks(site, tasks, device_id, device[0])
        if not active_filter:
            if not allow_period_schema:
                raise ManagementAddressPeriodSchemaRequired("first management address change requires an approved Static backup")
            db.execute(MANAGEMENT_ADDRESS_PERIODS_DDL)
        changed_at = require_id(time_ns())
        opening = db.execute(
            "SELECT opened_at_ns FROM management_address_periods WHERE address_id=?", (expected_address_id,),
        ).fetchone()
        if opening is not None and (opening[0] is None or opening[0] >= changed_at):
            raise DeviceEditConflict("management address change time must follow the existing opening")
        new_id = require_id(db.execute(
            "INSERT INTO management_addresses(device_id,role,address) VALUES (?,?,?)", (device_id, role, new_address),
        ).lastrowid)
        db.execute(
            """INSERT INTO management_address_periods(address_id,closed_at_ns,successor_address_id) VALUES (?,?,?)
               ON CONFLICT(address_id) DO UPDATE SET
                   closed_at_ns=excluded.closed_at_ns, successor_address_id=excluded.successor_address_id""",
            (expected_address_id, changed_at, new_id),
        )
        db.execute("INSERT INTO management_address_periods(address_id,opened_at_ns) VALUES (?,?)", (new_id, changed_at))
        if device[0] == "mr":
            from netconsole.repositories.v2_persistent_rail_base_data import roll_vehicle_device_address_assignment
            roll_vehicle_device_address_assignment(db, device_id, role, expected_address_id, new_id, changed_at)
        preflight_static_snapshot(site._export_complete_static_snapshot(connection=db), expected_site_id=site.site_id)
        return new_id


def change_switch_primary_address(
    site: "IntegerSite", device_id: int, *, expected_address_id: int, expected_address: str,
    replacement_address: str, allow_period_schema: bool = False,
) -> int:
    return change_management_address(
        site, device_id, role="PRIMARY", expected_address_id=expected_address_id,
        expected_address=expected_address, replacement_address=replacement_address, allow_period_schema=allow_period_schema,
    )
