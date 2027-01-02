"""Fixed product optical authorization; the Host must supply its own H3C session."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
from ipaddress import ip_address
import json
from threading import Event, Lock
from sqlite3 import DatabaseError
from time import time_ns

from netconsole.application.rail_transit.v2_fit_ap_host_session import (
    HostFitApCredentialProvider, HostFitApSshCloseUnconfirmed, HostFitApSshCredential, open_native_fit_ap_ssh_session,
)
from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_fit_ap import (
    ApprovedH3cFitApOpticalCollector, FitApOpticalCapture, FitApOpticalCommandRejected, TrustedFitApTargetApproval,
    _MAX_OPTICAL_BYTES,
)
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import (
    ApprovedFitApOpticalSlot, NativeFitApOpticalDeferred,
    _RECEIPT_LIMIT, _pin_fit_ap_optical_folder, _verify_fit_ap_optical_receipt,
    analyze_captured_fit_ap_optical, capture_native_fit_ap_optical,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.v2_product_fit_ap_credentials import PendingFitApCredential
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, pin_collection_indexes, read_exact_finite_collection,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import SourceDeviceKey, decode_id, encode_id
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current
from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest
from netconsole.repositories.v2_typed_fit_ap_target import TypedFitApTargetRequest, read_typed_fit_ap_target
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, CollectionTaskStatus, admit_collection_task, confirm_collection_drain,
    finish_collection_task, read_collection_history_task, read_collection_task,
    read_failed_optical_raw_binding, transition_collection_task,
)
from netconsole.services.v2_site_ssh_relay import SiteSshRelayRoute
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex, _protected_profile,
)
from netconsole.storage.v2_host_operator_approval import _hold_product_grant
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_FILENAME = "product-fit-ap-optical-approval.json"
_KIND = "netconsole-v2-product-fit-ap-optical-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "source_id", "generation_id", "controller_local_id", "target_local_id",
    "ac_id", "fit_ap_id", "address_id", "role", "address", "session_id", "sequence",
    "guard_file_id", "static_file_id", "dynamic_file_id", "raw_directory_id", "raw_file_id", "receipt_file_id",
    "evidence_volume_id", "evidence_file_id",
}


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True, slots=True)
class _Grant:
    slot: ApprovedFitApOpticalSlot
    location: TrustedCatalogReceiptLocation
    launch: str
    digest: str

    @property
    def data_ids(self):
        slot = self.slot
        return (
            slot.target.reservation.enrollment.approved_root_file_id,
            slot.target.reservation.guard_file_id, slot.static_file_id, slot.dynamic_file_id,
            slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id,
        )


def _check_split_optical_target(enrollment, record):
    """Internal protected-record precheck only; returns no grant or write ticket.

    Called only while the fixed product grant is held. The reservation owns
    native validation; a path, IP, DTO or catalog lease cannot replace it.
    The existing reservation does not yet support v4, so production fails
    closed there. Even a future successful check is not capture authority.
    """
    if type(enrollment) is not TrustedV2CatalogEnrollment or enrollment.site_schema != 4:
        raise PermissionError("typed optical precheck requires split enrollment")
    source, generation = decode_id(record["source_id"]), decode_id(record["generation_id"])
    request = TypedFitApTargetRequest(
        enrollment.site_id, SourceDeviceKey(source, generation, decode_id(record["controller_local_id"])),
        SourceDeviceKey(source, generation, decode_id(record["target_local_id"])),
        *(decode_id(record[key]) for key in ("ac_id", "fit_ap_id", "address_id")), record["role"],
    )
    # Validate this operation identity too, before any reservation or collection.
    decode_id(record["session_id"])
    decode_id(record["sequence"])
    address = record["address"]
    if type(address) is not str or "%" in address:
        raise ValueError("typed optical requires a canonical usable endpoint")
    endpoint = ip_address(address)
    if (str(endpoint) != address or endpoint.is_unspecified or endpoint.is_multicast
            or address == "255.255.255.255"):
        raise ValueError("typed optical requires a canonical usable endpoint")
    reservation = ApprovedV2CollectorReservation(enrollment, record["guard_file_id"])
    with _reserve_persistent_v2_collector(reservation, approved_static_file_id=record["static_file_id"]) as site:
        if (site.directory != enrollment.root / str(enrollment.site_id)
                or read_typed_fit_ap_target(site, request) != record["address"]):
            raise PermissionError("typed optical target differs from protected approval")


@contextmanager
def _hold_native_grant(selection, receipt, launch):
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (record, _):
        if (
            not _hex(launch, 32) or record["launch_id"] != launch
            or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256
        ):
            raise PermissionError("FIT-AP optical approval differs from current launch or enrolled snapshot")
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
            receipt.root_file_id, receipt.static_snapshot_sha256,
            site_schema=receipt.site_schema,
        )
        if receipt.site_schema == 4:
            _check_split_optical_target(enrollment, record)
            # Binding validation is not authorization. Do not construct a legacy
            # target/slot or yield an owner until a trusted v4 writer exists.
            raise PermissionError("independent FIT-AP native capture authorization unavailable")
        source, generation = decode_id(record["source_id"]), decode_id(record["generation_id"])
        request = IntegerFitApRequest(
            receipt.site_id, SourceDeviceKey(source, generation, decode_id(record["controller_local_id"])),
            SourceDeviceKey(source, generation, decode_id(record["target_local_id"])),
            *(decode_id(record[key]) for key in ("ac_id", "fit_ap_id", "address_id")), record["role"],
        )
        target = TrustedFitApTargetApproval(
            ApprovedV2CollectorReservation(enrollment, record["guard_file_id"]), request, record["address"],
        )
        slot = ApprovedFitApOpticalSlot(
            target, FitApOpticalCapture(request, decode_id(record["session_id"]), decode_id(record["sequence"])),
            *(record[key] for key in ("dynamic_file_id", "raw_directory_id", "raw_file_id", "receipt_file_id", "static_file_id")),
        )
        location = TrustedCatalogReceiptLocation(
            selection.location.directory / "fit-ap-optical-evidence",
            record["evidence_volume_id"], record["evidence_file_id"],
        )
        grant = _Grant(slot, location, launch, sha256(_canonical(record)).hexdigest())
        if (
            len(set(grant.data_ids)) != len(grant.data_ids)
            or (location.volume_id, location.file_id) in {
                (selection.location.volume_id, selection.location.file_id),
                *((receipt.root_volume_id, identity) for identity in grant.data_ids),
            }
            or receipt.root.is_relative_to(selection.location.directory)
            or location.directory.is_relative_to(receipt.root)
        ):
            raise PermissionError("FIT-AP optical approval requires independent DATA and operator evidence")
        yield grant


class ProductFitApOpticalOwner:
    """One fixed protected slot and an already-authorized Host-owned session.

    Binding does not start acquisition, supply credentials or create a grant.
    No renderer-controlled address, credentials, session, or storage is accepted.
    """

    def __init__(
        self, selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str,
        *, session=None, credential_provider: HostFitApCredentialProvider | None = None,
        budget: ResourceBudget, sample: Callable[[], ResourceSample],
        relay_provider: Callable[[HostFitApSshCredential], SiteSshRelayRoute | None] | None = None,
    ) -> None:
        if (session is None) == (credential_provider is None) or (
            credential_provider is not None and not callable(credential_provider)
        ):
            raise ValueError("FIT-AP optical needs exactly one independently authorized Host session or credential provider")
        if type(budget) is not ResourceBudget or not callable(sample):
            raise ValueError("FIT-AP optical requires typed Host resource evidence")
        if relay_provider is not None and (session is not None or not callable(relay_provider)):
            raise ValueError("FIT-AP optical relay requires a Host-owned credential provider")
        with self._hold_grant(selection, receipt, launch_id) as grant:
            self._grant = grant
        self._selection, self._receipt = selection, receipt
        self._collector = None
        if session is not None:
            self._collector = ApprovedH3cFitApOpticalCollector(grant.slot.target, session)
            if session.host != grant.slot.target.approved_address:
                raise PermissionError("FIT-AP optical Host session differs from grant endpoint")
        self._credential_provider = credential_provider
        self._relay_provider = relay_provider
        self._budget, self._sample = budget, sample
        self._stop, self._lock, self._used = Event(), Lock(), False
        self._close_unconfirmed = False
        self._drain_probe = None
        self._drain_stack = None
        self._drain_site = None
        self._drain_admission = None
        self._drain_index_ids = None
        self._drain_expected = None
        self._drain_readback = None
        self._last_task_id: int | None = None
        self._readback: ExactFiniteCollectionReadback | None = None

    @property
    def live_static_enrollment(self) -> TrustedLiveStaticCatalogEnrollment:
        slot = self._grant.slot
        return TrustedLiveStaticCatalogEnrollment(slot.target.reservation.enrollment, slot.static_file_id)

    @property
    def request(self) -> IntegerFitApRequest:
        return self._grant.slot.target.request

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch: str) -> bool:
        return (enrollment, launch) == (self.live_static_enrollment.catalog, self._grant.launch)

    def accepts_pending_credential(self, grant, pending: PendingFitApCredential) -> bool:
        return (
            grant == self._grant and pending is self._credential_provider
            and not self._stop.is_set() and not self._used
        )

    def request_shutdown(self) -> None:
        self._stop.set()
        if type(self._credential_provider) is PendingFitApCredential:
            self._credential_provider.discard()

    @property
    def last_task_id(self) -> int | None:
        return self._last_task_id

    @property
    def unattended_state(self) -> str:
        """Non-mutating owner observation; never claim a successful capture."""
        if not self._lock.acquire(blocking=False):
            return "BUSY"
        try:
            if self._close_unconfirmed:
                return "DRAIN_UNCONFIRMED"
            return "ATTEMPTED" if self._used else "NOT_STARTED"
        finally:
            self._lock.release()

    @property
    def shutdown_drained(self) -> bool:
        """No in-flight native run or live read; the session remains Host-owned."""
        if not self._stop.is_set() or not self._lock.acquire(blocking=False):
            return False
        try:
            return not self._close_unconfirmed
        finally:
            self._lock.release()

    def confirm_drain(self) -> bool:
        """Only original native handles and exact Task/History proof release quarantine."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if not self._close_unconfirmed:
                return self._stop.is_set()
            if (not callable(self._drain_probe) or self._drain_stack is None or self._drain_site is None
                or self._drain_admission is None or self._drain_expected is None or not self._drain_site.active()):
                return False
            if not self._drain_probe():
                return False
            with self._hold_grant(self._selection,self._receipt,self._grant.launch) as grant, ExitStack() as held:
                if grant != self._grant:
                    return False
                site=self._drain_site
                enrollment=grant.slot.target.reservation.enrollment
                root=held.enter_context(pin_persistent_windows_root(enrollment.root))
                if (root.volume_id,root.file_id)!=(enrollment.approved_root_volume_id,enrollment.approved_root_file_id):
                    return False
                pin_collection_indexes(root,site,held,forbidden_ids=grant.data_ids,expected=self._drain_index_ids)
                admission = self._drain_admission
                expected = self._drain_expected
                failed = replace(expected, outcome="FAILED")
                task_scope = (admission.task_id, admission.session_id, admission.operation)
                with site.transaction_guard():
                    history = read_collection_history_task(site, admission.task_id)
                    if history is None:
                        if read_collection_task(site, admission.task_id) != CollectionTaskStatus(
                            *task_scope, "RUNNING", None, None, None,
                        ):
                            return False
                        self._verify_drain_raw(root, site, grant.slot, held)
                        self._write_close_index(site)
                    elif history not in (expected, failed):
                        return False
                    elif self._drain_readback is not None:
                        self._verify_drain_raw(root, site, grant.slot, held)
                    confirm_collection_drain(site, admission, confirmed_at_ns=time_ns())
                    task = read_collection_task(site, admission.task_id)
                    if task != CollectionTaskStatus(
                        *task_scope, "FAILED", "FAILED", None, expected.observed_at_ns, expected.raw_receipt_sha256,
                    ) or read_collection_history_task(site, admission.task_id) != failed:
                        return False
                    if self._drain_readback is not None:
                        verified = read_exact_finite_collection(
                            root, site, held, proof=self._drain_readback, forbidden_ids=grant.data_ids,
                        )
                        if (verified.task, verified.item) != (task, failed):
                            return False
            # Releasing the exact retained native hold itself must succeed.
            self._drain_stack.close()
            self._drain_stack=self._drain_site=self._drain_probe=None
            self._readback=self._drain_readback
            self._close_unconfirmed=False
            self._stop.set()
            return True
        except (OSError,RuntimeError,ValueError,DatabaseError):
            return False
        finally:
            self._lock.release()

    def _write_close_index(self, site):
        expected = self._drain_expected
        finish_collection_task(
            site, self._drain_admission, outcome=expected.outcome, error_code="HOST_CLOSE_UNCONFIRMED",
            observed_at_ns=expected.observed_at_ns, raw_receipt_sha256=expected.raw_receipt_sha256,
            raw_file_id=expected.raw_file_id, receipt_file_id=expected.receipt_file_id,
            raw_locator=expected.raw_locator,
        )

    def _verify_drain_raw(self, root, site, slot, held):
        folder = _pin_fit_ap_optical_folder(root, site, slot, held)
        sequence = slot.capture.sequence
        raw, raw_id = _pin_raw_object(root, folder / f"{sequence}.raw", held)
        receipt, receipt_id = _pin_raw_object(root, folder / f"{sequence}.receipt", held)
        if (raw_id, receipt_id) != (slot.raw_file_id, slot.receipt_file_id):
            raise PermissionError("optical close recovery Raw identities changed")
        proof = self._drain_readback
        if proof is None:
            if root.api.snapshot_length(raw, 0) or root.api.snapshot_length(receipt, 0):
                raise PermissionError("optical close recovery lacks a witness for nonempty Raw")
            return
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, _MAX_OPTICAL_BYTES))
        body = root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, _RECEIPT_LIMIT))
        if not payload or sha256(body).hexdigest() != proof.receipt_sha256:
            raise PermissionError("optical close recovery Raw receipt differs from the original capture")
        stamp = json.loads(body)["observed_at_ns"]
        _verify_fit_ap_optical_receipt(body, slot.capture, slot.target.approved_address, payload, stamp)

    @staticmethod
    def _hold_grant(selection, receipt, launch_id):
        return _hold_native_grant(selection, receipt, launch_id)

    @contextmanager
    def _hold_evidence(self, grant):
        with _protected_profile(grant.location.directory) as evidence:
            if (evidence.volume_id, evidence.file_id) != (grant.location.volume_id, grant.location.file_id):
                raise PermissionError("FIT-AP optical independent evidence changed")
            yield evidence

    _retain_unconfirmed = False

    def _revalidate_analysis(self):
        return None

    def _admit_task(self, site, grant):
        request = grant.slot.capture.target
        return admit_collection_task(
            site, operation="FIT_AP_OPTICAL", session_id=grant.slot.capture.session_id,
            source_id=request.target.source_id, generation_id=request.target.generation_id,
            device_id=request.fit_ap_id, address_id=request.address_id, role=request.role,
        )

    def _claim(self, grant, profile) -> None:
        slot = grant.slot
        name = f"fit-ap-optical-{slot.capture.target.site_id}-{slot.capture.session_id}-{slot.capture.sequence}-consumed.proof"
        body = _canonical({
            "kind": "netconsole-v2-product-fit-ap-optical-consumed-proof", "schema": 1,
            "site_id": str(slot.capture.target.site_id), "launch_id": grant.launch,
            "grant_sha256": grant.digest, "session_id": str(slot.capture.session_id),
            "sequence": str(slot.capture.sequence),
        })
        forbidden = {*grant.data_ids, grant.location.file_id, self._selection.location.file_id}
        path = grant.location.directory / name
        with ExitStack() as writers:
            handle, identity = _create_file(profile, path, writers, forbidden)
            _write_marker_handle(handle, body)
        with ExitStack() as readers:
            handle, reopened = _pin_raw_object(profile, path, readers)
            if reopened != identity or profile.api.read_snapshot(
                handle, profile.api.snapshot_length(handle, len(body)),
            ) != body:
                raise ValueError("FIT-AP optical consumption proof changed after native flush")

    def run(self, *, dispatch_id: str | None = None) -> dict:
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("FIT-AP optical owner already running")
        try:
            if (self._used or self._stop.is_set() or (
                type(self._credential_provider) is PendingFitApCredential and not self._credential_provider.authorized(dispatch_id)
            )):
                raise PermissionError("FIT-AP optical owner already used or stopping")
            with (
                self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
                self._hold_evidence(grant) as evidence,
                ExitStack() as index_hold,
            ):
                if grant != self._grant:
                    raise PermissionError("FIT-AP optical independent approval changed")
                with _reserve_persistent_v2_collector(
                    grant.slot.target.reservation, approved_static_file_id=grant.slot.static_file_id,
                ) as task_site:
                    enrollment = grant.slot.target.reservation.enrollment
                    index_root = index_hold.enter_context(pin_persistent_windows_root(enrollment.root))
                    if (index_root.volume_id, index_root.file_id) != (
                        enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
                    ):
                        raise PermissionError("finite collection index root differs from approval")
                    index_ids = pin_collection_indexes(
                        index_root, task_site, index_hold, forbidden_ids=grant.data_ids,
                    )
                    admission = self._admit_task(task_site, grant)
                    self._last_task_id = admission.task_id
                self._used = True
                drain_witness = None
                ssh_disconnected = False
                try:
                    with _reserve_persistent_v2_collector(
                        grant.slot.target.reservation, approved_static_file_id=grant.slot.static_file_id,
                    ) as task_site:
                        transition_collection_task(task_site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
                        transition_collection_task(task_site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
                    self._claim(grant, evidence)
                    if self._collector is not None:
                        drain_witness = capture_native_fit_ap_optical(
                            grant.slot, collect=self._collector, budget=self._budget, sample=self._sample, stop=self._stop,
                        )
                    else:
                        try:
                            with open_native_fit_ap_ssh_session(
                                grant.slot, credential_provider=self._credential_provider,
                                budget=self._budget, sample=self._sample, stop=self._stop,
                                **({"relay_provider": self._relay_provider} if self._relay_provider is not None else {}),
                            ) as session:
                                drain_witness = capture_native_fit_ap_optical(
                                    grant.slot, collect=ApprovedH3cFitApOpticalCollector(grant.slot.target, session),
                                    budget=self._budget, sample=self._sample, stop=self._stop,
                                )
                                # Read the actual channel before the host closes a healthy session.
                                channel = getattr(session, "remote_conn", None)
                                transport = getattr(channel, "transport", None)
                                ssh_disconnected = getattr(channel, "closed", None) is True or (
                                    transport is not None and transport.is_active() is False
                                )
                        except HostFitApSshCloseUnconfirmed as exc:
                            self._close_unconfirmed = True
                            self._drain_probe=exc.take_exit_probe()
                            self._drain_admission=admission
                            self._drain_index_ids=index_ids
                            raise
                    witness = drain_witness
                    count = analyze_captured_fit_ap_optical(
                        witness, budget=self._budget, sample=self._sample, stop=self._stop,
                        revalidate=self._revalidate_analysis, retain_unconfirmed=self._retain_unconfirmed,
                        admission=admission,
                    )
                except NativeFitApOpticalDeferred as deferred:
                    error_code = None
                    if isinstance(deferred.__cause__, FitApOpticalCommandRejected):
                        error_code = "FIT_AP_OPTICAL_COMMAND_REJECTED"
                    elif ssh_disconnected:
                        error_code = "FIT_AP_OPTICAL_SSH_DISCONNECTED"
                    result = {
                        "status": "raw_only", "task_id": encode_id(admission.task_id),
                        "session_id": encode_id(deferred.projection.capture.session_id),
                        "sequence": encode_id(deferred.projection.capture.sequence), "count": None,
                        "raw_receipt_sha256": deferred.projection.receipt_sha256,
                        "raw_file_id": grant.slot.raw_file_id, "receipt_file_id": grant.slot.receipt_file_id,
                    }
                    with _reserve_persistent_v2_collector(
                        grant.slot.target.reservation, approved_static_file_id=grant.slot.static_file_id,
                    ) as task_site:
                        finish_collection_task(
                            task_site, admission, outcome="RAW_ONLY", raw_receipt_sha256=deferred.projection.receipt_sha256,
                            raw_file_id=grant.slot.raw_file_id, receipt_file_id=grant.slot.receipt_file_id,
                            raw_locator=f"fit_ap_optical/session-{grant.slot.capture.session_id}/{grant.slot.capture.sequence}.raw",
                            error_code=error_code, observed_at_ns=time_ns(),
                        )
                    self._readback = ExactFiniteCollectionReadback(
                        admission, index_ids, "RAW_ONLY", None, deferred.projection.receipt_sha256,
                        grant.slot.raw_directory_id, grant.slot.raw_file_id, grant.slot.receipt_file_id,
                        f"fit_ap_optical/session-{grant.slot.capture.session_id}/{grant.slot.capture.sequence}.raw",
                    )
                    raise
                except HostFitApSshCloseUnconfirmed:
                    # Keep the actual physical native guard alive across the
                    # uncertain resource exit. No new task or transport is
                    # authorized while this exact ownership remains parked.
                    recovery_stack=ExitStack()
                    try:
                        task_site=recovery_stack.enter_context(_reserve_persistent_v2_collector(
                            grant.slot.target.reservation,approved_static_file_id=grant.slot.static_file_id))
                        self._drain_stack=recovery_stack
                        self._drain_site=task_site
                        raw = (None, None, None, None)
                        if drain_witness is not None:
                            slot = grant.slot
                            locator = f"fit_ap_optical/session-{slot.capture.session_id}/{slot.capture.sequence}.raw"
                            raw = drain_witness.receipt_sha256, slot.raw_file_id, slot.receipt_file_id, locator
                            self._drain_readback = ExactFiniteCollectionReadback(
                                admission, index_ids, "FAILED", None, raw[0], slot.raw_directory_id, *raw[1:],
                            )
                        self._drain_expected = CollectionHistoryItem(
                            admission.task_id, admission.session_id, admission.site_id, admission.operation,
                            admission.source_id, admission.generation_id, admission.device_id, admission.address_id,
                            admission.role, time_ns(), "DRAIN_UNCONFIRMED", None, *raw,
                        )
                        self._write_close_index(task_site)
                    except BaseException:
                        if self._drain_stack is None:
                            recovery_stack.close()
                        raise
                    raise
                except BaseException as exc:
                    cancelled = isinstance(exc, InterruptedError) and self._stop.is_set()
                    with _reserve_persistent_v2_collector(
                        grant.slot.target.reservation, approved_static_file_id=grant.slot.static_file_id,
                    ) as task_site:
                        finish_collection_task(
                            task_site, admission, outcome="CANCELLED" if cancelled else "FAILED",
                            error_code=type(exc).__name__,
                            observed_at_ns=time_ns(),
                        )
                    raise
                result = {
                    "status": "observed", "task_id": encode_id(admission.task_id),
                    "session_id": encode_id(witness.capture.session_id),
                    "sequence": encode_id(witness.capture.sequence), "count": count,
                    "raw_receipt_sha256": witness.receipt_sha256,
                    "raw_file_id": grant.slot.raw_file_id, "receipt_file_id": grant.slot.receipt_file_id,
                }
                self._readback = ExactFiniteCollectionReadback(
                    admission, index_ids, "OBSERVED", count, witness.receipt_sha256,
                    grant.slot.raw_directory_id, grant.slot.raw_file_id, grant.slot.receipt_file_id,
                    f"fit_ap_optical/session-{grant.slot.capture.session_id}/{grant.slot.capture.sequence}.raw",
                )
                return result
        finally:
            self._lock.release()



    @contextmanager
    def _hold_readback(self):
        with self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant:
            if grant != self._grant:
                raise PermissionError("finite collection readback grant changed")
            enrollment = grant.slot.target.reservation.enrollment
            with (
                _reserve_persistent_v2_collector(
                    grant.slot.target.reservation, approved_static_file_id=grant.slot.static_file_id,
                ) as site,
                pin_persistent_windows_root(enrollment.root) as root,
                ExitStack() as held,
            ):
                if (root.volume_id, root.file_id) != (
                    enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
                ):
                    raise PermissionError("finite collection readback root differs from approval")
                yield site, root, held

    def read_collection_evidence(self, task_id: int):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("finite collection owner has not drained")
        try:
            proof = self._readback
            if (
                proof is None or proof.admission.task_id != task_id
                or self._close_unconfirmed
                or (self._stop.is_set() and not ((proof.outcome=="FAILED" and proof is self._drain_readback)
                    or self._retain_unconfirmed and proof.outcome in {"RAW_ONLY","OBSERVED"}))
            ):
                raise PermissionError("finite collection readback requires exact current owner result")
            with self._hold_readback() as (site, root, held):
                indexed = read_failed_optical_raw_binding(
                    site, admission=proof.admission, locator=proof.raw_locator,
                    receipt_sha256=proof.receipt_sha256, raw_file_id=proof.raw_file_id,
                    receipt_file_id=proof.receipt_file_id,
                ) if proof.outcome == "FAILED" else None
                verified = read_exact_finite_collection(
                    root, site, held, proof=proof, forbidden_ids=self._grant.data_ids,
                )
                if indexed is not None and verified.item != indexed:
                    raise PermissionError("failed optical Raw index changed during exact replay")
                return verified
        finally:
            self._lock.release()

    def read_current(self, *, fit_ap_id: int, address_id: int, after: str, limit: int):
        """A live Static Catalog must never hold a peer writer's Dynamic handle."""
        if (fit_ap_id, address_id) != (self.request.fit_ap_id, self.request.address_id):
            raise PermissionError("FIT-AP optical live read requires its exact Host scope")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("FIT-AP optical current read waits for its finite run")
        try:
            if self._stop.is_set() or self._close_unconfirmed:
                raise RuntimeError("FIT-AP optical owner is stopping or not drained")
            slot = self._grant.slot
            enrollment = slot.target.reservation.enrollment
            with (
                self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
                _reserve_persistent_v2_collector(
                    slot.target.reservation, approved_static_file_id=slot.static_file_id,
                ) as site,
                pin_persistent_windows_root(enrollment.root) as root,
                ExitStack() as held,
            ):
                if grant != self._grant or (root.volume_id, root.file_id) != (
                    enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
                ):
                    raise PermissionError("FIT-AP optical current read root differs from approval")
                _, dynamic_id = _pin_raw_object(root, site.directory / "dynamic.sqlite3", held)
                if dynamic_id != slot.dynamic_file_id:
                    raise PermissionError("FIT-AP optical current read Dynamic differs from approval")
                return read_fit_ap_optical_current(
                    site, fit_ap_id=fit_ap_id, address_id=address_id, after=after, limit=limit,
                )
        finally:
            self._lock.release()
