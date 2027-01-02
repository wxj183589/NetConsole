"""A real synthetic Static DB; Windows native ownership is emulated here."""

from contextlib import ExitStack, closing, contextmanager
import os
import sqlite3
from dataclasses import replace
import hashlib
import json
from types import SimpleNamespace

import pytest

from netconsole.services.job_center.local_process_adapter import ProcessBudget, ProcessBudgetExceeded, ProcessBudgetSnapshot

from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment


@pytest.fixture
def enrolled(monkeypatch, tmp_path):
    root = tmp_path / "synthetic-catalog"
    leaf = root / "8"
    leaf.mkdir(parents=True)
    _build_integer_site(leaf, 8, include_formal_quick_ping=True)
    guard = leaf / collector._GUARD
    guard.touch()
    volume = 7
    pins = {
        "root_file_id": "a" * 32, "static_snapshot_sha256": "f" * 64,
        "root_volume_id": f"{volume:016x}",
    }
    marker = {
        **pins, "kind": "netconsole-v2-persistent", "schema": 1, "profile": "integer-v2",
        "state": "READY", "site_id": 8, "site_schema": 3,
    }
    marker_bytes = json.dumps(marker).encode()
    (root / collector._ROOT_MARKER).write_bytes(marker_bytes)
    enrollment = TrustedV2CatalogEnrollment(
        root, 8, hashlib.sha256(marker_bytes).hexdigest(), pins["root_volume_id"],
        pins["root_file_id"], pins["static_snapshot_sha256"],
    )
    guard_id = b"g" * 16
    opened, exclusive = [], set()

    class Driver:
        def open_checked(self, path, stack, *, directory, read_control, raw_writer=False, snapshot_reader=False, pinned_index=False):
            assert read_control
            if not path.exists():
                raise FileNotFoundError(path)
            assert directory is path.is_dir()
            assert not path.is_symlink()
            assert raw_writer is (path == guard)
            assert pinned_index is (path == leaf / "tasks.sqlite3")
            assert snapshot_reader is (not directory and not raw_writer and not pinned_index)
            opened.append(path)
            if raw_writer:
                if path in exclusive:
                    raise PermissionError("synthetic native sharing violation")
                exclusive.add(path)
                stack.callback(exclusive.remove, path)
            native_id = {
                guard: guard_id, leaf / "tasks.sqlite3": b"t" * 16,
                leaf / "static.sqlite3": b"s" * 16, leaf / "history.sqlite3": b"h" * 16,
            }.get(path, b"o" * 16)
            return path, SimpleNamespace(volume=volume, file_id=native_id)

        def snapshot_length(self, handle, limit):
            size = handle.stat().st_size
            if size > limit:
                raise ValueError("file exceeded snapshot bound")
            return size

        def read_snapshot(self, handle, size):
            return handle.read_bytes()[:size]

        def snapshot_chunks(self, handle, length):
            yield self.read_snapshot(handle, min(length, 1024))

    @contextmanager
    def pin(path):
        assert path == root
        yield SimpleNamespace(
            api=Driver(), acl=SimpleNamespace(check=lambda path, protected: None),
            volume_id=pins["root_volume_id"], file_id=pins["root_file_id"],
        )

    monkeypatch.setattr(collector, "pin_persistent_windows_root", pin)
    approval = collector.ApprovedV2CollectorReservation(enrollment, guard_id.hex())
    return approval, leaf, guard, opened, exclusive


def _snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_reserves_exactly_one_existing_guard_and_never_mutates(enrolled):
    approval, leaf, guard, opened, exclusive = enrolled
    before = _snapshot(approval.enrollment.root)
    with collector.reserve_persistent_v2_collector(approval) as catalog:
        assert exclusive == {guard}
        assert not catalog.list_devices().items
        with pytest.raises(PermissionError, match="sharing violation"), collector.reserve_persistent_v2_collector(approval):
            pytest.fail("second writer entered")
        assert exclusive == {guard}
        assert leaf / "static.sqlite3" in opened
        assert leaf / "tasks.sqlite3" not in opened
        assert leaf / "history.sqlite3" not in opened
    assert not exclusive
    with pytest.raises(ValueError, match="lease .* not active"):
        catalog.list_devices()
    with collector.reserve_persistent_v2_collector(approval):
        assert exclusive == {guard}
    assert _snapshot(approval.enrollment.root) == before


@pytest.mark.parametrize("drift", ["wrong-root", "wrong-site", "wrong-guard", "nonempty-guard", "live-static"])
def test_collector_reservation_denies_drift_and_releases(enrolled, drift):
    approval, leaf, guard, _opened, exclusive = enrolled
    if drift == "wrong-root":
        approval = replace(approval, enrollment=replace(approval.enrollment, approved_root_file_id="e" * 32))
    elif drift == "wrong-site":
        approval = replace(approval, enrollment=replace(approval.enrollment, site_id=9))
    elif drift == "wrong-guard":
        approval = replace(approval, guard_file_id="b" * 32)
    elif drift == "nonempty-guard":
        guard.write_bytes(b"x")
    else:
        (leaf / "static.sqlite3-wal").touch()
    before = _snapshot(approval.enrollment.root)
    with pytest.raises(ValueError), collector.reserve_persistent_v2_collector(approval):
        pytest.fail("drifted reservation entered")
    assert not exclusive
    assert _snapshot(approval.enrollment.root) == before


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows file sharing")
def test_native_guard_share_refuses_competing_writer_and_reopens(tmp_path):
    from netconsole.storage.v2_windows_capture_probe import _Win32

    guard = tmp_path / collector._GUARD
    guard.touch()
    api = _Win32()
    with ExitStack() as held:
        handle, identity = api.open_checked(guard, held, directory=False, raw_writer=True)
        assert api.snapshot_length(handle, 1) == 0
        with ExitStack() as contender, pytest.raises(OSError) as raised:
            api.open_checked(guard, contender, directory=False, raw_writer=True)
        assert raised.value.winerror == 32
    with ExitStack() as reopened:
        _, actual = api.open_checked(guard, reopened, directory=False, raw_writer=True)
        assert actual.volume == identity.volume and bytes(actual.file_id) == bytes(identity.file_id)
    assert guard.read_bytes() == b""


def test_optional_tasks_identity_pin_does_not_modify_or_export_a_writer(enrolled):
    approval, leaf, guard, opened, exclusive = enrolled
    before = _snapshot(approval.enrollment.root)
    with collector.reserve_persistent_v2_collector(approval, approved_tasks_file_id=(b"t" * 16).hex()) as catalog:
        assert exclusive == {guard}
        assert not catalog.list_devices().items
        assert leaf / "tasks.sqlite3" in opened
        assert leaf / "dynamic.sqlite3" not in opened
        assert leaf / "history.sqlite3" not in opened
    assert not exclusive
    assert _snapshot(approval.enrollment.root) == before


@pytest.mark.parametrize("drift", ["wrong-file", "wrong-domain", "pending-journal", "missing"])
def test_tasks_preflight_fails_closed_and_releases_guard(enrolled, drift):
    approval, leaf, _guard, _opened, exclusive = enrolled
    tasks = leaf / "tasks.sqlite3"
    expected_id = (b"t" * 16).hex()
    if drift == "wrong-file":
        expected_id = (b"o" * 16).hex()
    elif drift == "wrong-domain":
        tasks.write_bytes((leaf / "dynamic.sqlite3").read_bytes())
    elif drift == "pending-journal":
        (leaf / "tasks.sqlite3-journal").write_bytes(b"pending")
    else:
        tasks.rename(leaf / "not-the-approved-tasks")
    before = _snapshot(approval.enrollment.root)
    with pytest.raises((ValueError, FileNotFoundError)), collector.reserve_persistent_v2_collector(
        approval, approved_tasks_file_id=expected_id,
    ):
        pytest.fail("invalid Tasks file admitted")
    assert not exclusive
    assert _snapshot(approval.enrollment.root) == before


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows file sharing")
def test_native_tasks_pin_allows_sqlite_open_but_prevents_replacement(tmp_path):
    from netconsole.storage.v2_windows_capture_probe import _Win32

    tasks = tmp_path / "tasks.sqlite3"
    with sqlite3.connect(tasks) as db:
        db.execute("CREATE TABLE synthetic (id INTEGER PRIMARY KEY)")
    db.close()
    api = _Win32()
    with ExitStack() as held:
        api.open_checked(tasks, held, directory=False, pinned_index=True)
        with sqlite3.connect(tasks.as_uri() + "?mode=rw", uri=True) as db:
            db.execute("INSERT INTO synthetic VALUES (1)")
        db.close()
        with pytest.raises(OSError):
            tasks.rename(tmp_path / "moved")
    tasks.rename(tmp_path / "moved")


@pytest.fixture
def quick_ping(enrolled):
    reservation, leaf, guard, opened, exclusive = enrolled
    with sqlite3.connect(leaf / "static.sqlite3") as db:
        db.executescript(
            """
            INSERT INTO devices(device_id,name,kind) VALUES (11,'synthetic switch','switch');
            INSERT INTO devices(device_id,name,kind,retired) VALUES (33,'retired fixture','switch',1);
            INSERT INTO management_addresses VALUES (21,11,'PRIMARY','192.0.2.1');
            INSERT INTO management_addresses VALUES (22,11,'BACKUP','192.0.2.2');
            INSERT INTO management_addresses VALUES (23,33,'PRIMARY','192.0.2.3');
            INSERT INTO sources VALUES (7,'synthetic source'),(9,'unbound source');
            INSERT INTO source_generations VALUES (7,1),(7,2),(9,2);
            INSERT INTO source_device_bindings VALUES (7,1,1,11),(7,2,1,11),(7,2,2,33);
            """,
        )
    db.close()
    tasks = leaf / "tasks.sqlite3"
    request = collector.QuickPingAdmission(8, 47, 7, 2, 11, 22, "BACKUP")
    return collector.TrustedQuickPingApproval(reservation, (b"t" * 16).hex(), request), tasks, guard, opened, exclusive


@pytest.fixture
def prepared_admission(quick_ping, monkeypatch):
    from netconsole.application.rail_transit import v2_persistent_quick_ping_facts as facts

    scope, tasks, _guard, opened, exclusive = quick_ping
    monkeypatch.setattr(facts, "pin_persistent_windows_root", collector.pin_persistent_windows_root)
    approval = facts.TrustedQuickPingPreparationApproval(scope, (b"s" * 16).hex(), (b"h" * 16).hex(), "192.0.2.2")
    return facts, approval, tasks, opened, exclusive


def test_prepares_exact_existing_site_without_raw_or_launch_and_never_duplicates(prepared_admission):
    facts, approval, tasks, opened, exclusive = prepared_admission
    root = approval.scope.reservation.enrollment.root
    before = _snapshot(root)
    result = facts.prepare_persistent_quick_ping(approval)
    assert result == collector.AdmittedQuickPing(8, 47, 1, 1)
    assert (tasks.parent / "history.sqlite3") in opened
    assert not any("raw" in path.parts for path in opened)
    assert not exclusive
    assert _head_task(tasks) == ("ADMITTED",)
    after = _snapshot(root)
    assert set(after) == set(before)
    assert {p for p, data in after.items() if before[p] != data} == {tasks.relative_to(root)}
    with pytest.raises(ValueError, match="already consumed"):
        facts.prepare_persistent_quick_ping(replace(approval, scope=replace(approval.scope)))
    assert _snapshot(root) == after
    with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
        db.execute("UPDATE management_addresses SET address='192.0.2.8' WHERE address_id=22")
    db.close()
    after_address_edit = _snapshot(root)
    with pytest.raises(ValueError, match="already consumed"):
        facts.prepare_persistent_quick_ping(replace(approval, approved_address="192.0.2.8"))
    assert _snapshot(root) == after_address_edit
    assert not exclusive


def test_quick_ping_batch_admission_is_atomic_and_keeps_each_approved_target(prepared_admission):
    facts, first, tasks, _opened, exclusive = prepared_admission
    scope = first.scope
    requests = (
        collector.QuickPingAdmission(8, 48, 7, 2, 11, 21, "PRIMARY"),
        collector.QuickPingAdmission(8, 49, 7, 2, 11, 22, "BACKUP"),
    )
    approvals = tuple(
        facts.TrustedQuickPingPreparationApproval(
            replace(scope, approved_request=request), first.static_file_id, first.history_file_id, address,
        )
        for request, address in zip(requests, ("192.0.2.1", "192.0.2.2"))
    )

    admitted = facts.prepare_persistent_quick_ping_batch(approvals)

    assert tuple(item.admission_id for item in admitted) == (48, 49)
    assert tuple(item.task_id for item in admitted) == (1, 2)
    with sqlite3.connect(tasks) as db:
        assert db.execute("SELECT state FROM tasks ORDER BY task_id").fetchall() == [("ADMITTED",), ("ADMITTED",)]
        assert db.execute("SELECT admission_id, device_id, address_id, role FROM quick_ping_admissions ORDER BY admission_id").fetchall() == [
            (48, 11, 21, "PRIMARY"), (49, 11, 22, "BACKUP"),
        ]
    db.close()
    assert not exclusive


def test_quick_ping_batch_admission_rejects_consumed_member_without_partial_write(prepared_admission):
    facts, first, tasks, _opened, exclusive = prepared_admission
    facts.prepare_persistent_quick_ping(first)
    request = collector.QuickPingAdmission(8, 48, 7, 2, 11, 21, "PRIMARY")
    unconsumed = facts.TrustedQuickPingPreparationApproval(
        replace(first.scope, approved_request=request), first.static_file_id, first.history_file_id, "192.0.2.1",
    )

    with pytest.raises(ValueError, match="already consumed"):
        facts.prepare_persistent_quick_ping_batch((first, unconsumed))

    with sqlite3.connect(tasks) as db:
        assert db.execute("SELECT state FROM tasks ORDER BY task_id").fetchall() == [("ADMITTED",)]
        assert db.execute("SELECT admission_id FROM quick_ping_admissions").fetchall() == [(47,)]
    db.close()
    assert not exclusive


@pytest.mark.parametrize("drift", ["static-file", "history-file", "history-schema", "address", "new-generation"])
def test_preparation_denies_replaced_or_changed_authority_before_any_write(prepared_admission, drift):
    facts, approval, tasks, _opened, exclusive = prepared_admission
    if drift == "static-file":
        approval = replace(approval, static_file_id="e" * 32)
    elif drift == "history-file":
        approval = replace(approval, history_file_id="e" * 32)
    elif drift == "history-schema":
        with sqlite3.connect(tasks.parent / "history.sqlite3") as db:
            db.execute("DROP TABLE quick_ping_facts")
        db.close()
    elif drift == "address":
        approval = replace(approval, approved_address="192.0.2.8")
    else:
        with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
            db.execute("INSERT INTO source_generations VALUES (7,3)")
        db.close()
    root = approval.scope.reservation.enrollment.root
    before = _snapshot(root)
    with pytest.raises(ValueError, match="approved|provisioned|current"):
        facts.prepare_persistent_quick_ping(approval)
    assert _snapshot(root) == before and _head_task(tasks) is None
    assert not exclusive


def test_pending_raw_scope_is_read_only_and_refuses_changed_address_or_consumed_task(prepared_admission):
    from netconsole.repositories.v2_persistent_quick_ping_admission import _require_pending_raw_scope

    facts, approval, tasks, _opened, exclusive = prepared_admission
    admitted = facts.prepare_persistent_quick_ping(approval)
    scope = approval.scope
    root = scope.reservation.enrollment.root
    before = _snapshot(root)
    with collector._reserve_persistent_v2_collector(scope.reservation, approved_tasks_file_id=scope.tasks_file_id) as site:
        _require_pending_raw_scope(site, admitted, scope.approved_request, approval.approved_address)
        with pytest.raises(ValueError, match="pending task"):
            _require_pending_raw_scope(site, admitted, replace(scope.approved_request, role="PRIMARY"), approval.approved_address)
        with pytest.raises(ValueError, match="target or address"):
            _require_pending_raw_scope(site, admitted, scope.approved_request, "192.0.2.8")
    assert _snapshot(root) == before
    execution = collector.TrustedQuickPingDispatchApproval(scope, admitted, approval.approved_address)
    collector.claim_persistent_quick_ping_dispatch(execution, admitted)
    after = _snapshot(root)
    with collector._reserve_persistent_v2_collector(scope.reservation, approved_tasks_file_id=scope.tasks_file_id) as site:
        with pytest.raises(ValueError, match="pending task"):
            _require_pending_raw_scope(site, admitted, scope.approved_request, approval.approved_address)
    assert _snapshot(root) == after and _head_task(tasks) == ("DISPATCH_CLAIMED",)
    assert not exclusive


def test_abandon_unissued_preparation_preserves_partial_raw_and_consumed_ids(prepared_admission):
    from netconsole.repositories.v2_persistent_quick_ping_admission import _require_pending_raw_scope

    facts, approval, tasks, _opened, exclusive = prepared_admission
    admitted = facts.prepare_persistent_quick_ping(approval)
    scope = approval.scope
    root = scope.reservation.enrollment.root
    partial_path = tasks.parent / "raw" / "quick_ping" / f"task-{admitted.task_id}-session-{admitted.session_id}" / "1.raw"
    partial_path.parent.mkdir(parents=True)
    partial_path.write_bytes(b"keep partial pre-dispatch evidence")
    with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
        db.execute("UPDATE management_addresses SET address='192.0.2.8' WHERE address_id=22")
    db.close()
    before = _snapshot(root)
    assert facts.abandon_persistent_quick_ping_preparation(approval, admitted) is True
    after = _snapshot(root)
    assert set(after) == set(before)
    assert {p for p in after if before[p] != after[p]} == {tasks.relative_to(root)}
    assert _head_task(tasks) == ("PREPARATION_ABANDONED",)
    assert facts.abandon_persistent_quick_ping_preparation(approval, admitted) is False
    updated = replace(approval, approved_address="192.0.2.8")
    with pytest.raises(ValueError, match="already consumed"):
        facts.prepare_persistent_quick_ping(updated)
    with collector._reserve_persistent_v2_collector(scope.reservation, approved_tasks_file_id=scope.tasks_file_id) as site:
        with pytest.raises(ValueError, match="pending task"):
            _require_pending_raw_scope(site, admitted, scope.approved_request, updated.approved_address)
    dispatch = collector.TrustedQuickPingDispatchApproval(scope, admitted, updated.approved_address)
    with pytest.raises(ValueError, match="already consumed"):
        collector.claim_persistent_quick_ping_dispatch(dispatch, admitted)
    assert _snapshot(root) == after
    fresh = replace(updated, scope=replace(scope, approved_request=replace(scope.approved_request, admission_id=48)))
    next_receipt = facts.prepare_persistent_quick_ping(fresh)
    assert (next_receipt.task_id, next_receipt.session_id) == (admitted.task_id + 1, admitted.session_id + 1)
    assert not exclusive


def test_abandon_refuses_different_receipt_or_already_claimed_task(prepared_admission):
    facts, approval, _tasks, _opened, exclusive = prepared_admission
    admitted = facts.prepare_persistent_quick_ping(approval)
    scope = approval.scope
    root = scope.reservation.enrollment.root
    before = _snapshot(root)
    for mismatched in (replace(admitted, task_id=2), replace(admitted, session_id=2), replace(admitted, site_id=9)):
        with pytest.raises(ValueError):
            facts.abandon_persistent_quick_ping_preparation(approval, mismatched)
    other = replace(approval, scope=replace(scope, approved_request=replace(scope.approved_request, generation_id=1)))
    with pytest.raises(ValueError, match="exact unclaimed"):
        facts.abandon_persistent_quick_ping_preparation(other, admitted)
    assert _snapshot(root) == before
    dispatch = collector.TrustedQuickPingDispatchApproval(scope, admitted, approval.approved_address)
    collector.claim_persistent_quick_ping_dispatch(dispatch, admitted)
    claimed = _snapshot(root)
    with pytest.raises(ValueError, match="exact unclaimed"):
        facts.abandon_persistent_quick_ping_preparation(approval, admitted)
    assert _snapshot(root) == claimed and not exclusive


def test_abandon_rolls_back_if_terminal_statement_raises_after_update(prepared_admission, monkeypatch):
    facts, approval, tasks, _opened, exclusive = prepared_admission
    admitted = facts.prepare_persistent_quick_ping(approval)
    root = approval.scope.reservation.enrollment.root
    before = _snapshot(root)
    real_connect = sqlite3.connect

    class FailAfterUpdate(sqlite3.Connection):
        def execute(self, sql, params=()):
            result = super().execute(sql, params)
            if sql.startswith("UPDATE tasks SET state='PREPARATION_ABANDONED'"):
                assert result.rowcount == 1 and self.in_transaction
                raise sqlite3.OperationalError("synthetic interrupted abandonment")
            return result

    def connect(database, *args, **kwargs):
        if isinstance(database, str) and database.endswith("?mode=rw"):
            kwargs["factory"] = FailAfterUpdate
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(sqlite3.OperationalError, match="interrupted abandonment"):
        facts.abandon_persistent_quick_ping_preparation(approval, admitted)
    assert _snapshot(root) == before and _head_task(tasks) == ("ADMITTED",)
    assert not exclusive


