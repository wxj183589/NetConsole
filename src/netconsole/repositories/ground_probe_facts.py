from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DIMENSIONS = (
    "source", "train_id", "mr_id", "mr_role", "target_ip", "line_id", "direction",
    "station_id", "section_id", "ap_id", "ap_mac", "ap_region_id", "design_point_id",
    "switch_id", "switch_interface", "location_snapshot_id", "position_quality",
    "mileage", "transition_context",
)
VEHICLE_QUALITY_GROUP_BY = (
    "train_id", "mr_id", "target_ip", "mr_role", "direction", "station_id",
    "section_id", "position_quality", "source",
)
_METRICS = ("success", "loss", "timeout", "collector_error", "warmup", "not_run", "unknown")
_KEYS = ("minute", *DIMENSIONS)
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS store_identity (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1), site_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingested_segment (
    source TEXT NOT NULL, segment_id TEXT NOT NULL, sha256 TEXT NOT NULL,
    records INTEGER NOT NULL, PRIMARY KEY (source, segment_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS minute_fact (
    minute INTEGER NOT NULL,
    {', '.join(f'{key} TEXT NOT NULL' for key in DIMENSIONS)},
    {', '.join(f'{key} INTEGER NOT NULL' for key in _METRICS)},
    rtt_histogram TEXT NOT NULL,
    PRIMARY KEY ({', '.join(_KEYS)})
) WITHOUT ROWID;
"""
_INSERT_COLUMNS = (*_KEYS, *_METRICS, "rtt_histogram")
_UPSERT = f"""
INSERT INTO minute_fact ({', '.join(_INSERT_COLUMNS)}) VALUES ({', '.join('?' for _ in _INSERT_COLUMNS)})
ON CONFLICT ({', '.join(_KEYS)}) DO UPDATE SET
    {', '.join(f'{key} = {key} + excluded.{key}' for key in _METRICS)},
    rtt_histogram = merge_histograms(rtt_histogram, excluded.rtt_histogram)
"""


def _encode(histogram: Counter[int]) -> str:
    return json.dumps(sorted(histogram.items()), separators=(",", ":"))


def _decode(value: str) -> Counter[int]:
    return Counter(dict(json.loads(value)))


def _merge_histograms(left: str, right: str) -> str:
    return _encode(_decode(left) + _decode(right))


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """Upgrade the private facts projection without rewriting existing data."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(minute_fact)")}
    if columns and "unknown" not in columns:
        conn.execute("ALTER TABLE minute_fact ADD COLUMN unknown INTEGER NOT NULL DEFAULT 0")


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("probe and report timestamps must include an offset")
    return parsed.astimezone(timezone.utc)


def _minute(value: datetime) -> int:
    return int(value.replace(second=0, microsecond=0).timestamp())


def _historical_location(row: dict, observed: datetime) -> bool:
    value = row.get("location_observed_at") or row.get("ac_received_at")
    if not value or row.get("report_position_stale"):
        return False
    try:
        return _time(value) <= observed
    except (TypeError, ValueError):
        # A location without a reliable offset is unavailable evidence. The
        # actual probe must still enter the denominator.
        return False


@dataclass
class _Totals:
    counts: Counter[str] = field(default_factory=Counter)
    rtt: Counter[int] = field(default_factory=Counter)

    def report(self) -> dict:
        success = self.counts["success"]
        loss = self.counts["loss"] + self.counts["timeout"]
        total = success + loss
        rtt_count = self.rtt.total()
        ordered = sorted(self.rtt)
        rank = (95 * rtt_count + 99) // 100
        p95 = None
        for value in ordered:
            rank -= self.rtt[value]
            if rank <= 0:
                p95 = value / 1000
                break
        return {
            **{key: self.counts[key] for key in _METRICS},
            "loss": loss,
            "probe_total": total,
            "loss_rate": loss / total if total else None,
            "rtt_count": rtt_count,
            "rtt_avg_ms": sum(value * count for value, count in self.rtt.items()) / (1000 * rtt_count)
            if rtt_count else None,
            "rtt_p95_ms": p95,
            "rtt_min_ms": ordered[0] / 1000 if ordered else None,
            "rtt_max_ms": ordered[-1] / 1000 if ordered else None,
        }


def _fact_key(row: dict, source: str, observed: datetime) -> tuple:
    values = {key: str(row.get(key) or "") for key in DIMENSIONS}
    values.update(
        source=source,
        mr_role=str(row.get("mr_role") or row.get("mr_position_code") or ""),
        transition_context=str(row.get("ap_transition_context") or ""),
        position_quality="UNKNOWN",
    )
    # Use only evidence available at the sample's timestamp. The captured
    # position quality does not turn a future position into historical evidence.
    if _historical_location(row, observed):
        values.update(
            ap_id=str(row.get("ap_id") or row.get("current_ap_identity") or ""),
            ap_mac=str(row.get("ap_mac") or row.get("current_ap_mac") or ""),
            location_snapshot_id=str(row.get("location_snapshot_id") or row.get("ac_snapshot_id") or ""),
            position_quality=str(row.get("position_quality") or "UNKNOWN"),
        )
    else:
        for key in DIMENSIONS[5:16]:
            values[key] = ""
        values["mileage"] = ""
    return (_minute(observed), *(values[key] for key in DIMENSIONS))


