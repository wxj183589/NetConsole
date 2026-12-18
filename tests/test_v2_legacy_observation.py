from __future__ import annotations

from dataclasses import replace
from hashlib import sha256

import pytest

from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ReplayDisposition,
    StreamKey,
    TargetRole,
    classify_replay,
    immutable_metadata_digest,
)
from netconsole.core.v2_legacy_observation import (
    LegacyAttachmentKind,
    LegacyProfile,
    LegacySegmentBinding,
    LegacySegmentOrigin,
    RecordedClock,
    VerifiedLegacyRow,
    map_legacy_observation,
    validate_legacy_segment_bindings,
)

SITE = "00000000-0000-4000-8000-000000000001"
OTHER_SITE = "00000000-0000-4000-8000-000000000002"
ISSUER = "00000000-0000-4000-8000-000000000003"
OTHER_ISSUER = "00000000-0000-4000-8000-000000000004"
STREAM = StreamKey(SITE, ISSUER, OTHER_SITE, OTHER_ISSUER)


def make_binding(profile: LegacyProfile = LegacyProfile.QUICK_PING) -> LegacySegmentBinding:
    origin = LegacySegmentOrigin(ISSUER, "line-a", "old-collection", "source/run.jsonl.gz", "a" * 64, profile, 10)
    return LegacySegmentBinding(origin, STREAM)


def test_exact_historical_bytes_and_dual_target_roles_stay_independent() -> None:
    binding = make_binding()
    archived_bytes = b'{"fixture":"same occurrence payload"}\r\n'
    primary = VerifiedLegacyRow(
        binding.origin, 3, archived_bytes, TargetRole.PRIMARY, legacy_run_id="old-run",
        native_sequence=0, target_hint="192.0.2.10", sample_clock=RecordedClock("1.234e+5", "UNKNOWN"),
    )
    backup = replace(primary, ordinal=4, role=TargetRole.BACKUP)
    first = map_legacy_observation(primary, binding, expected_site_id=SITE)
    second = map_legacy_observation(backup, binding, expected_site_id=SITE)
    assert first.envelope.raw == second.envelope.raw
    assert first.envelope.key != second.envelope.key
    assert first.envelope.role is TargetRole.PRIMARY
    assert second.envelope.role is TargetRole.BACKUP
    assert first.envelope.capture_format is CaptureFormat.HISTORICAL_JSON
    assert first.historical_row == archived_bytes
    assert first.attachment is second.attachment is None
    assert first.immutable_metadata["legacy_native_sequence"] == 0
    assert first.immutable_metadata["legacy_run"] == "old-run"
    assert first.immutable_metadata["sample_time_text"] == "1.234e+5"
    assert first.immutable_metadata["sample_time_zone_basis"] == "UNKNOWN"
    assert first.immutable_metadata["received_time_text"] is None
    assert first.envelope.metadata_sha256 == immutable_metadata_digest(dict(first.immutable_metadata))
    repeated = map_legacy_observation(primary, binding, expected_site_id=SITE)
    differing_role = map_legacy_observation(replace(primary, role=TargetRole.BACKUP), binding, expected_site_id=SITE)
    assert classify_replay(first.envelope, repeated.envelope) is ReplayDisposition.IDENTICAL_REPLAY
    assert classify_replay(first.envelope, differing_role.envelope) is ReplayDisposition.CONFLICT


