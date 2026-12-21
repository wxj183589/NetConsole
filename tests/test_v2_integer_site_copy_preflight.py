from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from netconsole.core.runtime_environment import (
    test_data_root_base as isolated_test_base,
)
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.repositories.v2_integer_site_copy_preflight import (
    CLOSED_DELETE,
    CONSISTENT_EXPORT,
    SiteCopyConflict,
    SourceClosureWitness,
    preflight_integer_site_copy,
)


@pytest.fixture
def isolated_site(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path]:
    monkeypatch.setenv("NETCONSOLE_PROJECT_ROOT", str(tmp_path / "checkout"))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    run = isolated_test_base() / "_runs" / "integer-site-copy" / "fixture"
    run.mkdir(parents=True)
    site = initialize_integer_site(run, 7)
    active = run / "active-site"
    active.mkdir()
    return site.directory, active, run


def _witness(source: Path) -> SourceClosureWitness:
    return SourceClosureWitness(
        stop_complete=True,
        drain_complete=True,
        process_exited=True,
        exclusive_source_permission=True,
        disposition=CLOSED_DELETE,
        source_path=source,
    )


def test_complete_detached_site_is_formally_eligible_only_with_closed_source_witness(isolated_site):
    site_directory, active, run = isolated_site
    source = run / "original-site"
    source.mkdir()
    source.rmdir()
    before = {path: path.read_bytes() for path in site_directory.glob("*.sqlite3")}

    result = preflight_integer_site_copy(
        site_directory,
        site_id=7,
        active_path=active,
        source_closure=_witness(source),
    )

    assert result.structure_eligible
    assert result.target_eligible
    assert result.formal_eligible
    assert result.open_eligible
    assert result.domains == ("static", "dynamic", "tasks", "history")
    assert result.layers == ("raw", "facts", "derived", "archive")
    assert {path: path.read_bytes() for path in site_directory.glob("*.sqlite3")} == before


def test_missing_or_incomplete_source_closure_never_becomes_formally_eligible(isolated_site):
    site_directory, active, run = isolated_site
    for witness in (
        None,
        SourceClosureWitness(True, True, False, True, CLOSED_DELETE, run / "missing"),
        SourceClosureWitness(True, True, True, False, CLOSED_DELETE, run / "missing"),
        SourceClosureWitness(True, True, True, True, CONSISTENT_EXPORT),
    ):
        result = preflight_integer_site_copy(
            site_directory,
            site_id=7,
            active_path=active,
            source_closure=witness,
        )
        assert result.structure_eligible
        assert not result.formal_eligible
        assert result.formal_rejection_codes


@pytest.mark.parametrize(
    "entry",
    ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3", "raw", "facts", "derived", "archive", "ready"),
)
def test_four_domain_and_relative_layer_layout_is_required(isolated_site, entry):
    site_directory, active, _run = isolated_site
    path = site_directory / entry
    if path.is_dir():
        path.rmdir()
    else:
        path.unlink()
    with pytest.raises(SiteCopyConflict) as exc_info:
        preflight_integer_site_copy(site_directory, site_id=7, active_path=active)
    assert exc_info.value.code == "incomplete_layout"


@pytest.mark.parametrize("mutation", ("site", "domain", "schema"))
def test_wrong_site_domain_or_schema_is_rejected_by_foundation_verifier(isolated_site, mutation):
    site_directory, active, _run = isolated_site
    if mutation == "site":
        with pytest.raises(SiteCopyConflict) as exc_info:
            preflight_integer_site_copy(site_directory, site_id=8, active_path=active)
        assert exc_info.value.code == "site_identity"
        return

    database = site_directory / "dynamic.sqlite3"
    with sqlite3.connect(database) as connection, connection:
        if mutation == "domain":
            connection.execute("UPDATE site_meta SET domain='wrong'")
        else:
            connection.execute("UPDATE site_meta SET version=version + 1")
    with pytest.raises(SiteCopyConflict) as exc_info:
        preflight_integer_site_copy(site_directory, site_id=7, active_path=active)
    assert exc_info.value.code == "foundation_mismatch"


def test_directory_escape_and_links_are_rejected(isolated_site, tmp_path):
    site_directory, active, run = isolated_site
    outside = tmp_path / "outside-site"
    outside.mkdir()
    with pytest.raises(SiteCopyConflict) as escaped:
        preflight_integer_site_copy(outside, site_id=7, active_path=active)
    assert escaped.value.code == "outside_test_storage"

    linked = run / "linked-site" / "7"
    linked.parent.mkdir()
    try:
        linked.symlink_to(site_directory, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable in this isolated Windows fixture")
    with pytest.raises(SiteCopyConflict) as link_error:
        preflight_integer_site_copy(linked, site_id=7, active_path=active)
    assert link_error.value.code == "unsafe_link"

def test_active_sqlite_sidecars_are_rejected(isolated_site):
    site_directory, active, _run = isolated_site
    sidecar = site_directory / "static.sqlite3-wal"
    sidecar.write_bytes(b"active")
    with pytest.raises(SiteCopyConflict) as sidecar_error:
        preflight_integer_site_copy(site_directory, site_id=7, active_path=active)
    assert sidecar_error.value.code == "sqlite_sidecar"


def test_consistent_export_requires_an_independent_receipt(isolated_site):
    site_directory, active, _run = isolated_site
    result = preflight_integer_site_copy(
        site_directory,
        site_id=7,
        active_path=active,
        source_closure=SourceClosureWitness(
            stop_complete=True,
            drain_complete=True,
            process_exited=True,
            exclusive_source_permission=True,
            disposition=CONSISTENT_EXPORT,
            independent_export_receipt="synthetic-closed-export-receipt",
        ),
    )
    assert result.formal_eligible
