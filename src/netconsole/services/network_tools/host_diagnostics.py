from __future__ import annotations

import ipaddress
import locale
import os
from pathlib import Path
import re
import subprocess
from typing import Literal

from netconsole.utils.text_encoding import decode_bytes_with_fallback


def host_diagnostic_command(kind: Literal["traceroute", "dns", "single_ping", "interfaces"], target: str) -> list[str]:
    """Shared validated fixed native utility command; does not start a process."""
    target = target.strip()
    if kind in ("traceroute", "single_ping"):
        try:
            address = ipaddress.ip_address(target)
            if "%" in target or (kind == "single_ping" and (address.is_unspecified or address.is_multicast or str(address) == "255.255.255.255")):
                raise ValueError
            target = str(address)
        except ValueError as exc:
            raise ValueError("请输入单个 IPv4 或 IPv6 地址") from exc
        if kind == "traceroute":
            program, arguments = "tracert.exe", ["-d", "-h", "12", "-w", "500", target]
        else:
            program, arguments = "ping.exe", [f"-{address.version}", "-n", "1", "-w", "1000", target]
    elif kind == "interfaces":
        if target != "local":
            raise ValueError("网卡诊断仅支持本机")
        program, arguments = "ipconfig.exe", ["/all"]
    elif kind == "dns":
        target = target.rstrip(".").encode("idna").decode("ascii")
        if len(target) > 253 or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in target.split(".")):
            raise ValueError("请输入单个 DNS 主机名")
        program, arguments = "nslookup.exe", ["-timeout=2", "-retry=1", target + "."]
    else:
        raise ValueError("未知网络诊断类型")
    root = Path(os.environ.get("SystemRoot", "C:/Windows"))
    executable = root / "System32" / program
    if os.name != "nt" or not executable.is_file():
        raise ValueError("当前系统缺少该网络诊断组件")
    return [str(executable), *arguments]


def run_host_diagnostic(kind: Literal["traceroute", "dns", "single_ping", "interfaces"], target: str) -> str:
    command=host_diagnostic_command(kind,target)
    try:
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("网络诊断未能在时限内完成") from exc
    return decode_bytes_with_fallback(result.stdout, encodings=("utf-8", "oem", locale.getpreferredencoding(False))).text.strip()
