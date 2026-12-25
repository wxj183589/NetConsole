from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Mapping, Protocol, Sequence

from netconsole.core.paths import PathResolver
from netconsole.models.ap_identity_index import ApIdentityBatchResult, ApIdentityMatch
from netconsole.models.device import Device
from netconsole.models.online_mr_models import OnlineMrConnectionConfig
from netconsole.repositories.device_group_repository import (
    DeviceGroupRepository,
    canonical_device_group_name,
)
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.ap_identity import ApIdentityMapService
from netconsole.services.ap_identity.normalizers import normalize_mac, normalize_mac_key
from netconsole.utils.natural_sort import train_natural_sort_key


def _filter_values(value: str | Sequence[str]) -> set[str]:
    values = (value,) if isinstance(value, str) else value
    return {str(item).strip() for item in values if str(item).strip()}


VEHICLE_INIT_COMMAND = "screen-length disable"
VEHICLE_SAMPLE_COMMANDS = ("display clock", "display wlan mesh-link ap")
TRAIN_STATUS_ONLINE = "在线"
TRAIN_STATUS_PARTIAL = "单端在线"
TRAIN_STATUS_OFFLINE = "离线"
TRAIN_STATUS_ABNORMAL_SINGLE = "异常单端"
TRAIN_STATUS_UNEXPECTED_END = "非预期端在线"
TRAIN_STATUS_DUAL_ONLINE = "双端在线"
UNKNOWN_STATION = "未知车站"
ONLINE_POLICY_AUTO = "auto"
ONLINE_POLICY_SINGLE_TAIL = "single_tail"
ONLINE_POLICY_DUAL_ACTIVE = "dual_active"
ONLINE_POLICY_SINGLE_TC1 = "single_tc1"
ONLINE_POLICY_SINGLE_TC2 = "single_tc2"
ONLINE_POLICIES = {
    ONLINE_POLICY_AUTO,
    ONLINE_POLICY_SINGLE_TAIL,
    ONLINE_POLICY_DUAL_ACTIVE,
    ONLINE_POLICY_SINGLE_TC1,
    ONLINE_POLICY_SINGLE_TC2,
}
ONLINE_POLICY_LABELS = {
    ONLINE_POLICY_AUTO: "自动/未知",
    ONLINE_POLICY_SINGLE_TAIL: "单端在线-尾端在线",
    ONLINE_POLICY_DUAL_ACTIVE: "双端在线",
    ONLINE_POLICY_SINGLE_TC1: "单端在线-TC1固定在线",
    ONLINE_POLICY_SINGLE_TC2: "单端在线-TC2固定在线",
}
ONLINE_POLICY_VALUES_BY_LABEL = {label: value for value, label in ONLINE_POLICY_LABELS.items()}

# History filters expose the business labels used by the UI. A single "在线"
# choice includes every persisted online-state variant, while unknown labels
# continue to use exact matching for forward compatibility.
HISTORY_STATUS_GROUPS: Mapping[str, frozenset[str]] = MappingProxyType({
    "在线": frozenset({
        TRAIN_STATUS_ONLINE,
        TRAIN_STATUS_DUAL_ONLINE,
        TRAIN_STATUS_PARTIAL,
        TRAIN_STATUS_ABNORMAL_SINGLE,
        TRAIN_STATUS_UNEXPECTED_END,
    }),
    "离线": frozenset({TRAIN_STATUS_OFFLINE}),
})


@dataclass(frozen=True)
class VehicleMrMeshLink:
    local_ap_name: str
    peer_name: str
    peer_name_canonical: str = ""
    peer_mac: str = ""
    local_mac: str = ""
    status: str = ""
    rssi: int | None = None
    rx_packets: int | None = None
    tx_packets: int | None = None


@dataclass(frozen=True)
class VehicleMrMeshParseResult:
    ac_time: str = ""
    links: list[VehicleMrMeshLink] = field(default_factory=list)
    parse_status: str = "OK"
    error_message: str = ""


@dataclass(frozen=True)
class TrainIdentity:
    peer_name: str
    train_id: str
    train_no: str
    car_end: str
    car_end_label: str
    online_policy: str = ONLINE_POLICY_AUTO
    raw_name: str = ""
    line_name: str = ""
    canonical_train_key: str = ""
    match_source: str = ""
    confidence: str = ""

    def __post_init__(self) -> None:
        if not self.raw_name:
            object.__setattr__(self, "raw_name", self.peer_name)
        if not self.canonical_train_key and self.train_no:
            object.__setattr__(self, "canonical_train_key", f"train:{self.train_no}")


@dataclass(frozen=True)
class MatchedAp:
    ap_name: str
    station: str
    match_method: str = "unmatched"
    match_score: int = 0
    ap_mac: str = ""
    station_source: str = ""


@dataclass(frozen=True)
class VehicleMrIdentitySnapshot:
    revision: int = 0
    index_status: str = "not_checked"
    requested_count: int = 0
    distinct_count: int = 0
    matched_count: int = 0
    unresolved_count: int = 0
    ambiguous_count: int = 0
    invalid_count: int = 0
    matches: Mapping[str, ApIdentityMatch] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "matches", MappingProxyType(dict(self.matches)))

    @classmethod
    def from_batch(cls, batch: ApIdentityBatchResult) -> "VehicleMrIdentitySnapshot":
        return cls(
            revision=batch.revision,
            index_status=batch.index_status,
            requested_count=batch.requested_count,
            distinct_count=batch.distinct_count,
            matched_count=batch.matched_count,
            unresolved_count=batch.unresolved_count,
            ambiguous_count=batch.ambiguous_count,
            invalid_count=batch.invalid_count,
            matches=batch.matches,
        )

    def match_for(self, local_mac: object) -> ApIdentityMatch:
        key = normalize_mac_key(local_mac)
        if key is None:
            return ApIdentityMatch(
                status="invalid",
                identity_revision=self.revision,
                unresolved_reason="invalid_peer_mac",
            )
        return self.matches.get(
            key,
            ApIdentityMatch(
                status="unresolved",
                identity_revision=self.revision,
                query_mac=key,
                unresolved_reason="exact_alias_not_found",
            ),
        )


@dataclass(frozen=True)
class VehicleMrEndState:
    seen: bool = False
    station: str = ""
    ap_name: str = ""
    rssi: int | None = None
    last_seen_at: str = ""
    match_method: str = "unmatched"
    match_score: int = 0

    def display(self) -> str:
        if not self.seen:
            return "离线"
        station = self.station or UNKNOWN_STATION
        ap_name = self.ap_name or "未匹配AP"
        rssi = "-" if self.rssi is None else str(self.rssi)
        return f"{station} / {ap_name} / {rssi}"


@dataclass
class VehicleMrTrainState:
    train_id: str
    train_no: str
    is_registered: bool
    status: str = TRAIN_STATUS_OFFLINE
    current_station: str = "-"
    last_ac_time: str = ""
    last_seen_at: str = ""
    tc1: VehicleMrEndState = field(default_factory=VehicleMrEndState)
    tc2: VehicleMrEndState = field(default_factory=VehicleMrEndState)
    online_policy: str = ONLINE_POLICY_AUTO
    expected_end: str = ""
    direction: str = "未知"
    status_reason: str = ""

    @property
    def display_name(self) -> str:
        return f"{self.train_no}车" if self.train_no else self.train_id


@dataclass(frozen=True)
class VehicleMrOnlineSnapshot:
    session_id: str
    status: str
    ac_time: str = ""
    trains: list[VehicleMrTrainState] = field(default_factory=list)
    error_message: str = ""

    def stats(self) -> dict[str, int]:
        return {
            "online": sum(1 for train in self.trains if train.status in {TRAIN_STATUS_ONLINE, TRAIN_STATUS_DUAL_ONLINE}),
            "abnormal": sum(1 for train in self.trains if train.status in {TRAIN_STATUS_ABNORMAL_SINGLE, TRAIN_STATUS_UNEXPECTED_END, TRAIN_STATUS_PARTIAL}),
            "offline": sum(1 for train in self.trains if train.status == TRAIN_STATUS_OFFLINE),
            "unregistered": sum(1 for train in self.trains if not train.is_registered),
        }


@dataclass
class VehicleMrTrainMapping:
    id: int | None = None
    enabled: bool = True
    train_display_name: str = ""
    train_id: str = ""
    train_no: str = ""
    tc1_peer_name: str = ""
    tc2_peer_name: str = ""
    online_policy: str = ONLINE_POLICY_AUTO
    remark: str = ""
    created_at: str = ""
    updated_at: str = ""

    @property
    def display_name(self) -> str:
        return self.train_display_name or (f"{self.train_no}车" if self.train_no else self.train_id)


class VehicleMrMeshLinkParser:
    def parse(self, raw_text: str) -> VehicleMrMeshParseResult:
        raise NotImplementedError


