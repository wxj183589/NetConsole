from __future__ import annotations

import socket
import threading
import time

import paramiko
import pytest

from netconsole.core.paths import PathResolver
from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.netmiko_connection import ConnectionTarget
from netconsole.services.site_manager import SiteManager
from netconsole.services.terminal_transports import (
    SshInteractiveTransport,
    TelnetInteractiveTransport,
)
from netconsole.services.terminal_workspace import TerminalSessionManager


class _CaptureSocket:
    def __init__(self) -> None:
        self.sent: list[bytes] = []

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)


def _wait_for_output(transport, needle: str, *, timeout: float = 3.0) -> str:
    deadline = time.monotonic() + timeout
    output = ""
    while time.monotonic() < deadline:
        output += transport.read()
        if needle in output:
            return output
        time.sleep(0.01)
    raise AssertionError(f"terminal output did not contain {needle!r}: {output!r}")


def _transport(tmp_path) -> tuple[TelnetInteractiveTransport, _CaptureSocket]:
    target = ConnectionTarget(
        protocol="Telnet",
        device_type="hp_comware_telnet",
        host="127.0.0.1",
        port=23,
        username="operator",
        password="secret",
    )
    transport = TelnetInteractiveTransport(
        PathResolver(data_root=tmp_path / "data"),
        target,
        site_id="test-site",
    )
    capture = _CaptureSocket()
    transport._socket = capture
    return transport, capture


def test_telnet_iac_negotiation_survives_recv_fragmentation(tmp_path) -> None:
    transport, capture = _transport(tmp_path)

    assert transport._process_iac(b"hello\xff") == b"hello"
    assert transport._process_iac(bytes((transport.DO,))) == b""
    assert transport._process_iac(bytes((transport.NAWS,)) + b"world") == b"world"

    assert capture.sent[0] == bytes((transport.IAC, transport.WILL, transport.NAWS))
    assert capture.sent[1].startswith(bytes((transport.IAC, transport.SB, transport.NAWS)))


def test_telnet_ttype_subnegotiation_survives_recv_fragmentation(tmp_path) -> None:
    transport, capture = _transport(tmp_path)

    first = bytes((transport.IAC, transport.SB, transport.TTYPE))
    second = bytes((transport.SEND, transport.IAC))
    third = bytes((transport.SE,)) + b"prompt>"

    assert transport._process_iac(first) == b""
    assert transport._process_iac(second) == b""
    assert transport._process_iac(third) == b"prompt>"
    assert capture.sent == [
        bytes((transport.IAC, transport.SB, transport.TTYPE, transport.IS))
        + b"xterm-256color"
        + bytes((transport.IAC, transport.SE))
    ]


def test_telnet_backspace_wire_contract_accepts_bs_and_del(tmp_path) -> None:
    transport, capture = _transport(tmp_path)

    transport.write_input("\x7f", input_key="Backspace")
    transport.write_input("\x08")

    assert capture.sent == [b"\x08", b"\x08"]


def test_ssh_backspace_wire_contract_is_unchanged() -> None:
    class Channel:
        def __init__(self) -> None:
            self.sent: list[bytes] = []

        def sendall(self, data: bytes) -> None:
            self.sent.append(data)

    channel = Channel()
    transport = object.__new__(SshInteractiveTransport)
    transport._channel = channel
    transport.encoding = "utf-8"

    transport.write_input("\x7f", input_key="Backspace")

    assert channel.sent == [b"\x7f"]


