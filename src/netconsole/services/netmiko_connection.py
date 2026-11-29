from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
import logging
import re
import socket
from time import monotonic
from typing import Any, Callable, Iterator, TypeVar

from netconsole.core import app_logger
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.services.connection_manager import ConnectionManager
from netconsole.services.device_command_profile_service import (
    DeviceCommandProfileNotFound,
    resolve_device_capability_commands,
)
from netconsole.services.host_key_trust_service import HostKeyTrustService
from netconsole.services.host_key_manager import HostKeyManager, HostKeyManagerError
from netconsole.services.ssh_tunnel import (
    TunnelConnectionError,
    TunnelManager,
    TunnelSession,
)
from netconsole.utils.text_encoding import (
    PAGER_PROMPT_RE,
    clean_h3c_device_text,
    clean_interactive_device_text,
    decode_external_text,
    safe_decode,
)


logging.getLogger("paramiko").setLevel(logging.WARNING)
logging.getLogger("paramiko.transport").setLevel(logging.CRITICAL)


H3C_NETMIKO_DEVICE_TYPE = "hp_comware"
H3C_TELNET_NETMIKO_DEVICE_TYPE = "hp_comware_telnet"
ZTE_NETMIKO_DEVICE_TYPE = "zte_zxros"
ZTE_TELNET_NETMIKO_DEVICE_TYPE = "zte_zxros_telnet"
TELNET_NETMIKO_DEVICE_TYPES = frozenset(
    {
        H3C_TELNET_NETMIKO_DEVICE_TYPE,
        ZTE_TELNET_NETMIKO_DEVICE_TYPE,
    }
)


def _transport_protocol(
    params: dict[str, object],
    *,
    protocol_override: str = "",
) -> str:
    """Resolve the transport without exposing protocol metadata to Netmiko.

    The wrapper receives the protocol explicitly from the target builder.  The
    device-type fallback keeps direct library callers and older tests safe,
    while the unknown/default case remains fail-closed as SSH.
    """

    protocol = str(protocol_override or params.get("protocol") or "").strip().casefold()
    if protocol == "telnet":
        return "telnet"
    if protocol == "ssh":
        return "ssh"
    device_type = str(params.get("device_type") or "").strip().casefold()
    if device_type in TELNET_NETMIKO_DEVICE_TYPES:
        return "telnet"
    return "ssh"


H3C_DEFAULT_ENCODING = "gb2312"
H3C_FALLBACK_ENCODING = "utf-8"
PROMPT_RE = re.compile(
    r"(?m)(<[^<>\r\n]+>|\[[^\[\]\r\n]+\]|[A-Za-z0-9_.:/()-]{1,128}[>#])\s*$"
)
PROMPT_SYSNAME_PATTERN = re.compile(
    r"^\s*(?:[<\[]([^<>\[\]]+)[>\]]|([A-Za-z0-9_.:/()-]{1,128})[>#])\s*$"
)
PROMPT_TIMESTAMP_PREFIX_RE = re.compile(r"^\s*\[\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\]\s*")
INVALID_PROMPT_CANDIDATES = {
    "sc d",
    "screen-length disable",
    "screen-length d",
    "display version",
    "display current-configuration | include sysname",
    "terminal length 0",
    "show version",
    "quit",
    "return",
    "password:",
    "the connection was closed by the remote host",
}

VENDOR_ENCODING_POLICY = {
    "H3C": H3C_DEFAULT_ENCODING,
    "Huawei": "utf-8",
    "ZTE": "utf-8",
}

T = TypeVar("T")
ConnectionPhaseCallback = Callable[[str, str], None]


@dataclass(frozen=True)
class SshConnectionContext:
    """当前 CLI collector 的建连上下文，只用于诊断日志。"""

    collector: str = "unknown"
    phase: str = "connect"
    device_uuid: str = ""
    connection_mode: str = "direct"
    paths: PathResolver | None = None
    site_id: str = ""
    jump_host: str = ""


_SSH_CONNECTION_CONTEXT: ContextVar[SshConnectionContext] = ContextVar(
    "netconsole_ssh_connection_context",
    default=SshConnectionContext(),
)


@contextmanager
def ssh_connection_context(
    collector: str,
    phase: str,
    *,
    device_uuid: str = "",
    connection_mode: str = "direct",
    paths: PathResolver | None = None,
    site_id: str = "",
    jump_host: str = "",
) -> Iterator[None]:
    """为一次或多次 CLI session 建立可继承的 collector 诊断上下文。"""

    parent = _SSH_CONNECTION_CONTEXT.get()
    token = _SSH_CONNECTION_CONTEXT.set(
        SshConnectionContext(
            collector=str(collector or "unknown"),
            phase=str(phase or "connect"),
            device_uuid=str(device_uuid or ""),
            connection_mode=str(connection_mode or "direct"),
            paths=paths if paths is not None else parent.paths,
            site_id=str(site_id or parent.site_id or ""),
            jump_host=str(jump_host or parent.jump_host or ""),
        )
    )
    try:
        yield
    finally:
        _SSH_CONNECTION_CONTEXT.reset(token)


