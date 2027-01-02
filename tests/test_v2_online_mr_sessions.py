from contextlib import closing, contextmanager
from dataclasses import replace
from shutil import copyfile
from sqlite3 import IntegrityError, OperationalError, connect
from threading import Event, RLock
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.v2_persistent_catalog import DesktopSessionMiddleware
from netconsole.backend.v2_product_closed_config_upgrade import config_upgrade_needed
from netconsole.backend.v2_product_mesh_cycle import install_runtime_mesh_cycles
from netconsole.backend.v2_product_runtime_mr_mesh_recovery import recover_prior_mr_mesh_pre_dispatch_tasks
from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_online_mr_sessions import (
    ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR,
    admit_online_mr_round,
    confirm_online_mr_round,
    create_online_mr_group,
    create_online_mr_session,
    finish_online_mr_pre_dispatch_failure,
    finish_online_mr_session,
    list_online_mr_session_history,
    read_online_mr_group,
    read_online_mr_resident_cycle,
    read_online_mr_session,
    require_resident_mr_terminal,
    settle_retired_unstarted_resident_mr_cycle,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task,
    finish_collection_task,
    read_collection_history_task,
    read_collection_task,
    transition_collection_task,
)

_CAPABILITY = "MR_ONLINE_SESSION_SCHEMA_V1"
_LAUNCH = "a" * 32
_REOPENED = "b" * 32
_TARGET = {"device_id": 17, "address_id": 21, "role": "BACKUP"}
_SOURCE = {"source_id": 7, "generation_id": 11}


@pytest.fixture
def site(tmp_path):
    folder = tmp_path / "12"
    folder.mkdir()
    _build_integer_site(folder, 12)
    return _ReadOnlySite(folder, 12, Event())


class _Runtime:
    def __init__(self, site):
        self.site = site
        self.launch_id = _REOPENED

    @contextmanager
    def hold_site(self, *, exclusive=False):
        yield self.site, None, None

    @contextmanager
    def hold_local_source(self, site):
        assert site is self.site
        yield SimpleNamespace(**_SOURCE)


def _start(site):
    return create_online_mr_session(site, launch_id=_LAUNCH, address="192.0.2.10", period_seconds=30, **_TARGET)


def _legacy_backup(site, tmp_path):
    tasks = site.directory / "tasks.sqlite3"
    with closing(connect(tasks)) as db, db:
        db.execute("DROP TABLE mr_online_session_rounds")
        db.execute("DROP TABLE mr_online_sessions")
    earlier = admit_collection_task(site, operation="MR_MESH_LINK", session_id=None, **_TARGET, **_SOURCE)
    finish_collection_task(site, earlier, outcome="FAILED", error_code="FIXTURE")
    backup = tmp_path / "backup"
    backup.mkdir()
    copyfile(tasks, backup / tasks.name)
    return tasks, backup, earlier


def _confirm(site, session, admission, *, outcome="CANCELLED", raw_receipt_sha256=None, fact_count=None):
    confirm_online_mr_round(
        site, session, launch_id=_LAUNCH, task_id=admission.task_id, session_id=admission.session_id,
        outcome=outcome, fact_count=fact_count, raw_receipt_sha256=raw_receipt_sha256,
    )


def test_stopped_upgrade_preserves_existing_tasks_and_other_domain_bytes(site, tmp_path):
    tasks, backup, earlier = _legacy_backup(site, tmp_path)
    paths = [p for p in site.directory.glob("*.sqlite3") if p != tasks]
    original_domains = {p: p.read_bytes() for p in paths}
    original_tasks = tasks.read_bytes()
    assert config_upgrade_needed(_Runtime(site), _CAPABILITY)
    with pytest.raises(ValueError, match="stopped upgrade"):
        _start(site)
    live = _ReadOnlySite(site.directory, site.site_id, Event(), _transaction_gate=RLock())
    with pytest.raises(PermissionError, match="stopped Online MR"):
        upgrade_stopped_config_schema(live, backup_root=backup, recheck_stopped=lambda: True, capability=_CAPABILITY)
    upgrade_stopped_config_schema(site, backup_root=backup, recheck_stopped=lambda: True, capability=_CAPABILITY)
    assert not config_upgrade_needed(_Runtime(site), _CAPABILITY)
    assert tasks.read_bytes() != original_tasks
    assert (backup / tasks.name).read_bytes() == original_tasks
    assert {p: p.read_bytes() for p in paths} == original_domains
    old_status = read_collection_task(site, earlier.task_id)
    assert old_status.state == "FAILED" and old_status.session_id == earlier.session_id
    assert read_collection_history_task(site, earlier.task_id).outcome == "FAILED"
    session = _start(site)
    assert read_online_mr_session(site, session.online_session_id) == (session, (), None)


