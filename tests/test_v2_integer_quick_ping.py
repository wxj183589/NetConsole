"""ROG C9 integer Quick Ping: real bundled Windows loopback only."""

from contextlib import closing
import os

import pytest

from netconsole.application.rail_transit.v2_integer_quick_ping import IntegerQuickPingOwner
from netconsole.core.shutdown_manager import shutdown_manager
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_integer_quick_ping import (
    IntegerQuickPingRequest, resolve_integer_quick_ping_target,
)
from netconsole.storage.v2_integer_quick_ping import IntegerQuickPingRawStore


pytestmark = pytest.mark.skipif(os.name != "nt", reason="ROG C9 requires Windows bundled fping")


@pytest.fixture
def admitted(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    site = foundation.initialize_integer_site(tmp_path, 9001)
    device_id = site.register_device("ROG C9 loopback", kind="switch")
    address_id = site.register_management_address(device_id, "PRIMARY", "127.0.0.1")
    source_id = site.register_source("rog-c9-fping")
    generation_id = site.enroll_source_generation(source_id)
    site.bind_source_device(SourceDeviceKey(source_id, generation_id, 1), device_id)
    with closing(site._open("tasks", writable=True)) as tasks, tasks:
        tasks.execute("BEGIN IMMEDIATE")
        task_id = tasks.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid
        session_id = tasks.execute(
            "INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,?)",
            (task_id, source_id, generation_id),
        ).lastrowid
    request = IntegerQuickPingRequest(
        site.site_id, task_id, session_id, source_id, generation_id,
        device_id, address_id, "PRIMARY",
    )
    return site, request


def test_admission_resolves_persisted_integer_relations_without_caller_endpoint(admitted):
    site, request = admitted
    target = resolve_integer_quick_ping_target(site, request)
    assert target.address == "127.0.0.1"
    assert all(type(value) is int for value in (
        target.site_id, target.task_id, target.session_id, target.source_id,
        target.generation_id, target.device_id, target.address_id,
    ))
    assert not hasattr(request, "address")


def test_invalid_relation_rejects_before_runner_or_raw_store(admitted, monkeypatch):
    site, request = admitted
    called = False

    def unexpected(*_args, **_kwargs):
        nonlocal called
        called = True
        pytest.fail("runner must not be reached before integer authorization")

    monkeypatch.setattr(
        "netconsole.application.rail_transit.v2_integer_quick_ping.run_fping_v5_json",
        unexpected,
    )
    invalid = IntegerQuickPingRequest(
        request.site_id, request.task_id, request.session_id, request.source_id,
        request.generation_id, request.device_id, request.address_id, "BACKUP",
    )
    with pytest.raises(PermissionError, match="authorized TEST loopback"):
        IntegerQuickPingOwner(site, invalid).capture()
    assert not called
    assert not (site.directory / "raw" / "quick_ping").exists()


def test_bounded_real_loopback_preserves_exact_raw_receipts_and_cold_reopens(admitted):
    site, request = admitted
    shutdown_manager.reset_for_tests()
    result = IntegerQuickPingOwner(site, request).capture()
    assert len(result.samples) == 3
    assert result.target.address == "127.0.0.1"
    assert result.replay.raw
    assert result.replay.raw == b"".join(
        result.replay.raw[receipt.offset:receipt.offset + receipt.size]
        for receipt in result.replay.receipts
    )
    reopened = IntegerQuickPingRawStore.read_sealed(site, result.target)
    assert reopened == result.replay
    assert shutdown_manager.snapshot().process_count == 0
