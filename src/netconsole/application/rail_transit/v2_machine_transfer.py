"""Integer-only V2 machine resource and collection-result transfer.

This is deliberately separate from the retired site-package path.  A package
contains only a bounded Static resource delta and already-collected Raw/Facts;
the receiver creates its own local Tasks/History IDs and keeps an explicit
source-generation binding for every incoming local device number.
"""

from __future__ import annotations

from contextlib import closing, ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, admit_collection_task, finish_collection_task, transition_collection_task,
    read_collection_raw_evidence, read_collection_task,
)
from netconsole.repositories.v2_integer_foundation import _verify_collection_schema
from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot
from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot
from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp, _qualify as _qualify_lldp

MAX_TRANSFER_BYTES = 16 * 1024 * 1024
MAX_RESOURCES = 2_000
MAX_FACTS = 2_000
MAX_RAW_BYTES = 4 * 1024 * 1024
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_KINDS = frozenset({"switch", "ac", "fit_ap", "mr", "other"})
_BASE_RETURN_OPERATIONS = frozenset({"AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY"})
_LLDP_RETURN_OPERATIONS = frozenset({"SWITCH_LLDP"})
_OPTICAL_RETURN_OPERATIONS = frozenset({"FIT_AP_OPTICAL"})
_HEARTBEAT_RETURN_OPERATIONS = frozenset({"HEARTBEAT"})
_RECEIPT_RETURN_OPERATIONS = _LLDP_RETURN_OPERATIONS | _OPTICAL_RETURN_OPERATIONS | _HEARTBEAT_RETURN_OPERATIONS
_OPERATIONS = _BASE_RETURN_OPERATIONS | _RECEIPT_RETURN_OPERATIONS
_RETURN_OPERATIONS = {
    "AC_FIT_AP_RESOURCES": ("fit_ap_resource_facts", "ac_id", "resources_json", "ac_fit_ap_resources", "ac-fit-ap-resources"),
    "SWITCH_PORT_INVENTORY": ("switch_port_facts", "device_id", "ports_json", "switch_port_inventory", "switch-port-inventory"),
    "SWITCH_LLDP": (None, "device_id", None, "switch_lldp", "switch-lldp"),
    "FIT_AP_OPTICAL": (None, "device_id", None, "fit_ap_optical", "fit-ap-optical"),
    "HEARTBEAT": (None, "device_id", None, "heartbeat", "heartbeat-timed-output"),
}
_MAX_EXPORT_TASK_LEDGER = 100_000
_MANIFEST_KEYS = frozenset({
    "kind", "schema", "site_id", "source_id", "generation_id", "base_revision", "revision",
    "resource_count", "fact_count",
})
_RESOURCE_KEYS = frozenset({
    "op", "local_id", "expected_revision", "name", "kind", "org_id", "primary_address",
    "backup_address", "controller_local_id", "ports",
})
_FACT_KEYS = frozenset({
    "remote_task_id", "remote_session_id", "operation", "device_local_id", "address", "role",
    "observed_at_ns", "items", "raw_member", "raw_sha256",
})


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _positive(value: object, label: str) -> int:
    try:
        return require_id(value)
    except ValueError:
        raise ValueError(f"{label} must be a positive integer") from None


def _optional_id(value: object, label: str) -> int | None:
    if value is None:
        return None
    return _positive(value, label)


def _address(value: object, label: str) -> str | None:
    if value is None:
        return None
    if type(value) is not str or not value.strip() or "%" in value or len(value) > 45:
        raise ValueError(f"{label} must be a concrete IP address")
    from ipaddress import ip_address
    try:
        return str(ip_address(value.strip()))
    except ValueError:
        raise ValueError(f"{label} must be a concrete IP address") from None


