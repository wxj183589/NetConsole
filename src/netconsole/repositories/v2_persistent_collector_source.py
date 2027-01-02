"""First local collector source registration in an independently pinned fresh site."""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_static_snapshot_validation import VEHICLE_OPERATING_SCOPE_FIELDS
from netconsole.repositories.v2_integer_foundation import (
    _FORMAL_QUICK_PING_SCHEMA, _FORMAL_SYSLOG_SCHEMA, _SCHEMA_VERSION, _STORES,
    _AC_MESH_LINK_DDL, _MR_MESH_LINK_DDL, _MR_RADIO_STATISTICS_FACTS_DDL, _CONFIG_SNAPSHOT_FACTS_DDL, _QUICK_PING_COMPLETION_EVIDENCE_DDL,
    _DEVICE_METADATA_DDL,_ORGANIZATION_RETIREMENT_DDL,_MR_SWITCH_HISTORY_FACTS_DDL,
    _DEVICE_ENGINEERING_DDL,
    _HEARTBEAT_CURRENT_DDL, _MR_MESH_LINK_CURRENT_DDL, _config_read_runtime_origin_schema_ready,
    _ac_resource_batch_origin_schema_ready, _optical_batch_origin_schema_ready, _quick_ping_runtime_origin_schema_ready,
    _ground_switch_cycle_origin_schema_ready, _ground_switch_dispatch_origin_schema_ready,
    _ground_switch_ac_round_schema_ready, _ground_switch_round_members_schema_ready,
    _mr_channel_busy_dispatch_radio_schema_ready, _mr_radio_statistics_dispatch_radio_schema_ready,
    _mr_runtime_dispatch_origin_schema_ready,
    _FIT_AP_ASSIGNMENT_PERIOD_DDL, _FIT_AP_OPTICAL_PERIOD_DDL, fit_ap_segment_period_schema_present,
    _organization_retirement_triggers, _syslog_reporter_role_schema_present,
    fit_ap_point_metadata_schema, vehicle_operating_scope_schema_present,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_device_replacement import DEVICE_REPLACEMENTS_DDL
from netconsole.repositories.v2_persistent_management_address import (
    active_management_address_filter, management_address_is_closed, management_address_period_schema_present,
    management_address_role_swap_schema_present,
)

_SOURCE_TABLES = ("sources", "source_generations", "source_device_bindings", "light_pack_receipts", "light_pack_devices")


@dataclass(frozen=True, slots=True)
class FirstCollectorSource:
    source_name: str
    device_id: int
    local_device_id: int

    def __post_init__(self) -> None:
        require_id(self.device_id)
        require_id(self.local_device_id)
        if (
            type(self.source_name) is not str or not 1 <= len(self.source_name) <= 255
            or self.source_name.strip() != self.source_name or not self.source_name.isprintable()
        ):
            raise ValueError("explicit printable collector source name required")


@dataclass(frozen=True, slots=True)
class SourceDeviceReview:
    name: str
    kind: str
    addresses: tuple[tuple[int, str, str], ...]


def _expected_tables(domain: str) -> set[str]:
    names = set(re.findall(r"CREATE TABLE ([a-z0-9_]+)", _STORES[domain])) | {"site_meta"}
    if domain == "dynamic":
        names |= {"fit_ap_optical_current", "fit_ap_resource_current", "switch_lldp_current", "switch_port_current"}
    if domain in _FORMAL_QUICK_PING_SCHEMA:
        names.add(_FORMAL_QUICK_PING_SCHEMA[domain][0])
    if domain in _FORMAL_SYSLOG_SCHEMA:
        names |= {name for kind, name, _, _ in _FORMAL_SYSLOG_SCHEMA[domain] if kind == "table"}
    if domain == "history":
        names |= {"heartbeat_facts", "fit_ap_resource_facts", "switch_port_facts"}
    return names


def _validate(db: sqlite3.Connection, site_id: int, domain: str) -> None:
    if (
        db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [(site_id, domain, _SCHEMA_VERSION)]
        or db.execute("PRAGMA journal_mode").fetchone() != ("delete",)
        or db.execute("PRAGMA quick_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
        or db.execute("SELECT 1 FROM sqlite_schema WHERE type='view' LIMIT 1").fetchone()
    ):
        raise ValueError("collector source registration requires a verified closed V2 store")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    expected_triggers = (
        dict(_organization_retirement_triggers()) if domain == "static" and "organization_retirements" in tables else {}
    )
    if dict(db.execute("SELECT name,sql FROM sqlite_schema WHERE type='trigger'")) != expected_triggers:
        raise ValueError("collector source registration requires a verified closed V2 store (trigger definitions differ)")
    optional = {}
    if domain == "history":
        optional = {"ac_mesh_link_observations": _AC_MESH_LINK_DDL, "mr_mesh_link_observations": _MR_MESH_LINK_DDL,
            "mr_mesh_switch_history_facts":_MR_SWITCH_HISTORY_FACTS_DDL, "mr_radio_statistics_facts": _MR_RADIO_STATISTICS_FACTS_DDL,
            "config_snapshot_facts":_CONFIG_SNAPSHOT_FACTS_DDL,"quick_ping_completion_evidence":_QUICK_PING_COMPLETION_EVIDENCE_DDL}
    elif domain == "dynamic":
        optional = {
            "heartbeat_current": _HEARTBEAT_CURRENT_DDL,
            "mr_mesh_link_current": _MR_MESH_LINK_CURRENT_DDL,
            "fit_ap_optical_current_periods": _FIT_AP_OPTICAL_PERIOD_DDL,
        }
    elif domain=="static":
        optional={"device_metadata":_DEVICE_METADATA_DDL,"organization_retirements":_ORGANIZATION_RETIREMENT_DDL,
                  "device_engineering_attributes":_DEVICE_ENGINEERING_DDL,
                  "device_replacements": DEVICE_REPLACEMENTS_DDL,
                  "fit_ap_assignment_periods": _FIT_AP_ASSIGNMENT_PERIOD_DDL}
        from netconsole.repositories.v2_integer_foundation import _VEHICLE_DEVICE_ADDRESS_ASSIGNMENTS_DDL
        optional["vehicle_device_address_assignments"]=_VEHICLE_DEVICE_ADDRESS_ASSIGNMENTS_DDL
        from netconsole.repositories.v2_persistent_unattended_plan import (
            DEDICATED_PLAN_TABLE, MR_RADIO_PLAN_TABLE, PLAN_GENERATION_TABLE, _AC_TARGETS_DDL, _DEDICATED_TARGETS_DDL,
            _GENERATION_DDL, _MESH_TARGETS_DDL, _RADIO_TARGETS_DDL, _SWITCH_TARGETS_DDL,
        )
        optional["unattended_plan_mesh_targets"]=_MESH_TARGETS_DDL
        optional["unattended_plan_ac_targets"]=_AC_TARGETS_DDL
        optional["unattended_plan_switch_targets"] = _SWITCH_TARGETS_DDL
        optional[DEDICATED_PLAN_TABLE] = _DEDICATED_TARGETS_DDL
        optional[PLAN_GENERATION_TABLE] = _GENERATION_DDL
        optional[MR_RADIO_PLAN_TABLE] = _RADIO_TARGETS_DDL
    expected = _expected_tables(domain)
    if domain == "history" and _syslog_reporter_role_schema_present(db):
        if db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='index' AND tbl_name='syslog_reporter_roles' AND sql IS NOT NULL"
        ).fetchone():
            raise ValueError("Syslog reporter role schema has unexpected indexes")
        expected.add("syslog_reporter_roles")
    if domain == "tasks":
        from netconsole.repositories.v2_mr_runtime_dispatch_origins import _radio_cycle_schema, _resident_cycle_schema
        from netconsole.repositories.v2_parent_child_journal import _resident_optical_round_schema
        from netconsole.repositories.v2_fit_ap_optical_runtime_origins import optical_runtime_origin_schema_ready
        from netconsole.repositories.v2_product_export_tasks import _check_product_export_tasks_schema
        from netconsole.repositories.v2_resident_probe_execution import resident_probe_execution_schema
        from netconsole.repositories.v2_switch_runtime_origins import switch_runtime_origin_schema_ready
        try:
            if "product_export_tasks" in tables and _check_product_export_tasks_schema(db):
                expected.add("product_export_tasks")
            if _quick_ping_runtime_origin_schema_ready(db):
                expected.add("quick_ping_runtime_origins")
            if _config_read_runtime_origin_schema_ready(db):
                expected.add("config_read_runtime_origins")
            if _ac_resource_batch_origin_schema_ready(db):
                expected.add("ac_resource_batch_origins")
            if _optical_batch_origin_schema_ready(db):
                expected.add("fit_ap_optical_batch_origins")
            if optical_runtime_origin_schema_ready(db):
                expected.add("fit_ap_optical_runtime_origins")
            if switch_runtime_origin_schema_ready(db):
                expected.add("switch_runtime_origins")
            if _mr_runtime_dispatch_origin_schema_ready(db):
                expected.add("mr_runtime_dispatch_origins")
            if _mr_channel_busy_dispatch_radio_schema_ready(db):
                expected.add("mr_channel_busy_dispatch_radios")
            if _mr_radio_statistics_dispatch_radio_schema_ready(db):
                expected.add("mr_radio_statistics_dispatch_radios")
            if _radio_cycle_schema(db):
                expected.add("mr_radio_statistics_cycle_rounds")
            if _resident_cycle_schema(db):
                expected.add("mr_radio_statistics_resident_cycles")
            if _ground_switch_dispatch_origin_schema_ready(db):
                expected.add("ground_switch_dispatch_origins")
            if _ground_switch_cycle_origin_schema_ready(db):
                expected.add("ground_switch_cycle_origins")
            if _ground_switch_round_members_schema_ready(db):
                expected.add("ground_switch_round_members")
            if _ground_switch_ac_round_schema_ready(db):
                expected.add("ground_switch_ac_round_batches")
            if _resident_optical_round_schema(db):
                expected.update({"resident_optical_cycles", "resident_optical_rounds"})
            if resident_probe_execution_schema(db):
                expected.add("resident_probe_executions")
        except ValueError as exc:
            raise ValueError("collector source registration found unexpected optional native schema") from exc
    if domain == "static":
        from netconsole.repositories.v2_persistent_device_organization_periods import device_organization_period_schema_present
        from netconsole.repositories.v2_persistent_fit_ap_controller_history import fit_ap_controller_history_schema_present
        from netconsole.repositories.v2_persistent_fit_ap_mac_periods import fit_ap_mac_period_schema_present
        if device_organization_period_schema_present(db):
            expected.add("device_organization_periods")
        if fit_ap_controller_history_schema_present(db):
            expected.add("fit_ap_controller_transitions")
        if fit_ap_mac_period_schema_present(db):
            expected.add("fit_ap_mac_periods")
        if fit_ap_segment_period_schema_present(db):
            expected.add("fit_ap_segment_assignment_periods")
        if management_address_period_schema_present(db):
            expected.add("management_address_periods")
        if management_address_role_swap_schema_present(db):
            expected.add("management_address_role_swaps")
        if fit_ap_point_metadata_schema(db):
            expected.add("fit_ap_point_metadata")
        if vehicle_operating_scope_schema_present(db):
            expected.update(VEHICLE_OPERATING_SCOPE_FIELDS)
        # Schema 7 operator plan is a paired, exact and independently
        # validated Static extension. It must not prevent fresh native
        # source registration or authorize targets in its own right.
        from netconsole.repositories.v2_persistent_unattended_plan import _unattended_schema_present, _read_plan
        if _unattended_schema_present(db):
            _read_plan(db,site_id,present=True)
            expected.update({"unattended_plan_options","unattended_plan_targets"})
    for table, ddl in optional.items():
        if table in tables:
            stored = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
            if stored is None or re.sub(r"\s+", " ", stored[0].rstrip(";").strip()) != re.sub(r"\s+", " ", ddl.rstrip(";").strip()):
                raise ValueError("collector source registration found unexpected optional native schema")
            expected.add(table)
    if tables - {"sqlite_sequence"} != expected:
        raise ValueError("collector source registration found an unexpected store table")


def _empty(db: sqlite3.Connection, table: str) -> None:
    if not re.fullmatch("[a-z_][a-z0-9_]*", table):
        raise ValueError("unexpected table")
    if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
        raise ValueError("collector source registration requires an unused site")


def require_unused_peer_stores(directory: Path, site_id: int) -> None:
    """Only under caller-held native read-share pins; no old business history."""
    for domain in ("dynamic", "tasks", "history"):
        path = directory / (domain + ".sqlite3")
        _no_live_journals(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA foreign_keys=ON")
            _validate(db, site_id, domain)
            for (table,) in db.execute("SELECT name FROM sqlite_schema WHERE type='table'"):
                if table not in {"site_meta", "sqlite_sequence"}:
                    _empty(db, table)
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_sequence'").fetchone():
                _empty(db, "sqlite_sequence")


def register_first_collector_source(
    directory: Path, site_id: int, request: FirstCollectorSource, *,
    confirm: Callable[[SourceDeviceReview], bool], before_commit: Callable[[], None],
) -> tuple[int, int]:
    """One atomic first-source registration; caller owns exact native pins."""
    if type(request) is not FirstCollectorSource:
        raise ValueError("explicit first collector source required")
    path = directory / "static.sqlite3"
    _no_live_journals(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        try:
            _validate(db, site_id, "static")
            for table in (*_SOURCE_TABLES, "devices", "management_addresses"):
                ddl = re.search(rf"CREATE TABLE {table} \(.*?\) STRICT(?:, WITHOUT ROWID)?;", _STORES["static"], re.S)
                row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
                if ddl is None or row is None or re.sub(r"\s+", " ", ddl[0][:-1]) != re.sub(r"\s+", " ", row[0]):
                    raise ValueError("collector source Static schema differs from final V2 foundation")
            for table in _SOURCE_TABLES:
                _empty(db, table)
            if db.execute("SELECT 1 FROM sqlite_sequence WHERE name='sources'").fetchone():
                raise ValueError("source identity was already allocated")
            row = db.execute(
                "SELECT name,kind FROM devices WHERE device_id=? AND retired=0", (request.device_id,),
            ).fetchone()
            if row is None:
                raise ValueError("collector binding device is absent or retired")
            active = active_management_address_filter(db)
            addresses = db.execute(
                f"""SELECT address_id,role,address FROM management_addresses a WHERE device_id=?{active}
                    ORDER BY address_id LIMIT 65""",
                (request.device_id,),
            ).fetchall()
            if len(addresses) > 64:
                raise ValueError("collector target review exceeds bounded address inventory")
            if confirm(SourceDeviceReview(row[0], row[1], tuple(addresses))) is not True:
                raise PermissionError("explicit operator source registration confirmation required")
            before_commit()
            source = require_id(db.execute("INSERT INTO sources(name) VALUES (?)", (request.source_name,)).lastrowid)
            db.execute("INSERT INTO source_generations VALUES (?,1)", (source,))
            db.execute("INSERT INTO source_device_bindings VALUES (?,1,?,?)",
                       (source, request.local_device_id, request.device_id))
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("source registration foreign key mismatch")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    _no_live_journals(path)
    # Independent SQLite cold readback; never repair or retry an ambiguous commit.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        if (
            db.execute("SELECT source_id,name FROM sources").fetchall() != [(source, request.source_name)]
            or db.execute("SELECT source_id,generation_id FROM source_generations").fetchall() != [(source, 1)]
            or db.execute("SELECT source_id,generation_id,local_device_id,device_id FROM source_device_bindings").fetchall()
            != [(source, 1, request.local_device_id, request.device_id)]
        ):
            raise ValueError("collector source registration cold verification unconfirmed")
    return source, 1


@dataclass(frozen=True, slots=True)
class LocalCollectorBinding:
    """Current exact binding for one independently selected Static address."""

    source_id: int
    generation_id: int
    local_device_id: int
    device_id: int
    address_id: int
    role: str
    address: str
    kind: str


def ensure_local_collector_binding(
    db: sqlite3.Connection, site_id: int, *, source_id: int, generation_id: int,
    device_id: int, address_id: int,
) -> LocalCollectorBinding:
    """Resolve or allocate one local binding under the caller's write reservation.

    The caller must hold the exact native Static pin and BEGIN IMMEDIATE
    transaction, and independently identify this machine's source/generation.
    A renderer-provided source ID, matching name or sole registered source is
    not proof of local ownership. This function neither commits nor starts
    collection; allocation and any later admission validation can roll back.
    """
    site_id, source_id, generation_id, device_id, address_id = map(
        require_id, (site_id, source_id, generation_id, device_id, address_id),
    )
    if not db.in_transaction:
        raise ValueError("local source binding requires caller-held Static write transaction")
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (site_id, "static", _SCHEMA_VERSION)
    ]:
        raise ValueError("local collector binding differs from selected Static site")
    latest = db.execute(
        """SELECT max(g.generation_id) FROM sources s JOIN source_generations g USING(source_id)
           WHERE s.source_id=?""", (source_id,),
    ).fetchone()[0]
    if latest != generation_id:
        raise PermissionError("local collector source generation is not current")
    target = db.execute(
        """SELECT d.kind,a.role,a.address FROM devices d JOIN management_addresses a USING(device_id)
           WHERE d.device_id=? AND d.retired=0 AND a.address_id=?""",
        (device_id, address_id),
    ).fetchone()
    if target is None or target[1] not in ("PRIMARY", "BACKUP") or management_address_is_closed(db, address_id):
        raise LookupError("local collector target/address is not a current registered pair")
    existing = db.execute(
        """SELECT local_device_id FROM source_device_bindings
           WHERE source_id=? AND generation_id=? AND device_id=? LIMIT 2""",
        (source_id, generation_id, device_id),
    ).fetchall()
    if len(existing) > 1:
        raise ValueError("local collector device has ambiguous existing source identities")
    if existing:
        local = require_id(existing[0][0])
    else:
        # Do not reuse a number even if a former device is retired, or an
        # older generation exists. Local IDs never depend on the global
        # device number or on an inferred remote/source mapping.
        high = db.execute(
            "SELECT COALESCE(max(local_device_id),0) FROM source_device_bindings WHERE source_id=?",
            (source_id,),
        ).fetchone()[0]
        local = require_id(high + 1)
        db.execute("INSERT INTO source_device_bindings VALUES (?,?,?,?)", (source_id, generation_id, local, device_id))
    return LocalCollectorBinding(source_id, generation_id, local, device_id, address_id, target[1], target[2], target[0])


def initialize_local_collector_binding(
    db: sqlite3.Connection, site_id: int, *, trusted_source_name: str, device_id: int, address_id: int,
) -> LocalCollectorBinding:
    """Initialize a proven unused site's local source inside the same write transaction.

    Caller must confirm unused peer stores and independently pin the local
    selected site (including the collection guard). Never select an existing
    source by name, or reconstruct identities after apparent deletion.
    """
    site_id, device_id, address_id = map(require_id, (site_id, device_id, address_id))
    if not db.in_transaction:
        raise ValueError("local source initialization requires caller-held Static write transaction")
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (site_id, "static", _SCHEMA_VERSION)
    ]:
        raise ValueError("local collector source differs from selected Static site")
    if (
        type(trusted_source_name) is not str or not 1 <= len(trusted_source_name) <= 255
        or trusted_source_name.strip() != trusted_source_name or not trusted_source_name.isprintable()
    ):
        raise ValueError("explicit trusted local source name required")
    for table in _SOURCE_TABLES:
        _empty(db, table)
    if db.execute("SELECT 1 FROM sqlite_sequence WHERE name='sources'").fetchone():
        raise ValueError("local source initialization cannot replace allocated identities")
    # Validate before creating a source; a bad address should never leave a
    # source row behind even if the caller's transaction remains open.
    if db.execute(
        """SELECT 1 FROM devices d JOIN management_addresses a USING(device_id)
           WHERE d.device_id=? AND d.retired=0 AND a.address_id=? AND a.role IN ('PRIMARY','BACKUP')""",
        (device_id, address_id),
    ).fetchone() is None or management_address_is_closed(db, address_id):
        raise LookupError("local collector target/address is not a current registered pair")
    source_id = require_id(db.execute("INSERT INTO sources(name) VALUES (?)", (trusted_source_name,)).lastrowid)
    db.execute("INSERT INTO source_generations VALUES (?,1)", (source_id,))
    return ensure_local_collector_binding(
        db, site_id, source_id=source_id, generation_id=1, device_id=device_id, address_id=address_id,
    )


