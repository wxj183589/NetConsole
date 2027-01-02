"""Station-scoped opt-in Syslog application payload capture for isolated tests."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Lock
from uuid import UUID, uuid4, uuid5

from netconsole.core.v2_collection_engine import Capture, CollectionMode, DurableReceipt, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole, _uuid
from netconsole.services.v2_raw_response_store import _guard_workspace
from netconsole.storage.v2_syslog_crash_verifier import (
    ClosedWindowsTestSyslogPin, VerifiedClosedWindowsTestSyslog, _verify_closed_windows_test_syslog,
)
from netconsole.storage.v2_syslog_receipt_witness import WindowsTestSyslogScopeWitness
from netconsole.storage.v2_syslog_test_segment import TestSyslogReceiptSegment
from netconsole.storage.v2_windows_capture_probe import (
    _test_paths,
    open_private_windows_test_raw,
    open_private_windows_test_receipt_index,
)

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
        if self.windows_test:
            if self.mode is not CollectionMode.COLLECT_ONLY or listen_host != "127.0.0.1":
                raise PermissionError("Windows TEST capture requires UDP loopback COLLECT_ONLY")
            self.persist.check_scope(site_alias, self.site_uuid, run_id, workspace)
        else:
            _guard(workspace)
        session = uuid5(UUID(self.site_uuid), "netconsole.ground-syslog.session.v1:" + run_id)
        return BoundSyslogCapture(self, workspace, run_id, str(session), str(uuid4()))

    @property
    def windows_test(self) -> bool:
        return type(self.persist) is _WindowsTestSyslogSink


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


class _WindowsTestSyslogSink:
    """One enrolled UDP sender, pinned TEST run, and pre-existing private Raw/index pair."""

    def __init__(self, root: Path, slot: str, site_alias: str, site_uuid: str, run_id: str, sender: socket.socket) -> None:
        if type(sender) is not socket.socket or sender.family != socket.AF_INET or sender.type != socket.SOCK_DGRAM:
            raise ValueError("Windows TEST capture requires a real IPv4 UDP sender")
        peer = sender.getsockname()
        if peer[0] != "127.0.0.1" or not 1 <= peer[1] <= 65_535:
            raise ValueError("Windows TEST sender must be bound to IPv4 localhost")
        self._scope = (site_alias, site_uuid, run_id)
        self._root, self._slot, self._sender, self._peer = root, slot, sender, peer
        self._lifetime: ExitStack | None = None
        self._lock = Lock()
        self._registration: LoopbackSyslogRegistration | None = None
        self._stream: StreamKey | None = None
        self._segment: TestSyslogReceiptSegment | None = None
        self._enrolled_files = None
        self._sealed_count: int | None = None
        self._closed_cleanly = False

    def __enter__(self):
        if self._lifetime is not None or self._registration is not None:
            raise ValueError("Windows TEST capture authority is not reusable")
        with ExitStack() as stack:
            enrolled = []
            self._raw = stack.enter_context(open_private_windows_test_raw(self._root, self._slot, enroll=enrolled.append))
            self._db = stack.enter_context(
                open_private_windows_test_receipt_index(self._root, self._slot, enroll=enrolled.append)
            )
            self._enrolled_files = tuple(enrolled)
            self._lifetime = stack.pop_all()
        return self

    def __exit__(self, *_exc) -> None:
        with self._lock:
            if self._lifetime is not None:
                try:
                    self._lifetime.close()
                    self._closed_cleanly = True
                finally:
                    self._lifetime = None

    def check_scope(self, site: str, site_uuid: str, run: str, workspace: Path) -> None:
        active, _ = _test_paths(self._root, self._slot, None)
        if self._lifetime is None or self._scope != (site, site_uuid, run) or workspace != active:
            raise PermissionError("Windows TEST capture authority does not match the active run")

    def arm(self, registration: LoopbackSyslogRegistration) -> None:
        with self._lock:
            if self._registration is not None or self._sender.getsockname() != self._peer:
                raise PermissionError("Windows TEST sender or receiver generation changed")
            if self._lifetime is None or registration.site_uuid != self._scope[1]:
                raise PermissionError("Windows TEST receipt authority is not open for this site")
            self._stream = registration.stream_for_peer(self._peer)
            self._segment = TestSyslogReceiptSegment(self._raw, self._db, self._stream)
            self._registration = registration

    def __call__(self, scope: SyslogCaptureScope, observation: Received) -> DurableReceipt:
        with self._lock:
            if (
                self._lifetime is None or self._segment is None or observation.key.stream != self._stream
                or (scope.site_alias, scope.run_id) != (self._scope[0], self._scope[2])
                or scope.transport != "UDP" or (scope.peer_ip, scope.peer_port) != self._peer
                or scope.peer_receive_sequence != observation.key.sequence
            ):
                raise PermissionError("Windows TEST observation is outside the enrolled loopback source")
            return self._segment.persist(observation, scope=WindowsTestSyslogScopeWitness(**asdict(scope)))

    def seal_after_stop(self, outcome: dict, count: int) -> None:
        with self._lock:
            if (
                self._lifetime is None or self._segment is None
                or any(outcome.get(key) is not True for key in ("success", "data_complete", "udp_port_released"))
                or outcome.get("received_count") != count or outcome.get("v2_raw_persisted") != count
            ):
                raise ValueError("Windows TEST receiver drain is not confirmed")
            self._segment.seal(count)
            self._sealed_count = count

    def read_closed_witness(
        self, *, ground_scope: tuple[str, str, str] | None = None,
    ) -> VerifiedClosedWindowsTestSyslog:
        """Same receiver and file pair only, not restart restoration or business history."""
        with self._lock:
            if ground_scope is not None and ground_scope != self._scope:
                raise ValueError("Ground completion is outside the enrolled Syslog scope")
            if (
                self._lifetime is not None or not self._closed_cleanly or self._sealed_count is None
                or self._stream is None or self._enrolled_files is None
            ):
                raise ValueError("Syslog TEST witness requires the enrolled receiver's closed seal")
            site_alias, _, run_id = self._scope
            return _verify_closed_windows_test_syslog(
                self._root, self._slot, self._stream, identity=self._enrolled_files,
                enrollment=(site_alias, run_id, self._peer, self._sealed_count),
            )

    def pin_closed_witness(self) -> ClosedWindowsTestSyslogPin:
        """Issue exact evidence at the enrolled receiver's closed read boundary."""
        verified = self.read_closed_witness()
        if verified.witnesses is None or not verified.witnesses:
            raise ValueError("closed TEST Syslog pin requires all enrolled witnesses")
        site_alias, _, run_id = self._scope
        return ClosedWindowsTestSyslogPin(
            self._slot, self._stream, site_alias, run_id, self._peer, self._sealed_count,
            self._enrolled_files, verified.content_sha256,
        )


@dataclass(frozen=True, slots=True)
class BoundSyslogCapture:
    capability: SyslogV2Capture
    workspace: Path
    run_id: str
    session: str
    generation: str

    def arm_windows(self, address: tuple[str, int]) -> None:
        if self.capability.windows_test:
            self.capability.persist.arm(LoopbackSyslogRegistration(
                address, self.capability.site_uuid, self.session, self.generation,
            ))

    def commit(
        self, scope: SyslogCaptureScope, sequence: int, payload: bytes, host_received_ns: int
    ) -> DurableReceipt:
        capability = self.capability
        if capability.windows_test:
            capability.persist.check_scope(capability.site_alias, capability.site_uuid, self.run_id, self.workspace)
        else:
            _guard(self.workspace)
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
