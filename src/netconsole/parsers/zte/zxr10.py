from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from netconsole.core.optical_severity_engine import normalize_zte_optical_record
from netconsole.models.trackside_switch import (
    ParseStatus,
    ParserVerificationStatus,
)
from netconsole.utils.text_encoding import (
    PAGER_PROMPT_RE,
    clean_interactive_device_text,
)

T = TypeVar("T")

PROMPT_OR_COMMAND_RE = re.compile(
    r"^\s*(?:[A-Za-z0-9_.:/()-]+(?:\(config[^)]*\))?[>#]\s*)?"
    r"show\s+\S+",
    re.IGNORECASE,
)
INTERFACE_NAME_RE = re.compile(
    r"^(?:gei|xgei|xgeis|xxvgei|xlgei|cgei)-\d+(?:/\d+){3}(?::\d+)?$|"
    r"^sci-[A-Za-z0-9/.:_-]+$|^mgmt_eth$",
    re.IGNORECASE,
)
TRACKSIDE_PHYSICAL_PREFIXES = (
    "gei-",
    "xgei-",
    "xgeis-",
    "xxvgei-",
    "xlgei-",
    "cgei-",
)
MISSING_VALUES = {"", "n/a", "na", "---", "unsupported", "offline"}
UNSUPPORTED_MARKERS = (
    "invalid command",
    "unrecognized command",
    "% invalid input",
    "invalid input",
    "incomplete command",
    "ambiguous command",
)
ZTE_PARSER_VERSION = "zte-zxr10-switch.mixed-evidence.v2"
ZTE_VERIFICATION_STATUS = ParserVerificationStatus.DOCUMENT_SAMPLE_ONLY.value
ZTE_STABLE_DETAIL_FIELDS = frozenset(
    {
        "temperature",
        "voltage",
        "bias_current",
        "module_serial_number",
        "module_vendor",
        "transmission_distance",
        "connector_type",
        "transceiver_mode",
        "vendor_part_number",
        "vendor_revision",
        "vendor_serial_number",
    }
)


@dataclass(frozen=True)
class ZteParseResult(Generic[T]):
    value: T
    warnings: tuple[str, ...] = field(default_factory=tuple)
    status: str = "OK"

    @property
    def parser_version(self) -> str:
        return ZTE_PARSER_VERSION

    @property
    def verification_status(self) -> str:
        if self.status == ParseStatus.SAMPLE_REQUIRED.value:
            return ParserVerificationStatus.SAMPLE_REQUIRED.value
        return ZTE_VERIFICATION_STATUS


def normalize_zte_cli_text(raw: object, *, remove_pager: bool = True) -> str:
    return clean_interactive_device_text(raw, remove_pager=remove_pager)


