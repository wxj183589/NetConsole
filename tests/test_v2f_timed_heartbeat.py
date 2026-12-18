"""F14: actual Heartbeat worker/runner and independent timed Raw qualification."""
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_heartbeat_timed_replay import (
    export_timed_heartbeat_shard, qualify_timed_heartbeat_shard,
)
from netconsole.application.rail_transit.v2_heartbeat_transfer import (
    HeartbeatShardOrigin, TimedHeartbeatShardOrigin, verify_native_heartbeat_shard,
)
from netconsole.core.ping import fping_v5_runner as native
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.v2_identity_contract import ObservationKey, StreamKey
from netconsole.services.ground_unattended.heartbeat_supervisor import HeartbeatSupervisor
from netconsole.services.ground_unattended.heartbeat_v2 import HeartbeatV2Output
from netconsole.storage import v2_heartbeat_timing_witness as context
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_heartbeat_product import (
    A, B, SITE, _ban_business, _join, _line, _load_scopes, _simulate,
    owner,  # noqa: F401
)

_ROSTER = ((A, "mr-1", "PRIMARY"), (B, "mr-1", "BACKUP"))
_RAW = (
    b'{"resp":{"host":"192.0.2.11","seq":0,"rtt":0.0,"size":0,"timestamp":1111,'
    b'"probe_timing":{"planned_ns":10,"send_started_ns":10,"send_returned_ns":11,"deadline_ns":12,'
    b'"event_ns":11,"skipped_slots":7}}}\r\n',
    b'{"timeout":{"host":"192.0.2.12","seq":7,"timestamp":"1112.2"}}\n',
    _line(B),
    b"diagnostic from combined process output:\xff\n",
    _line("192.0.2.13"),
    b'{"timeout":{"host":"192.0.2.12","seq":8,"seq":9}}\n',
    b'{"resp":{"host":"192.0.2.11","seq":2,"rtt":NaN,"size":64}}\n',
    b'{"resp":{"host":"192.0.2.11","seq":3,"rtt":0,"size":0},"timeout":{"host":"192.0.2.11","seq":3}}\n',
    b'{"capture_gap":{"reason":"report-only-not-a-native-probe"}}\n',
)
_STAMPS = tuple(f"2026-12-18T11:21:28.{i:03d}+05:30" for i in range(len(_RAW)))
_TIMEOUT = 2077


def _injected_clock(patch):
    stamps = iter(_STAMPS)
    class FakeClock:
        @staticmethod
        def now():
            current = datetime.fromisoformat(next(stamps))
            return SimpleNamespace(astimezone=lambda: current)
    patch.setattr(native, "datetime", FakeClock)


