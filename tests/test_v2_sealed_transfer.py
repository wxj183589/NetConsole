import hashlib
import io
import tempfile
from dataclasses import replace
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_identity_contract import CaptureFormat, TargetRole
from netconsole.storage import v2_sealed_transfer as transfer
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_collection_file_raw import item


@pytest.fixture
def sink(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    directory = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c14-transfer"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as work:
        root = Path(work).resolve()
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        yield FileReceiptSink(root / "v2-capture", item().key.stream)


def export(sink, *, empty=False):
    raw = (
        replace(item(9), capture=replace(item().capture,
                                      payload=b"diag:\xff\r\n", format=CaptureFormat.PROCESS_OUTPUT_BYTES)),
        replace(item(10), capture=replace(item().capture,
                                       payload=b"\x00\x04\xc0", format=CaptureFormat.CAPTURED_FRAME,
                                       role=TargetRole.UNKNOWN)),
        item(11),
    )
    if not empty:
        sink.register_source_descriptor({"profile": "synthetic-types", "names": ["diagnostic", "frame", "decoded"]})
        for record in reversed(raw):
            sink.commit(record)
    seal = sink.seal(first_sequence=9, confirmed_count=0 if empty else len(raw))
    base = sink.root.parent / "v2-transfer"
    base.mkdir(mode=0o700)
    path = base / "finite.zip"
    report = transfer.export_sealed_transfer(sink, path)
    return path, report, seal, () if empty else raw


@pytest.mark.parametrize("empty", [False, True])
def test_export_preserves_raw_and_type_extents_stable_without_overwrite(sink, empty):
    archive, report, seal, rows = export(sink, empty=empty)
    assert report.seal == seal
    original = archive.read_bytes()
    assert report.archive_sha256 == hashlib.sha256(original).hexdigest()
    assert report.archive_byte_count == len(original)
    assert transfer.verify_sealed_transfer(archive, expected=report.pin) == report
    with ZipFile(archive) as z:
        values = io.BytesIO(z.read("observations.bin"))
        for row in rows:
            metadata_size, raw_size = transfer._FRAME.unpack(values.read(transfer._FRAME.size))
            metadata = values.read(metadata_size)
            assert ('"format":"' + row.capture.format.value + '"').encode() in metadata
            assert ('"role":"' + row.capture.role.value + '"').encode() in metadata
            assert values.read(raw_size) == row.capture.payload
        assert values.read() == b""
    with pytest.raises(FileExistsError):
        transfer.export_sealed_transfer(sink, archive)
    assert archive.read_bytes() == original
    assert transfer.export_sealed_transfer(sink, archive.with_name("other.zip")) == report
    assert len(list(archive.parent.iterdir())) == 2
    if rows:
        assert sink.replay(item(9).key).received == rows[0]


@pytest.mark.parametrize("tamper", ["wrong_pin", "site", "record", "manifest", "compressed", "wrong_name", "tail"])
def test_verification_fails_closed_even_when_archive_hash_is_recomputed(sink, tamper):
    archive, report, _, _ = export(sink)
    if tamper == "wrong_pin":
        with pytest.raises(ValueError, match="SHA-256"):
            transfer.verify_sealed_transfer(archive, expected=replace(report.pin, archive_sha256="0" * 64))
        return
    if tamper == "site":
        wrong_stream = replace(report.pin.stream, site_id=report.pin.stream.source_id)
        with pytest.raises(ValueError, match="scope"):
            transfer.verify_sealed_transfer(archive, expected=replace(report.pin, stream=wrong_stream))
        return
    with ZipFile(archive) as z:
        members = [(name, z.read(name)) for name in z.namelist()]
    if tamper == "record":
        raw = members[0][1]
        members[0] = (members[0][0], raw.replace(b"diag:", b"oops:", 1))
    elif tamper == "manifest":
        members[1] = (members[1][0], members[1][1].replace(b"netconsole-v2-sealed-raw/v1", b"netconsole-8.6-bundle/v1"))
    elif tamper == "wrong_name":
        members[1] = ("../manifest.json", members[1][1])
    path = archive.with_name("tamper.zip")
    path.touch(mode=0o600)
    with ZipFile(path, "w", compression=ZIP_DEFLATED if tamper == "compressed" else ZIP_STORED) as z:
        for name, content in members:
            z.writestr(name, content)
    if tamper == "tail":
        with path.open("ab") as out:
            out.write(b"trailing data")
    with pytest.raises(ValueError, match="receipt|profile|unsafe|central directory"):
        transfer.verify_sealed_transfer(
            path, expected=replace(report.pin, archive_sha256=hashlib.sha256(path.read_bytes()).hexdigest()),
        )


def test_export_rejects_open_corrupt_wrong_path_and_untrusted_config(sink, monkeypatch):
    dest = sink.root.parent / "v2-transfer"
    dest.mkdir(mode=0o700)
    path = dest / "v2.zip"
    sink.commit(item())
    with pytest.raises(FileNotFoundError):
        transfer.export_sealed_transfer(sink, path)
    assert not list(dest.iterdir())
    sink.seal(first_sequence=1, confirmed_count=1)
    with pytest.raises(ValueError, match="independent"):
        transfer.export_sealed_transfer(sink, sink.root / path.name)
    raw, _ = sink._locations(item().key)
    raw.write_bytes(b"not the original bytes")
    with pytest.raises(ValueError, match="evidence mismatch"):
        transfer.export_sealed_transfer(sink, path)
    assert not list(dest.iterdir())
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="isolated"):
        transfer.export_sealed_transfer(sink, path)


def test_link_destination_refused_and_durability_fault_reported(sink, monkeypatch):
    archive, report, _, _ = export(sink)
    sibling = archive.with_name("link.zip")
    sibling.symlink_to(archive)
    with pytest.raises(FileExistsError):
        transfer.export_sealed_transfer(sink, sibling)
    with pytest.raises(OSError):
        transfer.verify_sealed_transfer(sibling, expected=report.pin)
    uncertain = archive.with_name("uncertain.zip")
    def fail(_path):
        raise OSError("fixture directory fsync fault")
    with monkeypatch.context() as fault:
        fault.setattr(transfer, "_fsync", fail)
        with pytest.raises(transfer.TransferPublicationUncertain):
            transfer.export_sealed_transfer(sink, uncertain)
    assert transfer.verify_sealed_transfer(uncertain, expected=report.pin) == report
    assert not list(archive.parent.glob("*.tmp"))


def test_export_stages_each_source_pair_once_and_still_verifies_completed_archive(sink, monkeypatch):
    store, audit = FileReceiptSink._replay_locked, transfer._verified
    checked, verified = [], []
    for seq in (9, 10, 11):
        sink.commit(item(seq))
    seal = sink.seal(first_sequence=9, confirmed_count=3)

    def count_source(self, key, *args, **kwargs):
        checked.append(key.sequence)
        return store(self, key, *args, **kwargs)

    def count_stage(file, **kwargs):
        report = audit(file, **kwargs)
        verified.append(report)
        return report

    target = sink.root.parent / "v2-transfer"
    target.mkdir(mode=0o700)
    monkeypatch.setattr(FileReceiptSink, "_replay_locked", count_source)
    monkeypatch.setattr(transfer, "_verified", count_stage)
    actual = transfer.export_sealed_transfer(sink, target / "valid.zip")
    assert actual.seal == seal and verified == [actual]
    assert checked == [9, 10, 11]
