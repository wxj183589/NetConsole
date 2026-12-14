from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from netconsole.core.paths import PathResolver
from netconsole.services.site_manager import SiteManager


_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")
_METRIC_COLUMNS = {
    "rssi": ("main_link_samples", "mr_rssi", ""),
    "tx_busy": ("channel_busy_records", "tx_busy", "%"),
    "ping_rtt": ("fping_samples", "latency_ms", "ms"),
    "ping_loss": ("fping_1s_summary", "loss_percent", "%"),
    "throughput": ("iperf_intervals", "bitrate_mbps", "Mbps"),
}


@dataclass
class SyntheticOnlineMrSession:
    session_id: str
    site_id: str
    mr_name: str
    device_id: int | str
    device_name: str
    state: str = "COLLECTING"
    sample_count: int = 0
    failure_statuses: list[int] = field(default_factory=list)
    request_count: int = 0


class SyntheticOnlineMrTestSource:
    """Creates marked Online MR sessions inside an isolated test DataRoot."""

    def __init__(self, paths: PathResolver) -> None:
        self.paths = paths
        self._lock = threading.RLock()
        self._sessions: dict[str, SyntheticOnlineMrSession] = {}
        self._current_by_site: dict[str, str] = {}

    def create_session(
        self,
        *,
        site_id: str,
        session_id: str,
        mr_name: str,
        device_id: int | str,
        device_name: str,
    ) -> dict[str, Any]:
        site_id = SiteManager(self.paths).validate_site_name(site_id)
        for value, label in ((session_id, "session_id"), (mr_name, "mr_name")):
            if not _SAFE_ID.fullmatch(value):
                raise ValueError(f"{label} contains unsupported characters")
        if not str(device_name).strip() or len(device_name) > 160:
            raise ValueError("device_name is required and must be at most 160 characters")
        online_root = self._site_online_root(site_id)
        with self._lock:
            if session_id in self._sessions or self._find_session_dir(site_id, session_id).exists():
                raise ValueError("session_id already exists")
            session_dir = self.paths.online_mr_session_dir(site_id, mr_name, session_id)
            resolved_parent = session_dir.parent.resolve()
            if not resolved_parent.is_relative_to(online_root):
                raise ValueError("synthetic session path escaped its site Online MR root")
            session_dir.mkdir(parents=True, exist_ok=False)
            for name in ("raw", "parsed", "view", "logs", "outputs"):
                (session_dir / name).mkdir()
            started_at = datetime.now().astimezone().isoformat(timespec="seconds")
            source_id = f"synthetic-online-mr:{session_id}"
            metadata = {
                "session_id": session_id,
                "site": site_id,
                "site_id": site_id,
                "mr_name": mr_name,
                "mr_id": mr_name,
                "device_id": device_id,
                "device_name": device_name,
                "status": "COLLECTING",
                "phase": "COLLECTING",
                "created_at": started_at,
                "started_at": started_at,
                "executor_kind": "LOCAL",
                "synthetic_source": {"kind": "synthetic_test", "source_id": source_id},
                "collection_config": {"source": "synthetic_test"},
            }
            (session_dir / "session_meta.json").write_text(
                json.dumps(metadata, ensure_ascii=False), encoding="utf-8"
            )
            self._initialize_database(session_dir / "parsed" / "online_diagnosis.sqlite")
            (session_dir / "raw" / "synthetic_test_samples.jsonl").write_text(
                json.dumps({"source_id": source_id, "kind": "session_created"}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            session = SyntheticOnlineMrSession(
                session_id=session_id,
                site_id=site_id,
                mr_name=mr_name,
                device_id=device_id,
                device_name=device_name,
            )
            self._sessions[session_id] = session
            previous = self._current_by_site.get(site_id)
            if previous:
                self._set_state(self._sessions[previous], "FAILED", "superseded_by_new_session")
            self._current_by_site[site_id] = session_id
            return self.session_status(session_id)

    def append_sample(
        self,
        session_id: str,
        *,
        timestamp: str,
        metrics: dict[str, float | None],
        radio: int = 1,
    ) -> dict[str, Any]:
        parsed_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed_time.tzinfo is None:
            raise ValueError("timestamp must include an explicit timezone")
        if not metrics or set(metrics) - set(_METRIC_COLUMNS):
            raise ValueError("metrics must contain supported Online MR metric names")
        if any(
            value is not None
            and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or abs(value) > 1_000_000
                or not math.isfinite(value)
            )
            for value in metrics.values()
        ):
            raise ValueError("metric values must be finite numeric values or null")
        if metrics.get("ping_loss") is not None and not 0 <= metrics["ping_loss"] <= 100:
            raise ValueError("ping_loss must be between 0 and 100")
        with self._lock:
            session = self._require_session(session_id)
            if session.state != "COLLECTING":
                raise ValueError(f"session is {session.state.lower()}")
            session_dir = self._find_session_dir(session.site_id, session.session_id)
            raw_path = session_dir / "raw" / "synthetic_test_samples.jsonl"
            source_id = f"synthetic-online-mr:{session.session_id}"
            line = session.sample_count + 2
            entry = {"source_id": source_id, "timestamp": parsed_time.isoformat(), "metrics": metrics}
            with raw_path.open("a", encoding="utf-8", newline="\n") as raw:
                raw.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
            database = session_dir / "parsed" / "online_diagnosis.sqlite"
            with closing(sqlite3.connect(database)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                for metric, value in metrics.items():
                    table, column, _ = _METRIC_COLUMNS[metric]
                    if metric == "rssi":
                        connection.execute(
                            "INSERT INTO main_link_samples "
                            "(device_time, collector_time, mr_rssi, radio, link_state, raw_file, raw_line_start, raw_line_end) "
                            "VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?, ?)",
                            (parsed_time.isoformat(), parsed_time.isoformat(), value, radio,
                             "raw/synthetic_test_samples.jsonl", line, line),
                        )
                    elif metric == "tx_busy":
                        connection.execute(
                            f"INSERT INTO channel_busy_records (device_time, collector_time, radio, {column}, raw_file, raw_line_start, raw_line_end) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (parsed_time.isoformat(), parsed_time.isoformat(), radio, value,
                             "raw/synthetic_test_samples.jsonl", line, line),
                        )
                    elif metric == "ping_rtt":
                        connection.execute(
                            f"INSERT INTO fping_samples (collector_time, local_time, target_ip, target_name, success, {column}, raw_file, raw_line_start, raw_line_end) "
                            "VALUES (?, ?, '192.0.2.1', 'SYNTHETIC-MR', 1, ?, ?, ?, ?)",
                            (parsed_time.isoformat(), parsed_time.isoformat(), value,
                             "raw/synthetic_test_samples.jsonl", line, line),
                        )
                    elif metric == "ping_loss":
                        lost = round(float(value) / 100) if value is not None else None
                        received = 1 - lost if lost is not None else None
                        connection.execute(
                            "INSERT INTO fping_1s_summary "
                            "(local_bucket_time, bucket_time, target_ip, target_name, lost, sent, received, loss_percent) "
                            "VALUES (?, ?, '192.0.2.1', 'SYNTHETIC-MR', ?, 1, ?, ?)",
                            (parsed_time.isoformat(), parsed_time.isoformat(), lost, received, value),
                        )
                    else:
                        connection.execute(
                            "INSERT INTO iperf_intervals "
                            "(interval_center_time, collector_time, run_id, direction, protocol, transfer_bytes, loss_percent, bitrate_mbps) "
                            "VALUES (?, ?, 'synthetic', 'receiver', 'TCP', 0, 0, ?)",
                            (parsed_time.isoformat(), parsed_time.isoformat(), value),
                        )
                connection.commit()
            session.sample_count += 1
            metadata_path = session_dir / "session_meta.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["latest_metric_time"] = parsed_time.isoformat()
            metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
            return self.session_status(session_id)

    def transition(self, session_id: str, action: str) -> dict[str, Any]:
        allowed = {
            "pause": ("COLLECTING", "PAUSED"),
            "resume": ("PAUSED", "COLLECTING"),
            "disconnect": ("COLLECTING", "RECONNECTING"),
            "recover": (("RECONNECTING", "FAILED"), "COLLECTING"),
            "crash": (("COLLECTING", "PAUSED", "RECONNECTING"), "FAILED"),
            "end": (("COLLECTING", "PAUSED", "RECONNECTING", "FAILED"), "STOPPED"),
        }
        if action not in allowed:
            raise ValueError("unsupported session action")
        with self._lock:
            session = self._require_session(session_id)
            expected, next_state = allowed[action]
            expected_states = (expected,) if isinstance(expected, str) else expected
            if session.state not in expected_states:
                raise ValueError(f"cannot {action} a {session.state.lower()} session")
            self._set_state(session, next_state, action)
            if action in {"crash", "end"} and self._current_by_site.get(session.site_id) == session_id:
                self._current_by_site.pop(session.site_id, None)
            elif action == "recover":
                self._current_by_site[session.site_id] = session_id
            return self.session_status(session_id)

    def fail_next_metrics(self, session_id: str, statuses: list[int]) -> dict[str, Any]:
        if any(status not in {502, 503, 504} for status in statuses):
            raise ValueError("only synthetic 502, 503 and 504 failures are supported")
        with self._lock:
            session = self._require_session(session_id)
            session.failure_statuses.extend(statuses)
            return self.session_status(session_id)

    def before_metric_query(self, session_id: str, *, site_id: str | None = None) -> int | None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or (site_id is not None and session.site_id != site_id):
                return None
            session.request_count += 1
            if session.state == "RECONNECTING":
                return 503
            return session.failure_statuses.pop(0) if session.failure_statuses else None

    def current_session_id(self, site_id: str) -> str | None:
        with self._lock:
            session_id = self._current_by_site.get(site_id)
            session = self._sessions.get(session_id or "")
            return session_id if session and session.state in {"COLLECTING", "PAUSED", "RECONNECTING"} else None

    def session_status(self, session_id: str) -> dict[str, Any]:
        session = self._require_session(session_id)
        return {
            "session_id": session.session_id,
            "site_id": session.site_id,
            "state": session.state,
            "sample_count": session.sample_count,
            "request_count": session.request_count,
            "pending_failures": list(session.failure_statuses),
            "source_id": f"synthetic-online-mr:{session.session_id}",
        }

    def cleanup(self, session_id: str) -> None:
        with self._lock:
            session = self._require_session(session_id)
            session_dir = self._find_session_dir(session.site_id, session_id)
            marker = session_dir / "session_meta.json"
            metadata = json.loads(marker.read_text(encoding="utf-8"))
            if metadata.get("synthetic_source", {}).get("kind") != "synthetic_test":
                raise ValueError("session is not marked as synthetic test data")
            session_root = self.paths.online_mr_root(session.site_id).resolve()
            resolved = session_dir.resolve()
            if resolved == session_root or not resolved.is_relative_to(session_root):
                raise ValueError("synthetic session cleanup escaped its Online MR root")
            contents = list(session_dir.rglob("*"))
            if any(path.is_symlink() for path in contents):
                raise ValueError("reparse point in synthetic session, cleanup blocked")
            for path in sorted(contents, reverse=True):
                if path.is_dir():
                    path.rmdir()
                else:
                    path.unlink()
            session_dir.rmdir()
            self._sessions.pop(session_id, None)
            if self._current_by_site.get(session.site_id) == session_id:
                self._current_by_site.pop(session.site_id, None)

    def _set_state(self, session: SyntheticOnlineMrSession, state: str, reason: str) -> None:
        session.state = state
        session_dir = self._find_session_dir(session.site_id, session.session_id)
        path = session_dir / "session_meta.json"
        metadata = json.loads(path.read_text(encoding="utf-8"))
        metadata["status"] = "COLLECTING" if state == "PAUSED" else state
        metadata["phase"] = state
        metadata["synthetic_last_transition"] = reason
        path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")

    def _require_session(self, session_id: str) -> SyntheticOnlineMrSession:
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError("synthetic Online MR session was not found")
        return session

    def _find_session_dir(self, site_id: str, session_id: str) -> Path:
        if not _SAFE_ID.fullmatch(session_id):
            raise ValueError("invalid session_id")
        root = self._site_online_root(site_id)
        candidates = tuple(root.glob(f"*/sessions/{session_id}"))
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved.is_relative_to(root) and resolved == candidate.absolute():
                return candidate
        if candidates:
            raise ValueError("synthetic session path contains a reparse point")
        return root / "_missing" / session_id

    def _site_online_root(self, site_id: str) -> Path:
        data_root = self.paths.data_root.resolve()
        site_root = self.paths.site_dir(site_id).resolve()
        online_root = self.paths.online_mr_root(site_id).resolve()
        if site_root == data_root or not site_root.is_relative_to(data_root):
            raise ValueError("synthetic session site is outside the isolated DataRoot")
        if online_root == site_root or not online_root.is_relative_to(site_root):
            raise ValueError("site Online MR root is outside the isolated site directory")
        return online_root

    @staticmethod
    def _initialize_database(path: Path) -> None:
        with closing(sqlite3.connect(path)) as connection:
            connection.executescript(
                """
                CREATE TABLE main_link_samples (
                    id INTEGER PRIMARY KEY, device_time TEXT, collector_time TEXT, mr_rssi REAL,
                    radio INTEGER, link_state TEXT, raw_file TEXT, raw_line_start INTEGER, raw_line_end INTEGER
                );
                CREATE TABLE channel_busy_records (
                    id INTEGER PRIMARY KEY, device_time TEXT, collector_time TEXT, device_clock TEXT,
                    radio INTEGER, ctl_channel INTEGER, bandwidth_mhz INTEGER, bandwidth INTEGER,
                    tx_busy REAL, rx_busy REAL, ctl_busy REAL, raw_file TEXT,
                    raw_line_start INTEGER, raw_line_end INTEGER
                );
                CREATE TABLE fping_samples (
                    id INTEGER PRIMARY KEY, collector_time TEXT, local_time TEXT, target_ip TEXT,
                    target_name TEXT, success INTEGER, latency_ms REAL, raw_file TEXT,
                    raw_line_start INTEGER, raw_line_end INTEGER
                );
                CREATE TABLE fping_1s_summary (
                    id INTEGER PRIMARY KEY, local_bucket_time TEXT, bucket_time TEXT,
                    target_ip TEXT, target_name TEXT, lost INTEGER, sent INTEGER,
                    received INTEGER, loss_percent REAL
                );
                CREATE TABLE iperf_intervals (
                    id INTEGER PRIMARY KEY, interval_center_time TEXT, collector_time TEXT,
                    run_id TEXT, direction TEXT, protocol TEXT, transfer_bytes INTEGER,
                    loss_percent REAL, bitrate_mbps REAL
                );
                """
            )


__all__ = ["SyntheticOnlineMrTestSource"]
