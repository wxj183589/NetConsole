"""One-time, read-only V1 probe verification after V2 Static reconciliation."""

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from ipaddress import IPv4Address
from math import isfinite
from typing import Literal, Protocol

from netconsole.core.v2_history_index_scope import history_utc_millis
from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot


_MAX_SEGMENT_BYTES = 16 * 1024 * 1024
_MAX_SEGMENT_ROWS = 20_000
_MAX_LINE_BYTES = 128 * 1024


_LEGACY_HEARTBEAT_PROFILE = "HEARTBEAT_LEGACY_UNVERSIONED"
# Exact unversioned FleetPing payload from 3d09057f8^, without optional extensions.
_LEGACY_HEARTBEAT_TEXT = frozenset({
    "sample_id", "ts", "site_id", "automation_run_id", "target_ip", "train_id", "train_no", "mr_id",
    "mr_name", "mr_position_code", "mr_role", "device_uuid", "backend", "error", "shard_id",
    "current_ap_identity", "current_ap_name", "current_ap_mac", "station", "section", "mileage",
    "ac_received_at", "position_quality", "ap_transition_context", "target_activation_started_at",
})
_LEGACY_HEARTBEAT_KEYS = _LEGACY_HEARTBEAT_TEXT | {
    "device_id", "seq", "ok", "rtt_ms", "timeout_ms", "packet_size", "rssi", "ac_snapshot_id", "warmup_ignored",
}


class ReconciledStatic(Protocol):
    @property
    def source_site(self) -> str: ...

    @property
    def target_site(self) -> int: ...

    @property
    def source_sha256(self) -> str: ...

    @property
    def target_static_sha256(self) -> str: ...

    def device_id_for_uuid(self, *, source_site: str, device_uuid: str) -> int: ...


@dataclass(frozen=True, slots=True)
class SegmentSelection:
    profile: str
    source_site: str
    legacy_run: str = field(repr=False)
    sha256: str
    byte_length: int
    row_count: int


@dataclass(frozen=True, slots=True)
class HistoricalProbe:
    ordinal: int
    offset: int
    original_line: bytes = field(repr=False)
    sequence: int | None
    recorded_at: str
    utc: str | None
    target_ip: str = field(repr=False)
    declared_role: str | None
    device_id: int | None
    address_id: int | None
    mismatch: str | None
    ok: bool | None
    rtt_ms: int | float | None
    warmup_ignored: bool | None

    @property
    def outcome(self) -> Literal["SUCCESS", "FAILURE", "UNKNOWN", "IGNORED_WARMUP"]:
        if self.warmup_ignored is True:
            return "IGNORED_WARMUP"
        if self.ok is None:
            return "UNKNOWN"
        return "SUCCESS" if self.ok else "FAILURE"


@dataclass(frozen=True, slots=True)
class VerifiedSegment:
    selection: SegmentSelection
    target_site: int
    static_sha256: str
    inventory_sha256: str
    rows: tuple[HistoricalProbe, ...] = field(repr=False)

    def report(self) -> dict[str, object]:
        """Summarize without persisting per-device IDs, addresses, or UUIDs."""
        times = [row.utc for row in self.rows if row.utc is not None]
        return {
            "source_site": self.selection.source_site,
            "target_site": self.target_site,
            "profile": self.selection.profile,
            "source_sha256": self.selection.sha256,
            "source_inventory_sha256": self.inventory_sha256,
            "target_static_sha256": self.static_sha256,
            "row_count": len(self.rows),
            "address_bound": sum(row.mismatch is None for row in self.rows),
            "unbound_reasons": dict(sorted(Counter(row.mismatch for row in self.rows if row.mismatch).items())),
            "first_utc": min(times, default=None),
            "last_utc": max(times, default=None),
            "unresolved_clocks": len(self.rows) - len(times),
            "native_history_written": False,
        }


@dataclass(frozen=True, slots=True)
class ReplaySelection:
    source: SegmentSelection
    target_site: int
    device_id: int
    address_id: int
    role: str
    received_from: str
    received_before: str

    def __post_init__(self):
        for value in (self.target_site, self.device_id, self.address_id):
            require_id(value)
        if type(self.source) is not SegmentSelection or self.role not in ("PRIMARY", "BACKUP"):
            raise ValueError("exact historical segment and management role required")
        start = history_utc_millis(self.received_from)
        end = history_utc_millis(self.received_before)
        if start != self.received_from or end != self.received_before or start >= end:
            raise ValueError("canonical UTC millisecond bounds in increasing order required")


