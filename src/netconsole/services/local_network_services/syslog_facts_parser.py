"""Pure versioned Syslog payload interpretation without storage or ownership."""

import re
from datetime import datetime
from hashlib import sha256

from netconsole.services.local_network_services.protocols import _h3c_year_header, parse_syslog_record

PARSER = "ground.syslog.event.v1"
_PARSER_LIMIT = 2048  # Product parser's source byte limit; decline silent truncation.
_PRI = re.compile(rb"^<([0-9]{1,3})>")
_AWARE_DEVICE_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
    r"(?P<offset>Z|[+-][0-9]{2}:[0-9]{2})"
)
_RFC5424_OFFSET = re.compile(r"Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]")


def _parse_device_time(text: str | None, *, strict_offset: bool) -> str | None:
    match = _AWARE_DEVICE_TIME.fullmatch(text) if text is not None else None
    if match is None or match["offset"] == "-00:00":
        return None
    if strict_offset and _RFC5424_OFFSET.fullmatch(match["offset"]) is None:
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    return value.isoformat() if value.utcoffset() is not None else None


def reported_device_time_with_offset(text: str | None) -> str | None:
    return _parse_device_time(text, strict_offset=True)


class VerifiedSyslogBase(tuple):
    """Projection plus original payloads, supplied only after receipt verification."""

    def __new__(cls, rows, payloads):
        instance = super().__new__(cls, rows)
        instance.payloads = tuple(payloads)
        return instance


def matches_verified_syslog_fact(stored: tuple, projected: tuple, *, verified_payload=None) -> bool:
    """Accept exact rows or explicitly Raw-proven historical parser projections."""
    if stored == projected:
        return True
    if verified_payload is not None and len(stored) == len(projected) and len(projected) in (21, 22):
        literal = verified_payload.rstrip(b"\x00\r\n").decode("utf-8", errors="strict")
        header = _h3c_year_header(_PRI.sub(b"", literal.encode(), count=1).decode())
        # Prove the *entire* old row, including length, digest, parser/mapping
        # and absent timezone. Never accept a suffix-only timestamp heuristic.
        if (header is not None
                and projected[9:11] == (len(verified_payload), sha256(verified_payload).hexdigest())
                and projected[-9:-3] == _verified_parser_projection(verified_payload)
                and (len(projected) != 22 or projected[12] == PARSER)):
            return stored == (*projected[:-9], *_verified_parser_projection(verified_payload, pre_year=True), *projected[-3:])
    # The three identity fields follow device_time_with_offset in both Fact row layouts.
    return (
        stored[:-4] == projected[:-4] and stored[-3:] == projected[-3:]
        and projected[-8] == "rfc5424" and projected[-4] is None and stored[-4] is not None
        and reported_device_time_with_offset(projected[-5]) is None
        and _parse_device_time(projected[-5], strict_offset=False) == stored[-4]
    )


def historical_syslog_fact(stored, projected, *, verified_payload=None):
    """Keep H3C stored parsing/filter semantics; retain prior RFC5424 correction."""
    if (stored != projected and verified_payload is not None
            and matches_verified_syslog_fact(stored, projected, verified_payload=verified_payload)
            and projected[-8] != "rfc5424"):
        return stored
    return projected


def _verified_parser_projection(payload, *, pre_year=False):
    try:
        fields = _payload_fields(payload, _pre_h3c_year=True) if pre_year else _payload_fields(payload)
    except ValueError:
        return ("UNINTERPRETED", None, None, None, None, None)
    stamp = fields["reported_time_text"]
    return ("PARSED", fields["format"], fields["priority"], fields["message"], stamp,
            reported_device_time_with_offset(stamp))


def _payload_fields(payload: bytes, *, _pre_h3c_year=False) -> dict:
    # The product's existing pure parser removes these terminal bytes and
    # contains defensive limits/defaults. Keep Raw untouched; decline an
    # interpretation that would silently exceed its length cap.
    trimmed = payload.rstrip(b"\x00\r\n")
    if not trimmed or len(trimmed) > _PARSER_LIMIT:
        raise ValueError("empty or oversized Syslog parser input")
    literal = trimmed.decode("utf-8", errors="strict")
    match = _PRI.match(trimmed)
    priority = int(match.group(1)) if match is not None else None
    if (trimmed.startswith(b"<") and priority is None) or (priority is not None and priority > 191):
        raise ValueError("invalid reported Syslog priority")
    parsed = parse_syslog_record(payload, _pre_h3c_year=True) if _pre_h3c_year else parse_syslog_record(payload)
    if parsed["raw"] != literal or parsed["format"] not in ("rfc5424", "rfc3164", "unstructured"):
        raise ValueError("unsupported or rewritten Syslog parser input")
    structured = parsed["format"] != "unstructured"
    if structured:
        # Exactly at the cap the product parser's output cannot distinguish
        # a complete field from a clipped one, so reject rather than guess.
        if any(len(parsed[k]) >= cap for k, cap in (("timestamp", 64), ("hostname", 255),
                                                    ("app_name", 128), ("message", 1500))):
            raise ValueError("ambiguous product parser field truncation")
        message = parsed["message"]
    else:
        # The product's unstructured fallback treats the first token as a
        # hostname. There is no such evidence in an unstructured message.
        message = literal[match.end():] if match is not None else literal
        if len(message) > 1500:
            raise ValueError("unstructured Syslog text exceeds supported interpretation")
    return {
        "format": parsed["format"],
        "message": message,
        "priority": priority,
        "facility": parsed["facility"] if priority is not None else None,
        "severity": parsed["severity"] if priority is not None else None,
        "reported_hostname": parsed["hostname"] if structured and parsed["hostname"] not in ("", "-") else None,
        "reported_app_name": parsed["app_name"] if structured and parsed["app_name"] not in ("", "-") else None,
        "reported_time_text": parsed["timestamp"] if structured and parsed["timestamp"] not in ("", "-") else None,
        # No host-year, device timezone, normalization or inferred device ID.
        "source_time": None,
        "source_timezone": None,
        "excluded_terminal_bytes": len(payload) - len(trimmed),
    }
