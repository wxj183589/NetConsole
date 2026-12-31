"""Independent product owner for one AC FIT-AP resource snapshot."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from threading import Event, Lock
from time import time_ns

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.application.rail_transit.v2_ac_resource_host_session import (
    HostAcResourceCredentialProvider, open_native_ac_resource_ssh_session,
)
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_ac_resources import (
    AcResourceRawOnly, AcResourceRawWitness, ApprovedAcResourceSlot, H3cAcResourceSession, capture_approved_ac_resources,
    publish_approved_ac_resources, verify_ac_resource_readback, verify_native_ac_current,
)
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import (
    IntegerAcResourceCapture, read_capture_fit_ap_identity_periods,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, pin_collection_indexes, read_exact_finite_collection,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex, _protected_profile,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current
from netconsole.storage.v2_host_operator_approval import _hold_product_grant
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root
from netconsole.backend.v2_product_fit_ap_credentials import PendingAcResourceCredential

_FILENAME = "product-ac-fit-ap-resources-approval.json"
_KIND = "netconsole-v2-product-ac-fit-ap-resources-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "source_id", "generation_id", "ac_id", "address_id",
    "role", "address", "session_id", "guard_file_id", "static_file_id", "dynamic_file_id",
    "raw_directory_id", "raw_file_id", "receipt_file_id", "evidence_volume_id", "evidence_file_id",
}


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True, slots=True)
class _Grant:
    slot: ApprovedAcResourceSlot
    location: TrustedCatalogReceiptLocation
    launch: str
    digest: str

    @property
    def data_ids(self) -> tuple[str, ...]:
        return (
            self.slot.reservation.enrollment.approved_root_file_id, self.slot.reservation.guard_file_id,
            self.slot.static_file_id, self.slot.dynamic_file_id, self.slot.raw_directory_id,
            self.slot.raw_file_id, self.slot.receipt_file_id,
        )


@contextmanager
def _hold_native_grant(selection, receipt, launch):
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (record, _):
        if not _hex(launch, 32) or record["launch_id"] != launch or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256:
            raise PermissionError("AC resource approval differs from launch or enrolled snapshot")
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        capture = IntegerAcResourceCapture(
            receipt.site_id, decode_id(record["source_id"]), decode_id(record["generation_id"]),
            decode_id(record["ac_id"]), decode_id(record["address_id"]), record["role"], record["address"],
        )
        slot = ApprovedAcResourceSlot(
            ApprovedV2CollectorReservation(enrollment, record["guard_file_id"]), capture,
            decode_id(record["session_id"]),
            *(record[key] for key in ("dynamic_file_id", "raw_directory_id", "raw_file_id", "receipt_file_id", "static_file_id")),
        )
        location = TrustedCatalogReceiptLocation(
            selection.location.directory / "ac-fit-ap-resources-evidence",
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
            raise PermissionError("AC resource approval requires independent DATA and evidence identities")
        yield grant


class ProductAcResourceOwner:
    """One fixed AC endpoint; renderer input can never widen this scope."""

    def __init__(
        self, selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str, *,
        session: H3cAcResourceSession | None = None,
        credential_provider: HostAcResourceCredentialProvider | None = None,
        budget: ResourceBudget, sample: Callable[[], ResourceSample],
        allow_stopped_failed_raw: bool = False,
    ) -> None:
        if (session is None) == (credential_provider is None) or (
            session is not None and (
                not callable(getattr(session, "send_command_timing", None))
                or not isinstance(getattr(session, "host", None), str)
            )
        ) or (credential_provider is not None and not callable(credential_provider)):
            raise ValueError("AC resource owner requires exactly one Host session source")
        if type(budget) is not ResourceBudget or not callable(sample):
            raise ValueError("AC resource owner requires typed Host resource evidence")
        with self._hold_grant(selection, receipt, launch_id) as grant:
            if session is not None and session.host != grant.slot.capture.approved_address:
                raise PermissionError("AC resource Host session differs from approved endpoint")
            self._grant = grant
        self._selection, self._receipt = selection, receipt
        self._session, self._credential_provider = session, credential_provider
        self._budget, self._sample = budget, sample
        self._stopped_raw_outcomes = {"RAW_ONLY", "FAILED"} if allow_stopped_failed_raw else {"RAW_ONLY"}
        self._stop, self._lock, self._used = Event(), Lock(), False
        self._close_unconfirmed = False
        self._exit_probe = None
        self._last_task_id: int | None = None
        self._readback: ExactFiniteCollectionReadback | None = None

    @property
    def live_static_enrollment(self):
        return TrustedLiveStaticCatalogEnrollment(self._grant.slot.reservation.enrollment, self._grant.slot.static_file_id)

    @property
    def request(self):
        return self._grant.slot.capture

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch: str) -> bool:
        return (enrollment, launch) == (self.live_static_enrollment.catalog, self._grant.launch)

    def request_shutdown(self) -> None:
        self._stop.set()
        if type(self._credential_provider) is PendingAcResourceCredential:
            self._credential_provider.discard()

    def accepts_pending_credential(self, grant, pending: PendingAcResourceCredential) -> bool:
        return (
            grant == self._grant and pending is self._credential_provider
            and not self._stop.is_set() and not self._used
        )

    @property
    def last_task_id(self) -> int | None:
        return self._last_task_id

    @property
    def unattended_state(self) -> str:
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
        if not self._stop.is_set() or not self._lock.acquire(blocking=False):
            return False
        try:
            return not self._close_unconfirmed
        finally:
            self._lock.release()

    def _claim(self, grant, profile) -> None:
        path = grant.location.directory / f"ac-fit-ap-resources-{grant.slot.session_id}-consumed.proof"
        body = _canonical({
            "kind": "netconsole-v2-product-ac-fit-ap-resources-consumed-proof", "schema": 1,
            "site_id": str(grant.slot.capture.site_id), "launch_id": grant.launch,
            "session_id": str(grant.slot.session_id), "grant_sha256": grant.digest,
        })
        with ExitStack() as held:
            handle, identity = _create_file(profile, path, held, set(grant.data_ids) | {
                grant.location.file_id, self._selection.location.file_id,
            })
            _write_marker_handle(handle, body)
        with ExitStack() as held:
            handle, reopened = _pin_raw_object(profile, path, held)
            if reopened != identity or profile.api.read_snapshot(handle, profile.api.snapshot_length(handle, len(body))) != body:
                raise ValueError("AC resource consumption proof unconfirmed")

    @staticmethod
    def _hold_grant(selection, receipt, launch_id):
        return _hold_native_grant(selection, receipt, launch_id)

    @contextmanager
    def _hold_evidence(self, grant):
        with _protected_profile(grant.location.directory) as evidence:
            if (evidence.volume_id,evidence.file_id) != (grant.location.volume_id,grant.location.file_id):
                raise PermissionError("AC resource evidence differs from approval")
            yield evidence

    def _admit_task(self, site, grant):
        capture = grant.slot.capture
        return admit_collection_task(
            site, operation="AC_FIT_AP_RESOURCES", session_id=grant.slot.session_id,
            source_id=capture.source_id, generation_id=capture.generation_id,
            device_id=capture.ac_id, address_id=capture.address_id, role=capture.role,
        )

    def _revalidate_analysis(self):
        return None

    def _expected_index_ids(self):
        return None

    def _record_raw(self, grant, admission, index_ids, outcome, witness, error_code=None):
        locator = f"ac_fit_ap_resources/session-{grant.slot.session_id}/1.raw"
        with _reserve_persistent_v2_collector(grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id) as site:
            finish_collection_task(
                site, admission, outcome=outcome,
                raw_receipt_sha256=witness.receipt_sha256, raw_file_id=grant.slot.raw_file_id,
                receipt_file_id=grant.slot.receipt_file_id, raw_locator=locator,
                observed_at_ns=witness.observed_at_ns, error_code=error_code,
            )
        return self._collection_result(grant, admission, index_ids, outcome, witness.receipt_sha256, None)

    def _record_close_failure(self, grant, admission, index_ids, witness, *, observed_at_ns):
        if witness is not None:
            self._record_raw(
                grant, admission, index_ids, "DRAIN_UNCONFIRMED", witness, error_code="HOST_CLOSE_UNCONFIRMED",
            )
        else:
            with _reserve_persistent_v2_collector(
                grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
            ) as site:
                finish_collection_task(site, admission, outcome="DRAIN_UNCONFIRMED",
                    error_code="HOST_CLOSE_UNCONFIRMED", observed_at_ns=observed_at_ns)

    def _collection_result(self, grant, admission, index_ids, outcome, receipt_sha256, count):
        self._readback = ExactFiniteCollectionReadback(
            admission, index_ids, "FAILED" if outcome == "DRAIN_UNCONFIRMED" else outcome, count, receipt_sha256,
            grant.slot.raw_directory_id, grant.slot.raw_file_id, grant.slot.receipt_file_id,
            f"ac_fit_ap_resources/session-{grant.slot.session_id}/1.raw",
        )
        return {
            "status": "observed" if outcome == "OBSERVED" else "raw_only",
            "task_id": encode_id(admission.task_id), "session_id": encode_id(grant.slot.session_id),
            "count": count, "raw_receipt_sha256": receipt_sha256,
        }

    def run(self, *, dispatch_id: str | None = None) -> dict:
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("AC resource owner already running")
        try:
            if self._used or self._stop.is_set() or (
                type(self._credential_provider) is PendingAcResourceCredential
                and not self._credential_provider.authorized(dispatch_id)
            ):
                raise PermissionError("AC resource owner already used, stopping, or dispatch unavailable")
            with (
                self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
                self._hold_evidence(grant) as evidence,
                ExitStack() as index_hold,
            ):
                if grant != self._grant:
                    raise PermissionError("AC resource independent approval changed")
                with _reserve_persistent_v2_collector(
                    grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
                ) as task_site:
                    enrollment = grant.slot.reservation.enrollment
                    index_root = index_hold.enter_context(pin_persistent_windows_root(enrollment.root))
                    if (index_root.volume_id, index_root.file_id) != (
                        enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
                    ):
                        raise PermissionError("finite collection index root differs from approval")
                    index_ids = pin_collection_indexes(
                        index_root, task_site, index_hold, forbidden_ids=grant.data_ids, expected=self._expected_index_ids(),
                    )
                    admission = self._admit_task(task_site, grant)
                    self._last_task_id = admission.task_id
                    self._used = True
                    self._close_unconfirmed = True
                projection = None
                retained = None
                try:
                    with _reserve_persistent_v2_collector(
                        grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
                    ) as task_site:
                        transition_collection_task(task_site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
                        transition_collection_task(task_site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
                    self._claim(grant, evidence)
                    if self._session is not None:
                        projection = capture_approved_ac_resources(
                            grant.slot, session=self._session, budget=self._budget, sample=self._sample, stop=self._stop,
                            admission=admission,
                        )
                    else:
                        with open_native_ac_resource_ssh_session(
                            grant.slot, credential_provider=self._credential_provider,
                            budget=self._budget, sample=self._sample, stop=self._stop,
                        ) as session:
                            try:
                                projection = capture_approved_ac_resources(
                                    grant.slot, session=session, budget=self._budget, sample=self._sample, stop=self._stop,
                                    admission=admission,
                                )
                            except AcResourceRawOnly as exc:
                                retained = exc.witness
                                raise
                    self._revalidate_analysis()
                    if self._stop.is_set():
                        raise InterruptedError("AC resource stopped before analysis publication")
                    count = publish_approved_ac_resources(projection, admission=admission, stop=self._stop)
                except HostFitApSshCloseUnconfirmed as exc:
                    self._exit_probe = exc.take_exit_probe()
                    self._close_unconfirmed = True
                    if projection is not None:
                        retained = AcResourceRawWitness(projection.observed_at_ns,projection.receipt_sha256)
                    observed_at_ns = retained.observed_at_ns if retained is not None else time_ns()
                    self._record_close_failure(grant, admission, index_ids, retained, observed_at_ns=observed_at_ns)
                    raise
                except AcResourceRawOnly as exc:
                    result = self._record_raw(grant,admission,index_ids,"RAW_ONLY",exc.witness,error_code=type(exc).__name__)
                    self._close_unconfirmed = False
                    return result
                except BaseException as exc:
                    if projection is not None:
                        witness = AcResourceRawWitness(projection.observed_at_ns,projection.receipt_sha256)
                        result = self._record_raw(grant,admission,index_ids,"RAW_ONLY",witness,error_code=type(exc).__name__)
                        self._close_unconfirmed = False
                        return result
                    with _reserve_persistent_v2_collector(
                        grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
                    ) as task_site:
                        finish_collection_task(
                            task_site, admission, outcome="CANCELLED" if self._stop.is_set() else "FAILED",
                            error_code="cancelled" if self._stop.is_set() else type(exc).__name__, observed_at_ns=time_ns(),
                        )
                    self._close_unconfirmed = False
                    raise
                result = self._collection_result(grant, admission, index_ids, "OBSERVED", projection.receipt_sha256, count)
                self._close_unconfirmed = False
                return result

        finally:
            self._lock.release()


    def read_current(self, *, ac_id: int, address_id: int, include_assignment_periods: bool = False) -> dict:
        """Read only the independently approved AC after its finite writer is idle."""
        if (ac_id, address_id) != (self.request.ac_id, self.request.address_id):
            raise PermissionError("AC resource live read requires the exact Host target")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("AC resource owner is running")
        try:
            if self._stop.is_set() or self._close_unconfirmed:
                raise RuntimeError("AC resource owner stopping or drain unconfirmed")
            with self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant:
                if grant != self._grant:
                    raise PermissionError("AC resource independent approval changed")
                slot = grant.slot
                enrollment = slot.reservation.enrollment
                with (
                    _reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id) as site,
                    pin_persistent_windows_root(enrollment.root) as root, ExitStack() as held,
                ):
                    if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
                        raise PermissionError("AC resource Current root differs from approval")
                    _, identity = _pin_raw_object(root, site.directory / "dynamic.sqlite3", held)
                    if identity != slot.dynamic_file_id:
                        raise PermissionError("AC resource Current Dynamic differs from approval")
                    current = read_fit_ap_resource_current(site, ac_id=ac_id, address_id=address_id)
                    if include_assignment_periods and current["status"] == "observed":
                        payload = verify_native_ac_current(
                            site, root, held, current, role=self.request.role, address=self.request.approved_address,
                        )
                        current["assignment_periods"] = read_capture_fit_ap_identity_periods(json.loads(payload))
                    return current
        finally:
            self._lock.release()

    def read_collection_evidence(self, task_id: int):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("finite collection owner has not drained")
        try:
            proof = self._readback
            if (
                proof is None or proof.admission.task_id != task_id
                # A stopped batch can read its immutable failed Raw after
                # exact terminal Tasks/History and native close are confirmed.
                or (self._stop.is_set() and proof.outcome not in self._stopped_raw_outcomes) or self._close_unconfirmed
            ):
                raise PermissionError("finite collection readback requires exact current owner result")
            with self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant:
                if grant != self._grant:
                    raise PermissionError("finite collection readback grant changed")
                enrollment = grant.slot.reservation.enrollment
                with (
                    _reserve_persistent_v2_collector(
                        grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
                    ) as site,
                    pin_persistent_windows_root(enrollment.root) as root,
                    ExitStack() as held,
                ):
                    if (root.volume_id, root.file_id) != (
                        enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
                    ):
                        raise PermissionError("finite collection readback root differs from approval")
                    verified = read_exact_finite_collection(
                        root, site, held, proof=proof, forbidden_ids=grant.data_ids,
                    )
                    if proof.outcome == "OBSERVED":
                        verify_ac_resource_readback(site, verified.item,verified.payload)
                    return verified
        finally:
            self._lock.release()
