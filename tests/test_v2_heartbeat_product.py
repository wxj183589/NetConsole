"""Actual HeartbeatSupervisor and native-loop simulation. No executable or field I/O."""

from __future__ import annotations

import io
import json
import os
from tempfile import TemporaryDirectory
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace
from uuid import UUID

import pytest

from netconsole.core.paths import PathResolver
from netconsole.core.ping import fping_v5_runner as native
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.v2_identity_contract import ObservationKey, StreamKey
from netconsole.models.api.ground_unattended import HeartbeatConfigDTO
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from netconsole.services.ground_unattended.heartbeat_supervisor import (
    HEARTBEAT_STREAM_ID,
    HeartbeatSupervisor,
)
from netconsole.services.ground_unattended.heartbeat_v2 import HeartbeatRawDrainIncomplete, HeartbeatV2Output
from netconsole.storage.v2_collection_file_raw import FileReceiptSink


SITE = str(UUID(int=123))
A = "192.0.2.11"
B = "192.0.2.12"


def _line(address):
    return (
        b'{"resp":{"host":"'
        + address.encode()
        + b'","seq":0,"size":64,"rtt":0.25}}\r\n'
    )


@pytest.fixture
def owner(monkeypatch, tmp_path, request):
    if os.name != "posix":
        pytest.skip("POSIX isolated native output receipt")
    base = repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
    task = base / "c05-native"
    task.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=task) as temp:
        run_root = Path(temp)
        active = run_root / "product-active"
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        paths = PathResolver(tmp_path / "app", active)
        mode = getattr(request, "param", CollectionMode.STANDARD)
        timed, site_alias = False, "demo"
        if isinstance(mode, tuple):
            mode, expects_incomplete, *extra = mode
            timed = bool(extra and extra[0])
            if len(extra) > 1:
                site_alias = extra[1]
        else:
            expects_incomplete = False
        repo = GroundUnattendedRepository(
            paths.ground_unattended_db_path(site_alias), site_id=site_alias
        )
        repo.sync_inventory(
            trains=[{"train_id": "train-1", "train_no": "001"}],
            endpoints=[
                {
                    "device_uuid": "mr-1",
                    "train_id": "train-1",
                    "mr_role": "CT",
                    "management_ip": A,
                    "backup_management_ip": B,
                }
            ],
        )
        repo.save_heartbeat_config(HeartbeatConfigDTO(enabled=True, warmup_seconds=0))
        sink = HeartbeatV2Output(
            site_alias,
            SITE,
            run_root / "v2-capture",
            mode=mode,
            timed_witness=timed,
        )
        supervisor = HeartbeatSupervisor(
            paths,
            site_id=site_alias,
            repository=repo,
            base_query=SimpleNamespace(),
            v2_output=sink,
        )
        supervisor._inventory_refresh_at = float("inf")
        try:
            yield supervisor, sink.capture_root
        finally:
            if expects_incomplete:
                with pytest.raises(HeartbeatRawDrainIncomplete, match="HEARTBEAT_RAW_INCOMPLETE"):
                    supervisor.close()
            else:
                supervisor.close()


def _simulate(monkeypatch, root, output):
    children = []

    class FakeChild:
        def __init__(self, args, **options):
            assert options["env"]["NETCONSOLE_FPING_HEARTBEAT"] == "1"
            assert options["stderr"] is native.subprocess.STDOUT
            assert options["text"] is False
            # The roster already exists before the child could emit bytes.
            assert list(root.glob("*/source.json"))
            self.args = args
            self.stdout = io.BytesIO(output)
            children.append(self)

        def poll(self):
            return 0

    monkeypatch.setattr(
        native,
        "resolve_fping_v5_paths",
        lambda *_: SimpleNamespace(fping_path=Path("/never-called")),
    )
    monkeypatch.setattr(native.subprocess, "Popen", FakeChild)
    monkeypatch.setattr(
        native,
        "shutdown_manager",
        SimpleNamespace(
            register_process=lambda *a, **k: None, unregister_process=lambda *_: None
        ),
    )
    return children


def _join(supervisor):
    for worker in tuple(supervisor.fleet_ping._workers.values()):
        worker.thread.join(10)
        assert not worker.thread.is_alive()


