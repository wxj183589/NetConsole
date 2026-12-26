"""Actual completed synthetic Facts and independent CONTROL staging, never real targets."""

from contextlib import ExitStack, contextmanager
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_quick_ping_completion as completion_owner
from netconsole.backend import v2_product_quick_ping_history_approve as issuer
from netconsole.backend import v2_product_quick_ping_approval as product
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_closed_collection_task, read_collection_history, validate_collection_history_tasks_binding,
)
from netconsole.storage import v2_catalog_operator_receipt as controls, v2_host_operator_approval as grants
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
from test_v2_persistent_collector_lease import (
    _completed_history_approval, _snapshot,
    enrolled as enrolled, facts_trial as facts_trial, quick_ping as quick_ping,
)
from test_v2_persistent_syslog_raw_run import RunDriver
from test_v2_product_quick_ping_native_control import _acl, _record, control_temp as control_temp, windows_control
import test_v2_persistent_syslog_raw_run as fake_native


def _fixture(facts_trial, operator, monkeypatch, *, native=False):
    facts, execution, _tasks, _history, _paths, proof = facts_trial
    complete = facts.publish_verified_quick_ping_completion(
        execution, proof(losses=(1,)), current_launch_id=execution.launch_id,
    )
    expected = _completed_history_approval(facts, execution, complete)
    enrollment, req, admitted = expected.reservation.enrollment, expected.request, expected.admitted
    receipt = ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        enrollment.site_id, 3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    operator.mkdir()
    profile = operator / "catalog-control"
    profile.mkdir()
    (operator / "catalog-selection.json").touch()
    (profile / "catalog-enrollment.json").touch()
    witness = profile / issuer._WITNESS
    witness.touch()

    if native:
        _acl(operator)
        _acl(profile)
        for path in (operator / "catalog-selection.json", profile / "catalog-enrollment.json", witness):
            _acl(path)
        with pin_operator_private_windows_profile(profile) as control, ExitStack() as held:
            location = TrustedCatalogReceiptLocation(profile, control.volume_id, control.file_id)
            wid = bytes(control.api.open_checked(witness, held, directory=False, read_control=True,
                                                 snapshot_reader=True)[1].file_id).hex()
        _record(operator / "catalog-selection.json", kind="netconsole-v2-catalog-selection", schema=1,
                site_id=encode_id(enrollment.site_id), volume_id=location.volume_id, file_id=location.file_id)
    else:
        monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
        volume = enrollment.approved_root_volume_id
        monkeypatch.setattr(fake_native, "_VOLUME", int(volume, 16))
        ids = {operator: b"o"*16, profile: b"c"*16, witness: b"w"*16}
        location = TrustedCatalogReceiptLocation(profile, volume, ids[profile].hex())
        wid = ids[witness].hex()

        class Driver(RunDriver):
            def rewind(self, _handle):
                pass
            def read_snapshot(self, handle, size):
                assert handle in self.handles
                return handle.read_bytes()[:size]

        @contextmanager
        def protected(path):
            assert path in {operator, profile}
            driver = Driver(path)
            driver.ids = ids
            with ExitStack() as held:
                _, identity = driver.open_checked(path, held, directory=True, read_control=True)
                yield SimpleNamespace(api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                                      volume_id=volume, file_id=bytes(identity.file_id).hex())

        def flush(handle, payload):
            assert handle.is_relative_to(profile) and handle.read_bytes() == b""
            handle.write_bytes(payload)
        monkeypatch.setattr(issuer, "_protected_profile", protected)
        monkeypatch.setattr(grants, "_protected_profile", protected)
        monkeypatch.setattr(issuer, "_write_marker_handle", flush)
        monkeypatch.setattr(completion_owner, "_write_marker_handle", flush)

    selection = ApprovedCatalogSelection(location, enrollment.site_id)
    monkeypatch.setattr(issuer, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(issuer, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
    _record(
        profile / completion_owner._INTENT_FILENAME,
        kind=completion_owner._INTENT_KIND, schema=1, site_id=str(enrollment.site_id),
        root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
        ready_marker_sha256=receipt.ready_marker_sha256, static_snapshot_sha256=receipt.static_snapshot_sha256,
        guard_file_id=expected.reservation.guard_file_id, static_file_id=expected.static_file_id,
        tasks_file_id=expected.tasks_file_id, history_file_id=expected.history_file_id,
        admission_id=req.admission_id, source_id=req.source_id, generation_id=req.generation_id,
        device_id=req.device_id, address_id=req.address_id, role=req.role, task_id=admitted.task_id,
        session_id=admitted.session_id, prior_launch_id=complete.launch_id, destination_file_id=wid,
    )
    assert completion_owner.persist_product_quick_ping_completion(
        selection, receipt, execution, complete, static_file_id=expected.static_file_id,
    )
    return SimpleNamespace(op=operator, witness=witness, intent=profile / issuer._INTENT,
                           grant=profile / issuer._HISTORY_FILENAME, data=enrollment.root, approval=expected,
                           selection=selection, receipt=receipt)


@pytest.fixture
def scene(facts_trial, tmp_path, monkeypatch):
    return _fixture(facts_trial, tmp_path / "NetConsole-V2-Operator", monkeypatch)


def _exercise(f):
    before = _snapshot(f.data)
    history_path = f.data / str(f.approval.admitted.site_id) / "history.sqlite3"
    with sqlite3.connect(history_path) as history:
        assert history.execute(
            "SELECT operation,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator"
            " FROM collection_history_index WHERE task_id=?", (f.approval.admitted.task_id,),
        ).fetchone() == ("QUICK_PING", "OBSERVED", 3, None, None, None, None)
    site = _ReadOnlySite(f.data / str(f.approval.admitted.site_id), f.approval.admitted.site_id, Event())
    items = read_collection_history(
        site, operation="QUICK_PING", device_id=f.approval.request.device_id,
        address_id=f.approval.request.address_id, limit=10,
    )
    assert len(items) == 1 and items[0].fact_count == 3 and items[0].raw_locator is None
    validate_collection_history_tasks_binding(site, items)
    assert read_closed_collection_task(site, f.approval.admitted.task_id).state == "COMPLETED"
    control = _snapshot(f.op)
    text = issuer.preview_fixed_product_quick_ping_history(f.op)
    req = f.approval.request
    assert f"source {req.source_id}/{req.generation_id}" in text
    assert f"address ID {req.address_id} {req.role}" in text and "3 probes" in text
    assert _snapshot(f.op) == control
    with pytest.raises(PermissionError):
        issuer.stage_fixed_product_quick_ping_history(f.op, review=lambda _: None, confirm=lambda: False)
    assert _snapshot(f.op) == control
    reviewed = []
    assert issuer.stage_fixed_product_quick_ping_history(f.op, review=reviewed.append, confirm=lambda: True) == f.approval
    assert reviewed == [text] and f.grant.read_bytes() == b""
    assert _snapshot(f.data) == before
    intent = json.loads(f.intent.read_bytes())
    assert issuer._decode_completed_quick_ping_approval(f.receipt, intent) == f.approval
    assert intent["expires_at_unix"] - intent["issued_at_unix"] == 900
    assert issuer.approve_fixed_product_quick_ping_history(f.op, confirm=lambda exact: exact == f.approval) == f.approval
    value = json.loads(f.grant.read_bytes())
    assert value["kind"] == product._HISTORY_KIND
    assert issuer._decode_completed_quick_ping_approval(f.receipt, value) == f.approval
    assert _snapshot(f.data) == before
    with pytest.raises(FileExistsError):
        issuer.stage_fixed_product_quick_ping_history(f.op, review=lambda _: None, confirm=lambda: True)


def test_actual_facts_first_party_history_staging(scene):
    _exercise(scene)


@pytest.mark.parametrize("fault", ["missing", "role", "digest", "grant", "intent"])
def test_refuses_wrong_completion_or_already_occupied_scope(scene, fault):
    f = scene
    if fault == "missing":
        f.witness.unlink()
    elif fault in ("role", "digest"):
        record = json.loads(f.witness.read_bytes())
        if fault == "role":
            record["role"] = "PRIMARY"
        else:
            record["expected_facts_sha256"] = "1"*64
        _record(f.witness, **record)
    elif fault == "grant":
        f.grant.touch()
    else:
        f.intent.touch()
    before = _snapshot(f.op)
    data = _snapshot(f.data)
    with pytest.raises((OSError, ValueError)):
        issuer.stage_fixed_product_quick_ping_history(f.op, review=lambda _: pytest.fail("invalid witness reviewed"),
                                                     confirm=lambda: True)
    assert _snapshot(f.op) == before and _snapshot(f.data) == data


@windows_control
def test_native_history_staging_actual_protected_control(facts_trial, control_temp, monkeypatch):
    _exercise(_fixture(facts_trial, control_temp / "NetConsole-V2-Operator", monkeypatch, native=True))
