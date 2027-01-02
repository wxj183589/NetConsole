from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import ExitStack
from pathlib import Path

import pytest

from netconsole.application.rail_transit import (
    v2_integer_persistent_bootstrap as bootstrap,
)
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.storage.v2_windows_capture_probe import _Win32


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


def _pin(site_id: int | str, snapshot: bytes) -> bootstrap.IntegerPersistentBootstrapPin:
    return bootstrap.IntegerPersistentBootstrapPin(
        "0123456789abcdef", "00112233445566778899aabbccddeeff", site_id,
        hashlib.sha256(snapshot).hexdigest(),
    )


@pytest.mark.parametrize("site_id", [1, str((1 << 53) + 1)])
def test_mock_staging_builds_current_foundation_without_operator_admission(
    tmp_path: Path, site_id: int | str,
) -> None:
    """Contract-only staging coverage; it is not persistent operator acceptance."""
    root = tmp_path / "persistent-root"
    root.mkdir()
    snapshot = _snapshot(site_id)
    stage = bootstrap._new_stage(root, int(site_id))
    bootstrap.foundation._build_integer_site(
        stage, int(site_id), snapshot=bootstrap.preflight_static_snapshot(snapshot, expected_site_id=int(site_id)),
        include_formal_quick_ping=True,
    )
    bootstrap._verify_built_site(stage, int(site_id), require_formal_quick_ping=True)

    assert {path.name for path in stage.iterdir()} == {
        "static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3", "ready",
        "raw", "facts", "derived", "archive",
    }
    with sqlite3.connect(stage / "history.sqlite3") as connection:
        assert connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name='quick_ping_test_samples_v1'",
        ).fetchone() == ("quick_ping_test_samples_v1",)
        assert connection.execute("SELECT version FROM site_meta").fetchone() == (3,)
    assert not (root / str(site_id)).exists()
    assert not (root / bootstrap.PERSISTENT_MARKER_NAME).exists()


def test_existing_v2_history_is_not_silently_provisioned(tmp_path):
    existing = tmp_path / "previous-v2"
    existing.mkdir()
    bootstrap.foundation._build_integer_site(existing, 1)
    with sqlite3.connect(existing / "history.sqlite3") as db:
        db.execute(
            "INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (1,2,3,'keep')",
        )
    db.close()
    before = {p.name: p.read_bytes() for p in existing.glob("*.sqlite3")}
    with pytest.raises(ValueError, match="fresh non-TEST stage"):
        bootstrap.foundation._build_integer_site(existing, 1, include_formal_quick_ping=True)
    with pytest.raises(ValueError, match="existing data was not upgraded"):
        bootstrap._verify_built_site(existing, 1, require_formal_quick_ping=True)
    assert {p.name: p.read_bytes() for p in existing.glob("*.sqlite3")} == before


def test_missing_or_unmatched_independent_approval_fails_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.SERVER)
    root = tmp_path / "persistent-root"
    root.mkdir()
    snapshot = _snapshot(1)
    with pytest.raises(ValueError, match="independent bootstrap pin"):
        bootstrap.IntegerPersistentBootstrapOperator(root, None, snapshot)  # type: ignore[arg-type]
    mismatched = bootstrap.IntegerPersistentBootstrapPin(
        "0123456789abcdef", "00112233445566778899aabbccddeeff", 1, "f" * 64,
    )
    with pytest.raises(ValueError, match="approved digest"):
        bootstrap.IntegerPersistentBootstrapOperator(root, mismatched, snapshot).construct()
    assert list(root.iterdir()) == []


def test_test_mode_policy_rejects_before_native_admission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "persistent-root"
    root.mkdir()
    snapshot = _snapshot(1)
    pin = _pin(1, snapshot)

    def unexpected_admission(*args, **kwargs):
        pytest.fail("TEST policy must reject before native admission")

    monkeypatch.setattr(bootstrap, "_open_persistent_root", unexpected_admission)
    with pytest.raises(ValueError, match="cannot promote TEST"):
        bootstrap.IntegerPersistentBootstrapOperator(root, pin, snapshot).construct()
    assert list(root.iterdir()) == []


def test_failed_mock_stage_keeps_incomplete_marker_and_partial_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "persistent-root"
    root.mkdir()
    snapshot = _snapshot(1)
    marker = root / bootstrap.PERSISTENT_MARKER_NAME
    bootstrap._write_exclusive(marker, bootstrap._marker_bytes(_pin(1, snapshot), state="INCOMPLETE"))
    stage = bootstrap._new_stage(root, 1)

    def fail_after_partial(folder: Path, site_id: int, *, snapshot) -> None:
        (folder / "partial").write_bytes(b"keep")
        raise RuntimeError("synthetic build failure")

    monkeypatch.setattr(bootstrap.foundation, "_build_integer_site", fail_after_partial)
    with pytest.raises(RuntimeError, match="synthetic build failure"):
        bootstrap.foundation._build_integer_site(
            stage, 1, snapshot=bootstrap.preflight_static_snapshot(snapshot, expected_site_id=1),
        )
    marker_payload = json.loads(marker.read_text(encoding="utf-8"))
    assert marker_payload["state"] == "INCOMPLETE"
    assert (stage / "partial").read_bytes() == b"keep"


@pytest.mark.skipif(os.name != "nt", reason="Windows native primitive")
def test_native_marker_write_reopen_reads_exact_bytes(tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    marker.touch(exist_ok=False)
    expected = b"canonical marker bytes"
    api = _Win32()
    with ExitStack() as held:
        with ExitStack() as writer_held:
            writer, identity = api.open_checked(marker, writer_held, directory=False, raw_writer=True)
            bootstrap._write_marker_handle(writer, expected)
        reader, reopened_identity = api.open_checked(
            marker, held, directory=False, snapshot_reader=True,
        )
        assert bytes(reopened_identity.file_id) == bytes(identity.file_id)
        assert api.read_snapshot(reader, api.snapshot_length(reader, 4096)) == expected


@pytest.mark.skipif(os.name != "nt", reason="Windows native primitive")
def test_native_rename_never_replaces_existing_target(tmp_path: Path) -> None:
    source = tmp_path / "stage"
    target = tmp_path / "site"
    source.mkdir()
    target.mkdir()
    (target / "existing").write_bytes(b"keep")

    with pytest.raises(FileExistsError):
        bootstrap._rename_no_replace(source, target)
    assert source.is_dir()
    assert (target / "existing").read_bytes() == b"keep"
