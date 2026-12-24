"""Publish verified pre-provisioned FIT-AP Raw into a separately approved Dynamic."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict, dataclass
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
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_persistent_fit_ap_optical import (
    _publish_verified_fit_ap_optical, commit_terminal_fit_ap_optical,
)
from netconsole.repositories.v2_persistent_fit_ap_target import _read_current_fit_ap_address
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
        _reserve_persistent_v2_collector(
            approval.target.reservation, approved_static_file_id=approval.static_file_id,
        ) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        address = _read_current_fit_ap_address(site, approval.capture.target)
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
        receipt = _fit_ap_optical_receipt(approval.capture, address, payload, time_ns())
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
    capture: FitApOpticalCapture, address: str, payload: bytes, observed_at_ns: int,
) -> bytes:
    return json.dumps({
        "kind": "fit-ap-optical", "schema": 1, "capture": asdict(capture),
        "address": address, "observed_at_ns": require_id(observed_at_ns),
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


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
        _reserve_persistent_v2_collector(
            approval.target.reservation, approved_static_file_id=approval.static_file_id,
        ) as site,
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
        if receipt != _fit_ap_optical_receipt(capture, address, payload, stamp):
            raise ValueError("FIT-AP optical Raw bytes, timestamp or integer scope do not match receipt")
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
                _power(row["tx_power"]), approval.receipt_sha256,
            ) for row in rows)
            if admission is None:
                if not _publish_verified_fit_ap_optical(site, values, stop=stop):
                    raise NativeFitApOpticalDeferred(approval)
            else:
                try:
                    commit_terminal_fit_ap_optical(
                        site, admission, values, sequence=capture.sequence,
                        raw_receipt_sha256=approval.receipt_sha256, raw_file_id=raw_id,
                        receipt_file_id=index_id, completed_at_ns=time_ns(), stop=stop,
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