class _SshServer(paramiko.ServerInterface):
    def __init__(self) -> None:
        self.shell_requested = threading.Event()
        self.resize_requests: list[tuple[int, int]] = []
        self.keepalive_received = threading.Event()

    def check_global_request(self, kind: str, message) -> bool:
        if kind == "keepalive@openssh.com":
            self.keepalive_received.set()
        return False

    def check_auth_password(self, username: str, password: str) -> int:
        return (
            paramiko.AUTH_SUCCESSFUL
            if (username, password) == ("operator", "secret")
            else paramiko.AUTH_FAILED
        )

    def get_allowed_auths(self, username: str) -> str:
        return "password"

    def check_channel_request(self, kind: str, chanid: int) -> int:
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(
        self,
        channel,
        term: bytes,
        width: int,
        height: int,
        pixelwidth: int,
        pixelheight: int,
        modes: bytes,
    ) -> bool:
        self.resize_requests.append((width, height))
        return True

    def check_channel_window_change_request(
        self,
        channel,
        width: int,
        height: int,
        pixelwidth: int,
        pixelheight: int,
    ) -> bool:
        self.resize_requests.append((width, height))
        return True

    def check_channel_shell_request(self, channel) -> bool:
        self.shell_requested.set()
        return True


def _start_ssh_server() -> tuple[int, _SshServer, list[bytes], threading.Thread]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = int(listener.getsockname()[1])
    server = _SshServer()
    received: list[bytes] = []

    def run() -> None:
        client, _address = listener.accept()
        transport = paramiko.Transport(client)
        transport.add_server_key(paramiko.RSAKey.generate(1024))
        try:
            transport.start_server(server=server)
            channel = transport.accept(3)
            assert channel is not None
            assert server.shell_requested.wait(3)
            channel.send(b"\x1b[32mLAB-SW\x1b[0m\r\n<LAB-SW>")
            while transport.is_active():
                data = channel.recv(4096)
                if not data:
                    break
                received.append(data)
                channel.send(data + b"<LAB-SW>")
        finally:
            transport.close()
            listener.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return port, server, received, thread


def test_ssh_transport_uses_real_interactive_shell_and_pty(tmp_path) -> None:
    port, server, received, thread = _start_ssh_server()
    paths = PathResolver(
        app_root=tmp_path / "app",
        data_root=tmp_path / "data",
        runtime_root=tmp_path / "runtime",
    )
    SiteManager(paths).create_site("terminal-ssh", display_name="Terminal SSH")
    device = DeviceRepository(Database(paths.site_db_path("terminal-ssh"))).create(
        Device(
            device_uuid="11111111-1111-4111-8111-111111111111",
            name="LAB-SW",
            primary_address="127.0.0.1",
            ssh_enabled=1,
            ssh_username="operator",
            ssh_password="secret",
        )
    )
    target = ConnectionTarget(
        protocol="SSH",
        device_type="hp_comware",
        host="127.0.0.1",
        port=port,
        username="operator",
        password="secret",
    )
    transport = SshInteractiveTransport(
        paths,
        device,
        target,
        site_name="terminal-ssh",
        site_id="terminal-ssh",
    )

    transport.connect(132, 40)
    assert "\x1b[32mLAB-SW\x1b[0m\r\n" in _wait_for_output(transport, "<LAB-SW>")
    transport._last_activity -= 31
    transport.read()
    assert server.keepalive_received.wait(2)
    transport.write("system-view\r")
    transport.write("\x03")
    echoed = _wait_for_output(transport, "\x03")
    assert "system-view\r" in echoed.replace("<LAB-SW>", "")
    transport.resize(160, 48)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and (160, 48) not in server.resize_requests:
        time.sleep(0.01)
    transport.close()
    thread.join(timeout=3)

    assert b"".join(received) == b"system-view\r\x03"
    assert server.resize_requests[0] == (132, 40)
    assert (160, 48) in server.resize_requests


def _start_telnet_server(*, password_only: bool = False) -> tuple[int, list[bytes], threading.Thread]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = int(listener.getsockname()[1])
    received: list[bytes] = []

    def recv_until(client: socket.socket, needle: bytes) -> bytes:
        data = b""
        while needle not in data:
            chunk = client.recv(4096)
            if not chunk:
                break
            data += chunk
        return data

    def run() -> None:
        client, _address = listener.accept()
        client.settimeout(3)
        try:
            client.sendall(bytes((255,)))
            client.sendall(bytes((253, 24)))
            if not password_only:
                client.sendall(b"login: ")
                received.append(recv_until(client, b"operator\r\n"))
            client.sendall(b"Password: ")
            received.append(recv_until(client, b"secret\r\n"))
            client.sendall(b"\r\n<LAB-TELNET>")
            received.append(recv_until(client, b"system-view\r\n"))
            client.sendall(b"system-view\r\n[LAB-TELNET]")
            received.append(recv_until(client, b"\x03"))
        finally:
            client.close()
            listener.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return port, received, thread


