from __future__ import annotations

import base64
import errno
import gzip
import hashlib
import json
import threading
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.api.ground_unattended_router import router
from netconsole.core.feature_flags import FeatureGate
from netconsole.core.paths import PathResolver
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.application_service import GroundUnattendedApplicationService
from netconsole.services.ground_unattended.supervisor import GroundUnattendedSupervisor
from netconsole.services.ground_unattended.syslog_ingress_policy import (
    INGRESS_SPOOL_ENV,
    ingress_evidence_paths,
    ingress_spool_budget,
)
from netconsole.services.ground_unattended.syslog_runtime import RawStreamWriter, SyslogUdpReceiver
from tests.test_ground_unattended_schedule import _BaseQuery, _MeshQuery, _VehicleQuery, _network_service
from tests.test_ground_unattended_syslog_v2_stress import _dual_transport_port, _wait

ROOT = "/api/rail-transit/ground-unattended"
SITE = "site-a"


def _raw_records(repo: GroundUnattendedRepository) -> list[tuple[int, bytes]]:
    result = []
    for row in repo.list_raw_files(data_type="syslog"):
        original = repo.db_path.parent / row["relative_path"]
        compressed = repo.db_path.parent / (row.get("gzip_path") or "")
        if original.is_file():
            with original.open("rb") as handle:
                lines = list(handle)
        else:
            with gzip.open(compressed, "rb") as handle:
                lines = list(handle)
        assert hashlib.sha256(b"".join(lines)).hexdigest() == row["sha256"]
        for line in lines:
            value = json.loads(line)
            result.append((value["global_receive_sequence"], base64.b64decode(value["raw_bytes_base64"])))
    return result


@pytest.mark.parametrize("value, expected", [(None, 0), ("1", 1024), ("262144", 256 * 1024**2)])
def test_budget_explicit_bounded_kib(value, expected):
    assert ingress_spool_budget(value) == expected


@pytest.mark.parametrize("value", ["", "0", "262145", "NaN", "1.5", "-5", " 1", "１"])
def test_misconfigured_budget_fails_not_silently_unlimited(value):
    with pytest.raises(ValueError, match=INGRESS_SPOOL_ENV):
        ingress_spool_budget(value)