def ConnectHandler(**kwargs: object) -> Any:  # noqa: N802 - 保持 Netmiko 公共入口兼容
    try:
        from netmiko import ConnectHandler as connect_handler
    except ImportError as exc:  # pragma: no cover - exercised only when dependency is missing.
        raise RuntimeError("netmiko is not installed") from exc
    relay_paths_override = kwargs.pop("_netconsole_paths", None)
    relay_site_override = str(kwargs.pop("_netconsole_site_id", "") or "").strip()
    host_key_host_override = str(kwargs.pop("_netconsole_host_key_host", "") or "").strip()
    host_key_port_override = int(kwargs.pop("_netconsole_host_key_port", 0) or 0)
    protocol_override = str(kwargs.pop("_netconsole_protocol", "") or "").strip()

    def compatibility_connect(
        handler: Callable[..., Any],
        params: dict[str, object],
    ) -> Any:
        return _connect_with_compatibility(
            handler,
            params,
            protocol_override=protocol_override,
        )

    if "sock" not in kwargs:
        device_type = str(kwargs.get("device_type") or "").casefold()
        if device_type:
            from netconsole.services.site_ssh_relay import (
                DeviceSSHConnectionFactory,
                SiteSSHRelayError,
                SiteSSHRelayService,
                active_site_id,
            )

            context = _SSH_CONNECTION_CONTEXT.get()
            relay_paths = relay_paths_override
            if not isinstance(relay_paths, PathResolver):
                relay_paths = context.paths or PathResolver()
            try:
                relay_site_id = relay_site_override or context.site_id
                if not relay_site_id:
                    relay_site_id = active_site_id(relay_paths)
                relay_service = SiteSSHRelayService(relay_paths)
                relay_config = relay_service.load(relay_site_id)
                with ssh_connection_context(
                    context.collector,
                    context.phase,
                    device_uuid=context.device_uuid,
                    connection_mode="jump" if relay_config.enabled else "direct",
                    paths=relay_paths,
                    site_id=relay_site_id,
                    jump_host=(f"{relay_config.host}:{relay_config.port}" if relay_config.enabled else ""),
                ):
                    connection = DeviceSSHConnectionFactory(
                        relay_paths,
                        relay_site_id,
                        relay_service=relay_service,
                    ).connect(
                        kwargs,
                        raw_connect_handler=connect_handler,
                        compatibility_connect=compatibility_connect,
                    )
                    if not relay_config.enabled and getattr(connection, "_netconsole_ssh_mode", "") != "jump":
                        return _record_direct_host_key(
                            connection,
                            kwargs,
                            relay_paths,
                            host_override=host_key_host_override,
                            port_override=host_key_port_override,
                            protocol_override=protocol_override,
                        )
                    return connection
            except SiteSSHRelayError as exc:
                # Standalone/library callers may not have a Site Registry yet;
                # preserve the historical direct-SSH behavior in that case.
                if exc.code == "SITE_NOT_FOUND":
                    connection = compatibility_connect(connect_handler, kwargs)
                    return _record_direct_host_key(
                        connection,
                        kwargs,
                        relay_paths,
                        host_override=host_key_host_override,
                        port_override=host_key_port_override,
                        protocol_override=protocol_override,
                    )
                raise
    connection = compatibility_connect(connect_handler, kwargs)
    context = _SSH_CONNECTION_CONTEXT.get()
    paths = relay_paths_override if isinstance(relay_paths_override, PathResolver) else context.paths
    return _record_direct_host_key(
        connection,
        kwargs,
        paths,
        host_override=host_key_host_override,
        port_override=host_key_port_override,
        protocol_override=protocol_override,
    )


def _record_direct_host_key(
    connection: Any,
    params: dict[str, object],
    paths: PathResolver | None,
    *,
    host_override: str = "",
    port_override: int = 0,
    protocol_override: str = "",
) -> Any:
    """Record the target server key for direct CLI connections.

    Netmiko deliberately performs the SSH handshake without strict local
    verification so a changed operational device key can be recovered. The
    managed service is then the single write/replace authority for both
    direct and Jump Host paths.
    """

    if _transport_protocol(params, protocol_override=protocol_override) == "telnet":
        return connection
    if paths is None:
        # Library callers without a runtime context are not product consumers;
        # normal application jobs always provide PathResolver through context.
        return connection
    remote = getattr(connection, "remote_conn_pre", None)
    transport = None
    if remote is not None:
        getter = getattr(remote, "get_transport", None)
        transport = getter() if callable(getter) else remote
    if transport is None:
        transport = getattr(connection, "transport", None)
    getter = getattr(transport, "get_remote_server_key", None)
    key = getter() if callable(getter) else None
    if key is None:
        raise RuntimeError("target remote server key unavailable")
    host = str(host_override or params.get("host") or "").strip()
    port = int(port_override or params.get("port") or 22)
    context = _SSH_CONNECTION_CONTEXT.get()
    manager = HostKeyManager(paths)
    has_device_authority = manager.has_device_resource_authority(context.site_id)
    managed_target = bool(
        context.device_uuid
        and has_device_authority
        and manager.is_registered_device(context.site_id, context.device_uuid)
    )
    manager_result = None
    pending_token = ""
    try:
        if managed_target:
            if has_device_authority and not managed_target:
                raise HostKeyManagerError(
                    "未登记或未授权设备不得自动建立 SSH Host Key 信任。",
                    {"device_id": context.device_uuid, "host": host, "port": port},
                    code="HOST_KEY_TARGET_UNAUTHORIZED",
                )
            # Direct Netmiko intentionally learns the server key after the
            # authenticated session exists.  The manager therefore cannot
            # mark a failed authentication as trusted, and STRICT can still
            # reject the session before any command is issued.
            staged = manager.stage_connection(
                context.device_uuid,
                host,
                port,
                key,
                authorized=True,
                reason="netmiko_authenticated_connection",
            )
            if not staged.allowed:
                raise HostKeyManagerError(
                    "SSH Host Key 策略拒绝当前设备连接。",
                    staged.as_dict(),
                    key=key,
                    code=staged.status,
                )
            pending_token = staged.pending_token
        # Keep the managed known_hosts file as the Paramiko compatibility
        # cache.  SQLite remains the device-bound authority for policy,
        # current state, pending state and history.
        result = HostKeyTrustService(paths).trust_or_replace(host, port, key, role="target")
        if managed_target:
            manager_result = manager.commit_success(pending_token)
    except Exception as exc:
        if managed_target and pending_token:
            manager.reject_pending(
                pending_token,
                reason=str(exc) or "managed known_hosts cache update failed",
            )
        disconnect = getattr(connection, "disconnect", None)
        if callable(disconnect):
            try:
                disconnect()
            except Exception:
                pass
        raise
    event = {
        "status": manager_result.status if manager_result is not None else result.status,
        "action": manager_result.action if manager_result is not None else result.action,
        "host": host,
        "port": port,
        "fingerprint_sha256": (
            manager_result.details.fingerprint_sha256
            if manager_result is not None
            else result.details.fingerprint_sha256
        ),
        "old_fingerprint_sha256": (
            manager_result.old_fingerprint_sha256
            if manager_result is not None
            else result.old_fingerprint_sha256
        ),
    }
    try:
        setattr(connection, "_netconsole_host_key_event", event)
    except Exception:
        pass
    app_logger.log_info(
        "HOST_KEY_AUTO_REPLACED" if result.action == "REPLACE" else "HOST_KEY_AUTO_ACCEPTED",
        (
            f"host={host} port={port} role=target "
            f"device_uuid={getattr(_SSH_CONNECTION_CONTEXT.get(), 'device_uuid', '')} "
            f"old_fingerprint={result.old_fingerprint_sha256} "
            f"new_fingerprint={result.details.fingerprint_sha256}"
        ),
    )
    return connection


