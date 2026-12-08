"""Reconcile optical current in explicitly isolated site candidates."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path, PureWindowsPath

from netconsole.adapters.h3c.h3c_optical_parser import parse_optical_repository
from netconsole.core.storage.optical_retention import (
    build_optical_projection,
    upsert_optical_current_and_history,
)
from netconsole.parsers.zte.zxr10 import parse_optical_summary, parse_optical_detail
from netconsole.utils.interface_normalize import normalize_interface_name


def numeric(value):
    match = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*(?:dBm)?\s*", str(value), re.I)
    return Decimal(match[1]) if match else None


def evidence_paths(root: Path, site: str, reference: str):
    parts = PureWindowsPath(reference).parts
    if "sites" in parts:
        pos = parts.index("sites")
        if parts[pos + 1 : pos + 2] != (site,):
            return []
        parts = parts[pos + 2 :]
    if not parts or parts[0] != "files" or ".." in parts:
        return []
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root):
        return []
    if path.is_file():
        return [path]
    return [
        candidate
        for name in ("optical-brief.txt", "optical-detail.txt")
        if (candidate := path / name).is_file()
        and candidate.resolve().is_relative_to(root)
    ]


@lru_cache(maxsize=256)
def parse_raw(path: Path):
    text = path.read_bytes()
    try:
        raw = text.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw = text.decode("gb18030", errors="replace")
    return [
        *parse_optical_repository(raw),
        *(parse_optical_summary(raw).value or []),
        parse_optical_detail(raw).value or {},
    ]


def matching_raw(paths, interface, power):
    key = normalize_interface_name(interface).casefold()
    return next(
        (
            path
            for path in paths
            if any(
                normalize_interface_name(item.get("interface_name")).casefold() == key
                and numeric(item.get("rx_power")) == power
                for item in parse_raw(path)
            )
        ),
        None,
    )


def valid_time(value):
    try:
        return bool(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return False


def reconcile(database, raw_root, site, manifest, original=None):
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        current_columns = tuple(
            row["name"]
            for row in conn.execute("PRAGMA table_info(optical_current)")
            if row["name"] != "id"
        )
        current = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM optical_current WHERE site_id=?", (site,)
            )
        ]
        live_keys = {(row["ap_identity"], row["side"]) for row in current}
        if original is not None:
            current += [
                entry["row"]
                for line in original.read_text(encoding="utf-8").splitlines()
                if (entry := json.loads(line)).get("row") is not None
                and entry["row"].get("site_id") == site
                and (entry["row"]["ap_identity"], entry["row"]["side"]) not in live_keys
            ]
        with manifest.open("x", encoding="utf-8") as audit:
            for row in current:
                audit.write(
                    json.dumps(
                        {"table": "optical_current", "row": row}, ensure_ascii=False
                    )
                    + "\n"
                )
        summaries = Counter()
        for row in current:
            if row["side"] == "SWITCH":
                device = row.get("switch_device_id")
                port = normalize_interface_name(row.get("switch_interface"))
                if (
                    device
                    and port
                    and row["ap_identity"] == f"switch:{device}:{port.casefold()}"
                ):
                    evidence = conn.execute(
                        """SELECT o.rx_power FROM device_optical_modules o
                        JOIN devices d USING(device_uuid) JOIN collect_runs r USING(collect_run_uuid)
                        WHERE o.site_id=? AND o.device_uuid=? AND lower(o.interface_name)=?
                        AND o.collected_at=? AND upper(d.device_type)='SW'
                        AND r.collect_type IN ('device_details','trackside_switch_optical')
                        AND r.status IN ('success','partial_success')""",
                        (site, device, port.casefold(), row["collected_at"]),
                    ).fetchall()
                    reading = numeric(row["rx_dbm"])
                    if (
                        valid_time(row["collected_at"])
                        and reading is not None
                        and len(evidence) == 1
                        and numeric(evidence[0][0]) == reading
                    ):
                        summaries["SWITCH_RETAINED"] += 1
                        continue
                reason = "LEGACY_SWITCH_WITHOUT_STABLE_ENDPOINT"
            else:
                direct = conn.execute(
                    """SELECT a.raw_log_path, a.interface_name, a.rx_power, a.id, a.collect_run_uuid
                    FROM ac_fit_ap_optical a
                    JOIN collect_runs r USING(collect_run_uuid)
                    JOIN ac_fit_ap_resources p ON p.ap_uuid=a.ap_uuid AND p.ac_device_uuid=a.ac_device_uuid
                    WHERE a.ap_uuid=? AND a.collected_at=? AND a.status='success'
                    AND a.source='ap_optical_diag' AND r.collect_type='fit_ap_optical'
                    AND r.status IN ('success','partial_success')""",
                    (row["ap_uuid"], row["collected_at"]),
                ).fetchall()
                power = numeric(row["rx_dbm"])
                if (
                    len(direct) == 1
                    and power is not None
                    and valid_time(row["collected_at"])
                ):
                    reference, interface, direct_power, direct_id, run_id = direct[0]
                    if (
                        row["ap_identity"] == row["ap_uuid"]
                        and normalize_interface_name(interface)
                        and numeric(direct_power) == power
                    ):
                        raw = matching_raw(
                            evidence_paths(raw_root, site, reference or ""),
                            interface,
                            power,
                        )
                        reason = (
                            "AP_RETAINED_RAW_REPLAYED"
                            if raw
                            else "AP_RETAINED_RAW_UNAVAILABLE"
                        )
                        fields = tuple(
                            field for field in current_columns if field in row
                        )
                        if "endpoint_id" in row:
                            row["endpoint_id"] = row["ap_uuid"]
                        placeholders = ", ".join("?" for _ in fields)
                        conn.execute(
                            f"INSERT INTO optical_current ({', '.join(fields)}) VALUES ({placeholders}) "
                            "ON CONFLICT(site_id, ap_identity, side) DO NOTHING",
                            [row[field] for field in fields],
                        )
                        if "endpoint_id" in row:
                            conn.execute(
                                """UPDATE optical_current SET endpoint_id=ap_uuid
                                WHERE site_id=? AND ap_identity=? AND side='AP'
                                AND collected_at=? AND ap_uuid=? AND (endpoint_id IS NULL OR endpoint_id='')""",
                                (
                                    site,
                                    row["ap_identity"],
                                    row["collected_at"],
                                    row["ap_uuid"],
                                ),
                            )
                        summaries[reason] += 1
                        with manifest.open("a", encoding="utf-8") as audit:
                            audit.write(
                                json.dumps(
                                    {
                                        "table": "optical_current",
                                        "id": row["id"],
                                        "reason": reason,
                                        "direct_id": direct_id,
                                        "collect_run_uuid": run_id,
                                    }
                                )
                                + "\n"
                            )
                        continue
                reason = "AP_RAW_MEASUREMENT_UNVERIFIED"
            conn.execute(
                "DELETE FROM optical_current WHERE site_id=? AND ap_identity=? AND side=?",
                (site, row["ap_identity"], row["side"]),
            )
            summaries[reason] += 1
            with manifest.open("a", encoding="utf-8") as audit:
                audit.write(
                    json.dumps(
                        {"table": "optical_current", "id": row["id"], "reason": reason}
                    )
                    + "\n"
                )

        # Raw device facts can rebuild an independent switch endpoint, never an inferred AP binding.
        device_facts = conn.execute(
            """SELECT o.*, d.name FROM device_optical_modules o
            JOIN devices d USING(device_uuid) JOIN collect_runs r USING(collect_run_uuid)
            WHERE o.site_id=? AND upper(d.device_type)='SW'
            AND r.collect_type IN ('device_details','trackside_switch_optical')
            AND r.status IN ('success','partial_success')""",
            (site,),
        )
        with manifest.open("a", encoding="utf-8") as audit:
            for fact in device_facts:
                fact = dict(fact)
                power = numeric(fact["rx_power"])
                port = normalize_interface_name(fact["interface_name"])
                paths = evidence_paths(raw_root, site, fact["raw_log_path"] or "")
                raw = None
                if power is not None and port and valid_time(fact["collected_at"]):
                    raw = matching_raw(paths, port, power)
                if (
                    power is not None
                    and port
                    and valid_time(fact["collected_at"])
                    and fact["status"] not in {"no_module", "failed", "offline"}
                    and (not paths or raw)
                ):
                    endpoint = f"switch:{fact['device_uuid']}:{port.casefold()}"
                    existing = conn.execute(
                        "SELECT collected_at, rx_dbm, tx_dbm FROM optical_current WHERE site_id=? AND ap_identity=? AND side='SWITCH'",
                        (site, endpoint),
                    ).fetchone()
                    if existing and existing["collected_at"] > fact["collected_at"]:
                        summaries["SWITCH_NEWER_RETAINED"] += 1
                        continue
                    payload = {
                        "switch_device_id": fact["device_uuid"],
                        "switch_interface": port,
                        "switch_name": fact["name"],
                        "switch_collected_at": fact["collected_at"],
                        "switch_rx_power": fact["rx_power"],
                        "switch_tx_power": fact["tx_power"]
                        if numeric(fact["tx_power"]) is not None
                        else None,
                        "source": "switch_raw_replay"
                        if raw
                        else "switch_registered_snapshot",
                        "raw_log_path": str(raw.relative_to(raw_root)) if raw else "",
                        "collect_run_uuid": fact["collect_run_uuid"],
                    }
                    if existing and existing["collected_at"] == fact["collected_at"]:
                        if (
                            numeric(existing["rx_dbm"]) == power
                            and not existing["tx_dbm"]
                            and payload["switch_tx_power"] is not None
                        ):
                            projection = build_optical_projection(
                                payload,
                                site_id=site,
                                side="SWITCH",
                                now=fact["collected_at"],
                            )
                            conn.execute(
                                """UPDATE optical_current SET tx_dbm=?, state_json=?, state_fingerprint=?
                                WHERE site_id=? AND ap_identity=? AND side='SWITCH'""",
                                (
                                    projection["tx_dbm"],
                                    projection["state_json"],
                                    projection["state_fingerprint"],
                                    site,
                                    endpoint,
                                ),
                            )
                        else:
                            projection = dict(existing)
                    else:
                        projection = upsert_optical_current_and_history(
                            conn,
                            payload,
                            site_id=site,
                            side="SWITCH",
                            now=fact["collected_at"],
                        )
                    reason = (
                        (
                            "SWITCH_REBUILT_RAW"
                            if raw
                            else "SWITCH_REBUILT_RAW_UNAVAILABLE"
                        )
                        if projection
                        else "SWITCH_NOT_ELIGIBLE"
                    )
                else:
                    reason = "SWITCH_RAW_MEASUREMENT_UNVERIFIED"
                summaries[reason] += 1
                audit.write(
                    json.dumps(
                        {
                            "table": "device_optical_modules",
                            "id": fact["id"],
                            "reason": reason,
                            "raw": str(raw.relative_to(raw_root)) if raw else None,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        if (
            conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or conn.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("candidate SQLite validation failed")
    return dict(summaries)


def restore_previous(database, site, manifest):
    """Recover the latest distinct state with independently registered same-side evidence."""
    counts = Counter()
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        current = {
            (row["side"], row["ap_identity"]): row
            for row in conn.execute(
                "SELECT * FROM optical_current WHERE site_id=?", (site,)
            )
        }
        ap_owners = {}
        for ap, ac in conn.execute(
            "SELECT ap_uuid, ac_device_uuid FROM ac_fit_ap_resources"
        ):
            ap_owners.setdefault(ap, set()).add(ac)
        ap_runs = {
            row[0]
            for row in conn.execute(
                "SELECT collect_run_uuid FROM collect_runs WHERE collect_type='fit_ap_optical' "
                "AND status IN ('success','partial_success')"
            )
        }
        options = {}

        def consider(side, identity, record, state, origin):
            counts[f"{side}_verified"] += 1
            now = current.get((side, identity))
            if (
                not now
                or now["endpoint_id"] != identity
                or not valid_time(record["collected_at"])
            ):
                return
            if (now["previous_collected_at"] or "") or record["collected_at"] >= now[
                "collected_at"
            ]:
                return
            counts[f"{side}_earlier"] += 1
            if (
                all(
                    numeric(state[key]) == numeric(now[key])
                    for key in ("rx_dbm", "tx_dbm")
                )
                and state["status"] == now["status"]
            ):
                return
            counts[f"{side}_distinct"] += 1
            key = (side, identity)
            prior = options.get(key)
            if prior is None or record["collected_at"] > prior[0]:
                options[key] = (
                    record["collected_at"],
                    state,
                    origin,
                    record["id"],
                    False,
                )
            elif record["collected_at"] == prior[0] and prior[1] != state:
                options[key] = (*prior[:4], True)

        for row in conn.execute(
            "SELECT * FROM optical_history WHERE site_id=?", (site,)
        ):
            side = row["side"]
            counts[f"legacy_{side}_rows"] += 1
            if side != "AP" or row["source"] != "ap_optical_diag":
                continue
            payload = json.loads(row["payload_json"] or "{}")
            state = json.loads(row["state_json"] or "{}")
            identity = row["ap_identity"]
            if (
                not identity
                or row["ap_uuid"] != identity
                or payload.get("ap_uuid") != identity
                or ap_owners.get(identity) != {payload.get("ac_device_uuid")}
                or payload.get("collect_run_uuid") not in ap_runs
                or payload.get("status") != "success"
                or payload.get("collected_at") != row["collected_at"]
                or not normalize_interface_name(payload.get("interface_name"))
                or numeric(row["rx_dbm"]) is None
                or numeric(row["rx_dbm"]) != numeric(payload.get("rx_power"))
                or numeric(row["tx_dbm"]) != numeric(payload.get("tx_power"))
                or any(
                    state.get(field) != row[field]
                    for field in ("rx_dbm", "tx_dbm", "status")
                )
            ):
                continue
            consider("AP", identity, row, state, "optical_history")

        for row in conn.execute(
            """SELECT o.* FROM device_optical_modules_history o
            JOIN devices d USING(device_uuid) JOIN collect_runs r USING(collect_run_uuid)
            WHERE o.site_id=? AND upper(d.device_type)='SW'
            AND r.collect_type IN ('device_details','trackside_switch_optical')
            AND r.status IN ('success','partial_success')""",
            (site,),
        ):
            counts["switch_device_history_registered"] += 1
            port = normalize_interface_name(row["interface_name"])
            if not (
                row["device_uuid"]
                and port
                and valid_time(row["collected_at"])
                and numeric(row["rx_power"]) is not None
                and row["status"] not in {"no_module", "failed", "offline"}
            ):
                continue
            identity = f"switch:{row['device_uuid']}:{port.casefold()}"
            projection = build_optical_projection(
                {
                    "switch_device_id": row["device_uuid"],
                    "switch_interface": port,
                    "switch_rx_power": row["rx_power"],
                    "switch_tx_power": row["tx_power"],
                    "switch_collected_at": row["collected_at"],
                },
                site_id=site,
                side="SWITCH",
                now=row["collected_at"],
            )
            state = json.loads(projection["state_json"])
            consider("SWITCH", identity, row, state, "device_optical_modules_history")

        with manifest.open("x", encoding="utf-8") as audit:
            for (side, identity), (
                at,
                state,
                table,
                row_id,
                conflict,
            ) in options.items():
                if conflict:
                    counts[f"{side}_conflict"] += 1
                    continue
                conn.execute(
                    """UPDATE optical_current SET previous_collected_at=?, previous_state_json=?
                    WHERE site_id=? AND side=? AND ap_identity=? AND COALESCE(previous_collected_at,'')=''""",
                    (at, json.dumps(state, sort_keys=True), site, side, identity),
                )
                counts[f"{side}_restored"] += 1
                audit.write(
                    json.dumps(
                        {
                            "site": site,
                            "side": side,
                            "endpoint": identity,
                            "table": table,
                            "row_id": row_id,
                            "collected_at": at,
                            "state": state,
                        }
                    )
                    + "\n"
                )
        if (
            conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or conn.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("candidate SQLite validation failed")
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", choices=("hzdt-09", "hzl10"))
    parser.add_argument("--previous", action="store_true")
    args = parser.parse_args()
    base = Path(__file__).resolve().parents[3] / "test-data" / "NetConsole"
    raw_root = (base / "v124-final-root-candidate" / "sites" / args.site).resolve()
    target = base / "v124-hangzhou-final"
    database = target / "sites" / args.site / "db" / "devices.db"
    if database.resolve() != database or not database.is_file():
        raise SystemExit("candidate unavailable or redirected")
    if args.previous:
        print(
            json.dumps(
                restore_previous(
                    database, args.site, target / f"{args.site}-optical-previous.jsonl"
                )
            )
        )
        raise SystemExit(0)
    original = target / f"{args.site}-optical-manifest.jsonl"
    manifest = target / f"{args.site}-optical-reconciled.jsonl"
    print(
        json.dumps(
            reconcile(
                database,
                raw_root,
                args.site,
                manifest,
                original=original if original.is_file() else None,
            )
        )
    )