def _sink(root, *, timed=True):
    descriptor = next(row for row in _load_scopes(root) if ("timed" in row["metadata"]["source_profile"]) == timed)
    stream = StreamKey(**descriptor["stream"])
    origin = TimedHeartbeatShardOrigin("demo", stream, _ROSTER) if timed else HeartbeatShardOrigin("demo", stream, _ROSTER)
    return FileReceiptSink(root, stream), origin


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, False, True)], indirect=True)
def test_native_timed_collection_and_read_only_qualification_match_real_online_parser(owner, monkeypatch):  # noqa: F811
    supervisor, root = owner
    cfg = supervisor.repository.get_heartbeat_config()
    supervisor.repository.save_heartbeat_config(cfg.model_copy(update={"timeout_ms": _TIMEOUT}))
    actual = FileReceiptSink.commit
    with monkeypatch.context() as isolated:
        _ban_business(supervisor, isolated)
        _injected_clock(isolated)
        children = _simulate(isolated, root, b"".join(_RAW))

        def stop_after_all(sink, item):
            out = actual(sink, item)
            if item.key.sequence == len(_RAW):
                for worker in supervisor.fleet_ping._workers.values():
                    worker.stop_event.set()
            return out

        isolated.setattr(FileReceiptSink, "commit", stop_after_all)
        supervisor._tick()
        _join(supervisor)
        assert len(children) == 1
        args = children[0].args
        assert args[args.index("-t") + 1] == str(_TIMEOUT) and "-D" in args
        assert supervisor.status().last_sample_at == "" and supervisor.status().pending_loss_events == 0
    sender, origin = _sink(root)
    assert supervisor.fleet_ping.sample_count == 0
    seal = sender.verify_seal()
    assert seal.confirmed_count == len(_RAW)
    archive = root.parent / "v2-transfer" / "timed-heartbeat.zip"
    archive.parent.mkdir(mode=0o700)
    handoff = export_timed_heartbeat_shard(sender, enrolled=origin, destination=archive)
    raw_before = {p.name: p.read_bytes() for p in sender.stream_root.iterdir()}
    assert len(handoff.witnesses) == len(_RAW)
    expected_source = {"site_alias": "demo", "site_uuid": SITE, "enrolled": origin,
                       "expected": handoff.archive_pin, "witnesses": handoff.witnesses}

    # Standard product uses the same native reader + existing parser. Observe the
    # pre-business parser result; do not count online reorder/aggregation as replay.
    online = []
    real = native.parse_fping_v5_json_line
    def observe(line, stamp, timeout):
        result = real(line, stamp, timeout)
        online.append(result)
        return result

    with monkeypatch.context() as online_knobs:
        _injected_clock(online_knobs)
        processes = _simulate(online_knobs, root, b"".join(_RAW))
        online_knobs.setattr(native, "parse_fping_v5_json_line", observe)
        standard = HeartbeatSupervisor(supervisor.paths, site_id="demo", repository=supervisor.repository,
                                       base_query=SimpleNamespace(), v2_output=HeartbeatV2Output("demo", SITE, root))
        standard._inventory_refresh_at = float("inf")
        try:
            standard._tick()
            _join(standard)
            assert len(processes) == 1
        finally:
            standard.close()
    assert len(online) == len(_RAW)
    assert [getattr(p, "ts", None) for p in online[:3]] == list(_STAMPS[:3])
    old, old_origin = _sink(root, timed=False)
    assert old.stream.source_id != sender.stream.source_id

    with TemporaryDirectory(dir=root.parent.parent) as private:
        separate = Path(private)
        staged = separate / "v2-transfer" / "received.zip"
        staged.parent.mkdir(mode=0o700)
        copyfile(archive, staged)
        staged.chmod(0o600)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(separate / "active"))
        got = qualify_timed_heartbeat_shard(staged, **expected_source)
        assert got == qualify_timed_heartbeat_shard(staged, **expected_source)
        assert [r.key.sequence for r in got] == list(range(1, len(_RAW) + 1))
        assert [r.raw.sha256 for r in got] == [sha256(payload).hexdigest() for payload in _RAW]
        assert [r.host_output_read_time for r in got] == list(_STAMPS)
        assert all(r.launch_timeout_ms == _TIMEOUT for r in got)
        for row, observed, role in zip(got[:3], online[:3], ("PRIMARY", "BACKUP", "BACKUP"), strict=True):
            probe = row.probe
            assert (probe.target, probe.mr_id, probe.address_role) == (observed.target, "mr-1", role)
            assert (probe.fping_sequence, probe.result, probe.rtt_ms, probe.size) == (
                observed.seq, "REPLY" if observed.ok else "TIMEOUT", observed.rtt_ms, observed.size,
            )
            assert (probe.backend, probe.raw_type, probe.error) == (observed.backend, observed.raw_type, observed.error)
        assert got[0].probe.rtt_ms == 0.0 and got[1].probe.rtt_ms is None and got[1].probe.size is None
        assert all(r.probe is None for r in got[3:])
        witness = handoff.witnesses[-1]
        with pytest.raises(ValueError, match="SHA mismatch"):
            replace(witness, data=witness.data.replace(b'"launch_timeout_ms":2077', b'"launch_timeout_ms":2078'))
        changed = (*handoff.witnesses[:-1], handoff.witnesses[0])
        for invalid in (
            dict(witnesses=changed), dict(witnesses=handoff.witnesses[:-1]),
            dict(enrolled=old_origin), dict(site_alias="other"), dict(site_uuid=origin.stream.source_id),
        ):
            with pytest.raises(ValueError):
                qualify_timed_heartbeat_shard(staged, **(expected_source | invalid))
        with pytest.raises(ValueError):
            verify_native_heartbeat_shard(staged, site_alias="demo", site_uuid=SITE,
                                          registered=origin, expected=handoff.archive_pin)
        assert {p.name for p in separate.iterdir()} == {"v2-transfer"}
        assert staged.read_bytes() == archive.read_bytes()
    assert raw_before == {p.name: p.read_bytes() for p in sender.stream_root.iterdir()}


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, True, True)], indirect=True)
def test_failed_timing_witness_retains_confirmed_raw_but_no_seal_or_transfer(owner, monkeypatch):  # noqa: F811
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    _injected_clock(monkeypatch)
    _simulate(monkeypatch, root, b"".join(_RAW[:3]))
    atomic = context._one

    def fail_second(path, *args):
        if path.name.endswith("-2.witness"):
            raise OSError("injected timing witness write failure")
        return atomic(path, *args)

    monkeypatch.setattr(context, "_one", fail_second)
    supervisor._tick()
    _join(supervisor)
    sender, enrolled = _sink(root)
    first, second = (sender.inspect_receipt(ObservationKey(sender.stream, n), max_bytes=1024).received for n in (1, 2))
    assert first.capture.payload == _RAW[0] and second.capture.payload == _RAW[1]
    assert context.verified_inputs(context.inspect_sender_witness(sender, first), first)[0] == _STAMPS[0]
    with pytest.raises(FileNotFoundError):
        context.inspect_sender_witness(sender, second)
    prior = sender.commit(second)
    assert prior.replayed
    with pytest.raises(OSError, match="Raw retained"):
        context.commit_witness(sender, second, prior, _STAMPS[2], 5088)
    with pytest.raises(FileNotFoundError):
        context.inspect_sender_witness(sender, second)
    with pytest.raises(FileNotFoundError):
        sender.inspect_receipt(ObservationKey(sender.stream, 3), max_bytes=1024)
    assert supervisor.status().state == "HEARTBEAT_DEGRADED" and supervisor.status().pending_loss_events == 0
    assert supervisor.status().last_sample_at == "" and supervisor.fleet_ping.sample_count == 0
    out = root.parent / "v2-transfer" / "cannot-export.zip"
    out.parent.mkdir(mode=0o700)
    with pytest.raises(FileNotFoundError):
        export_timed_heartbeat_shard(sender, enrolled=enrolled, destination=out)
    assert not out.exists()


