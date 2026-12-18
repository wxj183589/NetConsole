from __future__ import annotations

import base64
import json
import os
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.core.v2_legacy_observation import (
    LegacyProfile,
    LegacySegmentBinding,
    LegacySegmentOrigin,
    RecordedClock,
    VerifiedLegacyRow,
)
from netconsole.repositories.v2_shadow import Domain, Shadow
from netconsole.repositories.v2_legacy_business_store import CandidateStoreConflict, LegacyCandidateStore
from netconsole.tools import _frozen_legacy_replay_86
from netconsole.tools.v2_frozen_legacy_adapter import (
    FROZEN_LEGACY_ADAPTER_VERSION,
    FrozenLegacyProfileAdapter,
)
from netconsole.tools.v2_frozen_legacy_business_db import (
    persist_frozen_business_candidate,
    pinned_candidate_scope,
    sqlite_business_reader,
)
from netconsole.tools.v2_legacy_business_parity import (
    FROZEN_REPLAY_COLUMNS,
    FROZEN_REPLAY_COMMIT,
    FROZEN_SCHEMA_SHA256,
    LegacyBusinessCoordinates,
    LegacyBusinessMismatch,
    LegacyBusinessReader,
    compare_legacy_business_readback,
)
from netconsole.tools.v2_legacy_segment_intake import (
    MAX_DECODED_BYTES,
    LegacySegmentIntegrityError,
    prepare_legacy_segment,
)
from netconsole.tools.v2_legacy_shadow_bridge import catalog_prepared_segment

if sys.platform == "linux":
    import fcntl

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="private Linux TEST staging")

SITE = "00000000-0000-4000-8000-000000000001"
OTHER_SITE = "00000000-0000-4000-8000-000000000002"
ISSUER = "00000000-0000-4000-8000-000000000003"
GENERATION = "00000000-0000-4000-8000-000000000004"
PART = "decoded.jsonl"
PRIMARY = b'{"role":"PRIMARY","test":1}\r\n'
BACKUP = b'{"role":"BACKUP","test":1}'
INPUT = PRIMARY + BACKUP


class SyntheticParser:
    profile = LegacyProfile.QUICK_PING

    def __init__(self) -> None:
        self.parsed: list[int] = []
        self.sample_clock: RecordedClock | None = None

    def __call__(self, origin: LegacySegmentOrigin, ordinal: int, line: bytes) -> VerifiedLegacyRow:
        self.parsed.append(ordinal)
        value = json.loads(line)
        if not isinstance(value, dict) or value.get("test") != 1 or "role" not in value:
            raise ValueError("expected synthetic verified shape")
        return VerifiedLegacyRow(
            origin, ordinal, line, TargetRole(value["role"]), sample_clock=self.sample_clock,
        )


