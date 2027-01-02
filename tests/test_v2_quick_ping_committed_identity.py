"""Committed Quick Ping reads retain exact integer identity and lease boundaries."""

from contextlib import nullcontext
import sqlite3
from types import SimpleNamespace

import pytest

from netconsole.repositories import v2_persistent_quick_ping_facts as repository
from test_v2_persistent_collector_lease import (
    _snapshot, enrolled as enrolled, facts_trial as facts_trial, quick_ping as quick_ping,
)


def _completed_site(facts_trial):
    facts, approval, tasks, _history, _paths, proof = facts_trial
    facts.publish_completed_quick_ping_facts(approval, proof(losses=(1,)),
                                            current_launch_id=approval.launch_id)
    return SimpleNamespace(
        site_id=approval.start.approved_admission.site_id, active=lambda: True,
        transaction_guard=nullcontext,
        _open=lambda domain: sqlite3.connect((tasks.parent / f"{domain}.sqlite3").as_uri() + "?mode=ro", uri=True),
    ), approval, tasks.parent


def _read(site, approval, **overrides):
    selection = dict(task_id=approval.start.approved_admission.task_id, session_id=approval.start.approved_admission.session_id,
                     prior_launch_id=approval.launch_id)
    return repository.read_completed_quick_ping_facts(site, **(selection | overrides))


@pytest.mark.parametrize("reader", ["facts", "completion"])
@pytest.mark.parametrize("field", ["task_id", "session_id"])
@pytest.mark.parametrize("invalid", [True, 1.0, "1", 0, -1, 1 << 63, None])
def test_committed_read_rejects_non_integer_identity_before_sql(facts_trial, reader, field, invalid):
    site, approval, root = _completed_site(facts_trial)
    before = _snapshot(root)
    site._open = lambda _domain: pytest.fail("invalid identity reached storage")
    with pytest.raises(ValueError, match="positive SQLite integer ID"):
        if reader == "facts":
            _read(site, approval, **{field: invalid})
        else:
            selection = dict(task_id=approval.start.approved_admission.task_id,
                             session_id=approval.start.approved_admission.session_id, launch_id=approval.launch_id)
            repository.read_quick_ping_completion_evidence(site, **(selection | {field: invalid}))
    assert _snapshot(root) == before


def test_completed_read_is_cold_exact_repeatable_and_read_only(facts_trial):
    site, approval, root = _completed_site(facts_trial)
    before = _snapshot(root)
    target, probes = _read(site, approval)
    assert target == approval.start.scope.approved_request
    assert [(p.probe_sequence, p.outcome) for p in probes] == [(0, "REPLY"), (1, "NO_REPLY"), (2, "REPLY")]
    assert _read(site, approval) == (target, probes)
    assert repository.read_stopped_copy_quick_ping_facts(
        site, task_id=approval.start.approved_admission.task_id, session_id=approval.start.approved_admission.session_id,
        prior_launch_id=approval.launch_id,
    ) == (target, probes)
    assert _snapshot(root) == before


def test_completed_read_rejects_lease_ended_during_history_snapshot(facts_trial, monkeypatch):
    site, approval, root = _completed_site(facts_trial)
    before = _snapshot(root)
    original = repository._read_published_facts

    def expires(*args, **kwargs):
        result = original(*args, **kwargs)
        site.active = lambda: False
        return result

    monkeypatch.setattr(repository, "_read_published_facts", expires)
    with pytest.raises(PermissionError, match="lease ended"):
        _read(site, approval)
    assert _snapshot(root) == before


@pytest.mark.parametrize("state", ["ADMITTED", "DISPATCHED", "FAILED", "CANCELLED"])
def test_committed_read_requires_exact_completed_task(facts_trial, state):
    site, approval, root = _completed_site(facts_trial)
    with sqlite3.connect(root / "tasks.sqlite3") as db:
        db.execute("UPDATE tasks SET state=? WHERE task_id=?", (state, approval.start.approved_admission.task_id))
    before = _snapshot(root)
    with pytest.raises(PermissionError, match="exact completed"):
        _read(site, approval)
    assert _snapshot(root) == before


@pytest.mark.parametrize("field", ["source_id", "generation_id"])
def test_committed_read_rejects_session_provenance_drift(facts_trial, field):
    site, approval, root = _completed_site(facts_trial)
    with sqlite3.connect(root / "tasks.sqlite3") as db:
        db.execute(f"UPDATE sessions SET {field}={field}+1")
    before = _snapshot(root)
    with pytest.raises(ValueError, match="approved scope"):
        _read(site, approval)
    assert _snapshot(root) == before
