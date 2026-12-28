from contextlib import closing
from dataclasses import replace
import sqlite3
from threading import Event

import pytest

from netconsole.application.rail_transit.v2_frozen_static_scope import capture_frozen_static_scope
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_parent_child_journal import (
    ParentChildIdentity,
    admit_parent_child_attempt,
    bind_child_attempt,
    create_parent_journal,
    finish_child_attempt,
    finish_pending_child,
    read_parent_children,
    read_parent_journal,
    read_unfinished_parent_journals_page,
    request_parent_cancel,
    resolve_child_drain,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, confirm_collection_drain, finish_collection_task, read_collection_task,
    transition_collection_task,
)


@pytest.fixture
def parent_site(tmp_path, monkeypatch):
    for key, value in (
        ("NETCONSOLE_RUNTIME_MODE", "test"),
        ("NETCONSOLE_STORAGE_MODE", "isolated_test"),
        ("NETCONSOLE_COLLECTION_MODE", "disabled"),
        ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    root = tmp_path / "_runs" / "b-033" / "fixture"
    root.mkdir(parents=True)
    site = foundation.initialize_integer_site(root, 733)
    device_id = site.register_device("SW-1", kind="switch")
    address_id = site.register_management_address(device_id, "PRIMARY", "192.0.2.33")
    return site, device_id, address_id


def test_parent_and_complete_children_are_persisted_idempotently(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    children = [ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")]
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="a" * 32,
        scope=scope, children=children, created_at_ns=100,
    )
    retry = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="a" * 32,
        scope=scope, children=children, created_at_ns=101,
    )

    assert retry == parent
    assert parent.revision == 0 and parent.aggregate_state == "PENDING"
    assert parent.restore_scope() == scope
    assert read_parent_children(view, parent.parent_task_id)[0].identity == children[0]
    assert [item.parent_task_id for item in read_unfinished_parent_journals_page(view)] == [parent.parent_task_id]


def test_parent_journal_accepts_product_sized_complete_child_sets(parent_site):
    integer_site, first_device_id, first_address_id = parent_site
    targets = [(first_device_id, first_address_id)]
    for index in range(256):
        device_id = integer_site.register_device(f"SW-{index + 2}", kind="switch")
        address_id = integer_site.register_management_address(
            device_id, "PRIMARY", f"10.0.{index // 250}.{index % 250 + 1}",
        )
        targets.append((device_id, address_id))

    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    children = [
        ParentChildIdentity(kind, device_id, device_id, None, address_id, "PRIMARY")
        for device_id, address_id in targets
        for kind in ("SWITCH_PORT_INVENTORY", "SWITCH_LLDP")
    ]
    assert len(children) == 514

    parent = create_parent_journal(
        view, operation="FIT_AP_OPTICAL_PARENT", idempotency_key="f" * 32,
        scope=scope, children=children, created_at_ns=300,
    )

    assert len(read_parent_children(view, parent.parent_task_id)) == 514


def test_parent_idempotency_rejects_changed_child_set_and_cancel_is_cas(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="b" * 32,
        scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
        created_at_ns=200,
    )
    with pytest.raises(ValueError, match="different parent request"):
        create_parent_journal(
            view, operation="FIT_AP_OPTICAL", idempotency_key="b" * 32,
            scope=scope,
            children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
            created_at_ns=201,
        )
    cancelled = request_parent_cancel(view, parent.parent_task_id, expected_revision=0)
    assert cancelled.cancel_intent is True and cancelled.revision == 1
    assert request_parent_cancel(view, parent.parent_task_id, expected_revision=1) == cancelled
    with pytest.raises(RuntimeError, match="revision conflict"):
        request_parent_cancel(view, parent.parent_task_id, expected_revision=0)


def test_child_address_must_match_frozen_scope_and_ac_identity_is_explicit(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    with pytest.raises(ValueError, match="frozen target address"):
        create_parent_journal(
            view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="c" * 32,
            scope=scope,
            children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id + 1, "PRIMARY")],
        )
    with pytest.raises(ValueError, match="outside the frozen membership"):
        create_parent_journal(
            view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="d" * 32,
            scope=scope,
            children=[ParentChildIdentity("AC_FIT_AP_RESOURCES", device_id + 10, device_id + 20, None, address_id, "PRIMARY")],
        )


