"""Integer-only V2 machine resource and collection-result transfer.

This is deliberately separate from the retired site-package path.  A package
contains only a bounded Static resource delta and already-collected Raw/Facts;
the receiver creates its own local Tasks/History IDs and keeps an explicit
source-generation binding for every incoming local device number.
"""

from __future__ import annotations

from contextlib import closing, ExitStack, contextmanager, nullcontext
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZIP_STORED, ZipFile, ZipInfo

from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, admit_collection_task, finish_collection_task, transition_collection_task,
    read_collection_raw_evidence, read_collection_task,
)
from netconsole.repositories.v2_integer_foundation import _verify_collection_schema
from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot
from netconsole.repositories.v2_persistent_management_address import (
    management_address_is_closed, management_address_role_at, management_address_role_swap_schema_present,
    read_management_address_role_revision,
)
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
_MR_MESH_RETURN_OPERATIONS = frozenset({"MR_MESH_LINK"})
_AC_MESH_RETURN_OPERATIONS = frozenset({"AC_MESH_LINK"})
_RECEIPT_RETURN_OPERATIONS = _LLDP_RETURN_OPERATIONS | _OPTICAL_RETURN_OPERATIONS | _HEARTBEAT_RETURN_OPERATIONS | _MR_MESH_RETURN_OPERATIONS | _AC_MESH_RETURN_OPERATIONS
_QUICK_PING_RETURN_OPERATIONS = frozenset({"QUICK_PING"})
_SYSLOG_RETURN_OPERATIONS = frozenset({"SYSLOG"})
_OPERATIONS = _BASE_RETURN_OPERATIONS | _RECEIPT_RETURN_OPERATIONS | _QUICK_PING_RETURN_OPERATIONS | _SYSLOG_RETURN_OPERATIONS
_RETURN_OPERATIONS = {
    "AC_FIT_AP_RESOURCES": ("fit_ap_resource_facts", "ac_id", "resources_json", "ac_fit_ap_resources", "ac-fit-ap-resources"),
    "SWITCH_PORT_INVENTORY": ("switch_port_facts", "device_id", "ports_json", "switch_port_inventory", "switch-port-inventory"),
    "SWITCH_LLDP": (None, "device_id", None, "switch_lldp", "switch-lldp"),
    "FIT_AP_OPTICAL": (None, "device_id", None, "fit_ap_optical", "fit-ap-optical"),
    "HEARTBEAT": (None, "device_id", None, "heartbeat", "heartbeat-timed-output"),
    "QUICK_PING": (None, "device_id", None, "quick_ping", "quick-ping-machine-return"),
    "SYSLOG": (None, None, None, "syslog", "syslog-machine-return"),
    "MR_MESH_LINK": (None, "device_id", None, "mr_mesh_link", "mr-mesh-link-command"),
    "AC_MESH_LINK": (None, "ac_id", None, "ac_mesh_link", "ac-mesh-link-v9"),
}
_MAX_EXPORT_TASK_LEDGER = 100_000
_MANIFEST_KEYS = frozenset({
    "kind", "schema", "site_id", "source_id", "generation_id", "base_revision", "revision",
    "resource_count", "fact_count",
})
_LEDGER_ENTRY_KEYS = frozenset({
    "package_id", "source_id", "generation_id", "revision", "device_bindings", "task_bindings",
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


class MachineMetadataUpgradeRequired(ValueError):
    """Package needs an independently enabled device archive extension."""


class MachineMetadataConflict(ValueError):
    """Independently confirmed archive values cannot be silently replaced."""


def _normalize_resource_metadata(value):
    if type(value) is not dict or set(value) != {"vendor","model","serial","source","updated_at_ns"}:
        raise ValueError("invalid confirmed machine device archive metadata")
    if value["source"] != "USER_CONFIRMED":
        raise ValueError("machine device archive metadata must be user confirmed")
    for key in ("vendor","model","serial"):
        field = value[key]
        if field is not None and (type(field) is not str or not 1 <= len(field) <= 255 or
                field != field.strip() or any(ord(c) < 32 or ord(c) == 127 for c in field)):
            raise ValueError("invalid machine device archive text")
    return {**value, "updated_at_ns": _positive(value["updated_at_ns"], "metadata updated_at_ns")}


def _normalize_resource(item: object) -> dict[str, object]:
    if type(item) is not dict or set(item) not in (_RESOURCE_KEYS, _RESOURCE_KEYS | {"device_metadata"}):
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
        if "device_metadata" in item:
            raise ValueError("retirement cannot mutate device archive metadata")
        if any(item[key] is not None for key in ("name", "kind", "org_id", "primary_address", "backup_address", "controller_local_id")) or item["ports"] != []:
            raise ValueError("retire resource must not carry mutable fields")
        return {**item, "local_id": local_id, "expected_revision": expected}
    if "device_metadata" in item:
        item = {**item, "device_metadata": _normalize_resource_metadata(item["device_metadata"])}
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
    extra = {"source_receipt", "source_receipt_sha256", "terminal_at_ns"} if receipt_bound else ({"completion_proof_sha256"} if item.get("operation")=="QUICK_PING" else {"segment_proof_sha256","terminal_at_ns"} if item.get("operation")=="SYSLOG" else set())
    if item.keys() != _FACT_KEYS | extra:
        raise ValueError("invalid V2 machine collection result")
    _reject_uuid_fields(item)
    operation = item["operation"]
    if operation not in _OPERATIONS:
        raise ValueError("unsupported V2 returned collection operation")
    role = item["role"]
    if operation=="SYSLOG":
        if any(item[key] is not None for key in ("role","address","device_local_id")):
            raise ValueError("site-wide returned Syslog cannot declare a target or role")
    elif role not in {"PRIMARY", "BACKUP"}:
        raise ValueError("invalid returned collection role")
    elif item["address"] is None:
        raise ValueError("returned collection requires an exact management address")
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
    if operation == "SYSLOG":
        if type(item["segment_proof_sha256"]) is not str or not _HEX64.fullmatch(item["segment_proof_sha256"]):
            raise ValueError("Syslog return requires exact segment proof digest")
        _positive(item["terminal_at_ns"],"Syslog terminal timestamp")
    if operation == "QUICK_PING" and (type(item["completion_proof_sha256"]) is not str or not _HEX64.fullmatch(item["completion_proof_sha256"])):
        raise ValueError("Quick Ping return requires exact original completion proof digest")
    return {
        **item,
        "remote_task_id": _positive(item["remote_task_id"], "remote task_id"),
        "remote_session_id": _positive(item["remote_session_id"], "remote session_id"),
        "device_local_id": None if operation=="SYSLOG" else _positive(item["device_local_id"], "fact device_local_id"),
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
        IntegerTracksideSwitchRequest,
    )
    from netconsole.application.rail_transit.v2_persistent_switch_lldp import _switch_lldp_receipt, _verified_switch_lldp_raw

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
            request, fact["address"], fact["remote_session_id"], payload, fact["observed_at_ns"], vendor=metadata.get("vendor", "H3C"),
        )
    ):
        raise ValueError("returned LLDP source receipt does not bind exact Raw and integer scope")
    rows = list(_verified_switch_lldp_raw(payload, metadata.get("vendor", "H3C")))
    if len(rows) > 1000 or len(_canonical(rows)) > 1024 * 1024:
        raise ValueError("returned LLDP reported neighbors exceed bound")
    if rows != fact["items"]:
        raise ValueError("returned LLDP facts differ from verified Raw")
    return request, rows


def _optical_return_rows(payload):
    from netconsole.application.rail_transit.v2_persistent_fit_ap import _fit_ap_optical_rows
    from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _power

    rows = [{"interface": row["optical_interface_normalized"], "rx_dbm": _power(row["rx_power"]),
             "tx_dbm": _power(row["tx_power"]),
             "module_status": row.get("module_status") or "unknown",
             "optical_status": row.get("optical_status") or "unknown"}
            for row in _fit_ap_optical_rows(payload)]
    if len(rows) > 128 or any(not 1 <= len(row["interface"]) <= 80 for row in rows):
        raise ValueError("returned FIT-AP optical facts exceed native bounds")
    return rows


def _decode_return_optical_receipt(fact):
    from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture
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
    return receipt, request, capture


def _verified_return_optical(fact, payload, *, site_id, source_id, generation_id):
    from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _verify_fit_ap_optical_receipt

    receipt, request, capture = _decode_return_optical_receipt(fact)
    if (
        request.site_id != site_id or (request.target.source_id, request.target.generation_id) != (source_id, generation_id)
        or request.fit_ap_id != fact["device_local_id"] or request.role != fact["role"]
        or capture.session_id != fact["remote_session_id"]
        or sha256(payload).hexdigest() != fact["raw_sha256"]
    ):
        raise ValueError("returned optical receipt does not bind exact Raw and integer scope")
    _verify_fit_ap_optical_receipt(receipt, capture, fact["address"], payload, fact["observed_at_ns"])
    rows = _optical_return_rows(payload)
    if rows != fact["items"]:
        raise ValueError("returned optical facts differ from verified Raw")
    return request, rows


def _return_optical_current_allowed(site, *, target, controller, source_id, generation_id, source_receipt):
    from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods

    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        identity = db.execute(
            "SELECT kind,retired FROM devices WHERE device_id=?", (target,),
        ).fetchone()
        ac = db.execute("SELECT kind,retired FROM devices WHERE device_id=?", (controller,)).fetchone()
        relation = db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (target,)).fetchone()
        generation = db.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?", (source_id,)).fetchone()
        period = read_fit_ap_assignment_periods(db, (target,)).get(target, 0)
    if identity is None or identity[0] != "fit_ap" or ac is None or ac[0] != "ac":
        raise ValueError("returned optical host AP/controller identities differ")
    # A sender's period cannot establish the corresponding local Static assignment.
    return (not period and json.loads(source_receipt)["schema"] == 1 and not identity[1] and not ac[1]
            and relation == (controller,) and generation == (generation_id,))


def _publish_return_optical(site, *, target, controller, address_id, source_id, generation_id, stamp, receipt_sha,
                            source_receipt, items, reject_same_stamp_conflict=False):
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical, _qualify, _READ

    if not _return_optical_current_allowed(
        site, target=target, controller=controller, source_id=source_id, generation_id=generation_id,
        source_receipt=source_receipt,
    ):
        return len(items)
    current = []
    with closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id)
        for item in items:
            row = (target, address_id, item["interface"], controller, source_id, generation_id,
                   stamp, item["rx_dbm"], item["tx_dbm"], item["module_status"],
                   item["optical_status"], receipt_sha)
            prior = db.execute(_READ, row[:3]).fetchone()
            if reject_same_stamp_conflict and prior is not None and prior[6] == stamp and prior != row:
                raise ValueError("unfinished optical same-time Current evidence conflicts")
            if prior is not None and (prior[6] >= stamp or (prior[4] == source_id and prior[5] > generation_id)):
                if not _HEX64.fullmatch(prior[11] or ""):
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


_MR_MESH_RETURN_FIELDS=("peer_name","peer_mac","bssid","interface","reported_link_state","reported_rssi","radio_mode","reported_online_time")


def _verified_return_mr_mesh(fact,payload,*,site_id,source_id,generation_id):
    """Reparse the exact complete MR command response, preserve literal radio/clock evidence."""
    from netconsole.repositories.v2_persistent_mr_mesh_link import IntegerMrMeshTarget
    from netconsole.services.online_mr.v2_native_mesh_projection import MR_MESH_COMMAND,MAX_MR_MESH_RAW,parse_native_mr_mesh_rows
    receipt=fact["source_receipt"].encode("ascii")
    try:
        metadata=json.loads(receipt)
        target=dict(metadata["target"])
        target["source"]=SourceDeviceKey(**target["source"])
        request=IntegerMrMeshTarget(**target)
        sequence=require_id(metadata["sequence"])
    except (TypeError,KeyError,ValueError) as exc:
        raise ValueError("returned MR Mesh-Link source receipt has invalid scope") from exc
    if (
        (request.site_id,request.source.source_id,request.source.generation_id,request.device_id,request.role)
        !=(site_id,source_id,generation_id,fact["device_local_id"],fact["role"])
        or not 1<=len(payload)<=MAX_MR_MESH_RAW or sha256(payload).hexdigest()!=fact["raw_sha256"]
        or receipt!=json.dumps({"kind":"mr-mesh-link-command","schema":1,"target":asdict(request),
             "address":fact["address"],"task_id":fact["remote_task_id"],"session_id":fact["remote_session_id"],
             "sequence":sequence,"command":MR_MESH_COMMAND,"received_ns":fact["observed_at_ns"],"size":len(payload),
             "raw_sha256":fact["raw_sha256"]},sort_keys=True,separators=(",",":")).encode("ascii")
        or fact["terminal_at_ns"]<fact["observed_at_ns"]
    ):
        raise ValueError("returned MR Mesh-Link original Raw receipt differs")
    records=parse_native_mr_mesh_rows(payload)
    rows=[dict(zip(_MR_MESH_RETURN_FIELDS,record,strict=True)) for record in records]
    if fact["items"]!=rows:
        raise ValueError("returned MR Mesh-Link Facts differ from original Raw")
    return request,sequence,tuple(records)


def _mr_mesh_host_rows(host,fact,payload,*,session,target,address_id,source_id,generation_id,receipt_sha):
    request,sequence,records=_verified_return_mr_mesh(fact,payload,site_id=host.site_id,source_id=source_id,generation_id=generation_id)
    return tuple((session,sequence,i,target,address_id,source_id,generation_id,fact["observed_at_ns"],*record,receipt_sha)
                 for i,record in enumerate(records,1))



_AC_MESH_RETURN_FIELDS=("device_clock","local_ap_name","peer_name","peer_mac","local_mac","reported_state","rssi","rx_packets","tx_packets")


def _verified_return_ac_mesh(fact,payload,*,site_id,source_id,generation_id):
    from netconsole.repositories.v2_persistent_ac_mesh_link import IntegerAcMeshTarget
    from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import parse_native_ac_mesh_rows,_MAX_RAW
    from netconsole.parsers.h3c.ac.mesh_link_parser import C08_MESH_V9
    receipt=fact["source_receipt"].encode("ascii")
    try:
        metadata=json.loads(receipt)
        target=dict(metadata["target"])
        target["source"]=SourceDeviceKey(**target["source"])
        request=IntegerAcMeshTarget(**target)
        sequence=require_id(metadata["sequence"])
    except (TypeError,KeyError,ValueError) as exc:
        raise ValueError("returned AC Mesh-Link source receipt has invalid scope") from exc
    if ((request.site_id,request.source.source_id,request.source.generation_id,request.ac_id,request.role)
            !=(site_id,source_id,generation_id,fact["device_local_id"],fact["role"])
            or not 1<=len(payload)<=_MAX_RAW or sha256(payload).hexdigest()!=fact["raw_sha256"]
            or receipt!=json.dumps({"kind":"ac-mesh-link-v9","schema":1,"target":asdict(request),
                "address":fact["address"],"task_id":fact["remote_task_id"],"session_id":fact["remote_session_id"],
                "sequence":sequence,"command":C08_MESH_V9,"received_ns":fact["observed_at_ns"],"size":len(payload),
                "raw_sha256":fact["raw_sha256"]},sort_keys=True,separators=(",",":")).encode("ascii")
            or fact["terminal_at_ns"]<fact["observed_at_ns"]):
        raise ValueError("returned AC Mesh-Link original Raw receipt differs")
    records=parse_native_ac_mesh_rows(payload)
    if fact["items"]!=[dict(zip(_AC_MESH_RETURN_FIELDS,record,strict=True)) for record in records]:
        raise ValueError("returned AC Mesh-Link Facts differ from original Raw")
    return request,sequence,records


def _ac_mesh_host_rows(host,fact,payload,*,session,target,address_id,source_id,generation_id,receipt_sha):
    _request,sequence,records=_verified_return_ac_mesh(fact,payload,site_id=host.site_id,source_id=source_id,generation_id=generation_id)
    return tuple((session,sequence,i,target,address_id,source_id,generation_id,fact["observed_at_ns"],*record,receipt_sha)
                 for i,record in enumerate(records,1))


def _verify_native_base_return_projection(fact,payload,*,site_id,source_id,generation_id,required=False):
    """Re-use the actual native AC/switch command envelope and parser.

    Older opaque V2 payloads are not claimed as reprojection evidence. A
    claimed JSON native envelope must pass complete exact canonical scope,
    command order/hash and the same business parser; never downgrade damage.
    """
    if fact["operation"] not in _BASE_RETURN_OPERATIONS:
        return False
    if not payload.lstrip().startswith(b"{"):
        if required: raise ValueError("native resource Raw command envelope is required")
        return False
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result: raise ValueError("duplicate resource Raw envelope field")
            result[key]=value
        return result
    envelope=json.loads(payload,object_pairs_hook=unique)
    operation=fact["operation"]
    if operation=="AC_FIT_AP_RESOURCES":
        from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import complete_ac_resource_envelope,_raw_payload,_resource_rows
        from netconsole.repositories.v2_persistent_fit_ap_resources import _resources_json as canonical
        if not complete_ac_resource_envelope(envelope) or _raw_payload(envelope)!=payload:
            raise ValueError("native AC resource Raw command envelope differs")
        projected=_resource_rows(envelope,fact["device_local_id"],fact["observed_at_ns"])
    else:
        from netconsole.application.rail_transit.v2_persistent_switch_ports import IntegerSwitchPortCapture,_capture_commands,_raw_envelope,_reject_cli_error,parse_switch_port_outputs
        from netconsole.repositories.v2_persistent_switch_ports import _ports_json as canonical
        try:
            scope=IntegerSwitchPortCapture(**envelope["scope"])
            commands=envelope["commands"]
            if type(commands) is not list or [entry["command"] for entry in commands]!=list(_capture_commands(scope)):
                raise ValueError("native switch command sequence differs")
            outputs={entry["command"]:entry["output"] for entry in commands}
            if any(type(value) is not str for value in outputs.values()): raise ValueError("native switch Raw output invalid")
        except (KeyError,TypeError,ValueError) as exc:
            raise ValueError("native switch resource Raw envelope differs") from exc
        if ((scope.site_id,scope.source_id,scope.generation_id,scope.device_id,scope.approved_address)
                !=(site_id,source_id,generation_id,fact["device_local_id"],fact["address"])
                or _raw_envelope(scope,fact["observed_at_ns"],outputs)!=payload):
            raise ValueError("native switch Raw capture scope differs")
        for command,value in outputs.items(): _reject_cli_error(command,value,scope.vendor)
        projected=parse_switch_port_outputs(outputs,vendor=scope.vendor)
    expected=fact["items"]
    if operation=="AC_FIT_AP_RESOURCES":
        # The reused legacy parser injects processing-wall-clock updated_at,
        # which is not a command observation. Keep the original stored value,
        # but do not call it a rederived business Fact or replace it on replay.
        # Native receipt/History owns the actual capture timestamp.
        def business(rows):
            if type(rows) not in (tuple,list) or any(type(row) is not dict or type(row.get("updated_at")) is not str
                    or not 1<=len(row["updated_at"])<=64 for row in rows):
                raise ValueError("native AC processing metadata invalid")
            return [{key:value for key,value in row.items() if key!="updated_at"} for row in rows]
        actual_items,bound_items=business(projected),business(expected)
    else:
        actual_items,bound_items=list(projected),expected
    if canonical(actual_items)!=canonical(bound_items):
        raise ValueError("native resource Raw projection differs from committed business Facts")
    return True


def capture_machine_return_facts(
    site, *, source_id: int, generation_id: int, exported_task_ids: object,
    read_raw_pair, operations: frozenset[str] = _BASE_RETURN_OPERATIONS, require_native_base_projection=False,
) -> tuple[list[dict[str, object]], dict[str, bytes], set[int]]:
    """Select bounded, unexported native AC/port results with exact terminal evidence.

    The caller holds independent source/destination authority and supplies its
    native Raw reader. No query starts collection, edits data, or falls back to
    a Current snapshot. Imported machine-transfer Raw is not exported again.
    """
    source_id, generation_id = _positive(source_id, "source_id"), _positive(generation_id, "generation_id")
    seen = _return_task_ids(exported_task_ids)
    if not callable(read_raw_pair) or operations not in (_BASE_RETURN_OPERATIONS, _LLDP_RETURN_OPERATIONS, _OPTICAL_RETURN_OPERATIONS, _HEARTBEAT_RETURN_OPERATIONS, _MR_MESH_RETURN_OPERATIONS, _AC_MESH_RETURN_OPERATIONS):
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
            if management_address_is_closed(static, item.address_id):
                raise ValueError("machine return cannot convey a closed management address period")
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
            if item.operation in {"FIT_AP_OPTICAL","MR_MESH_LINK","AC_MESH_LINK"}:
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
            expected_kind = {"AC_FIT_AP_RESOURCES":"ac","FIT_AP_OPTICAL":"fit_ap","HEARTBEAT":None,"MR_MESH_LINK":"mr","AC_MESH_LINK":"ac"}.get(item.operation,"switch")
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
            if item.operation=="MR_MESH_LINK":
                from netconsole.services.online_mr.v2_native_mesh_projection import parse_native_mr_mesh_rows
                from netconsole.repositories.v2_persistent_mr_mesh_link import read_mr_mesh_observations
                metadata=json.loads(receipt)
                if type(metadata) is not dict: raise ValueError("returned MR Mesh source receipt invalid")
                returned=_normalize_fact({**base,"observed_at_ns":metadata.get("received_ns"),"terminal_at_ns":item.observed_at_ns,
                          "source_receipt":receipt.decode("ascii"),"source_receipt_sha256":item.raw_receipt_sha256,
                          "items":[dict(zip(_MR_MESH_RETURN_FIELDS,record,strict=True)) for record in parse_native_mr_mesh_rows(payload)]})
                request,sequence,records=_verified_return_mr_mesh(returned,payload,site_id=site.site_id,source_id=source_id,generation_id=generation_id)
                if (len(records)!=item.fact_count or request.address_id!=item.address_id
                        or item.raw_locator!=f"mr_mesh_link/session-{item.session_id}/{sequence}.raw"
                        or static.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                                         (source_id,generation_id,request.source.local_device_id)).fetchone()!=(item.device_id,)):
                    raise ValueError("MR Mesh-Link terminal source mapping differs")
                rows=tuple((item.session_id,sequence,i,item.device_id,item.address_id,source_id,generation_id,
                            returned["observed_at_ns"],*record,item.raw_receipt_sha256) for i,record in enumerate(records,1))
                read_mr_mesh_observations(site,rows)
            elif item.operation=="AC_MESH_LINK":
                from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import parse_native_ac_mesh_rows
                from netconsole.repositories.v2_persistent_ac_mesh_link import read_ac_mesh_observations
                metadata=json.loads(receipt)
                if type(metadata) is not dict: raise ValueError("returned AC Mesh source receipt invalid")
                returned=_normalize_fact({**base,"observed_at_ns":metadata.get("received_ns"),"terminal_at_ns":item.observed_at_ns,
                          "source_receipt":receipt.decode("ascii"),"source_receipt_sha256":item.raw_receipt_sha256,
                          "items":[dict(zip(_AC_MESH_RETURN_FIELDS,record,strict=True)) for record in parse_native_ac_mesh_rows(payload)]})
                request,sequence,records=_verified_return_ac_mesh(returned,payload,site_id=site.site_id,source_id=source_id,generation_id=generation_id)
                if (len(records)!=item.fact_count or request.address_id!=item.address_id
                        or item.raw_locator!=f"ac_mesh_link/session-{item.session_id}/{sequence}.raw"
                        or static.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                                         (source_id,generation_id,request.source.local_device_id)).fetchone()!=(item.device_id,)):
                    raise ValueError("AC Mesh-Link terminal source mapping differs")
                rows=tuple((item.session_id,sequence,i,item.device_id,item.address_id,source_id,generation_id,
                            returned["observed_at_ns"],*record,item.raw_receipt_sha256) for i,record in enumerate(records,1))
                read_ac_mesh_observations(site,rows)
            elif item.operation == "HEARTBEAT":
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
                from netconsole.application.rail_transit.v2_persistent_switch_lldp import _verified_switch_lldp_raw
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
                    "items": list(_verified_switch_lldp_raw(payload, metadata.get("vendor", "H3C"))),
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
                elif item.operation == "SWITCH_PORT_INVENTORY":
                    # The new vendor-qualified envelope is rederived below; never
                    # infer a current vendor from the destination Static profile.
                    try:
                        scope = json.loads(payload).get("scope", {})
                    except (ValueError, AttributeError):
                        scope = {}
                    if isinstance(scope, dict) and scope.get("vendor") == "ZTE":
                        capture["vendor"] = "ZTE"
                if json.loads(receipt) != {
                    "kind": kind, "schema": 1, "capture": capture, "session_id": item.session_id,
                    "observed_at_ns": item.observed_at_ns, "size": len(payload), "raw_sha256": fact[7],
                }:
                    raise ValueError("machine return Raw receipt capture scope differs")
                returned = _normalize_fact({**base, "items": items})
                _verify_native_base_return_projection(returned,payload,site_id=site.site_id,source_id=source_id,generation_id=generation_id,required=require_native_base_projection)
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


