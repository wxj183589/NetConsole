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
from netconsole.repositories.v2_persistent_collection_tasks import _tasks_transaction


AC_MESH_LINK_HISTORY_SCHEMA = "AC_MESH_LINK_HISTORY_SCHEMA_V1"
MR_RADIO_STATISTICS_SCHEMA = "MR_RADIO_STATISTICS_SCHEMA_V1"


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


def _verify_stopped_backup(path, copy):
    _no_live_journals(path)
    _no_live_journals(copy)
    if (copy.resolve() == path.resolve() or not copy.is_file() or copy.is_symlink()
            or path.samefile(copy) or _digest(path) != _digest(copy)):
        raise ValueError("independent exact stopped backup required")
    with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
        _integrity(db, "main")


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


def _config_save_force_contracts():
    pairs = [(f._PRE_CONFIG_ADMISSION_DDL, f._PRE_CONFIG_HISTORY_DDL,
              f._CONFIG_SAVE_FORCE_PRE_ADMISSION_DDL, f._CONFIG_SAVE_FORCE_PRE_HISTORY_DDL)]
    pairs.extend(
        (prior_admission, prior_history, next_admission, next_history)
        for prior_admission, prior_history, next_admission, next_history in zip(
            (*f._COLLECTION_ADMISSION_VARIANTS, *f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS),
            (*f._COLLECTION_HISTORY_VARIANTS, *f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS),
            f._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS,
            f._CONFIG_SAVE_FORCE_HISTORY_VARIANTS,
        )
    )
    return tuple(pairs)


def _base_admission_sql(sql):
    """Identify a known DDL without discarding its configuration-write extension."""
    for prior_admission, _, extended_admission, _ in _config_save_force_contracts():
        if sql == _norm(extended_admission):
            return _norm(prior_admission), f._with_config_save_force
        if sql == _norm(f._with_mr_radio_statistics(extended_admission)):
            return _norm(prior_admission), lambda ddl: f._with_mr_radio_statistics(f._with_config_save_force(ddl))
    return sql, lambda ddl: ddl


def config_save_force_schema_upgrade_needed(site):
    if type(site) is not _ReadOnlySite or not site.active() or not {"tasks", "history"} <= set(site.domains):
        raise ValueError("CONFIG_SAVE_FORCE native Tasks/History lease required")
    with site.transaction_guard(), closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        f._verify_collection_schema(tasks, "tasks")
        f._verify_collection_schema(history, "history")
        admission_ddl = tasks.execute("SELECT sql FROM sqlite_schema WHERE name='collection_admissions'").fetchone()[0]
        history_ddl = history.execute("SELECT sql FROM sqlite_schema WHERE name='collection_history_index'").fetchone()[0]
        current = (_norm(admission_ddl), _norm(history_ddl))
        for prior_admission, prior_history, next_admission, next_history in _config_save_force_contracts():
            if current in {(_norm(next_admission), _norm(next_history)),
                           (_norm(f._with_mr_radio_statistics(next_admission)),
                            _norm(f._with_mr_radio_statistics(next_history)))}:
                return False
            if current == (_norm(prior_admission), _norm(prior_history)):
                return True
    raise ValueError("CONFIG_SAVE_FORCE Tasks/History schema contracts differ")


def require_config_save_force_schema(site):
    if config_save_force_schema_upgrade_needed(site):
        raise ValueError("CONFIG_SAVE_FORCE Tasks/History schema upgrade required")


def online_mr_session_schema_upgrade_needed(site):
    if type(site) is not _ReadOnlySite or not site.active() or "tasks" not in site.domains:
        raise ValueError("Online MR session Tasks lease required")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        f._verify_collection_schema(db, "tasks")
        f._verify_exact_table(db, "sessions", f._COLLECTION_SESSIONS_DDL, "Online MR collection Sessions")
        return not f._mr_online_session_schema_ready(db)


def require_online_mr_session_schema(site):
    if online_mr_session_schema_upgrade_needed(site):
        raise ValueError("Online MR session Tasks schema upgrade required")


def syslog_reporter_role_schema_upgrade_needed(site):
    if not site.active() or "history" not in site.domains:
        raise PermissionError("Syslog History lease required")
    with site.transaction_guard(), closing(site._open("history")) as db:
        f._verify_formal_syslog_schema(db, "history")
        return not f._syslog_reporter_role_schema_present(db)


def _ac_mesh_link_history_schema(db, site_id):
    from netconsole.repositories.v2_persistent_ac_mesh_link import _qualify

    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (site_id, "history", f._SCHEMA_VERSION),
    ]:
        raise ValueError("AC Mesh-Link History identity mismatch")
    f._verify_collection_schema(db, "history")
    objects = {name.casefold(): (kind, owner, sql) for name, kind, owner, sql in db.execute(
        """SELECT name,type,tbl_name,sql FROM sqlite_schema
           WHERE name COLLATE NOCASE IN ('ac_mesh_link_observations','ac_mesh_link_history_range')""",
    )}
    table = "ac_mesh_link_observations"
    range_index = objects.get("ac_mesh_link_history_range")
    if table in objects:
        _qualify(db, site_id)
    if range_index is not None and (table not in objects or range_index != ("index", table, f._AC_MESH_HISTORY_RANGE_DDL)):
        raise ValueError("AC Mesh-Link History range index differs from the V2 contract")
    return table in objects, range_index is not None


