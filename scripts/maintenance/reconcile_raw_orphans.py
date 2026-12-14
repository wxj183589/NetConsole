"""Read-only governance report for Raw files outside selected registries.

The report hashes and streams orphan files without registering, copying, or
deleting them.  Domain labels are content-evidence candidates only; an orphan
never becomes migration-eligible without an explicit registry relationship.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, TextIO

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_ROOT = (REPO_ROOT.parent / "test-data" / "NetConsole").resolve()
CHUNK_SIZE = 8 * 1024 * 1024
MAX_HINT_TEXT = 64_000
TIMESTAMP_KEYS = {
    "ac_time",
    "captured_at",
    "collected_at",
    "created_at",
    "end_at",
    "end_time",
    "event_time",
    "received_at",
    "start_at",
    "start_time",
    "timestamp",
    "ts",
    "updated_at",
}
DOMAIN_SIGNALS = {
    "GROUND": {"ground", "heartbeat", "fleet_ping", "quick_ping", "target_ip", "avg_rtt", "packet_loss"},
    "SYSLOG": {"syslog", "facility", "severity", "hostname", "source_ip", "message"},
    "MESH": {"mesh", "peer_mac", "link_state", "rssi", "wmesh", "link_event"},
    "MR": {"mr_id", "train_id", "mr_role", "session_id", "online_mr", "archive"},
}
TEXT_SUFFIXES = {".json", ".jsonl", ".ndjson", ".txt", ".log"}


class RawOrphanReconciliationError(RuntimeError):
    """Raised when the read-only reconciliation scope is unsafe."""


def _guard_source(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    if not resolved.is_dir():
        raise RawOrphanReconciliationError(f"source site root is not a directory: {resolved}")
    if any(part.casefold() == "netconsoledata-1211" for part in resolved.parts):
        raise RawOrphanReconciliationError("D1211 is outside the read-only governance scope")
    return resolved


def _guard_output(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(TEST_ROOT):
        raise RawOrphanReconciliationError(f"output is outside isolated test root: {resolved}")
    return resolved


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iso_mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 80:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _open_text(path: Path) -> TextIO:
    if path.suffix.casefold() == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return path.open("r", encoding="utf-8", errors="replace")


def _format_name(path: Path) -> str:
    with path.open("rb") as handle:
        magic = handle.read(4)
    if magic.startswith(b"\x1f\x8b"):
        return "GZIP_TEXT"
    if magic.startswith(b"PK\x03\x04"):
        return "ZIP_OR_OFFICE"
    if path.suffix.casefold() in TEXT_SUFFIXES:
        return "TEXT"
    return "BINARY_OR_UNKNOWN"


def _key_tokens(value: object) -> set[str]:
    if not isinstance(value, dict):
        return set()
    tokens: set[str] = set()
    stack: list[object] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, child in current.items():
                tokens.update(re.findall(r"[a-z0-9_]+", str(key).casefold()))
                if isinstance(child, (dict, list)):
                    stack.append(child)
                elif isinstance(child, str):
                    tokens.update(re.findall(r"[a-z0-9_]+", child[:MAX_HINT_TEXT].casefold()))
        elif isinstance(current, list):
            stack.extend(current[:1000])
    return tokens


def _stream_text(path: Path) -> dict[str, Any]:
    keys: set[str] = set()
    timestamps: list[datetime] = []
    line_count = 0
    json_record_count = 0
    parse_error_count = 0
    with _open_text(path) as handle:
        for line in handle:
            line_count += 1
            if len(line) > MAX_HINT_TEXT:
                line = line[:MAX_HINT_TEXT]
            try:
                body = json.loads(line)
            except json.JSONDecodeError:
                parse_error_count += 1
                continue
            if isinstance(body, dict):
                json_record_count += 1
                keys.update(_key_tokens(body))
                values: Iterable[object] = body.values()
                for value in values:
                    if isinstance(value, str):
                        parsed = _parse_time(value)
                        if parsed is not None:
                            timestamps.append(parsed)
    return {
        "line_count": line_count,
        "json_record_count": json_record_count,
        "parse_error_count": parse_error_count,
        "content_tokens": sorted(keys)[:200],
        "content_time_range": {
            "start": min(timestamps).isoformat() if timestamps else "",
            "end": max(timestamps).isoformat() if timestamps else "",
        },
    }


def _zip_metadata(path: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(path) as archive:
            return {"zip_entries": len(archive.namelist()), "zip_names": archive.namelist()[:50]}
    except (OSError, zipfile.BadZipFile):
        return {"zip_entries": 0, "zip_names": [], "zip_error": True}


def _classify(tokens: Iterable[str]) -> dict[str, Any]:
    token_set = set(tokens)
    scores = {
        domain: sorted(token_set.intersection(signals))
        for domain, signals in DOMAIN_SIGNALS.items()
    }
    ranked = sorted(scores.items(), key=lambda item: len(item[1]), reverse=True)
    if not ranked or len(ranked[0][1]) < 2 or (
        len(ranked) > 1 and len(ranked[0][1]) == len(ranked[1][1])
    ):
        return {"classification": "UNCLASSIFIED", "candidate_domain": "", "signals": scores}
    return {
        "classification": "CLASSIFIED_CANDIDATE",
        "candidate_domain": ranked[0][0],
        "signals": scores,
    }


def _file_record(path: Path, site_root: Path, registry_paths: set[str]) -> dict[str, Any]:
    relative = path.relative_to(site_root).as_posix()
    result: dict[str, Any] = {
        "path": str(path),
        "relative_path": relative,
        "observed_path_family": "/".join(Path(relative).parts[:5]),
        "size_bytes": path.stat().st_size,
        "modified_at": _iso_mtime(path),
        "sha256": _sha256(path),
        "format": _format_name(path),
        "registry_relation": "ORPHANED_FROM_SELECTED_REGISTRIES"
        if str(path.resolve()).casefold() not in registry_paths
        else "REGISTERED",
        "business_relation": "NOT_PROVEN",
        "registry_match_count": 0,
        "migration_eligible": False,
    }
    if result["format"] in {"TEXT", "GZIP_TEXT"}:
        result.update(_stream_text(path))
        result.update(_classify(result["content_tokens"]))
    elif result["format"] == "ZIP_OR_OFFICE":
        result.update(_zip_metadata(path))
        result.update({"content_tokens": [], "classification": "UNCLASSIFIED", "candidate_domain": "", "signals": {}})
    else:
        result.update({"content_tokens": [], "classification": "UNCLASSIFIED", "candidate_domain": "", "signals": {}})
    return result


def reconcile(site_root: Path, audit_report: Path) -> dict[str, Any]:
    site_root = _guard_source(site_root)
    audit_payload = json.loads(audit_report.read_text(encoding="utf-8"))
    if Path(str(audit_payload.get("site_root", ""))).resolve() != site_root:
        raise RawOrphanReconciliationError("audit report site_root does not match source site root")
    registry_paths = {
        str(Path(str(item.get("path") or "")).resolve()).casefold()
        for item in audit_payload.get("references", [])
        if item.get("path")
    }
    orphan_paths = [Path(value) for value in audit_payload.get("orphaned_physical_files", [])]
    records = [_file_record(path, site_root, registry_paths) for path in orphan_paths if path.is_file()]
    by_hash: dict[str, list[str]] = defaultdict(list)
    for record in records:
        by_hash[str(record["sha256"])].append(str(record["relative_path"]))
    duplicate_groups = [paths for paths in by_hash.values() if len(paths) > 1]
    return {
        "format": "netconsole-d226-raw-orphan-governance-v1",
        "status": "PASS_PARTIAL" if any(item["classification"] == "UNCLASSIFIED" for item in records) else "PASS",
        "site_root": str(site_root),
        "audit_report": str(audit_report.resolve()),
        "orphan_file_count": len(records),
        "hashed_file_count": len(records),
        "duplicate_group_count": len(duplicate_groups),
        "classified_candidate_count": sum(item["classification"] == "CLASSIFIED_CANDIDATE" for item in records),
        "unclassified_count": sum(item["classification"] == "UNCLASSIFIED" for item in records),
        "migration_eligible_count": 0,
        "duplicate_groups": duplicate_groups,
        "files": records,
        "source_mutation": "NONE",
        "registry_write": "NOT_PERFORMED",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-root", type=Path, required=True)
    parser.add_argument("--audit-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = reconcile(args.site_root, args.audit_report)
        output = _guard_output(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, ValueError, RawOrphanReconciliationError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(
        json.dumps(
            {
                "status": result["status"],
                "orphan": result["orphan_file_count"],
                "classified": result["classified_candidate_count"],
                "unclassified": result["unclassified_count"],
                "duplicates": result["duplicate_group_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
