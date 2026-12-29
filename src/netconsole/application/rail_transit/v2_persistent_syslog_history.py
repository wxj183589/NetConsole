"""Project one independently witnessed closed Syslog segment into V2 History."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import re

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _reserve_persistent_v2_collector
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import (
    ClosedSyslogRawRun, _CLOSE_FILE, _CLOSE_LIMIT, _close_payload,
)
from netconsole.application.rail_transit.v2_persistent_syslog_segment import (
    PersistentSyslogSeal, TrustedPersistentSyslogSegment, _pin_segment_directory, _read_held_segment_evidence,
)
from netconsole.application.rail_transit.v2_static_catalog_upgrade import _static_snapshot
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_syslog_facts import (
    NATIVE_SYSLOG_FACTS_GROUP, _publish_verified_native_syslog_fact_group,
    _read_verified_syslog_facts,
)
from netconsole.services.local_network_services.syslog_facts_parser import PARSER, _payload_fields
from netconsole.services.local_network_services.v2_syslog_radio_event import (
    SyslogRadioEvent, classify_verified_syslog_radio_event,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_AWARE_DEVICE_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)


@dataclass(frozen=True, slots=True)
class TrustedPersistentSyslogHistory:
    """Independent host approval of exact stores and closed run/segment witnesses.

    Supplying the close marker alone is insufficient. The host must have kept
    the exact segment seal independently of the Raw files; this API does not
    scan a run or infer membership from disk.
    """

    slot: TrustedPersistentSyslogSegment
    seal: PersistentSyslogSeal
    close: ClosedSyslogRawRun
    static_file_id: str
    history_file_id: str

    def __post_init__(self) -> None:
        slot, seal, close = self.slot, self.seal, self.close
        if (
            type(slot) is not TrustedPersistentSyslogSegment or type(seal) is not PersistentSyslogSeal
            or type(close) is not ClosedSyslogRawRun or close.run_directory_id != slot.run_directory_id
            or type(close.records) is not int or type(close.segments) is not int
            or not 1 <= close.segments <= close.records <= SQLITE_MAX_ID
            or not 1 <= slot.segment_id <= close.segments
            or (slot.segment_id == 1 and slot.first_sequence != 1)
            or slot.first_sequence < slot.segment_id
            or slot.first_sequence + seal.count - 1 > close.records - (close.segments - slot.segment_id)
            or (slot.segment_id == close.segments and slot.first_sequence + seal.count - 1 != close.records)
            or any(type(value) is not str or re.fullmatch("[a-f0-9]{64}", value) is None
                   for value in (close.chain_sha256, close.marker_sha256))
        ):
            raise ValueError("Syslog projection requires exact independent closed run and segment evidence")
        ids = (self.static_file_id, self.history_file_id, close.marker_file_id)
        if (
            any(type(value) is not str or re.fullmatch("[a-f0-9]{32}", value) is None for value in ids)
            or len({*ids, slot.run_directory_id, slot.raw_layer_id, slot.raw_file_id, slot.receipt_file_id,
                    slot.reservation.guard_file_id, slot.reservation.enrollment.approved_root_file_id}) != 9
        ):
            raise ValueError("Syslog projection requires distinct Static, History and native evidence identities")


@dataclass(frozen=True, slots=True)
class PublishedSyslogFact:
    sequence: int
    transport: str
    source_ip: str
    source_port: int
    received_ns: int
    raw_sha256: str
    raw_byte_length: int
    receipt_sha256: str
    parse_state: str
    format: str | None
    priority: int | None
    message: str | None
    reported_time_text: str | None
    device_time_with_offset: str | None
    device_id: int | None
    address_id: int | None
    mapping_state: str
    radio_event: SyslogRadioEvent


def _device_time(text: str | None) -> str | None:
    if text is None or _AWARE_DEVICE_TIME.fullmatch(text) is None or text.endswith("-00:00"):
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    return value.isoformat() if value.utcoffset() is not None else None


def _base_rows(slot, seal, records) -> tuple[tuple, ...]:
    result = []
    for envelope, proof in records:
        try:
            fields = _payload_fields(envelope.payload)
        except ValueError:
            # Keep the observation discoverable by its original bytes and
            # receipt even when parsing declines empty/oversized/invalid data.
            parsed = ("UNINTERPRETED", None, None, None, None, None)
        else:
            stamp = fields["reported_time_text"]
            parsed = ("PARSED", fields["format"], fields["priority"], fields["message"], stamp, _device_time(stamp))
        result.append((
            envelope.session_id, envelope.raw_stream_id, envelope.sequence, envelope.run_id,
            slot.segment_id, envelope.transport.value, envelope.source_ip, envelope.source_port,
            envelope.received_ns, proof.raw_byte_length, proof.raw_sha256, seal.receipt_sha256, PARSER,
            *parsed,
        ))
    return tuple(result)


def _radio_events(rows, verified):
    return tuple(classify_verified_syslog_radio_event(envelope.payload, parsed=row[13] == "PARSED")
                 for row, (envelope, _proof) in zip(rows, verified, strict=True))


def _published(rows, events) -> tuple[PublishedSyslogFact, ...]:
    return tuple(PublishedSyslogFact(
        row[2], row[5], row[6], row[7], row[8], row[10], row[9], row[11],
        row[13], row[14], row[15], row[16], row[17], row[18], row[19], row[20], row[21],
        event,
    ) for row, event in zip(rows, events, strict=True))


def _verify_closed_marker(root, run, held, scope, revision, closed):
    marker, marker_id = _pin_raw_object(root, run / _CLOSE_FILE, held)
    marker_bytes = root.api.read_snapshot(marker, root.api.snapshot_length(marker, _CLOSE_LIMIT))
    if (
        marker_id != closed.marker_file_id or sha256(marker_bytes).hexdigest() != closed.marker_sha256
        or marker_bytes != _close_payload(scope, revision, closed.run_directory_id,
                                          closed.segments, closed.records, closed.chain_sha256)
    ):
        raise ValueError("Syslog run is not the independently approved closed run")


def _read_held_closed_syslog_segment(site,root,held,approval):
    """Exact immutable native Raw and receipt, independent of Facts."""

    if type(approval) is not TrustedPersistentSyslogHistory or not site.active():
        raise PermissionError("exact closed Syslog read authority required")
    slot, seal, closed = approval.slot, approval.seal, approval.close
    enrollment = slot.reservation.enrollment
    if (site.site_id, root.volume_id, root.file_id) != (
        enrollment.site_id, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
    ):
        raise PermissionError("Syslog held root differs from independent evidence")
    run = _pin_segment_directory(site, root, held, slot)
    _verify_closed_marker(root, run, held, slot.scope, slot.settings_revision, closed)
    verified, payload, receipt = _read_held_segment_evidence(root, run, held, slot, seal)
    if not site.active():
        raise PermissionError("Syslog History lease ended")
    return verified,payload,receipt


def read_held_closed_syslog_raw(site,root,held,approval):
    """Read exact independently sealed Raw without attempting Facts reconstruction."""
    _verified,payload,receipt=_read_held_closed_syslog_segment(site,root,held,approval)
    return payload,receipt


def read_held_closed_syslog_rows(site, root, held, approval, *, include_raw=False, include_radio_events=False, include_original_payloads=False, allow_missing_facts=False):
    """Cold-read one exact closed segment using the caller's already pinned site."""
    verified,payload,receipt=_read_held_closed_syslog_segment(site,root,held,approval)
    slot,seal=approval.slot,approval.seal
    rows = _read_verified_syslog_facts(site, _base_rows(slot, seal, verified), required=not allow_missing_facts)
    if not site.active():
        raise PermissionError("Syslog History lease ended")
    if include_radio_events:
        if not include_raw:
            raise ValueError("radio evidence requires original held Raw")
        events = _radio_events(rows, verified)
        result=(rows,payload,receipt,events)
        if include_original_payloads:
            result+=(tuple(envelope.payload for envelope,_proof in verified),)
        return result
    return (rows, payload, receipt) if include_raw else rows


