"""F17: product AC Mesh-Link poll, using only the existing simulated adapter."""
import json
import os
import time
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Event
from uuid import UUID
from zipfile import ZipFile

import pytest

from netconsole.core.v2_identity_contract import CaptureFormat, DeviceKey, StreamKey, TargetRole
from netconsole.services.ac import mesh_link_refresh_service as refresh
from netconsole.services.ac.mesh_link_query_service import AcMeshLinkQueryService
from netconsole.services.ac.mesh_link_resident_polling_service import AcMeshLinkResidentPollingWorkerService
from netconsole.services.ac.mesh_link_v2 import (
    C08_CLOCK, C08_HISTORY, C08_MESH_V5, C08_MESH_V9, AcMeshPollOrigin, verify_native_ac_mesh_poll,
)
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.storage import v2_sealed_transfer as c14
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_ac_mesh_link_product import _receipts, _scopes, fixtures, isolated as scope_fixture, resident

isolated = scope_fixture
_REJECTED = "% Unrecognized command found at '^' position.\r\n"
_V5_VALID = "Local AP Name : 测试AP\r\nPeer Name : 列车12-MR-CT\r\nPeer MAC : 1000-0000-0012\r\n" + (
    "Local MAC : 0000-0001-0001\r\nStatus : ACTIVE\r\nRSSI : -60\r\nRX Packets : 3\r\nTX Packets : 5\r\n"
)


def _worker(paths, capture, outputs=None):
    connection = fixtures._FakeConnection(fixtures._outputs() if outputs is None else outputs)
    return refresh.AcMeshLinkRefreshWorkerService(
        paths, connection_factory=lambda _: connection, v2_capture=capture,
    ), connection


def _destination(container, name):
    folder = container / "v2-transfer"
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder / name


def _receiver(container, archive, name="received.zip"):
    path = _destination(container, name)
    copyfile(archive, path)
    path.chmod(0o600)
    return path


def _registered(capture, scope, *, history, v5=False, task="manual-v9", source="ac_live_refresh"):
    # Trusted controller independently knows the selected logical identities
    # and command plan; it does not parse the incoming archive to enroll them.
    return AcMeshPollOrigin(
        capture.site_alias, capture.controller_key, DeviceKey(capture.site_uuid, capture.controller_uuid),
        task, source, StreamKey(**scope["stream"]), history, v5,
    )


