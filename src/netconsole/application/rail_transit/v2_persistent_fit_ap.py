"""Host-only FIT-AP target admission over the existing protected V2 Static lease."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import ip_address
import re
from threading import Event
from typing import Protocol

from netconsole.adapters.h3c.trackside_command_profile import H3C_TRACKSIDE_COMMAND_PROFILE
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.core.v2_integer_identity import require_id
from netconsole.parsers.h3c.ac.fit_ap_optical_parser import parse_fit_ap_transceiver_diagnosis_snapshots
from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest, _read_current_fit_ap_address


@dataclass(frozen=True, slots=True)
class TrustedFitApTargetApproval:
    """Exact endpoint selected by the trusted host, not a renderer payload."""

    reservation: ApprovedV2CollectorReservation
    request: IntegerFitApRequest
    approved_address: str

    def __post_init__(self) -> None:
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.request) is not IntegerFitApRequest
            or self.reservation.enrollment.site_id != self.request.site_id
            or type(self.approved_address) is not str or "%" in self.approved_address
        ):
            raise ValueError("FIT-AP requires an exact operator-approved integer target in its selected site")
        endpoint = ip_address(self.approved_address)
        if (
            str(endpoint) != self.approved_address or endpoint.is_unspecified or endpoint.is_multicast
            or self.approved_address == "255.255.255.255"
        ):
            raise ValueError("FIT-AP requires a canonical usable IP address")


@contextmanager
def hold_persistent_fit_ap_target(
    approval: TrustedFitApTargetApproval,
) -> Iterator[IntegerFitApRequest]:
    """Hold checked parent/address/generation while the host owns the guard.

    The explicit integer request is also the scope for later Raw and Facts
    attribution. This does not authorize network commands or any writes; a
    caller must separately own those capabilities and recheck on any later
    publication outside this context.
    """
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not TrustedFitApTargetApproval:
        raise PermissionError("FIT-AP needs a trusted Desktop target approval")
    with _reserve_persistent_v2_collector(approval.reservation) as site:
        if _read_current_fit_ap_address(site, approval.request) != approval.approved_address:
            raise PermissionError("approved FIT-AP target is not current in its scoped AC and source generation")
        yield approval.request

@dataclass(frozen=True, slots=True)
class FitApOpticalCapture:
    """Exact product identity for one optical response, not a UUID stream."""

    target: IntegerFitApRequest
    session_id: int
    sequence: int

    def __post_init__(self) -> None:
        if type(self.target) is not IntegerFitApRequest:
            raise ValueError("FIT-AP optical capture requires an integer target")
        require_id(self.session_id)
        require_id(self.sequence)


@dataclass(frozen=True, slots=True)
class FitApOpticalRawReceipt:
    capture: FitApOpticalCapture
    raw_sha256: str
    size: int


_MAX_OPTICAL_BYTES = 4 * 1024 * 1024
# A transport read can complete despite a Comware command rejection. Only
# diagnostic lines count; words in transceiver names and labels do not.
_OPTICAL_COMMAND_REJECTION = re.compile(
    r"(?im)^[ \t]*(?:%[ \t]*(?:unrecognized command|incomplete command|ambiguous command|"
    r"wrong parameter|too many parameters|permission denied|invalid input)\b|error:[ \t]+)"
)


class H3cOpticalSession(Protocol):
    """Already-open, independently authorized Netmiko-compatible session."""

    @property
    def host(self) -> str: ...

    def send_command_timing(
        self, command_string: str, *, read_timeout: float, last_read: float,
        strip_prompt: bool, strip_command: bool,
    ) -> str: ...


@dataclass(frozen=True, slots=True)
class ApprovedH3cFitApOpticalCollector:
    """Use a host-owned session; never opens, retries, or closes a connection."""

    approval: TrustedFitApTargetApproval
    session: H3cOpticalSession

    def __post_init__(self) -> None:
        if type(self.approval) is not TrustedFitApTargetApproval or not callable(
            getattr(self.session, "send_command_timing", None)
        ):
            raise ValueError("FIT-AP optical requires an authorized H3C session")

    def __call__(self, address: str) -> bytes:
        if (
            runtime_mode() is not RuntimeMode.DESKTOP
            or address != self.approval.approved_address
            or self.session.host != address
        ):
            raise PermissionError("H3C optical session does not match the approved endpoint")
        output = self.session.send_command_timing(
            H3C_TRACKSIDE_COMMAND_PROFILE.optical_brief[0],
            read_timeout=12, last_read=2, strip_prompt=False, strip_command=False,
        )
        if type(output) is not str or not 1 <= len(output) <= _MAX_OPTICAL_BYTES:
            raise ValueError("H3C optical session returned empty or oversized text")
        payload = output.encode("utf-8")
        if len(payload) > _MAX_OPTICAL_BYTES:
            raise ValueError("H3C optical response exceeds the byte limit")
        return payload


@dataclass(frozen=True, slots=True)
class TrustedFitApOpticalPort:
    """Independently provisioned host collection and storage capabilities."""

    approval: TrustedFitApTargetApproval
    session_id: int
    collect: Callable[[str], bytes]
    persist: Callable[[FitApOpticalCapture, bytes], FitApOpticalRawReceipt]
    read_verified: Callable[[FitApOpticalRawReceipt], bytes]
    # Positive observations only; never treat these rows as a full replacement.
    publish: Callable[[FitApOpticalRawReceipt, tuple[dict[str, object | None], ...]], None]

    def __post_init__(self) -> None:
        require_id(self.session_id)
        if type(self.approval) is not TrustedFitApTargetApproval or not all(
            callable(port) for port in (self.collect, self.persist, self.read_verified, self.publish)
        ):
            raise ValueError("FIT-AP optical requires explicitly approved capture and storage ports")
        if type(self.collect) is ApprovedH3cFitApOpticalCollector and self.collect.approval != self.approval:
            raise ValueError("FIT-AP optical H3C collector authorization differs from the port")


class FitApOpticalDeferred(RuntimeError):
    """Capture drained to verified Raw but no new Facts were started."""

    def __init__(self, receipt: FitApOpticalRawReceipt) -> None:
        super().__init__("FIT-AP optical analysis deferred after verified Raw")
        self.receipt = receipt


class FitApOpticalCommandRejected(ValueError):
    """The device returned an explicit optical command rejection."""


def run_persistent_fit_ap_optical(
    port: TrustedFitApOpticalPort, *, sequence: int,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event,
) -> int:
    """Collect and publish positive optical evidence while the Static guard is held.

    The host must own the collector and native durable port independently; this
    adapter never opens a network connection, provisions storage or clears
    previous results on an empty or failed parse.
    """
    if type(port) is not TrustedFitApOpticalPort:
        raise PermissionError("FIT-AP optical requires trusted host ports")
    require_id(sequence)
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample):
        raise ValueError("FIT-AP optical requires host resource evidence and stop signal")
    if stop.is_set():
        raise InterruptedError("FIT-AP optical cancelled before capture")
    with hold_persistent_fit_ap_target(port.approval) as target:
        if stop.is_set():
            raise InterruptedError("FIT-AP optical cancelled before capture")
        if not decide_pressure(sample(), budget).may_start_capture:
            raise RuntimeError("FIT-AP optical capture held by resource budget")
        if stop.is_set():
            raise InterruptedError("FIT-AP optical cancelled before capture")
        capture = FitApOpticalCapture(target, port.session_id, sequence)
        payload = port.collect(port.approval.approved_address)
        if type(payload) is not bytes or not 1 <= len(payload) <= _MAX_OPTICAL_BYTES:
            raise ValueError("FIT-AP optical response is not bounded immutable bytes")
        receipt = port.persist(capture, payload)
        if (
            type(receipt) is not FitApOpticalRawReceipt or receipt.capture != capture
            or type(receipt.size) is not int or receipt.size != len(payload)
            or type(receipt.raw_sha256) is not str
            or receipt.raw_sha256 != sha256(payload).hexdigest()
        ):
            raise ValueError("FIT-AP optical Raw receipt differs from scoped capture")
        readback = port.read_verified(receipt)
        if type(readback) is not bytes or readback != payload:
            raise ValueError("FIT-AP optical Raw readback differs from scoped capture")
        if stop.is_set() or not decide_pressure(sample(), budget).may_start_analysis:
            raise FitApOpticalDeferred(receipt)
        rows = _fit_ap_optical_rows(readback)
        if stop.is_set():
            raise FitApOpticalDeferred(receipt)
        port.publish(receipt, rows)
        return len(rows)


def _fit_ap_optical_rows(readback: bytes) -> tuple[dict[str, object | None], ...]:
    output = readback.decode("utf-8", errors="strict")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|--\s*more\s*--", output, re.IGNORECASE):
        raise ValueError("FIT-AP optical response contains controls or incomplete paging")
    if _OPTICAL_COMMAND_REJECTION.search(output):
        raise FitApOpticalCommandRejected("FIT-AP optical response contains a command rejection")
    rows = tuple(parse_fit_ap_transceiver_diagnosis_snapshots(output))
    interfaces = [row.get("optical_interface_normalized") for row in rows]
    if (
        not rows or any(type(name) is not str or not name for name in interfaces)
        or len(set(interfaces)) != len(interfaces)
        or any(
            not any(re.fullmatch(r"[-+]?\d+(?:\.\d+)?", str(row.get(field)))
                    for field in ("rx_power", "tx_power"))
            and not any(str(row.get(field) or "").strip() not in {"", "unknown"}
                        for field in ("module_status", "optical_status"))
            for row in rows
        )
    ):
        raise ValueError("FIT-AP optical response contains no positive evidence")
    return rows