def _validate_projection_group(approvals):
    if type(approvals) is not tuple or not 1 <= len(approvals) <= NATIVE_SYSLOG_FACTS_GROUP:
        raise ValueError("native Syslog History projection group outside bound")
    prior = None
    same = None
    file_ids = set()
    for item in approvals:
        if type(item) is not TrustedPersistentSyslogHistory:
            raise ValueError("explicit operator Syslog History approval required")
        slot = item.slot
        scope = (slot.scope, slot.reservation, slot.settings_revision,
                 slot.run_directory_id, slot.raw_layer_id, item.close,
                 item.static_file_id, item.history_file_id)
        if same is not None and (scope != same or (slot.segment_id, slot.first_sequence) != prior):
            raise ValueError("Syslog History projection group must be one contiguous approved closed run")
        if file_ids.intersection((slot.raw_file_id, slot.receipt_file_id)):
            raise ValueError("Syslog History projection segment identities overlap")
        file_ids.update((slot.raw_file_id, slot.receipt_file_id))
        same = scope
        prior = (slot.segment_id+1, slot.first_sequence+item.seal.count)


@contextmanager
def _held_projection_group(approvals, *, writer: bool, include_raw: bool = False):
    _validate_projection_group(approvals)
    approval = approvals[0]
    slot, closed = approval.slot, approval.close
    enrollment = slot.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=approval.static_file_id) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise ValueError("Syslog History root differs from operator receipt")
        run = _pin_segment_directory(site, root, held, slot)
        _verify_closed_marker(root, run, held, slot.scope, slot.settings_revision, closed)

        with site.transaction_guard():
            history = site.directory / "history.sqlite3"
            handle, identity = root.api.open_checked(
                history, held, directory=False, read_control=True, pinned_index=writer or site.runtime_shared, snapshot_reader=not writer and not site.runtime_shared,
            )
            root.acl.check(handle, protected=False)
            if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != approval.history_file_id:
                raise ValueError("Syslog History differs from the independently approved native file")
            _no_live_journals(history)
            _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))
            if not site.active():
                raise ValueError("Syslog History collector lease closed")
            groups = []
            for item in approvals:
                verified, payload, _receipt = _read_held_segment_evidence(root, run, held, item.slot, item.seal)
                projected = (_base_rows(item.slot, item.seal, verified), verified)
                groups.append((*projected, payload) if include_raw else projected)
            yield site, history, tuple(groups)


