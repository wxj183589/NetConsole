"""F10: one actual TEST product server, two independently enrolled native inputs."""
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Event

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
from netconsole.application.rail_transit.v2_native_sender_handoff import (
    export_witnessed_syslog, witnessed_syslog_capture,
)
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.services.ground_unattended import quick_ping as qp
from netconsole.services.v2_syslog_history_replay import SyslogHistoryReplay
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_quick_ping_product import SITE
from test_v2_sealed_transfer import sink as sender_workspace  # noqa: F401
import test_v2_syslog_product as c06
from test_v2f_quick_ping_batch_history import _BASE, _QUERY, _count, lanes  # noqa: F401

_SOURCE = {"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE}
_LOG = dict(projection="v2_syslog", data_type="syslog_parsed", expected_site_id=DEFAULT_SITE)


@pytest.fixture
def dual(lanes, monkeypatch):  # noqa: F811
    dest, shadow, enrollments = lanes
    seal, ping = enrollments["PRIMARY"]
    text = b"<34>1 2026-02-11T05:42:31.125-03:00 claimed-host daemon 111 ID47 - separate event\r\n\x00"
    with TemporaryDirectory(dir=dest.parent) as run, TemporaryDirectory(dir="/tmp") as work, monkeypatch.context() as env:
        root = Path(run)
        env.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        native = witnessed_syslog_capture(site_alias=DEFAULT_SITE, site_uuid=SITE, capture_root=root / "v2-capture")
        saved = []
        def record(scope, item):
            proof = native.persist(scope, item)
            saved.append((scope, proof.key, item.host_received_ns))
            return proof
        c06.install_fake_transports(env, [])
        receiver = c06.runtime.SyslogUdpReceiver(repository=object(), site_id=DEFAULT_SITE,
                                                 v2_capture=replace(native, persist=record))
        c06.start_receiver(receiver, Path(work), run_id="synthetic-syslog-run")
        try:
            c06.receive_tcp(receiver, str(len(text)).encode("ascii") + b" " + text)
            health = receiver.health_snapshot()
        finally:
            stopped = receiver.stop()
        assert stopped["success"] and stopped["data_complete"]
        assert health["v2_raw_persisted"] == health["raw_records_written"] == 1
        assert health["parsed"] == health["queue_accepted_count"] == 0
        [(scope, key, stamp)] = saved
        assert scope.transport == "TCP" and (scope.peer_ip, scope.peer_port) == c06.PEER
        assert scope.peer_receive_sequence == 1
        sink = FileReceiptSink(root / "v2-capture", key.stream)
        sink.seal(first_sequence=1, confirmed_count=1)
        original = root / "v2-transfer" / "syslog.zip"
        original.parent.mkdir(mode=0o700)
        transferred = export_witnessed_syslog(sink, key, original)
        pin, origin = transferred.archive_pin, transferred.origin
        assert (origin.scope, origin.host_received_ns, origin.expected_sha256) == (scope, stamp, sha256(text).hexdigest())
        staged = ping["staged"].with_name("syslog.zip")
        copyfile(original, staged)
        staged.chmod(0o600)
    config = dict(site_alias=DEFAULT_SITE, shadow=shadow, ping_staged=ping["staged"], ping_archive_pin=ping["archive_pin"],
                  ping_handoffs=ping["handoffs"], syslog_staged=staged, syslog_archive_pin=pin, syslog_origin=origin)
    return dest, shadow, seal, config


def _app(dest, config):
    wiring = GroundV2Wiring.for_received_quick_ping_and_syslog(**config)
    return create_app(RuntimeMode.TEST, paths=PathResolver(data_root=dest / "active"), ground_v2_wiring=wiring)


def _start(c, source):
    return c.post(_BASE + "/start", json=_SOURCE | dict(replay_source=source))


def _read(c, query):
    return c.get(_BASE + "/history", params=query)


def test_one_running_product_explicitly_replays_and_reads_both_lanes(dual, monkeypatch):
    dest, shadow, seal, config = dual
    monkeypatch.setattr(qp.QuickPingService, "start", lambda *a, **kw: pytest.fail("offline tried to acquire"))
    with TestClient(_app(dest, config)) as c:
        cap = c.get(_BASE + "/execution-modes").json()
        assert cap["v2_replay_sources"] == ["quick_ping", "syslog"]
        assert cap["v2_quick_ping_history_batch"] and cap["v2_syslog_history_available"]
        for opts, status in (
            ({}, 422), (dict(replay_source=None), 422), (dict(replay_source="other"), 422),
            (dict(replay_source="syslog", mode="STANDARD"), 422), (dict(replay_source="syslog", mode="COLLECT_ONLY"), 422),
            (dict(replay_source="syslog", expected_site_id="other"), 409),
            (dict(replay_source="syslog", expected_site_id=""), 422),
            (dict(replay_source="quick_ping", path="/tmp/UNENROLLED"), 422),
        ):
            assert c.post(_BASE + "/start", json=_SOURCE | opts).status_code == status
        assert _read(c, _QUERY).status_code == _read(c, _LOG).status_code == 409 and _count(shadow) == (0, 0)
        ping = _start(c, "quick_ping")
        assert ping.status_code == 202 and ping.json()["progress"]["projected"] == 3
        assert _read(c, _LOG).status_code == 409 and _count(shadow) == (3, 3)
        log = _start(c, "syslog")
        assert log.status_code == 202 and log.json()["progress"]["projected"] == 1, log.text
        assert _count(shadow) == (4, 4)
        ping_result, log_result = _read(c, _QUERY), _read(c, _LOG)
        assert ping_result.status_code == log_result.status_code == 200
        assert ping_result.json()["total"] == 3 and log_result.json()["total"] == 1
        assert {r["details"]["source_id"] for r in ping_result.json()["items"]} == {seal.stream.source_id}
        [event] = log_result.json()["items"]
        assert event["summary"] == "separate event" and not event["mr_role"]
        assert event["details"].get("source_time") is None
        assert _read(c, _QUERY | {"mr_role": "BACKUP"}).status_code == 409
        assert _read(c, _QUERY | {"expected_site_id": "other"}).status_code == 409
        assert _read(c, _LOG | {"data_type": "quick_ping"}).status_code == 422
        with monkeypatch.context() as env:
            env.setenv("NETCONSOLE_DATA_ROOT", str(dest / "another-active-run"))
            switched = c.get(_BASE + "/execution-modes").json()
            assert not switched.get("v2_replay_sources") and not switched.get("v2_syslog_history_available")
            assert not switched.get("v2_quick_ping_history_available")
            assert _start(c, "quick_ping").status_code == _start(c, "syslog").status_code == 409
            assert _read(c, _QUERY).status_code == _read(c, _LOG).status_code == 409

    before = sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest()
    pid = os.fork()
    if pid == 0:
        try:
            with TestClient(_app(dest, config)) as c:
                assert _read(c, _QUERY).content == ping_result.content
                assert _read(c, _LOG).content == log_result.content
                assert [_start(c, source).json()["progress"]["projected"] for source in ("syslog", "quick_ping")] == [0, 0]
        except BaseException:
            os._exit(67)
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
    assert _count(shadow) == (4, 4)
    assert sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest() == before


@pytest.mark.parametrize("bad", ["syslog", "quick_ping"])
def test_bad_lane_never_changes_other_publication(dual, bad):
    dest, shadow, seal, config = dual
    good = "syslog" if bad == "quick_ping" else "quick_ping"
    good_query, bad_query = (_LOG, _QUERY) if bad == "quick_ping" else (_QUERY, _LOG)
    with TestClient(_app(dest, config)) as c:
        assert _start(c, good).json()["accepted"]
        good_fact = _read(c, good_query)
        assert good_fact.status_code == 200
        counts = _count(shadow)
        raw_stream = seal.stream if bad == "quick_ping" else config["syslog_archive_pin"].stream
        sink = FileReceiptSink(dest / "v2-capture", raw_stream)
        (sink.stream_root / "generation.seal").write_bytes(b"synthetic damage")
        before = sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest()
        assert _start(c, bad).status_code == 409 and _read(c, bad_query).status_code == 409
        assert _read(c, good_query).content == good_fact.content and _count(shadow) == counts
        assert _start(c, good).json()["progress"]["projected"] == 0
        assert sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest() == before


def test_dual_checks_receiver_and_source_bindings_single_has_old_contract(dual):
    dest, shadow, _, config = dual
    for patch in (
        dict(syslog_staged=dest / "another" / "syslog.zip"),
        dict(syslog_archive_pin=config["ping_archive_pin"]),
        dict(ping_archive_pin=replace(config["ping_archive_pin"], stream=replace(
            config["ping_archive_pin"].stream, site_id="00000000-0000-0000-0000-000000000082",
        ))),
    ):
        with pytest.raises(ValueError):
            _app(dest, config | patch)
    assert not (dest / "v2-capture").exists()
    single = GroundV2Wiring.for_received_syslog(site_alias=DEFAULT_SITE, shadow=shadow, staged=config["syslog_staged"],
                                                archive_pin=config["syslog_archive_pin"], origin=config["syslog_origin"])
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=dest / "active"), ground_v2_wiring=single)
    with TestClient(app) as c:
        assert not c.get(_BASE + "/execution-modes").json().get("v2_replay_sources")
        assert _start(c, "syslog").status_code == 409
        assert c.post(_BASE + "/start", json=_SOURCE).json()["progress"]["projected"] == 1
        assert _read(c, _LOG).status_code == 200 and _read(c, _QUERY).status_code == 409


def test_same_lane_busy_does_not_block_other_product_lane(dual, monkeypatch):
    dest, shadow, _, config = dual
    replay = SyslogHistoryReplay.run
    reached, go = Event(), Event()
    def hold(*args, **kwargs):
        reached.set()
        assert go.wait(10)
        return replay(*args, **kwargs)
    monkeypatch.setattr(SyslogHistoryReplay, "run", hold)
    with TestClient(_app(dest, config)) as c, ThreadPoolExecutor(1) as executor:
        first = executor.submit(_start, c, "syslog")
        try:
            assert reached.wait(10)
            second = _start(c, "syslog")
            assert second.status_code == 202 and not second.json()["accepted"]
            assert second.json()["progress"]["last_issue"] == "BUSY"
            assert _start(c, "quick_ping").json()["progress"]["projected"] == 3 and _count(shadow) == (3, 3)
        finally:
            go.set()
        assert first.result(timeout=15).json()["progress"]["projected"] == 1 and _count(shadow) == (4, 4)
