"""Synthetic TEST coverage for the independent integer trackside switch owner."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import ctypes
from dataclasses import replace
import os
from ctypes import wintypes
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from hashlib import sha256
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_integer_trackside_switch as runtime
from netconsole.application.rail_transit.v2_integer_trackside_switch import (
    IntegerTracksideSwitchOwner,
    IntegerTracksideSwitchRequest,
)
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_identity_contract import ObservationKey
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_integer_switch_lldp_test import (
    read_switch_lldp_current,
    read_switch_lldp_result,
)
from netconsole.storage import v2_windows_capture_probe as windows_probe
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

_LIST = (
    "<TEST-SW>display lldp neighbor-information list\r\n"
    "Local Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
    "GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n"
    "<TEST-SW>\r\n"
)
_EMPTY = (
    "<TEST-SW>display lldp neighbor-information list\r\n"
    "Local Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
    "<TEST-SW>\r\n"
)


def _set_owner_private_acl(path: Path) -> None:
    native = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    owner = windows_probe._PrivateCaptureAcl()._owner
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
def managed_switch(monkeypatch):
    runs = repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
    with TemporaryDirectory(dir=runs) as task, TemporaryDirectory(dir=task) as work:
        root = Path(work)
        if os.name == "nt":
            _set_owner_private_acl(root)
        monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
        if os.name == "nt":
            monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
            monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
            (root / "active").mkdir()
        monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        site = foundation.initialize_integer_site(root, 7001)
        device_id = site.register_device("TEST trackside switch", kind="switch")
        address_id = site.register_management_address(device_id, "PRIMARY", "192.0.2.11")
        source_id = site.register_source("TEST trackside switch source")
        generation_id = site.enroll_source_generation(source_id)
        site.bind_source_device(SourceDeviceKey(source_id, generation_id, 41), device_id)
        request = IntegerTracksideSwitchRequest(
            site.site_id,
            source_id,
            generation_id,
            41,
            device_id,
            address_id,
        )
        yield site, request, root / "v2-capture"


def test_managed_ids_are_resolved_and_raw_is_committed_before_normalization(
    managed_switch, monkeypatch
):
    site, request, capture_root = managed_switch
    events = []
    if os.name == "nt":
        from netconsole.storage.v2_windows_integer_trackside_switch_raw import (
            WindowsIntegerTracksideSwitchRaw,
        )

        sink_type = WindowsIntegerTracksideSwitchRaw
    else:
        sink_type = FileReceiptSink
    real_commit = sink_type.commit
    real_parse = runtime.parse_lldp_neighbors

    def transport(address, command):
        events.append(("transport", address, command))
        return _LIST

    def commit(sink, item):
        events.append(("raw", item.key.sequence))
        return real_commit(sink, item)

    def parse(output):
        assert events[0][0] == "transport"
        assert events[1] == ("raw", 1)
        events.append(("parse",))
        return real_parse(output)

    monkeypatch.setattr(sink_type, "commit", commit)
    monkeypatch.setattr(runtime, "parse_lldp_neighbors", parse)
    run = IntegerTracksideSwitchOwner(site, request, capture_root, transport).collect()

    assert run.status == "SUCCESS"
    assert run.current_published and run.raw_persisted == 1
    assert events[0][1:] == ("192.0.2.11", runtime._LLDP_COMMAND)
    assert events[-1] == ("parse",)
    assert run.neighbors and run.neighbors[0]["neighbor_ip"] == "192.0.2.20"
    replay = runtime._raw_sink(capture_root, run.stream).replay(ObservationKey(run.stream, 1))
    assert replay.received.capture.payload == _LIST.encode()


def test_windows_native_raw_survives_cold_reload(managed_switch):
    if os.name != "nt":
        pytest.skip("Windows native Raw adapter")
    site, request, capture_root = managed_switch
    run = IntegerTracksideSwitchOwner(
        site, request, capture_root, lambda _address, _command: _LIST
    ).collect()

    cold = runtime._raw_sink(capture_root, run.stream)
    replay = cold.replay(ObservationKey(run.stream, 1))
    assert replay.received.capture.payload == _LIST.encode()
    assert (cold.stream_root / "1.raw").read_bytes() == _LIST.encode()
    assert (cold.stream_root / "1.json").is_file()
    assert (cold.stream_root / "source.json").is_file()


def test_zero_neighbors_is_a_successful_empty_current_value(managed_switch):
    site, request, capture_root = managed_switch
    run = IntegerTracksideSwitchOwner(
        site, request, capture_root, lambda _address, _command: _EMPTY
    ).collect()

    assert run.status == "SUCCESS"
    assert run.current_published and run.neighbors == ()
    assert run.failure_code is None


def test_invalid_managed_address_rejects_before_transport_or_raw_creation(managed_switch):
    site, request, capture_root = managed_switch
    called = []
    invalid = IntegerTracksideSwitchRequest(
        request.site_id,
        request.source_id,
        request.generation_id,
        request.local_device_id,
        request.device_id,
        request.address_id + 100,
    )

    with pytest.raises(PermissionError, match="managed address"):
        IntegerTracksideSwitchOwner(
            site, invalid, capture_root, lambda address, command: called.append((address, command))
        ).collect()
    assert called == [] and not capture_root.exists()


@pytest.mark.parametrize(
    ("mode", "expected"),
    (("transport", "RECEIVE_FAILED"), ("parser", "PARSE_FAILED")),
)
def test_collection_failure_is_distinct_and_never_publishes_current(
    managed_switch, monkeypatch, mode, expected
):
    site, request, capture_root = managed_switch
    if mode == "parser":
        monkeypatch.setattr(runtime, "parse_lldp_neighbors", lambda _output: (_ for _ in ()).throw(RuntimeError("bad fixture")))

        def transport(_address, _command):
            return _LIST
    else:

        def transport(_address, _command):
            raise TimeoutError("synthetic transport failure")

    run = IntegerTracksideSwitchOwner(site, request, capture_root, transport).collect()

    assert run.status == "FAILED"
    assert run.failure_code == expected
    assert run.neighbors is None and not run.current_published
    assert run.raw_persisted == (1 if mode == "parser" else 0)


_CLOSE = "<TEST-SW>\r\n"


@pytest.mark.parametrize("output", (
    "",
    "headerless garbage\n",
    "% Unrecognized command found at ^ position.\r\n",
    _EMPTY.replace(_CLOSE, "% Permission denied\r\n" + _CLOSE),
    _EMPTY.replace(_CLOSE, "% Authorization failed\r\n" + _CLOSE),
    _EMPTY.removesuffix(_CLOSE),
    _EMPTY.replace(_CLOSE, "<OTHER-SW>\r\n"),
    _LIST.replace(_CLOSE, "GE1/0/5\r\n" + _CLOSE),
    _LIST.replace(_CLOSE, "bad row after known neighbor\r\n" + _CLOSE),
    _LIST.replace(_CLOSE, "---- More ----\r\n" + _CLOSE),
))
def test_unproven_reply_keeps_raw_but_cannot_replace_current(managed_switch, output):
    site, request, capture_root = managed_switch
    first = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()
    assert first.current_published and first.neighbors

    failed = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: output).collect()
    assert failed.status == "FAILED" and failed.failure_code == "PARSE_FAILED"
    assert not failed.current_published and failed.neighbors is None and failed.raw_persisted == 1
    stored = runtime._raw_sink(capture_root, failed.stream).replay(ObservationKey(failed.stream, 1))
    assert stored.received.capture.payload == output.encode()

    latest = read_switch_lldp_current(site, request.device_id, request.address_id)
    assert latest.run_id == first.run_id and latest.neighbors == first.neighbors
    retry = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _EMPTY).collect()
    assert retry.current_published and retry.neighbors == ()
    assert retry.stream != failed.stream



def test_complete_h3c_chassis_header_accepts_proven_empty_and_good_row(managed_switch):
    site, request, capture_root = managed_switch
    echo = "<TEST-SW>display lldp neighbor-information list\r\n"
    header = "Local Interface Chassis ID      Port ID                         System Name\r\n"
    row = "GE1/0/1         0011-2233-4455  GE1/0/2                         NEIGHBOR\r\n"
    good = IntegerTracksideSwitchOwner(
        site, request, capture_root, lambda *_: echo + header + row + _CLOSE
    ).collect()
    assert good.current_published and good.neighbors[0]["neighbor_mac"] == "0011-2233-4455"
    empty = IntegerTracksideSwitchOwner(
        site, request, capture_root, lambda *_: echo + header + _CLOSE
    ).collect()
    assert empty.current_published and empty.neighbors == ()


@pytest.mark.parametrize("new_reply", (_EMPTY, "malformed", None))
def test_newer_run_controls_current_even_when_older_finishes_last(managed_switch, new_reply):
    site, request, capture_root = managed_switch
    first = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()
    in_transport, release = Event(), Event()

    def late_transport(*_):
        in_transport.set()
        assert release.wait(8)
        return _LIST

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(
            IntegerTracksideSwitchOwner(site, request, capture_root, late_transport).collect
        )
        try:
            assert in_transport.wait(8)
            newer_owner = IntegerTracksideSwitchOwner(
                site, request, capture_root, lambda *_: new_reply
            )
            if new_reply is None:
                newer_owner.stop()
            newer = newer_owner.collect()
        finally:
            release.set()
        late = pending.result(timeout=10)

    assert first.run_id < late.run_id < newer.run_id
    assert late.status == "STALE" and late.failure_code == "SUPERSEDED_RUN"
    assert late.raw_persisted == 1 and late.neighbors is None
    raw = runtime._raw_sink(capture_root, late.stream).replay(ObservationKey(late.stream, 1))
    assert raw.received.capture.payload == _LIST.encode()
    cold = foundation.IntegerSite(site.root, site.site_id)
    latest = read_switch_lldp_current(cold, request.device_id, request.address_id)
    if new_reply == _EMPTY:
        assert newer.current_published and latest.run_id == newer.run_id and not latest.neighbors
    else:
        assert newer.status == ("CANCELLED" if new_reply is None else "FAILED")
        assert latest.run_id == first.run_id and latest.neighbors == first.neighbors
    with closing(cold._open("dynamic")) as db:
        late_row = db.execute(
            "SELECT status, raw_persisted, raw_session, failure_code FROM switch_lldp_test_runs_v1 WHERE run_id=?",
            (late.run_id,),
        ).fetchone()
    assert late_row == ("STALE", 1, late.stream.session_id, "SUPERSEDED_RUN")


def test_current_isolated_by_address_and_valid_results_can_refill(managed_switch):
    site, request, capture_root = managed_switch
    backup = replace(
        request, address_id=site.register_management_address(request.device_id, "BACKUP", "192.0.2.12"),
        role="BACKUP",
    )
    assert read_switch_lldp_current(site, request.device_id, request.address_id) is None

    def collect(scope, reply):
        return IntegerTracksideSwitchOwner(site, scope, capture_root, lambda *_: reply).collect()

    empty = collect(request, _EMPTY)
    alternate = collect(backup, _LIST)
    refill = collect(request, _LIST)
    assert empty.run_id < alternate.run_id < refill.run_id
    assert read_switch_lldp_current(site, request.device_id, request.address_id).run_id == refill.run_id
    assert read_switch_lldp_current(site, backup.device_id, backup.address_id).run_id == alternate.run_id


def test_cancel_during_receive_never_replaces_prior_value(managed_switch):
    site, request, capture_root = managed_switch
    first = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()

    def stop_before_reply(*_):
        owner.stop()
        return _EMPTY

    owner = IntegerTracksideSwitchOwner(site, request, capture_root, stop_before_reply)
    cancelled = owner.collect()
    assert cancelled.status == "CANCELLED" and cancelled.neighbors is None
    assert read_switch_lldp_current(site, request.device_id, request.address_id).run_id == first.run_id


def test_aborted_publication_keeps_current_and_raw_then_allows_a_new_run(managed_switch):
    site, request, capture_root = managed_switch

    def collect(reply):
        return IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: reply).collect()

    first = collect(_LIST)
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("""
            CREATE TRIGGER abort_test_publication BEFORE UPDATE ON switch_lldp_test_runs_v1
            WHEN NEW.status = 'PUBLISHED' BEGIN SELECT RAISE(ABORT, 'injected publication failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="injected publication"):
        collect(_EMPTY)
    assert read_switch_lldp_current(site, request.device_id, request.address_id).run_id == first.run_id
    with closing(site._open("dynamic", writable=True)) as db, db:
        run_id, session, status = db.execute(
            "SELECT run_id, raw_session, status FROM switch_lldp_test_runs_v1 ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
        assert status == "STARTED"
        db.execute("DROP TRIGGER abort_test_publication")
    raw_stream = replace(first.stream, session_id=session)
    raw = runtime._raw_sink(capture_root, raw_stream).replay(ObservationKey(raw_stream, 1))
    assert raw.received.capture.payload == _EMPTY.encode()
    retry = collect(_EMPTY)
    assert retry.run_id > run_id and retry.current_published and retry.neighbors == ()


def test_scoped_read_distinguishes_no_record_pending_failure_and_proven_empty(managed_switch):
    site, request, capture_root = managed_switch

    def snapshot():
        cold = foundation.IntegerSite(site.root, site.site_id)
        return read_switch_lldp_result(cold, request.device_id, request.address_id)

    def collect(transport):
        return IntegerTracksideSwitchOwner(site, request, capture_root, transport).collect()

    initial = snapshot()
    assert initial.latest_attempt is None and initial.current is None
    first = collect(lambda *_: _LIST)

    def malformed(*_):
        during = snapshot()
        assert during.latest_attempt.status == "STARTED"
        assert during.latest_attempt.raw_persisted is None
        assert during.current.run_id == first.run_id
        return "malformed"

    failed = collect(malformed)
    failure = snapshot()
    assert failure.latest_attempt.run_id == failed.run_id
    assert failure.latest_attempt.status == "FAILED"
    assert failure.latest_attempt.failure_code == "PARSE_FAILED"
    assert failure.latest_attempt.raw_persisted is True
    assert failure.latest_attempt.raw_session == failed.stream.session_id
    assert failure.current.run_id == first.run_id and failure.current.neighbors == first.neighbors

    emptied = collect(lambda *_: _EMPTY)
    success = snapshot()
    assert success.latest_attempt.status == "PUBLISHED"
    assert success.current.run_id == success.latest_attempt.run_id == emptied.run_id
    assert success.current.neighbors == ()


@pytest.mark.parametrize("expected", ("BOUND", "UNREGISTERED", "AMBIGUOUS"))
def test_owner_publishes_only_authoritative_local_integer_port_facts(managed_switch, expected):
    site, request, capture_root = managed_switch
    other = site.register_device("unrelated fixture switch", kind="switch")
    other_id = site.register_port(other, "GE1/0/1")

    expected_id = None
    if expected != "UNREGISTERED":
        expected_id = site.register_port(request.device_id, "GigabitEthernet1/0/1")
        assert expected_id != other_id
    if expected == "AMBIGUOUS":
        site.register_port(request.device_id, "GE1/0/1")
        expected_id = None

    result = IntegerTracksideSwitchOwner(
        site, request, capture_root, lambda *_: _LIST,
    ).collect()
    cold = foundation.IntegerSite(site.root, site.site_id)
    published = read_switch_lldp_current(cold, request.device_id, request.address_id)
    assert result.current_published and published.run_id == result.run_id
    assert published.raw_session == result.stream.session_id
    assert published.neighbors[0]["local_port_id"] == expected_id
    assert published.neighbors[0]["local_port_binding"] == expected
    assert published.neighbors[0]["neighbor_interface"] == "GigabitEthernet1/0/2"
    raw = runtime._raw_sink(capture_root, result.stream).replay(ObservationKey(result.stream, 1))
    assert raw.received.capture.payload == _LIST.encode()


def test_source_rotation_before_port_projection_preserves_current_and_raw(managed_switch):
    site, request, capture_root = managed_switch
    port_id = site.register_port(request.device_id, "GE1/0/1")
    first = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()

    def receive_then_rotate(*_):
        assert site.enroll_source_generation(request.source_id) > request.generation_id
        return _EMPTY

    failed = IntegerTracksideSwitchOwner(site, request, capture_root, receive_then_rotate).collect()
    assert failed.status == "FAILED" and failed.failure_code == "PROJECT_FAILED"
    readback = read_switch_lldp_result(site, request.device_id, request.address_id)
    assert readback.latest_attempt.raw_session == failed.stream.session_id
    assert readback.latest_attempt.raw_persisted is True
    assert readback.current.raw_session == first.stream.session_id
    assert readback.current.neighbors[0]["local_port_id"] == port_id
    assert runtime._raw_sink(capture_root, failed.stream).replay(
        ObservationKey(failed.stream, 1),
    ).received.capture.payload == _EMPTY.encode()


def test_integer_port_read_pagination_keeps_scope_and_exact_publication(managed_switch):
    site, request, capture_root = managed_switch
    port = site.register_port(request.device_id, "GE1/0/1")
    elsewhere = site.register_device("other TEST switch", kind="switch")
    unrelated_port = site.register_port(elsewhere, "GE1/0/1")
    unobserved_owned_port = site.register_port(request.device_id, "GE1/0/7")
    elsewhere_addr = site.register_management_address(elsewhere, "PRIMARY", "192.0.2.17")
    second_row = "GE1/0/1            SECOND              GE1/0/3               192.0.2.21\r\n"
    unknown_row = "GE1/0/2            UNREGISTERED        GE1/0/4               192.0.2.22\r\n"
    multiple = _LIST.replace(_CLOSE, second_row + unknown_row + _CLOSE)

    def owner(reply):
        return IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: reply).collect()

    def page(port_id=port, **options):
        return runtime.query_integer_trackside_switch_port_page(site, request, port_id, **options)

    assert page().current_run_id is None
    published = owner(multiple)
    first = page(limit=1)
    assert first.current_run_id == published.run_id and first.current_raw_session == published.stream.session_id
    assert first.neighbors[0]["neighbor_ip"] == "192.0.2.20" and first.next_cursor is not None
    with pytest.raises(ValueError, match="another scope"):
        page(unobserved_owned_port, cursor=first.next_cursor)
    assert not page(unobserved_owned_port).neighbors
    with pytest.raises(PermissionError, match="not registered"):
        page(unrelated_port)
    with pytest.raises(PermissionError, match="current source binding"):
        runtime.query_integer_trackside_switch_port_page(
            site, replace(request, device_id=elsewhere, address_id=elsewhere_addr), unrelated_port,
        )
    with pytest.raises(ValueError, match="page limit"):
        page(limit=101)
    failed = owner("invalid reply")
    second = page(limit=1, cursor=first.next_cursor)
    assert second.latest_attempt.run_id == failed.run_id and second.latest_attempt.status == "FAILED"
    assert second.current_run_id == first.current_run_id
    assert second.neighbors[0]["neighbor_ip"] == "192.0.2.21" and second.next_cursor is None
    cleared = owner(_EMPTY)
    with pytest.raises(ValueError, match="cursor is stale"):
        page(cursor=first.next_cursor)
    assert page().current_run_id == cleared.run_id and not page().neighbors


@pytest.mark.skipif(os.name != "posix", reason="no no-create Windows B2 sealed receipt reader")
def test_registered_headless_switch_reader_admits_only_closed_current_reference(managed_switch, monkeypatch):
    from netconsole.backend.electron_integer_switch_lldp_read import (
        IntegerSwitchLldpReadApplication,
        IntegerSwitchLldpReadPin,
        read_integer_switch_lldp_readback,
        register_integer_switch_lldp_read_application,
    )

    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    site, request, capture_root = managed_switch
    port = site.register_port(request.device_id, "GE1/0/1")
    other_port = site.register_port(request.device_id, "GE1/0/5")
    run = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()
    sink = FileReceiptSink(capture_root, run.stream, create=False)
    seal = sink.seal(first_sequence=1, confirmed_count=1)
    launch = "1" * 32
    pin = IntegerSwitchLldpReadPin(launch, request, port, run.run_id, capture_root, seal)

    def register(enrollment=pin, launch_id=launch):
        return register_integer_switch_lldp_read_application(site, launch_id=launch_id, pin=enrollment)

    with pytest.raises(ValueError, match="invalid closed LLDP registration"):
        register(launch_id="2" * 32)

    missing = capture_root.parent / "missing" / "v2-capture"
    with pytest.raises((ValueError, OSError)):
        register(replace(pin, capture_root=missing))
    assert not missing.exists()

    reader = register()
    assert isinstance(reader, IntegerSwitchLldpReadApplication)
    scope_snapshot = {file.name: file.stat().st_mtime_ns for file in sink.stream_root.iterdir()}
    read = read_integer_switch_lldp_readback(site, launch_id=launch, pin=pin)
    assert read.page.current_run_id == run.run_id and read.page.neighbors[0]["local_port_id"] == port
    assert read.raw_sha256 == sha256(_LIST.encode()).hexdigest() and read.raw_byte_count == len(_LIST.encode())
    assert not register(replace(pin, port_id=other_port)).read().page.neighbors
    assert {file.name: file.stat().st_mtime_ns for file in sink.stream_root.iterdir()} == scope_snapshot

    marker = sink.stream_root / "generation.seal"
    marker.unlink()
    with pytest.raises((OSError, ValueError)):
        reader.read()
    assert not marker.exists()


@pytest.mark.skipif(os.name != "posix", reason="no no-create Windows B2 sealed receipt reader")
def test_registered_headless_switch_reader_rejects_unpinned_raw_and_new_publication(managed_switch, monkeypatch):
    from netconsole.backend.electron_integer_switch_lldp_read import (
        IntegerSwitchLldpReadPin,
        read_integer_switch_lldp_readback,
        register_integer_switch_lldp_read_application,
    )

    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    site, request, capture_root = managed_switch
    port = site.register_port(request.device_id, "GE1/0/1")

    def collect(reply):
        return IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: reply).collect()

    run = collect(_LIST)
    sink = FileReceiptSink(capture_root, run.stream, create=False)
    seal = sink.seal(first_sequence=1, confirmed_count=1)
    pin = IntegerSwitchLldpReadPin("a" * 32, request, port, run.run_id, capture_root, seal)
    with pytest.raises(ValueError, match="no longer matches"):
        register_integer_switch_lldp_read_application(
            site, launch_id=pin.launch_id,
            pin=replace(pin, seal=replace(seal, ordered_receipts_sha256="f" * 64)),
        )

    reader = register_integer_switch_lldp_read_application(site, launch_id=pin.launch_id, pin=pin)
    failed = collect("unexpected response")
    read = reader.read()
    assert read.page.latest_attempt.run_id == failed.run_id
    assert read.page.latest_attempt.status == "FAILED" and read.page.current_run_id == run.run_id

    next_run = collect(_EMPTY)
    assert next_run.current_published
    with pytest.raises(PermissionError, match="does not match the current publication"):
        read_integer_switch_lldp_readback(site, launch_id=pin.launch_id, pin=pin)


