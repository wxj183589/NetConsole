"""Owner-serialized bounded link-only window; not a whole-stream proof.

No threads, storage, qualification or MR state. Caller supplies already verified
E216 evidence and its retained current launch under the existing owner lock.
Physical sequence gaps (including filtered ordinary frames) invalidate rather
than inventing continuity or diagnosing packet loss. A new run needs a new object.
"""
from dataclasses import dataclass
import re

from netconsole.application.rail_transit.v2_native_syslog_link_evidence import NativeSyslogLinkEvidence
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID, require_id
from netconsole.services.local_network_services.syslog_facts_parser import _PARSER_LIMIT

MAX_LINK_OBSERVATIONS = 256
# Deliberately narrower than ingress: retain only small original frames, not
# large frames made parseable by stripping terminal padding. Raw is untouched.
MAX_LINK_RAW_BYTES = _PARSER_LIMIT


def _clock(value):
    return type(value) is int and 0 <= value <= SQLITE_MAX_ID


@dataclass(frozen=True, slots=True)
class NativeLinkWindowScope:
    launch_id: str
    site_id: int
    run_id: int
    session_id: int
    raw_stream_id: int
    reporter_device_id: int
    reporter_address_id: int
    reporter_role: str
    source_id: int
    generation_id: int
    local_device_id: int
    interface_name: str
    peer_mac: str

    def __post_init__(self):
        if type(self.launch_id) is not str or re.fullmatch(r"[a-f0-9]{32}", self.launch_id) is None:
            raise ValueError("exact native launch required")
        for value in (self.site_id, self.run_id, self.session_id, self.raw_stream_id,
                      self.reporter_device_id, self.reporter_address_id, self.source_id,
                      self.generation_id, self.local_device_id):
            require_id(value)
        if type(self.reporter_role) is not str or self.reporter_role not in ("PRIMARY", "BACKUP"):
            raise ValueError("exact reporter role required")
        for value, bound in ((self.interface_name, 128), (self.peer_mac, 32)):
            if type(value) is not str or not 1 <= len(value) <= bound:
                raise ValueError("exact bounded single link required")


@dataclass(frozen=True, slots=True)
class NativeLinkObservation:
    sequence: int
    observed_ns: int
    evidence: NativeSyslogLinkEvidence


@dataclass(frozen=True, slots=True)
class NativeLinkWindowSnapshot:
    scope: NativeLinkWindowScope
    state: str
    reason: str | None
    high_water_sequence: int
    observations: tuple[NativeLinkObservation, ...]
    semantics: str = "LINK_ONLY_NOT_WHOLE_STREAM_CONTINUITY"


class NativeSyslogLinkWindow:
    def __init__(self, scope, *, capacity, max_gap_ns):
        if type(scope) is not NativeLinkWindowScope:
            raise ValueError("exact native link scope required")
        if type(capacity) is not int or not 1 <= capacity <= MAX_LINK_OBSERVATIONS:
            raise ValueError("bounded link window capacity required")
        require_id(max_gap_ns)
        self._scope = scope
        self._capacity = capacity
        self._max_gap_ns = max_gap_ns
        self._rows = []
        self._high_water = 0
        self._state = "OPEN"
        self._reason = None

    def _reject(self, reason):
        self.invalidate(reason)
        raise ValueError(reason)

    def invalidate(self, reason):
        """Owner calls on loss, unknown source, timeout or source lifecycle fault."""
        if type(reason) is not str or not 1 <= len(reason) <= 128:
            raise ValueError("bounded explicit invalidation reason required")
        if self._state == "OPEN":
            self._state, self._reason = "INVALID", reason
            self._rows.clear()

    def close(self):
        """Closes this memory consumer only, not receiver/process drain proof."""
        self._state = "CLOSED"
        self._reason = "OWNER_CLOSED"
        self._rows.clear()

    def append(self, evidence, *, current_scope, observed_ns):
        if self._state != "OPEN":
            raise ValueError("link window is not open")
        if type(current_scope) is not NativeLinkWindowScope or current_scope != self._scope:
            self._reject("SCOPE_CHANGED")
        if type(evidence) is not NativeSyslogLinkEvidence:
            self._reject("UNVERIFIED_EVIDENCE")
        names = ("site_id", "run_id", "session_id", "raw_stream_id", "reporter_device_id",
                 "reporter_address_id", "reporter_role", "source_id", "generation_id",
                 "local_device_id", "interface_name", "peer_mac")
        if any(type(getattr(evidence, key)) is not type(getattr(self._scope, key))
               or getattr(evidence, key) != getattr(self._scope, key) for key in names):
            self._reject("EVIDENCE_SCOPE_CHANGED")
        try:
            require_id(evidence.sequence)
        except ValueError:
            self._reject("INVALID_LINK_EVIDENCE")
        if (type(evidence.raw_byte_length) is not int or not 1 <= evidence.raw_byte_length <= MAX_LINK_RAW_BYTES
                or type(evidence.raw_sha256) is not str or re.fullmatch(r"[a-f0-9]{64}", evidence.raw_sha256) is None
                or not _clock(evidence.received_ns)
                or type(evidence.reported_rssi) is not int or not -(1 << 31) <= evidence.reported_rssi < (1 << 31)
                or type(evidence.event_type) is not str or type(evidence.link_state) is not str
                or (evidence.event_type, evidence.link_state) not in (("MESH_LINKUP", "UP"), ("MESH_LINKDOWN", "DOWN"))
                or type(evidence.semantics) is not str or evidence.semantics != "REPORTED_SINGLE_LINK_ONLY"):
            self._reject("INVALID_LINK_EVIDENCE")
        if not _clock(observed_ns):
            self._reject("INVALID_OWNER_CLOCK")
        if self._rows:
            previous = self._rows[-1]
            if evidence.sequence != previous.evidence.sequence + 1:
                self._reject("PHYSICAL_SEQUENCE_UNPROVEN")
            if not 0 < observed_ns - previous.observed_ns <= self._max_gap_ns:
                self._reject("OBSERVATION_GAP")
        if len(self._rows) >= self._capacity:
            self._reject("CAPACITY_EXCEEDED")
        if self._high_water >= SQLITE_MAX_ID:
            self._reject("OBSERVATION_SEQUENCE_EXHAUSTED")
        self._high_water += 1
        row = NativeLinkObservation(self._high_water, observed_ns, evidence)
        self._rows.append(row)
        return row

    def snapshot(self):
        """Immutable point-in-time view; retained old snapshots are not current.

        received_ns is bounded original wall time, not ordered here. Only the
        caller's observed_ns must advance within this object's monotonic stream.
        A consumer must obtain a fresh snapshot and recheck current owner scope;
        an earlier OPEN snapshot remains historical after invalidation/close.
        """
        return NativeLinkWindowSnapshot(self._scope, self._state, self._reason,
                                        self._high_water, tuple(self._rows))
