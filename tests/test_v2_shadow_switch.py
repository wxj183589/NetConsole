import json
import os
import subprocess
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from uuid import UUID

import pytest

from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    DeviceKey,
    LocalDeviceBinding,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    StreamKey,
    TargetRole,
    immutable_metadata_digest,
)
from netconsole.repositories.v2_shadow import Domain, FactKind, LegacyCatalogReceipt, Shadow
from netconsole.repositories.v2_shadow_foundation import FoundationExchange
from netconsole.storage.v2_shadow_switch import (
    FOUNDATION_LEGACY_PROFILE,
    FOUNDATION_STATIC_PROFILE,
    LEGACY_HISTORY_PROFILE,
    GenerationPin,
    Pointer,
    ShadowSwitch,
    _encoded,
)

pytestmark = pytest.mark.skipif(
    os.name != "posix", reason="POSIX shadow switch protocol"
)


def uid(num):
    return str(UUID(int=num))


def dig(data):
    return sha256(data).hexdigest()


@pytest.fixture
def switch(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "elsewhere"))
    root = tmp_path / "v2-b09-switch"
    root.mkdir(mode=0o700)
    fixture = Shadow(tmp_path / "v2-shadow", uid(1))
    fixture.create()
    copyfile(fixture.root / "v2-static.sqlite", root / "legacy.sqlite")
    return ShadowSwitch(root, uid(1), dig((root / "legacy.sqlite").read_bytes()))


def _candidate(
    switch, gen, fail=False, *, profile=None, foundation=False, legacy_state=None, configure=None
):
    generation = uid(gen)
    directory = switch.root / generation
    directory.mkdir(mode=0o700)
    db = Shadow(
        directory / "v2-shadow",
        switch.site,
        foundation=foundation,
        legacy_history=legacy_state is not None,
    )
    db.create()
    db.register_binding(
        LocalDeviceBinding(
            uid(4), 1, DeviceKey(switch.site, uid(gen)), uid(8), "static"
        )
    )
    if foundation:
        FoundationExchange(db).patch_local(
            DeviceKey(switch.site, uid(gen)),
            local_authority=uid(8),
            expected=None,
            fields=(("fixture.name", "local-test"),),
        )
    if legacy_state is not None:
        receipt, records = _catalog_sample(switch, gen)
        db.prepare_legacy_ingress(receipt)
        db.stage_legacy_records(receipt, records)
        if legacy_state == "complete":
            db.complete_legacy_ingress(receipt, records)
    if configure is not None:
        configure(db)
    schema = 2 if profile is not None else 1
    profile_fields = (
        {"schema": schema, "profile": profile} if profile is not None else {}
    )
    content = tuple(
        dig((db.root / f"v2-{name}.sqlite").read_bytes())
        for name in ("static", "dynamic", "tasks", "history")
    )
    for name in db.registered_files():
        (db.root / name).chmod(0o400)
    row_digest = dig(b"business row example")
    report = _encoded(
        {
            "version": schema,
            **profile_fields,
            "site": switch.site,
            "generation": generation,
            "legacy_sha256": switch.legacy_sha256,
            "content_sha256": content,
            "comparisons": {
                "static.binding": [1, row_digest, "b" * 64 if fail else row_digest]
            },
        }
    )
    (directory / "parity.json").write_bytes(report)
    return GenerationPin(
        switch.site,
        generation,
        schema,
        switch.legacy_sha256,
        dig(report),
        content,
        profile,
    )


def _catalog_sample(switch, gen):
    stream = StreamKey(switch.site, uid(gen + 100), uid(3), uid(4))
    payload = b'{"synthetic":true}\n'
    decoded_sha = dig(payload)
    raw = RawObject.from_bytes(switch.site, payload)
    receipt = LegacyCatalogReceipt(
        stream, decoded_sha, len(payload), 1, dig(b"prepared fixture")
    )
    metadata = {
        "legacy_ordinal": 1,
        "legacy_segment_decoded_sha256": decoded_sha,
        "legacy_segment_record_count": 1,
    }
    envelope = ObservationEnvelope(
        ObservationKey(stream, 1),
        raw,
        CaptureFormat.HISTORICAL_JSON,
        "legacy.quickping",
        TargetRole.PRIMARY,
        immutable_metadata_digest(metadata),
    )
    return receipt, ((envelope, 0, metadata),)