def test_lost_stopped_pin_rolls_back_both_tables(site, tmp_path):
    tasks, backup, _ = _legacy_backup(site, tmp_path)
    stopped = iter((True, False))
    with pytest.raises(PermissionError, match="before commit"):
        upgrade_stopped_config_schema(site, backup_root=backup, recheck_stopped=lambda: next(stopped), capability=_CAPABILITY)
    assert tasks.read_bytes() == (backup / tasks.name).read_bytes()
    assert config_upgrade_needed(_Runtime(site), _CAPABILITY)
    with closing(connect(tasks)) as db, db:
        db.execute("CREATE TABLE mr_online_sessions (wrong INTEGER)")
    with pytest.raises(ValueError, match="partial or unsupported"):
        config_upgrade_needed(_Runtime(site), _CAPABILITY)


def test_same_site_history_paginates_saved_sessions_without_the_live_cycle(site):
    oldest = _start(site)
    stopped = finish_online_mr_session(site, oldest, launch_id=_LAUNCH, state="STOPPED")
    prior_unconfirmed = _start(site)
    live = create_online_mr_session(site, launch_id=_REOPENED, address="192.0.2.10", period_seconds=30, **_TARGET)
    tasks = site.directory / "tasks.sqlite3"
    original = tasks.read_bytes()

    first, cursor = list_online_mr_session_history(site, _REOPENED, limit=1)
    assert first == (prior_unconfirmed,) and cursor == prior_unconfirmed.online_session_id
    assert first[0].read_state(_REOPENED) == "INTERRUPTED"
    second, cursor = list_online_mr_session_history(site, _REOPENED, before_id=cursor, limit=1)
    assert second == (stopped,) and cursor is None
    assert list_online_mr_session_history(site, _REOPENED, before_id=stopped.online_session_id) == ((), None)
    assert list_online_mr_session_history(site, _LAUNCH)[0] == (live, stopped)
    with pytest.raises(ValueError):
        list_online_mr_session_history(site, _REOPENED, before_id=True)
    with pytest.raises(ValueError):
        list_online_mr_session_history(site, _REOPENED, limit=33)
    assert tasks.read_bytes() == original


def test_group_admission_is_atomic_and_cold_lookup_requires_original_launch(site, monkeypatch):
    from netconsole.repositories import v2_online_mr_sessions as sessions

    solo = _start(site)
    tasks = site.directory / "tasks.sqlite3"
    original = tasks.read_bytes()
    cycle = "c" * 32
    targets = ((17, 21, "BACKUP", "192.0.2.10"), (18, 24, "PRIMARY", "192.0.2.20"))
    assert read_online_mr_group(site, launch_id=_LAUNCH, cycle_id=cycle) is None
    assert tasks.read_bytes() == original

    insert_session = sessions._insert_session

    def reject_second(db, **target):
        if target["device_id"] == 18:
            raise OperationalError("fixture second session could not be created")
        return insert_session(db, **target)

    with monkeypatch.context() as isolated:
        isolated.setattr(sessions, "_insert_session", reject_second)
        with pytest.raises(OperationalError, match="second session"):
            create_online_mr_group(site, launch_id=_LAUNCH, cycle_id=cycle, targets=targets, period_seconds=30)
    assert tasks.read_bytes() == original

    group = create_online_mr_group(site, launch_id=_LAUNCH, cycle_id=cycle, targets=targets, period_seconds=30)
    assert [(member.device_id, member.address_id, member.role, member.address) for member in group] == list(targets)
    assert tuple(member.group_position for member in group) == (1, 2)
    committed = tasks.read_bytes()
    with pytest.raises(IntegrityError):
        create_online_mr_group(site, launch_id=_LAUNCH, cycle_id=cycle, targets=targets, period_seconds=30)
    assert tasks.read_bytes() == committed

    with pytest.raises(ValueError, match="exact Online MR session target"):
        create_online_mr_group(site, launch_id=_LAUNCH, cycle_id="d" * 32,
                               targets=(targets[0], (18, 24, "OTHER", "192.0.2.20")), period_seconds=30)
    assert tasks.read_bytes() == committed

    replacement = create_online_mr_group(site, launch_id=_REOPENED, cycle_id=cycle,
                                         targets=targets[::-1], period_seconds=30)
    cold = _ReadOnlySite(site.directory, site.site_id, Event())
    current = tasks.read_bytes()
    assert read_online_mr_group(cold, launch_id=_LAUNCH, cycle_id=cycle) == group
    assert read_online_mr_group(cold, launch_id=_REOPENED, cycle_id=cycle) == replacement
    assert read_online_mr_session(cold, solo.online_session_id) == (solo, (), None)
    assert list_online_mr_session_history(cold, _REOPENED) == ((*group[::-1], solo), None)
    assert tasks.read_bytes() == current


