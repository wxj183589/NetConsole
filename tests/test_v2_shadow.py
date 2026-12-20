from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest

from netconsole.core.v2_identity_contract import (
    BatchKey,
    CaptureFormat,
    DeviceKey,
    LocalDeviceBinding,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    ReplayDisposition,
    StreamKey,
    TargetRole,
)
from netconsole.repositories.v2_shadow import FactKind, Shadow


def uid(i):
    return str(UUID(int=i))


@pytest.fixture
def shadow(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "other-root"))
    obj = Shadow(tmp_path / "v2-shadow", uid(1))
    obj.create()
    return obj


def obs(n=1, generation=4):
    key = ObservationKey(StreamKey(uid(1), uid(2), uid(3), uid(generation)), n)
    return ObservationEnvelope(
        key,
        RawObject.from_bytes(uid(1), b"same"),
        CaptureFormat.HISTORICAL_JSON,
        "legacy.quickping",
        TargetRole.PRIMARY,
        "a" * 64,
    )


def files(obj):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in obj.root.iterdir()}


def test_exclusive_shadow_guard(shadow, tmp_path, monkeypatch):
    before = files(shadow)
    with pytest.raises(FileExistsError):
        shadow.create()
    with pytest.raises(ValueError, match="mismatch"):
        replace(shadow, site=uid(50)).record(
            replace(
                obs(),
                key=ObservationKey(StreamKey(uid(50), uid(2), uid(3), uid(4)), 1),
                raw=RawObject.from_bytes(uid(50), b"same"),
            )
        )
    assert files(shadow) == before
    for active in (shadow.root, shadow.root.parent, shadow.root / "nested"):
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        with pytest.raises(ValueError, match="overlap"):
            shadow.record(obs())
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "server")
    with pytest.raises(ValueError, match="TEST"):
        shadow.record(obs())
    assert files(shadow) == before


def test_static_identity_and_installation(shadow):
    b = LocalDeviceBinding(uid(2), 1, DeviceKey(uid(1), uid(3)), uid(4), "static")
    assert shadow.register_binding(b) is ReplayDisposition.NEW
    assert shadow.register_binding(b) is ReplayDisposition.IDENTICAL_REPLAY
    with pytest.raises(ValueError, match="different content"):
        shadow.register_binding(replace(b, device=DeviceKey(uid(1), uid(9))))
    assert (
        shadow.register_binding(
            replace(b, authority_id=uid(12), device=DeviceKey(uid(1), uid(9)))
        )
        is ReplayDisposition.NEW
    )
    shadow.register_node(uid(5), "line", None)
    shadow.register_node(uid(6), "station", uid(5))
    assert shadow.install(uid(3), uid(6), uid(7)) is ReplayDisposition.NEW
    with pytest.raises(ValueError, match="unregistered"):
        shadow.install(uid(8), uid(6), uid(7))
    with pytest.raises(ValueError, match="parent"):
        shadow.register_node(uid(9), "station", uid(6))


def test_catalog_receipts_and_scope(shadow):
    e = obs()
    before = files(shadow)
    assert shadow.record(e) is ReplayDisposition.NEW
    assert shadow.record(e) is ReplayDisposition.IDENTICAL_REPLAY
    assert shadow.record(obs(2)) is ReplayDisposition.NEW
    assert shadow.locate(e.key)[:5] == (
        e.raw.sha256,
        4,
        "historical_json",
        "legacy.quickping",
        "PRIMARY",
    )
    assert set(k for k, v in files(shadow).items() if before[k] != v) == {
        "v2-history.sqlite"
    }
    with pytest.raises(ValueError, match="different content"):
        shadow.record(replace(e, role=TargetRole.BACKUP))
    batch = BatchKey(e.key.stream, 1, 2)
    assert shadow.receipt(batch, "persisted") is None
    assert shadow.receipt(batch, "received", "b" * 64) is ReplayDisposition.NEW
    assert shadow.receipt(batch, "persisted") is None
    assert shadow.receipt(batch, "received") == ("b" * 64,)
    assert (
        shadow.receipt(batch, "received", "b" * 64)
        is ReplayDisposition.IDENTICAL_REPLAY
    )
    with pytest.raises(ValueError, match="different content"):
        shadow.receipt(batch, "received", "c" * 64)


_HISTORY_FACTS = (FactKind.SYSLOG_EVENT, FactKind.QUICK_PING_SAMPLE, FactKind.HEARTBEAT_PROBE)


