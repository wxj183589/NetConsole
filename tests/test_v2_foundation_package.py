from dataclasses import replace
from hashlib import sha256
from uuid import UUID

import pytest

from netconsole.core.v2_basic_exchange import Decision, FoundationEntity, FoundationManifest, HostChange
from netconsole.core.v2_foundation_package import (
    build_foundation_package,
    preview_foundation_package,
    read_foundation_package,
)
from netconsole.core.v2_identity_contract import DeviceKey


def uid(i):
    return str(UUID(int=i))


def sample():
    item = FoundationEntity(DeviceKey(uid(1), uid(2)), uid(3), (("label", "车站"), ("state", None)))
    return item, FoundationManifest(uid(1), uid(3), 1, 3, (HostChange(item.key, uid(3), 1, 3, item),))


def read(raw, **override):
    params = dict(expected_wire_sha256=sha256(raw).hexdigest(), site_id=uid(1), issuer_id=uid(3)) | override
    return read_foundation_package(raw, **params)


def test_wire_roundtrip_and_manifest_checks():
    _, m = sample()
    raw = build_foundation_package(m)
    assert read(raw) == m
    with pytest.raises(ValueError, match="package SHA"):
        read(raw, expected_wire_sha256="0" * 64)
    with pytest.raises(ValueError, match="site, issuer"):
        read(raw, site_id=uid(2))
    with pytest.raises(ValueError, match="noncanonical"):
        read(raw + b"\n")
    with pytest.raises(ValueError, match="invalid foundation package JSON"):
        read(raw[:1] + b'"schema":1,' + raw[1:])
    with pytest.raises(ValueError, match="semantic manifest"):
        read(raw.replace("车站".encode(), "区间".encode()))


def test_package_preview_keeps_local_objects_and_does_not_publish():
    item, m = sample()
    raw = build_foundation_package(m)
    local = replace(item, key=DeviceKey(uid(1), uid(7)), owner_id=uid(8))
    current = {local.key: local}
    kw = dict(expected_wire_sha256=sha256(raw).hexdigest(), site_id=uid(1), issuer_id=uid(3),
              accepted_revision=1, latest_receipt=None, baseline={}, current=current)
    plan = preview_foundation_package(raw, **kw)
    assert plan.results[0][1].status is Decision.APPLY
    assert plan.candidate_receipt is not None
    assert current == {local.key: local}
    retry = preview_foundation_package(raw, **(kw | dict(accepted_revision=3, latest_receipt=plan.candidate_receipt)))
    assert retry.identical_replay and not retry.results


def test_explicit_tombstone_preserves_baseline_fields():
    item, m = sample()
    tombstone = HostChange(item.key, uid(3), 1, 3, tombstone=True)
    raw = build_foundation_package(replace(m, changes=(tombstone,)))
    plan = preview_foundation_package(
        raw, expected_wire_sha256=sha256(raw).hexdigest(), site_id=uid(1), issuer_id=uid(3),
        accepted_revision=1, latest_receipt=None, baseline={item.key: item}, current={item.key: item},
    )
    entity = plan.results[0][1].result
    assert entity.retired and entity.fields == item.fields
