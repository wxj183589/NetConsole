"""Authenticated product-only Heartbeat lifecycle under exact Catalog scope."""

from collections.abc import Callable
import sqlite3
from threading import Event, RLock

from fastapi import Body, FastAPI, HTTPException, Request, Response

from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
from netconsole.backend.v2_product_heartbeat_approval import ProductHeartbeatFactory
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment

_PATH = "/api/v2/integer/heartbeat"
_NO_STORE = {"Cache-Control": "no-store"}
_ERRORS = (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError)
_IDENTITIES = ("run_id", "sequence", "site_id", "source_id", "generation_id", "device_id", "address_id")
_FIELDS = ("role", "received_at", "outcome", "rtt_ms", "timeout_ms")


class _HeartbeatProductOwner:
    """One explicit Host-approved application; never construct from status/GET."""

    def __init__(self, factory: ProductHeartbeatFactory | None, runtime=None):
        self._factory = factory if runtime is None else None
        self._runtime = runtime
        self._lock = RLock()
        self._stopping = Event()
        self._application: IntegerHeartbeatDesktopApplication | None = None
        self._used = False

    def request_shutdown(self):
        self._stopping.set()
        # Do not wait behind a start/stop HTTP handler before signalling stop.
        owner = self._application
        if owner is not None:
            owner.request_shutdown()

    def close(self) -> bool:
        self.request_shutdown()
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._application is None:
                return True
            try:
                return self._application.stop() is True and self._application.drained
            except Exception:
                # Never discard an owner with unresolved native ownership.
                return False
        finally:
            self._lock.release()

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
        drained = True if application is None else application.drained
        selected = self._factory.slots[0] if self._runtime is not None and self._factory is not None else None
        return {
            **({"target": {"device_id": encode_id(selected.device_id), "address_id": encode_id(selected.address_id),
                           "role": selected.role, "address": selected.target}} if selected is not None else {}),
            "run_id": encode_id(self._factory.run_id) if self._factory is not None else None, "state": state, "drained": drained,
            "drain_unconfirmed": not drained and state in {"FAILED", "DRAIN_UNCONFIRMED"},
            **({"runtime_selection_required": True, "runtime_admission": drained and self._runtime.local_source_state() == "READY"}
               if self._runtime is not None else {}),
        }

    def start(self, selection=None) -> dict:
        if not self._lock.acquire(blocking=self._runtime is None):
            raise HTTPException(409, "Heartbeat command already in progress", headers=_NO_STORE)
        try:
            if self._stopping.is_set():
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
                    self._factory = fresh
                    self._application = None
                application = self._factory()
                if type(application) is not IntegerHeartbeatDesktopApplication:
                    raise ValueError("invalid trusted Heartbeat host application")
                self._application = application
                self._used = True
                if self._stopping.is_set():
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
        with self._lock:
            if self._application is not None:
                try:
                    if self._application.stop() is not True or not self._application.drained:
                        raise RuntimeError("Heartbeat drain unconfirmed")
                except _ERRORS:
                    raise HTTPException(503, "Heartbeat drain not confirmed", headers=_NO_STORE) from None
            return self.status()

    def stop_exact_run(self,run_id):
        """A Heartbeat window is the native owner; its individual sample
        tasks are immutable evidence, not separately stoppable processes."""
        with self._lock:
            if self._runtime is None or self._factory is None or self._factory.run_id!=run_id or self._application is None:
                raise PermissionError("exact current Heartbeat window required")
            application=self._application
            if not application.drained:
                try:
                    application.request_shutdown()
                    application.stop()
                except _ERRORS:
                    pass
            return {"run_id":encode_id(run_id),"drain":"DRAINED" if application.drained else "DRAIN_PENDING",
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
                snapshot.update(individual_stop_available=not self._application.drained,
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
        except (OSError, RuntimeError, TypeError, ValueError, KeyError):
            return {"status": "UNAVAILABLE", "tasks": []}


def install_persistent_heartbeat_routes(
    app: FastAPI, enrollment: TrustedV2CatalogEnrollment, launch_id: str, *,
    lease_active: Callable[[], bool], factory: ProductHeartbeatFactory | None, runtime_admission=None, start_available=lambda: True,
) -> _HeartbeatProductOwner:
    if factory is not None and (
        type(factory) is not ProductHeartbeatFactory or not factory.matches(enrollment, launch_id)
    ):
        raise ValueError("Heartbeat factory differs from exact product Catalog lease")
    if runtime_admission is not None:
        from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
        if type(runtime_admission) is not ProductRuntimeAdmission or not runtime_admission.matches(enrollment, launch_id):
            raise ValueError("Heartbeat runtime differs from exact product Catalog lease")
    owner = _HeartbeatProductOwner(factory, runtime_admission)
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
        return {**binding, **owner.start(selection)}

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

    @app.post(f"{_PATH}/stop")
    def stop(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        return {**binding, **owner.stop()}

    return owner