class H3CComwareV9VehicleMrMeshLinkParser(VehicleMrMeshLinkParser):
    _clock_re = re.compile(r"^\s*(?P<time>\d{1,2}:\d{2}:\d{2})\b")
    _clock_date_re = re.compile(r"^\s*(?P<time>\d{1,2}:\d{2}:\d{2})\b.*?\b(?P<date>\d{1,2}/\d{1,2}/\d{4})\b")
    _ap_re = re.compile(r"^\s*AP\s+name\s*:\s*(?P<name>.+?)\s*$", re.IGNORECASE)
    _peer_re = re.compile(
        r"^\s*(?P<peer>.+?)\s+"
        r"(?P<peer_mac>[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4})\s+"
        r"(?P<local_mac>[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4})\s+"
        r"(?P<status>\S+)\s+"
        r"(?P<rssi>-?\d+|-)\s+"
        r"(?P<rx>\d+)\s*/\s*(?P<tx>\d+)\s*$"
    )
    _peer_without_name_re = re.compile(
        r"^\s*(?P<peer_mac>[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4})\s+"
        r"(?P<local_mac>[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4})\s+"
        r"(?P<status>\S+)\s+"
        r"(?P<rssi>-?\d+|-)\s+"
        r"(?P<rx>\d+)\s*/\s*(?P<tx>\d+)\s*$"
    )

    def parse(self, raw_text: str) -> VehicleMrMeshParseResult:
        ac_time = ""
        links: list[VehicleMrMeshLink] = []
        current_ap = ""
        try:
            for raw_line in raw_text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                clock_match = self._clock_date_re.match(line) or self._clock_re.match(line)
                if clock_match and not ac_time:
                    ac_time = parse_ac_clock_line(line)
                    continue
                ap_match = self._ap_re.match(line)
                if ap_match:
                    current_ap = ap_match.group("name").strip()
                    continue
                if "Peer Name" in line and "Peer Mac" in line:
                    continue
                if line.startswith("<") or line.lower().startswith("display ") or line.lower().startswith("time zone"):
                    continue
                match = self._peer_re.match(line) or self._peer_without_name_re.match(line)
                if not match or not current_ap:
                    continue
                rssi_text = match.group("rssi")
                peer_name = match.groupdict().get("peer", "").strip()
                links.append(
                    VehicleMrMeshLink(
                        local_ap_name=current_ap,
                        peer_name=peer_name,
                        peer_name_canonical=canonical_peer_name(peer_name),
                        peer_mac=normalize_mac(match.group("peer_mac")),
                        local_mac=normalize_mac(match.group("local_mac")),
                        status=match.group("status").strip(),
                        rssi=int(rssi_text) if rssi_text.lstrip("-").isdigit() else None,
                        rx_packets=int(match.group("rx")),
                        tx_packets=int(match.group("tx")),
                    )
                )
        except Exception as exc:
            return VehicleMrMeshParseResult(ac_time=ac_time, links=links, parse_status="FAILED", error_message=str(exc))
        if not ac_time:
            if not links:
                return VehicleMrMeshParseResult(ac_time=ac_time, links=links, parse_status="FAILED", error_message="解析失败/格式未适配：未找到 AC 时间")
        return VehicleMrMeshParseResult(ac_time=ac_time, links=links, parse_status="OK")