def _load_scopes(root):
    return [json.loads(p.read_bytes()) for p in sorted(root.glob("*/source.json"))]


def test_resident_native_shard_durable_before_parser_and_projection(owner, monkeypatch):
    supervisor, root = owner
    payload = [_line(A), _line(B), b"diagnostic \xff"]
    children = _simulate(monkeypatch, root, b"".join(payload))
    parsed = []
    real = native.parse_fping_v5_json_line

    def parse(line, *args):
        scope = _load_scopes(root)[0]
        seq = len(parsed) + 1
        stream = StreamKey(**scope["stream"])
        read = (
            FileReceiptSink(root, stream).replay(ObservationKey(stream, seq)).received
        )
        assert read.capture.payload == payload[seq - 1]
        assert read.capture.format.value == "process_output_bytes"
        assert read.capture.role.value == "UNKNOWN"
        assert stream.site_id == SITE
        parsed.append(line)
        return real(line, *args)

    monkeypatch.setattr(native, "parse_fping_v5_json_line", parse)
    supervisor._tick()
    _join(supervisor)
    assert len(children) == 1 and children[0].args[-2:] == [A, B]
    assert len(parsed) == 3
    roster = _load_scopes(root)[0]["metadata"]["targets"]
    assert roster == [
        {"ip": A, "mr_id": "mr-1", "address_role": "PRIMARY"},
        {"ip": B, "mr_id": "mr-1", "address_role": "BACKUP"},
    ]
    # Both samples went through the existing target attribution and business state.
    supervisor.fleet_ping.flush_summaries()
    assert supervisor.fleet_ping.sample_count == 2
    assert {
        row["target_ip"]
        for row in supervisor.repository.ping_summary_totals(HEARTBEAT_STREAM_ID)
    } == {A, B}
    with pytest.raises(PermissionError, match="site-bound"):
        supervisor.v2_output.guard(
            "wrong", supervisor.paths.data_root, supervisor.repository.db_path
        )


def test_failed_receipt_never_projects_record_and_reports_failure(owner, monkeypatch):
    supervisor, root = owner
    _simulate(monkeypatch, root, _line(A) + _line(B))
    real = FileReceiptSink.commit

    def fail_second(sink, item):
        if item.key.sequence == 2:
            # Model cancellation racing a failure, not an excuse to mask it.
            for worker in supervisor.fleet_ping._workers.values():
                worker.stop_event.set()
            raise OSError("fixture disk full")
        return real(sink, item)

    monkeypatch.setattr(FileReceiptSink, "commit", fail_second)
    supervisor._tick()
    _join(supervisor)
    stream = StreamKey(**_load_scopes(root)[0]["stream"])
    reopened = FileReceiptSink(root, stream)
    assert reopened.replay(ObservationKey(stream, 1)).received.capture.payload == _line(
        A
    )
    with pytest.raises(FileNotFoundError):
        reopened.replay(ObservationKey(stream, 2))
    assert supervisor.fleet_ping.sample_count == 1
    assert "FpingOutputError" in supervisor.status().last_error


def test_restart_preserves_earlier_process_sessions(owner, monkeypatch):
    supervisor, root = owner
    _simulate(monkeypatch, root, _line(A))
    supervisor._tick()
    _join(supervisor)
    first = _load_scopes(root)[0]
    supervisor.close()
    supervisor._tick()
    _join(supervisor)
    scopes = _load_scopes(root)
    assert len(scopes) == 2
    streams = [StreamKey(**value["stream"]) for value in scopes]
    assert all(stream.source_id == first["stream"]["source_id"] for stream in streams)
    assert len({stream.session_id for stream in streams}) == 2
    assert len({stream.generation_id for stream in streams}) == 2
    for stream in streams:
        result = FileReceiptSink(root, stream).replay(ObservationKey(stream, 1))
        assert result.received.capture.payload == _line(A)


