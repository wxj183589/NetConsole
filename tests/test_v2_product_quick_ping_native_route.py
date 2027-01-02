"""Opt-in real finite fping + native CONTROL, with disposable synthetic TEST DATA only."""

from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_quick_ping_native as native
from netconsole.backend import electron_integer_quick_ping as desktop
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_host_approval as host
from netconsole.backend import v2_product_quick_ping_approval as grant_reader
from netconsole.backend import v2_product_quick_ping_completion as witness
from netconsole.backend import v2_product_quick_ping_completion_stage as stage
from netconsole.backend import v2_product_quick_ping_history_approve as issuer
from netconsole.core.v2_integer_identity import encode_id
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, read_fixed_catalog_selection
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
from test_v2_persistent_collector_lease import (
    _head_task, _snapshot, enrolled as enrolled, facts_trial as facts_trial, quick_ping as quick_ping,
)
from test_v2_product_quick_ping_native_control import _acl, _record, control_temp as control_temp

pytestmark = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("NETCONSOLE_TEST_WINDOWS_BUNDLED_FPING") != "1",
    reason="requires explicit Windows bundled fping loopback and disposable native CONTROL opt-in",
)


def _native_slots(profile, *names):
    slots = [profile / name for name in names]
    for slot in slots:
        slot.touch(exist_ok=False)
        _acl(slot)
    with pin_operator_private_windows_profile(profile) as pinned, ExitStack() as held:
        return tuple(bytes(pinned.api.open_checked(
            slot, held, directory=False, read_control=True, snapshot_reader=True,
        )[1].file_id).hex() for slot in slots)


