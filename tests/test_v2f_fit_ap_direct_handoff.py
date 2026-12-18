"""Native handoff via the registered FIT-AP task, using only C09 synthetic channels."""
import json
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Event
from uuid import UUID
from zipfile import ZipFile

import pytest

from netconsole.core.paths import PathResolver
from netconsole.core.v2_identity_contract import CaptureFormat, DeviceKey, ObservationKey, StreamKey, TargetRole
from netconsole.services.ac.fit_ap_direct_handoff import (
    TASK_TYPE, FitApDirectOrigin, FitApNativeHandoff, verify_native_fit_ap_direct,
)
from netconsole.services.ac.fit_ap_direct_v2 import _EXPECTED
from netconsole.services.job_center.handlers import ac_jobs
from netconsole.services.job_center.job_context import BackgroundTaskCancelled, JobContext
from netconsole.services.job_center.job_registry import get_handler
from netconsole.storage import v2_sealed_transfer as c14
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_fit_ap_direct_product import (
    AP1, AP2, CONTROLLER, LLDP, isolated as scope_fixture,
    prohibit_side_effects as side_effects_fixture, target,
)

isolated = scope_fixture
prohibit_side_effects = side_effects_fixture
_ID = "fitap-f18-registered-job"
_PROMPT = "AP-F18"
_LLDP_ZERO = "Total LLDP neighbors: 0"
_LLDP_OK = LLDP.strip().replace("TEST-SW", "测试-LAB-SW") + "\r\nTotal neighbors: 1"
_IFACE = "GigabitEthernet1/0/2 transceiver diagnostic information:"
_OPTIC_HEADER = "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)"
_OPTIC_ZERO = f"{_IFACE}\r\nCurrent diagnostic parameters:\r\n{_OPTIC_HEADER}\r\n43 3.31 6.10 0.00 -6.09"
_OPTIC_UNKNOWN = f"{_IFACE}\r\nCurrent diagnostic parameters:\r\n{_OPTIC_HEADER}\r\n43 3.31 6.10 N/A -"
_OPTIC_ABSENT = f"{_IFACE}\r\nThe transceiver is absent."


def _wire_reply(selector, body, *, final=True, fixture_prompt=_PROMPT):
    commands = dict(_EXPECTED)
    prompt = f"<{fixture_prompt}>"
    return f"{prompt}{commands[selector]}\r\n{body}\r\n" + (prompt + "\r\n" if final else "")


def _resolved(root):
    return {scope["metadata"]["ap"]["device_id"]: scope for scope in (
        json.loads(path.read_bytes()) for path in root.glob("*/source.json")
    )}


def _out(root, basename):
    folder = root / "v2-transfer"
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder / basename


def _stage(receiver, archive, basename="received.zip"):
    destination = _out(receiver, basename)
    copyfile(archive, destination)
    destination.chmod(0o600)
    return destination


def _setup(isolated, monkeypatch, fixture_text, *, both=False, cancelled=None, patch=None):
    work, root = isolated
    targets = target() if both else target()[:1]
    events = []
    lane = FitApNativeHandoff(
        workspace=work, capture_root=root, site_alias="lab", controller=CONTROLLER, task_id=_ID,
        targets=targets, prompts={t.device: _PROMPT for t in targets}, fixture_text=fixture_text,
    )
    ctx = JobContext(
        task_type=TASK_TYPE, job_id=_ID,
        params={"site_name": "lab", "device_uuid": CONTROLLER.device_id, "mode": "collect", "concurrency": 500} | (patch or {}),
        progress_callback=lambda stage, _i, _n, payload: events.append((stage, payload)),
        should_cancel=cancelled, paths=PathResolver(app_root=work, data_root=root.parent / "active"),
    )

    def no_db(*_args, **_kwargs):
        pytest.fail("the guarded registration took a legacy database or service path")

    monkeypatch.setattr(ac_jobs, "Database", no_db)
    monkeypatch.setattr(ac_jobs, "AcOpticalService", no_db)
    handler = get_handler(TASK_TYPE)
    assert handler is ac_jobs.ac_fit_ap_optical_refresh
    return lane, ctx, events, handler


