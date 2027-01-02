from __future__ import annotations

import codecs
import errno
import os
import re
import socket
import time
from typing import Protocol

from netconsole.core.paths import PathResolver
from netconsole.models.connection_target import ConnectionTarget
from netconsole.models.device import Device
from netconsole.services.host_key_manager import HostKeyManager, HostKeyManagerError
from netconsole.services.host_key_trust_service import (
    HostKeyTrustService,
    finalize_managed_host_key,
    install_managed_host_key_policy,
)
from netconsole.services.netmiko_connection import prepared_connection_target
from netconsole.services.site_ssh_relay import SiteSSHRelayService
from netconsole.services.terminal_serial import SerialConnectionOptions
from netconsole.services.terminal_transport_io import (
    TerminalAuthenticationError,
    _DirectTelnetTransport,
    _SshShellTransport,
    _enable_tcp_keepalive,
)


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


class TerminalTransport(Protocol):
    def connect(self, cols: int, rows: int) -> None: ...
    def read(self, maximum: int = 65536) -> str: ...
    def write(self, data: str) -> None: ...
    def write_input(self, data: str, *, input_key: str = "") -> None: ...
    def resize(self, cols: int, rows: int) -> None: ...
    def close(self) -> None: ...


class SshInteractiveTransport(_SshShellTransport):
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
        super().__init__(target)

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

class TelnetInteractiveTransport(_DirectTelnetTransport):
    def __init__(self, paths: PathResolver | None, target: ConnectionTarget, *, site_id: str) -> None:
        super().__init__(target)
        self.paths = paths
        self.site_id = site_id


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