def _ban_business(supervisor, monkeypatch):
    from netconsole.services.ground_unattended import fleet_ping, heartbeat_supervisor

    def no_business(*_a, **_kw):
        pytest.fail(
            "COLLECT_ONLY called a business parser, projection, archive, or analysis service"
        )

    for obj, names in (
        (native, ("parse_fping_v5_json_line",)),
        (
            fleet_ping,
            (
                "RawCompressionWorker",
                "RawStreamWriter",
                "GroundUnattendedTimelineCorrelator",
                "_ProbeResults",
            ),
        ),
        (heartbeat_supervisor, ("recover_raw_files", "recover_heartbeat_projections")),
        (
            supervisor,
            (
                "_configure_heartbeat_targets",
                "_refresh_inventory_heartbeat",
                "_persist_heartbeat_state",
                "_quiesce_heartbeat",
            ),
        ),
        (
            supervisor.fleet_ping,
            (
                "_record_sample",
                "_flush_sample_projections_locked",
                "_flush_summaries_locked",
            ),
        ),
        (
            supervisor.repository,
            (
                "migrate_resident_heartbeat",
                "list_heartbeat_snapshots",
                "ensure_ping_target_activation",
                "get_run",
                "ping_summary_totals",
                "apply_heartbeat_projections",
                "add_event",
                "apply_ping_loss_events",
                "add_events_batch",
            ),
        ),
    ):
        for name in names:
            monkeypatch.setattr(obj, name, no_business)
    assert supervisor.fleet_ping.sample_callback is None


@pytest.mark.parametrize("owner", [CollectionMode.COLLECT_ONLY], indirect=True)
def test_collect_only_native_worker_closes_verified_generation_without_business(
    owner, monkeypatch
):
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    payloads = [_line(A), _line(B), b"legacy \xff diagnostics\n"]
    _simulate(monkeypatch, root, b"".join(payloads))
    real = FileReceiptSink.commit

    def stop_after_third(sink, item):
        result = real(sink, item)
        if item.key.sequence == 3:
            for worker in supervisor.fleet_ping._workers.values():
                worker.stop_event.set()
        return result

    monkeypatch.setattr(FileReceiptSink, "commit", stop_after_third)
    supervisor._tick()
    _join(supervisor)
    [scope] = _load_scopes(root)
    assert scope["metadata"]["collection_mode"] == "COLLECT_ONLY"
    assert [r["address_role"] for r in scope["metadata"]["targets"]] == [
        "PRIMARY",
        "BACKUP",
    ]
    stream = StreamKey(**scope["stream"])
    sink = FileReceiptSink(root, stream)
    seal = sink.verify_seal()
    assert seal.first_sequence == 1 and seal.confirmed_count == len(payloads)
    for n, raw in enumerate(payloads, 1):
        event = sink.replay(ObservationKey(stream, n)).received
        assert event.capture.payload == raw and event.capture.role.value == "UNKNOWN"
    status = supervisor.status()
    assert (
        status.pending_loss_events == 0
        and status.last_sample_at == ""
        and status.last_success_at == ""
    )
    assert supervisor.fleet_ping.sample_count == 0
    result = supervisor.fleet_ping.stop()
    assert (
        result["success"]
        and result["metadata_persisted"]
        and result["unsealed_generation_count"] == 0
    )


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, True)], indirect=True)
def test_collect_only_failed_receipt_preserves_unsealed_prefix_and_health(
    owner, monkeypatch
):
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    _simulate(monkeypatch, root, _line(A) + _line(B))
    real = FileReceiptSink.commit

    def fail_second(sink, item):
        if item.key.sequence == 2:
            raise OSError("simulated disk failure")
        return real(sink, item)

    monkeypatch.setattr(FileReceiptSink, "commit", fail_second)
    supervisor._tick()
    _join(supervisor)
    [scope] = _load_scopes(root)
    stream = StreamKey(**scope["stream"])
    sink = FileReceiptSink(root, stream)
    assert sink.replay(ObservationKey(stream, 1)).received.capture.payload == _line(A)
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    status = supervisor.status()
    assert (
        status.state == "HEARTBEAT_DEGRADED" and "FpingOutputError" in status.last_error
    )
    assert status.last_sample_at == "" and status.pending_loss_events == 0
    result = supervisor.fleet_ping.stop()
    assert (
        result["success"]
        and not result["metadata_persisted"]
        and result["unsealed_generation_count"] == 1
    )