def test_telnet_transport_uses_real_iac_login_and_interactive_stream(tmp_path, monkeypatch) -> None:
    port, received, thread = _start_telnet_server()
    paths = PathResolver(
        app_root=tmp_path / "app",
        data_root=tmp_path / "data",
        runtime_root=tmp_path / "runtime",
    )
    SiteManager(paths).create_site("terminal-telnet", display_name="Terminal Telnet")
    monkeypatch.setattr(
        "netconsole.services.terminal_transports.SiteSSHRelayService.open_target_channel",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("Telnet must not use the SSH jump-host channel")
        ),
    )
    target = ConnectionTarget(
        protocol="Telnet",
        device_type="hp_comware_telnet",
        host="127.0.0.1",
        port=port,
        username="operator",
        password="secret",
    )
    transport = TelnetInteractiveTransport(paths, target, site_id="terminal-telnet")

    transport.connect(120, 32)
    assert "<LAB-TELNET>" in _wait_for_output(transport, "<LAB-TELNET>")
    transport.write("system-view\r")
    assert "[LAB-TELNET]" in _wait_for_output(transport, "[LAB-TELNET]")
    transport.write("\n中文\r\nnext\n\r")
    transport.write("\r\x03")
    thread.join(timeout=3)
    transport.close()

    assert b"operator\r\n" in received[0]
    assert b"secret\r\n" in received[1]
    assert received[2] == b"system-view\r\n"
    assert received[3] == "中文\r\nnext\r\n\r\n\r\n\x03".encode(target.encoding)


@pytest.mark.parametrize("username", ["", "configured-operator"])
def test_telnet_transport_logs_in_with_password_only(tmp_path, username: str) -> None:
    port, received, thread = _start_telnet_server(password_only=True)
    paths = PathResolver(data_root=tmp_path / "data")
    target = ConnectionTarget(
        protocol="Telnet", device_type="hp_comware_telnet", host="127.0.0.1",
        port=port, username=username, password="secret",
    )
    transport = TelnetInteractiveTransport(paths, target, site_id="test")
    try:
        transport.connect(120, 32)
        _wait_for_output(transport, "<LAB-TELNET>")
        transport.write("system-view\r")
        _wait_for_output(transport, "[LAB-TELNET]")
        transport.write("\x03")
        thread.join(timeout=3)
    finally:
        transport.close()
    assert not thread.is_alive()
    assert received == [b"\xff\xfb\x18secret\r\n", b"system-view\r\n", b"\x03"]


def test_telnet_transport_closes_socket_when_peer_disconnects(tmp_path) -> None:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = int(listener.getsockname()[1])

    def disconnect_after_login() -> None:
        client, _address = listener.accept()
        client.settimeout(3)
        try:
            client.sendall(b"login: ")
            assert b"operator\r\n" in client.recv(128)
            client.sendall(b"Password: ")
            assert b"secret\r\n" in client.recv(128)
            client.sendall(b"<LAB-TELNET>")
        finally:
            client.close()
            listener.close()

    thread = threading.Thread(target=disconnect_after_login, daemon=True)
    thread.start()
    paths = PathResolver(data_root=tmp_path / "data")
    target = ConnectionTarget(
        protocol="Telnet",
        device_type="hp_comware_telnet",
        host="127.0.0.1",
        port=port,
        username="operator",
        password="secret",
    )
    transport = TelnetInteractiveTransport(paths, target, site_id="test")
    transport.connect(120, 32)
    thread.join(timeout=3)

    assert not thread.is_alive()
    assert "<LAB-TELNET>" in transport.read()
    with pytest.raises(ConnectionError, match="closed"):
        transport.read()

    sock = transport._socket
    transport.close()

    assert sock is not None and sock.fileno() == -1
    assert transport._socket is None


