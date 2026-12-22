"""Recovered D05: actual Ground status API after TEST writer and process exit."""

import json
import os
import socket
import subprocess
import sys
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import (
    CapturePorts,
    GroundV2Wiring,
)
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionMode,
)
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.v2_ground_run_registry import (
    GroundRunRegistry,
    GroundTerminalRunPin,
    GroundTerminalRunReader,
)
from netconsole.storage.v2_collection_file_raw import FileReceiptSink


def uid(n):
    return str(UUID(int=n))


pytestmark = pytest.mark.skipif(os.name != "posix", reason="private POSIX ledger")
API = "/api/rail-transit/ground-unattended"
SITE, V2 = "demo", uid(1)
MODE, OTHER_MODE = CollectionMode.COLLECT_ONLY, CollectionMode.OFFLINE_REPLAY


def deny(*_args, **_kwargs):
    pytest.fail(
        "D05 does not use a network, recover the ledger on GET or start a writer"
    )


@pytest.fixture
def setup(monkeypatch):
    # POSIX TestClient uses an in-process transport without a loopback socket.
    # Windows Proactor uses socketpair() to build its event loop; the managed
    # stop/archive test installs the narrower device-socket guard itself.
    if os.name != "nt":
        for name in ("bind", "connect", "connect_ex"):
            monkeypatch.setattr(socket.socket, name, deny)
        monkeypatch.setattr(socket, "getaddrinfo", deny)
    for key in (
        "NETCONSOLE_V2_REPOSITORY_PROFILE",
        "NETCONSOLE_DEV_REAL_DATA",
        "NETCONSOLE_ACTIVE_SITE_ID",
    ):
        monkeypatch.delenv(key, raising=False)
    task = (
        repository_workspace_root()
        / "test-data"
        / "NetConsole"
        / "_runs"
        / "d05-restored"
    )
    task.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=task) as local:
        root = Path(local)
        active, ledger = root / "active", root / "ground-run-ledger"
        ledger.mkdir(mode=0o700)
        for k, v in {
            "NETCONSOLE_RUNTIME_MODE": "test",
            "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
            "NETCONSOLE_COLLECTION_MODE": "disabled",
            "NETCONSOLE_DATA_ROOT": str(active),
            "NETCONSOLE_V2_REPOSITORY_ROOT": str(root / "v2-shadow"),
            "NETCONSOLE_V2_SITE_UUID": V2,
        }.items():
            monkeypatch.setenv(k, v)
        Shadow(root / "v2-shadow", V2).create()

        def app(**kw):
            return create_app(
                RuntimeMode.TEST, paths=PathResolver(data_root=active), **kw
            )

        def reader(pin):
            return GroundTerminalRunReader(ledger, active, pin)

        def snapshot():
            return {
                p.name: (p.stat().st_mtime_ns, sha256(p.read_bytes()).hexdigest())
                for p in ledger.iterdir()
                if p.is_file() and not p.is_symlink()
            }

        yield app, reader, snapshot, active, ledger


def get(client, run_id, *, site=SITE, mode=MODE):
    return client.get(
        API + f"/execution-runs/{run_id}",
        params={"expected_site_id": site, "mode": mode.value},
    )


def complete(setup):
    app, reader, _, active, ledger = setup
    writer = GroundRunRegistry(ledger, active_data_root=active)
    try:
        stream = StreamKey(*(uid(n) for n in range(1, 5)))
        raw = FileReceiptSink(ledger.parent / "v2-capture", stream)
        traces = []

        def acquire(selector, _remaining, _cancel):
            traces.append(selector)
            return Capture(
                b"synthetic stdout\r\n",
                CaptureFormat.PROCESS_OUTPUT_BYTES,
                TargetRole.PRIMARY,
            )

        wiring = GroundV2Wiring(
            SITE,
            V2,
            CollectionEngine(),
            runs=writer,
            capture=lambda: CapturePorts(
                stream, ("synthetic",), acquire, raw.commit, segment=raw
            ),
        )
        with TestClient(app(ground_v2_wiring=wiring)) as client:
            start = client.post(
                API + "/start", json={"expected_site_id": SITE, "mode": MODE.value}
            )
            assert start.status_code == 202, start.text
            run = start.json()["run_id"]
            deadline = monotonic() + 4
            while monotonic() < deadline:
                response = get(client, run)
                assert response.status_code == 200
                if response.json()["state"] == "COMPLETED":
                    break
                sleep(0.005)
            else:
                pytest.fail("synthetic C product run did not complete")
            assert response.json()["progress"]["persisted"] == 1
            assert response.json()["progress"]["raw_segment_state"] == "SEALED"
            assert traces == ["synthetic"]
            pin = writer.pin_terminal(V2, SITE, MODE, run)
            assert (
                get(
                    TestClient(app(ground_v2_terminal_reader=reader(pin))), run
                ).status_code
                == 503
            )
        return pin, response.content
    finally:
        assert writer.close()


