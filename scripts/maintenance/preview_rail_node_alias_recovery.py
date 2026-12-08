"""Preview an exact-node engineering alias recovery using an in-memory SQLite slice."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path


def readonly(path: Path) -> sqlite3.Connection:
    path = path.resolve(strict=True)
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError(f"Non-empty WAL requires a quiescent snapshot: {path}")
    return sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)


def preview(source: sqlite3.Connection, target: sqlite3.Connection) -> dict:
    names_sql = "SELECT name_id, node_uid, name, name_type, source, valid_from, valid_to FROM rail_infra_node_name"
    nodes_sql = "SELECT node_uid, node_type, code, official_name FROM rail_infra_node"
    source_nodes = {row[0]: row for row in source.execute(nodes_sql)}
    target_nodes = {row[0]: row for row in target.execute(nodes_sql)}
    source_names = list(source.execute(names_sql + " ORDER BY name_id"))
    target_names = list(target.execute(names_sql))
    counts = Counter()
    with closing(sqlite3.connect(":memory:")) as staging:
        staging.execute("PRAGMA foreign_keys=ON")
        for table in ("rail_infra_node", "rail_infra_node_name"):
            schema = target.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
            staging.execute(schema)
        for sql, in target.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='rail_infra_node_name' AND sql IS NOT NULL"
        ):
            staging.execute(sql)
        staging.executemany("INSERT INTO rail_infra_node VALUES (?,?,?,?)", target_nodes.values())
        insert = "INSERT INTO rail_infra_node_name VALUES (?,?,?,?,?,?,?)"
        staging.executemany(insert, target_names)
        staging.commit()
        staging.execute("BEGIN")
        first_pass = {}
        for attempt in range(2):
            counts.clear()
            by_id = {row[0]: row for row in staging.execute(names_sql)}
            by_name = {row[1:4]: row for row in by_id.values()}
            for row in source_names:
                name_id, node_uid = row[:2]
                if node_uid not in target_nodes or target_nodes[node_uid] != source_nodes.get(node_uid):
                    counts["node_missing_or_changed"] += 1
                elif name_id in by_id:
                    counts["already_present" if by_id[name_id] == row else "identity_conflict"] += 1
                elif row[1:4] in by_name:
                    counts["name_conflict"] += 1
                else:
                    staging.execute(insert, row)
                    by_id[name_id] = row
                    by_name[row[1:4]] = row
                    counts["inserted"] += 1
            if attempt == 0:
                first_pass = dict(counts)
        after = staging.execute("SELECT COUNT(*) FROM rail_infra_node_name").fetchone()[0]
        integrity = staging.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        foreign_key_errors = len(staging.execute("PRAGMA foreign_key_check").fetchall())
        staging.rollback()
        rolled_back = set(staging.execute(names_sql)) == set(target_names)
    return {
        "source": len(source_names), "before": len(target_names), "after": after,
        "first_pass": first_pass, "second_pass": dict(counts), "integrity_ok": integrity,
        "foreign_key_errors": foreign_key_errors, "rolled_back": rolled_back,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    with closing(readonly(args.source)) as source, closing(readonly(args.target)) as target:
        result = preview(source, target)
    print(json.dumps(result, sort_keys=True))
    if not result["integrity_ok"] or result["foreign_key_errors"] or not result["rolled_back"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