@contextmanager
def _held_projection(approval: TrustedPersistentSyslogHistory, *, writer: bool):
    with _held_projection_group((approval,),writer=writer) as (site,history,groups):
        rows,verified=groups[0]
        yield site,history,rows,verified


class _PinnedStaticSnapshot:
    export_static_snapshot = IntegerSite.export_static_snapshot

    def __init__(self, site):
        self.site_id = site.site_id
        self._open = site._open


def _capture_static_matches(site, expected_sha256):
    snapshot = _PinnedStaticSnapshot(site)
    # Standalone V2 bootstrap also accepts older exact snapshot scopes and
    # supplies defaults outside those scopes. Each scope still binds every
    # device, retired flag and address the Syslog source lookup uses.
    exports = (
        lambda: _static_snapshot(snapshot),
        lambda: snapshot.export_static_snapshot(include_site_profile=True),
        lambda: snapshot.export_static_snapshot(include_rail=True),
        snapshot.export_static_snapshot,
    )
    for export in exports:
        try:
            current = export()
        except ValueError:
            continue
        if sha256(current).hexdigest() == expected_sha256:
            return True
    return False


def publish_closed_syslog_history_group(approvals: tuple[TrustedPersistentSyslogHistory, ...]):
    """Commit at most four independently approved sealed segments together."""
    with _held_projection_group(approvals,writer=True) as (site,history,groups):
        capture_sha256 = approvals[0].slot.reservation.enrollment.approved_snapshot_sha256
        events = tuple(_radio_events(base, verified) for base, verified in groups)
        reporter_sequences = tuple(
            frozenset(row[2] for row, event in zip(base, group_events, strict=True)
                      if event.family == "WMESH" and event.state == "PARSED")
            for (base, _), group_events in zip(groups, events, strict=True)
        )
        rows = _publish_verified_native_syslog_fact_group(
            site, history, tuple(base for base, _ in groups),
            verify_capture_static=lambda: _capture_static_matches(site, capture_sha256),
            reporter_sequences=reporter_sequences,
        )
        return tuple(_published(row, group_events) for row, group_events in zip(rows, events, strict=True))


def publish_closed_syslog_history(approval: TrustedPersistentSyslogHistory) -> tuple[PublishedSyslogFact, ...]:
    """Write one verified closed segment, without opening a listener or changing Tasks.

    First source mapping requires the original Static digest and a unique
    active exact-IP match. Exact retries keep the first committed mapping.
    """
    return publish_closed_syslog_history_group((approval,))[0]


def read_closed_syslog_history(approval: TrustedPersistentSyslogHistory) -> tuple[PublishedSyslogFact, ...]:
    """Cold-read an exact segment under the same independent Raw and run pins."""
    with _held_projection(approval, writer=False) as (site, _history, rows, verified):
        committed = _read_verified_syslog_facts(site, rows)
        return _published(committed, _radio_events(committed, verified))


def read_closed_syslog_history_raw(approval: TrustedPersistentSyslogHistory) -> bytes:
    """Return one independently approved segment's original verified Raw bytes."""
    with _held_projection_group((approval,), writer=False, include_raw=True) as (_site, _history, groups):
        return groups[0][2]