def test_real_http_terminal_parity_no_writer_and_default_rollback(setup, monkeypatch):
    app, reader, snapshot, _, ledger = setup
    pin, expected = complete(setup)
    monkeypatch.setattr(GroundRunRegistry, "__init__", deny)
    monkeypatch.setattr(GroundRunRegistry, "status", deny)
    restarted = app(ground_v2_terminal_reader=reader(pin))
    plain = TestClient(app())
    assert (
        get(plain, pin.run_id).json()["detail"]["code"]
        == "GROUND_V2_RUN_CONTROL_UNAVAILABLE"
    )
    assert plain.get(f"/api/v2/sites/{V2}/repository").status_code == 200
    plain_modes = plain.get(API + "/execution-modes")
    assert plain_modes.status_code == 200
    assert not any("can_read_terminal" in row for row in plain_modes.json()["modes"])
    client = TestClient(restarted)
    baseline = snapshot()
    opens = []
    old_open = os.open

    def trace(path, flags, *args, **kwargs):
        if path in (ledger, ".runs.lock", "runs.json"):
            opens.append(path)
            assert flags & os.O_ACCMODE == os.O_RDONLY
            assert not flags & (os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        return old_open(path, flags, *args, **kwargs)

    with monkeypatch.context() as guard:
        guard.setattr(os, "open", trace)
        guard.setattr(os, "fsync", deny)
        answer = get(client, pin.run_id)
        assert answer.status_code == 200 and answer.content == expected
        assert answer.headers["Cache-Control"] == "no-store"
        assert opens == [ledger, ".runs.lock", "runs.json"]
        opens.clear()
        assert get(client, pin.run_id, site="wrong-site").status_code == 409
        assert get(client, pin.run_id, mode=OTHER_MODE).status_code == 404
        assert get(client, "v2run_" + "0" * 32).status_code == 404
        assert not opens
    assert snapshot() == baseline
    advertised = client.get(API + "/execution-modes")
    assert advertised.status_code == 200 and advertised.json()["site_id"] == SITE
    assert all(value not in advertised.text for value in (pin.run_id, pin.ledger_sha256, str(ledger)))
    modes = {row["mode"]: row for row in advertised.json()["modes"]}
    assert (
        modes[MODE.value]["can_status"]
        and not modes[MODE.value]["available"]
        and not modes[MODE.value]["can_stop"]
    )
    assert not modes[OTHER_MODE.value]["can_status"]
    assert [row["mode"] for row in modes.values() if row.get("can_read_terminal")] == [MODE.value]
    assert "can_read_terminal" not in modes[OTHER_MODE.value]
    for write_gate in ("", "1"):
        with monkeypatch.context() as guard:
            guard.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", write_gate)
            assert not any(
                "can_read_terminal" in row
                for row in client.get(API + "/execution-modes").json()["modes"]
            )
    with TestClient(restarted) as ready:
        payload = {"expected_site_id": SITE, "mode": MODE.value}
        assert ready.post(API + "/start", json=payload).status_code == 409
        assert (
            ready.post(
                API + f"/execution-runs/{pin.run_id}/stop", json=payload
            ).status_code
            == 409
        )


@pytest.mark.parametrize(
    "case",
    ["same-bytes-replacement", "modified", "incomplete", "missing-lock", "hardlink"],
)
def test_modified_or_incomplete_private_ledger_is_unavailable(setup, case):
    app, reader, snapshot, _, ledger = setup
    pin, _ = complete(setup)
    client = TestClient(app(ground_v2_terminal_reader=reader(pin)))
    path = ledger / "runs.json"
    if case == "same-bytes-replacement":
        other = ledger / "same-content"
        other.write_bytes(path.read_bytes())
        other.chmod(0o600)
        other.replace(path)
        assert sha256(path.read_bytes()).hexdigest() == pin.ledger_sha256
    elif case == "modified":
        path.write_bytes(path.read_bytes() + b" ")
    elif case == "incomplete":
        (ledger / ".runs.next").touch(0o600)
    elif case == "missing-lock":
        (ledger / ".runs.lock").unlink()
    else:
        os.link(path, ledger / "other-link")
    before = snapshot()
    answer = get(client, pin.run_id)
    assert answer.status_code == 503
    assert answer.json()["detail"]["code"] == "GROUND_V2_TERMINAL_RECEIPT_UNAVAILABLE"
    assert snapshot() == before


def test_enrollment_is_test_only_and_not_aliased(setup, monkeypatch):
    app, reader, snapshot, active, ledger = setup
    pin, _ = complete(setup)
    with pytest.raises(ValueError, match="matching isolated"):
        app(ground_v2_terminal_reader=reader(replace(pin, authority_site=uid(10))))
    alias = ledger.with_name("symlink")
    alias.symlink_to(ledger, target_is_directory=True)
    with pytest.raises(ValueError, match="Reparse"):
        GroundTerminalRunReader(alias, active, pin)
    other = TestClient(
        app(ground_v2_terminal_reader=reader(replace(pin, site="not-active")))
    )
    assert get(other, pin.run_id).status_code == 409
    candidate = TestClient(app(ground_v2_terminal_reader=reader(pin)))
    before = snapshot()
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    assert get(candidate, pin.run_id).status_code == 503
    assert snapshot() == before


def test_real_fresh_process_reads_exact_terminal_response(setup):
    _, _, snapshot, active, ledger = setup
    pin, expected = complete(setup)
    before = snapshot()
    code = r"""
import json, socket, sys
from hashlib import sha256
from pathlib import Path
from fastapi.testclient import TestClient
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.services.v2_ground_run_registry import GroundRunRegistry, GroundTerminalRunReader, GroundTerminalRunPin
def deny(*args, **kwargs):
    raise AssertionError("no network or writer in fresh reader")
for name in ("bind", "connect", "connect_ex"):
    setattr(socket.socket, name, deny)
socket.getaddrinfo = deny
GroundRunRegistry.__init__ = deny
GroundRunRegistry.status = deny
data = json.load(sys.stdin)
data["mode"] = CollectionMode(data["mode"])
for k in ("directory_identity", "ledger_identity", "lock_identity"):
    data[k] = tuple(data[k])
pin = GroundTerminalRunPin(**data)
active, ledger = map(Path, sys.argv[1:])
app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_terminal_reader=GroundTerminalRunReader(ledger, active, pin))
response = TestClient(app).get(f"/api/rail-transit/ground-unattended/execution-runs/{pin.run_id}",
                               params={"expected_site_id": pin.site, "mode": pin.mode.value})
assert response.status_code == 200, response.status_code
print(sha256(response.content).hexdigest(), flush=True)
"""
    replay = subprocess.run(
        [sys.executable, "-c", code, str(active), str(ledger)],
        input=json.dumps({**asdict(pin), "mode": pin.mode.value}),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert replay.returncode == 0, replay.stderr
    assert replay.stdout.splitlines()[-1] == sha256(expected).hexdigest()
    assert snapshot() == before


def test_hard_exit_remains_unknown_until_explicit_c_writer_recovery(setup, monkeypatch):
    app, reader, snapshot, active, ledger = setup
    code = r"""
import os, socket, sys
from pathlib import Path
from threading import Event
from netconsole.core.v2_collection_engine import CollectionProgress, CollectionMode
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.services.ground_unattended.application_service import GroundUnattendedError
def deny(*args, **kwargs):
    raise AssertionError("no network")
for name in ("bind", "connect", "connect_ex"):
    setattr(socket.socket, name, deny)
socket.getaddrinfo = deny
registry = GroundRunRegistry(Path(sys.argv[2]), active_data_root=Path(sys.argv[1]))
entered = Event()
mode = CollectionMode.COLLECT_ONLY
def work(_stop, observe):
    observe(CollectionProgress(received=1))
    entered.set()
    Event().wait(5)
run_id = registry.submit_observed("demo", mode, work).run_id
assert entered.wait(3)
assert registry.status("demo", mode, run_id).progress.received == 1
try:
    registry.pin_terminal(sys.argv[3], "demo", mode, run_id)
except GroundUnattendedError as err:
    assert err.status_code == 409
else:
    raise AssertionError("unexpected terminal pin")
print(run_id, flush=True)
os._exit(21)
"""
    raw = subprocess.run(
        [sys.executable, "-c", code, str(active), str(ledger), V2],
        capture_output=True,
        text=True,
        timeout=12,
        check=False,
    )
    assert raw.returncode == 21, raw.stderr
    run = raw.stdout.splitlines()[-1]
    path = ledger / "runs.json"
    on_disk = json.loads(path.read_bytes())["runs"][0]
    assert on_disk["state"] == "RUNNING" and on_disk["progress"] is None

    def identity(candidate):
        stat = candidate.stat()
        return stat.st_dev, stat.st_ino

    premature = GroundTerminalRunPin(
        V2,
        SITE,
        MODE,
        run,
        sha256(path.read_bytes()).hexdigest(),
        identity(ledger),
        identity(ledger / ".runs.lock"),
        identity(path),
    )
    before = snapshot()
    assert (
        get(
            TestClient(app(ground_v2_terminal_reader=reader(premature))), run
        ).status_code
        == 503
    )
    assert snapshot() == before
    recovery = GroundRunRegistry(ledger, active_data_root=active)
    try:
        confirmed = recovery.status(SITE, MODE, run)
        assert confirmed.state == "FAILED" and confirmed.progress is None
        pin = recovery.pin_terminal(V2, SITE, MODE, run)
    finally:
        assert recovery.close()
    monkeypatch.setattr(GroundRunRegistry, "__init__", deny)
    before = snapshot()
    saved = get(TestClient(app(ground_v2_terminal_reader=reader(pin))), run)
    assert saved.json() == confirmed.model_dump(mode="json")
    assert snapshot() == before
