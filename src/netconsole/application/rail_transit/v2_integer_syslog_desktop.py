"""Formal Desktop owner for the integer V2 Syslog TCP/UDP ingress."""

from __future__ import annotations

from collections import deque
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
import hashlib
from heapq import nsmallest
import json
import sqlite3
from threading import Lock, RLock
from typing import Callable

from netconsole.application.rail_transit import v2_persistent_syslog_raw_run as raw_run
from netconsole.application.rail_transit.v2_persistent_syslog_history import (
    NATIVE_SYSLOG_FACTS_GROUP, PublishedSyslogFact, TrustedPersistentSyslogHistory,
    publish_closed_syslog_history, publish_closed_syslog_history_group, read_closed_syslog_history,
)
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import (
    ClosedSyslogRawRun, PersistedSyslogBatch, RetainedSyslogSegment, TrustedPersistentSyslogRawRun,
    open_persistent_syslog_raw_run,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, NativeSyslogRawFinalization, finish_collection_task, finish_native_syslog_observed_batch,
    read_collection_task, read_syslog_finalization_binding,
)

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import require_id
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt,
    IntegerSyslogEnvelope,
    IntegerSyslogIngress,
)
from netconsole.services.ground_unattended.integer_syslog_runtime import IntegerSyslogFactsRawApi
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

_REVISION_LENGTH = 64
# Historical Facts stay in SQLite. Current-run readback is an explicitly
# bounded diagnostic preview, never the full persisted History.
_READBACK_PREVIEW_LIMIT = 128
_FinalizationGroup = tuple[tuple[CollectionAdmission, RetainedSyslogSegment], ...]
_FactsGroup = tuple[tuple[PublishedSyslogFact, ...], ...]


