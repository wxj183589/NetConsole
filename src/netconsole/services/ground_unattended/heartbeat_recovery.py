from __future__ import annotations

import gzip
import json
import logging
import math
from pathlib import Path
from typing import Any

from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.syslog_runtime import _managed_regular_file


_REPLAY_BATCH_SIZE = 256
_LOGGER = logging.getLogger(__name__)


def recover_heartbeat_projections(repository: GroundUnattendedRepository, run_id: str) -> int:
    """Replay only the uncommitted suffix of each resident Raw segment."""
    root = repository.db_path.parent.resolve()
    checkpoints = repository.heartbeat_projection_checkpoints(run_id)
    for segment in repository.list_raw_files_for_run(run_id):
        if segment["data_type"] != "ping":
            continue
        file_id = segment["file_id"]
        line_number, byte_offset = checkpoints.get(file_id, (0, 0))
        if line_number and line_number >= segment["record_count"]:
            continue
        path = _managed_regular_file(root, str(segment.get("relative_path") or ""))
        opener = open
        if path is None:
            path = _managed_regular_file(root, str(segment.get("gzip_path") or ""))
            opener = gzip.open
        if path is None:
            repository.add_event_once(
                dedup_key=f"heartbeat:projection-unavailable:{file_id}",
                run_id=run_id, event_type="heartbeat_projection_segment_unavailable",
                severity="warning", title="心跳恢复分段不可读取", message="分段缺失或路径无效",
                details={"raw_file_id": file_id, "projected_line_number": line_number},
            )
            continue
        try:
            restored = _replay_segment(repository, run_id, file_id, path, opener, line_number, byte_offset)
        except (OSError, EOFError) as exc:
            _LOGGER.exception("Heartbeat Raw recovery failed for site=%s file=%s", repository.site_id, file_id)
            repository.add_event_once(
                dedup_key=f"heartbeat:projection-unavailable:{file_id}",
                run_id=run_id, event_type="heartbeat_projection_segment_unavailable",
                severity="warning", title="心跳恢复分段不可读取", message=str(exc),
                details={"raw_file_id": file_id, "projected_line_number": line_number},
            )
            continue
        if restored:
            _LOGGER.info("Heartbeat projection recovery site=%s file=%s records=%s", repository.site_id, file_id, restored)
    return repository.latest_heartbeat_projection_order(run_id)


def _replay_segment(repository, run_id, file_id, path: Path, opener, line_number: int, byte_offset: int) -> int:
    restored = 0
    with opener(path, "rb") as stream:
        if byte_offset:
            stream.seek(byte_offset)
        else:
            for _ in range(line_number):
                if not stream.readline():
                    return 0
        batch: list[dict[str, Any]] = []
        for line in stream:
            line_number += 1
            row = _projection_record(line, run_id)
            batch.append({**row, "file_id": file_id, "line_number": line_number, "byte_offset": stream.tell()})
            if len(batch) == _REPLAY_BATCH_SIZE:
                restored += repository.apply_heartbeat_projections(run_id, batch)
                batch.clear()
        if batch:
            restored += repository.apply_heartbeat_projections(run_id, batch)
    return restored


def _projection_record(line: bytes, run_id: str) -> dict[str, Any]:
    try:
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError("Expected a JSON record")
    except (UnicodeError, ValueError) as exc:
        return {"issue": f"Invalid NDJSON record: {exc}"}
    sample_id = row.get("sample_id")
    projection = row.get("_heartbeat_projection")
    if projection is None:
        # Phase 2 rows predate the durable projection commands. Their existing
        # snapshots and events must not be reconstructed from current settings.
        return {"sample_id": sample_id}
    try:
        if not isinstance(projection, dict) or not isinstance(sample_id, str) or not sample_id:
            raise ValueError("Invalid heartbeat projection envelope")
        if row.get("automation_run_id") != run_id:
            raise ValueError("Mismatched heartbeat stream")
        if projection.get("issue"):
            return {"sample_id": sample_id, "issue": str(projection["issue"])}
        snapshots, events, loss = [projection[key] for key in ("snapshots", "events", "loss")]
        if not all(isinstance(items, list) and all(isinstance(item, dict) for item in items)
                   for items in (snapshots, events, loss)):
            raise ValueError("Invalid heartbeat projection commands")
        entities = {"MR": row.get("mr_id"), "TRAIN": row.get("train_id")}
        for item in snapshots:
            state = item.get("snapshot")
            if (
                not item.get("entity_id") or entities.get(item.get("entity_type")) != item["entity_id"]
                or not isinstance(state, dict) or type(state.get("projection_order")) is not int
                or state["projection_order"] < 1
            ):
                raise ValueError("Invalid heartbeat snapshot")
        for event in events:
            if event.get("run_id") != run_id or not str(event.get("dedup_key", "")).startswith(f"heartbeat:sample:{sample_id}:"):
                raise ValueError("Invalid heartbeat event")
        for event in loss:
            if (
                event.get("run_id") != run_id or not str(event.get("event_key", "")).startswith(
                    f"heartbeat:{row.get('mr_id')}:{row.get('target_ip')}:"
                )
                or event.get("action") not in {"OPEN", "UPDATE", "RECOVER"}
                or any(type(event.get(key)) is not int or event[key] < 0 for key in (
                    "loss_count", "sent_count", "success_count",
                ))
                or type(event.get("duration_seconds")) not in {int, float}
                or not math.isfinite(event["duration_seconds"])
                or event["duration_seconds"] < 0
            ):
                raise ValueError("Invalid heartbeat loss event")
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        return {"sample_id": sample_id, "issue": str(exc)}
    return {"sample_id": sample_id, "projection": projection}
