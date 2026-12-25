"""Build a deterministic, read-only plan from explicit V1/V2 inventory evidence.

This tool does not migrate records or write to either data root.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any

from netconsole.core.runtime_environment import test_data_root_base

V2_DATABASES = ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3")
UNPROVEN_IDENTITY_FIELDS = (
    "v1_device_uuid_to_v2_device_id",
    "v1_task_id_to_v2_task_id",
    "v1_history_row_to_v2_fact_id",
    "historical_raw_file_provenance",
    "historical_timestamp_timezone",
)


class ImportPlanError(ValueError):
    pass


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _unique_site(sites: Any, selected: str, label: str) -> dict[str, Any]:
    if not isinstance(sites, list):
        raise ImportPlanError(f"inventory {label} must be a list")
    matches = [site for site in sites if isinstance(site, dict) and site.get("site_id") == selected]
    if len(matches) != 1:
        raise ImportPlanError(f"selected {label} must match exactly one inventory site")
    return matches[0]


def _domain_evidence(site: dict[str, Any]) -> dict[str, Any]:
    databases = site.get("databases", {})
    indexes = site.get("business_indexes", {})
    return {
        "device_static": {"database": databases.get("devices.db", {}), "tables": site.get("legacy_history_tables", [])},
        "tasks": {"database": databases.get("tasks.db", {}), "tables": site.get("task_history_sources", [])},
        "external_history": {"files": site.get("external_history_files", []), "business_indexes": indexes},
        "business_files": site.get("business_files", {}),
    }


def build_import_plan(
    inventory: dict[str, Any], *, source_site_id: str, target_site_id: int,
    static_snapshot: bytes, inventory_sha256: str,
) -> dict[str, Any]:
    if not isinstance(inventory, dict) or inventory.get("read_only") is not True:
        raise ImportPlanError("source inventory must be a read-only V1/V2 inventory")
    if not isinstance(source_site_id, str) or not source_site_id or source_site_id != source_site_id.strip():
        raise ImportPlanError("source site must be explicitly selected")
    if type(target_site_id) is not int or target_site_id <= 0:
        raise ImportPlanError("target site id must be a positive integer")
    if len(inventory_sha256) != 64 or any(c not in "0123456789abcdef" for c in inventory_sha256):
        raise ImportPlanError("inventory SHA-256 must be an explicit lowercase digest")
    source = _unique_site(inventory.get("legacy_sites"), source_site_id, "V1 source")
    target = _unique_site(inventory.get("v2_sites"), str(target_site_id), "V2 target")
    if target.get("target_contract", {}).get("four_database_identity_valid") is not True:
        raise ImportPlanError("target four-database identity is not verified")
    databases = target.get("databases", {})
    identities = {}
    for filename in V2_DATABASES:
        record = databases.get(filename)
        if not isinstance(record, dict) or record.get("status") != "PASS":
            raise ImportPlanError(f"target database is not readable: {filename}")
        identity = record.get("identity")
        expected = {"site_id": target_site_id, "domain": Path(filename).stem, "version": 3}
        if not isinstance(identity, dict) or identity.get("status") != "PASS" or identity.get("expected") != expected:
            raise ImportPlanError(f"target database identity mismatch: {filename}")
        identities[filename] = expected
    try:
        snapshot = json.loads(static_snapshot.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ImportPlanError("Static snapshot must be valid UTF-8 JSON") from exc
    if (not isinstance(snapshot, dict) or snapshot.get("kind") != "netconsole-v2-static-snapshot"
            or snapshot.get("schema") != 3 or snapshot.get("site_id") != target_site_id
            or not isinstance(snapshot.get("records"), dict)):
        raise ImportPlanError("Static snapshot identity does not match the selected V2 target")
    domain_evidence = _domain_evidence(source)
    return {
        "kind": "netconsole-v1-v2-history-import-plan",
        "schema": 1,
        "read_only": True,
        "source": {
            "site_id": source_site_id,
            "inventory_sha256": inventory_sha256,
            "domains": {name: {"inventory": evidence, "normalized_inventory_evidence_sha256": _sha256(_canonical(evidence))}
                         for name, evidence in sorted(domain_evidence.items())},
        },
        "target": {
            "site_id": target_site_id,
            "static_snapshot_sha256": _sha256(static_snapshot),
            "four_database_identity": identities,
        },
        "unproven_identity_fields": list(UNPROVEN_IDENTITY_FIELDS),
        "authorization": {"business_database_writes": False, "history_import_enabled": False},
    }


def _checked_output(output: Path, workspace: Path) -> Path:
    output = Path(os.path.abspath(output))
    workspace = Path(os.path.abspath(workspace))
    if not output.is_relative_to(workspace / "_runs"):
        raise ImportPlanError("output must be in an existing Workspace _runs task directory")
    if len(output.relative_to(workspace / "_runs").parts) < 3 or not output.parent.is_dir():
        raise ImportPlanError("output task and run directories must already exist")
    for component in (*reversed(output.parents), output):
        try:
            metadata = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise ImportPlanError(f"output path contains a link or reparse point: {component}")
        if component != output and not stat.S_ISDIR(metadata.st_mode):
            raise ImportPlanError(f"output path ancestor is not a directory: {component}")
    if output.exists():
        raise FileExistsError(f"output already exists: {output}")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--inventory-sha256", required=True)
    parser.add_argument("--source-site", required=True)
    parser.add_argument("--target-site-id", type=int, required=True)
    parser.add_argument("--static-snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    raw = args.inventory.read_bytes()
    if _sha256(raw) != args.inventory_sha256:
        parser.error("source inventory changed or its approved digest does not match")
    try:
        inventory = json.loads(raw.decode("utf-8"))
        plan = build_import_plan(
            inventory, source_site_id=args.source_site, target_site_id=args.target_site_id,
            static_snapshot=args.static_snapshot.read_bytes(), inventory_sha256=args.inventory_sha256,
        )
        repository_root = Path(__file__).absolute().parents[2]
        output = _checked_output(args.output, test_data_root_base(repository_root))
        payload = json.dumps(plan, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        with output.open("x", encoding="utf-8") as stream:
            stream.write(payload)
    except (ImportPlanError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(json.dumps({"output": str(output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