def _connect_with_compatibility(
    connect_handler: Callable[..., Any],
    kwargs: dict[str, object],
    *,
    protocol_override: str = "",
) -> Any:
    """为所有 H3C CLI session 统一执行 normal -> legacy ssh-rsa 协商。"""

    context = _SSH_CONNECTION_CONTEXT.get()
    normal_params = dict(kwargs)
    _log_ssh_connection_attempt(context, normal_params, "normal", 1, "starting")
    try:
        connection = connect_handler(**normal_params)
    except Exception as exc:
        negotiation_failed = _is_host_key_negotiation_error(exc)
        _log_ssh_connection_attempt(
            context,
            normal_params,
            "normal",
            1,
            "negotiation_failed" if negotiation_failed else "failed",
            exc,
        )
        if not negotiation_failed or not _legacy_ssh_rsa_allowed(
            normal_params,
            protocol_override=protocol_override,
        ):
            raise

        legacy_params = _legacy_ssh_rsa_params(normal_params)
        _log_ssh_connection_attempt(
            context,
            legacy_params,
            "legacy_ssh_rsa",
            2,
            "starting",
        )
        try:
            connection = connect_handler(**legacy_params)
        except Exception as legacy_exc:
            _log_ssh_connection_attempt(
                context,
                legacy_params,
                "legacy_ssh_rsa",
                2,
                "failed",
                legacy_exc,
            )
            app_logger.log_warning(
                "ssh_compatibility_fallback",
                _ssh_detail(
                    context,
                    legacy_params,
                    "legacy_ssh_rsa",
                    2,
                    "host_key_algorithm",
                    False,
                    legacy_exc,
                ),
            )
            raise
        _log_ssh_connection_attempt(
            context,
            legacy_params,
            "legacy_ssh_rsa",
            2,
            "success",
        )
        app_logger.log_warning(
            "ssh_compatibility_fallback",
            _ssh_detail(
                context,
                legacy_params,
                "legacy_ssh_rsa",
                2,
                "host_key_algorithm",
                True,
            ),
        )
        return connection
    else:
        _log_ssh_connection_attempt(context, normal_params, "normal", 1, "success")
        return connection


def _legacy_ssh_rsa_allowed(
    params: dict[str, object],
    *,
    protocol_override: str = "",
) -> bool:
    return (
        str(params.get("device_type") or "").strip().casefold()
        == H3C_NETMIKO_DEVICE_TYPE.casefold()
        and _transport_protocol(params, protocol_override=protocol_override) != "telnet"
    )


def _legacy_ssh_rsa_params(params: dict[str, object]) -> dict[str, object]:
    updated = dict(params)
    disabled = dict(updated.get("disabled_algorithms") or {})
    keys = list(disabled.get("keys") or ())
    for algorithm in ("rsa-sha2-512", "rsa-sha2-256"):
        if algorithm not in keys:
            keys.append(algorithm)
    disabled["keys"] = keys
    updated["disabled_algorithms"] = disabled
    return updated


def _is_host_key_negotiation_error(exc: BaseException) -> bool:
    """只识别 host-key 算法协商失败，不把认证/kex/cipher 失败当成 fallback 条件。"""

    text = str(exc or "").strip().casefold()
    if not text:
        return False
    # Netmiko 将 Paramiko SSHException 包装为 NetmikoTimeoutException，
    # 但保留 ``A paramiko SSHException ...`` 前缀。这个包装只在明确的
    # host-key 协商文案下放行；普通 TCP/读超时仍不能触发 legacy retry。
    wrapped_paramiko_exception = "a paramiko sshexception occurred during connection creation:" in text
    if _is_auth_exception(exc) or (_is_timeout_exception(exc) and not wrapped_paramiko_exception):
        return False
    try:
        from paramiko.ssh_exception import SSHException

        is_ssh_exception = isinstance(exc, SSHException)
    except Exception:  # pragma: no cover - optional dependency guard.
        is_ssh_exception = False
    if not is_ssh_exception and "paramiko sshexception" not in text:
        return False
    host_key_markers = (
        "no matching host key",
        "no acceptable host key",
        "host key algorithm",
        "hostkey algorithm",
        "server only offered ssh-rsa",
    )
    if any(marker in text for marker in host_key_markers):
        return True
    # Paramiko/Netmiko 旧版本只暴露这个短消息。Netmiko 4.x 还可能把它
    # 包装成 ``A paramiko SSHException occurred during connection creation:
    # Negotiation failed.``；两种形式都仅在明确 SSHException 语义下接受，
    # 且外层还会限制为 H3C hp_comware，避免扩展到 kex/cipher 或其它厂商。
    if text.rstrip(".") == "negotiation failed":
        return True
    return bool(
        re.search(
            r"paramiko\s+sshexception\s+occurred\s+during\s+connection\s+creation:\s*negotiation\s+failed\.?$",
            text,
        )
    )


def _log_ssh_connection_attempt(
    context: SshConnectionContext,
    params: dict[str, object],
    mode: str,
    attempt: int,
    result: str,
    exc: BaseException | None = None,
) -> None:
    app_logger.log_info(
        "ssh_connection_attempt",
        _ssh_detail(context, params, mode, attempt, "", result == "success", exc, result=result),
    )


def _ssh_detail(
    context: SshConnectionContext,
    params: dict[str, object],
    mode: str,
    attempt: int,
    reason: str,
    success: bool,
    exc: BaseException | None = None,
    *,
    result: str | None = None,
) -> str:
    values = [
        f"collector={context.collector}",
        f"phase={context.phase}",
        f"device_uuid={context.device_uuid}",
        f"site={context.site_id}",
        f"host={params.get('host', '')}",
        f"target_port={params.get('port', '')}",
        f"ssh_mode={mode}",
        f"connection_mode={context.connection_mode}",
        f"attempt={attempt}",
        f"result={result or ('success' if success else 'failed')}",
    ]
    if context.connection_mode == "jump" and context.jump_host:
        values.append(f"jump_host={context.jump_host}")
    if reason:
        values.append(f"reason={reason}")
    if exc is not None:
        values.append(f"error_type={exc.__class__.__name__}")
    if mode == "legacy_ssh_rsa":
        values.append(f"success={'true' if success else 'false'}")
    return " ".join(values)


@lru_cache(maxsize=1)
def _authentication_exception_types() -> tuple[type[BaseException], ...]:
    classes: list[type[BaseException]] = []
    try:  # pragma: no cover - concrete classes depend on installed dependency versions.
        from netmiko.exceptions import NetmikoAuthenticationException

        classes.append(NetmikoAuthenticationException)
    except Exception:
        pass
    try:  # pragma: no cover
        from paramiko.ssh_exception import AuthenticationException

        classes.append(AuthenticationException)
    except Exception:
        pass
    return tuple(classes)


@lru_cache(maxsize=1)
def _timeout_exception_types() -> tuple[type[BaseException], ...]:
    try:  # pragma: no cover
        from netmiko.exceptions import NetmikoTimeoutException, ReadTimeout
    except Exception:
        return ()
    return NetmikoTimeoutException, ReadTimeout


