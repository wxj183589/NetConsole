"""Real FIT-AP collection round/command/parser against an isolated fixture port."""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import UUID

import pytest

from netconsole.core.atomic_file import atomic_write_bytes
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.settings import TRACKSIDE_AP_CONCURRENCY_OPTIONS
from netconsole.core.v2_collection_engine import DurableReceipt
from netconsole.core.v2_identity_contract import CaptureFormat, DeviceKey, RawObject, TargetRole
from netconsole.models.device import Device
from netconsole.services.ac.fit_ap_direct_v2 import FitApDirectCapture, FitApFixtureTarget
import netconsole.services.h3c_ac_collect_service as product
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

SITE = str(UUID(int=80))
CONTROLLER = DeviceKey(SITE, str(UUID(int=81)))
AP1 = DeviceKey(SITE, str(UUID(int=82)))
AP2 = DeviceKey(SITE, str(UUID(int=83)))
LLDP = (
    "\r\nSystem Name          Local Interface Chassis ID      Port ID\r\n"
    "TEST-SW            GE1/0/2         903f-8645-6e00  GigabitEthernet2/0/19\r\n"
)
OPTICS = (
    "\r\nGigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
    "Current diagnostic parameters:\r\n"
    "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
    "43       3.31       6.10     -7.55         -6.09\r\n"
    "<轨旁测试AP>\r\n"
)


@pytest.fixture
def isolated(monkeypatch):
    if os.name != "posix":
        pytest.skip("POSIX TEST capture guard")
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c09-fit-ap"
    task.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="c09-fixture-", dir="/tmp") as work, TemporaryDirectory(dir=task) as scope:
        root = Path(scope)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        yield Path(work), root / "v2-capture"