def test_telnet_login_prompt_timeout_closes_socket(tmp_path) -> None:
    class LoginTimeoutSocket:
        def __init__(self) -> None:
            self.closed = False
            self.sent: list[bytes] = []

        def setsockopt(self, _level: int, _option: int, _value: int) -> None:
            return None

        def settimeout(self, _timeout: float) -> None:
            return None

        def recv(self, _maximum: int) -> bytes:
            if not self.sent:
                return b"device banner without a login prompt"
            raise socket.timeout()

        def sendall(self, data: bytes) -> None:
            self.sent.append(data)

        def close(self) -> None:
            self.closed = True

        def shutdown(self, _how: int) -> None:
            return None

    client_socket = LoginTimeoutSocket()
    target = ConnectionTarget(
        protocol="Telnet",
        device_type="hp_comware_telnet",
        host="127.0.0.1",
        port=23,
        username="operator",
        password="secret",
    )
    transport = TelnetInteractiveTransport(
        PathResolver(data_root=tmp_path / "data"), target, site_id="test"
    )
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr("netconsole.services.terminal_transports.socket.create_connection", lambda *_args, **_kwargs: client_socket)
    started = time.monotonic()

    try:
        with pytest.raises(TimeoutError, match="login prompt timeout"):
            transport.connect(120, 32)
    finally:
        transport.close()
        monkeypatch.undo()

    assert 14 <= time.monotonic() - started < 16
    assert transport._socket is None
    assert client_socket.closed

def _wait_for(predicate, *, timeout: float = 4.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate()


def _loopback_listener() -> socket.socket:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    listener.settimeout(4)
    return listener


def _serve_loopback_shell(
    listener: socket.socket,
    protocol: str,
    received: list[bytes],
    close_shell: threading.Event,
    *,
    reject: bool = False,
) -> threading.Thread:
    key = paramiko.RSAKey.generate(1024) if protocol == "SSH" else None

    def run() -> None:
        with listener.accept()[0] as client:
            ssh = None
            try:
                if key is not None:
                    ssh = paramiko.Transport(client)
                    ssh.add_server_key(key)
                    server = _SshServer()
                    handshake = threading.Event()
                    ssh.start_server(event=handshake, server=server)
                    assert handshake.wait(3)
                    channel = ssh.accept(3)
                    if reject:
                        assert channel is None
                        return
                    assert channel is not None
                    assert server.shell_requested.wait(3)
                    peer = channel
                else:
                    client.settimeout(3)
                    client.sendall(b"login: ")
                    assert _recv_line(client) == b"operator\r\n"
                    client.sendall(b"Password: ")
                    password = _recv_line(client)
                    if reject:
                        assert password == b"wrong\r\n"
                        client.sendall(b"\r\nLogin incorrect\r\nUsername: ")
                        return
                    assert password == b"secret\r\n"
                    peer = client
                peer.sendall(b"<LAB>")
                peer.settimeout(0.1)
                while not close_shell.is_set():
                    try:
                        data = peer.recv(4096)
                    except socket.timeout:
                        continue
                    if not data:
                        return
                    received.append(data)
            finally:
                if ssh is not None:
                    ssh.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def _recv_line(client: socket.socket) -> bytes:
    data = bytearray()
    while not data.endswith(b"\r\n"):
        chunk = client.recv(1)
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data)


def _quick_loopback_session(manager, protocol: str, listener: socket.socket, *, secret="secret"):
    snapshot, _ticket = manager.create_quick_session(
        {
            "name": f"LAB-{protocol}",
            "protocol": protocol,
            "host": "127.0.0.1",
            "port": listener.getsockname()[1],
            "username": "operator",
        },
        password=secret,
    )
    return snapshot["session_id"]


