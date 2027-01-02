"""Authenticated product-only Heartbeat lifecycle under exact Catalog scope."""

from collections.abc import Callable
from concurrent.futures import Future, TimeoutError, CancelledError
from functools import partial
from time import monotonic, time_ns
import sqlite3
from threading import Event, RLock

from fastapi import Body, FastAPI, HTTPException, Request, Response

from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
from netconsole.backend.v2_product_heartbeat_approval import ProductHeartbeatFactory
from netconsole.backend.v2_persistent_collection_admission import (
    _QUEUE_START_SECONDS, _RAW_LIMIT, catalog_collection_job_id, wait_for_catalog_connection_capacity,
)
from netconsole.core.v2_collection_scheduler import ScheduleAdmission, CollectionPrelaunchResourceBlocked
from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_resident_probe_execution import ResidentProbeExecution

_PATH = "/api/v2/integer/heartbeat"
_NO_STORE = {"Cache-Control": "no-store"}
_ERRORS = (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError)
_IDENTITIES = ("run_id", "sequence", "site_id", "source_id", "generation_id", "device_id", "address_id")
_FIELDS = ("role", "received_at", "outcome", "rtt_ms", "timeout_ms")


class _HeartbeatProductOwner:
    """One explicit Host-approved application; never construct from status/GET."""

    def __init__(
        self, factory: ProductHeartbeatFactory | None, runtime=None, scheduler=None, *,
        lease_active=lambda: True,
    ):
        self._factory = factory if runtime is None else None
        self._runtime = runtime
        # Fixed Host grants and enrolled runtime owners share the Catalog
        # Scheduler.  A fixed grant has no runtime admission object, but its
        # approved slot still provides the exact device identity for the
        # scheduler ticket.
        self._scheduler = scheduler
        self._lease_active = lease_active
        self._scheduled = None
        self._lock = RLock()
        self._stopping = Event()
        self._application: IntegerHeartbeatDesktopApplication | None = None
        self._used = False

    def _cancel_scheduled(self):
        ticket=self._scheduled
        if ticket is not None:
            self._scheduler.cancel_owned(ticket[0],ticket[2])

    def request_shutdown(self):
        self._stopping.set()
        # Do not wait behind a start/stop HTTP handler before signalling stop.
        self._cancel_scheduled()
        owner = self._application
        if owner is not None:
            owner.request_shutdown()

    def close(self) -> bool:
        self.request_shutdown()
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._application is not None:
                try:
                    if self._application.stop() is not True or not self._application.drained:
                        return False
                except Exception:
                    # Never discard an owner with unresolved native ownership.
                    return False
        finally:
            self._lock.release()
        return self._wait_schedule_release()

    def require_current_read(self) -> None:
        # While admitted, the same protected grant is pinned by the native
        # owner. After drain, check the fixed grant again; cached rows are
        # neither a new run authority nor an unbounded prior History reader.
        application = self._application
        if application is None or application.drained:
            try:
                if self._runtime is not None:
                    self._runtime.require_current()
                else:
                    self._factory.require_current()
            except PermissionError:
                raise HTTPException(403, "operator Heartbeat approval required", headers=_NO_STORE) from None

    def status(self) -> dict:
        with self._lock:
            return self._status_locked()

    @property
    def unattended_state(self):
        if not self._lock.acquire(blocking=False):
            return "BUSY"
        try:
            return self._owner_state()
        finally:
            self._lock.release()

    def _owner_state(self):
        application = self._application
        state = "READY" if application is None else application.state
        return "FAILED" if self._used and state == "READY" else state

    def _status_locked(self) -> dict:
        application = self._application
        state = self._owner_state()
        drained = (application is None or application.drained) and self._scheduled is None
        ticket=self._scheduled
        if ticket is not None and self._scheduler.owns_parked_device(ticket[1],ticket[2]):
            state="DRAIN_UNCONFIRMED"
        selected = self._factory.slots[0] if self._runtime is not None and self._factory is not None else None
        return {
            **({"target": {"device_id": encode_id(selected.device_id), "address_id": encode_id(selected.address_id),
                           "role": selected.role, "address": selected.target,
                           "source_id": encode_id(selected.source_id),
                           "generation_id": encode_id(selected.generation_id)}} if selected is not None else {}),
            "run_id": encode_id(self._factory.run_id) if self._factory is not None else None, "state": state, "drained": drained,
            "drain_unconfirmed": not drained and state in {"FAILED", "DRAIN_UNCONFIRMED"},
            **({"runtime_selection_required": True, "runtime_admission": drained and self._runtime.local_source_state() == "READY"}
               if self._runtime is not None else {}),
        }

    def _schedule_release_after_native(self):
        with self._lock:
            ticket=self._scheduled
            if ticket is None:
                return True
            job,key,token,prior=ticket
            if self._scheduler.owns_job(job,token):
                return False
            if self._scheduler.owns_parked_device(key,token):
                owner=self._application
                if owner is None or owner is prior or not owner.drained:
                    return False
                if not self._scheduler.release_parked_device(key,token):
                    return False
            self._scheduled=None
            return True

    def _wait_schedule_release(self):
        deadline=monotonic()+2
        wake=Event()
        while not self._schedule_release_after_native():
            if monotonic()>=deadline:
                return False
            wake.wait(.02)
        return True

    def start(
        self, selection=None, *, connection_hold_stop: Event | None = None,
        resident_execution: ResidentProbeExecution | None = None,
    ) -> dict:
        start_native = self._start_native
        if resident_execution is not None:
            if self._runtime is None:
                raise ValueError("resident Heartbeat requires the enrolled runtime")
            start_native = partial(start_native, resident_execution=resident_execution)
        if self._scheduler is None:
            return start_native(selection)
        while True:
            try:
                return self._start_scheduled(
                    selection, start_native=start_native, connection_hold_stop=connection_hold_stop,
                )
            except CollectionPrelaunchResourceBlocked as blocked:
                if connection_hold_stop is None or not blocked.pressure.connection_limited:
                    raise HTTPException(503, str(blocked.admission), headers=_NO_STORE) from None
                if not wait_for_catalog_connection_capacity(
                    self._scheduler, connection_hold_stop,
                    lambda: self._lease_active() and not self._stopping.is_set(),
                ):
                    raise HTTPException(503, "Heartbeat owner is stopping", headers=_NO_STORE) from None

    def _start_scheduled(
        self, selection, *, start_native: Callable[..., dict], connection_hold_stop: Event | None,
    ) -> dict:
        def stopped():
            return self._stopping.is_set() or connection_hold_stop is not None and (
                connection_hold_stop.is_set() or not self._lease_active()
            )

        started=Future()
        dispatched = False
        with self._lock:
            if stopped():
                raise HTTPException(503,"Heartbeat owner is stopping",headers=_NO_STORE)
            if self._scheduled is not None or (self._application is not None and not self._application.drained):
                raise HTTPException(409,"Heartbeat prior window not drained",headers=_NO_STORE)
            if self._runtime is not None:
                site_id = self._runtime.enrollment.site_id
                device_id = selection[0]
            elif self._factory is not None:
                site_id = self._factory.site_id
                device_id = self._factory.device_id
            else:
                raise HTTPException(503, "Heartbeat target unavailable", headers=_NO_STORE)
            key=f"{site_id}:{device_id}"
            job=catalog_collection_job_id("HEARTBEAT",site_id,device_id)
            token=object()
            prior=self._application
            ticket=(job,key,token,prior)
            self._scheduled=ticket

            def dispatch(stop):
                nonlocal dispatched
                dispatched = True
                application=None
                try:
                    if stop.is_set() or stopped():
                        raise RuntimeError("Heartbeat stopped before dispatch")
                    result=start_native(selection, scheduled_stop=stop)
                    application=self._application
                    started.set_result(result)
                    deadline=monotonic()+45
                    while not application.drained:
                        if stop.is_set() or self._stopping.is_set() or monotonic()>=deadline:
                            application.request_shutdown()
                            application.stop()
                            break
                        stop.wait(.05)
                except Exception as error:
                    if not started.done():
                        started.set_exception(error)
                finally:
                    with self._lock:
                        if application is None and self._application is not prior:
                            application=self._application
                        if application is not None and not application.drained:
                            self._scheduler.park_device(key,token)

            try:
                admission,future=self._scheduler.submit(
                    job,key,dispatch,estimated_raw_bytes=_RAW_LIMIT,owner_token=token,
                    **({"raise_resource_blocked": True} if connection_hold_stop is not None else {}),
                )
            except CollectionPrelaunchResourceBlocked:
                self._scheduled=None
                raise
            except (OSError,RuntimeError,TypeError,ValueError):
                self._scheduled=None
                raise HTTPException(503,"Heartbeat scheduler unavailable",headers=_NO_STORE) from None
            if admission!=ScheduleAdmission.ACCEPTED or future is None:
                self._scheduled=None
                raise HTTPException(503,str(admission),headers=_NO_STORE)
            def complete(done):
                with self._lock:
                    if self._scheduled is ticket and not self._scheduler.owns_parked_device(key,token):
                        self._scheduled=None
                if not started.done():
                    try:
                        done.result()
                    except (CancelledError,CollectionPrelaunchResourceBlocked) as error:
                        started.set_exception(error)
                    except Exception as error:
                        started.set_exception(error)
                    else:
                        started.set_exception(RuntimeError("Heartbeat not dispatched"))
            future.add_done_callback(complete)
        try:
            try:
                return started.result(timeout=_QUEUE_START_SECONDS)
            except TimeoutError:
                if self._scheduler.cancel_pending(job,future):
                    raise RuntimeError("Heartbeat queue start deadline")
                return started.result()
        except HTTPException:
            raise
        except CollectionPrelaunchResourceBlocked:
            if connection_hold_stop is not None and not dispatched:
                raise
            raise HTTPException(503,"Heartbeat start unavailable",headers=_NO_STORE) from None
        except (CancelledError,*_ERRORS):
            raise HTTPException(503,"Heartbeat start unavailable",headers=_NO_STORE) from None

    def _start_native(
        self, selection=None, *, scheduled_stop: Event | None = None,
        resident_execution: ResidentProbeExecution | None = None,
    ) -> dict:
        if not self._lock.acquire(blocking=self._runtime is None or self._scheduler is not None):
            raise HTTPException(409, "Heartbeat command already in progress", headers=_NO_STORE)
        try:
            if self._stopping.is_set() or (scheduled_stop is not None and scheduled_stop.is_set()):
                raise HTTPException(503, "Heartbeat owner is stopping", headers=_NO_STORE)
            if self._runtime is None and self._used:
                raise HTTPException(409, "Heartbeat approval already used", headers=_NO_STORE)
            if self._runtime is not None and self._application is not None and not self._application.drained:
                raise HTTPException(409, "Heartbeat prior window not drained", headers=_NO_STORE)
            try:
                if self._runtime is not None:
                    from netconsole.backend.v2_persistent_collection_admission import catalog_disk_resource_status
                    from netconsole.backend.v2_product_runtime_heartbeat import prepare_runtime_heartbeat
                    if catalog_disk_resource_status(self._runtime.enrollment.root)["action"] in {"STOP_CAPTURE", "HOLD_NEW_CAPTURE"}:
                        raise RuntimeError("new Heartbeat capture paused by disk safety budget")
                    fresh = prepare_runtime_heartbeat(self._runtime, *selection)
                    if scheduled_stop is not None and scheduled_stop.is_set():
                        raise RuntimeError("Heartbeat stopped during window preparation")
                    self._factory = fresh
                    self._application = None
                application = (self._factory() if resident_execution is None
                               else self._factory(resident_execution=resident_execution))
                if type(application) is not IntegerHeartbeatDesktopApplication:
                    raise ValueError("invalid trusted Heartbeat host application")
                self._application = application
                self._used = True
                if self._stopping.is_set() or (scheduled_stop is not None and scheduled_stop.is_set()):
                    application.request_shutdown()
                    raise RuntimeError("Heartbeat owner is stopping")
                application.start()
            except PermissionError:
                raise HTTPException(403, "operator Heartbeat approval required", headers=_NO_STORE) from None
            except _ERRORS:
                raise HTTPException(503, "Heartbeat start unavailable", headers=_NO_STORE) from None
            return self.status()
        finally:
            self._lock.release()

    def stop(self) -> dict:
        self._cancel_scheduled()
        with self._lock:
            if self._application is not None:
                try:
                    if self._application.stop() is not True or not self._application.drained:
                        raise RuntimeError("Heartbeat drain unconfirmed")
                except _ERRORS:
                    raise HTTPException(503, "Heartbeat drain not confirmed", headers=_NO_STORE) from None
        if not self._wait_schedule_release():
            raise HTTPException(503,"Heartbeat scheduler drain not confirmed",headers=_NO_STORE)
        return self.status()

    def stop_exact_run(self,run_id):
        """Stop the current window only, never a sample or a queued replacement."""
        with self._lock:
            ticket=self._scheduled
            if (self._runtime is None or self._factory is None or self._factory.run_id!=run_id
                    or self._application is None or (ticket is not None and self._application is ticket[3])):
                raise PermissionError("exact current Heartbeat window required")
            application=self._application
            if ticket is not None:
                self._scheduler.cancel_owned(ticket[0],ticket[2])
            if not application.drained:
                try:
                    application.request_shutdown()
                    application.stop()
                except _ERRORS:
                    pass
            drained=application.drained
        if drained:
            drained=self._wait_schedule_release()
        return {"run_id":encode_id(run_id),"drain":"DRAINED" if drained else "DRAIN_PENDING",
                "native_state":application.state}

    def readback(self) -> list[dict]:
        application = self._application
        if application is None:
            return []
        try:
            facts = application.readback()
            result = []
            for row in facts:
                if row["run_id"] != self._factory.run_id:
                    raise ValueError("Heartbeat result differs from approved run")
                # Only verified business Facts cross this interface; not Raw,
                # evidence digest, Native file identities or the approved grant.
                result.append({
                    **{name: encode_id(row[name]) for name in _IDENTITIES},
                    "probe_sequence": encode_id(row["probe_sequence"]) if row["probe_sequence"] != 0 else 0,
                    **{name: row[name] for name in _FIELDS},
                })
            return result
        except (*_ERRORS, KeyError):
            raise HTTPException(503, "Heartbeat readback unavailable", headers=_NO_STORE) from None

    def readback_snapshot(self):
        with self._lock:
            run_id = self._status_locked()["run_id"]
            if run_id is None:
                raise HTTPException(409, "Heartbeat window not admitted", headers=_NO_STORE)
            return run_id, self.readback()

    def run_snapshot(self):
        if not self._lock.acquire(blocking=False):
            return None
        try:
            if self._factory is None:
                return None
            snapshot={"run_id":encode_id(self._factory.run_id),**self.task_snapshot()}
            if self._runtime is not None and self._application is not None:
                target=self._factory.slots[0]
                snapshot.update(individual_stop_available=not self._application.drained or (self._scheduled is not None and self._application is not self._scheduled[3]),
                    target={"address":target.target,"role":target.role})
            return snapshot
        finally:
            self._lock.release()

    def task_snapshot(self) -> dict:
        application = self._application
        if application is None:
            return {"status": "NOT_STARTED", "tasks": []}
        try:
            tasks = application.collection_tasks()
            return {
                "status": "READ",
                "tasks": [
                    {**row, "task_id": encode_id(row["task_id"]), "session_id": encode_id(row["session_id"])}
                    for row in tasks
                ],
            }
        except (OSError, RuntimeError, TypeError, ValueError, KeyError, sqlite3.DatabaseError):
            return {"status": "UNAVAILABLE", "tasks": []}


