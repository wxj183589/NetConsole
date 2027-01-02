"""F13: actual C05 worker outputs through typed native handoff; no network or replay parser."""
import io
import json
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest

from netconsole.application.rail_transit.v2_heartbeat_transfer import (
    HeartbeatShardOrigin, export_native_heartbeat_shard, verify_native_heartbeat_shard,
)
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.services.ground_unattended.heartbeat_v2 import heartbeat_shard_descriptor, heartbeat_shard_source
from netconsole.storage import v2_sealed_transfer as native_transfer
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_heartbeat_product import (
    A, B, SITE, _ban_business, _join, _line, _load_scopes, _simulate,
    owner,  # noqa: F401
)

_ROSTER = ((A, "mr-1", "PRIMARY"), (B, "mr-1", "BACKUP"))


def _captured(supervisor, root, monkeypatch, *, tail=b"diagnostic:\xff\n"):
    _ban_business(supervisor, monkeypatch)
    # Two byte-identical observations, an address of each enrolled role, and
    # diagnostics whose arbitrary claimed values must never become facts.
    records = (_line(A), _line(A), _line(B), tail)
    children = _simulate(monkeypatch, root, b"".join(records))
    durable = FileReceiptSink.commit

    def finish_after_last(sink, item):
        receipt = durable(sink, item)
        if item.key.sequence == len(records):
            for worker in supervisor.fleet_ping._workers.values():
                worker.stop_event.set()
        return receipt

    with monkeypatch.context() as change:
        change.setattr(FileReceiptSink, "commit", finish_after_last)
        supervisor._tick()
        _join(supervisor)
    assert len(children) == 1 and children[0].args[-2:] == [A, B]
    assert supervisor.fleet_ping.sample_count == supervisor.status().pending_loss_events == 0
    assert supervisor.status().last_sample_at == ""
    [descriptor] = _load_scopes(root)
    stream = StreamKey(**descriptor["stream"])
    enrolled = HeartbeatShardOrigin("demo", stream, _ROSTER)
    sink = FileReceiptSink(root, stream)
    seal = sink.verify_seal()
    assert seal.confirmed_count == len(records)
    assert seal.raw_byte_count == sum(map(len, records))
    return sink, enrolled, seal, records


def _stage(dest, archive, name="received.zip"):
    route = dest / "v2-transfer" / name
    route.parent.mkdir(mode=0o700, exist_ok=True)
    copyfile(archive, route)
    route.chmod(0o600)
    return route


@pytest.mark.parametrize("owner", [CollectionMode.COLLECT_ONLY], indirect=True)
def test_true_product_shard_handoff_preserves_order_bytes_identities_and_declines_guesses(owner, monkeypatch):  # noqa: F811
    supervisor, root = owner
    sink, origin, seal, records = _captured(supervisor, root, monkeypatch)
    archive = root.parent / "v2-transfer" / "heartbeat.zip"
    archive.parent.mkdir(mode=0o700)
    sent = export_native_heartbeat_shard(sink, registered=origin, destination=archive)
    original = archive.read_bytes()
    assert sent.seal == seal and sent.archive_sha256 == sha256(original).hexdigest()
    with ZipFile(archive) as zipfile, zipfile.open("observations.bin") as items:
        assert isinstance(items, io.BufferedIOBase)
        for index, record in enumerate(records, 1):
            h = items.read(native_transfer._FRAME.size)
            meta, raw = native_transfer._FRAME.unpack(h)
            document = json.loads(items.read(meta))
            assert document["sequence"] == index and document["role"] == "UNKNOWN"
            assert document["format"] == "process_output_bytes"
            assert items.read(raw) == record
            assert document["raw"]["sha256"] == sha256(record).hexdigest()
        assert items.read(1) == b""
    swapped = ((A, "mr-1", "BACKUP"), (B, "mr-1", "PRIMARY"))
    assert heartbeat_shard_source(SITE, swapped) != origin.stream.source_id
    with pytest.raises(ValueError, match="registered source"):
        replace(origin, roster=swapped)
    with pytest.raises(ValueError, match="ambiguous"):
        replace(origin, roster=((A, "mr-1", "PRIMARY"), (A, "mr-1", "BACKUP")))
    with TemporaryDirectory(dir=root.parent.parent) as private:
        independent = Path(private)
        staged = _stage(independent, archive)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(independent / "active"))
        opts = dict(site_alias="demo", site_uuid=SITE, registered=origin, expected=sent.pin)
        for _ in range(2):
            assert verify_native_heartbeat_shard(staged, **opts) == sent
        for patch in (dict(site_alias="other"), dict(site_uuid=origin.stream.source_id),
                      dict(expected=replace(sent.pin, archive_sha256="0" * 64)),
                      dict(expected=replace(sent.pin, ordered_receipts_sha256="0" * 64))):
            with pytest.raises(ValueError):
                verify_native_heartbeat_shard(staged, **(opts | patch))
        with monkeypatch.context() as changed:
            changed.setenv("NETCONSOLE_DATA_ROOT", str(root.parent / "product-active"))
            with pytest.raises(ValueError, match="active TEST run"):
                verify_native_heartbeat_shard(staged, **opts)
        for data in (original[:-1], original[:-50]):
            truncated = _stage(independent, archive, "truncated.zip")
            truncated.write_bytes(data)
            with pytest.raises(ValueError):
                verify_native_heartbeat_shard(truncated, **(opts | dict(
                    expected=replace(sent.pin, archive_sha256=sha256(data).hexdigest()),
                )))
        assert staged.read_bytes() == original
        assert {p.name for p in independent.iterdir()} == {"v2-transfer"}
    assert archive.read_bytes() == original
    assert sink._locations(ObservationKey(sink.stream, 1))[0].read_bytes() == records[0]


