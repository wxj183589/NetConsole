"""Pure versioned Syslog payload interpretation without storage or ownership."""

import re

from netconsole.services.local_network_services.protocols import parse_syslog_record

PARSER = "ground.syslog.event.v1"
_PARSER_LIMIT = 2048  # Product parser's source byte limit; decline silent truncation.
_PRI = re.compile(rb"^<([0-9]{1,3})>")


def _payload_fields(payload: bytes) -> dict:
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
    parsed = parse_syslog_record(payload)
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
