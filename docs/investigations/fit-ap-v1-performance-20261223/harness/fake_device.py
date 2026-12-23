"""Deterministic in-process fake H3C AC / switch / FIT-AP for the NetConsole chain.

Only the transport is replaced: ``netconsole.services.netmiko_connection.ConnectHandler``.
Command whitelists, parsers, matching, persistence, raw capture, job events and
task storage all run unchanged.

Behaviour is controlled by environment variables (all optional):
  NC_FAKE_SITE       path of the site model JSON produced by seed_site.py
  NC_FAKE_CONNECT_MS login latency per connection
  NC_FAKE_CMD_MS     latency per command (models netmiko send_command_timing idle wait)
  NC_FAKE_{SW,AC,AP}_CMD_MS  per-role override of NC_FAKE_CMD_MS
  NC_FAKE_JITTER_PCT deterministic +/- per-host spread applied to latencies
  NC_FAKE_FAIL_PCT   percentage of FIT-AP logins that raise (deterministic by AP index)
  NC_FAKE_FAIL_MS    time spent before a failing login raises
  NC_FAKE_HANG_PCT   percentage of FIT-APs whose transceiver command blocks NC_FAKE_HANG_MS
  NC_FAKE_HANG_MS    block duration for hung commands
  NC_FAKE_PAD_KB     extra bytes appended to every FIT-AP command output (large-echo test)
  NC_FAKE_ERR_CHARS  length of the failure message text
  NC_FAKE_STATS      directory where per-process connection statistics are written
"""

from __future__ import annotations

import atexit
import json
import os
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()
_STATE = {"active": 0, "max_active": 0, "connects": 0, "commands": 0,
          "connect_failures": 0, "ap_max_active": 0, "ap_active": 0,
          "sw_active": 0, "sw_max_active": 0, "events": []}
_MODEL: dict | None = None


def _env_int(name: str, default: int = 0) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def model() -> dict:
    global _MODEL
    if _MODEL is None:
        _MODEL = json.loads(Path(os.environ["NC_FAKE_SITE"]).read_text(encoding="utf-8"))
    return _MODEL


def _dump_stats() -> None:
    target = os.environ.get("NC_FAKE_STATS")
    if not target or not _STATE["connects"]:
        return
    path = Path(target)
    path.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in _STATE.items() if k != "events"}
    payload["pid"] = os.getpid()
    payload["events"] = _STATE["events"]
    (path / f"fake-{os.getpid()}.json").write_text(json.dumps(payload), encoding="utf-8")


atexit.register(_dump_stats)


def _pct_hit(index: int, pct: int) -> bool:
    # Deterministic, evenly spread selection of `pct` percent of indexes.
    return pct > 0 and ((index * 37) % 100) < pct