@lru_cache(maxsize=1)
def _tcp_exception_types() -> tuple[type[BaseException], ...]:
    try:  # pragma: no cover
        from paramiko.ssh_exception import NoValidConnectionsError
    except Exception:
        return ()
    return (NoValidConnectionsError,)


@dataclass(frozen=True)
class ConnectionTestResult:
    success: bool
    protocol: str
    host: str
    port: int
    message: str
    prompt: str | None
    elapsed_ms: int | None
    method: str = ""
    status: str = ""
    error_type: str | None = None
    suggestion: str | None = None


@dataclass(frozen=True)
class ConnectionCheckResult:
    ok: bool
    status: str
    detail: str
    protocol: str
    host: str
    port: int
    latency_ms: float | None = None
    error_type: str | None = None
    suggestion: str | None = None


@dataclass(frozen=True)
class ConnectionTarget:
    protocol: str
    device_type: str
    host: str
    port: int
    username: str
    password: str
    encoding: str = H3C_DEFAULT_ENCODING
    method: str = "primary_direct"
    via_tunnel: bool = False
    tunnel: object | None = None
    target_role: str = "primary"
    tunnel_label: str = ""
    host_key_host: str = ""
    host_key_port: int = 0
    host_key_fingerprint_sha256: str = ""


@dataclass(frozen=True)
class ConnectionAttemptLog:
    method: str
    host: str
    port: int
    success: bool
    error_message: str = ""


@dataclass(frozen=True)
class ConnectionErrorClassification:
    status: str
    detail: str
    short_detail: str
    error_type: str
    suggestion: str


@dataclass(frozen=True)
class PagedCommandResult:
    raw_output: str
    output: str
    page_count: int


class CommandOutputLimitExceeded(RuntimeError):
    code = "OUTPUT_LIMIT_EXCEEDED"


class CommandCancelled(RuntimeError):
    code = "COMMAND_CANCELLED"


def test_device_connection(
    device: Device,
    *,
    phase_callback: ConnectionPhaseCallback | None = None,
    host_key_trust: HostKeyTrustService | None = None,
    paths: PathResolver | None = None,
    site_id: str = "",
    check_cancelled: Callable[[], None] | None = None,
) -> ConnectionTestResult:
    targets = connection_targets(device)
    if not targets:
        result = ConnectionTestResult(False, "", device.primary_address, 0, "No connection method is enabled.", None, None)
        _log_result("TEST_CONNECTION_FAILED", device, result)
        return result

    started = monotonic()
    last_result: ConnectionTestResult | None = None
    for target in targets:
        if check_cancelled is not None:
            check_cancelled()
        _report_connection_phase(
            phase_callback,
            "connecting",
            f"正在连接 {target.host}:{target.port}",
        )
        app_logger.log_debug("TEST_CONNECTION_STARTED", _detail(device, target.protocol, target.port, method=target.method))
        connection: Any | None = None
        try:
            with prepared_connection_target(
                target,
                host_key_trust=host_key_trust,
            ) as prepared:
                _report_connection_phase(
                    phase_callback,
                    "handshaking",
                    f"正在执行 {prepared.protocol.upper()} 握手",
                )
                _report_connection_phase(
                    phase_callback,
                    "authenticating",
                    f"正在执行 {prepared.protocol.upper()} 用户认证",
                )
                with ssh_connection_context(
                    "device_connection_test",
                    "connect",
                    device_uuid=str(device.device_uuid or ""),
                    paths=paths,
                    site_id=site_id,
                ):
                    connection = ConnectHandler(**_netmiko_params(prepared))
                _report_connection_phase(
                    phase_callback,
                    "verifying_session",
                    "正在验证可用会话",
                )
                prompt = _safe_find_prompt(connection)
                if check_cancelled is not None:
                    check_cancelled()
                screen_output = ""
                try:
                    session_prepare_commands = resolve_device_capability_commands(
                        device, "session_prepare"
                    )
                except DeviceCommandProfileNotFound:
                    session_prepare_commands = ()
                if session_prepare_commands:
                    try:
                        if check_cancelled is not None:
                            check_cancelled()
                        screen_output = safe_send_command(
                            connection,
                            session_prepare_commands[0],
                            read_timeout=10,
                            strip_prompt=False,
                            strip_command=False,
                            use_timing=True,
                            encoding=prepared.encoding,
                        )
                        if check_cancelled is not None:
                            check_cancelled()
                    except Exception:
                        if check_cancelled is not None:
                            check_cancelled()
                        screen_output = ""
                prompt = _safe_find_prompt(connection) or extract_cli_prompt(screen_output) or prompt
                message = f"{prepared.protocol.upper()} 连接成功"
                try:
                    if check_cancelled is not None:
                        check_cancelled()
                    verification = resolve_device_capability_commands(
                        device, "session_verify"
                    )[0]
                    safe_send_command(
                        connection,
                        verification,
                        read_timeout=10,
                        encoding=prepared.encoding,
                    )
                    if check_cancelled is not None:
                        check_cancelled()
                except Exception:
                    if check_cancelled is not None:
                        check_cancelled()
                    message = f"{prepared.protocol.upper()} 连接成功，但会话校验命令未返回预期结果"
                result = ConnectionTestResult(
                    True,
                    prepared.protocol,
                    target.host,
                    target.port,
                    message,
                    prompt,
                    _elapsed_ms(started),
                    prepared.method,
                    "telnet_ok" if prepared.protocol.casefold() == "telnet" else "ok",
                )
                _log_result("TEST_CONNECTION_SUCCESS", device, result)
                return result
        except Exception as exc:
            if check_cancelled is not None:
                check_cancelled()
            classification = classify_connection_exception(exc, target.protocol)
            message = sanitize_sensitive_text(classification.detail, device)
            raw_hint = sanitize_sensitive_text(str(exc), device)
            if raw_hint:
                app_logger.log_debug(
                    "DEVICE_CONNECTION_TECHNICAL_DETAIL",
                    f"error_type={exc.__class__.__name__}; detail={raw_hint}",
                )
            last_result = ConnectionTestResult(
                False,
                target.protocol,
                target.host,
                target.port,
                message,
                None,
                _elapsed_ms(started),
                target.method,
                classification.status,
                classification.error_type,
                classification.suggestion,
            )
            _log_result("TEST_CONNECTION_ATTEMPT_FAILED", device, last_result)
        finally:
            if connection is not None:
                try:
                    connection.disconnect()
                except Exception:
                    pass
    result = last_result or ConnectionTestResult(False, "", device.primary_address, 0, "All connection attempts failed.", None, _elapsed_ms(started))
    _log_result("TEST_CONNECTION_FAILED", device, result)
    return result


def _report_connection_phase(
    callback: ConnectionPhaseCallback | None,
    stage: str,
    message: str,
) -> None:
    if callback is not None:
        callback(stage, message)


