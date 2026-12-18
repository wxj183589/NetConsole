"""F08: finite native batches, simulated child bytes at the actual Quick Ping output port."""

import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import pytest

from netconsole.application.rail_transit.v2_quick_ping_transfer import (
    QuickPingOriginPin, adopt_quick_ping_batch,
)
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.services.ground_unattended import quick_ping as qp
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingV2Output
from netconsole.storage import v2_batch_transfer_adoption as adoption
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import export_sealed_transfer, read_sealed_batch
from test_v2_quick_ping_product import SITE, install_child, run_targets
from test_v2_sealed_transfer import sink as sender_workspace  # noqa: F401


@pytest.fixture
def batch(sender_workspace, monkeypatch, request):  # noqa: F811
    root = sender_workspace.root
    rows = []
    def commit(scope, item):
        receipt = FileReceiptSink(root, item.key.stream).commit(item)
        rows.append((QuickPingOriginPin(receipt.key, receipt.raw, scope, item.host_received_ns), item))
        return receipt
    role = getattr(request, "param", "PRIMARY")
    with TemporaryDirectory(dir="/tmp") as private:
        work = Path(private)
        line = b'{"resp":{"host":"192.0.2.4","seq":0,"rtt":0.0,"size":64}}\r\n'
        child = install_child(monkeypatch, work, {"192.0.2.4": line * 2 + b"diagnostic:\xff"})
        service = qp.QuickPingService(site_id="lab", output_root=work,
                                      v2_output=QuickPingV2Output("lab", SITE, commit, CollectionMode.COLLECT_ONLY))
        run = run_targets(service, [qp.QuickPingTarget("192.0.2.4", mr_id="test-mr", address_role=role)])
        assert len(child) == 1 and run.state == "FAILED"  # simulated unexpected EOF, no healthy child claim
        assert run.stats.sent == 0 and not run.segment_paths
    pins, items = map(tuple, zip(*rows, strict=True))
    assert tuple(p.observation.sequence for p in pins) == (1, 2, 3) and pins[0].raw == pins[1].raw
    sender = FileReceiptSink(root, pins[0].observation.stream)
    seal = sender.seal(first_sequence=1, confirmed_count=3)
    archive = root.parent / "v2-transfer" / "batch.zip"
    archive.parent.mkdir(mode=0o700)
    report = export_sealed_transfer(sender, archive)
    with TemporaryDirectory(dir=root.parent.parent) as private:
        dest = Path(private)
        staged = dest / "v2-transfer" / "batch.zip"
        staged.parent.mkdir(mode=0o700)
        copyfile(archive, staged)
        staged.chmod(0o600)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(dest / "active"))
        cfg = dict(site_alias="lab", site_uuid=SITE, archive_pin=report.pin, origins=pins)
        yield staged, cfg, seal, sender, items
        assert sha256(archive.read_bytes()).hexdigest() == report.pin.archive_sha256
        assert not (dest / "v2-shadow").exists()


@pytest.mark.parametrize("batch", ["PRIMARY", "BACKUP"], indirect=True)
def test_durable_batch_from_product_and_identical_retry(batch):
    staged, cfg, seal, sender, items = batch
    for _ in range(2):
        assert adopt_quick_ping_batch(staged, **cfg) == seal
        disk = FileReceiptSink(staged.parent.parent / "v2-capture", seal.stream)
        assert disk.verify_seal() == seal
        assert [disk.replay(i.key).received for i in items] == list(items)
        for name in ("generation.seal", "1.raw", "1.json", "2.raw", "2.json", "3.raw", "3.json"):
            assert (disk.stream_root / name).read_bytes() == (sender.stream_root / name).read_bytes()