def test_failed_stage_never_publishes(switch):
    baseline = switch.select()
    assert baseline.path == switch.root / "legacy.sqlite"
    bad = _candidate(switch, 6, fail=True)
    with pytest.raises(ValueError, match="comparison"):
        switch.publish(Pointer(), bad)
    good = _candidate(switch, 7)
    with pytest.raises(ValueError, match="trusted site"):
        switch.publish(Pointer(), replace(good, site=uid(64)))
    with pytest.raises(ValueError, match="comparison"):
        switch.publish(Pointer(), replace(good, parity_sha256="c" * 64))
    with pytest.raises(ValueError, match="trusted site/source"):
        switch.publish(Pointer(), replace(good, legacy_sha256="c" * 64))
    unsealed = switch.root / good.generation / "v2-shadow" / "v2-tasks.sqlite"
    unsealed.chmod(0o600)
    with pytest.raises(ValueError, match="sealed"):
        switch.publish(Pointer(), good)
    assert switch.status() == Pointer()
    assert switch.select() == baseline
    assert not tuple(switch.root.glob("*.json"))


_HARD_EXIT_SCRIPT = """
import os,sys
from pathlib import Path
from netconsole.storage.v2_shadow_switch import GenerationPin, ShadowSwitch
switch=ShadowSwitch(Path(sys.argv[1]),sys.argv[2],sys.argv[3])
pin=GenerationPin(sys.argv[2],sys.argv[4],1,sys.argv[3],sys.argv[5],tuple(sys.argv[7:]))
replace=os.replace
def hard_exit(src,dst,*args,**kwargs):
    if dst=='reader.json' and sys.argv[6]=='before':
        os._exit(77)
    replace(src,dst,*args,**kwargs)
    if dst=='reader.json' and sys.argv[6]=='after':
        os._exit(77)
os.replace=hard_exit
switch.publish(switch.status(),pin)
"""


@pytest.mark.parametrize("phase", ["before", "after"])
def test_hard_exit_reader_still_selects_verified_old_or_new(switch, phase):
    old = _candidate(switch, 6)
    one = switch.publish(Pointer(), old)
    new = _candidate(switch, 7)
    env = {**os.environ, "PYTHONPATH": str(Path.cwd() / "src")}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _HARD_EXIT_SCRIPT,
            str(switch.root),
            switch.site,
            switch.legacy_sha256,
            new.generation,
            new.parity_sha256,
            phase,
            *new.content_sha256,
        ],
        env=env,
        timeout=20,
        check=False,
    )
    assert result.returncode == 77
    if phase == "before":
        assert switch.status() == one
        assert switch.select(old).generation == old.generation
        assert (
            switch.publish(one, new).revision == 2
        )  # reuse interrupted staged manifest
    assert switch.select(new, old).generation == new.generation


@pytest.mark.parametrize("variant", ["matching", "orphan", "different_payload"])
def test_publish_checks_current_facts_against_same_generation_history(switch, variant):
    def configure(shadow):
        _, records = _catalog_sample(switch, 60)
        envelope, _, _ = records[0]
        key = envelope.key
        shadow.record(envelope)
        shadow.fact(key, FactKind.STATE, uid(80), "state.v1", {"state": "enabled"})
        assert shadow.rebuild_current() == 1
        # A newer History fact need not yet appear in Dynamic.
        second_key = replace(key, sequence=2)
        shadow.record(replace(envelope, key=second_key))
        shadow.fact(second_key, FactKind.STATE, uid(80), "state.v1", {"state": "new"})
        if variant != "matching":
            with shadow._db(Domain.DYNAMIC, write=True) as db:
                if variant == "orphan":
                    db.execute("UPDATE current_fact SET seq=3")
                else:
                    db.execute("UPDATE current_fact SET payload=?", ('{"state":"other"}',))

    pin = _candidate(switch, 60, configure=configure)
    if variant == "matching":
        assert switch.publish(Pointer(), pin).current.generation == pin.generation
        assert switch.select(pin).generation == pin.generation
    else:
        with pytest.raises(ValueError, match="current fact lacks matching History evidence"):
            switch.publish(Pointer(), pin)
        assert switch.status() == Pointer()
        assert switch.select().generation is None


