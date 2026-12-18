"""Product offline port for one managed, independently enrolled Heartbeat shard."""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from netconsole.application.rail_transit.v2_ground_wiring import ReplayPorts
from netconsole.application.rail_transit.v2_heartbeat_timed_replay import _eligible, _read_timed_heartbeat_shard
from netconsole.application.rail_transit.v2_heartbeat_transfer import TimedHeartbeatShardOrigin
from netconsole.core.v2_collection_engine import RAW_ONLY_REPLAY
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationEnvelope, ObservationKey, TargetRole
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.ground_unattended.application_service import GroundUnattendedError
from netconsole.services.ground_unattended.heartbeat_v2 import HEARTBEAT_TIMED_PROFILE
from netconsole.services.ground_unattended.history_v2_heartbeat import PARSER, PublishedHeartbeatEvidence
from netconsole.storage.v2_batch_transfer_adoption import inspect_published_batch, open_published_batch, restore_batch
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _directory, _fsync, _one, _read, _wire
from netconsole.storage.v2_heartbeat_timing_witness import HeartbeatTimingWitness, verified_inputs
from netconsole.storage.v2_sealed_transfer import MAX_RECEIVER_RECORDS, SealedTransferPin


def _checked_receiver(shadow):
    active = Path(os.environ.get("NETCONSOLE_DATA_ROOT", ""))
    if type(shadow) is not Shadow or not active.is_absolute() or shadow.root != active.parent / "v2-shadow":
        raise ValueError("explicit isolated Heartbeat receiver and site required")
    return active


_CUSTODY_LIMIT = 4096


def _custody_context(active, sink, enrolled, expected, witnesses):
    folder = active.parent / "v2-heartbeat-custody"
    marker = folder / (sink.stream_root.name + ".json")
    canonical = _wire({
        "schema": "netconsole.heartbeat.receiver_custody.v1",
        "receiver_run_sha256": sha256(str(active).encode("utf-8")).hexdigest(),
        "site_alias": enrolled.site_alias,
        "stream": asdict(enrolled.stream),
        "initial_archive_sha256": expected.archive_sha256,
        "original_ordered_receipts_sha256": expected.ordered_receipts_sha256,
        "original_timing_witnesses_sha256": [w.expected_sha256 for w in witnesses],
    })
    return folder, marker, canonical


def _check_custody(folder, marker, expected, *, allow_missing=False):
    try:
        _directory(folder)
        actual = _read(marker, _CUSTODY_LIMIT)
    except FileNotFoundError:
        if allow_missing:
            return
        raise
    if actual != expected:
        raise ValueError("Heartbeat receiver custody differs from independent enrollment")


def heartbeat_history_ports(*, shadow, staged, site_alias, enrolled, expected, witnesses):
    active = _checked_receiver(shadow)
    if staged.parent.parent != active.parent:
        raise ValueError("Heartbeat inbox does not belong to this isolated receiver run")
    report, items, _ = _read_timed_heartbeat_shard(
        staged, site_alias=site_alias, site_uuid=shadow.site, enrolled=enrolled, expected=expected, witnesses=witnesses,
    )
    descriptor = enrolled._profile().descriptor
    sink = FileReceiptSink(active.parent / "v2-capture", report.seal.stream)
    custody = _custody_context(active, sink, enrolled, expected, witnesses)
    _check_custody(*custody, allow_missing=True)
    shadow.prepare_heartbeat_batch_history()
    restore_batch(sink, items, report.seal, descriptor=descriptor)
    # First arrival stamps the full archive identity only after independent ZIP
    # verification and durable local adoption. No later raw-only path can add it.
    folder, marker, encoded = custody
    with sink._validated():
        folder.mkdir(mode=0o700, exist_ok=True)
        _directory(folder)
        _fsync(folder.parent)
        _one(marker, encoded, _CUSTODY_LIMIT)
    return _managed_ports(shadow, active, site_alias, enrolled, sink, report.seal, descriptor, witnesses, custody)


def managed_heartbeat_history_ports(*, shadow, site_alias, enrolled, expected, witnesses):
    active = _checked_receiver(shadow)
    if (type(enrolled) is not TimedHeartbeatShardOrigin or type(expected) is not SealedTransferPin
            or expected.stream != enrolled.stream or site_alias != enrolled.site_alias
            or enrolled.stream.site_id != shadow.site or type(witnesses) is not tuple
            or not 1 <= len(witnesses) <= MAX_RECEIVER_RECORDS
            or any(type(witness) is not HeartbeatTimingWitness for witness in witnesses)):
        raise ValueError("explicit enrolled receiver custody and independent original timing witnesses required")
    descriptor = enrolled._profile().descriptor
    sink = FileReceiptSink(active.parent / "v2-capture", enrolled.stream, create=False)
    custody = _custody_context(active, sink, enrolled, expected, witnesses)
    _check_custody(*custody)
    seal = open_published_batch(sink, ordered_receipts_sha256=expected.ordered_receipts_sha256,
                                count=len(witnesses), descriptor=descriptor)
    opts = _managed_ports(shadow, active, site_alias, enrolled, sink, seal, descriptor, witnesses, custody)
    # Stage 1 has no inbox to check: the exact stored raw must validate its
    # independently supplied witnesses before registering any replay capability.
    tuple(opts[0].load())
    shadow.prepare_heartbeat_batch_history()
    return opts


