"""C16: actual product acquisition workers overlap; external transports are fake."""

from __future__ import annotations

import io
import os
import tempfile
from collections import Counter
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace

import pytest

import netconsole.core.ping.fping_v5_runner as runner
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationKey,
    TargetRole,
)
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from netconsole.services.ground_unattended import quick_ping as qp
from netconsole.services.ground_unattended import syslog_runtime as syslog
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingV2Output
from netconsole.services.ground_unattended.syslog_v2 import SyslogV2Capture
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_quick_ping_product import install_child, run_targets
from test_v2_syslog_product import (
    PEER,
    SITE,
    install_fake_transports,
    recording_sink,
    start_receiver,
    wait_for,
)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="guarded POSIX TEST capture")


def test_two_actual_product_sources_overlap_on_shared_isolated_raw_authority(
    monkeypatch,
):
    task = repository_workspace_root() / "test-data/NetConsole/_runs/c16-two-source"
    task.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")

    with (
        tempfile.TemporaryDirectory(dir=task) as test_run,
        tempfile.TemporaryDirectory(dir="/tmp", prefix="c16-transport-") as staging,
    ):
        root = Path(test_run).resolve()
        output = Path(staging).resolve()
        raw = root / "v2-capture"
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        mode = CollectionMode.COLLECT_ONLY
        ip_a, ip_b = "192.0.2.10", "192.0.2.11"
        # Shared bytes are deliberately identical between primary output and a
        # Syslog datagram. Format and identity must not be inferred from content.
        identical = b"<145>sample\xff\x00\r\n"
        payloads = {
            ip_a: identical,
            ip_b: b"second_address\r\n",
            **{f"192.0.2.{i}": f"peer-{i}\n".encode() for i in range(12, 16)},
        }
        children = install_child(monkeypatch, output, payloads)
        install_fake_transports(monkeypatch, [identical, b"<145>second-syslog\r\n"])

        def unexpected(*_args, **_kwargs):
            pytest.fail("COLLECT_ONLY must not invoke old parse/write or recovery path")

        for name in ("RawCompressionWorker", "RawStreamWriter", "recover_raw_files"):
            monkeypatch.setattr(syslog, name, unexpected)
        monkeypatch.setattr(runner, "parse_fping_v5_json_line", unexpected)

        quick_release, syslog_release = Event(), Event()
        four_quick_and_one_syslog, syslog_entered = Event(), Event()
        lock = Lock()
        active: Counter[str] = Counter()
        highest: Counter[str] = Counter()
        quick_saved = []
        syslog_saved = []
        write_syslog = recording_sink(raw, syslog_saved)

        def persist(kind, scope, item):
            gate = quick_release if kind == "quick" else syslog_release
            with lock:
                active[kind] += 1
                highest[kind] = max(highest[kind], active[kind])
                highest["total"] = max(highest["total"], sum(active.values()))
                if kind == "syslog":
                    syslog_entered.set()
                if active == {"quick": 4, "syslog": 1}:
                    four_quick_and_one_syslog.set()
            try:
                if not gate.wait(9):
                    raise TimeoutError("synthetic durable stage did not release")
                if kind == "syslog":
                    return write_syslog(scope, item)
                store = FileReceiptSink(raw, item.key.stream)
                receipt = store.commit(item)
                with lock:
                    quick_saved.append((scope, item))
                return receipt
            finally:
                with lock:
                    active[kind] -= 1

        receiver = syslog.SyslogUdpReceiver(
            repository=object(),
            site_id="lab",
            parser=SimpleNamespace(parse=unexpected),
            v2_capture=SyslogV2Capture(
                "lab", SITE, lambda *a: persist("syslog", *a), mode
            ),
        )
        quick = qp.QuickPingService(
            site_id="lab",
            output_root=output,
            v2_output=QuickPingV2Output(
                "lab", SITE, lambda *a: persist("quick", *a), mode
            ),
        )
        targets = [
            qp.QuickPingTarget(
                ip,
                mr_id="same-mr" if ip in {ip_a, ip_b} else f"mr-{ip}",
                address_role="BACKUP" if ip == ip_b else "PRIMARY",
            )
            for ip in payloads
        ]
        try:
            start_receiver(receiver, output)
            assert syslog_entered.wait(4)
            run = quick.status(quick.start(targets=targets))
            assert four_quick_and_one_syslog.wait(4), (
                "did not observe actual overlapping workers"
            )
            assert len(children) == 4, (
                "two queued targets must not start a fifth fping worker"
            )
            assert not raw.exists() and not quick_saved and not syslog_saved
            assert receiver.health_snapshot()["v2_raw_persisted"] == 0

            quick_release.set()
            run._thread.join(6)
            assert not run._thread.is_alive()
            # Fake child EOF remains an explicit task failure rather than a
            # counterfeit success. All previously confirmed bytes must survive.
            assert run.state == "FAILED" and "exited unexpectedly" in run.error
            assert run.stats.sent == 0 and not run.segment_paths
            assert len(children) == len(quick_saved) == 6 and not syslog_saved
            assert all(
                r["raw_received"] == r["raw_persisted"] == 1 and not r["raw_failed"]
                for r in run.target_runtime.values()
            )

            syslog_release.set()
            wait_for(lambda: receiver.health_snapshot()["v2_raw_persisted"] == 2)
            health = receiver.health_snapshot()
            assert health["queue_accepted_count"] == health["parsed"] == 0
            assert receiver._queue.empty() and receiver._parser_queue.empty()
        finally:
            quick_release.set()
            syslog_release.set()
            quick.close()
            stopped = receiver.stop()

        assert stopped["success"] and stopped["data_complete"]
        assert highest == {"quick": 4, "syslog": 1, "total": 5}
        quick_keys = {scope.target_ip: item.key for scope, item in quick_saved}
        assert len({key.stream for key in quick_keys.values()}) == 6
        assert all(key.sequence == 1 for key in quick_keys.values())
        assert len({key.stream.session_id for key in quick_keys.values()}) == 1
        assert len({key.stream.generation_id for key in quick_keys.values()}) == 6
        assert all(item.key.stream.site_id == SITE for _, item in quick_saved)
        assert quick_keys[ip_a].stream.source_id != quick_keys[ip_b].stream.source_id
        assert {
            scope.address_role for scope, _ in quick_saved if scope.mr_id == "same-mr"
        } == {"PRIMARY", "BACKUP"}

        for scope, item in quick_saved:
            replay = FileReceiptSink(raw, item.key.stream).replay(item.key)
            assert (
                replay.received == item
                and replay.receipt.raw.sha256
                == sha256(payloads[scope.target_ip]).hexdigest()
            )
            assert replay.received.capture.payload == payloads[scope.target_ip]
            assert replay.received.capture.role is TargetRole(scope.address_role)
            assert replay.received.capture.format is CaptureFormat.PROCESS_OUTPUT_BYTES

        assert [item.capture.payload for _, item, _ in syslog_saved] == [
            identical,
            b"<145>second-syslog\r\n",
        ]
        log_keys = [item.key for _, item, _ in syslog_saved]
        assert [key.sequence for key in log_keys] == [1, 2]
        assert log_keys[0].stream == log_keys[1].stream
        assert log_keys[0].stream.site_id == SITE
        assert all(
            log_keys[0].stream.session_id != k.stream.session_id
            for k in quick_keys.values()
        )
        assert all(
            log_keys[0].stream.source_id != k.stream.source_id
            for k in quick_keys.values()
        )
        log_raw = FileReceiptSink(raw, log_keys[0].stream)
        for scope, item, _ in syslog_saved:
            assert (
                FileReceiptSink(raw, item.key.stream).replay(item.key).received == item
            )
            assert (scope.peer_ip, scope.peer_port, scope.transport) == (*PEER, "UDP")
            assert item.capture.role is TargetRole.UNKNOWN
            assert item.capture.format is CaptureFormat.SYSLOG_APPLICATION_BYTES
        assert (
            log_raw.replay(log_keys[0]).receipt.raw.sha256
            == sha256(identical).hexdigest()
        )
        with pytest.raises(ValueError, match="does not belong"):
            log_raw.replay(quick_keys[ip_a])
        with pytest.raises(FileNotFoundError):
            log_raw.replay(ObservationKey(log_keys[0].stream, 3))