def test_invalid_final_pin_order_scope_and_limits_write_nothing(batch):
    staged, cfg, seal, _, _ = batch
    p = cfg["origins"]
    role = "BACKUP"
    from netconsole.services.ground_unattended.quick_ping_v2 import quick_ping_source_id
    scope = replace(p[-1].scope, address_role=role)
    other_stream = replace(seal.stream, source_id=quick_ping_source_id(SITE, scope))
    alien = replace(p[-1], observation=replace(p[-1].observation, stream=other_stream), scope=scope)
    for patch in (dict(origins=p[:2]), dict(origins=p[:1]), dict(origins=p * 11),
                  dict(origins=p[::-1]), dict(origins=(p[0], p[0], p[2])),
                  dict(origins=(*p[:2], alien)), dict(site_alias="other"), dict(site_uuid=seal.stream.session_id),
                  dict(origins=(*p[:2], replace(p[-1], host_received_ns=p[-1].host_received_ns + 1))),
                  dict(origins=(*p[:2], replace(p[-1], raw=replace(p[-1].raw, sha256="0" * 64)))),
                  dict(archive_pin=replace(cfg["archive_pin"], archive_sha256="0" * 64))):
        with pytest.raises(ValueError):
            adopt_quick_ping_batch(staged, **(cfg | patch))
    for count, size in ((33, 1), (2, 2**21 + 1), (3, seal.raw_byte_count - 1)):
        with pytest.raises(ValueError):
            read_sealed_batch(staged, expected=cfg["archive_pin"], count=count, byte_limit=size)
    assert not (staged.parent.parent / "v2-capture").exists()


@pytest.mark.parametrize("target", ["2.raw", "2.json", "generation.seal"])
def test_killed_worker_before_rename_retries_only_private_stage(batch, target):
    staged, cfg, seal, _, items = batch
    # The subprocess leaves its actual unconfirmed stage/lock state on disk.
    pid = os.fork()
    if pid == 0:
        real_rename = os.rename
        def stop(stage, dest):
            if dest.name == target:
                os._exit(73)
            return real_rename(stage, dest)
        os.rename = stop
        try:
            adopt_quick_ping_batch(staged, **cfg)
        finally:
            os._exit(74)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 73
    disk = FileReceiptSink(staged.parent.parent / "v2-capture", seal.stream)
    assert disk.inspect_receipt(items[0].key, max_bytes=len(items[0].capture.payload)).received == items[0]
    assert not (disk.stream_root / "generation.seal").exists()
    if target != "generation.seal":
        with pytest.raises(FileNotFoundError):
            disk.replay(items[1].key)
    assert adopt_quick_ping_batch(staged, **cfg) == disk.verify_seal() == seal
    assert not any(f.name.startswith(".batch-") for f in disk.stream_root.iterdir())


def test_existing_late_receipt_conflict_never_overwrites_or_fills_earlier_pair(batch):
    staged, cfg, seal, _, items = batch
    disk = FileReceiptSink(staged.parent.parent / "v2-capture", seal.stream)
    disk.commit(replace(items[2], host_received_ns=items[2].host_received_ns + 1))
    before = {p.name: p.read_bytes() for p in disk.stream_root.iterdir()}
    with pytest.raises(ValueError, match="conflict"):
        adopt_quick_ping_batch(staged, **cfg)
    assert before == {p.name: p.read_bytes() for p in disk.stream_root.iterdir()}


def test_uncertain_final_directory_sync_does_not_return_success(batch, monkeypatch):
    staged, cfg, seal, _, _ = batch
    disk = FileReceiptSink(staged.parent.parent / "v2-capture", seal.stream)
    real_sync = adoption._fsync
    def fail(path):
        if (path / "generation.seal").exists():
            raise OSError("injected directory sync failure")
        real_sync(path)
    with monkeypatch.context() as patch:
        patch.setattr(adoption, "_fsync", fail)
        with pytest.raises(OSError, match="directory sync"):
            adopt_quick_ping_batch(staged, **cfg)
    assert adopt_quick_ping_batch(staged, **cfg) == disk.verify_seal() == seal


