"""One bounded, immutable Windows Syslog Raw segment and its close witness."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from types import SimpleNamespace

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import (
    _pin_raw_object, _publish_approved_empty_pair,
)
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID, require_id
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt,
    IntegerSyslogEnvelope,
    IntegerSyslogRawAdmission,
    IntegerSyslogTransport,
    UDP_MAX_PAYLOAD,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_MAX_RECORDS = 64
_MAX_RAW = 1024 * 1024
_MAX_RECEIPT = 32 * 1024
_MAGIC = b"NCSYSLOG\x01"
_KIND = "integer-syslog-raw-segment"


@dataclass(frozen=True, slots=True)
class TrustedPersistentSyslogSegment:
    """Internal operator-owned pins; not obtainable from a listener request."""

    reservation: ApprovedV2CollectorReservation
    scope: IntegerSyslogRawAdmission
    settings_revision: str
    segment_id: int
    first_sequence: int
    raw_layer_id: str
    run_directory_id: str
    raw_file_id: str
    receipt_file_id: str

    def __post_init__(self) -> None:
        require_id(self.segment_id)
        require_id(self.first_sequence)
        ids = (self.raw_layer_id, self.run_directory_id, self.raw_file_id, self.receipt_file_id)
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.scope) is not IntegerSyslogRawAdmission
            or self.scope.site_id != self.reservation.enrollment.site_id
            or type(self.settings_revision) is not str or re.fullmatch("[0-9a-f]{64}", self.settings_revision) is None
            or any(type(value) is not str or re.fullmatch("[0-9a-f]{32}", value) is None for value in ids)
            or len(set(ids + (self.reservation.enrollment.approved_root_file_id, self.reservation.guard_file_id))) != 6
        ):
            raise ValueError("independent Syslog segment scope and distinct Windows identities required")


@dataclass(frozen=True, slots=True)
class PersistentSyslogSeal:
    """Produced only after sealing and held readback; not inferred from disk during recovery."""

    count: int
    raw_sha256: str
    receipt_sha256: str

    def __post_init__(self) -> None:
        if (
            type(self.count) is not int or not 1 <= self.count <= _MAX_RECORDS
            or any(
                type(value) is not str or re.fullmatch("[0-9a-f]{64}", value) is None
                for value in (self.raw_sha256, self.receipt_sha256)
            )
        ):
            raise ValueError("invalid Syslog close witness")


def _identity(scope: IntegerSyslogRawAdmission) -> tuple[int, int, int, int]:
    return scope.site_id, scope.run_id, scope.session_id, scope.raw_stream_id


def _header(scope: IntegerSyslogRawAdmission, revision: str, segment_id: int, first_sequence: int) -> dict:
    return {
        "kind": _KIND, "schema": 1,
        "scope": [str(item) for item in _identity(scope)],
        "revision": revision, "segment": str(segment_id), "first": str(first_sequence),
    }


def _canonical(item: object) -> bytes:
    return json.dumps(item, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("ascii")


def _valid_metadata(envelope: IntegerSyslogEnvelope) -> bool:
    return (
        type(envelope.source_ip) is str and 1 <= len(envelope.source_ip) <= 64
        and type(envelope.received_ns) is int and 0 <= envelope.received_ns <= SQLITE_MAX_ID
    )


def _encode(
    slot: TrustedPersistentSyslogSegment, envelopes: tuple[IntegerSyslogEnvelope, ...],
) -> tuple[bytes, bytes]:
    if type(slot) is not TrustedPersistentSyslogSegment:
        raise ValueError("an independently approved Syslog segment is required")
    return _encode_records(slot.scope, slot.settings_revision, slot.segment_id, slot.first_sequence, envelopes)


def _encode_records(
    scope: IntegerSyslogRawAdmission, revision: str, segment_id: int, first_sequence: int,
    envelopes: tuple[IntegerSyslogEnvelope, ...],
) -> tuple[bytes, bytes]:
    require_id(segment_id)
    require_id(first_sequence)
    if type(envelopes) is not tuple or not 1 <= len(envelopes) <= _MAX_RECORDS:
        raise ValueError("Syslog segment record count is outside the bound")
    chunks = [_MAGIC]
    size = len(_MAGIC)
    rows = []
    for index, env in enumerate(envelopes):
        if (
            type(env) is not IntegerSyslogEnvelope
            or (env.site_id, env.run_id, env.session_id, env.raw_stream_id) != _identity(scope)
            or env.sequence != first_sequence + index or not _valid_metadata(env)
        ):
            raise ValueError("Syslog segment contains unapproved scope, sequence, or source metadata")
        size += len(env.payload)
        if size > _MAX_RAW:
            raise ValueError("Syslog segment exceeds the Raw byte budget")
        chunks.append(env.payload)
        rows.append([len(env.payload), env.source_ip, env.source_port, env.transport.value, env.received_ns])
    raw = b"".join(chunks)
    receipt = _canonical({**_header(scope, revision, segment_id, first_sequence), "raw_sha256": sha256(raw).hexdigest(), "records": rows})
    if len(receipt) > _MAX_RECEIPT:
        raise ValueError("Syslog segment exceeds the receipt byte budget")
    return raw, receipt


@contextmanager
def _held_segment(slot: TrustedPersistentSyslogSegment):
    enrollment = slot.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(slot.reservation) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise ValueError("Syslog Raw root differs from independent enrollment")
        yield root, _pin_segment_directory(site, root, held, slot), held


def _pin_segment_directory(site, root, held, slot):
    return _pin_run_directory(
        site, root, held, slot.scope, slot.raw_layer_id, slot.run_directory_id,
        forbidden={slot.reservation.guard_file_id, slot.raw_file_id, slot.receipt_file_id},
    )


def _pin_run_directory(site, root, held, scope, raw_layer_id, run_directory_id, *, forbidden):
    raw = site.directory / "raw"
    stream = raw / "syslog"
    run = stream / f"run-{scope.run_id}-session-{scope.session_id}-stream-{scope.raw_stream_id}"
    _, raw_id = _pin_raw_object(root, raw, held, directory=True)
    _, stream_id = _pin_raw_object(root, stream, held, directory=True)
    _, run_id = _pin_raw_object(root, run, held, directory=True)
    if (
        (raw_id, run_id) != (raw_layer_id, run_directory_id)
        or stream_id in {raw_id, run_id, root.file_id, *forbidden}
    ):
        raise ValueError("Syslog Raw path differs from independent directory pins")
    return run


def seal_persistent_syslog_segment(
    slot: TrustedPersistentSyslogSegment, envelopes: tuple[IntegerSyslogEnvelope, ...],
) -> PersistentSyslogSeal:
    """Flush, reopen and verify immutable Raw before publishing the receipt.

    Does not provide rolling allocation, ingress acceptance, task transitions,
    History commits or power-loss certification. Partial files are preserved.
    """
    raw, receipt = _encode(slot, envelopes)
    with _held_segment(slot) as (root, run, _held):
        return _seal_prepared_segment(root, run, slot, len(envelopes), raw, receipt)


def _seal_prepared_segment(root, run, slot, count, raw, receipt) -> PersistentSyslogSeal:
    _publish_approved_empty_pair(
        root, run, sequence=slot.segment_id, raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
        payload=raw, receipt=receipt, payload_limit=_MAX_RAW, receipt_limit=_MAX_RECEIPT,
    )
    return PersistentSyslogSeal(count, sha256(raw).hexdigest(), sha256(receipt).hexdigest())


def _decode(
    slot: TrustedPersistentSyslogSegment, witness: PersistentSyslogSeal, raw: bytes, receipt: bytes,
) -> tuple[tuple[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt], ...]:
    if (
        not raw.startswith(_MAGIC) or len(raw) > _MAX_RAW or not 0 < len(receipt) <= _MAX_RECEIPT
        or sha256(raw).hexdigest() != witness.raw_sha256 or sha256(receipt).hexdigest() != witness.receipt_sha256
    ):
        raise ValueError("Syslog closed segment differs from its independent witness")
    body = json.loads(receipt)
    header = _header(slot.scope, slot.settings_revision, slot.segment_id, slot.first_sequence)
    if (
        type(body) is not dict or body.keys() != header.keys() | {"raw_sha256", "records"}
        or _canonical(body) != receipt
        or type(body["schema"]) is not int
        or any(body[k] != value for k, value in header.items())
        or body["raw_sha256"] != witness.raw_sha256
        or type(body["records"]) is not list or len(body["records"]) != witness.count
    ):
        raise ValueError("invalid Syslog closed receipt scope or metadata")
    result = []
    offset = len(_MAGIC)
    identity = _identity(slot.scope)
    for index, row in enumerate(body["records"]):
        if type(row) is not list or len(row) != 5:
            raise ValueError("invalid Syslog closed receipt record")
        size, ip, port, transport, received = row
        if (
            type(size) is not int or not 0 <= size <= UDP_MAX_PAYLOAD or offset + size > len(raw)
            or type(ip) is not str or not 1 <= len(ip) <= 64
        ):
            raise ValueError("Syslog receipt record is outside the Raw bounds")
        payload = raw[offset:offset + size]
        sequence = slot.first_sequence + index
        envelope = IntegerSyslogEnvelope(
            *identity, sequence, payload, ip, port, IntegerSyslogTransport(transport), received,
        )
        if not _valid_metadata(envelope):
            raise ValueError("Syslog receipt record has invalid source metadata")
        result.append((envelope, IntegerSyslogDurableReceipt(
            *identity, sequence, sha256(payload).hexdigest(), size,
        )))
        offset += size
    if offset != len(raw):
        raise ValueError("unconfirmed Syslog Raw tail; preserve evidence")
    return tuple(result)


def verify_indexed_native_syslog_segment(
    *, site_id: int, locator: str, fact_count: int | None, receipt_sha256: str, raw: bytes, receipt: bytes,
) -> None:
    """Validate a native segment against its persisted History slot and record count."""
    match = re.fullmatch(
        r"syslog/run-([1-9][0-9]{0,18})-session-([1-9][0-9]{0,18})-stream-([1-9][0-9]{0,18})"
        r"/([1-9][0-9]{0,18})\.raw", locator,
    )
    body = json.loads(receipt)
    first = body.get("first") if type(body) is dict else None
    revision = body.get("revision") if type(body) is dict else None
    if (match is None or type(first) is not str or not re.fullmatch(r"[1-9][0-9]{0,18}", first)
            or type(revision) is not str or not re.fullmatch(r"[0-9a-f]{64}", revision)):
        raise ValueError("invalid indexed native Syslog receipt scope")
    run_id, session_id, stream_id, segment_id = (require_id(int(value)) for value in match.groups())
    # The listener session is separate from the Tasks session allocated for each segment.
    slot = SimpleNamespace(
        scope=IntegerSyslogRawAdmission(site_id, run_id, session_id, stream_id),
        settings_revision=revision, segment_id=segment_id, first_sequence=require_id(int(first)),
    )
    if fact_count is None:
        raise ValueError("indexed Syslog receipt lacks a committed record count")
    witness = PersistentSyslogSeal(fact_count, sha256(raw).hexdigest(), receipt_sha256)
    _decode(slot, witness, raw, receipt)


def read_closed_persistent_syslog_segment(
    slot: TrustedPersistentSyslogSegment, witness: PersistentSyslogSeal,
) -> tuple[tuple[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt], ...]:
    """Recover exact closed Raw records for a later authorized projection."""
    if type(slot) is not TrustedPersistentSyslogSegment or type(witness) is not PersistentSyslogSeal:
        raise ValueError("independent Syslog segment approval and close witness are required")
    with _held_segment(slot) as (root, run, held):
        return _read_held_segment(root, run, held, slot, witness)


def _read_held_segment_evidence(root, run, held, slot, witness):
    raw, raw_id = _pin_raw_object(root, run / f"{slot.segment_id}.raw", held)
    receipt, receipt_id = _pin_raw_object(root, run / f"{slot.segment_id}.receipt", held)
    if (raw_id, receipt_id) != (slot.raw_file_id, slot.receipt_file_id):
        raise ValueError("Syslog closed segment file identity changed")
    payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, _MAX_RAW))
    body = root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, _MAX_RECEIPT))
    return _decode(slot, witness, payload, body), payload, body


def _read_held_segment(root, run, held, slot, witness):
    verified, _payload, _receipt = _read_held_segment_evidence(root, run, held, slot, witness)
    return verified