def run_netmiko_with_retry(
    device: Device,
    operation: Callable[[Any, ConnectionTarget], T],
    *,
    paths: PathResolver | None = None,
    site_id: str = "",
    check_cancelled: Callable[[], None] | None = None,
    retry_operation_failures: bool = False,
) -> T:
    targets = connection_targets(device)
    if not targets:
        raise RuntimeError("No SSH or Telnet connection is enabled.")
    failures: list[ConnectionAttemptLog] = []
    for target in targets:
        if check_cancelled is not None:
            check_cancelled()
        connection: Any | None = None
        try:
            with prepared_connection_target(target) as prepared:
                with ssh_connection_context(
                    "device_operation",
                    "collect",
                    device_uuid=str(device.device_uuid or ""),
                    paths=paths,
                    site_id=site_id,
                ):
                    connection = ConnectHandler(**_netmiko_params(prepared))
                result = operation(connection, prepared)
                failures.append(ConnectionAttemptLog(prepared.method, prepared.host, prepared.port, True))
                return result
        except Exception as exc:
            if check_cancelled is not None:
                check_cancelled()
            detail = (
                "设备命令执行超时"
                if connection is not None and _is_timeout_exception(exc)
                else classify_connection_exception(exc, target.protocol).detail
            )
            failures.append(ConnectionAttemptLog(target.method, target.host, target.port, False, detail))
            if connection is not None and not retry_operation_failures:
                raise RuntimeError(detail or "设备命令执行失败") from exc
        finally:
            if connection is not None:
                try:
                    connection.disconnect()
                except Exception:
                    pass
    detail = "; ".join(f"{item.method} {item.host}:{item.port} failed: {item.error_message}" for item in failures if not item.success)
    raise RuntimeError(detail or "All connection attempts failed.")


def check_device_login_with_netmiko(
    device: Device,
    *,
    paths: PathResolver | None = None,
    site_id: str = "",
) -> ConnectionCheckResult:
    started = monotonic()
    targets = connection_targets(device)
    if not targets:
        return ConnectionCheckResult(False, "tcp_failed", "未启用 SSH 或 Telnet 连接方式。", "", device.primary_address, 0, None, "no_connection_target", "请在设备管理中启用 SSH、Telnet 或同时启用两者作为 Auto。")
    last_result: ConnectionCheckResult | None = None
    for target in targets:
        connection: Any | None = None
        try:
            with prepared_connection_target(target) as prepared:
                with ssh_connection_context(
                    "device_login",
                    "connect",
                    device_uuid=str(device.device_uuid or ""),
                    paths=paths,
                    site_id=site_id,
                ):
                    connection = ConnectHandler(**_netmiko_params(prepared))
                _safe_find_prompt(connection)
                status = "telnet_ok" if prepared.protocol.casefold() == "telnet" else "ok"
                detail = "Telnet 登录成功" if status == "telnet_ok" else "SSH 登录成功"
                return ConnectionCheckResult(True, status, detail, prepared.protocol, prepared.host, prepared.port, float(_elapsed_ms(started)), None, None)
        except Exception as exc:
            classification = classify_connection_exception(exc, target.protocol)
            last_result = ConnectionCheckResult(False, classification.status, classification.detail, target.protocol, target.host, target.port, float(_elapsed_ms(started)), classification.error_type, classification.suggestion)
            if classification.status == "auth_failed":
                break
        finally:
            if connection is not None:
                try:
                    connection.disconnect()
                except Exception:
                    pass
    return last_result or ConnectionCheckResult(False, "unknown_error", "未知连接异常。", "", device.primary_address, 0, float(_elapsed_ms(started)), "unknown_error", "请检查设备连接配置和运行日志。")


@contextmanager
def prepared_connection_target(
    target: ConnectionTarget,
    *,
    host_key_trust: HostKeyTrustService | None = None,
) -> Iterator[ConnectionTarget]:
    session: TunnelSession | None = None
    prepared = target
    if target.via_tunnel:
        if target.tunnel is None:
            raise RuntimeError("Tunnel target is missing tunnel profile")
        if host_key_trust is None:
            context = _SSH_CONNECTION_CONTEXT.get()
            if context.paths is not None:
                host_key_trust = HostKeyTrustService(context.paths)
        session = TunnelManager(
            strict_host_keys=True,
            host_key_trust=host_key_trust,
        ).open_tunnel(target.tunnel, target.host, target.port)  # type: ignore[arg-type]
        prepared = ConnectionTarget(
            protocol=target.protocol,
            device_type=target.device_type,
            host=session.local_host,
            port=session.local_port,
            username=target.username,
            password=target.password,
            encoding=target.encoding,
            method=target.method,
            via_tunnel=True,
            tunnel=target.tunnel,
            target_role=target.target_role,
            tunnel_label=target.tunnel_label,
            host_key_host=target.host,
            host_key_port=target.port,
            host_key_fingerprint_sha256=target.host_key_fingerprint_sha256,
        )
    try:
        yield prepared
    finally:
        if session is not None:
            session.close()


def choose_connection_target(device: Device) -> ConnectionTarget | None:
    targets = connection_targets(device)
    return targets[0] if targets else None


def connection_targets(device: Device) -> list[ConnectionTarget]:
    targets: list[ConnectionTarget] = []
    vendor = device.vendor_key
    ssh_device_type = (
        ZTE_NETMIKO_DEVICE_TYPE if vendor == "zte" else H3C_NETMIKO_DEVICE_TYPE
    )
    telnet_device_type = (
        ZTE_TELNET_NETMIKO_DEVICE_TYPE
        if vendor == "zte"
        else H3C_TELNET_NETMIKO_DEVICE_TYPE
    )
    for attempt in ConnectionManager().iter_attempts(device):
        if attempt.protocol.casefold() == "ssh":
            targets.append(
                ConnectionTarget(
                    protocol="SSH",
                    device_type=ssh_device_type,
                    host=attempt.host,
                    port=attempt.port,
                    username=attempt.username,
                    password=attempt.password,
                    encoding=encoding_for_vendor(device.device_vendor),
                    method=attempt.label,
                    via_tunnel=attempt.via_tunnel,
                    tunnel=attempt.tunnel,
                    target_role=attempt.target_role,
                    tunnel_label=attempt.tunnel_label,
                )
            )
        elif attempt.protocol.casefold() == "telnet":
            targets.append(
                ConnectionTarget(
                    protocol="Telnet",
                    device_type=telnet_device_type,
                    host=attempt.host,
                    port=attempt.port,
                    username=attempt.username,
                    password=attempt.password,
                    encoding=encoding_for_vendor(device.device_vendor),
                    method=attempt.label,
                    via_tunnel=attempt.via_tunnel,
                    tunnel=attempt.tunnel,
                    target_role=attempt.target_role,
                    tunnel_label=attempt.tunnel_label,
                )
            )
    return targets