@pytest.mark.parametrize(
    "history,v9_replaced,history_state",
    [
        (None, None, "NOT_REQUESTED"),
        ("Total records: 0\r\n", None, "TEXT_RETURNED"),
        ("", None, "NO_TEXT"),
        (_REJECTED, "", "CLI_REJECTED"),
        ("status message mentions an error: as part of a label", _REJECTED, "TEXT_RETURNED"),
    ],
)
def test_manual_product_raw_handoff_checks_main_fallback_and_optional_history_separately(
    isolated, monkeypatch, history, v9_replaced, history_state,
):
    paths, capture = isolated
    used_v5 = v9_replaced is not None
    outputs = fixtures._outputs(
        fixtures.MESH_OUTPUT.replace("\n", "\r\n") if not used_v5 else v9_replaced,
    )
    outputs[C08_CLOCK] += "\r\n"
    outputs[C08_MESH_V5] = _V5_VALID
    if history is not None:
        outputs[C08_HISTORY] = history
    worker, connection = _worker(paths, capture, outputs)
    archive = _destination(capture.capture_root.parent, "mesh-link.zip")
    with pytest.raises(ValueError, match="no confirmed eligible"):
        worker.export_v2_poll_handoff("manual-v9", archive)
    result = worker.execute(fixtures._context(paths, task_id="manual-v9", include_history=history is not None))
    assert result["records_count"] == 1 and connection.closed
    assert AcMeshLinkQueryService(paths).list_recent_snapshots("site-a").items[0].id == result["snapshot_id"]
    [scope] = _scopes(capture)
    origin = _registered(capture, scope, history=history is not None, v5=used_v5)
    report = worker.export_v2_poll_handoff("manual-v9", archive)
    assert report.origin == origin and report.optional_history == history_state
    assert connection.commands == [refresh.MESH_LINK_REFRESH_COMMANDS[0], *origin.commands]
    assert report.report.seal.confirmed_count == len(origin.commands)
    assert report.report.seal.raw_byte_count == sum(len(outputs[cmd].encode()) for cmd in origin.commands)
    original = archive.read_bytes()
    assert report.report.archive_sha256 == sha256(original).hexdigest()
    with pytest.raises(FileExistsError):
        worker.export_v2_poll_handoff("manual-v9", archive)
    with ZipFile(archive) as zipped, zipped.open("observations.bin") as items:
        descriptor = scope["metadata"]
        for seq, command in enumerate(origin.commands, 1):
            mlen, rlen = c14._FRAME.unpack(items.read(c14._FRAME.size))
            record = json.loads(items.read(mlen))
            raw = items.read(rlen)
            assert record["sequence"] == seq and record["attempt"] == 1 and record["host_received_ns"] > 0
            assert record["format"] == "cli_response_text" and record["role"] == "UNKNOWN"
            assert descriptor["commands_by_selector"][record["selector"]] == command
            assert raw == outputs[command].encode() and record["raw"]["sha256"] == sha256(raw).hexdigest()
        assert items.read(1) == b""
        for disallowed in (b"secret-value", b"10.0.0.1"):
            assert disallowed not in zipped.read("manifest.json") and disallowed not in zipped.read("observations.bin")
    with TemporaryDirectory(dir=capture.capture_root.parent.parent) as private:
        receiver = Path(private)
        staged = _receiver(receiver, archive)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        options = dict(site_alias=origin.site_alias, controller=origin.controller, registered=origin,
                       expected=report.report.pin)
        assert verify_native_ac_mesh_poll(staged, **options) == report
        if used_v5 and history_state == "CLI_REJECTED":
            pid = os.fork()
            if pid == 0:
                code = 77
                try:
                    if verify_native_ac_mesh_poll(staged, **options) == report:
                        code = 0
                finally:
                    os._exit(code)
            assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
        for wrong in (
            dict(site_alias="site-b"),
            dict(controller=DeviceKey(str(UUID(int=801)), origin.controller.device_id)),
            dict(controller=DeviceKey(origin.controller.site_id, str(UUID(int=802)))),
            dict(registered=replace(origin, controller_key="some-other-controller")),
            dict(registered=replace(origin, artifact_key="another-poll")),
            dict(registered=replace(origin, source_type="ac_resident_poll")),
            dict(registered=replace(origin, requested_history=not origin.requested_history)),
            dict(registered=replace(origin, used_v5=not origin.used_v5)),
            dict(expected=replace(report.report.pin, ordered_receipts_sha256="0" * 64)),
        ):
            with pytest.raises(ValueError):
                verify_native_ac_mesh_poll(staged, **(options | wrong))
        damaged = _receiver(receiver, archive, "truncated.zip")
        damaged.write_bytes(original[:-20])
        with pytest.raises(ValueError, match="SHA-256"):
            verify_native_ac_mesh_poll(damaged, **options)
        with pytest.raises(ValueError):
            verify_native_ac_mesh_poll(damaged, **(options | dict(
                expected=replace(report.report.pin, archive_sha256=sha256(damaged.read_bytes()).hexdigest()),
            )))
        assert staged.read_bytes() == original
        assert {p.name for p in receiver.iterdir()} == {"v2-transfer"}


@pytest.mark.parametrize("failure", ["prefix", "selector", "role", "format", "utf8", "false-fallback"])
def test_generic_c14_can_be_read_but_nonconforming_command_plan_or_tail_cannot_be_handoff(isolated, monkeypatch, failure):
    paths, capture = isolated
    outputs = fixtures._outputs(_REJECTED)
    outputs[C08_MESH_V5] = _V5_VALID
    worker, _ = _worker(paths, capture, outputs)
    worker.execute(fixtures._context(paths, task_id="known-poll", include_history=True))
    [scope] = _scopes(capture)
    original = worker.export_v2_poll_handoff("known-poll", _destination(capture.capture_root.parent, "complete.zip"))
    origin = original.origin
    records = _receipts(capture, scope, 4)
    if failure == "prefix":
        records.pop()
    elif failure == "selector":
        records[3] = replace(records[3], selector="ac_mesh_link_v9")
    elif failure == "false-fallback":
        records[1] = replace(records[1], capture=replace(records[1].capture, payload=fixtures.MESH_OUTPUT.encode()))
    else:
        tail = {
            "role": {"role": TargetRole.PRIMARY},
            "format": {"format": CaptureFormat.HISTORICAL_JSON},
            "utf8": {"payload": b"undecodable tail\xf0"},
        }[failure]
        records[3] = replace(records[3], capture=replace(records[3].capture, **tail))
    with TemporaryDirectory(dir=capture.capture_root.parent.parent) as private:
        receiver = Path(private)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        raw = FileReceiptSink(receiver / "v2-capture", origin.stream)
        raw.register_source_descriptor(scope["metadata"])
        for record in records:
            raw.commit(record)
        raw.seal(first_sequence=1, confirmed_count=len(records))
        staged = _destination(receiver, "wrong.zip")
        controlled_wrong = c14.export_sealed_transfer(raw, staged)
        assert c14.verify_sealed_transfer(staged, expected=controlled_wrong.pin) == controlled_wrong
        with pytest.raises(ValueError):
            verify_native_ac_mesh_poll(staged, site_alias=origin.site_alias, controller=origin.controller,
                                       registered=origin, expected=controlled_wrong.pin)
        assert raw.verify_seal() == controlled_wrong.seal
        assert verify_native_ac_mesh_poll(
            _receiver(receiver, capture.capture_root.parent / "v2-transfer" / "complete.zip"),
            site_alias=origin.site_alias, controller=origin.controller,
            registered=origin, expected=original.report.pin,
        ) == original