@pytest.mark.parametrize("size", (1, 2))
def test_resident_cycle_cold_read_keeps_exact_order_scope_and_existing_rounds(site, size):
    candidates = ((17, 21, "BACKUP", "192.0.2.10"), (18, 24, "PRIMARY", "192.0.2.20"))
    targets = candidates[:size]
    target_ids = tuple(target[:2] for target in targets)
    cycle_id = "d" * 32
    selection = dict(launch_id=_LAUNCH, cycle_id=cycle_id, target_ids=target_ids, period_seconds=30)
    present = create_online_mr_group(site, launch_id=_LAUNCH, cycle_id=cycle_id, targets=targets, period_seconds=30)
    original = present[0]
    admitted = admit_online_mr_round(site, original, launch_id=_LAUNCH, **_SOURCE)
    finish_collection_task(site, admitted, outcome="CANCELLED")
    _confirm(site, original, admitted)
    successor = create_online_mr_group(site, launch_id=_REOPENED, cycle_id=cycle_id, targets=targets, period_seconds=30)
    assert present != successor
    cold = _ReadOnlySite(site.directory, site.site_id, Event())
    tasks = site.directory / "tasks.sqlite3"
    before = tasks.read_bytes()

    assert read_online_mr_resident_cycle(cold, **selection) == present
    assert read_online_mr_resident_cycle(cold, **(selection | {"launch_id": _REOPENED})) == successor
    assert read_online_mr_resident_cycle(cold, **(selection | {"cycle_id": "e" * 32})) is None
    for wrong in ({"target_ids": ((17, 23), *target_ids[1:])}, {"period_seconds": 31}):
        with pytest.raises(PermissionError, match="original resident plan"):
            read_online_mr_resident_cycle(cold, **(selection | wrong))
    if size == 2:
        with pytest.raises(PermissionError, match="original resident plan"):
            read_online_mr_resident_cycle(cold, **(selection | {"target_ids": target_ids[::-1]}))
    different_size = tuple(target[:2] for target in candidates[:3 - size])
    with pytest.raises(ValueError, match="original cycle"):
        read_online_mr_resident_cycle(cold, **(selection | {"target_ids": different_size}))

    stored, rounds, cursor = read_online_mr_session(cold, original.online_session_id)
    assert stored == original and stored.read_state(_REOPENED) == "INTERRUPTED" and cursor is None
    (first_round,) = rounds
    assert (first_round.task_id, first_round.session_id, first_round.outcome, first_round.confirmed) == (
        admitted.task_id, admitted.session_id, "CANCELLED", True,
    )
    with pytest.raises(PermissionError, match="session or launch changed"):
        admit_online_mr_round(cold, stored, launch_id=_REOPENED, **_SOURCE)
    assert tasks.read_bytes() == before


