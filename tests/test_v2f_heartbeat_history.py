"""F15: managed Heartbeat Raw custody plus actual Ground offline/History HTTP."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
from netconsole.application.rail_transit.v2_heartbeat_timed_replay import export_timed_heartbeat_shard
from netconsole.application.rail_transit.v2_heartbeat_transfer import TimedHeartbeatShardOrigin
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.v2_identity_contract import ObservationKey, StreamKey
from netconsole.repositories import v2_shadow
from netconsole.repositories.v2_shadow import Domain, FactKind, Shadow
from netconsole.services.ground_unattended.history_v2_heartbeat import PARSER
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_heartbeat_product import _ban_business, _join, _load_scopes, _simulate, owner  # noqa: F401
from test_v2f_timed_heartbeat import A, B, SITE, _RAW, _ROSTER, _STAMPS, _TIMEOUT, _injected_clock

_BASE = "/api/rail-transit/ground-unattended"
_QUERY = dict(projection="v2_heartbeat", data_type="heartbeat", expected_site_id=DEFAULT_SITE,
              page=1, page_size=32, sort_order="asc")


@pytest.fixture
def handoff(owner, monkeypatch, request):  # noqa: F811
    supervisor, root = owner
    payloads = (_RAW[3],) if getattr(request, "param", False) else _RAW
    cfg = supervisor.repository.get_heartbeat_config()
    supervisor.repository.save_heartbeat_config(cfg.model_copy(update={"timeout_ms": _TIMEOUT}))
    real = FileReceiptSink.commit
    with monkeypatch.context() as armed:
        _ban_business(supervisor, armed)
        _injected_clock(armed)
        children = _simulate(armed, root, b"".join(payloads))

        def stop(sink, item):
            response = real(sink, item)
            if item.key.sequence == len(payloads):
                for worker in supervisor.fleet_ping._workers.values():
                    worker.stop_event.set()
            return response

        armed.setattr(FileReceiptSink, "commit", stop)
        supervisor._tick()
        _join(supervisor)
        assert len(children) == 1 and children[0].args[-2:] == [A, B]
        assert supervisor.fleet_ping.sample_count == 0 and not supervisor.status().last_sample_at
    [scope] = _load_scopes(root)
    stream = StreamKey(**scope["stream"])
    origin = TimedHeartbeatShardOrigin(DEFAULT_SITE, stream, _ROSTER)
    source = FileReceiptSink(root, stream)
    digest = source.verify_seal()
    outbound = root.parent / "v2-transfer" / "heartbeat.zip"
    outbound.parent.mkdir(mode=0o700)
    issued = export_timed_heartbeat_shard(source, enrolled=origin, destination=outbound)
    with TemporaryDirectory(dir=root.parent.parent) as private:
        receiver = Path(private)
        staged = receiver / "v2-transfer" / "heartbeat.zip"
        staged.parent.mkdir(mode=0o700)
        copyfile(outbound, staged)
        staged.chmod(0o600)
        for key, val in dict(NETCONSOLE_DATA_ROOT=str(receiver / "active"), NETCONSOLE_COLLECTION_MODE="disabled",
                             NETCONSOLE_V2_REPOSITORY_ROOT=str(receiver / "v2-shadow"),
                             NETCONSOLE_V2_SITE_UUID=SITE).items():
            monkeypatch.setenv(key, val)
        for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
            monkeypatch.delenv(key, raising=False)
        shadow = Shadow(receiver / "v2-shadow", SITE)
        shadow.create()
        opts = dict(site_alias=DEFAULT_SITE, shadow=shadow, staged=staged, enrolled=origin,
                    expected=issued.archive_pin, witnesses=issued.witnesses)
        yield receiver, shadow, digest, opts
        assert sha256(outbound.read_bytes()).hexdigest() == issued.archive_pin.archive_sha256


def _app(receiver, opts, *, managed=False):
    if managed:
        wiring = GroundV2Wiring.for_managed_heartbeat(
            site_alias=opts["site_alias"], shadow=opts["shadow"], enrolled=opts["enrolled"],
            expected=opts["expected"], witnesses=opts["witnesses"],
        )
    else:
        wiring = GroundV2Wiring.for_received_heartbeat(**opts)
    ports = wiring.ports(DEFAULT_SITE)
    assert ports.collect_only is None and ports.quick_ping_history is None and ports.syslog_history is None
    return create_app(RuntimeMode.TEST, paths=PathResolver(data_root=receiver / "active"), ground_v2_wiring=wiring)


def _replay(client):
    return client.post(_BASE + "/start", json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})


def _history(client, **extra):
    return client.get(_BASE + "/history", params=_QUERY | extra)


def _count(shadow):
    with shadow._db(Domain.HISTORY) as db:
        return (db.execute("SELECT count(*) FROM observation").fetchone()[0],
                db.execute("SELECT count(*) FROM fact").fetchone()[0])


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, False, True, DEFAULT_SITE)], indirect=True)
def test_heartbeat_real_product_history_raw_custody_roles_zero_and_cold_replay(handoff, monkeypatch):
    receiver, shadow, seal, opts = handoff
    archive = opts["staged"]
    managed = receiver / "v2-capture"
    with TestClient(_app(receiver, opts)) as client:
        caps = client.get(_BASE + "/execution-modes").json()
        assert caps["v2_heartbeat_history_available"] and not caps.get("v2_replay_sources")
        assert not caps.get("v2_syslog_history_available") and not caps.get("v2_quick_ping_history_available")
        assert _history(client).status_code == 409 and _count(shadow) == (0, 0)
        disk = FileReceiptSink(managed, seal.stream)
        assert disk.verify_seal() == seal
        for n, original in enumerate(_RAW, 1):
            assert disk.replay(ObservationKey(seal.stream, n)).received.capture.payload == original
        # A registered raw locator points to managed receiver custody, not the temporary inbox file.
        moved = archive.with_name("original-temporarily-held.zip")
        archive.rename(moved)
        try:
            result = _replay(client)
            progress = result.json()["progress"]
            assert result.status_code == 202 and result.json()["accepted"], result.text
            assert (progress["received"], progress["persisted"], progress["parsed"], progress["projected"]) == (len(_RAW), len(_RAW), 3, 3)
            all_rows = _history(client)
            assert all_rows.status_code == 200 and all_rows.headers["cache-control"] == "no-store"
            rows = all_rows.json()["items"]
            assert len(rows) == len(_RAW) and all_rows.json()["total"] == len(_RAW)
            assert [r["details"]["sequence"] for r in rows] == list(range(1, len(_RAW) + 1))
            assert [r["details"]["raw_sha256"] for r in rows] == [sha256(b).hexdigest() for b in _RAW]
            assert [r["ts"] for r in rows] == list(_STAMPS)
            assert [r["status"] for r in rows[:3]] == ["REPLY", "TIMEOUT", "REPLY"]
            assert [r["details"]["rtt_ms"] for r in rows[:3]] == [0.0, None, 0.25]
            assert [r["details"]["target"] for r in rows[:3]] == [A, B, B]
            assert all(r["details"]["launch_timeout_ms"] == _TIMEOUT for r in rows[:3])
            assert all(r["status"] == "RAW_ONLY" and not r["mr_role"] and "target" not in r["details"] for r in rows[3:])
            assert all(r["details"]["device_time"] is None and r["details"]["device_state"] == "UNKNOWN"
                       and r["details"]["gap_state"] == "UNASSESSED" for r in rows)
            assert _history(client, mr_role="PRIMARY").json()["items"] == rows[:1]
            assert _history(client, mr_role="BACKUP").json()["items"] == rows[1:3]
            assert _history(client, expected_site_id="wrong-site").status_code == 409
            assert _history(client, projection="v2_quick_ping").status_code == 409
            assert _history(client, mr_role="UNKNOWN").status_code == 422
            assert _history(client, page=2, page_size=1).json()["items"] == rows[1:2]
            assert _history(client, run_id="old-heartbeat-run").status_code == 409
            with monkeypatch.context() as change:
                change.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "different-test"))
                assert not client.get(_BASE + "/execution-modes").json().get("v2_heartbeat_history_available")
                assert _history(client).status_code == _replay(client).status_code == 409
        finally:
            moved.rename(archive)
    assert _count(shadow) == (len(_RAW), 3)
    with pytest.raises(ValueError, match="custody"):
        _app(receiver, opts | {"expected": replace(opts["expected"], archive_sha256="0" * 64)}, managed=True)
    (marker,) = tuple((receiver / "v2-heartbeat-custody").glob("*.json"))
    saved_custody = marker.read_bytes()
    marker.unlink()
    with pytest.raises(FileNotFoundError):
        _app(receiver, opts, managed=True)
    assert not marker.exists() and _count(shadow) == (len(_RAW), 3)
    marker.write_bytes(saved_custody)
    marker.chmod(0o600)
    assert shadow.find_fact(ObservationKey(seal.stream, 1), FactKind.HEARTBEAT_PROBE, seal.stream.source_id, PARSER)
    assert shadow.current_for_stream(seal.stream, FactKind.HEARTBEAT_PROBE, seal.stream.source_id, PARSER) is None
    assert shadow.rebuild_current() == 0
    before = sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest()
    archive.rename(moved)
    pid = os.fork()
    if pid == 0:
        try:
            assert not archive.exists()
            with TestClient(_app(receiver, opts, managed=True)) as client:
                assert _history(client).content == all_rows.content
                assert _replay(client).json()["progress"]["projected"] == 0
        except BaseException:
            os._exit(71)
        os._exit(0)
    result = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    moved.rename(archive)
    assert result == 0
    assert _count(shadow) == (len(_RAW), 3)
    assert sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest() == before


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, False, True, DEFAULT_SITE)], indirect=True)
def test_invalid_late_sender_witness_and_damaged_managed_receipt_cannot_publish_any_fact(handoff):
    receiver, shadow, seal, opts = handoff
    pins = opts["witnesses"]
    for altered in (pins[:-1], (*pins[:-1], pins[0])):
        with pytest.raises(ValueError):
            _app(receiver, opts | {"witnesses": altered})
    assert not (receiver / "v2-capture").exists() and _count(shadow) == (0, 0)
    with TestClient(_app(receiver, opts)) as client:
        sink = FileReceiptSink(receiver / "v2-capture", seal.stream)
        final = sink.stream_root / f"{len(_RAW)}.json"
        original = final.read_bytes()
        final.write_bytes(b"{}")
        try:
            assert _replay(client).status_code == 409
            assert _history(client, page_size=1).status_code == 409 and _count(shadow) == (0, 0)
        finally:
            final.write_bytes(original)
        assert _replay(client).json()["progress"]["projected"] == 3
        source_descriptor = sink.stream_root / "source.json"
        source_descriptor.write_bytes(b"{}")
        assert _history(client, page_size=1).status_code == 409
        assert _count(shadow) == (len(_RAW), 3)


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, False, True, DEFAULT_SITE)], indirect=True)
def test_process_exit_mid_heartbeat_history_transaction_never_exposes_prefix(handoff):
    receiver, shadow, _, opts = handoff
    pid = os.fork()
    if pid == 0:
        insert = v2_shadow._insert
        def interrupted(db, table, cols, row):
            result = insert(db, table, cols, row)
            if table == "fact" and row[3] == 2:
                os._exit(76)
            return result
        v2_shadow._insert = interrupted
        try:
            with TestClient(_app(receiver, opts)) as client:
                _replay(client)
        finally:
            os._exit(77)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 76
    with TestClient(_app(receiver, opts, managed=True)) as client:
        assert _count(shadow) == (0, 0) and _history(client).status_code == 409
        assert _replay(client).json()["progress"]["projected"] == 3
        assert _count(shadow) == (len(_RAW), 3) and _history(client).status_code == 200



@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, False, True, DEFAULT_SITE)], indirect=True)
@pytest.mark.parametrize("handoff", [True], indirect=True)
def test_complete_diagnostics_only_shard_publishes_catalog_not_probe_facts(handoff):
    receiver, shadow, seal, opts = handoff
    with TestClient(_app(receiver, opts)) as client:
        outcome = _replay(client).json()
        assert outcome["accepted"]
        received = outcome["progress"]
        assert [received[k] for k in ("received", "persisted", "parsed", "projected")] == [1, 1, 0, 0]
        [row] = _history(client).json()["items"]
        assert row["status"] == "RAW_ONLY" and row["details"]["raw_sha256"] == sha256(_RAW[3]).hexdigest()
        assert _history(client, mr_role="PRIMARY").json()["items"] == []
        assert _replay(client).json()["progress"]["projected"] == 0
    assert _count(shadow) == (1, 0)
    assert shadow.find_fact(ObservationKey(seal.stream, 1), FactKind.HEARTBEAT_PROBE, seal.stream.source_id, PARSER) is None


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, False, True, DEFAULT_SITE)], indirect=True)
def test_first_arrival_custody_write_failure_does_not_turn_a_raw_seal_into_enrollment(handoff, monkeypatch):
    from netconsole.application.rail_transit import v2_heartbeat_history as binding

    receiver, shadow, seal, opts = handoff
    with pytest.raises(FileNotFoundError):
        _app(receiver, opts, managed=True)
    assert not (receiver / "v2-capture").exists()
    with monkeypatch.context() as injected:
        def fail(*_args):
            raise OSError("synthetic custody receipt outage")
        injected.setattr(binding, "_one", fail)
        with pytest.raises(OSError, match="custody receipt outage"):
            _app(receiver, opts)
    verified = FileReceiptSink(receiver / "v2-capture", seal.stream, create=False)
    assert verified.verify_seal() == seal and _count(shadow) == (0, 0)
    with pytest.raises(FileNotFoundError):
        _app(receiver, opts, managed=True)
    assert not list((receiver / "v2-heartbeat-custody").iterdir())
    # Only an explicit first-arrival retry with the original archive pin
    # can complete registration, not an opportunistic managed repair.
    with TestClient(_app(receiver, opts)) as c:
        assert _replay(c).json()["progress"]["projected"] == 3
    assert _count(shadow) == (len(_RAW), 3)
