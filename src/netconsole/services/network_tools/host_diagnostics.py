from __future__ import annotations

import ipaddress
import locale
import os
from pathlib import Path
import re
import subprocess
from typing import Literal

from netconsole.utils.text_encoding import decode_bytes_with_fallback


def host_diagnostic_command(kind: Literal["traceroute", "dns", "single_ping", "repeat_ping", "interfaces", "iperf_client", "wireless_scan"], target: str, *, count: int | None = None) -> list[str]:
    """Shared validated fixed native utility command; does not start a process."""
    target = target.strip()
    if kind == "repeat_ping":
        if type(count) is not int or not 2 <= count <= 10:
            raise ValueError("有限连续 Ping 次数须为 2–10")
    elif count is not None:
        raise ValueError("此诊断不支持指定次数")
    if kind in ("traceroute", "single_ping", "repeat_ping"):
        try:
            address = ipaddress.ip_address(target)
            if "%" in target or (kind in ("single_ping", "repeat_ping") and (address.is_unspecified or address.is_multicast or str(address) == "255.255.255.255")):
                raise ValueError
            target = str(address)
        except ValueError as exc:
            raise ValueError("请输入单个 IPv4 或 IPv6 地址") from exc
        if kind == "traceroute":
            program, arguments = "tracert.exe", ["-d", "-h", "12", "-w", "500", target]
        else:
            program, arguments = "ping.exe", [f"-{address.version}", "-n", str(count if kind == "repeat_ping" else 1), "-w", "1000", target]
    elif kind == "iperf_client":
        # One explicit bounded diagnostic. No arbitrary executable, remote
        # runner, legacy task/store, server process or unbounded traffic.
        try:
            host, port_text = target.split(":")
            address = ipaddress.IPv4Address(host)
            if address.is_unspecified or address.is_multicast or str(address) == "255.255.255.255":
                raise ValueError
            if not re.fullmatch(r"[1-9][0-9]{0,4}", port_text) or not 1 <= int(port_text) <= 65535:
                raise ValueError
        except ValueError as exc:
            raise ValueError("请输入明确的 IPv4 地址和有效端口") from exc
        from netconsole.core.runtime_environment import app_root
        from netconsole.services.network_tools.iperf_runner import IperfClientConfig, build_iperf_client_args
        root = app_root().resolve()
        for candidate in (root / "tools/windows-x64/iperf3/iperf3.exe", root / "resources/tools/windows-x64/iperf3/iperf3.exe"):
            if os.name == "nt" and candidate.is_file() and candidate.resolve().is_relative_to(root):
                return build_iperf_client_args(candidate.resolve(), IperfClientConfig(
                    server_ip=str(address), port=int(port_text), duration_seconds=3,
                    protocol="TCP", parallel=1, target_bandwidth="1M", direction="upload",
                ))
        raise ValueError("当前产品缺少随包 iPerf3 工具")
    elif kind == "wireless_scan":
        if target != "local":
            raise ValueError("无线扫描仅支持本机")
        program, arguments = "netsh.exe", ["wlan", "show", "networks", "mode=bssid"]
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


def run_host_diagnostic(kind: Literal["traceroute", "dns", "single_ping", "interfaces", "iperf_client", "wireless_scan"], target: str) -> str:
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