def test_previous_fallback_rollback_and_no_overwrite(switch):
    legacy = switch.root / "legacy.sqlite"
    pin = _candidate(switch, 6)
    one = switch.publish(Pointer(), pin)
    assert switch.publish(Pointer(), pin) == one  # identical immediate replay
    new = _candidate(switch, 7)
    with pytest.raises(ValueError, match="stale"):
        switch.publish(Pointer(), new)
    two = switch.publish(one, new)
    with pytest.raises(ValueError, match="active external pin"):
        switch.select(pin)
    with pytest.raises(ValueError, match="manifest conflict"):
        switch.publish(two, replace(new, parity_sha256="d" * 64))
    # Append bytes after publication simulates an unexpected candidate change.
    damaged = switch.root / new.generation / "v2-shadow" / "v2-static.sqlite"
    damaged.chmod(0o600)
    with damaged.open("ab") as handle:
        handle.write(b"x" * 4096)
    damaged.chmod(0o400)
    selection = switch.select(new, pin)
    assert selection.fallback and selection.generation == pin.generation
    with pytest.raises(ValueError, match="stale"):
        switch.rollback(one, pin)
    restored = switch.rollback(two, pin)
    assert restored.revision == 3 and switch.select(pin).generation == pin.generation
    assert dig(legacy.read_bytes()) == switch.legacy_sha256
    assert damaged.is_file()


def test_legacy_fallback_requires_original_closed_bytes(switch):
    new = _candidate(switch, 7)
    switch.publish(Pointer(), new)
    broken = switch.root / new.generation / "parity.json"
    broken.write_bytes(b"bad")
    selected = switch.select(new)
    assert selected.fallback and selected.generation is None
    Path(str(selected.path) + "-wal").touch()
    with pytest.raises(ValueError, match="without sidecars"):
        switch.select(new)


def test_rollback_to_legacy_preserves_cas_and_evidence(switch):
    pin = _candidate(switch, 6)
    one = switch.publish(Pointer(), pin)
    reverted = switch.rollback_legacy(one)
    assert reverted.revision == 2 and switch.status() == reverted
    assert switch.select().path == switch.root / "legacy.sqlite"
    assert (switch.root / f"{pin.generation}.json").is_file()
    with pytest.raises(ValueError, match="stale"):
        switch.publish(Pointer(), pin)
    assert switch.publish(reverted, pin).revision == 3


def test_opt_in_static_profile_preserves_old_wire_and_requires_explicit_pin(switch):
    old = _candidate(switch, 10)
    old_pointer = switch.publish(Pointer(), old)
    assert old.manifest() == _encoded(
        {
            "manifest_version": 1,
            "site": old.site,
            "generation": old.generation,
            "schema": 1,
            "legacy_sha256": old.legacy_sha256,
            "parity_sha256": old.parity_sha256,
            "content_sha256": old.content_sha256,
        }
    )
    new = _candidate(switch, 11, profile=FOUNDATION_STATIC_PROFILE, foundation=True)
    with pytest.raises(ValueError, match="schema profile"):
        replace(new, profile=None)
    with pytest.raises(ValueError, match="schema profile"):
        replace(new, profile="other-v2")
    with pytest.raises(ValueError, match="schema profile"):
        replace(new, schema=1)
    published = switch.publish(old_pointer, new)
    assert published.previous == old_pointer.current
    wire = json.loads((switch.root / "reader.json").read_text())
    assert set(wire) == {"site", "version", "revision", "current", "previous", "digest"}
    assert wire["version"] == 1 and json.loads(new.manifest())["manifest_version"] == 2
    assert wire["previous"] == {
        "generation": old.generation,
        "sha256": dig(old.manifest()),
    }
    with pytest.raises(ValueError, match="external pin mismatch"):
        switch.select(replace(new, schema=1, profile=None), old)
    current = switch.select(new, old)
    assert current.profile == FOUNDATION_STATIC_PROFILE
    foundation = FoundationExchange(Shadow(current.path, switch.site, foundation=True))
    assert foundation.current(DeviceKey(switch.site, uid(11))).fields == (
        ("fixture.name", "local-test"),
    )
    # A v1 package cannot silently replace the v2 profile. Explicit fallback is unchanged.
    younger_v1 = _candidate(switch, 12)
    with pytest.raises(ValueError, match="downgrade"):
        switch.publish(published, younger_v1)
    (switch.root / new.generation / "parity.json").write_bytes(b"unexpected corruption")
    fallback = switch.select(new, old)
    assert (
        fallback.fallback
        and fallback.generation == old.generation
        and fallback.profile is None
    )
    switch.rollback(published, old)
    assert switch.select(old).generation == old.generation


