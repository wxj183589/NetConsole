"""T13: real scoped Desktop deletion and readback on disposable TEST sites only."""
from __future__ import annotations

import io
import json
import zipfile
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep

import pytest

from netconsole.core.database import Database
from netconsole.models.api.ground_unattended import GroundUnattendedProfileDTO
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.ground_probe_facts import GroundProbeFactsRepository
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.archive_service import GroundUnattendedArchiveService
from netconsole.services.ground_unattended.history_v2_archive import ARCHIVE_ROOT_ENV
from tests.test_device_management_web_api import _task
from tests.test_site_storage_api import _client
from tests.test_v2d_lightweight_roundtrip import _call, _device, _inventory, _make_site, _switch

DEV = "/api/device-management/devices"
GROUND = "/api/rail-transit/ground-unattended"
SITE_A = "d27-origin"
SITE_B = "d27-other"
IP = "192.0.2.27"
RUN_DATE = "2026-12-18"
START = f"{RUN_DATE}T08:00:00+00:00"
OBSERVED = f"{RUN_DATE}T08:01:00+00:00"
END = f"{RUN_DATE}T08:05:00+00:00"
PORT = "GigabitEthernet1/0/1"
GUARD = {"require_optical_history_retention": True}


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_SITE_DATA_MODE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    with _client(tmp_path) as client:
        paths = client.app.state.paths
        assert paths.data_root.is_relative_to(tmp_path)
        assert paths.data_environment.mode.value == "test"
        for site in (SITE_A, SITE_B):
            _make_site(client, site)
        _switch(client, SITE_A)
        deadline = monotonic() + 10
        while monotonic() < deadline:
            health = _call(client, "GET", "/api/health")
            if health["runtime_services_ready"]:
                break
            assert health["runtime_services_status"] != "degraded", health["runtime_services_error"]
            sleep(0.05)
        else:
            pytest.fail("desktop runtime did not finish starting")
        yield client, paths


