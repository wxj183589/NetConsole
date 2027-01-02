import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest

from netconsole.adapters.trackside_switch import H3CTracksideSwitchAdapter
from netconsole.core.v2_identity_contract import DeviceKey, LocalDeviceBinding, ObservationKey, StreamKey
from netconsole.models.device import Device
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.h3c_command_journal import IsolatedH3CJournal
from netconsole.services.v2_h3c_optical_replay import H3COpticalReplay, OpticalReplayPin, PARSER
from netconsole.services.v2_product_repository import ProductRepositoryReader

SAMPLE = ("GigabitEthernet1/0/1 transceiver diagnostic information:\r\n"
          "RX Power: -3.25 dBm\r\nTX Power: 0.01 dBm\r\n"
          "GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
          "RX Power: -6.50 dBm\r\n")
PORT = "GigabitEthernet1/0/1"


def uid(n):
    return str(UUID(int=n))


class SimulatedDevice:
    def send_command_timing(self, command, **_):
        return SAMPLE if command == "display transceiver diagnosis interface" else ""


@pytest.fixture
def captured(monkeypatch, tmp_path):
    if os.name != "posix":
        pytest.skip("isolated POSIX journal")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "unused"))
    shadow = Shadow(tmp_path / "v2-shadow", uid(1))
    shadow.create()
    stream = StreamKey(*(uid(i) for i in (1, 2, 3, 4)))
    binding = LocalDeviceBinding(uid(6), 12, DeviceKey(uid(1), uid(5)), uid(7), "switch")
    shadow.register_binding(binding)
    with TemporaryDirectory(prefix="nc-v2c-h3c-", dir="/tmp") as root:
        journal = IsolatedH3CJournal(Path(root))
        result = H3CTracksideSwitchAdapter(
            Device(device_uuid=binding.device.device_id, name="demo", device_vendor="H3C", device_type="SW")
        ).collect(SimulatedDevice(), response_sink=journal.bind("known-site", "known-session", binding.device.device_id))
        event = journal.read("known-site", "known-session", binding.device.device_id, 3)
        pin = OpticalReplayPin("known-site", "known-session", binding, stream,
                               result.optical_modules[0]["interface_name"], uid(10), sha256(event.text.encode()).hexdigest())
        yield journal, shadow, pin, result


def test_product_adapter_to_offline_dispatch_and_actual_shadow_reader(captured):
    journal, shadow, pin, legacy = captured
    service = H3COpticalReplay(journal, shadow, pin)
    errors = []
    report, stats = service.run(record_failure=lambda *e: errors.append(e))
    assert (report.dispatched, stats.parsed, stats.projected) == (1, 1, 1)
    report, stats = H3COpticalReplay(journal, shadow, pin).run(record_failure=lambda *e: errors.append(e))
    assert (stats.duplicates, stats.parsed, stats.projected) == (1, 0, 0)
    assert not errors
    k = ObservationKey(pin.stream, 3)
    facts = shadow.find_fact(k, FactKind.OPTICAL, pin.port_subject_id, PARSER)
    assert facts == dict(legacy.optical_modules[0], raw_sha256=pin.expected_sha256)
    assert facts["rx_power"] == "-3.25 dBm" and facts["tx_power"] == "0.01 dBm"
    assert shadow.rebuild_current() == 1
    reader = ProductRepositoryReader(shadow)
    assert reader.observation(k)["capture_format"] == "cli_response_text"
    assert reader.current_projection(pin.stream, "optical", pin.port_subject_id, PARSER)["fields"] == facts


def test_wrong_pin_rejected_missing_port_not_zero_or_offline(captured):
    journal, shadow, pin, _legacy = captured
    k = ObservationKey(pin.stream, 3)
    with pytest.raises(ValueError, match="digest"):
        H3COpticalReplay(journal, shadow, replace(pin, expected_sha256="a"*64)).run(record_failure=lambda *_: None)
    with pytest.raises(ValueError, match="Static"):
        H3COpticalReplay(journal, shadow, replace(pin, binding=replace(pin.binding, local_id=99))).run(
            record_failure=lambda *_: None)
    assert shadow.locate(k) is None
    errors = []
    _, stats = H3COpticalReplay(journal, shadow, replace(pin, interface_name="unknown-port")).run(
        record_failure=lambda _, why: errors.append(why))
    assert stats.projected == 0 and errors == ["PARSE_FAILED"]
    assert shadow.find_fact(k, FactKind.OPTICAL, pin.port_subject_id, PARSER) is None
    assert journal.read(pin.product_site, pin.product_session, pin.binding.device.device_id, 3).text is not None