def _quick_ping_return_items(rows):
    names = ("received_at","outcome","rtt_ms","receipt_sha256","run_sha256")
    return [{"probe_sequence":row[1],**dict(zip(names,row[9:14],strict=True))} for row in rows]


def _verified_return_quick_ping(fact,payload,*,site_id,source_id,generation_id):
    """Reproject exactly three replies/timeouts and the original summary/exit."""
    import base64
    from types import SimpleNamespace
    from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import _facts_rows, _unique
    from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import canonical_quick_ping_receipt
    from netconsole.repositories.v2_persistent_quick_ping_admission import AdmittedQuickPing,QuickPingAdmission
    from netconsole.core.v2_history_index_scope import history_epoch_millis
    packet=json.loads(payload,object_pairs_hook=_unique)
    if type(packet) is not dict or set(packet)!={"completion_proof","raw_pairs"} or _canonical(packet)!=payload:
        raise ValueError("Quick Ping return Raw container invalid")
    proof_body=base64.b64decode(packet["completion_proof"],validate=True)
    proof=json.loads(proof_body,object_pairs_hook=_unique)
    if (type(proof) is not dict or set(proof)!={"kind","schema","admitted","target","address","launch_id","exit_status","directory_id","slots","receipts"}
            or proof["kind"]!="netconsole-v2-quick-ping-native-completion" or type(proof["schema"]) is not int or proof["schema"]!=1
            or json.dumps(proof,sort_keys=True,separators=(",",":")).encode("ascii")!=proof_body
            or sha256(proof_body).hexdigest()!=fact["completion_proof_sha256"] or len(proof_body)>16384
            or type(proof["exit_status"]) is not int or proof["exit_status"] not in {0,1}
            or type(proof["launch_id"]) is not str or _HEX32.fullmatch(proof["launch_id"]) is None):
        raise ValueError("Quick Ping return original completion proof invalid")
    from ipaddress import ip_address
    address=ip_address(proof["address"])
    if str(address)!=proof["address"] or address.is_unspecified or address.is_multicast:
        raise ValueError("Quick Ping return original target invalid")
    a=AdmittedQuickPing(**proof["admitted"])
    t=QuickPingAdmission(**proof["target"])
    if ((a.site_id,a.task_id,a.session_id,a.admission_id)!=(site_id,fact["remote_task_id"],fact["remote_session_id"],t.admission_id)
            or (t.site_id,t.source_id,t.generation_id,t.device_id,t.role,proof["address"])
            !=(site_id,source_id,generation_id,fact["device_local_id"],fact["role"],fact["address"])):
        raise ValueError("Quick Ping return original scope differs")
    pairs,slots,receipts=packet["raw_pairs"],proof["slots"],proof["receipts"]
    if (type(pairs) is not list or type(slots) is not list or type(receipts) is not list
            or not 4<=len(pairs)==len(receipts)<=len(slots)<=8):
        raise ValueError("Quick Ping return bounded exact completion pairs required")
    ids=[proof["directory_id"]]
    for i,slot in enumerate(slots,1):
        if type(slot) is not list or len(slot)!=3 or type(slot[0]) is not int or slot[0]!=i:
            raise ValueError("Quick Ping return slot sequence differs")
        ids.extend(slot[1:])
    if any(type(value) is not str or not _HEX32.fullmatch(value) for value in ids) or len(set(ids))!=len(ids):
        raise ValueError("Quick Ping original slot identities alias")
    records=[]; verified=[]; originals=[]
    for i,pair in enumerate(pairs,1):
        if type(pair) is not list or len(pair)!=4 or type(pair[0]) is not int or pair[0]!=i:
            raise ValueError("Quick Ping return receipt order differs")
        raw=base64.b64decode(pair[2],validate=True); receipt=base64.b64decode(pair[3],validate=True)
        meta=json.loads(receipt,object_pairs_hook=_unique)
        if type(meta) is not dict or pair[1]!=meta.get("received_at"):
            raise ValueError("Quick Ping return original stamp differs")
        canonical,seal=canonical_quick_ping_receipt(i,a,t,proof["address"],raw,pair[1],meta.get("timeout_ms"))
        if canonical!=receipt or asdict(seal)!=receipts[i-1]:
            raise ValueError("Quick Ping return original Raw/receipt differs")
        records.append((raw,pair[1],meta["timeout_ms"]));verified.append(seal);originals.append((i,pair[1],raw,receipt))
    run=SimpleNamespace(claim=SimpleNamespace(admitted=a,approved_target=t,address=proof["address"]),receipts=tuple(verified))
    rows=_facts_rows(SimpleNamespace(launch_id=proof["launch_id"]),run,records,proof["exit_status"])
    if (_quick_ping_return_items(rows)!=fact["items"] or sha256(payload).hexdigest()!=fact["raw_sha256"]
            or min(history_epoch_millis(row[9])*1_000_000 for row in rows)!=fact["observed_at_ns"]):
        raise ValueError("Quick Ping return immutable Facts differ from original projection")
    return t,a,rows,proof,tuple(originals)


def capture_machine_return_quick_ping(site,root,*,source_id,generation_id,exported_task_ids):
    """Export only previously completed, original native Quick Ping runs."""
    import base64
    from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import read_enrolled_quick_ping_completion
    from netconsole.core.v2_history_index_scope import history_epoch_millis
    seen=_return_task_ids(exported_task_ids)
    with closing(site._open("static")) as db:
        if db.execute("SELECT 1 FROM source_generations WHERE source_id=? AND generation_id=? AND generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=?)",(source_id,generation_id,source_id)).fetchone() is None:
            raise PermissionError("Quick Ping return source generation is not current")
    facts=[]; raw={}; selected=set(); budget=0
    with closing(site._open("tasks")) as db:
        candidates=db.execute("SELECT t.task_id,s.session_id FROM quick_ping_admissions a JOIN sessions s USING(session_id) "
            "JOIN tasks t USING(task_id) WHERE s.source_id=? AND s.generation_id=? AND t.state='COMPLETED' ORDER BY t.task_id",
            (require_id(source_id),require_id(generation_id)))
        pending=[]
        try:
            for task,session in candidates:
                if task not in seen:
                    pending.append((task,session))
                    if len(pending)>=MAX_FACTS:
                        break
        finally:
            candidates.close()
    for task,session in pending:
        if len(seen)+len(selected)>=_MAX_EXPORT_TASK_LEDGER:
            if not facts: raise ValueError("machine return exported task ledger is full")
            break
        with closing(site._open("history")) as db:
            launch=db.execute("SELECT launch_id FROM quick_ping_facts WHERE session_id=? AND probe_sequence=0",(session,)).fetchone()
        if launch is None: raise ValueError("completed Quick Ping return has no committed probes")
        with ExitStack() as held:
            result,origin=read_enrolled_quick_ping_completion(site,root,held,task_id=task,
                  session_id=session,capture_launch_id=launch[0],include_raw=True,include_origin=True)
            if origin!="NATIVE_CAPTURE":
                continue
            target,_probes,address,rows,proof,originals=result
        with closing(site._open("static")) as static:
            if management_address_is_closed(static, target.address_id):
                raise ValueError("machine return cannot convey a closed management address period")
        member=f"raw/{task}.bin"
        payload=_canonical({"completion_proof":base64.b64encode(proof).decode("ascii"),
                            "raw_pairs":[[seq,stamp,base64.b64encode(body).decode("ascii"),base64.b64encode(receipt).decode("ascii")] for seq,stamp,body,receipt in originals]})
        fact=_normalize_fact({"remote_task_id":task,"remote_session_id":session,"operation":"QUICK_PING",
             "device_local_id":target.device_id,"address":address,"role":target.role,
             "observed_at_ns":min(history_epoch_millis(row[9])*1_000_000 for row in rows),
             "items":_quick_ping_return_items(rows),"raw_member":member,"raw_sha256":sha256(payload).hexdigest(),
             "completion_proof_sha256":sha256(proof).hexdigest()})
        _verified_return_quick_ping(fact,payload,site_id=site.site_id,source_id=source_id,generation_id=generation_id)
        size=len(payload)+len(_canonical(fact))+256
        if len(payload)>MAX_RAW_BYTES or budget+size>MAX_TRANSFER_BYTES-MAX_RAW_BYTES:
            if not facts: raise ValueError("Quick Ping return observation exceeds package bound")
            break
        budget+=size; facts.append(fact);raw[member]=payload;selected.add(task)
    return facts,raw,selected


_SYSLOG_RETURN_FIELDS=("session_id","raw_stream_id","sequence","run_id","segment_id","transport","source_ip",
    "source_port","received_ns","raw_size","raw_sha256","receipt_sha256","parser","parse_state","format","priority",
    "message","reported_time_text","device_time_with_offset","device_id","address_id","mapping_state")


def _verified_return_syslog(fact,payload,*,site_id,source_id,generation_id,include_radio_events=False,include_original_payloads=False):
    """Validate source allocation, sealed segment, acknowledged close and exact parsed Facts."""
    import base64
    from types import SimpleNamespace
    from netconsole.application.rail_transit.v2_persistent_syslog_segment import PersistentSyslogSeal,_decode
    from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import ClosedSyslogRawRun,_close_payload
    from netconsole.application.rail_transit.v2_persistent_syslog_history import _base_rows
    from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission
    from netconsole.services.local_network_services.syslog_facts_parser import historical_syslog_fact, matches_verified_syslog_fact
    packet=json.loads(payload)
    if type(packet) is not dict or packet.keys()!={"allocation","segment","closed","raw","receipt","facts"} or _canonical(packet)!=payload or packet["facts"]!=fact["items"]:
        raise ValueError("Syslog returned Raw container invalid")
    try:
        allocation=packet["allocation"]; segment=packet["segment"]; closed=ClosedSyslogRawRun(**packet["closed"])
        allocation_keys = {"kind", "schema", "site_id", "launch_id", "run_id", "source_id", "generation_id", "revision"}
        if type(allocation) is not dict or type(allocation.get("schema")) is not int or allocation["schema"] not in (1, 2):
            raise ValueError("invalid original allocation")
        if allocation["schema"] == 2:
            generation_keys = {"ready_marker_sha256", "static_snapshot_sha256"}
            if any(type(allocation.get(key)) is not str or _HEX64.fullmatch(allocation[key]) is None for key in generation_keys):
                raise ValueError("invalid original allocation Static generation")
            allocation_keys |= generation_keys
        if (allocation.keys() != allocation_keys or allocation["kind"]!="netconsole-v2-runtime-syslog-allocation"
                or (allocation["site_id"],allocation["source_id"],allocation["generation_id"])!=(str(site_id),str(source_id),str(generation_id))
                or not _HEX32.fullmatch(allocation["launch_id"]) or not _HEX64.fullmatch(allocation["revision"])):
            raise ValueError("Syslog returned source allocation differs")
        if type(segment) is not dict or segment.keys()!={"scope","revision","segment_id","first_sequence","raw_layer_id","directory_id","raw_id","receipt_id","seal"}:
            raise ValueError("invalid original segment proof")
        scope=IntegerSyslogRawAdmission(*segment["scope"])
        if (scope.site_id,scope.run_id,scope.session_id,scope.raw_stream_id)!=(site_id,int(allocation["run_id"]),int(allocation["run_id"]),int(allocation["run_id"])):
            raise ValueError("Syslog returned native run scope differs")
        if str(scope.run_id)!=allocation["run_id"] or segment["revision"]!=allocation["revision"]:
            raise ValueError("Syslog original run identity differs")
        ids=[segment[key] for key in ("raw_layer_id","directory_id","raw_id","receipt_id")]+[closed.marker_file_id]
        if any(type(value) is not str or not _HEX32.fullmatch(value) for value in ids) or len(set(ids))!=len(ids):
            raise ValueError("Syslog segment native IDs alias")
        seal=PersistentSyslogSeal(**segment["seal"]); number=require_id(segment["segment_id"]); first=require_id(segment["first_sequence"])
        if (closed.run_directory_id!=segment["directory_id"] or type(closed.segments) is not int or type(closed.records) is not int
                or not 1<=number<=closed.segments<=closed.records or not _HEX64.fullmatch(closed.chain_sha256)
                or (number==1 and first!=1) or first<number or first+seal.count-1>closed.records-(closed.segments-number)
                or (number==closed.segments and first+seal.count-1!=closed.records)
                or sha256(_close_payload(scope,segment["revision"],closed.run_directory_id,closed.segments,closed.records,closed.chain_sha256)).hexdigest()!=closed.marker_sha256
                or sha256(_canonical({"allocation":allocation,"segment":segment,"closed":packet["closed"]})).hexdigest()!=fact["segment_proof_sha256"]):
            raise ValueError("Syslog closed witness differs")
        raw=base64.b64decode(packet["raw"],validate=True); receipt=base64.b64decode(packet["receipt"],validate=True)
    except (TypeError,KeyError,ValueError,AttributeError) as exc:
        raise ValueError("Syslog original segment proof invalid") from exc
    slot=SimpleNamespace(scope=scope,settings_revision=segment["revision"],segment_id=number,first_sequence=first)
    verified=_decode(slot,seal,raw,receipt)
    base=_base_rows(slot,seal,verified)
    if len(fact["items"])!=len(base) or sha256(payload).hexdigest()!=fact["raw_sha256"]:
        raise ValueError("Syslog returned Fact count differs")
    rows=[]
    for item,expected,(envelope,_proof) in zip(fact["items"],base,verified,strict=True):
        if item.keys()!=set(_SYSLOG_RETURN_FIELDS):
            raise ValueError("invalid source Syslog Fact shape")
        row=tuple(item[key] for key in _SYSLOG_RETURN_FIELDS)
        projected=(*expected,*row[-3:])
        if not matches_verified_syslog_fact(row, projected, verified_payload=envelope.payload):
            raise ValueError("Syslog returned Fact differs from original segment")
        if row[-1]=="MAPPED":
            require_id(row[-3]);require_id(row[-2])
        elif row[-1] not in {"UNMAPPED","AMBIGUOUS"} or row[-3] is not None or row[-2] is not None:
            raise ValueError("Syslog returned source identity was not originally mapped")
        rows.append(historical_syslog_fact(row, projected, verified_payload=envelope.payload))
    if min(row[8] for row in rows)!=fact["observed_at_ns"] or fact["terminal_at_ns"]<max(row[8] for row in rows):
        raise ValueError("Syslog original receive/terminal clocks differ")
    if include_radio_events:
        from netconsole.services.local_network_services.v2_syslog_radio_event import classify_verified_syslog_radio_event
        events=tuple(classify_verified_syslog_radio_event(envelope.payload,parsed=row[13]=="PARSED")
                     for row,(envelope,_proof) in zip(rows,verified,strict=True))
        result=(tuple(rows),raw,receipt,packet,events)
        if include_original_payloads:
            result+=(tuple(envelope.payload for envelope,_proof in verified),)
        return result
    return tuple(rows),raw,receipt,packet


def capture_machine_return_syslog(runtime,site,root,*,source_id,generation_id,exported_task_ids,
                                  runtime_run_evidence,read_segment):
    """Use original retained native seals, no current-IP-only historical reconstruction."""
    import base64
    from netconsole.storage.v2_catalog_operator_receipt import _protected_profile
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    if not callable(runtime_run_evidence) or not callable(read_segment):
        raise PermissionError("Syslog return evidence reader is not installed")
    seen=_return_task_ids(exported_task_ids); facts=[]; raw={}; selected=set(); budget=0
    location=runtime._selection.location
    with _protected_profile(location.directory) as control:
        if (control.volume_id,control.file_id)!=(location.volume_id,location.file_id): raise PermissionError("Syslog return allocation profile changed")
        # Select current-source tasks before applying the package item cap.
        # Otherwise >MAX_FACTS older-generation segments would starve every
        # later valid run. Bound scan work rather than silently omitting data.
        pending=[]; scan=0; previous_run=None; allocation=None
        with closing(site._open("history")) as db:
            _verify_collection_schema(db,"history")
            rows=db.execute("SELECT task_id,session_id,raw_locator FROM collection_history_index WHERE operation='SYSLOG' AND outcome='OBSERVED' ORDER BY task_id")
            try:
                for task,session,locator in rows:
                    scan+=1
                    if scan>_MAX_EXPORT_TASK_LEDGER*2:
                        raise ValueError("Syslog return history exceeds bounded selection; existing committed range not fully scanned")
                    if task in seen or (type(locator) is str and locator.startswith("machine-transfer/")): continue
                    match=re.fullmatch(r"syslog/run-([1-9][0-9]*)-session-([1-9][0-9]*)-stream-([1-9][0-9]*)/([1-9][0-9]*)\.raw",locator or "")
                    if match is None: raise ValueError("Syslog returned native locator invalid")
                    run,native_session,stream,number=map(int,match.groups())
                    if run!=previous_run:
                        with ExitStack() as one:
                            handle,_=_pin_raw_object(control,location.directory/f"syslog-runtime-site-{site.site_id}-run-{run}-allocated.proof",one)
                            body=control.api.read_snapshot(handle,control.api.snapshot_length(handle,4096))
                            allocation=json.loads(body)
                        if (type(allocation) is not dict or allocation.get("kind")!="netconsole-v2-runtime-syslog-allocation"
                                or allocation.get("site_id")!=str(site.site_id) or allocation.get("run_id")!=str(run)
                                or any(type(allocation.get(key)) is not str or re.fullmatch(r"[1-9][0-9]{0,18}",allocation[key]) is None for key in ("source_id","generation_id"))):
                            raise ValueError("Syslog return allocation scope invalid")
                        previous_run=run
                    if (allocation["source_id"],allocation["generation_id"])!=(str(source_id),str(generation_id)):
                        continue
                    pending.append((task,session,run,native_session,stream,number))
                    if len(pending)>=MAX_FACTS: break
            finally: rows.close()
        for task,terminal_session,run,session,stream,number in pending:
            if len(seen)+len(selected)>=_MAX_EXPORT_TASK_LEDGER:
                if not facts: raise ValueError("machine return task ledger full")
                break
            with ExitStack() as proofs:
                path=location.directory/f"syslog-runtime-site-{site.site_id}-run-{run}-allocated.proof"
                handle,_=_pin_raw_object(control,path,proofs)
                body=control.api.read_snapshot(handle,control.api.snapshot_length(handle,4096))
                allocation=json.loads(body)
                if type(allocation) is not dict: raise ValueError("Syslog return original allocation invalid")
                # Skip independently recorded other generation; never claim its observations as this source.
                if (allocation.get("source_id"),allocation.get("generation_id"))!=(str(source_id),str(generation_id)):
                    continue
                evidence,closed=runtime_run_evidence(runtime,control,proofs,site,run,session,stream)
                retained=evidence.read(number)
                bound,full,payload,receipt=read_segment(runtime,site,root,evidence,closed,run,session,stream,number)
                if (bound.task_id,bound.session_id)!=(task,terminal_session):
                    raise PermissionError("Syslog return terminal identity differs")
                slot=retained.slot
                proof={"allocation":allocation,"segment":{"scope":[site.site_id,run,session,stream],"revision":slot.settings_revision,
                      "segment_id":number,"first_sequence":slot.first_sequence,"raw_layer_id":slot.raw_layer_id,
                      "directory_id":slot.run_directory_id,"raw_id":slot.raw_file_id,"receipt_id":slot.receipt_file_id,
                      "seal":asdict(retained.seal)},"closed":asdict(closed)}
            # A previously mapped address must still carry the original source
            # IP in that exact source-side address ID, otherwise decline rather
            # than invent a new association. Unmapped/ambiguous stay unchanged.
            with closing(site._open("static")) as db:
                for row in full:
                    if row[-1]=="MAPPED" and db.execute("SELECT address FROM management_addresses WHERE device_id=? AND address_id=?",(row[-3],row[-2])).fetchone()!=(row[6],):
                        raise PermissionError("Syslog original source address no longer has exact matching identity")
            items=[dict(zip(_SYSLOG_RETURN_FIELDS,row,strict=True)) for row in full]
            container=_canonical({**proof,"raw":base64.b64encode(payload).decode("ascii"),"receipt":base64.b64encode(receipt).decode("ascii"),"facts":items})
            member=f"raw/{task}.bin"
            fact=_normalize_fact({"remote_task_id":task,"remote_session_id":terminal_session,"operation":"SYSLOG",
                  "device_local_id":None,"address":None,"role":None,"observed_at_ns":min(row[8] for row in full),
                  "terminal_at_ns":bound.observed_at_ns,"items":items,
                  "raw_member":member,"raw_sha256":sha256(container).hexdigest(),"segment_proof_sha256":sha256(_canonical(proof)).hexdigest()})
            _verified_return_syslog(fact,container,site_id=site.site_id,source_id=source_id,generation_id=generation_id)
            size=len(container)+len(_canonical(fact))+256
            if len(container)>MAX_RAW_BYTES or budget+size>MAX_TRANSFER_BYTES-MAX_RAW_BYTES:
                if not facts: raise ValueError("Syslog return segment exceeds package bound")
                break
            budget+=size;facts.append(fact);raw[member]=container;selected.add(task)
    return facts,raw,selected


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


