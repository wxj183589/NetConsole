"""Actual prepared Task/Raw scope, independent launch, only CONTROL preallocation."""

from contextlib import ExitStack, contextmanager
import json
from time import time
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_quick_ping_completion_stage as stage
from netconsole.backend import v2_product_quick_ping_completion as owner
from netconsole.backend import v2_product_quick_ping_approval as product
from netconsole.core.v2_integer_identity import encode_id
from netconsole.storage import v2_catalog_operator_receipt as controls, v2_host_operator_approval as grants
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
from test_v2_persistent_collector_lease import (
    _head_task, _snapshot, enrolled as enrolled, facts_trial as facts_trial, quick_ping as quick_ping,
)
from test_v2_persistent_syslog_raw_run import RunDriver
from test_v2_product_quick_ping_native_control import _acl, _record, control_temp as control_temp, windows_control
import test_v2_persistent_syslog_raw_run as fake_native


def _fixture(facts_trial, operator, monkeypatch, *, native=False):
    facts, approved, tasks, _history, paths, proof = facts_trial
    scope, admitted = approved.start.scope, approved.start.approved_admission
    enrollment, request = scope.reservation.enrollment, scope.approved_request
    receipt = ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        enrollment.site_id, 3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    assert _head_task(tasks) == ("ADMITTED",)
    operator.mkdir()
    profile = operator / "catalog-control"
    profile.mkdir()
    selection_path = operator / "catalog-selection.json"
    receipt_path = profile / "catalog-enrollment.json"
    selection_path.touch()
    receipt_path.touch()
    if native:
        _acl(operator)
        _acl(profile)
        for path in (selection_path, receipt_path):
            _acl(path)
        with pin_operator_private_windows_profile(profile) as control:
            location = TrustedCatalogReceiptLocation(profile, control.volume_id, control.file_id)
        _record(selection_path, kind="netconsole-v2-catalog-selection", schema=1,
                site_id=encode_id(enrollment.site_id), volume_id=location.volume_id, file_id=location.file_id)
    else:
        monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
        volume = enrollment.approved_root_volume_id
        monkeypatch.setattr(fake_native, "_VOLUME", int(volume, 16))
        ids = {operator: b"o"*16, profile: b"c"*16}
        location = TrustedCatalogReceiptLocation(profile, volume, ids[profile].hex())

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
        monkeypatch.setattr(stage, "_protected_profile", protected)
        monkeypatch.setattr(grants, "_protected_profile", protected)
        monkeypatch.setattr(stage, "_write_marker_handle", flush)
        monkeypatch.setattr(owner, "_write_marker_handle", flush)

    selection = ApprovedCatalogSelection(location, enrollment.site_id)
    if not native:
        monkeypatch.setattr(stage, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(stage, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
    launch_file = profile / stage.launch._FILENAME
    dispatch_file = profile / stage._GRANT
    now = int(time())
    _record(launch_file, kind=stage.launch._KIND, schema=1, site_id=str(enrollment.site_id),
            root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
            ready_marker_sha256=receipt.ready_marker_sha256, static_snapshot_sha256=receipt.static_snapshot_sha256,
            launch_id=approved.launch_id, issued_at_unix=now, expires_at_unix=now+900)
    _record(dispatch_file, kind="netconsole-v2-product-quick-ping-approval", schema=1,
            site_id=str(admitted.site_id), root_volume_id=receipt.root_volume_id,
            root_file_id=receipt.root_file_id, ready_marker_sha256=receipt.ready_marker_sha256,
            static_file_id=(b"s"*16).hex(), guard_file_id=scope.reservation.guard_file_id,
            tasks_file_id=scope.tasks_file_id, history_file_id=approved.history_file_id,
            raw_directory_id=approved.slots[0].directory_id, approved_address=approved.start.approved_address,
            role=request.role, task_id=encode_id(admitted.task_id), session_id=encode_id(admitted.session_id),
            slots=[[slot.raw_file_id, slot.receipt_file_id] for slot in approved.slots],
            **{field: encode_id(getattr(request, field)) for field in product._REQUEST_FIELDS})
    return SimpleNamespace(operator=operator, profile=profile, receipt=receipt, selection=selection, approved=approved,
                           facts=facts, tasks=tasks, data=enrollment.root, raw=paths, proof=proof,
                           launch_file=launch_file, dispatch_file=dispatch_file, intent=profile / owner._INTENT_FILENAME,
                           witness=profile / owner._WITNESS_FILENAME)


@pytest.fixture
def scene(facts_trial, tmp_path, monkeypatch):
    return _fixture(facts_trial, tmp_path / "NetConsole-V2-Operator", monkeypatch)


def _exercise(f):
    before = _snapshot(f.data)
    ctl = _snapshot(f.operator)
    text = stage.preview_fixed_product_quick_ping_completion(f.operator)
    assert "BACKUP 127.0.0.1" in text and "5 empty Raw pairs" in text
    assert _snapshot(f.operator) == ctl
    with pytest.raises(PermissionError):
        stage.stage_fixed_product_quick_ping_completion(f.operator, review=lambda _: None, confirm=lambda: False)
    assert _snapshot(f.operator) == ctl
    reviewed = []
    assert stage.stage_fixed_product_quick_ping_completion(f.operator, review=reviewed.append,
                                                           confirm=lambda: True) == f.approved
    assert reviewed == [text] and f.witness.read_bytes() == b""
    assert _snapshot(f.data) == before and _head_task(f.tasks) == ("ADMITTED",)
    intent = json.loads(f.intent.read_bytes())
    assert intent["prior_launch_id"] == f.approved.launch_id and set(intent) == owner._INTENT_FIELDS
    with pytest.raises(FileExistsError):
        stage.stage_fixed_product_quick_ping_completion(f.operator, review=lambda _: None, confirm=lambda: True)
    # A later independently executed synthetic capture is the ONLY witness
    # producer. Staging never produces a completion or digest.
    complete = f.facts.publish_verified_quick_ping_completion(
        f.approved, f.proof(losses=(1,)), current_launch_id=f.approved.launch_id,
    )
    assert owner.persist_product_quick_ping_completion(
        f.selection, f.receipt, f.approved, complete, static_file_id=(b"s"*16).hex(),
    )
    assert json.loads(f.witness.read_bytes())["expected_facts_sha256"] == complete.facts_sha256
    assert _head_task(f.tasks) == ("COMPLETED",)


def test_first_party_completion_preallocation_then_actual_witness(scene):
    _exercise(scene)


@pytest.mark.parametrize("fault", ["expired", "consumed", "occupied-raw", "wrong-raw-id", "intent", "witness", "claimed"])
def test_denies_nonpending_or_occupied_without_control_writes(scene, fault):
    f = scene
    if fault == "expired":
        record = json.loads(f.launch_file.read_bytes())
        _record(f.launch_file, **(record | {"issued_at_unix": 1, "expires_at_unix": 2}))
    elif fault == "consumed":
        (f.profile / f"product-native-launch-{f.approved.launch_id}-consumed.proof").touch()
    elif fault == "occupied-raw":
        f.raw[1].write_bytes(b"retain")
    elif fault == "wrong-raw-id":
        record = json.loads(f.dispatch_file.read_bytes())
        record["slots"][0][0] = "b"*32
        _record(f.dispatch_file, **record)
    elif fault == "intent":
        f.intent.touch()
    elif fault == "witness":
        f.witness.touch()
    else:
        f.proof()  # actual independent synthetic DISPATCH_CLAIMED
    before = _snapshot(f.operator)
    data = _snapshot(f.data)
    with pytest.raises((OSError, ValueError)):
        stage.stage_fixed_product_quick_ping_completion(f.operator,
                                                       review=lambda _: pytest.fail("invalid pending scope reviewed"),
                                                       confirm=lambda: True)
    assert _snapshot(f.operator) == before and _snapshot(f.data) == data


@windows_control
def test_native_completion_preallocation_actual_control(facts_trial, control_temp, monkeypatch):
    _exercise(_fixture(facts_trial, control_temp / "NetConsole-V2-Operator", monkeypatch, native=True))
