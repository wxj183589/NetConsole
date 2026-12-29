"""Independent V2 owner for one managed integer trackside switch LLDP read."""

from __future__ import annotations

import os
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import re
from sqlite3 import Connection
from threading import Event, Lock
from typing import TYPE_CHECKING
from uuid import UUID, uuid4, uuid5

from netconsole.adapters.h3c.h3c_interface_parser import normalize_interface
from netconsole.adapters.h3c.trackside_command_profile import H3C_TRACKSIDE_COMMAND_PROFILE
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionIssue,
    CollectionMode,
    CollectionProgress,
    Limits,
)
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole
from netconsole.core.v2_integer_identity import require_id
from netconsole.parsers.h3c.lldp_parser import _is_interface, parse_lldp_neighbors
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_persistent_management_address import management_address_is_closed
from netconsole.repositories.v2_integer_switch_lldp_test import (
    SwitchLldpPortCursor,
    SwitchLldpPortPage,
    _read_switch_lldp_port_page,
    begin_switch_lldp_run,
    finish_switch_lldp_run,
)
from netconsole.services.switch_lldp_v2 import LLDP_CAPTURE_BYTES, LLDP_SELECTORS
from netconsole.storage.v2_collection_file_raw import FileReceiptSink


if TYPE_CHECKING:
    from netconsole.storage.v2_windows_integer_trackside_switch_raw import WindowsSwitchTerminalProof

_ROLES = frozenset({"PRIMARY", "BACKUP"})
_INTEGER_RAW_NAMESPACE = UUID("b6e7a0d1-5a5d-4b2f-8e26-6f6a7cc7e21a")
_LLDP_SELECTOR = LLDP_SELECTORS[0]
_LLDP_COMMAND = H3C_TRACKSIDE_COMMAND_PROFILE.lldp_global_candidates[0]

_REPLY_OPEN = re.compile(r"(<[^<>\s]{1,80}>)\s*" + re.escape(_LLDP_COMMAND))
_REPLY_HEADER = re.compile(
    r"(?:Local Interface\s{2,}Neighbor Sysname\s{2,}Neighbor Interface\s{2,}Management Address"
    r"|Local Interface\s+Chassis ID\s+Port ID(?:\s+System Name)?"
    r"|System Name\s+Local Interface\s+Chassis ID\s+Port ID)",
)
_REPLY_SEPARATOR = re.compile(r"-{2,}(?:[ \t]+-{2,})*")
_REPLY_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]|--\s*more\s*--", re.IGNORECASE)


def _verified_lldp_list_reply(output: str) -> tuple[dict[str, object | None], ...]:
    """Qualify only a completely framed known table before replacing any current value."""
    if _REPLY_CONTROL.search(output):
        raise ValueError("LLDP reply has terminal control or incomplete paging")
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    opening = _REPLY_OPEN.fullmatch(lines[0]) if len(lines) >= 3 else None
    if opening is None or lines[-1] != opening[1] or not _REPLY_HEADER.fullmatch(lines[1]):
        raise ValueError("LLDP reply lacks its complete known table and matching prompt")
    rows = [line for line in lines[2:-1] if not _REPLY_SEPARATOR.fullmatch(line)]
    if any(not _is_interface(line.split(maxsplit=1)[0]) for line in rows):
        raise ValueError("LLDP reply contains an unexpected row")
    neighbors = tuple(parse_lldp_neighbors(output))
    legacy_table = "Neighbor Sysname" in lines[1]
    # The general historical parser drops malformed rows and returns [] for
    # unknown/error replies. A managed update must not turn either into zero.
    if len(neighbors) != len(rows) or any(
        not _is_interface(row.get("local_interface"))
        or (legacy_table and not _is_interface(row.get("neighbor_interface")))
        for row in neighbors
    ):
        raise ValueError("LLDP reply could not account for every table row")
    return neighbors