def test_recovery_matches_owner_address_and_terminal_receipt(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="e" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child = read_parent_children(view, parent.parent_task_id)[0]
    for target_address in (address_id + 1, address_id):
        owner = admit_collection_task(
            view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
            device_id=device_id, address_id=target_address, role="PRIMARY",
        )
        owner_identity = dict(
            owner_task_id=owner.task_id, owner_session_id=owner.session_id,
            source_id=owner.source_id, generation_id=owner.generation_id,
        )
        if target_address != address_id:
            with pytest.raises(ValueError, match="differs from frozen child"):
                bind_child_attempt(view, parent.parent_task_id, child.child_ref, expected_revision=0, **owner_identity)
            continue
        assert bind_child_attempt(view, parent.parent_task_id, child.child_ref, expected_revision=0, **owner_identity) == 1
        assert bind_child_attempt(view, parent.parent_task_id, child.child_ref, expected_revision=1, **owner_identity) == 1

    restarted = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    recovered_parent, = read_unfinished_parent_journals_page(restarted)
    recovered_child, = read_parent_children(restarted, recovered_parent.parent_task_id)
    assert recovered_parent.restore_scope() == scope
    assert recovered_parent.revision == 1
    assert recovered_child.latest_attempt.owner_session_id == owner.session_id
    transition_collection_task(view, owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, owner, expected="DISPATCH_CLAIMED", state="RUNNING")
    receipt = dict(
        outcome="OBSERVED", fact_count=1, raw_receipt_sha256="a" * 64,
        receipt_refs=[{"kind": "raw_receipt", "id": "c" * 32, "sha256": "a" * 64}],
    )
    with pytest.raises(ValueError, match="differs from exact owner"):
        finish_child_attempt(restarted, parent.parent_task_id, child.child_ref, 1, expected_revision=1, **receipt)
    finish_collection_task(
        view, owner, outcome="OBSERVED", fact_count=1, raw_receipt_sha256="a" * 64,
        raw_file_id="b" * 32, receipt_file_id="c" * 32, raw_locator="switch_lldp/1.raw",
    )
    finished = finish_child_attempt(restarted, parent.parent_task_id, child.child_ref, 1, expected_revision=1, **receipt)
    assert finished.aggregate_state == "SUCCEEDED"
    assert read_unfinished_parent_journals_page(restarted) == ()
    assert read_parent_children(restarted, parent.parent_task_id)[0].latest_attempt.fact_count == 1


def test_raw_only_child_closes_parent_as_partial_after_restart(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="b" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    admitted = admit_parent_child_attempt(
        view, parent.parent_task_id, child.child_ref, expected_revision=0, source_id=2, generation_id=3,
        admitted_at_ns=10, started_at_ns=11,
    )
    owner = admitted.admission
    transition_collection_task(view, owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, owner, expected="DISPATCH_CLAIMED", state="RUNNING")
    digest = "a" * 64
    finish_collection_task(
        view, owner, outcome="RAW_ONLY", raw_receipt_sha256=digest,
        raw_file_id="b" * 32, receipt_file_id="c" * 32,
        raw_locator="switch_lldp/session-1/1.raw", observed_at_ns=12,
    )

    restarted = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    recovered_parent = read_parent_journal(restarted, parent.parent_task_id)
    recovered_child, = read_parent_children(restarted, parent.parent_task_id)
    assert recovered_parent.aggregate_state == "RUNNING"
    assert recovered_child.latest_attempt.state == "RUNNING"
    finished = finish_child_attempt(
        restarted, parent.parent_task_id, child.child_ref, admitted.attempt_number,
        expected_revision=recovered_parent.revision, outcome="RAW_ONLY", fact_count=None,
        raw_receipt_sha256=digest,
        receipt_refs=({"kind": "raw_receipt", "id": "c" * 32, "sha256": digest},),
        completed_at_ns=13,
    )

    assert finished.aggregate_state == "PARTIAL"
    assert finished.revision == recovered_parent.revision + 1
    assert read_parent_children(restarted, parent.parent_task_id)[0].latest_attempt.state == "RAW_ONLY"
    assert read_unfinished_parent_journals_page(restarted) == ()
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (parent.parent_task_id,)).fetchone() == ("FAILED",)
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (owner.task_id,)).fetchone() == ("RAW_ONLY",)