@pytest.fixture
def isolated_intake(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    active = Path(os.environ["NETCONSOLE_DATA_ROOT"])
    run = next(p for p in active.parents if p.parent.parent.name == "_runs")
    root = run / "v2-b12-intake"
    root.mkdir(mode=0o700)
    try:
        yield root
    finally:
        for name in (PART, "aliased.jsonl"):
            (root / name).unlink(missing_ok=True)
        root.rmdir()


def _source(root: Path, body: bytes = INPUT, count: int = 2) -> LegacySegmentBinding:
    path = root / PART
    path.write_bytes(body)
    path.chmod(0o400)
    origin = LegacySegmentOrigin(
        ISSUER, "test-site", "test-collection", "historical/segment.jsonl.gz",
        sha256(body).hexdigest(), LegacyProfile.QUICK_PING, count,
    )
    return LegacySegmentBinding(origin, StreamKey(SITE, ISSUER, SITE, GENERATION))


def _prepare(root, binding, parser, **overrides):
    controls = {
        "expected_site_id": SITE,
        "expected_decoded_sha256": binding.origin.decoded_sha256,
        "expected_decoded_length": (root / PART).stat().st_size,
        **overrides,
    }
    return prepare_legacy_segment(root, PART, binding, parser, **controls)


def test_complete_before_publish_and_preserves_exact_bytes_offsets_and_idempotence(isolated_intake: Path) -> None:
    binding = _source(isolated_intake)
    profile = SyntheticParser()
    with _prepare(isolated_intake, binding, profile) as prepared:
        assert profile.parsed == [1, 2]
        rows = list(prepared.rows())
        first = prepared.receipt
        assert not first.is_replay_of(None)
        assert [r.decoded_byte_offset for r in rows] == [0, len(PRIMARY)]
        assert [r.observation.historical_row for r in rows] == [PRIMARY, BACKUP]
        assert [r.observation.envelope.role for r in rows] == [TargetRole.PRIMARY, TargetRole.BACKUP]
        assert all(r.observation.envelope.capture_format is CaptureFormat.HISTORICAL_JSON for r in rows)
        assert all(r.observation.attachment is None for r in rows)
        assert rows[0].observation.immutable_metadata["sample_time_text"] is None
        assert list(isolated_intake.iterdir()) == [isolated_intake / PART]
    with pytest.raises(ValueError, match="closed file"):
        list(prepared.rows())
    profile = SyntheticParser()
    with _prepare(isolated_intake, binding, profile) as replay:
        assert replay.receipt.is_replay_of(first)
    profile.sample_clock = RecordedClock("1.2e3", "UNKNOWN")
    with _prepare(isolated_intake, binding, profile) as changed:
        with pytest.raises(LegacySegmentIntegrityError, match="conflicting receipt"):
            changed.receipt.is_replay_of(first)
    assert (isolated_intake / PART).read_bytes() == INPUT


def test_wrong_site_or_digest_never_invokes_parser(isolated_intake: Path) -> None:
    binding = _source(isolated_intake)
    parser = SyntheticParser()
    with pytest.raises(ValueError, match="independent authority"):
        with _prepare(isolated_intake, binding, parser, expected_site_id=OTHER_SITE):
            pytest.fail("unexpected publication")
    with pytest.raises(ValueError, match="independent authority"):
        with _prepare(isolated_intake, binding, parser, expected_decoded_sha256="a" * 64):
            pytest.fail("unexpected publication")
    forged_binding = replace(binding, origin=replace(binding.origin, decoded_sha256="a" * 64))
    with pytest.raises(LegacySegmentIntegrityError, match="independent digest"):
        with _prepare(isolated_intake, forged_binding, parser):
            pytest.fail("unexpected publication")
    assert parser.parsed == []


def test_prepared_tcp_attachment_has_independent_digest_and_exact_payload(isolated_intake: Path) -> None:
    payload = b"\x00\xff\r"
    line = b'{"raw_bytes_base64":"AP8N"}\r\n'
    binding = _source(isolated_intake, line, 1)
    binding = replace(binding, origin=replace(binding.origin, profile=LegacyProfile.SYSLOG_TCP))

    class SyntheticTcpParser(SyntheticParser):
        profile = LegacyProfile.SYSLOG_TCP

        def __call__(self, origin: LegacySegmentOrigin, ordinal: int, raw: bytes) -> VerifiedLegacyRow:
            assert raw == line
            return VerifiedLegacyRow(origin, ordinal, raw, TargetRole.UNKNOWN, transport="tcp", tcp_payload=payload)

    with _prepare(isolated_intake, binding, SyntheticTcpParser()) as prepared:
        mapped = next(prepared.rows()).observation
        assert mapped.historical_row == line
        assert mapped.attachment is not None
        assert mapped.attachment.content == payload
        assert mapped.attachment.raw.sha256 == sha256(payload).hexdigest()
        assert mapped.envelope.capture_format is CaptureFormat.HISTORICAL_JSON
        shadow = _shadow(isolated_intake)
        catalog_prepared_segment(shadow, prepared, binding, expected=prepared.receipt)
        key = mapped.envelope.key
        offset, metadata = shadow.locate_legacy(key)
        assert offset == 0
        assert metadata["attachment_sha256"] == sha256(payload).hexdigest()
        assert metadata["attachment_length"] == len(payload)
        assert metadata["attachment_kind"] == "archived_syslog_tcp_application_payload"
        assert shadow.locate(key)[:2] == (sha256(line).hexdigest(), len(line))


@pytest.mark.parametrize("tail,count", [(b"{bad tail}", 2), (BACKUP, 1), (b"", 2), (b"\n", 2)])
def test_tail_defects_cannot_publish_any_partial_observation(isolated_intake: Path, tail: bytes, count: int) -> None:
    binding = _source(isolated_intake, PRIMARY + tail, count)
    parser = SyntheticParser()
    with pytest.raises(LegacySegmentIntegrityError):
        with _prepare(isolated_intake, binding, parser):
            pytest.fail("invalid tail must not expose partial rows")
    assert parser.parsed[0] == 1
    assert list(isolated_intake.iterdir()) == [isolated_intake / PART]


def test_same_descriptor_is_revalidated_after_parser_and_no_rows_escape(isolated_intake: Path) -> None:
    binding = _source(isolated_intake)
    path = isolated_intake / PART
    parser = SyntheticParser()

    class UncooperativeWriter(SyntheticParser):
        def __call__(self, origin: LegacySegmentOrigin, ordinal: int, line: bytes) -> VerifiedLegacyRow:
            if ordinal == 2:
                path.chmod(0o600)
                path.write_bytes(INPUT.replace(b'"test":1', b'"test":2'))
                path.chmod(0o400)
            return parser(origin, ordinal, line)

    with pytest.raises(LegacySegmentIntegrityError, match="changed during intake"):
        with _prepare(isolated_intake, binding, UncooperativeWriter()):
            pytest.fail("mutating pinned input must not expose prepared rows")
    assert parser.parsed == [1, 2]


def test_hot_or_nonprivate_input_and_excessive_pin_refused(isolated_intake: Path) -> None:
    binding = _source(isolated_intake)
    parser = SyntheticParser()
    source = isolated_intake / PART
    with source.open("rb") as writer:
        fcntl.flock(writer.fileno(), fcntl.LOCK_EX)
        with pytest.raises(LegacySegmentIntegrityError, match="locked by a writer"):
            with _prepare(isolated_intake, binding, parser):
                pytest.fail("a hot archive must not be prepared")
    link = isolated_intake / "aliased.jsonl"
    link.hardlink_to(source)
    with pytest.raises(LegacySegmentIntegrityError, match="private read-only"):
        with _prepare(isolated_intake, binding, parser):
            pytest.fail("hard-linked input must not be prepared")
    with pytest.raises(ValueError, match="size controls"):
        with _prepare(isolated_intake, binding, parser, expected_decoded_length=MAX_DECODED_BYTES + 1):
            pytest.fail("oversize control must not open source")
    assert parser.parsed == []


def _shadow(isolated_intake: Path) -> Shadow:
    run = isolated_intake.parent / f"shadow-{uuid4().hex}"
    run.mkdir(mode=0o700)
    shadow = Shadow(run / "v2-shadow", SITE, legacy_history=True)
    shadow.create()
    return shadow


def test_shadow_no_visibility_after_interrupted_chunk_and_exact_replay_adds_zero(
    isolated_intake: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    binding = _source(isolated_intake)
    shadow = _shadow(isolated_intake)
    key1 = ObservationKey(binding.stream, 1)
    key2 = ObservationKey(binding.stream, 2)
    writer = Shadow.stage_legacy_records
    calls = 0

    def interrupted(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("synthetic interruption before second chunk")
        return writer(*args, **kwargs)

    with _prepare(isolated_intake, binding, SyntheticParser()) as prepared:
        with monkeypatch.context() as patch:
            patch.setattr(Shadow, "stage_legacy_records", interrupted)
            with pytest.raises(OSError, match="synthetic interruption"):
                catalog_prepared_segment(shadow, prepared, binding, expected=prepared.receipt, chunk_size=1)
        # The first transaction landed, but neither locator API exposes it yet.
        with shadow._db(Domain.HISTORY) as db:
            assert db.execute("SELECT COUNT(*) FROM legacy_locator").fetchone() == (1,)
        assert shadow.locate(key1) is None
        assert shadow.locate_legacy(key1) is None
        resumed = catalog_prepared_segment(shadow, prepared, binding, expected=prepared.receipt, chunk_size=2)
        assert (resumed.verified_rows, resumed.new_observations, resumed.replayed_observations) == (2, 1, 1)
        assert not resumed.already_complete
        assert shadow.locate_legacy(key2)[0] == len(PRIMARY)
        assert shadow.locate_legacy(key2)[1]["legacy_segment"] == "historical/segment.jsonl.gz"
        assert shadow.locate(key1)[4] == "PRIMARY"
        assert shadow.locate(key2)[4] == "BACKUP"
        replay = catalog_prepared_segment(shadow, prepared, binding, expected=prepared.receipt)
        assert replay.new_observations == 0 and replay.already_complete
    conflicting_profile = SyntheticParser()
    conflicting_profile.sample_clock = RecordedClock("14:00", "UNKNOWN")
    with _prepare(isolated_intake, binding, conflicting_profile) as conflicting:
        with pytest.raises(ValueError, match="conflicting legacy ingress"):
            catalog_prepared_segment(shadow, conflicting, binding, expected=conflicting.receipt)
    assert shadow.locate_legacy(key2)[1]["sample_time_text"] is None


def test_shadow_checks_entire_spool_before_any_history_write(isolated_intake: Path) -> None:
    binding = _source(isolated_intake)
    shadow = _shadow(isolated_intake)
    with _prepare(isolated_intake, binding, SyntheticParser()) as prepared:
        prepared._spool.seek(-1, os.SEEK_END)
        prepared._spool.write(b"x")
        with pytest.raises(LegacySegmentIntegrityError, match="private prepared digest"):
            catalog_prepared_segment(shadow, prepared, binding, expected=prepared.receipt, chunk_size=1)
    with shadow._db(Domain.HISTORY) as db:
        assert db.execute("SELECT COUNT(*) FROM legacy_segment").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM observation").fetchone() == (0,)


def test_shadow_completion_requires_full_readback_and_rejects_wrong_pin(
    isolated_intake: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    binding = _source(isolated_intake)
    shadow = _shadow(isolated_intake)
    key1 = ObservationKey(binding.stream, 1)
    finalizer = Shadow.complete_legacy_ingress

    def damage_before_completion(self, receipt, records):
        with self._db(Domain.HISTORY, write=True) as db:
            db.execute("UPDATE legacy_locator SET byte_offset=1 WHERE seq=1")
        return finalizer(self, receipt, records)

    with _prepare(isolated_intake, binding, SyntheticParser()) as prepared:
        wrong_receipt = replace(prepared.receipt, decoded_length=prepared.receipt.decoded_length + 1)
        with pytest.raises(LegacySegmentIntegrityError, match="does not match expected ingress"):
            catalog_prepared_segment(shadow, prepared, binding, expected=wrong_receipt)
        with monkeypatch.context() as patch:
            patch.setattr(Shadow, "complete_legacy_ingress", damage_before_completion)
            with pytest.raises(ValueError, match="History verification disagrees"):
                catalog_prepared_segment(shadow, prepared, binding, expected=prepared.receipt, chunk_size=1)
    assert shadow.locate(key1) is None
    assert shadow.locate_legacy(key1) is None


def _business_rows(prepared, first_ordinal=91):
    rows = []
    for entry in prepared.rows():
        mapped = entry.observation
        meta = mapped.immutable_metadata
        seq = mapped.envelope.key.sequence
        wire = mapped.attachment
        named = {
            "source_rank": 1 if wire else 0, "archive_ordinal": first_ordinal + seq - 1,
            "source_file": meta["legacy_segment"], "line_number": seq,
            "evidence_type": "legacy_syslog_wire" if wire else "legacy_quick_ping_jsonl",
            "archive_line": mapped.historical_row, "archive_line_sha256": mapped.envelope.raw.sha256,
            "wire_payload": wire.content if wire else None, "wire_sha256": wire.raw.sha256 if wire else None,
            "address_role": None if mapped.envelope.role is TargetRole.UNKNOWN else mapped.envelope.role.value,
            "transport": meta["archived_transport"], "sample_time": meta["sample_time_text"],
            "sample_time_timezone": meta["sample_time_zone_basis"],
            "ok": None if wire else 1, "observed_rtt_ms": None if wire else 0.0,
            "ping_status": None if wire else "OK",
            "syslog_projection_status": "PARSE_ERROR" if wire else None,
            "syslog_projection_error": "INVALID_UTF8" if wire else None,
        }
        rows.append(tuple(named.get(field) for field in FROZEN_REPLAY_COLUMNS))
    return rows


def _business_compare(prepared, binding, left, right, columns=FROZEN_REPLAY_COLUMNS):
    return compare_legacy_business_readback(
        prepared, binding, LegacyBusinessCoordinates(91), expected=prepared.receipt,
        reference=LegacyBusinessReader(FROZEN_REPLAY_COLUMNS, left),
        candidate=LegacyBusinessReader(columns, right),
    )


def test_frozen_business_contract_compares_every_field_and_rejects_shape_drift(isolated_intake: Path) -> None:
    binding = _source(isolated_intake)
    source = SyntheticParser()
    source.sample_clock = RecordedClock("1.2e3", "UNKNOWN")
    with _prepare(isolated_intake, binding, source) as prepared:
        rows = _business_rows(prepared)
        comparison = _business_compare(prepared, binding, rows, list(rows))
        assert comparison.verified_rows == 2
        assert comparison.compared_columns_per_row == 54
        assert comparison.frozen_schema_sha256 == FROZEN_SCHEMA_SHA256
        assert FROZEN_SCHEMA_SHA256 == "dce8b43425d17ec05753f4739e2d85c117b71a71367a4fcde068a1987b36c1c2"
        assert comparison == _business_compare(prepared, binding, iter(rows), iter(list(rows)))
        for i, field in enumerate(FROZEN_REPLAY_COLUMNS):
            changed = list(rows[0])
            original = changed[i]
            if original is None:
                changed[i] = ""
            elif type(original) is int:
                changed[i] = original + 1
            elif type(original) is float:
                changed[i] = original + 0.125
            elif type(original) is bytes:
                changed[i] = original + b"x"
            else:
                changed[i] = original + "x"
            with pytest.raises(LegacyBusinessMismatch, match=field):
                _business_compare(prepared, binding, rows, [tuple(changed), rows[1]])
        with pytest.raises(LegacyBusinessMismatch, match="column order"):
            _business_compare(prepared, binding, rows, list(rows), FROZEN_REPLAY_COLUMNS[::-1])
        with pytest.raises(LegacyBusinessMismatch, match="row 2"):
            _business_compare(prepared, binding, rows, rows[:1])
        with pytest.raises(LegacyBusinessMismatch, match="trailing"):
            _business_compare(prepared, binding, rows, rows + rows[:1])
        with pytest.raises(LegacyBusinessMismatch, match="independent"):
            _business_compare(prepared, binding, rows, rows)


def test_frozen_business_types_sqlite_real_null_and_any_distinct(isolated_intake: Path) -> None:
    binding = _source(isolated_intake)
    with _prepare(isolated_intake, binding, SyntheticParser()) as prepared:
        rows = _business_rows(prepared)
        i_real = FROZEN_REPLAY_COLUMNS.index("observed_rtt_ms")
        i_any = FROZEN_REPLAY_COLUMNS.index("device_id")
        i_text = FROZEN_REPLAY_COLUMNS.index("device_uuid")
        for i, old, new in [(i_real, 0.0, 0), (i_real, 0.0, -0.0), (i_any, 0, "0"), (i_text, None, "")]:
            one = list(rows[0])
            two = list(rows[0])
            one[i], two[i] = old, new
            with pytest.raises(LegacyBusinessMismatch, match=FROZEN_REPLAY_COLUMNS[i]):
                _business_compare(prepared, binding, [tuple(one), rows[1]], [tuple(two), rows[1]])


def test_frozen_syslog_business_readback_never_confuses_application_payload_and_source_jsonl(isolated_intake: Path) -> None:
    payload, line = b"\xff\x00\r", b'{"raw_bytes_base64":"/wAN"}\r\n'
    binding = _source(isolated_intake, line, 1)
    binding = replace(binding, origin=replace(binding.origin, profile=LegacyProfile.SYSLOG_TCP))

    class SyntheticTcpParser(SyntheticParser):
        profile = LegacyProfile.SYSLOG_TCP

        def __call__(self, origin, ordinal, raw):
            return VerifiedLegacyRow(origin, ordinal, raw, TargetRole.UNKNOWN, transport="tcp", tcp_payload=payload)

    with _prepare(isolated_intake, binding, SyntheticTcpParser()) as prepared:
        rows = _business_rows(prepared)
        assert _business_compare(prepared, binding, rows, list(rows)).verified_rows == 1
        changed = list(rows[0])
        changed[FROZEN_REPLAY_COLUMNS.index("wire_payload")] = line
        with pytest.raises(LegacyBusinessMismatch, match="source evidence disagrees in wire_payload"):
            _business_compare(prepared, binding, rows, [tuple(changed)])


def test_frozen_quick_ping_syslog_contract_is_not_heartbeat_acceptance(isolated_intake: Path) -> None:
    binding = _source(isolated_intake)
    binding = replace(binding, origin=replace(binding.origin, profile=LegacyProfile.HEARTBEAT))

    class SyntheticHeartbeatParser(SyntheticParser):
        profile = LegacyProfile.HEARTBEAT

    with _prepare(isolated_intake, binding, SyntheticHeartbeatParser()) as prepared:
        with pytest.raises(ValueError, match="Quick Ping and Syslog"):
            _business_compare(prepared, binding, [], [])


@pytest.mark.parametrize("kind,profile,count", [
    ("quick_ping", LegacyProfile.QUICK_PING, 3),
    ("syslog", LegacyProfile.SYSLOG_TCP, 6),
])
def test_prepared_frozen_candidate_matches_independent_86_sqlite_golden(
    isolated_intake: Path, kind: str, profile: LegacyProfile, count: int,
) -> None:
    fixture = json.loads((Path(__file__).parent / "support" / "v2_frozen_legacy_business_golden.json").read_text("utf-8"))
    assert fixture["frozen_commit"] == FROZEN_REPLAY_COMMIT
    case = next(x for x in fixture["cases"] if x["kind"] == kind)
    raw_lines = [base64.b64decode(value, validate=True) for value in case["source_b64"]]
    decoded = b"".join(raw_lines)
    assert sha256(decoded).hexdigest() == case["source_sha256"]
    binding = _source(isolated_intake, decoded, count)
    binding = replace(binding, origin=replace(
        binding.origin, profile=profile, site_slug=fixture["site"], segment_name=case["segment"],
    ))
    expected_rows = [
        tuple(base64.b64decode(x["b64"], validate=True) if isinstance(x, dict) else x for x in row)
        for row in case["rows"]
    ]
    coords = LegacyBusinessCoordinates(fixture["first_archive_ordinal"])
    adapter = FrozenLegacyProfileAdapter(profile, FROZEN_LEGACY_ADAPTER_VERSION)
    with _prepare(
        isolated_intake, binding, adapter, expected_decoded_sha256=case["source_sha256"],
        expected_decoded_length=len(decoded),
    ) as prepared:
        candidate = adapter.business_reader(prepared, binding, coords, expected=prepared.receipt)
        result = compare_legacy_business_readback(
            prepared, binding, coords, expected=prepared.receipt,
            candidate=candidate, reference=LegacyBusinessReader(tuple(fixture["columns"]), expected_rows),
        )
        assert result.verified_rows == count
        assert result.compared_columns_per_row == 54
        if kind == "syslog":
            assert next(prepared.rows()).observation.immutable_metadata["archived_transport"] == "TCP"


def test_frozen_adapter_requires_explicit_version_and_test_mode(
    isolated_intake: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="explicit frozen"):
        FrozenLegacyProfileAdapter(LegacyProfile.QUICK_PING, "use-latest")
    adapter = FrozenLegacyProfileAdapter(LegacyProfile.QUICK_PING, FROZEN_LEGACY_ADAPTER_VERSION)
    source = _source(isolated_intake).origin
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="Linux TEST"):
        adapter(source, 1, b"{}")


def test_frozen_parser_and_reference_fixture_pins_are_stable() -> None:
    parser_bytes = Path(_frozen_legacy_replay_86.__file__).read_bytes()
    fixture = Path(__file__).parent / "support" / "v2_frozen_legacy_business_golden.json"
    assert sha256(parser_bytes).hexdigest() == "8c67cbb478ffff6a7fce2f19df3d708f083c633430305bc2164f8a1eda702391"
    assert sha256(fixture.read_bytes()).hexdigest() == "49cd3f09a7746c3f886bf4b9232735b369ea66d7ef615c3774e8c6d8659bdfb0"


@pytest.fixture
def isolated_business_root(isolated_intake: Path):
    root = isolated_intake.parent / "v2-b12-business"
    try:
        yield root
    finally:
        if root.exists():
            (root / "v2-legacy-business.sqlite").unlink(missing_ok=True)
            (root / "v2-legacy-business.sqlite-journal").unlink(missing_ok=True)
            root.rmdir()


def _golden_business_input(root: Path, kind: str, profile: LegacyProfile):
    fixture = json.loads((Path(__file__).parent / "support" / "v2_frozen_legacy_business_golden.json").read_text("utf-8"))
    case = next(x for x in fixture["cases"] if x["kind"] == kind)
    decoded = b"".join(base64.b64decode(value, validate=True) for value in case["source_b64"])
    assert sha256(decoded).hexdigest() == case["source_sha256"]
    binding = _source(root, decoded, len(case["source_b64"]))
    binding = replace(binding, origin=replace(
        binding.origin, profile=profile, site_slug=fixture["site"], segment_name=case["segment"],
    ))
    rows = [
        tuple(base64.b64decode(x["b64"], validate=True) if isinstance(x, dict) else x for x in row)
        for row in case["rows"]
    ]
    return binding, LegacyBusinessCoordinates(fixture["first_archive_ordinal"]), LegacyBusinessReader(
        tuple(fixture["columns"]), rows,
    )


@pytest.mark.parametrize("kind,profile,count", [
    ("quick_ping", LegacyProfile.QUICK_PING, 3),
    ("syslog", LegacyProfile.SYSLOG_TCP, 6),
])
def test_frozen_business_candidate_durable_sqlite_with_external_raw_recombination(
    isolated_intake: Path, isolated_business_root: Path, monkeypatch: pytest.MonkeyPatch,
    kind: str, profile: LegacyProfile, count: int,
) -> None:
    binding, coords, reference = _golden_business_input(isolated_intake, kind, profile)
    adapter = FrozenLegacyProfileAdapter(profile, FROZEN_LEGACY_ADAPTER_VERSION)
    with _prepare(isolated_intake, binding, adapter) as prepared:
        expected = prepared.receipt
        scope = pinned_candidate_scope(binding, coords, expected)
        store = LegacyCandidateStore(isolated_business_root, scope)
        store.create()
        result = persist_frozen_business_candidate(store, adapter, prepared, binding, coords, expected=expected, chunk_size=2)
        assert (result.new_rows, result.replayed_rows, result.completion.record_count) == (count, 0, count)
        replay = persist_frozen_business_candidate(store, adapter, prepared, binding, coords, expected=expected)
        assert (replay.new_rows, replay.replayed_rows, replay.completion) == (0, count, result.completion)
    # Reopen the same SQLite bytes and separately revalidate the original segment.
    store = LegacyCandidateStore(isolated_business_root, scope)
    with store._db() as (db, _):
        stored_schema = {c[1]: c[2] for c in db.execute("PRAGMA table_info(candidate)")}
        assert len(stored_schema) == 57
        assert "archive_line" not in stored_schema and "wire_payload" not in stored_schema
        assert "BLOB" not in stored_schema.values()
        assert stored_schema["device_id"] == "ANY" and stored_schema["observed_rtt_ms"] == "REAL"
        assert db.execute(
            "SELECT typeof(source_file),typeof(observed_rtt_ms),typeof(device_id),typeof(archive_line_sha256)"
            " FROM candidate WHERE line_number=1",
        ).fetchone() == (("text", "real", "null", "text") if kind == "quick_ping" else ("text", "null", "integer", "text"))
    with _prepare(isolated_intake, binding, adapter) as prepared, monkeypatch.context() as patch:
        def unexpected(*_args, **_kwargs):
            pytest.fail("SQLite readback may only recombine raw cells, never rerun the business projection")

        patch.setattr(FrozenLegacyProfileAdapter, "business_reader", unexpected)
        actual = sqlite_business_reader(store, prepared, binding, coords, expected=prepared.receipt)
        parity = compare_legacy_business_readback(
            prepared, binding, coords, expected=expected, reference=reference, candidate=actual,
        )
        assert parity.verified_rows == count and parity.compared_columns_per_row == 54


def test_candidate_interrupted_chunks_hidden_resume_and_conflicting_rows_never_overwrite(
    isolated_intake: Path, isolated_business_root: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = LegacyProfile.QUICK_PING
    binding, coords, _ = _golden_business_input(isolated_intake, "quick_ping", profile)
    adapter = FrozenLegacyProfileAdapter(profile, FROZEN_LEGACY_ADAPTER_VERSION)
    with _prepare(isolated_intake, binding, adapter) as prepared:
        expected = prepared.receipt
        store = LegacyCandidateStore(isolated_business_root, pinned_candidate_scope(binding, coords, expected))
        store.create()
        stage = LegacyCandidateStore.stage
        calls = 0

        def interrupted(self, records):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("synthetic interrupted chunk")
            return stage(self, records)

        with monkeypatch.context() as patch:
            patch.setattr(LegacyCandidateStore, "stage", interrupted)
            with pytest.raises(OSError, match="interrupted chunk"):
                persist_frozen_business_candidate(store, adapter, prepared, binding, coords, expected=expected, chunk_size=1)
        with pytest.raises(CandidateStoreConflict, match="has not completed"):
            list(sqlite_business_reader(store, prepared, binding, coords, expected=expected).rows)
        with store._db() as (db, complete):
            assert complete is None
            assert db.execute("SELECT COUNT(*) FROM candidate").fetchone() == (1,)
        resumed = persist_frozen_business_candidate(store, adapter, prepared, binding, coords, expected=expected)
        assert (resumed.new_rows, resumed.replayed_rows) == (2, 1)
        one = next(store.rows())
        changed = list(one.fields)
        changed[-1] = 0
        with pytest.raises(CandidateStoreConflict, match="different result"):
            store.stage((replace(one, fields=tuple(changed)),))
        assert next(store.rows()) == one
        with store._db(write=True) as (db, complete):
            assert complete == resumed.completion.stored_rows_sha256
            db.execute("UPDATE candidate SET ping_status='test-only-corruption' WHERE line_number=1")
        with pytest.raises(CandidateStoreConflict, match="fingerprint differs"):
            next(iter(sqlite_business_reader(store, prepared, binding, coords, expected=expected).rows))


def test_candidate_source_aba_attempt_rejected_before_persistence(
    isolated_intake: Path, isolated_business_root: Path,
) -> None:
    binding, _, _ = _golden_business_input(isolated_intake, "quick_ping", LegacyProfile.QUICK_PING)
    path = isolated_intake / PART
    original = path.read_bytes()
    details = path.stat()
    frozen = FrozenLegacyProfileAdapter(LegacyProfile.QUICK_PING, FROZEN_LEGACY_ADAPTER_VERSION)

    class AbaParser:
        profile = LegacyProfile.QUICK_PING

        def __call__(self, origin, ordinal, line):
            if ordinal == 2:
                path.chmod(0o600)
                path.write_bytes(b"x" + original[1:])
                path.write_bytes(original)
                path.chmod(0o400)
                os.utime(path, ns=(details.st_atime_ns, details.st_mtime_ns))
            return frozen(origin, ordinal, line)

    with pytest.raises(LegacySegmentIntegrityError, match="changed during intake"):
        with _prepare(isolated_intake, binding, AbaParser()):
            pytest.fail("source ABA must not prepare a candidate")
    assert not isolated_business_root.exists()
    assert path.read_bytes() == original
