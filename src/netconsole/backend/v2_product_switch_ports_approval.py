"""Independent product owner for one switch-port inventory capture."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from threading import Event, Lock
from time import time_ns

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest, _read_current_switch_address
from netconsole.application.rail_transit.v2_persistent_switch_port_capture import (
    ApprovedSwitchPortSlot, capture_approved_switch_ports, publish_approved_switch_ports,
    SwitchPortRawOnly, SwitchPortRawWitness, verify_switch_port_readback,
)
from netconsole.application.rail_transit.v2_persistent_switch_ports import IntegerSwitchPortCapture
from netconsole.application.rail_transit.v2_persistent_switch_lldp import ApprovedSwitchLldpSlot
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.application.rail_transit.v2_switch_host_session import (
    H3cSwitchSession, HostSwitchCredentialProvider, open_native_switch_ssh_session,
)
from netconsole.backend.v2_product_fit_ap_credentials import PendingSwitchPortCredential
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, pin_collection_indexes, read_exact_finite_collection,
)
from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeSwitchTargetChanged
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex, _protected_profile,
)
from netconsole.repositories.v2_persistent_switch_ports import read_switch_port_current
from netconsole.storage.v2_host_operator_approval import _hold_product_grant
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root
from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle

_FILENAME = "product-switch-port-inventory-approval.json"
_KIND = "netconsole-v2-product-switch-port-inventory-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "source_id", "generation_id", "local_device_id",
    "device_id", "address_id", "role", "address", "session_id", "guard_file_id", "static_file_id",
    "dynamic_file_id", "raw_directory_id", "raw_file_id", "receipt_file_id", "evidence_volume_id",
    "evidence_file_id",
}


def _wire(body: dict) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


@dataclass(frozen=True, slots=True)
class _Grant:
    slot: ApprovedSwitchPortSlot
    host_slot: ApprovedSwitchLldpSlot
    location: TrustedCatalogReceiptLocation
    launch: str
    digest: str

    @property
    def data_ids(self):
        return {
            self.slot.reservation.enrollment.approved_root_file_id, self.slot.reservation.guard_file_id,
            self.slot.static_file_id, self.slot.dynamic_file_id, self.slot.raw_directory_id,
            self.slot.raw_file_id, self.slot.receipt_file_id,
        }


@contextmanager
def _hold_native_grant(selection, receipt, launch):
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (record, _):
        if not _hex(launch, 32) or record["launch_id"] != launch or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256:
            raise PermissionError("switch port approval differs from launch or enrolled snapshot")
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        request = IntegerTracksideSwitchRequest(
            receipt.site_id, *(decode_id(record[key]) for key in (
                "source_id", "generation_id", "local_device_id", "device_id", "address_id",
            )), record["role"],
        )
        target = IntegerSwitchPortCapture(
            request.site_id, request.source_id, request.generation_id, request.device_id,
            request.address_id, record["address"],
        )
        reservation = ApprovedV2CollectorReservation(enrollment, record["guard_file_id"])
        slot = ApprovedSwitchPortSlot(
            reservation, target, decode_id(record["session_id"]),
            *(record[key] for key in ("dynamic_file_id", "raw_directory_id", "raw_file_id", "receipt_file_id", "static_file_id")),
        )
        host_slot = ApprovedSwitchLldpSlot(
            reservation, request, record["address"], slot.session_id,
            slot.dynamic_file_id, slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id,
            static_file_id=slot.static_file_id,
        )
        location = TrustedCatalogReceiptLocation(
            selection.location.directory / "switch-port-inventory-evidence",
            record["evidence_volume_id"], record["evidence_file_id"],
        )
        grant = _Grant(slot, host_slot, location, launch, sha256(_wire(record)).hexdigest())
        if (
            len(grant.data_ids) != 7
            or (location.volume_id, location.file_id) in {
                (selection.location.volume_id, selection.location.file_id),
                *((receipt.root_volume_id, identity) for identity in grant.data_ids),
            }
            or receipt.root.is_relative_to(selection.location.directory)
            or location.directory.is_relative_to(receipt.root)
        ):
            raise PermissionError("switch port approval requires independent DATA and evidence identities")
        yield grant


class ProductSwitchPortOwner:
    def __init__(
        self, selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str, *,
        session: H3cSwitchSession | None = None, credential_provider: HostSwitchCredentialProvider | None = None,
        budget: ResourceBudget, sample: Callable[[], ResourceSample],
    ) -> None:
        if (session is None) == (credential_provider is None) or (
            session is not None and not callable(getattr(session, "send_command_timing", None))
        ) or (credential_provider is not None and not callable(credential_provider)):
            raise ValueError("switch port owner requires exactly one Host session source")
        if type(budget) is not ResourceBudget or not callable(sample):
            raise ValueError("switch port owner requires typed Host resource evidence")
        with self._hold_grant(selection, receipt, launch_id) as grant:
            if session is not None and getattr(session, "host", None) != grant.slot.target.approved_address:
                raise PermissionError("switch port Host session differs from approved endpoint")
            self._grant = grant
        self._selection, self._receipt = selection, receipt
        self._session, self._credential_provider = session, credential_provider
        self._budget, self._sample = budget, sample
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
        return self._grant.slot.target

    def matches(self, enrollment, launch):
        return (enrollment, launch) == (self.live_static_enrollment.catalog, self._grant.launch)

    def accepts_pending_credential(self, grant, pending: PendingSwitchPortCredential):
        return grant == self._grant and pending is self._credential_provider and not self._stop.is_set() and not self._used

    def request_shutdown(self):
        self._stop.set()
        if isinstance(self._credential_provider, PendingSwitchPortCredential):
            self._credential_provider.discard()

    @property
    def last_task_id(self):
        return self._last_task_id

    @property
    def unattended_state(self):
        if not self._lock.acquire(blocking=False):
            return "BUSY"
        try:
            if self._close_unconfirmed:
                return "DRAIN_UNCONFIRMED"
            return "ATTEMPTED" if self._used else "NOT_STARTED"
        finally:
            self._lock.release()

    @property
    def shutdown_drained(self):
        if not self._stop.is_set() or not self._lock.acquire(blocking=False):
            return False
        try:
            return not self._close_unconfirmed
        finally:
            self._lock.release()

    def _claim(self, grant, profile):
        path = grant.location.directory / f"switch-port-inventory-{grant.slot.session_id}-consumed.proof"
        body = _wire({"kind": "netconsole-v2-product-switch-port-inventory-consumed-proof", "schema": 1,
                      "site_id": str(grant.slot.target.site_id), "launch_id": grant.launch,
                      "session_id": str(grant.slot.session_id), "grant_sha256": grant.digest})
        with ExitStack() as held:
            handle, identity = _create_file(profile, path, held, grant.data_ids | {grant.location.file_id, self._selection.location.file_id})
            _write_marker_handle(handle, body)
        with ExitStack() as held:
            handle, reopened = _pin_raw_object(profile, path, held)
            if reopened != identity or profile.api.read_snapshot(handle, profile.api.snapshot_length(handle, len(body))) != body:
                raise ValueError("switch port consumption proof unconfirmed")

    def _hold_grant(self, selection, receipt, launch):
        return _hold_native_grant(selection, receipt, launch)

    @contextmanager
    def _hold_evidence(self, grant):
        with _protected_profile(grant.location.directory) as evidence:
            if (evidence.volume_id, evidence.file_id) != (grant.location.volume_id, grant.location.file_id):
                raise PermissionError("switch port independent approval changed")
            yield evidence

    def _expected_index_ids(self):
        return None

    def _admit_task(self, site, grant):
        target = grant.slot.target
        return admit_collection_task(
            site, operation="SWITCH_PORT_INVENTORY", session_id=grant.slot.session_id,
            source_id=target.source_id, generation_id=target.generation_id,
            device_id=target.device_id, address_id=target.address_id, role=grant.host_slot.request.role,
        )

    def _revalidate_analysis(self):
        return None

    def _record_raw(self, grant, admission, index_ids, outcome, witness, *, error_code=None):
        locator = f"switch_port_inventory/session-{grant.slot.session_id}/1.raw"
        with _reserve_persistent_v2_collector(grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id) as site:
            finish_collection_task(
                site, admission, outcome=outcome, error_code=error_code,
                raw_receipt_sha256=witness.receipt_sha256, raw_file_id=grant.slot.raw_file_id,
                receipt_file_id=grant.slot.receipt_file_id, raw_locator=locator,
                observed_at_ns=witness.observed_at_ns,
            )
        return self._collection_result(grant, admission, index_ids, outcome, witness.receipt_sha256, None)

    def _record_close_failure(self, grant, admission, index_ids, witness, *, observed_at_ns):
        if witness is not None:
            self._record_raw(grant, admission, index_ids, "DRAIN_UNCONFIRMED", witness,
                             error_code="HOST_CLOSE_UNCONFIRMED")
            return
        with _reserve_persistent_v2_collector(
            grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
        ) as site:
            finish_collection_task(site, admission, outcome="DRAIN_UNCONFIRMED",
                error_code="HOST_CLOSE_UNCONFIRMED", observed_at_ns=observed_at_ns)

    def _record_closed_no_raw(self, grant, admission, index_ids, outcome, *, error_code, observed_at_ns):
        with _reserve_persistent_v2_collector(
            grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
        ) as site:
            finish_collection_task(site, admission, outcome=outcome, error_code=error_code, observed_at_ns=observed_at_ns)

    def _collection_result(self, grant, admission, index_ids, outcome, receipt_sha256, count):
        self._readback = ExactFiniteCollectionReadback(
            admission, index_ids, "FAILED" if outcome == "DRAIN_UNCONFIRMED" else outcome, count, receipt_sha256,
            grant.slot.raw_directory_id, grant.slot.raw_file_id, grant.slot.receipt_file_id,
            f"switch_port_inventory/session-{grant.slot.session_id}/1.raw",
        )
        return {"status": "observed" if outcome == "OBSERVED" else "raw_only",
                "task_id": encode_id(admission.task_id), "session_id": encode_id(grant.slot.session_id),
                "count": count, "raw_receipt_sha256": receipt_sha256}

    def run(self, *, dispatch_id: str | None = None):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("switch port owner already running")
        try:
            if self._used or self._stop.is_set() or (
                isinstance(self._credential_provider, PendingSwitchPortCredential)
                and not self._credential_provider.authorized(dispatch_id)
            ):
                raise PermissionError("switch port owner already used or stopping")
            with (
                self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
                self._hold_evidence(self._grant) as evidence,
                ExitStack() as index_hold,
            ):
                if grant != self._grant:
                    raise PermissionError("switch port independent approval changed")
                target = grant.slot.target
                with _reserve_persistent_v2_collector(grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id) as task_site:
                    with task_site.transaction_guard(), closing(task_site._open("static")) as static:
                        current = _read_current_switch_address(static, grant.host_slot.request)
                    if current != (target.approved_address,):
                        raise RuntimeSwitchTargetChanged("switch port target role or identity no longer matches Static")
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
                    transition_collection_task(task_site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
                    transition_collection_task(task_site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
                projection = None
                retained = None
                try:
                    self._claim(grant, evidence)
                    if self._session is not None:
                        projection = capture_approved_switch_ports(grant.slot, session=self._session, budget=self._budget, sample=self._sample, stop=self._stop)
                    else:
                        with open_native_switch_ssh_session(
                            grant.host_slot, credential_provider=self._credential_provider, vendor=target.vendor,
                            budget=self._budget, sample=self._sample, stop=self._stop, port_slot=grant.slot,
                        ) as session:
                            try:
                                projection = capture_approved_switch_ports(grant.slot, session=session, budget=self._budget, sample=self._sample, stop=self._stop)
                            except SwitchPortRawOnly as exc:
                                retained = exc.witness
                                raise
                    self._revalidate_analysis()
                    if self._stop.is_set():
                        raise InterruptedError("switch port stopped before projection")
                    count = publish_approved_switch_ports(projection, admission=admission, stop=self._stop)
                except HostFitApSshCloseUnconfirmed as exc:
                    self._exit_probe = exc.take_exit_probe()
                    if projection is not None:
                        retained = SwitchPortRawWitness(projection.observed_at_ns,projection.receipt_sha256)
                    self._record_close_failure(
                        grant, admission, index_ids, retained,
                        observed_at_ns=retained.observed_at_ns if retained is not None else time_ns(),
                    )
                    raise
                except SwitchPortRawOnly as exc:
                    result = self._record_raw(grant,admission,index_ids,"RAW_ONLY",exc.witness,error_code=type(exc).__name__)
                    self._close_unconfirmed = False
                    return result
                except BaseException as exc:
                    if projection is not None:
                        result = self._record_raw(grant,admission,index_ids,"RAW_ONLY",
                                                  SwitchPortRawWitness(projection.observed_at_ns,projection.receipt_sha256),
                                                  error_code=type(exc).__name__)
                        self._close_unconfirmed = False
                        return result
                    cancelled = self._stop.is_set()
                    self._record_closed_no_raw(
                        grant, admission, index_ids, "CANCELLED" if cancelled else "FAILED",
                        error_code="cancelled" if cancelled else type(exc).__name__, observed_at_ns=time_ns(),
                    )
                    self._close_unconfirmed = False
                    raise
                result = self._collection_result(grant, admission, index_ids, "OBSERVED", projection.receipt_sha256, count)
                self._close_unconfirmed = False
                return result
        finally:
            self._lock.release()


    def read_current(self, *, device_id: int, address_id: int) -> dict:
        """Read only the independently approved switch after its writer is idle."""
        if (device_id, address_id) != (self.request.device_id, self.request.address_id):
            raise PermissionError("switch port live read requires the exact Host target")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("switch port owner is running")
        try:
            if self._stop.is_set() or self._close_unconfirmed:
                raise RuntimeError("switch port owner stopping or drain unconfirmed")
            with self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant:
                if grant != self._grant:
                    raise PermissionError("switch port independent approval changed")
                slot = grant.slot
                enrollment = slot.reservation.enrollment
                with (
                    _reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id) as site,
                    pin_persistent_windows_root(enrollment.root) as root, ExitStack() as held,
                ):
                    if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
                        raise PermissionError("switch port Current root differs from approval")
                    _, identity = _pin_raw_object(root, site.directory / "dynamic.sqlite3", held)
                    if identity != slot.dynamic_file_id:
                        raise PermissionError("switch port Current Dynamic differs from approval")
                    current = read_switch_port_current(site, device_id=device_id, address_id=address_id)
                    if current["status"] == "absent":
                        return current
                    with closing(site._open("dynamic")) as db:
                        provenance = db.execute(
                            "SELECT source_id,generation_id,observed_at_ns,evidence FROM switch_port_current "
                            "WHERE device_id=? AND address_id=?",
                            (device_id, address_id),
                        ).fetchone()
                    if provenance is None or (str(provenance[2]), provenance[3]) != (
                        current["observed_at_ns"], current["evidence"],
                    ):
                        raise ValueError("switch port Current changed during verification")
                    # A fixed native grant is an independent source authority.
                    # Its exact source requires terminal proof even if runtime
                    # profile state is unavailable. Preserve the verifier's
                    # bounded legacy peer path for other source identities.
                    if provenance[0] == slot.target.source_id and provenance[1] != slot.target.generation_id:
                        raise ValueError("switch port Current generation differs from approval")
                    from netconsole.backend.v2_product_runtime_switch_ports import _verified_native_port_current
                    _verified_native_port_current(
                        site, root, current, device_id=device_id, address_id=address_id,
                        role=grant.host_slot.request.role, address=grant.host_slot.approved_address,
                        source=provenance[0], generation=provenance[1],
                        native_required=provenance[0] == slot.target.source_id,
                    )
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
                # Stopping forbids new execution and OBSERVED publication,
                # not exact readback of the already sealed RAW_ONLY result.
                or (self._stop.is_set() and proof.outcome != "RAW_ONLY") or self._close_unconfirmed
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
                    evidence = read_exact_finite_collection(
                        root, site, held, proof=proof, forbidden_ids=grant.data_ids,
                    )
                    if proof.outcome == "OBSERVED":
                        verify_switch_port_readback(site, grant.slot.target, proof.admission.task_id, grant.slot.session_id,
                                                    evidence.item.observed_at_ns, evidence.payload, proof.count)
                    return evidence
        finally:
            self._lock.release()


__all__ = ["ProductSwitchPortOwner", "_hold_native_grant"]