@pytest.mark.parametrize("history_damage", ["missing", "receipt"])
def test_parent_child_cold_read_rejects_owner_history_raw_mismatch(parent_site, history_damage):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="d" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    admitted = admit_parent_child_attempt(
        view, parent.parent_task_id, child.child_ref, expected_revision=0, source_id=2, generation_id=3,
    )
    owner = admitted.admission
    transition_collection_task(view, owner, expected="ADMITTED", state="RUNNING")
    digest = "a" * 64
    finish_collection_task(
        view, owner, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=digest,
        raw_file_id="b" * 32, receipt_file_id="c" * 32,
        raw_locator="switch_lldp/session-1/1.raw", observed_at_ns=12,
    )
    finish_child_attempt(
        view, parent.parent_task_id, child.child_ref, admitted.attempt_number, expected_revision=1,
        outcome="OBSERVED", fact_count=1, raw_receipt_sha256=digest,
        receipt_refs=({"kind": "raw_receipt", "id": "c" * 32, "sha256": digest},),
    )

    with closing(sqlite3.connect(integer_site.directory / "history.sqlite3")) as history, history:
        if history_damage == "missing":
            history.execute("DELETE FROM collection_history_index WHERE task_id=?", (owner.task_id,))
        else:
            history.execute(
                "UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",
                ("f" * 64, owner.task_id),
            )

    restarted = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    with pytest.raises((PermissionError, ValueError), match="History|Tasks|receipt"):
        read_parent_children(restarted, parent.parent_task_id)


def test_parent_child_finish_rejects_owner_without_matching_history(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="e" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    admitted = admit_parent_child_attempt(
        view, parent.parent_task_id, child.child_ref, expected_revision=0, source_id=2, generation_id=3,
    )
    owner = admitted.admission
    transition_collection_task(view, owner, expected="ADMITTED", state="RUNNING")
    digest = "a" * 64
    finish_collection_task(
        view, owner, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=digest,
        raw_file_id="b" * 32, receipt_file_id="c" * 32,
        raw_locator="switch_lldp/session-1/1.raw", observed_at_ns=12,
    )
    with closing(sqlite3.connect(integer_site.directory / "history.sqlite3")) as history, history:
        history.execute("DELETE FROM collection_history_index WHERE task_id=?", (owner.task_id,))

    with pytest.raises(ValueError, match="committed owner History/Raw binding"):
        finish_child_attempt(
            view, parent.parent_task_id, child.child_ref, admitted.attempt_number, expected_revision=1,
            outcome="OBSERVED", fact_count=1, raw_receipt_sha256=digest,
            receipt_refs=({"kind": "raw_receipt", "id": "c" * 32, "sha256": digest},),
        )
    assert read_parent_journal(view, parent.parent_task_id).aggregate_state == "RUNNING"
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as tasks:
        assert tasks.execute(
            "SELECT state FROM parent_child_journals WHERE parent_task_id=? AND child_ref=?",
            (parent.parent_task_id, child.child_ref),
        ).fetchone() == ("RUNNING",)


def test_atomic_parent_child_admission_persists_exact_owner_and_revision(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="2" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)

    bound = admit_parent_child_attempt(
        view, parent.parent_task_id, child.child_ref, expected_revision=0,
        source_id=2, generation_id=3, admitted_at_ns=20, started_at_ns=21,
    )

    assert bound.child_ref == child.child_ref
    assert bound.attempt_number == 1 and bound.parent_revision == 1
    assert bound.admission.site_id == integer_site.site_id
    assert bound.admission.operation == "SWITCH_LLDP"
    assert (bound.admission.source_id, bound.admission.generation_id) == (2, 3)
    assert (bound.admission.device_id, bound.admission.address_id, bound.admission.role) == (device_id, address_id, "PRIMARY")
    assert bound.admission.task_id > 0 and bound.admission.session_id > 0
    assert read_parent_children(view, parent.parent_task_id)[0].latest_attempt.owner_task_id == bound.admission.task_id

    restarted = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    recovered_parent, = read_unfinished_parent_journals_page(restarted)
    recovered_child, = read_parent_children(restarted, parent.parent_task_id)
    assert recovered_parent.revision == bound.parent_revision
    assert recovered_child.latest_attempt.owner_session_id == bound.admission.session_id
    assert recovered_child.latest_attempt.source_id == bound.admission.source_id
    assert recovered_child.latest_attempt.generation_id == bound.admission.generation_id
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (bound.admission.task_id,)).fetchone() == ("ADMITTED",)
        assert db.execute("SELECT COUNT(*) FROM collection_admissions WHERE task_id=?", (bound.admission.task_id,)).fetchone() == (1,)