def _sha(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _confirmation(client, device, *, code=200, options=GUARD):
    return _call(client, "POST", f"{DEV}/delete-confirmation", code, json={
        "device_uuids": [device["device_uuid"]], **options,
    })


def _delete(client, device, token, *, code=200, options=GUARD):
    return _call(client, "POST", f"{DEV}/batch-delete", code, json={
        "device_uuids": [device["device_uuid"]], "confirmation_token": token, **options,
    })


def _optical(paths, uuid, value):
    DeviceFactRepository(Database(paths.site_db_path(SITE_A))).append_optical_history({
        "device_uuid": uuid, "interface_name": PORT, "rx_power": value, "collected_at": OBSERVED,
    })


def _device_history(client, uuid, site=SITE_A):
    return _call(client, "GET", f"{DEV}/{uuid}/history", params={
        "kind": "optical", "object_name": PORT, "expected_site_id": site,
    })


def _make_ground_evidence(paths, site, uuid, local_id, archive_root: Path):
    repository = GroundUnattendedRepository(paths.ground_unattended_db_path(site), site_id=site)
    run_id = f"history-{site}"
    repository.create_or_get_run(run_id=run_id, run_date=RUN_DATE, scheduled_start_at=START, scheduled_end_at=END)
    repository.update_run(run_id, state="COMPLETED", actual_started_at=START, actual_ended_at=END)
    raw_path = paths.ground_unattended_active_dir(site, RUN_DATE) / "realtime" / "syslog" / "history.ndjson"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps({
        "received_at": OBSERVED, "raw_text": "sanitized synthetic WMESH archive fixture",
        "device_uuid": uuid, "device_id": local_id, "source_ip": IP,
    }) + "\n").encode()
    raw_path.write_bytes(raw)
    repository.upsert_raw_file({
        "file_id": f"history-file-{site}", "run_id": run_id, "device_uuid": uuid,
        "data_type": "syslog", "relative_path": raw_path.relative_to(repository.db_path.parent).as_posix(),
        "start_time": OBSERVED, "end_time": OBSERVED, "record_count": 1, "size_bytes": len(raw),
        "sha256": sha256(raw).hexdigest(), "status": "CLOSED", "archive_status": "PENDING",
    })
    assert repository.insert_wmesh_events([{
        "run_id": run_id, "device_uuid": uuid, "device_id": local_id, "train_id": "train-test",
        "event_type": "MESH_ACTIVELINK_SWITCH", "receive_time": OBSERVED, "event_time": OBSERVED,
        "source_ip": IP, "previous_peer_mac": "0200-0000-0001", "peer_mac": "0200-0000-0002",
        "data_quality": "COMPLETE", "raw_file_id": f"history-file-{site}", "raw_line_number": 1,
    }]) == 1
    result = GroundUnattendedArchiveService(paths, site_id=site, repository=repository).archive_run(
        run_id, GroundUnattendedProfileDTO(site_id=site),
    )
    assert result.success, result
    row = repository.get_archive(result.archive_id)
    bundle = repository.db_path.parent / row["relative_path"]
    assert _sha(bundle) == row["sha256"]
    with zipfile.ZipFile(bundle) as opened:
        member = next(x for x in opened.namelist() if x.endswith("/history.ndjson"))
        assert opened.read(member) == raw
    # Explicit isolated immutable History V2 index; its source content is the
    # same product Ground repository, not reconstructed from device addresses.
    archive_index = archive_root / "sites" / site / "files/rail_transit/ground_unattended/index.sqlite"
    archive_index.parent.mkdir(parents=True, exist_ok=True)
    with closing(Database(repository.db_path).connect_readonly()) as source, closing(Database(archive_index).connect()) as dest:
        source.backup(dest)
    store = GroundProbeFactsRepository.alongside(repository.db_path, site)
    heartbeat = (json.dumps({
        "site_id": site, "mr_id": uuid, "train_id": "train-test", "ts": OBSERVED,
        "ok": True, "rtt_ms": 27.5,
    }) + "\n").encode()
    assert store.ingest(io.BytesIO(heartbeat), source="heartbeat", segment_id=run_id,
                        sha256=sha256(heartbeat).hexdigest(), expected_records=1) == 1
    return repository, result.archive_id, (bundle, archive_index, store.path), raw


