"""Actual loopback H3C SSH session + finite Raw-first FIT-AP collection."""

from dataclasses import replace
import socket
from threading import Event, Thread
from time import monotonic

import paramiko
import pytest

from netconsole.application.rail_transit import v2_fit_ap_host_session as host
from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_fit_ap_optical import native_optics  # noqa: F401
from test_v2_product_fit_ap_optical_approval import optical_product_child, protected_optical  # noqa: F401

_USER, _PASSWORD = "synthetic-operator", "synthetic-ephemeral-password"
_PROMPT = b"<LAB-FITAP>"
_DIAG = (
    b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
    b"Current diagnostic parameters:\r\n"
    b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
    b"43       3.31       6.10     -7.55         -6.09\r\n"
)


class _ComwareSimulator(paramiko.ServerInterface):
    def __init__(self, authentication=None):
        self.shell = Event()
        self.authentication = [] if authentication is None else authentication

    def check_auth_password(self, username, password):
        self.authentication.append((username, password))
        return paramiko.AUTH_SUCCESSFUL if (username, password) == (_USER, _PASSWORD) else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes):
        return True

    def check_channel_shell_request(self, channel):
        self.shell.set()
        return True


@pytest.fixture
def simulator_identity():
    return paramiko.RSAKey.generate(1024), []


@pytest.fixture
def simulator(request, simulator_identity):
    zte = getattr(request, "param", None) == "ZTE"
    if zte:
        from test_v2_persistent_switch_ports import _zte_outputs
        replies = {key.encode(): value.encode() for key, value in _zte_outputs().items()}
    else:
        replies = {b"display transceiver diagnosis interface": _DIAG}
    prompt = b"ZXR10#" if zte else _PROMPT
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
    except OSError:
        listener.close()
        pytest.skip("local isolated SSH loopback unavailable")
    listener.settimeout(5)
    port = listener.getsockname()[1]
    commands, failures = [], []
    key, authentication = simulator_identity
    server = _ComwareSimulator(authentication)
    finished = Event()

    def run():
        transport = None
        try:
            conn, addr = listener.accept()
            assert addr[0] == "127.0.0.1"
            transport = paramiko.Transport(conn)
            transport.add_server_key(key)
            transport.start_server(server=server)
            channel = transport.accept(4)
            if channel is None:
                return
            assert server.shell.wait(3)
            channel.settimeout(1)
            channel.sendall(prompt)
            pending = b""
            while transport.is_active():
                try:
                    payload = channel.recv(4096)
                except socket.timeout:
                    continue
                if not payload:
                    break
                pending += payload.replace(b"\r", b"\n")
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    command = line.strip()
                    if not command:
                        channel.sendall(b"\r\n" + prompt)
                        continue
                    commands.append(command)
                    if command in replies:
                        response = replies[command]
                    elif command == (b"terminal length 0" if zte else b"screen-length disable"):
                        response = b""
                    elif command in (b"quit", b"exit"):
                        return
                    else:
                        response = b"% Unrecognized command.\r\n"
                    channel.sendall(command + b"\r\n" + response + prompt)
        except (EOFError, OSError, paramiko.SSHException):
            # An independently aborted setup closes this synthetic connection.
            pass
        except BaseException as exc:
            failures.append(exc)
        finally:
            if transport is not None:
                transport.close()
            listener.close()
            finished.set()

    thread = Thread(target=run, name="synthetic-comware", daemon=True)
    thread.start()
    try:
        yield port, commands, finished
    finally:
        listener.close()
        thread.join(6)
        assert not thread.is_alive() and not failures


