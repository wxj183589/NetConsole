"""Interactive SSH and Telnet I/O, including the V2 direct transports."""

from __future__ import annotations

import codecs
import os
import re
import socket
import struct
import threading
import time
from contextlib import ExitStack
from dataclasses import replace
from typing import Any

from netconsole.models.connection_target import ConnectionTarget
from netconsole.services.v2_native_ssh_budget import reserve_native_ssh_slot


KEEPALIVE_INTERVAL_SECONDS = 30
KEEPALIVE_COUNT_MAX = 3
_TELNET_AUTH_PROMPT = re.compile(r"(?i)(?:login|username|user\s*name|password)\s*[:：]\s*$")
_TELNET_AUTH_FAILURE = re.compile(
    r"(?i)(?:authentication failed|login incorrect|login failed|invalid password|"
    r"incorrect password|bad password|invalid credentials|access denied|"
    r"用户名或密码错误|密码错误|认证失败|登录失败)"
)
_TELNET_SHELL_PROMPT = re.compile(r"(?m)(?:<[^<>\r\n]+>|\[[^\[\]\r\n]+\]|[\w./()@~-]+[#$>])\s*$")


class TerminalAuthenticationError(RuntimeError):
    pass


def _enable_tcp_keepalive(sock: socket.socket) -> None:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for name, value in (
        ("TCP_KEEPIDLE", KEEPALIVE_INTERVAL_SECONDS),
        ("TCP_KEEPINTVL", KEEPALIVE_INTERVAL_SECONDS),
        ("TCP_KEEPCNT", KEEPALIVE_COUNT_MAX),
    ):
        option = getattr(socket, name, None)
        if option is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, option, value)
            except OSError:
                # The platform default still applies when these tuning knobs are unavailable.
                continue
    if os.name == "nt" and not hasattr(socket, "TCP_KEEPIDLE"):
        interval_ms = KEEPALIVE_INTERVAL_SECONDS * 1000
        try:
            sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, interval_ms, interval_ms))
        except OSError:
            pass


def _interrupt_socket(sock: Any) -> None:
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class _SshShellTransport:
    SHELL_TIMEOUT_SECONDS = 10

    def __init__(self, target: ConnectionTarget) -> None:
        self.target = target
        self.encoding = target.encoding or "utf-8"
        self._decoder = codecs.getincrementaldecoder(self.encoding)(errors="replace")
        self._stack = ExitStack()
        self._client = None
        self._channel = None
        self._relay_channel = None
        self._last_activity = time.monotonic()
        self._probe: threading.Thread | None = None
        self._probe_deadline = 0.0
        self._interrupted = threading.Event()
        self._direct_socket: socket.socket | None = None

    def _open_shell(self, client, cols: int, rows: int):
        timed_out = threading.Event()

        def interrupt_stalled_request() -> None:
            timed_out.set()
            self.interrupt()

        timeout = threading.Timer(self.SHELL_TIMEOUT_SECONDS, interrupt_stalled_request)
        timeout.daemon = True
        timeout.start()
        try:
            channel = client.invoke_shell(term="xterm-256color", width=int(cols), height=int(rows))
        except Exception as exc:
            if timed_out.is_set():
                raise TimeoutError("SSH interactive shell setup timeout") from exc
            raise
        finally:
            timeout.cancel()
            timeout.join()
        if timed_out.is_set():
            raise TimeoutError("SSH interactive shell setup timeout")
        return channel

    def read(self, maximum: int = 65536) -> str:
        if self._channel is None:
            raise RuntimeError("SSH shell is not connected")
        if not self._channel.recv_ready():
            if self._channel.closed or not self._channel.active:
                raise ConnectionError("SSH shell closed")
            self._check_keepalive()
            return ""
        data = self._channel.recv(maximum)
        if not data:
            raise ConnectionError("SSH shell closed")
        self._last_activity = time.monotonic()
        return self._decoder.decode(data, final=False)

    def _check_keepalive(self) -> None:
        now = time.monotonic()
        if self._probe is not None:
            if self._probe.is_alive():
                if now >= self._probe_deadline:
                    raise TimeoutError("SSH keepalive response timeout")
                return
            self._probe = None
            self._last_activity = now
        if now - self._last_activity < KEEPALIVE_INTERVAL_SECONDS:
            return
        transport = self._client.get_transport()

        def probe() -> None:
            # SSH request success and request failure both prove the peer is responsive.
            try:
                transport.global_request("keepalive@openssh.com", wait=True)
            except (EOFError, OSError):
                self.interrupt()

        self._probe_deadline = now + KEEPALIVE_INTERVAL_SECONDS * KEEPALIVE_COUNT_MAX
        self._probe = threading.Thread(target=probe, name="terminal-ssh-keepalive", daemon=True)
        self._probe.start()

    def write(self, data: str) -> None:
        if self._channel is None:
            raise RuntimeError("SSH shell is not connected")
        self._channel.sendall(str(data).encode(self.encoding, errors="replace"))

    def write_input(self, data: str, *, input_key: str = "") -> None:
        # SSH keeps the existing PTY byte contract. The remote shell remains
        # authoritative for line editing and echo, including its configured DEL.
        self.write(data)

    def resize(self, cols: int, rows: int) -> None:
        if self._channel is not None:
            self._channel.resize_pty(width=int(cols), height=int(rows))

    def interrupt(self) -> None:
        self._interrupted.set()
        _interrupt_socket(self._direct_socket)
        _interrupt_socket(self._relay_channel)

    def close(self) -> None:
        try:
            if self._channel is not None:
                self._channel.close()
            if self._client is not None:
                self._client.close()
            if self._relay_channel is not None:
                self._relay_channel.close()
            if self._direct_socket is not None:
                self._direct_socket.close()
            if self._probe is not None:
                self._probe.join(timeout=0.5)
        finally:
            self._stack.close()
            self._channel = self._client = self._relay_channel = self._direct_socket = self._probe = None


