"""Exact stopped V2 History index or single optional MR table maintenance."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
import sqlite3

from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.repositories.v2_integer_foundation import (
    _AC_MESH_LINK_DDL, _MR_MESH_LINK_DDL, _MR_SWITCH_HISTORY_FACTS_DDL, _MR_SWITCH_HISTORY_RANGE_DDL, _AC_MESH_HISTORY_RANGE_DDL, _MR_MESH_HISTORY_RANGE_DDL, _CONFIG_SNAPSHOT_FACTS_DDL, _HISTORY_RECEIVED_MS, _SCHEMA_VERSION, _COLLECTION_HISTORY_RAW_LOCATOR_DDL, _QUICK_PING_COMPLETION_EVIDENCE_DDL, _SYSLOG_HISTORY_RANGE_DDL, _SYSLOG_SITE_RANGE_DDL, _SYSLOG_UNASSOCIATED_RANGE_DDL,
    _verify_formal_heartbeat_schema, _verify_formal_quick_ping_schema, _verify_formal_syslog_schema, _verify_collection_schema,
    _syslog_reporter_role_schema_present,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_history_index import _KINDS

# Canonical V2 History tables only. Stream by their known stable integer keys;
# never infer an old schema, silently discard an unknown table, or fetchall
# high-frequency rows.
_ORDER = {
    "site_meta": "site_id,domain,version",
    "sqlite_sequence": "name,seq",
    "device_events": "event_id",
    "quick_ping_test_samples_v1": "session_id,receipt_sequence",
    "quick_ping_facts": "session_id,probe_sequence",
    "quick_ping_completion_evidence": "session_id",
    "heartbeat_facts": "run_id,sequence",
    "syslog_facts": "session_id,raw_stream_id,sequence",
    "syslog_reporter_roles": "session_id,raw_stream_id,sequence",
    "fit_ap_resource_facts": "task_id,session_id,observation_id",
    "switch_port_facts": "task_id,session_id,fact_id",
    "config_snapshot_facts": "task_id,config_type",
    "collection_history_index": "operation,device_id,address_id,observed_at_ns,task_id",
    "ac_mesh_link_observations": "session_id,sequence,ordinal",
    "mr_mesh_link_observations": "session_id,sequence,ordinal",
    "mr_mesh_switch_history_facts": "session_id,sequence,ordinal",
}
# Syslog copy pages order by an integer nanosecond key, not the generic
# offset-aware metadata reader's received_at expression.  Keep that reader's
# allowed kinds separate; this is only a stopped, independently backed-up
# maintenance capability (never part of default collection provisioning).
_MAINTENANCE_KINDS = {
    **{kind: value[:3] for kind, value in _KINDS.items()},
    "AC_MESH_LINK": ("ac_mesh_link_observations", "ac_mesh_link_history_range", _AC_MESH_HISTORY_RANGE_DDL),
    "MR_MESH_LINK": ("mr_mesh_link_observations", "mr_mesh_link_history_range", _MR_MESH_HISTORY_RANGE_DDL),
    "MR_MESH_SWITCH_HISTORY": ("mr_mesh_switch_history_facts", "mr_mesh_switch_history_range", _MR_SWITCH_HISTORY_RANGE_DDL),
    "SYSLOG": ("syslog_facts", "syslog_facts_mapped_history_range", _SYSLOG_HISTORY_RANGE_DDL),
    "SYSLOG_SITE_RANGE": ("syslog_facts", "syslog_facts_site_history_range", _SYSLOG_SITE_RANGE_DDL),
    "SYSLOG_UNASSOCIATED_RANGE": ("syslog_facts", "syslog_facts_unassociated_history_range", _SYSLOG_UNASSOCIATED_RANGE_DDL),
    "COLLECTION_RAW_LOCATOR": ("collection_history_index", "collection_history_raw_locator", _COLLECTION_HISTORY_RAW_LOCATOR_DDL),
}
_INDEXES = {value[1]: (value[0], value[2]) for value in _MAINTENANCE_KINDS.values()}


@dataclass(frozen=True, slots=True)
class HistoryLogicalSnapshot:
    digest: str
    row_counts: tuple[tuple[str, int], ...]
    user_version: int


@dataclass(frozen=True, slots=True)
class HistoryIndexUpgradeResult:
    created: tuple[str, ...]
    logical: HistoryLogicalSnapshot
    schema_version_before: int
    schema_version_after: int


def _encode(value):
    def sqlite_blob(blob):
        if type(blob) is not bytes:
            raise TypeError("unsupported History maintenance value")
        return {"sqlite_blob_hex": blob.hex()}
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False,
                      default=sqlite_blob).encode("ascii") + b"\n"


def _selected_tables(kinds):
    if (type(kinds) is not tuple or not kinds
            or any(type(kind) is not str or kind not in _MAINTENANCE_KINDS for kind in kinds)
            or kinds != tuple(sorted(set(kinds)))):
        raise ValueError("explicit canonical V2 History index capabilities required")
    return {_MAINTENANCE_KINDS[kind][0] for kind in kinds}


def _index_state(db):
    existing = set()
    for name, (table, ddl) in _INDEXES.items():
        row = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (name,)).fetchone()
        if row is not None:
            if row[:2] != ("index", table) or " ".join((row[2] or "").split()) != " ".join(ddl.split()):
                raise ValueError("existing History metadata index differs; never replace it automatically")
            existing.add(name)
    return existing


def _optional_mesh_schema(db):
    present = set()
    for table, ddl in (("ac_mesh_link_observations", _AC_MESH_LINK_DDL),
                       ("mr_mesh_link_observations", _MR_MESH_LINK_DDL),
                       ("mr_mesh_switch_history_facts", _MR_SWITCH_HISTORY_FACTS_DDL),
                       ("quick_ping_completion_evidence", _QUICK_PING_COMPLETION_EVIDENCE_DDL),
                       ("config_snapshot_facts", _CONFIG_SNAPSHOT_FACTS_DDL)):
        row = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (table,)).fetchone()
        if row is not None:
            if row[:2] != ("table", table) or " ".join((row[2] or "").split()) != " ".join(ddl.split()):
                raise ValueError("existing native Mesh-Link History schema differs from canonical capability")
            present.add(table)
    return present


def _logical_snapshot(db, site_id, *, kinds=None, exclude_empty_mr=False, exclude_empty_qp_proof=False):
    selected = _selected_tables(kinds) if kinds is not None else set()
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [(site_id, "history", _SCHEMA_VERSION)]:
        raise ValueError("History maintenance site/domain/schema differs from approval")
    if "quick_ping_facts" in selected:
        _verify_formal_quick_ping_schema(db, "history")
    if "heartbeat_facts" in selected:
        _verify_formal_heartbeat_schema(db)
    if "syslog_facts" in selected:
        _verify_formal_syslog_schema(db, "history")
    _syslog_reporter_role_schema_present(db)
    if "collection_history_index" in selected:
        _verify_collection_schema(db, "history")
    _index_state(db)
    optional = _optional_mesh_schema(db)
    omit_mr = (exclude_empty_mr and "mr_mesh_link_observations" in optional
               and db.execute("SELECT 1 FROM mr_mesh_link_observations LIMIT 1").fetchone() is None)
    omit_qp_proof = (exclude_empty_qp_proof and "quick_ping_completion_evidence" in optional
                     and db.execute("SELECT 1 FROM quick_ping_completion_evidence LIMIT 1").fetchone() is None)
    all_schema = tuple(db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name,tbl_name",
    ))
    if omit_mr and any(row[2] == "mr_mesh_link_observations" and row[:2] != ("table", "mr_mesh_link_observations")
                       for row in all_schema):
        raise ValueError("MR Mesh-Link optional schema contains unexpected dependent objects")
    if omit_qp_proof and any(row[2] == "quick_ping_completion_evidence" and row[:2] != ("table", "quick_ping_completion_evidence") and row[3] is not None
                             for row in all_schema):
        raise ValueError("Quick Ping completion evidence has unexpected dependent objects")
    schema = tuple(row for row in all_schema
                   if (kinds is None or row[1] not in _INDEXES)
                   and not (omit_mr and row[1] == "mr_mesh_link_observations")
                   and not (omit_qp_proof and row[2] == "quick_ping_completion_evidence"))
    tables = {name for kind, name, _, _ in schema if kind == "table"}
    if not selected <= tables or tables - _ORDER.keys() or any(kind not in {"table", "index"} for kind, *_ in schema):
        raise ValueError("unknown or incomplete formal V2 History schema; maintenance refused")
    # The precise caller capability determines the sole schema exclusion. All
    # other schema, user_version, rows and ID allocation records must match.
    version = db.execute("PRAGMA user_version").fetchone()[0]
    digest = sha256(_encode((version, schema)))
    counts = []
    for table in sorted(tables):
        digest.update(_encode(table))
        expression = f",{_HISTORY_RECEIVED_MS}" if table in selected and table in ("quick_ping_facts", "heartbeat_facts") else ""
        count = 0
        with closing(db.execute(f"SELECT *{expression} FROM {table} ORDER BY {_ORDER[table]}")) as rows:
            for row in rows:
                if expression:
                    if type(row[-1]) is not int or history_epoch_millis(row[9]) != row[-1]:
                        raise ValueError("History timestamp lacks an exact supported metadata index key")
                    row = row[:-1]
                if table == "syslog_facts" and table in selected and (type(row[8]) is not int or row[8] < 0):
                    raise ValueError("Syslog timestamp lacks an exact integer receive key")
                digest.update(_encode(row))
                count += 1
        counts.append((table, count))
    return HistoryLogicalSnapshot(digest.hexdigest(), tuple(counts), version)


def _snapshot(db, site_id, kinds):
    return _logical_snapshot(db, site_id, kinds=kinds)


@dataclass(frozen=True, slots=True)
class MrMeshHistorySnapshot:
    logical: HistoryLogicalSnapshot
    present: bool
    empty: bool


@dataclass(frozen=True, slots=True)
class MrMeshHistoryUpgradeResult:
    created: bool
    logical: HistoryLogicalSnapshot
    schema_version_before: int
    schema_version_after: int


def _mr_mesh_snapshot(db, site_id):
    present = "mr_mesh_link_observations" in _optional_mesh_schema(db)
    empty = not present or db.execute("SELECT 1 FROM mr_mesh_link_observations LIMIT 1").fetchone() is None
    # Include all existing schema and rows. Exclude only the single expected
    # empty capability table, never any prior MR observations or other indexes.
    logical = _logical_snapshot(db, site_id, exclude_empty_mr=True)
    return MrMeshHistorySnapshot(logical, present, empty)


def _integrity(db):
    if db.execute("PRAGMA integrity_check(1)").fetchall() != [("ok",)]:
        raise ValueError("History maintenance integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("History maintenance foreign-key check failed")


def read_history_logical_snapshot(site, kinds):
    """Verified backup/readback content, not a write authority."""
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _integrity(db)
        return _snapshot(db, site.site_id, kinds)


def _upgrade_history_indexes(site, history, kinds, *, backup, require_original_backup_bytes):
    """Called exclusively beneath operator-approved stopped native pins.

    Rollback-format database only. All validation before the first fixed DDL
    and again before COMMIT; cold verification after COMMIT. A failed cold
    verification is unconfirmed, not an automatic rollback or restore.
    """
    _selected_tables(kinds)
    if type(backup) is not HistoryLogicalSnapshot or not callable(require_original_backup_bytes):
        raise ValueError("independently verified History backup required")
    if not site.active() or history != site.directory / "history.sqlite3":
        raise PermissionError("History index upgrade is outside held site")
    _no_live_journals(history)
    desired = {_MAINTENANCE_KINDS[kind][1] for kind in kinds}
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",) or db.execute("PRAGMA synchronous").fetchone() != (2,):
            raise ValueError("History index maintenance requires FULL rollback-format SQLite")
        db.execute("BEGIN IMMEDIATE")
        try:
            _integrity(db)
            before = _snapshot(db, site.site_id, kinds)
            if before != backup:
                raise ValueError("current History contents differ from independently verified backup")
            schema_before = db.execute("PRAGMA schema_version").fetchone()[0]
            existing = _index_state(db)
            missing = tuple(sorted(desired - existing))
            if missing:
                # Physical bytes must match the stopped-source copy before any
                # first DDL. On an exact-index repeat the verified logical data,
                # not changed page layout, is the invariant; no writes needed.
                if require_original_backup_bytes() is not True:
                    raise ValueError("current History bytes differ from the stopped-source backup")
                for name in missing:
                    db.execute(_INDEXES[name][1])
                if _snapshot(db, site.site_id, kinds) != before:
                    raise ValueError("History logical data changed during index maintenance")
                _integrity(db)
            if _index_state(db) != existing | set(missing):
                raise ValueError("History index capabilities differ from approved changes")
            schema_after = db.execute("PRAGMA schema_version").fetchone()[0]
            if schema_after - schema_before != len(missing):
                raise ValueError("unexpected History schema generation change")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    _no_live_journals(history)
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _integrity(db)
        if (_snapshot(db, site.site_id, kinds) != before
                or _index_state(db) != existing | set(missing)
                or db.execute("PRAGMA schema_version").fetchone()[0] != schema_after):
            raise RuntimeError("History index maintenance cold verification unconfirmed; preserve backup")
    return HistoryIndexUpgradeResult(missing, before, schema_before, schema_after)


def read_mr_mesh_maintenance_snapshot(site):
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _integrity(db)
        return _mr_mesh_snapshot(db, site.site_id)


def _add_mr_mesh_history(site, history, *, backup, require_original_backup_bytes):
    return _add_optional_history_table(site, history, backup=backup,
        require_original_backup_bytes=require_original_backup_bytes, snapshot=_mr_mesh_snapshot,
        ddl=_MR_MESH_LINK_DDL)


def _add_optional_history_table(site, history, *, backup, require_original_backup_bytes, snapshot, ddl):
    """Fixed additive table under the existing independently held native maintenance lease."""
    if type(backup) is not MrMeshHistorySnapshot or not callable(require_original_backup_bytes):
        raise ValueError("independently verified optional native History backup required")
    if not site.active() or history != site.directory / "history.sqlite3":
        raise PermissionError("optional native History maintenance is outside held site")
    _no_live_journals(history)
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",) or db.execute("PRAGMA synchronous").fetchone() != (2,):
            raise ValueError("optional native History maintenance requires FULL rollback-format SQLite")
        db.execute("BEGIN IMMEDIATE")
        try:
            _integrity(db)
            before = snapshot(db, site.site_id)
            if before.logical != backup.logical or (backup.present and not before.present) or (
                before.present and not backup.present and not before.empty
            ):
                raise ValueError("optional native History contents differ from independently verified backup")
            schema_before = db.execute("PRAGMA schema_version").fetchone()[0]
            created = not before.present
            if created:
                if require_original_backup_bytes() is not True:
                    raise ValueError("optional native History bytes differ from stopped-source backup")
                db.execute(ddl)
            after = snapshot(db, site.site_id)
            if not after.present or after.logical != before.logical or (created and not after.empty):
                raise ValueError("History logical data changed during optional native additive maintenance")
            _integrity(db)
            schema_after = db.execute("PRAGMA schema_version").fetchone()[0]
            if schema_after - schema_before != int(created):
                raise ValueError("unexpected History schema generation change")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    _no_live_journals(history)
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _integrity(db)
        if (snapshot(db, site.site_id) != after
                or db.execute("PRAGMA schema_version").fetchone()[0] != schema_after):
            raise RuntimeError("optional native History cold verification unconfirmed; preserve stopped backup")
    return MrMeshHistoryUpgradeResult(created, before.logical, schema_before, schema_after)


def read_quick_ping_proof_maintenance_snapshot(site):
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _integrity(db)
        return _quick_ping_proof_snapshot(db, site.site_id)


def _quick_ping_proof_snapshot(db, site_id):
    _verify_formal_quick_ping_schema(db, "history")
    present = "quick_ping_completion_evidence" in _optional_mesh_schema(db)
    empty = not present or db.execute("SELECT 1 FROM quick_ping_completion_evidence LIMIT 1").fetchone() is None
    return MrMeshHistorySnapshot(_logical_snapshot(db, site_id, exclude_empty_qp_proof=True), present, empty)


def _add_quick_ping_proof_history(site, history, *, backup, require_original_backup_bytes):
    """Add only the empty proof table; never reconstruct old execution evidence."""
    return _add_optional_history_table(site, history, backup=backup,
        require_original_backup_bytes=require_original_backup_bytes, snapshot=_quick_ping_proof_snapshot,
        ddl=_QUICK_PING_COMPLETION_EVIDENCE_DDL)