def parse_device_identity(raw: str) -> ZteParseResult[dict[str, object | None]]:
    text = normalize_zte_cli_text(raw)
    warnings: list[str] = []
    if not re.search(r"\bZTE\b", text, re.IGNORECASE) or not re.search(
        r"\bZXR10\b", text, re.IGNORECASE
    ):
        return ZteParseResult({}, ("输出未识别为 ZTE ZXR10 show version",), "NOT_RECOGNIZED")
    prompt_match = re.search(
        r"(?mi)^\s*(?P<name>[A-Za-z0-9_.:/()-]{1,128})[>#]\s*$", text
    )
    generic_model_match = re.search(
        r"(?mi)^\s*(?:ZTE\s+)?ZXR10\s+"
        r"(?P<model>(?!Software\b)[A-Za-z0-9][A-Za-z0-9-]*)\s*$",
        text,
    )
    generic_version_match = re.search(
        r"Version\s*:\s*(?:[A-Za-z0-9-]+\s+)*?"
        r"(?P<version>V\d+(?:\.\d+){1,3}(?:B\d+)?)",
        text,
        re.IGNORECASE,
    )
    generic_uptime_match = re.search(
        r"(?:System uptime|Uptime)\s+is\s+"
        r"(?:(\d+)\s+day\(s\),?\s*)?"
        r"(?:(\d+)\s+hour\(s\),?\s*)?"
        r"(?:(\d+)\s+minute\(s\),?\s*)?"
        r"(?:(\d+)\s+second\(s\))?",
        text,
        re.IGNORECASE,
    )
    generic_uptime_seconds = _uptime_seconds(generic_uptime_match)
    supported_5960 = bool(
        re.search(r"\b(?:59X|5960X)-ES\b", text, re.IGNORECASE)
        or re.search(r"\b5960X-[A-Za-z0-9-]+-ES\b", text, re.IGNORECASE)
    )
    supported_c89e = bool(re.search(r"\bC89E(?:-\d+)?\b", text, re.IGNORECASE))
    if not (supported_5960 or supported_c89e):
        model = (
            generic_model_match.group("model").upper()
            if generic_model_match
            else "UNKNOWN"
        )
        unsupported_warnings = [
            "ZTE ZXR10 型号不属于当前支持的 C89E 或 5960X-ES 范围"
        ]
        return ZteParseResult(
            {
                "vendor": "ZTE",
                "platform": "ZXR10",
                "platform_family": "ZXR10",
                "product_family": model.split("-", 1)[0],
                "model": model,
                "software_version": (
                    generic_version_match.group("version").upper()
                    if generic_version_match
                    else None
                ),
                "uptime_seconds": generic_uptime_seconds,
                "uptime": (
                    str(generic_uptime_seconds)
                    if generic_uptime_seconds is not None
                    else None
                ),
                "system_name": prompt_match.group("name") if prompt_match else None,
                "raw_command": "show version",
                **_parser_metadata(
                    ParseStatus.UNSUPPORTED, warnings=unsupported_warnings
                ),
            },
            tuple(unsupported_warnings),
            "UNSUPPORTED_MODEL",
        )

    version_match = generic_version_match
    build_match = re.search(r"(?mi)^\s*Built on\s+(.+?)\s*$", text)
    image_match = re.search(r"(?mi)^\s*System image file is\s*<([^>]+)>", text)
    board_match = re.search(r"(?mi)^\s*Board Name\s*:\s*(.+?)\s*$", text)
    uptime_match = re.search(
        r"(?:System uptime|Uptime)\s+is\s+"
        r"(?:(\d+)\s+day\(s\),?\s*)?"
        r"(?:(\d+)\s+hour\(s\),?\s*)?"
        r"(?:(\d+)\s+minute\(s\),?\s*)?"
        r"(?:(\d+)\s+second\(s\))?",
        text,
        re.IGNORECASE,
    )
    software_version = version_match.group("version").upper() if version_match else None
    if not software_version:
        warnings.append("未解析到软件版本")
    base_match = re.match(r"(V\d+(?:\.\d+){3})", software_version or "", re.IGNORECASE)
    uptime_seconds = _uptime_seconds(uptime_match)
    if uptime_seconds is None:
        warnings.append("未解析到运行时长")
    board_name = board_match.group(1).strip() if board_match else None
    model = (
        generic_model_match.group("model").upper()
        if supported_c89e and generic_model_match
        else "5960X-ES"
    )
    if supported_5960 and board_name and re.search(
        r"5960X-[A-Za-z0-9-]+-ES", board_name, re.IGNORECASE
    ):
        model = board_name
    product_family = "C89E" if supported_c89e else "5960X-ES"
    return ZteParseResult(
        {
            "vendor": "ZTE",
            "platform": "ZXR10",
            "platform_family": "ZXR10",
            "product_family": product_family,
            "model": model,
            "software_version": software_version,
            "build_version": software_version,
            "base_version": base_match.group(1).upper() if base_match else None,
            "build_time": build_match.group(1).strip() if build_match else None,
            "image_file": image_match.group(1).strip() if image_match else None,
            "uptime_seconds": uptime_seconds,
            "uptime": str(uptime_seconds) if uptime_seconds is not None else None,
            "board_name": board_name,
            "system_name": prompt_match.group("name") if prompt_match else None,
            "raw_command": "show version",
            **_parser_metadata(ParseStatus.PARSED, warnings=warnings),
        },
        tuple(warnings),
    )


