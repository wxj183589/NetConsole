"""Raw-first publication for one independently approved AC resource capture."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
import re
import sqlite3
from collections import Counter
from threading import Event

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import (
    CONNECTION_RECORD_COMMAND, SWITCH_OVER_RECORD_COMMAND, H3cAcResourceSession, IntegerAcResourceCapture,
    capture_native_ac_fit_ap_resources, complete_ac_resource_envelope, derive_unauthenticated_ap_report, _raw_payload, _resource_rows,
    fit_ap_serial_fingerprint, read_observed_fit_ap_assignments, _COMMAND_REJECTION,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object, _publish_approved_empty_pair
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_foundation import _fit_ap_assignment_schema_present
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission, CollectionHistoryItem
from netconsole.repositories.v2_persistent_device_metadata import _table as has_device_archive_metadata
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    commit_terminal_fit_ap_resource_snapshot, read_fit_ap_resource_current, verify_fit_ap_resource_fact,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_RAW_LIMIT = 4 * 1024 * 1024
_RECEIPT_LIMIT = 4096
_HEX32 = re.compile(r"[0-9a-f]{32}")
_MAX_FIT_AP_ARCHIVE_ROWS = _RAW_LIMIT // 64


@dataclass(frozen=True, slots=True)
class ApprovedAcResourceSlot:
    reservation: ApprovedV2CollectorReservation
    capture: IntegerAcResourceCapture
    session_id: int
    dynamic_file_id: str
    raw_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    static_file_id: str

    def __post_init__(self) -> None:
        require_id(self.session_id)
        ids = (
            self.dynamic_file_id, self.raw_directory_id, self.raw_file_id,
            self.receipt_file_id, self.static_file_id,
        )
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.capture) is not IntegerAcResourceCapture
            or self.capture.site_id != self.reservation.enrollment.site_id
            or any(type(value) is not str or _HEX32.fullmatch(value) is None for value in ids)
            or len(set(ids)) != len(ids) or self.reservation.guard_file_id in ids
        ):
            raise ValueError("AC resource capture requires exact independent native files")


@dataclass(frozen=True, slots=True)
class ApprovedAcResourceProjection(ApprovedAcResourceSlot):
    observed_at_ns: int
    raw_sha256: str
    receipt_sha256: str
    raw_payload: bytes
    resources: tuple[dict[str, object], ...]

    def __post_init__(self) -> None:
        ApprovedAcResourceSlot.__post_init__(self)
        require_id(self.observed_at_ns)
        if (
            type(self.raw_payload) is not bytes or not 1 <= len(self.raw_payload) <= _RAW_LIMIT
            or type(self.raw_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.raw_sha256)
            or sha256(self.raw_payload).hexdigest() != self.raw_sha256
            or type(self.receipt_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.receipt_sha256)
            or type(self.resources) is not tuple
        ):
            raise ValueError("AC resource capture projection is invalid")


@dataclass(frozen=True, slots=True)
class AcResourceRawWitness:
    observed_at_ns: int
    receipt_sha256: str


class AcResourceRawOnly(RuntimeError):
    """Confirmed original bytes exist; no complete normal projection is claimed."""
    def __init__(self, witness: AcResourceRawWitness):
        super().__init__("AC resource Raw retained; analysis or complete command capture unconfirmed")
        self.witness = witness


def _pin_ac_resource_folder(root, site, slot, held):
    layer = site.directory / "raw"
    domain = layer / "ac_fit_ap_resources"
    folder = domain / f"session-{slot.session_id}"
    _pin_raw_object(root, layer, held, directory=True)
    _pin_raw_object(root, domain, held, directory=True)
    _, folder_id = _pin_raw_object(root, folder, held, directory=True)
    if folder_id != slot.raw_directory_id:
        raise ValueError("AC resource Raw directory differs from approval")
    return folder


def _read_current_address(site, capture: IntegerAcResourceCapture) -> str:
    with site.transaction_guard(), closing(site._open("static")) as static:
        row = static.execute(
            """SELECT a.address FROM management_addresses AS a
               JOIN devices AS d USING(device_id)
               WHERE a.address_id=? AND a.device_id=? AND a.role=? AND d.kind='ac' AND d.retired=0""",
            (capture.address_id, capture.ac_id, capture.role),
        ).fetchone()
    if row is None or type(row[0]) is not str:
        raise LookupError("AC resource target is not enrolled")
    return row[0]


def _read_fit_ap_archive_scope(site, ac_id: int) -> dict[str, tuple[int, int, int]]:
    """Take one site-wide archive read, counting retired and other-AC claimants."""
    try:
        with site.transaction_guard(), closing(site._open("static")) as static:
            static.execute("PRAGMA query_only=ON")
            static.execute("BEGIN")
            if not has_device_archive_metadata(static):
                return {}
            # Include the period so an AP moved away and back during capture still invalidates its binding.
            has_periods = _fit_ap_assignment_schema_present(static)
            period_column = "p.assignment_period" if has_periods else "NULL"
            period_join = "LEFT JOIN fit_ap_assignment_periods p ON p.fit_ap_id=d.device_id" if has_periods else ""
            rows = static.execute(
                f"""SELECT d.device_id,d.retired,r.ac_id,m.serial,m.updated_at_ns,{period_column}
                   FROM device_metadata m JOIN devices d USING(device_id)
                   LEFT JOIN fit_ap_ac r ON r.fit_ap_id=d.device_id
                   {period_join}
                   WHERE d.kind='fit_ap' AND m.source='USER_CONFIRMED' AND m.serial IS NOT NULL LIMIT ?""",
                (_MAX_FIT_AP_ARCHIVE_ROWS + 1,),
            ).fetchall()
        if len(rows) > _MAX_FIT_AP_ARCHIVE_ROWS:
            return {}
        fingerprints = [fit_ap_serial_fingerprint(row[3]) for row in rows]
        occurrences = Counter(fingerprints)
        return {
            fingerprint: (require_id(device), require_id(revision), 0 if period is None else require_id(period))
            for (device, retired, controller, _, revision, period), fingerprint in zip(rows, fingerprints, strict=True)
            if fingerprint and occurrences[fingerprint] == 1 and not retired and controller == ac_id
        }
    except (OSError, LookupError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
        return {}


def _receipt(capture: IntegerAcResourceCapture, session_id: int, payload: bytes, observed_at_ns: int) -> bytes:
    return json.dumps({
        "kind": "ac-fit-ap-resources", "schema": 1, "capture": asdict(capture),
        "session_id": require_id(session_id), "observed_at_ns": require_id(observed_at_ns),
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


def _supports_switch_over_report(site, capture: IntegerAcResourceCapture) -> bool:
    """Use the exact current endpoint's closed display version diagnostic."""
    from netconsole.application.rail_transit.v2_config_snapshot_capture import IntegerConfigSnapshotTarget
    from netconsole.parsers.h3c.version_parser import parse_comware_version_details
    from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw_evidence
    from netconsole.repositories.v2_persistent_device_software_version import (
        read_device_software_version_current, read_device_software_version_history,
    )
    from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target

    scope = {"device_id": capture.ac_id, "address_id": capture.address_id}
    try:
        target = resolve_runtime_target(site, **scope, source_id=capture.source_id, generation_id=capture.generation_id)
        if (target.kind, target.role, target.address) != ("ac", capture.role, capture.approved_address):
            return False
        with site.transaction_guard():
            current = read_device_software_version_current(site, **scope)
            if (current["status"] != "observed" or current["software_major"] != "9"
                    or str(current["software_release"]).upper() not in {"1210P01", "R1210P01"}
                    or (current["source_id"], current["generation_id"], current["role"])
                    != (capture.source_id, capture.generation_id, capture.role)):
                return False
            facts, _ = read_device_software_version_history(site, **scope, limit=1)
            fields = ("device_id", "address_id", "source_id", "generation_id", "role", "observed_at_ns",
                      "evidence", "software_version", "software_major", "software_release")
            if not facts or any(facts[0][key] != current[key] for key in fields):
                return False
            fact = facts[0]
            item, payload, _ = read_exact_persisted_task_raw_evidence(
                site, fact["task_id"], fact["session_id"], fact["raw_receipt_sha256"],
            )
        if ((item.operation, item.outcome, item.device_id, item.address_id, item.source_id, item.generation_id,
             item.role, str(item.observed_at_ns), sha256(payload).hexdigest()) != (
                "DEVICE_DIAGNOSTIC", "OBSERVED", capture.ac_id, capture.address_id, capture.source_id,
                capture.generation_id, capture.role, current["observed_at_ns"], current["evidence"],
        )):
            return False
        document = json.loads(payload)
        expected = IntegerConfigSnapshotTarget(capture.site_id, target.source_id, target.generation_id,
            target.local_device_id, target.device_id, target.address_id, target.role, target.address)
        if (document["kind"], document["schema"], document["scope"], document["observed_at_ns"]) != (
            "device-diagnostic", 1, asdict(expected), item.observed_at_ns,
        ):
            return False
        command = document["commands"][0]
        if command["command"] != "display version" or type(command["output"]) is not str:
            return False
        output = command["output"]
        headers = re.findall(r"(?im)^[ \t]*H3C\s+Comware\s+(?:Platform\s+)?Software\b[^\r\n]*", output)
        models = re.findall(r"(?im)^[ \t]*H3C[ \t]+(\S+)[ \t]+uptime is\b", output)
        if len(headers) != 1 or [model.upper() for model in models] != ["WX3820X"]:
            return False
        parsed = parse_comware_version_details(headers[0])
        return parsed is not None and parsed["software_version"] == current["software_version"]
    except (OSError, LookupError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
        return False


def capture_approved_ac_resources(
    slot: ApprovedAcResourceSlot, *, session: H3cAcResourceSession,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event,
) -> ApprovedAcResourceProjection:
    """Capture exactly the approved AC endpoint and persist Raw before Facts."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(slot) is not ApprovedAcResourceSlot:
        raise PermissionError("AC resource capture requires independent Desktop approval")
    if type(budget) is not ResourceBudget or not callable(sample) or type(stop) is not Event:
        raise ValueError("AC resource capture requires typed resource evidence and stop signal")
    enrollment = slot.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        address = _read_current_address(site, slot.capture)
        if address != slot.capture.approved_address or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("AC resource current Static target differs from approval")
        folder = _pin_ac_resource_folder(root, site, slot, held)
        _publish_approved_empty_pair(
            root, folder, sequence=1, raw_file_id=slot.raw_file_id,
            receipt_file_id=slot.receipt_file_id, payload=None, receipt=None,
            payload_limit=_RAW_LIMIT, receipt_limit=_RECEIPT_LIMIT,
        )
        witness = None
        def persist(payload, stamp):
            nonlocal witness
            receipt = _receipt(slot.capture, slot.session_id, payload, stamp)
            _publish_approved_empty_pair(
                root, folder, sequence=1, raw_file_id=slot.raw_file_id,
                receipt_file_id=slot.receipt_file_id, payload=payload, receipt=receipt,
                payload_limit=_RAW_LIMIT, receipt_limit=_RECEIPT_LIMIT,
            )
            witness = AcResourceRawWitness(stamp, sha256(receipt).hexdigest())

        archive = _read_fit_ap_archive_scope(site, slot.capture.ac_id)

        def capture_identity() -> str | None:
            if not archive or _read_fit_ap_archive_scope(site, slot.capture.ac_id) != archive:
                return None
            return json.dumps({key: [identity, period] if period else identity
                               for key, (identity, _, period) in archive.items()},
                              sort_keys=True, separators=(",", ":"))

        try:
            projection = capture_native_ac_fit_ap_resources(
                slot.capture, session=session, budget=budget, sample=sample, stop=stop, persist_raw=persist,
                switch_over_supported=_supports_switch_over_report(site, slot.capture),
                capture_fit_ap_identity=capture_identity if archive else None,
            )
        except BaseException as exc:
            if witness is not None:
                raise AcResourceRawOnly(witness) from exc
            raise
        if witness is None or witness.observed_at_ns != projection.observed_at_ns:
            raise ValueError("AC resource Raw receipt was not confirmed")
        return ApprovedAcResourceProjection(
            slot.reservation, slot.capture, slot.session_id, slot.dynamic_file_id,
            slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id, slot.static_file_id,
            projection.observed_at_ns, projection.raw_sha256, witness.receipt_sha256,
            projection.raw_payload, projection.resources,
        )


def publish_approved_ac_resources(
    projection: ApprovedAcResourceProjection, *, admission: CollectionAdmission, stop: Event | None = None,
) -> int:
    """Verify the committed Raw pair and publish its terminal resource observation."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(projection) is not ApprovedAcResourceProjection:
        raise PermissionError("AC resource projection requires trusted Desktop approval")
    capture = projection.capture
    if type(admission) is not CollectionAdmission or (
        admission.site_id, admission.operation, admission.session_id, admission.source_id,
        admission.generation_id, admission.device_id, admission.address_id, admission.role,
    ) != (
        capture.site_id, "AC_FIT_AP_RESOURCES", projection.session_id, capture.source_id,
        capture.generation_id, capture.ac_id, capture.address_id, capture.role,
    ):
        raise PermissionError("AC resource receipt differs from the exact collection admission")
    enrollment = projection.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(
            projection.reservation, approved_static_file_id=projection.static_file_id,
        ) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if _read_current_address(site, projection.capture) != projection.capture.approved_address or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("AC resource current Static target differs from approval")
        folder = _pin_ac_resource_folder(root, site, projection, held)
        raw, raw_id = _pin_raw_object(root, folder / "1.raw", held)
        receipt_handle, receipt_id = _pin_raw_object(root, folder / "1.receipt", held)
        if (raw_id, receipt_id) != (projection.raw_file_id, projection.receipt_file_id):
            raise ValueError("AC resource Raw identities differ from approval")
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, _RAW_LIMIT))
        receipt = root.api.read_snapshot(receipt_handle, root.api.snapshot_length(receipt_handle, _RECEIPT_LIMIT))
        if payload != projection.raw_payload or sha256(payload).hexdigest() != projection.raw_sha256:
            raise ValueError("AC resource Raw payload differs from capture witness")
        if sha256(receipt).hexdigest() != projection.receipt_sha256 or receipt != _receipt(
            projection.capture, projection.session_id, payload, projection.observed_at_ns,
        ):
            raise ValueError("AC resource Raw receipt differs from capture witness")
        dynamic = site.directory / "dynamic.sqlite3"
        handle, identity = root.api.open_checked(dynamic, held, directory=False, read_control=True, pinned_index=True)
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != projection.dynamic_file_id:
            raise ValueError("AC resource Dynamic differs from approval")
        with site.transaction_guard():
            _no_live_journals(dynamic)
        return commit_terminal_fit_ap_resource_snapshot(
            site, admission, observed_at_ns=projection.observed_at_ns,
            evidence=projection.raw_sha256, resources=list(projection.resources),
            raw_receipt_sha256=projection.receipt_sha256, raw_file_id=raw_id, receipt_file_id=receipt_id, stop=stop,
        )


