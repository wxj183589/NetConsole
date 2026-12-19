"""Station-scoped opt-in Syslog application payload capture, POSIX TEST only."""

from __future__ import annotations

import ipaddress
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from netconsole.core.v2_collection_engine import Capture, CollectionMode, DurableReceipt, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole, _uuid
from netconsole.services.v2_raw_response_store import _guard_workspace

SYSLOG_V2_MAX_PAYLOAD = 65_535
_RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")


class SyslogWitnessUnavailable(OSError):
    """A durable Raw receipt exists, but original sender context is not confirmed."""

    def __init__(self, receipt: DurableReceipt) -> None:
        super().__init__("Syslog Raw retained; original capture witness unconfirmed")
        self.receipt = receipt


@dataclass(frozen=True, slots=True)
class SyslogCaptureScope:
    site_alias: str
    run_id: str
    transport: str
    peer_ip: str
    peer_port: int
    peer_receive_sequence: int
    receive_time: str


@dataclass(frozen=True, slots=True)
class SyslogV2Capture:
    """An injected sink must durably retain both scoped peer evidence and the raw bytes."""

    site_alias: str
    site_uuid: str
    persist: Callable[[SyslogCaptureScope, Received], DurableReceipt]
    mode: CollectionMode = CollectionMode.STANDARD

    def __post_init__(self) -> None:
        _uuid(self.site_uuid)
        if type(self.site_alias) is not str or not self.site_alias.strip() or not callable(self.persist):
            raise ValueError("explicit Syslog site and durable sink required")
        if self.mode is not CollectionMode.STANDARD and self.mode is not CollectionMode.COLLECT_ONLY:
            raise ValueError("offline/unspecified mode cannot bind a Syslog receiver")

    def bind(self, site_alias: str, run_id: str, workspace: Path, listen_host: str) -> BoundSyslogCapture:
        if site_alias != self.site_alias or type(run_id) is not str or not _RUN.fullmatch(run_id):
            raise PermissionError("unexpected Syslog site or collection run")
        address = ipaddress.ip_address(listen_host)
        if address.version != 4 or not address.is_loopback:
            raise PermissionError("guarded Syslog requires an explicit IPv4 loopback listener")
        _guard(workspace)
        session = uuid5(UUID(self.site_uuid), "netconsole.ground-syslog.session.v1:" + run_id)
        return BoundSyslogCapture(self, workspace, run_id, str(session), str(uuid4()))


def _guard(workspace: Path) -> None:
    if os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0":
        raise PermissionError("explicit production write denial is required")
    _guard_workspace(workspace)


def _peer_stream(
    site_uuid: str, session: str, generation: str,
    transport: str, peer: str, port: int,
) -> StreamKey:
    source = uuid5(UUID(site_uuid), json.dumps(
        ["netconsole.syslog.peer.application.v1", transport, str(ipaddress.ip_address(peer)), port],
        separators=(",", ":"),
    ))
    return StreamKey(site_uuid, str(source), session, generation)


@dataclass(frozen=True, slots=True)
class LoopbackSyslogRegistration:
    """Read-only identity of one running, guarded UDP COLLECT_ONLY generation."""

    address: tuple[str, int]
    site_uuid: str
    session: str
    generation: str

    def stream_for_peer(self, peer: tuple[str, int]) -> StreamKey:
        host, port = peer
        ip = ipaddress.ip_address(host)
        if ip.version != 4 or not ip.is_loopback or type(port) is not int or not 1 <= port <= 65_535:
            raise ValueError("explicit IPv4 loopback UDP peer required")
        return _peer_stream(self.site_uuid, self.session, self.generation, "UDP", host, port)


@dataclass(frozen=True, slots=True)
class BoundSyslogCapture:
    capability: SyslogV2Capture
    workspace: Path
    run_id: str
    session: str
    generation: str

    def commit(
        self, scope: SyslogCaptureScope, sequence: int, payload: bytes, host_received_ns: int
    ) -> DurableReceipt:
        _guard(self.workspace)
        capability = self.capability
        if (
            scope.site_alias != capability.site_alias or scope.run_id != self.run_id
            or scope.transport not in {"TCP", "UDP"}
            or type(payload) is not bytes or len(payload) > SYSLOG_V2_MAX_PAYLOAD
            or type(scope.peer_port) is not int or not 0 <= scope.peer_port <= 65_535
        ):
            raise ValueError("Syslog application payload or receiver scope is invalid")
        stream = _peer_stream(
            capability.site_uuid, self.session, self.generation, scope.transport, scope.peer_ip, scope.peer_port,
        )
        received = Received(
            ObservationKey(stream, sequence), "syslog_" + scope.transport.lower() + "_application",
            1, Capture(payload, CaptureFormat.SYSLOG_APPLICATION_BYTES, TargetRole.UNKNOWN), host_received_ns,
        )
        witness_error = None
        try:
            receipt = capability.persist(scope, received)
        except SyslogWitnessUnavailable as exc:
            witness_error = exc
            receipt = exc.receipt
        if (
            type(receipt) is not DurableReceipt or receipt.key != received.key
            or receipt.raw != RawObject.from_bytes(capability.site_uuid, payload)
        ):
            raise ValueError("Syslog durable receipt does not match the admitted application payload")
        if witness_error is not None:
            raise witness_error
        return receipt