def build_netmiko_params(target: ConnectionTarget) -> dict[str, object]:
    return _netmiko_params(target)


def classify_connection_exception(exc: BaseException, protocol: str = "SSH") -> ConnectionErrorClassification:
    text = str(exc or "")
    lowered = text.casefold()
    proto = "Telnet" if str(protocol or "").casefold() == "telnet" else "SSH"
    code = str(getattr(exc, "code", "") or "")
    if code in {
        "JUMP_CONNECT_FAILED",
        "JUMP_AUTH_FAILED",
        "JUMP_HOSTKEY_FAILED",
        "JUMP_CHANNEL_FAILED",
        "TARGET_CONNECT_FAILED",
        "TARGET_TCP_FAILED",
        "TARGET_SSH_BANNER_FAILED",
        "TARGET_SSH_HANDSHAKE_FAILED",
        "TARGET_HOSTKEY_FAILED",
        "TARGET_HOSTKEY_CHANGED",
        "TARGET_HOSTKEY_UPDATE_FAILED",
        "TARGET_AUTH_FAILED",
        "TARGET_SESSION_FAILED",
        "TARGET_COMMAND_FAILED",
        "CONNECT_TIMEOUT",
    }:
        status_by_code = {
            "JUMP_CONNECT_FAILED": "jump_connect_failed",
            "JUMP_AUTH_FAILED": "jump_auth_failed",
            "JUMP_HOSTKEY_FAILED": "jump_hostkey_failed",
            "JUMP_CHANNEL_FAILED": "jump_channel_failed",
            "TARGET_CONNECT_FAILED": "target_connect_failed",
            "TARGET_TCP_FAILED": "target_tcp_failed",
            "TARGET_SSH_BANNER_FAILED": "target_ssh_banner_failed",
            "TARGET_SSH_HANDSHAKE_FAILED": "target_ssh_handshake_failed",
            "TARGET_HOSTKEY_FAILED": "target_hostkey_failed",
            "TARGET_HOSTKEY_CHANGED": "target_hostkey_changed",
            "TARGET_HOSTKEY_UPDATE_FAILED": "target_hostkey_update_failed",
            "TARGET_AUTH_FAILED": "target_auth_failed",
            "TARGET_SESSION_FAILED": "target_session_failed",
            "TARGET_COMMAND_FAILED": "target_command_failed",
            "CONNECT_TIMEOUT": "connect_timeout",
        }
        suggestion_by_code = {
            "JUMP_CONNECT_FAILED": "请检查中转服务器地址、端口、网络和 SSH 服务状态。",
            "JUMP_AUTH_FAILED": "请检查中转服务器用户名和密码。",
            "JUMP_HOSTKEY_FAILED": "中转服务器 SSH 指纹自动登记或更新失败，请检查数据目录和运行日志。",
            "JUMP_CHANNEL_FAILED": "请检查中转服务器到目标设备的路由、ACL 和 SSH 转发权限。",
            "TARGET_CONNECT_FAILED": "请检查目标设备地址、SSH 端口和目标网络服务状态。",
            "TARGET_TCP_FAILED": "请检查中转服务器到目标设备的路由、ACL、端口和 SSH 服务状态。",
            "TARGET_SSH_BANNER_FAILED": "请检查目标设备 SSH 服务、端口、会话数和设备是否主动断开。",
            "TARGET_SSH_HANDSHAKE_FAILED": "请检查目标设备 SSH 算法、版本和会话状态；仅对明确需要的 H3C 设备使用兼容回退。",
            "TARGET_HOSTKEY_FAILED": "目标设备 SSH 指纹自动登记或更新失败，请检查数据目录和运行日志。",
            "TARGET_HOSTKEY_CHANGED": "目标设备 SSH 指纹发生变化，系统会自动更新记录并继续连接。",
            "TARGET_HOSTKEY_UPDATE_FAILED": "目标设备 SSH 指纹自动更新失败，请检查 NetConsole 数据目录和运行日志。",
            "TARGET_AUTH_FAILED": "请检查目标设备 SSH 用户名、密码和 AAA/VTY 配置。",
            "TARGET_SESSION_FAILED": "请检查目标设备 CLI 会话、权限、会话数和设备状态。",
            "TARGET_COMMAND_FAILED": "请检查目标设备 CLI 权限、命令和设备会话状态。",
            "CONNECT_TIMEOUT": "请检查目标设备响应、链路质量和中转服务器到目标网段的可达性。",
        }
        return ConnectionErrorClassification(
            status_by_code[code],
            text,
            text,
            code,
            suggestion_by_code[code],
        )
    if code in {
        "DEVICE_FILE_JUMP_HOST_KEY_UNKNOWN",
        "DEVICE_FILE_JUMP_HOST_KEY_MISMATCH",
        "DEVICE_FILE_JUMP_HOST_UNREACHABLE",
        "DEVICE_FILE_JUMP_HOST_AUTH_FAILED",
        "DEVICE_FILE_FORWARD_OPEN_FAILED",
    }:
        status_by_code = {
            "DEVICE_FILE_JUMP_HOST_KEY_UNKNOWN": "jump_host_key_unknown",
            "DEVICE_FILE_JUMP_HOST_KEY_MISMATCH": "jump_host_key_mismatch",
            "DEVICE_FILE_JUMP_HOST_UNREACHABLE": "jump_host_unreachable",
            "DEVICE_FILE_JUMP_HOST_AUTH_FAILED": "jump_host_auth_failed",
            "DEVICE_FILE_FORWARD_OPEN_FAILED": "forward_open_failed",
        }
        return ConnectionErrorClassification(
            status_by_code[code],
            text,
            text,
            code,
            "请核验跳板机地址、认证信息和主机密钥信任状态。",
        )
    if isinstance(exc, TunnelConnectionError):
        return ConnectionErrorClassification(
            "jump_host_failed",
            text,
            text,
            exc.code,
            "请核验跳板机地址、认证信息和 SSH 转发权限。",
        )
    if isinstance(exc, socket.gaierror) or any(
        part in lowered
        for part in (
            "name or service not known",
            "nodename nor servname",
            "getaddrinfo failed",
        )
    ):
        return ConnectionErrorClassification(
            "address_resolution_failed",
            "地址解析失败：无法把设备主机名解析为网络地址。",
            "地址解析失败：请检查设备地址或 DNS",
            exc.__class__.__name__,
            "检查设备地址拼写、DNS 配置和本机网络设置。",
        )
    if isinstance(exc, ConnectionRefusedError) or "connection refused" in lowered:
        return ConnectionErrorClassification(
            "connection_refused",
            f"{proto} 连接被拒绝：目标可达，但端口未监听或被设备主动拒绝。",
            f"{proto} 连接被拒绝：请检查端口和服务状态",
            exc.__class__.__name__,
            f"检查{proto}端口、设备服务状态、防火墙和 ACL。",
        )
    if "error reading ssh protocol banner" in lowered or "ssh protocol banner" in lowered:
        return ConnectionErrorClassification(
            "ssh_banner_failed",
            "SSH握手失败：TCP连接可能已建立，但未收到SSH banner，疑似目标未启用SSH、端口不是SSH、设备只支持Telnet、会话数满或设备主动断开。",
            "SSH握手失败：未收到SSH banner，疑似SSH未启用或端口不是SSH",
            exc.__class__.__name__,
            "检查MR是否启用SSH，确认端口号；如设备只支持Telnet，请在设备配置中启用Telnet或同时启用SSH/Telnet作为Auto。",
        )
    if _is_auth_exception(exc) or "authentication" in lowered or "auth failed" in lowered or "认证" in text:
        return ConnectionErrorClassification(
            "auth_failed",
            f"{proto}认证失败：服务可达，但用户名、密码或认证方式不正确。",
            f"{proto}认证失败：请检查账号密码",
            exc.__class__.__name__,
            f"检查{proto}用户名、密码、认证方式和设备 AAA/VTY 配置。",
        )
    if _is_timeout_exception(exc) or "timed out" in lowered or "timeout" in lowered or "超时" in text:
        if "tcp connection to device failed" in lowered or "connection refused" in lowered or "no route to host" in lowered:
            return ConnectionErrorClassification(
                "tcp_failed",
                f"{proto} TCP连接失败：目标不可达、端口未开放或被中间设备拒绝。",
                "TCP连接失败：目标不可达或端口未开放",
                exc.__class__.__name__,
                f"检查目标地址、{proto}端口、防火墙/ACL、路由和设备服务状态。",
            )
        return ConnectionErrorClassification(
            "timeout",
            f"{proto}连接或握手超时：设备响应慢、会话数满或链路质量异常。",
            f"{proto}连接超时：请检查链路或调大超时",
            exc.__class__.__name__,
            "检查设备负载、会话数和网络质量；老设备可适当调大 banner/auth/read timeout。",
        )
    if _is_tcp_exception(exc) or any(part in lowered for part in ("connection refused", "no route to host", "network is unreachable", "unable to connect to port", "tcp connection to device failed")):
        return ConnectionErrorClassification(
            "tcp_failed",
            f"{proto} TCP连接失败：目标不可达、端口未开放或连接被拒绝。",
            "TCP连接失败：目标不可达或端口未开放",
            exc.__class__.__name__,
            f"检查目标地址、{proto}端口、防火墙/ACL、路由和设备服务状态。",
        )
    return ConnectionErrorClassification(
        "unknown_error",
        f"{proto}未知连接异常：{text}" if text else f"{proto}未知连接异常。",
        f"{proto}未知连接异常",
        exc.__class__.__name__,
        "请结合设备服务状态、账号配置和 NetConsole 运行日志继续排查。",
    )


