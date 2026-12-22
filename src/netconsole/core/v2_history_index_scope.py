"""Exact integer target and offset-aware committed History metadata window."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

from netconsole.core.v2_integer_identity import require_id

_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})", re.ASCII)


def history_utc_millis(value: str) -> str:
    """Normalize absolute time without inferring a timezone or rounding."""
    if type(value) is not str or _STAMP.fullmatch(value) is None or value.endswith("-00:00"):
        raise ValueError("explicit millisecond-resolution offset-aware history time required")
    try:
        moment = datetime.fromisoformat(value).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("invalid history timestamp") from None
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def history_epoch_millis(value: str) -> int:
    """Exact UTC integer key; no float timestamp rounding or assumed zone."""
    utc = datetime.fromisoformat(history_utc_millis(value))
    delta = utc - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000


@dataclass(frozen=True, slots=True)
class HistoryIndexSelection:
    kind: str
    device_id: int
    address_id: int
    role: str
    received_from: str
    received_before: str

    def __post_init__(self):
        require_id(self.device_id)
        require_id(self.address_id)
        if (type(self.kind) is not str or self.kind not in {"QUICK_PING", "HEARTBEAT"}
                or type(self.role) is not str or self.role not in {"PRIMARY", "BACKUP"}):
            raise ValueError("exact supported History kind and management address role required")
        start, end = history_utc_millis(self.received_from), history_utc_millis(self.received_before)
        if (start != self.received_from or end != self.received_before
                or not timedelta(0) < datetime.fromisoformat(end) - datetime.fromisoformat(start) <= timedelta(days=31)):
            raise ValueError("canonical bounded half-open UTC History range required")

    def contains(self, requested: "HistoryIndexSelection") -> bool:
        return (
            (self.kind, self.device_id, self.address_id, self.role)
            == (requested.kind, requested.device_id, requested.address_id, requested.role)
            and self.received_from <= requested.received_from < requested.received_before <= self.received_before
        )


@dataclass(frozen=True, slots=True)
class HistoryIndexCursor:
    received_utc: str
    collection_id: int
    sequence: int

    def validate(self, selection: HistoryIndexSelection) -> None:
        require_id(self.collection_id)
        if (
            type(self.sequence) is not int
            or (selection.kind == "QUICK_PING" and not 0 <= self.sequence <= 2)
            or (selection.kind == "HEARTBEAT" and not 1 <= self.sequence <= (1 << 63) - 1)
            or history_utc_millis(self.received_utc) != self.received_utc
            or not selection.received_from <= self.received_utc < selection.received_before
        ):
            raise ValueError("History cursor outside exact selected range")