@pytest.mark.parametrize(
    "lldp,optical,count,state,rx,tx",
    [
        (_LLDP_OK, _OPTIC_ZERO, 1, "REPORTED_POWER", "0.00", "-6.09"),
        (_LLDP_ZERO, _OPTIC_ABSENT, 0, "REPORTED_NO_MODULE", None, None),
        (_LLDP_OK, _OPTIC_UNKNOWN, 1, "REPORTED_UNKNOWN", None, None),
    ],
)
def test_registered_worker_archives_independent_ap_replies_without_clock_or_switch_borrowing(
    isolated, prohibit_side_effects, monkeypatch, lldp, optical, count, state, rx, tx,
):
    work, root = isolated
    responses = {
        "fit_ap_lldp": _wire_reply("fit_ap_lldp", lldp),
        "fit_ap_optical": _wire_reply("fit_ap_optical", optical),
    }

    def fixture(scope):
        if scope.selector == "fit_ap_optical":
            scope_json = _resolved(root)[scope.target.device.device_id]
            stream = StreamKey(**scope_json["stream"])
            assert FileReceiptSink(root, stream, create=False).inspect_receipt(
                ObservationKey(stream, 1), max_bytes=4096,
            ).received.capture.payload == responses["fit_ap_lldp"].encode()
        return responses[scope.selector]

    lane, context, activity, handler = _setup(isolated, monkeypatch, fixture, both=True)
    archive = _out(root.parent, "ap1.zip")
    with pytest.raises(ValueError, match="no eligible completed"):
        lane.export(ap=AP1, destination=archive)
    result = handler(context, v2_handoff=lane)
    assert result["task_id"] == _ID and result["status"] == "success" and result["optical_rows_updated"] == 0
    assert result["v2_handoff_ready_ap_uuids"] == (AP1.device_id, AP2.device_id)
    assert result["v2_responses_by_ap"] == {AP1.device_id: 2, AP2.device_id: 2}
    assert activity and not list(work.iterdir())
    scope = _resolved(root)
    assert len(scope) == 2
    sent = lane.export(ap=AP1, destination=archive)
    other = lane.export(ap=AP2, destination=_out(root.parent, "ap2.zip"))
    enrolled = FitApDirectOrigin("lab", CONTROLLER, AP1, _ID, StreamKey(**scope[AP1.device_id]["stream"]), _PROMPT)
    assert sent.origin == enrolled and sent.origin.stream.source_id != other.origin.stream.source_id
    assert sent.origin.stream.generation_id != other.origin.stream.generation_id
    assert sent.origin.stream.session_id == other.origin.stream.session_id == result["collect_run_uuid"]
    assert sent.report.seal.confirmed_count == 2 and sent.report.seal.first_sequence == 1
    assert sent.evidence.reported_neighbors == count and sent.evidence.optical_state == state
    assert sent.evidence.lldp_state == ("REPORTED_NEIGHBORS" if count else "REPORTED_NONE")
    assert (sent.evidence.rx_dbm, sent.evidence.tx_dbm, sent.evidence.ap_device_time) == (rx, tx, None)
    original = archive.read_bytes()
    assert sent.report.archive_sha256 == sha256(original).hexdigest()
    with pytest.raises(FileExistsError):
        lane.export(ap=AP1, destination=archive)
    with ZipFile(archive) as zipped, zipped.open("observations.bin") as items:
        for i, (selector, command) in enumerate(_EXPECTED, 1):
            mlen, rlen = c14._FRAME.unpack(items.read(c14._FRAME.size))
            meta = json.loads(items.read(mlen))
            data = items.read(rlen)
            assert meta["sequence"] == i and meta["attempt"] == 1 and meta["host_received_ns"] > 0
            assert meta["selector"] == selector and meta["role"] == "UNKNOWN" and meta["format"] == "cli_response_text"
            assert data == responses[selector].encode("utf-8") and meta["raw"]["sha256"] == sha256(data).hexdigest()
            assert scope[AP1.device_id]["metadata"]["commands_by_selector"][selector] == command
        assert items.read(1) == b""
        metadata = scope[AP1.device_id]["metadata"]
        assert metadata["task_type"] == TASK_TYPE and metadata["task_id"] == _ID and metadata["side"] == "AP_DIRECT"
        assert metadata["collection_run_id"] == result["collect_run_uuid"]
        assert b"192.0.2.18" not in zipped.read("manifest.json")

    with TemporaryDirectory(dir=root.parent.parent) as private:
        receiver = Path(private)
        inbox = _stage(receiver, archive)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        options = dict(site_alias="lab", controller=CONTROLLER, ap=AP1, registered=enrolled, expected=sent.report.pin)
        assert verify_native_fit_ap_direct(inbox, **options) == sent
        if state == "REPORTED_NO_MODULE":
            pid = os.fork()
            if pid == 0:
                code = 77
                try:
                    if verify_native_fit_ap_direct(inbox, **options) == sent:
                        code = 0
                finally:
                    os._exit(code)
            assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
        for wrong in (
            dict(site_alias="wrong"),
            dict(controller=DeviceKey(str(UUID(int=901)), CONTROLLER.device_id)),
            dict(controller=DeviceKey(AP1.site_id, str(UUID(int=901)))),
            dict(ap=AP2),
            dict(registered=other.origin),
            dict(registered=replace(enrolled, task_id="prior-job")),
            dict(registered=replace(enrolled, fixture_prompt="Wrong")),
            dict(expected=replace(sent.report.pin, ordered_receipts_sha256="0" * 64)),
        ):
            with pytest.raises(ValueError):
                verify_native_fit_ap_direct(inbox, **(options | wrong))
        broken = _stage(receiver, archive, "cut.zip")
        broken.write_bytes(original[:-19])
        with pytest.raises(ValueError, match="SHA-256"):
            verify_native_fit_ap_direct(broken, **options)
        with pytest.raises(ValueError):
            verify_native_fit_ap_direct(broken, **(options | dict(
                expected=replace(sent.report.pin, archive_sha256=sha256(broken.read_bytes()).hexdigest()),
            )))
        assert inbox.read_bytes() == original
        assert {p.name for p in receiver.iterdir()} == {"v2-transfer"}


