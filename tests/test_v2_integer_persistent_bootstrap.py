from __future__ import annotations

import hashlib
import json
from contextlib import nullcontext
from pathlib import Path

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.core.runtime_mode import RuntimeMode


def _snapshot(site_id: int | str) -> bytes:
    payload = {
        "kind": "netconsole-v2-static-snapshot",
        "schema": 1,
        "site_id": site_id,
        "records": {
            "organizations": [],
            "devices": [],
            "management_addresses": [],
            "ports": [],
            "fit_ap_ac": [],
        },
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


@pytest.fixture
def synthetic_persistent_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    root = tmp_path / "persistent-root"
    root.mkdir()
    monkeypatch.setattr(bootstrap, "_open_persistent_root", lambda root, pin: nullcontext())
    return root


def _pin(site_id: int | str, snapshot: bytes) -> bootstrap.IntegerPersistentBootstrapPin:
    return bootstrap.IntegerPersistentBootstrapPin(
        "0123456789abcdef", "00112233445566778899aabbccddeeff", site_id,
        hashlib.sha256(snapshot).hexdigest(),
    )


@pytest.mark.parametrize("site_id", [1, str((1 << 53) + 1)])
def test_constructs_one_canonical_site_with_four_databases_and_layers(
    synthetic_persistent_root: Path, site_id: int | str,
) -> None:
    snapshot = _snapshot(site_id)
    operator = bootstrap.IntegerPersistentBootstrapOperator(
        synthetic_persistent_root, _pin(site_id, snapshot), snapshot,
    )
    result = operator.construct()

    assert result.site_directory == synthetic_persistent_root / str(site_id)
    assert {path.name for path in result.site_directory.iterdir()} == {
        "static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3", "ready",
        "raw", "facts", "derived", "archive",
    }
    marker = json.loads(result.marker.read_text(encoding="utf-8"))
    assert marker == {
        "kind": "netconsole-v2-persistent", "schema": 1, "profile": "integer-v2", "state": "READY",
        "root_volume_id": "0123456789abcdef", "root_file_id": "00112233445566778899aabbccddeeff",
        "site_id": site_id, "site_schema": 3, "static_snapshot_sha256": hashlib.sha256(snapshot).hexdigest(),
    }
    with pytest.raises(RuntimeError, match="one-use"):
        operator.construct()


def test_missing_or_unmatched_independent_approval_fails_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    root = tmp_path / "persistent-root"
    root.mkdir()
    snapshot = _snapshot(1)
    with pytest.raises(ValueError, match="independent bootstrap pin"):
        bootstrap.IntegerPersistentBootstrapOperator(root, None, snapshot)  # type: ignore[arg-type]
    mismatched = bootstrap.IntegerPersistentBootstrapPin(
        "0123456789abcdef", "00112233445566778899aabbccddeeff", 1, "f" * 64,
    )
    monkeypatch.setattr(bootstrap, "_open_persistent_root", lambda root, pin: nullcontext())
    with pytest.raises(ValueError, match="approved digest"):
        bootstrap.IntegerPersistentBootstrapOperator(root, mismatched, snapshot).construct()
    assert list(root.iterdir()) == []


def test_test_mode_cannot_promote_a_synthetic_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.TEST)
    root = tmp_path / "persistent-root"
    root.mkdir()
    snapshot = _snapshot(1)
    pin = _pin(1, snapshot)
    monkeypatch.setattr(bootstrap, "_open_persistent_root", lambda root, pin: nullcontext())
    with pytest.raises(ValueError, match="cannot promote TEST"):
        bootstrap.IntegerPersistentBootstrapOperator(root, pin, snapshot).construct()
    assert list(root.iterdir()) == []


def test_failed_stage_keeps_incomplete_marker_and_partial_directory(
    synthetic_persistent_root: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = _snapshot(1)

    def fail_after_partial(stage: Path, site_id: int, *, snapshot) -> None:
        (stage / "partial").write_bytes(b"keep")
        raise RuntimeError("synthetic build failure")

    monkeypatch.setattr(bootstrap.foundation, "_build_integer_site", fail_after_partial)
    with pytest.raises(RuntimeError, match="synthetic build failure"):
        bootstrap.IntegerPersistentBootstrapOperator(
            synthetic_persistent_root, _pin(1, snapshot), snapshot,
        ).construct()
    marker = json.loads((synthetic_persistent_root / bootstrap.PERSISTENT_MARKER_NAME).read_text(encoding="utf-8"))
    assert marker["state"] == "INCOMPLETE"
    partial = [path for path in synthetic_persistent_root.iterdir() if path.is_dir()]
    assert len(partial) == 1 and (partial[0] / "partial").read_bytes() == b"keep"
