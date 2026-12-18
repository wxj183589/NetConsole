"""F16: actual Online MR service/worker with synthetic Netmiko, never a network device."""
import json
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Event
from zipfile import ZipFile

import pytest

from netconsole.core.v2_identity_contract import CaptureFormat, DeviceKey, ObservationKey, TargetRole
from netconsole.models.online_mr_models import STATE_STOPPED
from netconsole.services import netmiko_connection
from netconsole.services.online_mr.collection_service import OnlineMrCollectionService
from netconsole.services.online_mr.v2_mesh_stream import (
    MrChannelBusyStreamCapture, MrMeshStreamCapture, MrRepeatShardOrigin, MrV2CaptureBlocked,
)
from netconsole.services.online_mr.v2_repeat_transfer import export_native_mr_repeat, verify_native_mr_repeat
from netconsole.services.online_mr_collector import OnlineMrCollector
from netconsole.storage import v2_sealed_transfer as c14
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2c_mr_switch_history_capture import SimulatedMeshShell, scope as fixture_scope, uid

scope = fixture_scope

_FRAGMENTS = ("模板\r\npartial ", "模板\r\npartial ", "continued\r\n尾部")
_PRIMARY = "192.0.2.1"
_BACKUP = "192.0.2.2"


class _Channel(SimulatedMeshShell):
    def __init__(self, chunks, fail=None):
        super().__init__(chunks)
        self.fail = fail
        self.after_last = Event()
        self.commands_written = 0

    def read_channel(self):
        if self.fail == "read" and self.reads == 1:
            raise OSError("simulated transport disconnected before last record")
        self.reads += 1
        result = next(self.chunks, "")
        if result == "":
            self.after_last.set()
        return result

    def write_channel(self, message):
        super().write_channel(message)
        if message == "\x03" and self.fail == "stop":
            raise OSError("simulated local stop write failure")
        if message != "\x03":
            self.commands_written += 1

    def disconnect(self):
        super().disconnect()
        if self.fail == "close":
            raise OSError("simulated adapter close failure")


def _exercise(scope, monkeypatch, *, task="mesh_link", role=TargetRole.PRIMARY, fail=None, legacy=False):
    root, store, config, binding = scope
    klass, injection = ((MrMeshStreamCapture, "v2_mesh_stream") if task == "mesh_link"
                        else (MrChannelBusyStreamCapture, "v2_channel_busy_stream"))
    capture = None if legacy else klass(root, binding)
    config = replace(
        config, tasks=replace(config.tasks, mesh_link=task == "mesh_link",
                              channel_busy=task == "channel_busy", switch_history=False),
        intervals=replace(config.intervals, mesh_link=5, channel_busy=13),
        radio=replace(config.radio, radio_mode="per_collector", channel_busy_radio=2),
    )
    channel = _Channel(_FRAGMENTS if not fail else _FRAGMENTS[:1], fail)
    attempted = []

    def connect(**kw):
        attempted.append(kw["host"])
        if role is TargetRole.BACKUP and kw["host"] == _PRIMARY:
            raise OSError("simulated primary unavailable")
        assert kw["host"] == (_PRIMARY if role is TargetRole.PRIMARY else _BACKUP)
        return channel if len(attempted) == (2 if role is TargetRole.PRIMARY else 4) else _Channel(())

    monkeypatch.setattr(netmiko_connection, "ConnectHandler", connect)
    # The unrelated terminal monitor is not the tested or enrolled native lane.
    monkeypatch.setattr(OnlineMrCollector, "_start_terminal_monitor_thread", lambda *_: None)
    if fail == "legacy-drain":
        def no_persist(*_):
            raise OSError("simulated legacy writer failure")

        monkeypatch.setattr(OnlineMrCollector, "_persist_stream_line", no_persist)
    service = OnlineMrCollectionService(store, **{injection: capture})

    def run():
        return service.run(config, package_on_stop=False, should_cancel=channel.after_last.is_set)

    return capture, channel, run, attempted, service


def _receiver(root, archive, name="received.zip"):
    path = root / "v2-transfer" / name
    path.parent.mkdir(exist_ok=True, mode=0o700)
    copyfile(archive, path)
    path.chmod(0o600)
    return path


