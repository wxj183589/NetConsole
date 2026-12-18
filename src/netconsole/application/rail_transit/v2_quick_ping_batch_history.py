"""Explicit private TEST composition for one finite native Quick Ping History batch."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from netconsole.application.rail_transit.v2_ground_wiring import ReplayPorts
from netconsole.application.rail_transit.v2_quick_ping_context import (
    _SELECTOR, QuickPingWitnessHandoff, _trusted_inputs,
)
from netconsole.application.rail_transit.v2_quick_ping_history import PROFILE, sample_fact
from netconsole.application.rail_transit.v2_quick_ping_transfer import _validated_batch
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationEnvelope, TargetRole
from netconsole.repositories.v2_shadow import Shadow
from netconsole.models.api.ground_unattended import GroundReplayPreflightDTO
from netconsole.services.ground_unattended.application_service import GroundUnattendedError
from netconsole.services.ground_unattended.history_v2_quick_ping import (
    PARSER, PublishedQuickPing, QuickPingBatchReader,
)
from netconsole.storage.v2_batch_transfer_adoption import restore_batch
from netconsole.storage.v2_collection_file_raw import (
    _GENERATION_SEAL, _MAX_RECEIPT, FileReceiptSink, _directory, _read, _wire,
)
from netconsole.storage.v2_generation_seal import _encode, _range, _receipt_hasher
from netconsole.storage.v2_sealed_transfer import MAX_RECEIVER_RECORDS, SealedTransferPin


def quick_ping_batch_history_ports(site_alias, shadow, staged, archive_pin, handoffs):
    active = Path(os.environ.get("NETCONSOLE_DATA_ROOT", ""))
    run = staged.parent.parent
    if (type(archive_pin) is not SealedTransferPin or type(shadow) is not Shadow
            or not active.is_absolute() or active.parent != run or shadow.root != run / "v2-shadow"
            or shadow.site != archive_pin.stream.site_id or type(handoffs) is not tuple
            or not 2 <= len(handoffs) <= MAX_RECEIVER_RECORDS
            or any(type(h) is not QuickPingWitnessHandoff for h in handoffs)):
        raise ValueError("finite Quick Ping enrollment in this isolated TEST run required")
    origins = tuple(h.origin for h in handoffs)
    report, items = _validated_batch(staged, site_alias, shadow.site, archive_pin, origins, _SELECTOR)
    context = {}
    for h in handoffs:
        stamp, timeout = _trusted_inputs(h.witness, h.origin, h.witness_sha256)
        key = h.origin.observation
        env = ObservationEnvelope(key, h.origin.raw, CaptureFormat.PROCESS_OUTPUT_BYTES, PROFILE,
                                  TargetRole(h.origin.scope.address_role), h.witness_sha256)
        context[key] = (h.origin, env, stamp, timeout)
    first = origins[0].scope
    keys = tuple(context)
    shadow.prepare_quick_ping_batch_history()  # before any receiver Raw writes
    sink = FileReceiptSink(run / "v2-capture", archive_pin.stream)
    seal = restore_batch(sink, items, report.seal)

    def check_run():
        if os.environ.get("NETCONSOLE_DATA_ROOT") != str(active):
            raise ValueError("Quick Ping belongs to another receiver run")

    def evidence():
        check_run()
        sink._guard()
        _directory(sink.root)
        _directory(sink.stream_root)
        marker = sink.stream_root / _GENERATION_SEAL
        encoded = _encode(seal)
        expected_files = {marker.name, ".capture.lock"}
        for key in keys:
            expected_files.update(p.name for p in sink._locations(key))
        with os.scandir(sink.stream_root) as paths:
            if any(p.name not in expected_files for p in paths):
                raise ValueError("unexpected or unsettled receiver generation")
        if _read(marker, _MAX_RECEIPT) != encoded:
            raise ValueError("receiver batch seal does not match the enrollment")
        order = _receipt_hasher(seal.stream, _range(seal.first_sequence, seal.confirmed_count), None)
        verified = []
        for key in keys:
            origin = context[key][0]
            item = sink.inspect_receipt(key, max_bytes=origin.raw.byte_length)
            if item.receipt.raw != origin.raw:
                raise ValueError("receiver Raw does not match the exact observation")
            order.update(_wire(sink._metadata(item.received, item.receipt.raw)) + b"\n")
            verified.append(item)
        if order.hexdigest() != seal.ordered_receipts_sha256 or _read(marker, _MAX_RECEIPT) != encoded:
            raise ValueError("receiver batch receipt order or seal changed")
        return tuple(verified)

    def parse(item):
        return sample_fact(item, *context[item.key])

    def load():
        try:
            yield from evidence()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise GroundUnattendedError(
                "GROUND_V2_REPLAY_UNAVAILABLE", "无法验证已保存的整批快 Ping 原始观测", status_code=409,
            ) from exc

    def publish(parsed):
        check_run()
        if tuple(key for key, _ in parsed) != keys:
            raise ValueError("only a complete ordered batch can publish")
        return shadow.publish_quick_ping_batch(tuple((context[key][1], fact) for key, fact in parsed), PARSER)

    def read(site, run_id, mr_id, mr_role):
        if site != first.site_alias or any(asked and asked != actual for asked, actual in (
            (run_id, first.run_id), (mr_id, first.mr_id), (mr_role, first.address_role),
        )):
            raise ValueError("query does not match the enrolled target scope")
        return verify_history(evidence(), shadow.quick_ping_batch_snapshot(keys, PARSER))

    def verify_history(saved, rows, expected_facts=None):
        samples = []
        for index, (item, row) in enumerate(zip(saved, rows, strict=True)):
            key = item.received.key
            origin, envelope, _, _ = context[key]
            if row is None or row[:6] != (
                origin.raw.sha256, origin.raw.byte_length, envelope.capture_format.value, PROFILE,
                envelope.role.value, envelope.metadata_sha256,
            ):
                raise ValueError("missing or mismatched Quick Ping Catalog")
            actual = json.loads(row[6])
            expected = parse(item.received) if expected_facts is None else expected_facts[index]
            if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
                raise ValueError("stored Quick Ping History differs from enrolled sample")
            samples.append(PublishedQuickPing(key, origin.scope, origin.host_received_ns, actual))
        return tuple(samples)

    def preflight():
        common = dict(site_id=first.site_alias, source="quick_ping", source_run_id=first.run_id,
                      expected_observations=len(keys), verified_facts=0)
        try:
            saved = evidence()
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return GroundReplayPreflightDTO(**common, state="BLOCKED", verified_observations=0, issue="RAW_UNVERIFIED")
        count = len(saved)
        # Match the existing pure parser before making any facts visible.
        try:
            expected_facts = tuple(parse(item.received) for item in saved)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return GroundReplayPreflightDTO(**common, state="BLOCKED", verified_observations=count, issue="PARSER_REJECTED")
        try:
            rows = shadow.quick_ping_batch_snapshot(keys, PARSER, include_catalog_only=True)
            if any(row is not None for row in rows):
                if not all(row is not None and row[6] is not None for row in rows):
                    raise ValueError("partial Quick Ping Catalog/History coverage")
                verify_history(saved, rows, expected_facts)
                return GroundReplayPreflightDTO(**(common | {"verified_facts": count}),
                                                state="PUBLISHED", verified_observations=count)
        except (OSError, ValueError, KeyError, TypeError, RecursionError, sqlite3.Error):
            return GroundReplayPreflightDTO(**common, state="BLOCKED", verified_observations=count, issue="HISTORY_UNVERIFIED")
        return GroundReplayPreflightDTO(**common, state="NEEDS_REPLAY", verified_observations=count)

    return ReplayPorts(seal.stream, load, parse, None, publish, preflight), QuickPingBatchReader(read)