def _reject_uuid_fields(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if "uuid" in str(key).casefold():
                raise ValueError("V2 machine transfer cannot contain UUID identity fields")
            _reject_uuid_fields(item)
    elif isinstance(value, list):
        for item in value:
            _reject_uuid_fields(item)


def _safe_member(name: object) -> str:
    if type(name) is not str or not name or "\\" in name:
        raise ValueError("invalid machine transfer member")
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or path.name != name.split("/")[-1] or name.startswith("./"):
        raise ValueError("invalid machine transfer member path")
    return name


def _zip_info(name: str) -> ZipInfo:
    info = ZipInfo(name)
    info.create_system = 3
    return info


def _normalize_resource(item: object) -> dict[str, object]:
    if type(item) is not dict or set(item) != _RESOURCE_KEYS:
        raise ValueError("invalid V2 machine resource change")
    _reject_uuid_fields(item)
    op = item["op"]
    if op not in {"upsert", "retire"}:
        raise ValueError("invalid V2 machine resource operation")
    local_id = _positive(item["local_id"], "resource local_id")
    expected = item["expected_revision"]
    if type(expected) is not int or expected < 0:
        raise ValueError("invalid resource expected revision")
    if op == "retire":
        if any(item[key] is not None for key in ("name", "kind", "org_id", "primary_address", "backup_address", "controller_local_id")) or item["ports"] != []:
            raise ValueError("retire resource must not carry mutable fields")
        return {**item, "local_id": local_id, "expected_revision": expected}
    name = item["name"]
    if type(name) is not str or not 1 <= len(name.strip()) <= 255 or "\0" in name:
        raise ValueError("invalid resource name")
    kind = item["kind"]
    if kind not in _KINDS:
        raise ValueError("invalid resource kind")
    ports = item["ports"]
    if type(ports) is not list or len(ports) > 512 or any(type(port) is not str or not 1 <= len(port.strip()) <= 255 or "\0" in port for port in ports):
        raise ValueError("invalid resource ports")
    return {
        **item, "local_id": local_id, "expected_revision": expected, "name": name.strip(), "kind": kind,
        "org_id": _optional_id(item["org_id"], "resource org_id"),
        "primary_address": _address(item["primary_address"], "resource primary_address"),
        "backup_address": _address(item["backup_address"], "resource backup_address"),
        "controller_local_id": _optional_id(item["controller_local_id"], "resource controller_local_id"),
        "ports": [port.strip() for port in ports],
    }


def _normalize_fact(item: object) -> dict[str, object]:
    if type(item) is not dict:
        raise ValueError("invalid V2 machine collection result")
    receipt_bound = item.get("operation") in _RECEIPT_RETURN_OPERATIONS
    extra = {"source_receipt", "source_receipt_sha256", "terminal_at_ns"} if receipt_bound else set()
    if item.keys() != _FACT_KEYS | extra:
        raise ValueError("invalid V2 machine collection result")
    _reject_uuid_fields(item)
    operation = item["operation"]
    if operation not in _OPERATIONS:
        raise ValueError("unsupported V2 returned collection operation")
    role = item["role"]
    if role not in {"PRIMARY", "BACKUP"}:
        raise ValueError("invalid returned collection role")
    raw_member = _safe_member(item["raw_member"])
    if not raw_member.startswith("raw/") or not raw_member.endswith(".bin"):
        raise ValueError("returned Raw member must be under raw/")
    raw_sha = item["raw_sha256"]
    if type(raw_sha) is not str or _HEX64.fullmatch(raw_sha) is None:
        raise ValueError("returned Raw SHA-256 is required")
    items = item["items"]
    if type(items) is not list or len(items) > MAX_RESOURCES or any(type(row) is not dict for row in items):
        raise ValueError("returned facts must be a bounded list of objects")
    if receipt_bound and (
        type(item["source_receipt"]) is not str or not 1 <= len(item["source_receipt"].encode("ascii")) <= 4096
        or sha256(item["source_receipt"].encode("ascii")).hexdigest() != item["source_receipt_sha256"]
        or not _HEX64.fullmatch(item["source_receipt_sha256"] or "")
    ):
        raise ValueError("returned collection requires exact source receipt")
    if receipt_bound:
        _positive(item["terminal_at_ns"], "collection terminal timestamp")
    return {
        **item,
        "remote_task_id": _positive(item["remote_task_id"], "remote task_id"),
        "remote_session_id": _positive(item["remote_session_id"], "remote session_id"),
        "device_local_id": _positive(item["device_local_id"], "fact device_local_id"),
        "address": _address(item["address"], "fact address"),
        "observed_at_ns": _positive(item["observed_at_ns"], "fact observed_at_ns"),
        "items": items,
        "raw_member": raw_member,
        "raw_sha256": raw_sha,
    }


def _return_task_ids(task_ids: object) -> set[int]:
    if type(task_ids) not in (list, set, tuple) or len(task_ids) > _MAX_EXPORT_TASK_LEDGER:
        raise ValueError("machine return exported task ledger exceeds bound")
    result = {_positive(value, "exported task_id") for value in task_ids}
    if len(result) != len(task_ids):
        raise ValueError("machine return exported tasks contain duplicate identities")
    return result


@contextmanager
def native_machine_return_raw_reader(site, *, root_volume_id: str, root_file_id: str):
    """Read each exact native Raw pair under the independently enrolled root."""
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

    with pin_persistent_windows_root(site.root) as root:
        if (root.volume_id, root.file_id) != (root_volume_id, root_file_id):
            raise ValueError("machine return root differs from approved Catalog root")

        def read(item: CollectionHistoryItem) -> tuple[bytes, bytes]:
            path = site.directory / "raw" / item.raw_locator
            receipt = path.with_suffix(".receipt")
            with ExitStack() as held:
                for folder in (site.directory, path.parent.parent.parent, path.parent.parent, path.parent):
                    _pin_raw_object(root, folder, held, directory=True)
                raw_handle, raw_id = _pin_raw_object(root, path, held)
                receipt_handle, receipt_id = _pin_raw_object(root, receipt, held)
                if (raw_id, receipt_id) != (item.raw_file_id, item.receipt_file_id):
                    raise ValueError("machine return Raw native identity differs")
                return (
                    root.api.read_snapshot(raw_handle, root.api.snapshot_length(raw_handle, MAX_RAW_BYTES)),
                    root.api.read_snapshot(receipt_handle, root.api.snapshot_length(receipt_handle, 4096)),
                )

        yield read


def _verified_return_lldp(fact, payload: bytes, *, site_id: int, source_id: int, generation_id: int):
    """Reproduce immutable reported neighbors from exact native Raw and receipt.

    The original collector-local number is retained as source provenance. The
    package resource identity is the sender's local Static device ID and is
    mapped independently at the receiver, never assumed equal to a host ID.
    """
    from netconsole.application.rail_transit.v2_integer_trackside_switch import (
        IntegerTracksideSwitchRequest, _verified_lldp_list_reply,
    )
    from netconsole.application.rail_transit.v2_persistent_switch_lldp import _switch_lldp_receipt

    receipt = fact["source_receipt"].encode("ascii")
    metadata = json.loads(receipt)
    if type(metadata) is not dict or type(metadata.get("request")) is not dict:
        raise ValueError("returned LLDP source receipt has no integer scope")
    try:
        request = IntegerTracksideSwitchRequest(**metadata["request"])
    except TypeError:
        raise ValueError("returned LLDP source receipt has invalid scope") from None
    if (
        request.site_id != site_id or request.source_id != source_id or request.generation_id != generation_id
        or request.device_id != fact["device_local_id"] or request.role != fact["role"]
        or sha256(payload).hexdigest() != fact["raw_sha256"]
        or receipt != _switch_lldp_receipt(
            request, fact["address"], fact["remote_session_id"], payload, fact["observed_at_ns"],
        )
    ):
        raise ValueError("returned LLDP source receipt does not bind exact Raw and integer scope")
    rows = list(_verified_lldp_list_reply(payload.decode("utf-8")))
    if len(rows) > 1000 or len(_canonical(rows)) > 1024 * 1024:
        raise ValueError("returned LLDP reported neighbors exceed bound")
    if rows != fact["items"]:
        raise ValueError("returned LLDP facts differ from verified Raw")
    return request, rows


def _optical_return_rows(payload):
    from netconsole.application.rail_transit.v2_persistent_fit_ap import _fit_ap_optical_rows
    from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _power

    rows = [{"interface": row["optical_interface_normalized"], "rx_dbm": _power(row["rx_power"]),
             "tx_dbm": _power(row["tx_power"])} for row in _fit_ap_optical_rows(payload)]
    if len(rows) > 128 or any(not 1 <= len(row["interface"]) <= 80 for row in rows):
        raise ValueError("returned FIT-AP optical facts exceed native bounds")
    return rows


def _verified_return_optical(fact, payload, *, site_id, source_id, generation_id):
    from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture
    from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _fit_ap_optical_receipt
    from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest

    receipt = fact["source_receipt"].encode("ascii")
    try:
        metadata = json.loads(receipt)
        capture_meta = dict(metadata["capture"])
        request_meta = dict(capture_meta.pop("target"))
        for key in ("controller", "target"):
            request_meta[key] = SourceDeviceKey(**request_meta[key])
        request = IntegerFitApRequest(**request_meta)
        capture = FitApOpticalCapture(target=request, **capture_meta)
    except (KeyError, TypeError, ValueError):
        raise ValueError("returned optical source receipt has invalid scope") from None
    if (
        request.site_id != site_id or (request.target.source_id, request.target.generation_id) != (source_id, generation_id)
        or request.fit_ap_id != fact["device_local_id"] or request.role != fact["role"]
        or capture.session_id != fact["remote_session_id"]
        or sha256(payload).hexdigest() != fact["raw_sha256"]
        or receipt != _fit_ap_optical_receipt(capture, fact["address"], payload, fact["observed_at_ns"])
    ):
        raise ValueError("returned optical receipt does not bind exact Raw and integer scope")
    rows = _optical_return_rows(payload)
    if rows != fact["items"]:
        raise ValueError("returned optical facts differ from verified Raw")
    return request, rows


def _publish_return_optical(site, *, target, controller, address_id, source_id, generation_id, stamp, receipt_sha, items):
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical, _qualify, _READ

    with closing(site._open("static")) as db:
        identity = db.execute(
            "SELECT kind,retired FROM devices WHERE device_id=?", (target,),
        ).fetchone()
        ac = db.execute("SELECT kind,retired FROM devices WHERE device_id=?", (controller,)).fetchone()
        relation = db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (target,)).fetchone()
        generation = db.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?", (source_id,)).fetchone()
    if identity is None or identity[0] != "fit_ap" or ac is None or ac[0] != "ac":
        raise ValueError("returned optical host AP/controller identities differ")
    if identity[1] or ac[1] or relation != (controller,) or generation != (generation_id,):
        return len(items)  # History remains valid after retirement or parent/generation change.
    current = []
    with closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id)
        for item in items:
            row = (target, address_id, item["interface"], controller, source_id, generation_id,
                   stamp, item["rx_dbm"], item["tx_dbm"], receipt_sha)
            prior = db.execute(_READ, row[:3]).fetchone()
            if prior is not None and (prior[6] >= stamp or (prior[4] == source_id and prior[5] > generation_id)):
                if not _HEX64.fullmatch(prior[9] or ""):
                    raise ValueError("existing optical Current evidence is invalid")
                continue
            current.append(row)
    if current:
        _publish_verified_fit_ap_optical(site, tuple(current))
    return len(items)


def _publish_return_lldp(site, *, target, address_id, source_id, generation_id, stamp, receipt_sha, items):
    """Retain older immutable History and Raw without overwriting newer Current."""
    with closing(site._open("static")) as db:
        identity = db.execute(
            "SELECT d.kind,d.retired FROM devices d JOIN management_addresses a USING(device_id) "
            "WHERE d.device_id=? AND a.address_id=? AND EXISTS "
            "(SELECT 1 FROM source_device_bindings b WHERE b.device_id=d.device_id AND b.source_id=? AND b.generation_id=?)",
            (target, address_id, source_id, generation_id),
        ).fetchone()
        current_generation = db.execute(
            "SELECT max(generation_id) FROM source_generations WHERE source_id=?", (source_id,),
        ).fetchone()
    if identity is None or identity[0] != "switch":
        raise ValueError("returned LLDP host device/source identity differs")
    if identity[1] or current_generation != (generation_id,):
        return len(items)  # Preserve historical evidence; never revive or downgrade Current.
    with closing(site._open("dynamic")) as db:
        _qualify_lldp(db, site.site_id)
        prior = db.execute(
            "SELECT source_id,generation_id,observed_at_ns,evidence FROM switch_lldp_current WHERE device_id=? AND address_id=?",
            (target, address_id),
        ).fetchone()
        if prior is not None and (
            prior[2] >= stamp or (prior[0] == source_id and prior[1] > generation_id)
        ):
            if not _HEX64.fullmatch(prior[3] or ""):
                raise ValueError("existing switch LLDP Current evidence is invalid")
            return len(items)
    _publish_verified_switch_lldp(site, (
        target, address_id, source_id, generation_id, stamp, receipt_sha,
        json.dumps(items, ensure_ascii=True, sort_keys=True, separators=(",", ":")),
    ))
    return len(items)


