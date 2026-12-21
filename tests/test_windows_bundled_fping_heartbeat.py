"""Opt-in native Windows Heartbeat proof, limited to the bundled loopback child."""
from __future__ import annotations

import ctypes
from contextlib import ExitStack, closing
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from threading import Event
from types import SimpleNamespace
from uuid import UUID

import pytest

from netconsole.application.rail_transit import v2_heartbeat_timed_replay as timed_replay
from netconsole.application.rail_transit.v2_heartbeat_timed_replay import _eligible, qualify_closed_windows_test_heartbeat
from netconsole.core.database import Database
from netconsole.core.v2_collection_engine import Capture, Received
from netconsole.core.v2_heartbeat_shard_contract import heartbeat_shard_source
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.services.ground_unattended import heartbeat_v2
from netconsole.storage import v2_windows_capture_probe as probe
from netconsole.storage.v2_heartbeat_timing_witness import HeartbeatTimingWitness, TIMED_HEARTBEAT_SELECTOR, verified_inputs
from netconsole.storage.v2_windows_heartbeat_test_storage import (
    _HeartbeatReceiptSegment,
    heartbeat_windows_test_scope,
    open_private_windows_test_heartbeat,
)

pytestmark = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("NETCONSOLE_TEST_WINDOWS_HEARTBEAT_BUNDLED_FPING") != "1",
    reason="requires explicit Windows NTFS loopback TEST opt-in",
)

_ROSTER = (("127.0.0.1", "synthetic-mr", "PRIMARY"),)
_SITE = "win-fping-test"
_STAMP = "2026-01-01T12:00:00.000+00:00"


