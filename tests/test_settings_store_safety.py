from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from netconsole.core import settings as settings_module
from netconsole.core.paths import PathResolver
from netconsole.core.settings import (
    SettingsConflictError,
    SettingsFileInvalidError,
    SettingsStore,
)


def _paths(tmp_path: Path) -> PathResolver:
    return PathResolver(app_root=tmp_path, data_root=tmp_path / "data")


@pytest.mark.parametrize("payload", [b"{broken", b"[1, 2, 3]", b"\xff\xfe"])
def test_invalid_existing_settings_are_preserved_and_refuse_writes(
    tmp_path: Path, payload: bytes
) -> None:
    paths = _paths(tmp_path)
    paths.settings_path.parent.mkdir(parents=True)
    paths.settings_path.write_bytes(payload)

    with pytest.raises(SettingsFileInvalidError):
        SettingsStore(paths)

    assert paths.settings_path.read_bytes() == payload


def test_optical_threshold_snapshot_pins_value_to_settings_version(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    paths.settings_path.parent.mkdir(parents=True)
    payload = json.dumps(
        {settings_module.OPTICAL_RX_THRESHOLD_KEY: -12.5},
    ).encode("utf-8")
    paths.settings_path.write_bytes(payload)

    threshold, version = settings_module.read_optical_rx_threshold_snapshot(paths)

    assert threshold == -12.5
    assert version == settings_module._version(payload)
    assert paths.settings_path.read_bytes() == payload


@pytest.mark.parametrize(
    "payload",
    [
        None,
        b"{broken",
        json.dumps({}).encode("utf-8"),
        json.dumps({settings_module.OPTICAL_RX_THRESHOLD_KEY: "-13.99"}).encode("utf-8"),
        json.dumps({settings_module.OPTICAL_RX_THRESHOLD_KEY: float("nan")}).encode("utf-8"),
    ],
)
def test_optical_threshold_snapshot_keeps_missing_or_invalid_settings_unknown(
    tmp_path: Path, payload: bytes | None,
) -> None:
    paths = _paths(tmp_path)
    if payload is not None:
        paths.settings_path.parent.mkdir(parents=True)
        paths.settings_path.write_bytes(payload)

    threshold, version = settings_module.read_optical_rx_threshold_snapshot(paths)

    assert threshold is None
    if payload is None or payload == b"{broken":
        assert version is None
    else:
        assert version is not None


def test_atomic_replace_failure_rolls_back_memory_and_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    store = SettingsStore(paths)
    store.set_theme("dark")
    original = paths.settings_path.read_bytes()

    def fail_replace(_source: Path, _target: Path) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(settings_module.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        store.set_language("en_US")

    assert store.language == "zh_CN"
    assert store.dirty_keys == frozenset()
    assert paths.settings_path.read_bytes() == original
    assert list(paths.settings_path.parent.glob(".settings.json.*.tmp")) == []


def test_optical_settings_update_is_single_field_and_version_checked(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert settings_module.read_optical_rx_threshold_snapshot(paths, strict=True) == (None, None)
    assert not paths.config_dir.exists()
    threshold, version = settings_module.save_optical_rx_threshold(paths, -13.99, None)
    assert (threshold, version) == settings_module.read_optical_rx_threshold_snapshot(paths)
    path = paths.settings_path
    key = settings_module.OPTICAL_RX_THRESHOLD_KEY
    assert json.loads(path.read_bytes()) == {key: -13.99}

    other_fields = {"theme": "dark", "site/preferences": {"units": ["dBm", None, True]}}
    path.write_text(json.dumps(other_fields | {key: "invalid"}), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(SettingsConflictError):
        settings_module.save_optical_rx_threshold(paths, -12, version)
    assert path.read_bytes() == before
    missing_threshold, current_version = settings_module.read_optical_rx_threshold_snapshot(paths, strict=True)
    assert missing_threshold is None and current_version is not None
    saved = settings_module.save_optical_rx_threshold(paths, -12, current_version)
    assert saved == settings_module.read_optical_rx_threshold_snapshot(paths)
    assert saved[0] == -12 and saved[1] != current_version
    assert json.loads(path.read_bytes()) == other_fields | {key: -12}


def test_optical_settings_write_preserves_damaged_file_and_handles_replace_failure(tmp_path: Path, monkeypatch) -> None:
    paths = _paths(tmp_path)
    path = paths.settings_path
    path.parent.mkdir(parents=True)
    path.write_bytes(b"{broken")
    with pytest.raises(SettingsFileInvalidError):
        settings_module.read_optical_rx_threshold_snapshot(paths, strict=True)
    with pytest.raises(SettingsFileInvalidError):
        settings_module.save_optical_rx_threshold(paths, -12, None)
    assert path.read_bytes() == b"{broken"

    path.write_bytes(b'{"theme":"light"}')
    before = path.read_bytes()
    version = settings_module.read_optical_rx_threshold_snapshot(paths)[1]

    def fail_replace(_source: Path, _target: Path) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(settings_module.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        settings_module.save_optical_rx_threshold(paths, -12, version)
    assert path.read_bytes() == before
    assert list(path.parent.glob(".settings.json.*.tmp")) == []


def test_optical_settings_rejects_hardlinked_lock_file(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.config_dir.mkdir(parents=True)
    unrelated = tmp_path / "unrelated.json"
    unrelated.write_bytes(b"")
    lock_path = paths.config_dir / ".settings.json.lock"
    os.link(unrelated, lock_path)

    try:
        with pytest.raises(SettingsFileInvalidError):
            settings_module.save_optical_rx_threshold(paths, -12, None)
    finally:
        lock_path.unlink()

    assert unrelated.read_bytes() == b""
    assert not paths.settings_path.exists()


def test_stale_same_key_conflicts_but_unrelated_keys_merge(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    first = SettingsStore(paths)
    stale = SettingsStore(paths)
    first.set_theme("dark")
    stale.set_value("unrelated/value", 7)
    assert SettingsStore(paths).get_value("unrelated/value") == 7

    stale_again = SettingsStore(paths)
    SettingsStore(paths).set_theme("light")
    with pytest.raises(SettingsConflictError):
        stale_again.set_theme("dark")
    assert stale_again.theme == "dark"
    assert stale_again.dirty_keys == frozenset()


def test_explicit_restore_old_value_uses_version_cas(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    initial = SettingsStore(paths)
    initial.set_theme("light")
    stale = SettingsStore(paths)
    version = stale.version
    SettingsStore(paths).set_theme("dark")

    with pytest.raises(SettingsConflictError):
        stale.update_explicit({"theme": "light"}, expected_version=version)

    assert json.loads(paths.settings_path.read_text(encoding="utf-8"))["theme"] == "dark"


def test_invalid_persisted_values_are_normalized_without_losing_unknown_keys(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    paths.settings_path.parent.mkdir(parents=True)
    paths.settings_path.write_text(
        json.dumps(
            {
                "theme": "neon",
                "language": "fr_FR",
                "external_terminal/type": "Windows Terminal",
                "extension/owned": {"keep": True},
            }
        ),
        encoding="utf-8",
    )

    store = SettingsStore(paths)

    assert store.theme == "dark"
    assert store.language == "zh_CN"
    assert store.values["external_terminal/type"] == "securecrt"
    assert store.dirty_keys == frozenset()
    persisted = json.loads(paths.settings_path.read_text(encoding="utf-8"))
    assert persisted["theme"] == "dark"
    assert persisted["language"] == "zh_CN"
    assert persisted["external_terminal/type"] == "securecrt"
    assert persisted["extension/owned"] == {"keep": True}


def test_trackside_concurrency_defaults_and_legacy_values_are_normalized(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    fresh = SettingsStore(paths)
    assert fresh.get_value("trackside_ap/max_device_concurrency") == 20

    paths.settings_path.parent.mkdir(parents=True, exist_ok=True)
    paths.settings_path.write_text(
        json.dumps(
            {
                "trackside_ap/max_device_concurrency": 50,
                "trackside_ap/max_switch_concurrency": 64,
                "trackside_ap/max_fit_ap_concurrency": 500,
            }
        ),
        encoding="utf-8",
    )
    restored = SettingsStore(paths)
    assert restored.get_value("trackside_ap/max_device_concurrency") == 50
    assert restored.get_value("trackside_ap/max_switch_concurrency") == 20
    assert restored.get_value("trackside_ap/max_fit_ap_concurrency") == 500
