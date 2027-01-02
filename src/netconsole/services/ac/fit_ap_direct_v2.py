"""Exact decoded CLI response receipts for a guarded, fixture-only FIT-AP port."""

from __future__ import annotations

import ipaddress
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from netconsole.core.v2_collection_engine import Capture, DurableReceipt, Received
from netconsole.core.v2_identity_contract import CaptureFormat, DeviceKey, ObservationKey, RawObject, StreamKey, TargetRole, _uuid
from netconsole.services.v2_raw_response_store import _guard_workspace

MAX_DIRECT_REPLY_BYTES = 4 * 1024 * 1024
_EXPECTED = (
    ("fit_ap_lldp", "display lldp neighbor-information list"),
    ("fit_ap_optical", "display transceiver diagnosis interface"),
)
_FIXTURE_NETWORKS = tuple(ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24"))


@dataclass(frozen=True, slots=True)
class FitApFixtureTarget:
    """Explicit TEST identities; an address/name is not an identity mapping."""

    device: DeviceKey
    address: str
    name: str

    def __post_init__(self) -> None:
        if type(self.device) is not DeviceKey or type(self.name) is not str or not self.name.strip() or len(self.name) > 128:
            raise ValueError("expected an adopted TEST AP and bounded explicit name")
        address = ipaddress.ip_address(self.address)
        if not any(address in network for network in _FIXTURE_NETWORKS):
            raise ValueError("fixture AP address must be in a documentation network")

    def product_row(self) -> dict[str, object | None]:
        return {"ap_uuid": self.device.device_id, "ap_ip": self.address, "ap_name": self.name}


@dataclass(frozen=True, slots=True)
class FitApDirectScope:
    site_alias: str
    controller: DeviceKey
    target: FitApFixtureTarget
    product_run_id: str
    selector: str
    command: str


@dataclass(frozen=True, slots=True)
class FitApDirectCapture:
    workspace: Path
    site_alias: str
    controller: DeviceKey
    targets: tuple[FitApFixtureTarget, ...]
    # Explicit fixture capability: never uses a Netmiko connection factory.
    fixture_text: Callable[[FitApDirectScope], str]
    persist: Callable[[FitApDirectScope, Received], DurableReceipt]

    def __post_init__(self) -> None:
        if (
            type(self.controller) is not DeviceKey or type(self.site_alias) is not str or not self.site_alias.strip()
            or not callable(self.fixture_text) or not callable(self.persist) or type(self.targets) is not tuple
            or not 1 <= len(self.targets) <= 5_000
            or any(type(t) is not FitApFixtureTarget or t.device.site_id != self.controller.site_id
                   or t.device == self.controller for t in self.targets)
        ):
            raise ValueError("expected explicit site, controller, AP fixture and durable receipt capabilities")
        if len({t.device for t in self.targets}) != len(self.targets):
            raise ValueError("duplicate TEST AP bindings")

    def guard(self, site: str, controller_id: str) -> None:
        if (
            os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or site != self.site_alias or controller_id != self.controller.device_id
        ):
            raise PermissionError("FIT-AP capture requires explicit TEST site/controller and production denial")
        _guard_workspace(self.workspace)

    def session(self, row: dict[str, object | None], run: str) -> FitApDirectSession:
        self.guard(self.site_alias, self.controller.device_id)
        _uuid(run)
        target = next((item for item in self.targets if item.product_row() == row), None)
        if target is None:
            raise ValueError("AP is outside the explicitly authorized fixture")
        return FitApDirectSession(
            self, target, StreamKey(self.controller.site_id, fit_ap_direct_source(self.controller, target.device),
                                    run, str(uuid4())),
        )


def fit_ap_direct_source(controller: DeviceKey, ap: DeviceKey) -> str:
    return str(uuid5(UUID(controller.site_id), json.dumps(
        ["netconsole.fit_ap.direct_cli.v1", controller.device_id, ap.device_id],
        ensure_ascii=True, separators=(",", ":"),
    )))


class FitApDirectSession:
    """Netmiko-shaped fixture at the adapter text boundary, before normalization."""

    def __init__(self, capability: FitApDirectCapture, target: FitApFixtureTarget, stream: StreamKey):
        self.capability = capability
        self.target = target
        self.stream = stream
        self.pending_command: tuple[str, str] | None = None
        self.persisted = 0

    def expect(self, selector: str, command: str) -> None:
        if (
            self.pending_command is not None or self.persisted >= len(_EXPECTED)
            or (selector, command) != _EXPECTED[self.persisted]
        ):
            raise ValueError("unexpected FIT-AP observation order")
        self.pending_command = (selector, command)

    def send_command_timing(self, command: str, **_kwargs) -> str:
        p = self.pending_command
        if p is None or command != p[1]:
            raise ValueError("unexpected FIT-AP fixture command")
        self.pending_command = None  # do not execute the fixture twice after errors
        cap = self.capability
        cap.guard(cap.site_alias, cap.controller.device_id)
        scope = FitApDirectScope(cap.site_alias, cap.controller, self.target, self.stream.session_id, p[0], command)
        try:
            text = cap.fixture_text(scope)
        except Exception:
            raise RuntimeError("FIT_AP_V2_RECEIVE_FAILED") from None
        host_clock = time.time_ns()
        if type(text) is not str or len(text) > MAX_DIRECT_REPLY_BYTES:
            raise RuntimeError("FIT_AP_V2_RESPONSE_LIMIT_OR_TYPE")
        try:
            payload = text.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            raise RuntimeError("FIT_AP_V2_RESPONSE_IS_NOT_UTF8_TEXT") from None
        if len(payload) > MAX_DIRECT_REPLY_BYTES:
            raise RuntimeError("FIT_AP_V2_RESPONSE_LIMIT_OR_TYPE")
        item = Received(
            ObservationKey(self.stream, self.persisted + 1), p[0], 1,
            Capture(payload, CaptureFormat.CLI_RESPONSE_TEXT, TargetRole.UNKNOWN), host_clock,
        )
        try:
            receipt = cap.persist(scope, item)
            if (
                type(receipt) is not DurableReceipt or receipt.key != item.key
                or receipt.raw != RawObject.from_bytes(self.stream.site_id, payload)
            ):
                raise ValueError("mismatched durable receipt")
        except Exception:
            raise RuntimeError("FIT_AP_V2_DURABILITY_UNCONFIRMED") from None
        self.persisted += 1
        return text