def verify_ac_resource_readback(site, item, payload: bytes):
    """Reparse exact retained command bytes and compare immutable Fact evidence."""
    outputs=json.loads(payload)
    if not complete_ac_resource_envelope(outputs) or _raw_payload(outputs)!=payload:
        raise ValueError("AC observed resource Raw is incomplete")
    rows=_resource_rows(outputs,item.device_id,item.observed_at_ns)
    count=verify_fit_ap_resource_fact(
        site,task_id=item.task_id,session_id=item.session_id,ac_id=item.device_id,address_id=item.address_id,
        source_id=item.source_id,generation_id=item.generation_id,observed_at_ns=item.observed_at_ns,
        evidence=sha256(payload).hexdigest(),resources=list(rows),
        allow_prior_host_clock=True,
    )
    if count != item.fact_count:
        raise ValueError("AC resource exact indexed Fact count differs")


def verify_ac_resource_history_snapshot(
    site, snapshot: dict,
) -> tuple[CollectionHistoryItem, bytes, IntegerAcResourceCapture | None]:
    """Reconcile the snapshot and recover its original native capture endpoint."""
    from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw_evidence

    item, payload, receipt = read_exact_persisted_task_raw_evidence(
        site, snapshot["task_id"], snapshot["session_id"], snapshot["raw_receipt_sha256"],
    )
    indexed_identity = (
        item.site_id, item.task_id, item.session_id, item.operation, item.device_id, item.address_id,
        item.source_id, item.generation_id, item.observed_at_ns, item.outcome, item.fact_count,
        item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator,
    )
    snapshot_identity = (
        snapshot["site_id"], snapshot["task_id"], snapshot["session_id"], "AC_FIT_AP_RESOURCES",
        snapshot["ac_id"], snapshot["address_id"], snapshot["source_id"], snapshot["generation_id"],
        snapshot["observed_at_ns"], "OBSERVED", len(snapshot["resources"]),
        snapshot["raw_receipt_sha256"], snapshot["raw_file_id"], snapshot["receipt_file_id"],
        snapshot["raw_locator"],
    )
    if (indexed_identity != snapshot_identity or sha256(payload).hexdigest() != snapshot["evidence"]):
        raise ValueError("AC resource History snapshot differs from its exact Raw binding")
    verify_ac_resource_readback(site, item, payload)
    return item, payload, _native_capture_from_receipt(item, payload, receipt)