@pytest.mark.parametrize("commit_first", [False, True])
def test_real_process_death_before_or_after_versioned_history_commit(captured, commit_first):
    import multiprocessing

    journal, shadow, pin, _ = captured

    def process():
        original_fact = Shadow.fact

        def abrupt(self, *args):
            if commit_first:
                original_fact(self, *args)
            os._exit(73)

        Shadow.fact = abrupt
        H3COpticalReplay(journal, shadow, pin).run(record_failure=lambda *_: None)

    child = multiprocessing.get_context("fork").Process(target=process)
    child.start()
    try:
        child.join(5)
        assert child.exitcode == 73
    finally:
        if child.is_alive():
            child.terminate()
            child.join(3)

    opened = H3COpticalReplay(IsolatedH3CJournal(journal.workspace), Shadow(shadow.root, shadow.site), pin)
    _, stats = opened.run(record_failure=lambda *_: None)
    assert (stats.projected, stats.duplicates) == ((0, 1) if commit_first else (1, 0))
    assert shadow.find_fact(ObservationKey(pin.stream, 3), FactKind.OPTICAL, pin.port_subject_id, PARSER)["rx_power"] == "-3.25 dBm"


def test_parser_retry_retains_one_safe_tasks_receipt_without_external_callback(captured, monkeypatch):
    from netconsole.services import v2_h3c_optical_replay as optical

    journal, shadow, pin, _ = captured
    service = H3COpticalReplay(journal, shadow, pin)
    raw = journal.read(pin.product_site, pin.product_session, pin.binding.device.device_id, 3)
    tasks = shadow.root / "v2-tasks.sqlite"

    def bad_parse(_):
        raise ValueError("private text must not persist")

    def bad_observer(*_):
        raise OSError("debug observer not available")

    with monkeypatch.context() as scoped:
        scoped.setattr(optical, "parse_transceiver_diagnosis", bad_parse)
        _, failed = service.run()
        assert failed.failures == 1 and failed.last_failure == "PARSE_FAILED"
        proof = service.failure_receipts()
        assert set(proof) == {"PARSE_FAILED"} and len(proof["PARSE_FAILED"]) == 64
        before = sha256(tasks.read_bytes()).hexdigest()
        _, repeated = H3COpticalReplay(journal, shadow, pin).run(record_failure=bad_observer)
        assert repeated.last_failure == "PARSE_FAILED"
        assert sha256(tasks.read_bytes()).hexdigest() == before
        assert journal.read(pin.product_site, pin.product_session, pin.binding.device.device_id, 3) == raw
        assert b"private text must not persist" not in tasks.read_bytes()

    _, success = H3COpticalReplay(journal, shadow, pin).run()
    assert success.projected == 1 and success.failures == 0
    assert service.failure_receipts() == proof
    assert service.run()[1].duplicates == 1
    with pytest.raises(ValueError, match="does not match the configured evidence"):
        H3COpticalReplay(journal, shadow, replace(pin, interface_name="different-interface")).run()


def test_tasks_failure_cannot_masquerade_as_durable_evidence(captured, monkeypatch):
    from netconsole.services import v2_h3c_optical_replay as optical

    journal, shadow, pin, _ = captured
    monkeypatch.setattr(optical, "parse_transceiver_diagnosis", lambda _: [])
    monkeypatch.setattr(Shadow, "record_parser_failure", lambda *_a, **_k: (_ for _ in ()).throw(OSError("full")))
    observer = []
    service = H3COpticalReplay(journal, shadow, pin)
    _, stats = service.run(record_failure=lambda *a: observer.append(a))
    assert stats.last_failure == "PARSE_FAILED+FAILURE_RECEIPT_FAILED"
    assert not observer and not service.failure_receipts()
    assert journal.read(pin.product_site, pin.product_session, pin.binding.device.device_id, 3).text


@pytest.mark.parametrize("commit_first", [False, True])
def test_parser_failure_receipt_recovers_across_process_death(captured, commit_first):
    import multiprocessing
    from netconsole.repositories import v2_shadow as repo
    from netconsole.services import v2_h3c_optical_replay as optical

    journal, shadow, pin, _ = captured

    def process():
        optical.parse_transceiver_diagnosis = lambda _: []
        original_receipt = Shadow.record_parser_failure
        original_insert = repo._insert

        def insert_then_die(db, tbl, cols, row):
            value = original_insert(db, tbl, cols, row)
            if tbl == "receipt" and row[-2].startswith("parser_failure.v1|") and not commit_first:
                os._exit(43)
            return value

        def write_then_die(self, *args, **kwargs):
            original_receipt(self, *args, **kwargs)
            os._exit(43)

        repo._insert = insert_then_die
        Shadow.record_parser_failure = write_then_die
        H3COpticalReplay(journal, shadow, pin).run()

    child = multiprocessing.get_context("fork").Process(target=process)
    child.start()
    try:
        child.join(5)
        assert child.exitcode == 43
    finally:
        if child.is_alive():
            child.terminate()
            child.join(3)

    reopened = H3COpticalReplay(IsolatedH3CJournal(journal.workspace), Shadow(shadow.root, shadow.site), pin)
    assert set(reopened.failure_receipts()) == ({"PARSE_FAILED"} if commit_first else set())
    assert reopened.run()[1].projected == 1
    assert set(reopened.failure_receipts()) == ({"PARSE_FAILED"} if commit_first else set())