@pytest.mark.skipif(os.name != "posix", reason="no no-create Windows B2 sealed receipt reader")
def test_switch_readback_caller_rejects_missing_closed_evidence(managed_switch, monkeypatch):
    from netconsole.backend.electron_integer_switch_lldp_read import (
        IntegerSwitchLldpReadPin,
        read_integer_switch_lldp_readback,
    )

    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    site, request, capture_root = managed_switch
    port = site.register_port(request.device_id, "GE1/0/1")
    run = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()
    sink = FileReceiptSink(capture_root, run.stream, create=False)
    seal = sink.seal(first_sequence=1, confirmed_count=1)
    pin = IntegerSwitchLldpReadPin("9" * 32, request, port, run.run_id, capture_root, seal)
    (sink.stream_root / "generation.seal").unlink()

    with pytest.raises((OSError, ValueError)):
        read_integer_switch_lldp_readback(site, launch_id=pin.launch_id, pin=pin)
    assert not (sink.stream_root / "generation.seal").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows native closed-writer test")
def test_windows_finite_switch_issues_read_back_terminal_and_rejects_writer_reentry(managed_switch):
    site, request, capture_root = managed_switch
    result = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()
    proof = result.windows_terminal_proof
    assert result.current_published and proof is not None
    raw = runtime._raw_sink(capture_root, result.stream)
    assert {f.name for f in raw.stream_root.iterdir()} == {"source.json", "1.raw", "1.json", "generation.seal"}
    snapshot = {f.name: f.read_bytes() for f in raw.stream_root.iterdir()}
    assert proof.marker_sha256 == sha256(snapshot["generation.seal"]).hexdigest()
    assert proof.generation.raw_byte_count == len(_LIST.encode()) and proof.generation.confirmed_count == 1
    assert proof.generation.source_descriptor_sha256 == sha256(snapshot["source.json"]).hexdigest()
    retained = raw.replay(ObservationKey(result.stream, 1))
    with pytest.raises(ValueError, match="cannot accept writes"):
        raw.commit(retained.received)
    with pytest.raises(ValueError, match="cannot accept writes"):
        raw.register_source_descriptor(runtime._source_descriptor(result.target))
    assert {f.name: f.read_bytes() for f in raw.stream_root.iterdir()} == snapshot


