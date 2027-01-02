"""Ordinary authenticated product Syslog over the existing rolling Raw owner."""
from contextlib import ExitStack
from dataclasses import replace
from heapq import heappush, heapreplace
import os
import re
import sqlite3
from threading import Event, RLock

from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    IntegerSyslogDesktopRuntime, TrustedIntegerSyslogDesktopApproval, syslog_listener_revision,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import TrustedPersistentSyslogRawRun
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_runtime_heartbeat import _write_proof
from netconsole.backend.v2_product_syslog_evidence import ProtectedSyslogSegmentEvidence
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_syslog_facts import (
    read_native_syslog_high_water, read_native_syslog_listener_settings, require_unused_native_syslog_scope,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogBindUnavailable, IntegerSyslogRawAdmission,
)
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig


_ABANDONED_RUN_BUDGET = 4


def _listener(site):
    address, port, tcp, udp = read_native_syslog_listener_settings(site)
    return SyslogListenerConfig(address, port, tcp, udp)


class ProductRuntimeSyslog:
    """One site-level TCP+UDP owner, each explicit start creates a new run.

    GET/status never allocates a run or binds any socket. Saving config
    requires stopped-site native guard and the current revision. The mature
    GUI may stop/drain, save, then explicitly start a fresh run.
    """

    def __init__(self, runtime):
        from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
        if type(runtime) is not ProductRuntimeAdmission:
            raise PermissionError("ordinary Syslog requires trusted parent admission")
        self._runtime = runtime
        self._lock = RLock()
        self._stopping = Event()
        self._owner = None
        self._held = None
        self._run = None
        self._finalization_recovery = {"state":"NOT_CHECKED", "promoted_segments":0}
        with runtime.hold_site() as (site, _, __):
            with site.transaction_guard():
                self._config = _listener(site)

    def refresh_idle_config(self):
        with self._lock:
            if self._held is None:
                with self._runtime.hold_site() as (site, _, __):
                    with site.transaction_guard():
                        self._config = _listener(site)

    @property
    def state(self):
        return self._owner.state if self._owner is not None else "READY"

    @property
    def address(self):
        return self._owner.address if self._owner is not None else None

    @property
    def tcp_address(self):
        return self._owner.tcp_address if self._owner is not None else None

    @property
    def udp_address(self):
        return self._owner.udp_address if self._owner is not None else None

    @property
    def bind_errors(self):
        return self._owner.bind_errors if self._owner is not None else {}

    @property
    def receive_errors(self):
        return self._owner.receive_errors if self._owner is not None else {}

    def _require_capture_budget(self):
        from netconsole.backend.v2_persistent_collection_admission import catalog_disk_resource_status
        if catalog_disk_resource_status(self._runtime.enrollment.root)["action"] in {"STOP_CAPTURE", "HOLD_NEW_CAPTURE"}:
            raise RuntimeError("new Syslog capture paused by disk safety budget")

    def retry_missing_listener(self):
        with self._lock:
            if self._owner is None or self._held is None or self._stopping.is_set():
                raise RuntimeError("no live Syslog run")
            # Retain the existing runtime and collector ownership. The same
            # approved owner uses its original immutable listener settings.
            self._runtime._check_receipt()
            self._require_capture_budget()
            return self._owner.retry_missing_listener()

    @property
    def saved_listener(self):
        return self._config

    @property
    def saved_revision(self):
        return syslog_listener_revision(self._runtime.enrollment.site_id, self._config)

    @property
    def loss_snapshot(self):
        return self._owner.loss_snapshot if self._owner is not None else {}

    @property
    def finalization_recovery(self):
        return dict(self._finalization_recovery)

    @property
    def traffic_snapshot(self):
        return self._owner.traffic_snapshot if self._owner is not None else {}

    @property
    def storage_snapshot(self):
        return self._owner.storage_snapshot if self._owner is not None else {}

    @property
    def shutdown_resources_released(self):
        return self._held is None and (self._owner is None or self._owner.shutdown_resources_released)

    @property
    def exact_finalization_retry_available(self):
        with self._lock:
            return (self._held is None and self._owner is not None
                    and self._owner.exact_finalization_retry_available)

    @property
    def runtime_admission(self):
        return not self._stopping.is_set() and self._held is None and self._runtime.local_source_state() == "READY"

    @property
    def current_scope(self):
        return self._run.scope if self._run is not None else None

    def readback_summary(self):
        self._runtime._check_receipt()
        owner = self._owner
        return owner.readback_summary() if owner is not None else ((), 0)

    def readback(self):
        return self.readback_summary()[0]

    @property
    def confirmed_fact_count(self):
        owner = self._owner
        return owner.confirmed_fact_count if owner is not None else 0

    def collection_tasks(self):
        self._runtime._check_receipt()
        return self._owner.collection_tasks() if self._owner is not None else ()

    def live_raw_preview(self):
        owner = self._owner
        return owner.live_raw_preview() if owner is not None else {
            "items": (), "total_count": 0, "has_more": False,
            "coverage": "LATEST_CONFIRMED_RAW_PREVIEW",
        }

    def collection_tasks_preview(self):
        self._runtime._check_receipt()
        owner = self._owner
        return owner.collection_tasks_preview() if owner is not None else ((), 0)

    def save_config(self, config, expected_revision):
        # Do not stop another live or unresolved owner just because settings
        # were edited. GUI controls ordered stop, confirmation and fresh start.
        with self._lock:
            if self._held is not None or self._stopping.is_set():
                raise RuntimeError("Syslog must be stopped and drained before changing settings")
            runtime = self._runtime

            def save(site):
                # The Catalog writer holds the exclusive stopped-site lease
                # across revision validation, the write, and publication.
                old = _listener(site)
                if syslog_listener_revision(site.site_id, old) != expected_revision:
                    raise PermissionError("Syslog settings revision changed")
                if old != config:
                    if runtime.enrollment.primary_site_id is not None:
                        raise PermissionError("Syslog settings change requires a local Static successor proof")
                    site.set_syslog_settings(
                        bind_address=config.address, port=config.port,
                        tcp_enabled=config.tcp_enabled, udp_enabled=config.udp_enabled,
                    )

            with runtime.metadata_writer().open(runtime=runtime) as writer:
                writer.mutate(save)
            self._config = config
            return config

    def restart_with_config(self, config, expected_revision):
        """One explicit live port/config change, without reusing a closed run."""
        with self._lock:
            if (self._stopping.is_set() or self._held is None or self._owner is None
                    or self.state not in {"RUNNING", "PARTIAL"}
                    or expected_revision != self.saved_revision or config == self._config):
                raise RuntimeError("live Syslog configuration revision not confirmed")
            if self._runtime.enrollment.primary_site_id is not None:
                raise PermissionError("Syslog settings change requires a local Static successor proof")
            self._runtime._check_receipt()
            # The same owner lock also guards normal start/stop/config routes.
            # Never apply new settings until the old Raw and Facts are closed.
            try:
                if (self.stop() is not True or self._held is not None
                        or self.storage_snapshot.get("closed") is not True
                        or self.loss_snapshot.get("failure_code")):
                    return "DRAIN_UNCONFIRMED"
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                return "DRAIN_UNCONFIRMED"
            if self._stopping.is_set():
                return "STOPPED_INTERRUPTED"
            try:
                if self.save_config(config, expected_revision) != config:
                    return "SAVE_UNCONFIRMED"
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                return "SAVE_UNCONFIRMED"
            if self._stopping.is_set():
                return "SAVED_INTERRUPTED"
            try:
                if not self.runtime_admission:
                    return "START_UNCONFIRMED"
                # reopen is the existing new run allocation, source identity,
                # disk budget and approval path. It must not reuse old files.
                self.reopen()
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                return "START_UNCONFIRMED"
            if self._stopping.is_set():
                return "START_UNCONFIRMED"
            if self.state not in {"RUNNING", "PARTIAL"}:
                return "START_UNCONFIRMED"
            return "RESTARTED" if self.state == "RUNNING" else "RESTARTED_PARTIAL"

    def _prepare(self, *, before_unclosed=None):
        from netconsole.backend.v2_product_runtime_syslog_history import has_runtime_syslog_close_hint

        runtime, p = self._runtime, self._runtime.pins
        with runtime.hold_site() as (site, root, held), runtime.hold_local_source(site) as identity, hold_profile(runtime) as (control, _, local, profile_id):
            if identity != local or profile_id != runtime._local_profile_id:
                raise PermissionError("Syslog current local source provenance changed")
            with site.transaction_guard():
                config = _listener(site)
            revision = syslog_listener_revision(site.site_id, config)
            if config != self._config:
                raise PermissionError("saved Syslog listener changed; refresh current configuration")
            high = 0
            proof_pattern = re.compile(rf"syslog-runtime-site-{site.site_id}-run-([1-9][0-9]*)-allocated\.proof")
            # Every protected marker still participates in high-water
            # recovery. Stream names so a long-lived CONTROL directory does
            # not allocate a complete Path list before the first check.
            with os.scandir(control.canonical_root) as entries:
                for entry in entries:
                    match = proof_pattern.fullmatch(entry.name)
                    if match:
                        high = max(high, require_id(int(match[1])))
            unclosed = []
            more_runs = False
            raw_folder = site.directory / "raw" / "syslog"
            try:
                _pin_raw_object(root, raw_folder, held, directory=True)
            except FileNotFoundError:
                pass
            else:
                raw_pattern = re.compile(r"run-([1-9][0-9]*)-session-([1-9][0-9]*)-stream-([1-9][0-9]*)")
                with os.scandir(raw_folder) as entries:
                    for entry in entries:
                        match = raw_pattern.fullmatch(entry.name)
                        if match:
                            ids=tuple(require_id(int(value)) for value in match.groups())
                            high = max(high,*ids)
                            # The page cursor never limits allocation high-water discovery.
                            if before_unclosed is not None and ids[0] >= before_unclosed:
                                continue
                            # The Raw marker is flushed before the Task batch
                            # and independent stop proof. With only that marker,
                            # this run still needs abandoned-run reconciliation.
                            # Recovery verifies the exact allocation, proof and
                            # Task before any update under the exclusive lease.
                            if ids[0] == ids[1] == ids[2] and (
                                not os.path.lexists(os.path.join(entry.path, "run.closed"))
                                or not has_runtime_syslog_close_hint(runtime, control, site, ids[0])
                            ):
                                if len(unclosed) < _ABANDONED_RUN_BUDGET:
                                    heappush(unclosed, ids[0])
                                else:
                                    more_runs = True
                                    if ids[0] > unclosed[0]:
                                        heapreplace(unclosed, ids[0])
            with site.transaction_guard():
                # In this History snapshot all three identity columns are
                # below the new ID. Keep the later checks on fresh views.
                run_id = require_id(max(high, read_native_syslog_high_water(site)) + 1)
            # The independent marker reserves all three integers; an interrupted
            # prepare never recycles them on subsequent starts or DATA restore.
            path = control.canonical_root / f"syslog-runtime-site-{site.site_id}-run-{run_id}-allocated.proof"
            receipt = runtime.static_receipt
            _write_proof(control, path, dict(kind="netconsole-v2-runtime-syslog-allocation", schema=2,
                         site_id=str(site.site_id), launch_id=runtime.launch_id, run_id=str(run_id),
                         source_id=str(identity.source_id), generation_id=str(identity.generation_id),
                         ready_marker_sha256=receipt.ready_marker_sha256,
                         static_snapshot_sha256=receipt.static_snapshot_sha256,
                         revision=revision), {control.file_id, profile_id, root.file_id, p.raw_layer_id,
                         p.reservation.guard_file_id, p.static_file_id, p.history_file_id, p.tasks_file_id, p.dynamic_file_id})
            raw = TrustedPersistentSyslogRawRun(p.reservation,
                IntegerSyslogRawAdmission(site.site_id, run_id, run_id, run_id), revision, p.raw_layer_id)
        evidence = ProtectedSyslogSegmentEvidence(raw, runtime._selection.location, runtime.launch_id, runtime_namespace=True)
        evidence.verify_binding(raw, runtime.launch_id)

        def preflight():
            with runtime.hold_site() as (site, _, __), runtime.hold_local_source(site) as current:
                with site.transaction_guard():
                    if current != identity or _listener(site) != config:
                        raise PermissionError("Syslog local source or saved listener changed")
                    require_unused_native_syslog_scope(site, run_id, run_id, run_id)
            evidence.verify_binding(raw, runtime.launch_id)
        def before_listen(site):
            # The actual Raw owner holds a same-runtime collector sublease.
            # The caller also holds the short transaction gate: listener
            # settings and native provenance cannot change during this check.
            if _listener(site) != config:
                raise PermissionError("saved Syslog listener changed before binding")
            require_unused_native_syslog_scope(site, run_id, run_id, run_id)
            with runtime.hold_local_source(site) as current:
                if current != identity:
                    raise PermissionError("Syslog local source changed before binding")
        def verify_retained_close(witness, group):
            runtime._check_receipt()
            if evidence.read_close(static_file_id=p.static_file_id, history_file_id=p.history_file_id) != witness:
                raise PermissionError("Syslog retry close proof differs from the original run")
            for admission, segment in group:
                if evidence.read_bound_segment(segment.slot.segment_id) != (segment, admission):
                    raise PermissionError("Syslog retry segment proof differs from the original Tasks binding")
        native = replace(evidence.make_handoff(runtime._receipt, static_file_id=p.static_file_id, history_file_id=p.history_file_id),
                         before_start=preflight, before_listen=before_listen, verify_retained_close=verify_retained_close)
        return raw, IntegerSyslogDesktopRuntime(TrustedIntegerSyslogDesktopApproval(
            runtime.enrollment.site_id, run_id, config, revision, native,
        )), tuple(sorted(unclosed, reverse=True)), more_runs

    def reopen(self, *, bind_before_start=None):
        with self._lock:
            if self._stopping.is_set() or self._held is not None:
                raise RuntimeError("Syslog prior run not confirmed stopped")
            self._require_capture_budget()
            from netconsole.backend.v2_product_runtime_syslog_history import (
                _read_recovery_checkpoint, _save_recovery_checkpoint,
                recover_latest_closed_syslog_finalization, recover_latest_unclosed_syslog_tasks,
                retain_syslog_bind_unavailable,
            )
            try:
                self._finalization_recovery = recover_latest_closed_syslog_finalization(
                    self._runtime)
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
                # New independently allocated capture can continue even if
                # prior historical finalization is blocked or lacks evidence.
                self._finalization_recovery = {"state":"UNCONFIRMED", "promoted_segments":0}
            try:
                before, scope, prior, _ = _read_recovery_checkpoint(self._runtime, abandoned=True)
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                before = scope = None
            raw, owner, unclosed, more_runs = self._prepare(before_unclosed=before)
            try:
                abandoned = recover_latest_unclosed_syslog_tasks(self._runtime, unclosed, more_runs or before is not None)
            except (OSError,RuntimeError,TypeError,ValueError,sqlite3.DatabaseError):
                abandoned={"abandoned_recovery_state":"UNCONFIRMED","abandoned_confirmed_segments":0,"abandoned_more_segments":True}
            else:
                if before is not None and not unclosed:
                    abandoned.update(abandoned_recovery_state="UNCONFIRMED", abandoned_more_segments=True)
                if scope is not None and (prior is not None or more_runs):
                    try:
                        # Rotate back to newer runs after the last bounded page.
                        _save_recovery_checkpoint(self._runtime, scope, prior, unclosed[-1] if more_runs else None, abandoned=True)
                    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                        abandoned.update(abandoned_recovery_state="UNCONFIRMED", abandoned_more_segments=True)
            self._finalization_recovery.update(abandoned)
            if bind_before_start is not None:
                bind_before_start(raw.scope.run_id)
            resources = ExitStack()
            try:
                resources.enter_context(self._runtime.hold_identity(verify_exit=False))
                # Keep the same approved site guard pinned from owner
                # admission through Raw close AND every subsequent Facts
                # promotion. The native writer releases its own sublease
                # before cold verification; a copier must not slip into
                # that interval even if this was the last live owner.
                resources.enter_context(self._runtime.hold_site())
                resources.enter_context(hold_profile(self._runtime))
                self._owner, self._run, self._held = owner, raw, resources
                if self._stopping.is_set():
                    owner.request_shutdown()
                    raise RuntimeError("Syslog shutdown requested")
                return owner.start()
            except BaseException as error:
                if self._owner is owner:
                    try:
                        owner.stop()
                        if (bind_before_start is not None and isinstance(error, IntegerSyslogBindUnavailable)
                                and owner.shutdown_resources_released and not owner.collection_tasks()):
                            retain_syslog_bind_unavailable(self._runtime, raw.scope)
                    finally:
                        if owner.shutdown_resources_released:
                            resources.close()
                            self._held = None
                else:
                    resources.close()
                raise

    def stop(self):
        with self._lock:
            if self._owner is None:
                return True
            if self._held is None:
                # Confirmed earlier resource release, but do not claim an
                # unsuccessful Raw close was an archived run.
                return self._owner.stop()
            try:
                return self._owner.stop()
            finally:
                if self._owner.shutdown_resources_released:
                    self._held.close()
                    self._held = None

    def close_run_ingress(self, scope):
        """Fence the current listener while keeping future explicit starts available."""
        with self._lock:
            if self._run is None or self._run.scope != scope or self._owner is None:
                raise PermissionError("Syslog run no longer owns the listener")
            self._owner.request_shutdown()

    def request_shutdown(self):
        self._stopping.set()
        if self._owner is not None:
            self._owner.request_shutdown()


