"""Integer-only V2 machine resource and collection-result transfer.

This is deliberately separate from the retired site-package path.  A package
contains only a bounded Static resource delta and already-collected Raw/Facts;
the receiver creates its own local Tasks/History IDs and keeps an explicit
source-generation binding for every incoming local device number.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot
from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot

MAX_TRANSFER_BYTES = 16 * 1024 * 1024
MAX_RESOURCES = 2_000
MAX_FACTS = 2_000
MAX_RAW_BYTES = 4 * 1024 * 1024
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_KINDS = frozenset({"switch", "ac", "fit_ap", "mr", "other"})
_OPERATIONS = frozenset({"AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY"})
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
    if type(item) is not dict or set(item) != _FACT_KEYS:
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


def export_machine_return(
    destination: Path, *, site_id: int, source_id: int, generation_id: int, base_revision: int,
    revision: int, resources: list[dict[str, object]], facts: list[dict[str, object]], raw: dict[str, bytes],
) -> MachineTransferReport:
    """Write a canonical bounded package from a slave's completed V2 work."""
    if not isinstance(destination, Path) or not destination.is_absolute() or destination.exists():
        raise ValueError("machine transfer destination must be a new absolute file")
    site_id, source_id, generation_id = (_positive(value, label) for value, label in (
        (site_id, "site_id"), (source_id, "source_id"), (generation_id, "generation_id"),
    ))
    if type(base_revision) is not int or base_revision < 0 or type(revision) is not int or revision != base_revision + 1:
        raise ValueError("machine transfer revision must follow its base")
    if type(resources) is not list or not 0 < len(resources) <= MAX_RESOURCES:
        raise ValueError("machine transfer requires a bounded resource delta")
    if type(facts) is not list or len(facts) > MAX_FACTS:
        raise ValueError("machine transfer facts exceed their bound")
    normalized_resources = [_normalize_resource(item) for item in resources]
    normalized_facts = [_normalize_fact(item) for item in facts]
    raw_items: list[tuple[str, bytes]] = []
    for fact in normalized_facts:
        member = fact["raw_member"]
        payload = raw.get(member)
        if type(payload) is not bytes or len(payload) > MAX_RAW_BYTES or sha256(payload).hexdigest() != fact["raw_sha256"]:
            raise ValueError("returned Raw payload does not match its fact")
        raw_items.append((member, payload))
    if len({name for name, _ in raw_items}) != len(raw_items):
        raise ValueError("returned Raw members must be unique")
    manifest = _canonical({
        "kind": "netconsole-v2-machine-transfer", "schema": 1, "site_id": site_id,
        "source_id": source_id, "generation_id": generation_id, "base_revision": base_revision,
        "revision": revision, "resource_count": len(normalized_resources), "fact_count": len(normalized_facts),
    })
    resource_bytes, fact_bytes = _canonical(normalized_resources), _canonical(normalized_facts)
    package_id = _package_digest(manifest, resource_bytes, fact_bytes, raw_items)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(destination.name + f".{os.getpid()}.tmp")
    try:
        with ZipFile(staging, "w", compression=ZIP_STORED, allowZip64=False) as archive:
            archive.writestr(_zip_info("manifest.json"), manifest)
            archive.writestr(_zip_info("resources.json"), resource_bytes)
            archive.writestr(_zip_info("facts.json"), fact_bytes)
            for name, payload in raw_items:
                archive.writestr(_zip_info(name), payload)
        if staging.stat().st_size > MAX_TRANSFER_BYTES:
            raise ValueError("machine transfer exceeds its byte limit")
        os.replace(staging, destination)
    finally:
        staging.unlink(missing_ok=True)
    return MachineTransferReport(destination, package_id, revision, len(normalized_resources), len(normalized_facts))


