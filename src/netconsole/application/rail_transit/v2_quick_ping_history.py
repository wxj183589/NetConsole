"""Pinned native Quick Ping samples in the existing isolated History/Catalog domain."""
from __future__ import annotations

import json
import os
from pathlib import Path

from netconsole.application.rail_transit.v2_ground_wiring import ReplayPorts
from netconsole.application.rail_transit.v2_quick_ping_context import _SELECTOR, _adopt_timed_output, _sample
from netconsole.application.rail_transit.v2_quick_ping_transfer import QuickPingOriginPin
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationEnvelope, TargetRole
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.ground_unattended.application_service import GroundUnattendedError
from netconsole.services.ground_unattended.history_v2_quick_ping import PARSER, PublishedQuickPing
from netconsole.storage.v2_single_transfer_adoption import inspect_single_published

PROFILE = "ground.quick_ping.timed_native_output.v1"


def quick_ping_history_ports(*, site_alias, shadow, staged, archive_pin, origin, witness, expected_witness_sha256):
    active = Path(os.environ.get("NETCONSOLE_DATA_ROOT", ""))
    run = staged.parent.parent
    if (type(origin) is not QuickPingOriginPin or type(shadow) is not Shadow
            or active.parent != run or not active.is_absolute() or shadow.root != run / "v2-shadow"
            or shadow.site != origin.observation.stream.site_id or origin.scope.site_alias != site_alias):
        raise ValueError("trusted Quick Ping receiver site and run required")
    key = origin.observation
    shadow.locate(key)  # Validate existing History site/schema before restoring receiver Raw.
    sink, _, stamp, timeout = _adopt_timed_output(
        staged, site_alias, shadow.site, archive_pin, origin, witness, expected_witness_sha256,
    )
    # The witnessed, canonical metadata includes complete origin tuple, read timestamp and timeout.
    env = ObservationEnvelope(key, origin.raw, CaptureFormat.PROCESS_OUTPUT_BYTES, PROFILE,
                              TargetRole(origin.scope.address_role), expected_witness_sha256)
    subject = key.stream.source_id

    def check_run():
        if os.environ.get("NETCONSOLE_DATA_ROOT") != str(active):
            raise ValueError("Quick Ping belongs to another receiver run")

    def parse(item):
        return sample_fact(item, origin, env, stamp, timeout)

    def load():
        try:
            check_run()
            item = sink.inspect_receipt(key, max_bytes=origin.raw.byte_length)
            if item.receipt.raw != origin.raw or sink.verify_seal().ordered_receipts_sha256 != archive_pin.ordered_receipts_sha256:
                raise ValueError("saved Quick Ping evidence differs from enrolled origin")
            shadow.record(env)
            old = shadow.find_fact(key, FactKind.QUICK_PING_SAMPLE, subject, PARSER)
            if old is None:
                yield item
            elif json.dumps(old, sort_keys=True) != json.dumps(parse(item.received), sort_keys=True):
                raise ValueError("saved Quick Ping projection differs from pinned sample")
        except (OSError, ValueError) as exc:
            raise GroundUnattendedError("GROUND_V2_REPLAY_UNAVAILABLE", "未能验证已保存的快 Ping 观测", status_code=409) from exc

    def project(observation, payload):
        check_run()
        if observation != key:
            raise ValueError("unexpected Quick Ping projection scope")
        shadow.fact(key, FactKind.QUICK_PING_SAMPLE, subject, PARSER, payload)

    def read_published(site: str, run_id: str, mr_id: str, mr_role: str):
        # Revalidate one enrolled raw/receipt and the materialized Catalog/fact. No
        # replay, file lock, ledger update, Dynamic read, parser repair or cached result.
        scope = origin.scope
        if site != scope.site_alias or any(asked and asked != actual for asked, actual in (
            (run_id, scope.run_id), (mr_id, scope.mr_id), (mr_role, scope.address_role),
        )):
            raise ValueError("request does not match enrolled Quick Ping scope")
        check_run()
        raw = origin.raw
        item = inspect_single_published(sink, key, raw, archive_pin.ordered_receipts_sha256)
        if (shadow.locate(key) != (
            raw.sha256, raw.byte_length, env.capture_format.value, PROFILE, env.role.value, env.metadata_sha256,
        )):
            raise ValueError("Quick Ping observation no longer has its trusted evidence")
        fact = shadow.find_fact(key, FactKind.QUICK_PING_SAMPLE, subject, PARSER)
        if fact is None or json.dumps(fact, sort_keys=True) != json.dumps(parse(item.received), sort_keys=True):
            raise ValueError("Quick Ping History does not match the enrolled sample")
        return PublishedQuickPing(key, origin.scope, origin.host_received_ns, fact)

    return ReplayPorts(key.stream, load, parse, project), read_published


def sample_fact(item, origin, env, stamp, timeout):
    if (item.key != env.key or item.capture.role != env.role or item.capture.format != env.capture_format
            or item.selector != _SELECTOR or item.attempt != 1
            or item.host_received_ns != origin.host_received_ns):
        raise ValueError("Quick Ping receipt no longer matches capture evidence")
    sample = _sample(item.capture.payload, origin.scope.target_ip, stamp, timeout)
    if sample is None:
        raise ValueError("unsupported process output; not a Ping sample")
    # Do not duplicate raw JSON nor infer device status, source clock, or device identity.
    return dict(
        host_read_time=sample.ts, target=sample.target, fping_sequence=sample.seq,
        ok=sample.ok, rtt_ms=sample.rtt_ms, timeout_ms=sample.timeout_ms, size=sample.size,
        error=sample.error, backend=sample.backend, raw_type=sample.raw_type,
        mr_id=origin.scope.mr_id, address_role=env.role.value, device_time=None,
        raw_sha256=origin.raw.sha256, capture_witness_sha256=env.metadata_sha256,
    )