def _verified_return_heartbeat(fact, payload, *, site_id, source_id, generation_id):
    """Reproject the original immutable, time-stamped source receipt."""
    from types import SimpleNamespace
    from netconsole.application.rail_transit.v2_persistent_heartbeat import _receipt, _project
    from netconsole.core.v2_history_index_scope import history_epoch_millis
    receipt = fact["source_receipt"].encode("ascii")
    metadata = json.loads(receipt)
    if type(metadata) is not dict or type(metadata.get("scope")) is not list or len(metadata["scope"]) != 9:
        raise ValueError("returned Heartbeat source receipt has invalid scope")
    scope = tuple(metadata["scope"])
    for key in scope[:7]:
        require_id(key)
    if (scope[2:6] != (site_id,source_id,generation_id,fact["device_local_id"])
            or scope[7:] != (fact["role"],fact["address"])):
        raise ValueError("returned Heartbeat source identity differs")
    stamp, timeout = metadata.get("received_at"), metadata.get("timeout_ms")
    if history_epoch_millis(stamp)*1_000_000 != fact["observed_at_ns"] or fact["terminal_at_ns"] < fact["observed_at_ns"]:
        raise ValueError("returned Heartbeat receive/terminal clock differs")
    slot = SimpleNamespace(scope=lambda:scope,target=scope[8])
    canonical, seal = _receipt(slot,payload,stamp,timeout)
    if canonical != receipt or seal.raw_sha256 != fact["raw_sha256"]:
        raise ValueError("returned Heartbeat receipt does not bind exact original Raw")
    row = _project(slot,payload,stamp,timeout,seal)
    if row is None or fact["items"] != [_heartbeat_return_item(row)]:
        raise ValueError("returned Heartbeat Facts differ from verified Raw")
    return row


def _heartbeat_return_item(row):
    return dict(zip(("received_at","probe_sequence","outcome","rtt_ms","timeout_ms"),row[9:14],strict=True))


def _next_heartbeat_return_session(host):
    """Allocate an unused local session/run identity above both durable ranges."""
    from netconsole.repositories.v2_persistent_heartbeat_facts import read_native_heartbeat_high_water
    high = read_native_heartbeat_high_water(host)
    with closing(host._open("tasks")) as db:
        high = max(high,db.execute("SELECT COALESCE(MAX(session_id),0) FROM sessions").fetchone()[0])
        previous = db.execute("SELECT seq FROM sqlite_sequence WHERE name='sessions'").fetchone()
        if previous is not None:
            high = max(high, previous[0])
    capture = host.directory/"raw"/"heartbeat"
    if capture.exists():
        if capture.resolve() != capture.absolute() or not capture.is_dir():
            raise ValueError("Heartbeat native Raw range is redirected")
        for path in capture.iterdir():
            match = re.fullmatch(r"run-([1-9][0-9]*)",path.name)
            if match:
                high = max(high,require_id(int(match[1])))
    return require_id(high+1)


def _host_heartbeat_row(host, fact, payload, *, session, target, address_id, source_id, generation_id, receipt_sha):
    source = _verified_return_heartbeat(fact,payload,site_id=host.site_id,source_id=source_id,generation_id=generation_id)
    # Imported run identity is local, sequence=1 for this one returned
    # independently terminal slot. Source run/slot and address identity stay
    # intact in the original receipt; never claim these were captured here.
    return (session,1,host.site_id,source_id,generation_id,target,address_id, source[7],source[8],
            *source[9:14],receipt_sha)