@pytest.mark.parametrize("owner", [CollectionMode.COLLECT_ONLY], indirect=True)
@pytest.mark.parametrize("bad", ["descriptor", "standalone-history", "icmp-frame", "guessed-role"])
def test_structurally_valid_c14_archive_is_not_necessarily_an_enrolled_heartbeat(owner, monkeypatch, bad):  # noqa: F811
    supervisor, root = owner
    valid, enrolled, _, _ = _captured(supervisor, root, monkeypatch)
    first = valid.replay(ObservationKey(valid.stream, 1)).received
    with TemporaryDirectory(dir=root.parent.parent) as private:
        sender = Path(private)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(sender / "active"))
        sink = FileReceiptSink(sender / "v2-capture", valid.stream)
        metadata = heartbeat_shard_descriptor("demo", CollectionMode.COLLECT_ONLY, _ROSTER)
        if bad == "descriptor":
            metadata["targets"][0]["address_role"] = "BACKUP"
        else:
            fmt, role = {
                "standalone-history": (CaptureFormat.HISTORICAL_JSON, TargetRole.UNKNOWN),
                "icmp-frame": (CaptureFormat.CAPTURED_FRAME, TargetRole.UNKNOWN),
                "guessed-role": (CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY),
            }[bad]
            first = replace(first, capture=replace(first.capture, format=fmt, role=role))
        sink.register_source_descriptor(metadata)
        sink.commit(first)
        sink.seal(first_sequence=1, confirmed_count=1)
        bad_zip = sender / "v2-transfer" / "not-heartbeat.zip"
        bad_zip.parent.mkdir(mode=0o700)
        msg = "registered shard descriptor" if bad == "descriptor" else "registered shard capture type"
        with pytest.raises(ValueError, match=msg):
            export_native_heartbeat_shard(sink, registered=enrolled, destination=bad_zip)
        assert not bad_zip.exists()
        # The generic native envelope has no Heartbeat semantics, even with real
        # independent whole-file and receipt pins for this synthetic alternate.
        alternate = native_transfer.export_sealed_transfer(sink, bad_zip)
        assert native_transfer.verify_sealed_transfer(bad_zip, expected=alternate.pin) == alternate
        with TemporaryDirectory(dir=root.parent.parent) as independent:
            receiver = Path(independent)
            staged = _stage(receiver, bad_zip)
            monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
            with pytest.raises(ValueError, match=msg):
                verify_native_heartbeat_shard(staged, site_alias="demo", site_uuid=SITE,
                                              registered=enrolled, expected=alternate.pin)
            assert not (receiver / "v2-capture").exists()


@pytest.mark.parametrize("owner", [CollectionMode.COLLECT_ONLY], indirect=True)
def test_actual_worker_killed_after_first_confirmed_receipt_cannot_export_prefix(owner, monkeypatch):  # noqa: F811
    supervisor, root = owner
    _ban_business(supervisor, monkeypatch)
    _simulate(monkeypatch, root, _line(A) + _line(B))
    pid = os.fork()
    if pid == 0:
        actual_commit = FileReceiptSink.commit
        def die_after_conforming_write(sink, item):
            actual_commit(sink, item)
            os._exit(76)
        FileReceiptSink.commit = die_after_conforming_write
        try:
            supervisor._tick()
            _join(supervisor)
        finally:
            os._exit(77)
    killed = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    assert killed == 76
    [source] = _load_scopes(root)
    stream = StreamKey(**source["stream"])
    sink = FileReceiptSink(root, stream)
    assert sink.inspect_receipt(ObservationKey(stream, 1), max_bytes=1024).received.capture.payload == _line(A)
    with pytest.raises(FileNotFoundError):
        sink.inspect_receipt(ObservationKey(stream, 2), max_bytes=1024)
    assert not (sink.stream_root / "generation.seal").exists()
    out = root.parent / "v2-transfer" / "not-closed.zip"
    out.parent.mkdir(mode=0o700)
    pin = HeartbeatShardOrigin("demo", stream, _ROSTER)
    with pytest.raises(FileNotFoundError):
        export_native_heartbeat_shard(sink, registered=pin, destination=out)
    assert not list(out.parent.iterdir())


@pytest.mark.parametrize("owner", [CollectionMode.COLLECT_ONLY], indirect=True)
def test_gracefully_sealed_but_unterminated_raw_tail_stays_local(owner, monkeypatch):  # noqa: F811
    supervisor, root = owner
    tail = b'{"resp":{"host":'
    sink, origin, seal, records = _captured(supervisor, root, monkeypatch, tail=tail)
    assert seal.confirmed_count == 4 and records[-1] == tail
    assert sink.inspect_receipt(ObservationKey(sink.stream, 4), max_bytes=128).received.capture.payload == tail
    path = root.parent / "v2-transfer" / "truncated-line.zip"
    path.parent.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="unterminated"):
        export_native_heartbeat_shard(sink, registered=origin, destination=path)
    assert not path.exists()
    assert sink.verify_seal() == seal  # Raw evidence/receipt order still intact.
