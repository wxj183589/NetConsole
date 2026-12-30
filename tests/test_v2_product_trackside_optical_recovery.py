"""Validate retired Trackside native Tasks through regular parent routes."""

from contextlib import closing, contextmanager
from hashlib import sha256
from sqlite3 import connect
from threading import Event
from time import time_ns
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_frozen_static_scope import capture_frozen_static_scope
from netconsole.application.rail_transit.v2_persistent_switch_port_capture import _receipt
from netconsole.application.rail_transit.v2_persistent_switch_ports import (
    IntegerSwitchPortCapture, _capture_commands, _raw_envelope,
)
from netconsole.backend.v2_catalog_switch_parent_child_adapter import CatalogSwitchParentChildAdapter
from netconsole.backend.v2_product_runtime_ac_resource_recovery import recover_prior_ac_resource_tasks
from netconsole.backend.v2_product_trackside_optical_parent import TracksideOpticalChildKind
from netconsole.repositories.v2_parent_child_journal import (
    ParentChildIdentity, admit_parent_child_attempt, create_parent_journal, read_parent_children, read_parent_journal,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, read_collection_history_task, read_collection_raw_evidence,
    read_collection_task, transition_collection_task,
)
from test_v2_product_fit_ap_optical_managed_restart import _FixtureHandles
from test_v2_product_trackside_optical_parent_route import _client
from test_v2_product_trackside_optical_parent_route import route_runtime as route_runtime