def _uptime_seconds(match: re.Match[str] | None) -> int | None:
    if match is None:
        return None
    days, hours, minutes, seconds = (int(value or 0) for value in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def parse_interfaces(raw: str) -> ZteParseResult[list[dict[str, object | None]]]:
    text = normalize_zte_cli_text(raw)
    rows: list[dict[str, object | None]] = []
    warnings: list[str] = []
    header_seen = False
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if re.match(
            r"^Interface\s+Attribute\s+Mode\s+BW\s+Admin\s+Phy\s+Prot(?:\s+Description)?$",
            line,
            re.IGNORECASE,
        ):
            header_seen = True
            continue
        if not line or PROMPT_OR_COMMAND_RE.match(line) or PAGER_PROMPT_RE.search(line):
            continue
        parts = line.split(None, 7)
        if not parts or not INTERFACE_NAME_RE.fullmatch(parts[0]):
            continue
        if len(parts) < 7:
            warnings.append(f"第 {line_number} 行接口字段不足")
            continue
        admin, physical, protocol = (value.casefold() for value in parts[4:7])
        oper_status = _oper_status(admin, physical, protocol)
        media = parts[1]
        name = parts[0]
        rows.append(
            {
                "interface_name": name,
                "normalized_name": name.casefold(),
                "media_attribute": media.casefold(),
                "media_type": media.casefold(),
                "duplex_mode": parts[2],
                "duplex": parts[2],
                "bandwidth": parts[3],
                "speed": parts[3],
                "admin_status": admin,
                "physical_status": physical,
                "protocol_status": protocol,
                "admin_up": admin == "up",
                "physical_up": physical == "up",
                "protocol_up": protocol == "up",
                "oper_status": oper_status,
                "link_status": oper_status,
                "description": parts[7].strip() if len(parts) == 8 else "",
                "category": _interface_category(name),
                "interface_type": None,
                "port_status": None,
                "trackside_candidate": name.casefold().startswith(
                    TRACKSIDE_PHYSICAL_PREFIXES
                ),
                "raw_line": raw_line,
                **_parser_metadata(ParseStatus.PARSED),
            }
        )
    if not header_seen:
        warnings.append("未找到 show interface brief 表头")
    status = "PARSE_FAILED" if not header_seen else ("OK" if rows else "EMPTY")
    return ZteParseResult(rows, tuple(warnings), status)


def parse_interface_detail(raw: str) -> ZteParseResult[dict[str, object | None]]:
    text = normalize_zte_cli_text(raw)
    warnings: list[str] = []
    header = re.search(
        r"(?mi)^\s*(?P<name>[A-Za-z][A-Za-z0-9/.:_-]+)\s+is\s+"
        r"(?P<state>up|down),\s*ifindex\s*:\s*(?P<ifindex>\d+)",
        text,
    )
    if not header:
        return ZteParseResult({}, ("未找到接口详情起始行",), "PARSE_FAILED")
    item: dict[str, object | None] = {
        "interface_name": header.group("name"),
        "normalized_name": header.group("name").casefold(),
        "ifindex": int(header.group("ifindex")),
        "physical_status": header.group("state").casefold(),
        "link_status": header.group("state").upper(),
        "raw_line": header.group(0),
        **_parser_metadata(ParseStatus.PARSED),
    }
    line_protocol = re.search(
        r"(?mi)^\s*Line protocol is\s+(up|down),"
        r"\s*IPv4 protocol is\s+(up|down),\s*IPv6 protocol is\s+(up|down),?",
        text,
    )
    if line_protocol:
        item.update(
            {
                "protocol_status": line_protocol.group(1).casefold(),
                "ipv4_protocol_status": line_protocol.group(2).casefold(),
                "ipv6_protocol_status": line_protocol.group(3).casefold(),
            }
        )
    else:
        warnings.append("未解析到 Line protocol 状态")
    scalar_patterns: tuple[tuple[str, str], ...] = (
        ("detected_status", r"(?mi)^\s*detected status is\s+(.+?)\s*$"),
        ("last_physical_up_time", r"(?mi)^\s*Last (?:physical|line protocol) up time\s*:\s*(.+?)\s*$"),
        ("last_physical_down_time", r"(?mi)^\s*Last (?:physical|line protocol) down time\s*:\s*(.+?)\s*$"),
        ("port_media", r"(?mi)^\s*The port is\s+(.+?)\s*$"),
        ("negotiation", r"(?mi)^\s*Negotiation\s+(.+?)\s*$"),
        ("bandwidth", r"(?mi)^\s*BW\s+(.+?)\s*$"),
        ("description", r"(?mi)^\s*Description\s*:\s*(.+?)\s*$"),
    )
    for field_name, pattern in scalar_patterns:
        match = re.search(pattern, text)
        if match:
            item[field_name] = match.group(1).strip()
    item["speed"] = item.get("bandwidth")
    mac_match = re.search(
        r"(?mi)^\s*Hardware is .+?,\s*address is\s+([0-9A-Fa-f.:-]+)\s*$", text
    )
    if mac_match:
        item["mac_address"] = _normalize_mac(mac_match.group(1))
    input_match = re.search(r"(?mi)^\s*Input\s*:\s*(.+?)\s*$", text)
    output_match = re.search(r"(?mi)^\s*Output\s*:\s*(.+?)\s*$", text)
    item["input_rate"] = input_match.group(1).strip() if input_match else None
    item["output_rate"] = output_match.group(1).strip() if output_match else None
    counter_fields = {
        "crc_error": "In_CRC_ERROR",
        "drop_events": "In_DropEvents",
        "symbol_error": "In_SymbolError",
        "mac_rx_error": "In_MacRxError",
    }
    for field_name, label in counter_fields.items():
        match = re.search(rf"\b{re.escape(label)}\s+(\S+)", text, re.IGNORECASE)
        item[field_name] = _optional_number(match.group(1)) if match else None
    item["media_type"] = item.get("port_media")
    item["warnings"] = list(warnings)
    return ZteParseResult(item, tuple(warnings))


def parse_optical_summary(raw: str) -> ZteParseResult[list[dict[str, object | None]]]:
    text = normalize_zte_cli_text(raw)
    rows: list[dict[str, object | None]] = []
    warnings: list[str] = []
    header_seen = False
    header_has_mode = False
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        header_match = re.match(
            r"^Interface\s+Type\s+Wavelength\s+RxPower\(dBm\)\s+"
            r"TxPower\(dBm\)\s+Status(?:\s+Mode)?$",
            line,
            re.IGNORECASE,
        )
        if header_match:
            header_seen = True
            header_has_mode = line.casefold().endswith(" mode")
            continue
        if not line or PROMPT_OR_COMMAND_RE.match(line):
            continue
        parts = line.split()
        if not parts or not INTERFACE_NAME_RE.fullmatch(parts[0]):
            continue
        interface_name = parts[0]
        if len(parts) >= 2 and parts[1].casefold() == "offline":
            rows.append(
                normalize_zte_optical_record(
                    {
                    "interface_name": interface_name,
                    "module_online": False,
                    "module_present": False,
                    "dom_supported": False,
                    "device_reported_status": "offline",
                    "threshold_source": "zte_brief",
                    "vendor_status": "offline",
                    "normalized_status": "NO_MODULE",
                    "status": "no_module",
                    "raw_output": "",
                    **_parser_metadata(ParseStatus.PARSED),
                    }
                )
            )
            continue
        data_parts = parts[:-1] if header_has_mode and len(parts) >= 7 else parts
        transceiver_mode = parts[-1] if header_has_mode and len(parts) >= 7 else None
        if len(data_parts) < 6:
            warnings.append(f"第 {line_number} 行光模块摘要字段不足")
            continue
        rx_value, rx_low, rx_high = _parse_power_threshold(data_parts[-3])
        tx_value, tx_low, tx_high = _parse_power_threshold(data_parts[-2])
        vendor_status = data_parts[-1]
        normalized_status = _normalize_optical_status(
            vendor_status, rx_value, tx_value
        )
        rows.append(
            normalize_zte_optical_record(
                {
                "interface_name": interface_name,
                "module_online": True,
                "module_present": True,
                "dom_supported": any(
                    value is not None for value in (rx_value, tx_value)
                ),
                "module_type": " ".join(data_parts[1:-4]),
                "module_model": " ".join(data_parts[1:-4]),
                "transceiver_mode": transceiver_mode,
                "wavelength_nm": _optional_number(data_parts[-4]),
                "wavelength": _optional_number(data_parts[-4]),
                "rx_power_dbm": rx_value,
                "rx_power": rx_value,
                "rx_low_alarm_dbm": rx_low,
                "rx_high_alarm_dbm": rx_high,
                "rx_low_threshold_dbm": rx_low,
                "rx_high_threshold_dbm": rx_high,
                "rx_low_alarm": rx_low,
                "rx_high_alarm": rx_high,
                "tx_power_dbm": tx_value,
                "tx_power": tx_value,
                "tx_low_alarm_dbm": tx_low,
                "tx_high_alarm_dbm": tx_high,
                "tx_low_threshold_dbm": tx_low,
                "tx_high_threshold_dbm": tx_high,
                "tx_low_alarm": tx_low,
                "tx_high_alarm": tx_high,
                "vendor_status": vendor_status,
                "device_reported_status": vendor_status,
                "threshold_source": "zte_brief",
                "normalized_status": normalized_status,
                "status": normalized_status.casefold(),
                "raw_output": "",
                **_parser_metadata(ParseStatus.PARSED),
                }
            )
        )
    if not header_seen:
        warnings.append("未找到 show opticalinfo brief 表头")
    status = "PARSE_FAILED" if not header_seen else ("OK" if rows else "EMPTY")
    return ZteParseResult(rows, tuple(warnings), status)


def parse_interface_switchport_config(
    raw: str,
) -> ZteParseResult[list[dict[str, object | None]]]:
    """从脱敏 running-config 中提取接口二层配置，不推断局点管理 VLAN。"""

    text = normalize_zte_cli_text(raw)
    rows: list[dict[str, object | None]] = []
    current: dict[str, object | None] | None = None

    def finish() -> None:
        nonlocal current
        if current is not None:
            rows.append(current)
        current = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        interface_match = re.fullmatch(
            r"interface\s+([A-Za-z][A-Za-z0-9/.:_-]+)", line, re.IGNORECASE
        )
        if interface_match:
            finish()
            interface_name = interface_match.group(1)
            current = {
                "interface_name": interface_name,
                "normalized_name": interface_name.casefold(),
                "description": None,
                "switchport_mode": None,
                "tagged_vlans": [],
                "untagged_vlans": [],
                "native_vlan": None,
                **_parser_metadata(ParseStatus.PARSED),
            }
            continue
        if current is None:
            continue
        description_match = re.fullmatch(r"description\s+(.+)", line, re.IGNORECASE)
        if description_match:
            current["description"] = description_match.group(1).strip()
            continue
        mode_match = re.fullmatch(r"switchport\s+mode\s+(\S+)", line, re.IGNORECASE)
        if mode_match:
            current["switchport_mode"] = mode_match.group(1).casefold()
            continue
        native_match = re.fullmatch(
            r"switchport\s+hybrid\s+native\s+vlan\s+(\d+)",
            line,
            re.IGNORECASE,
        )
        if native_match:
            current["native_vlan"] = int(native_match.group(1))
            continue
        vlan_match = re.fullmatch(
            r"switchport\s+hybrid\s+vlan\s+(.+?)\s+(tag|untag)",
            line,
            re.IGNORECASE,
        )
        if vlan_match:
            field_name = (
                "tagged_vlans"
                if vlan_match.group(2).casefold() == "tag"
                else "untagged_vlans"
            )
            current[field_name] = _parse_vlan_values(vlan_match.group(1))
    finish()
    return ZteParseResult(rows, (), "OK" if rows else "EMPTY")


def parse_optical_detail(
    raw: str, interface_name: str | None = None
) -> ZteParseResult[dict[str, object | None]]:
    text = normalize_zte_cli_text(raw)
    warnings: list[str] = []
    selected_interface = str(interface_name or "").strip()
    if not selected_interface:
        for line in text.splitlines():
            value = line.strip()
            if INTERFACE_NAME_RE.fullmatch(value):
                selected_interface = value
                break
    online = bool(re.search(r"The optical module is online", text, re.IGNORECASE))
    offline = bool(re.search(r"The optical module is offline|\boffline\b", text, re.IGNORECASE))
    fields: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if ":" not in line or PROMPT_OR_COMMAND_RE.match(line):
            continue
        key, value = line.split(":", 1)
        fields[_normalize_key(key)] = value.strip()
    rx_power = _number_field(fields, "measured_rx_input_power")
    tx_power = _number_field(fields, "measured_tx_output_power")
    temperature = _number_field(fields, "measured_transceiver_temperature")
    voltage_1 = _number_field(fields, "supply_voltage_1")
    voltage_2 = _number_field(fields, "supply_voltage_2")
    dom_supported = any(
        value is not None for value in (rx_power, tx_power, temperature, voltage_1, voltage_2)
    )
    if not selected_interface:
        warnings.append("未解析到光模块接口名称")
    if not online and not offline and not fields:
        return ZteParseResult({}, tuple(warnings or ["光模块详情为空"]), "EMPTY")
    status = "normal" if online else "no_module" if offline else (
        "unverified" if dom_supported else "dom_unavailable"
    )
    tx_wavelength = _number_field(fields, "laser_tx_wavelength")
    rx_wavelength = _number_field(fields, "laser_rx_wavelength")
    rx_high_alarm = _number_field(
        fields, "default_rx_power_prehighalarm_thresholds"
    )
    rx_low_alarm = _number_field(
        fields, "default_rx_power_prelowalarm_thresholds"
    )
    tx_high_alarm = _number_field(
        fields, "default_tx_power_prehighalarm_thresholds"
    )
    tx_low_alarm = _number_field(
        fields, "default_tx_power_prelowalarm_thresholds"
    )
    vendor_serial_number = _text_field(fields, "vendor_sn")
    transceiver_type = _text_field(fields, "transceiver_type")
    vendor_part_number = _text_field(fields, "vendor_pn")
    transfer_distance_match = re.search(
        r"(?mi)^\s*Transfer\s+Distance\s*:\s*"
        r"9/125\(Smf\)\s+um\s+fiber\s+(\d+)\s+\(m\)",
        text,
    )
    item: dict[str, object | None] = {
        "interface_name": selected_interface,
        "module_present": not offline,
        "module_online": online,
        "dom_supported": dom_supported,
        "transceiver_type": transceiver_type,
        "module_type": transceiver_type,
        "module_model": vendor_part_number or transceiver_type,
        "connector": _text_field(fields, "connector_type_code"),
        "connector_type": _text_field(fields, "connector_type_code"),
        "transceiver_mode": _text_field(fields, "transceiver_mode"),
        "directionality": _text_field(fields, "directionality"),
        "ethernet_compliance": _text_field(fields, "ethernet_compliance_codes"),
        "transfer_distance_smf_m": (
            int(transfer_distance_match.group(1))
            if transfer_distance_match
            else None
        ),
        "transmission_distance": (
            f"{transfer_distance_match.group(1)} m"
            if transfer_distance_match
            else None
        ),
        "tx_wavelength_nm": tx_wavelength,
        "rx_wavelength_nm": rx_wavelength,
        "wavelength_nm": tx_wavelength if tx_wavelength is not None else rx_wavelength,
        "wavelength": tx_wavelength if tx_wavelength is not None else rx_wavelength,
        "rx_power_dbm": rx_power,
        "rx_power": rx_power,
        "tx_power_dbm": tx_power,
        "tx_power": tx_power,
        "tx_bias_ma": _number_field(fields, "measured_tx_bias_current"),
        "tx_bias_current_ma": _number_field(fields, "measured_tx_bias_current"),
        "bias_current": _number_field(fields, "measured_tx_bias_current"),
        "temperature_c": temperature,
        "temperature_celsius": temperature,
        "temperature": temperature,
        "supply_voltage_1_v": voltage_1,
        "supply_voltage_2_v": voltage_2,
        "voltage_v": voltage_1 if voltage_1 is not None else voltage_2,
        "voltage": voltage_1 if voltage_1 is not None else voltage_2,
        "receiver_sensitivity_dbm": _number_field(fields, "receiver_sensitivity"),
        "receiver_overload_dbm": _number_field(fields, "receiver_overload"),
        "rx_alarm_high_dbm": rx_high_alarm,
        "rx_high_alarm_dbm": rx_high_alarm,
        "rx_high_alarm": rx_high_alarm,
        "rx_alarm_low_dbm": rx_low_alarm,
        "rx_low_alarm_dbm": rx_low_alarm,
        "rx_low_alarm": rx_low_alarm,
        "tx_alarm_high_dbm": tx_high_alarm,
        "tx_high_alarm_dbm": tx_high_alarm,
        "tx_high_alarm": tx_high_alarm,
        "tx_alarm_low_dbm": tx_low_alarm,
        "tx_low_alarm_dbm": tx_low_alarm,
        "tx_low_alarm": tx_low_alarm,
        "vendor_name": _text_field(fields, "vendor_name"),
        "module_vendor": _text_field(fields, "vendor_name"),
        "vendor_part_number": vendor_part_number,
        "vendor_revision": _text_field(fields, "vendor_rev"),
        "vendor_serial_number": vendor_serial_number,
        "module_serial_number": vendor_serial_number,
        "authentication": _text_field(fields, "authentication"),
        "authentication_code": _text_field(fields, "authenticationcode"),
        "product_serial_number": _text_field(fields, "productsn"),
        "product_sn": _text_field(fields, "productsn"),
        "product_date": _text_field(fields, "productdate"),
        "speed": _text_field(fields, "speed"),
        "threshold_source": (
            "zte_detail"
            if any(
                value is not None
                for value in (
                    rx_low_alarm,
                    rx_high_alarm,
                    tx_low_alarm,
                    tx_high_alarm,
                )
            )
            else None
        ),
        "normalized_status": status.upper(),
        "status": status,
        "raw_output": "",
        **_parser_metadata(ParseStatus.PARSED, warnings=warnings),
    }
    return ZteParseResult(normalize_zte_optical_record(item), tuple(warnings))


def merge_optical_modules(
    brief_rows: list[dict[str, object | None]],
    detail_rows: list[dict[str, object | None]],
) -> list[dict[str, object | None]]:
    """按接口合并 ZTE 光模块摘要与详情，详情空值不覆盖摘要有效值。"""

    merged_by_interface = {
        _optical_interface_key(item.get("interface_name")): dict(item)
        for item in brief_rows
        if _optical_interface_key(item.get("interface_name"))
    }
    order = list(merged_by_interface)
    for detail in detail_rows:
        key = _optical_interface_key(detail.get("interface_name"))
        if not key:
            continue
        if key not in merged_by_interface:
            merged_by_interface[key] = {}
            order.append(key)
        target = merged_by_interface[key]
        for field_name, value in detail.items():
            if _is_missing_optical_value(value):
                continue
            if field_name == "interface_name" and target.get("interface_name"):
                continue
            if (
                field_name in {"status", "normalized_status", "device_reported_status"}
                and target.get(field_name)
            ):
                continue
            target[field_name] = value
    return [
        normalize_zte_optical_record(merged_by_interface[key])
        for key in order
    ]


def merge_optical_snapshot(
    existing_rows: list[dict[str, object | None]],
    current_rows: list[dict[str, object | None]],
) -> list[dict[str, object | None]]:
    """Keep detail-only identity across brief refreshes, except explicit no-module."""

    existing_by_interface = {
        _optical_interface_key(item.get("interface_name")): dict(item)
        for item in existing_rows
        if _optical_interface_key(item.get("interface_name"))
    }
    merged: list[dict[str, object | None]] = []
    for current in current_rows:
        key = _optical_interface_key(current.get("interface_name"))
        if not key:
            continue
        normalized = normalize_zte_optical_record(current)
        if normalized.get("status") != "no_module":
            previous = existing_by_interface.get(key, {})
            for field_name in ZTE_STABLE_DETAIL_FIELDS:
                if _is_missing_optical_value(normalized.get(field_name)):
                    normalized[field_name] = previous.get(field_name)
        merged.append(normalize_zte_optical_record(normalized))
    return merged


def parse_lldp_brief(
    raw: str,
) -> ZteParseResult[list[dict[str, object | None]]]:
    text = normalize_zte_cli_text(raw)
    lowered = text.casefold()
    if any(marker in lowered for marker in UNSUPPORTED_MARKERS):
        return ZteParseResult([], (), "COMMAND_UNSUPPORTED")
    if not text.strip():
        return ZteParseResult([], ("show lldp neighbor brief 返回空响应",), "PARSE_FAILED")
    if "lldp" in lowered and any(
        marker in lowered for marker in ("disable", "disabled", "not enabled")
    ):
        return ZteParseResult([], (), "LLDP_DISABLED")
    if any(
        marker in lowered
        for marker in ("no neighbor", "no lldp entry", "neighbor number: 0")
    ):
        return ZteParseResult([], (), "NO_NEIGHBOR")
    rows: list[dict[str, object | None]] = []
    warnings: list[str] = []
    header_seen = False
    current: dict[str, object | None] | None = None
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip()
        stripped = line.strip()
        if re.match(
            r"^Local\s+Interface\s+Scope\s+Chassis\s+ID\s+Port\s+ID\s+"
            r"Holdtime\s+System\s+Name$",
            stripped,
            re.IGNORECASE,
        ):
            header_seen = True
            continue
        if (
            not stripped
            or PROMPT_OR_COMMAND_RE.match(stripped)
            or re.fullmatch(r"[-=]+", stripped)
        ):
            continue
        parts = stripped.split()
        if parts and INTERFACE_NAME_RE.fullmatch(parts[0]):
            if len(parts) < 6:
                warnings.append(f"第 {line_number} 行 LLDP Brief 字段不足")
                current = None
                continue
            holdtime = _optional_int(parts[-2])
            chassis_id = parts[2]
            current = {
                "local_interface": parts[0],
                "scope": parts[1],
                "chassis_id": chassis_id,
                "neighbor_mac": _normalize_mac_if_valid(chassis_id),
                "neighbor_interface": " ".join(parts[3:-2]),
                "holdtime": holdtime,
                "ttl": holdtime,
                "neighbor_sysname": parts[-1],
                **_parser_metadata(ParseStatus.PARSED),
            }
            rows.append(current)
            continue
        if current is not None and raw_line[:1].isspace():
            continuation = stripped
            if continuation:
                current["neighbor_interface"] = (
                    f"{current.get('neighbor_interface') or ''}{continuation}"
                )
    if not header_seen:
        return ZteParseResult(
            [],
            tuple(warnings or ["未找到 show lldp neighbor brief 表头"]),
            "PARSE_FAILED",
        )
    return ZteParseResult(rows, tuple(warnings), "OK" if rows else "NO_NEIGHBOR")


def parse_lldp_entries(
    raw: str,
) -> ZteParseResult[list[dict[str, object | None]]]:
    text = normalize_zte_cli_text(raw)
    lowered = text.casefold()
    if any(marker in lowered for marker in UNSUPPORTED_MARKERS):
        return ZteParseResult([], (), "COMMAND_UNSUPPORTED")
    if not text.strip():
        return ZteParseResult([], ("show lldp entry 返回空响应",), "PARSE_FAILED")
    if any(
        marker in lowered
        for marker in ("no neighbor", "no lldp entry", "neighbor number: 0")
    ):
        return ZteParseResult([], (), "NO_NEIGHBOR")
    blocks: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    last_key = ""
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if (
            not stripped
            or PROMPT_OR_COMMAND_RE.match(stripped)
            or re.fullmatch(r"[-=]+", stripped)
        ):
            continue
        field_match = re.match(r"^\s*([^:]+?)\s*:\s*(.*)$", raw_line)
        if field_match:
            key = _normalize_key(field_match.group(1))
            value = field_match.group(2).strip()
            if key == "local_port":
                if current:
                    blocks.append(current)
                current = {}
            if current is None:
                continue
            if key in current and value:
                current[key] = f"{current[key]} {value}".strip()
            else:
                current[key] = value
            last_key = key
            continue
        if current is not None and last_key and raw_line[:1].isspace():
            current[last_key] = f"{current.get(last_key, '')}{stripped}".strip()
    if current:
        blocks.append(current)

    rows: list[dict[str, object | None]] = []
    warnings: list[str] = []
    for index, block in enumerate(blocks, start=1):
        local_interface = block.get("local_port", "").strip()
        if not local_interface:
            warnings.append(f"第 {index} 个 LLDP Entry 缺少 Local port")
            continue
        chassis_id = block.get("chassis_id", "").strip()
        chassis_type = block.get("chassis_type", "").strip()
        ttl = _optional_int(block.get("time_to_live"))
        management_address = block.get("management_address", "")
        ip_match = re.search(
            r"\bIPv4-((?:\d{1,3}\.){3}\d{1,3})\b",
            management_address,
            re.IGNORECASE,
        )
        rows.append(
            {
                "local_interface": local_interface,
                "scope": None,
                "chassis_type": chassis_type or None,
                "chassis_id": chassis_id or None,
                "neighbor_mac": (
                    _normalize_mac_if_valid(chassis_id)
                    if "mac" in chassis_type.casefold()
                    else None
                ),
                "port_id_type": block.get("port_id_type") or None,
                "neighbor_interface": block.get("port_id") or None,
                "holdtime": ttl,
                "ttl": ttl,
                "port_description": block.get("port_description") or None,
                "neighbor_sysname": block.get("system_name") or None,
                "system_description": block.get("system_description") or None,
                "system_capabilities": block.get("system_capabilities") or None,
                "neighbor_ip": ip_match.group(1) if ip_match else None,
                "pvid": _optional_int(block.get("port_vlan_id_pvid")),
                "operational_mau": block.get("operational_mau") or None,
                "max_frame_size": _optional_int(block.get("maximum_frame_size")),
                **_parser_metadata(ParseStatus.PARSED),
            }
        )
    if not blocks:
        return ZteParseResult(
            [],
            ("未找到 show lldp entry 邻居块",),
            "PARSE_FAILED",
        )
    return ZteParseResult(rows, tuple(warnings), "OK" if rows else "PARSE_FAILED")


def merge_lldp_neighbors(
    brief_rows: list[dict[str, object | None]],
    entry_rows: list[dict[str, object | None]],
) -> list[dict[str, object | None]]:
    """以 Brief 的邻居集合为准，用 Entry 的详细字段补全同一邻居。"""

    details: dict[tuple[str, str], dict[str, object | None]] = {}
    details_by_interface: dict[str, list[dict[str, object | None]]] = {}
    for item in entry_rows:
        local_key = _lldp_key(item.get("local_interface"))
        chassis_key = _lldp_key(item.get("chassis_id"))
        details[(local_key, chassis_key)] = item
        details_by_interface.setdefault(local_key, []).append(item)
    merged: list[dict[str, object | None]] = []
    matched_detail_ids: set[int] = set()
    for item in brief_rows:
        local_key = _lldp_key(item.get("local_interface"))
        chassis_key = _lldp_key(item.get("chassis_id"))
        detail = details.get((local_key, chassis_key))
        if detail is None and len(details_by_interface.get(local_key, ())) == 1:
            detail = details_by_interface[local_key][0]
        if detail is not None:
            matched_detail_ids.add(id(detail))
            merged.append({**item, **{key: value for key, value in detail.items() if value not in (None, "")}})
        else:
            merged.append(item)
    merged.extend(item for item in entry_rows if id(item) not in matched_detail_ids)
    return merged


def parse_lldp(raw: str) -> ZteParseResult[list[dict[str, object | None]]]:
    text = normalize_zte_cli_text(raw)
    if re.search(r"(?mi)^\s*Local\s+port\s*:", text):
        return parse_lldp_entries(text)
    return parse_lldp_brief(text)


def _oper_status(admin: str, physical: str, protocol: str) -> str:
    if admin == physical == protocol == "up":
        return "UP"
    if admin == "down":
        return "ADMIN_DOWN"
    if admin == "up" and physical == "down":
        return "PHYSICAL_DOWN"
    if admin == "up" and physical == "up" and protocol == "down":
        return "PROTOCOL_DOWN"
    return "UNKNOWN"


def _interface_category(interface_name: str) -> str:
    name = str(interface_name or "").strip().casefold()
    if name == "mgmt_eth":
        return "management"
    if INTERFACE_NAME_RE.fullmatch(name):
        return "physical"
    return "unknown"


def _optional_int(value: object) -> int | None:
    number = _optional_number(value)
    return int(number) if isinstance(number, (int, float)) else None


def _normalize_mac_if_valid(value: object) -> str | None:
    raw = str(value or "").strip()
    compact = re.sub(r"[^0-9a-fA-F]", "", raw)
    return _normalize_mac(raw) if len(compact) == 12 else None


def _lldp_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _optional_number(value: object) -> float | int | None:
    text = str(value or "").strip()
    if text.casefold() in MISSING_VALUES:
        return None
    match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
    if not match:
        return None
    number = float(match.group(0))
    return int(number) if number.is_integer() else number


def _parse_vlan_values(value: str) -> list[int]:
    vlans: set[int] = set()
    normalized = re.sub(r"\bto\b", "-", value, flags=re.IGNORECASE)
    for token in re.split(r"[\s,]+", normalized.strip()):
        if not token:
            continue
        range_match = re.fullmatch(r"(\d+)-(\d+)", token)
        if range_match:
            start, end = (int(part) for part in range_match.groups())
            if start <= end:
                vlans.update(range(start, end + 1))
            continue
        if token.isdigit():
            vlans.add(int(token))
    return sorted(vlans)


def _parse_power_threshold(
    token: str,
) -> tuple[float | int | None, float | int | None, float | int | None]:
    match = re.match(
        r"^\s*(?P<value>.*?)"
        r"(?:/\[\s*(?P<low>[^,\]]+)\s*,\s*(?P<high>[^\]]+)\s*\])?\s*$",
        token,
    )
    if not match:
        return _optional_number(token), None, None
    return (
        _optional_number(match.group("value")),
        _optional_number(match.group("low")),
        _optional_number(match.group("high")),
    )


def _normalize_optical_status(
    vendor_status: str,
    rx_power: float | int | None,
    tx_power: float | int | None,
) -> str:
    status = str(vendor_status or "").strip().casefold()
    if status == "normal":
        return "NORMAL"
    if status == "abnormal":
        return "ABNORMAL"
    if status == "offline":
        return "NO_MODULE"
    if status == "unknown":
        return "NO_LIGHT"
    return "UNVERIFIED" if rx_power is not None or tx_power is not None else "DOM_UNAVAILABLE"


def _normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().casefold()).strip("_")