class NativeDirectSshInteractiveTransport(_SshShellTransport):
    """Selected native endpoint only; no legacy Device or path/trust store."""

    def __init__(self, target: ConnectionTarget) -> None:
        super().__init__(target)
        self._close_witness = None
        self._release_ssh_slot = None
        self._sftp = None

    def connect(self, cols: int, rows: int) -> None:
        import paramiko

        if self._release_ssh_slot is not None:
            raise RuntimeError("native SSH connection already reserved")

        try:
            # The private terminal command must remain responsive while a slot is held.
            self._release_ssh_slot = reserve_native_ssh_slot(self._interrupted, wait=False)
            client = self._client = paramiko.SSHClient()
            # Match native password-only Netmiko without importing a legacy trust store.
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            sock = socket.create_connection((self.target.host, int(self.target.port)), timeout=4)
            self._direct_socket = sock
            _enable_tcp_keepalive(sock)
            if self._interrupted.is_set():
                raise InterruptedError("native SSH connection cancelled")
            client.connect(
                hostname=self.target.host, port=int(self.target.port),
                username=self.target.username, password=self.target.password,
                timeout=10, banner_timeout=10, auth_timeout=10,
                look_for_keys=False, allow_agent=False, sock=sock,
            )
            if self._interrupted.is_set():
                raise InterruptedError("native SSH connection cancelled")
            self._channel = self._open_shell(client, cols, rows)
            self._channel.settimeout(0.0)
            self._last_activity = time.monotonic()
        except BaseException:
            self.close()
            raise
        finally:
            self.target = replace(self.target, username="", password="")

    def open_sftp_channel(self):
        if self._interrupted.is_set() or self._client is None:
            raise RuntimeError("native selected SSH connection not available")
        if self._sftp is None:
            timer = threading.Timer(10, self.interrupt)
            timer.daemon = True
            timer.start()
            try:
                self._sftp = self._client.open_sftp()
                self._sftp.get_channel().settimeout(10)
            finally:
                timer.cancel()
                timer.join()
        return self._sftp

    def close_sftp_channel(self):
        """Close only the idle file subsystem, preserving the interactive SSH shell."""
        sftp = self._sftp
        if sftp is None:
            return True
        channel = sftp.get_channel()
        try:
            sftp.close()
        except Exception:
            pass
        if not channel.closed:
            return False
        self._sftp = None
        return True

    def close(self) -> None:
        # Retain witnesses even if cleanup throws; a later retry cannot falsely
        # claim DRAINED merely because the generic transport reset its fields.
        if self._close_witness is None:
            sock, client, channel, probe = self._direct_socket, self._client, self._channel, self._probe
            transport = client.get_transport() if client is not None else None
            sftp = self._sftp
            sftp_channel = sftp.get_channel() if sftp is not None else None
            self._close_witness = (sock, client, channel, probe, transport, sftp, sftp_channel)
        sock, client, channel, probe, transport, sftp, sftp_channel = self._close_witness
        # Independently retry each close, then verify OS/library terminal state.
        _interrupt_socket(sock)
        for resource in (sock, sftp, sftp_channel, channel, client, transport):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    pass
        if transport is not None and transport.is_alive():
            transport.join(timeout=2)
        if probe is not None and probe.is_alive():
            probe.join(timeout=2)
        if (sock is not None and sock.fileno() != -1) or (channel is not None and not channel.closed) or (
            transport is not None and (transport.is_active() or transport.is_alive())
        ) or (probe is not None and probe.is_alive()) or (sftp_channel is not None and not sftp_channel.closed):
            raise RuntimeError("native SSH close unconfirmed")
        self._stack.close()
        self._channel = self._client = self._direct_socket = self._probe = self._sftp = None
        self._close_witness = None
        if self._release_ssh_slot is not None:
            self._release_ssh_slot()
            self._release_ssh_slot = None