def next_local_source_id(site) -> int:
    """Read the next ordinary source ID without allocating or reusing one."""
    with site.transaction_guard(), closing(site._open("static")) as db:
        high_water, = db.execute(
            """SELECT max(COALESCE((SELECT seq FROM sqlite_sequence WHERE name='sources'),0),
                          COALESCE((SELECT max(source_id) FROM sources),0))""",
        ).fetchone()
    return require_id(high_water + 1)


def read_local_source_identity(site, source_id: int, generation_id: int, name: str) -> bool:
    """Exact local provenance check; no fallback to source count/name matching."""
    with site.transaction_guard(), closing(site._open("static")) as db:
        row = db.execute(
            """SELECT s.name,max(g.generation_id) FROM sources s
               JOIN source_generations g USING(source_id) WHERE s.source_id=? GROUP BY s.source_id""",
            (require_id(source_id),),
        ).fetchone()
    return row == (name, require_id(generation_id))


def read_registered_source_names(site, pairs):
    """Current labels for exact historical source/generation identities only.

    These are presentation metadata, not provenance for a Raw observation.
    A missing generation must not fall back to the latest generation or an
    independently registered source with a matching name.
    """
    if not site.active() or type(pairs) is not tuple or len(pairs)>32:
        raise ValueError("bounded registered source label scope required")
    keys=tuple(dict.fromkeys((require_id(source),require_id(generation)) for source,generation in pairs))
    if not keys:
        return {}
    placeholders=",".join("(?,?)" for _ in keys)
    with site.transaction_guard(),closing(site._open("static")) as db:
        rows=db.execute(
            "SELECT s.source_id,g.generation_id,s.name FROM source_generations g "
            "JOIN sources s USING(source_id) WHERE (s.source_id,g.generation_id) IN (VALUES "+placeholders+")",
            tuple(value for pair in keys for value in pair),
        ).fetchall()
    if not site.active() or len({(row[0],row[1]) for row in rows})!=len(rows) or any(
        (row[0],row[1]) not in keys for row in rows
    ):
        raise PermissionError("registered source label scope changed")
    return {(source,generation):name for source,generation,name in rows
            if type(name) is str and 1<=len(name)<=255 and name.strip()==name and name.isprintable()}


