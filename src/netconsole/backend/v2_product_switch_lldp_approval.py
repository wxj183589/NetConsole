"""Fixed independently approved product Host Switch LLDP operation and live current reader."""

from collections.abc import Callable
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from sqlite3 import DatabaseError
from threading import Event, Lock
from time import time_ns
from typing import Literal
from types import SimpleNamespace

from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_switch_lldp import (
    ApprovedSwitchLldpProjection, ApprovedSwitchLldpSlot, IntegerTracksideSwitchRequest, NativeSwitchLldpParseFailure,
    capture_native_switch_lldp, publish_native_switch_lldp,
)
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.application.rail_transit.v2_switch_host_session import HostSwitchCredentialProvider, open_native_switch_ssh_session
from netconsole.backend.v2_product_fit_ap_credentials import PendingSwitchLldpCredential
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, pin_collection_indexes, read_exact_finite_collection,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _read_completed_raw_binding, admit_collection_task, finish_collection_task, read_collection_history_task,
    transition_collection_task,
)
from netconsole.repositories.v2_persistent_switch_lldp import read_switch_lldp_current
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex, _protected_profile,
)
from netconsole.storage.v2_host_operator_approval import _hold_product_grant
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_FILENAME = "product-switch-lldp-approval.json"
_KIND = "netconsole-v2-product-switch-lldp-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "source_id", "generation_id", "local_device_id",
    "device_id", "address_id", "role", "address", "session_id",
    "guard_file_id", "static_file_id", "dynamic_file_id", "raw_directory_id", "raw_file_id", "receipt_file_id",
    "evidence_volume_id", "evidence_file_id",
}


def _wire(body):
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


@dataclass(frozen=True, slots=True)
class _Grant:
    slot: ApprovedSwitchLldpSlot
    location: TrustedCatalogReceiptLocation
    launch: str
    digest: str

    @property
    def data_ids(self):
        slot = self.slot
        return {
            slot.reservation.enrollment.approved_root_file_id, slot.reservation.guard_file_id, slot.static_file_id,
            slot.dynamic_file_id, slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id,
        }


@dataclass(frozen=True, slots=True)
class _PendingLldpIndex:
    """One original admission and its sealed witness after confirmed native SSH exit."""

    admission: CollectionAdmission
    index_ids: tuple[str, str]
    witness: ApprovedSwitchLldpProjection
    outcome: Literal["RAW_ONLY", "CANCELLED"]
    reason: Literal["parse_failed", "not_published", "cancelled"]


@contextmanager
def _hold_native_grant(selection, receipt, launch):
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (record, _):
        if not _hex(launch, 32) or record["launch_id"] != launch or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256:
            raise PermissionError("switch LLDP approval differs from launch or enrolled snapshot")
        enrolled = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
            receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        request = IntegerTracksideSwitchRequest(
            receipt.site_id, *(decode_id(record[key]) for key in (
                "source_id", "generation_id", "local_device_id", "device_id", "address_id",
            )), record["role"],
        )
        slot = ApprovedSwitchLldpSlot(
            ApprovedV2CollectorReservation(enrolled, record["guard_file_id"]), request,
            record["address"], decode_id(record["session_id"]),
            *(record[key] for key in ("dynamic_file_id", "raw_directory_id", "raw_file_id", "receipt_file_id")),
            static_file_id=record["static_file_id"],
        )
        location = TrustedCatalogReceiptLocation(
            selection.location.directory / "switch-lldp-evidence", record["evidence_volume_id"], record["evidence_file_id"],
        )
        grant = _Grant(slot, location, launch, sha256(_wire(record)).hexdigest())
        if (
            not _hex(slot.static_file_id, 32) or len(grant.data_ids) != 7
            or (location.volume_id, location.file_id) in {
                (selection.location.volume_id, selection.location.file_id),
                *((receipt.root_volume_id, identity) for identity in grant.data_ids),
            }
            or receipt.root.is_relative_to(selection.location.directory)
            or selection.location.directory.is_relative_to(receipt.root)
        ):
            raise PermissionError("switch LLDP approval requires independent DATA and evidence identities")
        yield grant