@pytest.mark.parametrize("owner", [CollectionMode.COLLECT_ONLY], indirect=True)
def test_collect_only_worker_drain_shares_close_budget(owner, monkeypatch):
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    _simulate(monkeypatch, root, _line(A))
    ack_entered, ack_release = Event(), Event()
    actual_commit = FileReceiptSink.commit

    def delayed_ack(sink, item):
        ack_entered.set()
        if not ack_release.wait(3):
            raise OSError("fixture never released raw receipt")
        return actual_commit(sink, item)

    monkeypatch.setattr(FileReceiptSink, "commit", delayed_ack)
    supervisor.start()
    try:
        assert ack_entered.wait(2)
        before = monotonic()
        with pytest.raises(RuntimeError, match="HEARTBEAT_DRAIN_PENDING"):
            supervisor.close(timeout_seconds=.05)
        assert monotonic() - before < 1
        status = supervisor.status()
        assert status.state == "HEARTBEAT_DEGRADED" and status.process_count == 1
        assert status.last_error == "HEARTBEAT_DRAIN_PENDING"
        with pytest.raises(RuntimeError, match="HEARTBEAT_DRAIN_PENDING"):
            supervisor.start()
    finally:
        ack_release.set()
    supervisor.close(timeout_seconds=2)
    assert supervisor.status().state == "STOPPED"
    sink, stream = _capture_sink(root)
    assert sink.verify_seal().confirmed_count == 1
    assert sink.replay(ObservationKey(stream, 1)).received.capture.payload == _line(A)


