"""Application readback for one already closed switch LLDP publication."""

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re

from netconsole.application.rail_transit.v2_integer_trackside_switch import (
    IntegerTracksideSwitchRequest,
    _LLDP_SELECTOR,
    _source_descriptor,
    _stream,
    query_integer_trackside_switch_port_page,
    resolve_integer_trackside_switch_target,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_identity_contract import CaptureFormat
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_switch_lldp_test import SwitchLldpPortCursor, SwitchLldpPortPage
from netconsole.services.switch_lldp_v2 import LLDP_CAPTURE_BYTES
from netconsole.storage.v2_batch_transfer_adoption import inspect_published_batch
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _wire
from netconsole.storage.v2_generation_seal import GenerationSeal
from netconsole.storage.v2_windows_integer_trackside_switch_raw import (
    WindowsSwitchTerminalProof,
    read_closed_windows_test_switch,
)


@dataclass(frozen=True, slots=True)
class IntegerSwitchLldpReadPin:
    """Independent protected parent evidence, never parsed from a query or site."""

    launch_id: str
    request: IntegerTracksideSwitchRequest
    port_id: int
    published_run_id: int
    capture_root: Path
    seal: GenerationSeal
    windows_proof: WindowsSwitchTerminalProof | None = None


@dataclass(frozen=True, slots=True)
class IntegerSwitchLldpReadResult:
    """Bounded readback of sealed Raw and the matching Dynamic LLDP fact."""

    page: SwitchLldpPortPage
    raw_sha256: str
    raw_byte_count: int


@dataclass(frozen=True, slots=True)
class IntegerSwitchLldpReadApplication:
    """Read-only caller for one independently approved isolated TEST publication.

    The caller never collects or chooses a device. It verifies the pinned
    publication, reads the sealed Raw receipt and returns the matching
    Dynamic latest-attempt/current-fact page.
    """

    _site: IntegerSite
    _pin: IntegerSwitchLldpReadPin

    def read(
        self, *, limit: int = 50, cursor: SwitchLldpPortCursor | None = None,
    ) -> IntegerSwitchLldpReadResult:
        _require_isolated_test()
        pin = self._pin
        if os.name == "nt":
            _require_no_windows_query_sidecars(self._site)
        target = resolve_integer_trackside_switch_target(self._site, pin.request)
        seal = pin.seal
        stream = _stream(target, session_id=seal.stream.session_id)
        if stream != seal.stream:
            raise PermissionError("closed LLDP seal belongs to another integer source scope")
        page = query_integer_trackside_switch_port_page(
            self._site, pin.request, pin.port_id, limit=limit, cursor=cursor,
        )
        if page.current_run_id != pin.published_run_id or page.current_raw_session != stream.session_id:
            raise PermissionError("closed LLDP registration does not match the current publication")
        descriptor = _wire({"stream": asdict(stream), "metadata": _source_descriptor(target)})
        if os.name == "nt":
            proof = pin.windows_proof
            if proof is None:
                raise PermissionError("independent Windows LLDP marker pin required")
            observation = read_closed_windows_test_switch(
                pin.capture_root, stream, proof=proof, descriptor=descriptor,
                max_response_bytes=LLDP_CAPTURE_BYTES,
            )
            _require_no_windows_query_sidecars(self._site)
        else:
            sink = FileReceiptSink(pin.capture_root, stream, create=False)
            (observation,) = inspect_published_batch(sink, seal, descriptor=descriptor)
        if (
            observation.received.selector != _LLDP_SELECTOR
            or observation.received.capture.format is not CaptureFormat.CLI_RESPONSE_TEXT
        ):
            raise ValueError("closed LLDP receipt has the wrong capture kind")
        raw = observation.receipt.raw
        return IntegerSwitchLldpReadResult(page, raw.sha256, raw.byte_length)


def _require_no_windows_query_sidecars(site: IntegerSite) -> None:
    # E has no authority to recover a Static or Dynamic crash journal. This
    # checks the isolated query scope, not a formal native database lease.
    for domain in ("static", "dynamic"):
        for suffix in ("-wal", "-shm", "-journal"):
            path = site.directory / (domain + ".sqlite3" + suffix)
            if os.path.lexists(path):
                raise PermissionError("closed LLDP query rejects SQLite sidecars")


def _require_isolated_test() -> None:
    if (
        os.name not in {"posix", "nt"} or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
    ):
        raise PermissionError("closed LLDP reading requires isolated TEST authority")


def register_integer_switch_lldp_read_application(
    site: IntegerSite, *, launch_id: str, pin: IntegerSwitchLldpReadPin,
) -> IntegerSwitchLldpReadApplication:
    """Register one sealed LLDP readback application without collection authority."""
    _require_isolated_test()
    if (
        type(pin) is not IntegerSwitchLldpReadPin or type(pin.seal) is not GenerationSeal
        or type(launch_id) is not str or re.fullmatch(r"[a-f0-9]{32}", launch_id) is None
        or launch_id != pin.launch_id or not isinstance(pin.capture_root, Path)
        or type(pin.seal.first_sequence) is not int or pin.seal.first_sequence != 1
        or type(pin.seal.confirmed_count) is not int or pin.seal.confirmed_count != 1
        or type(pin.seal.raw_byte_count) is not int or not 0 <= pin.seal.raw_byte_count <= LLDP_CAPTURE_BYTES
    ):
        raise ValueError("invalid closed LLDP registration")
    if os.name == "nt":
        proof = pin.windows_proof
        if (
            type(proof) is not WindowsSwitchTerminalProof or proof.generation != pin.seal
            or type(proof.marker_sha256) is not str or re.fullmatch(r"[a-f0-9]{64}", proof.marker_sha256) is None
        ):
            raise ValueError("exact independent Windows LLDP marker pin required")
    elif pin.windows_proof is not None:
        raise ValueError("Windows LLDP marker cannot authorize POSIX access")
    require_id(pin.port_id)
    require_id(pin.published_run_id)
    reader = IntegerSwitchLldpReadApplication(site, pin)
    # Stale, substituted or still-open proof isn't an admitted capability.
    reader.read(limit=1)
    return reader


def read_integer_switch_lldp_readback(
    site: IntegerSite, *, launch_id: str, pin: IntegerSwitchLldpReadPin,
    limit: int = 50, cursor: SwitchLldpPortCursor | None = None,
) -> IntegerSwitchLldpReadResult:
    """Serve one approved read-only LLDP Raw/Facts readback request."""
    reader = register_integer_switch_lldp_read_application(site, launch_id=launch_id, pin=pin)
    return reader.read(limit=limit, cursor=cursor)
