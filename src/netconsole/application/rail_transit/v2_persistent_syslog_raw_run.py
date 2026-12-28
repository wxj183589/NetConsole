"""One authorized rolling Syslog Raw owner; no listener or History authority."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import re
from threading import Lock

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_segment import (
    PersistentSyslogSeal,
    TrustedPersistentSyslogSegment,
    _canonical,
    _decode,
    _encode_records,
    _identity,
    _read_held_segment,
    _seal_prepared_segment,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt, IntegerSyslogEnvelope, IntegerSyslogRawAdmission,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, NativeSyslogRawFinalization, NATIVE_SYSLOG_RAW_FINALIZATION_BATCH,
    admit_running_native_syslog_segment, finish_collection_task, finish_native_syslog_raw_batch,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

NATIVE_SYSLOG_TASK_PREVIEW_LIMIT = 128

@dataclass(slots=True)
class _CollectionTaskState:
    # One compact status per real admission, used only for the current owner.
    # The full CollectionAdmission and verified Raw seals remain separate.
    session_id: int
    operation: str
    state: str = "RUNNING"
    outcome: str | None = None
    fact_count: int | None = None

    def snapshot(self, task_id):
        return {"task_id": task_id, "session_id": self.session_id,
                "operation": self.operation, "state": self.state,
                "outcome": self.outcome, "fact_count": self.fact_count}

    def update(self, *, state, outcome, fact_count):
        self.state, self.outcome, self.fact_count = state, outcome, fact_count


def collection_task_preview(rows):
    # Dict insertion order is admission order; reverse iteration costs O(limit),
    # independent of run duration. Full entries remain for verified finalization.
    keys = tuple(islice(reversed(rows), NATIVE_SYSLOG_TASK_PREVIEW_LIMIT))
    return tuple(rows[key].snapshot(key) for key in reversed(keys)), len(rows)


_CLOSE_FILE = "run.closed"
_CLOSE_LIMIT = 4096
_INITIAL_CHAIN = sha256(b"netconsole-v2-syslog-seals/1").hexdigest()


@dataclass(frozen=True, slots=True)
class TrustedPersistentSyslogRawRun:
    """Host-only authority, separate from listener configuration and Raw contents."""

    reservation: ApprovedV2CollectorReservation
    scope: IntegerSyslogRawAdmission
    settings_revision: str
    raw_layer_id: str

    def __post_init__(self) -> None:
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.scope) is not IntegerSyslogRawAdmission
            or self.scope.site_id != self.reservation.enrollment.site_id
            or type(self.settings_revision) is not str or re.fullmatch("[0-9a-f]{64}", self.settings_revision) is None
            or type(self.raw_layer_id) is not str or re.fullmatch("[0-9a-f]{32}", self.raw_layer_id) is None
            or len({self.raw_layer_id, self.reservation.enrollment.approved_root_file_id,
                    self.reservation.guard_file_id}) != 3
        ):
            raise ValueError("independent Syslog Raw run authority is required")


@dataclass(frozen=True, slots=True)
class PersistedSyslogBatch:
    """A bounded batch, verified before any envelope receipt is returned."""

    slot: TrustedPersistentSyslogSegment
    seal: PersistentSyslogSeal
    receipts: tuple[IntegerSyslogDurableReceipt, ...]
    admission: CollectionAdmission | None = None


@dataclass(frozen=True, slots=True)
class RetainedSyslogSegment:
    """Scope and seal recovered from a separately protected Host proof."""

    slot: TrustedPersistentSyslogSegment
    seal: PersistentSyslogSeal


@dataclass(frozen=True, slots=True)
class ClosedSyslogRawRun:
    """Acknowledged prefix witness; a future cold reader must verify the chain."""

    run_directory_id: str
    marker_file_id: str
    marker_sha256: str
    segments: int
    records: int
    chain_sha256: str


def _close_payload(scope, revision, directory, segments, records, chain_sha256) -> bytes:
    return _canonical({
        "kind": "netconsole-v2-syslog-raw-close", "schema": 1,
        "scope": [str(item) for item in _identity(scope)],
        "revision": revision, "directory": directory, "segments": str(segments),
        "records": str(records), "chain_sha256": chain_sha256,
    })


def _create_file(root, path, stack: ExitStack, forbidden: set[str]) -> tuple[int, str]:
    handle, identity = root.api.create_empty_raw_slot(path, stack)
    root.acl.check(handle, protected=False)
    file_id = bytes(identity.file_id).hex()
    if (
        f"{int(identity.volume):016x}" != root.volume_id or file_id in forbidden
        or root.api.snapshot_length(handle, 0) != 0
    ):
        raise ValueError("Syslog CREATE_NEW file differs from an exclusive empty identity")
    return handle, file_id


class _PersistentSyslogRawRun:
    """A lease-bound, one-use Raw handoff with one synchronous in-flight batch."""

    def __init__(self, approval, root, run, run_id, directory_ids, *, site, index_ids):
        self._approval = approval
        self._root = root
        self._run = run
        self._directory_id = run_id
        self._reserved_ids = frozenset(directory_ids)
        self._lock = Lock()
        self._storage_lock = Lock()  # Publish only verified counters; status never waits for disk flush.
        self._state = "READY"
        self._segments = 0
        self._records = 0
        self._payload_bytes = 0
        self._raw_file_bytes = 0
        self._receipt_file_bytes = 0
        self._close_marker_bytes = 0
        self._chain = _INITIAL_CHAIN
        self._tail: tuple[TrustedPersistentSyslogSegment, PersistentSyslogSeal] | None = None
        self._closed: ClosedSyslogRawRun | None = None
        self._collection_site = site
        self._collection_index_ids = index_ids
        self._collection_enabled = index_ids is not None
        self._collection_entries: list[tuple[CollectionAdmission, TrustedPersistentSyslogSegment, PersistentSyslogSeal, int]] = []
        self._collection_tasks: dict[int, _CollectionTaskState] = {}
        self._unconfirmed_failed_admission: CollectionAdmission | None = None

    def admit(self, *, site_id: int, run_id: int) -> IntegerSyslogRawAdmission:
        scope = self._approval.scope
        with self._lock:
            if (
                self._state != "READY" or type(site_id) is not int or type(run_id) is not int
                or (site_id, run_id) != (scope.site_id, scope.run_id)
            ):
                raise ValueError("Syslog Raw owner requires the exact one-use run admission")
            self._state = "ACTIVE"
            return scope

    def persist(self, envelope: IntegerSyslogEnvelope) -> IntegerSyslogDurableReceipt:
        """Immediate compatibility mode for the current serial ingress."""
        return self.persist_batch((envelope,)).receipts[0]

    def persist_batch(self, envelopes: tuple[IntegerSyslogEnvelope, ...]) -> PersistedSyslogBatch:
        """No deferred acknowledgements or unbounded queue; call blocks through seal."""
        with self._lock:
            if self._state != "ACTIVE":
                raise ValueError("Syslog Raw run is not active")
            approval = self._approval
            next_segment, first_sequence = self._segments + 1, self._records + 1
            raw, receipt = _encode_records(
                approval.scope, approval.settings_revision, next_segment, first_sequence, envelopes,
            )
            admission = None
            if self._collection_enabled:
                admission = admit_running_native_syslog_segment(self._collection_site)
                with self._storage_lock:
                    self._collection_tasks[admission.task_id] = _CollectionTaskState(
                        admission.session_id, admission.operation,
                    )
            try:
                with ExitStack() as previous:
                    forbidden = self._pin_tail(previous)
                    with ExitStack() as writers:
                        _, raw_id = _create_file(
                            self._root, self._run / f"{next_segment}.raw", writers, forbidden,
                        )
                        _, receipt_id = _create_file(
                            self._root, self._run / f"{next_segment}.receipt", writers, forbidden | {raw_id},
                        )
                    slot = TrustedPersistentSyslogSegment(
                        approval.reservation, approval.scope, approval.settings_revision, next_segment,
                        first_sequence, approval.raw_layer_id, self._directory_id, raw_id, receipt_id,
                    )
                    seal = _seal_prepared_segment(self._root, self._run, slot, len(envelopes), raw, receipt)
                # Decoder uses the already verified exact bytes, not a second disk write or index.
                receipts = tuple(item for _, item in _decode(slot, seal, raw, receipt))
                chain = sha256(_canonical([
                    self._chain, str(slot.segment_id), str(slot.first_sequence), seal.count,
                    slot.raw_file_id, slot.receipt_file_id, seal.raw_sha256, seal.receipt_sha256,
                ])).hexdigest()
            except BaseException:
                self._state = "FAILED"
                if admission is not None:
                    # Keep the exact admission while its terminal write is uncertain.
                    self._unconfirmed_failed_admission = admission
                    self._finish_failed_collection_entry(admission)
                raise
            with self._storage_lock:
                self._segments = next_segment
                self._records += len(envelopes)
                self._payload_bytes += sum(receipt.raw_byte_length for receipt in receipts)
                self._raw_file_bytes += len(raw)
                self._receipt_file_bytes += len(receipt)
            self._tail = slot, seal
            self._chain = chain
            if admission is not None:
                self._collection_entries.append((admission, slot, seal, len(envelopes)))
            return PersistedSyslogBatch(slot, seal, receipts, admission)

    def _pin_tail(self, stack: ExitStack) -> set[str]:
        forbidden = set(self._reserved_ids)
        if self._tail is not None:
            slot, seal = self._tail
            _read_held_segment(self._root, self._run, stack, slot, seal)
            forbidden.update((slot.raw_file_id, slot.receipt_file_id))
        return forbidden

    def close(self) -> ClosedSyslogRawRun:
        """After ingress drain, publish only the already acknowledged verified prefix."""
        with self._lock:
            if self._state == "CLOSED" and self._closed is not None:
                return self._closed
            if self._state != "ACTIVE":
                raise ValueError("cannot close an unadmitted or uncertain Syslog Raw run")
            payload = _close_payload(
                self._approval.scope, self._approval.settings_revision,
                self._directory_id, self._segments, self._records, self._chain,
            )
            marker = self._run / _CLOSE_FILE
            try:
                with ExitStack() as held:
                    forbidden = self._pin_tail(held)
                    with ExitStack() as writer:
                        handle, marker_id = _create_file(self._root, marker, writer, forbidden)
                        _write_marker_handle(handle, payload)
                    handle, reopened_id = _pin_raw_object(self._root, marker, held)
                    if reopened_id != marker_id or self._root.api.read_snapshot(
                        handle, self._root.api.snapshot_length(handle, _CLOSE_LIMIT),
                    ) != payload:
                        raise ValueError("Syslog closed run marker changed after native flush")
                with self._storage_lock:
                    self._close_marker_bytes = len(payload)
                for start in range(0,len(self._collection_entries),NATIVE_SYSLOG_RAW_FINALIZATION_BATCH):
                    chunk = self._collection_entries[start:start+NATIVE_SYSLOG_RAW_FINALIZATION_BATCH]
                    finish_native_syslog_raw_batch(self._collection_site,tuple(
                        NativeSyslogRawFinalization(admission,count,seal.receipt_sha256,slot.raw_file_id,
                            slot.receipt_file_id,
                            f"syslog/run-{slot.scope.run_id}-session-{slot.scope.session_id}-stream-{slot.scope.raw_stream_id}/{slot.segment_id}.raw")
                        for admission,slot,seal,count in chunk
                    ))
                    with self._storage_lock:
                        for admission,_slot,_seal,count in chunk:
                            self._collection_tasks[admission.task_id].update(state="RAW_ONLY",outcome="RAW_ONLY",fact_count=count)
            except BaseException:
                self._state = "FAILED"
                raise
            with self._storage_lock:
                self._closed = ClosedSyslogRawRun(
                    self._directory_id, marker_id, sha256(payload).hexdigest(),
                    self._segments, self._records, self._chain,
                )
            self._state = "CLOSED"
            return self._closed

    def storage_snapshot(self) -> dict[str, int | bool]:
        """Logical bytes of the verified native run prefix, not volume allocation.

        Failed/unverified files are preserved but not counted. No directory scans,
        and no assumption of successful stop or complete site retention.
        """
        with self._storage_lock:
            return {
                "sealed_segments": self._segments,
                "sealed_records": self._records,
                "message_payload_bytes": self._payload_bytes,
                "raw_file_bytes": self._raw_file_bytes,
                "receipt_file_bytes": self._receipt_file_bytes,
                "close_marker_bytes": self._close_marker_bytes,
                "closed": self._closed is not None,
            }

    @property
    def collection_index_ids(self):
        return self._collection_index_ids

    def collection_tasks(self):
        with self._lock:
            return tuple(row.snapshot(task_id) for task_id,row in self._collection_tasks.items())

    def collection_task_states(self):
        # Copy independent state for a closing handoff; no full dict per row.
        # The writer's lease is then released and no mutation is shared.
        with self._lock:
            return {task_id: _CollectionTaskState(row.session_id,row.operation,row.state,row.outcome,row.fact_count)
                    for task_id,row in self._collection_tasks.items()}

    def collection_tasks_preview(self):
        # Do not wait for the Raw file flush or copy the entire running run.
        with self._storage_lock:
            return collection_task_preview(self._collection_tasks)

    def collection_entries(self):
        with self._lock:
            return tuple(
                (admission, RetainedSyslogSegment(slot, seal))
                for admission, slot, seal, _count in self._collection_entries
            )

    def abort_collection_tasks(self):
        with self._lock:
            if self._unconfirmed_failed_admission is not None:
                self._finish_failed_collection_entry(self._unconfirmed_failed_admission)
            for admission, slot, seal, count in self._collection_entries:
                row = self._collection_tasks.get(admission.task_id)
                if row is None or row.state != "RUNNING":
                    continue
                self._finish_collection_entry(
                    admission, outcome="DRAIN_UNCONFIRMED", fact_count=count,
                    raw_receipt_sha256=seal.receipt_sha256, raw_file_id=slot.raw_file_id,
                    receipt_file_id=slot.receipt_file_id,
                    raw_locator=f"syslog/run-{slot.scope.run_id}-session-{slot.scope.session_id}-stream-{slot.scope.raw_stream_id}/{slot.segment_id}.raw",
                    error_code="SYSLOG_RAW_STOP_UNCONFIRMED",
                )

    def _finish_failed_collection_entry(self, admission: CollectionAdmission) -> None:
        self._finish_collection_entry(admission, outcome="FAILED", error_code="SYSLOG_RAW_SEGMENT_FAILED")
        self._unconfirmed_failed_admission = None

    def _finish_collection_entry(self, admission, *, outcome, fact_count=None, **kwargs):
        with self._collection_site.transaction_guard():
            finish_collection_task(self._collection_site, admission, outcome=outcome, fact_count=fact_count, **kwargs)
        states = {
            "OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
            "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
        }
        with self._storage_lock:
            row = self._collection_tasks[admission.task_id]
            row.update(state=states[outcome], outcome=outcome, fact_count=fact_count)

    def _invalidate(self) -> None:
        with self._lock:
            self._state = "RELEASED"
            self._collection_site.closed.set()


def _pin_collection_indexes(root, site, held, forbidden):
    """Keep original writable Tasks/History object identities during capture."""
    paths = tuple(site.directory / f"{domain}.sqlite3" for domain in ("tasks", "history"))
    present = tuple(path.is_file() for path in paths)
    if present == (False, False):
        return None  # Explicit Raw-only fixture; no fabricated Tasks/History.
    if present != (True, True):
        raise PermissionError("Syslog collection Tasks/History pair incomplete")
    with site.transaction_guard():
        identities = []
        for path in paths:
            _no_live_journals(path)
            handle, identity = root.api.open_checked(path, held, directory=False, read_control=True, pinned_index=True)
            root.acl.check(handle, protected=False)
            file_id = bytes(identity.file_id).hex()
            if f"{int(identity.volume):016x}" != root.volume_id or file_id in {*forbidden, *identities}:
                raise PermissionError("Syslog collection index aliases a native object")
            _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))
            identities.append(file_id)
    return tuple(identities)


@contextmanager
def open_persistent_syslog_raw_run(approval: TrustedPersistentSyslogRawRun):
    """Pin the approved collector and create one fresh run; never resume an existing run.

    Normal callers drain ingress and explicitly close before releasing the
    lease. If preparation, persistence or closure fails, preserve all objects;
    no context exit implicitly publishes a successful stop.
    """
    if type(approval) is not TrustedPersistentSyslogRawRun:
        raise ValueError("explicit operator Syslog Raw run approval is required")
    enrollment = approval.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(approval.reservation) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise ValueError("Syslog Raw run root differs from independent enrollment")
        raw = site.directory / "raw"
        _, raw_id = _pin_raw_object(root, raw, held, directory=True)
        if raw_id != approval.raw_layer_id:
            raise ValueError("Syslog Raw layer differs from approved identity")
        identities = {root.file_id, raw_id, approval.reservation.guard_file_id}

        stream = raw / "syslog"
        try:
            stream.mkdir()
        except FileExistsError:
            pass  # Shared fixed container; native checks reject reparse and unapproved ACLs.
        _, stream_id = _pin_raw_object(root, stream, held, directory=True)
        if stream_id in identities:
            raise ValueError("Syslog container aliases an independently approved object")
        identities.add(stream_id)

        scope = approval.scope
        run = stream / f"run-{scope.run_id}-session-{scope.session_id}-stream-{scope.raw_stream_id}"
        run.mkdir()  # Never open or clean up someone else's pre-existing run.
        _, run_id = _pin_raw_object(root, run, held, directory=True)
        if run_id in identities:
            raise ValueError("Syslog run directory aliases a pinned object")
        identities.add(run_id)
        index_ids = _pin_collection_indexes(root, site, held, identities)
        if index_ids is not None:
            identities.update(index_ids)
        writer = _PersistentSyslogRawRun(approval, root, run, run_id, identities, site=site, index_ids=index_ids)
        try:
            yield writer
        finally:
            writer._invalidate()
