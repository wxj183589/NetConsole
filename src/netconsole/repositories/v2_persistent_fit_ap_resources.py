"""V2 Current and History projection for one AC FIT-AP resource snapshot."""

from __future__ import annotations

from contextlib import closing, nullcontext
from datetime import UTC, datetime, timedelta
import json
import re
import sqlite3
from threading import Event

from netconsole.core.v2_integer_identity import require_id
from netconsole.parsers.h3c.ac.wlan_ap_connection_record_parser import resolve_connection_record_time
from netconsole.repositories.v2_integer_foundation import (
    _FIT_AP_RESOURCE_CURRENT_DDL, _FIT_AP_RESOURCE_FACTS_DDL, _SCHEMA_VERSION, _verify_collection_schema,
    _verify_exact_table,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _ReadOnlySite
from netconsole.repositories.v2_persistent_fit_ap_controller_history import (
    fit_ap_controller_history_schema_present, read_unwitnessed_fit_ap_assignment,
)
from netconsole.repositories.v2_persistent_management_address import (
    management_address_is_closed, management_address_role_swap_schema_present,
)
from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks

_HEX64 = re.compile(r"[0-9a-f]{64}")
_MAX_RESOURCES_BYTES = 4 * 1024 * 1024


def _resources_json(resources: object) -> str:
    if type(resources) is not list or any(type(row) is not dict for row in resources):
        raise ValueError("FIT-AP resource snapshot must be a list of objects")
    try:
        encoded = json.dumps(resources, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("FIT-AP resource snapshot is not JSON-safe") from None
    if not 2 <= len(encoded.encode("utf-8")) <= _MAX_RESOURCES_BYTES:
        raise ValueError("FIT-AP resource snapshot exceeds its bounded size")
    return encoded


def _evidence(value: str) -> str:
    if type(value) is not str or _HEX64.fullmatch(value) is None:
        raise ValueError("FIT-AP resource snapshot requires a SHA-256 evidence digest")
    return value


def _qualify(
    db: sqlite3.Connection, site_id: int, domain: str, table: str, ddl: str, *, schema: str = "main",
    site_schema: int = _SCHEMA_VERSION,
) -> None:
    if schema not in {"main", "history_db", "dynamic_db"}:
        raise ValueError("FIT-AP resource schema is not supported")
    if db.execute(f"SELECT site_id,domain,version FROM {schema}.site_meta LIMIT 2").fetchall() != [
        (site_id, domain, site_schema),
    ] or db.execute(
        f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name=?", (table,),
    ).fetchone() != (ddl,) or db.execute(
        f"SELECT 1 FROM {schema}.sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,),
    ).fetchone():
        raise ValueError(f"FIT-AP resource {domain} schema is not independently provisioned")


def _require_target(
    static: sqlite3.Connection, ac_id: int, address_id: int, *, historical: bool = False,
) -> None:
    if static.execute(
        """SELECT 1 FROM devices d JOIN management_addresses a USING(device_id)
           WHERE d.device_id=? AND d.kind='ac' AND (d.retired=0 OR ?) AND a.address_id=?""",
        (require_id(ac_id), int(historical), require_id(address_id)),
    ).fetchone() is None or (not historical and management_address_is_closed(static, address_id)):
        raise LookupError("AC resource target is not enrolled")


def _has_current_source(static: sqlite3.Connection, ac_id: int, source_id: int, generation_id: int) -> bool:
    return static.execute(
        """SELECT 1 FROM source_device_bindings b JOIN sources USING(source_id)
           WHERE b.device_id=? AND b.source_id=? AND b.generation_id=?
             AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
           LIMIT 1""", (ac_id, require_id(source_id), require_id(generation_id)),
    ).fetchone() is not None


def _ac_transaction_guard(site):
    return site.transaction_guard() if isinstance(site, _ReadOnlySite) else nullcontext()


def _target(site, ac_id: int, address_id: int, source_id: int, generation_id: int) -> None:
    with _ac_transaction_guard(site), closing(site._open("static")) as static:
        static.execute("BEGIN")
        _require_target(static, ac_id, address_id)
        if not _has_current_source(static, ac_id, source_id, generation_id):
            raise PermissionError("AC resource source generation is not current")


def _write_snapshot(db, history_schema, history_row, current_row, *, promote_current=True):
    history_table = "fit_ap_resource_facts" if history_schema == "main" else f"{history_schema}.fit_ap_resource_facts"
    read_fact = (
        "SELECT task_id,session_id,site_id,ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,"
        f"resources_json FROM {history_table} WHERE task_id=?"
    )
    read_current = (
        "SELECT ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json "
        "FROM dynamic_db.fit_ap_resource_current WHERE ac_id=? AND address_id=?"
    )
    prior_fact = db.execute(read_fact, history_row[:1]).fetchone()
    if prior_fact is not None and prior_fact != history_row:
        if prior_fact[7] >= history_row[7]:
            raise ValueError("FIT-AP resource Current is stale or conflicts at the same timestamp")
        raise ValueError("FIT-AP resource History evidence differs from the existing task")
    prior_current = db.execute(read_current, current_row[:2]).fetchone()
    if promote_current and prior_current is not None and prior_current != current_row and (
        prior_current[4] >= current_row[4]
        or (current_row[2] == prior_current[2] and current_row[3] < prior_current[3])
    ):
        raise ValueError("FIT-AP resource Current is stale or conflicts at the same timestamp")
    if promote_current and prior_current != current_row:
        db.execute(
            """INSERT INTO dynamic_db.fit_ap_resource_current
               (observation_id,ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json)
               VALUES (NULL,?,?,?,?,?,?,?)
               ON CONFLICT(ac_id,address_id) DO UPDATE SET source_id=excluded.source_id,
                 generation_id=excluded.generation_id,observed_at_ns=excluded.observed_at_ns,
                 evidence=excluded.evidence,resources_json=excluded.resources_json""", current_row,
        )
    if prior_fact is None:
        db.execute(
            f"""INSERT INTO {history_table}
               (observation_id,task_id,session_id,site_id,ac_id,address_id,source_id,generation_id,
                observed_at_ns,evidence,resources_json) VALUES (NULL,?,?,?,?,?,?,?,?,?,?)""", history_row,
        )
    if db.execute(read_fact, history_row[:1]).fetchone() != history_row or (
        promote_current and db.execute(read_current, current_row[:2]).fetchone() != current_row
    ):
        raise ValueError("FIT-AP resource staged rows differ from the exact Raw projection")


def commit_terminal_fit_ap_resource_snapshot(
    site, admission: collection_tasks.CollectionAdmission, *, observed_at_ns: int, evidence: str,
    resources: list[dict], raw_receipt_sha256: str, raw_file_id: str, receipt_file_id: str,
    stop: Event | None = None,
) -> int:
    """Commit the local native Current, immutable Fact and exact collection terminal state."""
    if not site.active() or admission.operation != "AC_FIT_AP_RESOURCES":
        raise ValueError("FIT-AP resource publication requires the exact active AC resource admission")
    current_row = (
        require_id(admission.device_id), require_id(admission.address_id), require_id(admission.source_id),
        require_id(admission.generation_id), require_id(observed_at_ns), _evidence(evidence), _resources_json(resources),
    )
    prepared = collection_tasks._prepare_collection_finish(
        site, admission, outcome="OBSERVED", fact_count=len(resources), raw_receipt_sha256=raw_receipt_sha256,
        raw_file_id=raw_file_id, receipt_file_id=receipt_file_id,
        raw_locator=f"ac_fit_ap_resources/session-{admission.session_id}/1.raw", observed_at_ns=observed_at_ns,
    )
    with _ac_transaction_guard(site):
        _target(site, *current_row[:4])
        with collection_tasks._tasks_history_transaction(site, include_dynamic=True) as db:
            if db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone() != ("RUNNING",):
                raise PermissionError("FIT-AP resource terminal commit requires the exact running task")
            _qualify(db, site.site_id, "history", "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL, schema="history_db")
            _qualify(db, site.site_id, "dynamic", "fit_ap_resource_current", _FIT_AP_RESOURCE_CURRENT_DDL, schema="dynamic_db")
            from netconsole.repositories.v2_persistent_fit_ap_subjects import subjects_allow_current

            promote = subjects_allow_current(db, site, admission)
            typed = db.execute("SELECT 1 FROM sqlite_schema WHERE name='collection_fit_ap_subjects'").fetchone()
            if typed:
                previous = db.execute(
                    "SELECT source_id,generation_id,observed_at_ns,evidence FROM dynamic_db.fit_ap_resource_current "
                    "WHERE ac_id=? AND address_id=?", current_row[:2],
                ).fetchone()
                if previous is not None and previous != (current_row[2], current_row[3], current_row[4], current_row[5]):
                    # Incomparable sources or same/older timestamps never
                    # replace a previously verified snapshot in the new model.
                    promote = promote and previous[0] == current_row[2] and previous[1] <= current_row[3] and previous[2] < current_row[4]
            _write_snapshot(db, "history_db", (admission.task_id, admission.session_id, site.site_id, *current_row),
                            current_row, promote_current=promote)
            collection_tasks._commit_collection_finish(db, site, admission, **prepared)
            if stop is not None and stop.is_set():
                raise InterruptedError("FIT-AP resource collection stopped before terminal commit")
    return len(resources)


def publish_fit_ap_resource_snapshot(
    site, *, task_id: int, session_id: int, ac_id: int, address_id: int,
    source_id: int, generation_id: int, observed_at_ns: int, evidence: str,
    resources: object,
) -> int:
    """Publish one complete snapshot to Dynamic and its immutable History fact.

    Standalone projection used by the existing machine-transfer paths.
    """
    if not site.active():
        raise ValueError("FIT-AP resource Dynamic lease ended")
    site_id = require_id(site.site_id)
    task_id, session_id = require_id(task_id), require_id(session_id)
    ac_id, address_id = require_id(ac_id), require_id(address_id)
    source_id, generation_id = require_id(source_id), require_id(generation_id)
    observed_at_ns = require_id(observed_at_ns)
    evidence = _evidence(evidence)
    payload = _resources_json(resources)
    with _ac_transaction_guard(site):
        _target(site, ac_id, address_id, source_id, generation_id)
        history_path = site.directory / "history.sqlite3"
        dynamic_path = site.directory / "dynamic.sqlite3"
        _no_live_journals(history_path)
        _no_live_journals(dynamic_path)
        current_row = (ac_id, address_id, source_id, generation_id, observed_at_ns, evidence, payload)
        history_row = (task_id, session_id, site_id, *current_row)
        with closing(sqlite3.connect(history_path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("FIT-AP resource History requires DELETE rollback journal mode")
            db.execute("ATTACH DATABASE ? AS dynamic_db", (dynamic_path.as_uri() + "?mode=rw",))
            try:
                _qualify(db, site_id, "history", "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL)
                _qualify(
                    db, site_id, "dynamic", "fit_ap_resource_current", _FIT_AP_RESOURCE_CURRENT_DDL,
                    schema="dynamic_db",
                )
                if db.execute("PRAGMA dynamic_db.journal_mode").fetchone() != ("delete",):
                    raise ValueError("FIT-AP resource Dynamic requires DELETE rollback journal mode")
                db.execute("BEGIN IMMEDIATE")
                _write_snapshot(db, "main", history_row, current_row)
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            finally:
                db.execute("DETACH DATABASE dynamic_db")
    return len(resources)


def read_fit_ap_resource_current(site, *, ac_id: int, address_id: int) -> dict:
    """Only a scoped, current-generation observation is a current AC snapshot."""
    ac_id, address_id = require_id(ac_id), require_id(address_id)
    if not site.active():
        raise ValueError("FIT-AP resource Current lease ended")
    with _ac_transaction_guard(site), closing(site._open("static")) as static:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        _require_target(static, ac_id, address_id)
        with closing(site._open("dynamic")) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            _qualify(db, site.site_id, "dynamic", "fit_ap_resource_current", _FIT_AP_RESOURCE_CURRENT_DDL,
                     site_schema=getattr(site, "site_schema", _SCHEMA_VERSION))
            row = db.execute(
                "SELECT source_id,generation_id,observed_at_ns,evidence,resources_json "
                "FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?", (ac_id, address_id),
            ).fetchone()
        if row is None or not _has_current_source(static, ac_id, row[0], row[1]):
            return {"status": "absent", "ac_id": ac_id, "address_id": address_id, "items": []}
    if not site.active():
        raise ValueError("FIT-AP resource Current lease ended")
    if type(row[4]) is not str or not 2 <= len(row[4].encode("utf-8")) <= _MAX_RESOURCES_BYTES:
        raise ValueError("FIT-AP resource Current JSON exceeds its bounded size")
    try:
        items = json.loads(row[4])
    except json.JSONDecodeError:
        raise ValueError("FIT-AP resource Current JSON is invalid") from None
    if type(items) is not list or any(type(item) is not dict for item in items):
        raise ValueError("FIT-AP resource Current JSON envelope is invalid")
    return {
        "status": "observed", "ac_id": ac_id, "address_id": address_id,
        "source_id": require_id(row[0]), "generation_id": require_id(row[1]),
        "observed_at_ns": require_id(row[2]), "evidence": _evidence(row[3]), "items": items,
    }


def _has_common_connection_reference(connection_times: dict[str, str | None], observed_at_ns: int) -> bool:
    observed = datetime.fromtimestamp(observed_at_ns // 1_000_000_000, UTC).replace(tzinfo=None)
    max_offset = timedelta(days=1) - datetime.resolution
    earliest, latest = observed - max_offset, observed + max_offset
    for raw_time, resolved_time in connection_times.items():
        matches_earliest = resolve_connection_record_time(raw_time, earliest) == resolved_time
        matches_latest = resolve_connection_record_time(raw_time, latest) == resolved_time
        if matches_earliest == matches_latest:
            if not matches_earliest:
                return False
            continue
        # Within this offset range, a token can switch at most once: between
        # adjacent years, or between a leap year and no value. Intersect each
        # row's matching interval with the rest of the snapshot.
        lower, upper = earliest, latest
        while upper - lower > datetime.resolution:
            middle = lower + (upper - lower) // 2
            matches_middle = resolve_connection_record_time(raw_time, middle) == resolved_time
            if matches_middle == matches_earliest:
                lower = middle
            else:
                upper = middle
        if matches_earliest:
            latest = lower
        else:
            earliest = upper
    return True


def _same_resource_projection_except_host_clock(stored_json: str, expected_json: str, observed_at_ns: int) -> bool:
    """Reconcile host-dependent parser metadata against the same original Raw."""
    try:
        if len(stored_json.encode("utf-8")) > _MAX_RESOURCES_BYTES:
            return False
        stored, expected = json.loads(stored_json), json.loads(expected_json)
        if _resources_json(stored) != stored_json or len(stored) != len(expected):
            return False
        connection_times: dict[str, str | None] = {}
        reconcile_connection_times = False
        for old, new in zip(stored, expected, strict=True):
            raw_time = new.get("raw_time")
            is_connection_record = type(raw_time) is str and new.get("connection_time") == raw_time
            stored_time = old.get("resolved_time")
            if is_connection_record:
                if raw_time in connection_times and connection_times[raw_time] != stored_time:
                    return False
                connection_times[raw_time] = stored_time
            if _resources_json([old]) == _resources_json([new]):
                continue
            for entry in (old, new):
                value = entry.get("updated_at")
                if (type(value) is not str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00", value)
                        or datetime.fromisoformat(value).isoformat(timespec="seconds") != value):
                    return False
                del entry["updated_at"]
            if stored_time != new.get("resolved_time"):
                if not is_connection_record:
                    return False
                for entry in (old, new):
                    if "resolved_time" in entry and type(entry["resolved_time"]) is not str:
                        return False
                    entry.pop("resolved_time", None)
                reconcile_connection_times = True
            if _resources_json([old]) != _resources_json([new]):
                return False
        return not reconcile_connection_times or _has_common_connection_reference(connection_times, observed_at_ns)
    except (TypeError, ValueError, AttributeError):
        return False


def verify_fit_ap_resource_fact(
    site, *, task_id: int, session_id: int, ac_id: int, address_id: int,
    source_id: int, generation_id: int, observed_at_ns: int, evidence: str, resources: list[dict],
    allow_prior_host_clock: bool = False,
) -> int:
    """Verify the immutable exact History fact, never rely on newer Current."""
    if not site.active():
        raise PermissionError("FIT-AP resource Fact read lease ended")
    expected = (
        require_id(task_id),require_id(session_id),require_id(site.site_id),require_id(ac_id),require_id(address_id),
        require_id(source_id),require_id(generation_id),require_id(observed_at_ns),_evidence(evidence),_resources_json(resources),
    )
    with _ac_transaction_guard(site), closing(site._open("history")) as db:
        _qualify(db,site.site_id,"history","fit_ap_resource_facts",_FIT_AP_RESOURCE_FACTS_DDL,
                 site_schema=getattr(site, "site_schema", _SCHEMA_VERSION))
        row=db.execute(
            """SELECT task_id,session_id,site_id,ac_id,address_id,source_id,generation_id,
                      observed_at_ns,evidence,resources_json FROM fit_ap_resource_facts WHERE task_id=?""",
            (task_id,),
        ).fetchone()
    compatible=(row!=expected and allow_prior_host_clock and row is not None and row[:-1]==expected[:-1]
                and _same_resource_projection_except_host_clock(row[-1],expected[-1],observed_at_ns))
    if not site.active() or row!=expected and not compatible:
        raise ValueError("FIT-AP resource committed Fact differs from exact Raw projection")
    return len(resources)


def fit_ap_resource_fact_exists(site: _ReadOnlySite, *, task_id: int) -> bool:
    """Check whether an exact task already published an AC resource Fact."""
    task_id = require_id(task_id)
    if not site.active() or "history" not in site.domains:
        raise PermissionError("FIT-AP resource Fact read lease is unavailable")
    with _ac_transaction_guard(site), closing(site._open("history")) as db:
        row = db.execute(
            "SELECT sql FROM sqlite_schema WHERE type='table' AND name='fit_ap_resource_facts'",
        ).fetchone()
        if row is None:
            return False
        _verify_exact_table(db, "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL,
                            "FIT-AP resource Facts")
        exists = db.execute(
            "SELECT 1 FROM fit_ap_resource_facts WHERE task_id=? LIMIT 1", (task_id,),
        ).fetchone() is not None
    if not site.active():
        raise PermissionError("FIT-AP resource Fact read lease ended during query")
    return exists


def read_fit_ap_resource_snapshot_event_page(
    site: _ReadOnlySite, *, ac_id: int, address_id: int | None,
    from_ns: int, before_ns: int, after: tuple[int, int] | None = None, limit: int = 100,
    include_predecessor: bool = True, assignment: tuple[int, int] | None = None,
) -> tuple[dict | None, list[dict], bool]:
    """Read complete AC resource Facts and their exact committed Raw receipts.

    The continuation cursor is over immutable snapshots. The immediately
    preceding snapshot is returned separately so transitions at a page boundary
    can be projected without rescanning an unbounded history window.
    """
    if (not site.active() or type(limit) is not int or not 1 <= limit <= 100
            or type(from_ns) is not int or type(before_ns) is not int or not 0 <= from_ns < before_ns
            or before_ns - from_ns > 31 * 86400 * 10**9):
        raise ValueError("invalid AC resource History page scope")
    ac_id = require_id(ac_id)
    if assignment is None:
        require_id(address_id)
    elif address_id is not None or include_predecessor:
        raise ValueError("FIT-AP assignment history requires its own AC snapshot scope")
    if after is not None and (type(after) is not tuple or len(after) != 2 or any(type(value) is not int or value < 0 for value in after)):
        raise ValueError("invalid AC resource History cursor")
    with _ac_transaction_guard(site), closing(site._open("static")) as static:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        if assignment is None:
            _require_target(static, ac_id, address_id, historical=True)
        else:
            ap_id, period = assignment
            require_id(ap_id)
            if type(period) is not int or period < 0:
                raise ValueError("invalid FIT-AP assignment period")
            bounds = None
            history_present = fit_ap_controller_history_schema_present(static)
            if history_present:
                bounds = static.execute(
                    """SELECT t.effective_from_ns, following.effective_from_ns
                       FROM fit_ap_controller_transitions t
                       JOIN devices ap ON ap.device_id=t.fit_ap_id AND ap.kind='fit_ap'
                       JOIN devices ac ON ac.device_id=t.ac_id AND ac.kind='ac'
                       LEFT JOIN fit_ap_controller_transitions following
                         ON following.fit_ap_id=t.fit_ap_id AND following.assignment_period=t.assignment_period+1
                       WHERE t.fit_ap_id=? AND t.assignment_period=? AND t.ac_id=?""",
                    (ap_id, period, ac_id),
                ).fetchone()
                if bounds is None:
                    # A pre-existing assignment may only have a witnessed end.
                    bounds = static.execute(
                        """SELECT 0, effective_from_ns FROM fit_ap_controller_transitions
                           WHERE fit_ap_id=? AND assignment_period-1=? AND previous_ac_id=?""",
                        (ap_id, period, ac_id),
                    ).fetchone()
            if bounds is None and period == 0:
                current = read_unwitnessed_fit_ap_assignment(static, ap_id, history_present=history_present)
                if current is not None and current.ac_id == ac_id:
                    # Static authorizes the scope. Original Raw still has to prove the assignment for each observation.
                    bounds = (from_ns, None)
            if bounds is None:
                raise LookupError("FIT-AP assignment history target is unavailable")
            from_ns = max(from_ns, bounds[0])
            if bounds[1] is not None:
                before_ns = min(before_ns, bounds[1])
            if from_ns >= before_ns:
                return None, [], False
        with closing(site._open("history")) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            _qualify(db, site.site_id, "history", "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL)
            _verify_collection_schema(db, "history")
            address_clause = " AND f.address_id=?" if assignment is None else ""
            scope = (site.site_id, ac_id, from_ns, before_ns)
            if assignment is None:
                scope += (address_id,)
            cursor_clause = "" if after is None else "AND (f.observed_at_ns>? OR (f.observed_at_ns=? AND f.task_id>?)) "
            cursor_values = () if after is None else (after[0], after[0], after[1])
            raw_rows = db.execute(
                """SELECT f.task_id,f.session_id,f.site_id,f.ac_id,f.address_id,f.source_id,f.generation_id,
                          f.observed_at_ns,f.evidence,f.resources_json,c.raw_receipt_sha256,c.raw_file_id,
                          c.receipt_file_id,c.raw_locator,c.fact_count,c.outcome,c.operation,c.device_id,
                          c.address_id,c.source_id,c.generation_id,c.observed_at_ns
                   FROM fit_ap_resource_facts AS f JOIN collection_history_index AS c ON c.task_id=f.task_id
                   WHERE f.site_id=? AND f.ac_id=?
                     AND f.observed_at_ns>=? AND f.observed_at_ns<?""" + address_clause + " " + cursor_clause +
                """ AND c.operation='AC_FIT_AP_RESOURCES' AND c.outcome='OBSERVED'
                    AND c.device_id=f.ac_id AND c.address_id=f.address_id AND c.source_id=f.source_id
                    AND c.generation_id=f.generation_id AND c.observed_at_ns=f.observed_at_ns
                    AND c.raw_receipt_sha256 IS NOT NULL AND c.raw_file_id IS NOT NULL
                    AND c.receipt_file_id IS NOT NULL AND c.raw_locator IS NOT NULL
                   ORDER BY f.observed_at_ns,f.task_id LIMIT ?""", (*scope, *cursor_values, limit + 1),
            ).fetchall()
            has_more = len(raw_rows) > limit
            selected = raw_rows[:limit]
            predecessor = None
            if selected and include_predecessor:
                first = selected[0]
                prior = db.execute(
                    """SELECT f.task_id,f.session_id,f.site_id,f.ac_id,f.address_id,f.source_id,f.generation_id,
                              f.observed_at_ns,f.evidence,f.resources_json,c.raw_receipt_sha256,c.raw_file_id,
                              c.receipt_file_id,c.raw_locator,c.fact_count,c.outcome,c.operation,c.device_id,
                              c.address_id,c.source_id,c.generation_id,c.observed_at_ns
                       FROM fit_ap_resource_facts AS f JOIN collection_history_index AS c ON c.task_id=f.task_id
                       WHERE f.site_id=? AND f.ac_id=? AND f.address_id=?
                         AND (f.observed_at_ns<? OR (f.observed_at_ns=? AND f.task_id<?))
                         AND c.operation='AC_FIT_AP_RESOURCES' AND c.outcome='OBSERVED'
                         AND c.device_id=f.ac_id AND c.address_id=f.address_id AND c.source_id=f.source_id
                         AND c.generation_id=f.generation_id AND c.observed_at_ns=f.observed_at_ns
                         AND c.raw_receipt_sha256 IS NOT NULL AND c.raw_file_id IS NOT NULL
                         AND c.receipt_file_id IS NOT NULL AND c.raw_locator IS NOT NULL
                       ORDER BY f.observed_at_ns DESC,f.task_id DESC LIMIT 1""",
                    (site.site_id, ac_id, address_id, first[7], first[7], first[0]),
                ).fetchone()
                if prior is not None:
                    predecessor = _event_snapshot(prior)
            snapshots = [_event_snapshot(row) for row in selected]
            if assignment is not None:
                for endpoint in {snapshot["address_id"] for snapshot in snapshots}:
                    _require_target(static, ac_id, endpoint, historical=True)
            elif include_predecessor and snapshots:
                event_snapshots = [predecessor, *snapshots] if predecessor is not None else snapshots
                _attach_snapshot_role_revisions(static, ac_id, address_id, event_snapshots)
    if not site.active():
        raise PermissionError("AC resource History lease ended during query")
    return predecessor, snapshots, has_more


def _attach_snapshot_role_revisions(static, ac_id: int, address_id: int, snapshots: list[dict]) -> None:
    """Tag the bounded event page using the same Static view as the endpoint check."""
    if not management_address_role_swap_schema_present(static):
        return
    values = ",".join("(?,?)" for _ in snapshots)
    timestamps = tuple(value for row in snapshots for value in (row["task_id"], row["observed_at_ns"]))
    revisions = dict(static.execute(
        f"""WITH observations(task_id, observed_at_ns) AS (VALUES {values})
            SELECT o.task_id, (
                SELECT changed_at_ns FROM management_address_role_swaps
                WHERE device_id=? AND (primary_address_id=? OR backup_address_id=?)
                  AND changed_at_ns<=o.observed_at_ns
                ORDER BY changed_at_ns DESC LIMIT 1
            ) FROM observations o""", (*timestamps, ac_id, address_id, address_id),
    ))
    for row in snapshots:
        row["address_role_revision"] = revisions[row["task_id"]]


def _event_snapshot(row: tuple) -> dict:
    if (len(row) != 22 or row[14] is None or row[15:17] != ("OBSERVED", "AC_FIT_AP_RESOURCES")
            or row[17:22] != (row[3], row[4], row[5], row[6], row[7])
            or any(type(value) is not int or value <= 0 for value in row[:8])
            or type(row[8]) is not str or _HEX64.fullmatch(row[8]) is None
            or type(row[9]) is not str or type(row[10]) is not str or _HEX64.fullmatch(row[10]) is None
            or type(row[11]) is not str or re.fullmatch(r"[a-f0-9]{32}", row[11]) is None
            or type(row[12]) is not str or re.fullmatch(r"[a-f0-9]{32}", row[12]) is None
            or type(row[13]) is not str or not row[13]):
        raise ValueError("AC resource Fact and committed Raw receipt differ")
    try:
        resources = json.loads(row[9])
    except json.JSONDecodeError:
        raise ValueError("AC resource History JSON is invalid") from None
    if type(resources) is not list or len(resources) != row[14] or any(type(item) is not dict for item in resources):
        raise ValueError("AC resource History Fact is not a complete committed snapshot")
    return {
        "task_id": row[0], "session_id": row[1], "site_id": row[2], "ac_id": row[3],
        "address_id": row[4], "source_id": row[5], "generation_id": row[6],
        "observed_at_ns": row[7], "evidence": row[8], "resources": resources,
        "raw_receipt_sha256": row[10], "raw_file_id": row[11],
        "receipt_file_id": row[12], "raw_locator": row[13],
    }