def syslog_listener_revision(site_id: int, config: SyslogListenerConfig) -> str:
    """Return the revision used by the saved Static Syslog settings."""
    if type(config) is not SyslogListenerConfig:
        raise TypeError("saved Syslog settings must use SyslogListenerConfig")
    return hashlib.sha256(
        json.dumps(
            [str(require_id(site_id)), config.as_settings()],
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class NativeSyslogDesktopHandoff:
    """Host-only exact Raw approval and independently enrolled History identities.

    The host must retain each seal independently before the callback returns;
    listener admission alone does not supply this authority or evidence sink.
    """

    raw: TrustedPersistentSyslogRawRun
    static_file_id: str
    history_file_id: str
    retain: Callable[[PersistedSyslogBatch], None]
    retain_close: Callable[[ClosedSyslogRawRun, str, str], None] | None = None
    before_start: Callable[[], None] | None = None
    project_after_close: bool = False
    before_listen: Callable[[_ReadOnlySite], None] | None = None
    retain_fixed_history_index: bool = True
    verify_retained_close: Callable[[ClosedSyslogRawRun, _FinalizationGroup], None] | None = None

    def __post_init__(self) -> None:
        if type(self.raw) is not TrustedPersistentSyslogRawRun or not callable(self.retain):
            raise ValueError("independent Syslog run and seal receiver required")
        if self.retain_close is not None and not callable(self.retain_close):
            raise TypeError("invalid Syslog closed proof receiver")
        if self.before_start is not None and not callable(self.before_start):
            raise TypeError("invalid Syslog launch preflight")
        if self.before_listen is not None and not callable(self.before_listen):
            raise TypeError("invalid Syslog guarded listener preflight")
        if self.verify_retained_close is not None and not callable(self.verify_retained_close):
            raise TypeError("invalid Syslog retained close verifier")
        if type(self.project_after_close) is not bool or type(self.retain_fixed_history_index) is not bool:
            raise TypeError("invalid Syslog Facts projection or fixed History mode")
        ids = (self.static_file_id, self.history_file_id)
        if (
            any(type(x) is not str or len(x) != 32 or any(c not in "0123456789abcdef" for c in x)
                for x in ids)
            or len({*ids, self.raw.raw_layer_id, self.raw.reservation.guard_file_id,
                    self.raw.reservation.enrollment.approved_root_file_id}) != 5
        ):
            raise ValueError("independently enrolled Syslog store identities required")


_LIVE_RAW_PREVIEW_LIMIT = 32
_LIVE_RAW_PREVIEW_BYTES = 256


def _raw_preview_text(payload: bytes) -> str:
    # The display is not a parser or a replacement for exact Raw bytes.
    # Escape control/bidi characters visibly; use replacement for malformed
    # UTF-8 and never interpolate log text as markup.
    text = payload[:_LIVE_RAW_PREVIEW_BYTES].decode("utf-8", errors="replace")
    return "".join(char if char.isprintable() else (
        f"\\x{ord(char):02x}" if ord(char) <= 255 else f"\\u{ord(char):04x}"
    ) for char in text)


class _NativeRunHandoff:
    def __init__(self, approval: NativeSyslogDesktopHandoff):
        self.approval = approval
        self.resources = ExitStack()
        self.writer = None
        self.closed: ClosedSyslogRawRun | None = None
        self.used = False
        self.stop_failed = False
        self.release_uncertain = False
        self._collection_tasks: dict[int, raw_run._CollectionTaskState] = {}
        self._collection_entries = {}
        self._collection_index_ids = None
        self._facts_preview: deque[PublishedSyslogFact] = deque(maxlen=_READBACK_PREVIEW_LIMIT)
        self._facts_total = 0
        self._terminal_storage: dict[str, int | bool] = {}
        self._live_raw_lock = Lock()
        self._live_raw_preview: deque[dict[str, object]] = deque(maxlen=_LIVE_RAW_PREVIEW_LIMIT)
        self._live_raw_total = 0
        self._pending_promotion: tuple[_FinalizationGroup, _FactsGroup | None] | None = None

    def begin(self):
        if self.used:
            raise RuntimeError("native Syslog approval has already been consumed")
        self.used = True
        try:
            if self.approval.before_start is not None:
                self.approval.before_start()
            self.writer = self.resources.enter_context(open_persistent_syslog_raw_run(self.approval.raw))
            self._collection_index_ids = self.writer.collection_index_ids
            if self._collection_index_ids is not None and self._collection_index_ids[1] != self.approval.history_file_id:
                raise PermissionError("Syslog current History file differs from approved identity")
            if self.approval.before_listen is not None:
                with self.writer._collection_site.transaction_guard():
                    self.approval.before_listen(self.writer._collection_site)
        except BaseException:
            self.stop_failed = True
            self.release_uncertain = True
            self.resources.close()
            self.writer = None
            self.release_uncertain = False
            raise

    def admit(self, *, site_id, run_id):
        return self.writer.admit(site_id=site_id, run_id=run_id)

    def persist(self, envelope):
        return self.persist_batch((envelope,))[0]

    def persist_batch(self, envelopes):
        batch = self.writer.persist_batch(envelopes)
        self.approval.retain(batch)
        # Only independently retained, already verified Raw receipts may be
        # displayed. No disk scans, parsing, credentials, or extra I/O.
        # Build the bounded display outside the short status lock.
        rows = tuple({
            "sequence": str(envelope.sequence), "received_ns": str(envelope.received_ns),
            "transport": envelope.transport.value, "source_ip": envelope.source_ip,
            "source_port": envelope.source_port, "raw_byte_length": len(envelope.payload),
            "text_preview": _raw_preview_text(envelope.payload),
            "truncated": len(envelope.payload) > _LIVE_RAW_PREVIEW_BYTES,
        } for envelope in envelopes[-_LIVE_RAW_PREVIEW_LIMIT:])
        with self._live_raw_lock:
            self._live_raw_preview.extend(rows)
            self._live_raw_total += len(envelopes)
        return batch.receipts

    def finish(self, *, clean: bool):
        if self.writer is None:
            return
        entries = ()
        terminal_unconfirmed = False
        try:
            if clean:
                witness = self.writer.close()
                self._collection_tasks = self.writer.collection_task_states()
                entries = self.writer.collection_entries()
                if self.approval.retain_close is not None:
                    self.approval.retain_close(witness, self.approval.static_file_id, self.approval.history_file_id)
                self.closed = witness
            else:
                self.writer.abort_collection_tasks()
                self._collection_tasks = self.writer.collection_task_states()
                self.stop_failed = True
        except BaseException:
            try:
                self.writer.abort_collection_tasks()
                self._collection_tasks = self.writer.collection_task_states()
            except BaseException:
                # A later stop must retry the same admission with the original indexes held.
                terminal_unconfirmed = True
            self.stop_failed = True
            raise
        finally:
            self._terminal_storage = self.writer.storage_snapshot()
            if not terminal_unconfirmed:
                self.writer = None
                self.release_uncertain = True
                self.resources.close()
                self.release_uncertain = False
        if clean and self.closed is not None and self.approval.project_after_close and entries:
            try:
                for start in range(0,len(entries),NATIVE_SYSLOG_FACTS_GROUP):
                    group=entries[start:start+NATIVE_SYSLOG_FACTS_GROUP]
                    facts_group = None
                    # History is durable and independently cold-read before
                    # any Tasks OBSERVED promotion. Interruption still leaves
                    # a recoverable RAW_ONLY task with its committed Facts.
                    try:
                        if len(group)==1:
                            facts_group=(self.history(group[0][1],publish=True),)
                        else:
                            facts_group=publish_closed_syslog_history_group(tuple(
                                self._history_approval(segment) for _admission,segment in group
                            ))
                        if len(group)==1:
                            observed_times=(self._promote_collection_task(group[0][0],group[0][1],len(facts_group[0])),)
                        else:
                            observed_times=self._promote_collection_group(tuple(
                                (admission,segment,len(facts)) for (admission,segment),facts in zip(group,facts_group,strict=True)
                            ))
                    except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
                        # An earlier failure can leave subsequent groups without Facts.
                        # Only the final, fully published group can confirm this stop.
                        if (self.approval.verify_retained_close is not None and start + len(group) == len(entries)
                                and group[-1][1].slot.segment_id == self.closed.segments
                                and self._facts_total + sum(segment.seal.count for _, segment in group) == self.closed.records):
                            try:
                                if facts_group is None:
                                    # A failed publication call may have committed its Facts.
                                    self.approval.verify_retained_close(self.closed, group)
                                    facts_group = tuple(self.history(segment, publish=False) for _, segment in group)
                            except (OSError, sqlite3.OperationalError) as error:
                                # Windows reports sharing and lock conflicts as permission errors.
                                if (getattr(error, "winerror", None) in {32, 33}
                                        or not isinstance(error, (FileNotFoundError, PermissionError))):
                                    self._pending_promotion = (group, None)
                            except (RuntimeError, ValueError, sqlite3.DatabaseError):
                                pass
                            else:
                                if len(group) == len(facts_group) and all(
                                    len(facts) == segment.seal.count
                                    for (_, segment), facts in zip(group, facts_group, strict=True)
                                ):
                                    self._pending_promotion = (group, facts_group)
                        raise
                    self._record_promotion(group, facts_group, observed_times)
            except BaseException:
                self.stop_failed = True
                raise

    def retry_finalization(self) -> bool:
        pending = self._pending_promotion
        if pending is None or self.writer is not None or self.closed is None or self.release_uncertain:
            return False
        entries, expected_facts = pending
        verify = self.approval.verify_retained_close
        if verify is None:
            return False
        verify(self.closed, entries)
        facts_group = tuple(self.history(segment, publish=False) for _, segment in entries)
        if expected_facts is not None and facts_group != expected_facts:
            raise ValueError("Syslog retry Facts differ from the original committed group")
        observed_times = self._promote_collection_group(tuple(
            (admission, segment, len(facts)) for (admission, segment), facts in zip(entries, facts_group, strict=True)
        ), verify_retry=True)
        self._record_promotion(entries, facts_group, observed_times)
        self._pending_promotion = None
        self.stop_failed = False
        return True

    def _record_promotion(self, group, facts_group, observed_times):
        for (admission, segment), facts, observed in zip(group, facts_group, observed_times, strict=True):
            if self.approval.retain_fixed_history_index:
                self._collection_entries[admission.task_id] = (observed, admission, segment)
            self._facts_preview.extend(facts)
            self._facts_total += len(facts)
            self._collection_tasks[admission.task_id].update(state="COMPLETED", outcome="OBSERVED", fact_count=len(facts))

    @contextmanager
    def _held_promotion_site(self):
        raw = self.approval.raw
        if self._collection_index_ids is None:
            raise PermissionError("Syslog collection index was not pinned under actual writer")
        with (
            raw_run._reserve_persistent_v2_collector(raw.reservation, approved_static_file_id=self.approval.static_file_id) as site,
            raw_run.pin_persistent_windows_root(raw.reservation.enrollment.root) as root,
            ExitStack() as held,
        ):
            if (root.volume_id, root.file_id) != (raw.reservation.enrollment.approved_root_volume_id,
                                                  raw.reservation.enrollment.approved_root_file_id):
                raise PermissionError("Syslog root identity changed before task completion")
            with site.transaction_guard():
                if raw_run._pin_collection_indexes(root, site, held, {root.file_id, raw.reservation.guard_file_id,
                        raw.raw_layer_id, self.approval.static_file_id}) != self._collection_index_ids:
                    raise PermissionError("Syslog Tasks/History identities changed before completion")
                yield site

    def _promote_collection_group(self, entries, *, verify_retry=False):
        with self._held_promotion_site() as site:
            plans = tuple(
                NativeSyslogRawFinalization(admission,count,segment.seal.receipt_sha256,segment.slot.raw_file_id,
                    segment.slot.receipt_file_id,
                    f"syslog/run-{segment.slot.scope.run_id}-session-{segment.slot.scope.session_id}-stream-{segment.slot.scope.raw_stream_id}/{segment.slot.segment_id}.raw")
                for admission,segment,count in entries
            )
            if verify_retry:
                bindings = tuple(read_syslog_finalization_binding(
                    site, locator=plan.raw_locator, fact_count=plan.fact_count, receipt_sha256=plan.raw_receipt_sha256,
                ) for plan in plans)
                if any((binding.task_id, binding.session_id, binding.raw_file_id, binding.receipt_file_id) != (
                    plan.admission.task_id, plan.admission.session_id, plan.raw_file_id, plan.receipt_file_id,
                ) for plan, binding in zip(plans, bindings, strict=True)):
                    raise PermissionError("Syslog retry Tasks binding differs from retained segment")
                if all(binding.outcome == "OBSERVED" for binding in bindings):
                    # The initial transaction may have committed before its cold read failed.
                    return tuple(binding.observed_at_ns for binding in bindings)
            return finish_native_syslog_observed_batch(site, plans)

    def _promote_collection_task(self, admission, segment, fact_count: int) -> int:
        with self._held_promotion_site() as site:
            finish_collection_task(
                site, admission, outcome="OBSERVED", fact_count=fact_count,
                raw_receipt_sha256=segment.seal.receipt_sha256, raw_file_id=segment.slot.raw_file_id,
                receipt_file_id=segment.slot.receipt_file_id,
                raw_locator=f"syslog/run-{segment.slot.scope.run_id}-session-{segment.slot.scope.session_id}-stream-{segment.slot.scope.raw_stream_id}/{segment.slot.segment_id}.raw",
            )
            completed = read_collection_task(site, admission.task_id)
            if completed is None or completed.state != "COMPLETED" or completed.outcome != "OBSERVED" or completed.fact_count != fact_count or completed.completed_at_ns is None:
                raise ValueError("Syslog completed task cold readback unconfirmed")
            return completed.completed_at_ns

    def closed_collection_entries(self, *, task_id=None, after=0, before=None, limit=100, after_task_id=None):
        if self.closed is None or self.stop_failed or self._collection_index_ids is None:
            return None, ()
        if task_id is not None:
            row = self._collection_entries.get(task_id)
            return self._collection_index_ids[0], (() if row is None else (row,))
        cursor = None
        if after_task_id is not None:
            row = self._collection_entries.get(after_task_id)
            if row is None or row[0] != after:
                raise PermissionError("Syslog History cursor is not owned by this closed run")
            cursor = (after, after_task_id)
        rows = nsmallest(limit, (row for row in self._collection_entries.values()
                       if row[0] >= after and (before is None or row[0] < before)
                       and (cursor is None or (row[0], row[1].task_id) > cursor)),
                      key=lambda row: (row[0], row[1].task_id))
        return self._collection_index_ids[0], tuple(rows)

    def _history_approval(self, batch: PersistedSyslogBatch | RetainedSyslogSegment):
        raw = self.approval.raw
        if (
            self.closed is None or type(batch) not in {PersistedSyslogBatch, RetainedSyslogSegment}
            or (batch.slot.scope, batch.slot.reservation, batch.slot.settings_revision, batch.slot.raw_layer_id)
            != (raw.scope, raw.reservation, raw.settings_revision, raw.raw_layer_id)
        ):
            raise PermissionError("exact retained Syslog segment and clean stop evidence required")
        return TrustedPersistentSyslogHistory(
            batch.slot, batch.seal, self.closed, self.approval.static_file_id, self.approval.history_file_id,
        )

    def history(self, batch: PersistedSyslogBatch | RetainedSyslogSegment, *, publish: bool):
        project = publish_closed_syslog_history if publish else read_closed_syslog_history
        return project(self._history_approval(batch))

    def live_raw_preview(self):
        with self._live_raw_lock:
            rows = tuple(dict(row) for row in self._live_raw_preview)
            return {"items": rows, "total_count": self._live_raw_total,
                    "has_more": self._live_raw_total > len(rows),
                    "coverage": "LATEST_CONFIRMED_RAW_PREVIEW"}

    def storage_snapshot(self):
        writer = self.writer
        return writer.storage_snapshot() if writer is not None else dict(self._terminal_storage)

    def collection_tasks(self):
        if self.writer is not None:
            return self.writer.collection_tasks()
        return tuple(row.snapshot(task_id) for task_id,row in self._collection_tasks.items())

    def collection_tasks_preview(self):
        if self.writer is not None:
            return self.writer.collection_tasks_preview()
        return raw_run.collection_task_preview(self._collection_tasks)

    def readback_summary(self):
        return tuple(asdict(item) for item in self._facts_preview), self._facts_total

    def readback(self):
        return self.readback_summary()[0]

    @property
    def confirmed_fact_count(self):
        return self._facts_total


@dataclass(frozen=True, slots=True)
class TrustedIntegerSyslogDesktopApproval:
    """Host-created approval; no renderer request or filesystem path is accepted."""

    site_id: int
    run_id: int
    saved_listener: SyslogListenerConfig
    saved_revision: str
    durable: IntegerSyslogFactsRawApi | NativeSyslogDesktopHandoff

    def __post_init__(self) -> None:
        site_id = require_id(self.site_id)
        require_id(self.run_id)
        if type(self.saved_listener) is not SyslogListenerConfig:
            raise ValueError("explicit saved Syslog listener settings are required")
        if (
            type(self.saved_revision) is not str
            or len(self.saved_revision) != _REVISION_LENGTH
            or any(char not in "0123456789abcdef" for char in self.saved_revision)
            or self.saved_revision != syslog_listener_revision(site_id, self.saved_listener)
        ):
            raise ValueError("Syslog settings revision is not the saved host approval")
        if type(self.durable) is NativeSyslogDesktopHandoff:
            raw = self.durable.raw
            if (raw.scope.site_id, raw.scope.run_id, raw.settings_revision) != (
                site_id, self.run_id, self.saved_revision,
            ):
                raise ValueError("native Syslog handoff differs from independently approved listener scope")
        elif not all(
            callable(getattr(self.durable, name, None))
            for name in ("admit", "persist", "project", "replay_facts", "read_facts")
        ):
            raise TypeError("Desktop Syslog requires one approved Raw/Facts owner")


class IntegerSyslogDesktopRuntime:
    """Bounded TCP/UDP runtime over one approved Raw/Facts owner.

    The shared ingress intentionally keeps its configured bind method private
    to TEST validation. This adapter supplies the Desktop approval boundary
    without widening the TEST service API.
    """

    def __init__(self, approval: TrustedIntegerSyslogDesktopApproval) -> None:
        if runtime_mode() is not RuntimeMode.DESKTOP:
            raise ValueError("formal integer Syslog requires RuntimeMode.DESKTOP")
        if type(approval) is not TrustedIntegerSyslogDesktopApproval:
            raise ValueError("formal integer Syslog host approval is required")
        self._approval = approval
        self._lock = RLock()
        self._shutdown_resources_released = False
        self._previous_stop_failure: dict[str, int | str] | None = None
        self._native = (
            _NativeRunHandoff(approval.durable) if type(approval.durable) is NativeSyslogDesktopHandoff else None
        )
        self._ingress = IntegerSyslogIngress(
            site_id=approval.site_id,
            run_id=approval.run_id,
            durable=self._native if self._native is not None else approval.durable,
            publish=self._project_fact,
        )

    @property
    def state(self):
        if self._native is not None and self._native.stop_failed:
            return "UNAVAILABLE"
        return self._ingress.state

    @property
    def address(self):
        return self._ingress.address

    @property
    def tcp_address(self):
        return self._ingress.tcp_address

    @property
    def udp_address(self):
        return self._ingress.udp_address

    @property
    def bind_errors(self):
        return self._ingress.bind_errors

    @property
    def receive_errors(self):
        return self._ingress.receive_errors

    def retry_missing_listener(self) -> bool:
        with self._lock:
            if self._native is None or self._native.writer is None or self._native.stop_failed:
                raise RuntimeError("native Syslog run unavailable")
            return self._ingress.retry_missing_listener(self._approval.saved_listener)

    @property
    def saved_listener(self) -> SyslogListenerConfig:
        """The immutable listener configuration supplied by the Host grant."""
        return self._approval.saved_listener

    @property
    def saved_revision(self) -> str:
        return self._approval.saved_revision

    @property
    def loss_snapshot(self) -> dict[str, int | str]:
        loss = self._ingress.loss_snapshot()
        if self._native is not None and self._native.stop_failed:
            loss.setdefault("failure_code", "RAW_STOP_UNCONFIRMED")
        return loss

    @property
    def traffic_snapshot(self):
        return self._ingress.traffic_snapshot()

    @property
    def storage_snapshot(self) -> dict[str, int | bool]:
        return self._native.storage_snapshot() if self._native is not None else {}

    def start(self) -> tuple[str, int]:
        with self._lock:
            self._shutdown_resources_released = False
            if self._native is None:
                self._approval.durable.replay_facts()
            else:
                self._native.begin()
                try:
                    return self._ingress._start_listeners(self._approval.saved_listener)
                except BaseException:
                    self._native.stop_failed = True
                    if self._ingress.stop():
                        self._native.finish(clean=False)
                    raise
            # shortcut: reuse the shared bounded ingress until it exposes a
            # public Desktop-configured start; the approval remains the only
            # source of listener settings.
            try:
                return self._ingress._start_listeners(self._approval.saved_listener)
            except BaseException:
                try:
                    self._shutdown_resources_released = self._ingress.stop(timeout=2.0)
                except BaseException:
                    self._shutdown_resources_released = False
                if self._shutdown_resources_released:
                    loss = self._ingress.loss_snapshot()
                    if loss.get("failure_code"):
                        self._previous_stop_failure = loss
                raise

    def stop(self, *, timeout: float = 2.0) -> bool:
        with self._lock:
            drained = self._ingress.stop(timeout=timeout)
            if not drained:
                return False
            if self._native is None:
                self._shutdown_resources_released = True
                # A stopped listener cannot confirm persistence or publication.
                loss = self._ingress.loss_snapshot()
                if loss.get("failure_code"):
                    self._previous_stop_failure = loss
                    return False
                return True
            if self._shutdown_resources_released and self._native.stop_failed:
                return self._native.retry_finalization()
            clean = not self._native.stop_failed and not self._ingress.loss_snapshot().get("failure_code")
            active = self._native.writer is not None
            try:
                self._native.finish(clean=clean)
            finally:
                # Failure to publish a clean end witness is not proof of
                # active ingress; release still requires confirmed handle close.
                self._shutdown_resources_released = (
                    self._native.writer is None and not self._native.release_uncertain
                )
            return self._shutdown_resources_released and (
                clean if active else not self._native.used or (clean and self._native.closed is not None)
            )

    @property
    def shutdown_resources_released(self) -> bool:
        """Positive resource-release evidence, distinct from a clean Raw seal."""
        return self._shutdown_resources_released

    @property
    def exact_finalization_retry_available(self) -> bool:
        with self._lock:
            native = self._native
            return (self._shutdown_resources_released and native is not None and native.stop_failed
                    and native._pending_promotion is not None)

    def desktop_stop_status(self) -> dict[str, object]:
        """Current release and same-owner recovery for the typed Raw/Facts adapter."""
        with self._lock:
            if self._native is not None:
                return {}
            failure = self._ingress.loss_snapshot().get("failure_code")
            return {
                "resources_released": self._shutdown_resources_released,
                "restart_available": self._shutdown_resources_released and self._can_resume(failure),
                **({"previous_stop_failure": dict(self._previous_stop_failure)} if self._previous_stop_failure else {}),
            }

    def _can_resume(self, failure: int | str | None) -> bool:
        return not failure or (
            failure in {"DURABILITY_UNCONFIRMED", "PUBLICATION_FAILED"}
            and callable(getattr(self._approval.durable, "next_sequence", None))
        )

    def request_shutdown(self) -> None:
        self._ingress.request_shutdown()

    def reopen(self) -> tuple[str, int]:
        with self._lock:
            if self._native is not None:
                # The current product route calls reopen for its initial start.
                # Never reuse a native run or its exclusively allocated files.
                return self.start()
            self.stop()
            if not self._shutdown_resources_released:
                raise RuntimeError("integer Syslog Desktop drain is unconfirmed")
            if not self._can_resume(self._ingress.loss_snapshot().get("failure_code")):
                raise RuntimeError("integer Syslog Desktop durable resume is unconfirmed")
            return self.start()

    def readback_summary(self) -> tuple[tuple[dict[str, object], ...], int]:
        with self._lock:
            if self._native is not None:
                if not self._native.approval.project_after_close:
                    raise RuntimeError("native History requires independently retained segment evidence")
                return self._native.readback_summary()
            rows = tuple(dict(item) for item in self._approval.durable.read_facts())
            return rows, len(rows)

    def readback(self) -> tuple[dict[str, object], ...]:
        return self.readback_summary()[0]

    @property
    def confirmed_fact_count(self):
        return self._native.confirmed_fact_count if self._native is not None else len(self.readback())

    def collection_tasks(self) -> tuple[dict[str, object], ...]:
        with self._lock:
            if self._native is None:
                return ()
            return tuple(dict(item) for item in self._native.collection_tasks())

    def live_raw_preview(self):
        native = self._native
        return native.live_raw_preview() if native is not None else None

    def collection_tasks_preview(self):
        with self._lock:
            return self._native.collection_tasks_preview() if self._native is not None else ((), 0)

    def closed_collection_entries(self, **selection):
        with self._lock:
            return self._native.closed_collection_entries(**selection) if self._native is not None else (None, ())

    def closed_raw_witness(self) -> ClosedSyslogRawRun | None:
        """Exact successful stop witness for the host to retain, separate from renderer status."""
        with self._lock:
            return self._native.closed if self._native is not None else None

    def closed_history_segment(
        self, batch: PersistedSyslogBatch | RetainedSyslogSegment, *, publish: bool = False,
    ) -> tuple[PublishedSyslogFact, ...]:
        """Host-only bounded projection/readback for one independently retained segment."""
        with self._lock:
            if self._native is None:
                raise PermissionError("native Syslog handoff unavailable")
            return self._native.history(batch, publish=publish)

    def _project_fact(
        self,
        envelope: IntegerSyslogEnvelope,
        receipt: IntegerSyslogDurableReceipt,
    ) -> None:
        if self._native is None:
            self._approval.durable.project(envelope, receipt)
        # Native Facts projection is only supported after the drained Raw lease closes.


__all__ = [
    "IntegerSyslogDesktopRuntime",
    "NativeSyslogDesktopHandoff",
    "TrustedIntegerSyslogDesktopApproval",
    "syslog_listener_revision",
]