@pytest.mark.skipif(os.name != "nt", reason="Windows native closed-writer test")
def test_windows_seal_failure_preserves_raw_and_prior_current(managed_switch, monkeypatch):
    from netconsole.storage.v2_windows_integer_trackside_switch_raw import WindowsIntegerTracksideSwitchRaw

    site, request, capture_root = managed_switch

    def collect(reply):
        return IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: reply).collect()

    first = collect(_LIST)

    def insert_unsettled_artifact(sink, *args, **kwargs):
        outsider = sink.stream_root / "unexpected.sidecar"
        outsider.write_bytes(b"unsettled synthetic evidence")
        return original(sink, *args, **kwargs)

    original = WindowsIntegerTracksideSwitchRaw.seal
    monkeypatch.setattr(WindowsIntegerTracksideSwitchRaw, "seal", insert_unsettled_artifact)
    failed = collect(_EMPTY)
    assert failed.status == "FAILED" and failed.failure_code == "RAW_CLOSE_UNCONFIRMED"
    assert failed.windows_terminal_proof is None and failed.raw_persisted == 1
    assert read_switch_lldp_current(site, request.device_id, request.address_id).run_id == first.run_id
    raw = runtime._raw_sink(capture_root, failed.stream)
    assert not (raw.stream_root / "generation.seal").exists()
    assert raw.replay(ObservationKey(failed.stream, 1)).received.capture.payload == _EMPTY.encode()