def test_desktop_delete_retains_ground_archive_original_identity(desktop, tmp_path, monkeypatch):
    client, paths = desktop
    origin = _device(client, "D27 retired asset", IP, None)
    old_uuid = origin["device_uuid"]
    old_id = _inventory(paths, SITE_A)[0]["local_id"]
    archive_root = tmp_path / "immutable-ground"
    monkeypatch.setenv(ARCHIVE_ROOT_ENV, str(archive_root))
    repo_a, archive_a, files_a, bytes_a = _make_ground_evidence(paths, SITE_A, old_uuid, old_id, archive_root)

    def history(site, uuid, *, code=200):
        return _call(client, "GET", f"{GROUND}/history-v2/archive/wmesh-switches", code, params={
            "expected_site_id": site, "mr_id": uuid, "start_time": START, "end_time": END,
        })

    def report(uuid):
        return _call(client, "GET", f"{GROUND}/history/probe-facts", params={
            "mr_id": uuid, "start": START, "end": END, "group_by": "mr_id",
        })

    def verify(archive):
        return _call(client, "POST", f"{GROUND}/archives/{archive}/verify")

    def assert_origin():
        view = history(SITE_A, old_uuid)
        assert view["site_id"] == SITE_A and view["mr_id"] == old_uuid
        assert len(view["items"]) == 1
        row = view["items"][0]
        assert row["device_uuid"] == old_uuid
        assert row["raw_file_id"] == f"history-file-{SITE_A}" and row["raw_line_number"] == 1
        assert row["direction_status"] == "reported"
        facts = report(old_uuid)
        assert facts["site_id"] == SITE_A and facts["rows"][0]["mr_id"] == old_uuid
        assert facts["totals"]["probe_total"] == 1 and facts["totals"]["rtt_avg_ms"] == 27.5
        validation = verify(archive_a)["validation"]
        assert validation["status"] == "READY" and validation["archive_sha256"] == _sha(files_a[0])

    assert_origin()
    pins_a = tuple(_sha(path) for path in files_a)
    registry_a = repo_a.get_archive(archive_a)
    raw_registry_a = repo_a.get_raw_file(f"history-file-{SITE_A}")
    assert raw_registry_a["sha256"] == sha256(bytes_a).hexdigest()
    token = _confirmation(client, origin)["confirmation_token"]
    # Cancel by not submitting; later site switching may not allow stale use.
    assert _inventory(paths, SITE_A)[0]["device_uuid"] == old_uuid
    _switch(client, SITE_B)
    other = _device(client, "D27 independent asset", IP, None)
    other_uuid = other["device_uuid"]
    other_id = _inventory(paths, SITE_B)[0]["local_id"]
    assert other_uuid != old_uuid and other_id == old_id
    repo_b, archive_b, files_b, bytes_b = _make_ground_evidence(paths, SITE_B, other_uuid, other_id, archive_root)
    pins_b = tuple(_sha(path) for path in files_b)
    registry_b = repo_b.get_archive(archive_b)
    raw_registry_b = repo_b.get_raw_file(f"history-file-{SITE_B}")
    assert raw_registry_b["sha256"] == sha256(bytes_b).hexdigest()
    assert bytes_b != bytes_a
    assert history(SITE_A, old_uuid, code=409)["detail"]["code"] == "GROUND_SITE_CHANGED"
    assert history(SITE_B, old_uuid)["items"] == []
    assert report(old_uuid)["totals"]["probe_total"] == 0
    assert history(SITE_B, other_uuid)["items"][0]["device_uuid"] == other_uuid
    assert verify(archive_b)["validation"]["archive_sha256"] == pins_b[0]
    assert _delete(client, origin, token, code=409)["detail"]["code"] == "DEVICE_DELETE_CONFLICT"
    _switch(client, SITE_A)
    assert_origin()
    result = _delete(client, origin, token)
    assert result["deleted"] == 1
    assert _delete(client, origin, token) == result
    assert _inventory(paths, SITE_A) == []
    assert_origin()

    replacement = _device(client, "D27 replacement asset", IP, None)
    new_uuid = replacement["device_uuid"]
    assert new_uuid not in {old_uuid, other_uuid}
    assert _inventory(paths, SITE_A)[0]["local_id"] != old_id  # normal AUTOINCREMENT
    assert history(SITE_A, new_uuid)["items"] == []
    assert report(new_uuid)["totals"]["probe_total"] == 0
    assert report(other_uuid)["totals"]["probe_total"] == 0
    assert_origin()

    # Deliberately force an allocator reuse only in this disposable TEST
    # database to exercise the identity conflict a restored local map can
    # have. The replacement itself still goes through the real create API.
    replacement_token = _confirmation(client, replacement)["confirmation_token"]
    assert _delete(client, replacement, replacement_token)["deleted"] == 1
    with closing(Database(paths.site_db_path(SITE_A)).connect()) as conn, conn:
        assert conn.execute(
            "UPDATE sqlite_sequence SET seq=? WHERE name='devices'", (old_id - 1,),
        ).rowcount == 1
    reused = _device(client, "D27 equal local index is not identity", IP, None)
    repeated_uuid = reused["device_uuid"]
    assert repeated_uuid not in {old_uuid, new_uuid, other_uuid}
    assert _inventory(paths, SITE_A)[0]["local_id"] == old_id
    assert history(SITE_A, repeated_uuid)["items"] == []
    assert report(repeated_uuid)["totals"]["probe_total"] == 0
    assert_origin()

    assert tuple(_sha(path) for path in files_a) == pins_a
    assert tuple(_sha(path) for path in files_b) == pins_b
    assert repo_a.get_archive(archive_a) == registry_a
    assert repo_b.get_archive(archive_b) == registry_b
    assert repo_a.get_raw_file(f"history-file-{SITE_A}") == raw_registry_a
    assert repo_b.get_raw_file(f"history-file-{SITE_B}") == raw_registry_b


