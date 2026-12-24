"""One-time, read-only V1 probe verification after V2 Static reconciliation."""

from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from ipaddress import IPv4Address
import json
from math import isfinite
from typing import Protocol

from netconsole.core.v2_history_index_scope import history_utc_millis
from netconsole.core.v2_integer_identity import decode_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot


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


def _unique_fields(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("duplicate JSON key in historical segment")
        values[key] = value
    return values


def _reject_constant(_value):
    raise ValueError("non-finite JSON constant in historical segment")


def _fields(row, selection):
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
    return key, target, clock, sequence, identifier, old_id, role


def verify_segment(raw: bytes, selection: SegmentSelection, static: ReconciledStatic,
                   target_snapshot: bytes) -> VerifiedSegment:
    """Check complete pinned bytes, then match exact UUID + role + address.

    Supply the separately approved segment pins and D's reconciled Static
    object. This returns historical JSON rows in memory for offline replay.
    It opens no databases and grants no permission to write native History.
    """
    if (type(selection) is not SegmentSelection or selection.profile not in ("QUICK_PING", "HEARTBEAT")
            or type(selection.source_site) is not str or not selection.source_site
            or type(selection.legacy_run) is not str or not selection.legacy_run
            or type(selection.byte_length) is not int or not 1 <= selection.byte_length <= 8 * 1024 * 1024
            or type(selection.row_count) is not int or not 1 <= selection.row_count <= 10_000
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

    keys, rows, offset = set(), [], 0
    for ordinal, payload in enumerate(raw.split(b"\n")[:-1], 1):
        line = raw[offset:offset + len(payload) + 1]
        try:
            if len(line) > 128 * 1024:
                raise ValueError("historical probe line exceeds the byte limit")
            value = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_reject_constant)
            key, target, clock, sequence, identifier, old_id, role = _fields(value, selection)
            if key in keys:
                raise ValueError("duplicate or ambiguous probe coordinate")
            keys.add(key)
        except (ValueError, RecursionError):
            raise ValueError(f"invalid historical probe at ordinal {ordinal}") from None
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
            "DEVICE_UUID_UNRESOLVED" if device is None else
            "DEVICE_ID_CONFLICT" if old_id is not None and old_id != device else
            "HISTORICAL_ADDRESS_ROLE_MISSING" if role is None else
            "HISTORICAL_ADDRESS_NOT_EXACT" if len(exact) != 1 else None
        )
        rows.append(HistoricalProbe(ordinal, offset, line, sequence, clock, utc, target, role,
                                    device if mismatch is None else None, exact[0] if mismatch is None else None, mismatch))
        offset += len(line)
    return VerifiedSegment(selection, static.target_site, digest, static.source_sha256, tuple(rows))