def capture_machine_return_facts(
    site, *, source_id: int, generation_id: int, exported_task_ids: object,
    read_raw_pair, operations: frozenset[str] = _BASE_RETURN_OPERATIONS,
) -> tuple[list[dict[str, object]], dict[str, bytes], set[int]]:
    """Select bounded, unexported native AC/port results with exact terminal evidence.

    The caller holds independent source/destination authority and supplies its
    native Raw reader. No query starts collection, edits data, or falls back to
    a Current snapshot. Imported machine-transfer Raw is not exported again.
    """
    source_id, generation_id = _positive(source_id, "source_id"), _positive(generation_id, "generation_id")
    seen = _return_task_ids(exported_task_ids)
    if not callable(read_raw_pair) or operations not in (_BASE_RETURN_OPERATIONS, _LLDP_RETURN_OPERATIONS, _OPTICAL_RETURN_OPERATIONS, _HEARTBEAT_RETURN_OPERATIONS):
        raise ValueError("machine return requires an exact Raw reader and separately approved operation scope")
    facts: list[dict[str, object]] = []
    raw: dict[str, bytes] = {}
    selected: set[int] = set()
    # Bounded transferred bytes, not an unbounded History list. Leave later
    # terminal results pending; a later invocation has its own explicit grant.
    package_bytes = 0
    with closing(site._open("static")) as static, closing(site._open("history")) as history, closing(site._open("tasks")) as tasks:
        if static.execute(
            "SELECT 1 FROM source_generations WHERE source_id=? AND generation_id=? "
            "AND generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=?)",
            (source_id, generation_id, source_id),
        ).fetchone() is None:
            raise ValueError("machine return source generation is not current")
        _verify_collection_schema(history, "history")
        _verify_collection_schema(tasks, "tasks")
        rows = history.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM collection_history_index WHERE source_id=? AND generation_id=? "
            f"AND operation IN ({','.join('?' for _ in operations)}) AND outcome='OBSERVED' "
            "ORDER BY observed_at_ns,task_id",
            (source_id, generation_id, *sorted(operations)),
        )
        pending = []
        try:
            for row in rows:
                item = CollectionHistoryItem(*row)
                if item.task_id in seen:
                    continue
                if item.raw_locator and item.raw_locator.startswith("machine-transfer/"):
                    continue  # Provenance is another machine; never echo it back.
                pending.append(item)
                if len(pending) >= MAX_FACTS:
                    break
        finally:
            rows.close()
        for item in pending:
            if len(seen) + len(selected) == _MAX_EXPORT_TASK_LEDGER:
                if not facts:
                    raise ValueError("machine return exported task ledger is full")
                break
            table, device_column, field, raw_domain, kind = _RETURN_OPERATIONS[item.operation]
            expected_locator = f"{raw_domain}/session-{item.session_id}/1.raw"
            if item.operation == "HEARTBEAT":
                if re.fullmatch(r"heartbeat/run-[1-9][0-9]{0,18}/[1-9][0-9]{0,18}\.raw", item.raw_locator or "") is None:
                    raise ValueError("machine return Heartbeat Raw locator differs")
                expected_locator = item.raw_locator
            if item.operation == "FIT_AP_OPTICAL":
                # Independently approved optical grants may use any positive
                # sequence; check its exact receipt-bound locator below.
                match = re.fullmatch(rf"{raw_domain}/session-{item.session_id}/([1-9][0-9]{{0,18}})\.raw", item.raw_locator or "")
                if match is None:
                    raise ValueError("machine return optical Raw locator differs")
                expected_locator = item.raw_locator
            if (
                item.site_id != site.site_id or item.raw_locator != expected_locator
                or not _HEX64.fullmatch(item.raw_receipt_sha256 or "")
                or not _HEX32.fullmatch(item.raw_file_id or "")
                or not _HEX32.fullmatch(item.receipt_file_id or "")
            ):
                raise ValueError("machine return native terminal Raw scope differs")
            terminal = tasks.execute(
                "SELECT c.session_id,c.operation,c.source_id,c.generation_id,c.device_id,c.address_id,c.role,"
                "c.completed_at_ns,c.outcome,c.fact_count,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,c.raw_locator,"
                "t.state,s.source_id,s.generation_id "
                "FROM collection_admissions c JOIN tasks t USING(task_id) JOIN sessions s "
                "ON s.session_id=c.session_id AND s.task_id=c.task_id WHERE c.task_id=?", (item.task_id,),
            ).fetchone()
            if terminal != (
                item.session_id,item.operation,source_id,generation_id,item.device_id,item.address_id,item.role,
                item.observed_at_ns,item.outcome,item.fact_count,item.raw_receipt_sha256,item.raw_file_id,
                item.receipt_file_id,item.raw_locator,"COMPLETED",source_id,generation_id,
            ):
                raise ValueError("machine return Tasks and History terminal evidence differ")
            expected_kind = {"AC_FIT_AP_RESOURCES":"ac","FIT_AP_OPTICAL":"fit_ap","HEARTBEAT":None}.get(item.operation,"switch")
            address = static.execute(
                "SELECT address FROM management_addresses a JOIN devices d USING(device_id) "
                "WHERE a.address_id=? AND a.device_id=? AND a.role=? AND d.retired=0 AND (? IS NULL OR d.kind=?)",
                (item.address_id,item.device_id,item.role,expected_kind,expected_kind),
            ).fetchone()
            if address is None:
                raise ValueError("machine return observed device/address cannot be exactly represented")
            payload, receipt = read_raw_pair(item)
            if (
                type(payload) is not bytes or not 1 <= len(payload) <= MAX_RAW_BYTES
                or type(receipt) is not bytes or not 1 <= len(receipt) <= 4096
                or sha256(receipt).hexdigest() != item.raw_receipt_sha256
            ):
                raise ValueError("machine return Raw and receipt evidence differ")
            member = f"raw/{item.task_id}.bin"
            base = {
                "remote_task_id": item.task_id, "remote_session_id": item.session_id,
                "operation": item.operation, "device_local_id": item.device_id, "address": address[0],
                "role": item.role, "observed_at_ns": item.observed_at_ns,
                "raw_member": member, "raw_sha256": sha256(payload).hexdigest(),
            }
            if item.operation == "HEARTBEAT":
                from netconsole.application.rail_transit.v2_persistent_heartbeat import _receipt, _project
                from netconsole.repositories.v2_persistent_heartbeat_facts import read_native_heartbeat_fact
                from netconsole.core.v2_history_index_scope import history_epoch_millis
                from types import SimpleNamespace
                metadata = json.loads(receipt)
                scope = metadata.get("scope") if type(metadata) is dict else None
                if type(scope) is not list or len(scope) != 9:
                    raise ValueError("machine return Heartbeat original scope invalid")
                slot = SimpleNamespace(scope=lambda:tuple(scope),target=scope[8])
                canonical, seal = _receipt(slot,payload,metadata.get("received_at"),metadata.get("timeout_ms"))
                row = _project(slot,payload,metadata["received_at"],metadata["timeout_ms"],seal)
                if (canonical != receipt or row is None or item.fact_count != 1
                        or tuple(scope[2:]) != (site.site_id,source_id,generation_id,item.device_id,item.address_id,item.role,address[0])
                        or item.raw_locator != f"heartbeat/run-{scope[0]}/{scope[1]}.raw"
                        or static.execute("SELECT 1 FROM source_device_bindings WHERE source_id=? AND generation_id=? AND device_id=? LIMIT 1",
                                          (source_id,generation_id,item.device_id)).fetchone() is None):
                    raise ValueError("machine return Heartbeat terminal scope differs")
                read_native_heartbeat_fact(site,row[:2],row)
                returned = _normalize_fact({
                    **base,"observed_at_ns":history_epoch_millis(row[9])*1_000_000,
                    "terminal_at_ns":item.observed_at_ns,"source_receipt":receipt.decode("ascii"),
                    "source_receipt_sha256":item.raw_receipt_sha256,"items":[_heartbeat_return_item(row)],
                })
                _verified_return_heartbeat(returned,payload,site_id=site.site_id,source_id=source_id,generation_id=generation_id)
            elif item.operation == "SWITCH_LLDP":
                from netconsole.application.rail_transit.v2_integer_trackside_switch import _verified_lldp_list_reply
                # Native LLDP History indexes terminal completion, not the
                # capture clock. Retain both clocks and reconstruct from Raw,
                # never from the replaceable Dynamic Current snapshot.
                metadata = json.loads(receipt)
                if type(metadata) is not dict:
                    raise ValueError("returned LLDP source receipt is invalid")
                returned = _normalize_fact({
                    **base, "observed_at_ns": metadata.get("observed_at_ns"),
                    "terminal_at_ns": item.observed_at_ns, "source_receipt": receipt.decode("ascii"),
                    "source_receipt_sha256": item.raw_receipt_sha256,
                    "items": list(_verified_lldp_list_reply(payload.decode("utf-8"))),
                })
                request, rows = _verified_return_lldp(
                    returned, payload, site_id=site.site_id, source_id=source_id, generation_id=generation_id,
                )
                if (
                    len(rows) != item.fact_count or static.execute(
                        "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                        (source_id, generation_id, request.local_device_id),
                    ).fetchone() != (item.device_id,)
                    or request.address_id != item.address_id
                ):
                    raise ValueError("machine return LLDP Facts or local source binding differs")
            elif item.operation == "FIT_AP_OPTICAL":
                metadata = json.loads(receipt)
                if type(metadata) is not dict:
                    raise ValueError("returned optical source receipt is invalid")
                returned = _normalize_fact({
                    **base, "observed_at_ns": metadata.get("observed_at_ns"),
                    "terminal_at_ns": item.observed_at_ns, "source_receipt": receipt.decode("ascii"),
                    "source_receipt_sha256": item.raw_receipt_sha256, "items": _optical_return_rows(payload),
                })
                request, rows = _verified_return_optical(
                    returned, payload, site_id=site.site_id, source_id=source_id, generation_id=generation_id,
                )
                for key, device in ((request.controller, request.ac_id), (request.target, item.device_id)):
                    if static.execute(
                        "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                        (source_id, generation_id, key.local_device_id),
                    ).fetchone() != (device,):
                        raise ValueError("machine return optical local source binding differs")
                if (
                    len(rows) != item.fact_count or request.address_id != item.address_id
                    or item.raw_locator != f"fit_ap_optical/session-{item.session_id}/{json.loads(receipt)['capture']['sequence']}.raw"
                ):
                    raise ValueError("machine return optical Facts or address binding differs")
            else:
                fact = history.execute(
                    f"SELECT session_id,site_id,{device_column},address_id,source_id,generation_id,observed_at_ns,evidence,{field} "
                    f"FROM {table} WHERE task_id=?",
                    (item.task_id,),
                ).fetchone()
                if fact is None or fact[:7] != (
                    item.session_id,site.site_id,item.device_id,item.address_id,source_id,generation_id,item.observed_at_ns,
                ):
                    raise ValueError("machine return immutable Fact binding differs")
                items = json.loads(fact[8])
                if type(items) is not list or len(items) != item.fact_count or base["raw_sha256"] != fact[7]:
                    raise ValueError("machine return immutable Fact count or Raw digest differs")
                capture = {
                    "site_id": site.site_id, "source_id": source_id, "generation_id": generation_id,
                    device_column: item.device_id, "address_id": item.address_id, "approved_address": address[0],
                }
                if item.operation == "AC_FIT_AP_RESOURCES":
                    capture["role"] = item.role
                if json.loads(receipt) != {
                    "kind": kind, "schema": 1, "capture": capture, "session_id": item.session_id,
                    "observed_at_ns": item.observed_at_ns, "size": len(payload), "raw_sha256": fact[7],
                }:
                    raise ValueError("machine return Raw receipt capture scope differs")
                returned = _normalize_fact({**base, "items": items})
            new_bytes = len(payload) + len(_canonical(returned)) + 256
            # Reserve room for Static delta and ZIP metadata. Export may still
            # refuse a package whose resource delta exceeds its actual byte cap.
            if package_bytes + new_bytes > MAX_TRANSFER_BYTES - MAX_RAW_BYTES:
                if not facts:
                    raise ValueError("machine return one observation exceeds transfer budget")
                break
            package_bytes += new_bytes
            facts.append(returned)
            raw[member] = payload
            selected.add(item.task_id)
    return facts, raw, selected


def _package_digest(manifest: bytes, resources: bytes, facts: bytes, raw: list[tuple[str, bytes]]) -> str:
    digest = sha256()
    for value in (manifest, resources, facts):
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
    for name, value in raw:
        encoded = name.encode("utf-8")
        digest.update(len(encoded).to_bytes(4, "big"))
        digest.update(encoded)
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class MachineTransferReport:
    path: Path
    package_id: str
    revision: int
    resource_count: int
    fact_count: int


@dataclass(frozen=True, slots=True)
class MachineImportReport:
    package_id: str
    imported: bool
    revision: int
    device_bindings: tuple[tuple[int, int], ...]
    task_bindings: tuple[tuple[int, int], ...]