@pytest.mark.parametrize(
    "state, raw_case, recovery, final",
    [
        ("ADMITTED", "empty", "retired", "CANCELLED"),
        ("DISPATCH_CLAIMED", "empty", "retired", "CANCELLED"),
        ("RUNNING", "empty", "retired", "FAILED"),
        ("RUNNING", "complete", "retired", "RAW_ONLY"),
        ("RUNNING", "torn", "retired", "RUNNING"),
        ("RUNNING", "different-address", "retired", "RUNNING"),
        ("RUNNING", "invalid-envelope", "retired", "RUNNING"),
        ("RUNNING", "complete", "foreign", "RUNNING"),
        ("DRAIN_UNCONFIRMED", "complete", "retired", "FAILED"),
        ("DRAIN_UNCONFIRMED", "complete", "missing", "DRAIN_UNCONFIRMED"),
    ],
)
def test_parent_startup_settles_only_exact_retired_tasks(route_runtime, monkeypatch, state, raw_case, recovery, final):  # noqa: F811
    site, initial_runtime = route_runtime
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    old_scope = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    headers = {"Idempotency-Key": "c" * 32}
    selection = {"role": "PRIMARY"}
    first = _client(site, initial_runtime, monkeypatch)
    started = first.post(base + "/start", params=old_scope, headers=headers, json=selection)
    assert started.status_code == 202, started.text
    parent_id = int(started.json()["parent_task_id"])
    child = next(row for row in read_parent_children(view, parent_id) if row.identity.child_kind == "SWITCH_PORT_INVENTORY")
    owner = admit_parent_child_attempt(
        view, parent_id, child.child_ref, expected_revision=0, source_id=1, generation_id=1,
    ).admission
    peer = admit_collection_task(
        view, operation=owner.operation, session_id=None, source_id=2, generation_id=2,
        device_id=owner.device_id, address_id=owner.address_id, role=owner.role,
    )
    if state != "ADMITTED":
        transition_collection_task(view, owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
    if state in {"RUNNING", "DRAIN_UNCONFIRMED"}:
        transition_collection_task(view, owner, expected="DISPATCH_CLAIMED", state="RUNNING")
    pin = _FixtureHandles()
    root = SimpleNamespace(api=pin, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                           volume_id=f"{11:016x}", file_id=pin.identity(site.directory.parent).hex())
    pins = SimpleNamespace(
        reservation=SimpleNamespace(guard_file_id=pin.identity(site.directory / "guard").hex()),
        raw_layer_id=pin.identity(site.directory / "raw").hex(),
        **{f"{name}_file_id": pin.identity(site.directory / f"{name}.sqlite3").hex()
           for name in ("static", "dynamic", "tasks", "history")},
    )
    locator = f"switch_port_inventory/session-{owner.session_id}/1.raw"
    raw = site.directory / "raw" / locator
    receipt = raw.with_suffix(".receipt")
    captured = time_ns()
    target = IntegerSwitchPortCapture(site.site_id, owner.source_id, owner.generation_id,
                                      owner.device_id, owner.address_id,
                                      "192.0.2.35" if raw_case == "different-address" else "192.0.2.33")
    outputs = {_capture_commands(target)[0]: "synthetic retained command output"}
    payload = _raw_envelope(target, captured, outputs) if raw_case != "empty" else b""
    if raw_case == "invalid-envelope":
        payload = b'{"commands":[]}'
    encoded = _receipt(target, owner.session_id, payload, captured) if raw_case not in {"empty", "torn"} else b""
    raw.parent.mkdir(parents=True)
    raw.write_bytes(payload)
    receipt.write_bytes(encoded)
    if state == "DRAIN_UNCONFIRMED":
        finish_collection_task(
            view, owner, outcome=state, error_code="HOST_CLOSE_UNCONFIRMED", observed_at_ns=captured,
            raw_receipt_sha256=sha256(encoded).hexdigest(), raw_file_id=pin.identity(raw).hex(),
            receipt_file_id=pin.identity(receipt).hex(), raw_locator=locator,
        )

    @contextmanager
    def held_site(*, exclusive=False):
        yield view, root, None

    @contextmanager
    def held_source(held):
        assert held is view
        yield SimpleNamespace(source_id=1, generation_id=2 if recovery == "foreign" else 1)

    runtime = SimpleNamespace(
        launch_id="b" * 32, recovered_writer_launch_id=None if recovery == "missing" else "a" * 32,
        hold_site=held_site, hold_local_source=held_source, pins=pins,
    )
    owner_adapter = CatalogSwitchParentChildAdapter(SimpleNamespace(_owner=lambda _: SimpleNamespace(_admission=runtime)))
    adapters = {TracksideOpticalChildKind.SWITCH_PORT_INVENTORY: owner_adapter}
    new_scope = old_scope | {"requested_launch_id": runtime.launch_id}
    status_scope = new_scope | {"parent_task_id": str(parent_id)}
    with _client(site, runtime, monkeypatch, adapters=adapters, launch_id=runtime.launch_id) as recovered:
        replay = recovered.post(base + "/start", params=new_scope, headers=headers, json=selection)
        assert replay.status_code == 202 and int(replay.json()["parent_task_id"]) == parent_id, replay.text
        detail = recovered.get(base + "/status", params=status_scope)
        assert detail.status_code == 200, detail.text
        saved, = [item for item in detail.json()["items"] if item["kind"] == "SWITCH_PORT_INVENTORY"]
        undispatched, = [item for item in detail.json()["items"] if item["kind"] == "SWITCH_LLDP"]
        if recovery != "missing":
            assert (undispatched["state"], undispatched["task_id"], undispatched["session_id"]) == ("cancelled", None, None)
        expected_child_state = "running" if final == "RUNNING" else final.lower()
        assert (saved["task_id"], saved["session_id"], saved["state"], saved["fact_count"]) == (
            owner.task_id, owner.session_id, expected_child_state, None,
        )
        assert read_collection_task(view, owner.task_id).state == final
        assert read_collection_task(view, peer.task_id).state == "ADMITTED"
        assert (raw.read_bytes(), receipt.read_bytes()) == (payload, encoded)
        if final in {"CANCELLED", "FAILED", "RAW_ONLY"}:
            before = read_parent_journal(view, parent_id)
            archived, = recovered.get(base + "/archive", params=new_scope).json()["items"]
            assert int(archived["parent_task_id"]) == parent_id
            assert read_parent_journal(view, parent_id) == before
            assert recovered.get(base + "/current", params=new_scope).json()["status"] == "idle"
            next_run = recovered.post(
                base + "/start", params=new_scope, headers={"Idempotency-Key": "d" * 32}, json=selection,
            )
            assert next_run.status_code == 202 and int(next_run.json()["parent_task_id"]) != parent_id, next_run.text
        history = read_collection_history_task(view, owner.task_id)
        if raw_case == "complete" and final in {"FAILED", "DRAIN_UNCONFIRMED", "RAW_ONLY"}:
            assert read_collection_raw_evidence(view, owner.task_id) == (history, payload, encoded)
            assert (history.observed_at_ns, history.raw_receipt_sha256) == (captured, sha256(encoded).hexdigest())


def test_damaged_prior_parent_does_not_skip_recovery_of_later_parent(route_runtime, monkeypatch):
    site, initial_runtime = route_runtime
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    selection = {"role": "PRIMARY"}
    old_scope = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    first_headers = {"Idempotency-Key": "c" * 32}
    second_headers = {"Idempotency-Key": "d" * 32}
    with closing(_client(site, initial_runtime, monkeypatch)) as first:
        earlier = first.post(base + "/start", params=old_scope, headers=first_headers, json=selection)
        later = first.post(base + "/start", params=old_scope, headers=second_headers, json=selection)
    assert earlier.status_code == later.status_code == 202
    bad_parent, good_parent = (int(result.json()["parent_task_id"]) for result in (earlier, later))
    assert bad_parent < good_parent
    bad_child = next(child for child in read_parent_children(view, bad_parent) if child.identity.child_kind == "SWITCH_LLDP")
    good_child = next(child for child in read_parent_children(view, good_parent) if child.identity.child_kind == "SWITCH_PORT_INVENTORY")
    bad_owner, good_owner = (
        admit_parent_child_attempt(view, parent, child.child_ref, expected_revision=0, source_id=1, generation_id=1).admission
        for parent, child in ((bad_parent, bad_child), (good_parent, good_child))
    )
    with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
        assert db.execute(
            "UPDATE parent_child_attempts SET owner_session_id=? WHERE owner_task_id=?",
            (bad_owner.session_id + 1000, bad_owner.task_id),
        ).rowcount == 1
    before = read_collection_task(view, bad_owner.task_id), read_parent_journal(view, bad_parent)
    transition_collection_task(view, good_owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, good_owner, expected="DISPATCH_CLAIMED", state="RUNNING")
    pin = _FixtureHandles()
    root = SimpleNamespace(api=pin, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                           volume_id=f"{11:016x}", file_id=pin.identity(site.directory.parent).hex())
    pins = SimpleNamespace(
        reservation=SimpleNamespace(guard_file_id=pin.identity(site.directory / "guard").hex()),
        raw_layer_id=pin.identity(site.directory / "raw").hex(),
        **{f"{name}_file_id": pin.identity(site.directory / f"{name}.sqlite3").hex()
           for name in ("static", "dynamic", "tasks", "history")},
    )
    raw = site.directory / "raw" / f"switch_port_inventory/session-{good_owner.session_id}/1.raw"
    raw.parent.mkdir(parents=True)
    captured = time_ns()
    target = IntegerSwitchPortCapture(site.site_id, good_owner.source_id, good_owner.generation_id,
                                      good_owner.device_id, good_owner.address_id, "192.0.2.33")
    payload = _raw_envelope(target, captured, {_capture_commands(target)[0]: "synthetic retained output"})
    encoded = _receipt(target, good_owner.session_id, payload, captured)
    raw.write_bytes(payload)
    raw.with_suffix(".receipt").write_bytes(encoded)
    dynamic_before = (site.directory / "dynamic.sqlite3").read_bytes()

    @contextmanager
    def held_site(*, exclusive=False):
        yield view, root, None

    @contextmanager
    def held_source(held):
        assert held is view
        yield SimpleNamespace(source_id=1, generation_id=1)

    runtime = SimpleNamespace(launch_id="b" * 32, recovered_writer_launch_id="a" * 32,
                              hold_site=held_site, hold_local_source=held_source, pins=pins)
    adapter = CatalogSwitchParentChildAdapter(SimpleNamespace(_owner=lambda _: SimpleNamespace(_admission=runtime)))
    adapters = {TracksideOpticalChildKind.SWITCH_PORT_INVENTORY: adapter}
    new_scope = old_scope | {"requested_launch_id": runtime.launch_id}
    with _client(site, runtime, monkeypatch, adapters=adapters, launch_id=runtime.launch_id) as restarted:
        replay = restarted.post(base + "/start", params=new_scope, headers=second_headers, json=selection)
        assert replay.status_code == 202 and int(replay.json()["parent_task_id"]) == good_parent
        detail = restarted.get(base + "/status", params=new_scope | {"parent_task_id": str(good_parent)})
        assert detail.status_code == 200
        port, = [item for item in detail.json()["items"] if item["kind"] == "SWITCH_PORT_INVENTORY"]
        assert (port["state"], port["task_id"], port["session_id"]) == ("raw_only", good_owner.task_id, good_owner.session_id)
        damaged = restarted.get(base + "/status", params=new_scope | {"parent_task_id": str(bad_parent)})
        assert damaged.status_code == 409

    assert read_collection_task(view, bad_owner.task_id) == before[0]
    assert read_parent_journal(view, bad_parent) == before[1]
    assert read_collection_history_task(view, bad_owner.task_id) is None
    history = read_collection_history_task(view, good_owner.task_id)
    assert (history.session_id, history.outcome, history.raw_receipt_sha256) == (
        good_owner.session_id, "RAW_ONLY", sha256(encoded).hexdigest(),
    )
    assert read_collection_raw_evidence(view, good_owner.task_id) == (history, payload, encoded)
    assert (site.directory / "dynamic.sqlite3").read_bytes() == dynamic_before


@pytest.mark.parametrize("session_matches", [True, False])
def test_generic_ac_recovery_defers_trackside_task_even_with_session_conflict(route_runtime, session_matches):  # noqa: F811
    site, _ = route_runtime
    ac = site.register_device("AC fixture", kind="ac")
    address = site.register_management_address(ac, "PRIMARY", "192.0.2.44")
    ap = site.register_device("AP fixture", kind="fit_ap")
    site.enroll_fit_ap(ap, ac)
    site.register_management_address(ap, "PRIMARY", "192.0.2.45")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    snapshot = capture_frozen_static_scope(view, address_role="PRIMARY")
    child = ParentChildIdentity("AC_RESOURCES", ap, ac, None, address, "PRIMARY")
    exact, other = (
        create_parent_journal(view, operation=operation, idempotency_key=key * 32, scope=snapshot, children=(child,))
        for operation, key in (("FIT_AP_OPTICAL_PARENT", "c"), ("OTHER_AC_PARENT", "d"))
    )
    first, second = (
        admit_parent_child_attempt(
            view, row.parent_task_id, read_parent_children(view, row.parent_task_id)[0].child_ref,
            expected_revision=0, source_id=1, generation_id=1,
        ).admission for row in (exact, other)
    )
    independent = admit_collection_task(
        view, operation=first.operation, session_id=None, source_id=1, generation_id=1,
        device_id=ac, address_id=address, role="PRIMARY",
    )
    task_before = read_collection_task(view, first.task_id)
    parent_before = read_parent_journal(view, exact.parent_task_id)
    if not session_matches:
        with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
            assert db.execute(
                "UPDATE parent_child_attempts SET owner_session_id=? WHERE owner_task_id=?",
                (first.session_id + 1000, first.task_id),
            ).rowcount == 1
        with pytest.raises(ValueError, match="differs from its exact Tasks owner"):
            read_parent_children(view, exact.parent_task_id)

    @contextmanager
    def held_site(*, exclusive=False):
        assert exclusive
        yield view, None, None

    @contextmanager
    def held_source(held):
        assert held is view
        yield SimpleNamespace(source_id=1, generation_id=1)

    runtime = SimpleNamespace(hold_site=held_site, hold_local_source=held_source)
    assert recover_prior_ac_resource_tasks(runtime) == (2, 0)
    assert recover_prior_ac_resource_tasks(runtime) == (0, 0)
    assert read_collection_task(view, first.task_id) == task_before
    assert read_parent_journal(view, exact.parent_task_id) == parent_before
    assert read_collection_history_task(view, first.task_id) is None
    for other_admission in (second, independent):
        history = read_collection_history_task(view, other_admission.task_id)
        assert (history.session_id, history.outcome) == (other_admission.session_id, "FAILED")