def encoding_for_vendor(vendor: str | None) -> str:
    return VENDOR_ENCODING_POLICY.get(str(vendor or "H3C"), "utf-8")


def safe_send_command(
    connection: Any,
    command: str,
    *,
    read_timeout: int = 30,
    strip_prompt: bool | None = None,
    strip_command: bool | None = None,
    use_timing: bool = False,
    encoding: str = H3C_DEFAULT_ENCODING,
) -> str:
    try:
        if use_timing and hasattr(connection, "send_command_timing"):
            kwargs: dict[str, object] = {"read_timeout": read_timeout}
            if strip_prompt is not None:
                kwargs["strip_prompt"] = strip_prompt
            if strip_command is not None:
                kwargs["strip_command"] = strip_command
            output = _send_with_encoding(connection.send_command_timing, command, kwargs, encoding)
        else:
            output = _send_with_encoding(connection.send_command, command, {"read_timeout": read_timeout}, encoding)
        return normalize_command_output(output, encoding)
    except Exception as exc:
        _raise_site_relay_command_error(connection, exc)
        raise


def safe_send_command_with_paging(
    connection: Any,
    command: str,
    *,
    max_pages: int = 256,
    max_output_bytes: int = 4 * 1024 * 1024,
    command_timeout: int = 120,
    idle_timeout: int = 10,
    encoding: str = "utf-8",
    cancel_check: Callable[[], bool] | None = None,
) -> PagedCommandResult:
    if not hasattr(connection, "send_command_timing"):
        output = safe_send_command(
            connection,
            command,
            read_timeout=command_timeout,
            strip_prompt=False,
            strip_command=False,
            use_timing=False,
            encoding=encoding,
        )
        return PagedCommandResult(output, clean_interactive_device_text(output), 1)
    if max_pages < 1 or max_output_bytes < 1:
        raise ValueError("分页和输出上限必须为正整数")
    started = monotonic()
    raw_chunks: list[str] = []
    page_count = 1

    def cancelled() -> bool:
        return bool(cancel_check and cancel_check())

    def check_limits() -> None:
        if cancelled():
            _interrupt_device_command(connection, encoding)
            raise CommandCancelled("设备命令已取消")
        if monotonic() - started > command_timeout:
            _interrupt_device_command(connection, encoding)
            raise TimeoutError("设备命令执行超时")
        raw_size = len("".join(raw_chunks).encode("utf-8", errors="replace"))
        if raw_size > max_output_bytes:
            _interrupt_device_command(connection, encoding)
            raise CommandOutputLimitExceeded("设备命令输出超过受控上限")

    kwargs: dict[str, object] = {
        "read_timeout": command_timeout,
        "last_read": idle_timeout,
        "strip_prompt": False,
        "strip_command": False,
    }
    try:
        chunk = _send_with_encoding(
            connection.send_command_timing,
            command,
            kwargs,
            encoding,
        )
    except Exception as exc:
        _raise_site_relay_command_error(connection, exc)
        raise
    raw_chunks.append(_raw_command_output_text(chunk, encoding))
    check_limits()
    while PAGER_PROMPT_RE.search(raw_chunks[-1]):
        if page_count >= max_pages:
            _interrupt_device_command(connection, encoding)
            raise CommandOutputLimitExceeded("设备命令分页超过受控上限")
        page_count += 1
        try:
            chunk = _send_with_encoding(
                connection.send_command_timing,
                " ",
                kwargs,
                encoding,
            )
        except Exception as exc:
            _raise_site_relay_command_error(connection, exc)
            raise
        raw_chunks.append(_raw_command_output_text(chunk, encoding))
        check_limits()
    raw_output = "".join(raw_chunks)
    return PagedCommandResult(
        raw_output=raw_output,
        output=clean_interactive_device_text(raw_output),
        page_count=page_count,
    )