def _planned_machine_return(*, site_id, source_id, generation_id, base_revision, revision, resources, facts, raw):
    """Deterministic bounded package identity before any publication."""
    site_id, source_id, generation_id = (_positive(value, label) for value, label in (
        (site_id, "site_id"), (source_id, "source_id"), (generation_id, "generation_id"),
    ))
    if type(base_revision) is not int or base_revision < 0 or type(revision) is not int or revision != base_revision + 1:
        raise ValueError("machine transfer revision must follow its base")
    if type(resources) is not list or len(resources) > MAX_RESOURCES:
        raise ValueError("machine transfer resource delta exceeds its bound")
    if type(facts) is not list or len(facts) > MAX_FACTS or not (resources or facts):
        raise ValueError("machine transfer requires a bounded resource or Fact delta")
    normalized_resources = [_normalize_resource(item) for item in resources]
    normalized_facts = [_normalize_fact(item) for item in facts]
    if (
        len({item["remote_task_id"] for item in normalized_facts}) != len(normalized_facts)
        or len({item["remote_session_id"] for item in normalized_facts}) != len(normalized_facts)
    ):
        raise ValueError("machine transfer contains duplicate task/session identities")
    raw_items: list[tuple[str, bytes]] = []
    for fact in normalized_facts:
        member = fact["raw_member"]
        payload = raw.get(member)
        if type(payload) is not bytes or len(payload) > MAX_RAW_BYTES or sha256(payload).hexdigest() != fact["raw_sha256"]:
            raise ValueError("returned Raw payload does not match its fact")
        if fact["operation"] == "SWITCH_LLDP":
            _verified_return_lldp(fact, payload, site_id=site_id, source_id=source_id, generation_id=generation_id)
        if fact["operation"] == "FIT_AP_OPTICAL":
            _verified_return_optical(fact, payload, site_id=site_id, source_id=source_id, generation_id=generation_id)
        if fact["operation"] == "HEARTBEAT":
            _verified_return_heartbeat(fact,payload,site_id=site_id,source_id=source_id,generation_id=generation_id)
        raw_items.append((member, payload))
    if len({name for name, _ in raw_items}) != len(raw_items):
        raise ValueError("returned Raw members must be unique")
    if type(raw) is not dict or set(raw) != {name for name, _ in raw_items}:
        raise ValueError("machine transfer contains unreferenced Raw")
    raw_items.sort()
    manifest = _canonical({
        "kind": "netconsole-v2-machine-transfer", "schema": 1, "site_id": site_id,
        "source_id": source_id, "generation_id": generation_id, "base_revision": base_revision,
        "revision": revision, "resource_count": len(normalized_resources), "fact_count": len(normalized_facts),
    })
    resource_bytes, fact_bytes = _canonical(normalized_resources), _canonical(normalized_facts)
    package_id = _package_digest(manifest, resource_bytes, fact_bytes, raw_items)
    return package_id, manifest, resource_bytes, fact_bytes, raw_items


def export_machine_return(
    destination: Path, *, site_id: int, source_id: int, generation_id: int, base_revision: int,
    revision: int, resources: list[dict[str, object]], facts: list[dict[str, object]], raw: dict[str, bytes],
) -> MachineTransferReport:
    """Write a canonical bounded package from a slave's completed V2 work."""
    if not isinstance(destination, Path) or not destination.is_absolute() or destination.exists():
        raise ValueError("machine transfer destination must be a new absolute file")
    package_id, manifest, resource_bytes, fact_bytes, raw_items = _planned_machine_return(
        site_id=site_id, source_id=source_id, generation_id=generation_id,
        base_revision=base_revision, revision=revision, resources=resources, facts=facts, raw=raw,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(prefix=".machine-transfer-", suffix=".part", dir=destination.parent, delete=False) as staged:
        staging = Path(staged.name)
    try:
        with ZipFile(staging, "w", compression=ZIP_STORED, allowZip64=False) as archive:
            archive.writestr(_zip_info("manifest.json"), manifest)
            archive.writestr(_zip_info("resources.json"), resource_bytes)
            archive.writestr(_zip_info("facts.json"), fact_bytes)
            for name, payload in raw_items:
                archive.writestr(_zip_info(name), payload)
        if staging.stat().st_size > MAX_TRANSFER_BYTES:
            raise ValueError("machine transfer exceeds its byte limit")
        with staging.open("r+b") as stream:
            os.fsync(stream.fileno())
        if os.name == "nt":
            from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _rename_no_replace
            _rename_no_replace(staging, destination)
        else:
            os.link(staging, destination)  # Atomic no-clobber for isolated POSIX tests.
        if _read_package(destination)[0] != package_id:
            raise ValueError("published machine transfer failed exact readback")
    finally:
        staging.unlink(missing_ok=True)
    return MachineTransferReport(destination, package_id, revision, len(resources), len(facts))


def _read_package(path: Path) -> tuple[str, dict, list[dict], list[dict], dict[str, bytes]]:
    if not isinstance(path, Path) or not path.is_file() or path.stat().st_size > MAX_TRANSFER_BYTES:
        raise ValueError("machine transfer package is missing or too large")
    with ZipFile(path) as archive:
        members = archive.infolist()
        if (
            any(member.compress_type != ZIP_STORED or member.file_size != member.compress_size for member in members)
            or sum(member.file_size for member in members) > MAX_TRANSFER_BYTES
            or len(members) > MAX_FACTS + 3
        ):
            raise ValueError("machine transfer exceeds bounded stored member envelope")
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("machine transfer contains duplicate members")
        for name in names:
            _safe_member(name)
        required = {"manifest.json", "resources.json", "facts.json"}
        if not required <= set(names):
            raise ValueError("machine transfer is missing a required member")
        manifest_raw = archive.read("manifest.json")
        resources_raw, facts_raw = archive.read("resources.json"), archive.read("facts.json")
        try:
            manifest, resources, facts = json.loads(manifest_raw), json.loads(resources_raw), json.loads(facts_raw)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("machine transfer JSON is invalid") from exc
        if type(manifest) is not dict or set(manifest) != _MANIFEST_KEYS or manifest.get("kind") != "netconsole-v2-machine-transfer" or manifest.get("schema") != 1:
            raise ValueError("unrecognized V2 machine transfer manifest")
        _reject_uuid_fields(manifest)
        manifest = {**manifest, "site_id": _positive(manifest["site_id"], "manifest site_id"),
                    "source_id": _positive(manifest["source_id"], "manifest source_id"),
                    "generation_id": _positive(manifest["generation_id"], "manifest generation_id")}
        if type(manifest["base_revision"]) is not int or manifest["base_revision"] < 0 or type(manifest["revision"]) is not int or manifest["revision"] != manifest["base_revision"] + 1:
            raise ValueError("invalid machine transfer manifest revision")
        if type(resources) is not list or len(resources) != manifest["resource_count"] or len(resources) > MAX_RESOURCES:
            raise ValueError("machine transfer resource count is invalid")
        if type(facts) is not list or len(facts) != manifest["fact_count"] or len(facts) > MAX_FACTS or not (resources or facts):
            raise ValueError("machine transfer fact count is invalid")
        resources = [_normalize_resource(item) for item in resources]
        facts = [_normalize_fact(item) for item in facts]
        if (
            len({item["remote_task_id"] for item in facts}) != len(facts)
            or len({item["remote_session_id"] for item in facts}) != len(facts)
        ):
            raise ValueError("machine transfer contains duplicate task/session identities")
        raw = {}
        for fact in facts:
            name = fact["raw_member"]
            if name in raw or name not in names:
                raise ValueError("machine transfer fact Raw member is missing or duplicated")
            payload = archive.read(name)
            if len(payload) > MAX_RAW_BYTES or sha256(payload).hexdigest() != fact["raw_sha256"]:
                raise ValueError("machine transfer Raw digest mismatch")
            if fact["operation"] == "SWITCH_LLDP":
                _verified_return_lldp(
                    fact, payload, site_id=manifest["site_id"], source_id=manifest["source_id"],
                    generation_id=manifest["generation_id"],
                )
            if fact["operation"] == "FIT_AP_OPTICAL":
                _verified_return_optical(fact, payload, site_id=manifest["site_id"], source_id=manifest["source_id"], generation_id=manifest["generation_id"])
            if fact["operation"] == "HEARTBEAT":
                _verified_return_heartbeat(fact,payload,site_id=manifest["site_id"],source_id=manifest["source_id"],generation_id=manifest["generation_id"])
            raw[name] = payload
        if set(names) != required | set(raw):
            raise ValueError("machine transfer contains unreferenced Raw")
    if _canonical(manifest) != manifest_raw or _canonical(resources) != resources_raw or _canonical(facts) != facts_raw:
        raise ValueError("machine transfer members must be canonical")
    return _package_digest(manifest_raw, resources_raw, facts_raw, sorted(raw.items())), manifest, resources, facts, raw


class _IntegerPublicationSite:
    def __init__(self, site) -> None:
        self._site = site
        self.directory, self.site_id = site.directory, site.site_id

    def active(self) -> bool:
        return True

    def _open(self, store: str, *, writable: bool = False):
        return self._site._open(store, writable=writable)


def _ledger_path(site) -> Path:
    path = site.directory / "raw" / "machine-transfer" / "import-ledger.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _read_ledger(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    try:
        if path.is_symlink() or path.stat().st_size > MAX_TRANSFER_BYTES:
            raise ValueError("machine transfer import ledger exceeds bound")
        encoded = path.read_bytes()
        value = json.loads(encoded)
        if encoded != _canonical(value):
            raise ValueError("machine transfer import ledger is not canonical")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("machine transfer import ledger is invalid") from exc
    if type(value) is not dict or set(value) != {"schema", "packages"} or value["schema"] != 1 or type(value["packages"]) is not list:
        raise ValueError("machine transfer import ledger is invalid")
    return value["packages"]


def _write_ledger(path: Path, packages: list[dict[str, object]]) -> None:
    encoded = _canonical({"schema": 1, "packages": packages})
    if len(encoded) > MAX_TRANSFER_BYTES:
        raise ValueError("machine transfer import ledger exceeds bound")
    staging = None
    try:
        with NamedTemporaryFile(prefix=".machine-import-", suffix=".part", dir=path.parent, delete=False) as stream:
            staging = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staging, path)
        if path.read_bytes() != encoded:
            raise ValueError("machine transfer import ledger readback differs")
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