def test_tcp_attachment_hash_is_separate_and_bound_without_claiming_a_network_frame() -> None:
    binding = make_binding(LegacyProfile.SYSLOG_TCP)
    row = VerifiedLegacyRow(
        binding.origin, 1, b'{"raw_bytes_base64":"/wAN"}\n', TargetRole.UNKNOWN,
        transport="tcp", tcp_payload=b"\xff\0\r",
    )
    mapped = map_legacy_observation(row, binding, expected_site_id=SITE)
    assert mapped.envelope.capture_format is CaptureFormat.HISTORICAL_JSON
    assert mapped.envelope.raw.sha256 == sha256(row.raw_line).hexdigest()
    assert mapped.attachment is not None
    assert mapped.attachment.kind is LegacyAttachmentKind.ARCHIVED_SYSLOG_TCP_APPLICATION_PAYLOAD
    assert mapped.attachment.content == b"\xff\0\r"
    assert mapped.attachment.raw.sha256 == sha256(b"\xff\0\r").hexdigest()
    assert mapped.immutable_metadata["attachment_sha256"] == mapped.attachment.raw.sha256
    assert mapped.immutable_metadata["attachment_length"] == 3
    changed = map_legacy_observation(replace(row, tcp_payload=b"x"), binding, expected_site_id=SITE)
    assert classify_replay(mapped.envelope, changed.envelope) is ReplayDisposition.CONFLICT
    with pytest.raises(ValueError, match="explicitly archived TCP"):
        replace(row, transport="udp")
    with pytest.raises(ValueError, match="missing"):
        replace(row, tcp_payload=None)
    gap = replace(row, explicit_gap=True, tcp_payload=None, transport=None)
    assert map_legacy_observation(gap, binding, expected_site_id=SITE).attachment is None


def test_heartbeat_is_only_structured_history_and_no_implicit_device_or_time() -> None:
    binding = make_binding(LegacyProfile.HEARTBEAT)
    row = VerifiedLegacyRow(binding.origin, 9, b'{"fixture":"heartbeat history"}', TargetRole.UNKNOWN)
    mapped = map_legacy_observation(row, binding, expected_site_id=SITE)
    assert mapped.envelope.capture_format is CaptureFormat.HISTORICAL_JSON
    assert mapped.attachment is None
    assert mapped.immutable_metadata["reported_time_text"] is None
    assert mapped.immutable_metadata["received_time_text"] is None
    assert mapped.immutable_metadata["sample_time_text"] is None
    assert "device_id" not in mapped.immutable_metadata
    with pytest.raises(ValueError, match="cannot supply wire evidence"):
        replace(row, transport="tcp", tcp_payload=b"not wire")


def test_wrong_expected_site_or_legacy_issuer_slug_segment_refused() -> None:
    binding = make_binding()
    row = VerifiedLegacyRow(binding.origin, 1, b'{"fixture":1}\n', TargetRole.UNKNOWN)
    with pytest.raises(ValueError, match="selected site"):
        map_legacy_observation(row, binding, expected_site_id=OTHER_SITE)
    for changes in (
        {"site_slug": "line-b"}, {"issuer_id": OTHER_ISSUER},
        {"segment_name": "source/other.jsonl.gz"}, {"decoded_sha256": "b" * 64},
    ):
        changed = replace(row, origin=replace(row.origin, **changes))
        with pytest.raises(ValueError, match="selected site"):
            map_legacy_observation(changed, binding, expected_site_id=SITE)


@pytest.mark.parametrize("segment", ["", "../foo", "p//x", "C:/x", "/abs", "b\\c", "p/end."])
def test_malformed_origin_lineage_refused(segment: str) -> None:
    with pytest.raises(ValueError, match="metadata text|provenance"):
        replace(make_binding().origin, segment_name=segment)


@pytest.mark.parametrize("ordinal", [0, -1, True, 1 << 53])
def test_malformed_ordinals_refused(ordinal: int) -> None:
    with pytest.raises(ValueError, match="wire range"):
        VerifiedLegacyRow(make_binding().origin, ordinal, b"{}\n", TargetRole.UNKNOWN)


def test_ordinal_cannot_exceed_verified_segment_count() -> None:
    with pytest.raises(ValueError, match="verified segment row count"):
        VerifiedLegacyRow(make_binding().origin, 11, b"{}\n", TargetRole.UNKNOWN)


def test_duplicate_adoption_can_replay_but_never_change_legacy_mapping_or_reuse_namespace() -> None:
    binding = make_binding()
    validate_legacy_segment_bindings([binding, binding])
    changed_pin = replace(binding, origin=replace(binding.origin, decoded_sha256="b" * 64))
    with pytest.raises(ValueError, match="conflicting adopted scope"):
        validate_legacy_segment_bindings([binding, changed_pin])
    other_issuer = replace(binding, origin=replace(binding.origin, issuer_id=OTHER_ISSUER))
    with pytest.raises(ValueError, match="observation namespace"):
        validate_legacy_segment_bindings([binding, other_issuer])