def _alternative(staged, cfg, rows, monkeypatch, name):
    """Independently stored and pinned synthetic generation, not an edited incoming ZIP."""
    stream = cfg["archive_pin"].stream
    pins = []
    with TemporaryDirectory(dir=staged.parent.parent.parent) as private, monkeypatch.context() as env:
        root = Path(private)
        env.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        alt = FileReceiptSink(root / "v2-capture", stream)
        origin = cfg["origins"][0]
        for item in rows:
            proof = alt.commit(item)
            pins.append(replace(origin, observation=proof.key, raw=proof.raw, host_received_ns=item.host_received_ns))
        alt.seal(first_sequence=rows[0].key.sequence, confirmed_count=len(rows))
        archive = root / "v2-transfer" / name
        archive.parent.mkdir(mode=0o700)
        report = export_sealed_transfer(alt, archive)
        dest = staged.with_name(name)
        copyfile(archive, dest)
        dest.chmod(0o600)
    return dest, cfg | dict(origins=tuple(pins), archive_pin=report.pin)


@pytest.mark.parametrize("cut", ["2.raw", "generation.seal"])
def test_changed_future_suffix_conflicts_with_an_interrupted_enrollment(batch, monkeypatch, cut):
    staged, cfg, seal, _, items = batch
    different = replace(items[-1], capture=replace(items[-1].capture, payload=b"independent alternative"))
    alternate = ([*items[:2], different] if cut == "2.raw" else
                 [*items, replace(different, key=replace(different.key, sequence=4))])
    other, alt = _alternative(staged, cfg, alternate, monkeypatch, "other.zip")
    original = adoption._put_unpublished
    def stop(stage, target, data):
        if target.name == cut:
            raise OSError("injected interruption")
        original(stage, target, data)
    with monkeypatch.context() as patch:
        patch.setattr(adoption, "_put_unpublished", stop)
        with pytest.raises(OSError, match="interruption"):
            adopt_quick_ping_batch(staged, **cfg)
    with pytest.raises(ValueError, match="competing batch"):
        adopt_quick_ping_batch(other, **alt)
    assert adopt_quick_ping_batch(staged, **cfg) == seal
    with pytest.raises(ValueError, match="sealed generation conflict"):
        adopt_quick_ping_batch(other, **alt)


@pytest.mark.parametrize("field", ["role", "format", "selector", "attempt"])
def test_fully_pinned_alternate_last_record_has_wrong_type(batch, monkeypatch, field):
    from netconsole.core.v2_identity_contract import CaptureFormat, TargetRole
    staged, cfg, _, _, items = batch
    last = items[-1]
    if field == "role":
        last = replace(last, capture=replace(last.capture, role=TargetRole.BACKUP))
    elif field == "format":
        last = replace(last, capture=replace(last.capture, format=CaptureFormat.HISTORICAL_JSON))
    else:
        last = replace(last, **{field: "fping_combined_output_timed_v1" if field == "selector" else 2})
    other, alt = _alternative(staged, cfg, [*items[:2], last], monkeypatch, "typed.zip")
    with pytest.raises(ValueError, match="typed receipt"):
        adopt_quick_ping_batch(other, **alt)
    assert not (staged.parent.parent / "v2-capture").exists()


def test_receiver_batch_count_and_byte_cap_inclusive(batch, monkeypatch):
    staged, cfg, _, _, items = batch
    seed = items[-1]
    payload = b"q" * (64 * 1024)
    rows = [replace(seed, key=replace(seed.key, sequence=n), capture=replace(seed.capture, payload=payload))
            for n in range(42, 74)]
    other, alt = _alternative(staged, cfg, rows, monkeypatch, "limit.zip")
    got = adopt_quick_ping_batch(other, **alt)
    assert (got.first_sequence, got.confirmed_count, got.raw_byte_count) == (42, 32, 2 * 1024**2)