@pytest.mark.parametrize("failure", ["revision", "cancelled", "child"])
def test_atomic_parent_child_admission_rejects_without_owner_rows(parent_site, failure):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="3" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    if failure == "cancelled":
        request_parent_cancel(view, parent.parent_task_id, expected_revision=0)
    expected_revision = 99 if failure == "revision" else 0 if failure == "cancelled" else 0
    child_ref = "f" * 64 if failure == "child" else child.child_ref

    with pytest.raises((RuntimeError, KeyError)):
        admit_parent_child_attempt(
            view, parent.parent_task_id, child_ref, expected_revision=expected_revision,
            source_id=2, generation_id=3, admitted_at_ns=30, started_at_ns=31,
        )
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM collection_admissions").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM parent_child_attempts").fetchone() == (0,)


def test_atomic_parent_child_admission_rolls_back_owner_if_attempt_insert_fails(parent_site, monkeypatch):
    import netconsole.repositories.v2_parent_child_journal as journal

    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="4" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    insert = journal._insert_collection_admission

    def insert_then_fail(*args, **kwargs):
        insert(*args, **kwargs)
        raise sqlite3.IntegrityError("injected child-attempt failure")

    monkeypatch.setattr(journal, "_insert_collection_admission", insert_then_fail)
    with pytest.raises(sqlite3.IntegrityError, match="injected child-attempt failure"):
        admit_parent_child_attempt(
            view, parent.parent_task_id, child.child_ref, expected_revision=0,
            source_id=2, generation_id=3, admitted_at_ns=40, started_at_ns=41,
        )
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM collection_admissions").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM parent_child_attempts").fetchone() == (0,)
        assert db.execute("SELECT revision,aggregate_state FROM parent_task_journals WHERE parent_task_id=?", (parent.parent_task_id,)).fetchone() == (0, "PENDING")


def test_atomic_parent_child_admission_advances_revision_for_each_child(parent_site):
    integer_site, device_id, address_id = parent_site
    second_device = integer_site.register_device("SW-2", kind="switch")
    second_address = integer_site.register_management_address(second_device, "PRIMARY", "192.0.2.34")
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="5" * 32, scope=scope,
        children=[
            ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY"),
            ParentChildIdentity("SWITCH_LLDP", second_device, second_device, None, second_address, "PRIMARY"),
        ],
    )
    children = read_parent_children(view, parent.parent_task_id)
    first = admit_parent_child_attempt(
        view, parent.parent_task_id, children[0].child_ref, expected_revision=0,
        source_id=2, generation_id=3, admitted_at_ns=50, started_at_ns=51,
    )
    second = admit_parent_child_attempt(
        view, parent.parent_task_id, children[1].child_ref, expected_revision=first.parent_revision,
        source_id=2, generation_id=3, admitted_at_ns=52, started_at_ns=53,
    )

    assert (first.parent_revision, second.parent_revision) == (1, 2)
    assert {item.latest_attempt.owner_task_id for item in read_parent_children(view, parent.parent_task_id)} == {
        first.admission.task_id, second.admission.task_id,
    }


