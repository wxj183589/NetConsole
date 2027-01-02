"""Exact integer target and offset-aware committed History metadata window."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

from netconsole.core.v2_integer_identity import require_id

_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})", re.ASCII)
_NANOSECOND_STAMP = re.compile(
    r"(?P<dt>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.(?P<fraction>[0-9]{1,9}))?"
    r"(?P<zone>Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def _parse_history_utc(value: str) -> datetime:
    if type(value) is not str or _STAMP.fullmatch(value) is None or value.endswith("-00:00"):
        raise ValueError("explicit millisecond-resolution offset-aware history time required")
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("invalid history timestamp") from None


def _format_history_utc(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _history_epoch(moment: datetime) -> int:
    delta = moment - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000


def history_utc_millis(value: str) -> str:
    """Normalize absolute time without inferring a timezone or rounding."""
    return _format_history_utc(_parse_history_utc(value))


def history_epoch_millis(value: str) -> int:
    """Exact UTC integer key; no float timestamp rounding or assumed zone."""
    return _history_epoch(_parse_history_utc(value))


def history_epoch_nanos(value: str) -> int | None:
    """Read an optional offset-aware bound without losing nanosecond precision."""
    if not value:
        return None
    stamp = _NANOSECOND_STAMP.fullmatch(value)
    if stamp is None or stamp["zone"] == "-00:00":
        raise ValueError("explicit UTC offset required")
    seconds = datetime.fromisoformat(stamp["dt"] + stamp["zone"]) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (seconds.days * 86400 + seconds.seconds) * 10**9 + int((stamp["fraction"] or "").ljust(9, "0"))


def _history_timestamp_parts(value: str) -> tuple[int, str]:
    """Derive both exact History representations from one validated moment."""
    moment = _parse_history_utc(value)
    return _history_epoch(moment), _format_history_utc(moment)


def require_history_index_window(received_from: str, received_before: str) -> None:
    start, end = map(_parse_history_utc, (received_from, received_before))
    if (_format_history_utc(start) != received_from or _format_history_utc(end) != received_before
            or not timedelta(0) < end - start <= timedelta(days=31)):
        raise ValueError("canonical bounded half-open UTC History range required")


@dataclass(frozen=True, slots=True)
class HistoryIndexSelection:
    kind: str
    device_id: int
    address_id: int
    role: str
    received_from: str
    received_before: str
    collection_id: int | None = None

    def __post_init__(self):
        require_id(self.device_id)
        require_id(self.address_id)
        if self.collection_id is not None:
            require_id(self.collection_id)
        if (type(self.kind) is not str or self.kind not in {"QUICK_PING", "HEARTBEAT"}
                or type(self.role) is not str or self.role not in {"PRIMARY", "BACKUP"}):
            raise ValueError("exact supported History kind and management address role required")
        require_history_index_window(self.received_from, self.received_before)

    def contains(self, requested: "HistoryIndexSelection") -> bool:
        return (
            (self.kind, self.device_id, self.address_id, self.role)
            == (requested.kind, requested.device_id, requested.address_id, requested.role)
            and (self.collection_id is None or self.collection_id == requested.collection_id)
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
