"""Product-only fixed native Heartbeat approval reader and protected seal retainer.

The record is independently provided by the operator; this module never
creates it, nominates a data directory, allocates Raw slots, or starts fping.
"""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from threading import Lock

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_heartbeat import HeartbeatNativeSeal, TrustedHeartbeatNativeSlot
from netconsole.application.rail_transit.v2_persistent_heartbeat_desktop import TrustedHeartbeatNativeRun, _MAX_SLOTS
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex, _protected_profile,
)
from netconsole.storage.v2_host_operator_approval import _hold_product_grant

_FILENAME = "product-heartbeat-native-run-approval.json"
_KIND = "netconsole-v2-product-heartbeat-native-run-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "run_id", "source_id", "generation_id", "device_id",
    "address_id", "role", "target", "period_ms", "timeout_ms", "window_ms",
    "guard_file_id", "static_file_id", "history_file_id", "raw_layer_id", "directory_id", "slots",
    "evidence_volume_id", "evidence_file_id",
}
_LIMIT = 2048


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True, slots=True)
class _Grant:
    slots: tuple[TrustedHeartbeatNativeSlot, ...]
    period_ms: int
    timeout_ms: int
    window_ms: int
    launch_id: str
    location: TrustedCatalogReceiptLocation
    catalog_location: TrustedCatalogReceiptLocation
    digest: str

    def data_identities(self):
        first = self.slots[0]
        return {
            first.reservation.guard_file_id, first.reservation.enrollment.approved_root_file_id,
            first.static_file_id, first.history_file_id, first.raw_layer_id, first.directory_id,
            *(identity for slot in self.slots for identity in (slot.raw_file_id, slot.receipt_file_id)),
        }


@contextmanager
def _hold_native_grant(selection, receipt, launch):
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (record, _):
        if (
            not _hex(launch, 32) or record["launch_id"] != launch
            or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256
        ):
            raise PermissionError("native Heartbeat approval differs from current launch or enrolled Static")
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
            receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        reservation = ApprovedV2CollectorReservation(enrollment, record["guard_file_id"])
        pairs = record["slots"]
        if type(pairs) is not list or not 1 <= len(pairs) <= _MAX_SLOTS or any(
            type(pair) is not list or len(pair) != 2 for pair in pairs
        ):
            raise ValueError("native Heartbeat approval requires explicit ordered Raw/receipt slots")
        slots = tuple(TrustedHeartbeatNativeSlot(
            reservation, decode_id(record["run_id"]), sequence,
            *(decode_id(record[key]) for key in ("source_id", "generation_id", "device_id", "address_id")),
            record["role"], record["target"],
            *(record[key] for key in ("static_file_id", "history_file_id", "raw_layer_id", "directory_id")),
            *pair,
        ) for sequence, pair in enumerate(pairs, 1))
        location = TrustedCatalogReceiptLocation(
            selection.location.directory / "heartbeat-evidence",
            record["evidence_volume_id"], record["evidence_file_id"],
        )
        grant = _Grant(
            slots, record["period_ms"], record["timeout_ms"], record["window_ms"], launch,
            location, selection.location, sha256(_canonical(record)).hexdigest(),
        )
        if (
            (location.volume_id, location.file_id) in {
                (selection.location.volume_id, selection.location.file_id),
                *((receipt.root_volume_id, identity) for identity in grant.data_identities()),
            }
            or receipt.root.is_relative_to(selection.location.directory)
            or location.directory.is_relative_to(receipt.root)
        ):
            raise PermissionError("Heartbeat evidence must be independent of DATA and Catalog identity")
        # Validate allocation and bounds before returning even a dormant factory.
        # These validators create no native files and do not issue grants.
        evidence = _ProtectedHeartbeatEvidence(grant)
        TrustedHeartbeatNativeRun(
            slots, grant.period_ms, grant.timeout_ms, grant.window_ms, evidence.retain,
        )
        yield grant


def _read_native_grant(selection, receipt, launch):
    with _hold_native_grant(selection, receipt, launch) as grant:
        return grant


