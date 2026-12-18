from dataclasses import replace
from hashlib import sha256
from uuid import UUID

import pytest

from netconsole.core.v2_basic_exchange import (
    Decision,
    FoundationEntity,
    FoundationManifest,
    HostChange,
)
from netconsole.core.v2_foundation_package import build_foundation_package
from netconsole.core.v2_identity_contract import DeviceKey
from netconsole.repositories import v2_shadow_foundation
from netconsole.repositories.v2_shadow import Shadow
from netconsole.repositories.v2_shadow_foundation import FoundationExchange


def uid(n):
    return str(UUID(int=n))


def key(n):
    return DeviceKey(uid(1), uid(n))


@pytest.fixture
def receiver(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "not-shadow"))
    shadow = Shadow(tmp_path / "v2-shadow", uid(1), foundation=True)
    shadow.create()
    return FoundationExchange(shadow)


def package(issuer, old, next, *items, site=uid(1)):
    changes = tuple(
        HostChange(
            k,
            issuer,
            old,
            next,
            FoundationEntity(k, issuer, tuple(sorted(data.items())))
            if isinstance(data, dict)
            else None,
            data is True,
        )
        for k, data in items
    )
    return build_foundation_package(
        FoundationManifest(site, issuer, old, next, changes)
    )


def apply(receiver, issuer, raw):
    return receiver.apply(
        raw, expected_issuer=issuer, expected_wire_sha256=sha256(raw).hexdigest()
    )


def digests(receiver):
    return {
        p.name: sha256(p.read_bytes()).hexdigest()
        for p in receiver.shadow.root.iterdir()
    }


def test_authorities_and_local_current_remain_distinct(receiver):
    host, other, local = uid(2), uid(3), uid(4)
    a, b, c = key(10), key(11), key(12)
    start = package(host, 0, 1, (a, {"port": "old", "name": "a"}))
    before = digests(receiver)
    assert apply(receiver, host, start).candidate_receipt.revision == 1
    assert [k for k, v in digests(receiver).items() if before[k] != v] == [
        "v2-static.sqlite"
    ]
    apply(receiver, other, package(other, 0, 1, (b, {"name": "b"})))
    receiver.patch_local(
        c, local_authority=local, expected=None, fields=(("name", "discovery"),)
    )
    receiver.patch_local(
        a,
        local_authority=local,
        expected=receiver.current(a),
        fields=(("note", "local"),),
    )
    apply(receiver, host, package(host, 1, 2, (a, {"port": None}), (b, None)))
    assert dict(receiver.current(a).fields) == {
        "name": "a",
        "note": "local",
        "port": None,
    }
    assert dict(receiver.baseline(a, host).fields) == {"name": "a", "port": None}
    assert receiver.baseline(a, other) is None
    assert receiver.current(b).owner_id == other
    assert receiver.current(c).owner_id == local
    pins = digests(receiver)
    assert apply(
        receiver, host, start
    ).identical_replay  # even if later revisions were accepted
    assert digests(receiver) == pins
    with pytest.raises(ValueError, match="same foundation revision"):
        apply(receiver, host, package(host, 0, 1, (a, {"different": True})))


def test_tombstone_keeps_history_and_cannot_retire_edited_or_foreign_entity(receiver):
    host, local = uid(2), uid(4)
    a, b, c = key(10), key(11), key(12)
    apply(receiver, host, package(host, 0, 1, (a, {"name": "a"}), (b, {"name": "b"})))
    receiver.patch_local(
        b,
        local_authority=local,
        expected=receiver.current(b),
        fields=(("name", "local b"),),
    )
    receiver.patch_local(
        c, local_authority=local, expected=None, fields=(("name", "local c"),)
    )
    before = digests(receiver)
    conflict = apply(
        receiver, host, package(host, 1, 2, (a, True), (b, True), (c, True))
    )
    assert conflict.candidate_receipt is None
    assert [r.status for _, r in conflict.results] == [
        Decision.APPLY,
        Decision.CONFLICT,
        Decision.CONFLICT,
    ]
    assert digests(receiver) == before
    assert receiver.receipt(host, 2) is None and not receiver.current(a).retired
    apply(receiver, host, package(host, 1, 2, (a, True)))
    assert receiver.current(a).retired and receiver.baseline(a, host).retired
    assert receiver.history_event(a, host, 2) == (
        "tombstone",
        '{"name":"a"}',
        '{"name":"a"}',
        1,
    )
    assert receiver.history_event(a, host, 1)[0] == "upsert"
    assert (
        apply(receiver, host, package(host, 2, 3, (a, {"name": "a"}))).candidate_receipt
        is None
    )
    with pytest.raises(ValueError, match="retired"):
        receiver.patch_local(
            a,
            local_authority=local,
            expected=receiver.current(a),
            fields=(("name", "local"),),
        )


def test_incomplete_wrong_site_wrong_producer_and_stale_local_cas(receiver):
    authority, other = uid(2), uid(3)
    a = key(10)
    wire = package(authority, 0, 1, (a, {"a": 1}))
    pins = digests(receiver)
    for bad, issuer in [
        (wire[:-2], authority),
        (wire, other),
        (package(authority, 0, 1, site=uid(99)), authority),
    ]:
        with pytest.raises(ValueError):
            apply(receiver, issuer, bad)
    with pytest.raises(ValueError, match="stale or incomplete"):
        apply(receiver, authority, package(authority, 1, 2, (a, {"a": 1})))
    assert digests(receiver) == pins
    apply(receiver, authority, wire)
    old = receiver.current(a)
    receiver.patch_local(a, local_authority=other, expected=old, fields=(("a", True),))
    with pytest.raises(ValueError, match="stale local"):
        receiver.patch_local(a, local_authority=other, expected=old, fields=(("a", 2),))
    assert dict(receiver.current(a).fields)["a"] is True


def test_mid_write_exception_rolls_back_entire_package(receiver, monkeypatch):
    authority = uid(2)
    before = digests(receiver)
    serializer = v2_shadow_foundation._fields

    def broken(entity):
        if entity.key == key(11):
            raise RuntimeError("injected after first device was written")
        return serializer(entity)

    raw = package(
        authority, 0, 1, (key(10), {"name": "first"}), (key(11), {"name": "second"})
    )
    with monkeypatch.context() as patch:
        patch.setattr(v2_shadow_foundation, "_fields", broken)
        with pytest.raises(RuntimeError, match="injected"):
            apply(receiver, authority, raw)
    assert digests(receiver) == before and receiver.receipt(authority, 1) is None
    assert apply(receiver, authority, raw).candidate_receipt.revision == 1


def test_existing_nonopted_shadow_is_never_migrated(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "not-shadow"))
    legacy = Shadow(tmp_path / "v2-shadow", uid(1))
    legacy.create()
    with pytest.raises(ValueError, match="opt-in"):
        FoundationExchange(legacy)
    disguised = FoundationExchange(replace(legacy, foundation=True))
    before = digests(disguised)
    with pytest.raises(ValueError, match="schema mismatch"):
        apply(disguised, uid(2), package(uid(2), 0, 1, (key(10), {})))
    assert digests(disguised) == before