@pytest.mark.parametrize("task", ["mesh_link", "channel_busy"])
@pytest.mark.parametrize("role", [TargetRole.PRIMARY, TargetRole.BACKUP])
def test_actual_product_independent_sender_receiver_keeps_raw_order_and_equal_observations(scope, monkeypatch, task, role):
    root, _, _, binding = scope
    _, shell, run, attempted, service = _exercise(scope, monkeypatch, task=task, role=role)
    # Independent settings at the receiver (not populated by parsing the incoming file).
    enrolled = MrRepeatShardOrigin(binding, task, role, "ssh", 5 if task == "mesh_link" else 13,
                                   None if task == "mesh_link" else 2)
    out = root.parent / "v2-transfer" / "sent.zip"
    out.parent.mkdir(mode=0o700)
    with pytest.raises(MrV2CaptureBlocked, match="no normally stopped handoff"):
        service.export_v2_repeat_handoff(out)
    result = run()
    assert result["status"] == STATE_STOPPED and result["package_path"] == ""
    assert attempted == ([_PRIMARY] * 2 if role is TargetRole.PRIMARY else [_PRIMARY, _BACKUP] * 2)
    assert shell.closed and shell.repeat_commands == [f"{command}\n" for command in enrolled.commands] + ["\x03"]

    handoff = service.export_v2_repeat_handoff(out)
    assert handoff.origin == enrolled
    report = handoff.report
    assert report.seal == FileReceiptSink(root, enrolled.stream, create=False).verify_seal()
    assert report.seal.confirmed_count == len(_FRAGMENTS)
    assert report.seal.raw_byte_count == sum(len(fragment.encode()) for fragment in _FRAGMENTS)
    original = out.read_bytes()
    assert report.archive_sha256 == sha256(original).hexdigest()
    with pytest.raises(FileExistsError):
        service.export_v2_repeat_handoff(out)

    with ZipFile(out) as zipped:
        metadata = []
        with zipped.open("observations.bin") as items:
            for seq, fragment in enumerate(_FRAGMENTS, 1):
                mlen, rlen = c14._FRAME.unpack(items.read(c14._FRAME.size))
                record = json.loads(items.read(mlen))
                raw = items.read(rlen)
                metadata.append(record)
                assert record["sequence"] == seq and record["host_received_ns"] > 0 and record["attempt"] == 1
                assert record["format"] == "cli_stream_fragment" and record["selector"] == enrolled.selector
                assert record["role"] == role.value and record["stream"]["source_id"] == enrolled.stream.source_id
                assert raw == fragment.encode("utf-8") and record["raw"]["sha256"] == sha256(raw).hexdigest()
            assert items.read(1) == b""
        assert metadata[0]["raw"] == metadata[1]["raw"] and metadata[0]["sequence"] != metadata[1]["sequence"]
        for secret in (b"synthetic-auth-never-store-in-v2", _PRIMARY.encode(), _BACKUP.encode()):
            assert secret not in zipped.read("manifest.json") and secret not in zipped.read("observations.bin")
    other = replace(enrolled, role=TargetRole.BACKUP if role is TargetRole.PRIMARY else TargetRole.PRIMARY)
    with pytest.raises(FileNotFoundError):
        FileReceiptSink(root, other.stream, create=False).verify_seal()

    with TemporaryDirectory(dir=root.parent.parent) as private:
        receiver = Path(private)
        staged = _receiver(receiver, out)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        options = dict(site_alias=binding.product_site, device=binding.device, registered=enrolled, expected=report.pin)
        for _ in range(2):
            assert verify_native_mr_repeat(staged, **options) == report
        wrong_lane = (replace(enrolled, task="channel_busy", radio=2) if task == "mesh_link"
                      else replace(enrolled, task="mesh_link", radio=None))
        for wrong in (
            dict(site_alias="different-site"),
            dict(device=DeviceKey(uid(998), binding.device.device_id)),
            dict(device=DeviceKey(binding.device.site_id, uid(998))),
            dict(registered=other), dict(registered=wrong_lane),
            dict(registered=replace(enrolled, interval=enrolled.interval + 1)),
            dict(registered=replace(enrolled, protocol="telnet")),
            dict(expected=replace(report.pin, ordered_receipts_sha256="0" * 64)),
        ):
            with pytest.raises(ValueError):
                verify_native_mr_repeat(staged, **(options | wrong))
        if task == "channel_busy":
            with pytest.raises(ValueError, match="registered shard descriptor"):
                verify_native_mr_repeat(staged, **(options | dict(registered=replace(enrolled, radio=1))))
        shortened = _receiver(receiver, out, "truncated.zip")
        shortened.write_bytes(original[:-21])
        with pytest.raises(ValueError, match="SHA-256"):
            verify_native_mr_repeat(shortened, **options)
        shortened_pin = replace(report.pin, archive_sha256=sha256(shortened.read_bytes()).hexdigest())
        with pytest.raises(ValueError):
            verify_native_mr_repeat(shortened, **(options | dict(expected=shortened_pin)))
        if task == "mesh_link" and role is TargetRole.BACKUP:
            # No sender runtime or source files used by the receiver on process restart.
            pid = os.fork()
            if pid == 0:
                code = 77
                try:
                    if verify_native_mr_repeat(staged, **options) == report:
                        code = 0
                finally:
                    os._exit(code)
            assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
        assert staged.read_bytes() == original
        assert {p.name for p in receiver.iterdir()} == {"v2-transfer"}

    assert out.read_bytes() == original


