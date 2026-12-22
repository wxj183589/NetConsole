"""Synthetic fixed native operator approval; no actual site or sockets."""

from contextlib import ExitStack, contextmanager
import json
import sqlite3
from time import time
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_syslog_prepare as prepare
from netconsole.backend import v2_product_syslog_approval as approval
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from netconsole.storage import v2_host_operator_approval as grants
from netconsole.storage import v2_catalog_operator_receipt as controls
from test_v2_persistent_syslog_raw_run import RunDriver
from test_v2_persistent_collector_lease import _snapshot
import test_v2_persistent_syslog_raw_run as fake_native


@pytest.fixture
def scene(tmp_path, monkeypatch):
    data = tmp_path / "data"
    leaf = data / "8"
    leaf.mkdir(parents=True)
    _build_integer_site(leaf, 8, include_formal_syslog=True)
    with sqlite3.connect(leaf / "static.sqlite3") as db:
        db.execute("UPDATE syslog_settings SET bind_address='127.0.0.1',port=1514,tcp_enabled=1,udp_enabled=1 WHERE site_id=8")
    db.close()
    (leaf / prepare._GUARD).touch()
    op = tmp_path / "NetConsole-V2-Operator"
    profile = op / "catalog-control"
    evidence = profile / "syslog-evidence"
    evidence.mkdir(parents=True)
    (op / "catalog-selection.json").touch()
    (profile / "catalog-enrollment.json").touch()
    volume = "0000000000000007"
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    monkeypatch.setattr(fake_native, "_VOLUME", 7)
    ids = {op: b"o"*16, profile: b"c"*16, evidence: b"e"*16}
    data_driver = RunDriver(leaf / "raw")
    data_driver.ids.update({leaf: b"l"*16, leaf / prepare._GUARD: b"g"*16, leaf / "static.sqlite3": b"s"*16,
                            leaf / "history.sqlite3": b"h"*16})
    selection = ApprovedCatalogSelection(TrustedCatalogReceiptLocation(profile, volume, ids[profile].hex()), 8)
    receipt = ApprovedCatalogReceipt(data, volume, "1"*32, 8, 3, "2"*64, "3"*64)
    now = int(time())
    ticket = dict(kind=prepare.launch._KIND, schema=1, site_id="8", root_volume_id=volume,
                  root_file_id=receipt.root_file_id, ready_marker_sha256=receipt.ready_marker_sha256,
                  static_snapshot_sha256=receipt.static_snapshot_sha256, launch_id="4"*32,
                  issued_at_unix=now, expires_at_unix=now+900)
    (profile / prepare.launch._FILENAME).write_bytes(prepare.launch._canonical(ticket))

    @contextmanager
    def protected(path):
        assert path in {op, profile, evidence}
        if not path.exists():
            raise FileNotFoundError(path)
        driver = RunDriver(path)
        driver.ids = ids
        with ExitStack() as held:
            _, identity = driver.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                                  volume_id=volume, file_id=bytes(identity.file_id).hex())

    @contextmanager
    def data_pin(path):
        assert path == data
        yield SimpleNamespace(api=data_driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=volume, file_id=receipt.root_file_id)

    @contextmanager
    def catalog_pin(candidate):
        assert candidate.site_id == 8 and candidate.root == data
        ended = Event()
        try:
            yield _ReadOnlySite(leaf, 8, ended)
        finally:
            ended.set()

    def flush(handle, payload):
        assert handle.is_relative_to(profile) and handle.read_bytes() == b""
        handle.write_bytes(payload)

    monkeypatch.setattr(prepare, "_protected_profile", protected)
    monkeypatch.setattr(grants, "_protected_profile", protected)
    monkeypatch.setattr(prepare, "pin_persistent_windows_root", data_pin)
    monkeypatch.setattr(prepare, "open_pinned_catalog_scope", catalog_pin)
    monkeypatch.setattr(prepare, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
    monkeypatch.setattr(prepare, "_write_marker_handle", flush)
    return SimpleNamespace(data=data, leaf=leaf, op=op, profile=profile, evidence=evidence, selection=selection,
                           receipt=receipt, request=IntegerSyslogRawAdmission(8, 21, 31, 41),
                           revision=profile / prepare._REVISION_FILE, grant=profile / approval._FILENAME,
                           ticket=ticket)


def test_preview_and_confirm_exact_reader_compatible_grants(scene):
    f = scene
    before = _snapshot(f.data)
    ctl = _snapshot(f.op)
    text = prepare.preview_fixed_product_syslog_run(f.op, f.request)
    assert "127.0.0.1:1514; TCP=True; UDP=True" in text
    assert "run 21, session 31, Raw stream 41" in text
    assert _snapshot(f.op) == ctl
    seen = []
    result = prepare.confirm_fixed_product_syslog_run(f.op, f.request, review=seen.append, confirm=lambda: True)
    assert seen == [text] and result == f.ticket["launch_id"]
    record = approval._read_native_grant(f.selection, f.receipt, result, grants._read_product_syslog_revision(f.selection, f.receipt))
    assert record.raw.scope == f.request and record.proof.directory == f.evidence
    assert _snapshot(f.data) == before
    assert set(_snapshot(f.op)) - set(ctl) == {f.revision.relative_to(f.op), f.grant.relative_to(f.op)}
    with pytest.raises(FileExistsError):
        prepare.confirm_fixed_product_syslog_run(f.op, f.request, review=seen.append, confirm=lambda: True)


@pytest.mark.parametrize("fault", ["decline", "guard", "settings", "evidence", "consumed", "raw", "partial", "expired"])
def test_refusal_no_new_grant(scene, fault):
    f = scene
    if fault == "guard":
        (f.leaf / prepare._GUARD).unlink()
    elif fault == "settings":
        with sqlite3.connect(f.leaf / "static.sqlite3") as db:
            db.execute("DELETE FROM syslog_settings")
        db.close()
    elif fault == "evidence":
        f.evidence.rmdir()
    elif fault == "consumed":
        (f.profile / f"product-native-launch-{f.ticket['launch_id']}-consumed.proof").touch()
    elif fault == "raw":
        (f.leaf / "raw" / "syslog" / "run-21-session-31-stream-41").mkdir(parents=True)
    elif fault == "partial":
        f.grant.touch()
    elif fault == "expired":
        f.ticket.update(issued_at_unix=1, expires_at_unix=2)
        (f.profile / prepare.launch._FILENAME).write_bytes(prepare.launch._canonical(f.ticket))
    before = _snapshot(f.data)
    control = _snapshot(f.op)
    with pytest.raises((OSError, ValueError)):
        prepare.confirm_fixed_product_syslog_run(f.op, f.request, review=lambda _: None, confirm=lambda: False)
    assert _snapshot(f.data) == before and _snapshot(f.op) == control


def test_partial_revision_preserved(scene, monkeypatch):
    f = scene
    actual = prepare._publish
    def fail(control, path, record, forbidden):
        if path == f.grant:
            raise OSError("synthetic interrupted grant")
        return actual(control, path, record, forbidden)
    monkeypatch.setattr(prepare, "_publish", fail)
    with pytest.raises(OSError):
        prepare.confirm_fixed_product_syslog_run(f.op, f.request, review=lambda _: None, confirm=lambda: True)
    original = f.revision.read_bytes()
    monkeypatch.setattr(prepare, "_publish", actual)
    prepare.confirm_fixed_product_syslog_run(f.op, f.request, review=lambda _: None, confirm=lambda: True)
    assert f.revision.read_bytes() == original and json.loads(f.grant.read_bytes())["run_id"] == 21


def test_unused_scope_checks_unpublished_raw_and_projected_history(scene):
    f = scene
    old = f.leaf / "raw" / "syslog" / "run-22-session-31-stream-99"
    old.mkdir(parents=True)
    with pytest.raises(FileExistsError, match="identity already occupied"):
        prepare.preview_fixed_product_syslog_run(f.op, f.request)
    old.rmdir()
    with sqlite3.connect(f.leaf / "history.sqlite3") as db:
        db.execute("INSERT INTO syslog_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            31, 99, 1, 22, 1, "TCP", "127.0.0.1", 1514, 1, 1, "a"*64, "b"*64,
            "synthetic", "UNINTERPRETED", None, None, None, None, None, None, None, "UNMAPPED",
        ))
    db.close()
    with pytest.raises(ValueError, match="already contain History"):
        prepare.preview_fixed_product_syslog_run(f.op, f.request)
    assert not f.grant.exists() and not f.revision.exists()