class MachineReturnPublicationUnconfirmed(OSError):
    """An export may already exist; keep evidence and reconcile before retry."""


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
    if len({item["local_id"] for item in normalized_resources}) != len(normalized_resources):
        raise ValueError("machine transfer contains duplicate resource identities")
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
        if type(payload) is not bytes or not payload or len(payload) > MAX_RAW_BYTES or sha256(payload).hexdigest() != fact["raw_sha256"]:
            raise ValueError("returned Raw payload does not match its fact")
        if fact["operation"] == "SWITCH_LLDP":
            _verified_return_lldp(fact, payload, site_id=site_id, source_id=source_id, generation_id=generation_id)
        if fact["operation"] == "FIT_AP_OPTICAL":
            _verified_return_optical(fact, payload, site_id=site_id, source_id=source_id, generation_id=generation_id)
        if fact["operation"] == "HEARTBEAT":
            _verified_return_heartbeat(fact,payload,site_id=site_id,source_id=source_id,generation_id=generation_id)
        if fact["operation"] == "QUICK_PING":
            _verified_return_quick_ping(fact,payload,site_id=site_id,source_id=source_id,generation_id=generation_id)
        if fact["operation"] == "SYSLOG":
            _verified_return_syslog(fact,payload,site_id=site_id,source_id=source_id,generation_id=generation_id)
        if fact["operation"] == "MR_MESH_LINK":
            _verified_return_mr_mesh(fact,payload,site_id=site_id,source_id=source_id,generation_id=generation_id)
        if fact["operation"] == "AC_MESH_LINK":
            _verified_return_ac_mesh(fact,payload,site_id=site_id,source_id=source_id,generation_id=generation_id)
        raw_items.append((member, payload))
    if len({name for name, _ in raw_items}) != len(raw_items):
        raise ValueError("returned Raw members must be unique")
    if type(raw) is not dict or set(raw) != {name for name, _ in raw_items}:
        raise ValueError("machine transfer contains unreferenced Raw")
    raw_items.sort()
    manifest = _canonical({
        "kind": "netconsole-v2-machine-transfer", "schema": 2 if any("device_metadata" in row for row in normalized_resources) else 1, "site_id": site_id,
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
    published = False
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
        published = True
        if _read_package(destination)[0] != package_id:
            raise ValueError("published machine transfer failed exact readback")
    except (OSError, ValueError, RuntimeError, BadZipFile) as exc:
        if published:
            raise MachineReturnPublicationUnconfirmed("published machine package readback unconfirmed") from exc
        raise
    finally:
        try:
            staging.unlink(missing_ok=True)
        except OSError as exc:
            if published:
                raise MachineReturnPublicationUnconfirmed("published machine package cleanup unconfirmed") from exc
            raise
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
        if type(manifest) is not dict or set(manifest) != _MANIFEST_KEYS or manifest.get("kind") != "netconsole-v2-machine-transfer" or type(manifest.get("schema")) is not int or manifest["schema"] not in (1,2):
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
        if len({item["local_id"] for item in resources}) != len(resources):
            raise ValueError("machine transfer contains duplicate resource identities")
        if manifest["schema"] != (2 if any("device_metadata" in item for item in resources) else 1):
            raise ValueError("machine transfer metadata version does not match the resources")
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
            if not payload or len(payload) > MAX_RAW_BYTES or sha256(payload).hexdigest() != fact["raw_sha256"]:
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
            if fact["operation"] == "QUICK_PING":
                _verified_return_quick_ping(fact,payload,site_id=manifest["site_id"],source_id=manifest["source_id"],generation_id=manifest["generation_id"])
            if fact["operation"] == "SYSLOG":
                _verified_return_syslog(fact,payload,site_id=manifest["site_id"],source_id=manifest["source_id"],generation_id=manifest["generation_id"])
            if fact["operation"] == "MR_MESH_LINK":
                _verified_return_mr_mesh(fact,payload,site_id=manifest["site_id"],source_id=manifest["source_id"],generation_id=manifest["generation_id"])
            if fact["operation"] == "AC_MESH_LINK":
                _verified_return_ac_mesh(fact,payload,site_id=manifest["site_id"],source_id=manifest["source_id"],generation_id=manifest["generation_id"])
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

    def transaction_guard(self):
        # Import is exclusively stopped by the runtime owner; retain the
        # short transaction gate when the backing site exposes one.
        guard = getattr(self._site, "transaction_guard", None)
        return guard() if guard is not None else nullcontext()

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
    except OSError as exc:
        raise ValueError("machine transfer import ledger is invalid") from exc
    return _decode_import_ledger(encoded)


def _decode_import_ledger(encoded: bytes) -> list[dict[str, object]]:
    """Validate identical ledger semantics for local imports and pinned readers."""
    if type(encoded) is not bytes or len(encoded) > MAX_TRANSFER_BYTES:
        raise ValueError("machine transfer import ledger exceeds bound")
    try:
        value = json.loads(encoded)
        if encoded != _canonical(value):
            raise ValueError("machine transfer import ledger is not canonical")
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("machine transfer import ledger is invalid") from exc
    if type(value) is not dict or set(value) != {"schema", "packages"} or value["schema"] != 1 or type(value["packages"]) is not list:
        raise ValueError("machine transfer import ledger is invalid")
    packages = value["packages"]
    seen_packages = set()
    revisions_by_source: dict[tuple[int, int], set[int]] = {}
    bindings_by_source: dict[tuple[int, int], dict[int, int]] = {}
    tasks_by_source: dict[tuple[int, int], set[int]] = {}
    for entry in packages:
        if type(entry) is not dict or set(entry) != _LEDGER_ENTRY_KEYS:
            raise ValueError("machine transfer import ledger entry is invalid")
        if type(entry["package_id"]) is not str or _HEX64.fullmatch(entry["package_id"]) is None:
            raise ValueError("machine transfer import ledger package identity is invalid")
        if entry["package_id"] in seen_packages:
            raise ValueError("machine transfer import ledger contains duplicate package identity")
        seen_packages.add(entry["package_id"])
        source_id = _positive(entry["source_id"], "ledger source_id")
        generation_id = _positive(entry["generation_id"], "ledger generation_id")
        revision = _positive(entry["revision"], "ledger revision")
        scope = source_id, generation_id
        revisions = revisions_by_source.setdefault(scope, set())
        if revision in revisions:
            raise ValueError("machine transfer import ledger contains duplicate revision")
        revisions.add(revision)
        for field in ("device_bindings", "task_bindings"):
            bindings = entry[field]
            if type(bindings) is not list or any(type(pair) is not list or len(pair) != 2 for pair in bindings):
                raise ValueError(f"machine transfer import ledger {field} are invalid")
            remote_ids = set()
            local_ids = set()
            for remote, local in bindings:
                remote, local = _positive(remote, f"ledger {field} remote identity"), _positive(local, f"ledger {field} host identity")
                if remote in remote_ids or local in local_ids:
                    raise ValueError(f"machine transfer import ledger {field} contain duplicate identity")
                remote_ids.add(remote)
                local_ids.add(local)
                if field == "device_bindings":
                    previous = bindings_by_source.setdefault(scope, {}).get(remote)
                    if previous is not None and previous != local:
                        raise ValueError("machine transfer import ledger device binding drift")
                    bindings_by_source[scope][remote] = local
                else:
                    tasks = tasks_by_source.setdefault(scope, set())
                    if remote in tasks:
                        raise ValueError("machine transfer import ledger contains duplicate task identity")
                    tasks.add(remote)
    for scope, revisions in revisions_by_source.items():
        # Positive unique revisions must fill [1, max] exactly. Never allocate
        # a range proportional to an untrusted revision from a tiny ledger.
        if len(revisions) != max(revisions):
            raise ValueError(f"machine transfer import ledger revision sequence is invalid for {scope}")
    return packages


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


def _read_final_import_checkpoint(ledger_path: Path, entry, manifest, package_id):
    """Validate an exact final marker without removing the recovery evidence."""
    marker = ledger_path.with_name("import-pending.json")
    if not marker.exists() and not marker.is_symlink():
        return None
    if marker.is_symlink() or marker.stat().st_size > MAX_TRANSFER_BYTES:
        raise ValueError("machine transfer pending import checkpoint is invalid")
    observed = marker.read_bytes()
    try:
        previous = json.loads(observed)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("machine transfer pending import checkpoint is invalid") from None
    scope = {
        "site_id": manifest["site_id"], "source_id": manifest["source_id"],
        "generation_id": manifest["generation_id"], "revision": manifest["revision"], "package_id": package_id,
    }
    if (type(previous) is not dict or observed != _canonical(previous)
            or previous.keys() != scope.keys() | {"schema", "bindings", "tasks", "inflight"}
            or any(previous.get(key) != value for key, value in scope.items())
            or previous["schema"] != 2 or previous["inflight"] is not None
            or previous["bindings"] != entry["device_bindings"]
            or type(previous["tasks"]) is not list
            or any(type(row) is not list or len(row) != 3 for row in previous["tasks"])
            or [row[:2] for row in previous["tasks"]] != entry["task_bindings"]):
        raise ValueError("machine transfer previous import is unconfirmed; reconcile before retry")
    records = [tuple(_positive(value, "final checkpoint task identity") for value in row)
               for row in previous["tasks"]]
    if len({row[2] for row in records}) != len(records):
        raise ValueError("machine transfer previous import is unconfirmed; final checkpoint sessions overlap")
    return marker, observed, records


@contextmanager
def _hold_import_checkpoint(ledger_path: Path, manifest, package_id, *, empty_static=False):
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
        if (
            old_scope == scope and previous.keys() == scope.keys() | {"schema", "bindings", "tasks", "inflight"}
            and previous["schema"] == 2 and type(previous["tasks"]) is list
            and (
                type(previous["bindings"]) is list
                # A fact-only package cannot have allocated a Static resource.
                # Its empty Static phase may be recorded again, but never infer
                # an unfinished resource binding or ignore a task checkpoint.
                or empty_static and previous["bindings"] is None
                and previous["tasks"] == [] and previous["inflight"] is None
            )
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


def _has_unconfirmed_machine_admission(site, fact, *, source_id, generation_id) -> bool:
    """Return whether the pre-admission checkpoint already has a durable Tasks row."""
    operation = fact["operation"]
    if operation == "QUICK_PING":
        # Quick Ping uses its own admission schema; without an exact admission
        # identity it is not safe to infer that no local allocation happened.
        return True
    if operation == "SYSLOG":
        scope = (operation, None, None, None, None, None, None, fact["observed_at_ns"])
    else:
        target = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, fact["device_local_id"]))
        if target is None:
            raise ValueError("machine transfer checkpoint target is missing")
        address_id = _address_id(site, target, fact["role"], fact["address"], observed_at_ns=fact["observed_at_ns"])
        scope = (
            operation, source_id, generation_id, target, address_id, fact["role"], fact["observed_at_ns"],
        )
    with closing(site._open("tasks")) as db:
        if operation == "SYSLOG":
            rows = db.execute(
                "SELECT task_id FROM collection_admissions "
                "WHERE operation=? AND source_id IS NULL AND generation_id IS NULL "
                "AND device_id IS NULL AND address_id IS NULL AND role IS NULL AND admitted_at_ns=? LIMIT 2",
                (scope[0], scope[7]),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT task_id FROM collection_admissions "
                "WHERE operation=? AND source_id=? AND generation_id=? AND device_id=? "
                "AND address_id=? AND role=? AND admitted_at_ns=? LIMIT 2",
                scope,
            ).fetchall()
    return bool(rows)


def _recover_unconfirmed_quick_ping_admission(site, package_id, fact, payload, *, source_id, generation_id):
    """Recover one exact Quick Ping admission left before checkpoint binding."""
    if fact["operation"] != "QUICK_PING":
        return None
    target = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, fact["device_local_id"]))
    if target is None:
        raise ValueError("unfinished Quick Ping source mapping differs")
    address_id = _address_id(site, target, fact["role"], fact["address"], observed_at_ns=fact["observed_at_ns"])
    with closing(site._open("tasks")) as db:
        rows = db.execute(
            "SELECT t.state,a.admission_id,t.task_id,s.session_id,s.source_id,s.generation_id,"
            "a.device_id,a.address_id,a.role FROM quick_ping_admissions a "
            "JOIN sessions s USING(session_id) JOIN tasks t USING(task_id) "
            "WHERE s.source_id=? AND s.generation_id=? AND a.device_id=? AND a.address_id=? "
            "AND a.role=? AND t.state='ADMITTED' LIMIT 2",
            (source_id, generation_id, target, address_id, fact["role"]),
        ).fetchall()
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("unfinished Quick Ping has no unique exact admission")
    state, _admission_id, task, session, row_source, row_generation, device, row_address, role = rows[0]
    if (state, row_source, row_generation, device, row_address, role) != (
        "ADMITTED", source_id, generation_id, target, address_id, fact["role"],
    ):
        raise ValueError("unfinished Quick Ping admission scope differs")
    locator, receipt = _returned_raw_evidence(package_id, fact, payload)
    raw_path = site.directory / "raw" / locator
    receipt_path = raw_path.with_suffix(".receipt")
    from netconsole.repositories.v2_persistent_collection_tasks import _read_bounded
    existing = raw_path.exists() or receipt_path.exists()
    if existing:
        for path, expected, limit in ((raw_path, payload, MAX_RAW_BYTES), (receipt_path, receipt, 4096)):
            if path.resolve() != path.absolute() or path.is_symlink() or not path.is_file():
                raise ValueError("unfinished Quick Ping Raw evidence is incomplete or redirected")
            if _read_bounded(path, limit) != expected:
                raise ValueError("unfinished Quick Ping Raw evidence differs")
    expected_rows = _quick_ping_host_rows(
        site, fact, payload, task=task, session=session, target=target, address_id=address_id,
        source_id=source_id, generation_id=generation_id,
    )
    if len(expected_rows) != 3:
        raise ValueError("unfinished Quick Ping requires exactly three probe facts")
    with closing(site._open("history")) as db:
        saved = tuple(db.execute(
            "SELECT * FROM quick_ping_facts WHERE session_id=? ORDER BY probe_sequence", (session,),
        ).fetchall())
        evidence = db.execute(
            "SELECT * FROM quick_ping_completion_evidence WHERE session_id=?", (session,),
        ).fetchone()
    if saved and saved != expected_rows:
        raise ValueError("unfinished Quick Ping History facts differ")
    if evidence is not None:
        if not saved or not existing:
            raise ValueError("unfinished Quick Ping completion evidence lacks exact three-probe Raw")
        from netconsole.repositories.v2_persistent_quick_ping_facts import _facts_content_sha256
        proof = _quick_ping_import_proof(package_id, fact, sha256(receipt).hexdigest(), locator)
        expected_evidence = (
            session, task, expected_rows[0][-1], _facts_content_sha256(expected_rows),
            sha256(proof).hexdigest(), proof,
        )
        if evidence != expected_evidence:
            raise ValueError("unfinished Quick Ping completion evidence differs")
    elif saved:
        raise ValueError("unfinished Quick Ping Facts lack completion evidence")
    return [fact["remote_task_id"], task, session]


def _recover_unconfirmed_collection_admission(site, fact, *, source_id, generation_id):
    """Recover one exact ordinary admission left before checkpoint binding."""
    operation = fact["operation"]
    if operation in {"QUICK_PING"}:
        return None
    if operation == "SYSLOG":
        scope = (operation, None, None, None, None, None, None, fact["observed_at_ns"])
    else:
        target = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, fact["device_local_id"]))
        if target is None:
            raise ValueError("unfinished collection source mapping differs")
        address_id = _address_id(site, target, fact["role"], fact["address"], observed_at_ns=fact["observed_at_ns"])
        scope = (operation, source_id, generation_id, target, address_id, fact["role"], fact["observed_at_ns"])
    with closing(site._open("tasks")) as db:
        _verify_collection_schema(db, "tasks")
        if operation == "SYSLOG":
            rows = db.execute(
                "SELECT t.state,t.task_id,s.session_id,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,"
                "c.raw_locator,c.completed_at_ns,c.outcome,c.fact_count FROM tasks t "
                "JOIN sessions s USING(task_id) JOIN collection_admissions c "
                "ON c.task_id=t.task_id AND c.session_id=s.session_id "
                "WHERE t.state='ADMITTED' AND c.operation=? AND c.source_id IS NULL "
                "AND c.generation_id IS NULL AND c.device_id IS NULL AND c.address_id IS NULL "
                "AND c.role IS NULL AND c.admitted_at_ns=? LIMIT 2",
                (scope[0], scope[7]),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT t.state,t.task_id,s.session_id,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,"
                "c.raw_locator,c.completed_at_ns,c.outcome,c.fact_count FROM tasks t "
                "JOIN sessions s USING(task_id) JOIN collection_admissions c "
                "ON c.task_id=t.task_id AND c.session_id=s.session_id "
                "WHERE t.state='ADMITTED' AND c.operation=? AND c.source_id=? "
                "AND c.generation_id=? AND c.device_id=? AND c.address_id=? AND c.role=? "
                "AND c.admitted_at_ns=? LIMIT 2",
                scope,
            ).fetchall()
    if not rows:
        return None
    if len(rows) != 1 or rows[0][3:] != (None, None, None, None, None, None, None):
        raise ValueError("unfinished collection admission has no exact unclaimed task")
    task, session = require_id(rows[0][1]), require_id(rows[0][2])
    with closing(site._open("history")) as history:
        if history.execute("SELECT 1 FROM collection_history_index WHERE task_id=? LIMIT 1", (task,)).fetchone() is not None:
            raise ValueError("unfinished collection admission has conflicting History")
    return [fact["remote_task_id"], task, session]


def _validate_import_bindings(site, source_id, generation_id, resources, saved, *, restore_missing=False,
                              superseded_remotes=frozenset(), completed_observation_times=None):
    if type(saved) is not list or any(type(row) is not list or len(row) != 2 for row in saved):
        raise ValueError("machine transfer completed Static bindings are invalid")
    bindings = {_positive(remote, "remote device"): _positive(local, "host device") for remote, local in saved}
    if (
        len(bindings) != len(saved)
        or len(set(bindings.values())) != len(bindings)
        or set(bindings) != {item["local_id"] for item in resources}
    ):
        raise ValueError("machine transfer completed Static resource scope differs")
    by_remote = {item["local_id"]: item for item in resources}
    for remote, local in bindings.items():
        device = site.device(local)
        if site.resolve_source_device(SourceDeviceKey(source_id, generation_id, remote)) != local or device is None:
            raise ValueError("machine transfer completed Static identity changed; no replay")
        if by_remote[remote]["op"] == "retire" and not device[2]:
            raise ValueError("machine transfer completed Static retirement state differs")
        if by_remote[remote]["op"] == "upsert" and device[2]:
            raise ValueError("machine transfer completed Static resource is retired")
    # A later committed delta from the same enrolled source can add a role
    # without changing the original identity. The old package is historical
    # evidence, not an authoritative specification of the successor Static.
    # Verify the original edges first; never restore old Static over a
    # superseding resource or accept drift in an originally claimed role.
    historical_remotes = set(superseded_remotes)
    historical_stamps = {}
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        if completed_observation_times is not None:
            for remote, device_id in bindings.items():
                item = by_remote[remote]
                if item["op"] == "retire":
                    continue
                stamp = completed_observation_times.get(remote)
                if stamp is None:
                    stamp = _completed_static_role_swap_stamp(db, device_id, item, remote in superseded_remotes)
                if stamp is None:
                    continue
                historical_stamps[remote] = stamp
                addresses = db.execute(
                    "SELECT address_id,role FROM management_addresses WHERE device_id=?", (device_id,),
                ).fetchall()
                if any(management_address_role_at(db, address_id, role, stamp) != role for address_id, role in addresses):
                    historical_remotes.add(remote)
        if historical_remotes:
            for remote in historical_remotes:
                local, item = bindings[remote], by_remote[remote]
                if item["op"] == "retire":
                    continue
                if db.execute("SELECT kind FROM devices WHERE device_id=?", (local,)).fetchone() != (item["kind"],):
                    raise ValueError("machine transfer completed Static device kind differs")
                rows = _return_resource_roles(db, local, historical_stamps.get(remote))
                expected = {role: address for role, address in (("PRIMARY", item["primary_address"]), ("BACKUP", item["backup_address"])) if address is not None}
                actual = dict(rows)
                if len(actual) != len(rows) or any(actual.get(role) != address for role,address in expected.items()):
                    raise ValueError("machine transfer completed Static address binding differs")
                if any(db.execute("SELECT 1 FROM ports WHERE device_id=? AND name=?", (local, port)).fetchone() is None for port in item["ports"]):
                    raise ValueError("machine transfer completed Static port binding differs")
                controller = item["controller_local_id"]
                if controller is not None:
                    controller_id = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, controller))
                    if controller_id is None or db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (local,)).fetchone() != (controller_id,):
                        raise ValueError("machine transfer completed Static FIT-AP controller differs")
    if restore_missing:
        _ensure_imported_static_increment(site, source_id, generation_id,
            [item for item in resources if item["local_id"] not in historical_remotes], bindings)
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        for remote, local in bindings.items():
            item = by_remote[remote]
            if item["op"] == "retire":
                if db.execute("SELECT retired FROM devices WHERE device_id=?", (local,)).fetchone() != (1,):
                    raise ValueError("machine transfer completed Static retirement state differs")
                continue
            expected = {
                role: address
                for role, address in (("PRIMARY", item["primary_address"]), ("BACKUP", item["backup_address"]))
                if address is not None
            }
            stamp = historical_stamps.get(remote) if remote in historical_remotes else None
            actual_rows = _return_resource_roles(db, local, stamp)
            actual = dict(actual_rows)
            if (
                len(actual_rows) != len(actual)
                or any(actual.get(role) != address for role,address in expected.items())
                or remote not in superseded_remotes and actual != expected
            ):
                raise ValueError("machine transfer completed Static address binding differs")
    return bindings


def _completed_static_role_swap_stamp(db, device_id, resource, superseded):
    """Find the recorded earlier pair for a ledger-bound resource without observations."""
    backup = resource["backup_address"]
    if not resource["primary_address"] or (backup is None and not superseded):
        return None
    if not management_address_role_swap_schema_present(db):
        return None
    event = db.execute(
        """SELECT s.changed_at_ns FROM management_address_role_swaps AS s
           JOIN management_addresses AS p ON p.address_id=s.primary_address_id AND p.device_id=s.device_id
           JOIN management_addresses AS b ON b.address_id=s.backup_address_id AND b.device_id=s.device_id
           WHERE s.device_id=? AND p.address=? AND (? IS NULL OR b.address=?)
           ORDER BY s.changed_at_ns DESC LIMIT 1""",
        (device_id, resource["primary_address"], backup, backup),
    ).fetchone()
    return event[0] - 1 if event else None


def _return_resource_roles(db, device_id, stamp):
    rows = db.execute("SELECT address_id,role,address FROM management_addresses WHERE device_id=?", (device_id,)).fetchall()
    if stamp is None:
        return [(role, address) for _, role, address in rows]
    return [(management_address_role_at(db, address_id, role, stamp), address) for address_id, role, address in rows]


def _existing_return_ports(site, device_id, requested):
    """One read of only this device's requested, package-bounded port names."""
    if not requested:
        return set()
    placeholders = ",".join("?" for _ in requested)
    with closing(site._open("static")) as db:
        return {row[0] for row in db.execute(
            f"SELECT name FROM ports WHERE device_id=? AND name IN ({placeholders})",
            (device_id, *requested),
        )}