def _capture_sink(root):
    [scope] = _load_scopes(root)
    stream = StreamKey(**scope["stream"])
    return FileReceiptSink(root, stream), stream


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, True)], indirect=True)
@pytest.mark.parametrize("keep_enabled", [False, True])
def test_collect_only_missing_raw_ack_blocks_disable_configuration_and_restart(owner, monkeypatch, keep_enabled):
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    children = _simulate(monkeypatch, root, _line(A) + _line(B))
    commit = FileReceiptSink.commit

    def failed(sink, item):
        if item.key.sequence == 2:
            raise OSError("fixture private diagnostic not exposed via status")
        return commit(sink, item)

    monkeypatch.setattr(FileReceiptSink, "commit", failed)
    supervisor._tick()
    _join(supervisor)
    config = supervisor.repository.get_heartbeat_config()
    supervisor.repository.save_heartbeat_config(
        config.model_copy(update={"enabled": keep_enabled, "interval_ms": config.interval_ms + 100})
    )
    with pytest.raises(HeartbeatRawDrainIncomplete):
        supervisor._tick()
    status = supervisor.status()
    assert status.state == "HEARTBEAT_DEGRADED" and status.last_error == "HEARTBEAT_RAW_INCOMPLETE"
    assert status.process_count == status.pending_loss_events == 0
    with pytest.raises(HeartbeatRawDrainIncomplete):
        supervisor.close()
    supervisor.repository.save_heartbeat_config(config)
    with pytest.raises(HeartbeatRawDrainIncomplete):
        supervisor.start()
    with pytest.raises(HeartbeatRawDrainIncomplete):
        supervisor._tick()
    assert len(children) == 1
    sink, stream = _capture_sink(root)
    assert sink.replay(ObservationKey(stream, 1)).received.capture.payload == _line(A)
    with pytest.raises(FileNotFoundError):
        sink.replay(ObservationKey(stream, 2))
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, True)], indirect=True)
def test_collect_only_failed_seal_keeps_both_confirmed_address_responses(owner, monkeypatch):
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    _simulate(monkeypatch, root, _line(A) + _line(B))
    acked, end_capture, seal_attempted = Event(), Event(), Event()
    actual_commit = FileReceiptSink.commit

    def confirmed(sink, item):
        receipt = actual_commit(sink, item)
        if item.key.sequence == 2:
            acked.set()
            if not end_capture.wait(2):
                raise OSError("test never permitted sealing")
        return receipt

    def cannot_seal(*args, **kwargs):
        seal_attempted.set()
        raise OSError("injected seal replacement failure")

    monkeypatch.setattr(FileReceiptSink, "commit", confirmed)
    monkeypatch.setattr(FileReceiptSink, "seal", cannot_seal)
    supervisor._tick()
    try:
        assert acked.wait(2)
        for worker in supervisor.fleet_ping._workers.values():
            worker.stop_event.set()
    finally:
        end_capture.set()
    _join(supervisor)
    assert seal_attempted.is_set()
    with pytest.raises(HeartbeatRawDrainIncomplete):
        supervisor.close()
    assert supervisor.status().last_error == "HEARTBEAT_RAW_INCOMPLETE"
    sink, stream = _capture_sink(root)
    assert [sink.replay(ObservationKey(stream, i)).received.capture.payload for i in (1, 2)] == [_line(A), _line(B)]
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, True)], indirect=True)
def test_collect_only_unsealed_exited_shard_does_not_retry_after_backoff(owner, monkeypatch):
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    children = _simulate(monkeypatch, root, _line(A))
    supervisor._tick()
    _join(supervisor)
    supervisor.fleet_ping._shard_retry_at.clear()
    with pytest.raises(HeartbeatRawDrainIncomplete):
        supervisor._tick()
    assert len(children) == 1
    assert supervisor.status().last_error == "HEARTBEAT_RAW_INCOMPLETE"
    sink, stream = _capture_sink(root)
    assert sink.replay(ObservationKey(stream, 1)).received.capture.payload == _line(A)


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, True)], indirect=True)
def test_collect_only_resident_quiesces_its_scheduler_on_terminal_raw_failure(owner, monkeypatch):
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    children = _simulate(monkeypatch, root, _line(A))
    supervisor._tick()
    _join(supervisor)
    supervisor.start()
    try:
        supervisor._thread.join(2)
        assert not supervisor._thread.is_alive()
        assert supervisor.status().state == "HEARTBEAT_DEGRADED"
        assert supervisor.status().last_error == "HEARTBEAT_RAW_INCOMPLETE"
        assert len(children) == 1
        [scope] = _load_scopes(root)
        stream = StreamKey(**scope["stream"])
        receipt = FileReceiptSink(root, stream).replay(ObservationKey(stream, 1))
        assert receipt.received.capture.payload == _line(A)
    finally:
        with pytest.raises(HeartbeatRawDrainIncomplete):
            supervisor.close()


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, True)], indirect=True)
def test_collect_only_roster_switch_cannot_replace_old_shard_without_seal(owner, monkeypatch):
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    children = _simulate(monkeypatch, root, _line(A))
    first_ack, owner_published = Event(), Event()
    actual_commit = FileReceiptSink.commit

    def hold_until_roster_switch(sink, item):
        receipt = actual_commit(sink, item)
        first_ack.set()
        if not owner_published.wait(2):
            raise OSError("worker owner unavailable")
        workers = tuple(supervisor.fleet_ping._workers.values())
        if not workers or not workers[0].stop_event.wait(3):
            raise OSError("roster rotation did not request a drain")
        return receipt

    def failing_seal(*args, **kwargs):
        raise OSError("synthetic final seal failure")

    monkeypatch.setattr(FileReceiptSink, "commit", hold_until_roster_switch)
    monkeypatch.setattr(FileReceiptSink, "seal", failing_seal)
    supervisor._tick()
    assert first_ack.wait(2)
    owner_published.set()
    supervisor._tick()
    assert supervisor.status().state == "RUNNING" and len(children) == 1
    supervisor.repository.sync_inventory(
        trains=[{"train_id": "train-1", "train_no": "001"}],
        endpoints=[
            {
                "device_uuid": "mr-1", "train_id": "train-1", "mr_role": "CT",
                "management_ip": B, "backup_management_ip": A,
            }
        ],
    )
    with pytest.raises(HeartbeatRawDrainIncomplete):
        supervisor._tick()
    assert len(children) == 1
    assert supervisor.status().last_error == "HEARTBEAT_RAW_INCOMPLETE"
    [scope] = _load_scopes(root)
    assert [target["address_role"] for target in scope["metadata"]["targets"]] == ["PRIMARY", "BACKUP"]
    sink, stream = _capture_sink(root)
    assert sink.replay(ObservationKey(stream, 1)).received.capture.payload == _line(A)
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