@pytest.mark.parametrize("kind", _HISTORY_FACTS)
def test_history_facts_are_source_scoped_and_do_not_rebuild_current(shadow, kind):
    event = obs()
    shadow.record(event)
    with pytest.raises(ValueError, match="scoped to their observation source"):
        shadow.fact(event.key, kind, uid(5), "parser.v1", {"value": 0})
    source = event.key.stream.source_id
    assert shadow.fact(event.key, kind, source, "parser.v1", {"value": 0}) is ReplayDisposition.NEW
    assert shadow.find_fact(event.key, kind, source, "parser.v1") is not None
    assert shadow.rebuild_current() == 0
    assert shadow.current(event.key, kind, source, "parser.v1") is None


@pytest.mark.parametrize("kind", [k for k in FactKind if k not in _HISTORY_FACTS])
def test_current_is_rebuilt_only_from_versioned_evidence(shadow, kind):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        shadow.fact(obs().key, kind, uid(5), "parser.v1", {"value": 0})
    for e, value in ((obs(2), None), (obs(1), 0), (obs(1, 20), 55)):
        shadow.record(e)
        shadow.fact(e.key, kind, uid(5), "parser.v1", {"value": value})
    shadow.fact(obs(1).key, kind, uid(5), "parser.v2", {"value": 10})
    before = files(shadow)
    assert shadow.current(obs().key, kind, uid(5), "parser.v1") is None
    assert shadow.rebuild_current() == 3
    assert shadow.rebuild_current() == 3
    assert shadow.current(obs().key, kind, uid(5), "parser.v1") == (2, '{"value":null}')
    assert shadow.current(obs().key, kind, uid(5), "parser.v2") == (1, '{"value":10}')
    assert shadow.current(obs(1, 20).key, kind, uid(5), "parser.v1") == (
        1,
        '{"value":55}',
    )
    assert set(k for k, v in files(shadow).items() if before[k] != v) == {
        "v2-dynamic.sqlite"
    }


def test_links_and_hot_sidecar_guard(shadow, tmp_path):
    import os

    aliased = shadow.root / "v2-history.sqlite"
    os.link(aliased, tmp_path / "alias")
    with pytest.raises(ValueError, match="non-private"):
        shadow.record(obs())
    (tmp_path / "alias").unlink()
    victim = tmp_path / "victim"
    victim.write_bytes(b"untouched")
    sidecar = Path(str(aliased) + "-journal")
    sidecar.symlink_to(victim)
    with pytest.raises(ValueError, match="Reparse"):
        shadow.record(obs())
    assert victim.read_bytes() == b"untouched"


def test_receipt_rejects_competing_ranges_in_same_stream_only(shadow):
    key = obs().key.stream
    shadow.receipt(BatchKey(key, 3, 5), "received", "a" * 64)
    for first, last in ((1, 3), (4, 6), (1, 10), (4, 4)):
        with pytest.raises(ValueError, match="overlapping"):
            shadow.receipt(BatchKey(key, first, last), "persisted", "b" * 64)
        assert shadow.receipt(BatchKey(key, first, last), "persisted") is None
    for batch in (
        BatchKey(key, 3, 5),
        BatchKey(key, 6, 8),
        BatchKey(obs(1, 20).key.stream, 4, 5),
    ):
        assert shadow.receipt(batch, "persisted", "b" * 64) is ReplayDisposition.NEW


def test_bounded_chunk_equivalent_to_replay_and_rolls_back_on_conflict(shadow):
    initial = [obs(n) for n in range(1, 8)]
    assert shadow.record_many(iter(initial)) == (7, 0)
    assert shadow.record_many(iter(initial)) == (0, 7)
    different = replace(obs(3), raw=RawObject.from_bytes(uid(1), b"changed"))
    with pytest.raises(ValueError, match="different content"):
        shadow.record_many(iter([obs(10), different]))
    assert shadow.locate(obs(10).key) is None
    assert shadow.locate(obs(3).key)[0] == initial[2].raw.sha256
    with pytest.raises(ValueError, match="exceeds"):
        shadow.record_many(obs(n) for n in range(11, 268))
    assert shadow.locate(obs(11).key) is None


def test_chunk_wrong_site_has_no_partial_new_observations(shadow):
    other_key = ObservationKey(StreamKey(uid(13), uid(2), uid(3), uid(4)), 2)
    other = replace(obs(), key=other_key, raw=RawObject.from_bytes(uid(13), b"same"))
    with pytest.raises(ValueError, match="wrong site"):
        shadow.record_many([obs(14), other])
    assert shadow.locate(obs(14).key) is None


