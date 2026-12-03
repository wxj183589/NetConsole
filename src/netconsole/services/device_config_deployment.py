"""Reversible, allowlisted Comware lab configuration operations."""
from __future__ import annotations

import os
import re
import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Callable

from netconsole.models.device import Device
from netconsole.parsers.h3c.version_parser import parse_version
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.netmiko_connection import connection_targets, run_netmiko_with_retry, sanitize_sensitive_text
from netconsole.services.job_center.web_export_event_safety import redact_web_task_text

_SYSNAME = re.compile(r"sysname ([A-Za-z0-9][A-Za-z0-9_-]{0,47})", re.ASCII)
_REJECTED = re.compile(r"(?im)^(?:\s*%|.*(?:unrecognized command|permission denied|incomplete command))")


def deployment_enabled() -> bool:
    return (
        os.environ.get("NETCONSOLE_RUNTIME_MODE") == "test"
        and bool(os.environ.get("NETCONSOLE_LAB_CONFIG_TARGETS", "").strip())
    )


def _validate_target(device: Device, data_root: Path) -> None:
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
def deployment_command(device: Device, commands: tuple[str, ...], data_root: Path) -> str:
    _validate_target(device, data_root)
    match = _SYSNAME.fullmatch(commands[0]) if len(commands) == 1 else None
    if match is None:
        raise ValueError("当前兼容入口仅支持一条可逆的 sysname 命令")
    return match[1]


@dataclass(frozen=True)
class ConfigChange:
    interface: str
    value: str | None


class ComwareConfigAdapter:
    """Running-state adapter for reversible managed fields."""

    _interface = re.compile(r"interface ([A-Za-z][A-Za-z0-9/-]{0,63})", re.ASCII)
    _description = re.compile(r"description ([A-Za-z0-9][A-Za-z0-9 ._/-]{0,79})", re.ASCII)

    @classmethod
    def plan(cls, commands: tuple[str, ...]) -> list[ConfigChange]:
        if len(commands) == 1 and (match := _SYSNAME.fullmatch(commands[0])):
            return [ConfigChange("", match[1])]
        changes = []
        active = ""
        for command in commands:
            if not active and (match := cls._interface.fullmatch(command)):
                if re.match(r"(?i)^(?:Vlan-interface|LoopBack|M-GigabitEthernet)", match[1]):
                    raise ValueError("管理或逻辑接口不在描述变更范围")
                active = match[1]
                continue
            if active and ((match := cls._description.fullmatch(command)) or command == "undo description"):
                if any(change.interface.casefold() == active.casefold() for change in changes):
                    raise ValueError("同一接口只能定义一次描述变更")
                changes.append(ConfigChange(active, match[1] if match else None))
                continue
            if active and command == "quit" and changes and changes[-1].interface == active:
                active = ""
                continue
            raise ValueError(f"配置命令未获支持：{command.split(maxsplit=1)[0] if command else '空命令'}")
        if active or not changes or len(changes) > 12:
            raise ValueError("接口描述配置必须完整结束，最多 12 个接口")
        return changes

    @classmethod
    def read(cls, connection, changes: list[ConfigChange]) -> dict[str, object]:
        identity = inspect_config(connection)
        raw = connection.send_command(
            "display current-configuration", read_timeout=30, strip_prompt=True, strip_command=True,
        )
        if not raw or _REJECTED.search(raw) or not any(line.strip() == "return" for line in raw.splitlines()):
            raise ValueError("运行配置回读不完整")
        normalized = "\n".join(line.rstrip() for line in raw.splitlines()).strip()
        sections: dict[str, list[str]] = {}
        active = ""
        for line in normalized.splitlines():
            if not line or not line[0].isspace():
                match = cls._interface.fullmatch(line.strip())
                active = match[1].casefold() if match else ""
                if active:
                    if active in sections:
                        raise ValueError("发现重复接口配置段")
                    sections[active] = []
            elif active:
                sections[active].append(line.strip())
        values: dict[str, str | None] = {}
        for change in changes:
            if not change.interface:
                values[""] = identity["sysname"]
                continue
            section = sections.get(change.interface.casefold())
            if section is None:
                raise ValueError(f"设备运行配置缺少现有接口 {change.interface}")
            descriptions = [line for line in section if line.startswith("description ")]
            if descriptions and (len(descriptions) != 1 or not cls._description.fullmatch(descriptions[0])):
                raise ValueError(f"接口描述无法安全还原 {change.interface}")
            values[change.interface] = descriptions[0].removeprefix("description ") if descriptions else None
        return {"identity": identity, "values": values, "sha256": sha256(normalized.encode()).hexdigest()}

    @staticmethod
    def write(connection, change: ConfigChange) -> None:
        if not change.interface:
            _write_sysname(connection, str(change.value))
            return
        connection.config_mode()
        commands = [
            f"interface {change.interface}",
            f"description {change.value}" if change.value is not None else "undo description",
        ]
        output = connection.send_config_set(commands, enter_config_mode=False, exit_config_mode=False,
                                            error_pattern=_REJECTED.pattern, cmd_verify=False, read_timeout=12)
        if _REJECTED.search(output):
            raise ValueError("设备拒绝接口描述变更")
        connection.send_command_timing("return", read_timeout=10)