def install_persistent_heartbeat_routes(
    app: FastAPI, enrollment: TrustedV2CatalogEnrollment, launch_id: str, *,
    lease_active: Callable[[], bool], factory: ProductHeartbeatFactory | None, runtime_admission=None, start_available=lambda: True, scheduler=None,
    acquire_start=lambda: True, release_start=lambda: None,
    acquire_stop=lambda: True, release_stop=lambda: None, launch_stopping=lambda: False,
) -> _HeartbeatProductOwner:
    if factory is not None and (
        type(factory) is not ProductHeartbeatFactory or not factory.matches(enrollment, launch_id)
    ):
        raise ValueError("Heartbeat factory differs from exact product Catalog lease")
    if runtime_admission is not None:
        from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
        if type(runtime_admission) is not ProductRuntimeAdmission or not runtime_admission.matches(enrollment, launch_id):
            raise ValueError("Heartbeat runtime differs from exact product Catalog lease")
    owner = _HeartbeatProductOwner(factory, runtime_admission, scheduler, lease_active=lease_active)
    binding = {
        "model": "netconsole-v2-integer", "site_id": encode_id(enrollment.site_id),
        "schema_version": 1, "launch_id": launch_id,
    }

    def require_scope(request: Request, response: Response, site_id: str, requested_launch: str):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(enrollment.site_id) or requested_launch != launch_id:
            raise HTTPException(409, "persistent V2 Heartbeat scope changed", headers=_NO_STORE)
        if sorted(key for key, _value in request.query_params.multi_items()) != ["launch_id", "site_id"]:
            raise HTTPException(400, "Heartbeat accepts only the current site and launch", headers=_NO_STORE)
        if request.method == "POST" and (runtime_admission is None or request.url.path.endswith("/stop")) and (
            request.headers.get("content-length") not in (None, "0") or "transfer-encoding" in request.headers
        ):
            raise HTTPException(400, "Heartbeat start and stop accept no payload", headers=_NO_STORE)
        if factory is None and runtime_admission is None:
            raise HTTPException(403, "operator Heartbeat approval required", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)

    @app.get(f"{_PATH}/status")
    def status(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        owner.require_current_read()
        return {**binding, **owner.status()}

    @app.post(f"{_PATH}/start", status_code=202)
    def start(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(None)) -> dict:
        require_scope(request, response, site_id, launch_id)
        if launch_stopping():
            raise HTTPException(503,"Heartbeat launch is stopping",headers=_NO_STORE)
        if not start_available():
            raise HTTPException(409,"Heartbeat batch owner already active",headers=_NO_STORE)
        selection = None
        if runtime_admission is not None:
            if type(payload) is not dict or set(payload) != {"device_id", "address_id"}:
                raise HTTPException(400, "Heartbeat requires selected device and address", headers=_NO_STORE)
            try:
                supplied = tuple(payload[key] for key in ("device_id", "address_id"))
                if any(type(value) is not str or len(value) > 19 or not value.isascii() or not value.isdecimal()
                       or value.startswith("0") for value in supplied):
                    raise ValueError("noncanonical target")
                selection = tuple(require_id(int(value)) for value in supplied)
            except (ValueError, TypeError):
                raise HTTPException(400, "invalid Heartbeat target", headers=_NO_STORE) from None
        if not acquire_start():
            raise HTTPException(503 if launch_stopping() else 409,"Heartbeat request already admitted or stopping",headers=_NO_STORE)
        try:
            return {**binding, **owner.start(selection)}
        finally:
            release_start()

    @app.get(f"{_PATH}/readback")
    def readback(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        owner.require_current_read()
        run_id, rows = owner.readback_snapshot()
        return {**binding, "run_id": run_id, "readback": rows, "count": len(rows)}

    @app.get(f"{_PATH}/facts")
    def facts(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        owner.require_current_read()
        run_id, rows = owner.readback_snapshot()
        return {**binding, "run_id": run_id, "facts": rows, "count": len(rows)}

    @app.post(f"{_PATH}/current")
    def current(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(...)) -> dict:
        require_scope(request, response, site_id, launch_id)
        owner.require_current_read()
        if runtime_admission is None or type(payload) is not dict or set(payload) != {"targets"}:
            raise HTTPException(403, "Heartbeat Current requires its enrolled runtime reader", headers=_NO_STORE)
        rows = payload["targets"]
        if type(rows) is not list or not 1 <= len(rows) <= 256:
            raise HTTPException(400, "invalid Heartbeat Current target selection", headers=_NO_STORE)
        targets = []
        for row in rows:
            if type(row) is not dict or set(row) != {"device_id", "address_id", "role", "source_id", "generation_id"}:
                raise HTTPException(400, "invalid Heartbeat Current target", headers=_NO_STORE)
            ids = tuple(row[key] for key in ("device_id", "address_id", "source_id", "generation_id"))
            if any(type(value) is not str or not value.isascii() or not value.isdecimal()
                   or value.startswith("0") or len(value) > 19 for value in ids) or row["role"] not in ("PRIMARY", "BACKUP"):
                raise HTTPException(400, "invalid Heartbeat Current target", headers=_NO_STORE)
            try:
                targets.append((*(require_id(int(value)) for value in ids[:2]), row["role"],
                                *(require_id(int(value)) for value in ids[2:])))
            except (ValueError, TypeError):
                raise HTTPException(400, "invalid Heartbeat Current target", headers=_NO_STORE) from None
        try:
            with runtime_admission.hold_site() as (site, _root, _held):
                from netconsole.repositories.v2_persistent_heartbeat_facts import (
                    read_native_heartbeat_current,
                )
                current_rows = read_native_heartbeat_current(site, tuple(targets))
            from netconsole.backend.v2_product_runtime_heartbeat import _PERIOD_MS

            now_ms = time_ns() // 1_000_000
            for row in current_rows:
                for key in ("device_id", "address_id", "source_id", "generation_id", "run_id", "sequence"):
                    if key in row:
                        row[key] = encode_id(row[key])
                if row["status"] != "UNKNOWN":
                    if row["probe_sequence"] != 0:
                        row["probe_sequence"] = encode_id(row["probe_sequence"])
                    age_ms = now_ms - history_epoch_millis(row["received_at"])
                    # Use the Heartbeat freshness policy against the native probe cadence.
                    ttl_ms = max(5_000, 3 * _PERIOD_MS + row["timeout_ms"])
                    row["fresh_for_ms"] = max(0, ttl_ms - age_ms) if age_ms >= 0 else None
        except PermissionError:
            raise HTTPException(403, "Heartbeat Current target is outside the enrolled runtime", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
            raise HTTPException(503, "Heartbeat Current is temporarily unavailable", headers=_NO_STORE) from None
        return {**binding, "current": current_rows, "count": len(current_rows)}

    @app.post(f"{_PATH}/stop")
    def stop(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        if not acquire_stop():
            raise HTTPException(409,"Heartbeat belongs to unattended capture or an existing stop; use the current task or unattended workspace",headers=_NO_STORE)
        try:
            return {**binding, **owner.stop()}
        finally:
            release_stop()

    return owner
