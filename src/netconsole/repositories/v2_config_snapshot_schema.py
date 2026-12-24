"""Stopped, independently backed-up CONFIG_SNAPSHOT V2 schema evolution.

Only the exact immediately preceding native V2 collector contract is eligible.
The caller owns the stopped site reservation and verified backup; nothing here
is a startup migration or permission to mutate a selected live site.
"""
from contextlib import closing
from hashlib import sha256
import sqlite3

from netconsole.repositories import v2_integer_foundation as f
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals


def _norm(sql):
    return " ".join(sql.split())


def _digest(path):
    result = sha256()
    with path.open("rb") as data:
        while part := data.read(1024 * 1024):
            result.update(part)
    return result.hexdigest()


def _integrity(db, schema):
    if db.execute(f"PRAGMA {schema}.integrity_check").fetchall() != [("ok",)]:
        raise ValueError("configuration schema integrity check failed")
    if db.execute(f"PRAGMA {schema}.foreign_key_check").fetchone() is not None:
        raise ValueError("configuration schema foreign key check failed")


def _objects(db, schema):
    return tuple(db.execute(
        f"SELECT type,name,tbl_name,sql FROM {schema}.sqlite_schema ORDER BY type,name",
    ))


def _rebuild(db, schema, table, previous, current, indexes):
    items = _objects(db, schema)
    f._verify_exact_table(db, table, previous, "previous native collector", schema=schema)
    related = {name: (kind, owner, sql) for kind, name, owner, sql in items if owner == table}
    # Refuse unknown objects rather than implicitly lose or rewrite them.
    own_auto = {name for name, (kind, _, sql) in related.items() if kind == "index" and sql is None}
    if set(related) != {table, *indexes, *own_auto}:
        raise ValueError("unsupported collector schema dependency")
    for name, ddl in indexes.items():
        if related[name][:2] != ("index", table) or _norm(related[name][2]) != _norm(ddl):
            raise ValueError("collector lookup index differs from exact prior schema")
    for kind, name, _, sql in items:
        if name == table or name in related:
            continue
        if kind in {"trigger", "view"} or (kind == "table" and sql and
                any(ref[2].lower() == table for ref in db.execute(f'PRAGMA {schema}.foreign_key_list("{name.replace(chr(34), chr(34)*2)}")'))):
            raise ValueError("dependent or unreviewed collector schema object")
    old = table + "__before_config"
    if any(name == old for _, name, _, _ in items):
        raise ValueError("configuration schema scratch name already exists")
    before = db.execute(f"SELECT count(*) FROM {schema}.{table}").fetchone()
    db.execute(f"ALTER TABLE {schema}.{table} RENAME TO {old}")
    db.execute(current.replace("CREATE TABLE ", f"CREATE TABLE {schema}.", 1))
    db.execute(f"INSERT INTO {schema}.{table} SELECT * FROM {schema}.{old}")
    if (db.execute(f"SELECT count(*) FROM {schema}.{table}").fetchone() != before
            or db.execute(f"SELECT * FROM {schema}.{old} EXCEPT SELECT * FROM {schema}.{table} LIMIT 1").fetchone()
            or db.execute(f"SELECT * FROM {schema}.{table} EXCEPT SELECT * FROM {schema}.{old} LIMIT 1").fetchone()):
        raise ValueError("configuration schema row comparison failed")
    db.execute(f"DROP TABLE {schema}.{old}")
    for ddl in indexes.values():
        db.execute(ddl.replace("CREATE INDEX ", f"CREATE INDEX {schema}.", 1))
    f._verify_exact_table(db, table, current, "current native collector", schema=schema)