@dataclass(frozen=True, slots=True)
class ReplayCursor:
    selection: ReplaySelection
    static_sha256: str
    inventory_sha256: str
    ordinal: int


@dataclass(frozen=True, slots=True)
class ReplayPage:
    items: tuple[HistoricalProbe, ...] = field(repr=False)
    next_cursor: ReplayCursor | None


def read_replay_page(segment: VerifiedSegment, selection: ReplaySelection, *,
                     after: ReplayCursor | None = None, limit: int = 100) -> ReplayPage:
    """Read verified rows in UTC order, using raw line ordinal to break ties.

    A row without exact address binding or a known clock cannot enter replay.
    No probes are created for gaps and no loss is inferred. Each row retains
    its 1-based original line ordinal, byte offset, line bytes, and raw result.
    """
    if (type(segment) is not VerifiedSegment or type(selection) is not ReplaySelection
            or selection.source != segment.selection or selection.target_site != segment.target_site):
        raise ValueError("replay selection differs from the verified segment or target site")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("replay page limit must be between 1 and 100")
    if after is not None and (type(after) is not ReplayCursor or after.selection != selection
            or after.static_sha256 != segment.static_sha256 or after.inventory_sha256 != segment.inventory_sha256
            or type(after.ordinal) is not int):
        raise ValueError("replay cursor differs from the verified selection")
    rows = sorted(
        (row for row in segment.rows if row.mismatch is None and row.device_id == selection.device_id
         and row.address_id == selection.address_id and row.declared_role == selection.role
         and row.utc is not None and selection.received_from <= row.utc < selection.received_before),
        key=lambda row: (row.utc or "", row.ordinal),
    )
    start = 0
    if after is not None:
        for index, row in enumerate(rows):
            if row.ordinal == after.ordinal:
                start = index + 1
                break
        else:
            raise ValueError("replay cursor does not identify a row in the verified selection")
    items = tuple(rows[start:start + limit])
    next_cursor = (ReplayCursor(selection, segment.static_sha256, segment.inventory_sha256, items[-1].ordinal)
                   if start + limit < len(rows) else None)
    return ReplayPage(items, next_cursor)


@dataclass(frozen=True, slots=True)
class UnboundReplaySelection:
    """One verified segment and optional half-open ordinal and UTC ranges."""

    source: SegmentSelection
    target_site: int
    from_ordinal: int = 1
    before_ordinal: int | None = None
    received_from: str | None = None
    received_before: str | None = None
    clock: Literal["ALL", "KNOWN", "UNKNOWN"] = "ALL"

    def __post_init__(self):
        require_id(self.target_site)
        if type(self.source) is not SegmentSelection or self.clock not in ("ALL", "KNOWN", "UNKNOWN"):
            raise ValueError("exact historical segment and clock selection required")
        before = self.source.row_count + 1 if self.before_ordinal is None else self.before_ordinal
        if (type(self.from_ordinal) is not int or type(before) is not int
                or not 1 <= self.from_ordinal < before <= self.source.row_count + 1):
            raise ValueError("nonempty ordinal range inside the pinned segment required")
        if ((self.received_from is not None or self.received_before is not None)
                and (type(self.received_from) is not str or type(self.received_before) is not str
                     or self.clock == "UNKNOWN"
                     or history_utc_millis(self.received_from) != self.received_from
                     or history_utc_millis(self.received_before) != self.received_before
                     or self.received_from >= self.received_before)):
            raise ValueError("canonical UTC millisecond bounds require a known clock")


@dataclass(frozen=True, slots=True)
class UnboundHistoricalLine:
    ordinal: int
    offset: int
    original_line: bytes = field(repr=False)
    sequence: int | None
    recorded_at: str
    utc: str | None
    binding_mismatch: str


@dataclass(frozen=True, slots=True)
class UnboundReplayCursor:
    selection: UnboundReplaySelection
    static_sha256: str
    inventory_sha256: str
    ordinal: int


@dataclass(frozen=True, slots=True)
class UnboundReplayPage:
    items: tuple[UnboundHistoricalLine, ...] = field(repr=False)
    next_cursor: UnboundReplayCursor | None