def test_reject_approved_byte_digest_for_wrong_schema_or_report(switch):
    claimed_v2_over_v1 = _candidate(switch, 10, profile=FOUNDATION_STATIC_PROFILE)
    actual_v2_claimed_as_v1 = _candidate(switch, 11, foundation=True)
    for wrong in (claimed_v2_over_v1, actual_v2_claimed_as_v1):
        with pytest.raises(ValueError, match="shadow domain/site/schema mismatch"):
            switch.publish(Pointer(), wrong)
    valid_v2 = _candidate(
        switch, 12, profile=FOUNDATION_STATIC_PROFILE, foundation=True
    )
    report_path = switch.root / valid_v2.generation / "parity.json"
    report = json.loads(report_path.read_text())
    del report["profile"]
    bad_report = _encoded(report)
    report_path.write_bytes(bad_report)
    with pytest.raises(ValueError, match="comparison report"):
        switch.publish(Pointer(), replace(valid_v2, parity_sha256=dig(bad_report)))
    assert switch.status() == Pointer()
    assert not tuple(switch.root.glob("*.json"))


@pytest.mark.parametrize(
    "profile,foundation",
    [(LEGACY_HISTORY_PROFILE, False), (FOUNDATION_LEGACY_PROFILE, True)],
)
def test_legacy_receipt_must_be_complete_even_with_exact_pins(
    switch, profile, foundation
):
    old = _candidate(switch, 5)
    first = switch.publish(Pointer(), old)
    pending = _candidate(
        switch, 6, profile=profile, foundation=foundation, legacy_state="incomplete"
    )
    with pytest.raises(ValueError, match="incomplete legacy History catalog receipt"):
        switch.publish(first, pending)
    assert not (switch.root / f"{pending.generation}.json").exists()
    assert switch.status() == first and switch.select(old).generation == old.generation
    accepted = _candidate(
        switch, 7, profile=profile, foundation=foundation, legacy_state="complete"
    )
    second = switch.publish(first, accepted)
    picked = switch.select(accepted, old)
    assert picked.profile == profile and picked.generation == accepted.generation
    shadow = Shadow(
        picked.path, switch.site, foundation=foundation, legacy_history=True
    )
    _, records = _catalog_sample(switch, 7)
    observation, _, metadata = records[0]
    assert shadow.locate_legacy(observation.key) == (0, metadata)
    assert shadow.locate(observation.key)[0] == observation.raw.sha256
    if foundation:
        assert (
            FoundationExchange(shadow).current(DeviceKey(switch.site, uid(7)))
            is not None
        )
    with pytest.raises(ValueError, match="active external pin"):
        switch.select(replace(accepted, schema=1, profile=None), old)
    switch.rollback(second, old)
    assert switch.select(old).profile is None


def test_wrong_legacy_storage_profiles_and_sideways_downgrade_refused(switch):
    for candidate in (
        _candidate(switch, 6, profile=LEGACY_HISTORY_PROFILE, foundation=True),
        _candidate(
            switch, 7, profile=FOUNDATION_LEGACY_PROFILE, legacy_state="complete"
        ),
        _candidate(
            switch,
            8,
            profile=FOUNDATION_STATIC_PROFILE,
            foundation=True,
            legacy_state="complete",
        ),
    ):
        with pytest.raises(ValueError, match="shadow domain/site/schema mismatch"):
            switch.publish(Pointer(), candidate)
    old = _candidate(switch, 9, profile=FOUNDATION_STATIC_PROFILE, foundation=True)
    first = switch.publish(Pointer(), old)
    sideways = _candidate(
        switch, 10, profile=LEGACY_HISTORY_PROFILE, legacy_state="complete"
    )
    with pytest.raises(ValueError, match="downgrade"):
        switch.publish(first, sideways)
    combined = _candidate(
        switch,
        11,
        profile=FOUNDATION_LEGACY_PROFILE,
        foundation=True,
        legacy_state="complete",
    )
    assert switch.publish(first, combined).previous == first.current