@pytest.mark.skipif(os.name != "nt", reason="Windows native closed-writer test")
def test_windows_seal_rejects_corrupt_existing_receipt_without_marker(managed_switch, monkeypatch):
    from netconsole.storage.v2_windows_integer_trackside_switch_raw import WindowsIntegerTracksideSwitchRaw

    site, request, capture_root = managed_switch
    original = WindowsIntegerTracksideSwitchRaw.seal

    def damage_receipt(sink, *args, **kwargs):
        (sink.stream_root / "1.json").write_bytes(b"{}")
        return original(sink, *args, **kwargs)

    monkeypatch.setattr(WindowsIntegerTracksideSwitchRaw, "seal", damage_receipt)
    result = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()
    assert result.failure_code == "RAW_CLOSE_UNCONFIRMED" and result.windows_terminal_proof is None
    raw = runtime._raw_sink(capture_root, result.stream)
    assert not (raw.stream_root / "generation.seal").exists()
    assert (raw.stream_root / "1.raw").read_bytes() == _LIST.encode()
    assert read_switch_lldp_current(site, request.device_id, request.address_id) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows native no-create closed reader")
def test_windows_headless_switch_reads_independent_closed_pin_without_changes(managed_switch):
    from netconsole.backend.electron_integer_switch_lldp_read import (
        IntegerSwitchLldpReadPin,
        register_integer_switch_lldp_read_application,
    )
    from netconsole.storage.v2_windows_capture_probe import open_private_windows_test_raw

    site, request, capture_root = managed_switch
    port = site.register_port(request.device_id, "GE1/0/1")
    owner = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()
    proof = owner.windows_terminal_proof
    assert owner.current_published and proof is not None
    raw = runtime._raw_sink(capture_root, owner.stream)
    pin = IntegerSwitchLldpReadPin(
        "7" * 32, request, port, owner.run_id, capture_root, proof.generation, proof,
    )

    def register(enrolled=pin):
        cold = foundation.IntegerSite(site.root, site.site_id)
        return register_integer_switch_lldp_read_application(cold, launch_id=pin.launch_id, pin=enrolled)

    def snapshot():
        return {f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in raw.stream_root.iterdir()}

    before = snapshot()
    dynamic_before = (site.directory / "dynamic.sqlite3").read_bytes()
    read = register().read()
    assert read.page.neighbors[0]["local_port_id"] == port and read.page.current_run_id == owner.run_id
    assert read.raw_sha256 == sha256(_LIST.encode()).hexdigest()
    assert read.raw_byte_count == len(_LIST.encode())
    with pytest.raises(ValueError, match="marker pin required"):
        register(replace(pin, windows_proof=None))
    with pytest.raises(ValueError, match="evidence mismatch"):
        register(replace(pin, windows_proof=replace(proof, marker_sha256="f" * 64)))
    with open_private_windows_test_raw(capture_root, raw.scope):
        # Simulate a still-open native writer handle without writing a byte.
        with pytest.raises(OSError):
            register()
    assert snapshot() == before
    assert (site.directory / "dynamic.sqlite3").read_bytes() == dynamic_before