@dataclass(frozen=True, slots=True)
class IntegerTracksideSwitchRequest:
    """Persisted integer scope; the caller never supplies a device address."""

    site_id: int
    source_id: int
    generation_id: int
    local_device_id: int
    device_id: int
    address_id: int
    role: str = "PRIMARY"

    def __post_init__(self) -> None:
        for value in (
            self.site_id,
            self.source_id,
            self.generation_id,
            self.local_device_id,
            self.device_id,
            self.address_id,
        ):
            require_id(value)
        if type(self.role) is not str or self.role not in _ROLES:
            raise ValueError("trackside switch requires an explicit management address role")


@dataclass(frozen=True, slots=True)
class IntegerTracksideSwitchTarget:
    site_id: int
    source_id: int
    generation_id: int
    local_device_id: int
    device_id: int
    address_id: int
    role: str
    address: str

    def __post_init__(self) -> None:
        for value in (
            self.site_id,
            self.source_id,
            self.generation_id,
            self.local_device_id,
            self.device_id,
            self.address_id,
        ):
            require_id(value)
        if type(self.role) is not str or self.role not in _ROLES or not self.address:
            raise ValueError("invalid trackside switch target")


@dataclass(frozen=True, slots=True)
class IntegerTracksideSwitchRun:
    target: IntegerTracksideSwitchTarget
    stream: StreamKey
    progress: CollectionProgress
    neighbors: tuple[dict[str, object | None], ...] | None
    status: str
    failure_code: str | None
    run_id: int
    windows_terminal_proof: WindowsSwitchTerminalProof | None = None

    @property
    def raw_persisted(self) -> int:
        return self.progress.persisted

    @property
    def current_published(self) -> bool:
        """Whether the owner committed this run as current in the TEST result ledger."""
        return self.neighbors is not None and self.status == "SUCCESS"


def resolve_integer_trackside_switch_target(
    site: IntegerSite, request: IntegerTracksideSwitchRequest
) -> IntegerTracksideSwitchTarget:
    """Resolve all managed IDs in one Static read; no endpoint/address inference."""
    if type(site) is not IntegerSite or type(request) is not IntegerTracksideSwitchRequest:
        raise ValueError("an integer TEST site and trackside switch request are required")
    if request.site_id != site.site_id:
        raise PermissionError("trackside switch request is bound to another integer site")
    with closing(site._open("static")) as connection:
        connection.execute("BEGIN")
        row = _read_current_switch_address(connection, request)
    if row is None:
        raise PermissionError(
            "trackside switch requires the current source binding and managed address"
        )
    return IntegerTracksideSwitchTarget(
        request.site_id,
        request.source_id,
        request.generation_id,
        request.local_device_id,
        request.device_id,
        request.address_id,
        request.role,
        str(row[0]),
    )


def _read_current_switch_address(
    connection: Connection, request: IntegerTracksideSwitchRequest,
) -> tuple[str] | None:
    row = connection.execute(
        """SELECT a.address
           FROM devices d
           JOIN management_addresses a ON a.device_id=d.device_id
           WHERE d.device_id=? AND d.kind='switch' AND d.retired=0
             AND a.address_id=? AND a.role=?
             AND EXISTS (
               SELECT 1
               FROM source_device_bindings b
               WHERE b.source_id=? AND b.generation_id=?
                 AND b.local_device_id=? AND b.device_id=d.device_id
                 AND b.generation_id=(
                   SELECT MAX(g.generation_id)
                   FROM source_generations g
                   WHERE g.source_id=b.source_id
                 )
             )""",
        (
            request.device_id,
            request.address_id,
            request.role,
            request.source_id,
            request.generation_id,
            request.local_device_id,
        ),
    ).fetchone()
    return None if row is not None and management_address_is_closed(connection, request.address_id) else row


