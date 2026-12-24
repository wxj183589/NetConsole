"""Publish one separately approved V1 import segment into existing Syslog Facts.

No listener, capture run, collection task, or current Static matching is used.
The pilot requires an already held target lease and independently provisioned
empty Raw slots. It does not grant a destination lease or install a route.
"""

from __future__ import annotations

import json
import re
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from hashlib import sha256
from ipaddress import ip_address

from netconsole.application.rail_transit.v2_legacy_wmesh_conversion import (
    _EVENT_TYPES,
    LegacyWmeshCandidate,
    _receive_ns,
    require_legacy_wmesh_site_id,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import (
    _pin_raw_object,
    _publish_approved_empty_pair,
)
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.repositories.v2_persistent_syslog_facts import (
    _publish_verified_syslog_facts,
    _read_verified_syslog_facts,
    read_native_syslog_high_water,
)
from netconsole.services.local_network_services.syslog_facts_parser import (
    PARSER,
    _payload_fields,
)
from netconsole.services.local_network_services.v2_syslog_radio_event import (
    SyslogRadioEvent,
    classify_verified_syslog_radio_event,
)

ORIGIN = "LEGACY_WMESH_CONVERSION"
_KIND = "netconsole-v2-legacy-wmesh-import-segment"
_APPROVAL_KIND = "netconsole-v2-legacy-wmesh-history-approval"
_MAX_APPROVAL = 2048
_MAX_RAW = 1024 * 1024
_MAX_RECEIPT = 64 * 1024
_MAX_RECORDS = 64
_ROW_FIELDS = {
    "legacy_event_id", "raw_relative_path", "raw_line_number", "raw_file_sha256", "raw_line_sha256",
    "event_type", "payload_sha256", "size", "receive_time", "source_ip", "source_port", "transport",
}


def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _digest(value, width=64) -> bool:
    return type(value) is str and re.fullmatch(rf"[a-f0-9]{{{width}}}", value) is not None


@dataclass(frozen=True, slots=True)
class LegacyWmeshHistoryGrant:
    """Independent target and exact reviewed receipt, held by the import owner."""

    source_site: str
    target_site: int
    run_id: int
    volume_id: str
    root_file_id: str
    history_file_id: str
    raw_layer_id: str
    run_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    approved_receipt_sha256: str

    def __post_init__(self):
        require_legacy_wmesh_site_id(self.source_site)
        require_id(self.target_site)
        require_id(self.run_id)
        identities = (self.root_file_id, self.history_file_id, self.raw_layer_id,
                      self.run_directory_id, self.raw_file_id, self.receipt_file_id)
        if (not _digest(self.volume_id, 16) or not _digest(self.approved_receipt_sha256)
                or any(not _digest(item, 32) for item in identities) or len(set(identities)) != len(identities)):
            raise ValueError("separate legacy WMESH source, target, and native file identities required")


@dataclass(frozen=True, slots=True)
class LegacyWmeshImportReadback:
    rows: tuple[tuple, ...]
    radio_events: tuple[SyslogRadioEvent, ...]
    payloads: tuple[bytes, ...]
    origin: str = ORIGIN


def legacy_wmesh_approval_name(site_id: int, run_id: int) -> str:
    return f"legacy-wmesh-site-{require_id(site_id)}-run-{require_id(run_id)}.proof"


def encode_legacy_wmesh_control_approval(location, grant: LegacyWmeshHistoryGrant) -> bytes:
    """Prepare the exact proof for a separate operator-controlled publication."""
    from netconsole.storage.v2_catalog_operator_receipt import (
        TrustedCatalogReceiptLocation,
    )
    if type(location) is not TrustedCatalogReceiptLocation or type(grant) is not LegacyWmeshHistoryGrant:
        raise ValueError("separately pinned CONTROL and legacy WMESH grant required")
    fields = asdict(grant)
    fields.update(target_site=encode_id(grant.target_site), run_id=encode_id(grant.run_id))
    return _json({"kind": _APPROVAL_KIND, "schema": 1, "control_volume_id": location.volume_id,
                  "control_file_id": location.file_id, "grant": fields})


def read_legacy_wmesh_control_approval(control, location, held, *, site_id, run_id, history_id, raw_layer_id):
    """Read only the fixed independently approved proof; absence permits native proof checks."""
    if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
        raise PermissionError("legacy WMESH approval CONTROL identity changed")
    path = location.directory / legacy_wmesh_approval_name(site_id, run_id)
    try:
        handle, file_id = _pin_raw_object(control, path, held)
    except FileNotFoundError as error:
        if getattr(error, "winerror", None) not in (None, 2):
            raise
        return None
    body = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _MAX_APPROVAL))
    value = json.loads(body)
    if type(value) is not dict or type(value.get("grant")) is not dict:
        raise ValueError("invalid legacy WMESH CONTROL approval")
    fields = value["grant"].copy()
    for key in ("target_site", "run_id"):
        fields[key] = decode_id(fields.get(key))
    try:
        grant = LegacyWmeshHistoryGrant(**fields)
    except TypeError as exc:
        raise ValueError("invalid legacy WMESH approval fields") from exc
    if (encode_legacy_wmesh_control_approval(location, grant) != body
            or (grant.target_site, grant.run_id, grant.history_file_id, grant.raw_layer_id)
            != (site_id, run_id, history_id, raw_layer_id)
            or file_id == control.file_id or (control.volume_id == grant.volume_id and file_id in {
                grant.root_file_id, grant.history_file_id, grant.raw_layer_id,
                grant.run_directory_id, grant.raw_file_id, grant.receipt_file_id,
            })):
        raise PermissionError("legacy WMESH approval differs from the selected site or pinned stores")
    return grant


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