@pytest.fixture
def prohibit_side_effects(monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("guarded direct FIT-AP tried a legacy connection, lookup or persistence")

    for name in ("PathResolver", "SettingsStore", "TerminalProfileStore", "AcRepository",
                 "DeviceFactRepository", "RawCaptureStore", "_enable_fit_ap_console", "_write_raw_files",
                 "match_neighbor_device", "match_ap_from_device_lldp", "find_neighbor_optical_module"):
        monkeypatch.setattr(product, name, unexpected)
    monkeypatch.setattr(product.netmiko_connection, "ConnectHandler", unexpected)


def controller():
    return Device(name="fixture AC", device_uuid=CONTROLLER.device_id, primary_address="192.0.2.1")


def target():
    # Shared display name/address is deliberate: it cannot merge separately adopted AP identities.
    return tuple(FitApFixtureTarget(device, "192.0.2.18", "fixture AP") for device in (AP1, AP2))


def make_persist(root, events, lock, *, refuse=None):
    def persist(scope, item):
        if refuse is not None:
            result = refuse(scope, item)
            if result is not None:
                return result
        sink = FileReceiptSink(root, item.key.stream)
        sidecar = sink.stream_root / f"{item.key.sequence}.scope"
        atomic_write_bytes(sidecar, json.dumps(asdict(scope), sort_keys=True).encode("ascii"))
        fd = os.open(sink.stream_root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        receipt = sink.commit(item)
        with lock:
            events.append((scope, item, sidecar))
        return receipt
    return persist


@pytest.mark.parametrize("requested", TRACKSIDE_AP_CONCURRENCY_OPTIONS)
def test_actual_product_round_commits_each_reply_before_normalize_next_or_parse(
    isolated, prohibit_side_effects, monkeypatch, requested
):
    work, root = isolated
    stored = []
    lock = Lock()
    returned = {"fit_ap_lldp": LLDP, "fit_ap_optical": OPTICS}
    calls = []

    def read(scope):
        with lock:
            if scope.selector == "fit_ap_optical":
                lldp = next(item for prior, item, _ in stored
                            if prior.target.device == scope.target.device and prior.selector == "fit_ap_lldp")
                assert FileReceiptSink(root, lldp.key.stream).replay(lldp.key).received.capture.payload == LLDP.encode()
            calls.append((scope.target.device, scope.selector, scope.command))
        return returned[scope.selector]

    normalize = product.netmiko_connection.normalize_command_output
    def checked_normalize(text, encoding):
        with lock:
            assert any(item.capture.payload == text.encode() for _, item, _ in stored)
        return normalize(text, encoding)
    monkeypatch.setattr(product.netmiko_connection, "normalize_command_output", checked_normalize)
    original_parser = product.parse_fit_ap_optical
    parsed = []
    def checked_parse(*responses):
        with lock:
            assert sum(scope.selector == "fit_ap_optical" for scope, _, _ in stored) >= len(parsed) + 1
            parsed.append(responses)
        return original_parser(*responses)
    monkeypatch.setattr(product, "parse_fit_ap_optical", checked_parse)

    capability = FitApDirectCapture(work, "lab", CONTROLLER, target(), read, make_persist(root, stored, lock))
    result = product.collect_h3c_fit_ap_optical(
        controller(), "lab", persist=False, requested_concurrency=requested,
        v2_direct_capture=capability,
    )
    assert result.success and result.effective_concurrency == 2
    assert result.requested_concurrency == requested and result.optical_rows_updated == 0
    assert len(result.optical_rows) == len(parsed) == 2
    assert all(row["rx_power"] == "-7.55" and row["v2_responses_persisted"] == 2 for row in result.optical_rows)
    by_ap = {}
    for ap in (AP1, AP2):
        assert [(kind, command) for device, kind, command in calls if device == ap] == list(zip(
            ["fit_ap_lldp", "fit_ap_optical"], product.FIT_AP_OPTICAL_COMMANDS[1:], strict=True,
        ))
        items = [(scope, item, sidecar) for scope, item, sidecar in stored if scope.target.device == ap]
        assert len(items) == 2
        by_ap[ap] = items[0][1].key.stream.source_id
        for sequence, (scope, item, sidecar) in enumerate(items, start=1):
            assert scope.controller == CONTROLLER and scope.product_run_id == result.collect_run_uuid
            assert item.key.stream.site_id == SITE and item.key.sequence == sequence
            assert item.capture.format is CaptureFormat.CLI_RESPONSE_TEXT and item.capture.role is TargetRole.UNKNOWN
            assert FileReceiptSink(root, item.key.stream).replay(item.key).received == item
            assert item.capture.payload == returned[scope.selector].encode("utf-8")
            assert json.loads(sidecar.read_bytes()) == asdict(scope)
    assert by_ap[AP1] != by_ap[AP2]
    assert not list(work.iterdir())  # no compatibility logs, settings or business DB


@pytest.mark.parametrize("fail", ["write", "wrong_receipt", "receive", "cli_rejected", "parse"])
def test_capture_failure_boundaries_never_falsely_parse_or_remove_confirmed_bytes(
    isolated, prohibit_side_effects, monkeypatch, fail
):
    work, root = isolated
    saved, called, parse_attempts = [], [], []
    cap_lock = Lock()

    def fixture(scope):
        called.append(scope.selector)
        if fail == "receive" and scope.selector == "fit_ap_optical":
            raise TimeoutError("mock second command")
        if fail == "cli_rejected":
            return "% Unrecognized command\r\n"
        return OPTICS if scope.selector == "fit_ap_optical" else LLDP

    def refuse(_scope, item):
        if fail == "write":
            raise OSError("mock filesystem failure")
        if fail == "wrong_receipt":
            return DurableReceipt(item.key, RawObject.from_bytes(SITE, b"not the reply"))
        return None

    def checked_parse(*_):
        parse_attempts.append(len(saved))
        raise RuntimeError("injected parser failure")

    monkeypatch.setattr(product, "parse_fit_ap_optical", checked_parse)
    cap = FitApDirectCapture(work, "lab", CONTROLLER, target()[:1], fixture,
                             make_persist(root, saved, cap_lock, refuse=refuse))
    result = product.collect_h3c_fit_ap_optical(controller(), "lab", persist=False, v2_direct_capture=cap)
    row = result.optical_rows[0]
    assert result.status == "failed" and result.failed_aps == 1
    assert row["v2_responses_persisted"] == len(saved)
    if fail in ("write", "wrong_receipt"):
        assert called == ["fit_ap_lldp"] and not parse_attempts and len(saved) == 0
        assert "FIT_AP_V2_DURABILITY_UNCONFIRMED" in row["error_message"]
    elif fail == "cli_rejected":
        assert called == ["fit_ap_lldp"] and not parse_attempts and len(saved) == 1
        assert "FIT_AP_V2_COMMAND_REJECTED" in row["error_message"]
    elif fail == "receive":
        assert called == ["fit_ap_lldp", "fit_ap_optical"] and not parse_attempts and len(saved) == 1
        assert "FIT_AP_V2_RECEIVE_FAILED" in row["error_message"]
    else:
        assert called == ["fit_ap_lldp", "fit_ap_optical"] and parse_attempts == [2]
        assert row["error_message"] == "FIT_AP_V2_PARSE_FAILED"
    for _, item, _ in saved:
        assert FileReceiptSink(root, item.key.stream).replay(item.key).received == item


def test_production_wrong_site_and_implicit_business_write_rejected(isolated, prohibit_side_effects, monkeypatch):
    work, _ = isolated
    def no_capture(*_args):
        pytest.fail("guarded failure opened fixture or durable sink")
    cap = FitApDirectCapture(work, "lab", CONTROLLER, target(), no_capture, no_capture)
    with pytest.raises(ValueError, match="no business persistence"):
        product.collect_h3c_fit_ap_optical(controller(), "lab", v2_direct_capture=cap)
    with pytest.raises(PermissionError, match="site"):
        product.collect_h3c_fit_ap_optical(controller(), "wrong", persist=False, v2_direct_capture=cap)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(PermissionError, match="production"):
        product.collect_h3c_fit_ap_optical(controller(), "lab", persist=False, v2_direct_capture=cap)
    with pytest.raises(ValueError, match="documentation network"):
        FitApFixtureTarget(AP1, "10.20.30.40", "not a fixture")
