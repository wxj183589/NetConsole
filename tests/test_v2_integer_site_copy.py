from __future__ import annotations

from contextlib import closing
import sqlite3
from pathlib import Path

import pytest

from netconsole.core.runtime_environment import test_data_root_base as isolated_test_base
from netconsole.repositories.v2_integer_foundation import IntegerSite, initialize_integer_site
from netconsole.repositories.v2_integer_site_copy import (
    MaintainedSourceOwner,
    SiteCopyConflict,
    copy_integer_site,
)


@pytest.fixture
def copy_fixture(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_PROJECT_ROOT", str(tmp_path / "checkout"))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    run = isolated_test_base() / "_runs" / "integer-site-copy" / "actual"
    source_root = run / "source"
    target_root = run / "target"
    source_root.mkdir(parents=True)
    target_root.mkdir()
    source = initialize_integer_site(source_root, 7)
    device = source.register_device("source-device")
    with closing(sqlite3.connect(source.directory / "dynamic.sqlite3")) as connection, connection:
        connection.execute(
            "INSERT INTO device_state(device_id,observed_at_ns,state) VALUES (?,?,?)",
            (device, 123, "up"),
        )
    with closing(sqlite3.connect(source.directory / "tasks.sqlite3")) as connection, connection:
        task_id = connection.execute("INSERT INTO tasks(state) VALUES ('done')").lastrowid
        connection.execute(
            "INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,?)",
            (task_id, 1, 1),
        )
    with closing(sqlite3.connect(source.directory / "history.sqlite3")) as connection, connection:
        connection.execute(
            "INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,?,?,?)",
            (device, 1, 456, "up"),
        )
    (source.directory / "raw" / "nested").mkdir()
    (source.directory / "raw" / "nested" / "packet.bin").write_bytes(b"raw")
    (source.directory / "facts" / "facts.json").write_text('{"ok":true}', encoding="utf-8")
    (source.directory / "derived" / "derived.txt").write_text("derived", encoding="utf-8")
    (source.directory / "archive" / "archive.dat").write_bytes(b"archive")
    return source, target_root, run


def test_copy_requires_owner_exit_and_reopens_all_domains_and_layers(copy_fixture):
    source, target_root, _run = copy_fixture
    owner = MaintainedSourceOwner(source.directory)

    with pytest.raises(SiteCopyConflict) as active:
        copy_integer_site(owner, target_root)
    assert active.value.code == "source_owner_active"

    owner.exit()
    result = copy_integer_site(owner, target_root)

    assert result.target_directory == target_root / "7"
    assert result.domains == ("static", "dynamic", "tasks", "history")
    assert result.layers == ("raw", "facts", "derived", "archive")
    assert result.independently_reopened
    copied = IntegerSite(target_root, 7)
    assert copied.device(1) == (1, "source-device", False)
    assert (copied.directory / "raw" / "nested" / "packet.bin").read_bytes() == b"raw"
    assert (copied.directory / "facts" / "facts.json").read_text(encoding="utf-8") == '{"ok":true}'
    assert (copied.directory / "derived" / "derived.txt").read_text(encoding="utf-8") == "derived"
    assert (copied.directory / "archive" / "archive.dat").read_bytes() == b"archive"
    for domain in result.domains:
        with closing(sqlite3.connect(copied.directory / f"{domain}.sqlite3")) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert connection.execute("PRAGMA foreign_key_check").fetchone() is None


def test_copy_does_not_accept_caller_evidence_or_touch_an_existing_target(copy_fixture):
    source, target_root, _run = copy_fixture
    with pytest.raises(SiteCopyConflict) as untrusted:
        copy_integer_site(object(), target_root)
    assert untrusted.value.code == "source_owner_required"

    owner = MaintainedSourceOwner(source.directory)
    owner.exit()
    target = target_root / "7"
    target.mkdir()
    marker = target / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    with pytest.raises(SiteCopyConflict) as existing:
        copy_integer_site(owner, target_root)
    assert existing.value.code == "target_exists"
    assert marker.read_text(encoding="utf-8") == "keep"


def test_copy_binds_to_the_maintained_source_bytes(copy_fixture):
    source, target_root, _run = copy_fixture
    owner = MaintainedSourceOwner(source.directory)
    owner.exit()
    (source.directory / "raw" / "nested" / "packet.bin").write_bytes(b"changed")

    with pytest.raises(SiteCopyConflict) as changed:
        copy_integer_site(owner, target_root)
    assert changed.value.code == "source_changed"
    assert not (target_root / "7").exists()


def test_copy_isolation_rejects_unscoped_target_before_writing(copy_fixture, tmp_path):
    source, _target_root, _run = copy_fixture
    owner = MaintainedSourceOwner(source.directory)
    owner.exit()
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(SiteCopyConflict) as escaped:
        copy_integer_site(owner, outside)
    assert escaped.value.code == "outside_test_storage"
    assert list(outside.iterdir()) == []