def test_retired_unstarted_resident_cycle_stop_is_exact_atomic_and_repeatable(site):
    targets = ((17, 21, "BACKUP", "192.0.2.10"), (18, 24, "PRIMARY", "192.0.2.20"))
    scope = dict(launch_id=_LAUNCH, cycle_id="d" * 32, targets=targets, period_seconds=30)
    settlement = dict(scope, claimed_at_ns=1)
    with pytest.raises(PermissionError, match="lacks its exact native Sessions"):
        settle_retired_unstarted_resident_mr_cycle(site, **settlement)

    members = create_online_mr_group(site, **scope)
    wrong_address = (targets[0], (*targets[1][:3], "192.0.2.21"))
    with pytest.raises(PermissionError, match="differs from its original claim"):
        settle_retired_unstarted_resident_mr_cycle(site, **(settlement | {"targets": wrong_address}))
    assert read_online_mr_group(site, launch_id=_LAUNCH, cycle_id=scope["cycle_id"]) == members

    other_scope = scope | {"cycle_id": "e" * 32}
    other_members = create_online_mr_group(site, **other_scope)
    admitted = admit_online_mr_round(site, other_members[1], launch_id=_LAUNCH, **_SOURCE)
    finish_collection_task(site, admitted, outcome="CANCELLED")
    _confirm(site, other_members[1], admitted)
    with pytest.raises(PermissionError, match="has an admitted round"):
        settle_retired_unstarted_resident_mr_cycle(site, **(other_scope | {"claimed_at_ns": 1}))
    assert read_online_mr_group(site, launch_id=_LAUNCH, cycle_id=other_scope["cycle_id"]) == other_members

    settle_retired_unstarted_resident_mr_cycle(site, **settlement)
    stopped = read_online_mr_group(site, launch_id=_LAUNCH, cycle_id=scope["cycle_id"])
    assert [member.online_session_id for member in stopped] == [member.online_session_id for member in members]
    assert all(member.state == "STOPPED" and member.closed_at_ns >= member.created_at_ns for member in stopped)
    settle_retired_unstarted_resident_mr_cycle(site, **settlement)
    assert read_online_mr_group(site, launch_id=_LAUNCH, cycle_id=scope["cycle_id"]) == stopped


def test_resident_terminal_requires_exact_owner_rounds_and_history(site):
    targets = ((17, 21, "BACKUP", "192.0.2.10"), (18, 24, "PRIMARY", "192.0.2.20"))
    cycle_id = "d" * 32
    scope = dict(launch_id=_LAUNCH, cycle_id=cycle_id, targets=targets, period_seconds=30, **_SOURCE)
    assert require_resident_mr_terminal(site, **scope) is None
    first, second = create_online_mr_group(site, launch_id=_LAUNCH, cycle_id=cycle_id, targets=targets, period_seconds=30)
    admission = admit_online_mr_round(site, first, launch_id=_LAUNCH, **_SOURCE)
    finish_collection_task(site, admission, outcome="CANCELLED")
    cold = _ReadOnlySite(site.directory, site.site_id, Event())
    with pytest.raises(PermissionError, match="unconfirmed or different round"):
        require_resident_mr_terminal(cold, **scope, retired_owner_closed=True)
    _confirm(site, first, admission)
    with pytest.raises(PermissionError, match="session drain is unconfirmed"):
        require_resident_mr_terminal(cold, **scope)
    assert require_resident_mr_terminal(cold, **scope, retired_owner_closed=True) == (first, second)
    stopped = finish_online_mr_session(site, first, launch_id=_LAUNCH, state="STOPPED")
    failed = finish_online_mr_session(site, second, launch_id=_LAUNCH, state="FAILED")
    assert require_resident_mr_terminal(cold, **scope) == (stopped, failed)

    for wrong in ({"targets": targets[::-1]}, {"targets": ((17, 21, "BACKUP", "192.0.2.11"), targets[1])},
                  {"period_seconds": 31}):
        with pytest.raises(PermissionError, match="exact plan endpoints or period"):
            require_resident_mr_terminal(cold, **(scope | wrong))
    with pytest.raises(PermissionError, match="Tasks or History terminal evidence"):
        require_resident_mr_terminal(cold, **(scope | {"generation_id": 12}))
    before = (site.directory / "tasks.sqlite3").read_bytes()
    with closing(connect(site.directory / "history.sqlite3")) as db, db:
        db.execute("DELETE FROM collection_history_index WHERE task_id=?", (admission.task_id,))
    with pytest.raises(PermissionError, match="Tasks or History terminal evidence"):
        require_resident_mr_terminal(cold, **scope, retired_owner_closed=True)
    assert (site.directory / "tasks.sqlite3").read_bytes() == before


