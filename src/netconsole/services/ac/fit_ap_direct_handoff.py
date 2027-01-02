"""C09 product completion and independently enrolled C14 handoff of AP-side TEST text."""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from threading import Lock

from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_engine import DurableReceipt, Received
from netconsole.core.v2_identity_contract import CaptureFormat, DeviceKey, ObservationKey, StreamKey, TargetRole, _uuid
from netconsole.parsers.h3c.ac.fit_ap_lldp_neighbor_parser import parse_fit_ap_lldp_neighbors
from netconsole.parsers.h3c.ac.fit_ap_optical_parser import parse_fit_ap_transceiver_diagnosis_snapshots
from netconsole.services.ac.fit_ap_direct_v2 import (
    _EXPECTED, FitApDirectCapture, FitApDirectScope, FitApFixtureTarget, fit_ap_direct_source,
)
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _directory, _wire
from netconsole.storage.v2_generation_seal import GenerationSeal, _receipt_hasher
from netconsole.storage.v2_sealed_transfer import (
    MAX_RECEIVER_BATCH_BYTES, RegisteredShardProfile, SealedTransferPin, SealedTransferReport,
    export_sealed_transfer, read_registered_shard,
)

TASK_TYPE = "ac_fit_ap_optical_refresh"
_TASK_STATES = ("success", "partial_success")
_MAX_APS = 32
_MAX_CAPTURE_BYTES = 16 * 1024 * 1024
_PROMPT = re.compile(r"[\w.-]{1,64}")
_LLDP_COUNT = re.compile(r"Total(?: number of)?(?: LLDP)? neighbors?\s*[:=]\s*(\d{1,3})", re.I)
_OPTICAL_IFACE = re.compile(r"(?:GigabitEthernet|GE|XGE|Ten-GigabitEthernet)\d+(?:/\d+){1,3}", re.I)
_OPTICAL_HEADING = re.compile(r"(\S+)\s+transceiver diagnostic information\s*:", re.I)
_POWER = re.compile(r"[+-]?\d{1,3}(?:\.\d{1,3})?", re.ASCII)
_ABSENT = re.compile(r"the\s+transceiver\s+is\s+absent\.?", re.I)
_LLDP_HEADER = "system name local interface chassis id port id"
_LLDP_PORT = r"(?:GE|XGE|GigabitEthernet|XGigabitEthernet|Ten-GigabitEthernet)\d+(?:/\d+){1,3}"
_LLDP_MAC = r"(?:[0-9a-f]{4}[-.:]){2}[0-9a-f]{4}|(?:[0-9a-f]{2}:){5}[0-9a-f]{2}|[0-9a-f]{12}"
_LLDP_ROW = re.compile(rf"[^<>%]+?\s+{_LLDP_PORT}\s+(?:{_LLDP_MAC})\s+{_LLDP_PORT}", re.I)
_OPTICS_HEADER = "temp.(c) voltage(v) bias(ma) rx power(dbm) tx power(dbm)"


def _local_token(text: str) -> bool:
    return (type(text) is str and 1 <= len(text) <= 128 and Path(text).name == text and text not in (".", "..")
            and "\\" not in text and not any(ord(c) < 32 for c in text))


@dataclass(frozen=True, slots=True)
class FitApDirectOrigin:
    site_alias: str
    controller: DeviceKey
    ap: DeviceKey
    task_id: str
    stream: StreamKey
    fixture_prompt: str

    def __post_init__(self) -> None:
        if (not _local_token(self.site_alias) or not _local_token(self.task_id)
                or type(self.controller) is not DeviceKey or type(self.ap) is not DeviceKey
                or self.controller == self.ap or type(self.stream) is not StreamKey
                or self.ap.site_id != self.controller.site_id or self.ap.site_id != self.stream.site_id
                or self.stream.source_id != fit_ap_direct_source(self.controller, self.ap)
                or type(self.fixture_prompt) is not str or not _PROMPT.fullmatch(self.fixture_prompt)):
            raise ValueError("enroll an exact native TEST FIT-AP/task and fixture prompt")

    def _descriptor(self) -> dict:
        return {
            "profile": "netconsole.fit_ap.direct_ap_text_handoff/v1",
            "side": "AP_DIRECT",
            "site_alias": self.site_alias,
            "controller": asdict(self.controller),
            "ap": asdict(self.ap),
            "task_type": TASK_TYPE,
            "task_id": self.task_id,
            "collection_run_id": self.stream.session_id,
            "target_role": TargetRole.UNKNOWN.value,
            "fixture_prompt": self.fixture_prompt,
            "encoding": "utf-8",
            "commands_by_selector": dict(_EXPECTED),
        }

    def _profile(self) -> RegisteredShardProfile:
        return RegisteredShardProfile(
            _wire({"stream": asdict(self.stream), "metadata": self._descriptor()}),
            tuple(selector for selector, _ in _EXPECTED), CaptureFormat.CLI_RESPONSE_TEXT, TargetRole.UNKNOWN,
            len(_EXPECTED), MAX_RECEIVER_BATCH_BYTES, MAX_RECEIVER_BATCH_BYTES, require_utf8=True,
        )