def _ensure_imported_static_increment(site, source_id, generation_id, resources, bindings):
    """Restore only missing Static edges from an already bound package delta."""
    additions = _plan_resource_address_additions(site, source_id, generation_id, resources)
    address_additions = []
    relations = []
    ports = []
    for item in resources:
        if item["op"] == "retire":
            continue
        mapped = bindings[item["local_id"]]
        if item["local_id"] in additions:
            with closing(site._open("static")) as db:
                current = db.execute(
                    "SELECT name,kind,org_id FROM devices WHERE device_id=? AND retired=0", (mapped,),
                ).fetchone()
            if current is None:
                raise ValueError("machine transfer Static increment target is missing")
            address_additions.append((
                mapped, current, item["primary_address"], item["backup_address"], additions[item["local_id"]],
            ))
        existing_ports = _existing_return_ports(site, mapped, item["ports"])
        for port in item["ports"]:
            if port not in existing_ports:
                ports.append((mapped, port))
        controller = item["controller_local_id"]
        if controller is not None:
            controller_id = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, controller))
            if controller_id is None:
                raise ValueError("FIT-AP controller is not present in the same machine package")
            with closing(site._open("static")) as db:
                relation = db.execute(
                    "SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (mapped,),
                ).fetchone()
            if relation is not None and relation != (controller_id,):
                raise ValueError("FIT-AP is associated with a different AC")
            if relation is None:
                relations.append((mapped, controller_id))
    for mapped, current, primary, backup, expected_roles in address_additions:
        site.add_managed_device_addresses(
            mapped, current[0], kind=current[1], org_id=current[2],
            primary_address=primary, backup_address=backup, expected_roles=expected_roles,
        )
    for mapped, port in ports:
        site.register_port(mapped, port)
    for fit_ap, controller in relations:
        site.enroll_fit_ap(fit_ap, controller)


def _validate_resource_revisions(resources, prior, base_revision):
    """Reject a delta whose per-resource base is stale or fabricated."""
    prior_resources = {
        remote
        for entry in prior
        for remote, _local in entry["device_bindings"]
    }
    for item in resources:
        expected = item["expected_revision"]
        required = base_revision if item["local_id"] in prior_resources else 0
        if expected != required:
            raise ValueError("machine transfer resource revision is stale or mismatched")


def _address_id(site, device_id: int, role: str, address: str, *, observed_at_ns: int | None = None) -> int:
    from netconsole.repositories.v2_persistent_management_address import management_address_id_at

    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        if observed_at_ns is None:
            rows = db.execute(
                "SELECT address_id FROM management_addresses WHERE device_id=? AND role=? AND address=? ORDER BY address_id",
                (device_id, role, address),
            ).fetchall()
            if len(rows) == 1:
                return _positive(rows[0][0], "host address_id")
            raise ValueError("returned fact address generation requires its observation time")
        return management_address_id_at(db, device_id, role, address, observed_at_ns)


def _device_address_conflict(site, address: str, local_id: int | None = None) -> None:
    if address is None:
        return
    with closing(site._open("static")) as db:
        row = db.execute("SELECT device_id FROM management_addresses WHERE address=?", (address,)).fetchone()
    if row is not None and row[0] != local_id:
        raise ValueError("incoming resource address conflicts with a different host device")


def _archive_metadata_record(db, device_id):
    row = db.execute("SELECT vendor,model,serial,source,updated_at_ns FROM device_metadata WHERE device_id=?", (device_id,)).fetchone()
    return None if row is None else _normalize_resource_metadata(dict(zip(
        ("vendor","model","serial","source","updated_at_ns"), row, strict=True)))


def _preflight_machine_metadata(site, source_id, generation_id, resources):
    """Before any resource write, require host table and no competing confirmation."""
    selected = [item for item in resources if "device_metadata" in item]
    if not selected:
        return
    from netconsole.repositories.v2_integer_foundation import _DEVICE_METADATA_DDL, _verify_exact_table
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_metadata'").fetchone() is None:
            raise MachineMetadataUpgradeRequired("host device archive extension is not enabled; configure it safely before import")
        _verify_exact_table(db,"device_metadata",_DEVICE_METADATA_DDL,"Static device archive metadata")
        mapped_metadata = {}
        for item in selected:
            mapped = site.resolve_source_device(SourceDeviceKey(source_id,generation_id,item["local_id"]))
            if mapped is not None:
                if mapped in mapped_metadata and mapped_metadata[mapped] != item["device_metadata"]:
                    raise MachineMetadataConflict("conflicting source mappings for device archive metadata; no import applied")
                mapped_metadata[mapped] = item["device_metadata"]
                previous = _archive_metadata_record(db,mapped)
                if previous is not None and previous != item["device_metadata"]:
                    raise MachineMetadataConflict("conflicting independently confirmed device archive metadata; no import applied")


def _apply_machine_metadata(site, bindings, resources, *, verify_only=False):
    """Single metadata transaction after independently mapped resource IDs."""
    selected = [item for item in resources if "device_metadata" in item]
    if not selected:
        return
    from netconsole.repositories.v2_integer_foundation import _DEVICE_METADATA_DDL, _verify_exact_table
    with closing(site._open("static", writable=not verify_only)) as db, db:
        db.execute("BEGIN" if verify_only else "BEGIN IMMEDIATE")
        _verify_exact_table(db,"device_metadata",_DEVICE_METADATA_DDL,"Static device archive metadata")
        for item in selected:
            mapped = bindings[item["local_id"]]
            expected = item["device_metadata"]
            previous = _archive_metadata_record(db,mapped)
            if previous is None and not verify_only:
                db.execute("INSERT INTO device_metadata(device_id,vendor,model,serial,source,updated_at_ns) VALUES(?,?,?,?,?,?)",
                           (mapped,*(expected[k] for k in ("vendor","model","serial","source","updated_at_ns"))))
            elif previous != expected:
                raise MachineMetadataConflict("machine device archive conflict or completed metadata changed")
            if _archive_metadata_record(db,mapped) != expected:
                raise ValueError("machine device archive readback differs")


def _validate_incoming_fit_ap_associations(db, source_id, generation_id, resources):
    """Prove controller relationships before any Static successor is written.

    Incoming controller IDs identify the enrolled peer, not the host's local
    IDs. New controllers may appear anywhere in the delta; otherwise the
    target must already have a current exact source binding.
    """
    incoming = {item["local_id"]: item for item in resources}

    def bound_device(remote_id):
        return db.execute(
            "SELECT d.device_id,d.kind,d.retired FROM source_device_bindings b "
            "JOIN devices d ON d.device_id=b.device_id "
            "WHERE b.source_id=? AND b.generation_id=? AND b.local_device_id=?",
            (source_id, generation_id, remote_id),
        ).fetchone()

    for item in resources:
        controller = item["controller_local_id"]
        if item["op"] == "retire" or controller is None:
            continue
        if item["kind"] != "fit_ap" or controller == item["local_id"]:
            raise ValueError("FIT-AP association needs a FIT-AP and an AC")
        proposed = incoming.get(controller)
        target = bound_device(controller)
        if proposed is not None:
            if proposed["op"] != "upsert" or proposed["kind"] != "ac":
                raise ValueError("FIT-AP controller must remain a current AC")
        elif target is None:
            raise ValueError("FIT-AP controller has no exact source binding or incoming resource")
        if target is not None and (target[1], target[2]) != ("ac", 0):
            raise ValueError("FIT-AP controller must remain a current AC")
        child = bound_device(item["local_id"])
        if child is None:
            continue
        relation = db.execute(
            "SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (child[0],),
        ).fetchone()
        if relation is not None and (target is None or relation != (target[0],)):
            raise ValueError("FIT-AP is already associated with a different AC")


def _plan_resource_address_additions(site,source_id,generation_id,resources):
    """Only add missing roles to a proven mapped device; never overwrite or remove one.

    Preflight all incoming claims before beginning resource publication so an
    independent conflicting address cannot leave partly changed Static.
    """
    claims={}; additions={}; selected_mappings={}
    with closing(site._open("static")) as db,db:
        db.execute("BEGIN")
        _validate_incoming_fit_ap_associations(db, source_id, generation_id, resources)
        for item in resources:
            remote=item["local_id"]
            binding=db.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                (source_id,generation_id,remote)).fetchone()
            mapped=None if binding is None else require_id(binding[0])
            if mapped is not None:
                previous = selected_mappings.setdefault(mapped, remote)
                if previous != remote:
                    raise ValueError("machine transfer Static resource scope maps distinct incoming resources to one host device")
            if item["op"] == "retire":
                if mapped is None:
                    raise ValueError("cannot retire an unknown source resource")
                if db.execute(
                    "SELECT 1 FROM fit_ap_ac r JOIN devices d ON r.fit_ap_id=d.device_id "
                    "WHERE r.ac_id=? AND d.retired=0 LIMIT 1", (mapped,),
                ).fetchone() is not None:
                    raise ValueError("current FIT-AP association must be reconciled before retiring AC")
                continue
            proposed={role:address for role,address in (("PRIMARY",item["primary_address"]),("BACKUP",item["backup_address"])) if address is not None}
            if mapped is None and item["org_id"] is not None and db.execute(
                "SELECT 1 FROM organizations WHERE org_id=?", (item["org_id"],),
            ).fetchone() is None:
                raise ValueError("machine transfer new device organization does not exist in this site")
            if mapped is not None:
                current=db.execute("SELECT kind,retired FROM devices WHERE device_id=?",(mapped,)).fetchone()
                rows=db.execute("SELECT role,address FROM management_addresses WHERE device_id=?",(mapped,)).fetchall()
                existing=dict(rows)
                missing=set(proposed)-set(existing)
                if (current!=(item["kind"],0) or len(rows)!=len(existing)
                        or any(proposed.get(role)!=address for role,address in existing.items())
                        or missing and "PRIMARY" not in proposed):
                    raise ValueError("source resource conflicts with the bound host device; existing address roles immutable")
                if missing: additions[remote]=frozenset(missing)
            for role,address in proposed.items():
                if mapped is not None and role in existing:
                    continue  # Exact already-bound role is unchanged.
                # Native Static allows PRIMARY and BACKUP of the same
                # device to share a literal IP; their role-scoped integer IDs
                # remain distinct. A different device still cannot acquire
                # an already claimed IP through peer resource publication.
                previous=claims.get(address)
                key=mapped if mapped is not None else ("new",remote)
                if previous is not None and previous!=key:
                    raise ValueError("incoming resource address claims conflict")
                claims[address]=key
                if mapped is None:
                    conflict=db.execute("SELECT 1 FROM management_addresses WHERE address=? LIMIT 1",(address,)).fetchone()
                else:
                    conflict=db.execute("SELECT 1 FROM management_addresses WHERE address=? AND device_id<>? LIMIT 1",
                                        (address,mapped)).fetchone()
                if conflict:
                    raise ValueError("incoming resource address conflicts with an existing host address role")
    return additions


def _preflight_return_fact_targets(site, source_id, generation_id, resources, facts):
    """Prove all ordinary Fact target claims before starting a new revision.

    The resource preflight already checks every proposed role and binding.
    Use that projected Static scope without allocating identities or resolving
    an unrelated host integer as a source-local ID.
    """
    incoming = {item["local_id"]: item for item in resources}
    with closing(site._open("static")) as db:
        for fact in facts:
            if fact["operation"] == "SYSLOG":
                continue  # Site-wide Syslog has its own per-message mapping.
            remote = fact["device_local_id"]
            item = incoming.get(remote)
            if item is not None and item["op"] == "upsert":
                expected = item["primary_address" if fact["role"] == "PRIMARY" else "backup_address"]
                if expected != fact["address"]:
                    raise ValueError("returned fact address has no exact host Static match")
                continue
            mapped = db.execute(
                "SELECT device_id FROM source_device_bindings "
                "WHERE source_id=? AND generation_id=? AND local_device_id=?",
                (source_id, generation_id, remote),
            ).fetchone()
            if mapped is None:
                raise ValueError("returned fact references an unknown source device")
            from netconsole.repositories.v2_persistent_management_address import management_address_id_at

            address_id = management_address_id_at(
                db, require_id(mapped[0]), fact["role"], fact["address"], fact["observed_at_ns"],
            )
            if fact["operation"] == "SWITCH_PORT_INVENTORY" and management_address_is_closed(db, address_id):
                raise ValueError("machine return cannot publish a closed management address period")



def _preflight_return_optical_entities(site, source_id, generation_id, resources, facts):
    """An optical observation is not a single-device Fact.

    Verify the two independently identified resources in its exact source
    receipt before a new import can reserve a revision. A valid historical
    observation need not match the host's *current* AP->AC association.
    """
    optical = [fact for fact in facts if fact["operation"] == "FIT_AP_OPTICAL"]
    if not optical:
        return
    incoming = {item["local_id"]: item for item in resources}
    with closing(site._open("static")) as db:
        def kind(remote):
            item = incoming.get(remote)
            if item is not None and item["op"] == "upsert":
                return item["kind"]  # Already checked against existing bindings.
            row = db.execute(
                "SELECT d.kind FROM source_device_bindings b JOIN devices d USING(device_id) "
                "WHERE b.source_id=? AND b.generation_id=? AND b.local_device_id=?",
                (source_id, generation_id, remote),
            ).fetchone()
            return None if row is None else row[0]
        for fact in optical:
            # _read_package already independently authenticated the full
            # canonical source receipt against these exact Raw/Facts bytes.
            # Reuse its receipt decoder for the additional Static claims.
            _, request, _ = _decode_return_optical_receipt(fact)
            controller_kind = kind(request.ac_id)
            if controller_kind is None:
                raise ValueError("returned optical references an unknown source controller")
            if controller_kind != "ac" or kind(request.fit_ap_id) != "fit_ap":
                raise ValueError("returned optical host AP/controller identities differ")


def _resource_bindings(site, source_id: int, generation_id: int, resources: list[dict[str, object]]) -> dict[int, int]:
    additions=_plan_resource_address_additions(site,source_id,generation_id,resources)
    result: dict[int, int] = {}
    # Establish every source-to-host identity before resolving cross-resource
    # FIT-AP controller links; package order is not a dependency contract.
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
                current = db.execute(
                    "SELECT name,kind,org_id FROM devices WHERE device_id=? AND retired=0", (mapped,),
                ).fetchone()
            if current is None:
                raise ValueError("source binding points to a missing current host device")
            current_name, current_kind, current_org_id = current
            if remote in additions:
                site.add_managed_device_addresses(mapped,current_name,kind=current_kind,org_id=current_org_id,
                    primary_address=item["primary_address"],backup_address=item["backup_address"],expected_roles=additions[remote])
        result[remote] = mapped
    for item in resources:
        if item["op"] == "retire":
            continue
        remote = item["local_id"]
        mapped = result[remote]
        existing_ports = _existing_return_ports(site, mapped, item["ports"])
        for port in item["ports"]:
            if port not in existing_ports:
                site.register_port(mapped, port)
                existing_ports.add(port)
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
            site.retire_managed_device(result[item["local_id"]])
    return result


def _returned_raw_evidence(package_id, fact, payload, *, syslog_mapping=None):
    stem = f"{package_id[:16]}-{fact['remote_task_id']}"
    locator = f"machine-transfer/{stem}.raw"
    kind = _RETURN_OPERATIONS[fact["operation"]][4]
    metadata = {"kind": kind, "raw_sha256": sha256(payload).hexdigest(), "remote_task_id": fact["remote_task_id"]}
    if fact["operation"] in _RECEIPT_RETURN_OPERATIONS:
        metadata.update(source_receipt=fact["source_receipt"], source_receipt_sha256=fact["source_receipt_sha256"],
                        remote_terminal_at_ns=fact["terminal_at_ns"])
    if fact["operation"] == "QUICK_PING":
        metadata.update(completion_proof_sha256=fact["completion_proof_sha256"], remote_session_id=fact["remote_session_id"])
    if fact["operation"] == "SYSLOG":
        if type(syslog_mapping) is not list or len(syslog_mapping)!=len(fact["items"]):
            raise ValueError("Syslog returned wrapper requires exact persisted host mapping")
        metadata.update(segment_proof_sha256=fact["segment_proof_sha256"],remote_session_id=fact["remote_session_id"],remote_terminal_at_ns=fact["terminal_at_ns"],host_mapping=syslog_mapping)
    receipt = _canonical(metadata)
    if len(receipt) > 4096:
        raise ValueError("machine transfer receipt exceeds its bounded size")
    return locator, receipt


def _write_raw(site, package_id: str, fact: dict[str, object], payload: bytes, *, syslog_mapping=None) -> tuple[str, str]:
    locator, receipt = _returned_raw_evidence(package_id, fact, payload,syslog_mapping=syslog_mapping)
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
    packages = _decode_import_ledger(ledger)
    matches = [entry for entry in packages if entry["package_id"].startswith(prefix)
               and (entry["source_id"],entry["generation_id"]) == (bound.source_id,bound.generation_id)
               and [remote,bound.task_id] in entry["task_bindings"]]
    if len(matches) != 1 or not site.active():
        raise PermissionError("imported Heartbeat package is not durably reconciled")
    # _host_heartbeat_row already reverified the original receipt and its scope.
    return payload,body,(scope[0],scope[1])


def _verify_imported_mesh_evidence(site, root, held, item, *, operation, include_observations=False):
    """Reparse the original peer response and compare the exact mapped durable Facts."""
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.repositories.v2_persistent_collection_tasks import _read_completed_raw_binding
    if operation=="MR_MESH_LINK":
        from netconsole.repositories.v2_persistent_mr_mesh_link import read_mr_mesh_observations as read_observations
        from netconsole.services.online_mr.v2_native_mesh_projection import parse_native_mr_mesh_rows as parse_records
        verify_return,host_rows,fields,target_field = _verified_return_mr_mesh,_mr_mesh_host_rows,_MR_MESH_RETURN_FIELDS,"device_id"
    elif operation=="AC_MESH_LINK":
        from netconsole.repositories.v2_persistent_ac_mesh_link import read_ac_mesh_observations as read_observations
        from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import parse_native_ac_mesh_rows as parse_records
        verify_return,host_rows,fields,target_field = _verified_return_ac_mesh,_ac_mesh_host_rows,_AC_MESH_RETURN_FIELDS,"ac_id"
    else:
        raise ValueError("unsupported returned Mesh-Link operation")

    bound = _read_completed_raw_binding(site, operation=operation, locator=item.raw_locator,
        source_id=item.source_id, generation_id=item.generation_id, device_id=item.device_id,
        address_id=item.address_id, role=item.role, fact_count=item.fact_count, receipt_sha256=item.raw_receipt_sha256)
    match = re.fullmatch(r"machine-transfer/([a-f0-9]{16})-([1-9][0-9]{0,18})\.raw",bound.raw_locator or "")
    if match is None or bound != item:
        raise PermissionError("exact mapped Mesh-Link return required")
    prefix, remote = match[1], require_id(int(match[2]))
    folder=site.directory/"raw"/"machine-transfer"
    _pin_raw_object(root,folder,held,directory=True)
    raw_handle,_=_pin_raw_object(root,site.directory/"raw"/bound.raw_locator,held)
    receipt_handle,_=_pin_raw_object(root,(site.directory/"raw"/bound.raw_locator).with_suffix(".receipt"),held)
    payload=root.api.read_snapshot(raw_handle,root.api.snapshot_length(raw_handle,MAX_RAW_BYTES))
    body=root.api.read_snapshot(receipt_handle,root.api.snapshot_length(receipt_handle,4096))
    digest=sha256(body).hexdigest()
    metadata=json.loads(body)
    if (type(metadata) is not dict or metadata.get("kind")!=_RETURN_OPERATIONS[operation][4]
            or metadata.get("remote_task_id")!=remote or metadata.get("remote_terminal_at_ns")!=bound.observed_at_ns
            or digest!=bound.raw_receipt_sha256 or metadata.get("raw_sha256")!=sha256(payload).hexdigest()
            or (bound.raw_file_id,bound.receipt_file_id)!=(sha256(bound.raw_locator.encode()).hexdigest()[:32],sha256(digest.encode()).hexdigest()[:32])):
        raise ValueError("imported Mesh-Link transfer wrapper differs")
    original=metadata["source_receipt"].encode("ascii")
    source=json.loads(original)
    if sha256(original).hexdigest()!=metadata.get("source_receipt_sha256"):
        raise ValueError("imported Mesh-Link original receipt differs")
    fact={"operation":operation,"source_receipt":metadata["source_receipt"],"source_receipt_sha256":metadata["source_receipt_sha256"],
          "raw_sha256":metadata["raw_sha256"],"device_local_id":source["target"][target_field],"role":bound.role,
          "address":source["address"],"remote_task_id":remote,"remote_session_id":source["session_id"],
          "observed_at_ns":source["received_ns"],"terminal_at_ns":bound.observed_at_ns,
          "items":[dict(zip(fields,row,strict=True)) for row in parse_records(payload)]}
    target,_,records=verify_return(fact,payload,site_id=site.site_id,source_id=bound.source_id,generation_id=bound.generation_id)
    with site.transaction_guard(), closing(site._open("static")) as static:
        mapping=static.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
            (bound.source_id,bound.generation_id,getattr(target,target_field))).fetchone()
        address=static.execute("SELECT device_id,role,address FROM management_addresses WHERE address_id=?",(bound.address_id,)).fetchone()
        observed_role = management_address_role_at(static, bound.address_id, address[1], fact["observed_at_ns"]) if address else None
    if (mapping != (bound.device_id,) or address is None or (address[0], observed_role, address[2]) !=
            (bound.device_id, bound.role, fact["address"]) or len(records) != bound.fact_count):
        raise PermissionError("imported Mesh-Link mapped identity differs")
    ledger_handle,_=_pin_raw_object(root,folder/"import-ledger.json",held)
    ledger=root.api.read_snapshot(ledger_handle,root.api.snapshot_length(ledger_handle,MAX_TRANSFER_BYTES))
    packages=_decode_import_ledger(ledger)
    matches=[entry for entry in packages if entry["package_id"].startswith(prefix)
             and (entry["source_id"],entry["generation_id"])==(bound.source_id,bound.generation_id)
             and [remote,bound.task_id] in entry["task_bindings"]]
    if len(matches)!=1 or _returned_raw_evidence(matches[0]["package_id"],fact,payload)!=(bound.raw_locator,body):
        raise PermissionError("imported Mesh-Link package is not durably reconciled")
    expected=host_rows(site,fact,payload,session=bound.session_id,target=bound.device_id,address_id=bound.address_id,
        source_id=bound.source_id,generation_id=bound.generation_id,receipt_sha=digest)
    read_observations(site,expected)
    if not site.active():
        raise PermissionError("imported Mesh-Link lease ended")
    return (payload,body,records,source) if include_observations else (payload,body)


def verify_imported_mr_mesh_evidence(site,root,held,item):
    return _verify_imported_mesh_evidence(site,root,held,item,operation="MR_MESH_LINK")


def verify_imported_ac_mesh_evidence(site,root,held,item):
    return _verify_imported_mesh_evidence(site,root,held,item,operation="AC_MESH_LINK")