class _ImportCheckpoint:
    """Per-package native import progress. Never guess an unrecorded local task."""

    def __init__(self, path, record):
        self.path, self.record = path, record

    def update(self, **changes):
        if self.path.read_bytes() != _canonical(self.record):
            raise ValueError("machine transfer pending import checkpoint changed")
        next_record = {**self.record, **changes}
        encoded = _canonical(next_record)
        if len(encoded) > MAX_TRANSFER_BYTES:
            raise ValueError("machine transfer pending import checkpoint exceeds bound")
        staging = None
        try:
            with NamedTemporaryFile(prefix=".machine-import-", suffix=".part", dir=self.path.parent, delete=False) as stream:
                staging = Path(stream.name)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if self.path.read_bytes() != _canonical(self.record):
                raise ValueError("machine transfer pending import checkpoint changed")
            os.replace(staging, self.path)
            if self.path.read_bytes() != encoded:
                raise ValueError("machine transfer pending import checkpoint readback differs")
            self.record = next_record
        finally:
            if staging is not None:
                staging.unlink(missing_ok=True)


@contextmanager
def _hold_import_checkpoint(ledger_path: Path, ledger, manifest, package_id):
    """Resume only exact, durable package boundaries under the held write owner."""
    marker = ledger_path.with_name("import-pending.json")
    scope = {
        "site_id": manifest["site_id"], "source_id": manifest["source_id"],
        "generation_id": manifest["generation_id"], "revision": manifest["revision"], "package_id": package_id,
    }
    record = None
    if marker.exists() or marker.is_symlink():
        if marker.is_symlink() or marker.stat().st_size > MAX_TRANSFER_BYTES:
            raise ValueError("machine transfer pending import checkpoint is invalid")
        observed = marker.read_bytes()
        try:
            previous = json.loads(observed)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("machine transfer pending import checkpoint is invalid") from None
        if type(previous) is not dict or observed != _canonical(previous):
            raise ValueError("machine transfer pending import checkpoint is invalid")
        old_scope = {key: previous.get(key) for key in scope}
        if any(old_scope == {
            "site_id": manifest["site_id"], "source_id": entry["source_id"],
            "generation_id": entry["generation_id"], "revision": entry["revision"], "package_id": entry["package_id"],
        } for entry in ledger):
            marker.unlink()  # Exact final ledger already committed.
        elif (
            old_scope == scope and previous.keys() == scope.keys() | {"schema", "bindings", "tasks", "inflight"}
            and previous["schema"] == 2 and type(previous["bindings"]) is list and type(previous["tasks"]) is list
            and (previous["inflight"] is None or type(previous["inflight"]) is list)
        ):
            record = previous
        else:
            raise ValueError("machine transfer previous import is unconfirmed; reconcile before retry")
    if record is None:
        record = {**scope, "schema": 2, "bindings": None, "tasks": [], "inflight": None}
        with marker.open("xb") as stream:
            stream.write(_canonical(record))
            stream.flush()
            os.fsync(stream.fileno())
    checkpoint = _ImportCheckpoint(marker, record)
    yield checkpoint
    if marker.is_symlink() or marker.read_bytes() != _canonical(checkpoint.record):
        raise ValueError("machine transfer pending import checkpoint changed")
    marker.unlink()


def _validate_import_bindings(site, source_id, generation_id, resources, saved):
    if type(saved) is not list or any(type(row) is not list or len(row) != 2 for row in saved):
        raise ValueError("machine transfer completed Static bindings are invalid")
    bindings = {_positive(remote, "remote device"): _positive(local, "host device") for remote, local in saved}
    if len(bindings) != len(saved) or set(bindings) != {item["local_id"] for item in resources}:
        raise ValueError("machine transfer completed Static resource scope differs")
    for remote, local in bindings.items():
        if site.resolve_source_device(SourceDeviceKey(source_id, generation_id, remote)) != local or site.device(local) is None:
            raise ValueError("machine transfer completed Static identity changed; no replay")
    return bindings


def _address_id(site, device_id: int, role: str, address: str) -> int:
    with closing(site._open("static")) as db:
        row = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role=? AND address=?",
            (device_id, role, address),
        ).fetchone()
    if row is None:
        raise ValueError("returned fact address has no exact host Static match")
    return _positive(row[0], "host address_id")


def _device_address_conflict(site, address: str, local_id: int | None = None) -> None:
    if address is None:
        return
    with closing(site._open("static")) as db:
        row = db.execute("SELECT device_id FROM management_addresses WHERE address=?", (address,)).fetchone()
    if row is not None and row[0] != local_id:
        raise ValueError("incoming resource address conflicts with a different host device")


def _resource_bindings(site, source_id: int, generation_id: int, resources: list[dict[str, object]]) -> dict[int, int]:
    result: dict[int, int] = {}
    for item in resources:
        remote = item["local_id"]
        mapped = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, remote))
        if item["op"] == "retire":
            if mapped is None:
                raise ValueError("cannot retire an unknown source resource")
            if site.device(mapped) is None:
                raise ValueError("source binding points to a missing host device")
            result[remote] = mapped
            continue
        if mapped is None:
            _device_address_conflict(site, item["primary_address"])
            _device_address_conflict(site, item["backup_address"])
            mapped = site.save_device(
                item["name"], kind=item["kind"], org_id=item["org_id"],
                primary_address=item["primary_address"], backup_address=item["backup_address"],
            )
            site.bind_source_device(SourceDeviceKey(source_id, generation_id, remote), mapped)
        else:
            with closing(site._open("static")) as db:
                current = db.execute("SELECT kind,retired FROM devices WHERE device_id=?", (mapped,)).fetchone()
                addresses = dict(db.execute(
                    "SELECT role,address FROM management_addresses WHERE device_id=?", (mapped,),
                ).fetchall())
            if current != (item["kind"], 0) or addresses != {
                role: address for role,address in (("PRIMARY",item["primary_address"]),("BACKUP",item["backup_address"]))
                if address is not None
            }:
                raise ValueError("source resource conflicts with the bound host device")
            site.save_device(item["name"], kind=item["kind"], org_id=item["org_id"], device_id=mapped)
        result[remote] = mapped
        for port in item["ports"]:
            with closing(site._open("static")) as db:
                exists = db.execute("SELECT 1 FROM ports WHERE device_id=? AND name=?", (mapped, port)).fetchone()
            if exists is None:
                site.register_port(mapped, port)
        controller = item["controller_local_id"]
        if controller is not None:
            controller_id = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, controller))
            if controller_id is None:
                raise ValueError("FIT-AP controller is not present in the same machine package")
            with closing(site._open("static")) as db:
                relation = db.execute("SELECT 1 FROM fit_ap_ac WHERE fit_ap_id=? AND ac_id=?", (mapped, controller_id)).fetchone()
            if relation is None:
                site.enroll_fit_ap(mapped, controller_id)
    for item in resources:
        if item["op"] == "retire":
            site.retire_device(result[item["local_id"]])
    return result


def _returned_raw_evidence(package_id, fact, payload):
    stem = f"{package_id[:16]}-{fact['remote_task_id']}"
    locator = f"machine-transfer/{stem}.raw"
    kind = _RETURN_OPERATIONS[fact["operation"]][4]
    metadata = {"kind": kind, "raw_sha256": sha256(payload).hexdigest(), "remote_task_id": fact["remote_task_id"]}
    if fact["operation"] in _RECEIPT_RETURN_OPERATIONS:
        metadata.update(source_receipt=fact["source_receipt"], source_receipt_sha256=fact["source_receipt_sha256"],
                        remote_terminal_at_ns=fact["terminal_at_ns"])
    receipt = _canonical(metadata)
    if len(receipt) > 4096:
        raise ValueError("machine transfer receipt exceeds its bounded size")
    return locator, receipt


def _write_raw(site, package_id: str, fact: dict[str, object], payload: bytes) -> tuple[str, str]:
    locator, receipt = _returned_raw_evidence(package_id, fact, payload)
    raw_path = site.directory / "raw" / locator
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path = raw_path.with_suffix(".receipt")
    for path, value in ((raw_path, payload), (receipt_path, receipt)):
        if path.resolve() != path.absolute():
            raise ValueError("machine transfer Raw path is redirected")
        if path.exists():
            if path.stat().st_size != len(value) or path.read_bytes() != value:
                raise ValueError("machine transfer Raw path has conflicting existing bytes")
        else:
            with path.open("xb") as stream:
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
        if path.stat().st_size != len(value) or path.read_bytes() != value:
            raise ValueError("machine transfer Raw durable readback differs")
    return locator, sha256(receipt).hexdigest()