class ProductSwitchLldpOwner:
    """One explicit protected switch scope; no automatic grant or collection."""

    def __init__(
        self, selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str, *,
        session=None, credential_provider: HostSwitchCredentialProvider | None = None,
        budget: ResourceBudget, sample: Callable[[], ResourceSample],
    ):
        if (session is None) == (credential_provider is None) or (
            credential_provider is not None and not callable(credential_provider)
        ) or type(budget) is not ResourceBudget or not callable(sample):
            raise ValueError("switch LLDP requires one independently authorized Host session and budget")
        with self._hold_grant(selection, receipt, launch_id) as grant:
            self._grant = grant
        if session is not None and (
            getattr(session, "host", None) != grant.slot.approved_address or not callable(getattr(session, "send_command_timing", None))
        ):
            raise PermissionError("switch LLDP Host session differs from approved endpoint")
        self._selection, self._receipt = selection, receipt
        self._session, self._credential_provider = session, credential_provider
        self._budget, self._sample = budget, sample
        self._stop, self._lock, self._used = Event(), Lock(), False
        self._close_unconfirmed = False
        self._exit_probe = None
        self._last_task_id: int | None = None
        self._readback: ExactFiniteCollectionReadback | None = None
        self._pending_index: _PendingLldpIndex | None = None

    @property
    def live_static_enrollment(self):
        return TrustedLiveStaticCatalogEnrollment(self._grant.slot.reservation.enrollment, self._grant.slot.static_file_id)

    @property
    def request(self):
        return self._grant.slot.request

    def matches(self, enrollment, launch):
        return (enrollment, launch) == (self.live_static_enrollment.catalog, self._grant.launch)

    def accepts_pending_credential(self, grant, pending: PendingSwitchLldpCredential):
        return (
            grant == self._grant and pending is self._credential_provider
            and not self._stop.is_set() and not self._used
        )

    def request_shutdown(self):
        self._stop.set()
        if type(self._credential_provider) is PendingSwitchLldpCredential:
            self._credential_provider.discard()

    @property
    def last_task_id(self):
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
    def shutdown_drained(self):
        if not self._stop.is_set() or not self._lock.acquire(blocking=False):
            return False
        try:
            return not self._close_unconfirmed
        finally:
            self._lock.release()

    @staticmethod
    def _proof_name(grant):
        return f"switch-lldp-{grant.slot.request.site_id}-{grant.slot.session_id}-consumed.proof"

    def collection_available(self) -> bool:
        """Read-only hint for the already bound owner, never an authorization."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._used or self._stop.is_set() or type(self._credential_provider) is PendingSwitchLldpCredential:
                return False
            with (
                self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
                self._hold_evidence(self._grant) as evidence,
                ExitStack() as held,
            ):
                if grant != self._grant or (evidence.volume_id, evidence.file_id) != (
                    grant.location.volume_id, grant.location.file_id,
                ):
                    return False
                try:
                    _pin_raw_object(evidence, grant.location.directory / self._proof_name(grant), held)
                except FileNotFoundError:
                    return not self._stop.is_set()
                return False
        except (OSError, ValueError, RuntimeError, TypeError):
            return False
        finally:
            self._lock.release()

    def _claim(self, grant, profile):
        name = self._proof_name(grant)
        body = _wire({
            "kind": "netconsole-v2-product-switch-lldp-consumed-proof", "schema": 1,
            "site_id": str(grant.slot.request.site_id), "launch_id": grant.launch,
            "session_id": str(grant.slot.session_id), "grant_sha256": grant.digest,
        })
        path = grant.location.directory / name
        with ExitStack() as held:
            handle, identity = _create_file(profile, path, held, {*grant.data_ids, grant.location.file_id, self._selection.location.file_id})
            _write_marker_handle(handle, body)
        with ExitStack() as held:
            handle, reopened = _pin_raw_object(profile, path, held)
            if identity != reopened or profile.api.read_snapshot(handle, profile.api.snapshot_length(handle, len(body))) != body:
                raise ValueError("switch LLDP consumption proof unconfirmed")

    def _hold_grant(self, selection, receipt, launch):
        return _hold_native_grant(selection, receipt, launch)

    @contextmanager
    def _hold_evidence(self, grant):
        with _protected_profile(grant.location.directory) as evidence:
            if (evidence.volume_id, evidence.file_id) != (grant.location.volume_id, grant.location.file_id):
                raise PermissionError("switch LLDP independent approval changed")
            yield evidence

    def _admit_task(self, site, grant):
        request = grant.slot.request
        return admit_collection_task(
            site, operation="SWITCH_LLDP", session_id=grant.slot.session_id,
            source_id=request.source_id, generation_id=request.generation_id,
            device_id=request.device_id, address_id=request.address_id, role=request.role,
        )

    def _expected_index_ids(self):
        return None

    def _capture(self, session):
        return capture_native_switch_lldp(
            self._grant.slot, session=session, budget=self._budget, sample=self._sample, stop=self._stop,
        )

    def _record_close_failure(self, grant, admission, witness, proof, *, observed_at_ns):
        raw_evidence = {} if proof is None else {
            "raw_receipt_sha256": proof.receipt_sha256,
            "raw_file_id": proof.raw_file_id,
            "receipt_file_id": proof.receipt_file_id,
            "raw_locator": proof.raw_locator,
        }
        with _reserve_persistent_v2_collector(
            grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
        ) as task_site:
            finish_collection_task(
                task_site, admission, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED",
                observed_at_ns=observed_at_ns,
                **raw_evidence,
            )

    def _record_closed_no_raw(self, grant, admission, index_ids, outcome, *, error_code, observed_at_ns):
        with _reserve_persistent_v2_collector(
            grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
        ) as task_site:
            finish_collection_task(
                task_site, admission, outcome=outcome, error_code=error_code, observed_at_ns=observed_at_ns,
            )

    def _confirm_committed_projection(self, grant, admission, index_ids, witness):
        # Pin owners still hold Tasks/History. A post-commit cleanup error
        # must not reclassify a durably OBSERVED capture as RAW_ONLY.
        locator = f"switch_lldp/session-{admission.session_id}/1.raw"
        with _reserve_persistent_v2_collector(
            grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
        ) as site:
            item = read_collection_history_task(site, admission.task_id)
            if item is None:
                return
            if (item.outcome, item.observed_at_ns, item.raw_file_id, item.receipt_file_id) != (
                "OBSERVED", witness.observed_at_ns, witness.raw_file_id, witness.receipt_file_id,
            ) or item.fact_count is None:
                raise ValueError("switch LLDP publication outcome could not be confirmed")
            exact = _read_completed_raw_binding(
                site, operation=admission.operation, locator=locator, source_id=admission.source_id,
                generation_id=admission.generation_id, device_id=admission.device_id, address_id=admission.address_id,
                role=admission.role, fact_count=item.fact_count, receipt_sha256=witness.receipt_sha256,
            )
            if exact != item:
                raise ValueError("switch LLDP committed publication scope differs")
        self._readback = ExactFiniteCollectionReadback(
            admission, index_ids, "OBSERVED", item.fact_count, witness.receipt_sha256,
            witness.raw_directory_id, witness.raw_file_id, witness.receipt_file_id, locator,
        )

    def run(self, *, dispatch_id: str | None = None):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("switch LLDP owner already active")
        try:
            if (self._used or self._stop.is_set() or (
                type(self._credential_provider) is PendingSwitchLldpCredential and not self._credential_provider.authorized(dispatch_id)
            )):
                raise PermissionError("switch LLDP owner already used or stopping")
            with (
                self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
                self._hold_evidence(self._grant) as evidence,
                ExitStack() as index_hold,
            ):
                if grant != self._grant:
                    raise PermissionError("switch LLDP independent approval changed")
                request = grant.slot.request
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
                        index_root, task_site, index_hold, forbidden_ids=grant.data_ids,
                    )
                    expected = self._expected_index_ids()
                    if expected is not None and index_ids != expected:
                        raise PermissionError("switch LLDP Tasks/History differ from runtime scope")
                    admission = self._admit_task(task_site, grant)
                    self._last_task_id = admission.task_id
                    self._used = True
                    self._close_unconfirmed = True
                    transition_collection_task(task_site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
                    transition_collection_task(task_site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
                witness = None
                native_closed = False
                try:
                    self._claim(grant, evidence)
                    if self._session is not None:
                        witness = self._capture(self._session)
                    else:
                        try:
                            with open_native_switch_ssh_session(
                                grant.slot, credential_provider=self._credential_provider, vendor=grant.slot.vendor,
                                budget=self._budget, sample=self._sample, stop=self._stop,
                            ) as session:
                                witness = self._capture(session)
                            native_closed = True
                        except HostFitApSshCloseUnconfirmed:
                            self._close_unconfirmed = True
                            raise
                    # A cancelled or invalid response can have durable Raw, but
                    # never masquerades as the legitimate zero-neighbor result.
                    result = {
                        "task_id": encode_id(admission.task_id), "session_id": encode_id(witness.session_id),
                        "status": "raw_only", "count": None,
                        "raw_receipt_sha256": witness.receipt_sha256,
                        "raw_file_id": grant.slot.raw_file_id, "receipt_file_id": grant.slot.receipt_file_id,
                    }
                    outcome = "RAW_ONLY"
                    reason = None
                    if self._stop.is_set():
                        outcome, reason = "CANCELLED", "cancelled"
                    else:
                        try:
                            count = publish_native_switch_lldp(witness, admission=admission)
                        except NativeSwitchLldpParseFailure:
                            reason = "parse_failed"
                        except (OSError, ValueError, RuntimeError, DatabaseError) as publish_error:
                            try:
                                self._confirm_committed_projection(grant, admission, index_ids, witness)
                            except (OSError, ValueError, RuntimeError, DatabaseError) as verification_error:
                                raise publish_error from verification_error
                            if self._readback is not None:
                                raise
                            reason = "not_published"
                        else:
                            result = {**result, "status": "observed", "count": count}
                            outcome = "OBSERVED"
                    if outcome != "OBSERVED":
                        try:
                            with _reserve_persistent_v2_collector(
                                grant.slot.reservation, approved_static_file_id=grant.slot.static_file_id,
                            ) as task_site:
                                finish_collection_task(
                                    task_site, admission, outcome=outcome, error_code=reason,
                                    raw_receipt_sha256=witness.receipt_sha256, raw_file_id=grant.slot.raw_file_id,
                                    receipt_file_id=grant.slot.receipt_file_id,
                                    raw_locator=f"switch_lldp/session-{grant.slot.session_id}/1.raw",
                                    observed_at_ns=witness.observed_at_ns,
                                )
                        except (OSError, ValueError, RuntimeError, DatabaseError):
                            if (native_closed and isinstance(self._credential_provider, PendingSwitchLldpCredential)
                                    and type(witness) is ApprovedSwitchLldpProjection and witness.observed_at_ns is not None):
                                self._pending_index = _PendingLldpIndex(admission, index_ids, witness, outcome, reason)
                            raise
                    self._readback = ExactFiniteCollectionReadback(
                        admission, index_ids, outcome, result["count"], witness.receipt_sha256,
                        grant.slot.raw_directory_id, grant.slot.raw_file_id, grant.slot.receipt_file_id,
                        f"switch_lldp/session-{grant.slot.session_id}/1.raw",
                    )
                    self._close_unconfirmed = False
                    return {**result, **({"reason": reason} if reason else {})}
                except HostFitApSshCloseUnconfirmed as close_failure:
                    self._exit_probe = close_failure.take_exit_probe()
                    # Keep the original Raw proof if the terminal journal write fails.
                    # It remains unreadable until the native drain is confirmed.
                    self._readback = None if witness is None else ExactFiniteCollectionReadback(
                        admission, index_ids, "FAILED", None, witness.receipt_sha256,
                        grant.slot.raw_directory_id, grant.slot.raw_file_id, grant.slot.receipt_file_id,
                        f"switch_lldp/session-{admission.session_id}/1.raw",
                    )
                    self._record_close_failure(
                        grant, admission, witness, self._readback,
                        observed_at_ns=witness.observed_at_ns if witness is not None else time_ns(),
                    )
                    raise
                except BaseException as exc:
                    # If the Raw-only terminal write itself failed, do not
                    # overwrite its pending exact admission with FAILED and
                    # no receipt. Surface the real failure without recapture.
                    if witness is not None:
                        self._close_unconfirmed = False
                        raise
                    cancelled = isinstance(exc, InterruptedError) and self._stop.is_set()
                    self._record_closed_no_raw(
                        grant, admission, index_ids, "CANCELLED" if cancelled else "FAILED",
                        error_code="cancelled" if cancelled else type(exc).__name__, observed_at_ns=time_ns(),
                    )
                    self._close_unconfirmed = False
                    raise
        finally:
            self._lock.release()


    def read_collection_evidence(self, task_id: int):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("finite collection owner has not drained")
        try:
            proof = self._readback
            if (
                proof is None or proof.admission.task_id != task_id
                # LLDP keeps CANCELLED when the received Raw was sealed
                # before stop. Only that exact drained proof (or RAW_ONLY)
                # may be read; stopped OBSERVED owners remain closed.
                or (self._stop.is_set() and proof.outcome not in {"RAW_ONLY", "CANCELLED"}) or self._close_unconfirmed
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
                        from netconsole.application.rail_transit.v2_persistent_switch_lldp import _verified_switch_lldp_raw
                        if len(_verified_switch_lldp_raw(evidence.payload, grant.slot.vendor)) != proof.count:
                            raise ValueError("LLDP observed neighbor count differs from retained Raw")
                    return evidence
        finally:
            self._lock.release()

    def read_current(self, *, device_id, address_id, limit, cursor):
        if (device_id, address_id) != (self.request.device_id, self.request.address_id):
            raise PermissionError("switch LLDP live read requires exact Host request")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("switch LLDP owner already active")
        try:
            if self._stop.is_set():
                raise RuntimeError("switch LLDP owner stopping")
            slot = self._grant.slot
            enrollment = slot.reservation.enrollment
            with (
                _reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id) as site,
                pin_persistent_windows_root(enrollment.root) as root, ExitStack() as held,
            ):
                if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
                    raise PermissionError("switch LLDP current read root changed")
                _, identity = _pin_raw_object(root, site.directory / "dynamic.sqlite3", held)
                if identity != slot.dynamic_file_id:
                    raise PermissionError("switch LLDP current read Dynamic changed")
                current = read_switch_lldp_current(site, device_id=device_id, address_id=address_id, limit=limit, cursor=cursor)
                if current["status"] == "absent":
                    return current
                with closing(site._open("dynamic")) as db:
                    row = db.execute(
                        "SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,neighbors_json "
                        "FROM switch_lldp_current WHERE device_id=? AND address_id=?",
                        (device_id, address_id),
                    ).fetchone()
                if row is None or str(row[4]) != current["observed_at_ns"]:
                    raise ValueError("LLDP Current changed during verification")
                # The fixed owner must use the same terminal Raw/History proof
                # as the runtime owner before exposing Dynamic facts. The
                # import is lazy because the runtime coordinator subclasses
                # this owner.
                from netconsole.backend.v2_product_runtime_switch_lldp import _verify_native_lldp_current
                _verify_native_lldp_current(
                    site, root, held, row,
                    SimpleNamespace(role=self.request.role, address=slot.approved_address),
                    native_required=True,
                )
                return current
        finally:
            self._lock.release()