def test_unconfigured_legacy_workers_do_not_use_v2_sink(tmp_path, monkeypatch):
    class TextProcess:
        pid = 91047

        def __init__(self, _args, *, text, **_options):
            assert text is True
            self.stdout = io.StringIO(
                '{"resp":{"host":"192.0.2.14","seq":0,"size":64,"rtt":0.25}}\n'
            )

        def poll(self):
            return 0

    def never_v2(*_args, **_kwargs):
        pytest.fail("unconfigured legacy default attempted a V2 sink call")

    monkeypatch.setattr(
        runner,
        "resolve_fping_v5_paths",
        lambda *_: SimpleNamespace(fping_path=tmp_path / "NEVER_EXECUTED"),
    )
    monkeypatch.setattr(runner.subprocess, "Popen", TextProcess)
    monkeypatch.setattr(
        runner,
        "shutdown_manager",
        SimpleNamespace(
            register_process=lambda *a, **k: None, unregister_process=lambda *_: None
        ),
    )
    monkeypatch.setattr(qp, "process_identity", lambda _: "simulated")
    monkeypatch.setattr(FileReceiptSink, "commit", never_v2)
    quick = qp.QuickPingService(site_id="lab", output_root=tmp_path)
    try:
        run = run_targets(quick, [qp.QuickPingTarget("192.0.2.14", mr_id="mr-a")])
        assert run.stats.sent == 1 and run.segment_paths
    finally:
        quick.close()

    install_fake_transports(monkeypatch, [b"<145>12:01:00 device fixture"])
    receiver = syslog.SyslogUdpReceiver(
        repository=GroundUnattendedRepository(
            tmp_path / "ground" / "index.sqlite", site_id="lab"
        ),
        site_id="lab",
    )
    try:
        start_receiver(receiver, tmp_path / "ground" / "active" / "2026-12-18")
        wait_for(lambda: receiver.health_snapshot()["raw_records_written"] == 1)
        health = receiver.health_snapshot()
        assert "v2_raw_persisted" not in health
        assert health["queue_accepted_count"] == 1
    finally:
        assert receiver.stop()["success"]
    assert not (tmp_path / "v2-capture").exists()