def test_restart_reads_only_exact_ordered_rounds_and_keeps_interruption(site):
    session = _start(site)
    duplicate_target = admit_collection_task(site, operation="MR_MESH_LINK", session_id=None, **_TARGET, **_SOURCE)
    first = admit_online_mr_round(site, session, launch_id=_LAUNCH, **_SOURCE)
    with pytest.raises(PermissionError, match="previous Online MR round"):
        admit_online_mr_round(site, session, launch_id=_LAUNCH, **_SOURCE)
    with pytest.raises(PermissionError, match="confirmed round drain"):
        finish_online_mr_session(site, session, launch_id=_LAUNCH, state="STOPPED")
    finish_collection_task(site, first, outcome="CANCELLED")
    finish_collection_task(site, duplicate_target, outcome="CANCELLED")
    with pytest.raises(PermissionError, match="exact Tasks outcome"):
        _confirm(site, session, duplicate_target)
    _confirm(site, session, first)
    second = admit_online_mr_round(site, session, launch_id=_LAUNCH, **_SOURCE)
    site.closed.set()
    reopened = _ReadOnlySite(site.directory, site.site_id, Event())
    header, rounds, cursor = read_online_mr_session(reopened, session.online_session_id, limit=1)
    assert header.launch_id == _LAUNCH and header.read_state(_REOPENED) == "INTERRUPTED"
    assert [(r.task_id, r.session_id, r.confirmed, r.outcome) for r in rounds] == [
        (first.task_id, first.session_id, True, "CANCELLED"),
    ]
    assert cursor == 1
    _, rounds, tail = read_online_mr_session(reopened, session.online_session_id, after_round=cursor)
    assert [(r.task_id, r.session_id, r.confirmed, r.state) for r in rounds] == [
        (second.task_id, second.session_id, False, "ADMITTED"),
    ]
    assert tail is None
    with pytest.raises(PermissionError, match="session or launch changed"):
        finish_online_mr_session(reopened, session, launch_id=_REOPENED, state="FAILED")
    with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE collection_admissions SET address_id=99 WHERE task_id=?", (second.task_id,))
    with pytest.raises(ValueError, match="exact admitted Task or Session"):
        read_online_mr_session(reopened, session.online_session_id)


def test_drain_confirmation_requires_matching_raw_receipt_and_survives_restart(site):
    session = _start(site)
    admission = admit_online_mr_round(site, session, launch_id=_LAUNCH, **_SOURCE)
    transition_collection_task(site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    finish_collection_task(
        site, admission, outcome="OBSERVED", fact_count=1, raw_receipt_sha256="a" * 64,
        raw_file_id="b" * 32, receipt_file_id="c" * 32, raw_locator=f"mr_mesh_link/session-{admission.session_id}/1.raw",
    )
    with pytest.raises(PermissionError, match="exact Tasks outcome"):
        _confirm(site, session, admission, outcome="OBSERVED", fact_count=1, raw_receipt_sha256="d" * 64)
    _confirm(site, session, admission, outcome="OBSERVED", fact_count=1, raw_receipt_sha256="a" * 64)
    stopped = finish_online_mr_session(site, session, launch_id=_LAUNCH, state="STOPPED")
    assert stopped.read_state(_REOPENED) == "STOPPED"
    site.closed.set()
    reopened = _ReadOnlySite(site.directory, site.site_id, Event())
    header, rounds, tail = read_online_mr_session(reopened, session.online_session_id)
    assert header == stopped and tail is None
    assert rounds[0].confirmed and rounds[0].raw_receipt_sha256 == "a" * 64


def test_product_restart_confirms_only_the_original_undispatched_online_mr_round(site):
    interrupted = _start(site)
    undelivered = admit_online_mr_round(site, interrupted, launch_id=_LAUNCH, **_SOURCE)
    other = _start(site)
    claimed = admit_online_mr_round(site, other, launch_id=_LAUNCH, **_SOURCE)
    transition_collection_task(site, claimed, expected="ADMITTED", state="DISPATCH_CLAIMED")
    other_generation = _start(site)
    different = admit_online_mr_round(site, other_generation, launch_id=_LAUNCH, source_id=7, generation_id=12)
    site.closed.set()
    reopened = _ReadOnlySite(site.directory, site.site_id, Event())
    runtime = _Runtime(reopened)
    assert recover_prior_mr_mesh_pre_dispatch_tasks(runtime) == (1, 0)
    assert recover_prior_mr_mesh_pre_dispatch_tasks(runtime) == (0, 0)
    history = read_collection_history_task(reopened, undelivered.task_id)
    assert history.outcome == "CANCELLED" and history.raw_receipt_sha256 is None
    assert read_collection_history_task(reopened, claimed.task_id) is None
    assert read_collection_task(reopened, different.task_id).state == "ADMITTED"
    assert read_collection_history_task(reopened, different.task_id) is None

    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token="s" * 32)
    install_runtime_mesh_cycles(app, reopened, _REOPENED, scheduler=None, mr=SimpleNamespace(_admission=runtime), ac=None)
    path = "/api/v2/integer/catalog/mesh-cycle/mr-mesh-link/sessions"
    params = {"site_id": str(reopened.site_id), "requested_launch_id": _REOPENED}
    headers = {"x-netconsole-session": "s" * 32}
    with TestClient(app) as client:
        response = client.get(f"{path}/{interrupted.online_session_id}", params=params, headers=headers)
        assert response.status_code == 200
        page = response.json()
        assert page["state"] == "INTERRUPTED" and page["closed_at_ns"] is None
        assert page["items"] == [{
            "round_number": 1, "task_id": str(undelivered.task_id), "session_id": str(undelivered.session_id),
            "confirmed": True, "state": "CANCELLED", "outcome": "CANCELLED", "fact_count": None,
            "raw_receipt_sha256": None, "completed_at_ns": str(history.observed_at_ns),
        }]
        response = client.get(f"{path}/{other.online_session_id}", params=params, headers=headers)
        assert response.status_code == 200
        untouched = response.json()["items"][0]
        assert untouched["state"] == "DISPATCH_CLAIMED" and untouched["confirmed"] is False


