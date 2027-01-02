"""Read-only parser fragments pinned to 8.6 b8ae8de9; no storage or transport runtime.

See the B12 reuse notes for the exact source paths and selected functions.
Keep function bodies identical to the pinned source when extending this suite.
"""

from __future__ import annotations

import base64
import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Mapping


MAX_LEGACY_LINE_BYTES = 1024 * 1024
MAX_LEGACY_WIRE_BYTES = 256 * 1024
_MAX_INT = (1 << 63) - 1
_MAX_FIELD_CHARS = 1024
_MAX_JSON_DEPTH = 32
_BOM = b"\xef\xbb\xbf"


class _JsonInt(int):
    def __new__(cls, text: str):
        if len(text) > 64:
            raise ValueError("oversized JSON number")
        value = super().__new__(cls, text)
        value.lexeme = text
        return value


class _JsonFloat(float):
    def __new__(cls, text: str):
        if len(text) > 64:
            raise ValueError("oversized JSON number")
        value = super().__new__(cls, text)
        if not math.isfinite(value) or (
            value == 0 and any(c in "123456789" for c in text.lower().partition("e")[0])
        ):
            raise ValueError("unrepresentable JSON number")
        value.lexeme = text
        return value


@dataclass(frozen=True, slots=True)
class LegacyObservation:
    """原始字节、来源声明和派生说明分开；所有身份都未做二次确认。"""

    kind: str
    site_id: str
    evidence_type: str
    raw_line: bytes
    wire_bytes: bytes | None = None
    role: str | None = None
    target: str | None = None
    received_time: str | None = None
    source_time: str | None = None
    received_timezone: str | None = None
    source_timezone: str | None = None
    source_time_origin: str | None = None
    sample_time: str | None = None
    sample_time_timezone: str | None = None
    native_sequence: int | None = None
    native_run_id: str | None = None
    peer_sequence: int | None = None
    peer_port: int | None = None
    transport: str | None = None
    device_id: int | None = None
    device_uuid: str | None = None
    device_confidence: str | None = None
    identity_status: str | None = None
    mr_id: str | None = None
    report_schema: int | None = None
    rtt_ms: float | None = None
    loss_percent: float | None = None
    ok: bool | None = None
    error: str | None = None
    status: str | None = None
    parse_status: str | None = None
    sample_raw_type: str | None = None
    sample_raw_json: str | None = None
    backend: str | None = None
    truncated: bool | None = None


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _reject_constant(_text: str) -> None:
    raise ValueError("nonfinite JSON constant")


def _object(raw: bytes) -> dict:
    content = raw.removesuffix(b"\r\n") if raw.endswith(b"\r\n") else raw.removesuffix(b"\n")
    if b"\n" in content or b"\r" in content:
        raise ValueError("expected one archived JSON line")
    try:
        obj = json.loads(
            content.removeprefix(_BOM).decode("utf-8", errors="strict"),
            object_pairs_hook=_unique_object, parse_constant=_reject_constant,
            parse_int=_JsonInt, parse_float=_JsonFloat,
        )
        if type(obj) is not dict:
            raise ValueError("expected a JSON object")
        # JSON escapes can produce surrogate code points despite valid UTF-8 input.
        # Reject them before any later SQLite export, and bound semantic nesting.
        def validate(value: object, depth: int) -> None:
            if depth > _MAX_JSON_DEPTH:
                raise ValueError("legacy JSON nesting exceeds limit")
            if type(value) is str:
                value.encode("utf-8")
            elif type(value) is dict:
                for key, child in value.items():
                    key.encode("utf-8")
                    validate(child, depth + 1)
            elif type(value) is list:
                for child in value:
                    validate(child, depth + 1)

        validate(obj, 0)
        return obj
    except (ValueError, RecursionError, OverflowError):
        # 错误信息不回显现场数据、设备标识或源报文。
        raise ValueError("invalid archived UTF-8 JSON object") from None