def _number_field(fields: dict[str, str], name: str) -> float | int | None:
    return _optional_number(fields.get(name))


def _text_field(fields: dict[str, str], name: str) -> str | None:
    value = str(fields.get(name) or "").strip()
    return None if value.casefold() in MISSING_VALUES else value


def _optical_interface_key(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip().casefold()


def _is_missing_optical_value(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().casefold() in MISSING_VALUES
    return False


def _normalize_mac(value: str) -> str:
    compact = re.sub(r"[^0-9a-fA-F]", "", value)
    if len(compact) != 12:
        return value.strip().casefold()
    compact = compact.casefold()
    return ":".join(compact[index : index + 2] for index in range(0, 12, 2))


def _parser_metadata(
    parse_status: ParseStatus,
    *,
    warnings: list[str] | tuple[str, ...] = (),
) -> dict[str, object]:
    return {
        "warnings": list(warnings),
        "raw_output_ref": "",
        "parser_version": ZTE_PARSER_VERSION,
        "verification_status": ZTE_VERIFICATION_STATUS,
        "parse_status": parse_status.value,
    }


__all__ = [
    "TRACKSIDE_PHYSICAL_PREFIXES",
    "ZTE_PARSER_VERSION",
    "ZTE_VERIFICATION_STATUS",
    "ZteParseResult",
    "normalize_zte_cli_text",
    "parse_device_identity",
    "parse_interface_detail",
    "parse_interface_switchport_config",
    "parse_interfaces",
    "parse_lldp",
    "parse_lldp_brief",
    "parse_lldp_entries",
    "merge_lldp_neighbors",
    "parse_optical_detail",
    "parse_optical_summary",
    "merge_optical_modules",
]