def test_launch_consumed_during_review(scene):
    f = scene
    def confirm():
        (f.profile / f"product-native-launch-{f.ticket['launch_id']}-consumed.proof").touch()
        return True
    with pytest.raises(FileExistsError):
        prepare.confirm_fixed_product_syslog_run(f.op, f.request, review=lambda _: None, confirm=confirm)
    assert not f.grant.exists() and not f.revision.exists()


def test_evidence_profile_preparation_confirms_only_create_new_control(scene, monkeypatch):
    f = scene
    f.evidence.rmdir()
    before = _snapshot(f.data)
    seen = []
    def create(control, *, forbidden):
        assert control.file_id in forbidden and not f.evidence.exists()
        f.evidence.mkdir()
        return (control.volume_id, "e"*32)
    monkeypatch.setattr(prepare, "create_syslog_evidence_profile", create)
    with pytest.raises(PermissionError):
        prepare.prepare_fixed_syslog_evidence(f.op, review=seen.append, confirm=lambda: False)
    assert not f.evidence.exists()
    assert prepare.prepare_fixed_syslog_evidence(f.op, review=seen.append, confirm=lambda: True) == (
        f.receipt.root_volume_id, "e"*32,
    )
    assert _snapshot(f.data) == before and not f.revision.exists() and not f.grant.exists()
    with pytest.raises(FileExistsError):
        prepare.prepare_fixed_syslog_evidence(f.op, review=seen.append, confirm=lambda: True)