def verify_imported_heartbeat_evidence(site, root, held, bound, row):
    """Reconcile imported bytes and original source receipt, not local capture IDs."""
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.core.v2_history_index_scope import history_epoch_millis
    match = re.fullmatch(r"machine-transfer/([a-f0-9]{16})-([1-9][0-9]{0,18})\.raw",bound.raw_locator or "")
    if match is None or (bound.session_id, 1) != row[:2]:
        raise PermissionError("exact mapped Heartbeat return required")
    prefix, remote = match[1],require_id(int(match[2]))
    folder = site.directory/"raw"/"machine-transfer"
    _pin_raw_object(root,folder,held,directory=True)
    raw_handle,_ = _pin_raw_object(root,site.directory/"raw"/bound.raw_locator,held)
    receipt_handle,_ = _pin_raw_object(root,(site.directory/"raw"/bound.raw_locator).with_suffix(".receipt"),held)
    payload = root.api.read_snapshot(raw_handle,root.api.snapshot_length(raw_handle,MAX_RAW_BYTES))
    body = root.api.read_snapshot(receipt_handle,root.api.snapshot_length(receipt_handle,4096))
    digest = sha256(body).hexdigest()
    metadata = json.loads(body)
    if (
        type(metadata) is not dict or metadata.keys() != {"kind","raw_sha256","remote_task_id","source_receipt",
                                                         "source_receipt_sha256","remote_terminal_at_ns"}
        or _canonical(metadata) != body or digest != bound.raw_receipt_sha256
        or metadata["kind"] != "heartbeat-timed-output" or metadata["remote_task_id"] != remote
        or metadata["raw_sha256"] != sha256(payload).hexdigest() or metadata["remote_terminal_at_ns"] != bound.observed_at_ns
        or (bound.raw_file_id,bound.receipt_file_id) != (sha256(bound.raw_locator.encode()).hexdigest()[:32],sha256(digest.encode()).hexdigest()[:32])
    ):
        raise ValueError("imported Heartbeat transfer wrapper differs")
    original = metadata["source_receipt"].encode("ascii")
    source = json.loads(original)
    scope = source.get("scope") if type(source) is dict else None
    if (sha256(original).hexdigest() != metadata["source_receipt_sha256"] or type(scope) is not list or len(scope) != 9):
        raise ValueError("imported Heartbeat original receipt differs")
    fact = {"source_receipt":metadata["source_receipt"],"raw_sha256":metadata["raw_sha256"],
            "device_local_id":scope[5],"role":row[7],"address":row[8],"items":[_heartbeat_return_item(row)],
            "observed_at_ns":history_epoch_millis(row[9])*1_000_000,"terminal_at_ns":bound.observed_at_ns}
    expected = _host_heartbeat_row(site,fact,payload,session=bound.session_id,target=bound.device_id,address_id=bound.address_id,
                                  source_id=bound.source_id,generation_id=bound.generation_id,receipt_sha=digest)
    if expected != row:
        raise ValueError("mapped Heartbeat Fact differs from imported Raw")
    with closing(site._open("static")) as static:
        mapping = static.execute(
            "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
            (bound.source_id,bound.generation_id,scope[5]),
        ).fetchone()
    if mapping != (bound.device_id,):
        raise PermissionError("imported Heartbeat source binding differs")
    ledger_handle,_ = _pin_raw_object(root,folder/"import-ledger.json",held)
    ledger = root.api.read_snapshot(ledger_handle,root.api.snapshot_length(ledger_handle,MAX_TRANSFER_BYTES))
    value = json.loads(ledger)
    if type(value) is not dict or value.keys() != {"schema","packages"} or value["schema"] != 1 or type(value["packages"]) is not list or _canonical(value) != ledger:
        raise ValueError("imported Heartbeat package ledger invalid")
    matches = [entry for entry in value["packages"] if type(entry) is dict
               and type(entry.get("package_id")) is str and _HEX64.fullmatch(entry["package_id"])
               and entry["package_id"].startswith(prefix) and (entry.get("source_id"),entry.get("generation_id")) == (bound.source_id,bound.generation_id)
               and type(entry.get("task_bindings")) is list and [remote,bound.task_id] in entry["task_bindings"]]
    if len(matches) != 1 or not site.active():
        raise PermissionError("imported Heartbeat package is not durably reconciled")
    return payload,body


def _check_completed_return(site, host, package_id, fact, payload, record, *, source_id, generation_id):
    remote, task, session = record
    if _positive(remote, "checkpoint remote task") != fact["remote_task_id"]:
        raise ValueError("machine transfer checkpoint task differs")
    _positive(task, "host task")
    _positive(session, "host session")
    target = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, fact["device_local_id"]))
    if target is None:
        raise ValueError("machine transfer checkpoint target is missing")
    address_id = _address_id(site, target, fact["role"], fact["address"])
    locator, expected_receipt = _returned_raw_evidence(package_id, fact, payload)
    stamp = fact.get("terminal_at_ns", fact["observed_at_ns"])
    item, actual_payload, receipt = read_collection_raw_evidence(host, task)
    status = read_collection_task(host, task)
    if (
        (item.task_id,item.session_id,item.site_id,item.operation,item.source_id,item.generation_id,item.device_id,
         item.address_id,item.role,item.observed_at_ns,item.outcome,item.fact_count,item.raw_locator)
        != (task,session,site.site_id,fact["operation"],source_id,generation_id,target,address_id,
            fact["role"],stamp,"OBSERVED",len(fact["items"]),locator)
        or actual_payload != payload or receipt != expected_receipt
        or status is None or (status.session_id,status.operation,status.state,status.outcome,status.fact_count,status.completed_at_ns)
        != (session,fact["operation"],"COMPLETED","OBSERVED",len(fact["items"]),stamp)
    ):
        raise ValueError("machine transfer completed task evidence differs; no replay")
    with closing(host._open("tasks")) as db:
        witness = db.execute(
            "SELECT c.session_id,c.operation,c.source_id,c.generation_id,c.device_id,c.address_id,c.role,"
            "c.completed_at_ns,c.outcome,c.fact_count,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,c.raw_locator,"
            "s.source_id,s.generation_id FROM collection_admissions c JOIN sessions s "
            "ON s.session_id=c.session_id AND s.task_id=c.task_id WHERE c.task_id=?", (task,),
        ).fetchone()
    if witness != (
        session,fact["operation"],source_id,generation_id,target,address_id,fact["role"],stamp,"OBSERVED",
        len(fact["items"]),item.raw_receipt_sha256,item.raw_file_id,item.receipt_file_id,locator,source_id,generation_id,
    ):
        raise ValueError("machine transfer completed Tasks and History identities differ; no replay")
    # Verify the immutable structured table for operation types which have one.
    table, device_column, field, _, _ = _RETURN_OPERATIONS[fact["operation"]]
    if fact["operation"] == "HEARTBEAT":
        from netconsole.repositories.v2_persistent_heartbeat_facts import read_native_heartbeat_fact
        expected = _host_heartbeat_row(host,fact,payload,session=session,target=target,address_id=address_id,
                                       source_id=source_id,generation_id=generation_id,receipt_sha=item.raw_receipt_sha256)
        read_native_heartbeat_fact(host,expected[:2],expected)
    if table is not None:
        if fact["operation"] == "SWITCH_PORT_INVENTORY":
            from netconsole.repositories.v2_persistent_switch_ports import _ports_json
            expected = _ports_json(fact["items"])
        else:
            from netconsole.repositories.v2_persistent_fit_ap_resources import _resources_json
            expected = _resources_json(fact["items"])
        with closing(host._open("history")) as db:
            found = db.execute(
                f"SELECT session_id,site_id,{device_column},address_id,source_id,generation_id,observed_at_ns,evidence,{field} "
                f"FROM {table} WHERE task_id=?", (task,),
            ).fetchone()
        if found != (session,site.site_id,target,address_id,source_id,generation_id,fact["observed_at_ns"],fact["raw_sha256"],expected):
            raise ValueError("machine transfer completed immutable Facts differ; no replay")