def deployment_changes(device: Device, commands: tuple[str, ...], data_root: Path) -> list[ConfigChange]:
    _validate_target(device, data_root)
    return ComwareConfigAdapter.plan(commands)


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
    checkpoint: Callable[[str, dict[str, object], set[str]], None] | None = None,
    interrupted: set[str] | None = None,
) -> dict[str, object]:
    changes = deployment_changes(device, commands, context.paths.data_root)
    adapter = ComwareConfigAdapter()
    expected = {change.interface: change.value for change in changes}
    attempted: set[str] = set(interrupted or ())
    events: list[dict[str, str]] = []
    context.check_cancelled()

    def connect(operation, *, recovery=False):
        return run_netmiko_with_retry(
            device, operation, paths=context.paths, site_id=site,
            check_cancelled=None if recovery else context.check_cancelled,
        )

    def read(connection, _target):
        return adapter.read(connection, changes)

    baseline = preview["baseline"] if interrupted is not None and preview else connect(read)
    values = baseline["values"]
    diff = []
    for target, desired in expected.items():
        previous = values[target]
        label = f"interface {target}" if target else "sysname"
        diff.append(f"{label}: {previous or '（未配置）'} → {desired or '（未配置）'}")
    audit = {
        "address": device.primary_address, "baseline": baseline, "desired": expected,
        "diff": "\n".join(diff), "risk": "运行态定向变更",
        "plan_sha256": sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest(),
        "rollback_status": "NOT_REQUIRED", "events": events,
    }

    if preview is None:
        return {"status": "success", "deployment": audit}
    if any(preview.get(key) != audit[key] for key in ("address", "baseline", "desired", "plan_sha256")):
        return {"status": "failed", "message": "运行配置或设备身份已变化，请重新预览", "deployment": audit}

    def apply(connection, _target):
        if adapter.read(connection, changes) != baseline:
            raise ValueError("写入前配置基线已变化")
        for change in changes:
            context.check_cancelled()
            if values[change.interface] != change.value:
                attempted.add(change.interface)
                events.append({"phase": "write_attempted", "target": change.interface})
                if checkpoint:
                    checkpoint("WRITE_PENDING", audit, attempted)
                adapter.write(connection, change)
                events.append({"phase": "write_acknowledged", "target": change.interface})
        context.check_cancelled()
        observed = adapter.read(connection, changes)
        if observed["values"] != expected:
            raise ValueError("变更后设备回读与预期不一致")
        return observed

    def recover(connection, _target):
        observed = adapter.read(connection, changes)
        identity = observed["identity"]
        if any(identity[key] != baseline["identity"][key] for key in ("model", "host_key_sha256")):
            return "ROLLBACK_BLOCKED", observed
        for key in expected:
            observed_value = observed["values"][key]
            if observed_value != values[key] and (key not in attempted or observed_value != expected[key]):
                return "ROLLBACK_BLOCKED", observed
        for change in reversed(changes):
            if observed["values"][change.interface] != values[change.interface]:
                adapter.write(connection, ConfigChange(change.interface, values[change.interface]))
        final = adapter.read(connection, changes)
        status = "ROLLBACK_SUCCEEDED" if final == baseline else "MANUAL_INTERVENTION_REQUIRED"
        return status, final

    if interrupted is not None:
        events.append({"phase": "ROLLBACK_RUNNING", "target": ""})
        try:
            rollback, observed = connect(recover, recovery=True)
        except Exception:
            rollback, observed = "ROLLBACK_FAILED", None
        audit.update(rollback_status=rollback, restored=rollback == "ROLLBACK_SUCCEEDED", observed=observed)
        return {"status": "failed", "message": "前次配置写入中断，已检查恢复结果，请重新预览", "deployment": audit}

    try:
        observed = connect(apply)
    except Exception as error:
        if attempted:
            events.append({"phase": "ROLLBACK_PENDING", "target": ""})
            try:
                if checkpoint:
                    checkpoint("ROLLBACK_PENDING", audit, attempted)
                events.append({"phase": "ROLLBACK_RUNNING", "target": ""})
                rollback, observed = connect(recover, recovery=True)
            except Exception:
                rollback, observed = "ROLLBACK_FAILED", None
            audit.update(rollback_status=rollback, restored=rollback == "ROLLBACK_SUCCEEDED", observed=observed)
        message = redact_web_task_text(sanitize_sensitive_text(str(error), device))
        return {"status": "failed", "message": message, "deployment": {**audit, "verified": False}}
    if checkpoint:
        checkpoint("VERIFIED", {**audit, "observed": observed, "verified": True}, attempted)
    return {"status": "success", "deployment": {**audit, "verified": True, "changed": bool(attempted), "observed": observed}}