def read_unbound_replay_page(segment: VerifiedSegment, selection: UnboundReplaySelection, *,
                             after: UnboundReplayCursor | None = None, limit: int = 100) -> UnboundReplayPage:
    """Return original unbound lines offline, in original segment order.

    An unresolved binding and an unknown clock are separate. UTC bounds
    exclude unknown clocks. An ordinal-only query can retrieve them without
    assigning any time, address, role or task. No files or databases are opened.
    """
    if (type(segment) is not VerifiedSegment or type(selection) is not UnboundReplaySelection
            or selection.source != segment.selection or selection.target_site != segment.target_site):
        raise ValueError("unbound replay differs from the verified segment or target site")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("unbound replay page limit must be between 1 and 100")
    if after is not None and (type(after) is not UnboundReplayCursor or after.selection != selection
            or after.static_sha256 != segment.static_sha256 or after.inventory_sha256 != segment.inventory_sha256
            or type(after.ordinal) is not int):
        raise ValueError("unbound replay cursor differs from the verified selection")

    before = selection.before_ordinal or len(segment.rows) + 1
    first = selection.from_ordinal if after is None else after.ordinal
    if not selection.from_ordinal <= first < before:
        raise ValueError("unbound replay cursor does not identify a row in the verified selection")
    rows: list[UnboundHistoricalLine] = []
    found_cursor = after is None
    for index in range(first - 1, before - 1):
        row = segment.rows[index]
        mismatch = row.mismatch
        if mismatch is None:
            continue
        if ((selection.clock == "KNOWN" and row.utc is None)
                or (selection.clock == "UNKNOWN" and row.utc is not None)):
            continue
        if selection.received_from is not None and selection.received_before is not None and (
                row.utc is None or not selection.received_from <= row.utc < selection.received_before):
            continue
        if not found_cursor:
            if row.ordinal != first:
                break
            found_cursor = True
            continue
        if len(rows) == limit:
            cursor = UnboundReplayCursor(selection, segment.static_sha256, segment.inventory_sha256, rows[-1].ordinal)
            return UnboundReplayPage(tuple(rows), cursor)
        rows.append(UnboundHistoricalLine(row.ordinal, row.offset, row.original_line, row.sequence,
                                          row.recorded_at, row.utc, mismatch))
    if not found_cursor:
        raise ValueError("unbound replay cursor does not identify a row in the verified selection")
    return UnboundReplayPage(tuple(rows), None)


