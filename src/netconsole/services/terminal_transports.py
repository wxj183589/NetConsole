from __future__ import annotations

import codecs
import errno
import os
import re
import socket
import struct
import threading
import time
from contextlib import ExitStack
from typing import Any, Protocol

from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.services.host_key_manager import HostKeyManager, HostKeyManagerError
from netconsole.services.host_key_trust_service import (
    HostKeyTrustService,
    finalize_managed_host_key,
    install_managed_host_key_policy,
)
from netconsole.services.netmiko_connection import (
    ConnectionTarget,
    prepared_connection_target,
)
from netconsole.services.site_ssh_relay import SiteSSHRelayService
from netconsole.services.terminal_serial import SerialConnectionOptions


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


def terminal_connection_failure(exc: Exception) -> tuple[bool, bool]:
    import paramiko

    relay_code = str(getattr(exc, "code", ""))
    if isinstance(exc, (TerminalAuthenticationError, paramiko.AuthenticationException)):
        return True, False
    if relay_code in {"JUMP_AUTH_FAILED", "TARGET_AUTH_FAILED"}:
        return True, False
    if relay_code:
        return False, relay_code in {
            "JUMP_CONNECT_FAILED", "JUMP_CHANNEL_FAILED", "TARGET_CONNECT_FAILED",
            "TARGET_TCP_FAILED", "TARGET_SSH_BANNER_FAILED", "CONNECT_TIMEOUT",
        }
    if isinstance(exc, (ConnectionError, TimeoutError, socket.gaierror, paramiko.ssh_exception.NoValidConnectionsError, EOFError)):
        return False, True
    if isinstance(exc, OSError) and exc.errno in {
        errno.ENETDOWN, errno.ENETUNREACH, errno.ENETRESET, errno.EHOSTUNREACH,
    }:
        return False, True
    # Paramiko reports an absent or interrupted SSH greeting as SSHException.
    return False, isinstance(exc, paramiko.SSHException) and "Error reading SSH protocol banner" in str(exc)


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


class TerminalTransport(Protocol):
    def connect(self, cols: int, rows: int) -> None: ...
    def read(self, maximum: int = 65536) -> str: ...
    def write(self, data: str) -> None: ...
    def write_input(self, data: str, *, input_key: str = "") -> None: ...
    def resize(self, cols: int, rows: int) -> None: ...
    def close(self) -> None: ...


class SshInteractiveTransport:
    SHELL_TIMEOUT_SECONDS = 10

    def __init__(
        self,
        paths: PathResolver,
        device: Device,
        target: ConnectionTarget,
        *,
        site_name: str,
        site_id: str,
        managed_device: bool = True,
    ) -> None:
        self.paths = paths
        self.device = device
        self.target = target
        self.site_name = site_name
        self.site_id = site_id
        self.managed_device = managed_device
        self._init_shell(target)

    def _init_shell(self, target: ConnectionTarget) -> None:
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

    def connect(self, cols: int, rows: int) -> None:
        import paramiko

        trust = HostKeyTrustService(self.paths)
        relay = SiteSSHRelayService(self.paths)
        relay_enabled = bool(relay.load(self.site_id).enabled)
        prepared = self.target
        if not relay_enabled:
            prepared = self._stack.enter_context(prepared_connection_target(self.target, host_key_trust=trust))
        client = paramiko.SSHClient()
        self._client = client
        manager = HostKeyManager(self.paths)
        device_id = str(self.device.device_uuid or "").strip()
        managed = self.managed_device and manager.has_device_resource_authority(self.site_name)
        if managed and not manager.is_registered_device(self.site_name, device_id):
            raise HostKeyManagerError(
                "未登记或未授权设备不得自动建立 SSH Host Key 信任。",
                {"device_id": device_id, "host": self.target.host, "port": self.target.port},
                code="HOST_KEY_TARGET_UNAUTHORIZED",
            )
        install_managed_host_key_policy(
            client,
            trust,
            self.target.host,
            int(self.target.port),
            role="target",
            host_key_policy="AUTO_UPDATE" if managed else "AUTO_REPLACE",
            device_id=device_id if managed else "",
            authorized=managed,
            host_key_manager=manager if managed else None,
        )
        sock = None
        try:
            if self._interrupted.is_set():
                return
            if relay_enabled:
                sock = relay.open_target_channel(self.site_id, self.target.host, int(self.target.port))
                self._relay_channel = sock
            else:
                sock = socket.create_connection((prepared.host, int(prepared.port)), timeout=4)
                self._direct_socket = sock
                _enable_tcp_keepalive(sock)
            if self._interrupted.is_set():
                return
            client.connect(
                hostname=prepared.host,
                port=int(prepared.port),
                username=prepared.username,
                password=prepared.password,
                timeout=10,
                banner_timeout=10,
                auth_timeout=10,
                look_for_keys=False,
                allow_agent=False,
                sock=sock,
            )
            if managed:
                finalize_managed_host_key(client, success=True)
            channel = self._open_shell(client, cols, rows)
            channel.settimeout(0.0)
            self._client = client
            self._channel = channel
            self._last_activity = time.monotonic()
        except BaseException:
            if managed:
                finalize_managed_host_key(client, success=False, failure_reason="terminal_connect_failed")
            self.close()
            raise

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


