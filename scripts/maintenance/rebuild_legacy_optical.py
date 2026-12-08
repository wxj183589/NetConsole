"""Reconstruct historical optical observations into an isolated site delta database."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory

from netconsole.core.database import OPTICAL_BOUNDED_SCHEMA
from netconsole.core.storage.optical_retention import _insert_history, _upsert_current, build_optical_projection
from netconsole.core.ap_identity.normalizers import normalize_mac_key
from scripts.maintenance.rebuild_site_facts import read_only
from scripts.maintenance.stage_rail_engineering import table_fingerprints


def number(value):
    try:
        n = Decimal(str(value).strip())
        return n.normalize() if n.is_finite() else None
    except InvalidOperation:
        return None


def observations(source, site, ledger):
    identities = {r["ap_uuid"]: r for r in source.execute("SELECT * FROM ap_entities")}
    grouped = defaultdict(list)
    for table in ("ac_fit_ap_optical_history", "ap_optical_history"):
        for record in source.execute(f"SELECT * FROM {table} ORDER BY id"):
            row = dict(record)
            entity = identities.get(row["ap_uuid"])
            sides = ("AP", "SWITCH") if table.startswith("ac_") else (str(row["side"]).upper(),)
            for side in sides:
                raw_hash = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                entry = {"table": table, "id": row["id"], "side": side, "source_sha256": raw_hash}
                ledger.append(entry)
                if side not in ("AP", "SWITCH"):
                    entry["decision"] = "unknown_side"
                    continue
                if not entity or (row.get("ac_device_uuid") and row["ac_device_uuid"] != entity["ac_device_uuid"]):
                    entry["decision"] = "identity_unverified"
                    continue
                if row.get("ap_mac") and normalize_mac_key(row["ap_mac"]) != normalize_mac_key(entity["ap_mac"]):
                    entry["decision"] = "identity_unverified"
                    continue
                if row.get("status", "success") != "success":
                    entry["decision"] = "failed_collection"
                    continue
                stamp = row["collected_at"]
                try:
                    datetime.fromisoformat(stamp)
                except (TypeError, ValueError):
                    entry["decision"] = "invalid_timestamp"
                    continue
                if side == "SWITCH" and (not normalize_mac_key(row.get("neighbor_mac")) or not row.get("neighbor_interface")):
                    entry["decision"] = "switch_endpoint_unverified"
                    continue
                rx = number(row.get("neighbor_rx_power") if side == "SWITCH" else row.get("rx_power"))
                tx = number(row.get("tx_power")) if side == "AP" else None
                if rx is None:
                    entry["decision"] = "no_numeric_rx"
                    continue
                payload = {key: row.get(key) for key in (
                    "ap_uuid", "ap_name", "ap_mac", "ac_device_uuid", "collect_run_uuid", "collected_at",
                    "neighbor_mac", "neighbor_interface", "neighbor_device_name", "optical_alarm_status"
                )}
                payload["source"] = table
                if side == "AP":
                    payload.update(rx_power=str(rx), tx_power=str(tx) if tx is not None else "")
                else:
                    payload["neighbor_rx_power"] = str(rx)
                projection = build_optical_projection(payload, site_id=site, side=side, now=stamp)
                entry.update(ap_uuid=row["ap_uuid"], collected_at=stamp)
                grouped[row["ap_uuid"], side, stamp].append((projection, entry))
    return grouped


def project(source, target, site):
    ledger = []
    grouped = observations(source, site, ledger)
    latest = {}
    first_seen = {}
    for (ap, side, stamp), values in sorted(grouped.items()):
        signatures = {(p["rx_dbm"], p["tx_dbm"]) for p, _ in values}
        endpoints = {(normalize_mac_key(json.loads(p["payload_json"]).get("neighbor_mac")), p["switch_interface"])
                     for p, _ in values} if side == "SWITCH" else set()
        if len(signatures) > 1 or len(endpoints) > 1:
            for _, entry in values:
                entry["decision"] = "conflicting_observation"
            continue
        p, primary = values[0]
        previous = latest.get((ap, side))
        first_seen.setdefault((ap, side), stamp)
        latest[ap, side] = p
        if previous is None or previous["state_fingerprint"] != p["state_fingerprint"]:
            _insert_history(target, p, previous_state_json=previous["state_json"] if previous else "{}", now=stamp)
            primary["decision"] = "history"
        else:
            primary["decision"] = "unchanged_observation"
        for _, entry in values[1:]:
            entry["decision"] = "corroborating_observation"
    for endpoint, projection in latest.items():
        _upsert_current(target, projection, now=projection["collected_at"])
        target.execute("UPDATE optical_current SET first_seen_at=? WHERE site_id=? AND ap_identity=? AND side=?",
                       (first_seen[endpoint], site, *endpoint))
    return ledger


def assemble_site(main_db: Path, site: str, evidence: Path) -> dict:
    """Fill an empty modern projection from the site's own audited legacy rows."""
    with closing(sqlite3.connect(main_db.as_uri() + "?mode=rw", uri=True)) as dst, dst:
        dst.row_factory = sqlite3.Row
        dst.execute("BEGIN IMMEDIATE")
        counts = {table: dst.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in
                  ("optical_current", "optical_history", "ac_fit_ap_optical_history", "ap_optical_history")}
        report = {"before": counts, "site": site}
        if counts["optical_current"] or counts["optical_history"]:
            report["decision"] = "preserved_existing_modern_projection"
        elif not (counts["ac_fit_ap_optical_history"] or counts["ap_optical_history"]):
            report["decision"] = "no_legacy_observations"
        else:
            ledger = project(dst, dst, site)
            report["decision"] = "reconstructed_from_site_legacy_rows"
            report["decisions"] = dict(Counter(f"{i['side']}/{i['decision']}" for i in ledger))
            evidence.mkdir(parents=True, exist_ok=True)
            with (evidence / f"{site}.jsonl").open("x", encoding="utf-8") as file:
                for entry in ledger:
                    file.write(json.dumps(entry) + "\n")
        report["after_by_side"] = {
            table: dict(dst.execute(f"SELECT side,count(*) FROM {table} GROUP BY side"))
            for table in ("optical_current", "optical_history")
        }
        return report


