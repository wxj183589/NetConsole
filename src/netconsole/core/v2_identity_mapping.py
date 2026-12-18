"""Pure V2-B02 binding evaluation; registration is an authority decision."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from ipaddress import ip_address
from typing import Iterable

from netconsole.core.v2_identity_contract import (
    DeviceKey,
    LocalDeviceBinding,
    TargetRole,
    _num,
    _token,
    _uuid,
)

MAX_BINDINGS = 100_000


@dataclass(frozen=True, slots=True)
class Validity:
    """Explicit UTC epoch milliseconds; the end is excluded."""

    start_ms: int
    end_ms: int | None

    def __post_init__(self) -> None:
        _num(self.start_ms, 0)
        if self.end_ms is not None:
            _num(self.end_ms, 0)
            if self.end_ms <= self.start_ms:
                raise ValueError("invalid validity interval")

    def contains(self, at_ms: int) -> bool:
        _num(at_ms, 0)
        return self.start_ms <= at_ms and (self.end_ms is None or at_ms < self.end_ms)


@dataclass(frozen=True, slots=True)
class EndpointBinding:
    """Explicit binding; endpoint equality alone does not grant identity."""

    device: DeviceKey
    issuer_id: str
    target_id: str
    role: TargetRole
    address: str
    validity: Validity
    evidence_id: str

    def __post_init__(self) -> None:
        if type(self.device) is not DeviceKey or type(self.validity) is not Validity:
            raise ValueError("binding requires device and validity")
        if type(self.role) is not TargetRole:
            raise ValueError("explicit target role required")
        for uid in (self.issuer_id, self.target_id, self.evidence_id):
            _uuid(uid)
        _address(self.address)


def _address(value: str) -> None:
    if type(value) is not str or "%" in value or str(ip_address(value)) != value:
        raise ValueError("endpoint must be a canonical IP without a zone suffix")


class BindingStatus(Enum):
    REGISTERED = "REGISTERED"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


@dataclass(frozen=True, slots=True)
class BindingResolution:
    status: BindingStatus
    binding: EndpointBinding | None = None


def resolve_registered_endpoint(
    bindings: Iterable[EndpointBinding],
    *,
    site_id: str,
    issuer_id: str,
    target_id: str,
    role: TargetRole,
    address: str,
    explicit_utc_ms: int | None,
) -> BindingResolution:
    """Resolve only previously adopted authority bindings; never infer from IP."""
    for uid in (site_id, issuer_id, target_id):
        _uuid(uid)
    if type(role) is not TargetRole:
        raise ValueError("explicit target role required")
    _address(address)
    if explicit_utc_ms is None or role is TargetRole.UNKNOWN:
        return BindingResolution(BindingStatus.UNKNOWN)
    _num(explicit_utc_ms, 0)
    result = None
    conflict = False
    for index, b in enumerate(bindings):
        if index >= MAX_BINDINGS:
            raise ValueError("too many bindings in one bounded lookup")
        if type(b) is not EndpointBinding:
            raise ValueError("binding must be explicitly registered")
        if (
            b.device.site_id == site_id and b.issuer_id == issuer_id
            and b.target_id == target_id and b.role == role and b.validity.contains(explicit_utc_ms)
        ):
            if b.address != address or (result is not None and b != result):
                conflict = True
            result = b
    if conflict:
        return BindingResolution(BindingStatus.CONFLICT)
    if result is None:
        return BindingResolution(BindingStatus.UNKNOWN)
    return BindingResolution(BindingStatus.REGISTERED, result)


def local_key_index(bindings: Iterable[LocalDeviceBinding]) -> dict[tuple[str, str, str, str, int], DeviceKey]:
    """Validate an authority's import mapping before any persistent write."""
    results: dict[tuple[str, str, str, str, int], DeviceKey] = {}
    for index, record in enumerate(bindings):
        if index >= MAX_BINDINGS:
            raise ValueError("too many bindings in one mapping batch")
        if type(record) is not LocalDeviceBinding:
            raise ValueError("invalid local mapping record")
        previous = results.setdefault(record.scope_key, record.device)
        if previous != record.device:
            raise ValueError("local mapping conflict")
    return results


@dataclass(frozen=True, slots=True)
class PhysicalEvidence:
    """Candidate evidence. Equality is not an instruction to merge devices."""

    issuer_id: str
    namespace: str
    normalized_value: str
    validity: Validity

    def __post_init__(self) -> None:
        _uuid(self.issuer_id)
        _token(self.namespace)
        if (
            type(self.normalized_value) is not str
            or not 1 <= len(self.normalized_value) <= 160
            or not self.normalized_value.isascii()
            or any(not 33 <= ord(c) <= 126 for c in self.normalized_value)
            or type(self.validity) is not Validity
        ):
            raise ValueError("invalid normalized physical evidence")