@pytest.mark.parametrize("bad", ["unregistered-role", "historical-json", "bad-utf8-tail"])
def test_valid_c14_tail_cannot_substitute_unenrolled_repeat_evidence(scope, monkeypatch, bad):
    root, _, _, binding = scope
    _, _, run, _, service = _exercise(scope, monkeypatch)
    run()
    out = root.parent / "v2-transfer" / "good.zip"
    out.parent.mkdir(mode=0o700)
    good = service.export_v2_repeat_handoff(out)
    enrolled = good.origin
    source = FileReceiptSink(root, enrolled.stream)
    records = [source.replay(ObservationKey(enrolled.stream, i)).received for i in (1, 2, 3)]
    records[2] = replace(records[2], capture=replace(records[2].capture, **{
        "unregistered-role": {"role": TargetRole.BACKUP},
        "historical-json": {"format": CaptureFormat.HISTORICAL_JSON, "payload": b'{"synthetic": true}'},
        "bad-utf8-tail": {"payload": b"cropped-utf8:\xe9"},
    }[bad]))
    with TemporaryDirectory(dir=root.parent.parent) as private:
        receiver = Path(private)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        synthetic = FileReceiptSink(receiver / "v2-capture", enrolled.stream)
        synthetic.register_source_descriptor(enrolled._descriptor())
        for item in records:
            synthetic.commit(item)
        synthetic.seal(first_sequence=1, confirmed_count=len(records))
        path = _receiver(receiver, out, "original.zip").with_name("bad-last.zip")
        malformed = c14.export_sealed_transfer(synthetic, path)
        assert c14.verify_sealed_transfer(path, expected=malformed.pin) == malformed
        with pytest.raises(ValueError, match="registered"):
            verify_native_mr_repeat(path, site_alias=binding.product_site, device=binding.device,
                                    registered=enrolled, expected=malformed.pin)
        # Failure cannot change earlier source receipts or the valid independent archive.
        assert verify_native_mr_repeat(path.with_name("original.zip"), site_alias=binding.product_site,
                                       device=binding.device, registered=enrolled, expected=good.report.pin) == good.report


@pytest.mark.parametrize("fail", ["read", "stop", "legacy-drain", "close"])
def test_actual_product_failure_keeps_prefix_but_never_publishes_handoff(scope, monkeypatch, fail):
    root, _, _, binding = scope
    capture, shell, run, _, _ = _exercise(scope, monkeypatch, fail=fail)
    with pytest.raises(RuntimeError, match="采集异常结束"):
        run()
    assert shell.closed and shell.commands_written == 3
    sink = FileReceiptSink(root, binding.primary, create=False)
    assert sink.replay(ObservationKey(binding.primary, 1)).received.capture.payload == _FRAGMENTS[0].encode()
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    out = root.parent / "v2-transfer" / "not-a-handoff.zip"
    out.parent.mkdir(mode=0o700)
    with pytest.raises(MrV2CaptureBlocked, match="no normally stopped handoff"):
        export_native_mr_repeat(capture, out)
    # A manually sealed already durable prefix is still not actual product
    # normal-stop evidence. There is no retrospective sender enrollment helper.
    sink.seal(first_sequence=1, confirmed_count=1)
    with pytest.raises(MrV2CaptureBlocked, match="no normally stopped handoff"):
        export_native_mr_repeat(capture, out)
    assert not list(out.parent.iterdir())


def test_actual_product_process_killed_after_first_durable_receipt(scope, monkeypatch):
    root, _, _, binding = scope
    capture, _, run, _, _ = _exercise(scope, monkeypatch, task="channel_busy", role=TargetRole.BACKUP)
    pid = os.fork()
    if pid == 0:
        commit = FileReceiptSink.commit

        def interrupted(sink, item):
            commit(sink, item)
            os._exit(76)

        FileReceiptSink.commit = interrupted
        try:
            run()
        finally:
            os._exit(77)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 76
    sink = FileReceiptSink(root, binding.backup, create=False)
    assert sink.replay(ObservationKey(binding.backup, 1)).received.capture.payload == _FRAGMENTS[0].encode()
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    with pytest.raises(FileNotFoundError):
        sink.replay(ObservationKey(binding.backup, 2))
    folder = root.parent / "v2-transfer"
    folder.mkdir(mode=0o700)
    with pytest.raises(MrV2CaptureBlocked, match="no normally stopped handoff"):
        export_native_mr_repeat(capture, folder / "unclosed.zip")
    assert not list(folder.iterdir())


def test_default_product_has_no_new_handoff_requirements_and_declines_mixed_binding(scope, monkeypatch):
    root, store, config, binding = scope
    _, _, run, _, service = _exercise(scope, monkeypatch, fail="stop", legacy=True)
    assert run()["status"] == STATE_STOPPED  # previous best-effort stop
    assert not root.exists()
    with pytest.raises(ValueError, match="exactly one"):
        service.export_v2_repeat_handoff(root.parent / "v2-transfer" / "not-enabled.zip")
    with pytest.raises(ValueError, match="independently"):
        OnlineMrCollector(config, store, v2_mesh_stream=MrMeshStreamCapture(root, binding),
                          v2_channel_busy_stream=MrChannelBusyStreamCapture(root, binding))