@pytest.mark.parametrize("failure", ["optional-transport", "required-disk", "main-rejected", "snapshot-write", "seal", "oversize"])
def test_no_sender_handoff_until_eligible_product_completion_and_prior_raw_preserved(isolated, monkeypatch, failure):
    paths, capture = isolated
    old, _ = _worker(paths, None)
    prior = old.execute(fixtures._context(paths, task_id="prior"))["snapshot_id"]
    outputs = fixtures._outputs(_REJECTED if failure == "main-rejected" else fixtures.MESH_OUTPUT)
    if failure == "main-rejected":
        outputs[C08_MESH_V5] = _REJECTED
    if failure == "oversize":
        outputs[C08_HISTORY] = "a" * (c14.MAX_RECEIVER_BATCH_BYTES + 1)

    class FakeOptionalUnavailable(fixtures._FakeConnection):
        def send_command(self, command, timeout):
            if failure == "optional-transport" and command == C08_HISTORY:
                raise TimeoutError("simulated optional history adapter did not return")
            return super().send_command(command, timeout)

    connection = FakeOptionalUnavailable(outputs)
    worker = refresh.AcMeshLinkRefreshWorkerService(
        paths, connection_factory=lambda _: connection, v2_capture=capture,
    )
    context = fixtures._context(paths, task_id="failed-poll", include_history=True)
    if failure == "required-disk":
        actual = FileReceiptSink.commit

        def commit(self, item):
            if item.key.sequence == 2:
                raise OSError("synthetic disk error")
            return actual(self, item)

        monkeypatch.setattr(FileReceiptSink, "commit", commit)
    if failure == "snapshot-write":
        def persist_snapshot(*_, **__):
            raise OSError("synthetic snapshot transaction unavailable")

        monkeypatch.setattr(refresh.VehicleMrOnlineStore, "persist_snapshot", persist_snapshot)
    if failure == "seal":
        def seal(*_, **__):
            raise OSError("synthetic seal write unavailable")

        monkeypatch.setattr(FileReceiptSink, "seal", seal)
    if failure in {"seal", "oversize"}:
        saved = worker.execute(context)
        assert saved["records_count"] == 1 and saved["snapshot_id"] != prior
    else:
        with pytest.raises(RuntimeError):
            worker.execute(context)
        assert AcMeshLinkQueryService(paths).list_recent_snapshots("site-a").items[0].id == prior
    [scope] = _scopes(capture)
    receipts = _receipts(capture, scope, {"required-disk": 1, "optional-transport": 2, "main-rejected": 4}.get(failure, 3))
    assert receipts[0].capture.payload == outputs[C08_CLOCK].encode()
    if len(receipts) >= 2:
        assert receipts[1].capture.payload == outputs[C08_MESH_V9].encode()
    with pytest.raises(FileNotFoundError):
        FileReceiptSink(capture.capture_root, StreamKey(**scope["stream"]), create=False).verify_seal()
    out = _destination(capture.capture_root.parent, "not-eligible.zip")
    with pytest.raises(ValueError, match="no confirmed eligible"):
        worker.export_v2_poll_handoff("failed-poll", out)
    assert not out.exists()