def _read_package(path: Path) -> tuple[str, dict, list[dict], list[dict], dict[str, bytes]]:
    if not isinstance(path, Path) or not path.is_file() or path.stat().st_size > MAX_TRANSFER_BYTES:
        raise ValueError("machine transfer package is missing or too large")
    with ZipFile(path) as archive:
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
        if type(resources) is not list or len(resources) != manifest["resource_count"] or not 0 < len(resources) <= MAX_RESOURCES:
            raise ValueError("machine transfer resource count is invalid")
        if type(facts) is not list or len(facts) != manifest["fact_count"] or len(facts) > MAX_FACTS:
            raise ValueError("machine transfer fact count is invalid")
        resources = [_normalize_resource(item) for item in resources]
        facts = [_normalize_fact(item) for item in facts]
        raw = {}
        for fact in facts:
            name = fact["raw_member"]
            if name in raw or name not in names:
                raise ValueError("machine transfer fact Raw member is missing or duplicated")
            payload = archive.read(name)
            if len(payload) > MAX_RAW_BYTES or sha256(payload).hexdigest() != fact["raw_sha256"]:
                raise ValueError("machine transfer Raw digest mismatch")
            raw[name] = payload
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
        value = json.loads(path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("machine transfer import ledger is invalid") from exc
    if type(value) is not dict or set(value) != {"schema", "packages"} or value["schema"] != 1 or type(value["packages"]) is not list:
        raise ValueError("machine transfer import ledger is invalid")
    return value["packages"]


def _write_ledger(path: Path, packages: list[dict[str, object]]) -> None:
    staging = path.with_name(path.name + f".{os.getpid()}.tmp")
    try:
        staging.write_bytes(_canonical({"schema": 1, "packages": packages}))
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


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
            current = site.device(mapped)
            if current is None or current[2] or current[1] != item["kind"]:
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


def _write_raw(site, package_id: str, fact: dict[str, object], payload: bytes) -> tuple[str, str]:
    folder = site.directory / "raw" / "machine-transfer"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{package_id[:16]}-{fact['remote_task_id']}"
    locator = f"machine-transfer/{stem}.raw"
    raw_path = site.directory / "raw" / locator
    receipt_path = raw_path.with_suffix(".receipt")
    kind = {"AC_FIT_AP_RESOURCES": "ac-fit-ap-resources", "SWITCH_PORT_INVENTORY": "switch-port-inventory"}[fact["operation"]]
    receipt = _canonical({"kind": kind, "raw_sha256": sha256(payload).hexdigest(), "remote_task_id": fact["remote_task_id"]})
    for path, value in ((raw_path, payload), (receipt_path, receipt)):
        if path.exists():
            if path.read_bytes() != value:
                raise ValueError("machine transfer Raw path has conflicting existing bytes")
        else:
            path.write_bytes(value)
    return locator, sha256(receipt).hexdigest()


def import_machine_return(site, package_path: Path, *, source_id: int, generation_id: int) -> MachineImportReport:
    """Apply one slave return to a host with local integer IDs and idempotency."""
    source_id, generation_id = _positive(source_id, "source_id"), _positive(generation_id, "generation_id")
    package_id, manifest, resources, facts, raw = _read_package(package_path)
    if manifest["site_id"] != _positive(site.site_id, "host site_id") or manifest["source_id"] != source_id or manifest["generation_id"] != generation_id:
        raise ValueError("machine transfer is outside the selected host/source scope")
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
    bindings = _resource_bindings(site, source_id, generation_id, resources)
    publication = _IntegerPublicationSite(site)
    host = _ReadOnlySite(site.directory, site.site_id, __import__("threading").Event())
    task_bindings: list[tuple[int, int]] = []
    for fact in facts:
        target = bindings.get(fact["device_local_id"]) or site.resolve_source_device(SourceDeviceKey(source_id, generation_id, fact["device_local_id"]))
        if target is None:
            raise ValueError("returned fact references an unknown source device")
        address = fact["address"]
        if address is None:
            raise ValueError("returned fact requires an exact management address")
        address_id = _address_id(site, target, fact["role"], address)
        admission = admit_collection_task(
            host, operation=fact["operation"], session_id=None, source_id=source_id, generation_id=generation_id,
            device_id=target, address_id=address_id, role=fact["role"], admitted_at_ns=fact["observed_at_ns"],
        )
        transition_collection_task(host, admission, expected="ADMITTED", state="RUNNING")
        locator, receipt_sha = _write_raw(site, package_id, fact, raw[fact["raw_member"]])
        evidence = fact["raw_sha256"]
        if fact["operation"] == "AC_FIT_AP_RESOURCES":
            count = publish_fit_ap_resource_snapshot(
                publication, task_id=admission.task_id, session_id=admission.session_id, ac_id=target,
                address_id=address_id, source_id=source_id, generation_id=generation_id,
                observed_at_ns=fact["observed_at_ns"], evidence=evidence, resources=fact["items"],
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
            raw_locator=locator, observed_at_ns=fact["observed_at_ns"],
        )
        task_bindings.append((fact["remote_task_id"], admission.task_id))
    ledger.append({
        "package_id": package_id, "source_id": source_id, "generation_id": generation_id,
        "revision": manifest["revision"], "device_bindings": [[remote, local] for remote, local in sorted(bindings.items())],
        "task_bindings": [[remote, local] for remote, local in task_bindings],
    })
    _write_ledger(ledger_path, ledger)
    return MachineImportReport(package_id, True, manifest["revision"], tuple(sorted(bindings.items())), tuple(task_bindings))


__all__ = ["MachineImportReport", "MachineTransferReport", "export_machine_return", "import_machine_return"]