class _DirectTelnetTransport:
    IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
    IS, SEND, ECHO, SGA, TTYPE, NAWS = 0, 1, 1, 3, 24, 31

    MAX_IAC_BUFFER = 65536

    def __init__(self, target: ConnectionTarget) -> None:
        self.target = target
        self.encoding = target.encoding or "utf-8"
        self._decoder = codecs.getincrementaldecoder(self.encoding)(errors="replace")
        self._stack = ExitStack()
        self._socket: Any | None = None
        self._application_buffer = bytearray()
        self._iac_buffer = bytearray()
        self._cols, self._rows = 120, 32
        self._previous_write_ended_with_cr = False
        self._auth_check_until = 0.0
        self._auth_visible = ""
        self._interrupted = threading.Event()

    def connect(self, cols: int, rows: int) -> None:
        self._cols, self._rows = int(cols), int(rows)
        # Telnet is an independent direct transport. Site SSH jump-host policy
        # applies only to SSH/SFTP and must never wrap the Telnet IAC channel.
        if self._interrupted.is_set():
            return
        sock = socket.create_connection((self.target.host, int(self.target.port)), timeout=4)
        self._socket = sock
        try:
            if self._interrupted.is_set():
                return
            _enable_tcp_keepalive(sock)
            sock.settimeout(0.2)
            self._login()
            sock.setblocking(False)
        except BaseException:
            self.close()
            raise

    def _login(self) -> None:
        deadline = time.monotonic() + 15
        username_sent = not bool(self.target.username)
        password_sent = not bool(self.target.password)
        visible = ""
        while time.monotonic() < deadline and not (username_sent and password_sent):
            try:
                chunk = self._require_socket().recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                raise ConnectionError("Telnet server closed during login")
            visible = (visible + self._process_iac(chunk).decode(self.encoding, errors="replace"))[-2048:]
            if _TELNET_AUTH_FAILURE.search(visible) or (
                username_sent and re.search(r"(?i)(?:login|username|user\s*name)\s*[:：]\s*$", visible)
            ):
                raise TerminalAuthenticationError("Telnet authentication rejected")
            if not username_sent and re.search(r"(?i)(login|username|user\s*name)\s*[:：]\s*$", visible):
                self._send_bytes((self.target.username + "\r\n").encode(self.encoding, errors="replace"))
                username_sent, visible = True, ""
            elif not password_sent and re.search(r"(?i)password\s*[:：]\s*$", visible):
                # Password-only Comware console access never prompts for a username.
                username_sent = True
                self._send_bytes((self.target.password + "\r\n").encode(self.encoding, errors="replace"))
                password_sent, visible = True, ""
                self._auth_check_until = time.monotonic() + 15
        if not (username_sent and password_sent):
            raise TimeoutError("Telnet login prompt timeout")
        if self._auth_check_until:
            self._read_login_reply()
        if visible:
            self._application_buffer.extend(visible.encode(self.encoding, errors="replace"))

    def _read_login_reply(self) -> None:
        # Give explicit rejections and repeated prompts a chance to arrive before
        # enabling terminal input. Some servers stay silent after a valid login.
        deadline = time.monotonic() + 1
        while self._auth_check_until and time.monotonic() < deadline:
            try:
                chunk = self._require_socket().recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                raise TerminalAuthenticationError("Telnet authentication could not be confirmed before EOF")
            data = self._process_iac(chunk)
            self._check_auth_output(self._decoder.decode(data, final=False))
            self._application_buffer.extend(data)
        self._decoder.reset()

    def read(self, maximum: int = 65536) -> str:
        if self._application_buffer:
            data = bytes(self._application_buffer[:maximum])
            del self._application_buffer[:maximum]
            return self._decoder.decode(data, final=False)
        try:
            chunk = self._require_socket().recv(maximum)
        except BlockingIOError:
            return ""
        if not chunk:
            raise ConnectionError("Telnet connection closed")
        output = self._decoder.decode(self._process_iac(chunk), final=False)
        self._check_auth_output(output)
        return output

    def _check_auth_output(self, output: str) -> None:
        if time.monotonic() < self._auth_check_until:
            self._auth_visible = (self._auth_visible + output)[-2048:]
            if _TELNET_AUTH_FAILURE.search(self._auth_visible) or _TELNET_AUTH_PROMPT.search(self._auth_visible):
                raise TerminalAuthenticationError("Telnet authentication rejected")
            if _TELNET_SHELL_PROMPT.search(self._auth_visible):
                self._auth_check_until = 0
                self._auth_visible = ""

    def write(self, data: str) -> None:
        self.write_input(data)

    def write_input(self, data: str, *, input_key: str = "") -> None:
        if not data:
            return
        # xterm sends DEL for the physical Backspace key. H3C Comware Telnet
        # line editors accept BS consistently across V5/V7/V9, so both the
        # browser's semantic Backspace and raw DEL are normalized at this
        # protocol boundary. SSH is deliberately not passed through here.
        data = str(data).replace("\x7f", "\x08")
        # xterm emits CR for Enter. Encode each logical newline once for Telnet,
        # including a CRLF pair split across consecutive input messages.
        previous_cr = self._previous_write_ended_with_cr
        self._previous_write_ended_with_cr = data.endswith("\r")
        if previous_cr and data.startswith("\n"):
            data = data[1:]
        data = re.sub(r"\r\n|\r|\n", "\r\n", data)
        self._send_bytes(data.encode(self.encoding, errors="replace").replace(b"\xff", b"\xff\xff"))

    def resize(self, cols: int, rows: int) -> None:
        self._cols, self._rows = int(cols), int(rows)
        payload = struct.pack("!HH", self._cols, self._rows).replace(b"\xff", b"\xff\xff")
        self._send_bytes(bytes((self.IAC, self.SB, self.NAWS)) + payload + bytes((self.IAC, self.SE)))

    def interrupt(self) -> None:
        self._interrupted.set()
        _interrupt_socket(self._socket)

    def close(self) -> None:
        try:
            if self._socket is not None:
                try:
                    self._socket.shutdown(socket.SHUT_RDWR)
                except (OSError, TypeError):
                    pass
                self._socket.close()
        finally:
            self._socket = None
            self._iac_buffer.clear()
            self._stack.close()

    def _process_iac(self, data: bytes) -> bytes:
        pending = bytes(self._iac_buffer) + data
        self._iac_buffer.clear()
        output = bytearray()
        index = 0
        while index < len(pending):
            if pending[index] != self.IAC:
                output.append(pending[index])
                index += 1
                continue
            if index + 1 >= len(pending):
                self._iac_buffer.extend(pending[index:])
                break
            command = pending[index + 1]
            if command == self.IAC:
                output.append(self.IAC)
                index += 2
            elif command in {self.DO, self.DONT, self.WILL, self.WONT}:
                if index + 2 >= len(pending):
                    self._iac_buffer.extend(pending[index:])
                    break
                self._negotiate(command, pending[index + 2])
                index += 3
            elif command == self.SB:
                end = pending.find(bytes((self.IAC, self.SE)), index + 2)
                if end < 0:
                    self._iac_buffer.extend(pending[index:])
                    if len(self._iac_buffer) > self.MAX_IAC_BUFFER:
                        raise ConnectionError("Telnet IAC subnegotiation exceeds limit")
                    break
                self._subnegotiate(pending[index + 2 : end])
                index = end + 2
            else:
                index += 2
        return bytes(output)

    def _negotiate(self, command: int, option: int) -> None:
        if command == self.DO:
            response = self.WILL if option in {self.TTYPE, self.NAWS, self.SGA} else self.WONT
            self._send_bytes(bytes((self.IAC, response, option)))
            if option == self.NAWS and response == self.WILL:
                self.resize(self._cols, self._rows)
        elif command == self.WILL:
            response = self.DO if option in {self.ECHO, self.SGA} else self.DONT
            self._send_bytes(bytes((self.IAC, response, option)))

    def _subnegotiate(self, payload: bytes) -> None:
        if payload[:2] == bytes((self.TTYPE, self.SEND)):
            self._send_bytes(bytes((self.IAC, self.SB, self.TTYPE, self.IS)) + b"xterm-256color" + bytes((self.IAC, self.SE)))

    def _send_bytes(self, data: bytes) -> None:
        self._require_socket().sendall(data)

    def _require_socket(self) -> socket.socket:
        if self._socket is None:
            raise RuntimeError("Telnet transport is not connected")
        return self._socket


class NativeDirectTelnetInteractiveTransport(_DirectTelnetTransport):
    def __init__(self, target: ConnectionTarget) -> None:
        super().__init__(target)
        self._close_socket_witness = None

    def connect(self, cols: int, rows: int) -> None:
        try:
            super().connect(cols, rows)
            if self._interrupted.is_set() or self._socket is None:
                raise InterruptedError("native Telnet connection cancelled")
        finally:
            self.target = replace(self.target, username="", password="")

    def close(self) -> None:
        if self._close_socket_witness is None:
            self._close_socket_witness = self._socket
        sock = self._close_socket_witness
        try:
            super().close()
        finally:
            if sock is not None and sock.fileno() != -1:
                try:
                    sock.close()
                except OSError:
                    pass
                if sock.fileno() != -1:
                    raise RuntimeError("native Telnet close unconfirmed")
            self._close_socket_witness = None
