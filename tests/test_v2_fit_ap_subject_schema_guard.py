"""File-backed isolated regression for the fresh-v4 subject schema guard.

This exercises real bootstrap and test-site readback, not the Windows pin,
publication or collector write path. Only synthetic temporary stores mutate.
"""
import builtins
from contextlib import closing
import sqlite3

import pytest

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _verify_built_site
from netconsole.repositories.v2_integer_foundation import (
    initialize_fit_ap_split_test_site,
    _build_integer_site,
    verify_fit_ap_split_test_site,
)
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment


def _bytes(folder):
    return {path.name: path.read_bytes() for path in folder.glob("*.sqlite3")}


def test_fresh_v3_bootstrap_and_enrollment_do_not_import_split_module(tmp_path, monkeypatch):
    original_import = builtins.__import__

    def deny_split(name, *args, **kwargs):
        if name == "netconsole.repositories.v2_fit_ap_static_schema":
            raise AssertionError("legacy v3 must not import the split schema")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", deny_split)
    folder = tmp_path / "legacy-stage"
    folder.mkdir()
    # Match the existing bootstrap contract-only stage fixture; plain
    # initialize_integer_site lacks the required Product Export Tasks schema.
    _build_integer_site(folder, 1, include_formal_quick_ping=True)
    before = _bytes(folder)
    _verify_built_site(folder, 1, require_formal_quick_ping=True)
    enrollment = TrustedV2CatalogEnrollment(
        root=tmp_path, site_id=1, approved_ready_marker_sha256="a" * 64,
    )
    assert enrollment.site_schema == 3
    assert _bytes(folder) == before


def test_fresh_v4_bootstrap_and_cold_readback_are_read_only(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    before = _bytes(folder)
    _verify_built_site(folder, 1, site_schema=4)
    verify_fit_ap_split_test_site(tmp_path, 1)
    assert set(before) == {"static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"}
    assert _bytes(folder) == before


@pytest.mark.parametrize(
    ("domain", "changes"),
    [
        ("tasks", ["DROP INDEX sessions_task_session"]),
        ("tasks", ["DROP INDEX sessions_task_session",
                   "CREATE INDEX sessions_task_session ON sessions(task_id, session_id)"]),
        ("history", ["DROP TABLE collection_fit_ap_subjects",
                     "CREATE VIEW collection_fit_ap_subjects AS SELECT 1 AS task_id"]),
        ("history", ["DROP INDEX collection_fit_ap_subjects_by_ap",
                     "CREATE INDEX collection_fit_ap_subjects_by_ap ON collection_fit_ap_subjects (ac_id, fit_ap_id, task_id)"]),
    ],
    ids=["missing-session-index", "nonunique-session-index", "history-view", "noncanonical-index"],
)
def test_tampered_v4_schema_rejected_at_bootstrap_and_cold_readback(tmp_path, domain, changes):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / f"{domain}.sqlite3")) as db, db:
        for sql in changes:
            db.execute(sql)
        # Metadata and database-level integrity alone do not detect this case.
        assert db.execute("SELECT site_id, domain, version FROM site_meta").fetchall() == [(1, domain, 4)]
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    before = _bytes(folder)
    for verify in (
        lambda: _verify_built_site(folder, 1, site_schema=4),
        lambda: verify_fit_ap_split_test_site(tmp_path, 1),
    ):
        with pytest.raises(ValueError, match=f"split FIT-AP {domain} subject schema mismatch"):
            verify()
        assert _bytes(folder) == before


def test_mixed_version_is_rejected_without_modifying_store(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE site_meta SET version=3")
    before = _bytes(folder)
    with pytest.raises(ValueError, match="foundation verification"):
        _verify_built_site(folder, 1, site_schema=4)
    with pytest.raises(ValueError, match="foundation verification"):
        verify_fit_ap_split_test_site(tmp_path, 1)
    assert _bytes(folder) == before


def test_unknown_enrollment_version_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="unrecognized Catalog site schema"):
        TrustedV2CatalogEnrollment(
            root=tmp_path, site_id=1, approved_ready_marker_sha256="a" * 64, site_schema=5,
        )


