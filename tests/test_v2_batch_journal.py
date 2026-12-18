from __future__ import annotations

import errno
import os
import subprocess
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest

from netconsole.core.v2_identity_contract import BatchKey, StreamKey
from netconsole.storage import v2_batch_journal as j

pytestmark = pytest.mark.skipif(os.name != "posix", reason="B04 prototype is local POSIX TEST only")
SITE = str(UUID(int=1))
OTHER_SITE = str(UUID(int=5))
PAYLOADS = {j.Step.STATIC: b"static facts", j.Step.HISTORY: b"history facts"}


def make_plan(first=1, last=2, site=SITE):
    stream = StreamKey(site, str(UUID(int=2)), str(UUID(int=3)), str(UUID(int=4)))
    return j.BatchPlan(
        BatchKey(stream, first, last), sha256(b"ordered-observation-manifest").hexdigest(),
        tuple(j.Projection(step, sha256(data).hexdigest()) for step, data in PAYLOADS.items()),
    )


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "active-test"))
    root = tmp_path / "v2-b04-journal"
    return j.TestBatchJournal(root, SITE), make_plan()


def receipts(journal):
    return list((journal.root / SITE).glob("*/*.receipt"))


def test_complete_then_exact_replay_preserves_inode_and_bytes(candidate):
    journal, plan = candidate
    assert journal.begin(plan).completed_steps == ()
    assert not receipts(journal)
    for step, payload in PAYLOADS.items():
        assert step in journal.apply(plan, step, payload).completed_steps
    final = journal.finalize(plan)
    site = journal.root / SITE
    pinned = {
        p: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
        for p in [*receipts(journal), site / "journal.json"]
    }
    reader = j.TestBatchJournal(journal.root, SITE)
    assert reader.inspect(plan) == final == reader.begin(plan) == reader.finalize(plan)
    for step, payload in PAYLOADS.items():
        assert reader.apply(plan, step, payload) == final
    assert pinned == {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes()) for p in pinned}


def test_conflicting_manifest_plan_or_overlapping_range(candidate):
    journal, plan = candidate
    journal.begin(plan)
    for conflict in [
        replace(plan, manifest_sha256="0" * 64),
        replace(plan, projections=plan.projections[::-1]),
        make_plan(2, 3),
        make_plan(1, 1),
    ]:
        with pytest.raises(j.JournalConflict):
            journal.begin(conflict)
    assert journal.begin(make_plan(3, 3)).completed == 0
    assert journal.inspect(plan).completed == 0


def test_refuses_skip_incomplete_publish_and_unsigned_payload(candidate):
    journal, plan = candidate
    journal.begin(plan)
    with pytest.raises(ValueError, match="skip"):
        journal.apply(plan, j.Step.HISTORY, PAYLOADS[j.Step.HISTORY])
    with pytest.raises(ValueError, match="unregistered"):
        journal.apply(plan, "static", PAYLOADS[j.Step.STATIC])
    with pytest.raises(ValueError, match="pinned digest"):
        journal.apply(plan, j.Step.STATIC, b"changed bytes")
    with pytest.raises(ValueError, match="incomplete"):
        journal.finalize(plan)
    assert journal.inspect(plan).completed == 0 and not receipts(journal)
    with pytest.raises(ValueError, match="unique"):
        replace(plan, projections=plan.projections[:1] * 2)


def test_distinct_sites_never_share_receipts(candidate):
    journal, plan = candidate
    other_plan = make_plan(site=OTHER_SITE)
    with pytest.raises(ValueError, match="site mismatch"):
        journal.begin(other_plan)
    assert not journal.root.exists()
    other = j.TestBatchJournal(journal.root, OTHER_SITE)
    assert other.begin(other_plan).completed == 0
    assert journal.begin(plan).completed == 0
    journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC])
    assert other.inspect(other_plan).completed == 0
    assert not (journal.root / OTHER_SITE / "static").exists()


def test_reject_non_test_active_root_and_linked_root(candidate, monkeypatch):
    journal, plan = candidate
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "server")
    with pytest.raises(ValueError, match="POSIX TEST"):
        journal.begin(plan)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    with pytest.raises(ValueError, match="canonical TEST"):
        j.TestBatchJournal(Path.cwd() / "v2-b04-journal", SITE)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(journal.root))
    with pytest.raises(ValueError, match="overlaps"):
        journal.begin(plan)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(journal.root.parent / "active"))
    alternative = journal.root.parent / "alternative"
    alternative.mkdir()
    journal.root.symlink_to(alternative, target_is_directory=True)
    with pytest.raises(ValueError, match="Reparse"):
        journal.begin(plan)
    assert not any(alternative.iterdir())