def _classify(row: dict, sample: dict) -> str:
    if row.get("warmup_ignored"):
        return "warmup"
    # Explicit probe outcomes are stronger evidence than the absence of an
    # ``ok`` flag.  In particular, an observed UNKNOWN state is not the same
    # as a target that was never run and must stay outside the loss denominator.
    for candidate in (sample, row):
        for key in ("quality_status", "probe_status", "outcome", "result", "status", "state"):
            value = candidate.get(key)
            if not isinstance(value, str):
                continue
            normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
            explicit = {
                "success": "success", "ok": "success", "reply": "success",
                "failed": "loss", "failure": "loss", "loss": "loss", "no_reply": "loss",
                "timeout": "timeout", "timed_out": "timeout",
                "collector_error": "collector_error", "collection_error": "collector_error",
                "error": "collector_error",
                "warmup": "warmup", "not_run": "not_run", "notrun": "not_run",
                "unknown": "unknown", "unavailable": "unknown", "unresolved": "unknown",
            }.get(normalized)
            if explicit is not None:
                return explicit
    if sample.get("ok") is False and (
        sample.get("raw_type") == "timeout" or sample.get("error") == "timeout"
    ):
        return "timeout"
    if sample.get("error"):
        return "collector_error"
    if sample.get("ok") is True:
        return "success"
    if sample.get("ok") is False:
        return "loss"
    return "not_run"