def _verify(raw, receipt, source_site, target_site, run_id, digest) -> LegacyWmeshImportReadback:
    if (type(raw) is not bytes or not 0 < len(raw) <= _MAX_RAW or type(receipt) is not bytes
            or not 0 < len(receipt) <= _MAX_RECEIPT or sha256(receipt).hexdigest() != digest):
        raise ValueError("legacy WMESH output differs from its independently approved digest")
    value = json.loads(receipt)
    header = {"kind": _KIND, "schema": 1, "source_site": source_site, "target_site": str(target_site),
              "run_id": str(run_id), "raw_sha256": sha256(raw).hexdigest()}
    if (type(value) is not dict or set(value) != {*header, "records"} or type(value["schema"]) is not int
            or _json(value) != receipt or any(value[key] != expected for key, expected in header.items())
            or type(value["records"]) is not list or not 1 <= len(value["records"]) <= _MAX_RECORDS):
        raise ValueError("legacy WMESH receipt source, target, or Raw differs")
    offset = 0
    rows, events, payloads = [], [], []
    ids, locators = set(), set()
    for sequence, item in enumerate(value["records"], 1):
        if type(item) is not dict or set(item) != _ROW_FIELDS:
            raise ValueError("legacy WMESH receipt fields differ")
        event_id, number, size = (require_id(item[key]) for key in ("legacy_event_id", "raw_line_number", "size"))
        path, ip, port, transport = (item[key] for key in ("raw_relative_path", "source_ip", "source_port", "transport"))
        if (type(path) is not str or not 1 <= len(path) <= 1024 or not path.startswith("active/")
                or not path.endswith(".ndjson") or any(part in ("", ".", "..") for part in path.split("/"))
                or "\\" in path or ":" in path or type(ip) is not str or "%" in ip or len(ip) > 64
                or type(port) is not int or not 1 <= port <= 65535 or transport not in ("UDP", "TCP")
                or any(not _digest(item[key]) for key in ("raw_file_sha256", "raw_line_sha256", "payload_sha256"))
                or event_id in ids or (path, number) in locators or item["event_type"] not in _EVENT_TYPES):
            raise ValueError("legacy WMESH receipt contains invalid or repeated provenance")
        ids.add(event_id)
        locators.add((path, number))
        canonical_ip = str(ip_address(ip))
        received_ns = _receive_ns(item["receive_time"])
        payload = raw[offset:offset + size]
        offset += size
        if len(payload) != size or sha256(payload).hexdigest() != item["payload_sha256"]:
            raise ValueError("legacy WMESH raw payload differs")
        fields = _payload_fields(payload)
        event = classify_verified_syslog_radio_event(payload, parsed=True)
        if event.family != "WMESH" or event.event_type != item["event_type"]:
            raise ValueError("legacy WMESH receipt event differs from original payload")
        rows.append((run_id, run_id, sequence, run_id, 1, transport, canonical_ip, port, received_ns, size,
                     item["payload_sha256"], digest, PARSER, "PARSED", fields["format"], fields["priority"],
                     fields["message"], fields["reported_time_text"], None, None, None, "UNMAPPED"))
        events.append(event)
        payloads.append(payload)
    if offset != len(raw):
        raise ValueError("legacy WMESH receipt leaves unreferenced Raw bytes")
    return LegacyWmeshImportReadback(tuple(rows), tuple(events), tuple(payloads))


def _pin_target(site, root, held, grant, *, writer):
    if (type(grant) is not LegacyWmeshHistoryGrant or not site.active()
            or (site.site_id, root.volume_id, root.file_id) != (grant.target_site, grant.volume_id, grant.root_file_id)):
        raise PermissionError("legacy WMESH target lease differs from independent approval")
    raw = site.directory / "raw"
    history = site.directory / "history.sqlite3"
    if _pin_raw_object(root, raw, held, directory=True)[1] != grant.raw_layer_id:
        raise PermissionError("legacy WMESH Raw layer differs from target approval")
    syslog = raw / "syslog"
    _pin_raw_object(root, syslog, held, directory=True)
    run = syslog / f"run-{grant.run_id}-session-{grant.run_id}-stream-{grant.run_id}"
    if _pin_raw_object(root, run, held, directory=True)[1] != grant.run_directory_id:
        raise PermissionError("legacy WMESH run directory differs from target approval")
    handle, identity = root.api.open_checked(history, held, directory=False, read_control=True,
                                            pinned_index=writer, snapshot_reader=not writer)
    root.acl.check(handle, protected=False)
    if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != grant.history_file_id:
        raise PermissionError("legacy WMESH History differs from target approval")
    return run, history


def _read_pair(root, run, held, grant):
    bodies = []
    for suffix, expected, limit in (("raw", grant.raw_file_id, _MAX_RAW), ("receipt", grant.receipt_file_id, _MAX_RECEIPT)):
        handle, file_id = _pin_raw_object(root, run / f"1.{suffix}", held)
        if file_id != expected:
            raise PermissionError("legacy WMESH Raw pair differs from approved file identities")
        bodies.append(root.api.read_snapshot(handle, root.api.snapshot_length(handle, limit)))
    return tuple(bodies)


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


def read_held_legacy_wmesh_segment(site, root, grant) -> LegacyWmeshImportReadback:
    """Cold read after explicit independent import provenance selection."""
    with ExitStack() as held:
        run, _ = _pin_target(site, root, held, grant, writer=False)
        raw, receipt = _read_pair(root, run, held, grant)
        projected = _verify(raw, receipt, grant.source_site, grant.target_site, grant.run_id, grant.approved_receipt_sha256)
        if _read_verified_syslog_facts(site, tuple(row[:-3] for row in projected.rows)) != projected.rows or not site.active():
            raise ValueError("legacy WMESH History differs from the approved unassociated projection")
        return projected