def _link_local_port_facts(
    site: IntegerSite,
    request: IntegerTracksideSwitchRequest,
    target: IntegerTracksideSwitchTarget,
    normalized: tuple[dict[str, object | None], ...],
) -> list[dict[str, object | None]]:
    """Bind local names to unique authorized Static port identities, never remote IDs."""
    candidates: dict[str, int | None] = {}
    local_names = {str(row["local_interface"]).casefold() for row in normalized}
    with closing(site._open("static")) as connection, connection:
        connection.execute("BEGIN")
        row = _read_current_switch_address(connection, request)
        if row is None or row[0] != target.address:
            raise PermissionError("switch binding changed before LLDP projection")
        if local_names:
            for port_id, name in connection.execute(
                "SELECT port_id, name FROM ports WHERE device_id = ?", (target.device_id,)
            ):
                if not _is_interface(name):
                    continue
                canonical = normalize_interface(name).casefold()
                if canonical in local_names:
                    candidates[canonical] = None if canonical in candidates else require_id(port_id)
    facts: list[dict[str, object | None]] = []
    for observation in normalized:
        name = str(observation["local_interface"]).casefold()
        port_id = candidates.get(name)
        status = "BOUND" if port_id is not None else "AMBIGUOUS" if name in candidates else "UNREGISTERED"
        facts.append({**observation, "local_port_id": port_id, "local_port_binding": status})
    return facts


def query_integer_trackside_switch_port_page(
    site: IntegerSite, request: IntegerTracksideSwitchRequest, port_id: int, *,
    limit: int = 50, cursor: SwitchLldpPortCursor | None = None,
) -> SwitchLldpPortPage:
    """Trusted TEST service query; validate managed device and port ownership."""
    if type(site) is not IntegerSite or type(request) is not IntegerTracksideSwitchRequest:
        raise ValueError("an integer TEST site and trackside switch request are required")
    if request.site_id != site.site_id:
        raise PermissionError("trackside switch request is bound to another integer site")
    owned_port = require_id(port_id)
    with closing(site._open("static")) as connection, connection:
        connection.execute("BEGIN")
        if _read_current_switch_address(connection, request) is None:
            raise PermissionError("trackside switch read requires the current source binding and managed address")
        if connection.execute(
            "SELECT 1 FROM ports WHERE device_id = ? AND port_id = ?", (request.device_id, owned_port)
        ).fetchone() is None:
            raise PermissionError("trackside switch port is not registered to this managed device")
    return _read_switch_lldp_port_page(
        site, request.device_id, request.address_id, owned_port, limit=limit, cursor=cursor,
    )


def _stream(target: IntegerTracksideSwitchTarget, *, session_id: str | None = None) -> StreamKey:
    # StreamKey is the existing Raw key; integer IDs remain the authority in the descriptor.
    site = uuid5(_INTEGER_RAW_NAMESPACE, f"site:{target.site_id}")
    source = uuid5(site, f"source:{target.source_id}")
    generation = uuid5(source, f"generation:{target.generation_id}")
    return StreamKey(str(site), str(source), str(uuid4()) if session_id is None else session_id, str(generation))


def _source_descriptor(target: IntegerTracksideSwitchTarget) -> dict[str, str | int]:
    return {
        "source_profile": "netconsole.switch.lldp.command_text.v1",
        "selector": _LLDP_SELECTOR,
        "command": _LLDP_COMMAND,
        "integer_site_id": target.site_id,
        "device_id": target.device_id,
        "address_id": target.address_id,
        "source_id": target.source_id,
        "generation_id": target.generation_id,
        "local_device_id": target.local_device_id,
        "role": target.role,
    }


def _raw_sink(capture_root: Path, stream: StreamKey):
    if os.name == "nt":
        from netconsole.storage.v2_windows_integer_trackside_switch_raw import (
            WindowsIntegerTracksideSwitchRaw,
        )

        return WindowsIntegerTracksideSwitchRaw(capture_root, stream)
    return FileReceiptSink(capture_root, stream)


