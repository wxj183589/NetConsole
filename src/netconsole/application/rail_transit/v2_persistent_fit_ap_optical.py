"""Publish verified pre-provisioned FIT-AP Raw into a separately approved Dynamic."""

from collections.abc import Callable
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
from time import time_ns
from threading import Event
import re
import sqlite3

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _reserve_persistent_v2_collector
from netconsole.application.rail_transit.v2_persistent_fit_ap import (
    ApprovedH3cFitApOpticalCollector, FitApOpticalCapture, TrustedFitApTargetApproval, _MAX_OPTICAL_BYTES, _fit_ap_optical_rows,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object, _publish_approved_empty_pair
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.core.v2_history_index_scope import _format_history_utc
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION, read_fit_ap_assignment_periods
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_persistent_fit_ap_optical import (
    _publish_verified_fit_ap_optical, commit_terminal_fit_ap_optical,
)
from netconsole.repositories.v2_persistent_fit_ap_target import _read_current_fit_ap_address
from netconsole.repositories.v2_persistent_rail_placement import read_fit_ap_segment_candidates_at_times
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_RECEIPT_LIMIT = 4096


@dataclass(frozen=True, slots=True)
class ApprovedFitApOpticalSlot:
    """Independent host approval of exact capture and already-existing native files."""

    target: TrustedFitApTargetApproval
    capture: FitApOpticalCapture
    dynamic_file_id: str
    raw_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    static_file_id: str

    def __post_init__(self) -> None:
        ids = (self.dynamic_file_id, self.raw_directory_id, self.raw_file_id, self.receipt_file_id, self.static_file_id)
        if (
            type(self.target) is not TrustedFitApTargetApproval
            or type(self.capture) is not FitApOpticalCapture or self.capture.target != self.target.request
            or any(type(i) is not str or re.fullmatch("[0-9a-f]{32}", i) is None for i in ids)
            or len(set(ids)) != len(ids) or self.target.reservation.guard_file_id in ids
        ):
            raise ValueError("FIT-AP optical slot requires independently approved scope and files")


@dataclass(frozen=True, slots=True)
class ApprovedFitApOpticalProjection(ApprovedFitApOpticalSlot):
    """The native slot approval plus exact committed receipt digest."""

    receipt_sha256: str

    def __post_init__(self) -> None:
        ApprovedFitApOpticalSlot.__post_init__(self)
        if type(self.receipt_sha256) is not str or re.fullmatch("[0-9a-f]{64}", self.receipt_sha256) is None:
            raise ValueError("FIT-AP optical projection requires an exact receipt digest")



class NativeFitApOpticalDeferred(RuntimeError):
    """Verified Raw remains available; this live run did not publish new Facts."""

    def __init__(self, projection: ApprovedFitApOpticalProjection) -> None:
        super().__init__("FIT-AP native optical analysis deferred after verified Raw")
        self.projection = projection


@contextmanager
def _hold_legacy_optical_site(approval: ApprovedFitApOpticalSlot):
    reservation = approval.target.reservation
    enrollment = reservation.enrollment
    if enrollment.site_schema != _SCHEMA_VERSION:
        # The legacy IntegerFitApRequest is not a typed split target, and
        # neither this reservation nor a legacy task admits a split write.
        raise PermissionError("split FIT-AP optical requires an exact typed target and independent write admission")
    with _reserve_persistent_v2_collector(reservation, approved_static_file_id=approval.static_file_id) as site:
        if (type(site) is not _ReadOnlySite or not site.active()
                or site.site_schema != enrollment.site_schema or site.site_id != enrollment.site_id
                or site.directory != enrollment.root / str(enrollment.site_id)):
            raise PermissionError("FIT-AP optical held site differs from its active legacy enrollment")
        yield site


def _pin_fit_ap_optical_folder(root, site, approval, held):
    layer = site.directory / "raw"
    domain = layer / "fit_ap_optical"
    folder = domain / f"session-{approval.capture.session_id}"
    _pin_raw_object(root, layer, held, directory=True)
    _pin_raw_object(root, domain, held, directory=True)
    _, folder_id = _pin_raw_object(root, folder, held, directory=True)
    if folder_id != approval.raw_directory_id:
        raise ValueError("FIT-AP optical native Raw directory differs from approval")
    return folder


def capture_native_fit_ap_optical(
    approval: ApprovedFitApOpticalSlot, *, collect: ApprovedH3cFitApOpticalCollector,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event,
) -> ApprovedFitApOpticalProjection:
    """Capture to exactly one established NTFS pair; return a projection witness."""
    if (
        runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not ApprovedFitApOpticalSlot
        or type(collect) is not ApprovedH3cFitApOpticalCollector or collect.approval != approval.target
    ):
        raise PermissionError("FIT-AP optical capture requires independently approved Desktop ports")
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample):
        raise ValueError("FIT-AP optical capture requires typed resource evidence and stop signal")
    if stop.is_set():
        raise InterruptedError("FIT-AP optical cancelled before capture")
    enrollment = approval.target.reservation.enrollment
    with (
        _hold_legacy_optical_site(approval) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        with site.transaction_guard(), closing(site._open("static")) as static:
            request = approval.capture.target
            address = _read_current_fit_ap_address(site, request)
            period = read_fit_ap_assignment_periods(static, (request.fit_ap_id,)).get(request.fit_ap_id, 0)
        if address != approval.target.approved_address or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("FIT-AP optical native root or current target differs from approval")
        folder = _pin_fit_ap_optical_folder(root, site, approval, held)

        def publish(payload, receipt):
            _publish_approved_empty_pair(
                root, folder, sequence=approval.capture.sequence, raw_file_id=approval.raw_file_id,
                receipt_file_id=approval.receipt_file_id, payload=payload, receipt=receipt,
                payload_limit=_MAX_OPTICAL_BYTES, receipt_limit=_RECEIPT_LIMIT,
            )

        publish(None, None)
        if stop.is_set():
            raise InterruptedError("FIT-AP optical cancelled before capture")
        if not decide_pressure(sample(), budget).may_start_capture:
            raise RuntimeError("FIT-AP optical capture held by resource budget")
        if stop.is_set():
            raise InterruptedError("FIT-AP optical cancelled before capture")
        payload = collect(address)
        receipt = _fit_ap_optical_receipt(approval.capture, address, payload, time_ns(), assignment_period=period)
        publish(payload, receipt)
        return ApprovedFitApOpticalProjection(
            approval.target, approval.capture, approval.dynamic_file_id, approval.raw_directory_id,
            approval.raw_file_id, approval.receipt_file_id, approval.static_file_id, sha256(receipt).hexdigest(),
        )



def run_native_fit_ap_optical(
    approval: ApprovedFitApOpticalSlot, *, collect: ApprovedH3cFitApOpticalCollector,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event,
    revalidate: Callable[[], None] | None = None, retain_unconfirmed: bool = False,
) -> tuple[ApprovedFitApOpticalProjection, int]:
    """Run one approved native capture through Raw-first current publication."""
    projection = capture_native_fit_ap_optical(
        approval, collect=collect, budget=budget, sample=sample, stop=stop,
    )
    return projection, analyze_captured_fit_ap_optical(
        projection, budget=budget, sample=sample, stop=stop, revalidate=revalidate,
        retain_unconfirmed=retain_unconfirmed,
    )


def analyze_captured_fit_ap_optical(
    projection: ApprovedFitApOpticalProjection, *, budget: ResourceBudget,
    sample: Callable[[], ResourceSample], stop: Event, revalidate: Callable[[], None] | None = None,
    retain_unconfirmed: bool = False, admission: CollectionAdmission | None = None,
) -> int:
    """Analyze the retained witness under the current resource and approval gates."""
    try:
        if stop.is_set() or not decide_pressure(sample(), budget).may_start_analysis:
            raise NativeFitApOpticalDeferred(projection)
        if revalidate is not None:
            revalidate()
        if admission is None:
            return publish_native_fit_ap_optical(projection, stop=stop)
        return publish_native_fit_ap_optical(projection, stop=stop, admission=admission)
    except NativeFitApOpticalDeferred:
        raise
    except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as cause:
        if not retain_unconfirmed:
            raise
        # Raw and receipt were already independently verified; retain their
        # exact witness even if Current publication cannot be confirmed.
        raise NativeFitApOpticalDeferred(projection) from cause


def _fit_ap_optical_receipt(
    capture: FitApOpticalCapture, address: str, payload: bytes, observed_at_ns: int, *, assignment_period: int = 0,
) -> bytes:
    metadata = {
        "kind": "fit-ap-optical", "schema": 1, "capture": asdict(capture),
        "address": address, "observed_at_ns": require_id(observed_at_ns),
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }
    if assignment_period:
        metadata.update(schema=2, assignment_period=require_id(assignment_period))
    return json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("ascii")


def _verify_fit_ap_optical_receipt(receipt, capture, address, payload, observed_at_ns):
    metadata = json.loads(receipt)
    if type(metadata) is not dict:
        raise ValueError("invalid FIT-AP optical receipt")
    period = require_id(metadata.get("assignment_period")) if metadata.get("schema") == 2 else 0
    if receipt != _fit_ap_optical_receipt(capture, address, payload, observed_at_ns, assignment_period=period):
        raise ValueError("FIT-AP optical Raw bytes, timestamp or integer scope do not match receipt")
    return period


def publish_native_fit_ap_optical(
    approval: ApprovedFitApOpticalProjection, *, stop: Event | None = None,
    admission: CollectionAdmission | None = None,
) -> int:
    """Verify Raw under held pins and commit exact optical observations."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not ApprovedFitApOpticalProjection:
        raise PermissionError("FIT-AP optical native projection requires trusted Desktop approval")
    if stop is not None and type(stop) is not Event:
        raise ValueError("FIT-AP optical requires a typed stop signal")
    if stop is not None and stop.is_set():
        raise NativeFitApOpticalDeferred(approval)
    capture = approval.capture
    request = capture.target
    if admission is not None and (
        type(admission) is not CollectionAdmission or (
            admission.site_id, admission.operation, admission.session_id, admission.source_id,
            admission.generation_id, admission.device_id, admission.address_id, admission.role,
        ) != (
            request.site_id, "FIT_AP_OPTICAL", capture.session_id, request.target.source_id,
            request.target.generation_id, request.fit_ap_id, request.address_id, request.role,
        )
    ):
        raise PermissionError("FIT-AP optical receipt differs from the exact task admission")
    enrollment = approval.target.reservation.enrollment
    with (
        _hold_legacy_optical_site(approval) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        address = _read_current_fit_ap_address(site, request)
        if address != approval.target.approved_address or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("FIT-AP optical native root or current target differs from approval")

        folder = _pin_fit_ap_optical_folder(root, site, approval, held)
        raw, raw_id = _pin_raw_object(root, folder / f"{capture.sequence}.raw", held)
        index, index_id = _pin_raw_object(root, folder / f"{capture.sequence}.receipt", held)
        if (raw_id, index_id) != (approval.raw_file_id, approval.receipt_file_id):
            raise ValueError("FIT-AP optical native Raw identities differ from approval")
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, _MAX_OPTICAL_BYTES))
        receipt = root.api.read_snapshot(index, root.api.snapshot_length(index, _RECEIPT_LIMIT))
        if not payload or sha256(receipt).hexdigest() != approval.receipt_sha256:
            raise ValueError("FIT-AP optical native Raw receipt is empty or unapproved")
        metadata = json.loads(receipt)
        stamp = require_id(metadata.get("observed_at_ns") if type(metadata) is dict else None)
        period = _verify_fit_ap_optical_receipt(receipt, capture, address, payload, stamp)
        if stop is not None and stop.is_set():
            raise NativeFitApOpticalDeferred(approval)
        rows = _fit_ap_optical_rows(payload)

        dynamic = site.directory / "dynamic.sqlite3"
        handle, identity = root.api.open_checked(dynamic, held, directory=False, read_control=True, pinned_index=True)
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != approval.dynamic_file_id:
            raise ValueError("FIT-AP optical native Dynamic differs from approval")
        with site.transaction_guard():
            _no_live_journals(dynamic)
            length = root.api.snapshot_length(handle, 1 << 50)
            _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
            if stop is not None and stop.is_set():
                raise NativeFitApOpticalDeferred(approval)
            values = tuple((
                request.fit_ap_id, request.address_id, row["optical_interface_normalized"], request.ac_id,
                request.target.source_id, request.target.generation_id, stamp, _power(row["rx_power"]),
                _power(row["tx_power"]), row.get("module_status") or "unknown",
                row.get("optical_status") or "unknown", approval.receipt_sha256,
            ) for row in rows)
            if admission is None:
                if not _publish_verified_fit_ap_optical(site, values, assignment_period=period, stop=stop):
                    raise NativeFitApOpticalDeferred(approval)
            else:
                try:
                    commit_terminal_fit_ap_optical(
                        site, admission, values, sequence=capture.sequence,
                        raw_receipt_sha256=approval.receipt_sha256, raw_file_id=raw_id,
                        receipt_file_id=index_id, completed_at_ns=time_ns(), assignment_period=period, stop=stop,
                    )
                except InterruptedError as cause:
                    raise NativeFitApOpticalDeferred(approval) from cause
        return len(rows)


def _power(value: object) -> float | None:
    if value is None or value == "":
        return None
    if type(value) not in {str, int, float} or re.fullmatch(r"[-+]?\d+(?:\.\d+)?", str(value)) is None:
        return None
    number = float(value)
    if not isfinite(number):
        raise ValueError("FIT-AP optical power is not finite")
    return number


def _read_verified_native_optical_record(site, root, item):
    from netconsole.repositories.v2_persistent_collection_tasks import _read_completed_raw_binding

    if item.role not in ("PRIMARY", "BACKUP") or type(item.fact_count) is not int or not 1<=item.fact_count<=128:
        raise PermissionError("native optical History captured role/count differs")
    verified=_read_completed_raw_binding(site,operation=item.operation,locator=item.raw_locator,
        source_id=item.source_id,generation_id=item.generation_id,device_id=item.device_id,
        address_id=item.address_id,role=item.role,fact_count=item.fact_count,receipt_sha256=item.raw_receipt_sha256)
    if verified!=item:
        raise PermissionError("native optical History index changed")
    request, address, stamp, payload, _ = _read_verified_native_optical_pair(site, root, item)
    rows = _fit_ap_optical_rows(payload)
    if len(rows) != item.fact_count:
        raise ValueError("native optical History observed count differs")
    return request, address, stamp, rows, payload


def _read_verified_native_optical_pair(site, root, item):
    """Read the pinned Raw pair and its original source, endpoint and capture time."""
    from ipaddress import ip_address
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest

    locator = item.raw_locator
    found = re.fullmatch(r"fit_ap_optical/session-([1-9][0-9]{0,18})/([1-9][0-9]{0,18})\.raw", locator or "")
    if found is None or int(found.group(1)) != item.session_id:
        raise PermissionError("native optical History locator differs")
    path=site.directory/"raw"/locator
    with ExitStack() as held:
        for folder in (path.parent.parent.parent,path.parent.parent,path.parent):
            _pin_raw_object(root,folder,held,directory=True)
        raw,raw_id=_pin_raw_object(root,path,held)
        receipt_handle,receipt_id=_pin_raw_object(root,path.with_suffix(".receipt"),held)
        if (raw_id,receipt_id)!=(item.raw_file_id,item.receipt_file_id):
            raise PermissionError("native optical History file identity differs")
        payload=root.api.read_snapshot(raw,root.api.snapshot_length(raw,_MAX_OPTICAL_BYTES))
        receipt=root.api.read_snapshot(receipt_handle,root.api.snapshot_length(receipt_handle,_RECEIPT_LIMIT))
        if sha256(receipt).hexdigest()!=item.raw_receipt_sha256:
            raise ValueError("native optical History receipt digest differs")
        try:
            metadata = json.loads(receipt)
            capture_fields = dict(metadata["capture"])
            target_fields = dict(capture_fields.pop("target"))
            for key in ("controller", "target"):
                target_fields[key] = SourceDeviceKey(**target_fields[key])
            request = IntegerFitApRequest(**target_fields)
            capture = FitApOpticalCapture(target=request, **capture_fields)
            stamp = require_id(metadata["observed_at_ns"])
            address = metadata["address"]
            if (type(address) is not str or "%" in address or str(ip_address(address))!=address
                    or ip_address(address).is_unspecified or ip_address(address).is_multicast
                    or address=="255.255.255.255"):
                raise ValueError("noncanonical optical History address")
        except (TypeError,KeyError,ValueError) as exc:
            raise ValueError("native optical History receipt invalid") from exc
        if ((request.site_id,request.fit_ap_id,request.address_id,request.role,
             request.target.source_id,request.target.generation_id,capture.session_id,capture.sequence)
            !=(site.site_id,item.device_id,item.address_id,item.role,item.source_id,item.generation_id,item.session_id,int(found.group(2)))):
            raise PermissionError("native optical History original receipt scope differs")
        _verify_fit_ap_optical_receipt(receipt, capture, address, payload, stamp)
        # History checks original stable source bindings, never today's AC parent.
        with site.transaction_guard(),closing(site._open("static")) as static:
            for source_key,device in ((request.target,request.fit_ap_id),(request.controller,request.ac_id)):
                if static.execute("""SELECT device_id FROM source_device_bindings
                     WHERE source_id=? AND generation_id=? AND local_device_id=?""",
                     (source_key.source_id,source_key.generation_id,source_key.local_device_id)).fetchone()!=(device,):
                    raise PermissionError("native optical History recorded device binding differs")
    return request, address, stamp, payload, receipt


def read_native_fit_ap_optical_history_raw(
    site, root, *, fit_ap_id, address_id, task_id, session_id, ac_id, receipt_sha256,
):
    """Read the original Raw for one exact native optical History selection."""
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task

    item = read_collection_history_task(site, task_id)
    if item is None or (
        item.site_id, item.task_id, item.operation, item.outcome, item.device_id, item.address_id,
        item.session_id, item.raw_receipt_sha256,
    ) != (site.site_id, task_id, "FIT_AP_OPTICAL", "OBSERVED", fit_ap_id, address_id, session_id, receipt_sha256):
        raise LookupError("native optical History Raw selection differs")
    if item.raw_locator is None or not item.raw_locator.startswith("fit_ap_optical/"):
        raise LookupError("native optical History Raw selection is not local")
    request, _, _, _, payload = _read_verified_native_optical_record(site, root, item)
    if request.ac_id != ac_id:
        raise LookupError("native optical History controller differs")
    if not site.active():
        raise ValueError("native optical History lease ended")
    return payload


def read_native_fit_ap_optical_history(site, root, *, fit_ap_id, address_id, role, from_ns, before_ns,
                                      cursor_ns=None,cursor_task=None,limit=8,include_observation_location=False):
    """Read exact native local Raw history, not later Dynamic Current."""
    from netconsole.core.v2_integer_identity import encode_id
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history
    for value in (fit_ap_id,address_id,from_ns,before_ns):
        require_id(value)
    if (role not in ("PRIMARY","BACKUP") or not from_ns<before_ns or before_ns-from_ns>31*86400*10**9
            or type(limit) is not int or not 1<=limit<=8
            or (cursor_ns is None)!=(cursor_task is None)
            or cursor_ns is not None and not from_ns<=require_id(cursor_ns)<before_ns):
        raise ValueError("invalid native optical History selection")
    if cursor_task is not None:
        require_id(cursor_task)
    scanned=read_collection_history(site,operation="FIT_AP_OPTICAL",device_id=fit_ap_id,address_id=address_id,
        after_observed_at_ns=cursor_ns or from_ns,before_observed_at_ns=before_ns,
        after_task_id=cursor_task,limit=limit+1)
    results=[]
    capture_times = []
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    for item in scanned[:limit]:
        if item.outcome!="OBSERVED" or item.raw_locator is None or not item.raw_locator.startswith("fit_ap_optical/"):
            continue
        request, address, stamp, rows, _ = _read_verified_native_optical_record(site, root, item)
        if (request.fit_ap_id, request.address_id) != (fit_ap_id, address_id):
            raise PermissionError("native optical History original AP differs from selection")
        if include_observation_location:
            # The receipt marks observation time. Task completion is only the page cursor.
            capture_times.append(_format_history_utc(epoch + timedelta(milliseconds=stamp // 1_000_000)))
        results.append({"task_id":encode_id(item.task_id),"session_id":encode_id(item.session_id),"ac_id":encode_id(request.ac_id),"source_id":encode_id(item.source_id),
                "generation_id":encode_id(item.generation_id),"captured_at_ns":str(stamp),
                "completed_at_ns":str(item.observed_at_ns),"role":item.role,"address":address,
                "raw_receipt_sha256":item.raw_receipt_sha256,
                "observations":[{"interface":row["optical_interface_normalized"],"rx_dbm":_power(row["rx_power"]),
                                 "tx_dbm":_power(row["tx_power"]),
                                 "module_status":row.get("module_status") or "unknown",
                                 "optical_status":row.get("optical_status") or "unknown"} for row in rows]})
    if capture_times:
        placements = read_fit_ap_segment_candidates_at_times(site, fit_ap_id=fit_ap_id, times=tuple(capture_times))
        for row, at in zip(results, capture_times, strict=True):
            matches = placements[at]
            if len(matches) == 1:
                segment, start, end = matches[0]
                row["observation_location"] = {
                    "status": "LOCATED", "segment_id": encode_id(segment),
                    "from_station_id": encode_id(start), "to_station_id": encode_id(end),
                }
            else:
                row["observation_location"] = {"status": "AMBIGUOUS" if matches else "UNKNOWN"}
    if not site.active():
        raise PermissionError("native optical History lease ended")
    boundary=scanned[limit-1] if len(scanned)>limit else None
    return {"items":results,"scanned_count":min(limit,len(scanned)),
        "next_cursor":None if boundary is None else {"observed_at_ns":str(boundary.observed_at_ns),"task_id":encode_id(boundary.task_id)}}
