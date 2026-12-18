from dataclasses import replace
from hashlib import sha256
from uuid import UUID

import pytest

from netconsole.core.v2_identity_contract import (
    MAX_SAFE_INTEGER,
    BatchKey,
    CaptureFormat,
    DeviceKey,
    LegacySiteAlias,
    LocalDeviceBinding,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    ReplayDisposition,
    StreamKey,
    TargetRole,
    classify_replay,
    immutable_metadata_digest,
)


def uid(n):
    return str(UUID(int=n))


def sample():
    key = ObservationKey(StreamKey(uid(1), uid(2), uid(3), uid(4)), 1)
    return ObservationEnvelope(
        key, RawObject.from_bytes(uid(1), b"same payload"), CaptureFormat.HISTORICAL_JSON,
        "test.ping-v1", TargetRole.PRIMARY, sha256(b"original metadata").hexdigest()
    )


@pytest.mark.parametrize("bad", ["", "example", uid(0), "00000000-0000-0000-0000-00000000000A", True])
def test_noncanonical_authorities_denied(bad):
    with pytest.raises(ValueError):
        DeviceKey(bad, uid(3))


@pytest.mark.parametrize("bad", [False, 0, -1, MAX_SAFE_INTEGER + 1, 1.0])
def test_sequence_wire_range(bad):
    with pytest.raises(ValueError):
        ObservationKey(sample().key.stream, bad)


def test_replay_exact_and_conflicts_in_payload_metadata_role_and_format():
    a = sample()
    assert classify_replay(None, a) is ReplayDisposition.NEW
    assert classify_replay(a, replace(a)) is ReplayDisposition.IDENTICAL_REPLAY
    for change in (
        replace(a, raw=RawObject.from_bytes(uid(1), b"changed")),
        replace(a, metadata_sha256="0" * 64),
        replace(a, role=TargetRole.BACKUP),
        replace(a, capture_format=CaptureFormat.CAPTURED_FRAME),
        replace(a, source_profile="test.ping-v2"),
    ):
        assert classify_replay(a, change) is ReplayDisposition.CONFLICT


def test_same_bytes_on_different_sequence_or_generation_is_not_replay():
    a = sample()
    for k in (
        replace(a.key, sequence=2),
        replace(a.key, stream=replace(a.key.stream, source_id=uid(8))),
        replace(a.key, stream=replace(a.key.stream, generation_id=uid(9))),
    ):
        b = replace(a, key=k)
        assert b.raw == a.raw and b.key != a.key
        assert classify_replay(None, b) is ReplayDisposition.NEW
        with pytest.raises(ValueError):
            classify_replay(a, b)


def test_same_hash_across_sites_cannot_be_replayed_or_linked():
    a = sample()
    b = RawObject.from_bytes(uid(2), b"same payload")
    assert b.sha256 == a.raw.sha256 and b != a.raw
    with pytest.raises(ValueError, match="site"):
        replace(a, raw=b)


def test_device_replacement_and_independent_local_id_collision():
    a = LocalDeviceBinding(uid(7), 42, DeviceKey(uid(1), uid(10)), uid(13), "static")
    other_host = LocalDeviceBinding(uid(8), 42, DeviceKey(uid(1), uid(11)), uid(13), "static")
    other_site = LocalDeviceBinding(uid(7), 42, DeviceKey(uid(2), uid(10)), uid(13), "static")
    replacement = LocalDeviceBinding(uid(7), 43, DeviceKey(uid(1), uid(12)), uid(13), "static")
    assert len({x.scope_key for x in (a, other_host, other_site, replacement)}) == 4
    assert a.device != other_site.device and a.device != replacement.device
    assert replace(a, incarnation_id=uid(16)).scope_key != a.scope_key
    assert replace(a, domain='dynamic').scope_key != a.scope_key


def test_batch_inclusive_sequence_bounds():
    stream = sample().key.stream
    assert BatchKey(stream, 10, 10).first_sequence == 10
    with pytest.raises(ValueError, match="range"):
        BatchKey(stream, 10, 9)


def test_legacy_issuer_namespaces_old_deterministic_fallback():
    original = 'site-' + uid(14)
    a = LegacySiteAlias(uid(6), original)
    b = LegacySiteAlias(uid(7), original)
    assert a.original == original and a.legacy_uuid_body == b.legacy_uuid_body
    assert a != b


def test_metadata_canonical_and_time_missing_distinct_from_null():
    a = immutable_metadata_digest({'primary': True, 'device_time': None, 'label': '杭州'})
    b = immutable_metadata_digest({'label': '杭州', 'device_time': None, 'primary': True})
    c = immutable_metadata_digest({'label': '杭州', 'primary': True})
    assert a == b and a != c
    with pytest.raises(ValueError):
        immutable_metadata_digest({'timestamp': 1.0})