def _text(value: object, label: str) -> str | None:
    if value is None or (type(value) is str and value == ""):
        return None
    if type(value) is not str or len(value) > _MAX_FIELD_CHARS:
        raise ValueError(f"invalid archived {label}")
    return value


def _integer(value: object, label: str, maximum: int = _MAX_INT) -> int | None:
    if value is None:
        return None
    if not isinstance(value, _JsonInt) or not 0 <= value <= maximum:
        raise ValueError(f"invalid archived {label}")
    return int(value)


def _measurement(value: object, label: str, maximum: float) -> float | None:
    if value is None:
        return None
    if not isinstance(value, (_JsonInt, _JsonFloat)) or not 0 <= value <= maximum:
        raise ValueError(f"invalid archived {label}")
    return float(value)


def _boolean(value: object, label: str) -> bool | None:
    if value is not None and type(value) is not bool:
        raise ValueError(f"invalid archived {label}")
    return value


def _clock(value: object, label: str) -> tuple[str | None, str | None]:
    # 对数值时间保留原输入 token（含小数精度/指数）；未确认单位和纪元。
    if isinstance(value, (_JsonInt, _JsonFloat)):
        return value.lexeme, "UNKNOWN"
    text = _text(value, label)
    if text is None:
        return None, None
    if text.endswith(("-00:00", "-0000", "-00")):
        return text, "UNKNOWN"
    try:
        offset = datetime.fromisoformat(text).utcoffset()
    except (ValueError, OverflowError):
        # 旧端可写入非 ISO 时间。保留声明，不用主机时区/收时回填。
        return text, "UNKNOWN"
    return text, "UNKNOWN" if offset is None else ("UTC" if not offset else "OFFSET")


def _gap(row: dict) -> bool | None:
    flags = [
        flag for key in ("truncated", "capture_truncated")
        if (flag := _boolean(row.get(key), "capture truncation flag")) is not None
    ]
    if len(flags) > 1 and flags[0] != flags[1]:
        raise ValueError("conflicting archived capture truncation flags")
    return flags[0] if flags else None


def _identity(row: dict) -> dict:
    device_id = _integer(row.get("device_id"), "device ID")
    device_uuid = _text(row.get("device_uuid"), "device UUID")
    identity_status = _text(row.get("identity_status"), "identity status")
    mr_id = _text(row.get("mr_id"), "MR ID")
    return {
        "device_id": device_id, "device_uuid": device_uuid, "identity_status": identity_status, "mr_id": mr_id,
        "device_confidence": "UNCONFIRMED"
        if any(value is not None for value in (device_id, device_uuid, identity_status, mr_id)) else None,
    }


