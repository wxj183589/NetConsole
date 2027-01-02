"""Private split FIT-AP optical verifier. Not connected to any product entry point."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
from time import time_ns

from netconsole.application.rail_transit.v2_persistent_fit_ap import _MAX_OPTICAL_BYTES, _fit_ap_optical_rows
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _RECEIPT_LIMIT
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.sources.fit_ap_link_info import normalize_interface_key
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_typed_fit_ap_target import TypedFitApTargetRequest, _read_typed_fit_ap_target
from netconsole.storage.v2_catalog_operator_receipt import _hex


@dataclass(frozen=True, slots=True)
class _OpticalScope:
    launch_id: str
    root_volume_id: str
    root_file_id: str
    static_file_id: str
    static_snapshot_sha256: str


@dataclass(frozen=True, slots=True)
class _OpticalOperation:
    """Only a future protected Host issuer may supply this; not a wire DTO."""

    operation_id: str
    scope: _OpticalScope
    target: TypedFitApTargetRequest
    address: str
    not_before_ns: int
    expires_ns: int
    session_id: int
    sequence: int
    raw_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    interface: str | None  # None explicitly authorizes the fixed whole-AP query.

    def __post_init__(self):
        for identity in (self.not_before_ns, self.expires_ns, self.session_id, self.sequence):
            require_id(identity)
        if type(self.scope) is not _OpticalScope or type(self.target) is not TypedFitApTargetRequest:
            raise ValueError("split optical operation requires a typed target and launch scope")
        files = (self.scope.root_file_id, self.scope.static_file_id, self.raw_directory_id,
                 self.raw_file_id, self.receipt_file_id)
        if (not all(_hex(value, 32) for value in (*files, self.operation_id, self.scope.launch_id))
                or not _hex(self.scope.root_volume_id, 16)
                or not _hex(self.scope.static_snapshot_sha256, 64)
                or len(set(files)) != len(files) or self.not_before_ns >= self.expires_ns):
            raise ValueError("invalid split optical file scope or operation window")
        endpoint = ip_address(self.address) if type(self.address) is str and "%" not in self.address else None
        if (endpoint is None or str(endpoint) != self.address or endpoint.is_unspecified
                or endpoint.is_multicast or self.address == "255.255.255.255"):
            raise ValueError("split optical operation requires a canonical usable endpoint")
        if self.interface is not None and not _canonical_interface(self.interface):
            raise ValueError("split optical operation requires a canonical interface")


def _canonical_interface(value):
    return type(value) is str and bool(value) and value.isascii() and normalize_interface_key(value) == value


@dataclass(frozen=True, slots=True)
class _OpticalCaptureSeal:
    """Independent Host witness, not values read out of the Raw pair itself.

    The future Host must get the slot from actual typed Tasks admission and
    the digest from trusted capture readback; this module supplies neither.
    """

    target: TypedFitApTargetRequest
    task_id: int
    session_id: int
    sequence: int
    observed_at_ns: int
    receipt_sha256: str

    def __post_init__(self):
        for identity in (self.task_id, self.session_id, self.sequence, self.observed_at_ns):
            require_id(identity)
        if type(self.target) is not TypedFitApTargetRequest or not _hex(self.receipt_sha256, 64):
            raise ValueError("split optical capture requires exact typed task and receipt evidence")


def _split_optical_receipt_bytes(operation, *, task_id, observed_at_ns, payload):
    # Canonical, bounded comparison against independently sealed bytes. A digest
    # computed from an untrusted receipt by the verifier is not a capture seal.
    return json.dumps({
        "kind": "fit-ap-optical-split",
        "schema": 1,
        "operation": asdict(operation),
        "task_id": task_id,
        "observed_at_ns": observed_at_ns,
        "size": len(payload),
        "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


def _verify_split_optical_binding(
    operation: _OpticalOperation, capture: _OpticalCaptureSeal, *, current_scope: _OpticalScope,
    site: _ReadOnlySite, root, claim_once: Callable[[str], bool],
) -> tuple[tuple[int, str], ...]:
    """Check a held v4 pin and exact Raw pair, returning only (ordinal, interface).

    Internal callers must hold the protected approval, read-only Static/Raw
    authority, a site directory pin and an independently observed current scope
    throughout. Only a trusted atomic consumer may implement claim_once: a
    first claim returns True; consumed/unknown must not. Claim scope is the Host's operation ID
    namespace, not task, receipt or launch. There is no retry or publication
    here, and no production consumer is provided by this module.
    """
    if (type(operation) is not _OpticalOperation or type(capture) is not _OpticalCaptureSeal
            or type(current_scope) is not _OpticalScope or current_scope != operation.scope
            or type(site) is not _ReadOnlySite or site.site_schema != 4 or not site.active()
            or site.site_id != operation.target.site_id
            or site.directory != root.canonical_root / str(site.site_id)
            or (root.volume_id, root.file_id) != (current_scope.root_volume_id, current_scope.root_file_id)
            or not callable(claim_once)):
        raise PermissionError("split optical approval differs from current Host scope")
    if ((capture.target, capture.session_id, capture.sequence)
            != (operation.target, operation.session_id, operation.sequence)):
        raise PermissionError("split optical capture differs from approved target or slot")

    def check_window():
        if not operation.not_before_ns <= capture.observed_at_ns <= time_ns() < operation.expires_ns:
            raise PermissionError("split optical operation or observation is outside its window")

    check_window()
    with ExitStack() as held:
        _, static_id = _pin_raw_object(root, site.directory / "static.sqlite3", held)
        if static_id != current_scope.static_file_id:
            raise PermissionError("split optical Static identity differs")
        address, snapshot_sha256 = _read_typed_fit_ap_target(site, operation.target, include_snapshot=True)
        if address != operation.address:
            raise PermissionError("split optical current address or binding differs")
        if snapshot_sha256 != current_scope.static_snapshot_sha256:
            raise PermissionError("split optical Static snapshot differs")
        layer = site.directory / "raw"
        domain = layer / "fit_ap_optical"
        folder = domain / f"session-{operation.session_id}"
        for directory in (layer, domain):
            _pin_raw_object(root, directory, held, directory=True)
        _, directory_id = _pin_raw_object(root, folder, held, directory=True)
        raw, raw_id = _pin_raw_object(root, folder / f"{operation.sequence}.raw", held)
        receipt, receipt_id = _pin_raw_object(root, folder / f"{operation.sequence}.receipt", held)
        if (directory_id, raw_id, receipt_id) != (
            operation.raw_directory_id, operation.raw_file_id, operation.receipt_file_id,
        ):
            raise PermissionError("split optical Raw pair identities differ")
        api = root.api
        payload = api.read_snapshot(raw, api.snapshot_length(raw, _MAX_OPTICAL_BYTES))
        metadata = api.read_snapshot(receipt, api.snapshot_length(receipt, _RECEIPT_LIMIT))
        if (not payload or sha256(metadata).hexdigest() != capture.receipt_sha256
                or metadata != _split_optical_receipt_bytes(
                    operation, task_id=capture.task_id, observed_at_ns=capture.observed_at_ns, payload=payload,
                )):
            raise PermissionError("split optical Raw pair differs from the sealed task receipt")
        interfaces = tuple(row["optical_interface_normalized"] for row in _fit_ap_optical_rows(payload))
        if (len(interfaces) > 128 or any(not _canonical_interface(name) for name in interfaces)
                or operation.interface is not None and interfaces != (operation.interface,)):
            raise PermissionError("split optical Raw interfaces exceed approval scope")
        check_window()
        if not site.active() or claim_once(operation.operation_id) is not True or not site.active():
            raise PermissionError("split optical operation consumption unavailable or already claimed")
        check_window()
        return tuple(enumerate(interfaces, start=1))