def verify_imported_resource_history(site,root,held,item,*,_expected_optical_controller=None):
    """Bound exact peer Raw with either stored immutable Facts or receipt reparsing.

    LLDP/optical only persist replaceable Current, so historical rows are
    explicitly reprojected from the original receipt, never claimed as stored
    immutable observations. Base operations verify actual immutable Fact rows.
    """
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.repositories.v2_persistent_collection_tasks import _read_completed_raw_binding
    operation=item.operation
    if operation not in _BASE_RETURN_OPERATIONS | _LLDP_RETURN_OPERATIONS | _OPTICAL_RETURN_OPERATIONS:
        raise PermissionError("unsupported resource return History")
    if _expected_optical_controller is not None and operation != "FIT_AP_OPTICAL":
        raise ValueError("expected controller requires optical return evidence")
    bound=_read_completed_raw_binding(site,operation=operation,locator=item.raw_locator,source_id=item.source_id,
        generation_id=item.generation_id,device_id=item.device_id,address_id=item.address_id,role=item.role,
        fact_count=item.fact_count,receipt_sha256=item.raw_receipt_sha256)
    match=re.fullmatch(r"machine-transfer/([a-f0-9]{16})-([1-9][0-9]{0,18})\.raw",bound.raw_locator or "")
    if match is None or bound!=item: raise PermissionError("exact resource peer return required")
    prefix,remote=match[1],require_id(int(match[2]))
    folder=site.directory/"raw"/"machine-transfer"
    _pin_raw_object(root,folder,held,directory=True)
    raw_handle,_=_pin_raw_object(root,site.directory/"raw"/bound.raw_locator,held)
    receipt_handle,_=_pin_raw_object(root,(site.directory/"raw"/bound.raw_locator).with_suffix(".receipt"),held)
    payload=root.api.read_snapshot(raw_handle,root.api.snapshot_length(raw_handle,MAX_RAW_BYTES))
    body=root.api.read_snapshot(receipt_handle,root.api.snapshot_length(receipt_handle,4096))
    digest=sha256(body).hexdigest()
    metadata=json.loads(body)
    if (type(metadata) is not dict or metadata.get("kind")!=_RETURN_OPERATIONS[operation][4]
            or metadata.get("remote_task_id")!=remote or digest!=bound.raw_receipt_sha256
            or metadata.get("raw_sha256")!=sha256(payload).hexdigest()
            or (bound.raw_file_id,bound.receipt_file_id)!=(sha256(bound.raw_locator.encode()).hexdigest()[:32],sha256(digest.encode()).hexdigest()[:32])):
        raise ValueError("imported resource Raw receipt differs")
    fact={"operation":operation,"remote_task_id":remote,"raw_sha256":metadata["raw_sha256"]}
    with site.transaction_guard(),closing(site._open("static")) as static:
        local=static.execute("SELECT 1 FROM source_device_bindings WHERE source_id=? AND generation_id=? AND device_id=? LIMIT 1",
            (bound.source_id,bound.generation_id,bound.device_id)).fetchone()
        address=static.execute("SELECT device_id,role,address FROM management_addresses WHERE address_id=?",(bound.address_id,)).fetchone()
        observed_role = management_address_role_at(static, bound.address_id, address[1], bound.observed_at_ns) if address else None
        source=static.execute("SELECT name FROM sources WHERE source_id=?",(bound.source_id,)).fetchone()
    if local!=(1,) or address is None or (address[0], observed_role)!=(bound.device_id,bound.role) or source is None:
        raise PermissionError("imported resource source/address mapping differs")
    if operation in _BASE_RETURN_OPERATIONS:
        table,device_column,field,_,_=_RETURN_OPERATIONS[operation]
        with site.transaction_guard(),closing(site._open("history")) as db:
            row=db.execute(f"SELECT session_id,site_id,{device_column},address_id,source_id,generation_id,observed_at_ns,evidence,{field} FROM {table} WHERE task_id=?",
                (bound.task_id,)).fetchone()
        if row is None or row[:8]!=(bound.session_id,site.site_id,bound.device_id,bound.address_id,bound.source_id,
            bound.generation_id,bound.observed_at_ns,fact["raw_sha256"]):
            raise ValueError("imported immutable resource Facts identity differs")
        items=json.loads(row[8])
        if operation=="SWITCH_PORT_INVENTORY":
            from netconsole.repositories.v2_persistent_switch_ports import _ports_json as canonical
        else:
            from netconsole.repositories.v2_persistent_fit_ap_resources import _resources_json as canonical
        if canonical(items)!=row[8]:
            raise ValueError("imported immutable resource Facts serialization differs")
        # Native switch Raw retains sender integer scope; AC Raw is its
        # canonical command map and uses the retained exact task/address.
        # The AC parser discards the synthetic ac identity field.
        sender_device=bound.device_id
        if operation=="SWITCH_PORT_INVENTORY" and payload.lstrip().startswith(b"{"):
            envelope=json.loads(payload)
            sender_device=require_id(envelope["scope"]["device_id"])
            with site.transaction_guard(),closing(site._open("static")) as static:
                mapping=static.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                    (bound.source_id,bound.generation_id,sender_device)).fetchone()
            if mapping!=(bound.device_id,): raise PermissionError("original switch sender mapping differs")
        proved=_verify_native_base_return_projection({"operation":operation,"device_local_id":sender_device,
            "observed_at_ns":bound.observed_at_ns,"address":address[2],"items":items},payload,
            site_id=site.site_id,source_id=bound.source_id,generation_id=bound.generation_id)
        evidence="COMMITTED_FACTS_NATIVE_RAW_REPARSED" if proved else "COMMITTED_FACTS_RAW_UNREPARSED"
        observed_at=bound.observed_at_ns
    else:
        original=metadata["source_receipt"].encode("ascii")
        original_fields=json.loads(original)
        if (sha256(original).hexdigest()!=metadata.get("source_receipt_sha256")
                or metadata.get("remote_terminal_at_ns")!=bound.observed_at_ns
                or original_fields.get("address")!=address[2]):
            raise PermissionError("imported resource original receipt/address differs")
        if operation=="SWITCH_LLDP":
            from netconsole.application.rail_transit.v2_persistent_switch_lldp import _verified_switch_lldp_raw
            items=list(_verified_switch_lldp_raw(payload, original_fields.get("vendor", "H3C")))
            sender_device=original_fields["request"]["device_id"]
            sender_session=original_fields["session_id"]
            verify=_verified_return_lldp
        else:
            items=_optical_return_rows(payload)
            sender_device=original_fields["capture"]["target"]["fit_ap_id"]
            sender_session=original_fields["capture"]["session_id"]
            verify=_verified_return_optical
        observed_at=original_fields["observed_at_ns"]
        fact.update(source_receipt=metadata["source_receipt"],source_receipt_sha256=metadata["source_receipt_sha256"],
            terminal_at_ns=bound.observed_at_ns,observed_at_ns=observed_at,remote_session_id=sender_session,
            device_local_id=sender_device,role=bound.role,address=address[2],items=items)
        request,items=verify(fact,payload,site_id=site.site_id,source_id=bound.source_id,generation_id=bound.generation_id)
        with site.transaction_guard(),closing(site._open("static")) as static:
            mapping=static.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                (bound.source_id,bound.generation_id,sender_device)).fetchone()
            if mapping!=(bound.device_id,): raise PermissionError("imported resource original sender mapping differs")
            if operation=="FIT_AP_OPTICAL":
                # The historical AC mapping remains useful even after a later
                # AP re-parenting; do not substitute the current controller.
                controller=static.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                    (bound.source_id,bound.generation_id,request.ac_id)).fetchone()
                if controller is None or (_expected_optical_controller is not None and (
                    controller != (_expected_optical_controller,) or original_fields["schema"] != 1
                )):
                    raise PermissionError("imported optical original AC mapping differs")
        evidence="ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX"
    if type(items) is not list or len(items)!=bound.fact_count:
        raise ValueError("imported resource Fact count differs")
    ledger_handle,_=_pin_raw_object(root,folder/"import-ledger.json",held)
    ledger=root.api.read_snapshot(ledger_handle,root.api.snapshot_length(ledger_handle,MAX_TRANSFER_BYTES))
    packages=_decode_import_ledger(ledger)
    matches=[entry for entry in packages if entry["package_id"].startswith(prefix)
        and (entry["source_id"],entry["generation_id"])==(bound.source_id,bound.generation_id)
        and [remote,bound.task_id] in entry["task_bindings"]]
    if len(matches)!=1 or _returned_raw_evidence(matches[0]["package_id"],fact,payload)!=(bound.raw_locator,body) or not site.active():
        raise PermissionError("imported resource package not durably reconciled")
    return payload,body,items,evidence,source[0],observed_at


def _quick_ping_host_rows(host,fact,payload,*,task,session,target,address_id,source_id,generation_id):
    _t,_a,source_rows,_proof,_records=_verified_return_quick_ping(fact,payload,site_id=host.site_id,source_id=source_id,generation_id=generation_id)
    return tuple((session,row[1],host.site_id,task,source_id,generation_id,target,address_id,row[8],*row[9:]) for row in source_rows)


def _quick_ping_import_proof(package_id,fact,receipt_sha,locator):
    return _canonical({"kind":"netconsole-v2-quick-ping-machine-return","schema":1,"package_id":package_id,
                       "remote_task_id":fact["remote_task_id"],"remote_session_id":fact["remote_session_id"],
                       "source_proof_sha256":fact["completion_proof_sha256"],"raw_locator":locator,"receipt_sha256":receipt_sha})


def _publish_return_quick_ping(host,request,admitted,package_id,fact,payload,locator,receipt_sha):
    """Complete the exact imported admission without claiming a local child dispatch."""
    from netconsole.repositories.v2_persistent_quick_ping_facts import _publish_verified_facts,read_quick_ping_completion_evidence
    from netconsole.repositories.v2_persistent_quick_ping_admission import _admission_transaction,_exact_task_state
    rows=_quick_ping_host_rows(host,fact,payload,task=admitted.task_id,session=admitted.session_id,target=request.device_id,address_id=request.address_id,
                              source_id=request.source_id,generation_id=request.generation_id)
    proof=_quick_ping_import_proof(package_id,fact,receipt_sha,locator)
    _publish_verified_facts(host,host.directory/"history.sqlite3",admitted.session_id,rows,proof=proof)
    with _admission_transaction(host) as db:
        if _exact_task_state(db,request,admitted)!="ADMITTED" or db.execute(
                "UPDATE tasks SET state='COMPLETED' WHERE task_id=? AND state='ADMITTED'",(admitted.task_id,)).rowcount!=1:
            raise ValueError("Quick Ping returned admission changed before completion")
    target,probes,actual,observed=read_quick_ping_completion_evidence(host,task_id=admitted.task_id,session_id=admitted.session_id,launch_id=rows[0][-1])
    if target!=request or actual!=rows or observed!=proof or len(probes)!=3:
        raise ValueError("Quick Ping returned durable Facts or completion proof differ")


def _ensure_completed_quick_ping_facts(host, *, session, rows, proof):
    """Restore missing imported Quick Ping Facts from the verified Raw projection."""
    from netconsole.repositories.v2_persistent_quick_ping_facts import _publish_verified_facts

    _publish_verified_facts(
        host, host.directory / "history.sqlite3", session, rows, proof=proof,
    )


def _check_completed_quick_ping_return(host,package_id,fact,payload,record,*,target,address_id,source_id,generation_id):
    from netconsole.repositories.v2_persistent_quick_ping_facts import read_quick_ping_completion_evidence
    from netconsole.repositories.v2_persistent_collection_tasks import _read_bounded
    remote,task,session=record
    locator,receipt=_returned_raw_evidence(package_id,fact,payload)
    raw_path=host.directory/"raw"/locator
    for path in (raw_path,raw_path.with_suffix(".receipt")):
        if path.resolve()!=path.absolute() or not path.is_file():
            raise ValueError("returned Quick Ping Raw path is missing or redirected")
    if _read_bounded(raw_path,MAX_RAW_BYTES)!=payload or _read_bounded(raw_path.with_suffix(".receipt"),4096)!=receipt:
        raise ValueError("returned Quick Ping Raw or receipt differs")
    rows=_quick_ping_host_rows(host,fact,payload,task=task,session=session,target=target,address_id=address_id,
                               source_id=source_id,generation_id=generation_id)
    proof = _quick_ping_import_proof(package_id, fact, sha256(receipt).hexdigest(), locator)
    _ensure_completed_quick_ping_facts(host, session=session, rows=rows, proof=proof)
    request,probes,actual,proof=read_quick_ping_completion_evidence(host,task_id=task,session_id=session,launch_id=rows[0][-1])
    if (request.device_id,request.address_id,request.source_id,request.generation_id,request.role)!=(target,address_id,source_id,generation_id,fact["role"]) or actual!=rows or len(probes)!=3 or proof!=_quick_ping_import_proof(package_id,fact,sha256(receipt).hexdigest(),locator):
        raise ValueError("returned Quick Ping exact completed Facts differ")


def verify_imported_quick_ping_completion(site,root,held,*,target,probes,rows,proof_body,task_id,session_id):
    """Original remote run and durable local mapping, no synthetic native file IDs."""
    import base64
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.core.v2_history_index_scope import history_epoch_millis
    proof=json.loads(proof_body)
    if (type(proof) is not dict or proof.keys()!={"kind","schema","package_id","remote_task_id","remote_session_id","source_proof_sha256","raw_locator","receipt_sha256"}
            or proof["kind"]!="netconsole-v2-quick-ping-machine-return" or type(proof["schema"]) is not int or proof["schema"]!=1 or _canonical(proof)!=proof_body
            or any(type(proof[key]) is not str or not _HEX64.fullmatch(proof[key]) for key in ("package_id","source_proof_sha256","receipt_sha256"))):
        raise PermissionError("imported Quick Ping completion proof invalid")
    remote=require_id(proof["remote_task_id"]); require_id(proof["remote_session_id"])
    locator=f"machine-transfer/{proof['package_id'][:16]}-{remote}.raw"
    if proof["raw_locator"]!=locator:
        raise PermissionError("imported Quick Ping locator changed")
    folder=site.directory/"raw"/"machine-transfer"
    _pin_raw_object(root,folder,held,directory=True)
    path=site.directory/"raw"/locator
    raw_handle,_=_pin_raw_object(root,path,held)
    receipt_handle,_=_pin_raw_object(root,path.with_suffix(".receipt"),held)
    raw=root.api.read_snapshot(raw_handle,root.api.snapshot_length(raw_handle,MAX_RAW_BYTES))
    receipt=root.api.read_snapshot(receipt_handle,root.api.snapshot_length(receipt_handle,4096))
    if sha256(receipt).hexdigest()!=proof["receipt_sha256"]:
        raise ValueError("imported Quick Ping wrapper digest differs")
    try:
        container=json.loads(raw)
        original=base64.b64decode(container["completion_proof"],validate=True)
        meta=json.loads(original)
        remote_target=meta["target"]
        require_id(remote_target["device_id"])
        if type(meta["address"]) is not str: raise ValueError("invalid original address")
    except (TypeError,KeyError,ValueError) as exc:
        raise ValueError("imported Quick Ping original proof invalid") from exc
    fact={"remote_task_id":remote,"remote_session_id":proof["remote_session_id"],"operation":"QUICK_PING",
          "device_local_id":remote_target["device_id"],"address":meta["address"],"role":target.role,
          "observed_at_ns":min(history_epoch_millis(row[9])*1_000_000 for row in rows),
          "items":_quick_ping_return_items(rows),"raw_member":f"raw/{remote}.bin","raw_sha256":sha256(raw).hexdigest(),
          "completion_proof_sha256":proof["source_proof_sha256"]}
    _t,_a,source_rows,original_proof,original_pairs=_verified_return_quick_ping(fact,raw,site_id=site.site_id,
                                               source_id=target.source_id,generation_id=target.generation_id)
    expected=tuple((session_id,row[1],site.site_id,task_id,target.source_id,target.generation_id,target.device_id,target.address_id,row[8],*row[9:]) for row in source_rows)
    if expected!=rows or _returned_raw_evidence(proof["package_id"],fact,raw)!=(locator,receipt):
        raise ValueError("imported Quick Ping mapped immutable Facts differ")
    with closing(site._open("static")) as db:
        mapping=db.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                           (target.source_id,target.generation_id,remote_target["device_id"])).fetchone()
    if mapping!=(target.device_id,):
        raise PermissionError("imported Quick Ping source mapping differs")
    ledger_handle,_=_pin_raw_object(root,folder/"import-ledger.json",held)
    ledger=root.api.read_snapshot(ledger_handle,root.api.snapshot_length(ledger_handle,MAX_TRANSFER_BYTES))
    packages=_decode_import_ledger(ledger)
    matches=[entry for entry in packages if entry["package_id"]==proof["package_id"]
             and (entry["source_id"],entry["generation_id"])==(target.source_id,target.generation_id)
             and [remote,task_id] in entry["task_bindings"]]
    if len(matches)!=1 or not site.active():
        raise PermissionError("Quick Ping imported package is not durably reconciled")
    return target,probes,meta["address"],rows,original,original_pairs


def _next_syslog_return_session(host):
    from netconsole.repositories.v2_persistent_syslog_facts import read_native_syslog_high_water
    high=read_native_syslog_high_water(host)
    with closing(host._open("tasks")) as db:
        high=max(high,db.execute("SELECT COALESCE(MAX(session_id),0) FROM sessions").fetchone()[0])
        prior=db.execute("SELECT seq FROM sqlite_sequence WHERE name='sessions'").fetchone()
        if prior is not None: high=max(high,prior[0])
    capture=host.directory/"raw"/"syslog"
    if capture.exists():
        if capture.resolve()!=capture.absolute() or not capture.is_dir():
            raise ValueError("Syslog native Raw range redirected")
        for path in capture.iterdir():
            match=re.fullmatch(r"run-([1-9][0-9]*)-session-([1-9][0-9]*)-stream-([1-9][0-9]*)",path.name)
            if match: high=max(high,*(require_id(int(value)) for value in match.groups()))
    return require_id(high+1)


def _mapped_syslog_return_rows(host,fact,payload,*,session,source_id,generation_id,receipt_sha,saved_mapping=None,include_radio_events=False,include_original_payloads=False):
    from netconsole.services.local_network_services.syslog_facts_parser import VerifiedSyslogBase

    verified=_verified_return_syslog(fact,payload,site_id=host.site_id,source_id=source_id,generation_id=generation_id,include_radio_events=True,include_original_payloads=True)
    original=verified[0]
    result=[]; mappings={}
    if saved_mapping is not None and (type(saved_mapping) is not list or len(saved_mapping)!=len(original)):
        raise ValueError("returned Syslog persisted mapping invalid")
    with closing(host._open("static")) as db:
        for i,row in enumerate(original,1):
            if row[-1]=="MAPPED":
                if saved_mapping is not None:
                    identity=tuple(saved_mapping[i-1])
                    if (len(identity)!=3 or identity[2]!="MAPPED"
                            or db.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                                          (source_id,generation_id,row[-3])).fetchone()!=(identity[0],)
                            or db.execute("SELECT device_id FROM management_addresses WHERE address_id=?",(identity[1],)).fetchone()!=(identity[0],)):
                        raise PermissionError("returned Syslog durable historical mapping differs")
                    require_id(identity[0]);require_id(identity[1])
                else:
                    key=(row[-3],row[-2],row[6])
                    if key not in mappings:
                        mapping=db.execute("SELECT a.device_id,a.address_id FROM source_device_bindings b "
                            "JOIN management_addresses a USING(device_id) WHERE b.source_id=? AND b.generation_id=? "
                            "AND b.local_device_id=? AND a.address=? LIMIT 2",(source_id,generation_id,row[-3],row[6])).fetchall()
                        if len(mapping)!=1:
                            raise PermissionError("returned Syslog originally mapped device/address has no unique host binding")
                        mappings[key]=(*mapping[0],"MAPPED")
                    identity=mappings[key]
            else:
                identity=(None,None,row[-1])
                if saved_mapping is not None and saved_mapping[i-1]!=list(identity):
                    raise ValueError("returned Syslog unknown source mapping was changed")
            result.append((session,session,i,session,1,*row[5:11],receipt_sha,*row[12:19],*identity))
    rows = VerifiedSyslogBase(result, verified[5])
    return (rows,verified[4],verified[5]) if include_radio_events and include_original_payloads else (
        (rows,verified[4]) if include_radio_events else rows
    )


def _syslog_return_base(rows):
    from netconsole.services.local_network_services.syslog_facts_parser import VerifiedSyslogBase

    base = tuple(row[:-3] for row in rows)
    return VerifiedSyslogBase(base, rows.payloads) if type(rows) is VerifiedSyslogBase else base


def _ensure_completed_syslog_facts(host, rows):
    """Restore a wholly missing imported Syslog Facts segment from its Raw projection."""
    from netconsole.repositories.v2_persistent_syslog_facts import (
        _publish_verified_syslog_facts, _read_verified_syslog_facts,
    )

    base = _syslog_return_base(rows)
    existing = _read_verified_syslog_facts(host, base, required=False)
    if existing and existing != rows:
        raise ValueError("returned Syslog saved mapped Facts differ")
    if not existing:
        _publish_verified_syslog_facts(
            host, host.directory / "history.sqlite3", base, mapped_rows=rows,
        )
    if _read_verified_syslog_facts(host, base) != rows:
        raise ValueError("returned Syslog saved mapped Facts differ")


def _ensure_completed_heartbeat_fact(host, expected):
    """Restore one wholly missing imported Heartbeat Fact from its Raw projection."""
    from netconsole.repositories.v2_persistent_heartbeat_facts import publish_native_heartbeat_fact

    stored = publish_native_heartbeat_fact(
        host, host.directory / "history.sqlite3", expected[:2], expected,
    )
    if stored != (expected,):
        raise ValueError("returned Heartbeat saved Facts differ")


def _restore_completed_collection_history(
    host, *, package_id, fact, payload, task, session, target, address_id, source_id, generation_id,
):
    """Rebuild one missing History index row only from completed Tasks and exact Raw evidence."""
    from netconsole.repositories.v2_persistent_collection_tasks import (
        CollectionAdmission, _read_bounded, read_collection_history_task,
    )

    if read_collection_history_task(host, task) is not None:
        return
    locator, expected_receipt = _returned_raw_evidence(package_id, fact, payload)
    raw_root = host.directory.resolve() / "raw"
    raw_path = raw_root / Path(locator)
    receipt_path = raw_path.with_suffix(".receipt")
    if (
        raw_root.resolve() != raw_root
        or raw_path.is_absolute() and not raw_path.is_relative_to(raw_root)
        or not raw_path.is_relative_to(raw_root)
        or raw_path.resolve() != raw_path
        or not raw_path.is_file()
        or receipt_path.resolve() != receipt_path
        or not receipt_path.is_file()
        or _read_bounded(raw_path, MAX_RAW_BYTES) != payload
        or _read_bounded(receipt_path, 4096) != expected_receipt
    ):
        raise ValueError("completed Raw evidence is missing or differs; no History recovery")
    receipt_sha = sha256(expected_receipt).hexdigest()
    stamp = fact.get("terminal_at_ns", fact["observed_at_ns"])
    raw_file_id = sha256(locator.encode()).hexdigest()[:32]
    receipt_file_id = sha256(receipt_sha.encode()).hexdigest()[:32]
    with closing(host._open("tasks")) as db:
        row = db.execute(
            "SELECT t.state,c.task_id,c.session_id,c.operation,c.source_id,c.generation_id,"
            "c.device_id,c.address_id,c.role,c.completed_at_ns,c.outcome,c.fact_count,c.raw_receipt_sha256,"
            "c.raw_file_id,c.receipt_file_id,c.raw_locator FROM collection_admissions c "
            "JOIN tasks t USING(task_id) WHERE c.task_id=? LIMIT 2",
            (task,),
        ).fetchone()
    expected = (
        "COMPLETED", task, session, fact["operation"], source_id, generation_id, target, address_id,
        fact["role"], stamp, "OBSERVED", len(fact["items"]), receipt_sha,
        raw_file_id, receipt_file_id, locator,
    )
    if row != expected:
        raise ValueError("completed Tasks admission does not match Raw History recovery scope")
    finish_collection_task(
        host,
        CollectionAdmission(host.site_id, task, session, fact["operation"], source_id, generation_id,
                            target, address_id, fact["role"]),
        outcome="OBSERVED",
        fact_count=len(fact["items"]),
        raw_receipt_sha256=receipt_sha,
        raw_file_id=raw_file_id,
        receipt_file_id=receipt_file_id,
        raw_locator=locator,
        observed_at_ns=stamp,
        advance_task_state=False,
    )