def test_partial_failure_on_second_destination_then_resume(candidate, monkeypatch):
    journal, plan = candidate
    journal.begin(plan)
    journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC])
    first = receipts(journal)[0]
    pin = first.stat().st_ino, first.read_bytes()
    publish = j._publish

    def no_space(fd, name, data):
        if name.endswith(".receipt"):
            raise OSError(errno.ENOSPC, "injected simulated destination write exhaustion")
        publish(fd, name, data)

    with monkeypatch.context() as patch:
        patch.setattr(j, "_publish", no_space)
        with pytest.raises(OSError) as error:
            journal.apply(plan, j.Step.HISTORY, PAYLOADS[j.Step.HISTORY])
        assert error.value.errno == errno.ENOSPC
    restart = j.TestBatchJournal(journal.root, SITE)
    assert restart.inspect(plan).completed_steps == (j.Step.STATIC,)
    assert restart.apply(plan, j.Step.HISTORY, PAYLOADS[j.Step.HISTORY]).completed == 2
    assert restart.finalize(plan).finalized
    assert pin == (first.stat().st_ino, first.read_bytes())


def test_immediate_child_exit_after_destination_before_journal(candidate):
    journal, plan = candidate
    script = """
import os
import sys
from pathlib import Path
from test_v2_batch_journal import j, make_plan, SITE, PAYLOADS

journal = j.TestBatchJournal(Path(sys.argv[1]), SITE)
plan = make_plan()
journal.begin(plan)
publish = j._publish
def terminate_after_receipt(fd, name, data):
    publish(fd, name, data)
    if name.endswith('.receipt'):
        os._exit(73)
j._publish = terminate_after_receipt
journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC])
"""
    env = dict(os.environ)
    repo = Path(__file__).resolve().parents[1]
    env["PYTHONPATH"] = os.pathsep.join((str(repo / "src"), str(repo / "tests")))
    process = subprocess.run(
        [sys.executable, "-c", script, str(journal.root)], cwd=repo, env=env,
        capture_output=True, text=True, timeout=20,
    )
    assert process.returncode == 73, process.stderr
    first = receipts(journal)[0]
    pin = first.stat().st_ino, first.read_bytes()
    assert journal.inspect(plan).completed == 0
    assert journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC]).completed == 1
    assert pin == (first.stat().st_ino, first.read_bytes())
    journal.apply(plan, j.Step.HISTORY, PAYLOADS[j.Step.HISTORY])
    assert journal.finalize(plan).finalized and len(receipts(journal)) == 2


@pytest.mark.parametrize("damage", ["receipt", "journal", "missing_receipt", "missing_journal"])
def test_fails_closed_if_durable_evidence_is_lost_or_changed(candidate, damage):
    journal, plan = candidate
    journal.begin(plan)
    journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC])
    path = receipts(journal)[0] if damage.endswith("receipt") else journal.root / SITE / "journal.json"
    if damage.startswith("missing"):
        path.unlink()
    else:
        path.write_bytes(path.read_bytes()[:-1] + b"!")
    with pytest.raises(j.JournalCorrupt):
        journal.begin(plan)


def test_two_processes_cannot_reserve_competing_ranges(candidate):
    journal, plan = candidate
    script = """
import sys
from pathlib import Path
from test_v2_batch_journal import j, make_plan, SITE
journal = j.TestBatchJournal(Path(sys.argv[1]), SITE)
first = int(sys.argv[2])
try:
    journal.begin(make_plan(first, first + 1))
except j.JournalConflict:
    raise SystemExit(19)
"""
    env = dict(os.environ)
    repo = Path(__file__).resolve().parents[1]
    env["PYTHONPATH"] = os.pathsep.join((str(repo / "src"), str(repo / "tests")))
    cmd = [sys.executable, "-c", script, str(journal.root)]
    with (
        subprocess.Popen([*cmd, "1"], cwd=repo, env=env) as one,
        subprocess.Popen([*cmd, "2"], cwd=repo, env=env) as two,
    ):
        assert sorted((one.wait(timeout=20), two.wait(timeout=20))) == [0, 19]
    accepted = plan if one.returncode == 0 else make_plan(2, 3)
    assert journal.inspect(accepted).completed == 0


def test_interrupted_atomic_replacement_retries_from_last_durable_intent(candidate, monkeypatch):
    journal, plan = candidate
    journal.begin(plan)
    replace_file = os.replace

    def fail_state(source, target, **kwargs):
        if target == "journal.json":
            raise OSError(errno.EIO, "injected journal rename failure")
        return replace_file(source, target, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_state)
        with pytest.raises(OSError):
            journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC])
    assert (journal.root / SITE / "journal.json.pending").exists()
    assert journal.inspect(plan).completed == 0
    assert journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC]).completed == 1
    assert not (journal.root / SITE / "journal.json.pending").exists()


def test_linked_destination_file_rejected_before_replay(candidate):
    journal, plan = candidate
    journal.begin(plan)
    journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC])
    receipt = receipts(journal)[0]
    unrelated = journal.root.parent / "unrelated"
    os.link(receipt, unrelated)
    before = unrelated.read_bytes()
    with pytest.raises(j.JournalCorrupt, match="unsafe"):
        journal.apply(plan, j.Step.STATIC, PAYLOADS[j.Step.STATIC])
    assert before == unrelated.read_bytes()