def _native_capture_from_receipt(item, payload: bytes, receipt: bytes) -> IntegerAcResourceCapture | None:
    if item.raw_locator != f"ac_fit_ap_resources/session-{item.session_id}/1.raw":
        return None
    document = json.loads(receipt)
    scope = document.get("capture") if type(document) is dict else None
    address = scope.get("approved_address") if type(scope) is dict else None
    if type(address) is not str or not address or len(address) > 253 or "%" in address:
        return None
    capture = IntegerAcResourceCapture(item.site_id, item.source_id, item.generation_id,
                                       item.device_id, item.address_id, item.role, address)
    if receipt != _receipt(capture, item.session_id, payload, item.observed_at_ns):
        return None
    return capture


def read_ac_switch_over_report(site, task_id: int, session_id: int, receipt_sha256: str) -> tuple[dict, CollectionHistoryItem, bytes]:
    """Project one AC-reported report with the original capture's provenance."""
    from netconsole.core.ap_identity.normalizers import normalize_mac_key
    from netconsole.application.rail_transit.v2_fit_ap_connection_time_updates import _unique_rows_by_name
    from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import _apid
    from netconsole.parsers.h3c.ac.wlan_ap_address_parser import parse_wlan_ap_addresses
    from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list
    from netconsole.parsers.h3c.ac.wlan_ap_switch_over_record_parser import parse_wlan_ap_switch_over_record
    from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw_evidence

    item, payload, receipt = read_exact_persisted_task_raw_evidence(site, task_id, session_id, receipt_sha256)
    if (item.operation, item.outcome) != ("AC_FIT_AP_RESOURCES", "OBSERVED"):
        raise LookupError("a completed AC resource observation is required")
    verify_ac_resource_readback(site, item, payload)
    capture = _native_capture_from_receipt(item, payload, receipt)
    if capture is None:
        raise LookupError("original AC capture scope is unavailable")
    outputs = json.loads(payload)
    raw = outputs.get(SWITCH_OVER_RECORD_COMMAND)
    report = {
        "task_id": encode_id(task_id), "session_id": encode_id(session_id), "raw_receipt_sha256": receipt_sha256,
        "ac_id": encode_id(capture.ac_id), "address_id": encode_id(capture.address_id),
        "role": capture.role, "captured_address": capture.approved_address,
        "observed_at_ns": str(item.observed_at_ns), "status": "not_captured", "records": [],
    }
    if raw is None:
        return report, item, payload
    if _COMMAND_REJECTION.search(raw):
        return {**report, "status": "rejected"}, item, payload
    records, complete = parse_wlan_ap_switch_over_record(raw)
    if not records:
        # The reference supplies no distinct empty-output example. A bare
        # prompt or a header without rows cannot establish an empty report.
        return {**report, "status": "unparseable"}, item, payload

    inventory = parse_wlan_ap_list(outputs["display wlan ap all"])
    apids = Counter(_apid(row.get("apid")) for row in inventory)
    inventory_by_name = _unique_rows_by_name(inventory)
    addresses = [row for line in outputs["display wlan ap all address"].splitlines()
                 for row in parse_wlan_ap_addresses(line).values()]
    addresses_by_name = _unique_rows_by_name(addresses)
    macs = Counter(normalize_mac_key(row.get("ap_mac")) for row in addresses)
    for record in records:
        name = record["reported_ap_name"]
        inventory_row, address = inventory_by_name.get(name), addresses_by_name.get(name)
        apid = _apid(inventory_row.get("apid")) if inventory_row else None
        mac = normalize_mac_key(address.get("ap_mac")) if address else None
        record["ap_mac"] = (mac if apid is not None and apids[apid] == 1 and mac is not None
                            and mac != "000000000000" and not int(mac[:2], 16) & 1 and macs[mac] == 1 else None)
    return {**report, "status": "observed" if complete else "partial", "records": records}, item, payload