@pytest.mark.parametrize("bad", ["optical-tail", "short-optical-row", "mixed-optical-unknown", "header-only-lldp", "wrong-lldp-count", "paged-lldp"])
def test_raw_pair_and_even_legacy_success_cannot_substitute_missing_response_qualification(
    isolated, prohibit_side_effects, monkeypatch, bad,
):
    _, root = isolated
    replies = dict(fit_ap_lldp=_wire_reply("fit_ap_lldp", _LLDP_OK), fit_ap_optical=_wire_reply("fit_ap_optical", _OPTIC_ZERO))
    updates = {
        "optical-tail": ("fit_ap_optical", _wire_reply("fit_ap_optical", _OPTIC_ZERO, final=False)),
        "short-optical-row": ("fit_ap_optical", _wire_reply("fit_ap_optical", _OPTIC_ZERO.removesuffix(" -6.09"))),
        "mixed-optical-unknown": ("fit_ap_optical", _wire_reply("fit_ap_optical", _OPTIC_ZERO.replace("-6.09", "N/A"))),
        "header-only-lldp": ("fit_ap_lldp", _wire_reply("fit_ap_lldp", _LLDP_OK.splitlines()[0])),
        "wrong-lldp-count": ("fit_ap_lldp", _wire_reply("fit_ap_lldp", _LLDP_OK[:-1] + "3")),
        "paged-lldp": ("fit_ap_lldp", _wire_reply("fit_ap_lldp", _LLDP_OK + "\r\n--More--")),
    }
    selector, raw = updates[bad]
    replies[selector] = raw
    lane, ctx, _, handler = _setup(isolated, monkeypatch, lambda scope: replies[scope.selector])
    result = handler(ctx, v2_handoff=lane)
    assert result["status"] == "success" and result["v2_handoff_ready_ap_uuids"] == ()
    assert result["v2_responses_by_ap"][AP1.device_id] == 2
    stream = StreamKey(**_resolved(root)[AP1.device_id]["stream"])
    sink = FileReceiptSink(root, stream, create=False)
    for i, (name, _) in enumerate(_EXPECTED, 1):
        assert sink.replay(ObservationKey(stream, i)).received.capture.payload == replies[name].encode("utf-8")
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    with pytest.raises(ValueError, match="no eligible"):
        lane.export(ap=AP1, destination=_out(root.parent, "ineligible.zip"))