def upgrade_stopped_config_schema(site, *, backup_root, recheck_stopped):
    """Require two independently copied exact stopped files before any DDL.

    All changed tables and both DBs are committed in one attached rollback
    transaction. Caller must hold native writer exclusion and recheck it before
    commit. A cold verification failure is not resolved by automatic restore.
    """
    if (type(site) is not _ReadOnlySite or not site.active() or site.runtime_shared
            or not {"tasks", "history"} <= set(site.domains) or not callable(recheck_stopped)):
        raise PermissionError("stopped configuration schema maintenance required")
    paths = [site.directory / (domain + ".sqlite3") for domain in ("tasks", "history")]
    copies = [backup_root / path.name for path in paths]
    for path, copy in zip(paths, copies):
        _no_live_journals(path)
        _no_live_journals(copy)
        if (copy.resolve() == path.resolve() or not copy.is_file() or copy.is_symlink()
                or path.samefile(copy) or _digest(path) != _digest(copy)):
            raise ValueError("independent exact stopped backup required")
        with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
            _integrity(db, "main")
    if recheck_stopped() is not True:
        raise PermissionError("stopped maintenance pin changed")
    with closing(sqlite3.connect(paths[0].as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("ATTACH DATABASE ? AS history_db", (paths[1].as_uri() + "?mode=rw",))
        for schema, domain in (("main", "tasks"), ("history_db", "history")):
            db.execute(f"PRAGMA {schema}.synchronous=FULL")
            if (db.execute(f"PRAGMA {schema}.journal_mode").fetchone() != ("delete",)
                    or db.execute(f"SELECT site_id,domain,version FROM {schema}.site_meta LIMIT 2").fetchall()
                       != [(site.site_id, domain, f._SCHEMA_VERSION)]):
                raise ValueError("configuration schema site or journal mode mismatch")
        db.execute("BEGIN IMMEDIATE")
        try:
            for path, copy in zip(paths, copies):
                if _digest(path) != _digest(copy):
                    raise ValueError("source changed after backup")
            for schema in ("main", "history_db"):
                _integrity(db, schema)
            _rebuild(db, "main", "collection_admissions", f._PRE_CONFIG_ADMISSION_DDL,
                     f._COLLECTION_ADMISSION_DDL, {})
            _rebuild(db, "history_db", "collection_history_index", f._PRE_CONFIG_HISTORY_DDL,
                     f._COLLECTION_HISTORY_INDEX_DDL, {
                         "collection_history_target_time": f._COLLECTION_HISTORY_LOOKUP_DDL,
                         "collection_history_raw_locator": f._COLLECTION_HISTORY_RAW_LOCATOR_DDL,
                     })
            db.execute(f._CONFIG_SNAPSHOT_FACTS_DDL.replace("CREATE TABLE ", "CREATE TABLE history_db.", 1))
            for schema in ("main", "history_db"):
                _integrity(db, schema)
            if not site.active() or recheck_stopped() is not True:
                raise PermissionError("stopped maintenance pin changed before commit")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    for path, domain in zip(paths, ("tasks", "history")):
        _no_live_journals(path)
        with closing(site._open(domain)) as db:
            _integrity(db, "main")
            table, ddl = (("collection_admissions", f._COLLECTION_ADMISSION_DDL) if domain == "tasks"
                          else ("collection_history_index", f._COLLECTION_HISTORY_INDEX_DDL))
            f._verify_exact_table(db, table, ddl, "cold configuration collector")
            if domain == "history":
                f._verify_exact_table(db, "config_snapshot_facts", f._CONFIG_SNAPSHOT_FACTS_DDL, "configuration Facts")


def require_config_snapshot_schema(site):
    """Fail before credential/Raw allocation on a not-yet-upgraded native site."""
    if type(site) is not _ReadOnlySite or not site.active():
        raise PermissionError("configuration collection site not active")
    with site.transaction_guard():
        for domain, table, ddl in (
            ("tasks", "collection_admissions", f._COLLECTION_ADMISSION_DDL),
            ("history", "collection_history_index", f._COLLECTION_HISTORY_INDEX_DDL),
        ):
            with closing(site._open(domain)) as db:
                extended = (f._MR_SWITCH_HISTORY_ADMISSION_DDL if domain == "tasks" else f._MR_SWITCH_HISTORY_INDEX_DDL)
                selected = f._collection_contract(db, "main", table, ddl, ddl, extended)
                f._verify_exact_table(db, table, selected, "configuration collection requires stopped schema upgrade")
                if domain == "history":
                    f._verify_exact_table(db, "config_snapshot_facts", f._CONFIG_SNAPSHOT_FACTS_DDL,
                                          "configuration collection Facts")