def test_native_fping_product_run_and_independently_approved_history_reopen(
    facts_trial, control_temp, monkeypatch, record_property,
):
    facts, approved, tasks, _history, raw_paths, _synthetic_proof = facts_trial
    scope, admitted = approved.start.scope, approved.start.approved_admission
    enrollment, request = scope.reservation.enrollment, scope.approved_request
    assert approved.start.approved_address == "127.0.0.1"
    assert "test-data" in {part.casefold() for part in enrollment.root.parts}
    assert _head_task(tasks) == ("ADMITTED",)

    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    profile = operator / "catalog-control"
    profile.mkdir()
    _acl(profile)
    with pin_operator_private_windows_profile(profile) as pinned:
        volume_id, profile_id = pinned.volume_id, pinned.file_id
    _record(operator / "catalog-selection.json", kind="netconsole-v2-catalog-selection", schema=1,
            site_id=encode_id(enrollment.site_id), volume_id=volume_id, file_id=profile_id)
    selection = read_fixed_catalog_selection(operator)
    receipt = ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        enrollment.site_id, 3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    # Independent fixture authority for pre-admitted synthetic TEST DATA; no
    # real Catalog enrollment is written or admitted. Actual CONTROL readers,
    # native witness writer and separate History issuer remain unmodified.
    grant_path = profile / "product-quick-ping-approval.json"
    _record(grant_path, kind="netconsole-v2-product-quick-ping-approval", schema=1,
            site_id=str(admitted.site_id), root_volume_id=receipt.root_volume_id,
            root_file_id=receipt.root_file_id, ready_marker_sha256=receipt.ready_marker_sha256,
            static_file_id=(b"s" * 16).hex(), guard_file_id=scope.reservation.guard_file_id,
            tasks_file_id=scope.tasks_file_id, history_file_id=approved.history_file_id,
            raw_directory_id=approved.slots[0].directory_id, approved_address="127.0.0.1", role=request.role,
            task_id=encode_id(admitted.task_id), session_id=encode_id(admitted.session_id),
            slots=[[slot.raw_file_id, slot.receipt_file_id] for slot in approved.slots],
            **{field: encode_id(getattr(request, field)) for field in grant_reader._REQUEST_FIELDS})
    _acl(grant_path)

    def fixture_receipt(location, *, expected_site_id, expected_site_schema):
        assert location == selection.location and expected_site_id == enrollment.site_id and expected_site_schema == 3
        return receipt

    monkeypatch.setattr(stage, "read_approved_catalog_receipt", fixture_receipt)
    monkeypatch.setattr(issuer, "read_approved_catalog_receipt", fixture_receipt)
    # The contained fixture supplies the emulated DATA pin and Catalog lease
    # only; neither the concrete process adapter nor formal run is replaced.
    @contextmanager
    def scoped(candidate):
        assert candidate == enrollment
        yield SimpleNamespace(site_id=enrollment.site_id, active=lambda: True)

    @contextmanager
    def scoped_live(candidate):
        assert candidate.catalog == enrollment and candidate.approved_static_file_id == (b"s" * 16).hex()
        with scoped(candidate.catalog) as pinned:
            yield pinned

    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", scoped)
    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", scoped_live)
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: native.RuntimeMode.DESKTOP)

    children = []
    bundled = Path(__file__).resolve().parents[1] / "resources/tools/windows-x64/fping/fping.exe"
    tool_digests = {name: sha256((bundled.parent / name).read_bytes()).hexdigest() for name in native._PINNED_FILES}
    assert tool_digests == native._PINNED_FILES

    class ProcessBoundary:
        def __getattr__(self, name):
            return getattr(subprocess, name)

        @staticmethod
        def Popen(command, **kwargs):
            assert not children, "one-shot native launch must not repeat"
            assert command == [str(bundled), "-J", "-b", "64", "-c", "3", "-p", "100", "-t", "100", "127.0.0.1"]
            assert kwargs["cwd"] == bundled.parent and not kwargs.get("shell", False)
            child = subprocess.Popen(command, **kwargs)
            children.append(child)
            return child

    monkeypatch.setattr(native, "subprocess", ProcessBoundary())
    initial_budget = native.default_process_budget().snapshot().active
    prior = approved.launch_id
    intent_id, witness_id, read_id = _native_slots(
        profile, witness._INTENT_FILENAME, witness._WITNESS_FILENAME, issuer._HISTORY_FILENAME,
    )
    stage.stage_product_quick_ping_completion(
        operator, launch_id=prior, intent_file_id=intent_id, witness_file_id=witness_id,
        confirm=lambda exact: exact == approved,
    )
    protected_witness = profile / witness._WITNESS_FILENAME
    assert protected_witness.read_bytes() == b""
    token = "q" * 32
    headers = {"x-netconsole-session": token}
    route = "/api/v2/integer/quick-ping"
    initial, live = host.ProductCollectorApprovalProvider().bind(selection, receipt, prior)
    assert initial.quick_ping_history.approval == approved and initial.quick_ping_prior_history is None
    params = dict(site_id=str(admitted.site_id), launch_id=prior)
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=token, launch_id=prior, live_static_enrollment=live,
        quick_ping_application_factory=initial.quick_ping_application_factory, quick_ping_history=initial.quick_ping_history,
    ) as app, TestClient(app) as client:
        task_route = "/api/v2/integer/unattended/tasks"
        assert client.get(task_route, headers=headers, params=params).json()["quick_ping_task"]["task"]["persisted_state"] == "ADMITTED"
        target = client.get(f"{route}/target", headers=headers, params=params)
        assert target.status_code == 200, target.text
        assert target.json() == {
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": encode_id(admitted.site_id), "launch_id": prior,
            "device_id": encode_id(request.device_id), "address_id": encode_id(request.address_id),
            "role": request.role, "address": "127.0.0.1",
            "configuration": native.quick_ping_configuration(),
        }
        started = client.post(f"{route}/start", headers=headers, params=params)
        assert started.status_code == 200, started.text
        assert started.json() == {
            "model": "netconsole-v2-integer", "schema_version": 1, "site_id": encode_id(admitted.site_id), "launch_id": prior,
            "status": "completed", "facts": 3, "task_id": encode_id(admitted.task_id),
            "session_id": encode_id(admitted.session_id), "completion_witness": "PERSISTED",
        }
        task = client.get(task_route, headers=headers, params=params).json()["quick_ping_task"]["task"]
        assert task["persisted_state"] == "COMPLETED" and task["verified_facts"] == 3
        correlation = {key: started.json()[key] for key in ("launch_id", "task_id", "session_id")}
        completion = app.state.quick_ping_completion
        assert (completion.admitted, completion.launch_id) == (admitted, correlation["launch_id"])
        current = client.get(f"{route}/history", headers=headers, params=params | {
            "task_id": str(correlation["task_id"]), "session_id": str(correlation["session_id"]),
        })
        assert current.status_code == 200, current.text
        assert client.post(f"{route}/start", headers=headers, params=params).status_code == 409
        app.state.request_quick_ping_shutdown()
        assert client.post(f"{route}/start", headers=headers, params=params).status_code == 503
    [child] = children
    assert child.poll() == 0 and child.stdout.closed
    assert native.default_process_budget().snapshot().active == initial_budget
    assert _head_task(tasks) == ("COMPLETED",)
    published = facts.read_published_quick_ping_facts(approved)
    assert [probe.probe_sequence for probe in published] == [0, 1, 2]
    assert all(probe.outcome == "REPLY" and probe.rtt_ms is not None for probe in published)
    receipt_digests = []
    for raw, index in zip(raw_paths[1::2], raw_paths[2::2], strict=True):
        payload, metadata = raw.read_bytes(), index.read_bytes()
        if not payload:
            assert not metadata
            continue
        evidence = json.loads(metadata)
        assert evidence["address"] == "127.0.0.1" and evidence["raw_sha256"] == sha256(payload).hexdigest()
        assert evidence["admitted"]["task_id"] == correlation["task_id"]
        assert evidence["admitted"]["session_id"] == correlation["session_id"]
        receipt_digests.append(sha256(metadata).hexdigest())
    assert len(receipt_digests) >= 4
    assert {probe.receipt_sha256 for probe in published} <= set(receipt_digests)
    saved = json.loads(protected_witness.read_bytes())
    assert saved["prior_launch_id"] == correlation["launch_id"]
    assert (saved["task_id"], saved["session_id"], saved["expected_facts_sha256"]) == (
        correlation["task_id"], correlation["session_id"], completion.facts_sha256,
    )

    # Independent, fixture-scoped History intent is required for a new launch.
    # Remove only the synthetic dispatch grant so reopening cannot run again.
    grant_path.unlink()
    before = _snapshot(enrollment.root)
    restarted, restarted_token = "c" * 32, "r" * 32
    restarted_headers = {"x-netconsole-session": restarted_token}
    cold_params = dict(site_id=params["site_id"], launch_id=restarted, prior_launch_id=correlation["launch_id"],
                       task_id=str(correlation["task_id"]), session_id=str(correlation["session_id"]))
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=restarted_token, launch_id=restarted,
    ) as app, TestClient(app) as client:
        assert client.get(f"{route}/history", headers=restarted_headers, params=cold_params).status_code == 403
    clock = 1234567
    monkeypatch.setattr(issuer, "time", lambda: clock)
    read_intent = profile / issuer._INTENT
    _record(read_intent, **(saved | {"kind": issuer._INTENT_KIND, "destination_file_id": read_id,
                                   "issued_at_unix": clock - 1, "expires_at_unix": clock + 100}))
    _acl(read_intent)
    read_approval = issuer.approve_fixed_product_quick_ping_history(
        operator, confirm=lambda exact: (exact.admitted, exact.prior_launch_id, exact.expected_facts_sha256) == (
            admitted, correlation["launch_id"], completion.facts_sha256,
        ),
    )
    assert read_approval.prior_launch_id == prior
    monkeypatch.setattr(facts, "_cold_verified_slot", lambda *_a: pytest.fail("cold History accessed Raw"))
    read_host, no_live = host.ProductCollectorApprovalProvider().bind(selection, receipt, restarted)
    assert no_live is None and read_host.quick_ping_application_factory is None
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=restarted_token, launch_id=restarted,
        quick_ping_prior_history=read_host.quick_ping_prior_history,
    ) as app, TestClient(app) as client:
        assert client.get(f"{route}/history", headers=headers, params=cold_params).status_code == 401
        cold = client.get(f"{route}/history", headers=restarted_headers, params=cold_params)
        assert cold.status_code == 200, cold.text
        assert cold.json()["facts"] == current.json()["facts"]
        target = {"device_id": encode_id(request.device_id), "address_id": encode_id(request.address_id), "role": request.role}
        assert current.json()["target"] == {**target, "approved_address": "127.0.0.1"}
        assert cold.json()["target"] == {**target, "approved_address": None}
        assert cold.json()["prior_launch_id"] == correlation["launch_id"] and cold.json()["launch_id"] == restarted
        assert client.post(f"{route}/start", headers=restarted_headers, params={
            "site_id": params["site_id"], "launch_id": restarted,
        }).status_code == 403
    assert _snapshot(enrollment.root) == before and children == [child]
    record_property("native_quick_ping_correlation", json.dumps({
        **correlation, "new_launch_id": restarted, "facts_sha256": completion.facts_sha256,
        "raw_receipt_sha256": receipt_digests, "tool_sha256": tool_digests, "facts": 3,
        "process_exit": child.returncode, "cold_facts_equal": True,
        "scope": "native CONTROL and bundled loopback process; synthetic TEST DATA, not deployed package",
    }, sort_keys=True))