@pytest.mark.parametrize("mode", ["disconnect", "cancel-first", "cancel-final", "write", "seal", "oversize"])
def test_faults_keep_confirmed_raw_without_claiming_handoff(isolated, prohibit_side_effects, monkeypatch, mode):
    _, root = isolated
    stop = Event()
    replies = dict(fit_ap_lldp=_wire_reply("fit_ap_lldp", _LLDP_OK), fit_ap_optical=_wire_reply("fit_ap_optical", _OPTIC_ZERO))
    if mode == "oversize":
        replies["fit_ap_optical"] = _wire_reply("fit_ap_optical", _OPTIC_ZERO + " " * (c14.MAX_RECEIVER_BATCH_BYTES + 1))

    def read(scope):
        sel = scope.selector
        if mode == "disconnect" and sel == "fit_ap_optical":
            raise TimeoutError("simulated second command connection loss")
        if (mode == "cancel-first" and sel == "fit_ap_lldp") or (mode == "cancel-final" and sel == "fit_ap_optical"):
            stop.set()
        return replies[sel]

    if mode == "write":
        original = FileReceiptSink.commit

        def fail_disk(sink, item):
            if item.key.sequence == 2:
                raise OSError("simulated filesystem failure")
            return original(sink, item)

        monkeypatch.setattr(FileReceiptSink, "commit", fail_disk)
    if mode == "seal":
        def fail_seal(*_, **__):
            raise OSError("simulated sealing failure")

        monkeypatch.setattr(FileReceiptSink, "seal", fail_seal)
    lane, ctx, _, handler = _setup(isolated, monkeypatch, read, cancelled=stop.is_set)
    if mode in ("seal", "oversize"):
        assert handler(ctx, v2_handoff=lane)["v2_handoff_ready_ap_uuids"] == ()
    elif mode.startswith("cancel"):
        with pytest.raises(BackgroundTaskCancelled):
            handler(ctx, v2_handoff=lane)
    else:
        with pytest.raises(RuntimeError, match="FIT_AP_TEST_FAILED"):
            handler(ctx, v2_handoff=lane)
    stream = StreamKey(**_resolved(root)[AP1.device_id]["stream"])
    sink = FileReceiptSink(root, stream, create=False)
    assert sink.replay(ObservationKey(stream, 1)).received.capture.payload == replies["fit_ap_lldp"].encode()
    if mode in ("cancel-first", "disconnect", "write"):
        with pytest.raises(FileNotFoundError):
            sink.replay(ObservationKey(stream, 2))
    else:
        assert sink.replay(ObservationKey(stream, 2)).received.capture.payload == replies["fit_ap_optical"].encode()
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    if mode == "cancel-final":
        # Two genuine Raw pairs do not prove a normally completed product task.
        sink.seal(first_sequence=1, confirmed_count=2)
    with pytest.raises(ValueError, match="no eligible"):
        lane.export(ap=AP1, destination=_out(root.parent, "failed-ap.zip"))


def test_partial_task_publishes_only_completed_enrolled_ap(isolated, prohibit_side_effects, monkeypatch):
    _, root = isolated

    def read(scope):
        if scope.selector == "fit_ap_lldp":
            return _wire_reply(scope.selector, _LLDP_OK)
        return _wire_reply(scope.selector, _OPTIC_ZERO if scope.target.device == AP1 else "% Incomplete command")

    lane, ctx, _, handler = _setup(isolated, monkeypatch, read, both=True)
    result = handler(ctx, v2_handoff=lane)
    assert result["status"] == "partial_success" and result["failed_aps"] == 1
    assert result["v2_responses_by_ap"] == {AP1.device_id: 2, AP2.device_id: 2}
    assert result["v2_handoff_ready_ap_uuids"] == (AP1.device_id,)
    a_zip = _out(root.parent, "healthy.zip")
    original = lane.export(ap=AP1, destination=a_zip)
    before = a_zip.read_bytes()
    with pytest.raises(ValueError, match="no eligible"):
        lane.export(ap=AP2, destination=_out(root.parent, "rejected.zip"))
    stream = StreamKey(**_resolved(root)[AP2.device_id]["stream"])
    sink = FileReceiptSink(root, stream, create=False)
    assert b"% Incomplete command" in sink.replay(ObservationKey(stream, 2)).received.capture.payload
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    assert a_zip.read_bytes() == before and sha256(before).hexdigest() == original.report.archive_sha256


@pytest.mark.parametrize("bad", ["bad-tail", "wrong-role", "wrong-format", "wrong-selector", "missing-record"])
def test_structurally_valid_c14_is_not_a_valid_typed_ap_command_pair(isolated, prohibit_side_effects, monkeypatch, bad):
    _, root = isolated
    lane, ctx, _, handler = _setup(
        isolated, monkeypatch,
        lambda scope: _wire_reply(scope.selector, _LLDP_OK if scope.selector == "fit_ap_lldp" else _OPTIC_ZERO),
    )
    handler(ctx, v2_handoff=lane)
    archive = _out(root.parent, "good.zip")
    sent = lane.export(ap=AP1, destination=archive)
    source = FileReceiptSink(root, sent.origin.stream, create=False)
    items = [source.replay(ObservationKey(sent.origin.stream, i)).received for i in (1, 2)]
    if bad == "missing-record":
        items.pop()
    elif bad == "wrong-selector":
        items[1] = replace(items[1], selector="fit_ap_lldp")
    else:
        fields = {
            "bad-tail": {"payload": _wire_reply("fit_ap_optical", _OPTIC_ZERO, final=False).encode()},
            "wrong-role": {"role": TargetRole.PRIMARY},
            "wrong-format": {"format": CaptureFormat.HISTORICAL_JSON},
        }[bad]
        items[1] = replace(items[1], capture=replace(items[1].capture, **fields))
    with TemporaryDirectory(dir=root.parent.parent) as private:
        receiver = Path(private)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        wrong = FileReceiptSink(receiver / "v2-capture", sent.origin.stream)
        wrong.register_source_descriptor(_resolved(root)[AP1.device_id]["metadata"])
        for item in items:
            wrong.commit(item)
        wrong.seal(first_sequence=1, confirmed_count=len(items))
        wrong_path = _out(receiver, "not-fitap.zip")
        generic = c14.export_sealed_transfer(wrong, wrong_path)
        assert c14.verify_sealed_transfer(wrong_path, expected=generic.pin) == generic
        options = dict(site_alias="lab", controller=CONTROLLER, ap=AP1, registered=sent.origin)
        with pytest.raises(ValueError):
            verify_native_fit_ap_direct(wrong_path, expected=generic.pin, **options)
        assert verify_native_fit_ap_direct(_stage(receiver, archive), expected=sent.report.pin, **options) == sent