def read_ac_connection_observation(
    site, snapshot: dict, *, mac: str | None = None, role: str | None = None, address: str | None = None,
    assignment: tuple[int, int] | None = None,
    verify_raw: Callable[[CollectionHistoryItem, bytes], None] | None = None,
) -> dict | None:
    """Project one connection-record observation from its exact immutable AC snapshot."""
    from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import _apid
    from netconsole.core.ap_identity.normalizers import normalize_mac_key
    from netconsole.parsers.h3c.ac.wlan_ap_address_parser import parse_wlan_ap_addresses
    from netconsole.parsers.h3c.ac.wlan_ap_connection_record_parser import parse_wlan_ap_connection_record_rows
    from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list

    result = {key: str(snapshot[key]) for key in ("task_id", "session_id", "observed_at_ns")}

    def unavailable(reason: str) -> dict | None:
        if assignment is not None:
            return None
        return {**result, "record": None, "reason": reason, "raw_receipt_sha256": None, "fact_count": None}

    try:
        item, payload, capture = verify_ac_resource_history_snapshot(site, snapshot)
        if verify_raw is not None:
            verify_raw(item, payload)
    except (OSError, LookupError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
        return unavailable("RAW_EVIDENCE_UNAVAILABLE")

    if capture is None or (assignment is None and (capture.role, capture.approved_address) != (role, address)):
        return unavailable("AC_ENDPOINT_UNPROVEN")

    outputs = json.loads(payload)
    inventory = parse_wlan_ap_list(outputs["display wlan ap all"])
    assignments = read_observed_fit_ap_assignments(outputs, inventory)
    # The usual address map collapses repeated AP names. Preserve duplicates
    # here so the proof cannot be supplied by the last of two conflicting rows.
    addresses = [entry for line in outputs["display wlan ap all address"].splitlines()
                 for entry in parse_wlan_ap_addresses(line).values()]
    if assignment is not None:
        identified = [entry for entry in inventory if assignments.get(_apid(entry.get("apid"))) == assignment]
        if len(identified) != 1:
            return None
        endpoints = [entry for entry in addresses if entry["ap_name"] == identified[0]["ap_name"]]
        if len(endpoints) != 1:
            return None
        mac = normalize_mac_key(endpoints[0].get("ap_mac"))
    if mac is None or mac == "000000000000" or int(mac[:2], 16) & 1:
        return unavailable("AP_IDENTITY_UNPROVEN")
    matches = [entry for entry in addresses if normalize_mac_key(entry.get("ap_mac")) == mac]
    if len(matches) != 1:
        return unavailable("AP_IDENTITY_UNPROVEN")
    name = matches[0]["ap_name"]
    inventory_matches = [entry for entry in inventory if entry.get("ap_name") == name]
    if len(inventory_matches) != 1 or sum(entry.get("ap_name") == name for entry in addresses) != 1:
        return unavailable("AP_IDENTITY_UNPROVEN")
    apid = _apid(inventory_matches[0].get("apid"))
    if apid is None or sum(_apid(entry.get("apid")) == apid for entry in inventory) != 1:
        return unavailable("AP_IDENTITY_UNPROVEN")

    facts = [entry for entry in snapshot["resources"]
             if normalize_mac_key(entry.get("ap_mac")) == mac and _apid(entry.get("apid")) == apid]
    if len(facts) != 1:
        return unavailable("AP_IDENTITY_UNPROVEN")
    fact = facts[0]
    fact_name = fact.get("ap_name")
    if fact_name != name and normalize_mac_key(fact_name) != mac:
        return unavailable("AP_IDENTITY_UNPROVEN")
    # The verified AC capture can still be saved when it contains no usable record for this AP.
    verified_capture = {**result, "record": None, "raw_receipt_sha256": item.raw_receipt_sha256,
                        "fact_count": item.fact_count}
    if assignment is not None:
        verified_capture.update(
            fit_ap_id=encode_id(assignment[0]), fit_ap_assignment_period=str(assignment[1]), ap_mac=mac,
            ac_id=encode_id(capture.ac_id), address_id=encode_id(capture.address_id), role=capture.role,
            address=capture.approved_address, source_id=encode_id(capture.source_id),
            generation_id=encode_id(capture.generation_id), raw_sha256=snapshot["evidence"],
        )
    record_status = fact.get("connection_record_status")
    if record_status != "observed":
        reason = ("CONNECTION_RECORD_NOT_CAPTURED" if CONNECTION_RECORD_COMMAND not in outputs
                  else "CONNECTION_RECORD_UNAVAILABLE")
        return {**verified_capture, "reason": reason}

    observed_at = datetime.fromtimestamp(item.observed_at_ns // 1_000_000_000, UTC)
    records = parse_wlan_ap_connection_record_rows(outputs[CONNECTION_RECORD_COMMAND], collected_at=observed_at)
    candidates = [entry for entry in records if entry.get("ap_name") == name or entry.get("ap_mac") == mac]
    if not candidates:
        return {**verified_capture, "reason": "CONNECTION_RECORD_ABSENT"}
    record = candidates[0]
    if len(candidates) != 1 or record.get("ap_mac") not in (None, mac):
        if assignment is not None:
            return {**verified_capture, "reason": "CONNECTION_RECORD_IDENTITY_UNPROVEN"}
        return unavailable("CONNECTION_RECORD_IDENTITY_UNPROVEN")
    original_assignment = assignments.get(apid)
    selector = record["ap_name"]
    if selector != name:
        # Older Facts can carry the command's MAC selector as their AP name.
        # Confirm it against this capture's assignment and exact report row.
        if (original_assignment is None or fact_name not in (name, selector)
                or fact.get("raw_line") != record["raw_line"]
                or any(entry["ap_name"] != name and normalize_mac_key(entry["ap_name"]) == mac
                       for entry in (*inventory, *addresses))):
            return unavailable("AP_IDENTITY_UNPROVEN")
    elif fact_name != name:
        return unavailable("AP_IDENTITY_UNPROVEN")
    if assignment is None and original_assignment is not None:
        fit_ap_id, period = original_assignment
        verified_capture["fit_ap_id"] = encode_id(fit_ap_id)
        verified_capture["fit_ap_assignment_period"] = encode_id(period) if period else "0"
    return {**verified_capture, "reason": None, "record": {
        "ap_name": name, "apid": str(apid), "state": record["connection_state"],
        "ip": record["connection_ip"], "device_time": record["connection_time"],
    }}


def _current_ac_history_item(site,current,*,role):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history
    ac_id,address_id=current["ac_id"],current["address_id"]
    source_id,generation_id,observed_at_ns=(current["source_id"],current["generation_id"],current["observed_at_ns"])
    items = read_collection_history(site,operation="AC_FIT_AP_RESOURCES",device_id=ac_id,address_id=address_id,
        after_observed_at_ns=observed_at_ns,before_observed_at_ns=observed_at_ns+1 if observed_at_ns<9223372036854775807 else None,limit=2)
    if not items:
        return None
    if len(items)!=1:
        raise PermissionError("AC selected resource history is ambiguous")
    item=items[0]
    if item.observed_at_ns!=observed_at_ns or item.role not in ("PRIMARY", "BACKUP") or (
        item.source_id,item.generation_id,item.outcome,item.fact_count)!=(
        source_id,generation_id,"OBSERVED",len(current["items"])):
        raise PermissionError("AC selected resource indexed observation differs")
    return item


def _verified_native_current_ac_payload(site,root,held,current,item,*,role,address):
    """Share the same exact terminal native Raw/Fact proof with every reader."""
    from netconsole.repositories.v2_persistent_collection_tasks import _read_completed_raw_binding
    ac_id,address_id=current["ac_id"],current["address_id"]
    source_id,generation_id,observed_at_ns,evidence=(current["source_id"],current["generation_id"],
        current["observed_at_ns"],current["evidence"])
    expected_locator=f"ac_fit_ap_resources/session-{item.session_id}/1.raw"
    if item.raw_locator!=expected_locator or not item.raw_receipt_sha256:
        raise PermissionError("AC selected resource native Raw locator differs")
    bound=_read_completed_raw_binding(site,operation=item.operation,locator=expected_locator,
        source_id=source_id,generation_id=generation_id,device_id=ac_id,address_id=address_id,
        role=item.role,fact_count=item.fact_count,receipt_sha256=item.raw_receipt_sha256)
    if bound!=item:
        raise PermissionError("AC selected resource Tasks/History binding changed")
    domain=site.directory/"raw"/"ac_fit_ap_resources"
    folder=domain/f"session-{item.session_id}"
    _pin_raw_object(root,domain,held,directory=True)
    _pin_raw_object(root,folder,held,directory=True)
    raw,raw_id=_pin_raw_object(root,folder/"1.raw",held)
    receipt,receipt_id=_pin_raw_object(root,folder/"1.receipt",held)
    if (raw_id,receipt_id)!=(item.raw_file_id,item.receipt_file_id):
        raise PermissionError("AC selected resource original Raw identities changed")
    payload=root.api.read_snapshot(raw,root.api.snapshot_length(raw,_RAW_LIMIT))
    body=root.api.read_snapshot(receipt,root.api.snapshot_length(receipt,_RECEIPT_LIMIT))
    capture=IntegerAcResourceCapture(site.site_id,source_id,generation_id,ac_id,address_id,item.role,address)
    if (sha256(payload).hexdigest()!=evidence or sha256(body).hexdigest()!=item.raw_receipt_sha256
        or body!=_receipt(capture,item.session_id,payload,observed_at_ns) or not site.active()):
        raise PermissionError("AC selected resource original receipt differs")
    verify_ac_resource_readback(site,item,payload)
    # The original publication atomically writes the same resource projection
    # to Dynamic and immutable History. Reparse may tolerate only historical
    # parser host clock metadata; these two stored projections must agree fully.
    verify_fit_ap_resource_fact(site,task_id=item.task_id,session_id=item.session_id,ac_id=ac_id,address_id=address_id,
        source_id=source_id,generation_id=generation_id,observed_at_ns=observed_at_ns,evidence=evidence,
        resources=current["items"])
    return payload


def verify_native_ac_current(site,root,held,current,*,role,address) -> bytes:
    """Reject an incomplete/RAW_ONLY projection without erasing its evidence."""
    item=_current_ac_history_item(site,current,role=role)
    if item is None:
        raise ValueError("AC Current terminal History is unavailable")
    return _verified_native_current_ac_payload(site,root,held,current,item,role=role,address=address)


def read_current_ac_unauthenticated(site, root, held, *, ac_id, address_id, role, address,
                                        source_id, generation_id, observed_at_ns, evidence):
    """Read one selected native resource observation's optional original command.

    The Current selector alone never grants arbitrary Raw access. Only the
    original completed Tasks/History admission, pinned physical Raw pair and
    exact main Fact projection can authorize this read-only derived list.
    """
    from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
    current = read_fit_ap_resource_current(site, ac_id=ac_id, address_id=address_id)
    if current.get("status") != "observed" or (
        current["source_id"], current["generation_id"], current["observed_at_ns"], current["evidence"]
    ) != (source_id, generation_id, observed_at_ns, evidence):
        raise PermissionError("AC selected resource observation changed")
    target = preview_runtime_target(site, ac_id, address_id)
    if (target.kind, target.role, target.address) != ("ac", role, address):
        raise PermissionError("AC selected management address changed")
    item=_current_ac_history_item(site,current,role=role)
    if item is None:
        return {"status":"unknown","reason":"evidence_unavailable","items":[]}
    expected_locator=f"ac_fit_ap_resources/session-{item.session_id}/1.raw"
    if item.raw_locator != expected_locator:
        # Imported peer evidence uses a different receipt identity. Never
        # disguise that as a locally captured original or silently read it.
        if type(item.raw_locator) is str and item.raw_locator.startswith("machine-transfer/"):
            return {"status":"unknown","reason":"peer_evidence","items":[]}
        raise PermissionError("AC selected resource native Raw locator differs")
    payload=_verified_native_current_ac_payload(site,root,held,current,item,role=role,address=address)
    return derive_unauthenticated_ap_report(payload)
