"""Real live/recovery projection ordering against isolated Raw and SQLite."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest

from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.syslog_runtime import (
    RawStreamWriter,
    SyslogUdpReceiver,
    UdpEnvelope,
    _PersistedEnvelope,
)


@pytest.mark.parametrize(
    ("late_recovery", "fail_first_live"),
    [
        pytest.param(True, False, id="recovery-late"),
        pytest.param(False, False, id="live-late"),
        pytest.param(True, True, id="live-transaction-rolls-back-and-retries"),
    ],
)
def test_late_snapshot_cannot_replace_newer_position(tmp_path, monkeypatch, late_recovery, fail_first_live):
    repo = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="test-site")
    receiver = SyslogUdpReceiver(repository=repo, site_id="test-site")
    receiver._run_id = "synthetic-run"
    ip = "192.0.2.10"
    mr = "synthetic-mr"
    receiver._endpoint_by_ip[ip] = [
        {"device_uuid": mr, "device_id": 1, "device_name": "MR-01", "train_id": "train-1",
         "train_no": "01", "mr_role": "CT"}
    ]

    def envelope(sequence, second):
        return UdpEnvelope(
            source_ip=ip, source_port=514,
            receive_time=f"2026-07-03T19:19:{second + 1:02d}.000+00:00",
            global_receive_sequence=sequence, source_receive_sequence=sequence,
            payload=(
                f"%Jul  3 19:19:{second:02d}:000 2026 MR-01 "
                "WMESH/5/MESH_LINKUP: Mesh link on interface WLAN-Radio1 is up: "
                f"peer MAC = 0200-0000-000{sequence}, peer radio mode = 1, RSSI = -55"
            ).encode(),
        )

    def enrich(parsed):
        suffix = parsed["peer_mac"][-1]
        return {
            **parsed,
            "details": {
                **parsed["details"],
                "peer_ap_id": f"ap-{suffix}",
                "peer_ap_name": f"Synthetic AP {suffix}",
                "peer_ap_mac": f"02:00:00:00:00:0{suffix}",
                "resolution_status": "PHYSICAL_AP",
            },
        }

    monkeypatch.setattr(receiver._ap_resolver, "enrich_parsed", enrich)
    old, new = envelope(1, 20), envelope(2, 30)
    historical, realtime = (old, new) if late_recovery else (new, old)
    raw_root = tmp_path / "active" / "2026-07-03" / "realtime"
    recovery_path = raw_root / "syslog" / "prior-recovered.ndjson"
    recovery_path.parent.mkdir(parents=True)
    old_bytes = (
        json.dumps({
            "raw_text": historical.payload.decode(), "receive_time": historical.receive_time, "source_ip": ip,
            "global_receive_sequence": historical.global_receive_sequence,
            "source_receive_sequence": historical.source_receive_sequence, "device_uuid": mr,
            "device_id": 1, "train_id": "train-1", "mr_role": "CT", "identity_status": "VERIFIED",
            "data_quality": "COMPLETE",
        }) + "\n"
    ).encode()
    recovery_path.write_bytes(old_bytes)
    old_id = "synthetic-recovered-raw"
    repo.upsert_raw_file({
        "file_id": old_id, "run_id": receiver._run_id, "data_type": "syslog",
        "relative_path": recovery_path.relative_to(tmp_path).as_posix(),
        "status": "RECOVERED", "parse_status": "PENDING_RECOVERY", "record_count": 1,
    })

    frozen, release = Event(), Event()
    original_publish = receiver._publish_projection_batch

    def publish(events, timeline, snapshots, **kwargs):
        is_recovery = old_id in kwargs.get("completed_raw_file_ids", ())
        if is_recovery == late_recovery:
            assert [item["current_ap_id"] for item in snapshots.values()] == ["ap-1"]
            frozen.set()
            assert release.wait(10), "did not release the paused old snapshot"
        return original_publish(events, timeline, snapshots, **kwargs)

    monkeypatch.setattr(receiver, "_publish_projection_batch", publish)
    original_commit = repo.commit_wmesh_projection_batch

    def commit(*args, **kwargs):
        states = list(kwargs["position_states"])
        assert all("_position_revision" not in state for state in states)
        return original_commit(*args, **{**kwargs, "position_states": states})

    monkeypatch.setattr(repo, "commit_wmesh_projection_batch", commit)
    writer = RawStreamWriter(
        root=raw_root, repository=repo, site_id=receiver.site_id, run_id=receiver._run_id,
        run_date="2026-07-03", data_type="syslog", flush_records=8, flush_interval_seconds=60,
    )
    receiver._writer = writer
    record, received = receiver._build_raw_record(realtime)
    new_id, new_line = writer.write(record, received)
    assert new_id != old_id and new_line == 1
    persisted = _PersistedEnvelope(realtime, record, new_id, new_line, realtime.receive_time)

    def live():
        receiver._process(realtime, persisted)
        receiver._checkpoint_parsed_record(persisted)
        if fail_first_live:
            original_commit = repo.commit_wmesh_projection_batch

            def missing_checkpoint(*args, **kwargs):
                # Actual SQLite rollback after it tried history/current writes.
                kwargs["raw_checkpoints"] = {
                    **kwargs["raw_checkpoints"], "unregistered-test-raw": 1,
                }
                return original_commit(*args, **kwargs)

            with monkeypatch.context() as fault:
                fault.setattr(repo, "commit_wmesh_projection_batch", missing_checkpoint)
                assert receiver._flush_events() is False
            assert repo.get_syslog_position_state(mr) is None
            assert not repo.list_wmesh_events(mr_id=mr)
        else:
            assert receiver._flush_events() is True
            assert repo.get_raw_file(new_id)["parse_status"] == "STREAMING@1"

    def replay():
        assert receiver.replay_pending_events()["events_projected"] == 1

    late, first = (replay, live) if late_recovery else (live, replay)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            delayed = executor.submit(late)
            try:
                assert frozen.wait(5), "did not reach the paused old snapshot"
                first()
                if not fail_first_live:
                    current = repo.get_syslog_position_state(mr)
                    assert current["current_ap_id"] == "ap-2"
            finally:
                release.set()
            delayed.result(timeout=10)
        if fail_first_live:
            assert repo.get_syslog_position_state(mr)["current_ap_id"] == "ap-1"
            assert receiver._flush_events() is True  # Same buffered valid batch.
            current = repo.get_syslog_position_state(mr)
            assert current["current_ap_id"] == "ap-2"
    finally:
        writer.close()

    assert recovery_path.read_bytes() == old_bytes
    old_record, new_record = repo.get_raw_file(old_id), repo.get_raw_file(new_id)
    assert old_record["parse_status"] == "PARSED"
    assert new_record["parse_status"] == "PARSED"
    live_lines = (tmp_path / new_record["relative_path"]).read_text().splitlines()
    assert [json.loads(line)["raw_text"] for line in live_lines] == [realtime.payload.decode()]
    assert {item["raw_file_id"] for item in repo.list_wmesh_events(mr_id=mr)} == {old_id, new_id}
    assert {
        item["details"]["raw_file_id"] for item in repo.list_events(receiver._run_id)
    } == {old_id, new_id}
    assert receiver.replay_pending_events()["events_projected"] == 0
    final = repo.get_syslog_position_state(mr)
    assert final["current_ap_id"] == "ap-2"
    assert final["previous_ap_id"] == "ap-1"
    assert final["position_event_count"] == 2
    assert final["last_position_commit_time"] == current["last_position_commit_time"]