def _restore_completed_collection_raw_pair_from_tasks(
    host, *, package_id, fact, payload, task, session, target, address_id, source_id, generation_id,
):
    """Restore Raw evidence from an exact terminal Tasks binding before History exists."""
    from netconsole.repositories.v2_persistent_collection_tasks import _read_bounded

    locator, expected_receipt = _returned_raw_evidence(package_id, fact, payload)
    stamp = fact.get("terminal_at_ns", fact["observed_at_ns"])
    raw_file_id = sha256(locator.encode()).hexdigest()[:32]
    receipt_sha = sha256(expected_receipt).hexdigest()
    receipt_file_id = sha256(receipt_sha.encode()).hexdigest()[:32]
    with closing(host._open("tasks")) as db:
        row = db.execute(
            "SELECT t.state,c.task_id,c.session_id,c.operation,c.source_id,c.generation_id,"
            "c.device_id,c.address_id,c.role,c.completed_at_ns,c.outcome,c.fact_count,c.raw_receipt_sha256,"
            "c.raw_file_id,c.receipt_file_id,c.raw_locator FROM collection_admissions c "
            "JOIN tasks t USING(task_id) WHERE c.task_id=? LIMIT 2",
            (task,),
        ).fetchone()
    expected = (
        "COMPLETED", task, session, fact["operation"], source_id, generation_id, target, address_id,
        fact["role"], stamp, "OBSERVED", len(fact["items"]), receipt_sha,
        raw_file_id, receipt_file_id, locator,
    )
    if row != expected:
        raise ValueError("completed Tasks admission does not match Raw recovery scope")
    raw_root = host.directory.resolve() / "raw"
    raw_relative = Path(locator)
    raw_path = raw_root / raw_relative
    receipt_path = raw_path.with_suffix(".receipt")
    if (
        raw_root.resolve() != raw_root or raw_relative.is_absolute() or ".." in raw_relative.parts
        or not raw_path.is_relative_to(raw_root) or raw_path.resolve() != raw_path
        or receipt_path.resolve() != receipt_path or raw_path.is_symlink() or receipt_path.is_symlink()
    ):
        raise ValueError("completed imported Raw path is redirected")
    for path, expected_bytes, limit in (
        (raw_path, payload, MAX_RAW_BYTES), (receipt_path, expected_receipt, 4096),
    ):
        if path.exists() and (not path.is_file() or _read_bounded(path, limit) != expected_bytes):
            raise ValueError("completed imported Raw evidence differs")
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    for path, expected_bytes in ((raw_path, payload), (receipt_path, expected_receipt)):
        if not path.exists():
            try:
                with path.open("xb") as stream:
                    stream.write(expected_bytes)
                    stream.flush()
                    os.fsync(stream.fileno())
            except FileExistsError:
                pass
        if not path.is_file() or _read_bounded(path, len(expected_bytes)) != expected_bytes:
            raise ValueError("completed imported Raw readback differs")
    return True


def _restore_completed_collection_raw_pair(host, *, package_id, fact, payload, task, session, target, address_id, source_id, generation_id):
    """Restore only a missing imported Raw pair from an exact committed History row."""
    from netconsole.repositories.v2_persistent_collection_tasks import _read_bounded, read_collection_history_task

    item = read_collection_history_task(host, task)
    locator, expected_receipt = _returned_raw_evidence(package_id, fact, payload)
    if (
        item is None
        or (item.task_id, item.session_id, item.site_id, item.operation, item.source_id, item.generation_id,
            item.device_id, item.address_id, item.role, item.outcome, item.fact_count, item.raw_locator)
        != (task, session, host.site_id, fact["operation"], source_id, generation_id, target, address_id,
            fact["role"], "OBSERVED", len(fact["items"]), locator)
        or item.raw_receipt_sha256 != sha256(expected_receipt).hexdigest()
    ):
        return False
    raw_root = host.directory.resolve() / "raw"
    raw_relative = Path(locator)
    raw_path = raw_root / raw_relative
    receipt_path = raw_path.with_suffix(".receipt")
    if (
        raw_root.resolve() != raw_root or raw_relative.is_absolute() or ".." in raw_relative.parts
        or not raw_path.is_relative_to(raw_root)
        or raw_path.resolve() != raw_path or receipt_path.resolve() != receipt_path
        or raw_path.is_symlink() or receipt_path.is_symlink()
    ):
        raise ValueError("completed imported Raw path is redirected")
    for path, expected, limit in (
        (raw_path, payload, MAX_RAW_BYTES), (receipt_path, expected_receipt, 4096),
    ):
        if path.exists():
            if not path.is_file() or _read_bounded(path, limit) != expected:
                raise ValueError("completed imported Raw evidence differs")
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    for path, expected in ((raw_path, payload), (receipt_path, expected_receipt)):
        if not path.exists():
            try:
                with path.open("xb") as stream:
                    stream.write(expected)
                    stream.flush()
                    os.fsync(stream.fileno())
            except FileExistsError:
                pass
        if not path.is_file() or _read_bounded(path, len(expected)) != expected:
            raise ValueError("completed imported Raw readback differs")
    return True


def _recover_split_terminal_return(host, package_id, fact, payload, expected):
    """Repair only a ledger-bound task whose full observed completion survived."""
    from netconsole.repositories.v2_persistent_collection_tasks import (
        CollectionAdmission, _require_committed_admission, _tasks_history_transaction,
        _transition_collection_task_in_transaction, read_collection_history_task,
    )

    sql = (
        "SELECT t.state,c.outcome,c.fact_count,c.completed_at_ns,c.raw_receipt_sha256,"
        "c.raw_file_id,c.receipt_file_id,c.raw_locator,c.error_code "
        "FROM collection_admissions c JOIN tasks t USING(task_id) WHERE c.task_id=?"
    )
    params = (expected.task_id,)
    with closing(host._open("tasks")) as db:
        row = db.execute(sql, params).fetchone()
    if row is None or row[0] not in {"ADMITTED", "RUNNING"} or all(value is None for value in row[1:]):
        return False
    admission = CollectionAdmission(
        expected.site_id, expected.task_id, expected.session_id, expected.operation,
        expected.source_id, expected.generation_id, expected.device_id, expected.address_id, expected.role,
    )
    terminal = (
        expected.outcome, expected.fact_count, expected.observed_at_ns, expected.raw_receipt_sha256,
        expected.raw_file_id, expected.receipt_file_id, expected.raw_locator, None,
    )
    with _tasks_history_transaction(host) as db:
        _require_committed_admission(db, admission)
        persisted = db.execute(sql, params).fetchone()
        if persisted is None or persisted[0] not in {row[0], "COMPLETED"} or persisted[1:] != terminal:
            raise ValueError("machine transfer completed Tasks terminal evidence differs; no replay")
        if read_collection_history_task(host, expected.task_id) != expected:
            raise ValueError("machine transfer completed History terminal evidence differs; no replay")
        _verify_completed_return_facts(host, fact, payload, expected, rebuild_missing=False)
        if not _restore_completed_collection_raw_pair(
            host, package_id=package_id, fact=fact, payload=payload, task=expected.task_id,
            session=expected.session_id, target=expected.device_id, address_id=expected.address_id,
            source_id=expected.source_id, generation_id=expected.generation_id,
        ):
            raise ValueError("machine transfer completed Raw evidence differs; no replay")
        if persisted[0] != "COMPLETED":
            _transition_collection_task_in_transaction(db, admission, persisted[0], "COMPLETED")
    return True


def _restore_completed_collection_task_state(host, status, item):
    """Advance one exact OBSERVED History task to its terminal Tasks state."""
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission

    if item.outcome != "OBSERVED" or status.operation != item.operation or status.session_id != item.session_id:
        raise ValueError("completed History and Tasks terminal scope differs")
    admission = CollectionAdmission(
        host.site_id, item.task_id, item.session_id, item.operation, item.source_id,
        item.generation_id, item.device_id, item.address_id, item.role,
    )
    with closing(host._open("tasks")) as db:
        terminal = db.execute(
            "SELECT outcome,fact_count,completed_at_ns,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM collection_admissions WHERE task_id=?", (item.task_id,),
        ).fetchone()
    expected_terminal = (
        "OBSERVED", item.fact_count, item.observed_at_ns, item.raw_receipt_sha256,
        item.raw_file_id, item.receipt_file_id, item.raw_locator,
    )
    if terminal is None:
        raise ValueError("completed History admission is missing")
    if terminal != expected_terminal:
        if any(value is not None for value in terminal):
            raise ValueError("completed History and Tasks terminal evidence differs")
        if status.state == "ADMITTED":
            transition_collection_task(host, admission, expected="ADMITTED", state="RUNNING")
        finish_collection_task(
            host, admission, outcome="OBSERVED", fact_count=item.fact_count,
            raw_receipt_sha256=item.raw_receipt_sha256, raw_file_id=item.raw_file_id,
            receipt_file_id=item.receipt_file_id, raw_locator=item.raw_locator,
            observed_at_ns=item.observed_at_ns,
        )
        return
    if status.state in {"ADMITTED", "RUNNING"}:
        transition_collection_task(host, admission, expected=status.state, state="COMPLETED")
    elif status.state == "RAW_ONLY":
        finish_collection_task(
            host, admission, outcome="OBSERVED", fact_count=item.fact_count,
            raw_receipt_sha256=item.raw_receipt_sha256, raw_file_id=item.raw_file_id,
            receipt_file_id=item.receipt_file_id, raw_locator=item.raw_locator,
            observed_at_ns=item.observed_at_ns,
        )
    else:
        raise ValueError("completed History and Tasks state cannot be recovered")


def _read_completed_collection_raw_evidence(
    host, *, package_id, fact, payload, task, session, target, address_id, source_id, generation_id,
):
    try:
        return read_collection_raw_evidence(host, task)
    except (LookupError, ValueError) as exc:
        from netconsole.repositories.v2_persistent_collection_tasks import (
            CollectionAdmission, _require_committed_admission, read_collection_history_task,
        )

        # An admission alone does not authorize filesystem repair. The
        # durable session must belong to the same task and source generation,
        # even if its History row or Raw members have disappeared.
        admission = CollectionAdmission(host.site_id, task, session, fact["operation"], source_id,
                                        generation_id, target, address_id, fact["role"])
        with closing(host._open("tasks")) as db:
            _require_committed_admission(db, admission)
        history = read_collection_history_task(host, task)
        if history is not None and (
            history.task_id, history.session_id, history.site_id, history.operation, history.source_id,
            history.generation_id, history.device_id, history.address_id, history.role,
        ) != (task, session, host.site_id, fact["operation"], source_id,
              generation_id, target, address_id, fact["role"]):
            raise ValueError("machine transfer completed Tasks and History identities differ; no replay") from exc

        if _restore_completed_collection_raw_pair(
            host, package_id=package_id, fact=fact, payload=payload, task=task, session=session,
            target=target, address_id=address_id, source_id=source_id, generation_id=generation_id,
        ):
            return read_collection_raw_evidence(host, task)
        if isinstance(exc, LookupError):
            _restore_completed_collection_raw_pair_from_tasks(
                host, package_id=package_id, fact=fact, payload=payload, task=task, session=session,
                target=target, address_id=address_id, source_id=source_id, generation_id=generation_id,
            )
            _restore_completed_collection_history(
                host, package_id=package_id, fact=fact, payload=payload, task=task, session=session,
                target=target, address_id=address_id, source_id=source_id, generation_id=generation_id,
            )
        elif not _restore_completed_mesh_raw_receipt(host, package_id=package_id, fact=fact, payload=payload, task=task):
            raise
        return read_collection_raw_evidence(host, task)


def _restore_completed_mesh_raw_receipt(host, *, package_id, fact, payload, task):
    """Restore a missing imported MESH Raw member from its immutable binding.

    A completed package is replayable only when the persisted History/Tasks
    binding and package-derived bytes agree exactly. Missing members are
    recreated without overwriting any existing or conflicting file.
    """
    if fact["operation"] not in {"MR_MESH_LINK", "AC_MESH_LINK"}:
        return False
    from netconsole.repositories.v2_persistent_collection_tasks import _read_bounded, read_collection_history_task

    item = read_collection_history_task(host, task)
    if item is None:
        return False
    locator, expected_receipt = _returned_raw_evidence(package_id, fact, payload)
    if (
        item.operation != fact["operation"]
        or item.raw_locator != locator
        or item.raw_receipt_sha256 != sha256(expected_receipt).hexdigest()
    ):
        return False
    raw_root = host.directory.resolve() / "raw"
    raw_relative = Path(locator)
    if raw_relative.is_absolute() or ".." in raw_relative.parts:
        return False
    raw_path = raw_root / raw_relative
    receipt_path = raw_path.with_suffix(".receipt")
    if (raw_root.resolve() != raw_root or not raw_path.is_relative_to(raw_root)
            or raw_path.resolve() != raw_path or receipt_path.resolve() != receipt_path
            or raw_path.is_symlink() or receipt_path.is_symlink()):
        return False
    for path, expected, limit in (
        (raw_path, payload, MAX_RAW_BYTES), (receipt_path, expected_receipt, 4096),
    ):
        if path.exists():
            if not path.is_file() or _read_bounded(path, limit) != expected:
                raise ValueError("imported MESH Raw recovery found conflicting evidence")
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    for path, expected in ((raw_path, payload), (receipt_path, expected_receipt)):
        if not path.exists():
            try:
                with path.open("xb") as stream:
                    stream.write(expected)
                    stream.flush()
                    os.fsync(stream.fileno())
            except FileExistsError:
                pass
        if not path.is_file() or _read_bounded(path, len(expected)) != expected:
            raise ValueError("imported MESH Raw recovery readback differs")
    return True


def _check_completed_syslog_return(host,package_id,fact,payload,record,*,source_id,generation_id):
    remote,task,session=record
    bound,raw,receipt=read_collection_raw_evidence(host,task)
    mapping=json.loads(receipt).get("host_mapping")
    expected_locator,expected_receipt=_returned_raw_evidence(package_id,fact,payload,syslog_mapping=mapping)
    if ((bound.session_id,bound.operation,bound.source_id,bound.generation_id,bound.device_id,bound.address_id,bound.role,
         bound.observed_at_ns,bound.outcome,bound.fact_count,bound.raw_locator)!=(session,"SYSLOG",None,None,None,None,None,
         fact["terminal_at_ns"],"OBSERVED",len(fact["items"]),expected_locator)
            or raw!=payload or receipt!=expected_receipt):
        raise ValueError("returned Syslog terminal Raw differs")
    from netconsole.repositories.v2_persistent_collection_tasks import _read_completed_raw_binding
    _read_completed_raw_binding(host,operation="SYSLOG",locator=expected_locator,source_id=None,generation_id=None,device_id=None,address_id=None,
                                role=None,fact_count=len(fact["items"]),receipt_sha256=bound.raw_receipt_sha256)
    rows=_mapped_syslog_return_rows(host,fact,payload,session=session,source_id=source_id,generation_id=generation_id,receipt_sha=bound.raw_receipt_sha256,saved_mapping=mapping)
    _ensure_completed_syslog_facts(host, rows)


class _PinnedSyslogPageLedger:
    """One lazily pinned import ledger for a single caller-held Syslog page.

    It is never stored on a runtime or reused across pages. The actual Raw,
    receipt and collection evidence for each segment still have their own pins.
    """

    def __init__(self, site, root, held):
        self._site, self._root, self._held = site, root, held
        self._handle = self._packages = self._digest = None

    def read(self, site, root):
        if site is not self._site or root is not self._root or not site.active():
            raise PermissionError("peer Syslog page ledger scope differs")
        if self._handle is None:
            from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
            folder = site.directory / "raw" / "machine-transfer"
            _pin_raw_object(root, folder, self._held, directory=True)
            handle, _ = _pin_raw_object(root, folder / "import-ledger.json", self._held)
            encoded = root.api.read_snapshot(handle, root.api.snapshot_length(handle, MAX_TRANSFER_BYTES))
            self._packages = _decode_import_ledger(encoded)
            self._digest = sha256(encoded).digest()
            self._handle = handle
        return self._packages

    def verify_unchanged(self):
        if self._handle is not None:
            # The real snapshot_reader excludes write/delete while pinned.
            # Recheck the same handle before returning any page to detect even
            # an in-place source change in an imperfect storage driver.
            root, handle = self._root, self._handle
            root.api.rewind(handle)
            digest = sha256()
            for chunk in root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, MAX_TRANSFER_BYTES)):
                digest.update(chunk)
            if not self._site.active() or digest.digest() != self._digest:
                raise PermissionError("peer Syslog page ledger changed")


def read_imported_syslog_segment(site,root,held,*,run_id,session_id,stream_id,segment_id,include_radio_events=False,include_original_payloads=False,_page_ledger=None):
    """Exact mapped host segment; never infer a local native Syslog allocation."""
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.repositories.v2_persistent_collection_tasks import _read_completed_raw_binding
    from netconsole.repositories.v2_persistent_syslog_facts import _read_verified_syslog_facts
    if not run_id==session_id==stream_id or segment_id!=1:
        return None
    require_id(session_id)
    with site.transaction_guard(),closing(site._open("history")) as db:
        _verify_collection_schema(db,"history")
        selected=db.execute("SELECT task_id,raw_locator,raw_receipt_sha256,fact_count FROM collection_history_index "
                            "WHERE session_id=? AND operation='SYSLOG' LIMIT 2",(session_id,)).fetchall()
    if len(selected)!=1 or type(selected[0][1]) is not str or not selected[0][1].startswith("machine-transfer/"):
        return None
    task,locator,digest,count=selected[0]
    match=re.fullmatch(r"machine-transfer/([a-f0-9]{16})-([1-9][0-9]{0,18})\.raw",locator)
    if match is None: raise PermissionError("imported Syslog locator invalid")
    prefix,remote=match[1],require_id(int(match[2]))
    bound=_read_completed_raw_binding(site,operation="SYSLOG",locator=locator,source_id=None,generation_id=None,
                  device_id=None,address_id=None,role=None,fact_count=count,receipt_sha256=digest)
    if (bound.task_id,bound.session_id)!=(task,session_id) or not 1<=count<=64:
        raise PermissionError("imported Syslog terminal scope differs")
    folder=site.directory/"raw"/"machine-transfer"
    _pin_raw_object(root,folder,held,directory=True)
    path=site.directory/"raw"/locator
    raw_handle,_=_pin_raw_object(root,path,held)
    receipt_handle,_=_pin_raw_object(root,path.with_suffix(".receipt"),held)
    payload=root.api.read_snapshot(raw_handle,root.api.snapshot_length(raw_handle,MAX_RAW_BYTES))
    receipt=root.api.read_snapshot(receipt_handle,root.api.snapshot_length(receipt_handle,4096))
    if sha256(receipt).hexdigest()!=digest or (bound.raw_file_id,bound.receipt_file_id)!=(sha256(locator.encode()).hexdigest()[:32],sha256(digest.encode()).hexdigest()[:32]):
        raise ValueError("imported Syslog wrapper identity differs")
    try:
        meta=json.loads(receipt);packet=json.loads(payload)
        source=require_id(int(packet["allocation"]["source_id"]));generation=require_id(int(packet["allocation"]["generation_id"]))
        items=packet["facts"]
        if type(items) is not list or len(items)!=count or meta["remote_terminal_at_ns"]!=bound.observed_at_ns:
            raise ValueError("imported Syslog original facts or terminal clock differs")
        fact={"remote_task_id":remote,"remote_session_id":meta["remote_session_id"],"operation":"SYSLOG",
              "device_local_id":None,"address":None,"role":None,"observed_at_ns":min(row["received_ns"] for row in items),
              "terminal_at_ns":bound.observed_at_ns,"items":items,"raw_member":f"raw/{remote}.bin",
              "raw_sha256":sha256(payload).hexdigest(),"segment_proof_sha256":meta["segment_proof_sha256"]}
        mapping=meta["host_mapping"]
    except (TypeError,KeyError,ValueError) as exc:
        raise ValueError("imported Syslog original proof invalid") from exc
    if _page_ledger is None:
        ledger_handle,_=_pin_raw_object(root,folder/"import-ledger.json",held)
        ledger=root.api.read_snapshot(ledger_handle,root.api.snapshot_length(ledger_handle,MAX_TRANSFER_BYTES))
        packages=_decode_import_ledger(ledger)
    else:
        if type(_page_ledger) is not _PinnedSyslogPageLedger:
            raise PermissionError("invalid peer Syslog page ledger")
        packages=_page_ledger.read(site,root)
    matches=[entry for entry in packages if entry["package_id"].startswith(prefix)
             and (entry["source_id"],entry["generation_id"])==(source,generation)
             and [remote,task] in entry["task_bindings"]]
    if len(matches)!=1: raise PermissionError("imported Syslog package not reconciled")
    if _returned_raw_evidence(matches[0]["package_id"],fact,payload,syslog_mapping=mapping)!=(locator,receipt):
        raise ValueError("imported Syslog wrapper differs from its original segment")
    projected=_mapped_syslog_return_rows(site,fact,payload,session=session_id,source_id=source,generation_id=generation,
                                    receipt_sha=digest,saved_mapping=mapping,include_radio_events=include_radio_events,include_original_payloads=include_original_payloads)
    rows=projected[0] if include_radio_events else projected
    if _read_verified_syslog_facts(site,_syslog_return_base(rows))!=rows or not site.active():
        raise ValueError("imported Syslog persisted Facts differ")
    return (bound,rows,payload,receipt,*projected[1:]) if include_radio_events else (bound,rows,payload,receipt)