def test_pre_dispatch_recovery_never_cancels_the_current_launch_round(site):
    live = create_online_mr_session(site, launch_id=_REOPENED, address="192.0.2.10", period_seconds=30, **_TARGET)
    admission = admit_online_mr_round(site, live, launch_id=_REOPENED, **_SOURCE)
    assert recover_prior_mr_mesh_pre_dispatch_tasks(_Runtime(site)) == (0, 1)
    assert read_collection_task(site, admission.task_id).state == "ADMITTED"
    assert read_collection_history_task(site, admission.task_id) is None
    assert not read_online_mr_session(site, live.online_session_id)[1][0].confirmed


def test_current_launch_pre_dispatch_failure_retries_only_the_original_unclaimed_round(site):
    session = _start(site)
    admitted = admit_online_mr_round(site, session, launch_id=_LAUNCH, **_SOURCE)
    other = _start(site)
    claimed = admit_online_mr_round(site, other, launch_id=_LAUNCH, **_SOURCE)
    transition_collection_task(site, claimed, expected="ADMITTED", state="DISPATCH_CLAIMED")
    draining = finish_online_mr_session(site, session, launch_id=_LAUNCH, state="DRAIN_UNCONFIRMED")
    failure = {"launch_id": _LAUNCH, "error_code": "OSError"}

    for wrong in (claimed, replace(admitted, session_id=claimed.session_id)):
        with pytest.raises(PermissionError, match="exact pre-dispatch admission"):
            finish_online_mr_pre_dispatch_failure(site, draining, wrong, **failure)
    with pytest.raises(PermissionError, match="exact pre-dispatch admission"):
        finish_online_mr_pre_dispatch_failure(site, other, claimed, **failure)
    with pytest.raises(PermissionError, match="session or launch changed"):
        finish_online_mr_pre_dispatch_failure(site, draining, admitted, **(failure | {"launch_id": _REOPENED}))
    with pytest.raises(PermissionError, match="confirmed round drain"):
        finish_online_mr_session(site, draining, launch_id=_LAUNCH, state="FAILED")
    assert read_collection_history_task(site, admitted.task_id) is None
    assert read_collection_history_task(site, claimed.task_id) is None
    assert read_collection_task(site, claimed.task_id).state == "DISPATCH_CLAIMED"

    finish_online_mr_pre_dispatch_failure(site, draining, admitted, **failure)
    history = read_collection_history_task(site, admitted.task_id)
    assert history.session_id == admitted.session_id and history.outcome == "FAILED"
    finish_online_mr_pre_dispatch_failure(site, draining, admitted, **failure)
    assert read_collection_history_task(site, admitted.task_id) == history
    closed = finish_online_mr_session(site, draining, launch_id=_LAUNCH, state="FAILED")
    header, (row,), _ = read_online_mr_session(site, session.online_session_id)
    assert header == closed and row.confirmed and row.outcome == "FAILED"