@pytest.mark.parametrize("protocol", ["SSH", "TELNET"])
def test_loopback_auto_reconnect_uses_new_shell_without_replaying_commands(tmp_path, protocol) -> None:
    paths = PathResolver(data_root=tmp_path / "data")
    SiteManager(paths).create_site("terminal-loopback", display_name="Terminal Loopback")
    manager = TerminalSessionManager(paths)
    first_input, second_input = [], []
    drop_first, drop_second = threading.Event(), threading.Event()
    with _loopback_listener() as listener:
        first = _serve_loopback_shell(listener, protocol, first_input, drop_first)
        second = None
        try:
            session_id = _quick_loopback_session(manager, protocol, listener)
            runtime = manager.get_runtime(session_id)
            _wait_for(lambda: runtime.snapshot.state == "RUNNING" and runtime.display_backlog_chars > 0)
            worker = runtime.thread
            manager.input(session_id, "first\r", connection_generation=1)
            _wait_for(lambda: b"first\r" in b"".join(first_input))
            drop_first.set()
            _wait_for(lambda: runtime.snapshot.connection_state == "RECONNECTING")
            assert runtime.snapshot.connection_generation == 1
            manager.resize(session_id, 160, 48)
            second = _serve_loopback_shell(listener, protocol, second_input, drop_second)
            _wait_for(lambda: runtime.snapshot.connection_generation == 2 and runtime.snapshot.state == "RUNNING")
            assert runtime.thread is worker and worker.is_alive()
            _wait_for(lambda: "".join(runtime.display_backlog).count("<LAB>") == 2)
            with pytest.raises(ValueError, match="旧输入"):
                manager.input(session_id, "stale\r", connection_generation=1)
            manager.input(session_id, "second\r", connection_generation=2)
            _wait_for(lambda: b"second\r" in b"".join(second_input))
            assert b"".join(second_input) in {b"second\r", b"second\r\n"}
            drop_second.set()
            _wait_for(lambda: runtime.snapshot.connection_state == "RECONNECTING")
            manager.close_session(session_id)
            _wait_for(lambda: not worker.is_alive())
            assert runtime.snapshot.connection_state == "MANUAL_DISCONNECT"
            assert runtime.snapshot.connection_generation == 2
        finally:
            manager.close()
            drop_first.set()
            drop_second.set()
            first.join(timeout=4)
            if second is not None:
                second.join(timeout=4)
        assert not first.is_alive()
        assert second is not None and not second.is_alive()


@pytest.mark.parametrize("protocol", ["SSH", "TELNET"])
def test_loopback_authentication_rejection_stops_worker(tmp_path, protocol) -> None:
    paths = PathResolver(data_root=tmp_path / "data")
    SiteManager(paths).create_site("terminal-loopback", display_name="Terminal Loopback")
    manager = TerminalSessionManager(paths)
    with _loopback_listener() as listener:
        server = _serve_loopback_shell(listener, protocol, [], threading.Event(), reject=True)
        try:
            session_id = _quick_loopback_session(manager, protocol, listener, secret="wrong")
            runtime = manager.get_runtime(session_id)
            _wait_for(lambda: runtime.snapshot.connection_state == "AUTH_FAILED")
            _wait_for(lambda: not runtime.thread.is_alive())
            assert runtime.snapshot.connection_generation == 0
            assert runtime.snapshot.error_code == "AUTHENTICATION_FAILED"
        finally:
            manager.close()
            server.join(timeout=4)
        assert not server.is_alive()


def test_ssh_shell_open_deadline_interrupts_pending_request(tmp_path, monkeypatch) -> None:
    target = ConnectionTarget(
        protocol="SSH", device_type="hp_comware", host="127.0.0.1",
        port=22, username="operator", password="secret",
    )
    transport = SshInteractiveTransport(
        PathResolver(data_root=tmp_path / "data"),
        Device(),
        target,
        site_name="test",
        site_id="test",
    )
    monkeypatch.setattr(transport, "SHELL_TIMEOUT_SECONDS", 0.1)

    class UnresponsiveShell:
        def invoke_shell(self, **_options):
            assert transport._interrupted.wait(2)
            raise EOFError

    with pytest.raises(TimeoutError, match="interactive shell setup"):
        transport._open_shell(UnresponsiveShell(), 120, 32)
