"""Real Ground product stop receipts, history presentation data and ownership protection."""

from __future__ import annotations

from hashlib import sha256

from tests import test_v2f_ground_stop_and_archive as f23

legacy = f23.legacy
_ROOT = f23._ROOT
_SITE = f23._SITE


def _start_and_save(client, supervisor, payload):
    run = f23._start(client, supervisor)
    f23._inject(supervisor.syslog_receiver, payload)
    f23._wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    return run


def _fail_zip(*_args, **_kwargs):
    raise OSError("F24 synthetic ZIP writer fault")


def _delete(client, identifier, *, confirm=True):
    return client.request("DELETE", _ROOT + f"/runs/{identifier}", json={"explicit_confirmation": confirm})


def test_history_deletion_cannot_forget_sole_owner_of_retained_raw(legacy, monkeypatch):
    paths, _, repo, supervisor, client = legacy
    older = _start_and_save(client, supervisor, f23._FIRST)
    older_id = older["run_id"]
    with monkeypatch.context() as fault:
        fault.setattr(supervisor.archive_service, "_write_zip", _fail_zip)
        stopped = f23._stop(client, supervisor, older_id)
    assert stopped["operation_state"] == "FAILED"
    previous = f23._active_raw(repo, older_id)
    [before] = repo.list_raw_files_for_run(older_id)
    assert (repo.db_path.parent / before["gzip_path"]).exists()

    # B's empty, independent run must not turn A's sole registered owner into
    # an orphan just before the existing same-day archive safety guard.
    other = f23._start(client, supervisor)
    assert other["run_id"] != older_id and other["run_date"] == older["run_date"]
    assert _delete(client, older_id, confirm=False).json()["detail"]["code"] == "CONFIRMATION_REQUIRED"
    denied = _delete(client, older_id)
    assert denied.status_code == 409, (denied.text, repo.get_raw_file(before["file_id"]))
    assert denied.json()["detail"]["code"] == "GROUND_RAW_OWNERSHIP_PROTECTED"
    assert repo.get_raw_file(before["file_id"]) == before
    assert f23._active_raw(repo, older_id) == previous
    close_other = f23._stop(client, supervisor, other["run_id"])
    assert close_other["operation_state"] == "FAILED" and close_other["result_summary"]["archive_status"] != "READY"
    assert not list(paths.ground_unattended_archives_dir(_SITE).glob("*.zip"))
    assert f23._active_raw(repo, older_id) == previous


def test_history_deletion_after_ready_archive_preserves_existing_zip_and_behavior(legacy):
    paths, _, repo, supervisor, client = legacy
    run = _start_and_save(client, supervisor, f23._SECOND)
    stopped = f23._stop(client, supervisor, run["run_id"])
    receipt = stopped["result_summary"]
    assert receipt["archive_status"] == "READY"
    row = repo.get_archive(receipt["archive_id"])
    assert not paths.ground_unattended_active_dir(_SITE, run["run_date"]).exists()
    stored = paths.ground_unattended_root(_SITE) / row["relative_path"]
    known_hash = sha256(stored.read_bytes()).hexdigest()
    assert _delete(client, run["run_id"]).status_code == 200
    assert repo.get_run(run["run_id"]) is None
    assert sha256(stored.read_bytes()).hexdigest() == known_hash == row["sha256"]
    persisted = client.post(_ROOT + f"/archives/{row['archive_id']}/verify")
    assert persisted.status_code == 200, persisted.text
    assert persisted.json()["validation"]["archive_sha256"] == known_hash