def test_ac_resource_parent_admission_restores_exact_owner_after_restart(parent_site):
    integer_site, _, _ = parent_site
    ac_id = integer_site.register_device("AC-1", kind="ac")
    ac_address = integer_site.register_management_address(ac_id, "PRIMARY", "192.0.2.35")
    fit_ap_id = integer_site.register_device("AP-1", kind="fit_ap")
    integer_site.enroll_fit_ap(fit_ap_id, ac_id)
    integer_site.register_management_address(fit_ap_id, "PRIMARY", "192.0.2.34")
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="9" * 32, scope=scope,
        children=[ParentChildIdentity("AC_RESOURCES", fit_ap_id, ac_id, None, ac_address, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    admitted = admit_parent_child_attempt(
        view, parent.parent_task_id, child.child_ref, expected_revision=0, source_id=2, generation_id=3,
    )

    restarted = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    recovered_parent = read_parent_journal(restarted, parent.parent_task_id)
    recovered_child, = read_parent_children(restarted, recovered_parent.parent_task_id)
    owner = read_collection_task(restarted, recovered_child.latest_attempt.owner_task_id)

    assert recovered_parent.parent_task_id == parent.parent_task_id
    assert recovered_child.identity.child_kind == "AC_RESOURCES"
    assert recovered_child.latest_attempt.owner_task_id == admitted.admission.task_id
    assert owner is not None and owner.operation == "AC_FIT_AP_RESOURCES"
    assert (owner.task_id, owner.session_id) == (
        recovered_child.latest_attempt.owner_task_id, recovered_child.latest_attempt.owner_session_id,
    )
    assert recovered_parent.revision == admitted.parent_revision == 1


def test_parent_read_and_ownerless_failure_terminalize_pending_child(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="6" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)

    assert read_parent_journal(view, parent.parent_task_id) == parent
    failed = finish_pending_child(
        view, parent.parent_task_id, child.child_ref, expected_revision=0, outcome="FAILED",
    )

    assert failed.revision == 1 and failed.aggregate_state == "FAILED"
    assert read_parent_journal(view, parent.parent_task_id) == failed
    recovered, = read_parent_children(view, parent.parent_task_id)
    assert recovered.state == "FAILED" and recovered.latest_attempt is None
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (parent.parent_task_id,)).fetchone() == ("FAILED",)
        assert db.execute("SELECT COUNT(*) FROM collection_admissions").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM parent_child_attempts").fetchone() == (0,)


def test_ownerless_cancel_requires_cancel_intent_and_is_atomic(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="7" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    with pytest.raises(RuntimeError, match="cancel intent"):
        finish_pending_child(
            view, parent.parent_task_id, child.child_ref, expected_revision=0, outcome="CANCELLED",
        )
    cancelled = request_parent_cancel(view, parent.parent_task_id, expected_revision=0)
    completed = finish_pending_child(
        view, parent.parent_task_id, child.child_ref, expected_revision=cancelled.revision,
        outcome="CANCELLED",
    )
    assert completed.aggregate_state == "CANCELLED" and completed.revision == 2
    assert read_parent_children(view, parent.parent_task_id)[0].state == "CANCELLED"
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (parent.parent_task_id,)).fetchone() == ("CANCELLED",)
        assert db.execute("SELECT COUNT(*) FROM parent_child_attempts WHERE parent_task_id=?", (parent.parent_task_id,)).fetchone() == (0,)


def test_ownerless_failure_with_another_pending_child_keeps_parent_recoverable(parent_site):
    integer_site, device_id, address_id = parent_site
    second_device = integer_site.register_device("SW-2", kind="switch")
    second_address = integer_site.register_management_address(second_device, "PRIMARY", "192.0.2.36")
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="a" * 32, scope=scope,
        children=[
            ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY"),
            ParentChildIdentity("SWITCH_LLDP", second_device, second_device, None, second_address, "PRIMARY"),
        ],
    )
    children = read_parent_children(view, parent.parent_task_id)
    updated = finish_pending_child(
        view, parent.parent_task_id, children[0].child_ref, expected_revision=0,
        outcome="FAILED",
    )

    assert updated.aggregate_state == "RUNNING" and updated.revision == 1
    assert read_parent_journal(view, parent.parent_task_id) == updated
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (parent.parent_task_id,)).fetchone() == ("RUNNING",)
    states = {item.child_ref: item.state for item in read_parent_children(view, parent.parent_task_id)}
    assert states == {children[0].child_ref: "FAILED", children[1].child_ref: "PENDING"}


@pytest.mark.parametrize("state", ["OBSERVED", "RAW_ONLY", "DRAIN_UNCONFIRMED"])
def test_ownerless_terminalization_rejects_owner_receipt_states(parent_site, state):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="8" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)[0:1]
    with pytest.raises(ValueError, match="only be failed or cancelled"):
        finish_pending_child(view, parent.parent_task_id, child.child_ref, expected_revision=0, outcome=state)