def _set_owner_private_acl(path: Path) -> None:
    # As in the ROG-A3 draft, alter the new disposable run directory only.
    native = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    owner = probe._PrivateCaptureAcl()._owner
    convert = native.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    convert.restype = wintypes.BOOL
    apply_acl = native.SetFileSecurityW
    apply_acl.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    apply_acl.restype = wintypes.BOOL
    free = kernel.LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    descriptor = ctypes.c_void_p()
    if not convert(f"D:P(A;OICI;FA;;;{owner})", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not apply_acl(str(path), 4 | 0x80000000, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        free(descriptor)


@pytest.fixture
def private_generation(tmp_path, monkeypatch):
    run = tmp_path / "test-data" / "NetConsole" / "_runs" / "heartbeat-fping" / "native"
    run.mkdir(parents=True)
    _set_owner_private_acl(run)
    active, root = run / "active", run / "v2-capture"
    active.mkdir()
    monkeypatch.setattr(probe, "repository_workspace_root", lambda: tmp_path)
    for name, value in {
        "NETCONSOLE_DATA_ROOT": str(active), "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_STORAGE_MODE": "isolated_test", "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(name, value)
    site = str(UUID(int=71))
    stream = StreamKey(site, heartbeat_shard_source(site, _ROSTER, timed=True), str(UUID(int=72)), str(UUID(int=73)))
    directory = root / heartbeat_windows_test_scope(stream)
    directory.mkdir(parents=True)
    raw = directory / "1.raw"
    raw.touch()
    with closing(Database(directory / "receipts.sqlite3").connect()) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    return root, stream, raw


def test_bundled_loopback_child_has_three_responses_and_durable_replay(private_generation, monkeypatch):
    root, stream, raw = private_generation
    launched = []
    bundled = Path(__file__).resolve().parents[1] / "resources" / "tools" / "windows-x64" / "fping" / "fping.exe"

    def observed_launch(argv, **kwargs):
        assert argv == [str(bundled), "-J", "-D", "-b", "64", "-c", "3", "-p", "150", "-t", "1000", "127.0.0.1"]
        assert kwargs["cwd"] == bundled.parent
        assert kwargs["env"] == {"SystemRoot": os.environ["SystemRoot"], "NETCONSOLE_FPING_HEARTBEAT": "1"}
        child = subprocess.Popen(argv, **kwargs)
        launched.append(child)
        return child

    # Observe the exact invocation but still call the real Windows executable.
    monkeypatch.setattr(heartbeat_v2, "subprocess", SimpleNamespace(
        Popen=observed_launch, DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE,
        STDOUT=subprocess.STDOUT, CREATE_NO_WINDOW=subprocess.CREATE_NO_WINDOW,
    ))
    observed = []
    count = heartbeat_v2.capture_windows_test_heartbeat_loopback(
        root, stream, site_alias=_SITE, roster=_ROSTER, stop_event=Event(), process_observer=observed.append,
    )
    assert launched == observed
    assert len(launched) == 1 and launched[0].poll() == 0
    replay_roster = {ip: (mr, role) for ip, mr, role in _ROSTER}
    expected_observations = []
    with open_private_windows_test_heartbeat(root, stream, site_alias=_SITE, roster=_ROSTER) as reader:
        sealed = reader.read_sealed()
        assert len(sealed) == count
        observed_sequences = []
        for sequence, (item, durable, witness) in enumerate(sealed, 1):
            payload = item.capture.payload
            assert item.key.stream == stream and item.key.sequence == sequence
            assert item.selector == TIMED_HEARTBEAT_SELECTOR and item.attempt == 1
            assert item.capture.format is CaptureFormat.PROCESS_OUTPUT_BYTES
            assert item.capture.role is TargetRole.UNKNOWN and item.host_received_ns > 0
            assert durable.replayed
            assert durable.raw.byte_length == len(payload)
            assert durable.raw.sha256 == sha256(payload).hexdigest()
            stamp, timeout = verified_inputs(HeartbeatTimingWitness(witness, sha256(witness).hexdigest()), item)
            assert timeout == 1000 and reader.confirm_timed(item, stamp, timeout).replayed
            projection = _eligible(item, stamp, timeout, replay_roster)
            expected_observations.append((item.key, durable.raw, stamp, timeout, projection))
            # Stderr or summaries are still part of Raw; only actual replies
            # count toward proof that all three fixed loopback probes ran.
            try:
                value = json.loads(payload)
            except (UnicodeError, json.JSONDecodeError):
                assert projection is None
                continue
            response = value.get("resp") if isinstance(value, dict) else None
            if response is not None:
                assert response["host"] == "127.0.0.1"
                assert type(response["seq"]) is int
                assert projection is not None
                assert (projection.target, projection.mr_id, projection.address_role) == _ROSTER[0]
                assert projection.fping_sequence == response["seq"] and projection.result == "REPLY"
                assert projection.rtt_ms == response["rtt"] and projection.size == response["size"]
                # Qualification is roster-scoped; Raw is untouched if no identity is authorized.
                assert _eligible(item, stamp, timeout, {}) is None
                observed_sequences.append(response["seq"])
                timing = response["probe_timing"]
                for key in ("planned_ns", "send_started_ns", "send_returned_ns", "deadline_ns", "event_ns"):
                    assert type(timing[key]) is int and timing[key] > 0
                assert timing["deadline_ns"] - timing["send_started_ns"] == 1_000_000_000
            else:
                assert projection is None
        assert sorted(observed_sequences) == [0, 1, 2]
    before_raw = raw.read_bytes()
    index = raw.with_name("receipts.sqlite3")
    before_index = index.read_bytes()
    assert before_raw == b"".join(item.capture.payload for item, _, _ in sealed)
    local_batch = qualify_closed_windows_test_heartbeat(root, stream, site_alias=_SITE, roster=_ROSTER)
    assert local_batch.stream == stream
    assert [
        (obs.key, obs.raw, obs.host_output_read_time, obs.launch_timeout_ms, obs.probe)
        for obs in local_batch.observations
    ] == expected_observations
    local_replies = [obs.probe for obs in local_batch.observations if obs.probe is not None]
    assert sorted(probe.fping_sequence for probe in local_replies) == [0, 1, 2]
    assert all((probe.target, probe.mr_id, probe.address_role) == _ROSTER[0] for probe in local_replies)
    assert all(probe.result == "REPLY" for probe in local_replies)
    assert raw.read_bytes() == before_raw and index.read_bytes() == before_index
    assert {entry.name for entry in raw.parent.iterdir()} == {"1.raw", "receipts.sqlite3"}
    with pytest.raises(ValueError, match="new generation"):
        heartbeat_v2.capture_windows_test_heartbeat_loopback(root, stream, site_alias=_SITE, roster=_ROSTER)
    assert len(launched) == 1
    with open_private_windows_test_heartbeat(root, stream, site_alias=_SITE, roster=_ROSTER) as reopened:
        assert reopened.read_sealed() == sealed


def test_interrupted_loopback_does_not_seal_confirmed_prefix(private_generation, monkeypatch):
    root, stream, raw = private_generation
    prefix = b"synthetic prefix for the interruption regression\n"

    def injected_interruption(persist, **_options):
        persist(prefix, _STAMP, 1000)
        raise heartbeat_v2.HeartbeatRawDrainIncomplete()

    monkeypatch.setattr(heartbeat_v2, "run_windows_test_heartbeat_loopback", injected_interruption)
    with pytest.raises(heartbeat_v2.HeartbeatRawDrainIncomplete):
        heartbeat_v2.capture_windows_test_heartbeat_loopback(root, stream, site_alias=_SITE, roster=_ROSTER)
    assert raw.read_bytes() == prefix
    with open_private_windows_test_heartbeat(root, stream, site_alias=_SITE, roster=_ROSTER) as reader:
        with pytest.raises(ValueError, match="seal required"):
            reader.read_sealed()


def test_owner_stop_keeps_native_confirmed_prefix_unsealed_and_child_exited(private_generation, monkeypatch):
    root, stream, raw = private_generation
    stop = Event()
    observed = []
    confirmed = []
    original = _HeartbeatReceiptSegment.confirm_timed

    def abort_after_real_durable_write(self, item, stamp, timeout):
        receipt = original(self, item, stamp, timeout)
        confirmed.append(item.capture.payload)
        stop.set()
        return receipt

    monkeypatch.setattr(_HeartbeatReceiptSegment, "confirm_timed", abort_after_real_durable_write)
    with pytest.raises(heartbeat_v2.HeartbeatLoopbackCancelled):
        heartbeat_v2.capture_windows_test_heartbeat_loopback(
            root, stream, site_alias=_SITE, roster=_ROSTER, stop_event=stop, process_observer=observed.append,
        )
    assert len(observed) == 1 and observed[0].poll() is not None
    assert len(confirmed) == 1 and raw.read_bytes() == confirmed[0]
    with open_private_windows_test_heartbeat(root, stream, site_alias=_SITE, roster=_ROSTER) as reader:
        with pytest.raises(ValueError, match="seal required"):
            reader.read_sealed()


def _seal_synthetic_private_generation(root, stream) -> bytes:
    payload = b"closed read-only fixture\n"
    item = Received(
        ObservationKey(stream, 1), TIMED_HEARTBEAT_SELECTOR, 1,
        Capture(payload, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN), 1,
    )
    with open_private_windows_test_heartbeat(root, stream, site_alias=_SITE, roster=_ROSTER) as writer:
        writer.confirm_timed(item, _STAMP, 1000)
        writer.seal(1)
    return payload


def test_closed_heartbeat_view_never_changes_files(private_generation):
    root, stream, raw = private_generation
    expected = _seal_synthetic_private_generation(root, stream)
    scope = heartbeat_windows_test_scope(stream)
    index = raw.with_name("receipts.sqlite3")
    inventory = {entry.name for entry in raw.parent.iterdir()}
    assert inventory == {"1.raw", "receipts.sqlite3"}
    before = {leaf.name: leaf.read_bytes() for leaf in (raw, index)}
    with probe.open_private_windows_test_closed_heartbeat_view(root, scope) as (payload, db):
        assert payload == expected
        assert db.execute("SELECT sealed_count FROM heartbeat_segment WHERE id=1").fetchone() == (1,)
        assert db.execute("SELECT SUM(size) FROM heartbeat_receipt").fetchone() == (len(payload),)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized|readonly"):
            db.execute("UPDATE heartbeat_segment SET sealed_count=NULL")
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            db.execute("ATTACH DATABASE ? AS unexpected", (str(raw.with_name("unexpected.db")),))
    assert {entry.name for entry in raw.parent.iterdir()} == inventory
    assert {leaf.name: leaf.read_bytes() for leaf in (raw, index)} == before


@pytest.mark.parametrize("name", ["receipts.sqlite3-wal", "receipts.sqlite3-shm", "receipts.sqlite3-journal", "unknown.bin"])
def test_closed_heartbeat_view_rejects_unverified_inventory(private_generation, name):
    root, stream, raw = private_generation
    _seal_synthetic_private_generation(root, stream)
    unknown = raw.with_name(name)
    unknown.write_bytes(b"unverified TEST sidecar")
    with pytest.raises(ValueError, match="without sidecars"):
        with probe.open_private_windows_test_closed_heartbeat_view(root, heartbeat_windows_test_scope(stream)):
            pytest.fail("must not offer bytes from an unresolved generation")
    assert unknown.read_bytes() == b"unverified TEST sidecar"


def test_closed_heartbeat_view_excludes_raw_and_index_writers(private_generation):
    root, stream, raw = private_generation
    _seal_synthetic_private_generation(root, stream)
    scope = heartbeat_windows_test_scope(stream)
    with probe.open_private_windows_test_raw(root, scope):
        with pytest.raises(OSError) as raw_busy:
            with probe.open_private_windows_test_closed_heartbeat_view(root, scope):
                pytest.fail("cannot read an active Raw generation")
        assert raw_busy.value.winerror == 32
    with ExitStack() as held:
        probe._Win32().open_checked(
            raw.with_name("receipts.sqlite3"), held, directory=False, read_control=True, raw_writer=True,
        )
        with pytest.raises(OSError) as index_busy:
            with probe.open_private_windows_test_closed_heartbeat_view(root, scope):
                pytest.fail("cannot read an independently open writable index")
        assert index_busy.value.winerror == 32


@pytest.mark.parametrize("mismatch", ["tail", "alias"])
def test_closed_heartbeat_qualification_rejects_entire_invalid_batch(private_generation, mismatch):
    root, stream, raw = private_generation
    payload = _seal_synthetic_private_generation(root, stream)
    alias, error = _SITE, "Raw tail"
    if mismatch == "tail":
        raw.write_bytes(payload + b"unconfirmed synthetic tail")
    else:
        alias, error = "wrong-synthetic-site", "belongs to another shard"
    before = raw.read_bytes()
    index = raw.with_name("receipts.sqlite3")
    before_index = index.read_bytes()
    with pytest.raises(ValueError, match=error):
        qualify_closed_windows_test_heartbeat(root, stream, site_alias=alias, roster=_ROSTER)
    assert raw.read_bytes() == before
    assert index.read_bytes() == before_index
    assert {entry.name for entry in raw.parent.iterdir()} == {"1.raw", "receipts.sqlite3"}


def test_closed_heartbeat_qualification_validates_last_witness_before_parsing(private_generation, monkeypatch):
    root, stream, raw = private_generation
    with open_private_windows_test_heartbeat(root, stream, site_alias=_SITE, roster=_ROSTER) as writer:
        for n in (1, 2):
            captured = Received(
                ObservationKey(stream, n), TIMED_HEARTBEAT_SELECTOR, 1,
                Capture(f"synthetic {n}\n".encode(), CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN), n,
            )
            writer.confirm_timed(captured, _STAMP, 1000)
        writer.seal(2)
    index = raw.with_name("receipts.sqlite3")
    with closing(Database(index).connect()) as db:
        db.execute("UPDATE heartbeat_receipt SET witness=? WHERE sequence=2", (b"{}",))
        db.commit()
    before = {leaf.name: leaf.read_bytes() for leaf in (raw, index)}

    def no_prefix_parse(*args):
        pytest.fail("an otherwise valid prefix must not escape batch verification")

    monkeypatch.setattr(timed_replay, "_eligible", no_prefix_parse)
    with pytest.raises(ValueError, match="receipt clock"):
        qualify_closed_windows_test_heartbeat(root, stream, site_alias=_SITE, roster=_ROSTER)
    assert {leaf.name: leaf.read_bytes() for leaf in (raw, index)} == before
    assert {entry.name for entry in raw.parent.iterdir()} == {"1.raw", "receipts.sqlite3"}


def test_local_heartbeat_readback_through_session_protected_ground_history(private_generation, tmp_path):
    from fastapi.testclient import TestClient

    from netconsole.application.rail_transit.v2_windows_local_heartbeat_history import (
        LocalTestHeartbeatRegistration, WindowsLocalHeartbeatOwner,
    )
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode

    root, stream, raw = private_generation
    # Normal isolated TEST product fixture boots the demo alias. This evidence
    # stays a local readback; it is not a detached transfer or powered device.
    with open_private_windows_test_heartbeat(root, stream, site_alias="demo", roster=_ROSTER) as writer:
        for n, payload in enumerate((
            b'{"resp":{"host":"127.0.0.1","seq":1,"rtt":0.25,"size":64}}\n',
            b"diagnostic only\n",
        ), start=1):
            writer.confirm_timed(Received(
                ObservationKey(stream, n), TIMED_HEARTBEAT_SELECTOR, 1,
                Capture(payload, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN), n,
            ), _STAMP, 1000)
        writer.seal(2)
    before = {leaf.name: leaf.read_bytes() for leaf in raw.parent.iterdir()}
    owner = WindowsLocalHeartbeatOwner(LocalTestHeartbeatRegistration(root, "demo", stream.site_id, "demo", stream, _ROSTER))
    active = root.parent / "active"
    token = "X" * 48
    app = create_app(RuntimeMode.TEST, paths=PathResolver(tmp_path / "app", active),
                     desktop_session_token=token, local_test_heartbeat_owner=owner)
    query = {"projection": "windows_local_test_heartbeat", "expected_site_id": stream.site_id,
             "run_id": stream.session_id, "expected_generation_id": stream.generation_id, "page_size": 1}
    with TestClient(app) as client:
        path = "/api/rail-transit/ground-unattended/history"
        modes = client.get(path.rsplit("/", 1)[0] + "/execution-modes", headers={"x-netconsole-session": token})
        assert modes.status_code == 200 and modes.headers["Cache-Control"] == "no-store"
        assert modes.json()["windows_local_heartbeat_history"] == {
            "site_alias": "demo", "site_uuid": stream.site_id, "run_id": stream.session_id,
            "generation_id": stream.generation_id,
        }
        assert modes.json().get("v2_heartbeat_history_available") is not True
        assert client.get(path, params=query).status_code == 401
        first = client.get(path, params=query, headers={"x-netconsole-session": token})
        assert first.status_code == 200, first.text
        payload = first.json()
        assert payload["total"] == 2 and payload["has_more"]
        assert payload["items"][0]["details"]["source_mode"] == "windows_local_test_heartbeat"
        assert payload["items"][0]["details"]["rtt_ms"] == 0.25
        second = client.get(path, params=query | {"page": 2}, headers={"x-netconsole-session": token})
        assert second.status_code == 200
        assert second.json()["items"][0]["status"] == "RAW_ONLY"
        assert {leaf.name: leaf.read_bytes() for leaf in raw.parent.iterdir()} == before
    assert not (root.parent / "v2-shadow").exists()