class FakeConnection:
    def __init__(self, **params: object) -> None:
        self.host = str(params.get("host") or params.get("ip") or "")
        data = model()
        self.kind = ("ac" if self.host in data["acs"] else
                     "switch" if self.host in data["switches"] else
                     "ap" if self.host in data["aps"] else "unknown")
        started = time.time()
        if self.kind == "unknown":
            raise ConnectionError(f"fake: unknown host {self.host}")
        if self.kind == "ap":
            ap = data["aps"][self.host]
            fail_pct = _env_int("NC_FAKE_FAIL_PCT")
            if _pct_hit(ap["index"], fail_pct):
                time.sleep(_env_int("NC_FAKE_FAIL_MS") / 1000)
                with _LOCK:
                    _STATE["connect_failures"] += 1
                detail = "TCP connection to device failed. " * 1
                size = _env_int("NC_FAKE_ERR_CHARS", 120)
                message = (detail * (size // len(detail) + 1))[:size]
                raise TimeoutError(message)
        time.sleep(_env_int("NC_FAKE_CONNECT_MS") / 1000)
        with _LOCK:
            _STATE["connects"] += 1
            _STATE["active"] += 1
            _STATE["max_active"] = max(_STATE["max_active"], _STATE["active"])
            key = {"ap": "ap", "switch": "sw"}.get(self.kind)
            if key:
                _STATE[f"{key}_active"] += 1
                _STATE[f"{key}_max_active"] = max(_STATE[f"{key}_max_active"], _STATE[f"{key}_active"])
        self._opened = started
        self._closed = False

    # netmiko surface used by NetConsole
    def send_command_timing(self, command: str, **_kwargs: object) -> str:
        return self._run(command)

    def send_command(self, command: str, **_kwargs: object) -> str:
        return self._run(command)

    def send_command_expect(self, command: str, **_kwargs: object) -> str:
        return self._run(command)

    def find_prompt(self) -> str:
        return "<fake>"

    def write_channel(self, _data: str) -> None:
        return None

    def read_channel(self) -> str:
        return ""

    def disconnect(self) -> None:
        if self._closed:
            return
        self._closed = True
        with _LOCK:
            _STATE["active"] -= 1
            key = {"ap": "ap", "switch": "sw"}.get(self.kind)
            if key:
                _STATE[f"{key}_active"] -= 1
            _STATE["events"].append((self.kind, self.host, round(self._opened, 4), round(time.time(), 4)))

    # outputs
    def _run(self, command: str) -> str:
        with _LOCK:
            _STATE["commands"] += 1
        data = model()
        role = {"ac": "AC", "switch": "SW", "ap": "AP"}[self.kind]
        base = _env_int(f"NC_FAKE_{role}_CMD_MS", _env_int("NC_FAKE_CMD_MS"))
        jitter = _env_int("NC_FAKE_JITTER_PCT")
        spread = ((sum(self.host.encode()) * 7919) % 201 - 100) / 100.0
        delay = base * (1 + spread * jitter / 100) / 1000
        if self.kind == "ap":
            ap = data["aps"][self.host]
            if command == "display transceiver diagnosis interface" and _pct_hit(ap["index"], _env_int("NC_FAKE_HANG_PCT")):
                delay = _env_int("NC_FAKE_HANG_MS") / 1000
        if delay:
            time.sleep(delay)
        command = command.strip()
        if command == "screen-length disable":
            return ""
        if self.kind == "ap":
            text = _ap_output(data, data["aps"][self.host], command)
            pad = _env_int("NC_FAKE_PAD_KB")
            if pad and command.startswith("display"):
                line = "% padding line for large echo test ------------------------------\n"
                text += line * (pad * 1024 // len(line))
            return text
        if self.kind == "switch":
            return _switch_output(data["switches"][self.host], command)
        return _ac_output(data["acs"][self.host], command)


def _transceiver_block(interface: str, rx: float, tx: float) -> str:
    return (
        f"{interface} transceiver diagnostic information:\n"
        "  Current diagnostic parameters:\n"
        "    Temp.(\u00b0C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\n"
        f"    35        3.24       14.85    {rx:<13.2f} {tx:.2f}\n"
        "  Alarm thresholds:\n"
        "          Temp.(\u00b0C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\n"
        "    High  85        3.60       60.00    -3.00         -1.00\n"
        "    Low   -5        3.00       0.00     -19.00        -11.00\n"
    )


def _ap_output(data: dict, ap: dict, command: str) -> str:
    switch = data["switches"][ap["switch_ip"]]
    if command == "display lldp neighbor-information list":
        return (
            "Chassis ID : * -- -- Nearest nontpmr bridge neighbor\n"
            "             # -- -- Nearest customer bridge neighbor\n"
            "             Default -- -- Nearest bridge neighbor\n"
            "Local Interface Chassis ID      Port ID                         System Name\n"
            f"GE1/0/1         {switch['mac']}  GigabitEthernet1/0/{ap['port_no']:<14} {switch['sysname']}\n"
        )
    if command == "display transceiver diagnosis interface":
        return _transceiver_block("GigabitEthernet1/0/1", ap["rx"], ap["tx"])
    return ""


def _switch_output(switch: dict, command: str) -> str:
    if command == "display interface brief":
        rows = ["Brief information on interfaces in bridge mode:",
                "Link: ADM - administratively down; Stby - standby",
                "Interface            Link Speed   Duplex Type PVID Description"]
        rows += [f"GE1/0/{p['port_no']:<14} UP   1G      F(a)   A    921  To AP {p['ap_name']}" for p in switch["ports"]]
        return "\n".join(rows) + "\n"
    if command == "display transceiver diagnosis interface":
        return "".join(
            _transceiver_block(f"GigabitEthernet1/0/{p['port_no']}", p["sw_rx"], p["sw_tx"])
            for p in switch["ports"]
        )
    if command == "display lldp neighbor-information list":
        rows = ["Local Interface    Chassis ID          Port ID             System Name"]
        rows += [f"GE1/0/{p['port_no']:<12} {p['ap_mac']}      GigabitEthernet1/0/1 {p['ap_name']}" for p in switch["ports"]]
        return "\n".join(rows) + "\n"
    return ""


def _ac_output(ac: dict, command: str) -> str:
    aps = ac["aps"]
    if command == "display version":
        return ("H3C Comware Software, Version 7.1.064, Release 5457P03\n"
                "Copyright (c) 2004-2022 New H3C Technologies Co., Ltd. All rights reserved.\n"
                "H3C WX3540H uptime is 12 weeks, 3 days, 4 hours, 5 minutes\n")
    if command == "display wlan ap all":
        rows = [f"Total number of APs: {len(aps)}", f"Total number of connected APs: {len(aps)}",
                "Total AP licenses: 60000", "Local AP licenses: 60000", "",
                "AP name         APID  State  Model       Serial ID       Group name     Online time",
                "-" * 83]
        rows += [f"{a['name']:<15} {a['apid']:<5} R      WA6320-HCL  {a['serial']:<15} default-group  12 days" for a in aps]
        return "\n".join(rows) + "\n"
    if command == "display wlan ap all address":
        rows = ["AP name         IP address      MAC address", "-" * 44]
        rows += [f"{a['name']:<15} {a['ip']:<15} {a['mac']}" for a in aps]
        return "\n".join(rows) + "\n"
    if command == "display wlan ap all radio":
        rows = ["AP name         RID  Channel  Bandwidth  TxPower", "-" * 48]
        for a in aps:
            rows.append(f"{a['name']:<15} 1    1        20         15")
            rows.append(f"{a['name']:<15} 2    149      80         17")
        return "\n".join(rows) + "\n"
    return ""


def connect_handler(**kwargs: object) -> FakeConnection:
    kwargs.pop("_netconsole_paths", None)
    kwargs.pop("_netconsole_site_id", None)
    kwargs.pop("_netconsole_protocol", None)
    return FakeConnection(**kwargs)