def test_parser_failure_namespace_version_and_batch_isolation(shadow):
    original = obs(2)
    key = original.key
    artifact_sha, different_sha = "b" * 64, "c" * 64
    old = dict(parser="h3c.port", version="v1")

    with pytest.raises(ValueError, match="Catalog"):
        shadow.record_parser_failure(original, **old, reason="PARSE_FAILED", evidence_sha256=artifact_sha)

    shadow.record(original)
    with pytest.raises(ValueError, match="classification"):
        shadow.record_parser_failure(original, **old, reason="arbitrary sensitive error", evidence_sha256=artifact_sha)
    assert shadow.record_parser_failure(
        original, **old, reason="PARSE_FAILED", evidence_sha256=artifact_sha
    ) is ReplayDisposition.NEW
    assert shadow.record_parser_failure(
        original, **old, reason="PARSE_FAILED", evidence_sha256=artifact_sha
    ) is ReplayDisposition.IDENTICAL_REPLAY
    with pytest.raises(ValueError, match="different evidence"):
        shadow.record_parser_failure(original, **old, reason="READ_FAILED", evidence_sha256=different_sha)
    shadow.record_parser_failure(original, **old, reason="PROJECT_FAILED", evidence_sha256=artifact_sha)
    shadow.record_parser_failure(
        original, parser="h3c.port", version="v2", reason="READ_FAILED", evidence_sha256=different_sha
    )
    assert shadow.parser_failure_receipts(key, **old) == {"PARSE_FAILED": artifact_sha, "PROJECT_FAILED": artifact_sha}
    assert shadow.parser_failure_receipts(key, parser="h3c.port", version="v2") == {"READ_FAILED": different_sha}
    other_site = replace(key, stream=replace(key.stream, site_id=uid(89)))
    with pytest.raises(ValueError, match="site"):
        shadow.parser_failure_receipts(other_site, **old)
    assert shadow.batch_receipts(BatchKey(key.stream, 2, 2)) == {}
    assert shadow.receipt(BatchKey(key.stream, 1, 3), "persisted", artifact_sha) is ReplayDisposition.NEW
    assert shadow.batch_receipts(BatchKey(key.stream, 1, 3)) == {"persisted": artifact_sha}
    with pytest.raises(ValueError, match="overlapping"):
        shadow.receipt(BatchKey(key.stream, 2, 4), "persisted", artifact_sha)


@pytest.mark.parametrize("kind", (FactKind.SYSLOG_EVENT, FactKind.QUICK_PING_SAMPLE))
def test_history_only_source_scoped_immutable_sample(shadow, kind):
    import sqlite3

    key = obs().key
    args = (key, kind, key.stream.source_id, "parser.v1")
    with pytest.raises(sqlite3.IntegrityError):
        shadow.fact(*args, {"value": 0})
    shadow.record(obs())
    with pytest.raises(ValueError, match="observation source"):
        shadow.fact(key, kind, uid(5), "parser.v1", {"value": 0})
    assert shadow.fact(*args, {"value": 0}) is ReplayDisposition.NEW
    assert shadow.fact(*args, {"value": 0}) is ReplayDisposition.IDENTICAL_REPLAY
    with pytest.raises(ValueError, match="different content"):
        shadow.fact(*args, {"value": 1})
    assert shadow.find_fact(*args) == {"value": 0}
    assert shadow.rebuild_current() == 0 and shadow.current(*args) is None


def test_closed_shadow_admission_rejects_wal_header_before_sqlite(shadow, monkeypatch):
    from netconsole.repositories import v2_shadow

    # Header read/write format 2 is WAL, even when no sidecar is present.
    path = shadow.root / shadow.registered_files()[0]
    with path.open("r+b") as fixture:
        fixture.seek(18)
        assert fixture.read(2) == b"\x01\x01"
        fixture.seek(18)
        fixture.write(b"\x02\x02")
    before = files(shadow)

    def unexpected_open(*args, **kwargs):
        pytest.fail("SQLite opened a detached WAL-mode candidate")

    monkeypatch.setattr(v2_shadow.sqlite3, "connect", unexpected_open)
    with pytest.raises(ValueError, match="DELETE journal header"):
        shadow.validated_files()
    assert files(shadow) == before
