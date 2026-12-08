"""Convert reviewed legacy fields in a fresh isolated database and retain reversible evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.maintenance.rebuild_site_facts import quote, read_only
from scripts.maintenance.stage_rail_engineering import table_fingerprints

OPERATION_FIELDS = (
    "operation_status",
    "operation_status_reason",
    "operation_status_updated_at",
    "operation_status_updated_by",
)


def convert(conn, archive, site):
    columns = {row[1]: row for row in conn.execute("PRAGMA table_info(devices)")}
    fields = [f for f in OPERATION_FIELDS if f in columns]
    if fields:
        if len(fields) != len(OPERATION_FIELDS):
            raise ValueError("partial legacy device classification")
        select = "device_uuid," + ",".join(fields)
        archive.execute(
            "CREATE TABLE operation_archive(device_uuid TEXT PRIMARY KEY, "
            + ",".join(f + " TEXT" for f in fields)
            + ")"
        )
        archive.executemany(
            "INSERT INTO operation_archive VALUES(?,?,?,?,?)",
            conn.execute(f"SELECT {select} FROM devices"),
        )
        for f in fields:
            for (name,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='devices'"
            ).fetchall():
                if f in [
                    r[2] for r in conn.execute(f"PRAGMA index_info({quote(name)})")
                ]:
                    ddl = conn.execute(
                        "SELECT sql FROM sqlite_master WHERE name=?", (name,)
                    ).fetchone()[0]
                    if not ddl:
                        raise ValueError("legacy field has a unique constraint")
                    archive.execute(
                        "INSERT INTO archived_indexes VALUES(?,?)", (name, ddl)
                    )
                    conn.execute(f"DROP INDEX {quote(name)}")
            conn.execute(f"ALTER TABLE devices DROP COLUMN {quote(f)}")
    legacy = "legacy-" + hashlib.sha256(site.encode()).hexdigest()[:12]
    past = conn.execute(
        "SELECT * FROM optical_current WHERE site_id=?", (legacy,)
    ).fetchall()
    history = conn.execute(
        "SELECT * FROM optical_history WHERE site_id=?", (legacy,)
    ).fetchall()
    if not past and not history:
        return
    live = {
        (r["ap_identity"], r["side"]): r
        for r in conn.execute("SELECT * FROM optical_current WHERE site_id=?", (site,))
    }

    def endpoint(row):
        key = (row["ap_identity"], row["side"])
        match = live.get(key)
        if (
            not match
            or not row["ap_uuid"]
            or row["ap_uuid"] != match["ap_uuid"]
            or not row["ap_mac_normalized"]
            or row["ap_mac_normalized"] != match["ap_mac_normalized"]
        ):
            raise ValueError("legacy optical identity mismatch")
        return match

    for row in past:
        if datetime.fromisoformat(row["collected_at"]) >= datetime.fromisoformat(
            endpoint(row)["collected_at"]
        ):
            raise ValueError("old optical reading does not predate canonical reading")
    for row in history:
        endpoint(row)
    if conn.execute(
        "SELECT 1 FROM optical_history old JOIN optical_history live USING(ap_identity,side,changed_at) WHERE old.site_id=? AND live.site_id=? LIMIT 1",
        (legacy, site),
    ).fetchone():
        raise ValueError("overlapping history timestamps need separate evidence")
    for table, records in (("optical_current", past), ("optical_history", history)):
        names = [c[1] for c in conn.execute(f"PRAGMA table_info({table})")]
        archive.execute(
            f"CREATE TABLE {table} (" + ",".join(quote(n) for n in names) + ")"
        )
        archive.executemany(
            f"INSERT INTO {table} VALUES (" + ",".join("?" for _ in names) + ")",
            records,
        )
    conn.execute("UPDATE optical_history SET site_id=? WHERE site_id=?", (site, legacy))
    conn.execute("DELETE FROM optical_current WHERE site_id=?", (legacy,))


def run(source: Path, output: Path, site: str, *, restore=False):
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as temp:
        dest = Path(temp) / "result"
        dest.mkdir()
        original = source / "devices.db" if restore else source
        with (
            closing(read_only(original)) as src,
            closing(sqlite3.connect(dest / "devices.db")) as conn,
        ):
            src.backup(conn)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN")
            if restore:
                with closing(read_only(source / "archive.db")) as archive:
                    meta = json.loads(
                        (source / "manifest.json").read_text(encoding="utf-8")
                    )
                    if (
                        meta["site"] != site
                        or meta["archive"] != table_fingerprints(archive)
                        or meta["after"] != table_fingerprints(conn)
                    ):
                        raise ValueError("restore source fingerprint/site mismatch")
                    # Recreate exact original layout, sequence, triggers and rows from the retained immutable input.
                    original_path = Path(meta["source"])
                    with closing(read_only(original_path)) as prior:
                        prior.execute("BEGIN")
                        if table_fingerprints(prior) != meta["before"]:
                            raise ValueError("retained source has changed")
                        conn.rollback()
                        prior.backup(conn)
                    if table_fingerprints(conn) != meta["before"]:
                        raise ValueError("restored database differs")
            else:
                before = table_fingerprints(conn)
                with closing(sqlite3.connect(dest / "archive.db")) as archive, archive:
                    archive.execute(
                        "CREATE TABLE archived_indexes(name TEXT PRIMARY KEY, ddl TEXT)"
                    )
                    convert(conn, archive, site)
                    report = {
                        "site": site,
                        "source": str(source.resolve()),
                        "before": before,
                        "after": table_fingerprints(conn),
                        "archive": table_fingerprints(archive),
                    }
                    (dest / "manifest.json").write_text(
                        json.dumps(report, ensure_ascii=False), encoding="utf-8"
                    )
            if (
                conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or conn.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("integrity check failed")
            conn.commit()
        dest.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("site")
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    allowed = (Path(__file__).resolve().parents[3] / "test-data/NetConsole").resolve()
    if allowed not in args.output.resolve().parents:
        parser.error("output must be isolated under workspace test-data/NetConsole")
    run(args.source, args.output.resolve(), args.site, restore=args.restore)


if __name__ == "__main__":
    main()