@pytest.mark.parametrize("owner", [CollectionMode.COLLECT_ONLY], indirect=True)
def test_untimed_profile_has_no_authority_to_issue_a_timed_shard(owner):  # noqa: F811
    supervisor, root = owner
    assert supervisor.v2_output.timed_witness is False
    with pytest.raises(ValueError, match="explicit COLLECT_ONLY"):
        HeartbeatV2Output("demo", SITE, root, timed_witness=True)


@pytest.mark.parametrize("owner", [(CollectionMode.COLLECT_ONLY, False, True)], indirect=True)
def test_graceful_stop_with_partial_output_never_qualifies_fragment(owner, monkeypatch):  # noqa: F811
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    _injected_clock(monkeypatch)
    fragment = b'{"timeout":{"host":"192.0.2.12"'
    _simulate(monkeypatch, root, fragment)
    original = FileReceiptSink.commit

    def stop_on_partial(sink, item):
        got = original(sink, item)
        for worker in supervisor.fleet_ping._workers.values():
            worker.stop_event.set()
        return got

    monkeypatch.setattr(FileReceiptSink, "commit", stop_on_partial)
    supervisor._tick()
    _join(supervisor)
    sender, origin = _sink(root)
    seal = sender.verify_seal()
    assert seal.confirmed_count == 1
    item = sender.inspect_receipt(ObservationKey(sender.stream, 1), max_bytes=128).received
    assert item.capture.payload == fragment
    assert context.inspect_sender_witness(sender, item)
    path = root.parent / "v2-transfer" / "partial.zip"
    path.parent.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="unterminated"):
        export_timed_heartbeat_shard(sender, enrolled=origin, destination=path)
    assert not path.exists() and sender.verify_seal() == seal