def _unique_fields(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("duplicate JSON key in historical segment")
        values[key] = value
    return values


def _reject_constant(_value):
    raise ValueError("non-finite JSON constant in historical segment")


def _legacy_heartbeat_coordinate_matches(tail: str, sequence: int | None, clock: str) -> bool:
    first, _, rest = tail.partition(":")
    second, _, stamp = rest.partition(":")
    has_generation = second.isascii() and second.isdecimal()
    if has_generation and first and (len(first) != 8 or any(char not in "0123456789abcdef" for char in first)):
        return False
    coordinate, source_clock = (second, stamp) if has_generation else (first, rest)
    if not 1 <= len(coordinate) <= 19 or not coordinate.isascii() or not coordinate.isdecimal():
        return False
    written_sequence = int(coordinate)
    if coordinate != str(written_sequence) or written_sequence >= 2**63:
        return False
    # Before c2389345e, zero took the same count-based fallback as a missing sequence.
    exact_sequence = sequence is not None and (has_generation or sequence != 0)
    if (written_sequence != sequence if exact_sequence else written_sequence < 1):
        return False
    try:
        recorded = datetime.fromisoformat(clock)
    except ValueError:
        return False
    local_clock = recorded.replace(tzinfo=None).isoformat(timespec="milliseconds")
    return (clock == recorded.isoformat(timespec="milliseconds")
            and source_clock in (clock, local_clock))


def _legacy_heartbeat_fields(row, selection):
    if (type(row) is not dict or row.keys() != _LEGACY_HEARTBEAT_KEYS
            or any(type(row[key]) is not str for key in _LEGACY_HEARTBEAT_TEXT)
            or row["site_id"] != selection.source_site or row["automation_run_id"] != selection.legacy_run
            or row["device_uuid"] != row["mr_id"] or row["mr_role"] != row["mr_position_code"]
            or type(row["ok"]) is not bool or type(row["warmup_ignored"]) is not bool
            or any(type(row[key]) is not int or row[key] < 0 for key in ("timeout_ms", "packet_size"))
            or any(row[key] is not None and type(row[key]) is not int for key in ("rssi", "ac_snapshot_id"))
            or row["device_id"] is not None and (type(row["device_id"]) is not int or not 0 < row["device_id"] < 2**63)
            or row["position_quality"] not in ("MATCHED", "UNKNOWN")
            or row["ap_transition_context"] not in ("", "BEFORE_AP_TRANSITION", "AFTER_AP_TRANSITION")):
        raise ValueError("unexpected unversioned Heartbeat payload or source run")
    target, clock, sequence, rtt = (row[key] for key in ("target_ip", "ts", "seq", "rtt_ms"))
    if (str(IPv4Address(target)) != target or not clock or len(clock) > 64
            or (sequence is not None and (type(sequence) is not int or not 0 <= sequence < 2**63))
            or (rtt is not None and (type(rtt) not in (int, float) or not 0 <= rtt <= 2**63 or not isfinite(rtt)))):
        raise ValueError("invalid unversioned Heartbeat clock, target, sequence or result")
    sample_id = row["sample_id"]
    prefix = f"{selection.legacy_run}:{target}:"
    if not sample_id.startswith(prefix):
        raise ValueError("unversioned Heartbeat sample differs from its approved run or target")
    if not _legacy_heartbeat_coordinate_matches(sample_id[len(prefix):], sequence, clock):
        raise ValueError("unversioned Heartbeat sample differs from its source sequence or clock")
    # Preserve only source coordinates here. Identity and results remain in the original line.
    return (sample_id,), target, clock, sequence, None, None, None, None, None, None


def _fields(row, selection):
    if selection.profile == _LEGACY_HEARTBEAT_PROFILE:
        return _legacy_heartbeat_fields(row, selection)
    if (type(row) is not dict or type(row.get("report_schema")) is not int or row["report_schema"] != 2
            or row.get("site_id") != selection.source_site):
        raise ValueError("unexpected historical probe schema or source site")
    target = row.get("target_ip")
    if type(target) is not str or str(IPv4Address(target)) != target:
        raise ValueError("historical probe has no canonical target")
    if selection.profile == "QUICK_PING":
        sample, clock = row.get("sample"), row.get("received_at")
        if (row.get("quick_ping_run_id") != selection.legacy_run or "automation_run_id" in row
                or type(sample) is not dict or sample.get("target") != target or sample.get("ts") != clock):
            raise ValueError("Quick Ping sample differs from its approved run or envelope")
        identifier, old_id, role = row.get("mr_id"), None, row.get("address_role")
        key = (identifier, target, clock, sample.get("seq"))
        warmup_ignored = None
    else:
        if (row.get("automation_run_id") != selection.legacy_run or "quick_ping_run_id" in row
                or type(row.get("_heartbeat_projection")) is not dict or type(row.get("warmup_ignored")) is not bool):
            raise ValueError("Heartbeat sample differs from its approved run or envelope")
        sample, clock = row, row.get("ts")
        identifier, old_id, role = row.get("device_uuid"), row.get("device_id"), row.get("address_role")
        sample_id = row.get("sample_id")
        if type(sample_id) is not str or not sample_id.startswith(f"{selection.legacy_run}:{target}:"):
            raise ValueError("Heartbeat sample differs from its approved run or target")
        key = (sample_id,)
        warmup_ignored = row["warmup_ignored"]
    sequence = sample.get("seq")
    ok, rtt = sample.get("ok"), sample.get("rtt_ms")
    if (type(clock) is not str or not clock or len(clock) > 64
            or (identifier is not None and (type(identifier) is not str or not identifier or len(identifier) > 128))
            or (old_id is not None and (type(old_id) is not int or not 0 < old_id < 2**63))
            or (sequence is not None and (type(sequence) is not int or not 0 <= sequence < 2**63))
            or (role is not None and role not in ("PRIMARY", "BACKUP"))
            or not {"seq", "ok", "rtt_ms"} <= sample.keys()
            or (ok is not None and type(ok) is not bool)
            or (rtt is not None and (type(rtt) not in (int, float) or not 0 <= rtt <= 2**63 or not isfinite(rtt)))):
        raise ValueError("invalid historical probe identity, clock, or result")
    return key, target, clock, sequence, identifier, old_id, role, ok, rtt, warmup_ignored


def verify_segment(raw: bytes, selection: SegmentSelection, static: ReconciledStatic,
                   target_snapshot: bytes) -> VerifiedSegment:
    """Check complete pinned bytes, then match exact UUID + role + address.

    Supply the separately approved segment pins and D's reconciled Static
    object. This returns historical JSON rows in memory for offline replay.
    A complete segment may contain up to 16 MiB and 20,000 rows.
    It opens no databases and grants no permission to write native History.
    """
    if (type(selection) is not SegmentSelection or selection.profile not in ("QUICK_PING", "HEARTBEAT", _LEGACY_HEARTBEAT_PROFILE)
            or type(selection.source_site) is not str or not selection.source_site
            or type(selection.legacy_run) is not str or not selection.legacy_run
            or type(selection.byte_length) is not int or not 1 <= selection.byte_length <= _MAX_SEGMENT_BYTES
            or type(selection.row_count) is not int or not 1 <= selection.row_count <= _MAX_SEGMENT_ROWS
            or type(raw) is not bytes or len(raw) != selection.byte_length or sha256(raw).hexdigest() != selection.sha256
            or not raw.endswith(b"\n") or raw.count(b"\n") != selection.row_count):
        raise ValueError("historical segment differs from its approved profile or complete bytes")
    digest = sha256(target_snapshot).hexdigest()
    if selection.source_site != static.source_site or digest != static.target_static_sha256:
        raise ValueError("historical source or target Static differs from the identity reconciliation")
    snapshot = preflight_static_snapshot(target_snapshot, expected_site_id=static.target_site)
    addresses = {}
    for row in snapshot.records["management_addresses"]:
        key = decode_id(row["device_id"]), row["role"], row["address"]
        addresses.setdefault(key, []).append(decode_id(row["address_id"]))

    legacy_heartbeat = selection.profile == _LEGACY_HEARTBEAT_PROFILE
    first_ordinals, rows, offset = {}, [], 0
    # The preflight fixed the exact LF count. Walk those boundaries without
    # holding a second collection of copied line payloads.
    for ordinal in range(1, selection.row_count + 1):
        end = raw.index(b"\n", offset) + 1
        try:
            if end - offset > _MAX_LINE_BYTES:
                raise ValueError("historical probe line exceeds the byte limit")
            line = raw[offset:end]
            value = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_reject_constant)
            key, target, clock, sequence, identifier, old_id, role, ok, rtt, warmup = _fields(value, selection)
        except (ValueError, RecursionError):
            raise ValueError(f"invalid historical probe at ordinal {ordinal}") from None
        first_ordinal = first_ordinals.setdefault(key, ordinal)
        if first_ordinal != ordinal:
            reason = "identical bytes" if rows[first_ordinal - 1].original_line == line else "different bytes"
            raise ValueError(f"invalid historical probe at ordinal {ordinal}: "
                             f"duplicate coordinate with ordinal {first_ordinal} ({reason})")
        try:
            utc = history_utc_millis(clock)
        except ValueError:
            utc = None
        try:
            device = static.device_id_for_uuid(source_site=selection.source_site, device_uuid=identifier) if identifier else None
        except ValueError:
            device = None
        exact = addresses.get((device, role, target), ())
        mismatch = (
            "HISTORICAL_ADDRESS_ROLE_MISSING" if legacy_heartbeat else
            "DEVICE_UUID_UNRESOLVED" if device is None else
            "DEVICE_ID_CONFLICT" if old_id is not None and old_id != device else
            "HISTORICAL_ADDRESS_ROLE_MISSING" if role is None else
            "HISTORICAL_ADDRESS_NOT_EXACT" if len(exact) != 1 else None
        )
        rows.append(HistoricalProbe(ordinal, offset, line, sequence, clock, utc, target, role,
                                    device if mismatch is None else None, exact[0] if mismatch is None else None,
                                    mismatch, ok, rtt, warmup))
        offset = end
    return VerifiedSegment(selection, static.target_site, digest, static.source_sha256, tuple(rows))