class GroundProbeFactsRepository:
    """Site-scoped reporting facts. A closed segment and its counts commit together."""

    def __init__(self, path: Path, *, site_id: str) -> None:
        self.path = path
        self.site_id = site_id

    @classmethod
    def alongside(cls, index: Path, site_id: str) -> GroundProbeFactsRepository:
        return cls(index.with_name("probe_facts_v2.sqlite"), site_id=site_id)

    def ingest(
        self, stream: BinaryIO, *, source: str, segment_id: str, sha256: str,
        expected_records: int | None = None,
    ) -> int:
        if source not in {"heartbeat", "fast_ping"} or not segment_id:
            raise ValueError("invalid probe segment identity")
        groups: defaultdict[tuple, _Totals] = defaultdict(_Totals)
        digest = hashlib.sha256()
        records = 0
        for line in stream:
            digest.update(line)
            row = json.loads(line)
            if row["site_id"] != self.site_id:
                raise ValueError("probe belongs to a different site")
            sample = row if source == "heartbeat" else row["sample"]
            observed = _time(row["ts"] if source == "heartbeat" else row["received_at"])
            totals = groups[_fact_key(row, source, observed)]
            outcome = _classify(row, sample)
            totals.counts[outcome] += 1
            rtt = sample.get("rtt_ms")
            if outcome == "success" and isinstance(rtt, (int, float)) and math.isfinite(rtt) and rtt >= 0:
                totals.rtt[round(rtt * 1000)] += 1
            records += 1
        if digest.hexdigest() != sha256 or (expected_records is not None and records != expected_records):
            raise ValueError("probe segment checksum or record count mismatch")
        with closing(sqlite3.connect(self.path, timeout=30)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            _ensure_schema(conn)
            conn.create_function("merge_histograms", 2, _merge_histograms, deterministic=True)
            with conn:
                conn.execute("INSERT OR IGNORE INTO store_identity VALUES (1, ?)", (self.site_id,))
                self._verify_site(conn)
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO ingested_segment VALUES (?, ?, ?, ?)",
                    (source, segment_id, sha256, records),
                )
                if cursor.rowcount == 0:
                    previous = conn.execute(
                        "SELECT sha256, records FROM ingested_segment WHERE source=? AND segment_id=?",
                        (source, segment_id),
                    ).fetchone()
                    if previous != (sha256, records):
                        raise ValueError("probe segment identifier reused with different content")
                    return 0
                conn.executemany(
                    _UPSERT,
                    (
                        (*key, *(total.counts[field] for field in _METRICS), _encode(total.rtt))
                        for key, total in groups.items()
                    ),
                )
        return records

    def ingest_current_file(
        self, path: Path, *, source: str, segment_id: str, sha256: str,
        expected_records: int | None = None,
    ) -> int:
        """Only materialize newly written segments. Existing files are left untouched."""
        with path.open("rb") as stream:
            first = stream.readline()
            if not first or json.loads(first).get("report_schema") != 2:
                return 0
            stream.seek(0)
            return self.ingest(
                stream, source=source, segment_id=segment_id, sha256=sha256,
                expected_records=expected_records,
            )

    def contains_segment(self, *, source: str, segment_id: str, sha256: str) -> bool:
        if not self.path.is_file():
            return False
        with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            self._verify_site(conn)
            return conn.execute(
                "SELECT 1 FROM ingested_segment WHERE source=? AND segment_id=? AND sha256=?",
                (source, segment_id, sha256),
            ).fetchone() is not None

    def report(
        self, *, start: str, end: str, group_by: tuple[str, ...] = (),
        filters: dict[str, str] | None = None, grain: str = "total", time_zone: str = "UTC",
    ) -> dict:
        first, last = _time(start), _time(end)
        if first >= last or any(t.second or t.microsecond for t in (first, last)):
            raise ValueError("use an increasing half-open range aligned to whole minutes")
        if grain not in {"total", "minute", "hour", "day", "week", "month"}:
            raise ValueError("invalid report grain")
        filters = filters or {}
        if set(group_by).difference(DIMENSIONS) or set(filters).difference(DIMENSIONS):
            raise ValueError("invalid report dimension")
        try:
            zone = ZoneInfo(time_zone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("invalid report time zone") from exc
        groups: defaultdict[tuple, _Totals] = defaultdict(_Totals)
        trains: dict[str, list[int]] = {}
        overall, unknown = _Totals(), 0
        if self.path.is_file():
            with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
                self._verify_site(conn)
                conn.row_factory = sqlite3.Row
                where = "".join(f" AND {key} = ?" for key in filters)
                for row in conn.execute(
                    "SELECT * FROM minute_fact WHERE minute >= ? AND minute < ?" + where,
                    (_minute(first), _minute(last), *filters.values()),
                ):
                    key = (_bucket(row["minute"], grain, zone), *(row[field] for field in group_by))
                    group = groups[key]
                    available = set(row.keys())
                    counts = {field: row[field] if field in available else 0 for field in _METRICS}
                    histogram = _decode(row["rtt_histogram"])
                    for total in (group, overall):
                        total.counts.update(counts)
                        total.rtt.update(histogram)
                    if row["position_quality"] == "UNKNOWN":
                        unknown += row["success"] + row["loss"] + row["timeout"]
                    if row["train_id"]:
                        losses = row["loss"] + row["timeout"]
                        train = trains.setdefault(row["train_id"], [0, 0])
                        train[0] += losses
                        train[1] += row["success"] + losses
        summary = overall.report()
        train_rates = [losses / probes for losses, probes in trains.values() if probes]
        return {
            "schema": "ground_probe_facts_v2", "site_id": self.site_id,
            "start": first.isoformat(), "end": last.isoformat(), "time_zone": time_zone,
            "grain": grain, "group_by": group_by, "filters": filters,
            "totals": summary, "unlocated_probes": unknown,
            "unlocated_ratio": unknown / summary["probe_total"] if summary["probe_total"] else None,
            "mean_train_loss_rate": sum(train_rates) / len(train_rates) if train_rates else None,
            "max_train_loss_rate": max(train_rates, default=None),
            "trains_with_loss": sum(rate > 0 for rate in train_rates),
            "rows": [
                {"bucket": key[0], **dict(zip(group_by, key[1:], strict=True)), **totals.report()}
                for key, totals in sorted(groups.items())
            ],
        }

    def vehicle_quality_report(
        self, *, start: str, end: str, filters: dict[str, str] | None = None,
        grain: str = "total", time_zone: str = "UTC", page: int = 1, page_size: int = 100,
    ) -> dict:
        """Return traceable vehicle/MR probe facts without inventing a verdict.

        The fixed dimensions keep primary and backup MR addresses separate while
        ``position_quality`` preserves whether station/section evidence existed
        at the probe timestamp.  The underlying ``report`` remains the single
        aggregation path and its metrics are evidence, not a health conclusion.
        """
        if page < 1 or not 1 <= page_size <= 200:
            raise ValueError("vehicle quality page must be positive and page size must be between 1 and 200")
        result = self.report(
            start=start,
            end=end,
            group_by=VEHICLE_QUALITY_GROUP_BY,
            filters=filters,
            grain=grain,
            time_zone=time_zone,
        )
        rows = result["rows"]
        offset = (page - 1) * page_size
        result["rows"] = rows[offset:offset + page_size]
        result["page"] = page
        result["page_size"] = page_size
        result["total_rows"] = len(rows)
        result["has_more"] = offset + len(result["rows"]) < len(rows)
        total = result["totals"]["probe_total"]
        unlocated = result["unlocated_probes"]
        result["schema"] = "ground_vehicle_quality_v2"
        result["location_evidence"] = {
            "located_probes": total - unlocated,
            "unlocated_probes": unlocated,
            "has_unlocated": bool(unlocated),
        }
        return result

    def _verify_site(self, conn: sqlite3.Connection) -> None:
        identity = conn.execute("SELECT site_id FROM store_identity WHERE singleton=1").fetchone()
        if identity != (self.site_id,):
            raise ValueError("probe fact store belongs to a different or uninitialized site")


def _bucket(minute: int, grain: str, zone: ZoneInfo) -> str:
    local = datetime.fromtimestamp(minute, zone)
    if grain == "minute":
        return local.isoformat(timespec="minutes")
    if grain == "hour":
        return local.replace(minute=0).isoformat(timespec="minutes")
    if grain == "day":
        return local.date().isoformat()
    if grain == "week":
        year, week, _ = local.isocalendar()
        return f"{year}-W{week:02d}"
    return local.strftime("%Y-%m") if grain == "month" else ""