def test_actual_worker_process_dies_after_first_confirmed_lldp(isolated, prohibit_side_effects, monkeypatch):
    _, root = isolated
    lane, ctx, _, handler = _setup(isolated, monkeypatch, lambda scope: _wire_reply(scope.selector, _LLDP_OK))
    pid = os.fork()
    if pid == 0:
        original = FileReceiptSink.commit

        def interrupt_after_durability(sink, item):
            original(sink, item)
            os._exit(76)

        FileReceiptSink.commit = interrupt_after_durability
        try:
            handler(ctx, v2_handoff=lane)
        finally:
            os._exit(77)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 76
    stream = StreamKey(**_resolved(root)[AP1.device_id]["stream"])
    sink = FileReceiptSink(root, stream, create=False)
    assert sink.replay(ObservationKey(stream, 1)).received.capture.payload == _wire_reply("fit_ap_lldp", _LLDP_OK).encode()
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    with pytest.raises(ValueError, match="no eligible"):
        lane.export(ap=AP1, destination=_out(root.parent, "interrupted.zip"))


@pytest.mark.parametrize("patch", [{"site_name": "wrong"}, {"device_uuid": AP1.device_id}, {"db_path": "/not-used.db"}])
def test_f18_scope_rejected_before_artifact_or_connection(isolated, prohibit_side_effects, monkeypatch, patch):
    _, root = isolated
    lane, ctx, _, handler = _setup(
        isolated, monkeypatch, lambda _: pytest.fail("wrong scope reached fixture"), patch=patch,
    )
    with pytest.raises((ValueError, PermissionError)):
        handler(ctx, v2_handoff=lane)
    assert not root.exists()


def test_tampered_local_final_receipt_leaves_other_ap_eligible_and_preserves_payload(isolated, prohibit_side_effects, monkeypatch):
    _, root = isolated
    lane, ctx, _, handler = _setup(
        isolated, monkeypatch,
        lambda scope: _wire_reply(scope.selector, _LLDP_OK if scope.selector == "fit_ap_lldp" else _OPTIC_ZERO),
        both=True,
    )
    actual_collect = ac_jobs.collect_h3c_fit_ap_optical

    def damaged_receipt(*args, **kwargs):
        result = actual_collect(*args, **kwargs)
        stream = StreamKey(**_resolved(root)[AP2.device_id]["stream"])
        sink = FileReceiptSink(root, stream, create=False)
        _, receipt_path = sink._locations(ObservationKey(stream, 2))
        receipt = json.loads(receipt_path.read_bytes())
        del receipt["role"]
        receipt_path.write_bytes(json.dumps(receipt).encode())
        return result

    monkeypatch.setattr(ac_jobs, "collect_h3c_fit_ap_optical", damaged_receipt)
    result = handler(ctx, v2_handoff=lane)
    assert result["status"] == "success" and result["v2_handoff_ready_ap_uuids"] == (AP1.device_id,)
    stream = StreamKey(**_resolved(root)[AP2.device_id]["stream"])
    sink = FileReceiptSink(root, stream, create=False)
    payload_path, _ = sink._locations(ObservationKey(stream, 2))
    assert payload_path.read_bytes() == _wire_reply("fit_ap_optical", _OPTIC_ZERO).encode()
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    with pytest.raises(ValueError, match="no eligible"):
        lane.export(ap=AP2, destination=_out(root.parent, "corrupt-local-receipt.zip"))