class H3CComwareV5VehicleMrMeshLinkParser(H3CComwareV9VehicleMrMeshLinkParser):
    """兼容 Comware V5 的字段块式 Mesh-Link 回显。

    V5 设备的 `display wlan mesh-link ap all` 在不同小版本上既可能沿用
    V7/V9 表格，也可能把 Local/Peer/RSSI/包计数拆成字段块。先复用严格
    的表格解析，再只对明确的字段名进行配对，避免用位置或模糊名称猜测
    AP/MR 身份。
    """

    _field_re = re.compile(r"^\s*(?P<key>[^:：]+?)\s*[:：]\s*(?P<value>.*?)\s*$")

    @staticmethod
    def _field_key(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()

    @staticmethod
    def _number(value: str) -> int | None:
        match = re.search(r"-?\d+", value)
        return int(match.group(0)) if match else None

    def parse(self, raw_text: str) -> VehicleMrMeshParseResult:
        table_result = super().parse(raw_text)
        if table_result.links or table_result.parse_status == "OK" and self._has_table_shape(raw_text):
            return table_result

        ac_time = table_result.ac_time
        links: list[VehicleMrMeshLink] = []
        current: dict[str, object] = {}

        def flush() -> None:
            peer_mac = normalize_mac(str(current.get("peer_mac") or ""))
            local_mac = normalize_mac(str(current.get("local_mac") or ""))
            if not peer_mac or not local_mac:
                current.clear()
                return
            peer_name = str(current.get("peer_name") or "").strip()
            links.append(
                VehicleMrMeshLink(
                    local_ap_name=str(current.get("local_ap") or "").strip(),
                    peer_name=peer_name,
                    peer_name_canonical=canonical_peer_name(peer_name),
                    peer_mac=peer_mac,
                    local_mac=local_mac,
                    status=str(current.get("status") or "").strip(),
                    rssi=current.get("rssi") if isinstance(current.get("rssi"), int) else None,
                    rx_packets=current.get("rx") if isinstance(current.get("rx"), int) else None,
                    tx_packets=current.get("tx") if isinstance(current.get("tx"), int) else None,
                )
            )
            current.clear()

        for raw_line in raw_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            clock_match = self._clock_date_re.match(line) or self._clock_re.match(line)
            if clock_match and not ac_time:
                ac_time = parse_ac_clock_line(line)
                continue
            match = self._field_re.match(line)
            if not match:
                continue
            key = self._field_key(match.group("key"))
            value = match.group("value").strip()
            if key in {"ap name", "local ap", "local ap name"}:
                if current.get("peer_mac") or current.get("local_mac"):
                    flush()
                current["local_ap"] = value
            elif key in {"peer name", "peer ap", "peer ap name"}:
                if current.get("peer_mac") and current.get("local_mac"):
                    flush()
                current["peer_name"] = value
            elif key in {"peer mac", "peer ap mac", "peer bssid"}:
                if current.get("peer_mac") and current.get("local_mac"):
                    flush()
                current["peer_mac"] = value
            elif key in {"local mac", "local ap mac", "local bssid", "bssid"}:
                current["local_mac"] = value
            elif key in {"status", "link state", "state"}:
                current["status"] = value
            elif key in {"rssi", "signal"}:
                current["rssi"] = self._number(value)
            elif key in {"rx packets", "receive packets", "packets rx"}:
                current["rx"] = self._number(value)
            elif key in {"tx packets", "transmit packets", "packets tx"}:
                current["tx"] = self._number(value)
            elif key in {"packets rx tx", "rx tx packets"}:
                packet_match = re.search(r"(\d+)\s*/\s*(\d+)", value)
                if packet_match:
                    current["rx"] = int(packet_match.group(1))
                    current["tx"] = int(packet_match.group(2))
        flush()
        if not ac_time and not links:
            return VehicleMrMeshParseResult(
                ac_time="", links=[], parse_status="FAILED", error_message="解析失败/格式未适配：未找到 AC 时间"
            )
        return VehicleMrMeshParseResult(ac_time=ac_time, links=links, parse_status="OK")

    @staticmethod
    def _has_table_shape(raw_text: str) -> bool:
        return bool(re.search(r"Peer\s+(?:Name|Mac).*Local\s+Mac", raw_text, re.IGNORECASE))


def parse_ac_clock_line(line: str, fallback: datetime | None = None) -> str:
    fallback = fallback or datetime.now()
    date_match = re.search(r"(?P<date>\d{1,2}/\d{1,2}/\d{4})", str(line or ""))
    time_match = re.search(r"(?P<time>\d{1,2}:\d{2}:\d{2})", str(line or ""))
    if not time_match:
        return fallback.strftime("%Y-%m-%d %H:%M:%S")
    time_text = time_match.group("time")
    if date_match:
        parsed = datetime.strptime(f"{date_match.group('date')} {time_text}", "%m/%d/%Y %H:%M:%S")
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    return f"{fallback:%Y-%m-%d} {time_text}"


_MR_NAME_RE = re.compile(
    r"^(?P<train_id>(?:(?P<prefix>.+-)?LC(?P<train_no>\d+)))-"
    r"(?:MR|AP)-(?P<end>CT|CW)(?:[-_ ].*)?$",
    re.IGNORECASE,
)
_HZL10_MR_NAME_RE = re.compile(
    r"^(?P<line>HZL10)-(?P<train_no>\d{1,3})-(?P<middle>[^-]+)-"
    r"(?:MR|AP)-(?P<end>CT|CW)(?:[-_ ].*)?$",
    re.IGNORECASE,
)
_CN_MR_NAME_RE = re.compile(
    r"^列车(?P<train_no>\d+)-(?:MR|AP)-(?P<end>CT|CW)(?:[-_ ].*)?$",
    re.IGNORECASE,
)
_STATION_END_RE = re.compile(r"(?P<train_no>\d+)车.*(?P<end>车头|车尾|CT|CW)", re.IGNORECASE)
_STATION_TRAIN_RE = re.compile(r"^\s*(?:列车\s*)?(?P<train_no>\d{1,3})\s*车(?:厢)?", re.IGNORECASE)
_MR_END_RE = re.compile(r"(?:^|[-_\s])(?P<end>CT|CW)(?:$|[-_\s])", re.IGNORECASE)
_TRAIN_NO_RE = re.compile(r"(?:LC|列车)?0*(?P<train_no>\d{1,3})车?", re.IGNORECASE)
VEHICLE_MR_GROUP_NAME = "车载-MR"
EMPTY_STATION_VALUES = {"", "-", "—", "未知", "unknown", "none", "null"}
ONLINE_LINK_STATUSES = {"forwarding", "active", "up"}
_CONFIRMED_NUMERIC_MR_IDENTITIES = {
    "3001": ("30", "CT"),
    "3004": ("30", "CW"),
    "3006": ("30", "CW"),
}


def canonical_peer_name(value: object) -> str:
    text = re.sub(r"\s+", " ", str(value or "").strip())
    text = re.sub(r"(?i)\b(AP|MR)\s*-\s*(CT|CW)\b", lambda match: f"{match.group(1).upper()}-{match.group(2).upper()}", text)
    return text


def normalize_train_no(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    confirmed = _CONFIRMED_NUMERIC_MR_IDENTITIES.get(text)
    if confirmed:
        return confirmed[0].zfill(2)
    hzl10_match = re.match(r"^HZL10-0*(?P<train_no>\d{1,3})-[^-]+-(?:MR|AP)-(?:CT|CW)\b", text, re.IGNORECASE)
    if hzl10_match:
        return hzl10_match.group("train_no").zfill(2)
    for pattern in (r"LC0*(?P<train_no>\d{1,3})", r"列车0*(?P<train_no>\d{1,3})", r"0*(?P<train_no>\d{1,3})车"):
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group("train_no").zfill(2)
    match = _TRAIN_NO_RE.search(text)
    if match and not re.search(r"[A-Za-z]\d+", text.replace(match.group(0), ""), re.IGNORECASE):
        return match.group("train_no").zfill(2)
    digits = re.sub(r"\D+", "", text)
    return digits.zfill(2) if digits else ""


def normalize_online_policy(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ONLINE_POLICY_AUTO
    if text in ONLINE_POLICIES:
        return text
    if text in ONLINE_POLICY_VALUES_BY_LABEL:
        return ONLINE_POLICY_VALUES_BY_LABEL[text]
    lowered = text.casefold()
    for policy in ONLINE_POLICIES:
        if lowered == policy.casefold():
            return policy
    aliases = {
        "双活": ONLINE_POLICY_DUAL_ACTIVE,
        "双端": ONLINE_POLICY_DUAL_ACTIVE,
        "双端在线": ONLINE_POLICY_DUAL_ACTIVE,
        "单活": ONLINE_POLICY_SINGLE_TAIL,
        "尾端在线": ONLINE_POLICY_SINGLE_TAIL,
        "单端尾端在线": ONLINE_POLICY_SINGLE_TAIL,
        "tc1": ONLINE_POLICY_SINGLE_TC1,
        "tc1固定": ONLINE_POLICY_SINGLE_TC1,
        "tc1固定在线": ONLINE_POLICY_SINGLE_TC1,
        "tc2": ONLINE_POLICY_SINGLE_TC2,
        "tc2固定": ONLINE_POLICY_SINGLE_TC2,
        "tc2固定在线": ONLINE_POLICY_SINGLE_TC2,
        "自动": ONLINE_POLICY_AUTO,
        "未知": ONLINE_POLICY_AUTO,
        "自动/未知": ONLINE_POLICY_AUTO,
    }
    compact = re.sub(r"[\s_\-/]+", "", text.casefold())
    return aliases.get(compact, ONLINE_POLICY_AUTO)


def online_policy_label(policy: object) -> str:
    return ONLINE_POLICY_LABELS.get(normalize_online_policy(policy), ONLINE_POLICY_LABELS[ONLINE_POLICY_AUTO])


def build_canonical_train_key(value: object) -> str:
    train_no = normalize_train_no(value)
    return f"train:{train_no}" if train_no else ""


def is_empty_station(value: object) -> bool:
    return str(value or "").strip().casefold() in EMPTY_STATION_VALUES


def normalize_vehicle_mr_group_name(value: object) -> str:
    """Normalize only the comparison spelling of the authoritative MR group."""

    return canonical_device_group_name(value)


def is_vehicle_mr_device(
    device: Device,
    group_name: object = "",
    *,
    allow_legacy_group: bool = False,
) -> bool:
    """Return whether a device belongs to the rail vehicle-MR projection.

    The group is the project-level classification boundary.  Device type or a
    name containing ``MR`` alone is deliberately insufficient because other
    rail-side MR assets may exist.  ``车载`` is accepted only by the legacy
    runtime builder, where older databases used that group before
    ``车载-MR`` became canonical.
    """

    normalized_group = normalize_vehicle_mr_group_name(group_name)
    return normalized_group == VEHICLE_MR_GROUP_NAME or (
        allow_legacy_group and normalized_group == "车载"
    )


def parse_train_identity(peer_name: str) -> TrainIdentity | None:
    text = canonical_peer_name(peer_name)
    confirmed = _CONFIRMED_NUMERIC_MR_IDENTITIES.get(text)
    if confirmed:
        train_no, end = confirmed
        return TrainIdentity(
            peer_name=str(peer_name or "").strip(),
            train_id=f"列车{train_no}",
            train_no=normalize_train_no(train_no),
            car_end=end,
            car_end_label="TC1" if end == "CT" else "TC2",
            line_name="HZL10",
            match_source="confirmed-numeric",
            confidence="high",
        )
    hzl10_match = _HZL10_MR_NAME_RE.match(text)
    if hzl10_match:
        train_no = normalize_train_no(hzl10_match.group("train_no"))
        end = hzl10_match.group("end").upper()
        return TrainIdentity(
            peer_name=str(peer_name or "").strip(),
            train_id=f"列车{train_no}",
            train_no=train_no,
            car_end=end,
            car_end_label="TC1" if end == "CT" else "TC2",
            line_name=hzl10_match.group("line").upper(),
            match_source="hzl10-middle-segment",
            confidence="high",
        )
    match = _MR_NAME_RE.match(text)
    if match:
        train_no = normalize_train_no(match.group("train_no"))
        train_id = match.group("train_id")
        if not match.group("prefix"):
            train_id = f"列车{train_no}"
        end = match.group("end").upper()
        line_name = (match.group("prefix") or "").rstrip("-")
        source = "legacy-line-lc" if line_name else "cn-compatible-lc"
    else:
        match = _CN_MR_NAME_RE.match(text)
        if not match:
            return None
        train_no = normalize_train_no(match.group("train_no"))
        train_id = f"列车{train_no}"
        end = match.group("end").upper()
        line_name = ""
        source = "chinese-name"
    return TrainIdentity(
        peer_name=str(peer_name or "").strip(),
        train_id=train_id,
        train_no=train_no,
        car_end=end,
        car_end_label="TC1" if end == "CT" else "TC2",
        line_name=line_name,
        match_source=source,
        confidence="high",
    )


def parse_train_identity_from_device(device: Device) -> TrainIdentity | None:
    name_identity = parse_train_identity(device.name)
    name_end_match = _MR_END_RE.search(str(device.name or ""))
    name_end = name_end_match.group("end").upper() if name_end_match else ""
    station_text = str(device.station or "").strip()
    station_train = _STATION_TRAIN_RE.match(station_text)
    if station_train:
        station_end = _STATION_END_RE.search(station_text)
        end_text = station_end.group("end").upper() if station_end else ""
        end = (
            "CT"
            if end_text in {"车头", "CT"}
            else "CW"
            if end_text in {"车尾", "CW"}
            else (name_identity.car_end if name_identity is not None else name_end)
        )
        if not end:
            return None
        train_no = normalize_train_no(station_train.group("train_no"))
        return TrainIdentity(
            peer_name=device.name,
            train_id=f"列车{train_no}",
            train_no=train_no,
            car_end=end,
            car_end_label="TC1" if end == "CT" else "TC2",
            raw_name=device.name,
            line_name="",
            match_source="station-format",
            confidence="medium",
        )
    if name_identity is not None:
        return name_identity
    return None


def train_sort_key(train: VehicleMrTrainState | tuple[str, str]) -> tuple[object, ...]:
    train_id, train_no = (train.train_id, train.train_no) if isinstance(train, VehicleMrTrainState) else train
    return train_natural_sort_key(train_no, train_id)


def build_registered_trains(devices: list[Device], group_names: dict[int, str] | None = None) -> dict[str, VehicleMrTrainState]:
    result: dict[str, VehicleMrTrainState] = {}
    group_names = group_names or {}
    has_vehicle_mr_group = any(
        normalize_vehicle_mr_group_name(name) == VEHICLE_MR_GROUP_NAME
        for name in group_names.values()
    )
    for device in devices:
        group_name = group_names.get(int(device.group_id or 0), "")
        if has_vehicle_mr_group:
            if not is_vehicle_mr_device(device, group_name):
                continue
        elif not is_vehicle_mr_device(device, group_name, allow_legacy_group=True):
            continue
        identity = parse_train_identity_from_device(device)
        if identity is None:
            continue
        type_text = str(device.device_type or "").upper()
        candidate = "AP" in type_text or "MR" in type_text or bool(type_text)
        if not candidate:
            continue
        result.setdefault(identity.train_id, VehicleMrTrainState(identity.train_id, identity.train_no, True))
    return result


def load_vehicle_mr_mapping_trains(repository: DeviceRepository) -> dict[str, VehicleMrTrainState]:
    table_names = (
        "vehicle_mr_mapping",
        "vehicle_mr_mappings",
        "vehicle_mr_train_mapping",
        "vehicle_mr_train_mappings",
    )
    result: dict[str, VehicleMrTrainState] = {}
    with repository.database.connect() as conn:
        existing = {
            str(row["name"])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if row["name"]
        }
        for table in table_names:
            if table not in existing:
                continue
            columns = {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})")}
            try:
                rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            except sqlite3.Error:
                continue
            for row in rows:
                row_data = dict(row)
                identity = _identity_from_mapping_row(row_data, columns)
                if identity is not None:
                    result[identity.train_id] = VehicleMrTrainState(identity.train_id, identity.train_no, True, online_policy=identity.online_policy)
    return result


def build_mapping_trains(mappings: list[VehicleMrTrainMapping]) -> dict[str, VehicleMrTrainState]:
    result: dict[str, VehicleMrTrainState] = {}
    for mapping in mappings:
        if not mapping.enabled:
            continue
        train_no = mapping.train_no or normalize_train_no(mapping.display_name)
        if not train_no:
            continue
        train_id = mapping.train_id or f"列车{train_no}"
        result[train_id] = VehicleMrTrainState(train_id, train_no, True, online_policy=normalize_online_policy(mapping.online_policy))
    return result


def build_mapping_lookup(mappings: list[VehicleMrTrainMapping]) -> dict[str, TrainIdentity]:
    result: dict[str, TrainIdentity] = {}
    for mapping in mappings:
        if not mapping.enabled:
            continue
        train_no = mapping.train_no or normalize_train_no(mapping.display_name)
        train_id = mapping.train_id or f"列车{train_no}"
        for peer, end in ((mapping.tc1_peer_name, "CT"), (mapping.tc2_peer_name, "CW")):
            peer = peer.strip()
            if peer:
                result[peer] = TrainIdentity(peer, train_id, train_no, end, "TC1" if end == "CT" else "TC2", normalize_online_policy(mapping.online_policy))
    return result


def load_vehicle_mr_mapping_lookup(repository: DeviceRepository) -> dict[str, TrainIdentity]:
    return {}


def _identity_from_mapping_row(row: dict[str, object], columns: set[str]) -> TrainIdentity | None:
    for field_name in ("peer_name", "mr_name", "device_name", "name"):
        if field_name in columns:
            identity = parse_train_identity(str(row.get(field_name) or ""))
            if identity is not None:
                return identity
    train_no = _first_text(row, columns, ("train_no", "train_number", "车号"))
    train_id = _first_text(row, columns, ("train_id", "列车ID", "列车"))
    end_text = _first_text(row, columns, ("car_end", "end", "端别"))
    if not train_no and train_id:
        match = re.search(r"(\d+)", train_id)
        train_no = match.group(1) if match else ""
    if not train_no:
        return None
    normalized_no = normalize_train_no(train_no)
    end = "CT" if str(end_text).upper() in {"CT", "TC1", "车头"} else "CW"
    return TrainIdentity(
        peer_name=str(row),
        train_id=train_id or f"列车{normalized_no}",
        train_no=normalized_no,
        car_end=end,
        car_end_label="TC1" if end == "CT" else "TC2",
    )


def _first_text(row: dict[str, object], columns: set[str], names: tuple[str, ...]) -> str:
    for name in names:
        if name in columns:
            value = str(row.get(name) or "").strip()
            if value:
                return value
    return ""


def _mapping_from_row(row: sqlite3.Row) -> VehicleMrTrainMapping:
    return VehicleMrTrainMapping(
        id=int(row["id"]) if row["id"] is not None else None,
        enabled=bool(row["enabled"]),
        train_display_name=str(row["train_display_name"] or ""),
        train_id=str(row["train_id"] or ""),
        train_no=str(row["train_no"] or ""),
        tc1_peer_name=str(row["tc1_peer_name"] or ""),
        tc2_peer_name=str(row["tc2_peer_name"] or ""),
        online_policy=normalize_online_policy(row["online_policy"] if "online_policy" in row.keys() else ""),
        remark=str(row["remark"] or ""),
        created_at=str(row["created_at"] or ""),
        updated_at=str(row["updated_at"] or ""),
    )


def choose_best_links(links: list[VehicleMrMeshLink]) -> dict[str, VehicleMrMeshLink]:
    best: dict[str, VehicleMrMeshLink] = {}
    for link in links:
        status = str(link.status or "").strip().casefold()
        if status and status not in ONLINE_LINK_STATUSES:
            continue
        if link.rssi is None:
            continue
        key = link.peer_name_canonical or canonical_peer_name(link.peer_name) or link.peer_name
        current = best.get(key)
        if current is None or (current.rssi is None or link.rssi > current.rssi):
            best[key] = link
    return best


def resolve_vehicle_mr_identity_snapshot(
    query_service: ApIdentityMapService,
    links: Sequence[VehicleMrMeshLink],
) -> VehicleMrIdentitySnapshot:
    batch = query_service.resolve_peer_macs(
        [link.local_mac for link in links],
        ap_role="trackside",
    )
    return VehicleMrIdentitySnapshot.from_batch(batch)


def build_train_states(
    registered_trains: dict[str, VehicleMrTrainState],
    parse_result: VehicleMrMeshParseResult,
    identity_snapshot: VehicleMrIdentitySnapshot | Mapping[str, MatchedAp] | None = None,
    previous: dict[str, VehicleMrTrainState] | None = None,
    mapping_lookup: dict[str, TrainIdentity] | None = None,
) -> list[VehicleMrTrainState]:
    identity_snapshot = identity_snapshot or VehicleMrIdentitySnapshot()
    previous = previous or {}
    mapping_lookup = mapping_lookup or {}
    states = {
        train_id: VehicleMrTrainState(
            train.train_id,
            train.train_no,
            train.is_registered,
            online_policy=normalize_online_policy(train.online_policy),
            expected_end=train.expected_end,
            direction=train.direction or "未知",
            status_reason=train.status_reason,
        )
        for train_id, train in registered_trains.items()
    }
    registered_by_no = {train.train_no: train_id for train_id, train in registered_trains.items() if train.train_no}
    best_links = choose_best_links(parse_result.links)
    for peer_name, link in best_links.items():
        identity = mapping_lookup.get(link.peer_name) or mapping_lookup.get(peer_name) or parse_train_identity(peer_name)
        if identity is None:
            continue
        canonical_train_id = registered_by_no.get(identity.train_no, identity.train_id)
        is_registered = identity.train_no in registered_by_no
        state = states.setdefault(
            canonical_train_id,
            VehicleMrTrainState(canonical_train_id, identity.train_no, is_registered, online_policy=normalize_online_policy(identity.online_policy)),
        )
        if is_registered:
            state.is_registered = True
        if state.online_policy == ONLINE_POLICY_AUTO and identity.online_policy != ONLINE_POLICY_AUTO:
            state.online_policy = normalize_online_policy(identity.online_policy)
        matched = match_ap(link.local_ap_name, identity_snapshot, link.local_mac)
        previous_state = previous.get(canonical_train_id) or _find_previous_by_train_no(
            previous, identity.train_no
        )
        previous_end = None
        if previous_state:
            previous_end = previous_state.tc1 if identity.car_end == "CT" else previous_state.tc2
        matched_ap_name = matched.ap_name if matched else link.local_ap_name
        current_ap_name = matched_ap_name.strip()
        previous_ap_name = previous_end.ap_name.strip() if previous_end else ""
        matched_station = str(matched.station if matched else UNKNOWN_STATION).strip()
        previous_station = str(previous_end.station if previous_end else "").strip()
        if (
            matched is not None
            and (
                is_empty_station(matched_station)
                or matched_station.casefold() == UNKNOWN_STATION.casefold()
            )
            and previous_end is not None
            and previous_end.seen
            and previous_station
            and previous_station.casefold() != UNKNOWN_STATION.casefold()
            and not is_empty_station(previous_station)
            and current_ap_name
            and previous_ap_name
            and current_ap_name.casefold() == previous_ap_name.casefold()
        ):
            # The current identity snapshot can prove the same AP while its
            # topology station is temporarily absent.  Keep the last known
            # station in the bounded current projection so the read-only
            # Query Service can apply its same-AP fallback after persistence.
            matched_station = previous_station
        end_state = VehicleMrEndState(
            seen=True,
            station=matched_station,
            ap_name=matched_ap_name,
            rssi=link.rssi,
            last_seen_at=parse_result.ac_time,
            match_method=matched.match_method if matched else "unmatched",
            match_score=matched.match_score if matched else 0,
        )
        if identity.car_end == "CT":
            state.tc1 = end_state
        else:
            state.tc2 = end_state
    for train_id, state in states.items():
        previous_state = previous.get(train_id) or _find_previous_by_train_no(previous, state.train_no)
        apply_online_policy(state)
        seen_ends = [end for end in (state.tc1, state.tc2) if end.seen]
        stations = [end.station for end in (state.tc1, state.tc2) if end.seen and end.station and end.station != UNKNOWN_STATION]
        if len(set(stations)) > 1:
            state.current_station = " / ".join(dict.fromkeys(stations))
        elif stations:
            state.current_station = stations[0]
        elif seen_ends:
            state.current_station = UNKNOWN_STATION
        else:
            state.current_station = "-"
        state.last_ac_time = parse_result.ac_time or (previous_state.last_ac_time if previous_state else "")
        state.last_seen_at = parse_result.ac_time if seen_ends else (previous_state.last_seen_at if previous_state else "")
        if previous_state and not state.tc1.seen:
            state.tc1 = VehicleMrEndState(last_seen_at=previous_state.tc1.last_seen_at)
        if previous_state and not state.tc2.seen:
            state.tc2 = VehicleMrEndState(last_seen_at=previous_state.tc2.last_seen_at)
    return sorted(states.values(), key=train_sort_key)


def apply_online_policy(state: VehicleMrTrainState) -> None:
    policy = normalize_online_policy(state.online_policy)
    state.online_policy = policy
    state.direction = state.direction or "未知"
    state.expected_end = ""
    tc1_seen = state.tc1.seen
    tc2_seen = state.tc2.seen
    if not tc1_seen and not tc2_seen:
        state.status = TRAIN_STATUS_OFFLINE
        state.status_reason = "both_offline"
        return
    if policy == ONLINE_POLICY_DUAL_ACTIVE:
        if tc1_seen and tc2_seen:
            state.status = TRAIN_STATUS_ONLINE
            state.status_reason = "dual_active_ok"
        else:
            state.status = TRAIN_STATUS_ABNORMAL_SINGLE
            state.status_reason = "tc2_missing" if tc1_seen else "tc1_missing"
        return
    if policy == ONLINE_POLICY_SINGLE_TC1:
        state.expected_end = "TC1"
        if tc1_seen and tc2_seen:
            state.status = TRAIN_STATUS_DUAL_ONLINE
            state.status_reason = "both_ends_online"
        elif tc1_seen:
            state.status = TRAIN_STATUS_ONLINE
            state.status_reason = "expected_tc1_online"
        else:
            state.status = TRAIN_STATUS_UNEXPECTED_END
            state.status_reason = "unexpected_tc2_online"
        return
    if policy == ONLINE_POLICY_SINGLE_TC2:
        state.expected_end = "TC2"
        if tc1_seen and tc2_seen:
            state.status = TRAIN_STATUS_DUAL_ONLINE
            state.status_reason = "both_ends_online"
        elif tc2_seen:
            state.status = TRAIN_STATUS_ONLINE
            state.status_reason = "expected_tc2_online"
        else:
            state.status = TRAIN_STATUS_UNEXPECTED_END
            state.status_reason = "unexpected_tc1_online"
        return
    if policy == ONLINE_POLICY_SINGLE_TAIL:
        if tc1_seen and tc2_seen:
            state.status = TRAIN_STATUS_DUAL_ONLINE
            state.status_reason = "both_ends_online"
            return
        if state.direction in {"上行", "下行"} and state.expected_end in {"TC1", "TC2"}:
            expected_seen = (state.expected_end == "TC1" and tc1_seen) or (state.expected_end == "TC2" and tc2_seen)
            state.status = TRAIN_STATUS_ONLINE if expected_seen else TRAIN_STATUS_UNEXPECTED_END
            state.status_reason = "expected_tail_online" if expected_seen else "unexpected_end_online"
            return
        state.status = TRAIN_STATUS_ONLINE
        state.status_reason = "direction_unknown_any_end_online"
        return
    state.status = TRAIN_STATUS_ONLINE
    state.status_reason = "policy_unknown_any_end_online"


def _find_previous_by_train_no(previous: dict[str, VehicleMrTrainState], train_no: str) -> VehicleMrTrainState | None:
    for state in previous.values():
        if state.train_no == train_no:
            return state
    return None


def match_ap(
    ap_name: str,
    identity_snapshot: VehicleMrIdentitySnapshot | Mapping[str, MatchedAp],
    local_mac: str = "",
) -> MatchedAp | None:
    if isinstance(identity_snapshot, VehicleMrIdentitySnapshot):
        match = identity_snapshot.match_for(local_mac)
        if not match.matched:
            return None
        return MatchedAp(
            ap_name=match.effective_ap_name or ap_name,
            station=match.station or UNKNOWN_STATION,
            match_method=match.match_rule or match.matched_alias_type,
            match_score=match.match_confidence,
            ap_mac=match.effective_ap_mac,
            station_source=match.matched_source,
        )
    key = normalize_mac_key(local_mac)
    if key:
        candidate = identity_snapshot.get(f"mac:{key}") or identity_snapshot.get(key)
        if isinstance(candidate, MatchedAp):
            return candidate
    return None


class VehicleMrOnlineStore:
    @staticmethod
    def database_path(paths: PathResolver, site_name: str) -> Path:
        return paths.online_mr_root(site_name) / "parsed" / "vehicle_mr_online.sqlite"

    def __init__(self, paths: PathResolver, site_name: str) -> None:
        self.paths = paths
        self.site_name = site_name
        self.db_path = self.database_path(paths, site_name)
        self.initialize()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vehicle_mr_online_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL UNIQUE,
                    ac_device_id INTEGER,
                    ac_name TEXT,
                    started_at TEXT,
                    stopped_at TEXT,
                    sample_interval_seconds INTEGER,
                    status TEXT,
                    last_ac_time TEXT,
                    last_error TEXT,
                    created_at TEXT,
                    updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS vehicle_mr_online_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    sample_index INTEGER,
                    ac_time TEXT,
                    local_time TEXT,
                    command_duration_ms INTEGER,
                    link_count INTEGER,
                    parse_status TEXT,
                    error_message TEXT,
                    identity_revision INTEGER DEFAULT 0,
                    identity_index_status TEXT,
                    identity_requested_count INTEGER DEFAULT 0,
                    identity_distinct_count INTEGER DEFAULT 0,
                    identity_matched_count INTEGER DEFAULT 0,
                    identity_unresolved_count INTEGER DEFAULT 0,
                    identity_ambiguous_count INTEGER DEFAULT 0,
                    identity_invalid_count INTEGER DEFAULT 0,
                    identity_mapped_at TEXT,
                    created_at TEXT
                );
                CREATE TABLE IF NOT EXISTS vehicle_mr_online_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    snapshot_id INTEGER,
                    ac_time TEXT,
                    peer_name TEXT,
                    peer_mac TEXT,
                    local_ap_name TEXT,
                    local_mac TEXT,
                    status TEXT,
                    rssi INTEGER,
                    rx_packets INTEGER,
                    tx_packets INTEGER,
                    train_id TEXT,
                    train_display_name TEXT,
                    train_no TEXT,
                    car_end TEXT,
                    car_end_label TEXT,
                    matched_station TEXT,
                    matched_ap_name TEXT,
                    match_method TEXT,
                    match_score INTEGER,
                    station_source TEXT,
                    identity_entity_id TEXT,
                    identity_revision INTEGER DEFAULT 0,
                    identity_status TEXT,
                    identity_source TEXT,
                    identity_reason TEXT,
                    matched_alias_type TEXT,
                    matched_ap_mac TEXT,
                    matched_radio_id INTEGER,
                    matched_section TEXT,
                    created_at TEXT
                );
                CREATE TABLE IF NOT EXISTS vehicle_mr_train_current_state (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    train_id TEXT NOT NULL UNIQUE,
                    train_display_name TEXT,
                    train_no TEXT,
                    is_registered INTEGER,
                    status TEXT,
                    current_station TEXT,
                    last_ac_time TEXT,
                    last_seen_at TEXT,
                    tc1_seen INTEGER,
                    tc1_station TEXT,
                    tc1_ap_name TEXT,
                    tc1_rssi INTEGER,
                    tc1_last_seen_at TEXT,
                    tc2_seen INTEGER,
                    tc2_station TEXT,
                    tc2_ap_name TEXT,
                    tc2_rssi INTEGER,
                    tc2_last_seen_at TEXT,
                    online_policy TEXT DEFAULT 'auto',
                    expected_end TEXT,
                    direction TEXT,
                    status_reason TEXT,
                    updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS vehicle_mr_train_pass_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    train_id TEXT,
                    train_display_name TEXT,
                    train_no TEXT,
                    car_end TEXT,
                    car_end_label TEXT,
                    event_time TEXT,
                    event_type TEXT,
                    status TEXT,
                    station TEXT,
                    ap_name TEXT,
                    rssi INTEGER,
                    online_policy TEXT DEFAULT 'auto',
                    expected_end TEXT,
                    direction TEXT,
                    status_reason TEXT,
                    created_at TEXT
                );
                CREATE TABLE IF NOT EXISTS vehicle_mr_train_mapping (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    enabled INTEGER DEFAULT 1,
                    train_display_name TEXT NOT NULL,
                    train_id TEXT,
                    train_no TEXT,
                    tc1_peer_name TEXT,
                    tc2_peer_name TEXT,
                    online_policy TEXT DEFAULT 'auto',
                    remark TEXT,
                    created_at TEXT,
                    updated_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_links_snapshot ON vehicle_mr_online_links(snapshot_id);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_links_snapshot_id ON vehicle_mr_online_links(snapshot_id, id);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_links_ac_time_id ON vehicle_mr_online_links(ac_time, id);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_links_peer_time_id ON vehicle_mr_online_links(peer_name, ac_time, id);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_links_ap_time_id ON vehicle_mr_online_links(local_ap_name, ac_time, id);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_snapshots_ac_time_id ON vehicle_mr_online_snapshots(ac_time, id);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_pass_train_time ON vehicle_mr_train_pass_events(train_id, event_time);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_pass_no_time ON vehicle_mr_train_pass_events(train_no, event_time);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_pass_display_time ON vehicle_mr_train_pass_events(train_display_name, event_time);
                CREATE INDEX IF NOT EXISTS idx_vehicle_mr_pass_filters ON vehicle_mr_train_pass_events(car_end_label, status, event_time);
                """
            )
            self._ensure_columns(conn)

    def _ensure_columns(self, conn: sqlite3.Connection) -> None:
        additions = {
            "vehicle_mr_online_snapshots": {
                "identity_revision": "INTEGER DEFAULT 0",
                "identity_index_status": "TEXT",
                "identity_requested_count": "INTEGER DEFAULT 0",
                "identity_distinct_count": "INTEGER DEFAULT 0",
                "identity_matched_count": "INTEGER DEFAULT 0",
                "identity_unresolved_count": "INTEGER DEFAULT 0",
                "identity_ambiguous_count": "INTEGER DEFAULT 0",
                "identity_invalid_count": "INTEGER DEFAULT 0",
                "identity_mapped_at": "TEXT",
            },
            "vehicle_mr_online_links": {
                "train_display_name": "TEXT",
                "match_method": "TEXT",
                "match_score": "INTEGER",
                "station_source": "TEXT",
                "identity_entity_id": "TEXT",
                "identity_revision": "INTEGER DEFAULT 0",
                "identity_status": "TEXT",
                "identity_source": "TEXT",
                "identity_reason": "TEXT",
                "matched_alias_type": "TEXT",
                "matched_ap_mac": "TEXT",
                "matched_radio_id": "INTEGER",
                "matched_section": "TEXT",
            },
            "vehicle_mr_train_current_state": {
                "train_display_name": "TEXT",
                "online_policy": "TEXT DEFAULT 'auto'",
                "expected_end": "TEXT",
                "direction": "TEXT",
                "status_reason": "TEXT",
            },
            "vehicle_mr_train_pass_events": {
                "train_display_name": "TEXT",
                "online_policy": "TEXT DEFAULT 'auto'",
                "expected_end": "TEXT",
                "direction": "TEXT",
                "status_reason": "TEXT",
            },
            "vehicle_mr_train_mapping": {
                "enabled": "INTEGER DEFAULT 1",
                "train_display_name": "TEXT",
                "train_id": "TEXT",
                "train_no": "TEXT",
                "tc1_peer_name": "TEXT",
                "tc2_peer_name": "TEXT",
                "online_policy": "TEXT DEFAULT 'auto'",
                "remark": "TEXT",
                "created_at": "TEXT",
                "updated_at": "TEXT",
            },
        }
        for table, columns in additions.items():
            existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            for column, column_type in columns.items():
                if column not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")

    def connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def cleanup_history(self, retention_days: int = 30, now: datetime | None = None) -> int:
        cutoff = (now or datetime.now()) - timedelta(days=max(1, int(retention_days)))
        cutoff_text = cutoff.strftime("%Y-%m-%d %H:%M:%S")
        deleted = 0
        with self.connect() as conn:
            for table, field in (
                ("vehicle_mr_online_links", "created_at"),
                ("vehicle_mr_online_snapshots", "created_at"),
                ("vehicle_mr_train_pass_events", "created_at"),
                ("vehicle_mr_online_sessions", "created_at"),
            ):
                cursor = conn.execute(f"DELETE FROM {table} WHERE {field} < ?", (cutoff_text,))
                deleted += int(cursor.rowcount if cursor.rowcount is not None else 0)
        try:
            from netconsole.core import app_logger

            app_logger.log_info("VEHICLE_MR_HISTORY_CLEANUP", f"retention_days={retention_days}, deleted={deleted}")
        except Exception:
            pass
        return deleted

    def list_mappings(self) -> list[VehicleMrTrainMapping]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM vehicle_mr_train_mapping ORDER BY CAST(train_no AS INTEGER), id").fetchall()
        return [_mapping_from_row(row) for row in rows]

    def save_mappings(self, mappings: list[VehicleMrTrainMapping]) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._validate_mappings(mappings)
        with self.connect() as conn:
            conn.execute("DELETE FROM vehicle_mr_train_mapping")
            conn.executemany(
                """
                INSERT INTO vehicle_mr_train_mapping (
                    enabled, train_display_name, train_id, train_no, tc1_peer_name, tc2_peer_name,
                    online_policy, remark, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        1 if mapping.enabled else 0,
                        mapping.display_name,
                        mapping.train_id or f"列车{mapping.train_no}",
                        mapping.train_no or normalize_train_no(mapping.display_name),
                        mapping.tc1_peer_name.strip(),
                        mapping.tc2_peer_name.strip(),
                        normalize_online_policy(mapping.online_policy),
                        mapping.remark.strip(),
                        mapping.created_at or now,
                        now,
                    )
                    for mapping in mappings
                    if mapping.display_name and (mapping.tc1_peer_name.strip() or mapping.tc2_peer_name.strip())
                ],
            )

    def import_mapping_rows(self, rows: list[dict[str, object]]) -> int:
        mappings: list[VehicleMrTrainMapping] = []
        for row in rows:
            display_name = str(row.get("车次") or row.get("train") or row.get("train_display_name") or "").strip()
            tc1 = str(row.get("TC1") or row.get("tc1") or "").strip()
            tc2 = str(row.get("TC2") or row.get("tc2") or "").strip()
            online_policy = normalize_online_policy(row.get("在线策略") or row.get("online_policy") or row.get("policy") or "")
            remark = str(row.get("备注") or row.get("remark") or "").strip()
            if not display_name and not tc1 and not tc2 and not remark:
                continue
            if not display_name:
                raise ValueError("车次不能为空")
            if not tc1 and not tc2:
                raise ValueError(f"{display_name} 的 TC1 和 TC2 不能同时为空")
            train_no = normalize_train_no(display_name)
            mappings.append(
                VehicleMrTrainMapping(
                    enabled=True,
                    train_display_name=f"{train_no}车" if train_no else display_name,
                    train_id=f"列车{train_no}" if train_no else display_name,
                    train_no=train_no,
                    tc1_peer_name=tc1,
                    tc2_peer_name=tc2,
                    online_policy=online_policy,
                    remark=remark,
                )
            )
        self.save_mappings(mappings)
        return len(mappings)

    def _validate_mappings(self, mappings: list[VehicleMrTrainMapping]) -> None:
        seen: dict[str, str] = {}
        for mapping in mappings:
            if not mapping.enabled:
                continue
            display_name = mapping.display_name
            for label, peer in (("TC1", mapping.tc1_peer_name.strip()), ("TC2", mapping.tc2_peer_name.strip())):
                if not peer:
                    continue
                owner = seen.get(peer)
                if owner:
                    raise ValueError(f"Peer Name 重复：{peer} 已用于 {owner}")
                seen[peer] = f"{display_name} {label}"

    def create_session(self, ac: Device, interval: int) -> str:
        now = datetime.now().isoformat(sep=" ", timespec="seconds")
        session_id = f"{datetime.now():%Y%m%d_%H%M%S}_{int(time.time() * 1000) & 0xFFFFFF:06x}"
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO vehicle_mr_online_sessions (
                    session_id, ac_device_id, ac_name, started_at, sample_interval_seconds,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, ac.id, ac.name, now, interval, "连接中", now, now),
            )
        return session_id

    def update_session(self, session_id: str, status: str, ac_time: str = "", error: str = "", stopped: bool = False) -> None:
        now = datetime.now().isoformat(sep=" ", timespec="seconds")
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE vehicle_mr_online_sessions
                SET status = ?, last_ac_time = COALESCE(NULLIF(?, ''), last_ac_time),
                    last_error = ?, stopped_at = CASE WHEN ? THEN ? ELSE stopped_at END, updated_at = ?
                WHERE session_id = ?
                """,
                (status, ac_time, error, 1 if stopped else 0, now, now, session_id),
            )

    def load_current_states(self) -> dict[str, VehicleMrTrainState]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM vehicle_mr_train_current_state").fetchall()
        result: dict[str, VehicleMrTrainState] = {}
        for row in rows:
            result[str(row["train_id"])] = _state_from_row(row)
        return result

    def list_current_states(self) -> list[VehicleMrTrainState]:
        return sorted(self.load_current_states().values(), key=train_sort_key)

    def merge_duplicate_current_states_by_train_no(self, registered_trains: dict[str, VehicleMrTrainState]) -> None:
        registered_by_no = {train.train_no: train for train in registered_trains.values() if train.train_no}
        if not registered_by_no:
            return
        current = self.load_current_states()
        updates: list[tuple[str, str]] = []
        deletes: list[str] = []
        with self.connect() as conn:
            for train in current.values():
                official = registered_by_no.get(train.train_no)
                if official is None or train.train_id == official.train_id or train.is_registered:
                    continue
                merged = _merge_train_state(official, train)
                conn.execute(
                    """
                    INSERT INTO vehicle_mr_train_current_state (
                        session_id, train_id, train_no, is_registered, status, current_station, last_ac_time,
                        train_display_name, last_seen_at, tc1_seen, tc1_station, tc1_ap_name, tc1_rssi, tc1_last_seen_at,
                        tc2_seen, tc2_station, tc2_ap_name, tc2_rssi, tc2_last_seen_at,
                        online_policy, expected_end, direction, status_reason, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(train_id) DO UPDATE SET
                        status = excluded.status,
                        current_station = excluded.current_station,
                        last_ac_time = excluded.last_ac_time,
                        train_display_name = excluded.train_display_name,
                        last_seen_at = excluded.last_seen_at,
                        tc1_seen = excluded.tc1_seen,
                        tc1_station = excluded.tc1_station,
                        tc1_ap_name = excluded.tc1_ap_name,
                        tc1_rssi = excluded.tc1_rssi,
                        tc1_last_seen_at = excluded.tc1_last_seen_at,
                        tc2_seen = excluded.tc2_seen,
                        tc2_station = excluded.tc2_station,
                        tc2_ap_name = excluded.tc2_ap_name,
                        tc2_rssi = excluded.tc2_rssi,
                        tc2_last_seen_at = excluded.tc2_last_seen_at,
                        online_policy = excluded.online_policy,
                        expected_end = excluded.expected_end,
                        direction = excluded.direction,
                        status_reason = excluded.status_reason,
                        updated_at = excluded.updated_at
                    """,
                    _state_values("", merged, datetime.now().isoformat(sep=" ", timespec="seconds")),
                )
                updates.append((official.train_id, train.train_id))
                deletes.append(train.train_id)
            for official_id, duplicate_id in updates:
                conn.execute("UPDATE vehicle_mr_train_pass_events SET train_id = ?, train_display_name = ? WHERE train_id = ?", (official_id, registered_trains[official_id].display_name, duplicate_id))
            for duplicate_id in deletes:
                conn.execute("DELETE FROM vehicle_mr_train_current_state WHERE train_id = ?", (duplicate_id,))


    def list_events(self, train_id: str, limit: int = 200) -> list[dict[str, object]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM vehicle_mr_train_pass_events
                WHERE train_id = ? OR (train_no != '' AND train_no = ?)
                ORDER BY id DESC
                LIMIT ?
                """,
                (train_id, normalize_train_no(train_id), int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_history_events(
        self,
        train_id: str,
        *,
        start_time: str = "",
        end_time: str = "",
        car_end_label: str | Sequence[str] = "",
        status: str | Sequence[str] = "",
        station: str = "",
        ap_name: str = "",
        limit: int = 200,
    ) -> list[dict[str, object]]:
        size = min(max(int(limit), 1), 2000)
        if not any((start_time, end_time, car_end_label, status, station, ap_name)):
            return self.list_events(train_id, size)
        return self.query_events(
            train_id,
            start_time,
            end_time,
            car_end_label=car_end_label,
            status=status,
            station=station,
            ap_name=ap_name,
            limit=size,
        )

    def query_events(
        self,
        train_identifier: str,
        start_time: str,
        end_time: str,
        car_end_label: str | Sequence[str] = "",
        status: str | Sequence[str] = "",
        station: str = "",
        ap_name: str = "",
        limit: int = 5000,
    ) -> list[dict[str, object]]:
        train_no = normalize_train_no(train_identifier)
        clauses = ["(train_id = ? OR (train_no != '' AND train_no = ?) OR train_display_name = ?)"]
        params: list[object] = [train_identifier, train_no, f"{train_no}车" if train_no else train_identifier]
        if start_time:
            clauses.append("event_time >= ?")
            params.append(start_time)
        if end_time:
            clauses.append("event_time <= ?")
            params.append(end_time)
        car_end_values = _filter_values(car_end_label)
        if car_end_values:
            clauses.append(f"car_end_label IN ({','.join('?' for _ in car_end_values)})")
            params.extend(sorted(car_end_values))
        status_values = {
            expanded
            for value in _filter_values(status)
            for expanded in HISTORY_STATUS_GROUPS.get(value, frozenset({value}))
        }
        if status_values:
            clauses.append(f"status IN ({','.join('?' for _ in status_values)})")
            params.extend(sorted(status_values))
        if station:
            clauses.append("station LIKE ?")
            params.append(f"%{station}%")
        if ap_name:
            clauses.append("ap_name LIKE ?")
            params.append(f"%{ap_name}%")
        params.append(int(limit))
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM vehicle_mr_train_pass_events
                WHERE {' AND '.join(clauses)}
                ORDER BY event_time ASC, id ASC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def backfill_event_stations(self, query_service: ApIdentityMapService) -> int:
        with self.connect() as conn:
            link_rows = conn.execute(
                """
                SELECT DISTINCT local_mac, local_ap_name
                FROM vehicle_mr_online_links
                WHERE local_mac IS NOT NULL AND TRIM(local_mac) <> ''
                """
            ).fetchall()
            snapshot = resolve_vehicle_mr_identity_snapshot(
                query_service,
                [
                    VehicleMrMeshLink(
                        local_ap_name=str(row["local_ap_name"] or ""),
                        local_mac=str(row["local_mac"] or ""),
                        peer_name="",
                    )
                    for row in link_rows
                ],
            )
            stations_by_name: dict[str, set[str]] = {}
            for row in link_rows:
                matched = match_ap(
                    str(row["local_ap_name"] or ""),
                    snapshot,
                    str(row["local_mac"] or ""),
                )
                if (
                    matched is not None
                    and not is_empty_station(matched.station)
                    and matched.station != UNKNOWN_STATION
                ):
                    stations_by_name.setdefault(
                        str(row["local_ap_name"] or ""),
                        set(),
                    ).add(matched.station)
            rows = conn.execute(
                """
                SELECT id, ap_name, station FROM vehicle_mr_train_pass_events
                WHERE station IS NULL OR station IN ('', '-', '未知车站', '未知')
                """
            ).fetchall()
            updates: list[tuple[str, int]] = []
            for row in rows:
                stations = stations_by_name.get(str(row["ap_name"] or ""), set())
                if len(stations) == 1:
                    updates.append((next(iter(stations)), int(row["id"])))
            if updates:
                conn.executemany("UPDATE vehicle_mr_train_pass_events SET station = ? WHERE id = ?", updates)
            return len(updates)

    def persist_snapshot(
        self,
        session_id: str,
        sample_index: int,
        parse_result: VehicleMrMeshParseResult,
        trains: list[VehicleMrTrainState],
        identity_snapshot: VehicleMrIdentitySnapshot | Mapping[str, MatchedAp],
        duration_ms: int,
    ) -> int:
        now = datetime.now().isoformat(sep=" ", timespec="seconds")
        previous = self.load_current_states()
        batch = (
            identity_snapshot
            if isinstance(identity_snapshot, VehicleMrIdentitySnapshot)
            else VehicleMrIdentitySnapshot()
        )
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO vehicle_mr_online_snapshots (
                    session_id, sample_index, ac_time, local_time, command_duration_ms,
                    link_count, parse_status, error_message, identity_revision,
                    identity_index_status, identity_requested_count, identity_distinct_count,
                    identity_matched_count, identity_unresolved_count,
                    identity_ambiguous_count, identity_invalid_count, identity_mapped_at,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    sample_index,
                    parse_result.ac_time,
                    now,
                    duration_ms,
                    len(parse_result.links),
                    parse_result.parse_status,
                    parse_result.error_message,
                    batch.revision,
                    batch.index_status,
                    batch.requested_count,
                    batch.distinct_count,
                    batch.matched_count,
                    batch.unresolved_count,
                    batch.ambiguous_count,
                    batch.invalid_count,
                    now,
                    now,
                ),
            )
            snapshot_id = int(cursor.lastrowid)
            conn.executemany(
                """
                INSERT INTO vehicle_mr_online_links (
                    session_id, snapshot_id, ac_time, peer_name, peer_mac, local_ap_name, local_mac,
                    status, rssi, rx_packets, tx_packets, train_id, train_display_name, train_no, car_end, car_end_label,
                    matched_station, matched_ap_name, match_method, match_score, station_source,
                    identity_entity_id, identity_revision, identity_status, identity_source,
                    identity_reason, matched_alias_type, matched_ap_mac, matched_radio_id,
                    matched_section, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    self._link_values(
                        session_id,
                        snapshot_id,
                        parse_result.ac_time,
                        link,
                        identity_snapshot,
                        now,
                    )
                    for link in parse_result.links
                ],
            )
            for train in trains:
                conn.execute(
                    """
                    INSERT INTO vehicle_mr_train_current_state (
                        session_id, train_id, train_no, is_registered, status, current_station, last_ac_time,
                        train_display_name, last_seen_at, tc1_seen, tc1_station, tc1_ap_name, tc1_rssi, tc1_last_seen_at,
                        tc2_seen, tc2_station, tc2_ap_name, tc2_rssi, tc2_last_seen_at,
                        online_policy, expected_end, direction, status_reason, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(train_id) DO UPDATE SET
                        session_id = excluded.session_id,
                        train_no = excluded.train_no,
                        train_display_name = excluded.train_display_name,
                        is_registered = excluded.is_registered,
                        status = excluded.status,
                        current_station = excluded.current_station,
                        last_ac_time = excluded.last_ac_time,
                        last_seen_at = excluded.last_seen_at,
                        tc1_seen = excluded.tc1_seen,
                        tc1_station = excluded.tc1_station,
                        tc1_ap_name = excluded.tc1_ap_name,
                        tc1_rssi = excluded.tc1_rssi,
                        tc1_last_seen_at = excluded.tc1_last_seen_at,
                        tc2_seen = excluded.tc2_seen,
                        tc2_station = excluded.tc2_station,
                        tc2_ap_name = excluded.tc2_ap_name,
                        tc2_rssi = excluded.tc2_rssi,
                        tc2_last_seen_at = excluded.tc2_last_seen_at,
                        online_policy = excluded.online_policy,
                        expected_end = excluded.expected_end,
                        direction = excluded.direction,
                        status_reason = excluded.status_reason,
                        updated_at = excluded.updated_at
                    """,
                    _state_values(session_id, train, now),
                )
                self._append_events(conn, session_id, previous.get(train.train_id), train, now)
        return snapshot_id

    def _link_values(
        self,
        session_id: str,
        snapshot_id: int,
        ac_time: str,
        link: VehicleMrMeshLink,
        identity_snapshot: VehicleMrIdentitySnapshot | Mapping[str, MatchedAp],
        now: str,
    ) -> tuple[object, ...]:
        identity = parse_train_identity(link.peer_name)
        identity_match = (
            identity_snapshot.match_for(link.local_mac)
            if isinstance(identity_snapshot, VehicleMrIdentitySnapshot)
            else ApIdentityMatch(
                status="invalid" if normalize_mac_key(link.local_mac) is None else "unresolved",
                query_mac=normalize_mac_key(link.local_mac) or "",
                unresolved_reason=(
                    "invalid_peer_mac"
                    if normalize_mac_key(link.local_mac) is None
                    else "exact_alias_not_found"
                ),
            )
        )
        matched = match_ap(link.local_ap_name, identity_snapshot, link.local_mac)
        train_display_name = f"{identity.train_no}车" if identity else ""
        return (
            session_id,
            snapshot_id,
            ac_time,
            link.peer_name,
            link.peer_mac,
            link.local_ap_name,
            link.local_mac,
            link.status,
            link.rssi,
            link.rx_packets,
            link.tx_packets,
            identity.train_id if identity else "",
            train_display_name,
            identity.train_no if identity else "",
            identity.car_end if identity else "",
            identity.car_end_label if identity else "",
            matched.station if matched else UNKNOWN_STATION,
            matched.ap_name if matched else link.local_ap_name,
            matched.match_method if matched else "unmatched",
            matched.match_score if matched else 0,
            matched.station_source if matched else "",
            identity_match.matched_entity_id,
            identity_match.identity_revision,
            identity_match.status,
            identity_match.matched_source,
            identity_match.unresolved_reason,
            identity_match.matched_alias_type,
            identity_match.effective_ap_mac,
            identity_match.radio_id,
            identity_match.section,
            now,
        )

    def _append_events(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        old: VehicleMrTrainState | None,
        new: VehicleMrTrainState,
        now: str,
    ) -> None:
        for car_end, label, old_end, new_end in (
            ("CT", "TC1", old.tc1 if old else None, new.tc1),
            ("CW", "TC2", old.tc2 if old else None, new.tc2),
        ):
            event_type = _event_type(old_end, new_end)
            if not event_type:
                continue
            conn.execute(
                """
                INSERT INTO vehicle_mr_train_pass_events (
                    session_id, train_id, train_display_name, train_no, car_end, car_end_label, event_time,
                    event_type, status, station, ap_name, rssi, online_policy, expected_end, direction,
                    status_reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    new.train_id,
                    new.display_name,
                    new.train_no,
                    car_end,
                    label,
                    new.last_ac_time or now,
                    event_type,
                    new.status,
                    new_end.station if new_end.seen else "-",
                    new_end.ap_name if new_end.seen else "-",
                    new_end.rssi,
                    normalize_online_policy(new.online_policy),
                    new.expected_end,
                    new.direction,
                    new.status_reason,
                    now,
                ),
            )


def _event_type(old: VehicleMrEndState | None, new: VehicleMrEndState) -> str:
    if old is None:
        return "online" if new.seen else ""
    if old.seen != new.seen:
        return "online" if new.seen else "offline"
    if new.seen and old.station != new.station:
        return "station_changed"
    if new.seen and old.ap_name != new.ap_name:
        return "ap_changed"
    return ""


def _state_values(session_id: str, train: VehicleMrTrainState, now: str) -> tuple[object, ...]:
    return (
        session_id,
        train.train_id,
        train.train_no,
        1 if train.is_registered else 0,
        train.status,
        train.current_station,
        train.last_ac_time,
        train.display_name,
        train.last_seen_at,
        1 if train.tc1.seen else 0,
        train.tc1.station,
        train.tc1.ap_name,
        train.tc1.rssi,
        train.tc1.last_seen_at,
        1 if train.tc2.seen else 0,
        train.tc2.station,
        train.tc2.ap_name,
        train.tc2.rssi,
        train.tc2.last_seen_at,
        normalize_online_policy(train.online_policy),
        train.expected_end,
        train.direction,
        train.status_reason,
        now,
    )


def _state_from_row(row: sqlite3.Row) -> VehicleMrTrainState:
    return VehicleMrTrainState(
        train_id=str(row["train_id"]),
        train_no=str(row["train_no"] or ""),
        is_registered=bool(row["is_registered"]),
        status=str(row["status"] or TRAIN_STATUS_OFFLINE),
        current_station=str(row["current_station"] or "-"),
        last_ac_time=str(row["last_ac_time"] or ""),
        last_seen_at=str(row["last_seen_at"] or ""),
        tc1=VehicleMrEndState(bool(row["tc1_seen"]), str(row["tc1_station"] or ""), str(row["tc1_ap_name"] or ""), row["tc1_rssi"], str(row["tc1_last_seen_at"] or "")),
        tc2=VehicleMrEndState(bool(row["tc2_seen"]), str(row["tc2_station"] or ""), str(row["tc2_ap_name"] or ""), row["tc2_rssi"], str(row["tc2_last_seen_at"] or "")),
        online_policy=normalize_online_policy(row["online_policy"] if "online_policy" in row.keys() else ""),
        expected_end=str(row["expected_end"] or "") if "expected_end" in row.keys() else "",
        direction=str(row["direction"] or "未知") if "direction" in row.keys() else "未知",
        status_reason=str(row["status_reason"] or "") if "status_reason" in row.keys() else "",
    )


def _merge_train_state(official: VehicleMrTrainState, duplicate: VehicleMrTrainState) -> VehicleMrTrainState:
    merged = VehicleMrTrainState(official.train_id, official.train_no, True)
    merged.tc1 = duplicate.tc1 if duplicate.tc1.seen or duplicate.tc1.last_seen_at else official.tc1
    merged.tc2 = duplicate.tc2 if duplicate.tc2.seen or duplicate.tc2.last_seen_at else official.tc2
    merged.status = duplicate.status
    merged.current_station = duplicate.current_station
    merged.last_ac_time = duplicate.last_ac_time
    merged.last_seen_at = duplicate.last_seen_at
    merged.online_policy = normalize_online_policy(official.online_policy or duplicate.online_policy)
    merged.expected_end = duplicate.expected_end
    merged.direction = duplicate.direction
    merged.status_reason = duplicate.status_reason
    return merged


def load_group_names(repository: DeviceRepository, site_name: str) -> dict[int, str]:
    groups = DeviceGroupRepository(repository.database, site_name).list()
    return {int(group.id): group.name for group in groups if group.id is not None}


def resolve_ap_station(record: dict[str, object]) -> tuple[str | None, str]:
    for key in (
        "optical.site",
        "optical.site_name",
        "resource.site",
        "resource.site_name",
        "metadata.site_name",
        "metadata.site",
        "resource.metadata_site",
        "resource.metadata_site_name",
    ):
        value = record.get(key)
        if not is_empty_station(value):
            return str(value).strip(), key
    return None, ""


def backfill_fit_ap_resource_station_from_optical(repository: DeviceRepository) -> int:
    with repository.database.connect() as conn:
        if not _table_exists(conn, "ac_fit_ap_resources") or not _table_exists(conn, "ac_fit_ap_optical"):
            return 0
        resources = conn.execute(
            "SELECT id AS resource_id, site AS resource_site, ap_mac AS resource_ap_mac FROM ac_fit_ap_resources"
        ).fetchall()
        optical_rows = conn.execute("SELECT ap_mac, site FROM ac_fit_ap_optical").fetchall()
        sites_by_mac: dict[str, set[str]] = {}
        for row in optical_rows:
            ap_mac = normalize_mac(row["ap_mac"])
            site = str(row["site"] or "").strip()
            if not ap_mac or is_empty_station(site):
                continue
            sites_by_mac.setdefault(ap_mac, set()).add(site)
        updates: list[tuple[str, int]] = []
        for row in resources:
            resource_mac = normalize_mac(row["resource_ap_mac"])
            sites = sites_by_mac.get(resource_mac, set()) if resource_mac else set()
            if is_empty_station(row["resource_site"]) and len(sites) == 1:
                updates.append((next(iter(sites)), int(row["resource_id"])))
        if updates:
            conn.executemany("UPDATE ac_fit_ap_resources SET site = ?, updated_at = COALESCE(updated_at, datetime('now')) WHERE id = ?", updates)
            conn.commit()
        return len(updates)


def load_trackside_ap_lookup(repository: DeviceRepository) -> ApIdentityMapService:
    return ApIdentityMapService(repository.database)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", (table,)).fetchone() is not None


def is_ac_device(device: Device) -> bool:
    text = " ".join(str(value or "") for value in (device.device_type, device.name, device.system_name)).upper()
    return "AC" in text or "无线控制器" in text


class VehicleMrConnectionFactory(Protocol):
    def __call__(self, config: OnlineMrConnectionConfig):
        ...


class VehicleMrOnlineCollector:
    def __init__(
        self,
        ac: Device,
        site_name: str,
        interval_seconds: int,
        store: VehicleMrOnlineStore,
        registered_trains: dict[str, VehicleMrTrainState],
        identity_query_service: ApIdentityMapService,
        mapping_lookup: dict[str, TrainIdentity] | None,
        connection_config: OnlineMrConnectionConfig,
        connection_factory: VehicleMrConnectionFactory | None = None,
        parser: VehicleMrMeshLinkParser | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self.ac = ac
        self.site_name = site_name
        self.interval_seconds = max(3, min(300, int(interval_seconds)))
        self.store = store
        self.registered_trains = registered_trains
        self.identity_query_service = identity_query_service
        self.mapping_lookup = mapping_lookup or {}
        self.connection_config = connection_config
        if connection_factory is None:
            # An offline parser import must not initialize the live collector's
            # logger, which resolves the configured runtime DataRoot.
            from netconsole.services.online_mr_collector import NetmikoShellConnection

            connection_factory = NetmikoShellConnection
        self.connection_factory = connection_factory
        self.parser = parser or H3CComwareV9VehicleMrMeshLinkParser()
        self.sleeper = sleeper or time.sleep
        self.cancelled = False
        self.session_id = ""
        self.connection = None
        self.sample_index = 0
        self.current_by_train = store.load_current_states()

    def run_forever(
        self,
        callback: Callable[[VehicleMrOnlineSnapshot], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> None:
        self.session_id = self.store.create_session(self.ac, self.interval_seconds)
        self._emit(callback, "连接中")
        try:
            self.connection = self.connection_factory(self.connection_config)
            self.connection.send_command(VEHICLE_INIT_COMMAND, self.connection_config.command_timeout)
            self.store.update_session(self.session_id, "采集中")
            while not self.cancelled and not (should_cancel and should_cancel()):
                started = time.monotonic()
                snapshot = self.run_once()
                if callback:
                    callback(snapshot)
                elapsed = time.monotonic() - started
                wait = max(0.0, self.interval_seconds - elapsed)
                deadline = time.monotonic() + wait
                while not self.cancelled and not (should_cancel and should_cancel()) and time.monotonic() < deadline:
                    self.sleeper(min(0.2, deadline - time.monotonic()))
            if should_cancel and should_cancel():
                self.cancelled = True
        except Exception as exc:
            self.store.update_session(self.session_id, "连接失败", error=str(exc))
            self._emit(callback, "连接失败", str(exc))
        finally:
            if self.connection is not None:
                try:
                    self.connection.close()
                except Exception:
                    pass
            if self.session_id:
                final_status = "已停止" if self.cancelled else "连接失败"
                self.store.update_session(self.session_id, final_status, stopped=True)

    def run_once(self) -> VehicleMrOnlineSnapshot:
        if self.connection is None:
            raise RuntimeError("connection is not ready")
        self.sample_index += 1
        started = time.monotonic()
        try:
            raw_text = "\n".join(self.connection.send_command(command, self.connection_config.command_timeout) for command in VEHICLE_SAMPLE_COMMANDS)
        except Exception as exc:
            self.store.update_session(self.session_id, "连接失败", error=str(exc))
            return VehicleMrOnlineSnapshot(self.session_id, "连接失败", trains=list(self.current_by_train.values()), error_message=str(exc))
        parse_result = self.parser.parse(raw_text)
        duration_ms = int((time.monotonic() - started) * 1000)
        if parse_result.parse_status == "FAILED":
            self.store.update_session(self.session_id, "解析失败/格式未适配", parse_result.ac_time, parse_result.error_message)
            return VehicleMrOnlineSnapshot(self.session_id, "解析失败/格式未适配", parse_result.ac_time, list(self.current_by_train.values()), parse_result.error_message)
        identity_snapshot = resolve_vehicle_mr_identity_snapshot(
            self.identity_query_service,
            parse_result.links,
        )
        trains = build_train_states(
            self.registered_trains,
            parse_result,
            identity_snapshot,
            self.current_by_train,
            self.mapping_lookup,
        )
        self.store.persist_snapshot(
            self.session_id,
            self.sample_index,
            parse_result,
            trains,
            identity_snapshot,
            duration_ms,
        )
        self.current_by_train = {train.train_id: train for train in trains}
        self.store.update_session(self.session_id, "采集中", parse_result.ac_time)
        return VehicleMrOnlineSnapshot(self.session_id, "采集中", parse_result.ac_time, trains)

    def _emit(self, callback: Callable[[VehicleMrOnlineSnapshot], None] | None, status: str, error: str = "") -> None:
        if callback:
            callback(VehicleMrOnlineSnapshot(self.session_id, status, trains=list(self.current_by_train.values()), error_message=error))


def ensure_vehicle_mr_root(paths: PathResolver, site_name: str) -> Path:
    root = paths.online_mr_root(site_name)
    root.mkdir(parents=True, exist_ok=True)
    return root
