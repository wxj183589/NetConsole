"""Guarded product worker + real runner algorithm; no executable or socket."""
import io
import os
import tempfile
from dataclasses import replace
from pathlib import Path
import threading
from types import SimpleNamespace
from uuid import UUID

import pytest

from netconsole.core.atomic_file import atomic_write_bytes
import netconsole.core.ping.fping_v5_runner as runner
from netconsole.core.v2_collection_engine import CollectionMode, DurableReceipt
from netconsole.core.v2_identity_contract import RawObject
import netconsole.services.ground_unattended.quick_ping as qp
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope, QuickPingV2Output

SITE = str(UUID(int=41))


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("requires the POSIX /tmp Quick Ping pilot and directory durability")
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.delenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", raising=False)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path.parent / "not-the-workspace"))
    with tempfile.TemporaryDirectory(dir="/tmp") as work:
        yield Path(work)


def install_child(monkeypatch, root, payloads):
    processes = []

    class RawPipe(io.BytesIO):
        def close(self):
            if not self.closed:
                self.bytes_read = self.tell()
            super().close()

    class Process:
        pid = 42939

        def __init__(self, args, *, text, stderr, **_options):
            assert not text and stderr == runner.subprocess.STDOUT
            self.stdout = RawPipe(payloads[args[-1]])
            processes.append(self)

        def poll(self):
            return 0

    monkeypatch.setattr(runner, "resolve_fping_v5_paths", lambda *_: SimpleNamespace(fping_path=root / "NEVER_EXECUTED"))
    monkeypatch.setattr(runner.subprocess, "Popen", Process)
    monkeypatch.setattr(runner, "shutdown_manager", SimpleNamespace(register_process=lambda *a, **k: None, unregister_process=lambda *_: None))
    monkeypatch.setattr(qp, "process_identity", lambda _: "simulated")
    return processes


def run_targets(service, targets):
    run_id = service.start(targets=targets)
    run = service.status(run_id)
    run._thread.join(5)
    assert not run._thread.is_alive()
    return run


