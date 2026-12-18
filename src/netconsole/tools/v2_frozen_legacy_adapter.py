"""Explicit TEST adapter to the pinned 8.6 Quick Ping / TCP Syslog parser."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Iterator

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_identity_contract import TargetRole
from netconsole.core.v2_legacy_observation import (
    LegacyProfile,
    LegacySegmentBinding,
    LegacySegmentOrigin,
    RecordedClock,
    VerifiedLegacyRow,
    map_legacy_observation,
)
from netconsole.tools._frozen_legacy_replay_86 import LegacyBundleRow, LegacyObservation, _project, parse_legacy_line
from netconsole.tools.v2_legacy_business_parity import (
    FROZEN_REPLAY_COLUMNS,
    FROZEN_REPLAY_COMMIT,
    LegacyBusinessCoordinates,
    LegacyBusinessReader,
)
from netconsole.tools.v2_legacy_segment_intake import PreparedReceipt, PreparedSegment

FROZEN_LEGACY_ADAPTER_VERSION = f"netconsole.legacy-replay.v1@{FROZEN_REPLAY_COMMIT}"
_PROFILES = {
    LegacyProfile.QUICK_PING: (0, "quick_ping"),
    LegacyProfile.SYSLOG_TCP: (1, "syslog"),
}


def _test_only() -> None:
    if (
        sys.platform != "linux" or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise ValueError("the pinned legacy adapter requires explicit Linux TEST mode")


def _clock(text: str | None, timezone_basis: str | None, source_basis: str | None = None) -> RecordedClock | None:
    return None if text is None else RecordedClock(text, timezone_basis, source_basis)


@dataclass(frozen=True, slots=True)
class FrozenLegacyProfileAdapter:
    """Use the original legacy rules without any startup or runtime registration."""

    profile: LegacyProfile
    version: str

    def __post_init__(self) -> None:
        if type(self.profile) is not LegacyProfile or self.profile not in _PROFILES:
            raise ValueError("frozen 8.6 adapter supports only historical Quick Ping and TCP Syslog")
        if type(self.version) is not str or self.version != FROZEN_LEGACY_ADAPTER_VERSION:
            raise ValueError("explicit frozen legacy parser version required")

    def _observe(
        self, origin: LegacySegmentOrigin, ordinal: int, line: bytes,
    ) -> tuple[LegacyObservation, VerifiedLegacyRow]:
        if type(origin) is not LegacySegmentOrigin or origin.profile is not self.profile:
            raise ValueError("frozen parser profile and verified segment disagree")
        _, legacy_kind = _PROFILES[self.profile]
        observed = parse_legacy_line(legacy_kind, origin.site_slug, line)
        role = TargetRole.UNKNOWN if observed.role is None else TargetRole(observed.role)
        verified = VerifiedLegacyRow(
            origin=origin,
            ordinal=ordinal,
            raw_line=observed.raw_line,
            role=role,
            legacy_run_id=observed.native_run_id,
            native_sequence=observed.native_sequence,
            target_hint=observed.target,
            reported_clock=_clock(observed.source_time, observed.source_timezone, observed.source_time_origin),
            received_clock=_clock(observed.received_time, observed.received_timezone),
            sample_clock=_clock(observed.sample_time, observed.sample_time_timezone),
            explicit_gap=observed.truncated is True or observed.status == "GAP",
            transport=observed.transport,
            tcp_payload=observed.wire_bytes,
        )
        return observed, verified

    def __call__(self, origin: LegacySegmentOrigin, ordinal: int, line: bytes) -> VerifiedLegacyRow:
        _test_only()
        return self._observe(origin, ordinal, line)[1]

    def business_reader(
        self,
        prepared: PreparedSegment,
        binding: LegacySegmentBinding,
        coords: LegacyBusinessCoordinates,
        *,
        expected: PreparedReceipt,
    ) -> LegacyBusinessReader:
        _test_only()
        if (
            type(prepared) is not PreparedSegment or type(binding) is not LegacySegmentBinding
            or type(coords) is not LegacyBusinessCoordinates or binding.origin.profile is not self.profile
        ):
            raise ValueError("expected complete prepared segment and authorized old archive coordinates")
        prepared.verify_for(binding, expected)
        return LegacyBusinessReader(FROZEN_REPLAY_COLUMNS, self._rows(prepared, binding, coords))

    def _rows(
        self, prepared: PreparedSegment, binding: LegacySegmentBinding, coords: LegacyBusinessCoordinates,
    ) -> Iterator[tuple]:
        _test_only()
        rank, _ = _PROFILES[self.profile]
        for item in prepared.rows():
            imported = item.observation
            ordinal = imported.envelope.key.sequence
            observed, verified = self._observe(binding.origin, ordinal, imported.historical_row)
            remapped = map_legacy_observation(verified, binding, expected_site_id=prepared.receipt.stream.site_id)
            if remapped != imported:
                raise ValueError("reparsed frozen evidence does not match prepared observation")
            fields = _project(
                rank, coords.first_archive_ordinal + ordinal - 1,
                LegacyBundleRow(binding.origin.segment_name, ordinal, imported.historical_row), observed,
            )
            # sqlite3 binds bool as INTEGER; the immutable parity reader uses
            # storage classes, not representations of the Python binding.
            yield tuple(int(value) if type(value) is bool else value for value in fields)
