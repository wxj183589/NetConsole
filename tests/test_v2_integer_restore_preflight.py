from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from netconsole.core.runtime_environment import test_data_root_base as isolated_test_base
from netconsole.repositories.v2_integer_restore_preflight import (
    RestoreConflict,
    preflight_restore,
)


@pytest.fixture
def isolated_restore_run(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("NETCONSOLE_PROJECT_ROOT", str(tmp_path / "checkout"))
    approved = isolated_test_base() / "_runs"
    run = approved / "restore-preflight" / "fixture" / "v2-integer-restore"
    run.mkdir(parents=True)
    return run


def _create_database(path: Path, site_id: int, *, rows: tuple[tuple[int, int, str], ...]) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(
            """
            CREATE TABLE records (
                id INTEGER PRIMARY KEY,
                site_id INTEGER NOT NULL,
                value TEXT NOT NULL
            ) STRICT;
            """
        )
        connection.executemany("INSERT INTO records VALUES (?, ?, ?)", rows)
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def _backup(source: Path, target: Path) -> None:
    with closing(sqlite3.connect(source)) as source_connection, closing(sqlite3.connect(target)) as target_connection:
        source_connection.backup(target_connection)


def _preflight(
    source: Path,
    target: Path,
    active: Path,
    *,
    source_highwater: int,
    target_highwater: int,
    protected_roots: tuple[Path, ...] = (),
):
    return preflight_restore(
        source,
        target,
        site_id=7,
        table="records",
        source_highwater=source_highwater,
        target_highwater=target_highwater,
        active_path=active,
        protected_roots=protected_roots,
    )


def test_sqlite_backup_candidate_is_read_only_and_keeps_integer_highwater_contract(isolated_restore_run):
    original = isolated_restore_run / "original.sqlite3"
    source = isolated_restore_run / "source.sqlite"
    target = isolated_restore_run / "target.sqlite"
    high_id = (1 << 53) + 17
    _create_database(original, 7, rows=((3, 7, "small"), (high_id, 7, "large")))
    _backup(original, source)
    _backup(source, target)
    original_bytes = original.read_bytes()
    target_bytes = target.read_bytes()

    result = _preflight(source, target, original, source_highwater=high_id + 5, target_highwater=high_id + 9)

    assert result.source_max_id == result.target_max_id == high_id
    assert result.source_highwater == high_id + 5
    assert result.target_highwater == high_id + 9
    assert result.source_sha256 == result.target_sha256
    assert source.read_bytes() == target_bytes
    assert target.read_bytes() == target_bytes
    assert original.read_bytes() == original_bytes


@pytest.mark.parametrize(
    ("case", "expected"),
    (("source_highwater", "highwater_conflict"), ("target_highwater", "highwater_conflict")),
)
def test_highwater_witness_must_cover_rows_and_restore_scope(isolated_restore_run, case, expected):
    original = isolated_restore_run / "original.sqlite3"
    source = isolated_restore_run / "source.sqlite"
    target = isolated_restore_run / "target.sqlite"
    high_id = (1 << 53) + 17
    _create_database(original, 7, rows=((high_id, 7, "large"),))
    _backup(original, source)
    _backup(source, target)
    values = {"source_highwater": high_id, "target_highwater": high_id}
    values[case] = high_id - 1

    with pytest.raises(RestoreConflict) as exc_info:
        _preflight(source, target, original, **values)
    assert exc_info.value.code == expected


def test_cross_site_active_and_protected_boundaries_fail_before_opening_candidate(isolated_restore_run):
    original = isolated_restore_run / "original.sqlite3"
    source = isolated_restore_run / "source.sqlite"
    target = isolated_restore_run / "target.sqlite"
    protected = isolated_restore_run / "protected"
    protected.mkdir()
    _create_database(original, 7, rows=((1, 7, "kept"),))
    _backup(original, source)
    _backup(source, target)
    original_bytes = original.read_bytes()
    source_bytes = source.read_bytes()
    target_bytes = target.read_bytes()

    with pytest.raises(RestoreConflict, match="identity_conflict") as cross_site:
        preflight_restore(
            source,
            target,
            site_id=8,
            table="records",
            source_highwater=1,
            target_highwater=1,
            active_path=original,
        )
    assert cross_site.value.code == "identity_conflict"

    with pytest.raises(RestoreConflict) as active:
        _preflight(source, original, original, source_highwater=1, target_highwater=1)
    assert active.value.code == "active_path"

    protected_target = protected / "target.sqlite"
    _backup(source, protected_target)
    with pytest.raises(RestoreConflict) as protected_conflict:
        _preflight(
            source,
            protected_target,
            original,
            source_highwater=1,
            target_highwater=1,
            protected_roots=(protected,),
        )
    assert protected_conflict.value.code == "protected_path"

    assert source.read_bytes() == source_bytes
    assert target.read_bytes() == target_bytes
    assert original.read_bytes() == original_bytes


def test_faults_reject_sidecars_non_integer_schema_and_outside_test_paths(isolated_restore_run):
    original = isolated_restore_run / "original.sqlite3"
    source = isolated_restore_run / "source.sqlite"
    target = isolated_restore_run / "target.sqlite"
    _create_database(original, 7, rows=((1, 7, "kept"),))
    _backup(original, source)
    _backup(source, target)
    (source.with_name(source.name + "-wal")).write_bytes(b"active")
    with pytest.raises(RestoreConflict) as sidecar:
        _preflight(source, target, original, source_highwater=1, target_highwater=1)
    assert sidecar.value.code == "sqlite_sidecar"
    source.with_name(source.name + "-wal").unlink()

    outside = Path(isolated_restore_run.anchor) / "not-authorized-v2-restore.sqlite3"
    with pytest.raises(RestoreConflict) as outside_test:
        _preflight(outside, target, original, source_highwater=1, target_highwater=1)
    assert outside_test.value.code == "outside_test_storage"

    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute("DROP TABLE records")
        connection.execute("CREATE TABLE records (id TEXT PRIMARY KEY, site_id INTEGER NOT NULL, value TEXT) STRICT")
        connection.execute("INSERT INTO records VALUES ('1', 7, 'invalid')")
    with pytest.raises(RestoreConflict) as integer_key:
        _preflight(source, target, original, source_highwater=1, target_highwater=1)
    assert integer_key.value.code == "integer_key"


@pytest.mark.parametrize("which", ("source", "target"))
def test_rejects_wrong_detached_file_leaf(isolated_restore_run, which):
    original = isolated_restore_run / "original.sqlite3"
    source = isolated_restore_run / "source.sqlite"
    target = isolated_restore_run / "target.sqlite"
    wrong = isolated_restore_run / "other.sqlite3"
    _create_database(original, 7, rows=((1, 7, "kept"),))
    for path in (source, target, wrong):
        _backup(original, path)
    if which == "source":
        source = wrong
    else:
        target = wrong
    with pytest.raises(RestoreConflict) as exc_info:
        _preflight(source, target, original, source_highwater=1, target_highwater=1)
    assert exc_info.value.code == "wrong_restore_leaf"


def test_rejects_cross_run_even_with_correct_detached_names(isolated_restore_run):
    original = isolated_restore_run / "original.sqlite3"
    source = isolated_restore_run / "source.sqlite"
    other = isolated_restore_run.parent.parent / "other-fixture" / "v2-integer-restore"
    other.mkdir(parents=True)
    target = other / "target.sqlite"
    _create_database(original, 7, rows=((1, 7, "kept"),))
    _backup(original, source)
    _backup(original, target)
    with pytest.raises(RestoreConflict) as exc_info:
        _preflight(source, target, original, source_highwater=1, target_highwater=1)
    assert exc_info.value.code == "cross_run"