@dataclass(frozen=True, slots=True)
class FitApDirectAssessment:
    """Only an explicit narrow reply shape, not an installed-link or downstream fact."""

    lldp_state: str
    reported_neighbors: int
    optical_state: str
    optical_interface: str
    rx_dbm: str | None
    tx_dbm: str | None
    ap_device_time: None = None


def _cli_body(payload: bytes, origin: FitApDirectOrigin, command: str) -> list[str]:
    text = payload.decode("utf-8", errors="strict")
    # Bound logical rows before forming any list. EOF from the test source,
    # absent echo or a wrong prompt is never substituted for a returned prompt.
    if (text.count("\n") + text.count("\r") > 128
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|--\s*more\s*--", text, re.I)):
        raise ValueError("not the enrolled finite FIT-AP command response")
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
    if any(len(line) > 1024 for line in lines):
        raise ValueError("FIT-AP fixture response row exceeds the supported bound")
    prompt = f"<{origin.fixture_prompt}>"
    if len(lines) < 3 or lines[0] != f"{prompt}{command}" or lines[-1] != prompt:
        raise ValueError("missing FIT-AP command echo or final enrolled fixture prompt")
    return lines[1:-1]


def _assess_lldp(payload: bytes, origin: FitApDirectOrigin) -> int:
    body = _cli_body(payload, origin, _EXPECTED[0][1])
    total = _LLDP_COUNT.fullmatch(body[-1])
    declared = int(total[1]) if total else None
    if total:
        body.pop()
    if not body and declared == 0:
        return 0
    if not body or " ".join(body[0].casefold().split()) != _LLDP_HEADER:
        raise ValueError("unsupported FIT-AP LLDP table shape")
    # The product parser may skip arbitrary lines. The narrow handoff requires
    # every declared row recognized, and an explicit reported 0 for no rows.
    if any(not _LLDP_ROW.fullmatch(line) for line in body[1:]):
        raise ValueError("unrecognized AP LLDP row or continuation")
    count = len(parse_fit_ap_lldp_neighbors("\n".join(body)))
    if count != len(body) - 1 or (declared is not None and count != declared) or (not count and declared != 0):
        raise ValueError("FIT-AP LLDP output not complete for its declared fixtures")
    return count


def _assess_diagnostics(payload: bytes, origin: FitApDirectOrigin) -> tuple[str, str, str | None, str | None]:
    body = _cli_body(payload, origin, _EXPECTED[1][1])
    heading = _OPTICAL_HEADING.fullmatch(body[0])
    if not heading or not _OPTICAL_IFACE.fullmatch(heading[1]):
        raise ValueError("FIT-AP optical response lacks a supported local interface heading")
    parsed = parse_fit_ap_transceiver_diagnosis_snapshots("\n".join(body))
    if len(parsed) != 1 or not parsed[0].get("optical_interface"):
        raise ValueError("FIT-AP optical response lacks one local diagnostic record")
    row = parsed[0]
    interface = str(row["optical_interface"])
    rx, tx = row.get("rx_power"), row.get("tx_power")
    if len(body) == 2 and _ABSENT.fullmatch(body[1]) and row.get("status") == "no_module" and rx is None and tx is None:
        return "REPORTED_NO_MODULE", interface, None, None
    if (len(body) != 4 or body[1].casefold() != "current diagnostic parameters:"
            or " ".join(body[2].casefold().split()) != _OPTICS_HEADER):
        raise ValueError("unsupported or incomplete FIT-AP optical diagnostic table")
    values = body[3].split()
    if len(values) != 5 or not all(_POWER.fullmatch(cell) for cell in values[:3]):
        raise ValueError("FIT-AP optical diagnostic row lacks the required columns")
    if all(_POWER.fullmatch(cell) for cell in values[3:]) and (rx, tx) == tuple(values[3:]):
        return "REPORTED_POWER", interface, values[3], values[4]
    if all(cell.casefold() in ("n/a", "-") for cell in values[3:]) and rx is None and tx is None:
        return "REPORTED_UNKNOWN", interface, None, None
    raise ValueError("FIT-AP optical power columns could not be matched without guessing")


def _assessment(items: tuple[Received, ...], origin: FitApDirectOrigin) -> FitApDirectAssessment:
    if len(items) != len(_EXPECTED) or sum(len(item.capture.payload) for item in items) > MAX_RECEIVER_BATCH_BYTES:
        raise ValueError("exact bounded FIT-AP LLDP and optical pair required")
    for sequence, (item, (selector, _)) in enumerate(zip(items, _EXPECTED, strict=True), 1):
        if (item.key != ObservationKey(origin.stream, sequence) or item.selector != selector or item.attempt != 1
                or item.capture.format is not CaptureFormat.CLI_RESPONSE_TEXT or item.capture.role is not TargetRole.UNKNOWN):
            raise ValueError("FIT-AP response does not match its AP/task/command receipt")
    count = _assess_lldp(items[0].capture.payload, origin)
    state, interface, rx, tx = _assess_diagnostics(items[1].capture.payload, origin)
    return FitApDirectAssessment("REPORTED_NEIGHBORS" if count else "REPORTED_NONE", count, state, interface, rx, tx)


@dataclass(frozen=True, slots=True)
class FitApDirectHandoff:
    origin: FitApDirectOrigin
    report: SealedTransferReport
    evidence: FitApDirectAssessment


def verify_native_fit_ap_direct(
    staged: Path, *, site_alias: str, controller: DeviceKey, ap: DeviceKey,
    registered: FitApDirectOrigin, expected: SealedTransferPin,
) -> FitApDirectHandoff:
    """Independent read-only C14 verification; no business/History writes or defaults."""
    if (type(registered) is not FitApDirectOrigin or type(expected) is not SealedTransferPin
            or type(controller) is not DeviceKey or type(ap) is not DeviceKey
            or site_alias != registered.site_alias or controller != registered.controller
            or ap != registered.ap or expected.stream != registered.stream):
        raise ValueError("independent FIT-AP site, controller, AP and exact task enrollment required")
    report, items = read_registered_shard(staged, expected=expected, shard=registered._profile(), count=len(_EXPECTED))
    return FitApDirectHandoff(registered, report, _assessment(items, registered))


@dataclass(frozen=True, slots=True)
class _Ready:
    origin: FitApDirectOrigin
    seal: GenerationSeal
    evidence: FitApDirectAssessment


class FitApNativeHandoff:
    """One trusted registered TEST job. State is bounded completion authority, not a Raw cache."""

    def __init__(
        self, *, workspace: Path, capture_root: Path, site_alias: str, controller: DeviceKey, task_id: str,
        targets: tuple[FitApFixtureTarget, ...], prompts: Mapping[DeviceKey, str],
        fixture_text: Callable[[FitApDirectScope], str],
    ) -> None:
        self._capture = FitApDirectCapture(workspace, site_alias, controller, targets, fixture_text, self._persist)
        if (not _local_token(site_alias) or not _local_token(task_id) or len(targets) > _MAX_APS
                or set(prompts) != {target.device for target in targets}
                or any(type(prompt) is not str or not _PROMPT.fullmatch(prompt) for prompt in prompts.values())):
            raise ValueError("bounded independently registered TEST FIT-AP roster and task required")
        self.root = capture_root
        self.task_id = task_id
        self._prompts = dict(prompts)
        self._lock = Lock()
        self._active_root: Path | None = None
        self._started = False
        self._closed = False
        self._total = 0
        self._origins: dict[DeviceKey, FitApDirectOrigin] = {}
        self._ready: dict[DeviceKey, _Ready] = {}

    @property
    def controller(self) -> DeviceKey:
        return self._capture.controller

    def start(
        self, *, task_id: str, site_alias: str, controller_id: str, active_root: Path, cancelled: Callable[[], bool],
    ) -> FitApDirectCapture:
        self._capture.guard(site_alias, controller_id)
        base = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs")
        if (task_id != self.task_id or active_root != Path(os.environ.get("NETCONSOLE_DATA_ROOT", ""))
                or not active_root.is_absolute() or safe_path(active_root) != active_root
                or not self.root.is_absolute() or safe_path(self.root) != self.root
                or not self.root.is_relative_to(base) or len(self.root.relative_to(base).parts) != 3
                or self.root.name != "v2-capture" or self.root.parent != active_root.parent
                or self.root == active_root):
            raise PermissionError("FIT-AP native handoff requires the active isolated task and private C14 run")
        _directory(self.root.parent)
        with self._lock:
            if self._started:
                raise ValueError("native FIT-AP authorized task already used")
            self._active_root = active_root
            self._started = True

        def read(scope: FitApDirectScope) -> str:
            if cancelled():
                raise RuntimeError("cancelled before FIT-AP response")
            return self._capture.fixture_text(scope)

        return FitApDirectCapture(
            self._capture.workspace, site_alias, self.controller, self._capture.targets, read, self._persist,
        )

    def _require_task_root(self) -> None:
        if self._active_root != Path(os.environ.get("NETCONSOLE_DATA_ROOT", "")):
            raise PermissionError("active FIT-AP TEST task root changed")

    def _close_product_task(self) -> None:
        with self._lock:
            self._closed = True

    def _persist(self, scope: FitApDirectScope, item: Received) -> DurableReceipt:
        self._require_task_root()
        seq = item.key.sequence
        ap = scope.target.device
        if (scope.site_alias != self._capture.site_alias or scope.controller != self.controller
                or scope.target not in self._capture.targets or item.key.stream.session_id != scope.product_run_id
                or not 1 <= seq <= len(_EXPECTED) or (scope.selector, scope.command) != _EXPECTED[seq - 1]
                or scope.selector != item.selector or item.attempt != 1
                or item.capture.format is not CaptureFormat.CLI_RESPONSE_TEXT or item.capture.role is not TargetRole.UNKNOWN):
            raise ValueError("invalid native FIT-AP task receipt scope")
        candidate = FitApDirectOrigin(scope.site_alias, self.controller, ap, self.task_id, item.key.stream, self._prompts[ap])
        count = len(item.capture.payload)
        with self._lock:
            prior = self._origins.get(ap)
            if (not self._started or self._closed or self._total + count > _MAX_CAPTURE_BYTES
                    or (seq == 1 and prior is not None) or (seq != 1 and prior != candidate)):
                raise ValueError("FIT-AP observation outside its admitted one-task slot")
            self._total += count
            if seq == 1:
                self._origins[ap] = candidate
        sink = FileReceiptSink(self.root, item.key.stream, create=seq == 1)
        if seq == 1:
            sink.register_source_descriptor(candidate._descriptor())
        receipt = sink.commit(item)
        if receipt.replayed:
            raise ValueError("unexpected reuse of native FIT-AP receipt")
        return receipt

    def _confirm_product_result(
        self, *, run_id: str, status: str, rows: list[dict[str, object | None]], cancelled: Callable[[], bool],
    ) -> tuple[str, ...]:
        """Only called by the registered task after its C09 round has returned."""
        _uuid(run_id)
        with self._lock:
            if not self._started or self._closed:
                raise ValueError("invalid FIT-AP product completion scope")
            self._closed = True
            origins = tuple(self._origins.values())
        if cancelled():
            raise InterruptedError("FIT-AP task cancelled before handoff completion")
        if status not in _TASK_STATES:
            return ()
        ready = {}
        for origin in origins:
            matched = [row for row in rows if row.get("ap_uuid") == origin.ap.device_id]
            if len(matched) != 1 or origin.stream.session_id != run_id:
                continue
            row = matched[0]
            if (row.get("status"), row.get("v2_responses_persisted"), row.get("collect_run_uuid"),
                    row.get("ac_device_uuid")) != ("success", len(_EXPECTED), run_id, self.controller.device_id):
                continue
            try:
                sealed = self._qualify_and_seal(origin)
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                continue  # Bad local final receipt cannot promote or pollute another AP task.
            ready[origin.ap] = sealed
        if cancelled():
            raise InterruptedError("FIT-AP task cancelled before handoff completion")
        with self._lock:
            self._ready.update(ready)
        return tuple(sorted(ap.device_id for ap in ready))

    def _qualify_and_seal(self, origin: FitApDirectOrigin) -> _Ready:
        self._require_task_root()
        sink = FileReceiptSink(self.root, origin.stream, create=False)
        descriptor_digest = sha256(origin._profile().descriptor).hexdigest()
        expected_range = range(1, len(_EXPECTED) + 1)
        digest = _receipt_hasher(origin.stream, expected_range, descriptor_digest)
        total = 0
        items = []
        for i in expected_range:
            stored = sink.inspect_receipt(ObservationKey(origin.stream, i), max_bytes=MAX_RECEIVER_BATCH_BYTES - total)
            total += stored.receipt.raw.byte_length
            digest.update(_wire(FileReceiptSink._metadata(stored.received, stored.receipt.raw)) + b"\n")
            items.append(stored.received)
        evidence = _assessment(tuple(items), origin)
        seal = sink.seal(first_sequence=1, confirmed_count=len(_EXPECTED))
        if (seal.raw_byte_count, seal.source_descriptor_sha256, seal.ordered_receipts_sha256) != (
            total, descriptor_digest, digest.hexdigest(),
        ):
            raise ValueError("FIT-AP source changed between qualification and seal")
        return _Ready(origin, seal, evidence)

    def export(self, *, ap: DeviceKey, destination: Path) -> FitApDirectHandoff:
        if type(ap) is not DeviceKey:
            raise ValueError("bound AP identity required to export")
        with self._lock:
            ready = self._ready.get(ap)
        if ready is None:
            raise ValueError("FIT-AP AP/task has no eligible completed handoff")
        self._require_task_root()
        sink = FileReceiptSink(self.root, ready.origin.stream, create=False)
        report = export_sealed_transfer(sink, destination, expected_seal=ready.seal, shard=ready.origin._profile())
        return FitApDirectHandoff(ready.origin, report, ready.evidence)