@pytest.mark.parametrize("mode", ["healthy", "cap", "reserve", "append_error", "raw_error"])
def test_product_ingress_budget_fifo_recovery_gap_and_archive(tmp_path, monkeypatch, mode):
    monkeypatch.delenv("NETCONSOLE_COLLECTION_MODE", raising=False)
    monkeypatch.setenv(INGRESS_SPOOL_ENV, "2")
    paths = PathResolver(tmp_path / "app", tmp_path / "data")
    paths.site_dir(SITE).mkdir(parents=True)
    repo = GroundUnattendedRepository(paths.ground_unattended_db_path(SITE), site_id=SITE)
    repo.save_profile(repo.get_profile().model_copy(update={
        "enabled": True, "syslog_server_ip": "192.0.2.110", "syslog_server_port": _dual_transport_port(),
        "udp_queue_capacity": 100, "storage_critical_free_gb": 0.25,
    }))
    supervisor = GroundUnattendedSupervisor(
        paths, site_id=SITE, repository=repo, base_query=_BaseQuery(), mesh_query=_MeshQuery(),
        vehicle_query=_VehicleQuery(), network_service=_network_service(),
        now_provider=lambda: datetime.fromisoformat("2026-09-04T15:00:00+08:00"),
    )
    receiver = supervisor.syslog_receiver
    start_receiver = receiver.start

    def start_loopback(**options):
        assert options["listen_host"] == "192.0.2.110"
        return start_receiver(**{**options, "listen_host": "127.0.0.1"})

    monkeypatch.setattr(receiver, "start", start_loopback)
    monkeypatch.setattr(supervisor, "_schedule_arp_poll", lambda *_: None)
    monkeypatch.setattr(supervisor, "_ensure_ac_resident_pollers", lambda *_: None)
    monkeypatch.setattr(supervisor, "_poll_if_due", lambda *_args, **_kwargs: None)
    app = FastAPI()
    app.state.feature_gate = FeatureGate(root=paths.app_root, packaged_runtime=False)
    app.state.feature_gate.features["module.ground_unattended"].update(enabled=True)
    app.state.ground_unattended_application_service = GroundUnattendedApplicationService(
        paths, site_id=SITE, repository=repo, supervisor=supervisor, network_service=_network_service(),
    )
    app.include_router(router, prefix="/api")

    first, second, partial = threading.Event(), threading.Event(), threading.Event()
    release_first, release_second, release_partial = threading.Event(), threading.Event(), threading.Event()
    write = RawStreamWriter.write

    def hold_write(writer, record, time):
        sequence = record["global_receive_sequence"]
        if sequence == 1:
            first.set()
            assert release_first.wait(7)
        elif sequence == 103 and mode == "cap":
            partial.set()
            assert release_partial.wait(7)
        elif sequence == 102 and mode == "raw_error":
            raise OSError(errno.ENOSPC, "injected Raw target error before append")
        elif sequence == 112 and mode == "cap":
            second.set()
            assert release_second.wait(7)
        return write(writer, record, time)

    monkeypatch.setattr(RawStreamWriter, "write", hold_write)
    payloads = {}

    def submit(seq):
        payload = (
            f"<134>%Jul  3 19:19:27:496 2026 FIXTURE WMESH/5/MESH_LINKUP: "
            f"Mesh link on interface WLAN-Radio1 is up: peer MAC = 0200-0000-{seq:04x}, "
            "peer radio mode = 1, RSSI = -55"
        ).encode()
        payloads[seq] = payload
        receiver._enqueue_tcp_frame(payload, ("192.0.2.40", 1514))

    def health(client):
        response = client.get(f"{ROOT}/health")
        assert response.status_code == 200, response.text
        return response.json()

    try:
        with TestClient(app) as client:
            response = client.post(f"{ROOT}/start", json={"mode": "STANDARD", "expected_site_id": SITE})
            assert response.status_code == 202, response.text
            supervisor._tick()
            run = repo.get_active_run()
            assert run["state"] == "RUNNING"
            run_id = str(run["run_id"])
            active = paths.ground_unattended_active_dir(SITE, str(run["run_date"]))
            spool, gap = ingress_evidence_paths(active, run_id)
            submit(1)
            assert first.wait(3)
            for seq in range(2, 103):
                submit(seq)
            assert spool.stat().st_size > 0  # 100 in RAM, one writer in flight, and one spill.
            assert health(client)["ingress_spool_pending_count"] == 1
            assert receiver._ingress_spool_reserve == 256 * 1024**2
            rejected = []
            if mode == "cap":
                for seq in range(103, 111):
                    before = receiver._ingress_spool_rejected
                    submit(seq)
                    if receiver._ingress_spool_rejected != before:
                        rejected.append(seq)
                snap = health(client)
                assert snap["ingress_spool_state"] == "SATURATED"
                assert snap["ingress_spool_reason"] == "SYSLOG_INGRESS_SPOOL_LIMIT"
                assert snap["ingress_spool_limit_bytes"] == 2048
                assert 0 < snap["ingress_spool_bytes"] == spool.stat().st_size <= 2048
                release_first.set()
                assert partial.wait(5)
                assert health(client)["written"] == 102
                submit(111)
                rejected.append(111)
                assert receiver._ingress_spool_rejected == len(rejected)
                release_partial.set()
                _wait(lambda: receiver.health_snapshot()["ingress_spool_state"] == "READY", timeout=7)
                assert spool.stat().st_size == 0
                submit(112)
                assert second.wait(3)
                for seq in range(113, 221):
                    before = receiver._ingress_spool_rejected
                    submit(seq)
                    if receiver._ingress_spool_rejected != before:
                        rejected.append(seq)
                assert spool.stat().st_size > 0 and min(rejected) < 111 < max(rejected)
                assert health(client)["ingress_spool_rejected_count"] == len(rejected)
            elif mode == "reserve":
                from netconsole.services.ground_unattended import syslog_runtime

                real_usage = syslog_runtime.shutil.disk_usage

                def disk_usage(path):
                    real = real_usage(path)
                    return real._replace(free=receiver._ingress_spool_reserve) if Path(path) == spool.parent else real

                with monkeypatch.context() as context:
                    context.setattr(syslog_runtime.shutil, "disk_usage", disk_usage)
                    submit(103)
                    rejected.append(103)
                    snap = health(client)
                    assert snap["ingress_spool_state"] == "DISK_RESERVE"
                    assert snap["ingress_spool_reason"] == "SYSLOG_INGRESS_DISK_RESERVE"
                submit(104)
            elif mode == "append_error":
                real_handle = receiver._disk_spool_handle

                class PartialError:
                    def __getattr__(self, name):
                        return getattr(real_handle, name)

                    def write(self, data):
                        real_handle.write(data[:15])
                        raise OSError(errno.ENOSPC, "injected overflow write error")

                prior = spool.read_bytes()
                with monkeypatch.context() as context:
                    context.setattr(receiver, "_disk_spool_handle", PartialError())
                    submit(103)
                    rejected.append(103)
                    snap = health(client)
                    assert snap["ingress_spool_reason"] == "SYSLOG_INGRESS_SPOOL_WRITE_FAILED"
                assert spool.read_bytes() == prior
                submit(104)
            else:
                submit(103)
            release_first.set()
            release_second.set()
            if mode == "raw_error":
                _wait(lambda: receiver.health_snapshot()["ingress_spool_state"] == "RECOVERY_REQUIRED", timeout=7)
                snap = health(client)
                assert snap["ingress_spool_reason"] == "SYSLOG_INGRESS_RAW_RECEIPT_UNCONFIRMED"
                assert snap["raw_write_failed_count"] == 1
                assert snap["ingress_spool_pending_count"] == 2
                assert snap["ingress_spool_rejected_count"] == snap["dropped"] == 0
                pending_bytes = spool.read_bytes()
            else:
                _wait(lambda: receiver.health_snapshot()["written"] == len(payloads) - len(rejected), timeout=7)
                _wait(lambda: receiver.health_snapshot()["ingress_spool_state"] == "READY", timeout=7)
                snap = health(client)
                assert snap["ingress_gap_recorded"] is (mode != "healthy")
                assert snap["ingress_spool_pending_count"] == 0
                assert snap["ingress_spool_rejected_count"] == snap["dropped"] == len(rejected)
                assert sum(snap["ingress_spool_rejected_by_reason"].values()) == len(rejected)
                assert snap["received"] == snap["written"] + len(rejected)
                assert snap["raw_write_failed_count"] == 0 and spool.stat().st_size == 0
                assert gap.exists() is (mode != "healthy")

            response = client.post(f"{ROOT}/stop-and-archive")
            assert response.status_code == 202, response.text
            supervisor._tick()
            operation = repo.latest_operation(run_id=run_id)
            if mode == "healthy":
                assert operation["operation_state"] == "COMPLETED", operation
                archive = repo.get_archive_by_run(run_id)
                assert archive and archive["archive_status"] == "READY"
                zip_path = paths.ground_unattended_root(SITE) / archive["relative_path"]
                with zipfile.ZipFile(zip_path) as archive_zip:
                    assert archive_zip.testzip() is None
                    assert not any("_spool" in name for name in archive_zip.namelist())
                return
            assert operation["operation_state"] == "FAILED", operation
            result = operation["result_summary"]
            assert "SYSLOG_RAW_INCOMPLETE" in {item["code"] for item in result["stop_failures"]}
            if mode == "raw_error":
                assert result["syslog_stop_state"] == "INGRESS_RECOVERY_REQUIRED"
                assert spool.read_bytes() == pending_bytes
                assert result["syslog"]["ingress_spool_pending_count"] == 2
            else:
                assert result["syslog"]["ingress_spool_rejected_count"] == len(rejected)
                assert not result["syslog"]["data_complete"]
            # Even an independent archive call (e.g. restart) must not publish this run.
            assert not supervisor.archive_service.archive_run(run_id, repo.get_profile()).success
            assert not repo.list_archives()
            committed = _raw_records(repo)
            assert committed == [
                (seq, payload) for seq, payload in payloads.items()
                if seq not in rejected and not (mode == "raw_error" and seq >= 102)
            ]
            offline = SyslogUdpReceiver(repository=repo, site_id=SITE)
            offline._run_id = run_id
            offline.replay_pending_events(max_records=1000)
            assert offline.replay_pending_events(max_records=1000)["events_projected"] == 0
            assert _raw_records(repo) == committed
            if mode == "raw_error":
                with pytest.raises(OSError, match="SYSLOG_INGRESS_UNCONFIRMED_COPY"):
                    offline.start(
                        run_id=run_id, run_date=str(run["run_date"]), active_dir=active,
                        listen_host="127.0.0.1", listen_port=0, queue_capacity=100,
                        flush_records=100, flush_interval_seconds=1,
                        event_batch_size=10, event_batch_interval_seconds=0.1,
                    )
                assert spool.read_bytes() == pending_bytes  # Also retained with opt-in off.
    finally:
        release_first.set()
        release_second.set()
        release_partial.set()
        receiver.stop()
        for worker in (supervisor._config_executor, supervisor._ac_basic_executor, supervisor._arp_executor):
            worker.shutdown(wait=True, cancel_futures=True)