def test_positive_durable_typed_admission_and_replay(quick_ping):
    approval, tasks, _guard, _opened, exclusive = quick_ping
    request = approval.approved_request
    before = _snapshot(approval.reservation.enrollment.root)
    result = collector.admit_persistent_quick_ping(approval, request)
    assert result == collector.AdmittedQuickPing(8, 47, 1, 1)
    assert not exclusive
    assert {p for p, data in _snapshot(approval.reservation.enrollment.root).items() if before.get(p) != data} == {
        tasks.relative_to(approval.reservation.enrollment.root),
    }
    with sqlite3.connect(tasks.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT task_id,parent_task_id,state FROM tasks").fetchall() == [(1, None, "ADMITTED")]
        assert db.execute("SELECT session_id,task_id,source_id,generation_id FROM sessions").fetchall() == [(1, 1, 7, 2)]
        assert db.execute("SELECT * FROM quick_ping_admissions").fetchall() == [(47, 1, 11, 22, "BACKUP")]
    db.close()
    after = _snapshot(approval.reservation.enrollment.root)
    with pytest.raises(ValueError, match="already consumed"):
        collector.admit_persistent_quick_ping(approval, request)
    assert not exclusive
    assert _snapshot(approval.reservation.enrollment.root) == after


@pytest.mark.parametrize("change", [
    {"source_id": 9}, {"generation_id": 1}, {"device_id": 33},
    {"device_id": 33, "address_id": 23, "role": "PRIMARY"}, {"role": "PRIMARY"}, {"address_id": 999},
])
def test_explicit_approval_cannot_override_stale_or_mismatched_static(quick_ping, change):
    approval, _tasks, _guard, _opened, exclusive = quick_ping
    request = replace(approval.approved_request, **change)
    other = replace(approval, approved_request=request)
    before = _snapshot(approval.reservation.enrollment.root)
    with pytest.raises(ValueError, match="not current"):
        collector.admit_persistent_quick_ping(other, request)
    assert not exclusive
    assert _snapshot(approval.reservation.enrollment.root) == before


def test_scope_mismatch_fails_before_storage_access(quick_ping):
    approval, _tasks, _guard, opened, _exclusive = quick_ping
    with pytest.raises(ValueError, match="differs"):
        collector.admit_persistent_quick_ping(approval, replace(approval.approved_request, admission_id=48))
    assert not opened


@pytest.mark.parametrize("failure", ["schema", "trigger", "partial"])
def test_no_mutation_without_provisioning_or_after_failed_partial_admission(prepared_admission, monkeypatch, failure):
    facts, preparation, tasks, _opened, exclusive = prepared_admission
    approval = preparation.scope
    from netconsole.repositories import v2_persistent_quick_ping_admission as store

    if failure in {"schema", "trigger"}:
        with sqlite3.connect(tasks) as db:
            if failure == "schema":
                db.execute("DROP TABLE quick_ping_admissions")
            else:
                db.execute("CREATE TRIGGER unexpected AFTER INSERT ON tasks BEGIN DELETE FROM tasks; END")
        db.close()
    else:
        connect = sqlite3.connect

        class InjectedErrorConnection(sqlite3.Connection):
            def execute(self, sql, params=()):
                if sql.startswith("INSERT INTO quick_ping_admissions"):
                    assert self.execute("SELECT count(*) FROM tasks").fetchone() == (1,)
                    assert self.execute("SELECT count(*) FROM sessions").fetchone() == (1,)
                    raise sqlite3.OperationalError("injected failure after sessions")
                return super().execute(sql, params)

        def connect_with_fault(database_uri, *args, **kwargs):
            if database_uri.endswith("?mode=rw"):
                kwargs["factory"] = InjectedErrorConnection
            return connect(database_uri, *args, **kwargs)

        monkeypatch.setattr(store.sqlite3, "connect", connect_with_fault)
    before = _snapshot(approval.reservation.enrollment.root)
    expected = sqlite3.OperationalError if failure == "partial" else ValueError
    with pytest.raises(expected, match={"schema": "provisioned", "trigger": "trigger", "partial": "injected"}[failure]):
        facts.prepare_persistent_quick_ping(preparation)
    assert not exclusive
    assert _snapshot(approval.reservation.enrollment.root) == before


@pytest.fixture
def pending_dispatch(quick_ping):
    scope, tasks, guard, opened, exclusive = quick_ping
    admitted = collector.admit_persistent_quick_ping(scope, scope.approved_request)
    approval = collector.TrustedQuickPingDispatchApproval(scope, admitted, "192.0.2.2")
    return approval, tasks, guard, opened, exclusive


def test_dispatch_claim_once_even_after_reopen_without_starting_process(pending_dispatch):
    approval, tasks, _guard, _opened, exclusive = pending_dispatch
    root = approval.scope.reservation.enrollment.root
    before = _snapshot(root)
    result = collector.claim_persistent_quick_ping_dispatch(approval, approval.approved_admission)
    assert result == collector.ClaimedQuickPingDispatch(
        approval.approved_admission, approval.scope.approved_request, "192.0.2.2",
    )
    after = _snapshot(root)
    assert {p for p, data in after.items() if before.get(p) != data} == {tasks.relative_to(root)}
    with sqlite3.connect(tasks.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT task_id,state FROM tasks").fetchall() == [(1, "DISPATCH_CLAIMED")]
        assert db.execute("SELECT * FROM sessions").fetchall() == [(1, 1, 7, 2)]
        assert db.execute("SELECT * FROM quick_ping_admissions").fetchall() == [(47, 1, 11, 22, "BACKUP")]
    db.close()
    reopened_approval = replace(approval, scope=replace(approval.scope))
    with pytest.raises(ValueError, match="already consumed"):
        collector.claim_persistent_quick_ping_dispatch(reopened_approval, reopened_approval.approved_admission)
    assert not exclusive
    assert _snapshot(root) == after


@pytest.mark.parametrize("failure", ["receipt", "role", "generation", "changed-ip", "stale-source", "rollback"])
def test_dispatch_fails_without_mutation(pending_dispatch, monkeypatch, failure):
    approval, tasks, _guard, opened, exclusive = pending_dispatch
    admitted = approval.approved_admission
    root = approval.scope.reservation.enrollment.root
    before_open_count = len(opened)
    request = approval.scope.approved_request
    expected_error = ValueError
    if failure == "receipt":
        admitted = replace(admitted, session_id=2)
    elif failure == "role":
        approval = replace(approval, scope=replace(approval.scope, approved_request=replace(request, role="PRIMARY")))
    elif failure in {"generation", "changed-ip", "stale-source"}:
        with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
            if failure == "generation":
                db.execute("INSERT INTO source_generations VALUES (7,3)")
            elif failure == "changed-ip":
                db.execute("UPDATE management_addresses SET address='192.0.2.99' WHERE address_id=22")
            else:
                db.execute("DELETE FROM source_device_bindings WHERE source_id=7")
        db.close()
    else:
        connect = sqlite3.connect

        class InjectedCommitError(sqlite3.Connection):
            def execute(self, sql, params=()):
                if sql == "COMMIT":
                    assert self.execute("SELECT state FROM tasks").fetchone() == ("DISPATCH_CLAIMED",)
                    raise sqlite3.OperationalError("failed dispatch COMMIT")
                return super().execute(sql, params)

        def connect_with_fault(database_uri, *args, **kwargs):
            if database_uri.endswith("?mode=rw"):
                kwargs["factory"] = InjectedCommitError
            return connect(database_uri, *args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", connect_with_fault)
        expected_error = sqlite3.OperationalError
    before = _snapshot(root)
    with pytest.raises(expected_error):
        collector.claim_persistent_quick_ping_dispatch(approval, admitted)
    if failure == "receipt":
        assert len(opened) == before_open_count
    assert not exclusive
    assert _snapshot(root) == before


def _raw_fixture(pending_dispatch, *, native, claim_task=True, slot_count=1):
    from netconsole.application.rail_transit import v2_persistent_quick_ping_raw as raw
    from netconsole.storage.v2_windows_capture_probe import _Win32

    start, tasks, _guard, _opened, _exclusive = pending_dispatch
    claim = collector.claim_persistent_quick_ping_dispatch(start, start.approved_admission) if claim_task else None
    capture = tasks.parent / "raw" / "quick_ping" / "task-1-session-1"
    capture.mkdir(parents=True)
    paths = [capture, *(capture / f"{i}.{suffix}" for i in range(1, slot_count + 1) for suffix in ("raw", "receipt"))]
    for path in paths[1:]:
        path.touch()
    enrollment = start.scope.reservation.enrollment
    volume = int(enrollment.approved_root_volume_id, 16)
    identities = {p: bytes([i + 1]) * 16 for i, p in enumerate(paths)}

    class FixtureDriver:
        def open_checked(self, path, stack, *, directory, read_control, raw_writer=False, snapshot_reader=False, pinned_index=False):
            assert read_control and path.exists() and path.is_dir() is directory and not path.is_symlink()
            assert snapshot_reader is (not directory and not raw_writer and not pinned_index)
            return path, SimpleNamespace(volume=volume, file_id=identities.get(path, b"p" * 16))

        @staticmethod
        def snapshot_length(handle, limit):
            size = handle.stat().st_size
            if size > limit:
                raise ValueError("occupied synthetic slot")
            return size

        @staticmethod
        def read_snapshot(handle, size):
            return handle.read_bytes()[:size]

        @staticmethod
        def snapshot_chunks(handle, size):
            yield handle.read_bytes()[:size]

    api = _Win32() if native else FixtureDriver()
    if native:
        with ExitStack() as held:
            for path in paths:
                _, identity = api.open_checked(path, held, directory=path.is_dir())
                identities[path] = bytes(identity.file_id)
                volume = int(identity.volume)
    scope = SimpleNamespace(
        volume_id=f"{volume:016x}", file_id=enrollment.approved_root_file_id,
        api=api, acl=SimpleNamespace(check=lambda handle, protected: None),
    )
    slots = tuple(raw.TrustedQuickPingRawSlot(
        start, i + 1, identities[capture].hex(), identities[paths[2 * i + 1]].hex(), identities[paths[2 * i + 2]].hex(),
    ) for i in range(slot_count))
    return raw, (slots[0] if slot_count == 1 else slots), claim, scope, paths


_RAW_BYTES = b"opaque output already received\r\n"
_RAW_TIME = "2026-12-21T00:01:00.123+08:00"


@pytest.mark.parametrize("failure", [None, "receipt", "wrong-file", "wrong-claim"])
def test_formal_raw_slot_only_receipts_after_verified_bytes(pending_dispatch, monkeypatch, failure):
    raw, slot, claim, root, paths = _raw_fixture(pending_dispatch, native=False)
    _directory, data, index = paths
    writes = []

    @contextmanager
    def pin(_path):
        yield root

    def write(handle, payload):
        if handle == index and failure == "receipt":
            raise OSError("simulated receipt flush failure")
        with handle.open("r+b") as output:
            assert not output.read()
            writes.append(handle)
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())

    monkeypatch.setattr(raw, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(raw, "_write_marker_handle", write)
    if failure in {"wrong-file", "wrong-claim"}:
        if failure == "wrong-file":
            slot = replace(slot, receipt_file_id="a" * 32)
        else:
            claim = replace(claim, address="192.0.2.99")
        with pytest.raises(ValueError):
            raw.persist_quick_ping_raw(slot, claim, _RAW_BYTES, _RAW_TIME, 100)
        assert not writes and not data.read_bytes() and not index.read_bytes()
        return
    if failure == "receipt":
        with pytest.raises(OSError, match="receipt flush"):
            raw.persist_quick_ping_raw(slot, claim, _RAW_BYTES, _RAW_TIME, 100)
        assert data.read_bytes() == _RAW_BYTES and not index.read_bytes() and writes == [data]
    else:
        receipt = raw.persist_quick_ping_raw(slot, claim, _RAW_BYTES, _RAW_TIME, 100)
        saved = json.loads(index.read_bytes())
        assert writes == [data, index] and data.read_bytes() == _RAW_BYTES
        assert hashlib.sha256(data.read_bytes()).hexdigest() == saved["raw_sha256"] == receipt.raw_sha256
        assert hashlib.sha256(index.read_bytes()).hexdigest() == receipt.receipt_sha256
        assert saved["received_at"] == _RAW_TIME and saved["target"]["role"] == "BACKUP"
    before = (data.read_bytes(), index.read_bytes())
    with pytest.raises(ValueError, match="occupied"):
        raw.persist_quick_ping_raw(slot, claim, b"cannot overwrite", _RAW_TIME, 100)
    assert (data.read_bytes(), index.read_bytes()) == before


@pytest.mark.skipif(os.name != "nt", reason="Windows WriteFile and FlushFileBuffers")
def test_native_formal_raw_pair_write_flush_reopen(pending_dispatch):
    raw, slot, _claim, native, paths = _raw_fixture(pending_dispatch, native=True)
    directory, data, index = paths
    expected = hashlib.sha256(_RAW_BYTES).hexdigest().encode("ascii")
    raw._publish_pair(native, slot, directory.parents[2], _RAW_BYTES, expected)
    assert data.read_bytes() == _RAW_BYTES and index.read_bytes() == expected


@pytest.fixture
def bounded_owner(pending_dispatch, monkeypatch, request):
    from netconsole.application.rail_transit import v2_persistent_quick_ping_runner as runner

    raw, slots, _claim, root, paths = _raw_fixture(
        pending_dispatch, native=False, claim_task=False, slot_count=getattr(request, "param", 2),
    )
    start, tasks, _guard, _opened, exclusive = pending_dispatch
    writes = []

    @contextmanager
    def pin(_path):
        yield root

    def write(handle, payload):
        assert exclusive
        with handle.open("r+b") as opened:
            assert not opened.read()
            opened.write(payload)
            opened.flush()
            os.fsync(opened.fileno())
        writes.append(handle)

    monkeypatch.setattr(runner, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(raw, "_write_marker_handle", write)
    return runner._BoundedQuickPingOwner(start, slots), tasks, paths, writes, exclusive


def test_bounded_runner_keeps_guard_for_opaque_records_through_confirmed_exit(bounded_owner):
    owner, tasks, paths, writes, exclusive = bounded_owner
    records = (b"diagnostic\r\n", b"sample not parsed here\xff\r\n")

    class Child:
        def records(self):
            assert exclusive
            yield (records[0], _RAW_TIME, 100)
            assert writes == paths[1:3]
            yield (records[1], _RAW_TIME, 100)

        def finish(self):
            assert exclusive and writes == paths[1:]
            return 0

    def spawn(address, capacity, deadline):
        assert (address, capacity, deadline) == ("192.0.2.2", 2, 5.0)
        assert exclusive
        return Child()

    result = owner.run(spawn)
    assert not exclusive and [row.sequence for row in result.receipts] == [1, 2]
    assert [paths[1].read_bytes(), paths[3].read_bytes()] == list(records)
    with sqlite3.connect(tasks.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT state FROM tasks").fetchall() == [("DISPATCH_CLAIMED",)]
    db.close()


def test_bounded_runner_preflights_all_slots_before_claim_or_spawn(bounded_owner):
    owner, tasks, paths, writes, exclusive = bounded_owner
    paths[-1].write_bytes(b"prior unconfirmed")
    with pytest.raises(ValueError, match="occupied"):
        owner.run(lambda *_args: pytest.fail("spawn attempted with an occupied future slot"))
    with sqlite3.connect(tasks.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT state FROM tasks").fetchall() == [("ADMITTED",)]
    db.close()
    assert not writes and not exclusive and paths[-1].read_bytes() == b"prior unconfirmed"


def test_bounded_runner_releases_admission_when_process_budget_rejects(bounded_owner):
    owner, tasks, _paths, _writes, exclusive = bounded_owner

    def spawn(*_args):
        raise ProcessBudgetExceeded(ProcessBudgetSnapshot(limit=1, active=1, rejected=1))

    with pytest.raises(ProcessBudgetExceeded):
        owner.run(spawn)
    assert not exclusive and owner.release_after_confirmed_exit()
    with sqlite3.connect(tasks.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT state FROM tasks").fetchall() == [("DISPATCH_CLAIMED",)]
    db.close()


@pytest.mark.parametrize("bounded_owner", [5], indirect=True)
@pytest.mark.parametrize("failure", ["pin", "command", "popen"])
def test_native_prelaunch_rejection_only_releases_proven_no_child(bounded_owner, monkeypatch, failure):
    from netconsole.application.rail_transit import v2_persistent_quick_ping_native as native

    owner, tasks, paths, writes, exclusive = bounded_owner
    history = tasks.parent / "history.sqlite3"
    before_history = history.read_bytes()
    budget = ProcessBudget(limit=1)
    calls, released_tools = [], []

    def pin_tools(stack):
        assert exclusive
        stack.callback(released_tools.append, True)
        if failure == "pin":
            raise ValueError("synthetic bundled DLL digest mismatch")
        return tasks.parent / ("not-fping.exe" if failure == "command" else "fping.exe")

    def popen(*args, **kwargs):
        assert exclusive
        calls.append(True)
        raise OSError("ambiguous native launch failure")

    monkeypatch.setattr(native, "default_process_budget", lambda: budget)
    monkeypatch.setattr(native, "_pin_tools", pin_tools)
    monkeypatch.setattr(native.subprocess, "Popen", popen)
    if failure == "popen":
        with pytest.raises(OSError, match="ambiguous native launch failure"):
            owner.run(native._spawn_desktop)
        assert calls == [True]
        assert exclusive and not owner.release_after_confirmed_exit()
    else:
        with pytest.raises(native._ProvenQuickPingPrelaunchRejection, match="prelaunch rejected"):
            owner.run(native._spawn_desktop)
        assert not calls
        assert not exclusive and owner.release_after_confirmed_exit()
        assert budget.snapshot().active == 0
    assert released_tools == [True]
    assert _head_task(tasks) == ("DISPATCH_CLAIMED",)
    assert not writes and all(not path.read_bytes() for path in paths[1:])
    assert history.read_bytes() == before_history
    with pytest.raises(ValueError, match="one-use"):
        owner.run(lambda *_: pytest.fail("one-shot owner must not launch again"))


@pytest.mark.parametrize("failure", ["overflow", "indeterminate-exit"])
def test_bounded_runner_keeps_confirmed_records_on_failure(bounded_owner, failure):
    owner, _tasks, paths, _writes, exclusive = bounded_owner

    class Child:
        exit_status = 0 if failure == "overflow" else None

        def records(self):
            assert exclusive
            for _ in range(3 if failure == "overflow" else 2):
                yield (_RAW_BYTES, _RAW_TIME, 100)

        def finish(self):
            assert exclusive
            return self.exit_status

    child = Child()
    if failure == "overflow":
        with pytest.raises(ValueError, match="exceeded"):
            owner.run(lambda *_args: child)
        assert not exclusive
    else:
        with pytest.raises(RuntimeError, match="unconfirmed"):
            owner.run(lambda *_args: child)
        assert exclusive and not owner.release_after_confirmed_exit()
        child.exit_status = 1
        assert owner.release_after_confirmed_exit() and not exclusive
    assert paths[1].read_bytes() == paths[3].read_bytes() == _RAW_BYTES
    assert paths[2].read_bytes() and paths[4].read_bytes()


@pytest.fixture
def facts_trial(quick_ping, monkeypatch):
    from netconsole.application.rail_transit import v2_persistent_quick_ping_facts as facts
    from netconsole.application.rail_transit import v2_persistent_quick_ping_runner as runner

    approval, tasks, guard, opened, exclusive = quick_ping
    with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
        db.execute("UPDATE management_addresses SET address='127.0.0.1' WHERE address_id=22")
    db.close()
    admitted = collector.admit_persistent_quick_ping(approval, approval.approved_request)
    start = collector.TrustedQuickPingDispatchApproval(approval, admitted, "127.0.0.1")
    raw, slots, _claim, root, paths = _raw_fixture(
        (start, tasks, guard, opened, exclusive), native=False, claim_task=False, slot_count=5,
    )
    history = tasks.parent / "history.sqlite3"

    @contextmanager
    def pin(_path):
        yield root

    def write(handle, payload):
        assert exclusive
        with handle.open("r+b") as output:
            assert not output.read()
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())

    monkeypatch.setattr(facts, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(runner, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(raw, "_write_marker_handle", write)
    authority = facts.TrustedQuickPingFactsApproval(start, "a" * 32, (b"p" * 16).hex(), slots)
    def render_proof(*, summary=None, losses=(), status=0, sequences=(0, 1, 2), diagnostic=None):
        lines = [
            (json.dumps(
                {"timeout": {"host": "127.0.0.1", "seq": i}} if i in losses else
                {"resp": {"host": "127.0.0.1", "seq": i, "size": 72, "rtt": 0.1 + i / 10}},
            ) + "\n").encode()
            for i in sequences
        ]
        if diagnostic is not None:
            lines.insert(0, diagnostic)
        replies = 3 - len(losses)
        if summary is None:
            summary = (json.dumps({"summary": {
                "host": "127.0.0.1", "xmt": 3, "rcv": replies, "loss": 100 * (3 - replies) // 3,
            }}) + "\n").encode()
        lines.append(summary)

        class Child:
            def records(self):
                for line in lines:
                    yield line, _RAW_TIME, 100

            def finish(self):
                return status

        return runner._BoundedQuickPingOwner(start, slots).run(lambda *_: Child(), allow_unreachable=True)

    return facts, authority, tasks, history, paths, render_proof


def _head_task(tasks):
    with sqlite3.connect(tasks.as_uri() + "?mode=ro", uri=True) as db:
        state = db.execute("SELECT state FROM tasks").fetchone()
    db.close()
    return state


def _quick_ping_terminal_snapshot(history, task_id):
    with closing(sqlite3.connect(history)) as db:
        facts = db.execute(
            "SELECT count(*) FROM quick_ping_facts WHERE task_id=?", (task_id,),
        ).fetchone()[0]
        witnesses = db.execute(
            "SELECT count(*) FROM quick_ping_completion_evidence WHERE task_id=?", (task_id,),
        ).fetchone()[0]
        index = db.execute(
            "SELECT operation,outcome,fact_count FROM collection_history_index WHERE task_id=?", (task_id,),
        ).fetchone()
    return facts, witnesses, index


def test_formal_quick_ping_facts_written_and_read_back_before_terminal(facts_trial):
    facts, authority, tasks, history, _paths, proof = facts_trial
    run = proof()
    root = authority.start.scope.reservation.enrollment.root
    before = _snapshot(root)
    assert facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id) == 3
    assert _head_task(tasks) == ("COMPLETED",)
    with sqlite3.connect(history.as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT session_id,probe_sequence,site_id,task_id,source_id,generation_id,device_id,address_id,role,launch_id "
            "FROM quick_ping_facts ORDER BY probe_sequence",
        ).fetchall()
    db.close()
    assert rows == [(1, index, 8, 1, 7, 2, 11, 22, "BACKUP", "a" * 32) for index in range(3)]
    after = _snapshot(root)
    assert {path for path, value in after.items() if before.get(path) != value} == {
        tasks.relative_to(root), history.relative_to(root),
    }
    with pytest.raises(ValueError, match="claimed task"):
        facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id)
    assert _snapshot(root) == after


@pytest.mark.parametrize(("losses", "status"), [((1,), 0), ((0, 1, 2), 1)])
def test_formal_quick_ping_completed_loss_has_verified_raw_and_no_invented_rtt(facts_trial, losses, status):
    facts, authority, tasks, history, _paths, proof = facts_trial
    order = (2, 0, 1)
    run = proof(losses=losses, status=status, sequences=order)
    assert facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id) == 3
    assert _head_task(tasks) == ("COMPLETED",)
    with sqlite3.connect(history.as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT probe_sequence,outcome,rtt_ms,receipt_sha256 FROM quick_ping_facts ORDER BY probe_sequence",
        ).fetchall()
    db.close()
    assert [(seq, outcome, rtt is None, digest) for seq, outcome, rtt, digest in rows] == [
        (seq, "NO_REPLY" if seq in losses else "REPLY", seq in losses,
         run.receipts[order.index(seq)].receipt_sha256)
        for seq in range(3)
    ]


@pytest.mark.parametrize("arguments", [
    {"losses": (0, 1, 2), "status": 0},
    {"losses": (1,), "status": 1},
    {"status": 1, "sequences": (0, 0, 2)},
    {"losses": (0, 1, 2), "status": 1, "sequences": (0, 1)},
    {"losses": (0, 1, 2), "status": 1, "diagnostic": b"sendto: network error\n"},
    {"losses": (1,), "summary": b'{"summary":{"host":"127.0.0.1","xmt":3,"rcv":2,"loss":0}}\n'},
])
def test_formal_quick_ping_rejects_ambiguous_loss_without_writing_facts(facts_trial, arguments):
    facts, authority, tasks, history, _paths, proof = facts_trial
    run = proof(**arguments)
    before = history.read_bytes()
    with pytest.raises(ValueError):
        facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id)
    assert history.read_bytes() == before
    assert _head_task(tasks) == ("DISPATCH_CLAIMED",)


@pytest.mark.parametrize("status", [-1, 2, 4])
def test_formal_quick_ping_other_exits_remain_failures_without_history(facts_trial, status):
    _facts, _authority, tasks, history, _paths, proof = facts_trial
    before = history.read_bytes()
    with pytest.raises(RuntimeError, match="natural-exit Raw evidence"):
        proof(losses=(0, 1, 2), status=status)
    assert history.read_bytes() == before
    assert _head_task(tasks) == ("DISPATCH_CLAIMED",)


def test_desktop_rejects_prior_v2_history_without_schema_before_spawn(facts_trial, monkeypatch):
    from netconsole.backend import electron_integer_quick_ping as desktop

    _facts, authority, tasks, history, _paths, _proof = facts_trial

    class Adapter:
        def __init__(self, *_args):
            pass

        def run(self):
            pytest.fail("missing History schema must be rejected before child execution")

    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(desktop, "WindowsDesktopQuickPingAdapter", Adapter)
    with sqlite3.connect(history) as db:
        db.execute("DROP TABLE quick_ping_facts")
    db.close()
    root = authority.start.scope.reservation.enrollment.root
    before = _snapshot(root)
    with pytest.raises(ValueError, match="existing data was not upgraded"):
        desktop.IntegerQuickPingDesktopApplication(authority).run()
    assert _snapshot(root) == before
    assert _head_task(tasks) == ("ADMITTED",)


def test_published_quick_ping_cold_read_never_spawns_or_writes(facts_trial):
    facts, authority, tasks, _history, _paths, proof = facts_trial
    run = proof(losses=(1,))
    with pytest.raises(ValueError, match="exact completed task"):
        facts.read_published_quick_ping_facts(authority)
    facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id)
    # Current Static may have changed since the durable admission was consumed.
    with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
        db.execute("UPDATE devices SET retired=1 WHERE device_id=11")
    db.close()
    root = authority.start.scope.reservation.enrollment.root
    before = _snapshot(root)
    facts_once = facts.read_published_quick_ping_facts(authority)
    assert [(fact.probe_sequence, fact.outcome, fact.rtt_ms is None) for fact in facts_once] == [
        (0, "REPLY", False), (1, "NO_REPLY", True), (2, "REPLY", False),
    ]
    assert facts_once == facts.read_published_quick_ping_facts(authority)
    assert [fact.receipt_sha256 for fact in facts_once] == [receipt.receipt_sha256 for receipt in run.receipts[:3]]
    with pytest.raises(ValueError, match="approved scope"):
        facts.read_published_quick_ping_facts(replace(authority, launch_id="b" * 32))
    assert _snapshot(root) == before


@pytest.mark.parametrize("tamper", ["missing", "mixed-run", "wrong-task"])
def test_published_quick_ping_cold_read_fails_closed_after_history_change(facts_trial, tamper):
    facts, authority, _tasks, history, _paths, proof = facts_trial
    facts.publish_completed_quick_ping_facts(authority, proof(), current_launch_id=authority.launch_id)
    with sqlite3.connect(history) as db:
        if tamper == "missing":
            db.execute("DELETE FROM quick_ping_facts WHERE probe_sequence=0")
        elif tamper == "mixed-run":
            db.execute("UPDATE quick_ping_facts SET run_sha256=? WHERE probe_sequence=0", ("f" * 64,))
        else:
            db.execute("UPDATE quick_ping_facts SET task_id=2 WHERE probe_sequence=0")
    db.close()
    root = authority.start.scope.reservation.enrollment.root
    before = _snapshot(root)
    with pytest.raises(ValueError):
        facts.read_published_quick_ping_facts(authority)
    assert _snapshot(root) == before


def test_abandon_cannot_change_a_committed_history_run(facts_trial):
    facts, approval, tasks, _history, _paths, proof = facts_trial
    run = proof()
    facts.publish_completed_quick_ping_facts(approval, run, current_launch_id=approval.launch_id)
    scope = approval.start.scope
    preparation = facts.TrustedQuickPingPreparationApproval(
        scope, (b"s" * 16).hex(), approval.history_file_id, approval.start.approved_address,
    )
    root = scope.reservation.enrollment.root
    before = _snapshot(root)
    with pytest.raises(ValueError, match="exact unclaimed"):
        facts.abandon_persistent_quick_ping_preparation(preparation, run.claim.admitted)
    assert _snapshot(root) == before and _head_task(tasks) == ("COMPLETED",)


def _completed_history_approval(facts, execution, completion):
    scope = execution.start.scope
    return facts.TrustedQuickPingCompletedReadApproval(
        scope.reservation, (b"s" * 16).hex(), scope.tasks_file_id, execution.history_file_id,
        scope.approved_request, completion.admitted, completion.launch_id, completion.facts_sha256,
    )


def test_formal_desktop_run_returns_exact_completion_after_commit(facts_trial, monkeypatch):
    from netconsole.backend import electron_integer_quick_ping as desktop

    facts, execution, tasks, _history, _paths, proof = facts_trial
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    calls = []

    def run():
        calls.append("native-owner")
        return proof(losses=(1,))

    monkeypatch.setattr(desktop, "WindowsDesktopQuickPingAdapter", lambda *_: SimpleNamespace(run=run))
    result = desktop.IntegerQuickPingDesktopApplication(execution).run_verified()
    assert calls == ["native-owner"] and _head_task(tasks) == ("COMPLETED",)
    assert result.admitted == execution.start.approved_admission
    assert result.launch_id == execution.launch_id and result.probes == 3
    approved = _completed_history_approval(facts, execution, result)
    assert facts.read_completed_quick_ping_history(approved)[1].outcome == "NO_REPLY"
    with pytest.raises(ValueError, match="approved Facts digest"):
        facts.read_completed_quick_ping_history(replace(approved, expected_facts_sha256="f" * 64))


@pytest.mark.parametrize("lock_outcome", ["released", "held", "proof_changed"])
def test_formal_desktop_quick_ping_retries_exact_terminal_after_real_sqlite_busy(facts_trial, monkeypatch, lock_outcome):
    from netconsole.backend import electron_integer_quick_ping as desktop

    facts, execution, tasks, history, paths, proof = facts_trial
    raw_files = paths[1:]
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    captures = []
    attempts = []
    saved_history = []
    modified_history = []
    saved_raw = []
    original_publish = facts._publish_verified_facts
    original_terminal = facts._mark_quick_ping_complete

    def capture():
        run = proof(losses=(1,))
        captures.append(run)
        saved_raw.extend(path.read_bytes() for path in raw_files)
        return run

    with closing(sqlite3.connect(tasks.as_uri() + "?mode=ro", uri=True, isolation_level=None)) as reader:
        def publish_then_hold_reader(*args, **kwargs):
            original_publish(*args, **kwargs)
            saved_history.append(history.read_bytes())
            reader.execute("BEGIN")
            assert reader.execute("SELECT state FROM tasks").fetchone() == ("DISPATCH_CLAIMED",)

        def terminal(*args):
            attempts.append(args[1])
            try:
                return original_terminal(*args)
            except sqlite3.OperationalError as error:
                assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
                if lock_outcome != "held":
                    reader.rollback()
                if lock_outcome == "proof_changed":
                    new_proof = b'{"fixture":"replaced"}'
                    with closing(sqlite3.connect(history)) as db, db:
                        db.execute("UPDATE quick_ping_completion_evidence SET proof=?,proof_sha256=?",
                                   (new_proof, hashlib.sha256(new_proof).hexdigest()))
                    modified_history.append(history.read_bytes())
                raise

        monkeypatch.setattr(desktop, "WindowsDesktopQuickPingAdapter", lambda *_: SimpleNamespace(run=capture))
        monkeypatch.setattr(facts, "_publish_verified_facts", publish_then_hold_reader)
        monkeypatch.setattr(facts, "_mark_quick_ping_complete", terminal)
        app = desktop.IntegerQuickPingDesktopApplication(execution)
        if lock_outcome == "held":
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                app.run_verified()
        elif lock_outcome == "proof_changed":
            with pytest.raises(ValueError, match="committed History changed"):
                app.run_verified()
        else:
            completed = app.run_verified()
            assert (completed.admitted, completed.launch_id, completed.probes) == (
                execution.start.approved_admission, execution.launch_id, 3,
            )

    assert len(captures) == 1
    assert len(attempts) == (1 if lock_outcome == "proof_changed" else 2)
    assert all(claim is captures[0].claim for claim in attempts)
    assert len(saved_history) == 1
    if lock_outcome == "proof_changed":
        assert modified_history == [history.read_bytes()]
    elif lock_outcome == "held":
        assert saved_history == [history.read_bytes()]
    assert saved_raw == [path.read_bytes() for path in raw_files]
    assert _head_task(tasks) == (("COMPLETED" if lock_outcome == "released" else "DISPATCH_CLAIMED"),)
    assert _quick_ping_terminal_snapshot(history, execution.start.approved_admission.task_id) == (
        3, 1, ("QUICK_PING", "OBSERVED", 3) if lock_outcome == "released" else None,
    )


@pytest.mark.parametrize("lock_outcome", ["released", "held", "extended_released", "extended_held", "unclassified", "target_changed"])
def test_formal_quick_ping_retries_first_history_commit_after_real_sqlite_busy(facts_trial, monkeypatch, lock_outcome):
    facts, execution, tasks, history, paths, capture = facts_trial
    run = capture(losses=(1,))
    original_raw = [path.read_bytes() for path in paths[1:]]
    before = history.read_bytes()
    attempts = []
    waits = []
    publish = facts._publish_verified_facts

    def track_publish(site, path, session, rows, *, proof):
        attempts.append((session, rows, proof))
        try:
            return publish(site, path, session, rows, proof=proof)
        except sqlite3.OperationalError as error:
            assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
            if lock_outcome in {"extended_released", "extended_held", "unclassified"}:
                classified = sqlite3.OperationalError(str(error))
                classified.sqlite_errorcode = (
                    sqlite3.SQLITE_ERROR if lock_outcome == "unclassified" else sqlite3.SQLITE_BUSY_TIMEOUT
                )
                raise classified from error
            raise

    with closing(sqlite3.connect(history.as_uri() + "?mode=ro", uri=True, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM quick_ping_facts").fetchone() == (0,)

        def wait_for_reader(seconds):
            waits.append(seconds)
            assert _head_task(tasks) == ("DISPATCH_CLAIMED",)
            assert reader.execute("SELECT count(*) FROM quick_ping_facts").fetchone() == (0,)
            assert reader.execute("SELECT count(*) FROM quick_ping_completion_evidence").fetchone() == (0,)
            if lock_outcome not in {"held", "extended_held"}:
                reader.rollback()
            if lock_outcome == "target_changed":
                with closing(sqlite3.connect(tasks.parent / "static.sqlite3")) as db, db:
                    db.execute("UPDATE management_addresses SET address='127.0.0.2' WHERE address_id=22")

        monkeypatch.setattr(facts, "_publish_verified_facts", track_publish)
        monkeypatch.setattr(facts, "sleep", wait_for_reader)
        if lock_outcome in {"released", "extended_released"}:
            complete = facts.publish_verified_quick_ping_completion(execution, run, current_launch_id=execution.launch_id)
            approved = _completed_history_approval(facts, execution, complete)
            assert [probe.outcome for probe in facts.read_completed_quick_ping_history(approved)] == [
                "REPLY", "NO_REPLY", "REPLY",
            ]
            assert _head_task(tasks) == ("COMPLETED",)
        else:
            changed = lock_outcome == "target_changed"
            expected = ValueError if changed else sqlite3.OperationalError
            message = "Raw target is not current" if changed else "database is locked"
            with pytest.raises(expected, match=message) as error:
                facts.publish_verified_quick_ping_completion(execution, run, current_launch_id=execution.launch_id)
            if lock_outcome == "held":
                assert error.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
            elif lock_outcome == "extended_held":
                assert error.value.sqlite_errorcode == sqlite3.SQLITE_BUSY_TIMEOUT
            elif lock_outcome == "unclassified":
                assert error.value.sqlite_errorcode == sqlite3.SQLITE_ERROR
            assert _head_task(tasks) == ("DISPATCH_CLAIMED",)
            assert history.read_bytes() == before

    assert waits == ([] if lock_outcome == "unclassified" else [0.05])
    assert len(attempts) == (1 if lock_outcome in {"target_changed", "unclassified"} else 2)
    assert all(attempt == attempts[0] for attempt in attempts)
    assert original_raw == [path.read_bytes() for path in paths[1:]]


def test_prior_read_consumes_independent_evidence_without_execution_or_raw(facts_trial, monkeypatch):
    facts, execution, tasks, _history, _paths, proof = facts_trial
    completion = facts.publish_verified_quick_ping_completion(
        execution, proof(losses=(1,)), current_launch_id=execution.launch_id,
    )
    assert completion.probes == 3
    approved = _completed_history_approval(facts, execution, completion)
    root = execution.start.scope.reservation.enrollment.root
    (tasks.parent / "raw" / "quick_ping").rename(tasks.parent / "archive" / "quick_ping")
    monkeypatch.setattr(facts, "_cold_verified_slot", lambda *_a, **_k: pytest.fail("prior read reopened Raw"))
    before = _snapshot(root)
    rows = facts.read_completed_quick_ping_history(approved)
    assert len(rows) == 3 and rows[1].outcome == "NO_REPLY" and rows[1].rtt_ms is None
    assert not hasattr(approved, "start") and not hasattr(approved, "slots")
    with pytest.raises(PermissionError, match="independent"):
        facts.read_completed_quick_ping_history(execution)
    for altered, error in (
        (replace(approved, prior_launch_id="b" * 32), "approved scope"),
        (replace(approved, static_file_id="b" * 32), "Static file"),
        (replace(approved, history_file_id="b" * 32), "History differs"),
        (replace(approved, admitted=replace(approved.admitted, session_id=2)), "completed task"),
    ):
        with pytest.raises(ValueError, match=error):
            facts.read_completed_quick_ping_history(altered)
    assert _snapshot(root) == before


@pytest.mark.parametrize("change", ["rtt", "receive-time"])
def test_prior_read_detects_changed_rows_even_with_identical_raw_digests(facts_trial, change):
    facts, execution, _tasks, history, _paths, proof = facts_trial
    completion = facts.publish_verified_quick_ping_completion(execution, proof(), current_launch_id=execution.launch_id)
    approved = _completed_history_approval(facts, execution, completion)
    with sqlite3.connect(history) as db:
        before = db.execute("SELECT receipt_sha256,run_sha256 FROM quick_ping_facts ORDER BY probe_sequence").fetchall()
        if change == "rtt":
            db.execute("UPDATE quick_ping_facts SET rtt_ms=1.5 WHERE probe_sequence=0")
        else:
            db.execute("UPDATE quick_ping_facts SET received_at='2026-12-21T12:34:56.789+00:00' WHERE probe_sequence=0")
        after = db.execute("SELECT receipt_sha256,run_sha256 FROM quick_ping_facts ORDER BY probe_sequence").fetchall()
    db.close()
    assert before == after
    with pytest.raises(ValueError, match="independently approved Facts digest"):
        facts.read_completed_quick_ping_history(approved)


def test_no_completion_witness_before_verified_terminal_commit(facts_trial, monkeypatch):
    facts, execution, tasks, history, _paths, proof = facts_trial
    run = proof()
    with monkeypatch.context() as patch:
        def fail_terminal(*_args):
            raise sqlite3.OperationalError("simulated pre-commit terminal failure")
        patch.setattr(facts, "_mark_quick_ping_complete", fail_terminal)
        with pytest.raises(sqlite3.OperationalError, match="terminal failure"):
            facts.publish_verified_quick_ping_completion(execution, run, current_launch_id=execution.launch_id)
    assert _head_task(tasks) == ("DISPATCH_CLAIMED",)
    assert _quick_ping_terminal_snapshot(history, execution.start.approved_admission.task_id) == (3, 1, None)
    completion = facts.publish_verified_quick_ping_completion(execution, run, current_launch_id=execution.launch_id)
    assert _quick_ping_terminal_snapshot(history, execution.start.approved_admission.task_id) == (
        3, 1, ("QUICK_PING", "OBSERVED", 3),
    )
    assert _head_task(tasks) == ("COMPLETED",)
    assert len(facts.read_completed_quick_ping_history(_completed_history_approval(facts, execution, completion))) == 3


@pytest.mark.parametrize("lock_outcome", ["released", "held", "proof_changed"])
def test_cold_quick_ping_recovery_retries_terminal_after_real_sqlite_busy(facts_trial, monkeypatch, lock_outcome):
    facts, execution, tasks, history, paths, capture = facts_trial
    run = capture(losses=(1,))
    target = run.claim.approved_target
    scope = execution.start.scope

    def interrupt_terminal(*_args):
        raise sqlite3.OperationalError("simulated interruption after History commit")

    with monkeypatch.context() as patch:
        patch.setattr(facts, "_mark_quick_ping_complete", interrupt_terminal)
        with pytest.raises(sqlite3.OperationalError, match="after History commit"):
            facts.publish_verified_quick_ping_completion(execution, run, current_launch_id=execution.launch_id)

    raw = {path: path.read_bytes() for path in paths[1:]}
    expected_history = history.read_bytes()
    attempts = []
    waits = []
    mark_complete = facts._mark_exact_quick_ping_complete

    def record_attempt(*args):
        try:
            mark_complete(*args)
        except sqlite3.OperationalError as error:
            assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
            attempts.append("busy")
            raise
        attempts.append("committed")

    with closing(sqlite3.connect(tasks.as_uri() + "?mode=ro", uri=True, isolation_level=None)) as reader:
        def wait_for_reader(seconds):
            nonlocal expected_history
            waits.append(seconds)
            assert attempts == ["busy"]
            if lock_outcome != "held":
                reader.rollback()
            if lock_outcome == "proof_changed":
                proof = b'{"fixture":"changed"}'
                with closing(sqlite3.connect(history)) as db, db:
                    db.execute("UPDATE quick_ping_completion_evidence SET proof=?,proof_sha256=?",
                               (proof, hashlib.sha256(proof).hexdigest()))
                expected_history = history.read_bytes()

        reader.execute("BEGIN")
        assert reader.execute("SELECT state FROM tasks").fetchone() == ("DISPATCH_CLAIMED",)
        monkeypatch.setattr(facts, "_mark_exact_quick_ping_complete", record_attempt)
        monkeypatch.setattr(facts, "sleep", wait_for_reader)
        with facts._held_quick_ping_history(scope.reservation, scope.tasks_file_id, execution.history_file_id,
                                           writer=True) as (site, root, _held, _history):
            selected = dict(source_id=target.source_id, generation_id=target.generation_id, current_launch_id="b" * 32)
            expected = (1, 0) if lock_outcome == "released" else (0, 1)
            assert facts.recover_local_quick_ping_completions(site, root, **selected) == expected
            if lock_outcome == "released":
                assert facts.recover_local_quick_ping_completions(site, root, **selected) == (0, 0)
                with ExitStack() as replay:
                    assert facts.read_enrolled_quick_ping_completion(
                        site, root, replay, task_id=run.claim.admitted.task_id,
                        session_id=run.claim.admitted.session_id, capture_launch_id=execution.launch_id,
                    )[0] == target

    assert waits == [0.05]
    assert attempts == {"released": ["busy", "committed"], "held": ["busy", "busy"],
                        "proof_changed": ["busy"]}[lock_outcome]
    assert _head_task(tasks) == (("COMPLETED" if lock_outcome == "released" else "DISPATCH_CLAIMED"),)
    assert history.read_bytes() == expected_history or lock_outcome == "released"
    assert _quick_ping_terminal_snapshot(history, run.claim.admitted.task_id) == (
        3, 1, ("QUICK_PING", "OBSERVED", 3) if lock_outcome == "released" else None,
    )
    assert {path: path.read_bytes() for path in raw} == raw


def test_scope_drift_between_history_and_tasks_commit_cannot_publish_completion(facts_trial, monkeypatch):
    facts, execution, tasks, history, _paths, proof = facts_trial
    run = proof()
    original = facts._publish_verified_facts

    def change_tasks_after_history(*args, **kwargs):
        original(*args, **kwargs)
        with sqlite3.connect(tasks) as db:
            db.execute("UPDATE sessions SET source_id=99")
        db.close()

    monkeypatch.setattr(facts, "_publish_verified_facts", change_tasks_after_history)
    with pytest.raises(ValueError, match="terminal state or scope changed"):
        facts.publish_verified_quick_ping_completion(execution, run, current_launch_id=execution.launch_id)
    assert _head_task(tasks) == ("DISPATCH_CLAIMED",)
    with sqlite3.connect(history) as db:
        assert db.execute("SELECT count(*) FROM quick_ping_facts").fetchone() == (3,)
    db.close()


def test_formal_quick_ping_facts_approval_accepts_a_real_target(facts_trial):
    facts, authority, _tasks, _history, _paths, _proof = facts_trial
    start = collector.TrustedQuickPingDispatchApproval(
        authority.start.scope, authority.start.approved_admission, "192.0.2.10",
    )
    slots = tuple(replace(slot, start=start) for slot in authority.slots)
    facts.TrustedQuickPingFactsApproval(start, authority.launch_id, authority.history_file_id, slots)


def test_formal_facts_exact_retry_only_if_terminal_failed(facts_trial, monkeypatch):
    facts, authority, tasks, history, _paths, proof = facts_trial
    run = proof()
    original = facts._mark_quick_ping_complete
    with monkeypatch.context() as patch:
        def fail_terminal(*_args):
            raise sqlite3.OperationalError("synthetic Tasks terminal failure")
        patch.setattr(facts, "_mark_quick_ping_complete", fail_terminal)
        with pytest.raises(sqlite3.OperationalError, match="terminal failure"):
            facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id)
    assert _head_task(tasks) == ("DISPATCH_CLAIMED",)
    assert _quick_ping_terminal_snapshot(history, authority.start.approved_admission.task_id) == (3, 1, None)
    assert facts._mark_quick_ping_complete is original
    assert facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id) == 3
    assert _head_task(tasks) == ("COMPLETED",)
    assert _quick_ping_terminal_snapshot(history, authority.start.approved_admission.task_id) == (
        3, 1, ("QUICK_PING", "OBSERVED", 3),
    )


@pytest.mark.parametrize("failure", ["summary", "raw", "launch", "tail", "schema", "forged"])
def test_incomplete_or_unapproved_facts_do_not_mark_terminal(facts_trial, failure):
    facts, authority, tasks, history, paths, proof = facts_trial
    run = proof(summary=b'{"summary":{"host":"127.0.0.1","xmt":3,"rcv":2}}\n' if failure == "summary" else None)
    launch = authority.launch_id
    if failure == "raw":
        paths[1].write_bytes(b"corrupt raw proof")
    if failure == "tail":
        paths[-2].write_bytes(b"unconfirmed tail")
    if failure == "launch":
        launch = "b" * 32
    if failure == "forged":
        run = replace(run)
    if failure == "schema":
        with sqlite3.connect(history) as db:
            db.execute("DROP TABLE quick_ping_facts")
        db.close()
    root = authority.start.scope.reservation.enrollment.root
    before = _snapshot(root)
    with pytest.raises(ValueError):
        facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=launch)
    assert _snapshot(root) == before
    assert _head_task(tasks) == ("DISPATCH_CLAIMED",)


def test_live_static_pages_during_exclusive_tasks_transaction(quick_ping, monkeypatch):
    """Linux uses an emulated Windows driver; SQLite locks and transaction are real."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from netconsole.repositories import v2_persistent_catalog as catalog
    from netconsole.repositories import v2_persistent_quick_ping_admission as writer
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.storage import v2_persistent_bootstrap

    approval, tasks, guard, opened, exclusive = quick_ping
    enrollment = approval.reservation.enrollment
    pin = collector.pin_persistent_windows_root
    monkeypatch.setattr(v2_persistent_bootstrap, "pin_persistent_windows_root", pin)
    with pin(enrollment.root) as root:
        monkeypatch.setattr(catalog, "_Win32", lambda: root.api)
        monkeypatch.setattr(catalog, "_PrivateCaptureAcl", lambda: root.acl)
        live = catalog.TrustedLiveStaticCatalogEnrollment(enrollment, (b"s" * 16).hex())
        begin, commit = Event(), Event()
        connect = sqlite3.connect

        class PausingTasksTransaction(sqlite3.Connection):
            def execute(self, sql, params=()):
                if sql.startswith("INSERT INTO quick_ping_admissions"):
                    assert self.in_transaction and exclusive == {guard}
                    assert tasks.with_name(tasks.name + "-journal").exists()
                    begin.set()
                    assert commit.wait(5), "reader never released bounded writer"
                return super().execute(sql, params)

        def connect_with_pause(database_uri, *args, **kwargs):
            if isinstance(database_uri, str) and database_uri.endswith("?mode=rw"):
                kwargs["factory"] = PausingTasksTransaction
            return connect(database_uri, *args, **kwargs)

        monkeypatch.setattr(writer.sqlite3, "connect", connect_with_pause)
        before = _snapshot(enrollment.root)
        with catalog.open_pinned_live_static_catalog_scope(live) as site, ThreadPoolExecutor(max_workers=1) as pool:
            assert tasks not in opened
            listed = IntegerCatalog(site)
            task = pool.submit(collector.admit_persistent_quick_ping, approval, approval.approved_request)
            try:
                assert begin.wait(5), "authorized Tasks transaction never reached precommit"
                # This page reads actual Static SQLite while the independent
                # Tasks rollback journal exists and the collector guard is held.
                assert listed.list_devices(limit=1).items[0].device_id == 11
                for domain in ("tasks", "dynamic", "history"):
                    with pytest.raises(ValueError, match="domain"):
                        site._open(domain)
                assert not task.done()
            finally:
                commit.set()
            assert task.result(timeout=5).task_id == 1
            assert not exclusive
            assert listed.list_devices(limit=1).items[0].device_id == 11
        with pytest.raises(ValueError, match="lease"):
            listed.list_devices(limit=1)
        difference = {
            path for path, value in _snapshot(enrollment.root).items() if before.get(path) != value
        }
        assert difference == {tasks.relative_to(enrollment.root)}
        with pytest.raises(ValueError, match="operator receipt"):
            with catalog.open_pinned_live_static_catalog_scope(replace(live, approved_static_file_id="b" * 32)):
                pytest.fail("replaced Static identity reached reader")


def test_product_current_tasks_reads_exact_persisted_state_without_mutation(facts_trial, monkeypatch):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as product_catalog
    from netconsole.backend.v2_persistent_quick_ping_history import TrustedQuickPingHistoryReader

    facts, approved, tasks, history, _paths, proof = facts_trial
    enrollment = approved.start.scope.reservation.enrollment
    revoked = False

    def revalidate():
        if revoked:
            raise PermissionError("synthetic revoked approval")
        return approved

    @contextmanager
    def scoped(value):
        assert value == enrollment
        yield SimpleNamespace(site_id=enrollment.site_id, active=lambda: True)

    monkeypatch.setattr(product_catalog, "open_pinned_catalog_scope", scoped)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    path = "/api/v2/integer/unattended/tasks"
    params = {"site_id": str(enrollment.site_id), "launch_id": approved.launch_id}
    root = enrollment.root

    with product_catalog.open_v2_persistent_catalog(
        enrollment, session_token=token, launch_id=approved.launch_id,
        quick_ping_history=TrustedQuickPingHistoryReader(approved, revalidate),
    ) as app, TestClient(app) as client:
        assert client.get(path, params=params).status_code == 401
        assert client.get(path, params=params | {"task_id": "999"}, headers=headers).status_code == 400
        assert client.get(path, params=params | {"launch_id": "b" * 32}, headers=headers).status_code == 409

        def read():
            previous = _snapshot(root)
            result = client.get(path, params=params, headers=headers)
            assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
            assert _snapshot(root) == previous
            return result.json()

        admitted = read()
        assert admitted["coverage"] == "CURRENT_HOST_BOUND_ONLY"
        assert admitted["other_runs"] == []
        assert admitted["quick_ping_task"] == {"status": "READ", "task": {
            "task_id": 1, "session_id": 1, "persisted_state": "ADMITTED",
            "fact_evidence": "NOT_COMPLETED", "verified_facts": None,
        }}
        run = proof()
        claimed = read()["quick_ping_task"]["task"]
        assert claimed["persisted_state"] == "DISPATCH_CLAIMED" and claimed["verified_facts"] is None
        facts.publish_completed_quick_ping_facts(approved, run, current_launch_id=approved.launch_id)
        completed = read()["quick_ping_task"]["task"]
        assert completed["persisted_state"] == "COMPLETED" and completed["verified_facts"] == 3
        assert completed["fact_evidence"] == "VERIFIED"
        with sqlite3.connect(history) as db:
            db.execute("DELETE FROM quick_ping_facts WHERE probe_sequence=0")
        db.close()
        damaged = read()["quick_ping_task"]["task"]
        assert damaged["persisted_state"] == "COMPLETED"  # DB assertion, not verified completion
        assert damaged["fact_evidence"] == "UNCONFIRMED" and damaged["verified_facts"] is None
        revoked = True
        assert read()["quick_ping_task"] == {"status": "NOT_AUTHORIZED", "task": None}
    assert _head_task(tasks) == ("COMPLETED",)


def test_bounded_stop_preserves_all_buffered_raw_without_claiming_completion(bounded_owner):
    from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import QuickPingStopped

    owner, _tasks, paths, writes, exclusive = bounded_owner
    records = (b'first\n', b'already accepted\r\n')

    class Child:
        stopped = False

        def request_stop(self):
            self.stopped = True

        def records(self):
            yield (records[0], _RAW_TIME, 100)
            assert owner.request_stop() and self.stopped
            yield (records[1], _RAW_TIME, 100)

        def finish(self):
            assert exclusive and writes == paths[1:]
            return -1

    with pytest.raises(QuickPingStopped):
        owner.run(lambda *_: Child())
    assert owner.received_count == 2 and not exclusive
    assert [paths[1].read_bytes(), paths[3].read_bytes()] == list(records)
    assert owner.release_after_confirmed_exit()


@pytest.mark.parametrize("mode", ["fresh", "peer", "interrupted", "additive", "completion-gap"])
def test_normal_product_quick_ping_selects_target_allocates_and_reads_durable_run(enrolled, monkeypatch, mode, tmp_path):
    """Selected-product HTTP with real SQLite and emulated native pins and fping."""
    from threading import Event
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_facts as facts, v2_persistent_quick_ping_raw as raw,
        v2_persistent_quick_ping_runner as runner, v2_persistent_quick_ping_raw_provision as provision,
        v2_persistent_quick_ping_native as native,
    )
    from netconsole.backend import v2_product_runtime_admission as runtime, v2_persistent_catalog as catalog
    from netconsole.backend import electron_integer_quick_ping as desktop
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.storage.v2_catalog_operator_receipt import (
        ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
    )

    reservation, leaf, guard, _, exclusive = enrolled
    enrollment = reservation.enrollment
    primary_before = None
    if mode == "additive":
        primary_path = enrollment.root / collector._ROOT_MARKER
        marker = json.loads(primary_path.read_bytes())
        marker["site_id"] = enrollment.site_id
        primary_raw = json.dumps(marker, sort_keys=True, separators=(",", ":")).encode()
        primary_path.write_bytes(primary_raw)
        primary_digest = hashlib.sha256(primary_raw).hexdigest()
        primary_before = _snapshot(leaf)
        leaf = enrollment.root / "9"
        leaf.mkdir()
        _build_integer_site(leaf, 9, include_formal_quick_ping=True, include_formal_syslog=True,
                            include_formal_heartbeat=True, include_formal_ac_mesh=True, include_formal_mr_mesh=True)
        guard = leaf / collector._GUARD
        guard.touch()
        secondary_marker = dict(marker, kind="netconsole-v2-site-ready", site_id=9,
                                primary_ready_marker_sha256=primary_digest)
        raw_marker = json.dumps(secondary_marker, sort_keys=True, separators=(",", ":")).encode()
        (leaf / ".netconsole-v2-site-ready").write_bytes(raw_marker)
        enrollment = replace(enrollment, site_id=9, approved_ready_marker_sha256=hashlib.sha256(raw_marker).hexdigest(),
                             primary_site_id=8, approved_primary_marker_sha256=primary_digest)
        reservation = collector.ApprovedV2CollectorReservation(enrollment, (b"q"*16).hex())
    tasks = leaf / "tasks.sqlite3"
    # Use the complete official fresh-site schema, not the older QP-only test fixture.
    full = tmp_path / "full-synthetic-site"
    full.mkdir()
    _build_integer_site(full, enrollment.site_id, include_formal_quick_ping=True,
                        include_formal_syslog=True, include_formal_heartbeat=True,
                        include_formal_ac_mesh=True, include_formal_mr_mesh=True)
    for domain in ("static", "dynamic", "tasks", "history"):
        (leaf / f"{domain}.sqlite3").write_bytes((full / f"{domain}.sqlite3").read_bytes())
    with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
        db.executescript("""
            INSERT INTO devices(device_id,name,kind) VALUES (11,'synthetic switch','switch'),(33,'second','switch'),(44,'synthetic AC','ac'),(55,'synthetic MR','mr');
            INSERT INTO management_addresses VALUES (21,11,'PRIMARY','192.0.2.1'),
                (22,11,'BACKUP','127.0.0.1'),(23,33,'PRIMARY','127.0.0.2'),(24,44,'PRIMARY','127.0.0.3'),(25,55,'PRIMARY','127.0.0.4');
        """)
        from netconsole.repositories.v2_integer_foundation import _DEVICE_METADATA_DDL
        db.execute(_DEVICE_METADATA_DDL.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
        db.execute("INSERT INTO device_metadata(device_id,vendor,source,updated_at_ns) VALUES (11,'H3C','USER_CONFIRMED',1),(33,'H3C','USER_CONFIRMED',1)")
        if mode == "peer":
            db.executescript("""
                INSERT INTO sources VALUES (7,'imported peer');
                INSERT INTO source_generations VALUES (7,1);
                INSERT INTO source_device_bindings VALUES (7,1,1,11);
            """)
    db.close()
    task_file_id = (b"t"*16).hex()
    identities = {guard: reservation.guard_file_id, tasks: task_file_id}
    volume = int(enrollment.approved_root_volume_id, 16)

    class Driver:
        def open_checked(self, path, stack, *, directory, read_control, raw_writer=False,
                         snapshot_reader=False, pinned_index=False):
            if not path.exists():
                raise FileNotFoundError(path)
            assert directory == path.is_dir() and not path.is_symlink()
            if raw_writer and path == guard:
                if guard in exclusive:
                    raise PermissionError("native guard busy")
                exclusive.add(guard)
                stack.callback(exclusive.remove, guard)
            identity = identities.setdefault(path, hashlib.sha256(str(path).encode()).hexdigest()[:32])
            return path, SimpleNamespace(volume=volume, file_id=bytes.fromhex(identity))

        def create_empty_raw_slot(self, path, stack):
            path.touch(exist_ok=False)
            identities[path] = hashlib.sha256(f"{path}:{len(identities)}".encode()).hexdigest()[:32]
            return self.open_checked(path, stack, directory=False, read_control=True)

        def snapshot_length(self, path, limit):
            size = path.stat().st_size
            if size > limit:
                raise ValueError("native length bound")
            return size

        def read_snapshot(self, path, length):
            return path.read_bytes()[:length]

        def snapshot_chunks(self, path, length):
            yield self.read_snapshot(path, length)

        def rewind(self, _path):
            pass

    @contextmanager
    def pin(path):
        assert path == enrollment.root
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id,
                              file_id=enrollment.approved_root_file_id)

    for module in (runtime, collector, facts, runner, provision, raw):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(provision, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(raw, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)

    from netconsole.backend import v2_product_local_source as source_profile
    from netconsole.backend import v2_product_runtime_resident_plan as resident_plan
    from netconsole.storage import v2_catalog_operator_receipt as controls
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    control = tmp_path / "synthetic-operator-control"
    control.mkdir()
    @contextmanager
    def protected(path):
        assert path == control
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id, file_id="c"*32,canonical_root=control)
    monkeypatch.setattr(source_profile, "_protected_profile", protected)
    monkeypatch.setattr(resident_plan, "_protected_profile", protected)
    monkeypatch.setattr(source_profile, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    # This Driver returns Paths, not Win32 HANDLEs. Keep proof creation and
    # identity/readback checks real while emulating only the native byte write.
    from netconsole.backend import v2_product_runtime_heartbeat as heartbeat_proof
    monkeypatch.setattr(heartbeat_proof, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(control, enrollment.approved_root_volume_id, "c"*32), enrollment.site_id,
        additive=mode == "additive",
    )
    receipt = ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id, enrollment.site_id,
        3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
        enrollment.primary_site_id, enrollment.approved_primary_marker_sha256,
    )
    monkeypatch.setattr(runtime, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
    launch = "a"*32
    if mode == "additive":
        from netconsole.backend import v2_product_native_launch as launch_module, v2_product_launch_rotation as rotation
        monkeypatch.setattr(launch_module, "_protected_profile", protected)
        monkeypatch.setattr(launch_module, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
        monkeypatch.setattr(launch_module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
        monkeypatch.setattr(rotation, "_protected_profile", protected)
        monkeypatch.setattr(rotation, "pin_persistent_windows_root", pin)
        monkeypatch.setattr(rotation, "_write_marker_handle", lambda path, data: path.write_bytes(data))
        launch = rotation.stage_first_additive_runtime_launch(selection, receipt)
        assert launch_module.consume_product_native_launch(selection, receipt) == launch
        assert launch_module.consume_product_native_launch(selection, receipt) is None
    owned = runtime.ProductRuntimeAdmission(selection, receipt, launch)

    # Distinct owners on one authenticated runtime share only the physical
    # site reservation. Another independently constructed reservation and
    # stopped maintenance are excluded until the last owner leaves.
    from concurrent.futures import ThreadPoolExecutor
    with owned.hold_site() as (first, _, __):
        entered, release, reading, read_done = Event(), Event(), Event(), Event()
        def second_owner():
            with owned.hold_site() as (second, _, __):
                assert second.runtime_shared and first._transaction_gate is second._transaction_gate
                entered.set()
                assert release.wait(5)
                reading.set()
                with second.transaction_guard(), closing(second._open("tasks")) as db:
                    assert db.execute("SELECT version FROM site_meta").fetchall() == [(3,)]
                read_done.set()
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(second_owner)
            try:
                assert entered.wait(5)
                assert exclusive == {guard} and not owned.collector_guard_drained
                with pytest.raises(PermissionError):
                    with owned.hold_site(exclusive=True):
                        pass
                with pytest.raises(PermissionError):
                    with runtime.ProductRuntimeAdmission(selection, receipt, launch).hold_site():
                        pass
                with pytest.raises(PermissionError):
                    with owned.hold_site(static_write=True):
                        pass
                # Exercise actual rollback-journal work under the same gate;
                # the already-pinned peer may not read a partial transaction.
                from netconsole.repositories.v2_persistent_quick_ping_admission import _admission_transaction
                with _admission_transaction(first) as db:
                    db.execute("UPDATE site_meta SET version=version+1")
                    release.set()
                    assert reading.wait(5)
                    assert not read_done.is_set()
                    db.execute("UPDATE site_meta SET version=version-1")
            finally:
                release.set()
            future.result(timeout=5)
            assert read_done.is_set()
        assert exclusive == {guard} and not owned.collector_guard_drained
    assert not exclusive and owned.collector_guard_drained
    with owned.hold_site(exclusive=True):
        assert exclusive == {guard}

    @contextmanager
    def live(candidate, *, hold_files=True):
        assert candidate == owned.live_static_enrollment and not hold_files
        closed = Event()
        try:
            yield _ReadOnlySite(tasks.parent, enrollment.site_id, closed, ("static",))
        finally:
            closed.set()

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live)
    spawned = []
    block_capture,child_entered,child_stopped,unconfirmed_exit=Event(),Event(),Event(),Event()
    parallel_entered = Event()
    individual_mode,individual_release,individual_stopped=Event(),Event(),Event()
    overlap_qp, overlap_entered, overlap_release = Event(), Event(), Event()
    rolling_mode,slow_entered,slow_release,refill_entered=Event(),Event(),Event(),Event()
    from threading import Lock
    active_targets, target_lock = set(), Lock()

    class Child:
        def __init__(self, target):
            self.target = target
            self.own_stop=Event()

        def records(self):
            for i in range(3):
                yield (json.dumps({"resp": {"host": self.target, "seq": i, "size": 72, "rtt": .1}}) + "\n").encode(), _RAW_TIME, 100
                if rolling_mode.is_set() and i == 0:
                    if self.target=="127.0.0.2":
                        slow_entered.set()
                        assert slow_release.wait(5)
                    elif self.target=="192.0.2.1":refill_entered.set()
                if overlap_qp.is_set() and i == 0:
                    overlap_entered.set()
                    assert overlap_release.wait(4)
                if individual_mode.is_set() and i==0:
                    with target_lock:
                        active_targets.add(self.target)
                        if len(active_targets)==2:parallel_entered.set()
                    if self.target=="127.0.0.1":
                        assert self.own_stop.wait(4);individual_stopped.set();return
                    assert individual_release.wait(4)
                    assert not self.own_stop.is_set()
                if block_capture.is_set():
                    child_entered.set()
                    with target_lock:
                        active_targets.add(self.target)
                        if len(active_targets) == 2:
                            parallel_entered.set()
                    assert child_stopped.wait(3)
                    return
            yield (json.dumps({"summary": {"host": self.target, "xmt": 3, "rcv": 3, "loss": 0}}) + "\n").encode(), "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            self.own_stop.set()
            if not individual_mode.is_set():child_stopped.set()
        def finish(self):
            return None if unconfirmed_exit.is_set() else 0

    def spawn(target, count, elapsed):
        assert target in {"127.0.0.1","192.0.2.1","127.0.0.2","127.0.0.3"} and count == 4 and guard in exclusive
        spawned.append(target)
        return Child(target)

    monkeypatch.setattr(native, "_spawn_desktop", spawn)
    token = "a"*32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(enrollment.site_id), "launch_id": launch}
    base = "/api/v2/integer/quick-ping"
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=token, launch_id=launch, runtime_admission=owned,
        live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        ready = client.get("/api/v2/integer/ready", headers=headers).json()
        assert ready["quick_ping_runtime_admission"] is False
        assert ready["quick_ping_local_source_setup"] is True
        chosen = {"device_id": "11", "address_id": "22"}
        setup = "/api/v2/integer/runtime/local-source"
        assert client.post(setup, params=params, json=chosen).status_code == 401
        assert client.post(base + "/start", params=params, headers=headers, json=chosen).status_code == 403
        assert not spawned
        assert not (control / source_profile.profile_filename(enrollment.site_id)).exists()
        if mode == "interrupted":
            actual_finish = runtime.finish_profile

            def fail_finish(*_args):
                raise OSError("simulated interruption after SQLite commit")

            monkeypatch.setattr(runtime, "finish_profile", fail_finish)
            assert client.post(setup, params=params, headers=headers, json=chosen).status_code == 409
            assert client.post(base + "/start", params=params, headers=headers, json=chosen).status_code == 403
            monkeypatch.setattr(runtime, "finish_profile", actual_finish)
        response = client.post(setup, params=params, headers=headers, json=chosen)
        assert response.status_code == 200, response.text
        assert client.get("/api/v2/integer/ready", headers=headers).json()["quick_ping_runtime_admission"] is True
        assert client.post(setup, params=params, headers=headers, json=chosen).status_code == 409
        from netconsole.backend import v2_persistent_collection_admission as disk_budget
        actual_disk_usage = disk_budget.disk_usage
        def low_space(path):
            assert path == enrollment.root
            return SimpleNamespace(free=disk_budget._DISK_BUDGET.disk_reserve_bytes + disk_budget._RAW_BUDGET)
        monkeypatch.setattr(disk_budget, "disk_usage", low_space)
        try:
            status = client.get("/api/v2/integer/ready", headers=headers).json()["collection_disk_resources"]
            assert status["action"] == "STOP_CAPTURE" and status["reasons"] == ["DISK_RESERVE"]
            denied = client.post(base + "/start", params=params, headers=headers, json=chosen)
            assert denied.status_code == 503 and "RESOURCE_STOP" in denied.text
            batch = client.post(base + "/batch/start", params=params, headers=headers, json={"targets":[chosen]}).json()
            assert batch["status"] == "partial" and batch["items"][0]["admission"] == "RESOURCE_STOP"
            assert batch["items"][0]["task_id"] is None
            assert not spawned
        finally:
            monkeypatch.setattr(disk_budget, "disk_usage", actual_disk_usage)
        # Another machine's matching peer binding cannot override local provenance.
        local_source = 8 if mode == "peer" else 1
        with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
            if mode != "peer":
                db.executescript("""
                    INSERT INTO sources VALUES (7,'imported peer');
                    INSERT INTO source_generations VALUES (7,1);
                    INSERT INTO source_device_bindings VALUES (7,1,8,11),(7,1,9,33);
                """)
            else:
                db.execute("INSERT INTO source_device_bindings VALUES (7,1,9,33)")
        db.close()
        assert client.post(base + "/start", params=params, json=chosen).status_code == 401
        assert client.post(base + "/start", params=params, headers=headers, json={"device_id": "11", "address_id": "23"}).status_code == 403
        allocated = owned.allocate_target(33, 23)
        assert (allocated.source_id, allocated.local_device_id) == (local_source, 2)
        preview = client.get(base + "/target", params={**params, **chosen}, headers=headers)
        assert preview.json()["role"] == "BACKUP" and preview.json()["address"] == "127.0.0.1"
        assert not spawned
        ids = []
        for _ in range(2):
            result = client.post(base + "/start", params=params, headers=headers, json=chosen)
            assert result.status_code == 200, result.text
            body = result.json()
            assert body["status"] == "completed" and body["facts"] == 3
            ids.append((body["task_id"], body["session_id"]))
            exact = client.get(base + "/target", params=params, headers=headers).json()
            assert (exact["device_id"], exact["address_id"]) == (11, 22)
            query = {**params, "task_id": body["task_id"], "session_id": body["session_id"]}
            evidence = client.get(base + "/history", params=query, headers=headers)
            assert evidence.status_code == 200, evidence.text
            assert len(evidence.json()["facts"]) == 3
        assert ids == [(1, 1), (2, 2)]
        assert spawned == ["127.0.0.1", "127.0.0.1"]
        identities[tasks] = "d"*32
        assert client.post(base + "/start", params=params, headers=headers, json=chosen).status_code != 200
        assert len(spawned) == 2
        identities[tasks] = task_file_id
        if mode == "completion-gap":
            def fail_terminal(*_args):
                raise sqlite3.OperationalError("interrupted after committed History")

            with monkeypatch.context() as patch:
                patch.setattr(facts, "_mark_quick_ping_complete", fail_terminal)
                for _ in range(3):
                    failed = client.post(base + "/start", params=params, headers=headers, json=chosen)
                    assert failed.status_code != 200, failed.text
            assert len(spawned) == 5
    if mode == "completion-gap":
        history = leaf / "history.sqlite3"
        blocked_local_ids = tuple(range(100, 168))
        unrelated_ids = tuple(range(200, 330))
        with closing(sqlite3.connect(history)) as db, db:
            assert db.execute("SELECT session_id FROM quick_ping_completion_evidence ORDER BY session_id").fetchall() == [
                (1,), (2,), (3,), (4,), (5,),
            ]
            db.execute("DELETE FROM quick_ping_completion_evidence WHERE session_id=5")
            db.executemany(
                "INSERT INTO quick_ping_completion_evidence VALUES (?,?,?,?,?,?)",
                [(i, i, launch, "0" * 64, hashlib.sha256(b"{}").hexdigest(), b"{}") for i in blocked_local_ids[:36]],
            )
        bad_raw = leaf / "raw" / "quick_ping" / "task-4-session-4" / "1.raw"
        bad_raw.write_bytes(bad_raw.read_bytes() + b"x")
        with closing(sqlite3.connect(tasks)) as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id>2 ORDER BY task_id").fetchall() == [
                ("DISPATCH_CLAIMED",), ("DISPATCH_CLAIMED",), ("DISPATCH_CLAIMED",),
            ]
            with db:
                db.executemany(
                    "INSERT INTO tasks(task_id,state) VALUES (?,'DISPATCH_CLAIMED')",
                    [(i,) for i in blocked_local_ids + unrelated_ids],
                )
                db.executemany(
                    "INSERT INTO sessions(session_id,task_id,source_id,generation_id) VALUES (?,?,?,1)",
                    [(i, i, local_source) for i in blocked_local_ids] + [(i, i, 7) for i in unrelated_ids],
                )
                db.executemany(
                    "INSERT INTO quick_ping_admissions VALUES (?,?,11,22,'BACKUP')",
                    [(i, i) for i in blocked_local_ids + unrelated_ids],
                )
        before = _snapshot(leaf)
        runtime.ProductRuntimeAdmission(selection, receipt, launch)
        assert _snapshot(leaf) == before
        reopened = runtime.ProductRuntimeAdmission(selection, receipt, "b" * 32)
        with catalog.open_v2_persistent_catalog(
            enrollment, session_token=token, launch_id=reopened.launch_id, runtime_admission=reopened,
            live_static_enrollment=reopened.live_static_enrollment,
        ) as app, TestClient(app) as client:
            task_params = {"site_id": str(enrollment.site_id), "requested_launch_id": reopened.launch_id,
                           "operation": "QUICK_PING", "before_session_id": "6"}
            page = client.get("/api/v2/integer/tasks/history", params=task_params, headers=headers)
            assert page.status_code == 200, page.text
            states = {item["task_id"]: item["state"] for item in page.json()["items"]}
            assert {key: states[key] for key in (3, 4, 5)} == {
                3: "COMPLETED", 4: "DISPATCH_CLAIMED", 5: "DISPATCH_CLAIMED",
            }
            query = {**params, "launch_id": reopened.launch_id, "prior_launch_id": launch,
                     "task_id": "3", "session_id": "3"}
            result = client.get(base + "/history", params=query, headers=headers)
            assert result.status_code == 200, result.text
            assert len(result.json()["facts"]) == 3
        after = _snapshot(leaf)
        assert {key for key in before if before[key] != after[key]} == {
            tasks.relative_to(leaf), (leaf / "history.sqlite3").relative_to(leaf),
        }
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
            assert db.execute(
                "SELECT operation,outcome,fact_count FROM collection_history_index WHERE task_id=3",
            ).fetchall() == [("QUICK_PING", "OBSERVED", 3)]
        assert before.keys() == after.keys()
        with closing(sqlite3.connect(tasks)) as db:
            assert db.execute("SELECT COUNT(*) FROM tasks WHERE task_id>=100 AND state='DISPATCH_CLAIMED'").fetchone() == (
                len(blocked_local_ids) + len(unrelated_ids),
            )
        runtime.ProductRuntimeAdmission(selection, receipt, "c" * 32)
        assert _snapshot(leaf) == after and len(spawned) == 5 and not exclusive
        return
    with sqlite3.connect(tasks) as db:
        assert db.execute("SELECT state FROM tasks ORDER BY task_id").fetchall() == [("COMPLETED",), ("COMPLETED",)]
        assert db.execute("SELECT source_id,generation_id FROM sessions ORDER BY session_id").fetchall() == [(local_source,1),(local_source,1)]
    assert not exclusive
    if mode == "additive":
        launch_module.persist_product_native_launch_closed(selection, receipt, launch)
        assert (control / f"product-native-launch-{launch}-closed.proof").is_file()
        assert _snapshot(enrollment.root / "8") == primary_before
        assert (enrollment.root / collector._ROOT_MARKER).read_bytes() == primary_raw
        @contextmanager
        def rename_ticket(_control, path):
            if not path.is_file():
                raise FileNotFoundError(path)
            yield path, identities[path]

        def move_ticket(path, target):
            path.rename(target)
            identities[target] = identities.pop(path)

        monkeypatch.setattr(rotation, "_rename_ticket", rename_ticket)
        monkeypatch.setattr(rotation, "_move_ticket", move_ticket)
        next_launch = rotation.rotate_stopped_product_native_launch(selection, receipt)
        assert next_launch != launch
        assert launch_module.consume_product_native_launch(selection, receipt) == next_launch
        # Primary root marker drift must reject an otherwise valid additive
        # protected ticket / local source before native collection.
        primary_path.write_bytes(primary_raw + b" ")
        with pytest.raises(ValueError):
            runtime.ProductRuntimeAdmission(selection, receipt, next_launch)
        primary_path.write_bytes(primary_raw)
        reopened = runtime.ProductRuntimeAdmission(selection, receipt, next_launch)
        launch_module.persist_product_native_launch_closed(selection, receipt, next_launch)
    else:
        reopened = runtime.ProductRuntimeAdmission(selection, receipt, "b"*32)
    assert reopened.local_source_state() == "READY"
    assert reopened.resolve_target(33,23).source_id == local_source
    # A restarted real Catalog launch reopens the exact prior native run
    # without any staged prior-read grant or current-owner in-memory state.
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=token, launch_id=reopened.launch_id, runtime_admission=reopened,
        live_static_enrollment=reopened.live_static_enrollment,
    ) as app, TestClient(app) as client:
        query = {**params, "launch_id":reopened.launch_id, "prior_launch_id":launch,
                 "task_id":ids[0][0], "session_id":ids[0][1], "limit":3}
        assert client.get(base + "/history", params=query).status_code == 401
        response = client.get(base + "/history", params=query, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["evidence"] == "ENROLLED_TASKS_RAW_FACTS_RECONCILED"
        assert body["prior_launch_id"] == launch and body["target"]["approved_address"] == "127.0.0.1"
        assert len(body["facts"]) == 3 and not body["has_more"]
        assert client.get(base + "/history", params=query | {"session_id":ids[1][1]}, headers=headers).status_code == 403
        assert client.get(base + "/history", params=query | {"prior_launch_id":"e"*32}, headers=headers).status_code in {403,503}
        assert len(spawned) == 2
        # Distinct management address role is selected through the same
        # ordinary user-facing product endpoint, not fabricated row fixtures.
        primary = client.post(base + "/start", params=params | {"launch_id":reopened.launch_id},
                              headers=headers, json={"device_id":"11","address_id":"21"})
        assert primary.status_code == 200, primary.text
        endpoint = "/api/v2/integer/unattended/history/export"
        export_params = {"operation":"QUICK_PING", "site_id":params["site_id"],
                         "requested_launch_id":reopened.launch_id, "format":"json",
                         "device_id":"11", "address_id":"22", "role":"BACKUP",
                         "from_at":"2026-12-20T16:01:00.000Z", "before_at":"2026-12-20T16:01:02.000Z"}
        assert client.get(endpoint, params=export_params).status_code == 401
        response = client.get(endpoint, params=export_params, headers=headers)
        assert response.status_code == 200, response.text
        assert int(response.headers["content-length"]) == len(response.content)
        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.json()["summary"] == {"items":2,"facts":6,"complete_committed_range":True}
        assert all(item["target"]["role"] == "BACKUP" for item in response.json()["items"])
        session = ids[0][1]
        filtered = client.get(endpoint, params=export_params | {"collection_id":session}, headers=headers)
        assert filtered.status_code == 200, filtered.text
        assert filtered.json()["summary"] == {"items":1,"facts":3,"complete_committed_range":True}
        assert str(filtered.json()["items"][0]["task"]["session_id"]) == str(session)
        wrong_address = client.get(endpoint, params=export_params | {"collection_id":session, "address_id":"21", "role":"PRIMARY"}, headers=headers)
        assert wrong_address.status_code == 404, wrong_address.text
        assert "content-disposition" not in wrong_address.headers
        stale_role = client.get(endpoint, params=export_params | {"role":"PRIMARY"}, headers=headers)
        assert stale_role.status_code == 409, stale_role.text
        assert "所选管理地址角色已变化" in stale_role.json()["detail"]
        assert "content-disposition" not in stale_role.headers
        primary_export = client.get(endpoint, params=export_params | {"address_id":"21", "role":"PRIMARY"}, headers=headers)
        assert primary_export.status_code == 200
        assert primary_export.json()["summary"]["items"] == 1
        assert primary_export.json()["items"][0]["target"]["role"] == "PRIMARY"
        for bad in [{"address_id":"23"},{"before_at":"2026-12-20T16:01:01.000Z"},
                    {"requested_launch_id":"f"*32},{"address_id":"0"},{"device_id":"0"},
                    {"collection_id":"01"},{"collection_id":"9223372036854775808"}]:
            denied = client.get(endpoint, params=export_params | bad, headers=headers)
            assert denied.status_code in {400,403,409}, denied.text
            assert "content-disposition" not in denied.headers
    from netconsole.backend import v2_unattended_history_export as export
    import base64
    monkeypatch.setattr(export, "_ENROLLED_PAGE", 1)
    def export_target(address_id, **kwargs):
        selection = dict(operation="QUICK_PING",device_id=11,address_id=address_id,
                         role="BACKUP" if address_id == 22 else "PRIMARY",
                         from_at="2026-12-20T16:01:00.000Z",before_at="2026-12-20T16:01:02.000Z")
        selection.update(kwargs)
        with export.build_enrolled_unattended_history_export(reopened, **selection) as spool:
            return json.load(spool)
    backup = export_target(22)
    primary = export_target(21)
    assert backup["summary"] == {"items":2,"facts":6,"complete_committed_range":True}
    assert primary["summary"] == {"items":1,"facts":3,"complete_committed_range":True}
    for document, role, address_id, literal in [(backup,"BACKUP",22,"127.0.0.1"),(primary,"PRIMARY",21,"192.0.2.1")]:
        assert document["address_id"] == address_id
        for run in document["items"]:
            assert run["target"]["role"] == role and run["target"]["approved_address"] == literal
            assert len(run["facts"]) == 3 and len(run["raw"]) == 4
            assert all(fact["address_id"] == address_id and fact["role"] == role for fact in run["facts"])
            for fact in run["facts"]:
                assert fact["receipt_sha256"] in {hashlib.sha256(base64.b64decode(raw["receipt_base64"])).hexdigest()
                                                   for raw in run["raw"]}
            proof = base64.b64decode(run["completion_proof"]["payload_base64"])
            assert hashlib.sha256(proof).hexdigest() == run["completion_proof"]["sha256"]
    with pytest.raises(ValueError, match="截断 Quick Ping"):
        export_target(22,before_at="2026-12-20T16:01:01.000Z")
    with pytest.raises(PermissionError):
        export_target(23)
    native_raw = tasks.parent / "raw" / "quick_ping" / "task-2-session-2" / "1.raw"
    kept = native_raw.read_bytes()
    native_raw.write_bytes(kept+b"x")
    try:
        with pytest.raises(ValueError, match="receipt differs"):
            export_target(22)
    finally:
        native_raw.write_bytes(kept)
    assert export_target(22) == backup
    assert len(spawned) == 3
    if mode == "fresh":
        with catalog.open_v2_persistent_catalog(
            enrollment, session_token=token, launch_id=reopened.launch_id, runtime_admission=reopened,
            live_static_enrollment=reopened.live_static_enrollment,
        ) as app, TestClient(app) as client:
            from threading import Thread
            batch_params={**params,"launch_id":reopened.launch_id}
            batch_path=base+"/batch"
            q={"device_id":"11","address_id":"22"};other_q={"device_id":"33","address_id":"23"}
            assert client.post(batch_path+"/start",params=batch_params,json={"targets":[q,other_q]}).status_code==401
            response=client.post(batch_path+"/start",params=batch_params,headers=headers,json={"targets":[q,other_q]})
            assert response.status_code==200,response.text
            result=response.json()
            assert result["status"]=="completed" and sorted(r["task_id"] for r in result["items"])==[4,5]
            assert client.get(batch_path+"/status",params=batch_params,headers=headers).json()==result
            for item in result["items"]:
                read=client.get(batch_path+"/history",params={**batch_params,"task_id":item["task_id"],"session_id":item["session_id"]},headers=headers)
                assert read.status_code==200,read.text
                assert len(read.json()["facts"])==3 and read.json()["target"]["device_id"]==item["device_id"]
            block_capture.set()
            final_http=[]
            running=Thread(target=lambda:final_http.append(client.post(batch_path+"/start",params=batch_params,headers=headers,json={"targets":[q,other_q]})))
            running.start()
            try:
                assert parallel_entered.wait(3), active_targets
                running_status=client.get(batch_path+"/status",params=batch_params,headers=headers).json()
                assert [r["state"] for r in running_status["items"]]==["RUNNING","RUNNING"]
                ready_snapshot = client.get("/api/v2/integer/ready",headers=headers).json()
                resource_snapshot = ready_snapshot["collection_disk_resources"]
                budget = ready_snapshot["collection_finite_budget"]
                assert budget["dispatched_slots"] == budget["max_active_slots"] == 2
                assert budget["pending_tickets"] == 0 and budget["reserved_raw_bytes"] == 8*1024**2
                assert budget["max_admitted_tickets"] == 4 and budget["raw_budget_bytes"] == 16*1024**2
                assert resource_snapshot["free_bytes"] > 0
                assert resource_snapshot["backend_rss_bytes"] is None or resource_snapshot["backend_rss_bytes"] > 0
                assert resource_snapshot["host_cpu_percent"] is None or 0 <= resource_snapshot["host_cpu_percent"] <= 100
                print("synthetic two-device native product resource snapshot", resource_snapshot)
                assert client.post(base+"/start",params=batch_params,headers=headers,json=q).status_code==409
                assert client.post(batch_path+"/stop",params=batch_params,headers=headers).status_code==200
                running.join(2)
                assert not running.is_alive()
                stopped=final_http[0].json()
                assert stopped["status"]=="partial" and sorted(r["task_id"] for r in stopped["items"])==[6,7]
                assert all((r["state"],r["persisted_state"],r["raw_records"],r["reason"])==
                    ("CANCELLED","CANCELLED",1,"OWNER_STOPPED")
                    for r in stopped["items"]),stopped
            finally:
                child_stopped.set()
                running.join(2)
                block_capture.clear();child_entered.clear();child_stopped.clear();parallel_entered.clear();active_targets.clear()
    if mode == "fresh":
        from threading import Thread
        from time import monotonic, sleep
        from netconsole.backend.v2_product_quick_ping_batch import ProductQuickPingBatch
        from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
        chosen={"device_id":"11","address_id":"22"}
        other={"device_id":"33","address_id":"23"}
        invalid={"device_id":"11","address_id":"23"}
        with open_catalog_collection_scheduler() as scheduler:
            batch=ProductQuickPingBatch(reopened,scheduler,lease_active=lambda:True)
            with pytest.raises(ValueError,match="duplicate"):
                batch.start({"targets":[chosen,chosen]})
            # Actual shared scheduler/native owner completes both targets,
            # independent Task/Session IDs, actual persisted Facts proof.
            result=batch.start({"targets":[chosen,other]})
            assert result["status"]=="completed",result
            assert [r["task_id"] for r in result["items"]]==[8,9]
            for item in result["items"]:
                assert item["state"]=="COMPLETED" and item["persisted_state"]=="COMPLETED" and item["facts"]==3
                target,probes,address=batch.read_completed(item["task_id"],item["session_id"])
                assert (target.device_id,target.address_id)==(item["device_id"],item["address_id"])
                assert len(probes)==3 and address in ("127.0.0.1","127.0.0.2")
            with pytest.raises(PermissionError):
                batch.read_completed(8,9)
            result=batch.start({"targets":[chosen,invalid]})
            assert result["status"]=="partial"
            assert result["items"][0]["state"]=="COMPLETED" and result["items"][0]["task_id"]==10
            assert result["items"][1]["state"]=="NOT_STARTED" and result["items"][1]["reason"]=="TARGET_REJECTED" and result["items"][1]["task_id"] is None
            # Hold the sole shared worker with unrelated native work, cancel
            # the exact pending ticket; no hidden task is ever admitted.
            block_active,unblock=Event(),Event()
            def blocker(stop):
                block_active.set()
                assert unblock.wait(3)
            _,block_future=scheduler.submit("other-collector","other-site/device",blocker)
            assert block_active.wait(2)
            final=[]
            thread=Thread(target=lambda:final.append(batch.start({"targets":[chosen,other]})))
            thread.start()
            try:
                deadline=monotonic()+2
                while monotonic()<deadline and not (
                    scheduler.pending_count==1 and batch.snapshot()["items"][0]["state"]=="QUEUED"
                ):
                    sleep(.005)
                assert scheduler.pending_count==1
                batch.request_stop()
                thread.join(2)
                assert not thread.is_alive()
                assert final[0]["status"]=="cancelled",final
                assert [r["state"] for r in final[0]["items"]]==["NOT_STARTED","NOT_STARTED"]
                assert all(r["task_id"] is None for r in final[0]["items"])
            finally:
                unblock.set()
                thread.join(2)
                block_future.result(2)
            assert batch.shutdown_drained() and not batch.busy
            # Cancellation after scheduler dispatch but before native Task
            # admission must still avoid consuming any integer identity.
            preview_entered,preview_release=Event(),Event()
            original_preview=reopened.preview_target
            def delayed_preview(*args):
                target=original_preview(*args)
                preview_entered.set()
                assert preview_release.wait(2)
                return target
            monkeypatch.setattr(reopened,"preview_target",delayed_preview)
            final=[]
            dispatch_thread=Thread(target=lambda:final.append(batch.start({"targets":[chosen,other]})))
            dispatch_thread.start()
            try:
                assert preview_entered.wait(2)
                batch.request_stop()
                preview_release.set()
                dispatch_thread.join(2)
                assert not dispatch_thread.is_alive()
                assert final[0]["items"][0]["reason"]=="STOPPED_BEFORE_DURABLE_ADMISSION"
                assert all(r["task_id"] is None for r in final[0]["items"])
            finally:
                preview_release.set()
                dispatch_thread.join(2)
                monkeypatch.setattr(reopened,"preview_target",original_preview)
            # Cancel an actual in-flight native probe after first Raw receipt;
            # later target remains unsubmitted, admitted task is not erased.
            block_capture.set()
            final=[]
            active_thread=Thread(target=lambda:final.append(batch.start({"targets":[chosen,other]})))
            active_thread.start()
            try:
                assert child_entered.wait(2)
                batch.request_stop()
                active_thread.join(2)
                assert not active_thread.is_alive()
                assert final[0]["status"]=="partial"
                first,later=final[0]["items"]
                assert (first["state"],first["task_id"],first["persisted_state"],first["raw_records"])==("CANCELLED",11,"CANCELLED",1)
                assert first["reason"]=="OWNER_STOPPED"
                assert later["state"]=="NOT_STARTED" and later["task_id"] is None
            finally:
                child_stopped.set()
                active_thread.join(2)
                block_capture.clear()
            # Failed native exit stays fenced and prevents another batch;
            # release only after the actual child confirms exit.
            unconfirmed_exit.set()
            final=batch.start({"targets":[chosen,other]})
            assert final["status"]=="drain_unconfirmed" and batch.busy
            assert final["items"][0]["task_id"]==12 and final["items"][1]["task_id"] is None
            assert not batch.shutdown_drained()
            parked_key=f"{enrollment.site_id}:{chosen['device_id']}"
            assert scheduler.budget_snapshot()["parked_native_slots"]==1
            assert scheduler.submit("same-unconfirmed",parked_key,lambda _:"bad")[0]=="DRAIN_UNCONFIRMED"
            with pytest.raises(RuntimeError,match="already owns"):
                batch.start({"targets":[chosen]})
            unconfirmed_exit.clear()
            assert batch.shutdown_drained() and not batch.busy
            assert scheduler.budget_snapshot()["parked_native_slots"]==0
            admission,retry=scheduler.submit("same-after-confirmation",parked_key,lambda _:"released")
            assert admission=="ACCEPTED" and retry.result(2)=="released"
        with sqlite3.connect(tasks) as db:
            assert db.execute("SELECT task_id,state FROM tasks ORDER BY task_id").fetchall()==[
                *[(i,"COMPLETED") for i in range(1,6)],(6,"CANCELLED"),(7,"CANCELLED"),(8,"COMPLETED"),(9,"COMPLETED"),(10,"COMPLETED"),(11,"CANCELLED"),(12,"DISPATCH_CLAIMED")]
        assert len(spawned)==12 and spawned.count("127.0.0.2")==3
        # Different ordinary finite owners share the actual enrolled
        # two-slot scheduler, one native physical site guard and short DB
        # gate. Device identity still excludes same-device Quick Ping.
        from io import StringIO
        from netconsole.application.rail_transit import v2_persistent_switch_lldp as lldp_raw
        from netconsole.backend import v2_product_switch_lldp_approval as lldp_owner
        from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
        from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
        from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
        from test_v2_persistent_switch_lldp import _HEADER, _ROW, _END
        for module in (lldp_raw, lldp_owner):
            monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
        monkeypatch.setattr(runtime,"_write_marker_handle",lambda path,data:path.write_bytes(data))
        monkeypatch.setattr(lldp_raw,"runtime_mode",lambda:desktop.RuntimeMode.DESKTOP)
        raw_writer=lldp_raw._publish_approved_empty_pair
        monkeypatch.setattr(lldp_raw,"_publish_approved_empty_pair",
            lambda *a,**kw: raw_writer(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
        lldp_entered=Event()
        lldp_close_uncertain,lldp_close_confirmed=Event(),Event()
        payload=_HEADER+_ROW+_END
        class LldpHost:
            host="127.0.0.2"
            def send_command_timing(self,command,**kwargs):
                assert guard in exclusive and "lldp" in command.lower()
                lldp_entered.set()
                assert overlap_release.wait(4)
                return payload.decode()
        @contextmanager
        def host_session(slot,*,credential_provider,**kwargs):
            assert credential_provider(slot).slot == slot
            yield LldpHost()
            if lldp_close_uncertain.is_set():
                from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
                raise HostFitApSshCloseUnconfirmed("synthetic retained transport",lldp_close_confirmed.is_set)
        monkeypatch.setattr(lldp_owner,"open_native_switch_ssh_session",host_session)
        budget=ResourceBudget()
        lldp=ProductRuntimeSwitchLldpCoordinator(reopened,"SWITCH_LLDP",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
        channel=StringIO(); private_id="f"*32
        def private(message):
            assert runtime_finite_private_command(message,coordinators={"SWITCH_LLDP":lldp},
                site_id=enrollment.site_id,launch_id=reopened.launch_id,running=lambda:True,output=channel)
            return json.loads(channel.getvalue().splitlines()[-1])
        selection=private({"command":"prepare-runtime-collection","operation":"switch-lldp","request_id":private_id,
            "site_id":str(enrollment.site_id),"launch_id":reopened.launch_id,"device_id":"33","address_id":"23"})
        assert selection["status"]=="prepared"
        assert private({"command":"provide-switch-lldp-credential","request_id":private_id,"scope":selection["scope"],
            "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
        assert "synthetic" not in channel.getvalue()
        with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment,
                runtime_finite_owners={"SWITCH_LLDP":lldp}) as app, TestClient(app) as client:
            lldp_path="/api/v2/integer/catalog/switch-lldp"
            lldp_query={"site_id":params["site_id"],"requested_launch_id":reopened.launch_id,
                "device_id":"33","address_id":"23"}
            qp_query={**params,"launch_id":reopened.launch_id}
            lldp_headers={**headers,"x-netconsole-switch-request":private_id}
            lldp_http=[]; qp_http=[]
            lldp_thread=Thread(target=lambda:lldp_http.append(client.post(lldp_path+"/collect",params=lldp_query,headers=lldp_headers)))
            qp_thread=Thread(target=lambda:qp_http.append(client.post(base+"/start",params=qp_query,headers=headers,json=chosen)))
            overlap_qp.set(); lldp_thread.start()
            try:
                assert lldp_entered.wait(3)
                # Another HTTP with this exact private token is rejected,
                # but must not cancel its already-running first owner.
                duplicate=client.post(lldp_path+"/collect",params=lldp_query,headers=lldp_headers)
                assert duplicate.status_code==503 and "ALREADY_ACTIVE" in duplicate.text
                same=client.post(base+"/start",params=qp_query,headers=headers,json=other)
                assert same.status_code==503 and "ALREADY_ACTIVE" in same.text
                qp_thread.start()
                assert overlap_entered.wait(3) and exclusive=={guard}
                assert not reopened.collector_guard_drained
                with pytest.raises(PermissionError):
                    with reopened.hold_site(exclusive=True):
                        pass
            finally:
                overlap_release.set()
                lldp_thread.join(4)
                if qp_thread.ident is not None: qp_thread.join(4)
                overlap_qp.clear()
            assert not lldp_thread.is_alive() and not qp_thread.is_alive()
            assert lldp_http[0].status_code==200,lldp_http[0].text
            result=lldp_http[0].json()
            assert result["status"]=="observed" and result["count"]==1
            assert qp_http[0].status_code==200 and qp_http[0].json()["facts"]==3
            proof=lldp.read_collection_evidence(int(result["task_id"]))
            assert proof.payload==payload and proof.task.state=="COMPLETED"
            assert client.get(lldp_path,params=lldp_query,headers=headers).json()["items"][0]["neighbor_sysname"]=="NEIGHBOR"
            raw_query={"site_id":params["site_id"],"requested_launch_id":reopened.launch_id}
            returned=client.get(f"/api/v2/integer/collection-history/{result['task_id']}/raw",params=raw_query,headers=headers)
            assert returned.status_code==200 and returned.content==payload
            # Resource-aware sibling run proves exact two independent owners
            # can drain without releasing another owner's physical guard.
            assert reopened.collector_guard_drained and not exclusive
            unconfirmed_exit.set()
            parked=client.post(base+"/start",params=qp_query,headers=headers,json=chosen)
            assert parked.status_code==503 and "drain" in parked.text
            parked_status=client.get(base+"/status",params=qp_query,headers=headers).json()
            assert parked_status["status"]=="drain_unconfirmed"
            active_budget=client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]
            assert active_budget["parked_native_slots"]==1 and active_budget["reserved_raw_bytes"]==4*1024**2
            same_private_id="e"*32
            same_scope=private({"command":"prepare-runtime-collection","operation":"switch-lldp","request_id":same_private_id,
                "site_id":str(enrollment.site_id),"launch_id":reopened.launch_id,"device_id":"11","address_id":"22"})
            assert same_scope["status"]=="prepared"
            assert private({"command":"provide-switch-lldp-credential","request_id":same_private_id,"scope":same_scope["scope"],
                "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            blocked=client.post(lldp_path+"/collect",params={**lldp_query,"device_id":"11","address_id":"22"},
                headers={**headers,"x-netconsole-switch-request":same_private_id})
            assert blocked.status_code==503 and "DRAIN_UNCONFIRMED" in blocked.text
            assert lldp.task_snapshot()["tasks"][0]["state"]=="CANCELLED"
            unconfirmed_exit.clear()
            confirmed=client.post(base+"/stop",params=qp_query,headers=headers)
            assert confirmed.status_code==200 and confirmed.json()["status"]=="failed"
            ready_again=client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]
            assert ready_again["parked_native_slots"]==0 and ready_again["reserved_raw_bytes"]==0
            renewed=client.post(base+"/start",params=qp_query,headers=headers,json=chosen)
            assert renewed.status_code==200 and renewed.json()["facts"]==3
            lldp_close_uncertain.set()
            uncertain_request="d"*32
            def prepare_lldp(request_id):
                return private({"command":"prepare-runtime-collection","operation":"switch-lldp","request_id":request_id,
                    "site_id":str(enrollment.site_id),"launch_id":reopened.launch_id,"device_id":"33","address_id":"23"})
            uncertain_scope=prepare_lldp(uncertain_request)
            assert uncertain_scope["status"]=="prepared"
            assert private({"command":"provide-switch-lldp-credential","request_id":uncertain_request,"scope":uncertain_scope["scope"],
                "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            uncertain=client.post(lldp_path+"/collect",params=lldp_query,headers={**headers,"x-netconsole-switch-request":uncertain_request})
            assert uncertain.status_code==503 and not reopened.collector_guard_drained
            uncertain_task=lldp.task_snapshot()["tasks"][0]
            assert uncertain_task["state"]=="DRAIN_UNCONFIRMED"
            with reopened.hold_site() as (leased,_,__):
                from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
                original=read_collection_history_task(leased,int(uncertain_task["task_id"]))
                assert original.raw_locator is not None and original.outcome=="DRAIN_UNCONFIRMED"
            blocked_qp=client.post(base+"/start",params=qp_query,headers=headers,json=other)
            assert blocked_qp.status_code==503 and "DRAIN_UNCONFIRMED" in blocked_qp.text
            exact_recover=lldp_path+"/collect/recover"
            uncertain_headers={**headers,"x-netconsole-switch-request":uncertain_request}
            assert client.post(exact_recover,params=lldp_query).status_code==401
            assert client.post(exact_recover,params=lldp_query,headers=headers).status_code==403
            assert client.post(exact_recover,params={**lldp_query,"address_id":"22"},headers=uncertain_headers).status_code==403
            assert client.post(exact_recover,params=lldp_query,headers=uncertain_headers).json()["status"]=="unconfirmed"
            assert prepare_lldp("1"*32)["status"]=="failed"
            assert not reopened.collector_guard_drained
            lldp_close_confirmed.set()
            lldp_close_uncertain.clear()
            # Verified native exit alone is insufficient if a retained Raw
            # witness cannot be independently re-read before guard release.
            uncertain_raw=leaf/"raw"/original.raw_locator
            kept_raw=uncertain_raw.read_bytes()
            uncertain_raw.write_bytes(kept_raw+b"tampered fixture")
            try:
                assert client.post(exact_recover,params=lldp_query,headers=uncertain_headers).json()["status"]=="unconfirmed"
                assert not reopened.collector_guard_drained
                assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["parked_native_slots"]==1
            finally:
                uncertain_raw.write_bytes(kept_raw)
            recovered=client.post(exact_recover,params=lldp_query,headers=uncertain_headers)
            assert recovered.status_code==200 and recovered.json()["status"]=="drained"
            assert client.post(exact_recover,params=lldp_query,headers=uncertain_headers).json()["status"]=="drained"
            assert prepare_lldp("1"*32)["status"]=="prepared"
            with reopened.hold_site() as (leased,_,__):
                resolved=read_collection_history_task(leased,int(uncertain_task["task_id"]))
                assert resolved == replace(original,outcome="FAILED")
            with sqlite3.connect(tasks) as db:
                error=db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?",(int(uncertain_task["task_id"]),)).fetchone()[0]
                assert error.startswith("HOST_CLOSE_UNCONFIRMED;CONFIRMED_")
            assert reopened.collector_guard_drained
            verified_failed_raw=client.get(f"/api/v2/integer/collection-history/{uncertain_task['task_id']}/raw",params=raw_query,headers=headers)
            assert verified_failed_raw.status_code==200 and verified_failed_raw.content==payload
            assert private({"command":"cancel-runtime-collection","operation":"switch-lldp","request_id":"1"*32,
                "site_id":str(enrollment.site_id),"launch_id":reopened.launch_id})["status"]=="cancelled"
            final=client.post(base+"/start",params=qp_query,headers=headers,json=other)
            assert final.status_code==200 and final.json()["facts"]==3
            stopped=client.post("/api/v2/integer/unattended/stop",params=qp_query,headers=headers)
            assert stopped.status_code==200 and stopped.json()["state"]=="DRAINED"
        # A second actual finite sibling: native switch port Dynamic+History
        # publication now shares the same gate and resource scheduler.
        from netconsole.application.rail_transit import v2_persistent_switch_port_capture as port_raw
        from netconsole.application.rail_transit import v2_persistent_switch_ports as port_commands
        from netconsole.backend import v2_product_switch_ports_approval as port_owner
        from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
        from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL
        for module in (port_raw,port_owner):
            monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
        for module in (port_raw,port_commands):
            monkeypatch.setattr(module,"runtime_mode",lambda:desktop.RuntimeMode.DESKTOP)
        native_port_writer=port_raw._publish_approved_empty_pair
        monkeypatch.setattr(port_raw,"_publish_approved_empty_pair",
            lambda *a,**kw:native_port_writer(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
        port_entered,port_close_pending,port_closed=Event(),Event(),Event()
        port_outputs=dict(zip(port_commands._COMMANDS,(_INTERFACE,_LLDP,_OPTICAL),strict=True))
        class PortHost:
            host="127.0.0.2"
            def send_command_timing(self,command,**kwargs):
                assert guard in exclusive
                if command==port_commands._COMMANDS[0]:
                    port_entered.set()
                    assert overlap_release.wait(4)
                return port_outputs[command]
        @contextmanager
        def port_session(slot,*,credential_provider,**kwargs):
            assert credential_provider(slot).slot==slot
            yield PortHost()
            if port_close_pending.is_set():
                from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
                raise HostFitApSshCloseUnconfirmed("synthetic retained port transport",port_closed.is_set)
        monkeypatch.setattr(port_owner,"open_native_switch_ssh_session",port_session)
        port=ProductRuntimeSwitchPortCoordinator(reopened,"SWITCH_PORT_INVENTORY",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
        port_channel=StringIO()
        def port_private(message):
            assert runtime_finite_private_command(message,coordinators={"SWITCH_PORT_INVENTORY":port},
                site_id=enrollment.site_id,launch_id=reopened.launch_id,running=lambda:True,output=port_channel)
            return json.loads(port_channel.getvalue().splitlines()[-1])
        def prepare_port(request_id):
            selected=port_private({"command":"prepare-runtime-collection","operation":"switch-port-inventory","request_id":request_id,
                "site_id":str(enrollment.site_id),"launch_id":reopened.launch_id,"device_id":"33","address_id":"23"})
            assert selected["status"]=="prepared"
            assert port_private({"command":"provide-switch-port-inventory-credential","request_id":request_id,"scope":selected["scope"],
                "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
        token_port="a"*32
        prepare_port(token_port)
        overlap_release.clear();overlap_entered.clear();overlap_qp.set()
        with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment,
                runtime_finite_owners={"SWITCH_PORT_INVENTORY":port}) as app, TestClient(app) as client:
            port_path="/api/v2/integer/catalog/switch-port-inventory"
            port_query={"site_id":params["site_id"],"requested_launch_id":reopened.launch_id,
                "device_id":"33","address_id":"23"}
            port_headers={**headers,"x-netconsole-switch-port-request":token_port}
            port_http=[];qp_http=[]
            port_thread=Thread(target=lambda:port_http.append(client.post(port_path+"/collect",params=port_query,headers=port_headers)))
            qp_thread=Thread(target=lambda:qp_http.append(client.post(base+"/start",params=qp_query,headers=headers,json=chosen)))
            port_thread.start()
            try:
                assert port_entered.wait(3)
                rejected=client.post(base+"/start",params=qp_query,headers=headers,json=other)
                assert rejected.status_code==503 and "ALREADY_ACTIVE" in rejected.text
                duplicate=client.post(port_path+"/collect",params=port_query,headers=port_headers)
                assert duplicate.status_code==503 and "ALREADY_ACTIVE" in duplicate.text
                qp_thread.start()
                assert overlap_entered.wait(3) and exclusive=={guard}
                observed_budget=client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]
                assert observed_budget["dispatched_slots"]==2 and observed_budget["reserved_raw_bytes"]==8*1024**2
            finally:
                overlap_release.set()
                port_thread.join(4)
                if qp_thread.ident is not None:qp_thread.join(4)
                overlap_qp.clear()
            assert port_http[0].status_code==200 and port_http[0].json()["count"]==2,port_http[0].text
            assert qp_http[0].status_code==200 and qp_http[0].json()["facts"]==3
            port_result=port_http[0].json()
            port_proof=port.read_collection_evidence(int(port_result["task_id"]))
            assert port_proof.task.state=="COMPLETED"
            current=client.get(port_path,params=port_query,headers=headers).json()
            assert len(current["items"])==2 and current["items"][0]["rx_power"]=="-2.10"
            assert reopened.collector_guard_drained
            uncertain_port_token="b"*32
            prepare_port(uncertain_port_token)
            port_close_pending.set()
            uncertain_port_headers={**headers,"x-netconsole-switch-port-request":uncertain_port_token}
            result=client.post(port_path+"/collect",params=port_query,headers=uncertain_port_headers)
            assert result.status_code==503 and not reopened.collector_guard_drained
            failed_port=port.task_snapshot()["tasks"][0]
            assert failed_port["state"]=="DRAIN_UNCONFIRMED"
            with reopened.hold_site() as (leased,_,__):
                original_port=read_collection_history_task(leased,int(failed_port["task_id"]))
                assert original_port.raw_locator and original_port.outcome=="DRAIN_UNCONFIRMED"
            assert client.post(base+"/start",params=qp_query,headers=headers,json=other).status_code==503
            assert client.post(port_path+"/collect/recover",params=port_query,headers=port_headers).json()["status"]=="drained"
            assert client.post(port_path+"/collect/recover",params=port_query,headers=uncertain_port_headers).json()["status"]=="unconfirmed"
            assert not reopened.collector_guard_drained
            port_closed.set();port_close_pending.clear()
            recovered=client.post(port_path+"/collect/recover",params=port_query,headers=uncertain_port_headers)
            assert recovered.status_code==200 and recovered.json()["status"]=="drained"
            failed_proof=port.read_collection_evidence(int(failed_port["task_id"]))
            assert failed_proof.task.state=="FAILED" and failed_proof.item==replace(original_port,outcome="FAILED")
            assert client.get(f"/api/v2/integer/collection-history/{failed_port['task_id']}/raw",params=raw_query,headers=headers).content==failed_proof.payload
            assert reopened.collector_guard_drained
            again=client.post(base+"/start",params=qp_query,headers=headers,json=other)
            assert again.status_code==200 and again.json()["facts"]==3
            # Task-center individual cancel while unrelated Quick Ping is
            # actively collecting: retain the received first port command.
            partial_token="c"*32
            prepare_port(partial_token)
            partial_headers={**headers,"x-netconsole-switch-port-request":partial_token}
            port_entered.clear();overlap_release.clear();overlap_entered.clear();overlap_qp.set()
            partial_http=[];sibling_http=[]
            partial_owner=port._get(partial_token,33,23).owner
            partial_thread=Thread(target=lambda:partial_http.append(client.post(port_path+"/collect",params=port_query,headers=partial_headers)))
            sibling_thread=Thread(target=lambda:sibling_http.append(client.post(base+"/start",params=qp_query,headers=headers,json=chosen)))
            partial_thread.start()
            try:
                assert port_entered.wait(3)
                sibling_thread.start();assert overlap_entered.wait(3)
                snapshot=client.get("/api/v2/integer/unattended/tasks",params=qp_query,headers=headers).json()
                row=next(run for run in snapshot["other_runs"] if run["owner"]=="switch_port_inventory")["tasks"][0]
                assert row["state"]=="RUNNING" and row["individual_cancel_available"] is True
                assert row["raw_receipt_sha256"] is None
                task_id,session_id=str(row["task_id"]),str(row["session_id"])
                cancel_url=f"/api/v2/integer/unattended/tasks/{task_id}/cancel"
                exact_cancel={**qp_query,"session_id":session_id,"operation":"SWITCH_PORT_INVENTORY"}
                assert client.post(cancel_url,params={**exact_cancel,"session_id":"999"},headers=headers).status_code==403
                assert client.post(cancel_url,params={**exact_cancel,"operation":"QUICK_PING"},headers=headers).status_code==403
                stopped=client.post(cancel_url,params=exact_cancel,headers=headers)
                assert stopped.status_code==202 and stopped.json()["drain"]=="DRAIN_PENDING",stopped.text
                assert partial_owner._stop.is_set() and sibling_thread.is_alive()
                assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["admission_closed"] is False
            finally:
                overlap_release.set();partial_thread.join(4)
                if sibling_thread.ident is not None:sibling_thread.join(4)
                overlap_qp.clear()
            assert partial_http[0].status_code==200,partial_http[0].text
            assert sibling_http[0].status_code==200 and sibling_http[0].json()["facts"]==3
            partial_id=partial_http[0].json()["task_id"]
            stopped=client.post(cancel_url,params=exact_cancel,headers=headers)
            assert stopped.status_code==200 and stopped.json()["drain"]=="DRAINED" and stopped.json()["state"]=="RAW_ONLY"
            # Prepared but never dispatched is an actual persisted ADMITTED
            # task. Cancel it without opening any SSH session or clearing the
            # complete site scheduler, then retry the old ticket safely.
            prepare_port("d"*32)
            prepared=port.task_snapshot()["tasks"][0]
            assert prepared["state"]=="ADMITTED"
            prepared_path=f"/api/v2/integer/unattended/tasks/{prepared['task_id']}/cancel"
            cancelled=client.post(prepared_path,params={**exact_cancel,"session_id":str(prepared["session_id"])},headers=headers)
            assert cancelled.status_code==200 and cancelled.json()["state"]=="CANCELLED"
            assert client.post(cancel_url,params=exact_cancel,headers=headers).json()["state"]=="RAW_ONLY"
            assert client.post("/api/v2/integer/unattended/stop",params=qp_query,headers=headers).json()["state"]=="DRAINED"
            from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
            with reopened.hold_site() as (leased,_,__):
                item, payload, raw_receipt = read_collection_raw_evidence(leased, partial_id)
                assert item.outcome=="RAW_ONLY" and item.raw_locator
                assert stopped.json()["raw_receipt_sha256"] == hashlib.sha256(raw_receipt).hexdigest()
                assert [entry["output"] for entry in json.loads(payload)["commands"]]==[_INTERFACE]
        # Independent AC resource inventory overlaps Quick Ping without
        # permitting two operations targeting the same controller/address.
        from netconsole.application.rail_transit import v2_persistent_ac_resources as ac_raw
        from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as ac_commands
        from netconsole.backend import v2_product_ac_resources_approval as ac_owner
        from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
        from test_v2_product_runtime_ac_resources import _OUTPUTS
        for module in (ac_raw,ac_owner):
            monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
        for module in (ac_raw,ac_commands):
            monkeypatch.setattr(module,"runtime_mode",lambda:desktop.RuntimeMode.DESKTOP)
        ac_writer=ac_raw._publish_approved_empty_pair
        monkeypatch.setattr(ac_raw,"_publish_approved_empty_pair",lambda *a,**kw:ac_writer(*a,**kw,write_and_flush=lambda p,d:p.write_bytes(d)))
        ac_entered,ac_close_pending,ac_closed=Event(),Event(),Event()
        class AcHost:
            host="127.0.0.3"
            def send_command_timing(self,command,**kwargs):
                assert guard in exclusive
                if command==ac_commands.FIT_AP_RESOURCE_COMMANDS[0]:
                    ac_entered.set();assert overlap_release.wait(4)
                return _OUTPUTS[command]
        @contextmanager
        def ac_session(slot,*,credential_provider,**kwargs):
            assert credential_provider(slot).slot==slot
            yield AcHost()
            if ac_close_pending.is_set():
                from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
                raise HostFitApSshCloseUnconfirmed("synthetic retained AC transport",ac_closed.is_set)
        monkeypatch.setattr(ac_owner,"open_native_ac_resource_ssh_session",ac_session)
        ac=ProductRuntimeAcResourceCoordinator(reopened,"AC_FIT_AP_RESOURCES",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
        ac_channel=StringIO()
        def ac_private(message):
            assert runtime_finite_private_command(message,coordinators={"AC_FIT_AP_RESOURCES":ac},
                site_id=enrollment.site_id,launch_id=reopened.launch_id,running=lambda:True,output=ac_channel)
            return json.loads(ac_channel.getvalue().splitlines()[-1])
        def prepare_ac(request_id):
            selected=ac_private({"command":"prepare-runtime-collection","operation":"ac-fit-ap-resources","request_id":request_id,
                "site_id":str(enrollment.site_id),"launch_id":reopened.launch_id,"device_id":"44","address_id":"24"})
            assert selected["status"]=="prepared"
            assert ac_private({"command":"provide-ac-fit-ap-resources-credential","request_id":request_id,"scope":selected["scope"],
                "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
        ac_token="d"*32
        prepare_ac(ac_token)
        overlap_release.clear();overlap_entered.clear();overlap_qp.set()
        with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment,
                runtime_finite_owners={"AC_FIT_AP_RESOURCES":ac}) as app, TestClient(app) as client:
            ac_path="/api/v2/integer/catalog/ac-fit-ap-resources"
            ac_query={"site_id":params["site_id"],"requested_launch_id":reopened.launch_id,"ac_id":"44","address_id":"24"}
            ac_headers={**headers,"x-netconsole-ac-resource-request":ac_token}
            same_ac={"device_id":"44","address_id":"24"}
            ac_http=[];qp_http=[]
            ac_thread=Thread(target=lambda:ac_http.append(client.post(ac_path+"/collect",params=ac_query,headers=ac_headers)))
            qp_thread=Thread(target=lambda:qp_http.append(client.post(base+"/start",params=qp_query,headers=headers,json=chosen)))
            ac_thread.start()
            try:
                assert ac_entered.wait(3)
                rejected=client.post(base+"/start",params=qp_query,headers=headers,json=same_ac)
                assert rejected.status_code==503 and "ALREADY_ACTIVE" in rejected.text,rejected.text
                assert client.post(ac_path+"/collect",params=ac_query,headers=ac_headers).status_code==503
                qp_thread.start()
                assert overlap_entered.wait(3) and exclusive=={guard}
                assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["dispatched_slots"]==2
            finally:
                overlap_release.set();ac_thread.join(4)
                if qp_thread.ident is not None:qp_thread.join(4)
                overlap_qp.clear()
            assert ac_http[0].status_code==200 and ac_http[0].json()["count"]==1,ac_http[0].text
            assert qp_http[0].status_code==200 and qp_http[0].json()["facts"]==3
            ac_proof=ac.read_collection_evidence(int(ac_http[0].json()["task_id"]))
            assert json.loads(ac_proof.payload)==_OUTPUTS and ac_proof.task.state=="COMPLETED"
            assert client.get(ac_path,params=ac_query,headers=headers).json()["items"][0]["ap_name"]=="AP-01"
            new_token="e"*32;prepare_ac(new_token);ac_close_pending.set()
            failed_headers={**headers,"x-netconsole-ac-resource-request":new_token}
            assert client.post(ac_path+"/collect",params=ac_query,headers=failed_headers).status_code==503
            failed=ac.task_snapshot()["tasks"][0];assert failed["state"]=="DRAIN_UNCONFIRMED"
            assert not reopened.collector_guard_drained
            assert client.post(base+"/start",params=qp_query,headers=headers,json=same_ac).status_code==503
            assert client.post(ac_path+"/collect/recover",params=ac_query,headers=failed_headers).json()["status"]=="unconfirmed"
            assert client.post(ac_path+"/collect/recover",params={**ac_query,"address_id":"23"},headers=failed_headers).status_code==403
            assert client.post(ac_path+"/collect/recover",params=ac_query,headers=headers).status_code==403
            ac_closed.set();ac_close_pending.clear()
            assert client.post(ac_path+"/collect/recover",params=ac_query,headers=failed_headers).json()["status"]=="drained"
            proof=ac.read_collection_evidence(int(failed["task_id"]))
            assert proof.task.state=="FAILED" and json.loads(proof.payload)==_OUTPUTS
            assert client.get(f"/api/v2/integer/collection-history/{failed['task_id']}/raw",params=raw_query,headers=headers).content==proof.payload
            assert reopened.collector_guard_drained
            again=client.post(base+"/start",params=qp_query,headers=headers,json=same_ac)
            assert again.status_code==200 and again.json()["facts"]==3,again.text
            assert client.post("/api/v2/integer/unattended/stop",params=qp_query,headers=headers).json()["state"]=="DRAINED"
        # Actual MR and AC Mesh-Link owners concurrently hold the same native
        # physical guard, but each original private task has its own device,
        # command response, Raw/receipt and projection. Close BEFORE Facts.
        from netconsole.application.rail_transit import v2_persistent_ac_mesh_link as ac_mesh, v2_persistent_mr_mesh_link as mr_mesh
        from netconsole.backend import v2_product_mr_mesh_dispatch as mr_dispatch
        from netconsole.backend import v2_product_mr_mesh_approval as mr_approval, v2_product_ac_mesh_approval as ac_approval
        from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
        from test_v2_persistent_ac_mesh_link import _RESPONSE as AC_RESPONSE
        from test_v2_persistent_mr_mesh_link import _RESPONSE as MR_RESPONSE
        for module in (ac_mesh,mr_mesh,mr_dispatch,mr_approval,ac_approval):
            monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
        for module in (ac_mesh,mr_mesh):
            monkeypatch.setattr(module,"runtime_mode",lambda:desktop.RuntimeMode.DESKTOP)
        for module in (ac_mesh,mr_dispatch):
            original=module._publish_approved_empty_pair
            monkeypatch.setattr(module,"_publish_approved_empty_pair",lambda *a,fn=original,**kw:fn(*a,**kw,write_and_flush=lambda p,d:p.write_bytes(d)))
        ac_mesh_entered,mr_mesh_entered,mesh_release,mr_close_pending,mr_closed,ac_mesh_close_pending,ac_mesh_closed=(Event() for _ in range(7))
        class MeshHost:
            def __init__(self,is_ac): self.host="127.0.0.3" if is_ac else "127.0.0.4";self.is_ac=is_ac
            def send_command_timing(self,*args,**kwargs):
                assert exclusive=={guard}
                (ac_mesh_entered if self.is_ac else mr_mesh_entered).set()
                assert mesh_release.wait(4)
                return AC_RESPONSE if self.is_ac else MR_RESPONSE.decode()
        @contextmanager
        def open_mesh(slot,*,credential_provider,**kwargs):
            assert credential_provider(slot).slot==slot
            is_ac=slot.address=="127.0.0.3"
            yield MeshHost(is_ac)
            if (ac_mesh_close_pending if is_ac else mr_close_pending).is_set():
                from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
                raise HostFitApSshCloseUnconfirmed("synthetic delayed Mesh transport exit",(ac_mesh_closed if is_ac else mr_closed).is_set)
        monkeypatch.setattr(mr_approval,"open_native_mr_mesh_ssh_session",open_mesh)
        monkeypatch.setattr(ac_approval,"open_native_ac_mesh_ssh_session",open_mesh)
        mesh_owners={op:ProductRuntimeMeshCoordinator(reopened,op,budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1)) for op in ("AC_MESH_LINK","MR_MESH_LINK")}
        mesh_channel=StringIO()
        def mesh_private(message):
            assert runtime_finite_private_command(message,coordinators=mesh_owners,site_id=enrollment.site_id,
                launch_id=reopened.launch_id,running=lambda:True,output=mesh_channel)
            return json.loads(mesh_channel.getvalue().splitlines()[-1])
        def prepare_mesh(name,request_id,device,address):
            selected=mesh_private({"command":"prepare-runtime-collection","operation":name,"request_id":request_id,
                "site_id":str(enrollment.site_id),"launch_id":reopened.launch_id,"device_id":device,"address_id":address})
            assert selected["status"]=="prepared"
            assert mesh_private({"command":"provide-"+name+"-credential","request_id":request_id,"scope":selected["scope"],
                "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
        prepare_mesh("ac-mesh-link","a"*32,"44","24");prepare_mesh("mr-mesh-link","b"*32,"55","25")
        with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment,
                runtime_finite_owners=mesh_owners) as app, TestClient(app) as client:
            ac_mesh_url="/api/v2/integer/catalog/ac-mesh-link/collect";mr_mesh_url="/api/v2/integer/catalog/mr-mesh-link/collect"
            ac_params={"site_id":params["site_id"],"requested_launch_id":reopened.launch_id,"device_id":"44","address_id":"24"}
            mr_params={**ac_params,"device_id":"55","address_id":"25"}
            ac_h={**headers,"x-netconsole-ac-mesh-request":"a"*32};mr_h={**headers,"x-netconsole-mr-mesh-request":"b"*32}
            mr_http=[];ac_http=[]
            mr_thread=Thread(target=lambda:mr_http.append(client.post(mr_mesh_url,params=mr_params,headers=mr_h)))
            ac_thread=Thread(target=lambda:ac_http.append(client.post(ac_mesh_url,params=ac_params,headers=ac_h)))
            mr_thread.start()
            try:
                assert mr_mesh_entered.wait(3)
                duplicate=client.post(mr_mesh_url,params=mr_params,headers=mr_h)
                assert duplicate.status_code==503
                ac_thread.start();assert ac_mesh_entered.wait(3)
                assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["dispatched_slots"]==2
            finally:
                mesh_release.set();mr_thread.join(4)
                if ac_thread.ident is not None:ac_thread.join(4)
            assert mr_http[0].status_code==200 and mr_http[0].json()["count"]==2,mr_http[0].text
            assert ac_http[0].status_code==200 and ac_http[0].json()["count"]==1,ac_http[0].text
            for op,res in (("MR_MESH_LINK",mr_http[0]),("AC_MESH_LINK",ac_http[0])):
                proof=mesh_owners[op].read_collection_evidence(int(res.json()["task_id"]))
                assert proof.task.state=="COMPLETED"
            assert reopened.collector_guard_drained
            prepare_mesh("mr-mesh-link","c"*32,"55","25");mr_close_pending.set()
            mr_recovery={**headers,"x-netconsole-mr-mesh-request":"c"*32}
            assert client.post(mr_mesh_url,params=mr_params,headers=mr_recovery).status_code==503
            failed=mesh_owners["MR_MESH_LINK"].task_snapshot()["tasks"][0]
            assert failed["state"]=="DRAIN_UNCONFIRMED" and not reopened.collector_guard_drained
            with sqlite3.connect(leaf/"history.sqlite3") as db:
                assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone()[0]==2
            assert client.post(mr_mesh_url+"/recover",params=mr_params,headers=mr_recovery).json()["status"]=="unconfirmed"
            mr_closed.set();mr_close_pending.clear()
            assert client.post(mr_mesh_url+"/recover",params=mr_params,headers=mr_recovery).json()["status"]=="drained"
            proof=mesh_owners["MR_MESH_LINK"].read_collection_evidence(int(failed["task_id"]))
            assert proof.task.state=="FAILED" and proof.payload==MR_RESPONSE
            assert reopened.collector_guard_drained
            prepare_mesh("ac-mesh-link","d"*32,"44","24");ac_mesh_close_pending.set()
            ac_recovery={**headers,"x-netconsole-ac-mesh-request":"d"*32}
            assert client.post(ac_mesh_url,params=ac_params,headers=ac_recovery).status_code==503
            failed_ac=mesh_owners["AC_MESH_LINK"].task_snapshot()["tasks"][0]
            assert failed_ac["state"]=="DRAIN_UNCONFIRMED" and not reopened.collector_guard_drained
            cancel_ac=f"/api/v2/integer/unattended/tasks/{failed_ac['task_id']}/cancel"
            cancel_params={**qp_query,"session_id":str(failed_ac["session_id"]),"operation":"AC_MESH_LINK"}
            pending=client.post(cancel_ac,params=cancel_params,headers=headers)
            assert pending.status_code==202 and pending.json()["state"]=="DRAIN_UNCONFIRMED"
            assert not reopened.collector_guard_drained
            assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["parked_native_slots"]==1
            assert client.post(base+"/start",params=qp_query,headers=headers,json={"device_id":"44","address_id":"24"}).status_code==503
            assert client.post(ac_mesh_url+"/recover",params={**ac_params,"address_id":"25"},headers=ac_recovery).status_code==403
            assert client.post(ac_mesh_url+"/recover",params=ac_params,headers=ac_recovery).json()["status"]=="unconfirmed"
            ac_mesh_closed.set();ac_mesh_close_pending.clear()
            assert client.post(ac_mesh_url+"/recover",params=ac_params,headers=ac_recovery).json()["status"]=="drained"
            proof=mesh_owners["AC_MESH_LINK"].read_collection_evidence(int(failed_ac["task_id"]))
            assert proof.task.state=="FAILED" and proof.payload==AC_RESPONSE.encode()
            with sqlite3.connect(leaf/"history.sqlite3") as db:
                assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone()[0]==1
            assert reopened.collector_guard_drained
            assert client.post("/api/v2/integer/unattended/stop",params=qp_query,headers=headers).json()["state"]=="DRAINED"
        # Actual Quick Ping batch target cancellation from Job Center: the
        # other independently running child must retain its own stop signal.
        with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app, TestClient(app) as client:
            individual_mode.set();individual_release.clear();individual_stopped.clear();parallel_entered.clear();active_targets.clear()
            replies=[]
            worker=Thread(target=lambda:replies.append(client.post(base+"/batch/start",params=qp_query,headers=headers,json={"targets":[chosen,other]})))
            worker.start()
            try:
                assert parallel_entered.wait(3)
                snapshot=client.get("/api/v2/integer/unattended/tasks",params=qp_query,headers=headers).json()["quick_ping_batch_tasks"]
                assert len(snapshot)==2 and all(row["individual_cancel_available"] for row in snapshot)
                current=client.get(base+"/batch/status",params=qp_query,headers=headers).json()["items"]
                target=next(row for row in current if str(row["device_id"])=="11")
                selected=next(row for row in snapshot if row["task_id"]==target["task_id"])
                cancel_path=f"/api/v2/integer/unattended/tasks/{selected['task_id']}/cancel"
                cancel_scope={**qp_query,"session_id":str(selected["session_id"]),"operation":"QUICK_PING"}
                assert client.post(cancel_path,params={**cancel_scope,"session_id":"9999"},headers=headers).status_code==403
                stopped=client.post(cancel_path,params=cancel_scope,headers=headers)
                assert stopped.status_code in (200,202),stopped.text
                assert individual_stopped.wait(3) and worker.is_alive()
                assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["admission_closed"] is False
            finally:
                individual_release.set();worker.join(4);individual_mode.clear();active_targets.clear();parallel_entered.clear()
            assert replies[0].status_code==200,replies[0].text
            result=replies[0].json()
            assert result["status"]=="partial" and [row["state"] for row in result["items"]]==["CANCELLED","COMPLETED"],result
            assert result["items"][0]["raw_records"]==1 and result["items"][0]["persisted_state"]=="CANCELLED"
            assert result["items"][0]["reason"]=="OWNER_STOPPED"
            assert result["items"][1]["facts"]==3
            closed=client.post(cancel_path,params=cancel_scope,headers=headers)
            assert closed.status_code==200 and closed.json()["drain"]=="DRAINED" and closed.json()["state"]=="CANCELLED"
            assert reopened.collector_guard_drained
            unconfirmed_exit.set()
            try:
                failed=client.post(base+"/batch/start",params=qp_query,headers=headers,json={"targets":[chosen]}).json()
                assert failed["status"]=="drain_unconfirmed"
                item=failed["items"][0]
                assert item["state"]=="DRAIN_UNCONFIRMED" and not reopened.collector_guard_drained
                cancel_path=f"/api/v2/integer/unattended/tasks/{item['task_id']}/cancel"
                cancel_scope={**qp_query,"session_id":str(item["session_id"]),"operation":"QUICK_PING"}
                pending=client.post(cancel_path,params=cancel_scope,headers=headers)
                assert pending.status_code==202 and pending.json()["drain"]=="DRAIN_PENDING"
                assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["parked_native_slots"]==1
                assert not reopened.collector_guard_drained
            finally:unconfirmed_exit.clear()
            confirmed=client.post(cancel_path,params=cancel_scope,headers=headers)
            assert confirmed.status_code==200 and confirmed.json()["drain"]=="DRAINED"
            assert confirmed.json()["native_outcome"]=="FAILED_UNCONFIRMED" and reopened.collector_guard_drained
        # Configuration owner remains globally exclusive, including native
        # close uncertainty. Task Center reads its exact held Tasks view, not
        # an unauthorized independent guard. No sibling collection is started.
        from netconsole.application.rail_transit import v2_config_snapshot_capture as cfg_capture
        from netconsole.backend import v2_product_runtime_config_snapshot as cfg_module
        from test_v2_config_snapshot_capture import _RUNNING,_SAVED
        monkeypatch.setattr(cfg_capture,"runtime_mode",lambda:desktop.RuntimeMode.DESKTOP)
        writer=cfg_module._publish_approved_empty_pair
        monkeypatch.setattr(cfg_module,"_publish_approved_empty_pair",lambda *a,**kw:writer(*a,**kw,write_and_flush=lambda p,d:p.write_bytes(d)))
        cfg_entered,cfg_release,cfg_close_pending,cfg_closed=Event(),Event(),Event(),Event()
        class ConfigHost:
            host="127.0.0.3"
            def send_command_timing(self,command,**kwargs):
                assert exclusive=={guard}
                if command==cfg_capture.CONFIG_COMMANDS[0][1]:cfg_entered.set();assert cfg_release.wait(4)
                return _RUNNING if command==cfg_capture.CONFIG_COMMANDS[0][1] else _SAVED
        monkeypatch.setattr(cfg_module,"_open_direct",lambda *a,**kw:(ConfigHost(),object()))
        def cfg_close(*args):
            if cfg_close_pending.is_set():
                from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
                raise HostFitApSshCloseUnconfirmed("synthetic delayed config native closure",cfg_closed.is_set)
        monkeypatch.setattr(cfg_module,"_close_owned",cfg_close)
        cfg=cfg_module.ProductRuntimeConfigSnapshotCoordinator(reopened,"CONFIG_SNAPSHOT",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
        cfg_channel=StringIO()
        def cfg_private(message):
            assert runtime_finite_private_command(message,coordinators={"CONFIG_SNAPSHOT":cfg},site_id=enrollment.site_id,
                launch_id=reopened.launch_id,running=lambda:True,output=cfg_channel)
            return json.loads(cfg_channel.getvalue().splitlines()[-1])
        def prepare_cfg(request_id):
            selected=cfg_private({"command":"prepare-runtime-collection","operation":"config-snapshot","request_id":request_id,
                "site_id":str(enrollment.site_id),"launch_id":reopened.launch_id,"device_id":"44","address_id":"24"})
            assert selected["status"]=="prepared"
            assert cfg_private({"command":"provide-config-snapshot-credential","request_id":request_id,"scope":selected["scope"],
                "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
        prepare_cfg("a"*32)
        with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment,
                runtime_finite_owners={"CONFIG_SNAPSHOT":cfg}) as app, TestClient(app) as client:
            cfg_url="/api/v2/integer/catalog/config-snapshot/collect"
            cfg_query={"site_id":params["site_id"],"requested_launch_id":reopened.launch_id,"device_id":"44","address_id":"24"}
            cfg_headers={**headers,"x-netconsole-config-snapshot-request":"a"*32}
            replies=[];worker=Thread(target=lambda:replies.append(client.post(cfg_url,params=cfg_query,headers=cfg_headers)))
            worker.start()
            try:
                assert cfg_entered.wait(3)
                row=next(run for run in client.get("/api/v2/integer/unattended/tasks",params=qp_query,headers=headers).json()["other_runs"] if run["owner"]=="config_snapshot")["tasks"][0]
                assert row["state"]=="RUNNING" and row["individual_cancel_available"]
                path=f"/api/v2/integer/unattended/tasks/{row['task_id']}/cancel"
                cancel_params={**qp_query,"session_id":str(row["session_id"]),"operation":"CONFIG_SNAPSHOT"}
                pending=client.post(path,params=cancel_params,headers=headers)
                assert pending.status_code==202 and pending.json()["drain"]=="DRAIN_PENDING"
                assert exclusive=={guard}
            finally:cfg_release.set();worker.join(4)
            assert replies[0].status_code==200 and replies[0].json()["status"]=="raw_only",replies[0].text
            assert client.post(path,params=cancel_params,headers=headers).json()["state"]=="RAW_ONLY"
            assert not exclusive
            prepare_cfg("b"*32);cfg_close_pending.set()
            cfg_headers={**headers,"x-netconsole-config-snapshot-request":"b"*32}
            assert client.post(cfg_url,params=cfg_query,headers=cfg_headers).status_code==503
            failed=cfg.task_snapshot()["tasks"][0]
            assert failed["state"]=="DRAIN_UNCONFIRMED" and exclusive=={guard}
            with pytest.raises(PermissionError):
                with reopened.hold_site(exclusive=True):pass
            path=f"/api/v2/integer/unattended/tasks/{failed['task_id']}/cancel"
            cancel_params={**qp_query,"session_id":str(failed["session_id"]),"operation":"CONFIG_SNAPSHOT"}
            assert client.post(path,params=cancel_params,headers=headers).status_code==202
            assert exclusive=={guard}
            cfg_closed.set();cfg_close_pending.clear()
            confirmed=client.post(path,params=cancel_params,headers=headers)
            assert confirmed.status_code==200 and confirmed.json()["state"]=="FAILED",confirmed.text
            proof=cfg.read_collection_evidence(int(failed["task_id"]))
            assert proof.task.state=="FAILED" and [row["output"] for row in json.loads(proof.payload)["commands"]]==[_RUNNING,_SAVED]
            assert not exclusive
            with sqlite3.connect(leaf/"history.sqlite3") as db:
                assert db.execute("SELECT count(*) FROM config_snapshot_facts").fetchone()[0]==0
        # Direct (non-batch) Quick Ping task center cancellation cannot use
        # an old ID or stop the batch/whole site. Native exit uncertainty
        # remains parked until the original child confirms actual exit.
        with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app, TestClient(app) as client:
            block_capture.set();child_entered.clear();child_stopped.clear()
            replies=[]
            worker=Thread(target=lambda:replies.append(client.post(base+"/start",params=qp_query,headers=headers,json=chosen)))
            worker.start()
            try:
                assert child_entered.wait(3)
                task=client.get("/api/v2/integer/unattended/tasks",params=qp_query,headers=headers).json()["quick_ping_batch_tasks"][0]
                assert task["individual_cancel_available"] and task["state"]=="DISPATCH_CLAIMED"
                cancel_path=f"/api/v2/integer/unattended/tasks/{task['task_id']}/cancel"
                cancel_scope={**qp_query,"session_id":str(task["session_id"]),"operation":"QUICK_PING"}
                assert client.post(cancel_path,params={**cancel_scope,"session_id":"99999"},headers=headers).status_code==403
                result=client.post(cancel_path,params=cancel_scope,headers=headers)
                assert result.status_code in (200,202),result.text
            finally:
                child_stopped.set();worker.join(4);block_capture.clear();child_entered.clear();child_stopped.clear();active_targets.clear()
            assert replies[0].status_code==200 and replies[0].json()["status"]=="cancelled",replies[0].text
            final=client.post(cancel_path,params=cancel_scope,headers=headers)
            assert final.status_code == 200 and final.json()["state"] == "CANCELLED" and final.json()["drain"] == "DRAINED"
            stopped_identity = (int(task["task_id"]), int(task["session_id"]))
            with sqlite3.connect(leaf / "history.sqlite3") as db:
                assert db.execute(
                    "SELECT outcome, fact_count, raw_locator FROM collection_history_index WHERE task_id=? AND session_id=?",
                    stopped_identity,
                ).fetchall() == [("CANCELLED", None, None)]
            assert client.get("/api/v2/integer/unattended/status",params=qp_query,headers=headers).json()["state"]=="OPEN"
            unconfirmed_exit.set()
            try:
                assert client.post(base+"/start",params=qp_query,headers=headers,json=chosen).status_code==503
                task=client.get("/api/v2/integer/unattended/tasks",params=qp_query,headers=headers).json()["quick_ping_batch_tasks"][0]
                assert task["native_outcome"]=="DRAIN_UNCONFIRMED"
                cancel_path=f"/api/v2/integer/unattended/tasks/{task['task_id']}/cancel"
                cancel_scope={**qp_query,"session_id":str(task["session_id"]),"operation":"QUICK_PING"}
                result=client.post(cancel_path,params=cancel_scope,headers=headers)
                assert result.status_code==202 and result.json()["drain"]=="DRAIN_PENDING"
                assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["parked_native_slots"]==1
                assert not reopened.collector_guard_drained
            finally:unconfirmed_exit.clear()
            final=client.post(cancel_path,params=cancel_scope,headers=headers)
            assert final.status_code==200 and final.json()["native_outcome"]=="FAILED" and final.json()["drain"]=="DRAINED"
            assert reopened.collector_guard_drained
        # A slow independent peer may not block replenishing the completed
        # device's alternate address; the same device still stays exclusive.
        with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app, TestClient(app) as client:
            rolling_mode.set()
            replies=[]
            worker=Thread(target=lambda:replies.append(client.post(base+"/batch/start",params=qp_query,headers=headers,
                   json={"targets":[chosen,other,{"device_id":"11","address_id":"21"}]})))
            worker.start()
            try:
                assert slow_entered.wait(3)
                assert refill_entered.wait(2), "free finite slot remained idle behind slow independent device"
                current=client.get(base+"/batch/status",params=qp_query,headers=headers).json()["items"]
                assert current[0]["state"]=="COMPLETED" and current[1]["state"]=="RUNNING"
            finally:
                slow_release.set();worker.join(6);rolling_mode.clear()
            assert replies[0].status_code==200,replies[0].text
            rows=replies[0].json()["items"]
            assert all(row["state"]=="COMPLETED" and row["facts"]==3 and row["raw_records"]==4 for row in rows)
            for row in rows:
                query={"site_id":qp_query["site_id"],"launch_id":reopened.launch_id,
                       "task_id":row["task_id"],"session_id":row["session_id"]}
                readback=client.get(base+"/batch/history",params=query,headers=headers)
                assert readback.status_code==200,readback.text
                assert len(readback.json()["facts"])==3
            assert reopened.collector_guard_drained
    with sqlite3.connect(tasks.parent / "static.sqlite3") as db:
        db.execute("INSERT INTO source_generations VALUES (?,2)", (local_source,))
    db.close()
    assert reopened.local_source_state() == "BLOCKED"
    with pytest.raises(PermissionError):
        reopened.allocate_target(11,22)
    assert len(spawned) == (29 if mode == "fresh" else 3) and not exclusive


def test_enrolled_quick_ping_completion_reopens_original_native_proof(facts_trial):
    from contextlib import ExitStack
    from hashlib import sha256
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from threading import Event

    facts, authority, tasks, history, paths, proof = facts_trial
    run = proof(losses=(1,), sequences=(2,0,1))
    assert facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id) == 3
    request = authority.start.scope.approved_request
    admitted = authority.start.approved_admission

    def reopen():
        with facts.pin_persistent_windows_root(authority.start.scope.reservation.enrollment.root) as root, ExitStack() as held:
            # Isolated native driver fixture; actual sqlite reload, no live
            # owner or previously supplied completion witness is consulted.
            site = _ReadOnlySite(tasks.parent, admitted.site_id, Event())
            return facts.read_enrolled_quick_ping_completion(site, root, held, task_id=admitted.task_id,
                    session_id=admitted.session_id, capture_launch_id=authority.launch_id)

    target, probes, address = reopen()
    assert target == request and address == "127.0.0.1"
    assert [p.outcome for p in probes] == ["REPLY","NO_REPLY","REPLY"]
    assert probes[1].rtt_ms is None
    with sqlite3.connect(history) as db:
        original, digest = db.execute("SELECT proof,proof_sha256 FROM quick_ping_completion_evidence").fetchone()
        assert digest == sha256(original).hexdigest()
        modified = json.loads(original)
        modified["exit_status"] = 1
        changed = json.dumps(modified, sort_keys=True, separators=(",",":")).encode("ascii")
        db.execute("UPDATE quick_ping_completion_evidence SET proof=?", (changed,))
    with pytest.raises(PermissionError, match="evidence invalid"):
        reopen()
    # Even a coherently re-hashed wrong exit witness fails the existing
    # strict three-probe parser; no invented all-loss result.
    with sqlite3.connect(history) as db:
        db.execute("UPDATE quick_ping_completion_evidence SET proof_sha256=?", (sha256(changed).hexdigest(),))
    with pytest.raises(ValueError, match="matching probe"):
        reopen()
    with sqlite3.connect(history) as db:
        db.execute("UPDATE quick_ping_completion_evidence SET proof=?,proof_sha256=?", (original,digest))
    assert reopen()[1] == probes
    changed_identity = json.loads(original)
    changed_identity["slots"][0][1] = "f"*32
    changed = json.dumps(changed_identity, sort_keys=True, separators=(",",":")).encode("ascii")
    with sqlite3.connect(history) as db:
        db.execute("UPDATE quick_ping_completion_evidence SET proof=?,proof_sha256=?", (changed,sha256(changed).hexdigest()))
    with pytest.raises(PermissionError, match="Raw pair identity changed"):
        reopen()
    with sqlite3.connect(history) as db:
        db.execute("UPDATE quick_ping_completion_evidence SET proof=?,proof_sha256=?", (original,digest))
    raw = paths[1]
    original_raw = raw.read_bytes()
    raw.write_bytes(original_raw + b"x")
    with pytest.raises(ValueError, match="receipt differs"):
        reopen()
    raw.write_bytes(original_raw)
    paths[-1].write_bytes(b"unexpected")
    with pytest.raises(ValueError, match="unconfirmed Raw tail"):
        reopen()
    paths[-1].write_bytes(b"")
    with sqlite3.connect(history) as db:
        db.execute("DELETE FROM quick_ping_completion_evidence")
    with pytest.raises(PermissionError, match="completion evidence differs"):
        reopen()


def test_existing_quick_ping_site_without_completion_table_keeps_old_read_proof(facts_trial):
    from contextlib import ExitStack
    from threading import Event
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    facts, authority, tasks, history, _paths, proof = facts_trial
    with sqlite3.connect(history) as db:
        db.execute("DROP TABLE quick_ping_completion_evidence")
    run = proof()
    assert facts.publish_completed_quick_ping_facts(authority, run, current_launch_id=authority.launch_id) == 3
    assert len(facts.read_published_quick_ping_facts(authority)) == 3
    before = history.read_bytes()
    admitted = authority.start.approved_admission
    with facts.pin_persistent_windows_root(authority.start.scope.reservation.enrollment.root) as root, ExitStack() as held:
        site = _ReadOnlySite(tasks.parent, admitted.site_id, Event())
        with pytest.raises(PermissionError, match="not provisioned"):
            facts.read_enrolled_quick_ping_completion(site, root, held, task_id=admitted.task_id,
                   session_id=admitted.session_id, capture_launch_id=authority.launch_id)
    assert history.read_bytes() == before