def normalize_command_output(output: object, encoding: str = H3C_DEFAULT_ENCODING) -> str:
    if isinstance(output, bytes):
        text = safe_decode(output)
    else:
        text = str(output or "")
    if encoding == H3C_DEFAULT_ENCODING:
        return clean_h3c_device_text(text)
    return text


def _raw_command_output_text(output: object, encoding: str) -> str:
    if isinstance(output, bytes):
        return decode_external_text(
            output,
            source="device_output",
            encoding_hint=encoding,
        ).text
    return str(output or "")


def _interrupt_device_command(connection: Any, encoding: str) -> None:
    try:
        if hasattr(connection, "write_channel"):
            connection.write_channel("\x03")
            return
        if hasattr(connection, "send_command_timing"):
            _send_with_encoding(
                connection.send_command_timing,
                "\x03",
                {"read_timeout": 2, "strip_prompt": False, "strip_command": False},
                encoding,
            )
    except Exception:
        pass


def _raise_site_relay_command_error(connection: Any, exc: BaseException) -> None:
    if getattr(connection, "_netconsole_ssh_mode", "") != "jump":
        return
    from netconsole.services.site_ssh_relay import SiteSSHRelayError

    if isinstance(exc, SiteSSHRelayError):
        raise exc
    target_host = str(getattr(connection, "_netconsole_target_host", "") or "")
    target_port = int(getattr(connection, "_netconsole_target_port", 0) or 0)
    username = str(getattr(connection, "_netconsole_target_username", "") or "")
    jump = str(getattr(connection, "_netconsole_jump_host", "") or "")
    details = {
        "stage": "TARGET_COMMAND",
        "target": f"{target_host}:{target_port}" if target_host else "",
        "target_host": target_host,
        "target_port": target_port,
        "target_username": username,
        "jump": jump,
        "exception": exc.__class__.__name__,
    }
    raise SiteSSHRelayError(
        "TARGET_COMMAND_FAILED",
        f"目标设备 SSH 命令执行失败（目标={details['target']}；中转={jump}；错误码=TARGET_COMMAND_FAILED）",
        details=details,
    ) from exc


def extract_cli_prompt(output: str) -> str:
    for raw_line in reversed(str(output or "").splitlines()):
        line = PROMPT_TIMESTAMP_PREFIX_RE.sub("", raw_line.strip())
        if not line or is_invalid_prompt_candidate(line):
            continue
        match = PROMPT_RE.search(line)
        if not match:
            continue
        prompt = match.group(1).strip()
        if prompt and not is_invalid_prompt_candidate(prompt):
            return prompt
    return ""


def is_invalid_prompt_candidate(value: str) -> bool:
    return str(value or "").strip().casefold() in INVALID_PROMPT_CANDIDATES


def extract_sysname_from_prompt(prompt: str) -> str | None:
    prompt = extract_cli_prompt(prompt)
    match = PROMPT_SYSNAME_PATTERN.match(prompt)
    if not match:
        return None
    sysname = (match.group(1) or match.group(2) or "").strip()
    return sysname or None


def sanitize_sensitive_text(text: str, device: Device | None = None) -> str:
    safe = text
    secrets = []
    if device is not None:
        secrets.extend(
            [
                device.ssh_password,
                device.telnet_password,
                device.snmp_ro_community,
                device.tunnel1_password,
                device.tunnel2_password,
            ]
        )
    for secret in sorted({str(value) for value in secrets if value}, key=len, reverse=True):
        safe = safe.replace(secret, "***")
    return app_logger.sanitize_detail(safe)


def _netmiko_params(target: ConnectionTarget) -> dict[str, object]:
    params: dict[str, object] = {
        "_netconsole_protocol": target.protocol,
        "device_type": target.device_type,
        "host": target.host,
        "username": target.username,
        "password": target.password,
        "port": target.port,
        "timeout": 10,
        "conn_timeout": 5,
        "auth_timeout": 8,
        "banner_timeout": 8,
        "encoding": target.encoding,
        "session_log": None,
        "global_delay_factor": 1,
        "fast_cli": False,
    }
    if target.host_key_host:
        params["_netconsole_host_key_host"] = target.host_key_host
        params["_netconsole_host_key_port"] = target.host_key_port
    return params


def _is_auth_exception(exc: BaseException) -> bool:
    classes = _authentication_exception_types()
    return bool(classes and isinstance(exc, classes))


def _is_timeout_exception(exc: BaseException) -> bool:
    classes = _timeout_exception_types()
    return bool(classes and isinstance(exc, classes)) or isinstance(exc, (TimeoutError, socket.timeout))


def _is_tcp_exception(exc: BaseException) -> bool:
    classes = _tcp_exception_types()
    return bool(classes and isinstance(exc, classes)) or isinstance(exc, OSError)


def _send_with_encoding(method: Any, command: str, kwargs: dict[str, object], encoding: str) -> object:
    try:
        return method(command, encoding=encoding, **kwargs)
    except UnicodeDecodeError:
        return method(command, encoding=H3C_FALLBACK_ENCODING, **kwargs)
    except TypeError as exc:
        if "encoding" not in str(exc):
            raise
        return method(command, **kwargs)


def _safe_find_prompt(connection: Any) -> str | None:
    try:
        prompt = connection.find_prompt()
    except Exception:
        return None
    parsed = extract_cli_prompt(str(prompt or ""))
    return parsed or None


def _elapsed_ms(started: float) -> int:
    return int((monotonic() - started) * 1000)


def _detail(
    device: Device,
    protocol: str,
    port: int,
    message: str = "",
    elapsed_ms: int | None = None,
    sysname: str | None = None,
    method: str = "",
) -> str:
    parts = [
        f"device={device.name}",
        f"primary_address={device.primary_address}",
        f"protocol={protocol}",
        f"port={port}",
    ]
    if method:
        parts.append(f"method={method}")
    if sysname:
        parts.append(f"system_name={sysname}")
    if elapsed_ms is not None:
        parts.append(f"elapsed={elapsed_ms}ms")
    if message:
        parts.append(f"message={message}")
    return ", ".join(parts)


def _log_result(event: str, device: Device, result: ConnectionTestResult) -> None:
    detail = _detail(device, result.protocol, result.port, result.message, result.elapsed_ms, extract_sysname_from_prompt(result.prompt or ""), result.method)
    if result.success:
        app_logger.log_info(event, detail)
    else:
        app_logger.log_error(event, detail)


test_device_connection.__test__ = False
