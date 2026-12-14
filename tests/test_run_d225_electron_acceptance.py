from __future__ import annotations

from pathlib import Path

import pytest

from scripts.maintenance import run_d225_electron_acceptance as tool


def test_electron_acceptance_rejects_protected_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool, "TEST_ROOT", tmp_path / "test-data")
    protected = tool.TEST_ROOT / "candidate" / ".." / ".." / "NetConsoleData-1211"
    with pytest.raises(tool.ElectronAcceptanceError):
        tool._guard(protected)