def ac_mesh_link_history_schema_upgrade_needed(site):
    if not site.active() or "history" not in site.domains:
        raise PermissionError("AC Mesh-Link History lease required")
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("BEGIN")
        return _ac_mesh_link_history_schema(db, site.site_id) != (True, True)


def _upgrade_stopped_ac_mesh_link_history_schema(site, *, backup_root, recheck_stopped):
    if (type(site) is not _ReadOnlySite or not site.active() or site.runtime_shared
            or "history" not in site.domains or not callable(recheck_stopped)):
        raise PermissionError("stopped AC Mesh-Link History maintenance required")
    history = site.directory / "history.sqlite3"
    backup = backup_root / history.name
    _verify_stopped_backup(history, backup)
    if recheck_stopped() is not True:
        raise PermissionError("stopped AC Mesh-Link History maintenance pin changed")
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, timeout=0)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("AC Mesh-Link History maintenance requires rollback-format SQLite")
        db.execute("BEGIN IMMEDIATE")
        if _digest(history) != _digest(backup):
            raise PermissionError("stopped AC Mesh-Link History source changed")
        table, range_index = _ac_mesh_link_history_schema(db, site.site_id)
        if range_index:
            raise ValueError("AC Mesh-Link History schema is already ready")
        if not table:
            db.execute(f._AC_MESH_LINK_DDL)
        db.execute(f._AC_MESH_HISTORY_RANGE_DDL)
        if _ac_mesh_link_history_schema(db, site.site_id) != (True, True):
            raise ValueError("AC Mesh-Link History schema differs after provisioning")
        _integrity(db, "main")
        if recheck_stopped() is not True:
            raise PermissionError("stopped AC Mesh-Link History maintenance pin changed before commit")
    if ac_mesh_link_history_schema_upgrade_needed(site):
        raise RuntimeError("AC Mesh-Link History schema cold verification unconfirmed")


def _upgrade_stopped_syslog_reporter_role_schema(site, *, backup_root, recheck_stopped):
    if (type(site) is not _ReadOnlySite or not site.active() or site.runtime_shared
            or "history" not in site.domains or not callable(recheck_stopped)):
        raise PermissionError("stopped Syslog History schema maintenance required")
    history = site.directory / "history.sqlite3"
    backup = backup_root / history.name
    _verify_stopped_backup(history, backup)
    if recheck_stopped() is not True:
        raise PermissionError("stopped Syslog History maintenance pin changed")
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, timeout=0)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("Syslog History maintenance requires rollback-format SQLite")
        db.execute("BEGIN IMMEDIATE")
        if _digest(history) != _digest(backup):
            raise PermissionError("stopped Syslog History source changed")
        if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
            (site.site_id, "history", f._SCHEMA_VERSION),
        ]:
            raise PermissionError("stopped Syslog History identity changed")
        f._verify_formal_syslog_schema(db, "history")
        if f._syslog_reporter_role_schema_present(db):
            raise ValueError("Syslog reporter role schema is already upgraded")
        db.execute(f._SYSLOG_REPORTER_ROLE_DDL)
        f._syslog_reporter_role_schema_present(db)
        _integrity(db, "main")
        if recheck_stopped() is not True:
            raise PermissionError("stopped Syslog History maintenance pin changed before commit")
    if syslog_reporter_role_schema_upgrade_needed(site):
        raise ValueError("Syslog reporter role schema readback unavailable")


def _upgrade_stopped_online_mr_session_schema(site, *, backup_root, recheck_stopped):
    if (type(site) is not _ReadOnlySite or not site.active() or site.runtime_shared
            or "tasks" not in site.domains or not callable(recheck_stopped)):
        raise PermissionError("stopped Online MR Tasks schema maintenance required")
    path = site.directory / "tasks.sqlite3"
    copy = backup_root / path.name
    _verify_stopped_backup(path, copy)
    if recheck_stopped() is not True:
        raise PermissionError("stopped Online MR session maintenance pin changed")
    with _tasks_transaction(site) as db:
        if _digest(path) != _digest(copy):
            raise PermissionError("stopped Online MR Tasks source changed")
        f._verify_exact_table(db, "sessions", f._COLLECTION_SESSIONS_DDL, "Online MR collection Sessions")
        if f._mr_online_session_schema_ready(db):
            raise ValueError("Online MR Tasks schema is already upgraded")
        for ddl in f._MR_ONLINE_SESSION_TABLES.values():
            db.execute(ddl)
        _integrity(db, "main")
        if recheck_stopped() is not True:
            raise PermissionError("stopped Online MR session maintenance pin changed before commit")
    require_online_mr_session_schema(site)