@pytest.mark.parametrize("entry", ["fixed-startup", "first-run"])
def test_fixed_v3_startup_without_split_module(tmp_path, monkeypatch, entry):
    import json
    from io import StringIO
    from types import SimpleNamespace

    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend import v2_product_first_run as first, v2_product_static_publication as publication

    real_import = builtins.__import__

    def deny_split(name, *args, **kwargs):
        if name == "netconsole.repositories.v2_fit_ap_static_schema":
            raise AssertionError("v3 must not import split")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", deny_split)
    if entry == "first-run":
        first.verify_first_run_completion(tmp_path, SimpleNamespace(site_schema=3))
        with pytest.raises(PermissionError, match="completion evidence is missing"):
            first.verify_first_run_completion(tmp_path, SimpleNamespace(site_schema=4))
        return

    events = []
    selection = SimpleNamespace(location=None, site_id=1, additive=False)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(publication, "recover_pending_publication", lambda *_: events.append("recover"))

    def receipt(*_, expected_site_schema, **kwargs):
        events.append(expected_site_schema)
        raise ValueError("stop before acquiring the Product runtime")

    monkeypatch.setattr(child, "read_approved_catalog_receipt", receipt)
    wire = StringIO(json.dumps(dict(schema=1, profile=child._PROFILE, operator_directory=str(tmp_path),
                                   launch_id="b" * 32, session_token="a" * 32)) + "\n")
    output = StringIO()
    provider = object.__new__(child.ProductCollectorApprovalProvider)
    assert child.serve_from_parent(wire, output, product_approval_provider=provider) == 1
    assert events == [4, "recover", 3]


@pytest.mark.parametrize("corrupt_at", ["stage", "after-rename", None])
def test_v4_static_schema_controls_ready_publication(tmp_path, monkeypatch, corrupt_at):
    import json
    from contextlib import nullcontext
    from hashlib import sha256
    from types import SimpleNamespace

    from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as boot
    from netconsole.repositories import v2_integer_foundation as foundation

    source = tmp_path / "source"
    source.mkdir()
    site = initialize_fit_ap_split_test_site(source, 1)
    with closing(sqlite3.connect(site / "static.sqlite3")) as db:
        snapshot = foundation._split_static_bytes(db, 1)
    root = tmp_path / "bootstrap"
    root.mkdir()
    target = root / "1"
    marker = root / boot.PERSISTENT_MARKER_NAME
    volume = "1" * 16
    stage_id, guard_id = "2" * 32, "3" * 32
    pin = boot.IntegerPersistentBootstrapPin(volume, "4" * 32, 1, sha256(snapshot).hexdigest())
    admission = SimpleNamespace(canonical_root=root, volume_id=volume, file_id=pin.root_file_id, held=None,
                                acl=SimpleNamespace(check=lambda *_a, **_kw: None))
    admission.api = SimpleNamespace(
        open_checked=lambda path, *_a, directory, **_kw: (path, SimpleNamespace(
            volume=int(volume, 16), file_id=bytes.fromhex(stage_id if directory else guard_id))),
        snapshot_length=lambda *_: 0,
    )
    # Use real SQLite, checks and publication control flow; replace native
    # identity handles and use only paths under this test's isolated fixture.
    monkeypatch.setattr(boot.IntegerPersistentBootstrapOperator, "_reject_test_promotion", lambda _: None)
    monkeypatch.setattr(boot, "_open_persistent_root", lambda *_: nullcontext(admission))
    monkeypatch.setattr(boot, "_verify_staging_directory", lambda *_: None)
    def reserve_marker(_admission, raw, _held):
        marker.write_bytes(raw)
        return marker, None

    monkeypatch.setattr(boot, "_reserve_incomplete_marker", reserve_marker)
    monkeypatch.setattr(boot, "_reopen_marker_bytes", lambda *_: marker.read_bytes())
    states = []

    def write_marker(path, raw):
        states.append(json.loads(raw)["state"])
        path.write_bytes(raw)

    monkeypatch.setattr(boot, "_write_marker_handle", write_marker)

    def tamper(folder):
        with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
            db.execute("CREATE INDEX unexpected_static_index ON fit_ap_devices(name)")
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []

    def provision(_admission, folder):
        (folder / boot.PERSISTENT_COLLECTOR_GUARD_NAME).touch()
        if corrupt_at == "stage":
            tamper(folder)
        return stage_id, guard_id

    def rename(stage, published):
        stage.rename(published)
        if corrupt_at == "after-rename":
            tamper(published)

    monkeypatch.setattr(boot, "_provision_fresh_collector_guard", provision)
    monkeypatch.setattr(boot, "_rename_no_replace", rename)
    operator = boot.IntegerPersistentBootstrapOperator(root, pin, snapshot, split_fit_ap=True)
    if corrupt_at:
        with pytest.raises(ValueError, match="split Static does not match the exact candidate DDL"):
            operator.construct()
        assert states == ["INCOMPLETE"]
        assert json.loads(marker.read_bytes())["state"] == "INCOMPLETE"
        assert target.exists() == (corrupt_at == "after-rename")
        assert len(list(root.glob("*/static.sqlite3"))) == 1
    else:
        assert operator.construct().site_schema == 4
        assert target.is_dir()
        assert states == ["READY"]
        assert json.loads(marker.read_bytes())["state"] == "READY"