def import_machine_return(
    site, package_path: Path, *, source_id: int, generation_id: int, allowed_operations: frozenset[str] = _BASE_RETURN_OPERATIONS,
    expected_package_id=None,
) -> MachineImportReport:
    """Apply one slave return to a host with local integer IDs and idempotency."""
    source_id, generation_id = _positive(source_id, "source_id"), _positive(generation_id, "generation_id")
    package_id, manifest, resources, facts, raw = _read_package(package_path)
    if expected_package_id is not None and package_id != expected_package_id:
        raise PermissionError("selected machine transfer package changed after preflight")
    if (
        type(allowed_operations) is not frozenset or not allowed_operations <= _OPERATIONS
        or any(fact["operation"] not in allowed_operations for fact in facts)
    ):
        raise PermissionError("machine transfer collection operation is not independently approved")
    if manifest["site_id"] != _positive(site.site_id, "host site_id") or manifest["source_id"] != source_id or manifest["generation_id"] != generation_id:
        raise ValueError("machine transfer is outside the selected host/source scope")
    if any(fact["operation"] == "HEARTBEAT" for fact in facts):
        from netconsole.repositories.v2_integer_foundation import _verify_formal_heartbeat_schema
        with closing(site._open("history")) as db:
            _verify_formal_heartbeat_schema(db)
    ledger_path = _ledger_path(site)
    ledger = _read_ledger(ledger_path)
    same = next((item for item in ledger if item["package_id"] == package_id), None)
    if same is not None:
        return MachineImportReport(package_id, False, manifest["revision"], tuple(tuple(item) for item in same["device_bindings"]), tuple(tuple(item) for item in same["task_bindings"]))
    prior = [item for item in ledger if item["source_id"] == source_id and item["generation_id"] == generation_id]
    latest = max((item["revision"] for item in prior), default=0)
    if manifest["revision"] != latest + 1 or manifest["base_revision"] != latest:
        raise ValueError("machine transfer revision is stale, duplicated, or has a missing base")
    with closing(site._open("static")) as db:
        if db.execute("SELECT 1 FROM source_generations WHERE source_id=? AND generation_id=?", (source_id, generation_id)).fetchone() is None:
            raise ValueError("machine transfer source generation is not enrolled on the host")
    already_returned = {
        binding[0] for entry in prior for binding in entry["task_bindings"]
    }
    if any(fact["remote_task_id"] in already_returned for fact in facts):
        raise ValueError("machine transfer task was already returned in an earlier revision")
    with _hold_import_checkpoint(ledger_path, ledger, manifest, package_id) as checkpoint:
        if checkpoint.record["bindings"] is None:
            bindings = _resource_bindings(site, source_id, generation_id, resources)
            checkpoint.update(bindings=[[remote, local] for remote, local in sorted(bindings.items())])
        else:
            bindings = _validate_import_bindings(site, source_id, generation_id, resources, checkpoint.record["bindings"])
        publication = _IntegerPublicationSite(site)
        host = _ReadOnlySite(site.directory, site.site_id, __import__("threading").Event())
        completed = checkpoint.record["tasks"]
        if (type(completed) is not list or len(completed) > len(facts)
                or any(type(row) is not list or len(row) != 3 for row in completed)):
            raise ValueError("machine transfer checkpoint task prefix is invalid")
        for row in completed:
            for value in row:
                _positive(value, "checkpoint task identity")
        if len({row[1] for row in completed}) != len(completed) or len({row[2] for row in completed}) != len(completed):
            raise ValueError("machine transfer checkpoint duplicate host task/session")
        for fact, record in zip(facts, completed):
            _check_completed_return(site, host, package_id, fact, raw[fact["raw_member"]], record,
                                    source_id=source_id, generation_id=generation_id)
        inflight = checkpoint.record["inflight"]
        if inflight is not None:
            if len(completed) >= len(facts) or type(inflight) is not list or len(inflight) != 3 or None in inflight:
                raise ValueError("machine transfer previous import is unconfirmed; unknown task admission")
            fact = facts[len(completed)]
            try:
                _check_completed_return(site, host, package_id, fact, raw[fact["raw_member"]], inflight,
                                        source_id=source_id, generation_id=generation_id)
            except (ValueError, LookupError, OSError) as exc:
                raise ValueError("machine transfer previous import is unconfirmed; exact unfinished task blocked") from exc
            checkpoint.update(tasks=completed + [inflight], inflight=None)
            completed = checkpoint.record["tasks"]
        task_bindings = [(row[0], row[1]) for row in completed]
        for fact in facts[len(completed):]:
            target = bindings.get(fact["device_local_id"]) or site.resolve_source_device(SourceDeviceKey(source_id, generation_id, fact["device_local_id"]))
            if target is None:
                raise ValueError("returned fact references an unknown source device")
            address = fact["address"]
            if address is None:
                raise ValueError("returned fact requires an exact management address")
            address_id = _address_id(site, target, fact["role"], address)
            controller = None
            if fact["operation"] == "FIT_AP_OPTICAL":
                request, _ = _verified_return_optical(fact, raw[fact["raw_member"]], site_id=site.site_id, source_id=source_id, generation_id=generation_id)
                controller = bindings.get(request.ac_id) or site.resolve_source_device(SourceDeviceKey(source_id, generation_id, request.ac_id))
                if controller is None:
                    raise ValueError("returned optical references an unknown source controller")
            checkpoint.update(inflight=[fact["remote_task_id"], None, None])
            admission = admit_collection_task(
                host, operation=fact["operation"], session_id=_next_heartbeat_return_session(host) if fact["operation"]=="HEARTBEAT" else None, source_id=source_id, generation_id=generation_id,
                device_id=target, address_id=address_id, role=fact["role"], admitted_at_ns=fact["observed_at_ns"],
            )
            exact = [fact["remote_task_id"], admission.task_id, admission.session_id]
            checkpoint.update(inflight=exact)
            transition_collection_task(host, admission, expected="ADMITTED", state="RUNNING")
            locator, receipt_sha = _write_raw(site, package_id, fact, raw[fact["raw_member"]])
            evidence = fact["raw_sha256"]
            if fact["operation"] == "AC_FIT_AP_RESOURCES":
                count = publish_fit_ap_resource_snapshot(
                    publication, task_id=admission.task_id, session_id=admission.session_id, ac_id=target,
                    address_id=address_id, source_id=source_id, generation_id=generation_id,
                    observed_at_ns=fact["observed_at_ns"], evidence=evidence, resources=fact["items"],
                )
            elif fact["operation"] == "HEARTBEAT":
                from netconsole.repositories.v2_persistent_heartbeat_facts import publish_native_heartbeat_fact
                expected = _host_heartbeat_row(host,fact,raw[fact["raw_member"]],session=admission.session_id,target=target,
                                               address_id=address_id,source_id=source_id,generation_id=generation_id,receipt_sha=receipt_sha)
                count = len(publish_native_heartbeat_fact(host,host.directory/"history.sqlite3",expected[:2],expected))
            elif fact["operation"] == "SWITCH_LLDP":
                count = _publish_return_lldp(
                    publication, target=target, address_id=address_id, source_id=source_id,
                    generation_id=generation_id, stamp=fact["observed_at_ns"], receipt_sha=receipt_sha, items=fact["items"],
                )
            elif fact["operation"] == "FIT_AP_OPTICAL":
                count = _publish_return_optical(
                    publication, target=target, controller=controller, address_id=address_id, source_id=source_id,
                    generation_id=generation_id, stamp=fact["observed_at_ns"], receipt_sha=receipt_sha, items=fact["items"],
                )
            else:
                count = publish_switch_port_snapshot(
                    publication, task_id=admission.task_id, session_id=admission.session_id, device_id=target,
                    address_id=address_id, source_id=source_id, generation_id=generation_id,
                    observed_at_ns=fact["observed_at_ns"], evidence=evidence, ports=fact["items"],
                )
            finish_collection_task(
                host, admission, outcome="OBSERVED", fact_count=count, raw_receipt_sha256=receipt_sha,
                raw_file_id=sha256(locator.encode()).hexdigest()[:32], receipt_file_id=sha256(receipt_sha.encode()).hexdigest()[:32],
                raw_locator=locator, observed_at_ns=fact.get("terminal_at_ns", fact["observed_at_ns"]),
            )
            checkpoint.update(tasks=checkpoint.record["tasks"] + [exact], inflight=None)
            task_bindings.append((fact["remote_task_id"], admission.task_id))
        ledger.append({
            "package_id": package_id, "source_id": source_id, "generation_id": generation_id,
            "revision": manifest["revision"], "device_bindings": [[remote, local] for remote, local in sorted(bindings.items())],
            "task_bindings": [[remote, local] for remote, local in task_bindings],
        })
        _write_ledger(ledger_path, ledger)
        return MachineImportReport(package_id, True, manifest["revision"], tuple(sorted(bindings.items())), tuple(task_bindings))


__all__ = ["MachineImportReport", "MachineTransferReport", "export_machine_return", "import_machine_return"]
