"""Prepare and publish one approved WMESH import segment in an isolated TEST site."""

from __future__ import annotations

from contextlib import ExitStack
from hashlib import sha256

from netconsole.application.rail_transit.v2_imported_wmesh_history import (
    _KIND,
    _MAX_RAW,
    _MAX_RECEIPT,
    _MAX_RECORDS,
    LegacyWmeshHistoryGrant,
    LegacyWmeshImportReadback,
    _json,
    _pin_target,
    _read_pair,
    _receive_ns,
    _verify,
    require_legacy_wmesh_site_id,
)
from netconsole.application.rail_transit.v2_legacy_wmesh_conversion import LegacyWmeshCandidate
from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_syslog_facts import (
    _publish_verified_syslog_facts,
    _read_verified_syslog_facts,
    read_native_syslog_high_water,
)


def encode_legacy_wmesh_segment(candidates: tuple[LegacyWmeshCandidate, ...], *, source_site: str,
                               target_site: int, run_id: int) -> tuple[bytes, bytes]:
    """Prepare bounded Raw bytes and a receipt for independent approval."""
    require_legacy_wmesh_site_id(source_site)
    require_id(target_site)
    require_id(run_id)
    if (type(candidates) is not tuple or not 1 <= len(candidates) <= _MAX_RECORDS
            or any(type(item) is not LegacyWmeshCandidate or item.legacy_site_id != source_site
                   or _receive_ns(item.original_receive_time) != item.received_ns for item in candidates)
            or sum(len(item.payload) for item in candidates) > _MAX_RAW):
        raise ValueError("legacy WMESH segment must contain bounded evidence from one source site")
    raw = b"".join(item.payload for item in candidates)
    receipt = _json({
        "kind": _KIND, "schema": 1, "source_site": source_site, "target_site": str(target_site),
        "run_id": str(run_id), "raw_sha256": sha256(raw).hexdigest(), "records": [{
            "legacy_event_id": item.legacy_event_id, "raw_relative_path": item.raw_relative_path,
            "raw_line_number": item.raw_line_number, "raw_file_sha256": item.raw_file_sha256,
            "raw_line_sha256": item.raw_line_sha256, "event_type": item.radio_event.event_type,
            "payload_sha256": item.payload_sha256, "size": len(item.payload),
            "receive_time": item.original_receive_time, "source_ip": item.source_ip,
            "source_port": item.source_port, "transport": item.transport,
        } for item in candidates],
    })
    _verify(raw, receipt, source_site, target_site, run_id, sha256(receipt).hexdigest())
    return raw, receipt


def publish_held_legacy_wmesh_segment(site, root, grant, *, raw: bytes, receipt: bytes) -> LegacyWmeshImportReadback:
    """Commit an exact approved segment in a stopped Workspace TEST target."""
    test_runs = repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
    if (type(grant) is not LegacyWmeshHistoryGrant or site.runtime_shared or runtime_mode() is not RuntimeMode.TEST
            or not site.directory.is_relative_to(test_runs) or len(site.directory.relative_to(test_runs).parts) < 3):
        raise PermissionError("legacy WMESH pilot publication requires a stopped isolated TEST target and separate approval")
    projected = _verify(raw, receipt, grant.source_site, grant.target_site, grant.run_id, grant.approved_receipt_sha256)
    base = tuple(row[:-3] for row in projected.rows)
    with ExitStack() as target_pins:
        run, history = _pin_target(site, root, target_pins, grant, writer=True)
        with ExitStack() as preflight:
            existing = _read_pair(root, run, preflight, grant)
        committed = _read_verified_syslog_facts(site, base, required=False)
        if existing == (b"", b""):
            if committed or read_native_syslog_high_water(site) >= grant.run_id:
                raise PermissionError("legacy WMESH scope is already occupied")
            _publish_approved_empty_pair(root, run, sequence=1, raw_file_id=grant.raw_file_id,
                                         receipt_file_id=grant.receipt_file_id, payload=raw, receipt=receipt,
                                         payload_limit=_MAX_RAW, receipt_limit=_MAX_RECEIPT)
        elif existing != (raw, receipt):
            raise ValueError("legacy WMESH Raw is occupied or incomplete; retain evidence")
        elif not committed and read_native_syslog_high_water(site) >= grant.run_id:
            raise PermissionError("legacy WMESH scope is already occupied")
        if committed and committed != projected.rows:
            raise ValueError("legacy WMESH committed mapping differs; retain evidence")
        if _read_pair(root, run, target_pins, grant) != (raw, receipt):
            raise ValueError("legacy WMESH flushed Raw pair differs")
        if not site.active():
            raise PermissionError("legacy WMESH target lease ended")
        if not committed:
            _publish_verified_syslog_facts(site, history, base, mapped_rows=projected.rows)
        return projected