def test_desktop_retention_request_must_not_purge_legacy_optical_history(desktop):
    client, paths = desktop
    device = _device(client, "D27 historical optics", IP, None)
    uuid = device["device_uuid"]
    _optical(paths, uuid, -14.25)
    before = _device_history(client, uuid)
    assert before["total"] == 1
    assert float(before["items"][0]["values"]["rx_power"]) == -14.25
    guarded = _confirmation(client, device, code=409)
    assert guarded["detail"]["code"] == "DEVICE_DELETE_OPTICAL_HISTORY_AT_RISK"
    assert guarded["detail"]["device_uuids"] == [uuid]
    assert _device_history(client, uuid) == before
    assert _inventory(paths, SITE_A)[0]["device_uuid"] == uuid


def test_desktop_legacy_permanent_delete_still_requires_and_honors_legacy_consent(desktop):
    client, paths = desktop
    device = _device(client, "D27 legacy destructive option", IP, None)
    uuid = device["device_uuid"]
    database = Database(paths.site_db_path(SITE_A))
    _optical(paths, uuid, -28.5)
    assert _device_history(client, uuid)["total"] == 1
    token = _confirmation(client, device, options={})
    assert token["history_counts"]["other_records"] == 1
    # Preview alone, i.e. cancelling the confirmation, removes nothing.
    assert _device_history(client, uuid)["total"] == 1
    assert _delete(client, device, token["confirmation_token"], options={})["deleted"] == 1
    with closing(database.connect_readonly()) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM device_optical_modules_history WHERE device_uuid=?", (uuid,),
        ).fetchone()[0] == 0


def test_desktop_retention_token_cannot_change_policy_and_rechecks_in_delete_transaction(
    desktop, monkeypatch,
):
    client, paths = desktop
    device = _device(client, "D27 late optical observation", IP, None)
    uuid = device["device_uuid"]
    tasks = client.app.state.device_management_service.task_service.repository(SITE_A)
    tasks.save(replace(_task("d27-late-optical-task", uuid, success=True), site_name=SITE_A))
    confirmation = _confirmation(client, device)
    assert confirmation["history_counts"]["tasks"] == 1
    guarded = confirmation["confirmation_token"]
    legacy = _confirmation(client, device, options={})["confirmation_token"]
    assert _delete(client, device, guarded, code=409, options={})["detail"]["code"] == "DEVICE_DELETE_CONFLICT"
    assert _delete(client, device, legacy, code=409)["detail"]["code"] == "DEVICE_DELETE_CONFLICT"

    original_delete = DeviceRepository.delete_many_by_uuid

    def writer_after_preview(repository, selected, **options):
        # Another scoped writer commits an observation after the final service
        # preview. The real repository must check inside its transaction.
        assert selected == [uuid]
        _optical(paths, uuid, -16.75)
        return original_delete(repository, selected, **options)

    monkeypatch.setattr(DeviceRepository, "delete_many_by_uuid", writer_after_preview)
    blocked = _delete(client, device, guarded, code=409)
    assert blocked["detail"]["code"] == "DEVICE_DELETE_OPTICAL_HISTORY_AT_RISK"
    assert blocked["detail"]["device_uuids"] == [uuid]
    row = _device_history(client, uuid)
    assert row["total"] == 1 and float(row["items"][0]["values"]["rx_power"]) == -16.75
    assert _inventory(paths, SITE_A)[0]["device_uuid"] == uuid
    assert tasks.get("d27-late-optical-task") is not None  # staged task deletion rolled back
    assert _delete(client, device, guarded, code=409)["detail"]["code"] == "DEVICE_DELETE_CONFLICT"
