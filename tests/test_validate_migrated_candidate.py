from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.maintenance import validate_migrated_candidate as tool


def test_candidate_guard_requires_isolated_application_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "TEST_ROOT", tmp_path / "test-data")
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(tool.CandidateValidationError):
        tool._guard_root(outside)

    candidate = tool.TEST_ROOT / "candidate"
    (candidate / "config").mkdir(parents=True)
    (candidate / "config" / "application.json").write_text(
        json.dumps({"current_site": "demo"}), encoding="utf-8"
    )
    assert tool._guard_root(candidate) == candidate.resolve()


def test_candidate_environment_points_history_reader_at_isolated_root(tmp_path: Path) -> None:
    environment = tool._candidate_environment(tmp_path / "candidate")

    assert environment["NETCONSOLE_DATA_ROOT"] == str(tmp_path / "candidate")
    assert environment["NETCONSOLE_GROUND_ARCHIVE_ROOT"] == str(tmp_path / "candidate")
    assert environment["NETCONSOLE_RUNTIME_MODE"] == "test"
