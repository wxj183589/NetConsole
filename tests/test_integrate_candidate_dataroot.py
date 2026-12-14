from __future__ import annotations

import json
from pathlib import Path

from scripts.maintenance.integrate_candidate_dataroot import integrate


def _candidate(root: Path, site_id: str, marker: str) -> Path:
    candidate = root / f"{site_id}-candidate"
    (candidate / "config").mkdir(parents=True)
    (candidate / "migrations").mkdir()
    (candidate / "sites" / site_id / "files").mkdir(parents=True)
    (candidate / "config" / "application.json").write_text(
        json.dumps({"current_site": site_id}), encoding="utf-8"
    )
    (candidate / "config" / "storage-manifest.json").write_text(
        json.dumps({"data_root": str(candidate), "installation_id": "old"}), encoding="utf-8"
    )
    (candidate / "config" / "site_registry.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "sites": [
                    {
                        "site_id": site_id,
                        "display_name": f"Display {site_id}",
                        "relative_path": f"sites/{site_id}",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (candidate / "sites" / site_id / "files" / "marker.txt").write_text(marker, encoding="utf-8")
    return candidate


def test_integrate_keeps_sites_independent_and_rebinds_root_metadata(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "scripts.maintenance.integrate_candidate_dataroot.TEST_ROOT", tmp_path / "test-data"
    )
    root = tmp_path / "test-data"
    first = _candidate(root, "site-a", "A")
    second = _candidate(root, "site-b", "B")
    destination = root / "integrated"

    result = integrate([first, second], destination)

    assert result["status"] == "PASS"
    assert (destination / "sites" / "site-a" / "files" / "marker.txt").read_text() == "A"
    assert (destination / "sites" / "site-b" / "files" / "marker.txt").read_text() == "B"
    application = json.loads((destination / "config" / "application.json").read_text())
    assert application["recent_sites"] == ["site-a", "site-b"]
    registry = json.loads((destination / "config" / "site_registry.json").read_text())
    assert [item["site_id"] for item in registry["sites"]] == ["site-a", "site-b"]
    assert [item["display_name"] for item in registry["sites"]] == [
        "Display site-a",
        "Display site-b",
    ]
    manifest = json.loads((destination / "config" / "storage-manifest.json").read_text())
    assert manifest["data_root"] == str(destination.resolve())
