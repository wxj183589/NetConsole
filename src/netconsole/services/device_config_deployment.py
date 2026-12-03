"""Reversible, allowlisted Comware lab configuration operations."""
from __future__ import annotations

import os
import re
from hashlib import sha256
from pathlib import Path

from netconsole.models.device import Device
from netconsole.parsers.h3c.version_parser import parse_version
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.netmiko_connection import connection_targets, run_netmiko_with_retry

_SYSNAME = re.compile(r"sysname ([A-Za-z0-9][A-Za-z0-9_-]{0,47})", re.ASCII)
_REJECTED = re.compile(r"(?im)^(?:\s*%|.*(?:unrecognized command|permission denied|incomplete command))")


def deployment_enabled() -> bool:
    return (
        os.environ.get("NETCONSOLE_RUNTIME_MODE") == "test"
        and bool(os.environ.get("NETCONSOLE_LAB_CONFIG_TARGETS", "").strip())
    )


def deployment_command(device: Device, commands: tuple[str, ...], data_root: Path) -> str:
    allowed = {value.strip() for value in os.environ.get("NETCONSOLE_LAB_CONFIG_TARGETS", "").split(",")}
    targets = connection_targets(device)
    configured = os.environ.get("NETCONSOLE_DATA_ROOT")
    if not configured or Path(configured).resolve() != data_root.resolve():
        raise ValueError("配置执行必须明确指定隔离测试数据根")
    if (
        not deployment_enabled() or device.vendor_key != "h3c" or device.device_type != "SW"
        or len(targets) != 1 or targets[0].protocol != "SSH" or targets[0].via_tunnel
        or targets[0].host not in allowed or targets[0].host != device.primary_address
    ):
        raise ValueError("配置执行仅支持已列入许可的隔离 H3C SSH 交换机")
    match = _SYSNAME.fullmatch(commands[0]) if len(commands) == 1 else None
    if match is None:
        raise ValueError("当前隔离配置执行仅支持一条可逆的 sysname 命令")
    return match[1]


def inspect_config(connection) -> dict[str, str]:
    version = connection.send_command_timing("display version", read_timeout=15)
    if "comware" not in version.casefold():
        raise ValueError("未确认 Comware 设备身份")
    model = parse_version(version).get("model")
    if not model:
        raise ValueError("未确认设备型号")
    prompt = connection.find_prompt().strip()
    current = prompt.removeprefix("<").removesuffix(">")
    if not (prompt.startswith("<") and prompt.endswith(">") and _SYSNAME.fullmatch("sysname " + current)):
        raise ValueError("未识别可安全还原的当前设备名称")
    transport = connection.remote_conn_pre.get_transport()
    if not transport or not transport.is_active():
        raise ValueError("无法核实 SSH 服务身份")
    return {"model": str(model), "sysname": current,
            "host_key_sha256": sha256(transport.get_remote_server_key().asbytes()).hexdigest()}


def _write_sysname(connection, name: str) -> None:
    connection.config_mode()
    output = connection.send_command_timing(f"sysname {name}", read_timeout=15)
    if _REJECTED.search(output):
        raise ValueError("设备拒绝配置变更")
    connection.send_command_timing("return", read_timeout=10)


def run_lab_deployment(
    context: JobContext, site: str, device: Device, commands: tuple[str, ...],
    *, preview: dict[str, object] | None = None,
) -> dict[str, object]:
    desired = deployment_command(device, commands, context.paths.data_root)
    context.check_cancelled()

    def operation(connection, _target):
        baseline = inspect_config(connection)
        audit = {
            "address": device.primary_address, "baseline": baseline, "desired_sysname": desired,
            "diff": f"- sysname {baseline['sysname']}\n+ sysname {desired}",
        }
        if preview is None:
            return {"status": "success", "deployment": audit}
        if (preview.get("address") != device.primary_address or preview.get("baseline") != baseline
                or preview.get("desired_sysname") != desired):
            return {"status": "failed", "message": "设备或运行配置已变化，请重新预览", "deployment": audit}
        context.check_cancelled()
        if baseline["sysname"] == desired:
            return {"status": "success", "deployment": {**audit, "verified": True, "changed": False}}
        try:
            _write_sysname(connection, desired)
            if inspect_config(connection) != {**baseline, "sysname": desired}:
                raise ValueError("变更后设备校验失败")
        except Exception:
            try:
                prompt = connection.find_prompt().strip()
                if not prompt.startswith("<"):
                    connection.send_command_timing("return", read_timeout=10)
                if inspect_config(connection)["sysname"] != baseline["sysname"]:
                    _write_sysname(connection, baseline["sysname"])
                restored = inspect_config(connection) == baseline
            except Exception:
                restored = False
            return {
                "status": "failed", "message": "配置验证失败，已恢复" if restored else "配置验证失败，恢复需人工检查",
                "deployment": {**audit, "verified": False, "restored": restored},
            }
        return {"status": "success", "deployment": {**audit, "verified": True, "changed": True}}

    return run_netmiko_with_retry(
        device, operation, paths=context.paths, site_id=site, check_cancelled=context.check_cancelled,
    )