def _read_wire(value: object) -> bytes:
    if type(value) is not str or len(value) > ((MAX_LEGACY_WIRE_BYTES + 2) // 3) * 4:
        raise ValueError("invalid or oversized archived Syslog Base64")
    try:
        wire = base64.b64decode(value, validate=True)
    except ValueError:
        raise ValueError("invalid archived Syslog Base64") from None
    if len(wire) > MAX_LEGACY_WIRE_BYTES or base64.b64encode(wire).decode("ascii") != value:
        raise ValueError("invalid or oversized archived Syslog Base64")
    return wire


def _syslog(site_id: str, line: bytes, row: dict) -> LegacyObservation:
    parsed = _text(row.get("parse_status"), "parse status")
    capture_status = _text(row.get("status"), "capture status")
    truncated = _gap(row)
    encoded_wire = row.get("raw_bytes_base64")
    wire = None if encoded_wire is None and (truncated or capture_status == "GAP") else _read_wire(encoded_wire)
    received, received_zone = _clock(row.get("receive_time"), "receive clock")
    reported, reported_zone = _clock(row.get("device_time"), "reported device clock")
    return LegacyObservation(
        "syslog", site_id, "legacy_syslog_wire", line, wire_bytes=wire,
        target=_text(row.get("source_ip"), "peer address"), peer_port=_integer(row.get("source_port"), "peer port", 65535),
        transport=_text(row.get("transport"), "transport"), native_sequence=_integer(row.get("global_receive_sequence"), "global sequence"),
        peer_sequence=_integer(row.get("source_receive_sequence"), "peer sequence"),
        native_run_id=_text(row.get("syslog_run_id"), "Syslog run ID"),
        received_time=received, received_timezone=received_zone, source_time=reported, source_timezone=reported_zone,
        source_time_origin="archive_device_time" if reported is not None else None, status=capture_status or parsed,
        parse_status=parsed, error=_text(row.get("error"), "error"), truncated=truncated, **_identity(row),
    )


def _ping(site_id: str, line: bytes, row: dict) -> LegacyObservation:
    schema = _integer(row.get("report_schema"), "Quick Ping schema")
    if schema not in (None, 2):
        raise ValueError("unsupported archived Quick Ping schema")
    record_status = _text(row.get("status"), "capture status")
    truncated = _gap(row)
    sample = row.get("sample")
    if sample is None and (record_status == "GAP" or truncated):
        sample = {}
    if type(sample) is not dict:
        raise ValueError("expected archived Quick Ping sample object")
    structured = sample.get("raw")
    if structured is not None and type(structured) is not dict:
        raise ValueError("expected structured Quick Ping sample.raw")
    raw_type = _text(sample.get("raw_type"), "sample status")
    native = (structured or {}).get(raw_type) if raw_type in ("resp", "timeout") else None
    source, source_zone = _clock(native.get("timestamp"), "fping source clock") if type(native) is dict else (None, None)
    received, received_zone = _clock(row.get("received_at"), "receive clock")
    sample_time, sample_zone = _clock(sample.get("ts"), "sample clock")
    role = _text(row.get("address_role"), "address role")
    target = _text(row.get("target_ip"), "target")
    sample_target = _text(sample.get("target"), "sample target")
    if target is not None and sample_target is not None and target != sample_target:
        raise ValueError("conflicting archived Quick Ping targets")
    return LegacyObservation(
        "quick_ping", site_id, "legacy_quick_ping_jsonl", line, role=role if role in ("PRIMARY", "BACKUP") else None,
        target=target or sample_target, received_time=received, received_timezone=received_zone,
        source_time=source, source_timezone=source_zone,
        source_time_origin="fping_structured_timestamp" if source is not None else None,
        sample_time=sample_time, sample_time_timezone=sample_zone, report_schema=schema,
        native_sequence=_integer(sample.get("seq"), "native sequence"),
        native_run_id=_text(row.get("quick_ping_run_id"), "Quick Ping run ID"),
        rtt_ms=_measurement(sample.get("rtt_ms"), "RTT", _MAX_INT),
        loss_percent=_measurement(sample.get("loss_percent"), "loss percent", 100),
        ok=_boolean(sample.get("ok"), "Ping outcome"),
        error=_text(sample.get("error"), "sample error") or _text(row.get("error"), "capture error"),
        status=record_status or raw_type, sample_raw_type=raw_type,
        sample_raw_json=json.dumps(structured, ensure_ascii=False, separators=(",", ":")) if structured is not None else None,
        backend=_text(sample.get("backend"), "backend"), truncated=truncated, **_identity(row),
    )


def parse_legacy_line(kind: str, site_id: str, raw_line: bytes) -> LegacyObservation:
    """验证一条已筛选记录。匹配归档局点；保留 LF/CRLF、BOM 或无终止符的源行。

    未识别字段仍保留在源行中。仅 Syslog 可提供解码的历史原始报文字节；
    不从 Quick Ping 的结构化对象或 Syslog raw_text 重造现场字节。
    """
    if kind not in ("quick_ping", "syslog"):
        raise ValueError("unsupported legacy observation kind")
    if type(site_id) is not str or not site_id.strip() or len(site_id) > 256:
        raise ValueError("invalid expected archived site")
    if type(raw_line) is not bytes or not 0 < len(raw_line) <= MAX_LEGACY_LINE_BYTES:
        raise ValueError("invalid or oversized archived line")
    row = _object(raw_line)
    recorded_site = _text(row.get("site_id"), "site ID")
    if recorded_site != site_id:
        raise ValueError("archived site does not match expected site")
    return _ping(recorded_site, raw_line, row) if kind == "quick_ping" else _syslog(recorded_site, raw_line, row)


STATUS_ALIASES = {
    "SUCCESS": "SUCCESS",
    "OK": "SUCCESS",
    "CONNECTED": "SUCCESS",
    "TIMEOUT": "TIMEOUT",
    "TIMED_OUT": "TIMEOUT",
    "PACKET_LOSS": "PACKET_LOSS",
    "LOSS": "PACKET_LOSS",
    "LOST": "PACKET_LOSS",
    "UNKNOWN": "UNKNOWN",
}


def _numeric(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def normalize_status(value: object) -> str | None:
    key = re.sub(r"[ -]+", "_", str(value if value is not None else "").strip().upper())
    return STATUS_ALIASES.get(key)


def _explicit_status(sample: Mapping[str, Any]) -> str | None:
    # Match the legacy `status ?? state ?? result ?? outcome` contract: once
    # the first non-null field is selected, an unknown value must not fall
    # through to a later alias.
    value: object = None
    for key in ("status", "state", "result", "outcome"):
        if key in sample and sample[key] is not None:
            value = sample[key]
            break
    return normalize_status(value)


def classify_status(sample: Mapping[str, Any]) -> str:
    explicit = _explicit_status(sample)
    if explicit:
        return explicit
    if not isinstance(sample.get("ok"), bool):
        return "UNKNOWN"
    if sample.get("timeout") is True or sample.get("timed_out") is True:
        return "TIMEOUT"
    if not sample["ok"]:
        reason = str(
            sample.get("error_code")
            or sample.get("failure_code")
            or sample.get("reason")
            or sample.get("error")
            or ""
        ).upper()
        return "TIMEOUT" if "TIMEOUT" in reason or "TIMED_OUT" in reason else "PACKET_LOSS"
    loss = _numeric(
        sample.get("loss_percent")
        if sample.get("loss_percent") is not None
        else sample.get("loss_rate_percent")
        if sample.get("loss_rate_percent") is not None
        else sample.get("packet_loss_percent")
    )
    if loss is not None and loss > 0:
        return "PACKET_LOSS"
    if _numeric(sample.get("rtt_ms")) is None:
        return "UNKNOWN"
    return "SUCCESS"


def classify_heartbeat_status(sample: Mapping[str, Any]) -> str:
    """Heartbeat keeps persisted reachability semantics independent of RTT."""
    explicit = _explicit_status(sample)
    if explicit:
        return explicit
    if not isinstance(sample.get("ok"), bool):
        return "UNKNOWN"
    if sample["ok"]:
        return "SUCCESS"
    return "TIMEOUT" if sample.get("timeout") is True or sample.get("timed_out") is True else "PACKET_LOSS"


def point_values(sample: Mapping[str, Any]) -> dict[str, Any]:
    status = classify_status(sample)
    raw_loss = _numeric(
        sample.get("loss_percent")
        if sample.get("loss_percent") is not None
        else sample.get("loss_rate_percent")
        if sample.get("loss_rate_percent") is not None
        else sample.get("packet_loss_percent")
    )
    loss = (
        0.0
        if raw_loss is None and status == "SUCCESS"
        else 100.0
        if raw_loss is None and status in {"TIMEOUT", "PACKET_LOSS"}
        else None
        if raw_loss is None
        else max(0.0, min(100.0, raw_loss))
    )
    rtt = None if status in {"TIMEOUT", "UNKNOWN"} else _numeric(sample.get("rtt_ms"))
    return {
        "normalized_status": _explicit_status(sample),
        "error_reason": str(
            sample.get("error_reason")
            or sample.get("error_code")
            or sample.get("failure_code")
            or sample.get("reason")
            or sample.get("error")
            or ""
        ),
        "status": status,
        "heartbeat_status": classify_heartbeat_status(sample),
        "loss_percent": loss,
        "rtt_display_ms": rtt,
    }


def parse_syslog_record(payload: bytes) -> dict[str, object]:
    data = payload.rstrip(b"\x00\r\n")[:2048]
    raw = data.decode("utf-8", errors="replace")
    priority = 13
    if data.startswith(b"<"):
        separator = data.find(b">", 1, 5)
        if separator > 1 and data[1:separator].isdigit():
            priority = min(int(data[1:separator]), 191)
            data = data[separator + 1:]
    message = data.decode("utf-8", errors="replace")
    format_name, timestamp, app_name = "unstructured", "", ""
    rfc5424 = re.match(r"^(\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+\S+\s+\S+\s+(?:-|\[[^\]]*\])(?:\s+(.*))?$", message)
    if rfc5424:
        format_name = "rfc5424"
        timestamp, hostname, app_name, body = rfc5424.group(2), rfc5424.group(3), rfc5424.group(4), rfc5424.group(5) or ""
    else:
        rfc3164 = re.match(r"^([A-Z][a-z]{2}\s+\d{1,2}\s+\d\d:\d\d:\d\d)\s+(\S+)\s+(.*)$", message)
        if rfc3164:
            format_name = "rfc3164"
            timestamp, hostname, body = rfc3164.groups()
            if ":" in body:
                app_name, body = (part.strip() for part in body.split(":", 1))
        else:
            hostname, _, body = message.partition(" ")
    return {
        "format": format_name,
        "timestamp": timestamp[:64],
        "facility": priority // 8,
        "severity": priority % 8,
        "hostname": (hostname or "-")[:255],
        "app_name": app_name[:128],
        "message": body[:1500],
        "raw": raw,
    }


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


_PRIORITY = re.compile(rb"<(0|[1-9][0-9]{0,2})>")


_RFC_HEADERS = re.compile(rb"(?:[1-9][0-9]{0,2} |(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) )")


_RFC5424_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


_RFC3164_TIMESTAMP = re.compile(
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(?:[1-9]|[12][0-9]|3[01]) "
    r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
)


@dataclass(frozen=True, slots=True)
class _Projection:
    state: str
    format: str | None = None
    declared_timestamp: str | None = None
    declared_epoch_us: int | None = None
    declared_time_quality: str | None = None
    facility: int | None = None
    severity: int | None = None
    hostname: str | None = None
    app_name: str | None = None
    message: str | None = None
    error: str | None = None
    input_truncated: int | None = None


def _epoch_us(timestamp: datetime) -> int:
    elapsed = timestamp - _EPOCH
    return (elapsed.days * 86_400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds


def _declared_timestamp(format_name: str, token: str) -> tuple[str | None, int | None, str | None]:
    if format_name == "rfc5424":
        if token == "-":
            return None, None, None
        if not _RFC5424_TIMESTAMP.fullmatch(token):
            return token, None, "MALFORMED"
        try:
            parsed_time = datetime.fromisoformat(token).astimezone(UTC)
        except (ValueError, OverflowError):
            return token, None, "MALFORMED"
        if token.endswith("-00:00"):
            return token, None, "UNKNOWN_OFFSET"
        # This is a producer-supplied candidate, never a trusted order key.
        return token, _epoch_us(parsed_time), "EXPLICIT_UNTRUSTED"
    if _RFC3164_TIMESTAMP.fullmatch(token):
        month, day, _ = token.split()
        max_day = 29 if month == "Feb" else 30 if month in {"Apr", "Jun", "Sep", "Nov"} else 31
        if int(day) <= max_day:
            return token, None, "NO_YEAR_OR_ZONE"
    return token, None, "MALFORMED"


def _decode_payload_projection(data: bytes, *, truncated: bool = False) -> _Projection:
    """Pure payload parser: transport, peer and receive-time provenance are not inputs."""
    if truncated:
        return _Projection("GAP")
    try:
        # The live helper replaces invalid bytes in display text. Offline replay
        # records that defect explicitly instead of presenting a repaired result.
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return _Projection("PARSE_ERROR", error="INVALID_UTF8")
    if not data.startswith(b"<"):
        return _Projection("UNRECOGNIZED")
    priority = _PRIORITY.match(data)
    if priority is None or int(priority[1]) > 191:
        return _Projection("PARSE_ERROR", error="INVALID_PRIORITY")
    # Match the legacy display parser's own input limit, not UDP receive GAPs.
    limit_hit = int(len(data.rstrip(b"\x00\r\n")) > 2048)
    try:
        parsed = parse_syslog_record(data)
    except (ValueError, OverflowError):
        return _Projection("PARSE_ERROR", error="SYSLOG_PARSE_ERROR", input_truncated=limit_hit)
    format_name = str(parsed["format"])
    if format_name not in {"rfc3164", "rfc5424"}:
        if _RFC_HEADERS.match(data, priority.end()):
            return _Projection("PARSE_ERROR", error="MALFORMED_SYSLOG_HEADER", input_truncated=limit_hit)
        return _Projection("UNRECOGNIZED", input_truncated=limit_hit)
    # Retain the actual RFC5424 token rather than the display helper's 64-character view.
    token = text[priority.end():].split(maxsplit=2)[1] if format_name == "rfc5424" else str(parsed["timestamp"])
    timestamp, declared_epoch_us, quality = _declared_timestamp(format_name, token)
    return _Projection(
        "PARSED", format_name, timestamp, declared_epoch_us, quality, int(parsed["facility"]),
        int(parsed["severity"]), str(parsed["hostname"]), str(parsed["app_name"]),
        str(parsed["message"]), input_truncated=limit_hit,
    )


@dataclass(frozen=True, slots=True)
class LegacyBundleRow:
    source_file: str
    line_number: int
    raw_line: bytes


def _ping_projection(observed: LegacyObservation) -> tuple:
    if observed.kind != "quick_ping":
        return None, None, None
    if observed.truncated is True or observed.status == "GAP":
        return "GAP", None, None
    # 原始 ok 和 RTT 保持独立。仅在已有规则能够解释证据时推导 loss，未知仍为 NULL。
    values = point_values({
        "ok": observed.ok, "rtt_ms": observed.rtt_ms, "error": observed.error,
        "timeout": observed.status == "timeout", "loss_percent": observed.loss_percent,
    })
    return values["status"], values["rtt_display_ms"], values["loss_percent"]


def _syslog_projection(observed: LegacyObservation) -> tuple:
    if observed.kind != "syslog":
        return (None,) * 12
    if observed.truncated is True or observed.status == "GAP":
        return ("GAP",) + (None,) * 11
    if observed.wire_bytes is None:
        return ("RAW_UNAVAILABLE",) + (None,) * 11
    parsed = _decode_payload_projection(observed.wire_bytes)
    return (
        parsed.state, parsed.error, parsed.format, parsed.declared_timestamp, parsed.declared_epoch_us,
        parsed.declared_time_quality, parsed.facility, parsed.severity, parsed.hostname,
        parsed.app_name, parsed.message, parsed.input_truncated,
    )


def _project(rank: int, ordinal: int, row: LegacyBundleRow, observed: LegacyObservation) -> tuple:
    wire = observed.wire_bytes
    return (
        rank, ordinal, row.source_file, row.line_number, observed.evidence_type, row.raw_line,
        sha256(row.raw_line).hexdigest(), observed.sample_raw_json, wire, None if wire is None else sha256(wire).hexdigest(),
        observed.target, observed.role, observed.peer_port, observed.transport,
        observed.received_time, observed.received_timezone, observed.source_time, observed.source_timezone,
        observed.source_time_origin, observed.sample_time, observed.sample_time_timezone, observed.native_sequence,
        observed.peer_sequence, observed.native_run_id, observed.device_id, observed.device_uuid,
        observed.device_confidence, observed.identity_status, observed.mr_id, observed.report_schema, observed.parse_status,
        observed.status, observed.sample_raw_type, observed.backend,
        observed.truncated, observed.ok, observed.rtt_ms, observed.loss_percent, observed.error,
        *_ping_projection(observed), *_syslog_projection(observed),
    )