def test_resident_actual_completed_product_polls_have_independent_exportable_streams(isolated, monkeypatch):
    paths, capture = isolated
    control, status = resident._control(paths)
    connection = resident._Connection(invalid_mesh_call=3)
    service = AcMeshLinkResidentPollingWorkerService(
        paths, connection_factory=lambda _: connection, v2_capture=capture,
        jitter_ratio=0, wait_slice_seconds=0.02,
    )
    context = resident._context(paths)
    first, second, failed = (f"{context.job_id}-poll-{i}" for i in (1, 2, 3))
    thread, result, errors = resident._run_until(
        service, context, status, lambda row: int(row.get("success_count") or 0) >= 1,
    )
    try:
        first_archive = _destination(capture.capture_root.parent, "poll-0.zip")
        first_handoff = service.export_v2_poll_handoff(first, first_archive)
        first_bytes = first_archive.read_bytes()
        for _ in range(100):
            state = resident._read_status(status)
            if int(state.get("success_count") or 0) >= 2 and int(state.get("failure_count") or 0) >= 1:
                break
            time.sleep(0.02)
        else:
            pytest.fail("second normal and third failed resident poll did not complete")
        all_scopes = {item["metadata"]["poll_key"]: item for item in _scopes(capture)}
        scopes = [all_scopes[first], all_scopes[second]]
        completed = [first_handoff, service.export_v2_poll_handoff(
            second, _destination(capture.capture_root.parent, "poll-1.zip"),
        )]
        assert completed[0].origin.stream.source_id == completed[1].origin.stream.source_id
        assert completed[0].origin.stream.session_id != completed[1].origin.stream.session_id
        assert completed[0].origin.stream.generation_id != completed[1].origin.stream.generation_id
        for i, scope in enumerate(scopes):
            polled = FileReceiptSink(capture.capture_root, StreamKey(**scope["stream"]), create=False)
            assert polled.verify_seal() == completed[i].report.seal
            assert polled.verify_seal().first_sequence == 1
            assert polled.verify_seal().confirmed_count == 2
        malformed = _receipts(capture, all_scopes[failed], 2)
        assert malformed[-1].capture.payload == b"unexpected text"
        with pytest.raises(ValueError, match="no confirmed eligible"):
            service.export_v2_poll_handoff(failed, _destination(capture.capture_root.parent, "poll-failed.zip"))
        assert first_bytes == first_archive.read_bytes()
        assert connection.closed_count == 0  # poll completion is not transport EOF
    finally:
        resident._request_stop(control)
        thread.join(timeout=8)
    assert not errors and result["connection_state"] == "STOPPED" and connection.closed_count == 1
    with TemporaryDirectory(dir=capture.capture_root.parent.parent) as private:
        receiver = Path(private)
        files = [_receiver(receiver, capture.capture_root.parent / "v2-transfer" / f"poll-{i}.zip", f"poll-{i}.zip")
                 for i in (0, 1)]
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        for i, item in enumerate(completed):
            origin = _registered(capture, scopes[i], history=item.origin.requested_history,
                                 task=scopes[i]["metadata"]["poll_key"], source="ac_resident_poll")
            assert verify_native_ac_mesh_poll(files[i], site_alias=origin.site_alias, controller=origin.controller,
                                              registered=origin, expected=item.report.pin) == item
            with pytest.raises(ValueError):
                verify_native_ac_mesh_poll(files[1-i], site_alias=origin.site_alias, controller=origin.controller,
                                           registered=origin, expected=item.report.pin)


def test_cancel_after_final_delivered_response_cannot_upgrade_receipts_to_success(isolated):
    paths, capture = isolated
    stop = Event()

    class CancelAfterRead(fixtures._FakeConnection):
        def send_command(self, command, timeout):
            reply = super().send_command(command, timeout)
            if command == C08_HISTORY:
                stop.set()
            return reply

    outputs = fixtures._outputs()
    worker = refresh.AcMeshLinkRefreshWorkerService(
        paths, connection_factory=lambda _: CancelAfterRead(outputs), v2_capture=capture,
    )
    context = replace(fixtures._context(paths, task_id="cancelled-final", include_history=True), should_cancel=stop.is_set)
    with pytest.raises(BackgroundTaskCancelled):
        worker.execute(context)
    [scope] = _scopes(capture)
    assert _receipts(capture, scope, 3)[-1].capture.payload == outputs[C08_HISTORY].encode()
    sink = FileReceiptSink(capture.capture_root, StreamKey(**scope["stream"]), create=False)
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    sink.seal(first_sequence=1, confirmed_count=3)
    with pytest.raises(ValueError, match="no confirmed eligible"):
        worker.export_v2_poll_handoff("cancelled-final", _destination(capture.capture_root.parent, "cancelled.zip"))
    assert not AcMeshLinkQueryService(paths).list_recent_snapshots("site-a").items


def test_process_exit_after_real_required_command_receipt_keeps_raw_but_not_handoff(isolated):
    paths, capture = isolated
    worker, _ = _worker(paths, capture)
    pid = os.fork()
    if pid == 0:
        original = FileReceiptSink.commit

        def interrupted(sink, item):
            receipt = original(sink, item)
            if item.key.sequence == 2:
                os._exit(76)
            return receipt

        FileReceiptSink.commit = interrupted
        try:
            worker.execute(fixtures._context(paths, task_id="killed", include_history=True))
        finally:
            os._exit(77)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 76
    [scope] = _scopes(capture)
    assert _receipts(capture, scope, 2)[-1].capture.payload == fixtures.MESH_OUTPUT.encode()
    with pytest.raises(FileNotFoundError):
        FileReceiptSink(capture.capture_root, StreamKey(**scope["stream"]), create=False).verify_seal()
    with pytest.raises(ValueError, match="no confirmed eligible"):
        worker.export_v2_poll_handoff("killed", _destination(capture.capture_root.parent, "killed.zip"))
    assert not AcMeshLinkQueryService(paths).list_recent_snapshots("site-a").items