@pytest.fixture
def loopback_slot(native_optics, monkeypatch):  # noqa: F811
    site, prepare, raw = native_optics
    initial = prepare(100)
    old = initial.target.request
    address_id = site.register_management_address(old.fit_ap_id, old.role, "127.0.0.1")
    request = replace(old, address_id=address_id)
    target = replace(initial.target, request=request, approved_address="127.0.0.1")
    slot = optical.ApprovedFitApOpticalSlot(
        target, replace(initial.capture, target=request), initial.dynamic_file_id,
        initial.raw_directory_id, initial.raw_file_id, initial.receipt_file_id, initial.static_file_id,
    )
    raw.write_bytes(b"")
    raw.with_suffix(".receipt").write_bytes(b"")
    original = optical._publish_approved_empty_pair
    monkeypatch.setattr(optical, "_publish_approved_empty_pair", lambda *args, **kw: original(
        *args, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    monkeypatch.setattr(optical, "time_ns", lambda: 101)
    monkeypatch.setattr(host, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(host, "_reserve_persistent_v2_collector", optical._reserve_persistent_v2_collector)
    return site, slot, raw


def test_actual_netmiko_comware_host_session_raw_projection_and_close(loopback_slot, simulator):
    from netmiko import ConnectHandler
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current

    site, slot, raw = loopback_slot
    port, commands, finished = simulator
    budget, stop = ResourceBudget(), Event()
    credential = host.HostFitApSshCredential(slot.target, port, _USER, _PASSWORD)
    assert _PASSWORD not in repr(credential)
    calls = []
    actual_handles = []

    def credentials(target):
        assert target == slot.target
        calls.append("credential")
        return credential

    def connector(**params):
        assert params["device_type"] == "hp_comware" and params["host"] == "127.0.0.1"
        assert params["port"] == port and params["auto_connect"] is False
        assert params["session_log"] is None and params["allow_agent"] is False and params["use_keys"] is False
        assert params["conn_timeout"] == 5 and params["auth_timeout"] == 8 and params["banner_timeout"] == 8
        calls.append("netmiko")
        connection = ConnectHandler(**params)
        actual_handles.append(params["sock"])
        return connection

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    with host.open_native_fit_ap_ssh_session(
        slot, credential_provider=credentials, budget=budget, sample=sample, stop=stop, connector=connector,
    ) as session:
        actual_handles.extend((session.remote_conn, session.remote_conn.transport))
        witness, count = optical.run_native_fit_ap_optical(
            slot, collect=fit_ap.ApprovedH3cFitApOpticalCollector(slot.target, session),
            budget=budget, sample=sample, stop=stop,
        )
        assert count == 1 and witness.capture == slot.capture
    assert calls == ["credential", "netmiko"]
    owned, channel, transport = actual_handles
    assert owned.fileno() == -1 and channel.closed and not transport.is_active() and not transport.is_alive()
    assert finished.wait(3)
    assert b"screen-length disable" in commands
    assert commands.count(b"display transceiver diagnosis interface") == 1
    assert b"GigabitEthernet1/0/2" in raw.read_bytes()
    request = slot.capture.target
    rows, cursor = read_fit_ap_optical_current(
        _ReadOnlySite(site.directory, site.site_id, Event()), fit_ap_id=request.fit_ap_id,
        address_id=request.address_id, after="", limit=5,
    )
    assert cursor is None and len(rows) == 1 and rows[0][4:] == (101, -7.55, -6.09, "unknown", "unknown")


@pytest.mark.parametrize("case", ["stop", "pressure", "stale", "wrong_credential"])
def test_session_denies_before_any_socket_for_unapproved_target(loopback_slot, monkeypatch, case):
    site, slot, _ = loopback_slot
    budget, stop = ResourceBudget(), Event()
    if case == "stop":
        stop.set()
    if case == "stale":
        site.enroll_source_generation(slot.capture.target.target.source_id)
    called = []
    monkeypatch.setattr(host.socket, "create_connection", lambda *_a, **_kw: pytest.fail("unapproved socket"))
    target = replace(slot.target, approved_address="192.0.2.99") if case == "wrong_credential" else slot.target

    def credentials(scope):
        assert scope == slot.target
        called.append(scope)
        return host.HostFitApSshCredential(target, 2201, _USER, _PASSWORD)

    with pytest.raises((InterruptedError, RuntimeError, PermissionError)), host.open_native_fit_ap_ssh_session(
        slot, credential_provider=credentials, budget=budget, stop=stop,
        sample=lambda: ResourceSample(budget.disk_reserve_bytes if case == "pressure" else budget.disk_soft_bytes+1),
    ):
        pytest.fail("session was admitted")
    assert len(called) == (1 if case == "wrong_credential" else 0)


def test_actual_ssh_rejected_auth_closes_owned_socket_and_hides_secret(loopback_slot, simulator):
    from netmiko import ConnectHandler

    _, slot, _ = loopback_slot
    port, commands, finished = simulator
    budget, stop = ResourceBudget(), Event()
    owned = []

    def connector(**params):
        owned.append(params["sock"])
        return ConnectHandler(**params)

    start = monotonic()
    with pytest.raises(ConnectionError, match="SSH setup unavailable") as failure, host.open_native_fit_ap_ssh_session(
        slot, credential_provider=lambda scope: host.HostFitApSshCredential(scope, port, _USER, "bad-fixture-password"),
        budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes+1), stop=stop, connector=connector,
    ):
        pytest.fail("wrong credential connected")
    assert monotonic() - start < 15
    assert "bad-fixture-password" not in str(failure.value)
    assert len(owned) == 1 and owned[0].fileno() == -1 and not commands and finished.wait(3)


@pytest.mark.parametrize("mode", ["cancel", "deadline"])
def test_actual_connect_setup_watchdog_closes_only_owned_loopback_socket(loopback_slot, monkeypatch, mode):
    from netmiko import ConnectHandler

    _, slot, _ = loopback_slot
    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
    except OSError:
        listener.close()
        pytest.skip("local isolated SSH loopback unavailable")
    listener.settimeout(3)
    port = listener.getsockname()[1]
    stop, finished = Event(), Event()
    budget = ResourceBudget()
    owned, failures = [], []
    if mode == "deadline":
        monkeypatch.setattr(host, "_SETUP_SECONDS", 0.25)

    def stalled_server():
        try:
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(3)
                assert conn.recv(4096).startswith(b"SSH-")
                if mode == "cancel":
                    stop.set()
                # Withhold server banner; the watch closes the exact client FD.
                while conn.recv(4096):
                    pass
        except BaseException as exc:
            failures.append(exc)
        finally:
            finished.set()
            listener.close()

    worker = Thread(target=stalled_server, daemon=True)
    worker.start()

    def connector(**params):
        owned.append(params["sock"])
        return ConnectHandler(**params)

    started = monotonic()
    try:
        with pytest.raises(InterruptedError if mode == "cancel" else TimeoutError), host.open_native_fit_ap_ssh_session(
            slot, credential_provider=lambda scope: host.HostFitApSshCredential(scope, port, _USER, _PASSWORD),
            budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes+1), stop=stop, connector=connector,
        ):
            pytest.fail("stalled handshake became a session")
        assert monotonic() - started < 4
        assert len(owned) == 1 and owned[0].fileno() == -1 and finished.wait(3)
    finally:
        listener.close()
        worker.join(4)
    assert not worker.is_alive() and not failures


def test_actual_product_child_post_owns_ephemeral_comware_session(optical_product_child, simulator, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    from netconsole.backend import v2_product_fit_ap_optical_approval as product

    f, exercise = optical_product_child
    port, commands, finished = simulator
    id_ = f.site.register_management_address(f.slot.target.request.fit_ap_id, f.slot.target.request.role, "127.0.0.1")
    f.params["address_id"] = str(id_)
    f.grant_path.write_bytes(product._canonical(f.record | {"address_id": id_, "address": "127.0.0.1"}))
    monkeypatch.setattr(host, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(host, "_reserve_persistent_v2_collector", optical._reserve_persistent_v2_collector)
    calls = []

    def credentials(scope):
        assert scope.approved_address == "127.0.0.1" and f.proof.exists()
        calls.append(scope)
        return host.HostFitApSshCredential(scope, port, _USER, _PASSWORD)

    def callback(app, kwargs):
        owner = kwargs["fit_ap_optical_owner"]
        assert type(owner) is product.ProductFitApOpticalOwner
        assert not calls and not f.proof.exists()
        with TestClient(app) as client:
            headers = {"x-netconsole-session": "b"*32}
            path = "/api/v2/integer/catalog/fit-ap-optical"
            assert client.post(path+"/collect", params=f.params, headers=headers, json={"password": "bad"}).status_code == 400
            assert not calls and not f.proof.exists()
            result = client.post(path+"/collect", params=f.params, headers=headers)
            assert result.status_code == 200 and result.json()["status"] == "observed", result.text
            read = client.get(path, params=f.params, headers=headers)
            assert read.status_code == 200 and read.json()["items"][0]["rx_dbm"] == -7.55
        app.state.request_quick_ping_shutdown()
        assert owner.shutdown_drained and app.state.probe_owned_shutdown() == "closed" and finished.wait(3)

    exercise(callback, with_session=False, credential_provider=credentials)
    assert len(calls) == 1 and commands.count(b"display transceiver diagnosis interface") == 1
    assert b"GigabitEthernet1/0/2" in f.raw.read_bytes()


def test_product_child_never_reads_credential_without_native_launch(optical_product_child):  # noqa: F811
    from fastapi.testclient import TestClient

    f, exercise = optical_product_child

    def callback(app, kwargs):
        assert "fit_ap_optical_owner" not in kwargs
        with TestClient(app) as client:
            response = client.post(
                "/api/v2/integer/catalog/fit-ap-optical/collect",
                params=f.params, headers={"x-netconsole-session": "b"*32},
            )
            assert response.status_code == 403

    exercise(callback, with_session=False, native_launch=False,
             credential_provider=lambda *_a: pytest.fail("unauthorized credential lookup"))
    assert not f.proof.exists()


def test_credential_provider_failure_does_not_export_secret_or_open_socket(loopback_slot, monkeypatch):
    _, slot, _ = loopback_slot
    budget = ResourceBudget()
    monkeypatch.setattr(host.socket, "create_connection", lambda *_a, **_kw: pytest.fail("unapproved socket"))

    def credentials(_scope):
        raise RuntimeError(_PASSWORD)

    with pytest.raises(PermissionError, match="credential unavailable") as failure, host.open_native_fit_ap_ssh_session(
        slot, credential_provider=credentials, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes+1),
        stop=Event(),
    ):
        pytest.fail("failed credential provider became a session")
    assert _PASSWORD not in str(failure.value)


def _private_wire(f, port):
    return {
        k: f.record[k] for k in (
            "launch_id", "site_id", "ac_id", "fit_ap_id", "address_id", "role", "address",
            "source_id", "generation_id", "controller_local_id", "target_local_id",
        )
    } | {"site_id": int(f.record["site_id"]), "port": port, "username": _USER, "password": _PASSWORD}


def test_first_party_private_pipe_product_child_uses_exact_h3c_credential(
    optical_product_child, simulator, monkeypatch, caplog,  # noqa: F811
):
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_product_fit_ap_optical_approval as product

    f, exercise = optical_product_child
    port, commands, finished = simulator
    id_ = f.site.register_management_address(f.slot.target.request.fit_ap_id, f.slot.target.request.role, "127.0.0.1")
    f.params["address_id"] = str(id_)
    f.record.update(address_id=id_, address="127.0.0.1")
    f.grant_path.write_bytes(product._canonical(f.record))
    monkeypatch.setattr(host, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(host, "_reserve_persistent_v2_collector", optical._reserve_persistent_v2_collector)

    def callback(app, kwargs):
        owner = kwargs["fit_ap_optical_owner"]
        assert not f.proof.exists()
        with TestClient(app) as client:
            headers = {"x-netconsole-session": "b"*32}
            path = "/api/v2/integer/catalog/fit-ap-optical"
            result = client.post(path+"/collect", params=f.params, headers=headers)
            assert result.status_code == 200 and result.json()["status"] == "observed", result.text
            read = client.get(path, params=f.params, headers=headers)
            assert read.status_code == 200 and read.json()["items"][0]["rx_dbm"] == -7.55
            assert client.post(path+"/collect", params=f.params, headers=headers).status_code == 403
            assert _PASSWORD not in result.text + read.text
        app.state.request_quick_ping_shutdown()
        assert owner.shutdown_drained and app.state.probe_owned_shutdown() == "closed" and finished.wait(3)

    exercise(callback, with_session=False, private_wire=_private_wire(f, port))
    assert commands.count(b"display transceiver diagnosis interface") == 1
    assert b"GigabitEthernet1/0/2" in f.raw.read_bytes()
    assert _PASSWORD not in caplog.text
    assert _PASSWORD.encode() not in f.raw.read_bytes() + f.proof.read_bytes()


@pytest.mark.parametrize("case", ["no_launch", "wrong_launch", "wrong_role", "wrong_generation", "wrong_address_id"])
def test_private_pipe_cannot_mint_scope(optical_product_child, case, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    f, exercise = optical_product_child
    wire = _private_wire(f, 22)
    if case != "no_launch":
        key, value = {
            "wrong_launch": ("launch_id", "c"*32), "wrong_role": ("role", "BACKUP"),
            "wrong_generation": ("generation_id", 999), "wrong_address_id": ("address_id", 999),
        }[case]
        wire[key] = value
    monkeypatch.setattr(host, "_open_direct", lambda *_a, **_kw: pytest.fail("scope mismatch opened SSH"))

    def callback(app, kwargs):
        assert "fit_ap_optical_owner" not in kwargs
        with TestClient(app) as client:
            response = client.post(
                "/api/v2/integer/catalog/fit-ap-optical/collect",
                params=f.params, headers={"x-netconsole-session": "b"*32},
            )
            assert response.status_code == 403

    exercise(callback, with_session=False, native_launch=case != "no_launch", private_wire=wire)
    assert not f.proof.exists()


def test_private_pipe_credential_is_single_use_and_hidden(loopback_slot):
    from netconsole.backend.v2_product_fit_ap_credentials import PrivateFitApCredential

    _, slot, _ = loopback_slot
    request = slot.target.request
    credential = PrivateFitApCredential("a"*32, (
        request.site_id, request.ac_id, request.fit_ap_id, request.address_id, request.role,
        slot.target.approved_address, request.target.source_id, request.target.generation_id,
        request.controller.local_device_id, request.target.local_device_id,
    ), 22, (_USER, _PASSWORD))
    assert _PASSWORD not in repr(credential)
    assert credential(slot.target).password == _PASSWORD
    with pytest.raises(PermissionError, match="unavailable"):
        credential(slot.target)


def test_private_prompt_separate_approval_no_capture_until_explicit_post(
    optical_product_child, simulator, monkeypatch,  # noqa: F811
):
    from io import StringIO
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_product_fit_ap_optical_approval as product
    from netconsole.backend import v2_persistent_catalog_child as child

    f, exercise = optical_product_child
    port, commands, finished = simulator
    id_ = f.site.register_management_address(f.slot.target.request.fit_ap_id, f.slot.target.request.role, "127.0.0.1")
    f.params["address_id"] = str(id_)
    f.record.update(address_id=id_, address="127.0.0.1")
    f.grant_path.write_bytes(product._canonical(f.record))
    monkeypatch.setattr(host, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(host, "_reserve_persistent_v2_collector", optical._reserve_persistent_v2_collector)

    def callback(app, kwargs):
        owner = kwargs["fit_ap_optical_owner"]
        pending = owner._credential_provider
        assert not pending.ready
        output = StringIO()
        scope = pending.scope

        def provide(scope, *, running=True):
            command = {"command": "provide-fit-ap-credential", "request_id": "a"*32, "scope": scope,
                       "port": port, "username": _USER, "password": _PASSWORD}
            assert child._fit_ap_credential_command(
                command, pending=pending, owner=owner, selection=f.selection, receipt=f.receipt,
                launch_id=f.record["launch_id"], running=lambda: running, output=output,
            )
            assert not command
            assert _PASSWORD not in output.getvalue()

        with TestClient(app) as client:
            route = "/api/v2/integer/catalog/fit-ap-optical"
            headers = {"x-netconsole-session": "b"*32}
            assert client.post(route+"/collect", params=f.params, headers=headers).status_code == 403
            assert not f.proof.exists() and not commands
            provide(scope | {"role": "BACKUP"})
            provide(scope, running=False)
            assert not pending.ready and not commands
            provide(scope)
            assert pending.ready and not f.proof.exists() and not commands
            assert '"status":"accepted"' in output.getvalue()
            # The ordinary authenticated renderer cannot start a staged prompt.
            assert client.post(route+"/collect", params=f.params, headers=headers).status_code == 403
            assert pending.ready and not f.proof.exists()
            response = client.post(route+"/collect", params=f.params, headers=headers | {"x-netconsole-optical-request": "a"*32})
            assert response.status_code == 200, response.text
            assert not pending.ready
            provide(scope)
            assert output.getvalue().endswith('"status":"failed"}\n')
        app.state.request_quick_ping_shutdown()
        assert app.state.probe_owned_shutdown() == "closed" and finished.wait(3)

    exercise(callback, with_session=False, prompt_mode=True)
    assert commands.count(b"display transceiver diagnosis interface") == 1


def test_pending_credential_discard_invalidates_current_and_future_submission(loopback_slot):
    from netconsole.backend.v2_product_fit_ap_credentials import PendingFitApCredential

    _, slot, _ = loopback_slot
    pending = PendingFitApCredential("a"*32, slot.target)
    scope = pending.scope
    pending.supply(scope, 22, _USER, _PASSWORD, "a"*32)
    assert pending.ready
    pending.discard()
    assert not pending.ready
    with pytest.raises(PermissionError):
        pending.supply(scope, 22, _USER, _PASSWORD, "a"*32)
    with pytest.raises(PermissionError):
        pending(slot.target)


def test_unconfirmed_close_retains_exact_handles_without_session_or_reconnect():
    owned, peer = socket.socketpair()
    exited = Event()
    class DelayedTransport:
        def is_active(self):
            return not exited.is_set()
        def is_alive(self):
            return not exited.is_set()
        def close(self):
            pass
        def join(self, timeout):
            assert timeout > 0
    transport = DelayedTransport()
    class Channel:
        closed = False
        def close(self):
            self.closed = True
    channel = Channel()
    channel.transport = transport
    class Session:
        remote_conn = channel
        remote_conn_pre = None
        def disconnect(self):
            self.remote_conn = None
    session = Session()
    try:
        with pytest.raises(host.HostFitApSshCloseUnconfirmed) as exc:
            host._close_owned(session,owned)
        assert owned.fileno() == -1 and session.remote_conn is None and channel.closed
        retry = exc.value.take_exit_probe()
        assert retry is not None and exc.value.take_exit_probe() is None
        assert not retry()
        exited.set()
        assert retry() and retry()
    finally:
        owned.close()
        peer.close()


@pytest.mark.parametrize("simulator", ["ZTE"], indirect=True)
def test_actual_zte_netmiko_transport_uses_explicit_vendor_and_closes(simulator, monkeypatch):
    from types import SimpleNamespace
    from netmiko import ConnectHandler
    from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
    from netconsole.services.netmiko_params import ZTE_NETMIKO_DEVICE_TYPE
    port, commands, finished = simulator
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = ports.IntegerSwitchPortCapture(8, 1, 1, 11, 21, "127.0.0.1", "ZTE")
    credential = SimpleNamespace(port=port, username=_USER, password=_PASSWORD)
    def connect(**kwargs):
        assert kwargs["device_type"] == ZTE_NETMIKO_DEVICE_TYPE and kwargs["encoding"] == "utf-8"
        return ConnectHandler(**kwargs)
    stop = Event()
    session, owned = host._open_direct("127.0.0.1", credential, stop, connector=connect, device_type=ZTE_NETMIKO_DEVICE_TYPE)
    try:
        session.clear_buffer(backoff=False)
        capture = ports.capture_h3c_switch_ports(target, session=session, budget=ResourceBudget(),
            sample=lambda: ResourceSample(disk_free_bytes=1<<40), stop=stop)
        assert capture.ports and capture.target.vendor == "ZTE"
    finally:
        host._close_owned(session, owned)
    assert finished.wait(4)
    assert [cmd.decode() for cmd in commands if cmd.startswith(b"show ")] == list(ports._ZTE_COMMANDS)
    assert not any(cmd.startswith(b"display ") or cmd.startswith(b"enable") for cmd in commands)