class NativeDirectSshInteractiveTransport(SshInteractiveTransport):
    """Selected native endpoint only; no legacy Device or path/trust store."""

    def __init__(self, target: ConnectionTarget) -> None:
        self._init_shell(target)
        self._close_witness = None
        self._sftp = None

    def connect(self, cols: int, rows: int) -> None:
        import paramiko
        from dataclasses import replace

        if self._interrupted.is_set():
            raise InterruptedError("native SSH connection cancelled")
        client = paramiko.SSHClient()
        # Match the existing native password-only Netmiko direct transport:
        # no legacy known_hosts lookup, no persistent trust file mutation,
        # no agent/private key discovery, no relay or arbitrary local command.
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self._client = client
        try:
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


class TelnetInteractiveTransport:
    IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
    IS, SEND, ECHO, SGA, TTYPE, NAWS = 0, 1, 1, 3, 24, 31

    MAX_IAC_BUFFER = 65536

    def __init__(self, paths: PathResolver | None, target: ConnectionTarget, *, site_id: str) -> None:
        self.paths = paths
        self.target = target
        self.site_id = site_id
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


class NativeDirectTelnetInteractiveTransport(TelnetInteractiveTransport):
    def __init__(self, target: ConnectionTarget) -> None:
        super().__init__(None, target, site_id="")
        self._close_socket_witness = None

    def connect(self, cols: int, rows: int) -> None:
        from dataclasses import replace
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


class SerialInteractiveTransport:
    def __init__(self, options: SerialConnectionOptions, *, serial_factory=None) -> None:
        self.options = options
        self._serial_factory = serial_factory
        self._serial = None
        self.last_written_text = ""
        self._decoder = codecs.getincrementaldecoder(
            "mbcs" if options.encoding == "ansi" else options.encoding
        )(errors="replace")
        self.last_read_bytes = b""

    def connect(self, cols: int, rows: int) -> None:
        port = None
        try:
            if self._serial_factory is None:
                import ctypes

                import serial
                from serial import win32
                from serial.serialwin32 import Serial as WindowsSerial

                serial_factory = serial.Serial
                if os.name == "nt":
                    options_snapshot = self.options

                    class PreserveUnspecifiedLinesSerial(WindowsSerial):
                        def _reconfigure_port(self):
                            handle = getattr(self, "_port_handle", None)
                            if handle is not None:
                                state = win32.DCB()
                                win32.GetCommState(handle, ctypes.byref(state))
                                if options_snapshot.dtr == "KEEP" and options_snapshot.flow_control != "dsrdtr":
                                    self._dtr_state = state.fDtrControl == win32.DTR_CONTROL_ENABLE
                                if options_snapshot.rts == "KEEP" and options_snapshot.flow_control != "rtscts":
                                    self._rts_state = state.fRtsControl == win32.RTS_CONTROL_ENABLE
                            super()._reconfigure_port()

                    serial_factory = PreserveUnspecifiedLinesSerial
            else:
                serial_factory = self._serial_factory
            options = self.options
            port = serial_factory(
                port=None,
                baudrate=options.baud_rate,
                bytesize=options.data_bits,
                parity=options.parity,
                stopbits=options.stop_bits,
                timeout=options.timeout_seconds,
                write_timeout=2,
                xonxoff=options.flow_control == "xonxoff",
                rtscts=options.flow_control == "rtscts",
                dsrdtr=options.flow_control == "dsrdtr",
            )
            if options.dtr != "KEEP":
                port.dtr = options.dtr == "ON"
            if options.rts != "KEEP":
                port.rts = options.rts == "ON"
            port.port = options.port
            port.open()
            self._serial = port
        except Exception:
            self.close()
            if port is not None and port.is_open:
                port.close()
            raise

    def read(self, maximum: int = 65536) -> str:
        if self._serial is None or not self._serial.is_open:
            raise ConnectionError("串口已断开")
        waiting = int(self._serial.in_waiting or 0)
        data = self._serial.read(min(maximum, max(1, waiting)))
        self.last_read_bytes = bytes(data)
        return self._decoder.decode(data, final=False)

    def write(self, data: str) -> None:
        self.write_input(data)

    def write_input(self, data: str, *, input_key: str = "") -> None:
        options = self.options
        value = re.sub(
            r"\r\n|\r|\n",
            {"CR": "\r", "LF": "\n", "CRLF": "\r\n"}[options.line_ending],
            str(data),
        )
        self.last_written_text = value
        self.write_bytes(value.encode("mbcs" if options.encoding == "ansi" else options.encoding, errors="replace"))

    def write_bytes(self, data: bytes) -> None:
        if self._serial is None or not self._serial.is_open:
            raise ConnectionError("串口已断开")
        self._serial.write(bytes(data))

    def resize(self, cols: int, rows: int) -> None:
        return None

    def flush(self, direction: str = "both") -> None:
        if self._serial is None or not self._serial.is_open:
            raise ConnectionError("串口已断开")
        if direction in {"input", "both"}:
            self._serial.reset_input_buffer()
        if direction in {"output", "both"}:
            self._serial.reset_output_buffer()

    def close(self) -> None:
        port, self._serial = self._serial, None
        if port is not None and port.is_open:
            port.close()


def create_terminal_transport(
    paths: PathResolver,
    device: Device,
    target: ConnectionTarget,
    *,
    site_name: str,
    site_id: str,
    managed_device: bool = True,
) -> TerminalTransport:
    if target.protocol.casefold() == "ssh":
        return SshInteractiveTransport(
            paths,
            device,
            target,
            site_name=site_name,
            site_id=site_id,
            managed_device=managed_device,
        )
    return TelnetInteractiveTransport(paths, target, site_id=site_id)


__all__ = [
    "SerialInteractiveTransport",
    "SshInteractiveTransport",
    "TelnetInteractiveTransport",
    "TerminalTransport",
    "create_terminal_transport",
]