def _mr_radio_statistics_contract(db, schema, table, previous, current):
    row = db.execute(f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
    for before, after in zip(previous, current):
        if row and _norm(row[0]) in {_norm(before), _norm(after)}:
            ready = _norm(row[0]) == _norm(after)
            f._verify_exact_table(db, table, after if ready else before, "MR radio statistics", schema=schema)
            return ready, before, after
    raise ValueError("MR radio statistics requires an exact configuration-save Tasks/History schema")


def _mr_radio_statistics_history_stores(db, schema, *, ready):
    table = "mr_radio_statistics_facts"
    if ready:
        f._verify_exact_table(db, table, f._MR_RADIO_STATISTICS_FACTS_DDL, "MR radio statistics Facts", schema=schema)
    elif db.execute(f"SELECT 1 FROM {schema}.sqlite_schema WHERE name COLLATE NOCASE=?", (table,)).fetchone():
        raise ValueError("partially upgraded MR radio statistics History")


def mr_radio_statistics_schema_upgrade_needed(site):
    require_config_snapshot_schema(site)
    with site.transaction_guard(), closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        tasks_ready, tasks_before, _ = _mr_radio_statistics_contract(
            tasks, "main", "collection_admissions", f._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS,
            f._MR_RADIO_STATISTICS_ADMISSION_VARIANTS,
        )
        history_ready, history_before, _ = _mr_radio_statistics_contract(
            history, "main", "collection_history_index", f._CONFIG_SAVE_FORCE_HISTORY_VARIANTS,
            f._MR_RADIO_STATISTICS_HISTORY_VARIANTS,
        )
        if (tasks_ready != history_ready or f._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS.index(tasks_before)
                != f._CONFIG_SAVE_FORCE_HISTORY_VARIANTS.index(history_before)):
            raise ValueError("MR radio statistics Tasks/History schema contracts differ")
        _mr_radio_statistics_history_stores(history, "main", ready=history_ready)
        if not tasks_ready and f._mr_radio_statistics_dispatch_radio_schema_ready(tasks):
            raise ValueError("partially upgraded MR radio statistics Tasks")
        return not tasks_ready


def require_mr_radio_statistics_schema(site):
    if mr_radio_statistics_schema_upgrade_needed(site):
        raise ValueError("MR radio statistics requires stopped schema upgrade")


def upgrade_stopped_config_schema(site, *, backup_root, recheck_stopped, capability="CONFIG_SNAPSHOT_SCHEMA_V1"):
    """Require two independently copied exact stopped files before any DDL.

    All changed tables and both DBs are committed in one attached rollback
    transaction. Caller must hold native writer exclusion and recheck it before
    commit. A cold verification failure is not resolved by automatic restore.
    """
    if capability == AC_MESH_LINK_HISTORY_SCHEMA:
        return _upgrade_stopped_ac_mesh_link_history_schema(
            site, backup_root=backup_root, recheck_stopped=recheck_stopped,
        )
    if capability not in {"CONFIG_SNAPSHOT_SCHEMA_V1", "CONFIG_SAVE_FORCE_SCHEMA_V1", "MR_SWITCH_HISTORY_SCHEMA_V1",
                          "QUICK_PING_HISTORY_SCHEMA_V1", "MR_CHANNEL_BUSY_SCHEMA_V1",
                          "DEVICE_DIAGNOSTIC_SCHEMA_V1", "MR_MESH_LINK_CURRENT_SCHEMA_V1", MR_RADIO_STATISTICS_SCHEMA,
                          "MR_ONLINE_SESSION_SCHEMA_V1", "SYSLOG_REPORTER_ROLE_SCHEMA_V1"}:
        raise ValueError("unknown stopped collection capability")
    if capability == "SYSLOG_REPORTER_ROLE_SCHEMA_V1":
        return _upgrade_stopped_syslog_reporter_role_schema(
            site, backup_root=backup_root, recheck_stopped=recheck_stopped,
        )
    if capability == "MR_ONLINE_SESSION_SCHEMA_V1":
        return _upgrade_stopped_online_mr_session_schema(
            site, backup_root=backup_root, recheck_stopped=recheck_stopped,
        )
    if capability == "MR_MESH_LINK_CURRENT_SCHEMA_V1":
        return _upgrade_stopped_mr_mesh_current_schema(
            site, backup_root=backup_root, recheck_stopped=recheck_stopped,
        )
    save_force = capability == "CONFIG_SAVE_FORCE_SCHEMA_V1"
    switch = capability == "MR_SWITCH_HISTORY_SCHEMA_V1"
    quick_ping = capability == "QUICK_PING_HISTORY_SCHEMA_V1"
    channel_busy = capability == "MR_CHANNEL_BUSY_SCHEMA_V1"
    device_diagnostic = capability == "DEVICE_DIAGNOSTIC_SCHEMA_V1"
    radio_statistics = capability == MR_RADIO_STATISTICS_SCHEMA
    if (type(site) is not _ReadOnlySite or not site.active() or site.runtime_shared
            or not {"tasks", "history"} <= set(site.domains) or not callable(recheck_stopped)):
        raise PermissionError("stopped configuration schema maintenance required")
    domains = ("tasks", "history", "dynamic") if device_diagnostic else ("tasks", "history")
    paths = [site.directory / (domain + ".sqlite3") for domain in domains]
    copies = [backup_root / path.name for path in paths]
    for path, copy in zip(paths, copies):
        _verify_stopped_backup(path, copy)
    if recheck_stopped() is not True:
        raise PermissionError("stopped maintenance pin changed")
    with closing(sqlite3.connect(paths[0].as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("ATTACH DATABASE ? AS history_db", (paths[1].as_uri() + "?mode=rw",))
        if device_diagnostic:
            db.execute("ATTACH DATABASE ? AS dynamic_db", (paths[2].as_uri() + "?mode=rw",))
        schemas = (("main", "tasks"), ("history_db", "history"))
        if device_diagnostic:
            schemas += (("dynamic_db", "dynamic"),)
        for schema, domain in schemas:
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
            integrity_schemas = ("main", "history_db", "dynamic_db") if device_diagnostic else ("main", "history_db")
            for schema in integrity_schemas:
                _integrity(db, schema)
            # The switch-history capability extends the verified configuration
            # collector contract or the immediately preceding native contract.
            prior_admission_row = db.execute("SELECT sql FROM main.sqlite_schema WHERE name='collection_admissions'").fetchone()
            prior_admission_sql = None if prior_admission_row is None else _norm(prior_admission_row[0])
            prior_admission_sql, retain_save_force = (prior_admission_sql, lambda ddl: ddl) if save_force or radio_statistics else (
                _base_admission_sql(prior_admission_sql)
            )
            preconfig = prior_admission_sql == _norm(f._PRE_CONFIG_ADMISSION_DDL)
            save_force_prior = next((pair for pair in _config_save_force_contracts()
                                     if _norm(pair[0]) == prior_admission_sql), None) if save_force else None
            channel_busy_prior = {
                _norm(f._COLLECTION_ADMISSION_DDL): (f._COLLECTION_ADMISSION_DDL, f._COLLECTION_HISTORY_INDEX_DDL,
                    f._COLLECTION_CHANNEL_BUSY_ADMISSION_DDL, f._COLLECTION_CHANNEL_BUSY_HISTORY_INDEX_DDL),
                _norm(f._MR_SWITCH_HISTORY_ADMISSION_DDL): (f._MR_SWITCH_HISTORY_ADMISSION_DDL, f._MR_SWITCH_HISTORY_INDEX_DDL,
                    f._MR_SWITCH_CHANNEL_BUSY_ADMISSION_DDL, f._MR_SWITCH_CHANNEL_BUSY_HISTORY_INDEX_DDL),
                _norm(f._QUICK_PING_ADMISSION_DDL): (f._QUICK_PING_ADMISSION_DDL, f._QUICK_PING_HISTORY_INDEX_DDL,
                    f._QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL, f._QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL),
                _norm(f._MR_SWITCH_QUICK_PING_ADMISSION_DDL): (f._MR_SWITCH_QUICK_PING_ADMISSION_DDL, f._MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL,
                    f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL, f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL),
            }.get(prior_admission_sql)
            prior_mr_switch = prior_admission_sql in {_norm(f._MR_SWITCH_HISTORY_ADMISSION_DDL),
                _norm(f._MR_SWITCH_QUICK_PING_ADMISSION_DDL)}
            if channel_busy and channel_busy_prior is None:
                raise ValueError("Channel Busy requires an exact supported stopped collection schema")
            if not (save_force or channel_busy or switch or quick_ping or device_diagnostic or radio_statistics or preconfig):
                raise ValueError("configuration schema already present or not eligible")
            if save_force:
                if save_force_prior is None:
                    raise ValueError("configuration save requires an exact prior V2 Tasks/History schema")
                prior_admission, prior_history, new_admission, new_history = save_force_prior
            elif device_diagnostic:
                if preconfig:
                    prior_admission, prior_history = f._PRE_CONFIG_ADMISSION_DDL, f._PRE_CONFIG_HISTORY_DDL
                    new_admission, new_history = f._DEVICE_DIAGNOSTIC_ADMISSION_DDL, f._DEVICE_DIAGNOSTIC_HISTORY_INDEX_DDL
                else:
                    diagnostic_variant = next((index for index, ddl in enumerate(f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS)
                                               if _norm(ddl) == prior_admission_sql), None)
                    variant = next((index for index, ddl in enumerate(f._COLLECTION_ADMISSION_VARIANTS)
                                    if _norm(ddl) == prior_admission_sql), None)
                    if diagnostic_variant is not None:
                        prior_admission = f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[diagnostic_variant]
                        prior_history = f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[diagnostic_variant]
                        new_admission, new_history = prior_admission, prior_history
                    elif variant is None:
                        raise ValueError("device diagnostic requires an exact supported stopped collection schema")
                    else:
                        prior_admission = f._COLLECTION_ADMISSION_VARIANTS[variant]
                        prior_history = f._COLLECTION_HISTORY_VARIANTS[variant]
                        new_admission = f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[variant]
                        new_history = f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[variant]
            elif radio_statistics:
                tasks_ready, prior_admission, new_admission = _mr_radio_statistics_contract(
                    db, "main", "collection_admissions", f._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS,
                    f._MR_RADIO_STATISTICS_ADMISSION_VARIANTS,
                )
                history_ready, prior_history, new_history = _mr_radio_statistics_contract(
                    db, "history_db", "collection_history_index", f._CONFIG_SAVE_FORCE_HISTORY_VARIANTS,
                    f._MR_RADIO_STATISTICS_HISTORY_VARIANTS,
                )
                if (tasks_ready or history_ready or f._mr_radio_statistics_dispatch_radio_schema_ready(db)
                        or f._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS.index(prior_admission)
                        != f._CONFIG_SAVE_FORCE_HISTORY_VARIANTS.index(prior_history)):
                    raise ValueError("MR radio statistics requires matching pre-upgrade Tasks/History")
                _mr_radio_statistics_history_stores(db, "history_db", ready=False)
            elif channel_busy:
                prior_admission, prior_history, new_admission, new_history = channel_busy_prior
            else:
                prior_admission = (f._PRE_CONFIG_ADMISSION_DDL if preconfig else
                                   f._MR_SWITCH_HISTORY_ADMISSION_DDL if prior_mr_switch else f._COLLECTION_ADMISSION_DDL)
                prior_history = (f._PRE_CONFIG_HISTORY_DDL if preconfig else
                                 f._MR_SWITCH_HISTORY_INDEX_DDL if prior_mr_switch else f._COLLECTION_HISTORY_INDEX_DDL)
                new_admission = (f._MR_SWITCH_HISTORY_ADMISSION_DDL if switch else
                                 f._MR_SWITCH_QUICK_PING_ADMISSION_DDL if quick_ping and prior_mr_switch else
                                 f._QUICK_PING_ADMISSION_DDL if quick_ping else f._COLLECTION_ADMISSION_DDL)
                new_history = (f._MR_SWITCH_HISTORY_INDEX_DDL if switch else
                               f._MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL if quick_ping and prior_mr_switch else
                               f._QUICK_PING_HISTORY_INDEX_DDL if quick_ping else f._COLLECTION_HISTORY_INDEX_DDL)
            if not preconfig:
                f._verify_exact_table(db,"config_snapshot_facts",f._CONFIG_SNAPSHOT_FACTS_DDL,
                                      "existing configuration Facts",schema="history_db")
            if device_diagnostic and not preconfig:
                variant = next((index for index, ddl in enumerate(f._COLLECTION_ADMISSION_VARIANTS)
                                if _norm(ddl) == prior_admission_sql), None)
                if variant is None:
                    variant = next(index for index, ddl in enumerate(f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS)
                                   if _norm(ddl) == prior_admission_sql)
                if variant in {2, 3, 5, 7}:
                    f._verify_exact_table(db, "mr_mesh_switch_history_facts", f._MR_SWITCH_HISTORY_FACTS_DDL,
                                          "existing MR switch-history Facts", schema="history_db")
                if variant in {1, 3, 6, 7}:
                    f._verify_exact_table(db, "mr_channel_busy_facts", f._MR_CHANNEL_BUSY_FACTS_DDL,
                                          "existing Channel Busy Facts", schema="history_db")
                    busy_index = db.execute("SELECT sql FROM history_db.sqlite_schema WHERE type='index' AND name='mr_channel_busy_history_range'").fetchone()
                    if busy_index is None or _norm(busy_index[0]) != _norm(f._MR_CHANNEL_BUSY_RANGE_DDL):
                        raise ValueError("existing Channel Busy History range index differs")
            new_admission, new_history = retain_save_force(new_admission), retain_save_force(new_history)
            _rebuild(db, "main", "collection_admissions", retain_save_force(prior_admission), new_admission, {})
            _rebuild(db, "history_db", "collection_history_index", retain_save_force(prior_history), new_history, {
                         "collection_history_target_time": f._COLLECTION_HISTORY_LOOKUP_DDL,
                         "collection_history_raw_locator": f._COLLECTION_HISTORY_RAW_LOCATOR_DDL,
                     })
            if preconfig and not save_force:
                db.execute(f._CONFIG_SNAPSHOT_FACTS_DDL.replace("CREATE TABLE ", "CREATE TABLE history_db.", 1))
            if switch:
                db.execute(f._MR_SWITCH_HISTORY_FACTS_DDL.replace("CREATE TABLE ", "CREATE TABLE history_db.", 1))
                db.execute(f._MR_SWITCH_HISTORY_RANGE_DDL.replace("CREATE INDEX ", "CREATE INDEX history_db.", 1))
            if channel_busy:
                db.execute(f._MR_CHANNEL_BUSY_FACTS_DDL.replace("CREATE TABLE ", "CREATE TABLE history_db.", 1))
                db.execute(f._MR_CHANNEL_BUSY_RANGE_DDL.replace("CREATE INDEX ", "CREATE INDEX history_db.", 1))
            if radio_statistics:
                db.execute(f._MR_RADIO_STATISTICS_FACTS_DDL.replace("CREATE TABLE ", "CREATE TABLE history_db.", 1))
            if device_diagnostic:
                for schema, table, ddl in (("history_db", "device_software_version_facts", f._DEVICE_SOFTWARE_VERSION_FACTS_DDL),
                                           ("dynamic_db", "device_software_version_current", f._DEVICE_SOFTWARE_VERSION_CURRENT_DDL)):
                    existing = db.execute(f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
                    if existing is None:
                        db.execute(ddl.replace("CREATE TABLE ", f"CREATE TABLE {schema}.", 1))
                    elif existing != (ddl,):
                        raise ValueError("device software version schema is partially upgraded")
                heartbeat_before = db.execute(
                    "SELECT sql FROM dynamic_db.sqlite_schema WHERE type='table' AND name='heartbeat_current'",
                ).fetchone()
                f.upgrade_dynamic_heartbeat_optical_schema(db, schema="dynamic_db")
                heartbeat_facts = db.execute(
                    "SELECT 1 FROM history_db.sqlite_schema WHERE type='table' AND name='heartbeat_facts'",
                ).fetchone()
                if heartbeat_before is None and heartbeat_facts is not None:
                    db.execute(
                        """INSERT INTO dynamic_db.heartbeat_current(
                               device_id,address_id,role,source_id,generation_id,run_id,sequence,target,
                               received_at,probe_sequence,outcome,rtt_ms,timeout_ms,receipt_sha256)
                           SELECT device_id,address_id,role,source_id,generation_id,run_id,sequence,target,
                                  received_at,probe_sequence,outcome,rtt_ms,timeout_ms,receipt_sha256
                           FROM (
                               SELECT device_id,address_id,role,source_id,generation_id,run_id,sequence,target,
                                      received_at,probe_sequence,outcome,rtt_ms,timeout_ms,receipt_sha256,
                                      ROW_NUMBER() OVER (
                                          PARTITION BY device_id,address_id,role
                                          ORDER BY run_id DESC,sequence DESC
                                      ) AS current_rank
                               FROM history_db.heartbeat_facts
                           ) WHERE current_rank=1""",
                    )
            for schema in integrity_schemas:
                _integrity(db, schema)
            if not site.active() or recheck_stopped() is not True:
                raise PermissionError("stopped maintenance pin changed before commit")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    for path, domain in zip(paths, domains):
        _no_live_journals(path)
        with closing(site._open(domain)) as db:
            _integrity(db, "main")
            if domain == "tasks":
                f._verify_exact_table(db, "collection_admissions", new_admission, "cold configuration collector")
            elif domain == "history":
                f._verify_exact_table(db, "collection_history_index", new_history, "cold configuration collector")
            if domain == "history" and not (save_force and preconfig):
                f._verify_exact_table(db, "config_snapshot_facts", f._CONFIG_SNAPSHOT_FACTS_DDL, "configuration Facts")
                if device_diagnostic:
                    f._verify_exact_table(db, "device_software_version_facts", f._DEVICE_SOFTWARE_VERSION_FACTS_DDL,
                                          "device software version History Facts")
            if domain == "dynamic":
                f._verify_exact_table(db, "device_software_version_current", f._DEVICE_SOFTWARE_VERSION_CURRENT_DDL,
                                      "device software version Dynamic Current")
    if switch:
        require_mr_switch_history_schema(site)
    if quick_ping:
        require_quick_ping_history_schema(site)
    if channel_busy:
        require_channel_busy_schema(site)
    if radio_statistics:
        require_mr_radio_statistics_schema(site)
    if device_diagnostic:
        require_device_diagnostic_schema(site)


def _mr_mesh_history_schema(db, site_id):
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (site_id, "history", f._SCHEMA_VERSION),
    ]:
        raise ValueError("MR Mesh-Link History identity changed")
    table = "mr_mesh_link_observations"
    table_present = db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name COLLATE NOCASE=?", (table,),
    ).fetchone() is not None
    if table_present:
        f._verify_exact_table(db, table, f._MR_MESH_LINK_DDL, "MR Mesh-Link History observations")
    index = db.execute(
        "SELECT name,type,tbl_name,sql FROM sqlite_schema WHERE name COLLATE NOCASE='mr_mesh_link_history_range'",
    ).fetchone()
    if index is not None and (
        not table_present or index[:3] != ("mr_mesh_link_history_range", "index", table)
        or _norm(index[3]) != _norm(f._MR_MESH_HISTORY_RANGE_DDL)
    ):
        raise ValueError("MR Mesh-Link History range index differs from the V2 contract")
    return table_present, index is not None


def _mr_mesh_current_present(db, site_id, *, schema="main"):
    if db.execute(f"SELECT site_id,domain,version FROM {schema}.site_meta LIMIT 2").fetchall() != [
        (site_id, "dynamic", f._SCHEMA_VERSION),
    ]:
        raise ValueError("MR Mesh-Link Dynamic identity changed")
    table = "mr_mesh_link_current"
    present = db.execute(
        f"SELECT 1 FROM {schema}.sqlite_schema WHERE name COLLATE NOCASE=?", (table,),
    ).fetchone() is not None
    if present:
        f._verify_exact_table(db, table, f._MR_MESH_LINK_CURRENT_DDL, "MR Mesh-Link Dynamic Current",
                              schema=schema)
    return present


def _upgrade_stopped_mr_mesh_current_schema(site, *, backup_root, recheck_stopped):
    """Add only the MR Mesh-Link History and Dynamic tables to an exact stopped site."""
    if (type(site) is not _ReadOnlySite or not site.active() or site.runtime_shared
            or not {"history", "dynamic"} <= set(site.domains) or not callable(recheck_stopped)):
        raise PermissionError("stopped MR Mesh-Link Current maintenance required")

    history_path = site.directory / "history.sqlite3"
    dynamic_path = site.directory / "dynamic.sqlite3"
    backups = tuple((path, backup_root / path.name) for path in (history_path, dynamic_path))
    for path, copy in backups:
        _verify_stopped_backup(path, copy)
    if recheck_stopped() is not True:
        raise PermissionError("stopped MR Mesh-Link Current maintenance pin changed")

    with closing(sqlite3.connect(history_path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("ATTACH DATABASE ? AS dynamic_db", (dynamic_path.as_uri() + "?mode=rw",))
        for schema in ("main", "dynamic_db"):
            db.execute(f"PRAGMA {schema}.synchronous=FULL")
            if db.execute(f"PRAGMA {schema}.journal_mode").fetchone() != ("delete",):
                raise ValueError("MR Mesh-Link maintenance requires rollback-format SQLite")
        db.execute("BEGIN IMMEDIATE")
        try:
            for path, copy in backups:
                if _digest(path) != _digest(copy):
                    raise ValueError("MR Mesh-Link source changed after backup")
            _integrity(db, "main")
            _integrity(db, "dynamic_db")
            history_table, history_index = _mr_mesh_history_schema(db, site.site_id)
            current_present = _mr_mesh_current_present(db, site.site_id, schema="dynamic_db")
            if history_index and current_present:
                raise ValueError("MR Mesh-Link schema is already ready")
            if not history_table:
                db.execute(f._MR_MESH_LINK_DDL)
            if not history_index:
                db.execute(f._MR_MESH_HISTORY_RANGE_DDL)
            if not current_present:
                db.execute(f._MR_MESH_LINK_CURRENT_DDL.replace(
                    "CREATE TABLE ", "CREATE TABLE dynamic_db.", 1,
                ))
            _integrity(db, "main")
            _integrity(db, "dynamic_db")
            if not site.active() or recheck_stopped() is not True:
                raise PermissionError("stopped MR Mesh-Link Current pin changed before commit")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    for path, domain in ((history_path, "history"), (dynamic_path, "dynamic")):
        _no_live_journals(path)
        with closing(site._open(domain)) as cold:
            _integrity(cold, "main")
    require_mr_mesh_current_schema(site)
    return not current_present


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
                quick_ping = (f._QUICK_PING_ADMISSION_DDL if domain == "tasks" else f._QUICK_PING_HISTORY_INDEX_DDL)
                mr_quick_ping = (f._MR_SWITCH_QUICK_PING_ADMISSION_DDL if domain == "tasks"
                                 else f._MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL)
                channel_busy = (f._COLLECTION_CHANNEL_BUSY_ADMISSION_DDL if domain == "tasks"
                                else f._COLLECTION_CHANNEL_BUSY_HISTORY_INDEX_DDL)
                switch_channel_busy = (f._MR_SWITCH_CHANNEL_BUSY_ADMISSION_DDL if domain == "tasks"
                                       else f._MR_SWITCH_CHANNEL_BUSY_HISTORY_INDEX_DDL)
                quick_ping_channel_busy = (f._QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL if domain == "tasks"
                                           else f._QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL)
                mr_quick_ping_channel_busy = (f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL if domain == "tasks"
                                              else f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL)
                selected = f._collection_contract(
                    db, "main", table, ddl, ddl, extended, quick_ping, mr_quick_ping, channel_busy,
                    switch_channel_busy, quick_ping_channel_busy, mr_quick_ping_channel_busy,
                    *(f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS if domain == "tasks"
                      else f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS),
                    *(f._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS if domain == "tasks"
                      else f._CONFIG_SAVE_FORCE_HISTORY_VARIANTS),
                )
                f._verify_exact_table(db, table, selected, "configuration collection requires stopped schema upgrade")
                if domain == "history":
                    f._verify_exact_table(db, "config_snapshot_facts", f._CONFIG_SNAPSHOT_FACTS_DDL,
                                          "configuration collection Facts")


def require_mr_switch_history_schema(site):
    """Explicit capability: never upgrade a live selected site during collection."""
    require_config_snapshot_schema(site)
    with site.transaction_guard():
        for domain, table, ddl in (
            ("tasks","collection_admissions",f._MR_SWITCH_HISTORY_ADMISSION_DDL),
            ("history","collection_history_index",f._MR_SWITCH_HISTORY_INDEX_DDL),
        ):
            with closing(site._open(domain)) as db:
                extended = f._MR_SWITCH_QUICK_PING_ADMISSION_DDL if domain == "tasks" else f._MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL
                channel_busy = f._MR_SWITCH_CHANNEL_BUSY_ADMISSION_DDL if domain == "tasks" else f._MR_SWITCH_CHANNEL_BUSY_HISTORY_INDEX_DDL
                mr_quick_ping_channel_busy = f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL if domain == "tasks" else f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL
                selected = f._collection_contract(db,"main",table,ddl,ddl,extended,channel_busy,mr_quick_ping_channel_busy,
                    *(f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[index] if domain == "tasks"
                      else f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[index] for index in (2,3,5,7)),
                    *(f._with_config_save_force(base) for base in (ddl, extended, channel_busy, mr_quick_ping_channel_busy)),
                    *(f._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS[index + 8] if domain == "tasks"
                      else f._CONFIG_SAVE_FORCE_HISTORY_VARIANTS[index + 8] for index in (2,3,5,7)))
                f._verify_exact_table(db,table,selected,"MR switch-history requires stopped schema upgrade")
                if domain=="history":
                    f._verify_exact_table(db,"mr_mesh_switch_history_facts",f._MR_SWITCH_HISTORY_FACTS_DDL,"MR switch-history Facts")
                    row=db.execute("SELECT sql FROM sqlite_schema WHERE type='index' AND name='mr_mesh_switch_history_range'").fetchone()
                    if not row or _norm(row[0])!=_norm(f._MR_SWITCH_HISTORY_RANGE_DDL):
                        raise ValueError("MR switch-history range index absent")


def require_quick_ping_history_schema(site):
    """Require the separately approved shared Quick Ping Tasks/History contract."""
    require_config_snapshot_schema(site)
    with site.transaction_guard():
        for domain, table, standard, extended in (
            ("tasks","collection_admissions",f._QUICK_PING_ADMISSION_DDL,
             f._MR_SWITCH_QUICK_PING_ADMISSION_DDL),
            ("history","collection_history_index",f._QUICK_PING_HISTORY_INDEX_DDL,
             f._MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL),
        ):
            with closing(site._open(domain)) as db:
                row=db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?",(table,)).fetchone()
                channel_busy = f._QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL if domain == "tasks" else f._QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL
                mr_quick_ping_channel_busy = f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL if domain == "tasks" else f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL
                allowed={_norm(standard),_norm(extended),_norm(channel_busy),_norm(mr_quick_ping_channel_busy)}
                allowed.update(_norm(f._with_config_save_force(ddl)) for ddl in (standard,extended,channel_busy,mr_quick_ping_channel_busy))
                allowed.update(_norm(variants) for variants in (
                    f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[index] if domain == "tasks"
                    else f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[index] for index in (4,5,6,7)))
                allowed.update(_norm(variants) for variants in (
                    f._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS[index + 8] if domain == "tasks"
                    else f._CONFIG_SAVE_FORCE_HISTORY_VARIANTS[index + 8] for index in (4,5,6,7)))
                allowed.update(_norm(f._with_mr_radio_statistics(ddl)) for ddl in tuple(allowed))
                if row is None or _norm(row[0]) not in allowed:
                    raise ValueError("Quick Ping History requires stopped schema upgrade")


def require_channel_busy_schema(site):
    """Require the exact stopped-upgraded Tasks/History Channel Busy capability."""
    if type(site) is not _ReadOnlySite or not site.active():
        raise PermissionError("Channel Busy collection site not active")
    with site.transaction_guard():
        for domain, table, variants in (
            ("tasks", "collection_admissions", (f._COLLECTION_CHANNEL_BUSY_ADMISSION_DDL,
                f._MR_SWITCH_CHANNEL_BUSY_ADMISSION_DDL, f._QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
                f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
                f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[1], f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[3],
                f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[6], f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS[7])),
            ("history", "collection_history_index", (f._COLLECTION_CHANNEL_BUSY_HISTORY_INDEX_DDL,
                f._MR_SWITCH_CHANNEL_BUSY_HISTORY_INDEX_DDL, f._QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL,
                f._MR_SWITCH_QUICK_PING_CHANNEL_BUSY_HISTORY_INDEX_DDL,
                f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[1], f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[3],
                f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[6], f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[7])),
        ):
            with closing(site._open(domain)) as db:
                row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
                if row is None or _norm(row[0]) not in {
                    _norm(allowed) for ddl in variants for allowed in (
                        ddl, f._with_config_save_force(ddl), f._with_mr_radio_statistics(f._with_config_save_force(ddl)),
                    )
                }:
                    raise ValueError("Channel Busy requires stopped schema upgrade")
                if domain == "history":
                    f._verify_exact_table(db, "mr_channel_busy_facts", f._MR_CHANNEL_BUSY_FACTS_DDL,
                                          "Channel Busy Facts")
                    index = db.execute("SELECT sql FROM sqlite_schema WHERE type='index' AND name='mr_channel_busy_history_range'").fetchone()
                    if index is None or _norm(index[0]) != _norm(f._MR_CHANNEL_BUSY_RANGE_DDL):
                        raise ValueError("Channel Busy History range index absent")


def require_device_diagnostic_schema(site):
    """Require an exact native Tasks/History contract containing diagnostics."""
    require_config_snapshot_schema(site)
    with site.transaction_guard():
        for domain, table, variants in (
            ("tasks", "collection_admissions", f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS),
            ("history", "collection_history_index", f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS),
        ):
            with closing(site._open(domain)) as db:
                row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
                if row is None or _norm(row[0]) not in {
                    _norm(allowed) for ddl in variants for allowed in (
                        ddl, f._with_config_save_force(ddl), f._with_mr_radio_statistics(f._with_config_save_force(ddl)),
                    )
                }:
                    raise ValueError("Device Diagnostic requires stopped schema upgrade")
        for domain, table, ddl in (("history", "device_software_version_facts", f._DEVICE_SOFTWARE_VERSION_FACTS_DDL),
                                   ("dynamic", "device_software_version_current", f._DEVICE_SOFTWARE_VERSION_CURRENT_DDL)):
            with closing(site._open(domain)) as db:
                f._verify_exact_table(db, table, ddl, "Device Diagnostic software version projection")
        with closing(site._open("dynamic")) as db:
            f._verify_exact_table(db, "heartbeat_current", f._HEARTBEAT_CURRENT_DDL,
                                  "Heartbeat resident Current projection")
            f._verify_exact_table(db, "fit_ap_optical_current", f._FIT_AP_OPTICAL_DDL,
                                  "FIT-AP optical status projection")


def mr_mesh_current_schema_upgrade_needed(site):
    if type(site) is not _ReadOnlySite or not site.active() or not {"history", "dynamic"} <= set(site.domains):
        raise PermissionError("MR Mesh-Link Current requires an active native site")
    require_config_snapshot_schema(site)
    with site.transaction_guard():
        with closing(site._open("history")) as history:
            history.execute("BEGIN")
            history_ready = _mr_mesh_history_schema(history, site.site_id) == (True, True)
        with closing(site._open("dynamic")) as dynamic:
            dynamic.execute("BEGIN")
            current_ready = _mr_mesh_current_present(dynamic, site.site_id)
    return not (history_ready and current_ready)


def require_mr_mesh_current_schema(site):
    """Require an exact MR Mesh-Link History source and Dynamic Current projection."""
    if mr_mesh_current_schema_upgrade_needed(site):
        raise ValueError("MR Mesh-Link History or Dynamic Current schema is missing")