def install_runtime_syslog_settings_route(app, *, application_for, binding, status_for):
    """Use the product Catalog's authenticated exact site/launch owner scope."""
    from fastapi import Body, HTTPException, Request, Response

    def parse_config_request(request, payload, *, restart=False):
        headers = {"Cache-Control": "no-store"}
        if sorted(key for key, _ in request.query_params.multi_items()) != ["launch_id", "site_id"]:
            raise HTTPException(400, "ordinary Syslog accepts only current site and launch", headers=headers)
        fields = {"address", "port", "tcp_enabled", "udp_enabled", "expected_revision"}
        if restart:
            fields.add("confirm_restart")
        if type(payload) is not dict or set(payload) != fields or (restart and payload["confirm_restart"] is not True):
            raise HTTPException(400, "explicit Syslog configuration and revision required", headers=headers)
        expected = payload["expected_revision"]
        if type(expected) is not str or re.fullmatch("[0-9a-f]{64}", expected) is None:
            raise HTTPException(400, "invalid Syslog settings revision", headers=headers)
        try:
            config = SyslogListenerConfig.from_settings({key:payload[key] for key in ("address","port","tcp_enabled","udp_enabled")})
        except (ValueError, TypeError):
            raise HTTPException(400, "invalid Syslog listener configuration", headers=headers) from None
        return config, expected

    @app.put("/api/v2/integer/syslog/config")
    def save_runtime_syslog_settings(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(...)):
        headers = {"Cache-Control": "no-store"}
        response.headers.update(headers)
        config, expected = parse_config_request(request, payload)
        with application_for(response, site_id, launch_id) as owner:
            if type(owner) is not ProductRuntimeSyslog:
                raise HTTPException(403, "ordinary runtime Syslog settings unavailable", headers=headers)
            try:
                saved = owner.save_config(config, expected)
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                raise HTTPException(409, "Syslog configuration stopped-state or revision not confirmed", headers=headers) from None
            return {**binding, "saved_listener": {**saved.as_settings(), "revision": owner.saved_revision}}

    @app.post("/api/v2/integer/syslog/config/restart")
    def restart_runtime_syslog_settings(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(...)):
        headers = {"Cache-Control": "no-store"}
        response.headers.update(headers)
        config, expected = parse_config_request(request, payload, restart=True)
        with application_for(response, site_id, launch_id) as owner:
            if type(owner) is not ProductRuntimeSyslog:
                raise HTTPException(403, "ordinary runtime Syslog settings unavailable", headers=headers)
            try:
                stage = owner.restart_with_config(config, expected)
                return {**status_for(owner), "restart_stage": stage}
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                raise HTTPException(409, "Syslog live configuration or status not confirmed", headers=headers) from None