def test_pre_dispatch_confirmation_rolls_back_with_failed_persistence_and_retries(site, monkeypatch):
    from netconsole.repositories import v2_online_mr_sessions as sessions

    session = _start(site)
    admission = admit_online_mr_round(site, session, launch_id=_LAUNCH, **_SOURCE)
    write_terminal = sessions._commit_collection_finish

    def write_then_fail(*args, **kwargs):
        write_terminal(*args, **kwargs)
        raise OperationalError("fixture interruption before round confirmation")

    runtime = _Runtime(site)
    with monkeypatch.context() as faults:
        faults.setattr(sessions, "_commit_collection_finish", write_then_fail)
        assert recover_prior_mr_mesh_pre_dispatch_tasks(runtime) == (0, 1)
    assert read_collection_task(site, admission.task_id).state == "ADMITTED"
    assert read_collection_history_task(site, admission.task_id) is None
    assert not read_online_mr_session(site, session.online_session_id)[1][0].confirmed
    assert recover_prior_mr_mesh_pre_dispatch_tasks(runtime) == (1, 0)
    assert read_online_mr_session(site, session.online_session_id)[1][0].confirmed
    assert recover_prior_mr_mesh_pre_dispatch_tasks(runtime) == (0, 0)


@pytest.mark.parametrize("history_matches", [True, False])
def test_restart_reconciles_earlier_pre_dispatch_cancellations_only_with_exact_history(site, history_matches):
    session = _start(site)
    admission = admit_online_mr_round(site, session, launch_id=_LAUNCH, **_SOURCE)
    finish_collection_task(site, admission, outcome="CANCELLED", error_code=ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR)
    if not history_matches:
        with closing(connect(site.directory / "history.sqlite3")) as db, db:
            db.execute("UPDATE collection_history_index SET address_id=999 WHERE task_id=?", (admission.task_id,))
    runtime = _Runtime(site)
    assert recover_prior_mr_mesh_pre_dispatch_tasks(runtime) == ((1, 0) if history_matches else (0, 1))
    assert read_online_mr_session(site, session.online_session_id)[1][0].confirmed is history_matches


def _deep_slot(monkeypatch):
    from netconsole.application.rail_transit.v2_deep_mr_eligibility import (
        DeepMrGroundObservation,
        DeepMrGroundScope,
    )
    from netconsole.application.rail_transit.v2_deep_mr_ground_evidence import (
        DeepMrGroundReadContext,
        DeepMrGroundSnapshot,
    )
    from netconsole.backend import v2_product_mesh_cycle as mesh
    from netconsole.repositories.v2_online_mr_sessions import OnlineMrSession
    from netconsole.repositories.v2_product_runtime_targets import (
        RuntimeCollectionTarget,
    )

    closed = Event()
    runtime = SimpleNamespace(launch_id=_LAUNCH)
    site = SimpleNamespace(site_id=12, active=lambda: not closed.is_set())
    slot = mesh.ProductMeshCycle(SimpleNamespace(_admission=runtime, operation="MR_MESH_LINK"), None, site)
    target = mesh.MeshCycleTarget("17", "21", "BACKUP", "192.0.2.10")
    session = OnlineMrSession(12, 4, _LAUNCH, 17, 21, "BACKUP", target.address, 30, "RUNNING", 1, None)
    scope = DeepMrGroundScope(12, _LAUNCH, 4, 8, 9,
                              RuntimeCollectionTarget(17, 21, 7, 11, 5, "BACKUP", target.address, "mr"), 10)
    context = DeepMrGroundReadContext(scope, 0, 5, 12, 10, 30)
    clock = SimpleNamespace(now=42)
    monkeypatch.setattr(mesh, "monotonic_ns", lambda: clock.now)
    with slot._lock:
        slot._begin("a" * 32, target, 30, object(), session, None)

    def snapshot(scope, *, limit):
        assert limit == 6
        rows = tuple(DeepMrGroundObservation(scope, seq * 10, seq, ts, True, True, ap)
                     for seq, ts, ap in ((1, 0, 10), (2, 10, 10), (3, 20, 10), (4, 30, 11), (5, 40, 11)))
        return DeepMrGroundSnapshot(scope, clock.now, 5, True, rows)

    return slot, session, context, snapshot, closed, clock


def test_deep_slot_one_cursor_across_work_units_and_no_rebinding(monkeypatch):
    slot, _, context, source, _, _ = _deep_slot(monkeypatch)
    assert slot.consume_deep_ground(context, read_snapshot=None).state == "UNKNOWN"
    assert slot.consume_deep_ground(context, read_snapshot=source).state == "ELIGIBLE"
    assert slot.consume_deep_ground(context, read_snapshot=source).state == "UNKNOWN"
    rebound = replace(context, scope=replace(context.scope, assignment_id=11))

    def unexpected(*args, **kwargs):
        pytest.fail("rebind reached observation source")

    assert slot.consume_deep_ground(rebound, read_snapshot=unexpected).state == "UNKNOWN"