def _check_completed_return(site, host, package_id, fact, payload, record, *, source_id, generation_id,
                            completed_ledger=False):
    remote, task, session = record
    if _positive(remote, "checkpoint remote task") != fact["remote_task_id"]:
        raise ValueError("machine transfer checkpoint task differs")
    _positive(task, "host task")
    _positive(session, "host session")
    if fact["operation"]=="SYSLOG":
        _check_completed_syslog_return(host,package_id,fact,payload,record,source_id=source_id,generation_id=generation_id)
        return
    target = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, fact["device_local_id"]))
    if target is None:
        raise ValueError("machine transfer checkpoint target is missing")
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        registered = db.execute(
            "SELECT address_id,role FROM management_addresses WHERE device_id=? AND address=?", (target, fact["address"]),
        ).fetchall()
        matches = [address_id for address_id, role in registered if management_address_role_at(
            db, address_id, role, fact["observed_at_ns"],
        ) == fact["role"]]
        if len(matches) != 1:
            raise ValueError("returned fact address has no exact host Static match")
        address_id, = matches
        role_revision = read_management_address_role_revision(db, target, address_id)
    can_restore_current = role_revision is None or role_revision <= fact["observed_at_ns"]
    if fact["operation"]=="QUICK_PING":
        _check_completed_quick_ping_return(host,package_id,fact,payload,record,target=target,address_id=address_id,source_id=source_id,generation_id=generation_id)
        return
    locator, expected_receipt = _returned_raw_evidence(package_id, fact, payload)
    stamp = fact.get("terminal_at_ns", fact["observed_at_ns"])
    repaired_split_terminal = False
    if completed_ledger:
        receipt_sha = sha256(expected_receipt).hexdigest()
        expected = CollectionHistoryItem(
            task, session, site.site_id, fact["operation"], source_id, generation_id, target, address_id,
            fact["role"], stamp, "OBSERVED", len(fact["items"]), receipt_sha,
            sha256(locator.encode()).hexdigest()[:32], sha256(receipt_sha.encode()).hexdigest()[:32], locator,
        )
        repaired_split_terminal = _recover_split_terminal_return(host, package_id, fact, payload, expected)
    item, actual_payload, receipt = _read_completed_collection_raw_evidence(
        host,
        package_id=package_id,
        fact=fact,
        payload=payload,
        task=task,
        session=session,
        target=target,
        address_id=address_id,
        source_id=source_id,
        generation_id=generation_id,
    )
    if (
        (item.task_id,item.session_id,item.site_id,item.operation,item.source_id,item.generation_id,item.device_id,
         item.address_id,item.role,item.observed_at_ns,item.outcome,item.fact_count,item.raw_locator)
        != (task,session,site.site_id,fact["operation"],source_id,generation_id,target,address_id,
            fact["role"],stamp,"OBSERVED",len(fact["items"]),locator)
        or actual_payload != payload or receipt != expected_receipt
    ):
        raise ValueError("machine transfer completed task evidence differs; no replay")
    status = read_collection_task(host, task)
    if status is not None and status.state != "COMPLETED":
        _restore_completed_collection_task_state(host, status, item)
        status = read_collection_task(host, task)
    if status is None or (status.session_id,status.operation,status.state,status.outcome,status.fact_count,status.completed_at_ns) != (
        session,fact["operation"],"COMPLETED","OBSERVED",len(fact["items"]),stamp,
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
    if not repaired_split_terminal:
        _verify_completed_return_facts(host, fact, payload, item, rebuild_missing=True)
    if can_restore_current and fact["operation"] == "SWITCH_LLDP":
        _ensure_completed_lldp_current(
            site, target=target, address_id=address_id, source_id=source_id,
            generation_id=generation_id, stamp=fact["observed_at_ns"],
            receipt_sha=item.raw_receipt_sha256, items=fact["items"],
        )
    if can_restore_current and fact["operation"] == "FIT_AP_OPTICAL":
        _ensure_completed_fit_ap_optical_current(
            site, fact=fact, payload=payload, target=target, address_id=address_id,
            source_id=source_id, generation_id=generation_id, stamp=fact["observed_at_ns"],
            receipt_sha=item.raw_receipt_sha256,
        )
    if can_restore_current and fact["operation"] == "SWITCH_PORT_INVENTORY":
        _ensure_completed_switch_port_current(
            site, task_id=task, session_id=session, target=target, address_id=address_id,
            source_id=source_id, generation_id=generation_id, stamp=fact["observed_at_ns"],
            evidence=fact["raw_sha256"], ports=fact["items"],
        )
    elif can_restore_current and fact["operation"] == "AC_FIT_AP_RESOURCES":
        _ensure_completed_fit_ap_resource_current(
            site, task_id=task, session_id=session, target=target, address_id=address_id,
            source_id=source_id, generation_id=generation_id, stamp=fact["observed_at_ns"],
            evidence=fact["raw_sha256"], resources=fact["items"],
        )


def _verify_completed_return_facts(host, fact, payload, item, *, rebuild_missing):
    operation = fact["operation"]
    scope = dict(session=item.session_id, target=item.device_id, address_id=item.address_id,
                 source_id=item.source_id, generation_id=item.generation_id, receipt_sha=item.raw_receipt_sha256)
    if operation == "MR_MESH_LINK":
        rows = _mr_mesh_host_rows(host, fact, payload, **scope)
        _ensure_completed_mr_mesh_history(host, rows, rebuild_missing=rebuild_missing)
    elif operation == "AC_MESH_LINK":
        rows = _ac_mesh_host_rows(host, fact, payload, **scope)
        _ensure_completed_ac_mesh_history(host, rows, rebuild_missing=rebuild_missing)
    elif operation == "HEARTBEAT":
        expected = _host_heartbeat_row(host, fact, payload, **scope)
        if rebuild_missing:
            _ensure_completed_heartbeat_fact(host, expected)
        else:
            from netconsole.repositories.v2_persistent_heartbeat_facts import read_heartbeat_recovery_fact

            if read_heartbeat_recovery_fact(host, *expected[:2]) != expected:
                raise ValueError("returned Heartbeat saved Facts differ")
    table, device_column, field, _, _ = _RETURN_OPERATIONS[operation]
    if table is not None:
        if operation == "SWITCH_PORT_INVENTORY":
            from netconsole.repositories.v2_persistent_switch_ports import _ports_json

            expected = _ports_json(fact["items"])
        else:
            from netconsole.repositories.v2_persistent_fit_ap_resources import _resources_json

            expected = _resources_json(fact["items"])
        with closing(host._open("history")) as db:
            found = db.execute(
                f"SELECT session_id,site_id,{device_column},address_id,source_id,generation_id,observed_at_ns,evidence,{field} "
                f"FROM {table} WHERE task_id=?", (item.task_id,),
            ).fetchone()
        if found != (
            item.session_id, item.site_id, item.device_id, item.address_id, item.source_id,
            item.generation_id, fact["observed_at_ns"], fact["raw_sha256"], expected,
        ):
            raise ValueError("machine transfer completed immutable Facts differ; no replay")


def _ensure_completed_lldp_current(
    site, *, target, address_id, source_id, generation_id, stamp, receipt_sha, items,
):
    """Restore the imported LLDP Current projection when its active source is still enrolled.

    Completed package reconciliation used to verify Raw/Tasks/History only.  A
    missing Current row therefore made a later duplicate import report success
    without restoring the product read path.  Preserve a newer Current row, but
    replay this package when the selected source generation is still the active
    Static binding and its row is absent or older.
    """
    with closing(site._open("static")) as db:
        if management_address_is_closed(db, address_id):
            return
        identity = db.execute(
            "SELECT d.kind,d.retired FROM devices d JOIN management_addresses a USING(device_id) "
            "WHERE d.device_id=? AND a.address_id=? AND EXISTS "
            "(SELECT 1 FROM source_device_bindings b WHERE b.device_id=d.device_id "
            "AND b.source_id=? AND b.generation_id=?)",
            (target, address_id, source_id, generation_id),
        ).fetchone()
        current_generation = db.execute(
            "SELECT max(generation_id) FROM source_generations WHERE source_id=?", (source_id,),
        ).fetchone()
    if identity is None or identity[0] != "switch" or identity[1] or current_generation != (generation_id,):
        return

    from netconsole.repositories.v2_persistent_switch_lldp import _READ

    expected = (
        target, address_id, source_id, generation_id, stamp, receipt_sha,
        json.dumps(items, ensure_ascii=True, sort_keys=True, separators=(",", ":")),
    )
    with closing(site._open("dynamic")) as db:
        _qualify_lldp(db, site.site_id)
        prior = db.execute(_READ, (target, address_id)).fetchone()
    if prior is not None and prior[4] == stamp and prior[:4] == expected[:4] and prior != expected:
        raise ValueError("machine transfer completed LLDP Current differs; no replay")
    if prior is not None and (
        prior[4] >= stamp or (prior[2] == source_id and prior[3] > generation_id)
    ):
        if not _HEX64.fullmatch(prior[5] or ""):
            raise ValueError("machine transfer completed LLDP Current evidence is invalid")
        return
    _publish_return_lldp(
        site, target=target, address_id=address_id, source_id=source_id,
        generation_id=generation_id, stamp=stamp, receipt_sha=receipt_sha, items=items,
    )
    with closing(site._open("dynamic")) as db:
        _qualify_lldp(db, site.site_id)
        if db.execute(_READ, (target, address_id)).fetchone() != expected:
            raise ValueError("machine transfer completed LLDP Current readback differs; no replay")


def _ensure_completed_mr_mesh_history(host, rows, *, rebuild_missing=True):
    """Rebuild only a wholly missing MR History response from verified evidence."""
    from netconsole.repositories.v2_persistent_mr_mesh_link import (
        _READ, _qualify, publish_mr_mesh_observations, read_mr_mesh_observations,
    )

    with closing(host._open("history")) as db:
        _qualify(db, host.site_id)
        existing = tuple(db.execute(_READ, rows[0][:2]).fetchall())
    if existing != rows and rebuild_missing:
        if publish_mr_mesh_observations(host, rows) != len(rows):
            raise ValueError("MR Mesh-Link History recovery count differs")
    read_mr_mesh_observations(host, rows)


def _ensure_completed_ac_mesh_history(host, rows, *, rebuild_missing=True):
    """Rebuild only a wholly missing AC Mesh History response from verified evidence."""
    from netconsole.repositories.v2_persistent_ac_mesh_link import (
        _READ, _qualify, publish_ac_mesh_observations, read_ac_mesh_observations,
    )

    with closing(host._open("history")) as db:
        _qualify(db, host.site_id)
        existing = tuple(db.execute(_READ, rows[0][:2]).fetchall())
    if existing != rows and rebuild_missing:
        if publish_ac_mesh_observations(host, rows) != len(rows):
            raise ValueError("AC Mesh-Link History recovery count differs")
    read_ac_mesh_observations(host, rows)


def _ensure_completed_switch_port_current(
    site, *, task_id, session_id, target, address_id, source_id, generation_id, stamp, evidence, ports,
):
    """Restore an active imported switch-port Current without replaying a task."""
    from netconsole.repositories.v2_persistent_switch_ports import (
        _CURRENT_COLUMNS, _has_current_source_binding, _ports_json, _qualify,
    )

    with closing(site._open("static")) as db:
        if management_address_is_closed(db, address_id):
            return
        enrolled = db.execute(
            "SELECT 1 FROM devices d JOIN management_addresses a USING(device_id) "
            "WHERE d.device_id=? AND d.kind='switch' AND d.retired=0 AND a.address_id=?",
            (target, address_id),
        ).fetchone()
        active_source = enrolled is not None and _has_current_source_binding(
            db, target, source_id, generation_id,
        )
    if not active_source:
        return

    _CURRENT_READ = (
        "SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json "
        "FROM switch_port_current WHERE device_id=? AND address_id=?"
    )
    expected = (
        target, address_id, source_id, generation_id, stamp, evidence, _ports_json(ports),
    )
    with closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id, "switch_port_current", _CURRENT_COLUMNS, "dynamic")
        prior = db.execute(_CURRENT_READ, (target, address_id)).fetchone()
    if prior is not None and prior[4] == stamp and prior != expected:
        raise ValueError("machine transfer completed switch port Current differs; no replay")
    if prior is not None and prior[4] >= stamp:
        if not _HEX64.fullmatch(prior[5] or ""):
            raise ValueError("machine transfer completed switch port Current evidence is invalid")
        return
    publish_switch_port_snapshot(
        _IntegerPublicationSite(site), task_id=task_id, session_id=session_id, device_id=target, address_id=address_id,
        source_id=source_id, generation_id=generation_id, observed_at_ns=stamp,
        evidence=evidence, ports=ports,
    )
    with closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id, "switch_port_current", _CURRENT_COLUMNS, "dynamic")
        if db.execute(_CURRENT_READ, (target, address_id)).fetchone() != expected:
            raise ValueError("machine transfer completed switch port Current readback differs; no replay")


def _ensure_completed_fit_ap_resource_current(
    site, *, task_id, session_id, target, address_id, source_id, generation_id, stamp, evidence, resources,
):
    """Restore an active imported AC resource Current without replaying a task."""
    from netconsole.repositories.v2_persistent_fit_ap_resources import (
        _FIT_AP_RESOURCE_CURRENT_DDL, _has_current_source, _qualify, _resources_json,
    )

    with closing(site._open("static")) as db:
        if management_address_is_closed(db, address_id):
            return
        enrolled = db.execute(
            "SELECT 1 FROM devices d JOIN management_addresses a USING(device_id) "
            "WHERE d.device_id=? AND d.kind='ac' AND d.retired=0 AND a.address_id=?",
            (target, address_id),
        ).fetchone()
        active_source = enrolled is not None and _has_current_source(
            db, target, source_id, generation_id,
        )
    if not active_source:
        return

    current_read = (
        "SELECT ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json "
        "FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?"
    )
    expected = (
        target, address_id, source_id, generation_id, stamp, evidence, _resources_json(resources),
    )
    with closing(site._open("dynamic")) as db:
        _qualify(
            db, site.site_id, "dynamic", "fit_ap_resource_current",
            _FIT_AP_RESOURCE_CURRENT_DDL,
        )
        prior = db.execute(current_read, (target, address_id)).fetchone()
    if prior is not None and prior[4] == stamp and prior != expected:
        raise ValueError("machine transfer completed FIT-AP resource Current differs; no replay")
    if prior is not None and prior[4] >= stamp:
        if not _HEX64.fullmatch(prior[5] or ""):
            raise ValueError("machine transfer completed FIT-AP resource Current evidence is invalid")
        return
    publish_fit_ap_resource_snapshot(
        _IntegerPublicationSite(site), task_id=task_id, session_id=session_id, ac_id=target,
        address_id=address_id, source_id=source_id, generation_id=generation_id,
        observed_at_ns=stamp, evidence=evidence, resources=resources,
    )
    with closing(site._open("dynamic")) as db:
        _qualify(
            db, site.site_id, "dynamic", "fit_ap_resource_current",
            _FIT_AP_RESOURCE_CURRENT_DDL,
        )
        if db.execute(current_read, (target, address_id)).fetchone() != expected:
            raise ValueError("machine transfer completed FIT-AP resource Current readback differs; no replay")


def _ensure_completed_fit_ap_optical_current(
    site, *, fact, payload, target, address_id, source_id, generation_id, stamp, receipt_sha,
):
    """Restore active imported optical interface rows without replaying a task."""
    from netconsole.repositories.v2_persistent_fit_ap_optical import _READ, _qualify

    request, rows = _verified_return_optical(
        fact, payload, site_id=site.site_id, source_id=source_id, generation_id=generation_id,
    )
    controller = site.resolve_source_device(SourceDeviceKey(source_id, generation_id, request.ac_id))
    if controller is None:
        raise ValueError("machine transfer completed optical controller mapping is missing")
    if not _return_optical_current_allowed(
        site, target=target, controller=controller, source_id=source_id, generation_id=generation_id,
        source_receipt=fact["source_receipt"],
    ):
        return

    expected = {
        row["interface"]: (
            target, address_id, row["interface"], controller, source_id, generation_id,
            stamp, row["rx_dbm"], row["tx_dbm"], row["module_status"],
            row["optical_status"], receipt_sha,
        )
        for row in rows
    }
    restore = []
    with closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id)
        for interface, wanted in expected.items():
            prior = db.execute(_READ, wanted[:3]).fetchone()
            if prior is not None and prior[6] == stamp and prior != wanted:
                raise ValueError("machine transfer completed FIT-AP optical Current differs; no replay")
            if prior is not None and prior[6] >= stamp:
                if not _HEX64.fullmatch(prior[11] or ""):
                    raise ValueError("machine transfer completed FIT-AP optical Current evidence is invalid")
            else:
                restore.append(interface)
    if restore:
        _publish_return_optical(
            _IntegerPublicationSite(site), target=target, controller=controller,
            address_id=address_id, source_id=source_id, generation_id=generation_id,
            stamp=stamp, receipt_sha=receipt_sha, source_receipt=fact["source_receipt"], items=rows,
        )
    if restore:
        with closing(site._open("dynamic")) as db:
            _qualify(db, site.site_id)
            for interface in restore:
                if db.execute(_READ, expected[interface][:3]).fetchone() != expected[interface]:
                    raise ValueError("machine transfer completed FIT-AP optical Current readback differs; no replay")


def _resume_unfinished_quick_ping_return(site, host, package_id, fact, payload, record, *, source_id, generation_id):
    """Resume the exact unclaimed imported admission, not a native process dispatch."""
    from netconsole.repositories.v2_persistent_quick_ping_admission import (
        AdmittedQuickPing, QuickPingAdmission, _admission_transaction, _exact_task_state,
    )
    from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
    remote, task, session = record
    if remote != fact["remote_task_id"]:
        raise ValueError("unfinished Quick Ping remote task differs")
    require_id(task)
    require_id(session)
    target=site.resolve_source_device(SourceDeviceKey(source_id,generation_id,fact["device_local_id"]))
    if target is None:
        raise ValueError("unfinished Quick Ping source mapping differs")
    address_id=_address_id(site,target,fact["role"],fact["address"],observed_at_ns=fact["observed_at_ns"])
    resolved=resolve_runtime_target(host,target,address_id,source_id=source_id,generation_id=generation_id)
    if (resolved.local_device_id,resolved.role,resolved.address)!=(fact["device_local_id"],fact["role"],fact["address"]):
        raise ValueError("unfinished Quick Ping resolved identity differs")
    with _admission_transaction(host) as db:
        row=db.execute("SELECT admission_id FROM quick_ping_admissions WHERE session_id=?",(session,)).fetchall()
        if len(row)!=1:
            raise ValueError("unfinished Quick Ping has no unique exact admission")
        request=QuickPingAdmission(site.site_id,row[0][0],source_id,generation_id,target,address_id,fact["role"])
        admitted=AdmittedQuickPing(site.site_id,request.admission_id,task,session)
        collection_rows = db.execute(
            "SELECT session_id,operation,source_id,generation_id,device_id,address_id,role,"
            "started_at_ns,completed_at_ns,outcome,fact_count,raw_receipt_sha256,"
            "raw_file_id,receipt_file_id,raw_locator,error_code "
            "FROM collection_admissions WHERE task_id=? OR session_id=? LIMIT 2",
            (task, session),
        ).fetchall()
        expected_collection_scope = (
            session, "QUICK_PING", source_id, generation_id, target, address_id, fact["role"],
        )
        collection_scope_matches = (
            not collection_rows
            or (
                len(collection_rows) == 1
                and collection_rows[0][:7] == expected_collection_scope
                and all(value is None for value in collection_rows[0][7:])
            )
        )
        if _exact_task_state(db, request, admitted) != "ADMITTED" or not collection_scope_matches:
            raise ValueError("unfinished Quick Ping admission is not the exact unclaimed peer task")
    if read_collection_history_task(host,task) is not None:
        raise ValueError("unfinished Quick Ping has conflicting generic History")
    # The normal writer checks every existing byte pair before reuse. Preflight
    # both members to avoid creating one while the other is already conflicting.
    from netconsole.repositories.v2_persistent_collection_tasks import _read_bounded
    locator,receipt=_returned_raw_evidence(package_id,fact,payload)
    path=site.directory/"raw"/locator
    for candidate,expected,limit in ((path,payload,MAX_RAW_BYTES),(path.with_suffix(".receipt"),receipt,4096)):
        if candidate.resolve()!=candidate.absolute() or candidate.is_symlink():
            raise ValueError("unfinished Quick Ping Raw path redirected")
        if candidate.exists() and (not candidate.is_file() or _read_bounded(candidate,limit)!=expected):
            raise ValueError("unfinished Quick Ping existing Raw evidence differs")
    locator,receipt_sha=_write_raw(site,package_id,fact,payload)
    # Native History writer transaction compares existing immutable rows AND
    # completion proof before committing. Unknown/conflicting rows stay intact.
    _publish_return_quick_ping(host,request,admitted,package_id,fact,payload,locator,receipt_sha)
    _check_completed_quick_ping_return(host,package_id,fact,payload,record,target=target,address_id=address_id,
        source_id=source_id,generation_id=generation_id)


def _resume_unfinished_syslog_return(site,host,package_id,fact,payload,record,*,source_id,generation_id):
    """Finish only a Syslog segment with already committed original mapped Facts.

    Neither a bare Raw pair nor an uncommitted admission proves the frozen host
    mapping. Those phases remain blocked rather than mapping the segment again.
    """
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission,read_collection_history_task,_read_bounded
    from netconsole.repositories.v2_persistent_syslog_facts import _read_verified_syslog_facts
    remote,task,session=record
    if remote!=fact["remote_task_id"]:
        raise ValueError("unfinished Syslog remote task differs")
    require_id(task);require_id(session)
    with closing(host._open("tasks")) as db:
        _verify_collection_schema(db,"tasks")
        rows=db.execute(
            "SELECT t.state,s.source_id,s.generation_id,c.session_id,c.operation,c.source_id,c.generation_id,c.device_id,c.address_id,c.role,"
            "c.admitted_at_ns,c.completed_at_ns,c.outcome,c.fact_count,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,c.raw_locator "
            "FROM tasks t JOIN sessions s USING(task_id) JOIN collection_admissions c ON c.task_id=t.task_id AND c.session_id=s.session_id "
            "WHERE t.task_id=? AND s.session_id=?",(task,session)).fetchall()
    if (len(rows) != 1 or rows[0][0] not in {"ADMITTED", "RUNNING"} or rows[0][1:] != (None,None,session,"SYSLOG",None,None,None,None,None,
                  fact["observed_at_ns"],None,None,None,None,None,None,None)
            or read_collection_history_task(host,task) is not None):
        raise ValueError("unfinished Syslog exact admission or History differs")
    if rows[0][0] == "ADMITTED":
        transition_collection_task(
            host, CollectionAdmission(site.site_id, task, session, "SYSLOG", None, None, None, None, None),
            expected="ADMITTED", state="RUNNING",
        )
    # Name is deterministic, but the original mapping must come from the actual
    # persisted wrapper. Never derive it from whatever addresses exist today.
    locator=f"machine-transfer/{package_id[:16]}-{remote}.raw"
    path=site.directory/"raw"/locator
    receipt_path=path.with_suffix(".receipt")
    for candidate in (path,receipt_path):
        if candidate.resolve()!=candidate.absolute() or candidate.is_symlink() or not candidate.is_file():
            raise ValueError("unfinished Syslog original Raw pair missing or redirected")
    raw=_read_bounded(path,MAX_RAW_BYTES)
    receipt=_read_bounded(receipt_path,4096)
    try:
        metadata=json.loads(receipt)
        mapping=metadata["host_mapping"]
    except (ValueError,TypeError,KeyError) as exc:
        raise ValueError("unfinished Syslog original mapping absent") from exc
    if raw!=payload or _returned_raw_evidence(package_id,fact,payload,syslog_mapping=mapping)!=(locator,receipt):
        raise ValueError("unfinished Syslog original Raw or mapped wrapper differs")
    digest=sha256(receipt).hexdigest()
    projection=_mapped_syslog_return_rows(host,fact,payload,session=session,source_id=source_id,
        generation_id=generation_id,receipt_sha=digest,saved_mapping=mapping)
    # Required read, not an upsert: the committed rows independently bind the
    # mapping wrapper hash and every original receive timestamp and payload.
    if _read_verified_syslog_facts(host,_syslog_return_base(projection))!=projection:
        raise ValueError("unfinished Syslog committed mapped Facts differ")
    admission=CollectionAdmission(site.site_id,task,session,"SYSLOG",None,None,None,None,None)
    finish_collection_task(host,admission,outcome="OBSERVED",fact_count=len(projection),raw_receipt_sha256=digest,
        raw_file_id=sha256(locator.encode()).hexdigest()[:32],receipt_file_id=sha256(digest.encode()).hexdigest()[:32],
        raw_locator=locator,observed_at_ns=fact["terminal_at_ns"])
    _check_completed_syslog_return(host,package_id,fact,payload,record,source_id=source_id,generation_id=generation_id)