def _managed_ports(shadow, active, site_alias, enrolled, sink, seal, descriptor, witnesses, custody):
    keys = tuple(ObservationKey(seal.stream, n) for n in range(1, seal.confirmed_count + 1))
    pins = dict(zip(keys, witnesses, strict=True))
    roster = {target: (mr, role) for target, mr, role in enrolled.roster}

    def guard():
        return (os.environ.get("NETCONSOLE_DATA_ROOT") == str(active)
                and os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") == "0")

    def evidence():
        if not guard():
            raise ValueError("Heartbeat belongs to another active receiver")
        _check_custody(*custody)
        records = inspect_published_batch(sink, seal, descriptor=descriptor)
        if tuple(item.received.key for item in records) != keys:
            raise ValueError("unregistered Heartbeat observation")
        # All context records, including Raw-only diagnostics, are verified before
        # the generator presents any item to the product replay.
        for entry in records:
            verified_inputs(pins[entry.received.key], entry.received)
        return records

    def envelope(key, raw):
        return ObservationEnvelope(key, raw, CaptureFormat.PROCESS_OUTPUT_BYTES, HEARTBEAT_TIMED_PROFILE,
                                   TargetRole.UNKNOWN, pins[key].expected_sha256)

    def qualified(item):
        stamp, timeout = verified_inputs(pins[item.key], item)
        return stamp, timeout, _eligible(item, stamp, timeout, roster)

    def payload_for(item):
        stamp, timeout, probe = qualified(item)
        if probe is None:
            return None
        return dict(**asdict(probe), host_output_read_time=stamp, launch_timeout_ms=timeout,
                    capture_witness_sha256=pins[item.key].expected_sha256)

    def load():
        try:
            yield from evidence()
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            raise GroundUnattendedError(
                "GROUND_V2_REPLAY_UNAVAILABLE", "无法验证已持久化的整批 Heartbeat 原始观测", status_code=409,
            ) from exc

    def parse(item):
        entry = payload_for(item)
        proof = sink.inspect_receipt(item.key, max_bytes=len(item.capture.payload))
        if proof.received != item:
            raise ValueError("Heartbeat evidence changed before parsing")
        return envelope(item.key, proof.receipt.raw), entry

    def engine_parse(item):
        env, fact = parse(item)
        # Track only actual probe parse results in the existing progress DTO.
        return RAW_ONLY_REPLAY if fact is None else (env, fact)

    def publish(parsed):
        if tuple(key for key, _ in parsed) != keys:
            raise ValueError("only a complete registered Heartbeat batch can publish")
        # Re-read immutable Raw at the commit boundary, including Raw-only locators.
        entries = evidence()
        values = []
        for record, (key, parsed_result) in zip(entries, parsed, strict=True):
            item = record.received
            env = envelope(key, record.receipt.raw)
            fact = payload_for(item)
            expected = RAW_ONLY_REPLAY if fact is None else (env, fact)
            if parsed_result != expected:
                raise ValueError("Heartbeat parse result no longer matches adopted evidence")
            values.append((env, fact))
        return shadow.publish_heartbeat_batch(tuple(values), PARSER)

    def read(request_site, session):
        if request_site != site_alias or session and session != seal.stream.session_id:
            raise ValueError("Heartbeat is not enrolled for this site and session")
        entries = evidence()
        rows = shadow.heartbeat_batch_snapshot(keys, PARSER)
        output = []
        for record, row in zip(entries, rows, strict=True):
            item = record.received
            raw = record.receipt.raw
            env = envelope(item.key, raw)
            if row is None or row[:6] != (raw.sha256, raw.byte_length, env.capture_format.value,
                                           env.source_profile, env.role.value, env.metadata_sha256):
                raise ValueError("Heartbeat Catalog publication missing or inconsistent")
            saved = None if row[6] is None else json.loads(row[6])
            expected_fact = payload_for(item)
            if json.dumps(saved, sort_keys=True) != json.dumps(expected_fact, sort_keys=True):
                raise ValueError("Heartbeat History publication missing or inconsistent")
            stamp, _ = verified_inputs(pins[item.key], item)
            output.append(PublishedHeartbeatEvidence(item.key, stamp, raw.sha256, saved))
        return tuple(output)

    return ReplayPorts(seal.stream, load, engine_parse, None, publish), read, guard