def _check_deep_slot_cancel(monkeypatch, kind):
    from concurrent.futures import ThreadPoolExecutor

    slot, _, context, source, closed, clock = _deep_slot(monkeypatch)
    captured, proceed = Event(), Event()

    def read(scope, *, limit):
        snapshot = source(scope, limit=limit)
        captured.set()
        assert proceed.wait(5)
        return snapshot

    def invalidate():
        with slot._lock:
            if kind == "stop":
                slot._stop.set()
            elif kind == "lease":
                closed.set()
            else:
                clock.now = 52

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempt = pool.submit(slot.consume_deep_ground, context, read_snapshot=read)
        try:
            assert captured.wait(5)
            pool.submit(invalidate).result(timeout=5)
        finally:
            proceed.set()
        assert attempt.result(timeout=5).state == "UNKNOWN"


def test_deep_slot_rechecks_stop_lease_and_ttl_after_unlocked_read(monkeypatch):
    for kind in ("stop", "lease", "ttl"):
        _check_deep_slot_cancel(monkeypatch, kind)


def test_deep_slot_checks_floor_under_lock_after_two_unlocked_reads(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    slot, _, context, source, _, _ = _deep_slot(monkeypatch)
    both_reading = Barrier(2)

    def read(scope, *, limit):
        snapshot = source(scope, limit=limit)
        both_reading.wait(timeout=5)
        return snapshot

    with ThreadPoolExecutor(max_workers=2) as pool:
        work = [pool.submit(slot.consume_deep_ground, context, read_snapshot=read) for _ in range(2)]
        assert sorted(str(item.result(timeout=5).state) for item in work) == ["ELIGIBLE", "UNKNOWN"]


def _install_deep_slot_finish(monkeypatch, slot):
    from netconsole.backend import v2_product_mesh_cycle as mesh

    @contextmanager
    def hold_site():
        yield slot.site, None, None

    def finish(site, session, *, launch_id, state):
        assert site is slot.site and launch_id == session.launch_id
        return replace(session, state=state, closed_at_ns=43)

    monkeypatch.setattr(slot.runtime, "hold_site", hold_site, raising=False)
    monkeypatch.setattr(mesh, "finish_online_mr_session", finish)


def test_deep_slot_new_session_after_confirmed_terminal_gets_fresh_cursor(monkeypatch):
    slot, session, context, source, _, _ = _deep_slot(monkeypatch)
    _install_deep_slot_finish(monkeypatch, slot)
    assert slot.consume_deep_ground(context, read_snapshot=source).state == "ELIGIBLE"
    next_session = replace(session, online_session_id=5)
    next_context = replace(context, scope=replace(context.scope, online_session_id=5))
    with slot._lock:
        slot._finish_online_session("stopped")
        slot._begin("b" * 32, slot._target, 30, object(), None, None)
    assert slot.consume_deep_ground(context, read_snapshot=source).state == "UNKNOWN"
    with slot._lock:
        slot._begin("c" * 32, slot._target, 30, object(), next_session, None)
    assert slot.consume_deep_ground(context, read_snapshot=source).state == "UNKNOWN"
    assert slot.consume_deep_ground(next_context, read_snapshot=source).state == "ELIGIBLE"


def test_deep_slot_rejects_unconfirmed_substituted_and_same_id_terminal_reset(monkeypatch):
    def check(mode):
        slot, session, context, source, _, _ = _deep_slot(monkeypatch)
        _install_deep_slot_finish(monkeypatch, slot)
        assert slot.consume_deep_ground(context, read_snapshot=source).state == "ELIGIBLE"
        with slot._lock:
            if mode == "substituted":
                slot._online_session = replace(session)
            if mode != "not_finished":
                slot._finish_online_session("drain_unconfirmed" if mode == "unconfirmed" else "stopped")
            next_session = session if mode == "same_id" else replace(session, online_session_id=5)
            slot._begin("b" * 32, slot._target, 30, object(), next_session, None)
        next_context = replace(context, scope=replace(context.scope, online_session_id=next_session.online_session_id))
        assert slot.consume_deep_ground(next_context, read_snapshot=source).state == "UNKNOWN"

    for mode in ("unconfirmed", "substituted", "same_id", "not_finished"):
        check(mode)
