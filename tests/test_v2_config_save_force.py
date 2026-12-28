from hashlib import sha256
import json
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_config_save_force as capture
from netconsole.application.rail_transit.v2_config_snapshot_capture import IntegerConfigSnapshotTarget
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample


@pytest.fixture
def approved_save(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    stop = Event()
    target = IntegerConfigSnapshotTarget(1, 2, 3, 4, 5, 6, "BACKUP", "192.0.2.1")
    sent = []

    def persist(sequence, payload, receipt):
        with (tmp_path / f"{sequence}.raw").open("xb") as stream:
            stream.write(payload)
        path = tmp_path / f"{sequence}.receipt"
        with path.open("xb") as stream:
            stream.write(receipt)
        return sha256(path.read_bytes()).hexdigest()

    def run(reply="Save the current configuration successfully.", **overrides):
        def send(command, **options):
            prepared = json.loads((tmp_path / "1.raw").read_bytes())
            assert prepared["phase"] == "DISPATCH_PREPARED"
            assert prepared["scope"]["role"] == "BACKUP"
            assert prepared["scope"]["address"] == target.address
            assert prepared["task_id"] == 7 and prepared["session_id"] == 8
            assert json.loads((tmp_path / "1.receipt").read_bytes())["raw_sha256"] == sha256(
                (tmp_path / "1.raw").read_bytes(),
            ).hexdigest()
            assert options["read_timeout"] == 180
            sent.append(command)
            if isinstance(reply, BaseException):
                raise reply
            return reply

        options = dict(task_id=7, session_id=8, kind="mr", software_version="H3C Comware Version 9.1.081",
                       approved_profile_id="h3c.comware.v9.mobile_router.config-save-force.v1",
                       session=SimpleNamespace(host=target.address, send_command_timing=send),
                       budget=ResourceBudget(), sample=lambda: ResourceSample(1024**3), stop=stop, persist=persist)
        return capture.execute_approved_config_save_force(target, **(options | overrides))

    return run, sent, stop, persist


def test_configuration_save_requires_durable_attempt_and_never_reissues_it(approved_save, tmp_path):
    run, sent, _, _ = approved_save
    result = run()
    assert result.outcome == "OBSERVED" and result.sequence == 2 and result.error_code is None
    reply = json.loads((tmp_path / "2.raw").read_bytes())
    assert reply["attempt_receipt_sha256"] == sha256((tmp_path / "1.receipt").read_bytes()).hexdigest()
    assert reply["output"] == "Save the current configuration successfully."
    assert run().error_code == "DISPATCH_INTENT_NOT_DURABLE"
    assert sent == ["save force"]


@pytest.mark.parametrize(
    ("kind", "software_version", "profile_id"),
    (
        ("ac", "H3C Comware Version 7.1.070", "h3c.comware.v7.wireless_controller.config-save-force.v1"),
        ("ac", "H3C Comware Version 9.1.081", "h3c.comware.v9.wireless_controller.config-save-force.v1"),
        ("switch", "H3C Comware Version 7.1.070", "h3c.comware.v7.switch.config-save-force.v1"),
        ("switch", "H3C Comware Version 9.1.081", "h3c.comware.v9.switch.config-save-force.v1"),
        ("mr", "H3C Comware Version 7.1.070", "h3c.comware.v7.mobile_router.config-save-force.v1"),
        ("mr", "H3C Comware Version 9.1.081", "h3c.comware.v9.mobile_router.config-save-force.v1"),
    ),
)
@pytest.mark.parametrize(
    "reply",
    (
        "Save the current configuration successfully.",
        "save force\r\nValidating file. Please wait....\r\n"
        "Saved the current configuration to mainboard device successfully.",
        "[AC] save force\r\n"
        "Validating file. Please wait....\r\n"
        "Saving docker files need some time.\r\n"
        "Saving docker files............\r\n"
        "Done.\r\n"
        "Saved the current configuration to mainboard device successfully.\r\n"
        "[AC]\r\n",
    ),
)
def test_declared_h3c_profiles_accept_only_documented_save_success_replies(
    approved_save, kind, software_version, profile_id, reply,
):
    run, sent, _, _ = approved_save

    result = run(
        reply, kind=kind, software_version=software_version, approved_profile_id=profile_id,
    )

    assert result.outcome == "OBSERVED"
    assert sent == ["save force"]


@pytest.mark.parametrize("reply, sequence, code", [
    (TimeoutError("disconnected"), 1, "COMMAND_RESPONSE_UNAVAILABLE"),
    ("<switch>", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Save the current configuration successfully.\r\nError: save failed", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Saved the current configuration to mainboard device successfully.\r\nunexpected warning", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Saved the current configuration to mainboard device successfully.\r\n[Save failed]", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Saved the current configuration to mainboard device successfully.\r\nDone.", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Saved the current configuration to mainboard device successfully.\r\n[Y/N]", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Saved the current configuration to mainboard device successfully.\r\n[ERROR]", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("[AC] save force\r\nSaved the current configuration to mainboard device successfully.\r\n[WARNING]", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Saved the current configuration to mainboard device successfully.\r\n<Error>", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("[AC] save force\r\nSaved the current configuration to mainboard device successfully.\r\n[Other-AC]", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("save force\r\nSaved the current configuration to mainboard device successfully.\r\n[AC]", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Configuration is saved to device successfully.", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Saved the current configuration of context Admin to mainboard device successfully.", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Saved the current configuration of mdc Admin to mainboard device successfully.", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("[AC] save force\r\n% Invalid input detected at '^' marker.\r\n"
     "Saved the current configuration to mainboard device successfully.", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
    ("Save the current configuration successfully.\r\n"
     "Saved the current configuration to mainboard device successfully.", 2, "COMMAND_RESULT_NOT_CONFIRMED"),
])
def test_send_outcome_is_unconfirmed_without_a_positive_reply(approved_save, reply, sequence, code, tmp_path):
    run, sent, _, _ = approved_save
    result = run(reply)
    assert (result.outcome, result.sequence, result.error_code) == ("UNCONFIRMED", sequence, code)
    assert sent == ["save force"]
    assert result.receipt_sha256 == sha256((tmp_path / f"{sequence}.receipt").read_bytes()).hexdigest()
    if sequence == 2:
        stored_reply = json.loads((tmp_path / "2.raw").read_bytes())
        assert stored_reply["output"] == reply
        attempt = json.loads((tmp_path / "1.raw").read_bytes())
        assert capture.classify_save_force_response(stored_reply, attempt, (tmp_path / "1.receipt").read_bytes()) == "UNCONFIRMED"


def test_cancelling_after_intent_but_before_native_send_reports_command_not_sent(approved_save):
    run, sent, stop, persist = approved_save

    def persist_and_cancel(*args):
        receipt = persist(*args)
        stop.set()
        return receipt

    result = run(persist=persist_and_cancel)
    assert (result.outcome, result.sequence, result.error_code) == ("CANCELLED", 1, "COMMAND_NOT_SENT")
    assert sent == []


def test_corrupt_attempt_readback_and_changed_profile_cannot_send(approved_save, tmp_path):
    run, sent, _, _ = approved_save
    with pytest.raises(PermissionError, match="profile changed"):
        run(approved_profile_id="h3c.comware.v7.mobile_router.config-save-force.v1")
    assert not list(tmp_path.iterdir())
    assert run(persist=lambda *_: "b" * 64).error_code == "DISPATCH_INTENT_NOT_DURABLE"
    assert sent == []


def test_response_persistence_failure_keeps_intent_and_never_reissues(approved_save, tmp_path):
    run, sent, _, persist = approved_save

    def persist_only_intent(sequence, payload, receipt):
        if sequence != 1:
            raise OSError("synthetic response write failure")
        return persist(sequence, payload, receipt)

    result = run(persist=persist_only_intent)
    assert (result.outcome, result.sequence, result.error_code) == ("UNCONFIRMED", 1, "COMMAND_RESPONSE_RAW_UNAVAILABLE")
    assert result.receipt_sha256 == sha256((tmp_path / "1.receipt").read_bytes()).hexdigest()
    assert sent == ["save force"]


@pytest.mark.parametrize("kind, version", [
    ("fit_ap", "H3C Comware Version 7.1.070"),
    ("trackside_ap", "H3C Comware Version 9.1.070"),
    ("ac", "H3C Comware Version 5.1.070"),
    ("switch", "Version 7.1.070 Release 6607P20"),
])
def test_config_save_rejects_undeclared_role_or_platform(kind, version):
    with pytest.raises((PermissionError, ValueError)):
        capture.resolve_config_save_force_profile(kind, version)
