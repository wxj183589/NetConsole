"""Real Ground product stop receipts, history presentation data and ownership protection."""

from __future__ import annotations

from hashlib import sha256

from fastapi.testclient import TestClient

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


def test_cold_existing_routes_distinguish_archive_conflict_and_preserve_legacy_error(legacy, monkeypatch):
    paths, _, repo, supervisor, client = legacy
    a = _start_and_save(client, supervisor, f23._FIRST)
    with monkeypatch.context() as fault:
        fault.setattr(supervisor.archive_service, "_write_zip", _fail_zip)
        zip_error = f23._stop(client, supervisor, a["run_id"])
    assert zip_error["archive_outcome"] == {"kind": "ZIP_FAILED"}
    b = _start_and_save(client, supervisor, f23._SECOND)
    blocked = f23._stop(client, supervisor, b["run_id"])
    expected = {"kind": "OWNERSHIP_CONFLICT", "conflicting_run_ids": [a["run_id"]]}
    assert blocked["archive_outcome"] == expected
    assert blocked["failure_code"] == zip_error["failure_code"] == "GROUND_UNATTENDED_ARCHIVE_FAILED"
    assert blocked["run_id"] == b["run_id"]
    assert blocked["result_summary"]["archive_status"] != "READY"
    assert blocked["result_summary"]["archive_sha256"] == ""
    for run in (a, b):
        root_paths = tuple(f23._active_raw(repo, run["run_id"]))
        assert root_paths and all(member not in str(blocked["archive_outcome"]) for member in root_paths)
    app2, cold_repo, supervisor2 = f23._legacy_app(paths, monkeypatch)
    try:
        with TestClient(app2) as restarted:
            op = restarted.get(_ROOT + f"/operations/{blocked['operation_id']}")
            assert op.status_code == 200 and op.json()["archive_outcome"] == expected
            last = restarted.get(_ROOT + "/operations/latest")
            assert last.status_code == 200 and last.json()["operation_id"] == blocked["operation_id"]
            runs = {record["run_id"]: record["archive_outcome"]
                    for record in restarted.get(_ROOT + "/runs").json()["items"]}
            assert runs == {a["run_id"]: {"kind": "ZIP_FAILED"}, b["run_id"]: expected}
            catalog = restarted.get(_ROOT + "/archives")
            assert catalog.status_code == 200
            assert all(item["archive_status"] != "READY" for item in catalog.json()["items"])
            assert not supervisor2.syslog_receiver.running
            # A stored record from before the additive receipt still has the
            # exact F23 failure reason, but no authority to invent owner IDs.
            older_summary = dict(blocked["result_summary"])
            older_summary.pop("archive_ownership_conflict")
            cold_repo.update_operation(blocked["operation_id"], result_summary=older_summary)
            legacy = restarted.get(_ROOT + f"/operations/{blocked['operation_id']}").json()
            assert legacy["failure_code"] == "GROUND_UNATTENDED_ARCHIVE_FAILED"
            assert legacy["archive_outcome"] == {"kind": "OWNERSHIP_CONFLICT"}
    finally:
        f23._close(supervisor2, app2)