class IntegerTracksideSwitchOwner:
    """Callable TEST owner with an injected transport and no HTTP/runtime registration."""

    def __init__(
        self,
        site: IntegerSite,
        request: IntegerTracksideSwitchRequest,
        capture_root: Path,
        transport: Callable[[str, str], str],
    ) -> None:
        if type(site) is not IntegerSite or type(request) is not IntegerTracksideSwitchRequest:
            raise ValueError("an integer TEST site and trackside switch request are required")
        if not isinstance(capture_root, Path) or not callable(transport):
            raise TypeError("an isolated capture root and injected transport are required")
        self._site = site
        self._request = request
        self._capture_root = capture_root
        self._transport = transport
        self._stop = Event()
        self._lock = Lock()
        self._used = False

    def stop(self) -> None:
        with self._lock:
            self._stop.set()

    def collect(self) -> IntegerTracksideSwitchRun:
        with self._lock:
            if self._used:
                raise RuntimeError("integer trackside switch owner is one-use")
            self._used = True
        if (
            runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
        ):
            raise PermissionError("integer trackside switch collection requires TEST authority")

        target = resolve_integer_trackside_switch_target(self._site, self._request)
        stream = _stream(target)
        run_id = begin_switch_lldp_run(
            self._site, device_id=target.device_id, address_id=target.address_id,
            source_id=target.source_id, generation_id=target.generation_id,
            local_device_id=target.local_device_id, raw_session=stream.session_id,
        )
        sink = _raw_sink(self._capture_root, stream)
        descriptor = _source_descriptor(target)
        sink.register_source_descriptor(descriptor)

        current: list[dict[str, object | None]] | None = None

        def acquire(selector: str, _deadline: float, _stop: Event) -> Capture:
            if selector != _LLDP_SELECTOR:
                raise ValueError("unexpected trackside LLDP selector")
            output = self._transport(target.address, _LLDP_COMMAND)
            if type(output) is not str:
                raise TypeError("injected switch transport must return decoded text")
            return Capture(
                output.encode("utf-8", errors="strict"),
                CaptureFormat.CLI_RESPONSE_TEXT,
                TargetRole.UNKNOWN,
            )

        def parse(received) -> tuple[dict[str, object | None], ...]:
            return _verified_lldp_list_reply(received.capture.payload.decode("utf-8"))

        def publish(_key, normalized: tuple[dict[str, object | None], ...]) -> None:
            nonlocal current
            current = _link_local_port_facts(self._site, self._request, target, normalized)

        progress = CollectionEngine(
            Limits(concurrent=1, max_response_bytes=LLDP_CAPTURE_BYTES, max_steps=1)
        ).execute(
            CollectionMode.STANDARD,
            stream=stream,
            stop=self._stop,
            timeout_s=60,
            selectors=(_LLDP_SELECTOR,),
            acquire=acquire,
            persist=sink.commit,
            parse=parse,
            project=publish,
        )
        success = (
            current is not None
            and progress.projected == 1
            and progress.failed == 0
            and progress.last_issue is None
        )
        failure = None if success else (
            progress.last_issue.value
            if isinstance(progress.last_issue, CollectionIssue)
            else "PROJECT_FAILED"
        )
        terminal_proof = None
        if os.name == "nt" and progress.persisted == 1:
            try:
                terminal_proof = sink.seal(descriptor, max_response_bytes=LLDP_CAPTURE_BYTES)
            except (OSError, ValueError):
                if failure is None:
                    failure = "RAW_CLOSE_UNCONFIRMED"
        # Serialize stop vs. publication for this one owner. Other owners and
        # processes are ordered by the Dynamic SQLite transaction, not this lock.
        with self._lock:
            if self._stop.is_set():
                failure = "CANCELLED"
            neighbors = tuple(current) if current is not None and failure is None else None
            completion = finish_switch_lldp_run(
                self._site, run_id, neighbors=neighbors,
                raw_persisted=progress.persisted, failure_code=failure,
            )
        if completion == "STALE":
            failure = "SUPERSEDED_RUN"
        return IntegerTracksideSwitchRun(
            target=target,
            stream=stream,
            progress=progress,
            neighbors=neighbors if completion == "PUBLISHED" else None,
            status="SUCCESS" if completion == "PUBLISHED" else completion,
            failure_code=failure,
            run_id=run_id,
            windows_terminal_proof=terminal_proof,
        )


__all__ = [
    "IntegerTracksideSwitchOwner",
    "IntegerTracksideSwitchRequest",
    "IntegerTracksideSwitchRun",
    "IntegerTracksideSwitchTarget",
    "query_integer_trackside_switch_port_page",
    "resolve_integer_trackside_switch_target",
]