@pytest.mark.skipif(os.name != "nt", reason="Windows native no-create closed reader")
def test_windows_headless_switch_never_recovers_missing_or_unclean_evidence(managed_switch):
    from netconsole.backend.electron_integer_switch_lldp_read import (
        IntegerSwitchLldpReadPin,
        register_integer_switch_lldp_read_application,
    )

    site, request, capture_root = managed_switch
    port = site.register_port(request.device_id, "GE1/0/1")
    owner = IntegerTracksideSwitchOwner(site, request, capture_root, lambda *_: _LIST).collect()
    proof = owner.windows_terminal_proof
    assert proof is not None
    native = runtime._raw_sink(capture_root, owner.stream)
    pin = IntegerSwitchLldpReadPin(
        "8" * 32, request, port, owner.run_id, capture_root, proof.generation, proof,
    )

    def register(enrolled=pin):
        return register_integer_switch_lldp_read_application(site, launch_id=pin.launch_id, pin=enrolled)

    missing = capture_root.parent / "missing" / "v2-capture"
    with pytest.raises((OSError, ValueError)):
        register(replace(pin, capture_root=missing))
    assert not missing.exists()
    journal = site.directory / "dynamic.sqlite3-wal"
    journal.write_bytes(b"unverified synthetic sidecar")
    with pytest.raises(PermissionError, match="SQLite sidecars"):
        register()
    assert journal.read_bytes() == b"unverified synthetic sidecar"
    journal.unlink()
    marker = native.stream_root / "generation.seal"
    marker_bytes = marker.read_bytes()
    marker.unlink()
    with pytest.raises(ValueError, match="inventory mismatch"):
        register()
    assert not marker.exists()
    marker.write_bytes(marker_bytes + b"corrupt")
    with pytest.raises(ValueError, match="evidence mismatch"):
        register()
    assert marker.read_bytes() == marker_bytes + b"corrupt"
    assert (native.stream_root / "1.raw").read_bytes() == _LIST.encode()