def _resume_unfinished_exact_return(site,host,publication,package_id,fact,payload,record,*,source_id,generation_id):
    """Only checkpoint-proven operation-specific tasks may resume.

    An unknown admission, inconsistent scope, partial/changed Raw bytes or
    non-idempotent existing Facts remains blocked; never allocate another ID.
    """
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission, read_collection_history_task, _read_bounded
    if fact["operation"]=="SYSLOG":
        return _resume_unfinished_syslog_return(site,host,package_id,fact,payload,record,source_id=source_id,generation_id=generation_id)
    if fact["operation"]=="QUICK_PING":
        return _resume_unfinished_quick_ping_return(site,host,package_id,fact,payload,record,source_id=source_id,generation_id=generation_id)
    if fact["operation"] not in {"SWITCH_PORT_INVENTORY","HEARTBEAT","MR_MESH_LINK","AC_MESH_LINK","AC_FIT_AP_RESOURCES","SWITCH_LLDP","FIT_AP_OPTICAL"} or record[0]!=fact["remote_task_id"]:
        raise ValueError("exact unfinished task recovery not available for this operation")
    remote,task,session=record
    target=site.resolve_source_device(SourceDeviceKey(source_id,generation_id,fact["device_local_id"]))
    if target is None:
        raise ValueError("unfinished resource return source mapping differs")
    address_id = _address_id(site, target, fact["role"], fact["address"], observed_at_ns=fact["observed_at_ns"])
    with closing(host._open("static")) as static:
        if static.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?",(source_id,)).fetchone()!=(generation_id,):
            raise ValueError("unfinished resource return source generation differs")
    with closing(host._open("tasks")) as db:
        _verify_collection_schema(db,"tasks")
        row=db.execute(
            "SELECT t.state,s.source_id,s.generation_id,c.session_id,c.operation,c.source_id,c.generation_id,c.device_id,c.address_id,c.role,"
            "c.admitted_at_ns,c.completed_at_ns,c.outcome,c.fact_count,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,c.raw_locator "
            "FROM tasks t JOIN sessions s USING(task_id) JOIN collection_admissions c ON c.task_id=t.task_id AND c.session_id=s.session_id "
            "WHERE t.task_id=? AND s.session_id=?",(task,session)).fetchall()
    if (len(row)!=1 or row[0][0] not in {"ADMITTED","RUNNING"}
            or row[0][1:]!=(source_id,generation_id,session,fact["operation"],source_id,generation_id,target,address_id,
                            fact["role"],fact["observed_at_ns"],None,None,None,None,None,None,None)
            or read_collection_history_task(host,task) is not None):
        raise ValueError("unfinished resource return exact admission or History differs")
    locator,receipt=_returned_raw_evidence(package_id,fact,payload)
    path=site.directory/"raw"/locator
    for candidate,expected,limit in ((path,payload,MAX_RAW_BYTES),(path.with_suffix(".receipt"),receipt,4096)):
        if candidate.resolve()!=candidate.absolute() or candidate.is_symlink():
            raise ValueError("unfinished resource return Raw path redirected")
        if candidate.exists() and (not candidate.is_file() or _read_bounded(candidate,limit)!=expected):
            raise ValueError("unfinished resource return existing Raw evidence differs")
    admission=CollectionAdmission(site.site_id,task,session,fact["operation"],source_id,generation_id,target,address_id,fact["role"])
    if row[0][0]=="ADMITTED":
        transition_collection_task(host,admission,expected="ADMITTED",state="RUNNING")
    locator,receipt_sha=_write_raw(site,package_id,fact,payload)
    if fact["operation"]=="HEARTBEAT":
        from netconsole.repositories.v2_persistent_heartbeat_facts import publish_native_heartbeat_fact
        expected=_host_heartbeat_row(host,fact,payload,session=session,target=target,address_id=address_id,
            source_id=source_id,generation_id=generation_id,receipt_sha=receipt_sha)
        count=len(publish_native_heartbeat_fact(host,host.directory/"history.sqlite3",expected[:2],expected))
    elif fact["operation"]=="MR_MESH_LINK":
        from netconsole.repositories.v2_persistent_mr_mesh_link import publish_mr_mesh_observations
        expected=_mr_mesh_host_rows(host,fact,payload,session=session,target=target,address_id=address_id,
            source_id=source_id,generation_id=generation_id,receipt_sha=receipt_sha)
        count=publish_mr_mesh_observations(host,expected)
    elif fact["operation"]=="AC_MESH_LINK":
        from netconsole.repositories.v2_persistent_ac_mesh_link import publish_ac_mesh_observations
        expected=_ac_mesh_host_rows(host,fact,payload,session=session,target=target,address_id=address_id,
            source_id=source_id,generation_id=generation_id,receipt_sha=receipt_sha)
        count=publish_ac_mesh_observations(host,expected)
    elif fact["operation"]=="AC_FIT_AP_RESOURCES":
        count=publish_fit_ap_resource_snapshot(publication,task_id=task,session_id=session,ac_id=target,address_id=address_id,source_id=source_id,generation_id=generation_id,observed_at_ns=fact["observed_at_ns"],evidence=fact["raw_sha256"],resources=fact["items"])
    elif fact["operation"]=="SWITCH_LLDP":
        _verified_return_lldp(fact,payload,site_id=site.site_id,source_id=source_id,generation_id=generation_id)
        with closing(publication._open("dynamic")) as db:
            _qualify_lldp(db,site.site_id)
            prior=db.execute("SELECT source_id,generation_id,observed_at_ns,evidence,neighbors_json FROM switch_lldp_current WHERE device_id=? AND address_id=?",(target,address_id)).fetchone()
        expected=(source_id,generation_id,fact["observed_at_ns"],receipt_sha,json.dumps(fact["items"],ensure_ascii=True,sort_keys=True,separators=(",",":")))
        if prior is not None and prior[2]==fact["observed_at_ns"] and prior!=expected:
            raise ValueError("unfinished LLDP same-time Current evidence conflicts")
        count=_publish_return_lldp(publication,target=target,address_id=address_id,source_id=source_id,generation_id=generation_id,stamp=fact["observed_at_ns"],receipt_sha=receipt_sha,items=fact["items"])
    elif fact["operation"]=="FIT_AP_OPTICAL":
        request,_=_verified_return_optical(fact,payload,site_id=site.site_id,source_id=source_id,generation_id=generation_id)
        controller=site.resolve_source_device(SourceDeviceKey(source_id,generation_id,request.ac_id))
        if controller is None:
            raise ValueError("unfinished optical original controller mapping absent")
        count = _publish_return_optical(
            publication, target=target, controller=controller, address_id=address_id, source_id=source_id,
            generation_id=generation_id, stamp=fact["observed_at_ns"], receipt_sha=receipt_sha,
            source_receipt=fact["source_receipt"], items=fact["items"], reject_same_stamp_conflict=True,
        )
    else:
        count=publish_switch_port_snapshot(publication,task_id=task,session_id=session,device_id=target,address_id=address_id,
            source_id=source_id,generation_id=generation_id,observed_at_ns=fact["observed_at_ns"],evidence=fact["raw_sha256"],ports=fact["items"])
    finish_collection_task(host,admission,outcome="OBSERVED",fact_count=count,raw_receipt_sha256=receipt_sha,
        raw_file_id=sha256(locator.encode()).hexdigest()[:32],receipt_file_id=sha256(receipt_sha.encode()).hexdigest()[:32],
        raw_locator=locator,observed_at_ns=fact.get("terminal_at_ns",fact["observed_at_ns"]))
    _check_completed_return(site,host,package_id,fact,payload,record,source_id=source_id,generation_id=generation_id)


def _reconcile_completed_package(site,package_id,manifest,resources,facts,raw,entry,*,source_id,generation_id,checkpoint_tasks=None,
                                 superseded_remotes=frozenset()):
    if (type(entry) is not dict or entry.keys()!={"package_id","source_id","generation_id","revision","device_bindings","task_bindings"}
            or (entry["package_id"],entry["source_id"],entry["generation_id"],entry["revision"])!=(package_id,source_id,generation_id,manifest["revision"])):
        raise ValueError("completed machine transfer ledger scope differs")
    task_bindings=entry["task_bindings"]
    if (type(task_bindings) is not list or len(task_bindings)!=len(facts) or any(type(pair) is not list or len(pair)!=2 for pair in task_bindings)):
        raise ValueError("completed machine transfer ledger task scope differs")
    for remote,task in task_bindings:
        require_id(remote); require_id(task)
    if ([pair[0] for pair in task_bindings]!=[fact["remote_task_id"] for fact in facts] or len({pair[1] for pair in task_bindings})!=len(task_bindings)):
        raise ValueError("completed machine transfer ledger task binding differs")
    host=_ReadOnlySite(site.directory,site.site_id,__import__("threading").Event())
    with closing(host._open("tasks")) as db, closing(host._open("history")) as history:
        _verify_collection_schema(db,"tasks")
        records=[]
        for fact,(remote,task) in zip(facts,task_bindings):
            if fact["operation"]=="QUICK_PING":
                sessions=history.execute("SELECT session_id FROM quick_ping_completion_evidence WHERE task_id=? LIMIT 2",(task,)).fetchall()
            else:
                sessions=db.execute("SELECT session_id FROM collection_admissions WHERE task_id=? LIMIT 2",(task,)).fetchall()
            if len(sessions)!=1:
                raise ValueError("completed machine transfer task has no exact persisted session proof")
            records.append((remote,task,require_id(sessions[0][0])))
    if len({row[2] for row in records})!=len(records):
        raise ValueError("completed machine transfer sessions overlap")
    if checkpoint_tasks is not None and records != checkpoint_tasks:
        raise ValueError("completed machine transfer final checkpoint session proof differs")
    observed = {}
    for fact in facts:
        remote = fact["device_local_id"]
        stamp = fact["observed_at_ns"]
        observed[remote] = max(stamp, observed.get(remote, 0))
    bindings=_validate_import_bindings(site,source_id,generation_id,resources,entry["device_bindings"],restore_missing=True,
        superseded_remotes=superseded_remotes,completed_observation_times=observed)
    for fact,record in zip(facts,records):
        _check_completed_return(site,host,package_id,fact,raw[fact["raw_member"]],record,
                                source_id=source_id,generation_id=generation_id,completed_ledger=True)
    return MachineImportReport(package_id,False,manifest["revision"],tuple(sorted(bindings.items())),tuple(tuple(pair) for pair in task_bindings))


def import_machine_return(
    site, package_path: Path, *, source_id: int, generation_id: int, allowed_operations: frozenset[str] = _BASE_RETURN_OPERATIONS,
    expected_package_id=None, static_stage=None, require_native_base_projection=False,
) -> MachineImportReport:
    """Apply one slave return to a host with local integer IDs and idempotency."""
    if static_stage is not None and not callable(static_stage):
        raise TypeError("machine transfer Static stage must be the private writer callback")
    source_id, generation_id = _positive(source_id, "source_id"), _positive(generation_id, "generation_id")
    package_id, manifest, resources, facts, raw = _read_package(package_path)
    if expected_package_id is not None and package_id != expected_package_id:
        raise PermissionError("selected machine transfer package changed after preflight")
    if (
        type(allowed_operations) is not frozenset or not allowed_operations <= _OPERATIONS
        or any(fact["operation"] not in allowed_operations for fact in facts)
    ):
        raise PermissionError("machine transfer collection operation is not independently approved")
    if require_native_base_projection:
        for fact in facts:
            _verify_native_base_return_projection(fact,raw[fact["raw_member"]],site_id=site.site_id,source_id=source_id,generation_id=generation_id,required=True)
    if manifest["site_id"] != _positive(site.site_id, "host site_id") or manifest["source_id"] != source_id or manifest["generation_id"] != generation_id:
        raise ValueError("machine transfer is outside the selected host/source scope")
    if any(fact["operation"] == "HEARTBEAT" for fact in facts):
        from netconsole.repositories.v2_integer_foundation import _verify_formal_heartbeat_schema
        with closing(site._open("history")) as db:
            _verify_formal_heartbeat_schema(db)
    if any(fact["operation"]=="QUICK_PING" for fact in facts):
        from netconsole.repositories.v2_integer_foundation import _verify_formal_quick_ping_schema
        from netconsole.repositories.v2_persistent_quick_ping_facts import _has_completion_evidence
        with closing(site._open("history")) as db:
            _verify_formal_quick_ping_schema(db,"history")
            if not _has_completion_evidence(db): raise PermissionError("Quick Ping returned proof storage is not provisioned")
        with closing(site._open("tasks")) as db:
            _verify_formal_quick_ping_schema(db,"tasks")
    if any(fact["operation"]=="SYSLOG" for fact in facts):
        from netconsole.repositories.v2_integer_foundation import _verify_formal_syslog_schema
        with closing(site._open("history")) as db:
            _verify_formal_syslog_schema(db,"history")
    if any(fact["operation"]=="MR_MESH_LINK" for fact in facts):
        from netconsole.repositories.v2_persistent_mr_mesh_link import _qualify
        with closing(site._open("history")) as db:
            _qualify(db,site.site_id)
    if any(fact["operation"]=="AC_MESH_LINK" for fact in facts):
        from netconsole.repositories.v2_persistent_ac_mesh_link import _qualify
        with closing(site._open("history")) as db:
            _qualify(db,site.site_id)
    ledger_path = _ledger_path(site)
    ledger = _read_ledger(ledger_path)
    same=[item for item in ledger if item["package_id"]==package_id]
    if same:
        if len(same)!=1:
            raise ValueError("completed machine transfer ledger contains duplicate package identity")
        final_checkpoint = _read_final_import_checkpoint(ledger_path, same[0], manifest, package_id)
        old_bindings = {tuple(pair) for pair in same[0]["device_bindings"]}
        superseded = frozenset(remote for entry in ledger
            if (entry["source_id"],entry["generation_id"])==(source_id,generation_id) and entry["revision"]>manifest["revision"]
            for remote,local in entry["device_bindings"] if (remote,local) in old_bindings)
        report = _reconcile_completed_package(site,package_id,manifest,resources,facts,raw,same[0],source_id=source_id,generation_id=generation_id,
            checkpoint_tasks=None if final_checkpoint is None else final_checkpoint[2], superseded_remotes=superseded)
        if final_checkpoint is not None:
            marker, observed, _ = final_checkpoint
            if marker.is_symlink() or marker.read_bytes() != observed:
                raise ValueError("machine transfer pending import checkpoint changed")
            marker.unlink()
        return report
    prior = [item for item in ledger if item["source_id"] == source_id and item["generation_id"] == generation_id]
    latest = max((item["revision"] for item in prior), default=0)
    if manifest["revision"] != latest + 1 or manifest["base_revision"] != latest:
        raise ValueError("machine transfer revision is stale, duplicated, or has a missing base")
    with closing(site._open("static")) as db:
        if db.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?", (source_id,)).fetchone() != (generation_id,):
            raise ValueError("machine transfer source generation is not currently enrolled on the host")
    already_returned = {
        binding[0] for entry in prior for binding in entry["task_bindings"]
    }
    if any(fact["remote_task_id"] in already_returned for fact in facts):
        raise ValueError("machine transfer task was already returned in an earlier revision")
    _validate_resource_revisions(resources, prior, manifest["base_revision"])
    _preflight_machine_metadata(site, source_id, generation_id, resources)
    if not (ledger_path.parent/"import-pending.json").exists():
        _plan_resource_address_additions(site,source_id,generation_id,resources)
        _preflight_return_fact_targets(site,source_id,generation_id,resources,facts)
        _preflight_return_optical_entities(site,source_id,generation_id,resources,facts)
    with _hold_import_checkpoint(ledger_path, manifest, package_id, empty_static=not resources) as checkpoint:
        if checkpoint.record["bindings"] is None:
            def publish_resources(candidate):
                # Exact candidate is the same stopped-site owner throughout;
                # checkpoint must be durable before the Static successor.
                if candidate is not site:
                    raise PermissionError("machine transfer Static writer site differs")
                linked = _resource_bindings(candidate, source_id, generation_id, resources)
                _apply_machine_metadata(candidate, linked, resources)
                checkpoint.update(bindings=[[remote, local] for remote, local in sorted(linked.items())])
                return linked
            bindings = static_stage(publish_resources) if static_stage is not None and resources else publish_resources(site)
        else:
            bindings = _validate_import_bindings(
                site, source_id, generation_id, resources, checkpoint.record["bindings"], restore_missing=True,
            )
            _apply_machine_metadata(site, bindings, resources, verify_only=True)
        # The formal Main/owner path must prove the Static successor before it
        # is allowed to publish any local Tasks/History.  Duplicate imports
        # already use this validator; first imports need the same readback.
        _ensure_imported_static_increment(site, source_id, generation_id, resources, bindings)
        bindings = _validate_import_bindings(
            site, source_id, generation_id, resources,
            [[remote, local] for remote, local in sorted(bindings.items())],
        )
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
            if len(completed) >= len(facts) or type(inflight) is not list or len(inflight) != 3:
                raise ValueError("machine transfer previous import is unconfirmed; unknown task admission")
            fact = facts[len(completed)]
            if inflight[0] != fact["remote_task_id"]:
                raise ValueError("machine transfer previous import is unconfirmed; checkpoint task differs")
            if inflight[1] is None and inflight[2] is None:
                recovered = _recover_unconfirmed_quick_ping_admission(
                    site, package_id, fact, raw[fact["raw_member"]],
                    source_id=source_id, generation_id=generation_id,
                )
                if recovered is not None:
                    checkpoint.update(inflight=recovered)
                    inflight = checkpoint.record["inflight"]
                else:
                    recovered = _recover_unconfirmed_collection_admission(
                        site, fact, source_id=source_id, generation_id=generation_id,
                    )
                    if recovered is not None:
                        checkpoint.update(inflight=recovered)
                        inflight = checkpoint.record["inflight"]
                    elif _has_unconfirmed_machine_admission(site, fact, source_id=source_id, generation_id=generation_id):
                        raise ValueError("machine transfer previous import is unconfirmed; unknown task admission")
                    else:
                        checkpoint.update(inflight=None)
                        inflight = None
            elif None in inflight:
                raise ValueError("machine transfer previous import is unconfirmed; unknown task admission")
        if inflight is not None:
            try:
                _check_completed_return(site, host, package_id, fact, raw[fact["raw_member"]], inflight,
                                        source_id=source_id, generation_id=generation_id)
            except (ValueError, LookupError, OSError):
                try:
                    _resume_unfinished_exact_return(site,host,publication,package_id,fact,raw[fact["raw_member"]],inflight,
                        source_id=source_id,generation_id=generation_id)
                except (ValueError,LookupError,OSError) as exc:
                    raise ValueError("machine transfer previous import is unconfirmed; exact unfinished task blocked") from exc
            checkpoint.update(tasks=completed + [inflight], inflight=None)
            completed = checkpoint.record["tasks"]
        task_bindings = [(row[0], row[1]) for row in completed]
        for fact in facts[len(completed):]:
            if fact["operation"]=="SYSLOG":
                from netconsole.repositories.v2_persistent_syslog_facts import _publish_verified_syslog_facts
                session=_next_syslog_return_session(host)
                body=raw[fact["raw_member"]]
                projection=_mapped_syslog_return_rows(host,fact,body,session=session,source_id=source_id,generation_id=generation_id,receipt_sha="")
                mapping=[list(row[-3:]) for row in projection]
                expected_locator,expected_receipt=_returned_raw_evidence(package_id,fact,body,syslog_mapping=mapping)
                receipt_sha=sha256(expected_receipt).hexdigest()
                rows=tuple((*row[:11],receipt_sha,*row[12:]) for row in projection)
                checkpoint.update(inflight=[fact["remote_task_id"],None,None])
                admission=admit_collection_task(host,operation="SYSLOG",session_id=session,source_id=None,generation_id=None,
                    device_id=None,address_id=None,role=None,admitted_at_ns=fact["observed_at_ns"])
                exact=[fact["remote_task_id"],admission.task_id,admission.session_id]
                checkpoint.update(inflight=exact)
                transition_collection_task(host,admission,expected="ADMITTED",state="RUNNING")
                locator,observed_sha=_write_raw(site,package_id,fact,body,syslog_mapping=mapping)
                if (locator,observed_sha)!=(expected_locator,receipt_sha): raise ValueError("returned Syslog wrapper changed")
                stored=_publish_verified_syslog_facts(host,host.directory/"history.sqlite3",tuple(row[:-3] for row in rows),mapped_rows=rows)
                if stored!=rows: raise ValueError("returned Syslog immutable Facts differ")
                finish_collection_task(host,admission,outcome="OBSERVED",fact_count=len(rows),raw_receipt_sha256=receipt_sha,
                    raw_file_id=sha256(locator.encode()).hexdigest()[:32],receipt_file_id=sha256(receipt_sha.encode()).hexdigest()[:32],
                    raw_locator=locator,observed_at_ns=fact["terminal_at_ns"])
                checkpoint.update(tasks=checkpoint.record["tasks"]+[exact],inflight=None)
                task_bindings.append((fact["remote_task_id"],admission.task_id))
                continue
            target = bindings.get(fact["device_local_id"]) or site.resolve_source_device(SourceDeviceKey(source_id, generation_id, fact["device_local_id"]))
            if target is None:
                raise ValueError("returned fact references an unknown source device")
            address = fact["address"]
            if address is None:
                raise ValueError("returned fact requires an exact management address")
            address_id = _address_id(site, target, fact["role"], address, observed_at_ns=fact["observed_at_ns"])
            controller = None
            if fact["operation"] == "FIT_AP_OPTICAL":
                request, _ = _verified_return_optical(fact, raw[fact["raw_member"]], site_id=site.site_id, source_id=source_id, generation_id=generation_id)
                controller = bindings.get(request.ac_id) or site.resolve_source_device(SourceDeviceKey(source_id, generation_id, request.ac_id))
                if controller is None:
                    raise ValueError("returned optical references an unknown source controller")
            checkpoint.update(inflight=[fact["remote_task_id"], None, None])
            if fact["operation"]=="QUICK_PING":
                from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target,admit_runtime_quick_ping
                resolved=resolve_runtime_target(host,target,address_id,source_id=source_id,generation_id=generation_id)
                if (resolved.role,resolved.address)!=(fact["role"],fact["address"]):
                    raise ValueError("Quick Ping returned address binding differs")
                request,admitted=admit_runtime_quick_ping(host,resolved)
                exact=[fact["remote_task_id"],admitted.task_id,admitted.session_id]
                checkpoint.update(inflight=exact)
                body=raw[fact["raw_member"]]
                locator,receipt_sha=_write_raw(site,package_id,fact,body)
                _publish_return_quick_ping(host,request,admitted,package_id,fact,body,locator,receipt_sha)
                checkpoint.update(tasks=checkpoint.record["tasks"]+[exact],inflight=None)
                task_bindings.append((fact["remote_task_id"],admitted.task_id))
                continue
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
            elif fact["operation"]=="MR_MESH_LINK":
                from netconsole.repositories.v2_persistent_mr_mesh_link import publish_mr_mesh_observations
                rows=_mr_mesh_host_rows(host,fact,raw[fact["raw_member"]],session=admission.session_id,target=target,address_id=address_id,source_id=source_id,generation_id=generation_id,receipt_sha=receipt_sha)
                count=publish_mr_mesh_observations(host,rows)
            elif fact["operation"]=="AC_MESH_LINK":
                from netconsole.repositories.v2_persistent_ac_mesh_link import publish_ac_mesh_observations
                rows=_ac_mesh_host_rows(host,fact,raw[fact["raw_member"]],session=admission.session_id,target=target,address_id=address_id,source_id=source_id,generation_id=generation_id,receipt_sha=receipt_sha)
                count=publish_ac_mesh_observations(host,rows)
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
                    source_receipt=fact["source_receipt"],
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
