from __future__ import annotations

import hashlib
import json

import pytest

from scripts.storage import build_v1_v2_history_import_plan as module
from scripts.storage.build_v1_v2_history_import_plan import ImportPlanError, _checked_output, build_import_plan


def _evidence() -> tuple[dict[str, object], bytes, str]:
    filenames = ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3")
    databases = {
        name: {
            "status": "PASS",
            "identity": {
                "status": "PASS",
                "expected": {"site_id": 42, "domain": name.removesuffix(".sqlite3"), "version": 3},
            },
        }
        for name in filenames
    }
    inventory: dict[str, object] = {
        "read_only": True,
        "legacy_sites": [{
            "site_id": "legacy-east",
            "databases": {"devices.db": {"status": "PASS", "bytes": 64}, "tasks.db": {"status": "PASS", "bytes": 32}},
            "legacy_history_tables": ["device_history"],
            "task_history_sources": ["task_events"],
            "external_history_files": ["db/history/a.jsonl"],
            "business_indexes": {},
            "business_files": {},
        }],
        "v2_sites": [{
            "site_id": "42",
            "target_contract": {"four_database_identity_valid": True},
            "databases": databases,
        }],
    }
    snapshot = json.dumps({
        "kind": "netconsole-v2-static-snapshot",
        "schema": 3,
        "site_id": 42,
        "records": {
            "organizations": [{"org_id": 1, "parent_org_id": None, "kind": "line", "name": "Line"}],
            "devices": [],
            "management_addresses": [],
            "ports": [],
            "fit_ap_ac": [],
            "rail_segments": [],
            "fit_ap_segments": [],
            "site_profile": [{"site_id": 42, "display_name": "Site", "line_org_id": 1}],
            "vehicles": [],
        },
    }, sort_keys=True, separators=(",", ":")).encode()
    inventory_hash = hashlib.sha256(json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return inventory, snapshot, inventory_hash


def test_plan_binds_selected_sites_domain_hashes_and_unproven_fields() -> None:
    inventory, snapshot, digest = _evidence()
    plan = build_import_plan(inventory, source_site_id="legacy-east", target_site_id=42, static_snapshot=snapshot, inventory_sha256=digest)
    assert plan["source"]["site_id"] == "legacy-east"
    assert set(plan["source"]["domains"]) == {"device_static", "tasks", "external_history", "business_files"}
    assert all(len(item["normalized_inventory_evidence_sha256"]) == 64 for item in plan["source"]["domains"].values())
    assert plan["target"]["site_id"] == 42
    assert plan["authorization"] == {"business_database_writes": False, "history_import_enabled": False}
    assert plan == build_import_plan(inventory, source_site_id="legacy-east", target_site_id=42, static_snapshot=snapshot, inventory_sha256=digest)


@pytest.mark.parametrize("change", ["source", "snapshot", "identity"])
def test_plan_rejects_unbound_source_or_target_evidence(change: str) -> None:
    inventory, snapshot, digest = _evidence()
    if change == "source":
        with pytest.raises(ImportPlanError, match="exactly one"):
            build_import_plan(inventory, source_site_id="missing", target_site_id=42, static_snapshot=snapshot, inventory_sha256=digest)
    elif change == "snapshot":
        wrong = json.dumps(
            {"kind": "netconsole-v2-static-snapshot", "schema": 3, "site_id": 43, "records": {}},
            sort_keys=True, separators=(",", ":"),
        ).encode()
        with pytest.raises(ImportPlanError, match="Static snapshot failed V2 preflight: Static snapshot belongs to a different site"):
            build_import_plan(inventory, source_site_id="legacy-east", target_site_id=42, static_snapshot=wrong, inventory_sha256=digest)
    else:
        target = inventory["v2_sites"][0]
        target["databases"]["history.sqlite3"]["identity"]["status"] = "MISMATCH"
        with pytest.raises(ImportPlanError, match="identity mismatch"):
            build_import_plan(inventory, source_site_id="legacy-east", target_site_id=42, static_snapshot=snapshot, inventory_sha256=digest)


def test_plan_rejects_static_snapshot_that_fails_relationship_preflight() -> None:
    inventory, snapshot, digest = _evidence()
    invalid = json.loads(snapshot)
    invalid["records"]["organizations"][0]["kind"] = "station"
    invalid_snapshot = json.dumps(invalid, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(
        ImportPlanError,
        match="Static snapshot failed V2 preflight: site profile must identify a line organization",
    ):
        build_import_plan(
            inventory, source_site_id="legacy-east", target_site_id=42,
            static_snapshot=invalid_snapshot, inventory_sha256=digest,
        )


def test_output_must_be_new_and_inside_existing_workspace_run(tmp_path) -> None:
    workspace = tmp_path / "workspace"
    output_dir = workspace / "_runs" / "task" / "run"
    output_dir.mkdir(parents=True)
    assert _checked_output(output_dir / "plan.json", workspace) == output_dir / "plan.json"
    with pytest.raises(ImportPlanError, match="Workspace _runs"):
        _checked_output(tmp_path / "outside.json", workspace)
    existing = output_dir / "existing.json"
    existing.write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        _checked_output(existing, workspace)


def test_cli_output_uses_canonical_workspace_test_data_root(tmp_path, monkeypatch, capsys) -> None:
    workspace = tmp_path / "NetConsole-Workspace"
    root = workspace / "test-data" / "NetConsole"
    run = root / "_runs" / "b-026" / "run-1"
    run.mkdir(parents=True)
    inventory, snapshot, digest = _evidence()
    inventory_path = tmp_path / "inventory.json"
    snapshot_path = tmp_path / "snapshot.json"
    inventory_bytes = json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()
    inventory_path.write_bytes(inventory_bytes)
    snapshot_path.write_bytes(snapshot)
    digest = hashlib.sha256(inventory_bytes).hexdigest()
    monkeypatch.setattr(module, "test_data_root_base", lambda _: root)
    output = run / "plan.json"
    assert module.main([
        "--inventory", str(inventory_path), "--inventory-sha256", digest,
        "--source-site", "legacy-east", "--target-site-id", "42",
        "--static-snapshot", str(snapshot_path), "--output", str(output),
    ]) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["read_only"] is True
    assert json.loads(capsys.readouterr().out)["output"] == str(output)
    wrong_root_output = workspace / "_runs" / "b-026" / "run-1" / "rejected.json"
    with pytest.raises(SystemExit):
        module.main([
            "--inventory", str(inventory_path), "--inventory-sha256", digest,
            "--source-site", "legacy-east", "--target-site-id", "42",
            "--static-snapshot", str(snapshot_path), "--output", str(wrong_root_output),
        ])
    assert not wrong_root_output.exists()