def require_fresh_local_source_site(site) -> None:
    """First-use safety check under native site guard; never inspect another site."""
    with site.transaction_guard(), closing(site._open("static")) as db:
        for table in _SOURCE_TABLES:
            _empty(db, table)
        if db.execute("SELECT 1 FROM sqlite_sequence WHERE name='sources'").fetchone():
            raise PermissionError("local source identity was already allocated")
    require_unused_peer_stores(site.directory, site.site_id)
    for layer in ("raw", "facts", "derived", "archive"):
        if next((site.directory / layer).iterdir(), None) is not None:
            raise PermissionError("local source initialization requires unused data layers")


def write_local_source_binding(site, *, source, device_id, address_id, source_name=None, before_commit=None, issued_source=None):
    """Atomic source mapping mutation under caller-held native guard/index pin.

    The mapping tables are local provenance, deliberately excluded from the
    public Static snapshot projection. Device and address records are unchanged.
    """
    path = site.directory / "static.sqlite3"
    _no_live_journals(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        try:
            _validate(db, site.site_id, "static")
            if source is None:
                # Explicit protected local setup always allocates a new source,
                # never adopts a peer. Preserve prior rows and histories.
                if not isinstance(source_name, str) or not source_name.startswith("local-collector:") or len(source_name)>255:
                    raise ValueError("invalid trusted local source name")
                if before_commit is None:
                    raise ValueError("new local source requires durable protected intent before commit")
                if issued_source is None:
                    new_source=require_id(db.execute("INSERT INTO sources(name) VALUES (?)",(source_name,)).lastrowid)
                    generation=1
                else:
                    # Fresh field site checked by runtime under the same
                    # exclusive guard, repeated exact no-source check here.
                    new_source,generation=map(require_id,issued_source)
                    if db.execute("SELECT 1 FROM sources LIMIT 1").fetchone() or db.execute("SELECT 1 FROM sqlite_sequence WHERE name='sources'").fetchone():
                        raise PermissionError("issued peer source requires an unused source identity space")
                    db.execute("INSERT INTO sources(source_id,name) VALUES (?,?)",(new_source,source_name))
                db.execute("INSERT INTO source_generations VALUES (?,?)",(new_source,generation))
                result = ensure_local_collector_binding(
                    db, site.site_id, source_id=new_source, generation_id=generation, device_id=device_id, address_id=address_id,
                )
                before_commit(result)
            else:
                result = ensure_local_collector_binding(
                    db, site.site_id, source_id=source[0], generation_id=source[1], device_id=device_id, address_id=address_id,
                )
            db.execute("COMMIT")
            return result
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise


def issue_peer_source(site, name, *, own_source_id=None):
    """Allocate a host-reserved integer source and first generation atomically."""
    if type(name) is not str or not name.startswith("local-collector:") or not 1<=len(name)<=255 or not name.isprintable():
        raise ValueError("explicit peer machine name required")
    path=site.directory/"static.sqlite3"
    _no_live_journals(path)
    with site.transaction_guard(),closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF");db.execute("PRAGMA foreign_keys=ON");db.execute("PRAGMA synchronous=FULL");db.execute("BEGIN IMMEDIATE")
        try:
            _validate(db,site.site_id,"static")
            existing=db.execute("SELECT source_id FROM sources WHERE name=? LIMIT 2",(name,)).fetchall()
            if existing:
                if len(existing)!=1 or existing[0][0]==own_source_id:
                    raise PermissionError("peer name is ambiguous or belongs to this machine")
                source=existing[0][0]
                generation=db.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?",(source,)).fetchone()[0]
                if generation!=1 or db.execute("SELECT 1 FROM source_device_bindings WHERE source_id=? LIMIT 1",(source,)).fetchone():
                    raise PermissionError("peer source already in use; independently reconcile its next generation")
            else:
                source=require_id(db.execute("INSERT INTO sources(name) VALUES (?)",(name,)).lastrowid)
                generation=1
                db.execute("INSERT INTO source_generations VALUES (?,?)",(source,generation))
            db.execute("COMMIT")
            return require_id(source),require_id(generation)
        except BaseException:
            if db.in_transaction:db.execute("ROLLBACK")
            raise


def review_peer_device(site,device_id):
    """Exact human-readable identity review; no ID/address inference."""
    with site.transaction_guard(),closing(site._open("static")) as db:
        db.execute("BEGIN")
        device=db.execute("SELECT name,kind FROM devices WHERE device_id=? AND retired=0",(require_id(device_id),)).fetchone()
        active = active_management_address_filter(db)
        addresses = db.execute(
            f"SELECT role,address FROM management_addresses a WHERE device_id=?{active} ORDER BY role,address",
            (device_id,),
        ).fetchall()
    if device is None or not addresses or len(addresses)>2 or len(dict(addresses))!=len(addresses):
        raise PermissionError("peer mapping requires a current single-slot device identity")
    return {"name":device[0],"kind":device[1],"addresses":dict(addresses)}


def bind_reviewed_peer_device(site,*,source_id,generation_id,source_name,remote_device_id,host_device_id,review,own_source_id):
    if source_id==own_source_id:
        raise PermissionError("cannot enroll this machine as its own peer")
    path=site.directory/"static.sqlite3"
    _no_live_journals(path)
    with site.transaction_guard(),closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF");db.execute("PRAGMA foreign_keys=ON");db.execute("PRAGMA synchronous=FULL");db.execute("BEGIN IMMEDIATE")
        try:
            _validate(db,site.site_id,"static")
            enrolled=db.execute("SELECT name,max(generation_id) FROM sources JOIN source_generations USING(source_id) WHERE source_id=? GROUP BY source_id",(source_id,)).fetchone()
            if enrolled!=(source_name,generation_id):raise PermissionError("peer source name or current generation differs")
            device=db.execute("SELECT name,kind FROM devices WHERE device_id=? AND retired=0",(host_device_id,)).fetchone()
            active = active_management_address_filter(db)
            rows = db.execute(
                f"SELECT role,address FROM management_addresses a WHERE device_id=?{active}", (host_device_id,),
            ).fetchall()
            addresses=dict(rows)
            # Explicit user-selected review, exact semantic name/type and at
            # least one exact role/address. Never match automatically by IP.
            if device!=(review["name"],review["kind"]) or not addresses or len(addresses)!=len(rows) or not any(addresses.get(role)==address for role,address in review["addresses"].items()) or any(role in addresses and addresses[role]!=address for role,address in review["addresses"].items()):
                raise PermissionError("independently reviewed device identity or address role differs")
            prior=db.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                (source_id,generation_id,remote_device_id)).fetchone()
            if prior is not None and prior!=(host_device_id,):
                raise PermissionError("peer device identity already mapped; preserve prior history")
            if prior is None:
                if db.execute("SELECT 1 FROM source_device_bindings WHERE source_id=? AND generation_id=? AND device_id=? LIMIT 1",(source_id,generation_id,host_device_id)).fetchone():
                    raise PermissionError("another peer resource already owns this local device mapping")
                db.execute("INSERT INTO source_device_bindings VALUES (?,?,?,?)",(source_id,generation_id,remote_device_id,host_device_id))
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:db.execute("ROLLBACK")
            raise