def rebuild(source_root: Path, output: Path, sites: list[str]) -> None:
    if output.exists():
        raise FileExistsError(output)
    if not sites or len(set(sites)) != len(sites) or any(s in ("", ".", "..") or Path(s).name != s for s in sites):
        raise ValueError("supply distinct site directory names")
    with TemporaryDirectory(prefix=".legacy-optical-", dir=output.parent) as temp:
        stage = Path(temp) / "data"
        stage.mkdir()
        summary = {}
        for site in sites:
            directory = stage / site
            directory.mkdir()
            path = source_root / "sites" / site / "db/devices.db"
            with closing(read_only(path)) as source, closing(sqlite3.connect(directory / "optical.db")) as dst, dst:
                source.row_factory = sqlite3.Row
                source.execute("BEGIN")
                for table in ("optical_current", "optical_history"):
                    if source.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                        raise ValueError(f"{site}: modern optical data requires explicit merge")
                dst.executescript(OPTICAL_BOUNDED_SCHEMA)
                dst.execute("BEGIN")
                ledger = project(source, dst, site)
                if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or dst.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError(f"{site}: failed database integrity check")
                counts = Counter((i["side"], i["decision"]) for i in ledger)
                summary[site] = {
                    "decisions": {"/".join(k): v for k, v in sorted(counts.items())},
                    "fingerprints": table_fingerprints(dst),
                    "source": str(path.resolve()),
                }
                with (directory / "source-decisions.jsonl").open("w", encoding="utf-8") as f:
                    for item in ledger:
                        f.write(json.dumps(item) + "\n")
        (stage / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("sites", nargs="+")
    args = parser.parse_args()
    output = args.output.resolve()
    if (Path(__file__).resolve().parents[3] / "test-data/NetConsole").resolve() not in output.parents:
        parser.error("choose an isolated workspace test-data/NetConsole output")
    rebuild(args.source_root, output, args.sites)


if __name__ == "__main__":
    main()