@pytest.mark.parametrize("mode", [CollectionMode.STANDARD, CollectionMode.COLLECT_ONLY])
def test_product_task_fsync_before_parse_preserves_two_address_streams(isolated, monkeypatch, mode):
    # Invalid UTF-8, CRLF and trailing non-newline output must all survive.
    primary, backup = "192.0.2.10", "192.0.2.11"
    def output(ip):
        return b'{"resp":{"host":"' + ip.encode() + b'","seq":0,"size":64,"rtt":0.25}}\r\n'
    rows = {ip: [output(ip), b"diagnostic:\xff"] for ip in (primary, backup)}
    processes = install_child(monkeypatch, isolated, {ip: b"".join(lines) for ip, lines in rows.items()})
    saved = {}
    lock = threading.Lock()

    def persist(scope, received):
        assert received.capture.format.value == "process_output_bytes"
        assert received.selector == "fping_combined_output"
        assert received.capture.role.value == scope.address_role
        assert received.key.stream.site_id == SITE and scope.site_alias == "hz-test"
        path = isolated / f"{received.key.stream.source_id}-{received.key.sequence}.out"
        atomic_write_bytes(path, received.capture.payload)
        fd = os.open(isolated, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        with lock:
            saved[scope.target_ip, received.key.sequence] = (path, received, scope)
        return DurableReceipt(received.key, RawObject.from_bytes(SITE, path.read_bytes()))

    parse = runner.parse_fping_v5_json_line
    def checked_parse(line, *args):
        assert mode is CollectionMode.STANDARD
        with lock:
            assert any(path.read_bytes().decode("utf-8", "replace") == line for path, _, _ in saved.values())
        return parse(line, *args)
    monkeypatch.setattr(runner, "parse_fping_v5_json_line", checked_parse)
    admitted = {}
    original_prepare = QuickPingV2Output.prepare_stream

    def prepare(output, scope):
        assert not processes and not saved
        admitted[scope.target_ip] = original_prepare(output, scope)
        return admitted[scope.target_ip]

    def resolve(name, _paths):
        assert name == "fping" and set(admitted) == {primary, backup}
        assert not processes
        return SimpleNamespace(effective_path=isolated / "NEVER_EXECUTED")

    monkeypatch.setattr(QuickPingV2Output, "prepare_stream", prepare)
    monkeypatch.setattr(qp, "resolve_network_tool", resolve)
    service = qp.QuickPingService(site_id="hz-test", output_root=isolated, paths=SimpleNamespace(),
                                  v2_output=QuickPingV2Output("hz-test", SITE, persist, mode))
    targets = [qp.QuickPingTarget(primary, mr_id="mr-123"), qp.QuickPingTarget(backup, mr_id="mr-123", address_role="BACKUP")]
    run = run_targets(service, targets)
    assert len(processes) == 2 and run.state == "FAILED"  # unexpected child EOF surfaced by legacy worker
    assert "exited unexpectedly" in run.error
    assert run.stats.sent == (2 if mode is CollectionMode.STANDARD else 0)
    if mode is CollectionMode.COLLECT_ONLY:
        assert not run.segment_paths
    ids = []
    for target in targets:
        ip = target.target_ip
        runtime = run.target_runtime[ip]
        assert runtime["raw_received"] == runtime["raw_persisted"] == 2 and not runtime["raw_failed"]
        path, first, scope = saved[ip, 1]
        assert path.read_bytes() == rows[ip][0] and saved[ip, 2][0].read_bytes() == rows[ip][1]
        assert scope.run_id == run.run_id and scope.mr_id == target.mr_id
        assert first.key.stream == saved[ip, 2][1].key.stream == admitted[ip]
        ids.append(first.key.stream.source_id)
    assert ids[0] != ids[1]


@pytest.mark.parametrize("bad_receipt", [False, True])
def test_stop_during_write_drains_one_record_and_durability_failure_wins(isolated, monkeypatch, bad_receipt):
    ip = "192.0.2.50"
    install_child(monkeypatch, isolated, {ip: b"line one\r\nline two\n"})
    monkeypatch.setattr(runner, "parse_fping_v5_json_line", lambda *_: pytest.fail("must not parse"))
    persisted = []
    def commit(scope, received):
        service.status(scope.run_id)._target_stops[scope.target_ip].set()
        data = received.capture.payload
        persisted.append(data)
        return DurableReceipt(received.key, RawObject.from_bytes(SITE, b"wrong" if bad_receipt else data))
    service = qp.QuickPingService(site_id="s", output_root=isolated, v2_output=QuickPingV2Output("s", SITE, commit))
    run = run_targets(service, [qp.QuickPingTarget(ip, mr_id="mr-id")])
    assert persisted == [b"line one\r\n"]
    assert run.state == ("FAILED" if bad_receipt else "CANCELLED")
    assert run.target_runtime[ip]["raw_received"] == 1
    assert run.target_runtime[ip]["raw_persisted"] == int(not bad_receipt)
    assert run.target_runtime[ip]["raw_failed"] is bad_receipt


@pytest.mark.parametrize(("exit_confirmed", "deadline_reached"), [(True, False), (False, False), (False, True)])
def test_child_exit_must_be_confirmed_even_after_raw_receipt(isolated, monkeypatch, exit_confirmed, deadline_reached):
    from hashlib import sha256

    ip = "192.0.2.76"
    payload = b"one native output line\r\n"
    registrations, unregistrations, saved = [], [], []

    class Process:
        pid = 42940

        def __init__(self, *_args, **_kwargs):
            self.stdout = io.BytesIO(payload)
            self.returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            if not exit_confirmed:
                raise OSError("synthetic unconfirmed termination")
            self.returncode = 0

        def wait(self, **_kwargs):
            return self.returncode

    monkeypatch.setattr(runner, "resolve_fping_v5_paths", lambda *_: SimpleNamespace(fping_path=isolated / "NEVER_EXECUTED"))
    monkeypatch.setattr(runner.subprocess, "Popen", Process)
    monkeypatch.setattr(runner, "shutdown_manager", SimpleNamespace(
        register_process=lambda proc, *_a, **_kw: registrations.append(proc),
        unregister_process=lambda proc: unregistrations.append(proc),
    ))
    monkeypatch.setattr(qp, "process_identity", lambda _: "simulated")

    def commit(scope, received):
        path = isolated / "native.out"
        atomic_write_bytes(path, received.capture.payload)
        stored = path.read_bytes()
        saved.append((received, sha256(stored).hexdigest()))
        running = service.status(scope.run_id)
        if deadline_reached:
            service._time_limit(running)
        else:
            running._target_stops[scope.target_ip].set()
        return DurableReceipt(received.key, RawObject.from_bytes(SITE, stored))

    service = qp.QuickPingService(site_id="isolated", output_root=isolated,
                                  v2_output=QuickPingV2Output("isolated", SITE, commit))
    target = qp.QuickPingTarget(ip, mr_id="mr-id")
    run = run_targets(service, [target])
    status = run.target_runtime[ip]
    assert (status["raw_received"], status["raw_persisted"], status["raw_failed"]) == (1, 1, False)
    assert len(saved) == 1 and saved[0][1] == sha256(payload).hexdigest()
    assert saved[0][0].capture.payload == payload
    if exit_confirmed:
        assert run.state == "CANCELLED" and unregistrations == registrations
        service.close()
    else:
        assert run.state == "FAILED" and status["state"] == "FAILED"
        assert not unregistrations and registrations[0].poll() is None
        assert status["_close_confirmed"] is False
        with pytest.raises(qp.QuickPingError) as refused:
            service.start(targets=[target])
        assert refused.value.code == "QUICK_PING_DUPLICATE_ACTIVE"
        with pytest.raises(RuntimeError, match="Quick Ping"):
            service.close()


def test_close_refuses_to_report_shutdown_while_a_raw_receipt_is_pending(isolated, monkeypatch):
    ip = "192.0.2.77"
    entered, release = threading.Event(), threading.Event()
    install_child(monkeypatch, isolated, {ip: b"pending receipt\n"})

    def commit(_scope, received):
        entered.set()
        assert release.wait(5)
        return DurableReceipt(received.key, RawObject.from_bytes(SITE, received.capture.payload))

    service = qp.QuickPingService(site_id="isolated", output_root=isolated,
                                  v2_output=QuickPingV2Output("isolated", SITE, commit))
    run = service.status(service.start(targets=[qp.QuickPingTarget(ip, mr_id="mr-id")]))
    assert run is not None and entered.wait(4)
    try:
        with pytest.raises(RuntimeError, match="Quick Ping"):
            service.close(wait_seconds=0)
        assert run.state == "STOPPING" and run._thread.is_alive()
        with pytest.raises(qp.QuickPingError) as refused:
            service.start(targets=[qp.QuickPingTarget("192.0.2.78", mr_id="other")])
        assert refused.value.code == "QUICK_PING_SHUTDOWN"
    finally:
        release.set()
        run._thread.join(5)
    assert run.state == "CANCELLED" and run.target_runtime[ip]["raw_persisted"] == 1
    service.close()


def test_oversize_fails_before_sink_and_parser(isolated, monkeypatch):
    ip = "192.0.2.60"
    child = install_child(monkeypatch, isolated, {ip: b"x" * (runner.FPING_OUTPUT_LIMIT * 2)})
    sink = QuickPingV2Output("s", SITE, lambda *_: pytest.fail("oversized input"))
    service = qp.QuickPingService(site_id="s", output_root=isolated, v2_output=sink)
    run = run_targets(service, [qp.QuickPingTarget(ip, mr_id="mr-id")])
    assert run.state == "FAILED" and "capture incomplete" in run.error
    assert run.target_runtime[ip]["raw_failed"] and run.target_runtime[ip]["raw_persisted"] == 0
    assert child[0].stdout.closed
    assert child[0].stdout.bytes_read == runner.FPING_OUTPUT_LIMIT + 1


def test_binding_denies_wrong_site_mode_and_production(isolated, monkeypatch):
    def reject(*_):
        raise AssertionError("no sink expected")
    with pytest.raises(ValueError, match="offline"):
        QuickPingV2Output("s", SITE, reject, CollectionMode.OFFLINE_REPLAY)
    v2 = QuickPingV2Output("s", SITE, reject)
    with pytest.raises(PermissionError, match="site"):
        qp.QuickPingService(site_id="other", output_root=isolated, v2_output=v2)
    service = qp.QuickPingService(site_id="s", output_root=isolated, v2_output=v2)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(PermissionError, match="TEST"):
        service.start(targets=[qp.QuickPingTarget("192.0.2.1", mr_id="mr")])


def test_parser_failure_keeps_last_acknowledged_record(isolated, monkeypatch):
    ip = "192.0.2.70"
    install_child(monkeypatch, isolated, {ip: b"first\nsecond\nthird\n"})
    def persist(_scope, received):
        path = isolated / f"ack-{received.key.sequence}"
        atomic_write_bytes(path, received.capture.payload)
        return DurableReceipt(received.key, RawObject.from_bytes(SITE, path.read_bytes()))
    def parse(line, *_):
        if line == "second\n":
            raise ValueError("synthetic parser failure")
        return None
    monkeypatch.setattr(runner, "parse_fping_v5_json_line", parse)
    service = qp.QuickPingService(site_id="s", output_root=isolated, v2_output=QuickPingV2Output("s", SITE, persist))
    run = run_targets(service, [qp.QuickPingTarget(ip, mr_id="mr-id")])
    assert run.state == "FAILED" and "synthetic parser failure" in run.error
    assert (isolated / "ack-1").read_bytes() == b"first\n"
    assert (isolated / "ack-2").read_bytes() == b"second\n"
    assert not (isolated / "ack-3").exists()
    assert run.target_runtime[ip]["raw_persisted"] == run.target_runtime[ip]["raw_received"] == 2



@pytest.mark.parametrize("field", ["site_id", "source_id", "session_id"])
def test_v2_binding_rejects_a_foreign_preallocated_stream(field):
    scope = QuickPingOutputScope("hz-test", "quick-ping-" + UUID(int=12).hex, "test-mr", "127.0.0.1", "PRIMARY")
    output = QuickPingV2Output("hz-test", SITE, lambda *_: pytest.fail("foreign stream reached the sink"))
    stream = output.prepare_stream(scope)

    with pytest.raises(PermissionError, match="stream binding mismatch"):
        output.bind(scope, admitted_stream=replace(stream, **{field: str(UUID(int=77))}))
