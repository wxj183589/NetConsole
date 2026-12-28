from contextlib import closing, contextmanager
from shutil import copyfile
from sqlite3 import connect
from threading import Event, RLock

import pytest

from netconsole.backend.v2_product_closed_config_upgrade import config_upgrade_needed
from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_online_mr_sessions import (
    admit_online_mr_round,
    confirm_online_mr_round,
    create_online_mr_session,
    finish_online_mr_session,
    list_online_mr_session_history,
    read_online_mr_session,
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

    @contextmanager
    def hold_site(self):
        yield self.site, None, None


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