def test_ac_resource_child_kind_maps_to_exact_ac_owner_operation(parent_site):
    integer_site, _, _ = parent_site
    ac_id = integer_site.register_device("AC-1", kind="ac")
    ac_address = integer_site.register_management_address(ac_id, "PRIMARY", "192.0.2.35")
    fit_ap_id = integer_site.register_device("AP-1", kind="fit_ap")
    integer_site.enroll_fit_ap(fit_ap_id, ac_id)
    integer_site.register_management_address(fit_ap_id, "PRIMARY", "192.0.2.34")
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="9" * 32, scope=scope,
        children=[ParentChildIdentity("AC_RESOURCES", fit_ap_id, ac_id, None, ac_address, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    admitted = admit_parent_child_attempt(
        view, parent.parent_task_id, child.child_ref, expected_revision=0, source_id=2, generation_id=3,
    )
    assert admitted.admission.operation == "AC_FIT_AP_RESOURCES"
    assert admitted.admission.device_id == ac_id
    assert child.identity.child_kind == "AC_RESOURCES"


@pytest.mark.parametrize("with_raw", [False, True])
def test_unconfirmed_drain_stays_recoverable_until_exact_owner_resolves(parent_site, with_raw):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="1" * 32, scope=scope,
        children=[ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    owner = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=device_id, address_id=address_id, role="PRIMARY", admitted_at_ns=5,
    )
    assert bind_child_attempt(
        view, parent.parent_task_id, child.child_ref, expected_revision=0,
        owner_task_id=owner.task_id, owner_session_id=owner.session_id,
        source_id=2, generation_id=3, started_at_ns=6,
    ) == 1
    transition_collection_task(view, owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, owner, expected="DISPATCH_CLAIMED", state="RUNNING")
    raw_binding = {}
    refs = ()
    if with_raw:
        raw_binding = dict(raw_receipt_sha256="a" * 64, raw_file_id="b" * 32, receipt_file_id="c" * 32,
                           raw_locator=f"switch_lldp/session-{owner.session_id}/1.raw")
        refs = ({"kind": "raw_payload", "id": "b" * 32, "sha256": "d" * 64},
                {"kind": "raw_receipt", "id": "c" * 32, "sha256": "a" * 64})
    finish_collection_task(
        view, owner, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED", observed_at_ns=20,
        **raw_binding,
    )
    if with_raw:
        with pytest.raises(ValueError, match="receipt reference differs"):
            finish_child_attempt(
                view, parent.parent_task_id, child.child_ref, 1, expected_revision=1,
                outcome="DRAIN_UNCONFIRMED", fact_count=None, raw_receipt_sha256=raw_binding["raw_receipt_sha256"],
                receipt_refs=(refs[0], {**refs[1], "id": "e" * 32}), completed_at_ns=21,
            )
    unconfirmed = finish_child_attempt(
        view, parent.parent_task_id, child.child_ref, 1, expected_revision=1,
        outcome="DRAIN_UNCONFIRMED", fact_count=None, raw_receipt_sha256=raw_binding.get("raw_receipt_sha256"),
        receipt_refs=refs, completed_at_ns=21,
    )
    assert unconfirmed.aggregate_state == "RUNNING"
    assert read_unfinished_parent_journals_page(view) == (unconfirmed,)
    with pytest.raises(ValueError, match="not durably resolved"):
        resolve_child_drain(view, parent.parent_task_id, child.child_ref, 1, expected_revision=2)
    confirm_collection_drain(view, owner, confirmed_at_ns=25)
    assert read_parent_children(view, parent.parent_task_id)[0].state == "DRAIN_UNCONFIRMED"
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db, db:
        db.execute(
            "UPDATE collection_admissions SET error_code=? WHERE task_id=?",
            ("HOST_CLOSE_UNCONFIRMED;CONFIRMED_19", owner.task_id),
        )
    with pytest.raises(ValueError, match="differs from its exact Tasks owner"):
        read_parent_children(view, parent.parent_task_id)
    with pytest.raises(ValueError, match="not durably resolved"):
        resolve_child_drain(view, parent.parent_task_id, child.child_ref, 1, expected_revision=2)
    with closing(sqlite3.connect(integer_site.directory / "tasks.sqlite3")) as db, db:
        db.execute(
            "UPDATE collection_admissions SET error_code=? WHERE task_id=?",
            ("HOST_CLOSE_UNCONFIRMED;CONFIRMED_25", owner.task_id),
        )
    if with_raw:
        for receipt_file_id in ("e" * 32, raw_binding["receipt_file_id"]):
            for database, table in (("tasks", "collection_admissions"), ("history", "collection_history_index")):
                with closing(sqlite3.connect(integer_site.directory / f"{database}.sqlite3")) as db, db:
                    db.execute(f"UPDATE {table} SET receipt_file_id=? WHERE task_id=?", (receipt_file_id, owner.task_id))
            if receipt_file_id != raw_binding["receipt_file_id"]:
                with pytest.raises(ValueError, match="Raw receipt reference differs"):
                    read_parent_children(view, parent.parent_task_id)
                with pytest.raises(ValueError, match="not durably resolved"):
                    resolve_child_drain(view, parent.parent_task_id, child.child_ref, 1, expected_revision=2)
                assert read_parent_journal(view, parent.parent_task_id) == unconfirmed
    resolved = resolve_child_drain(view, parent.parent_task_id, child.child_ref, 1, expected_revision=2, completed_at_ns=26)
    assert resolved.aggregate_state == "FAILED" and resolved.revision == 3
    attempt = read_parent_children(view, parent.parent_task_id)[0].latest_attempt
    assert (attempt.state, attempt.fact_count, attempt.raw_receipt_sha256, attempt.receipt_refs) == (
        "FAILED", None, raw_binding.get("raw_receipt_sha256"), refs,
    )
    assert read_unfinished_parent_journals_page(view) == ()


def test_ac_resource_unconfirmed_drain_resolves_normalized_owner_operation(parent_site):
    integer_site, _, _ = parent_site
    ac_id = integer_site.register_device("AC-2", kind="ac")
    ac_address = integer_site.register_management_address(ac_id, "PRIMARY", "192.0.2.45")
    fit_ap_id = integer_site.register_device("AP-2", kind="fit_ap")
    integer_site.enroll_fit_ap(fit_ap_id, ac_id)
    integer_site.register_management_address(fit_ap_id, "PRIMARY", "192.0.2.44")
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    parent = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="a" * 32, scope=scope,
        children=[ParentChildIdentity("AC_RESOURCES", fit_ap_id, ac_id, None, ac_address, "PRIMARY")],
    )
    child, = read_parent_children(view, parent.parent_task_id)
    bound = admit_parent_child_attempt(
        view, parent.parent_task_id, child.child_ref, expected_revision=0, source_id=2, generation_id=3,
    )
    assert bound.admission.operation == "AC_FIT_AP_RESOURCES"
    transition_collection_task(view, bound.admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, bound.admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    finish_collection_task(view, bound.admission, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED", observed_at_ns=20)
    unconfirmed = finish_child_attempt(
        view, parent.parent_task_id, child.child_ref, 1, expected_revision=1,
        outcome="DRAIN_UNCONFIRMED", fact_count=None, raw_receipt_sha256=None, receipt_refs=[], completed_at_ns=21,
    )
    confirm_collection_drain(view, bound.admission, confirmed_at_ns=25)
    resolved = resolve_child_drain(view, parent.parent_task_id, child.child_ref, 1, expected_revision=unconfirmed.revision, completed_at_ns=26)
    assert resolved.aggregate_state == "FAILED" and resolved.revision == 3


def test_legacy_recovery_is_read_only_and_first_creation_is_atomic(parent_site):
    integer_site, device_id, address_id = parent_site
    scope = capture_frozen_static_scope(integer_site)
    view = _ReadOnlySite(integer_site.directory, integer_site.site_id, Event())
    path = integer_site.directory / "tasks.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        for table in ("parent_child_attempts", "parent_child_journals", "parent_task_journals"):
            db.execute(f"DROP TABLE {table}")
        db.execute("INSERT INTO tasks(state) VALUES ('RUNNING')")
    before = path.read_bytes()
    assert read_unfinished_parent_journals_page(view) == ()
    assert path.read_bytes() == before
    identity = ParentChildIdentity("SWITCH_LLDP", device_id, device_id, None, address_id, "PRIMARY")
    with pytest.raises(sqlite3.IntegrityError):
        create_parent_journal(
            view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="f" * 32,
            scope=scope, children=[identity, replace(identity, child_kind="X" * 81)],
        )
    assert path.read_bytes() == before
    created = create_parent_journal(
        view, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="f" * 32, scope=scope, children=[identity],
    )
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=1").fetchone() == ("RUNNING",)
    assert [journal.parent_task_id for journal in read_unfinished_parent_journals_page(view)] == [created.parent_task_id]