class _ProtectedHeartbeatEvidence:
    """CREATE_NEW operator-side immutable consumption and per-slot seal proofs."""

    def __init__(self, grant: _Grant):
        if type(grant) is not _Grant:
            raise TypeError("fixed independent Heartbeat grant required")
        self._grant = grant
        self._claimed = False
        self._active = False
        self._lock = Lock()

    @contextmanager
    def hold_profile(self):
        location = self._grant.location
        with _protected_profile(location.directory) as profile:
            if (profile.volume_id, profile.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Heartbeat evidence profile identity changed")
            yield profile

    @contextmanager
    def hold_authority(self, selection, receipt, launch):
        """Claim and retention can only run while the original record is pinned."""
        with _hold_native_grant(selection, receipt, launch) as current, self.hold_profile():
            if current != self._grant:
                raise PermissionError("native Heartbeat approval changed since binding")
            with self._lock:
                if self._active:
                    raise PermissionError("native Heartbeat grant already held")
                self._active = True
            try:
                yield
            finally:
                with self._lock:
                    self._active = False

    def _write(self, name: str, body: dict) -> None:
        data = _canonical(body)
        if len(data) > _LIMIT:
            raise ValueError("Heartbeat proof exceeds bounded size")
        grant = self._grant
        forbidden = {grant.location.file_id, grant.catalog_location.file_id, *grant.data_identities()}
        path = grant.location.directory / name
        with self.hold_profile() as profile, ExitStack() as readers:
            with ExitStack() as writers:
                handle, identity = _create_file(profile, path, writers, forbidden)
                _write_marker_handle(handle, data)
            handle, reopened = _pin_raw_object(profile, path, readers)
            if reopened != identity or profile.api.read_snapshot(
                handle, profile.api.snapshot_length(handle, _LIMIT),
            ) != data:
                raise ValueError("Heartbeat proof changed after native flush")

    def _base(self, kind: str) -> dict:
        first = self._grant.slots[0]
        return {
            "kind": kind, "schema": 1, "launch_id": self._grant.launch_id,
            "grant_sha256": self._grant.digest,
            "site_id": str(first.reservation.enrollment.site_id), "run_id": str(first.run_id),
        }

    def claim(self) -> None:
        """Durably consume once before Popen; does not claim a child actually started."""
        first = self._grant.slots[0]
        # The same site/run identity cannot be reused even under a new launch.
        name = f"heartbeat-site-{first.reservation.enrollment.site_id}-run-{first.run_id}-consumed.proof"
        with self._lock:
            if not self._active or self._claimed:
                raise PermissionError("Heartbeat run authority not held or already consumed")
            self._write(name, {
                **self._base("netconsole-v2-product-heartbeat-consumed-proof"),
                "slots": len(self._grant.slots),
            })
            self._claimed = True

    def retain(self, slot: TrustedHeartbeatNativeSlot, seal: HeartbeatNativeSeal) -> bool:
        """Persist this exact Raw seal independently, before acknowledging Facts."""
        with self._lock:
            if (
                not self._active or not self._claimed or type(slot) is not TrustedHeartbeatNativeSlot
                or slot not in self._grant.slots or type(seal) is not HeartbeatNativeSeal
                or not _hex(seal.raw_sha256, 64) or not _hex(seal.receipt_sha256, 64)
            ):
                raise PermissionError("Heartbeat seal differs from independently consumed native run")
            self._write(f"heartbeat-{self._grant.launch_id}-{slot.run_id}-{slot.sequence}.proof", {
                **self._base("netconsole-v2-product-heartbeat-slot-proof"),
                "sequence": str(slot.sequence), "raw_file_id": slot.raw_file_id,
                "receipt_file_id": slot.receipt_file_id, "raw_sha256": seal.raw_sha256,
                "receipt_sha256": seal.receipt_sha256,
            })
            return True


def _make_approval(selection, receipt, launch, grant: _Grant) -> TrustedHeartbeatNativeRun:
    evidence = _ProtectedHeartbeatEvidence(grant)

    return TrustedHeartbeatNativeRun(
        grant.slots, grant.period_ms, grant.timeout_ms, grant.window_ms, evidence.retain,
        hold_operator_approval=lambda: evidence.hold_authority(selection, receipt, launch),
        claim_operator_run=evidence.claim,
    )


def build_product_native_heartbeat_approval(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch: str,
) -> TrustedHeartbeatNativeRun:
    """Consume no run and start no I/O; derive only from the fixed protected record."""
    return _make_approval(selection, receipt, launch, _read_native_grant(selection, receipt, launch))


@dataclass(frozen=True, slots=True)
class ProductHeartbeatFactory:
    """Opaque bound first-party owner factory, never a renderer DTO."""

    selection: ApprovedCatalogSelection
    receipt: ApprovedCatalogReceipt
    launch_id: str
    _grant: _Grant

    def __post_init__(self):
        if (
            type(self.selection) is not ApprovedCatalogSelection or self.selection.additive
            or type(self.receipt) is not ApprovedCatalogReceipt or self.receipt.primary_site_id is not None
            or type(self._grant) is not _Grant or self.launch_id != self._grant.launch_id
            or self.selection.location != self._grant.catalog_location
            or self.selection.site_id != self.receipt.site_id
            or self._grant.slots[0].reservation.enrollment != TrustedV2CatalogEnrollment(
                self.receipt.root, self.receipt.site_id, self.receipt.ready_marker_sha256,
                self.receipt.root_volume_id, self.receipt.root_file_id, self.receipt.static_snapshot_sha256,
            )
        ):
            raise ValueError("Heartbeat factory requires its exact protected primary grant")

    @property
    def live_static_enrollment(self) -> TrustedLiveStaticCatalogEnrollment:
        first = self._grant.slots[0]
        return TrustedLiveStaticCatalogEnrollment(first.reservation.enrollment, first.static_file_id)

    @property
    def run_id(self) -> int:
        return self._grant.slots[0].run_id

    @property
    def site_id(self) -> int:
        return self._grant.slots[0].reservation.enrollment.site_id

    @property
    def device_id(self) -> int:
        return self._grant.slots[0].device_id

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch_id: str) -> bool:
        return self.live_static_enrollment.catalog == enrollment and self.launch_id == launch_id

    def require_current(self) -> None:
        """Current-run readback is not a permanent History read grant."""
        try:
            current = _read_native_grant(self.selection, self.receipt, self.launch_id)
            if current != self._grant:
                raise PermissionError("native Heartbeat approval changed since binding")
        except (OSError, RuntimeError, TypeError, ValueError):
            raise PermissionError("native Heartbeat approval no longer available") from None

    def __call__(self) -> IntegerHeartbeatDesktopApplication:
        return IntegerHeartbeatDesktopApplication.from_native_run(
            _make_approval(self.selection, self.receipt, self.launch_id, self._grant),
        )


def bind_product_heartbeat_factory(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch: str,
) -> ProductHeartbeatFactory | None:
    """Bind a lazy product factory; unavailable approval does not block Catalog."""
    try:
        grant = _read_native_grant(selection, receipt, launch)
    except (OSError, ValueError, TypeError, RuntimeError):
        return None
    return ProductHeartbeatFactory(selection, receipt, launch, grant)
