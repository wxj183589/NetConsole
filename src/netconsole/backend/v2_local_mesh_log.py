"""Desktop-only inspection of bytes from a file the user selected."""

import asyncio
import logging
import re
import sqlite3
import zlib
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from tempfile import SpooledTemporaryFile
from threading import Event, Lock, Timer
from time import monotonic
from typing import BinaryIO
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse

from netconsole.application.rail_transit.v2_local_mesh_log import (
    MAX_MESH_LOG_BYTES,
    LocalMeshLogInspection,
    MeshInspectionLimit,
)
from netconsole.backend.v2_local_mesh_log_history import LocalMeshLogHistory
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID

LOCAL_MESH_INSPECT_PATH = "/api/v2/integer/local-mesh-log/inspect"
_HEADERS = {"Cache-Control": "no-store"}
_SHA256 = re.compile(r"[a-f0-9]{64}")
_BLOCK = 64 * 1024
_INPUT_SPOOL_MEMORY_BYTES = 1024 * 1024
_REPORT_TTL_SECONDS = 300
_INSPECTION_TIMEOUT_SECONDS = 60
_ANALYSIS_TIMEOUT_SECONDS = 120
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class _MeshReport:
    report_id: str
    payload: BinaryIO
    digest: str
    size: int
    format: str
    expires_at: float


@dataclass(frozen=True)
class _MeshRetryAttempt:
    identity: dict
    attempt_id: str
    interrupted: Event
    worker: Future

    def matches(self, item):
        return (str(self.identity["task_id"]), str(self.identity["session_id"]),
                self.identity["origin_launch_id"], self.identity["raw_sha256"]) == (
                    item["task_id"], item["session_id"], item["origin_launch_id"], item["raw_sha256"])


class _ReportDownload(StreamingResponse):
    def __init__(self, *args, release: Callable[[], None], **kwargs):
        super().__init__(*args, **kwargs)
        self._release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()


def install_local_mesh_log_inspection(app: FastAPI, site, launch_id: str, *, runtime_admission=None) -> None:
    history = LocalMeshLogHistory(runtime_admission) if runtime_admission is not None else None
    recovery = history.claim_interrupted() if history is not None else None
    active = Lock()
    report_lock = Lock()
    stopping = Event()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="v2-local-mesh")
    retry_attempt: _MeshRetryAttempt | None = None

    def require_open() -> None:
        if stopping.is_set() or not site.active():
            raise HTTPException(503, "MESH file inspection scope ended", headers=_HEADERS)

    def acquire() -> None:
        with report_lock:
            require_open()
            if not active.acquire(blocking=False):
                raise HTTPException(409, "another MESH inspection is running", headers=_HEADERS)

    def submit(operation, *args, **kwargs):
        with report_lock:
            require_open()
            return executor.submit(operation, *args, **kwargs)

    def wait_for_worker(worker):
        pending = asyncio.wrap_future(worker)

        def observe_exception(finished):
            if not finished.cancelled():
                finished.exception()

        pending.add_done_callback(observe_exception)
        return pending

    async def wait_for_analysis(request, worker, interrupted):
        async def watch_disconnect():
            while (await request.receive())["type"] != "http.disconnect":
                pass
            interrupted.set()

        disconnect = asyncio.create_task(watch_disconnect())
        try:
            await asyncio.wait((wait_for_worker(worker), disconnect), return_when=asyncio.FIRST_COMPLETED)
            if disconnect.done():
                disconnect.result()
                raise ClientDisconnect
            return worker.result()
        finally:
            disconnect.cancel()
            await asyncio.gather(disconnect, return_exceptions=True)

    @app.post(LOCAL_MESH_INSPECT_PATH)
    async def inspect(request: Request, response: Response, site_id: str, requested_launch_id: str,
                      format: str, expected_sha256: str | None = None, search_from: int | None = None):
        response.headers.update(_HEADERS)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_HEADERS)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "MESH inspection scope changed", headers=_HEADERS)
        keys = [key for key, _ in request.query_params.multi_items()]
        if (len(keys) != len(set(keys))
                or set(keys) - {"site_id", "requested_launch_id", "format", "expected_sha256", "search_from"}
                or format not in {"text", "gzip"}
                or search_from is not None and (expected_sha256 is None or not 0 <= search_from < MAX_MESH_LOG_BYTES)
                or expected_sha256 is not None and not _SHA256.fullmatch(expected_sha256)):
            raise HTTPException(400, "invalid MESH file inspection scope", headers=_HEADERS)
        if (request.headers.get("content-type") != "application/octet-stream"
                or request.headers.get("content-encoding", "identity") != "identity"):
            raise HTTPException(415, "expected original MESH file bytes", headers=_HEADERS)
        length = request.headers.get("content-length")
        if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > MAX_MESH_LOG_BYTES):
            raise HTTPException(413, "MESH log exceeds the supported byte limit", headers=_HEADERS)
        acquire()
        worker = None
        try:
            scanner = LocalMeshLogInspection(compressed=format == "gzip", search_from=search_from)
            async with asyncio.timeout(_INSPECTION_TIMEOUT_SECONDS):
                async for chunk in request.stream():
                    for start in range(0, len(chunk), _BLOCK):
                        worker = submit(scanner.feed, chunk[start:start + _BLOCK])
                        await asyncio.shield(wait_for_worker(worker))
                        worker = None
                if length is not None and scanner.raw_size != int(length):
                    raise ValueError("incomplete MESH file upload")
                worker = submit(scanner.result, expected_sha256=expected_sha256)
                result = await asyncio.shield(wait_for_worker(worker))
                worker = None
            require_open()
            return {"site_id": site_id, "launch_id": launch_id, **result}
        except (ClientDisconnect, TimeoutError):
            raise HTTPException(408, "MESH file inspection interrupted", headers=_HEADERS) from None
        except MeshInspectionLimit as exc:
            raise HTTPException(413, str(exc), headers=_HEADERS) from None
        except zlib.error:
            raise HTTPException(422, "invalid gzip MESH log", headers=_HEADERS) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc), headers=_HEADERS) from None
        finally:
            if worker is not None and not worker.done():
                # The request can time out before its last blocking operation stops.
                worker.add_done_callback(lambda _: active.release())
            else:
                active.release()

    report: _MeshReport | None = None
    downloading: _MeshReport | None = None
    report_timer: Timer | None = None
    report_epoch = 0

    def retire_report_locked() -> None:
        nonlocal report, report_timer
        if report_timer is not None:
            report_timer.cancel()
            report_timer = None
        if report is not None and report is not downloading:
            report.payload.close()
        report = None

    def clear_reports() -> None:
        nonlocal report_epoch
        with report_lock:
            report_epoch += 1
            retire_report_locked()

    def request_shutdown() -> None:
        with report_lock:
            if not stopping.is_set():
                stopping.set()
                executor.shutdown(wait=False)
            retire_report_locked()

    def shutdown_drained() -> bool:
        with report_lock:
            return (stopping.is_set() and not active.locked() and downloading is None
                    and (recovery is None or recovery["state"] != "RAW_READY"))

    def expire_report(candidate: _MeshReport) -> None:
        with report_lock:
            if report is candidate:
                retire_report_locked()

    app.state.clear_local_mesh_reports = clear_reports
    app.state.request_local_mesh_shutdown = request_shutdown
    app.state.local_mesh_shutdown_drained = shutdown_drained

    @app.post(LOCAL_MESH_INSPECT_PATH + "/analyze")
    async def analyze(request: Request, response: Response, site_id: str, requested_launch_id: str,
                      format: str, source_name: str, expected_sha256: str | None = None):
        nonlocal report, report_timer
        response.headers.update(_HEADERS)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_HEADERS)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "MESH analysis scope changed", headers=_HEADERS)
        keys = [key for key, _ in request.query_params.multi_items()]
        if (len(keys) != len(set(keys))
                or set(keys) - {"site_id", "requested_launch_id", "format", "source_name", "expected_sha256"}):
            raise HTTPException(400, "invalid MESH analysis scope", headers=_HEADERS)
        if (format not in {"text", "gzip"} or not source_name or len(source_name) > 240
                or expected_sha256 is not None and not _SHA256.fullmatch(expected_sha256)):
            raise HTTPException(400, "invalid MESH analysis scope", headers=_HEADERS)
        if (request.headers.get("content-type") != "application/octet-stream"
                or request.headers.get("content-encoding", "identity") != "identity"):
            raise HTTPException(415, "expected original MESH file bytes", headers=_HEADERS)
        length = request.headers.get("content-length")
        if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > MAX_MESH_LOG_BYTES):
            raise HTTPException(413, "MESH log exceeds the supported byte limit", headers=_HEADERS)
        acquire()
        worker = None
        content = None
        payload = None
        durable = history is not None
        interrupted = Event()
        try:
            with report_lock:
                epoch = report_epoch
            content = SpooledTemporaryFile(max_size=_INPUT_SPOOL_MEMORY_BYTES, prefix="netconsole-mesh-analysis-")
            scanner = None if durable else LocalMeshLogInspection(compressed=format == "gzip", content=content)
            digest = sha256()
            size = 0
            deadline = monotonic() + _ANALYSIS_TIMEOUT_SECONDS

            def check_active() -> None:
                require_open()
                if interrupted.is_set() or monotonic() >= deadline:
                    raise TimeoutError

            def stage(chunk):
                nonlocal size
                size += len(chunk)
                if size > MAX_MESH_LOG_BYTES:
                    raise MeshInspectionLimit("MESH log exceeds the supported byte limit")
                if durable:
                    digest.update(chunk)
                    content.write(chunk)
                else:
                    scanner.feed(chunk)

            def finish():
                if not durable:
                    return scanner.analyze_report(expected_sha256=expected_sha256, source_name=source_name,
                                                  check_active=check_active)
                raw_digest = digest.hexdigest()
                if size < 1 or expected_sha256 is not None and raw_digest != expected_sha256:
                    raise ValueError("empty MESH log or original SHA-256 differs from the supplied digest")
                return history.capture(content, digest=raw_digest, size=size, format=format,
                                       name=source_name, check_active=check_active), None

            async with asyncio.timeout(_ANALYSIS_TIMEOUT_SECONDS):
                async for chunk in request.stream():
                    for start in range(0, len(chunk), _BLOCK):
                        check_active()
                        worker = submit(stage, chunk[start:start + _BLOCK])
                        await asyncio.shield(wait_for_worker(worker))
                        worker = None
                if length is not None and size != int(length):
                    raise ValueError("incomplete MESH file upload")
                worker = submit(finish)
                result, payload = await wait_for_analysis(request, worker, interrupted)
                worker = None
            with report_lock:
                check_active()
                if epoch != report_epoch:
                    raise HTTPException(503, "MESH report scope ended", headers=_HEADERS)
                if durable:
                    return {"site_id": site_id, "launch_id": launch_id, **result}
                retire_report_locked()
                candidate = _MeshReport(
                    result["report_id"], payload, result["report_sha256"], result["report_size"],
                    result["report_format"], monotonic() + _REPORT_TTL_SECONDS,
                )
                report_timer = Timer(_REPORT_TTL_SECONDS, expire_report, args=(candidate,))
                report_timer.daemon = True
                report_timer.start()
                report = candidate
                payload = None
            return result
        except (ClientDisconnect, TimeoutError):
            raise HTTPException(408, "MESH analysis interrupted", headers=_HEADERS) from None
        except MeshInspectionLimit as exc:
            raise HTTPException(413, str(exc), headers=_HEADERS) from None
        except zlib.error:
            raise HTTPException(422, "invalid gzip MESH log", headers=_HEADERS) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc), headers=_HEADERS) from None
        except (OSError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "MESH analysis staging unavailable", headers=_HEADERS) from None
        finally:
            def release_input(finished: Future | None = None) -> None:
                try:
                    try:
                        if finished is not None and not finished.cancelled() and finished.exception() is None:
                            completed_report = finished.result()
                            if completed_report is not None and completed_report[1] is not None:
                                completed_report[1].close()
                        if payload is not None:
                            payload.close()
                    finally:
                        if content is not None:
                            content.close()
                finally:
                    active.release()

            if worker is None or worker.done():
                release_input(worker)
            else:
                interrupted.set()
                worker.add_done_callback(release_input)

    def require_history_scope(request: Request, site_id: str, requested_launch_id: str, optional=()) -> None:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_HEADERS)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "MESH history scope changed", headers=_HEADERS)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - {"site_id", "requested_launch_id", *optional}:
            raise HTTPException(400, "invalid MESH history scope", headers=_HEADERS)
        require_open()

    @app.get(LOCAL_MESH_INSPECT_PATH + "/history")
    def page_history(request: Request, response: Response, site_id: str, requested_launch_id: str,
                     before_task: int | None = Query(None, gt=0, le=SQLITE_MAX_ID),
                     limit: int = Query(20, ge=1, le=100)):
        require_history_scope(request, site_id, requested_launch_id, ("before_task", "limit"))
        response.headers.update(_HEADERS)
        try:
            result = history.page(before_task=before_task, limit=limit) if history is not None else {
                "items": [], "next_before_task": None,
            }
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "MESH history could not be verified", headers=_HEADERS) from None
        with report_lock:
            attempt = retry_attempt
            if attempt is not None and not attempt.worker.done() and not attempt.interrupted.is_set():
                for item in result["items"]:
                    if item["state"] == "RAW_READY" and attempt.matches(item):
                        item["stop_attempt_id"] = attempt.attempt_id
        return {"site_id": site_id, "launch_id": launch_id, "available": history is not None, **result}

    @app.get(LOCAL_MESH_INSPECT_PATH + "/history/{task_id}")
    def replay_history(request: Request, response: Response, site_id: str, requested_launch_id: str,
                       task_id: str):
        require_history_scope(request, site_id, requested_launch_id)
        if history is None or not re.fullmatch(r"[1-9][0-9]{0,18}", task_id) or int(task_id) > SQLITE_MAX_ID:
            raise HTTPException(404, "MESH analysis is unavailable", headers=_HEADERS)
        acquire()
        try:
            result = history.get(task_id=int(task_id), check_active=require_open)
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "MESH analysis could not be verified", headers=_HEADERS) from None
        finally:
            active.release()
        if result is None:
            raise HTTPException(404, "MESH analysis is unavailable", headers=_HEADERS)
        response.headers.update(_HEADERS)
        return {"site_id": site_id, "launch_id": launch_id, **result}

    def download_persisted(read_evidence, *, unavailable, unverified):
        acquire()
        with ExitStack() as cleanup:
            cleanup.callback(active.release)
            payload = cleanup.enter_context(SpooledTemporaryFile(max_size=_INPUT_SPOOL_MEMORY_BYTES,
                                                                  prefix="netconsole-mesh-download-"))
            try:
                result = read_evidence(payload)
            except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                raise HTTPException(503, unverified, headers=_HEADERS) from None
            if result is None:
                raise HTTPException(404, unavailable, headers=_HEADERS)
            mime, size, digest = result
            payload.seek(0)

            def chunks():
                while site.active() and not stopping.is_set():
                    chunk = payload.read(_BLOCK)
                    if not chunk:
                        return
                    yield chunk

            stream_cleanup = cleanup.pop_all()
            return _ReportDownload(chunks(), release=stream_cleanup.close, media_type=mime,
                                   headers={**_HEADERS, "Content-Length": str(size), "X-Content-SHA256": digest})

    def history_raw_identity(request, site_id, requested_launch_id, task_id, session_id, origin_launch_id, raw_sha256,
                             *, optional=()):
        require_history_scope(request, site_id, requested_launch_id,
                              ("session_id", "origin_launch_id", "raw_sha256", *optional))
        if (any(re.fullmatch(r"[1-9][0-9]{0,18}", value) is None or int(value) > SQLITE_MAX_ID
                for value in (task_id, session_id)) or re.fullmatch(r"[a-f0-9]{32}", origin_launch_id) is None
                or _SHA256.fullmatch(raw_sha256) is None):
            raise HTTPException(400, "invalid MESH raw history identity", headers=_HEADERS)
        return dict(task_id=int(task_id), session_id=int(session_id), origin_launch_id=origin_launch_id,
                    raw_sha256=raw_sha256)

    @app.get(LOCAL_MESH_INSPECT_PATH + "/history/{task_id}/raw")
    def download_history_raw(request: Request, task_id: str, site_id: str, requested_launch_id: str,
                             session_id: str, origin_launch_id: str, raw_sha256: str):
        identity = history_raw_identity(request, site_id, requested_launch_id, task_id, session_id,
                                        origin_launch_id, raw_sha256)
        if history is None:
            raise HTTPException(404, "MESH original log is unavailable", headers=_HEADERS)

        def read(payload):
            return history.read_raw(**identity, check_active=require_open, copy_to=payload)

        return download_persisted(read, unavailable="MESH original log is unavailable",
                                  unverified="MESH original log could not be verified")

    @app.post(LOCAL_MESH_INSPECT_PATH + "/history/{task_id}/stop", status_code=202)
    def stop_retry(request: Request, response: Response, task_id: str, site_id: str, requested_launch_id: str,
                   session_id: str, origin_launch_id: str, raw_sha256: str, attempt_id: str):
        identity = history_raw_identity(request, site_id, requested_launch_id, task_id, session_id, origin_launch_id,
                                        raw_sha256, optional=("attempt_id",))
        if (not re.fullmatch(r"[a-f0-9]{32}", attempt_id)
                or request.headers.get("content-length") not in (None, "0") or "transfer-encoding" in request.headers):
            raise HTTPException(400, "invalid MESH retry stop scope", headers=_HEADERS)
        with report_lock:
            require_open()
            attempt = retry_attempt
            if (attempt is None or attempt.identity != identity or attempt.attempt_id != attempt_id
                    or attempt.worker.done()):
                raise HTTPException(409, "exact MESH retry is not running", headers=_HEADERS)
            attempt.interrupted.set()
        response.headers.update(_HEADERS)
        return {"site_id": site_id, "launch_id": launch_id, "task_id": task_id, "session_id": session_id,
                "attempt_id": attempt_id, "status": "STOP_REQUESTED"}

    @app.post(LOCAL_MESH_INSPECT_PATH + "/history/{task_id}/retry")
    async def retry_history(request: Request, response: Response, task_id: str, site_id: str, requested_launch_id: str,
                            session_id: str, origin_launch_id: str, raw_sha256: str):
        nonlocal retry_attempt
        identity = history_raw_identity(request, site_id, requested_launch_id, task_id, session_id,
                                        origin_launch_id, raw_sha256)
        if history is None:
            raise HTTPException(404, "MESH analysis is unavailable", headers=_HEADERS)

        acquire()
        worker = None
        interrupted = Event()
        deadline = monotonic() + _ANALYSIS_TIMEOUT_SECONDS

        def check_active():
            require_open()
            if interrupted.is_set() or monotonic() >= deadline:
                raise TimeoutError

        try:
            async with asyncio.timeout(_ANALYSIS_TIMEOUT_SECONDS):
                with report_lock:
                    require_open()
                    worker = executor.submit(history.retry_sealed, **identity, check_active=check_active)
                    retry_attempt = _MeshRetryAttempt(identity, uuid4().hex, interrupted, worker)
                result = await wait_for_analysis(request, worker, interrupted)
            # A stop racing the final transaction does not undo a completed report.
            require_open()
            if result is None:
                raise HTTPException(404, "MESH analysis is unavailable for retry", headers=_HEADERS)
            response.headers.update(_HEADERS)
            return {"site_id": site_id, "launch_id": launch_id, **result}
        except (ClientDisconnect, TimeoutError):
            raise HTTPException(408, "MESH analysis interrupted", headers=_HEADERS) from None
        except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError, zlib.error):
            raise HTTPException(503, "MESH analysis could not be verified or completed", headers=_HEADERS) from None
        finally:
            def release_retry(_=None):
                nonlocal retry_attempt
                with report_lock:
                    retry_attempt = None
                    active.release()

            if worker is not None and not worker.done():
                interrupted.set()
                worker.add_done_callback(release_retry)
            else:
                release_retry()

    @app.get(LOCAL_MESH_INSPECT_PATH + "/reports/{report_id}")
    def download_report(request: Request, report_id: str, site_id: str, requested_launch_id: str):
        nonlocal downloading
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_HEADERS)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "MESH report scope changed", headers=_HEADERS)
        if not re.fullmatch(r"[a-f0-9]{32}", report_id):
            raise HTTPException(404, "MESH report is unavailable", headers=_HEADERS)
        keys = [key for key, _ in request.query_params.multi_items()]
        if sorted(keys) != ["requested_launch_id", "site_id"]:
            raise HTTPException(400, "invalid MESH report scope", headers=_HEADERS)
        if not site.active():
            clear_reports()
            raise HTTPException(404, "MESH report is unavailable", headers=_HEADERS)
        if history is not None:
            def read(payload):
                result = history.get(report_id=report_id, check_active=require_open, copy_to=payload)
                if result is None:
                    return None
                return "application/" + result["report_format"], result["report_size"], result["report_sha256"]

            return download_persisted(read, unavailable="MESH report is unavailable",
                                      unverified="MESH report could not be verified")
        with report_lock:
            if stopping.is_set():
                raise HTTPException(404, "MESH report is unavailable", headers=_HEADERS)
            if report is not None and report.expires_at <= monotonic():
                retire_report_locked()
            candidate = report
            if candidate is None or candidate.report_id != report_id:
                raise HTTPException(404, "MESH report is unavailable", headers=_HEADERS)
            if downloading is not None:
                raise HTTPException(409, "another MESH report download is running", headers=_HEADERS)
            candidate.payload.seek(0)
            downloading = candidate
        released = False

        def release_download() -> None:
            nonlocal downloading, released
            with report_lock:
                released = True
                downloading = None
                if report is not candidate:
                    candidate.payload.close()

        def chunks():
            while site.active():
                with report_lock:
                    if released:
                        return
                    chunk = candidate.payload.read(_BLOCK)
                if not chunk:
                    return
                yield chunk

        return _ReportDownload(
            chunks(), release=release_download, media_type="application/" + candidate.format,
            headers={**_HEADERS, "Content-Length": str(candidate.size), "X-Content-SHA256": candidate.digest},
        )

    if recovery is not None:
        def check_recovery() -> None:
            require_open()
            if monotonic() >= deadline:
                raise TimeoutError

        def resume_recovery() -> None:
            try:
                history.recover_claimed(recovery, check_recovery)
            except (TimeoutError, HTTPException):
                pass  # The task was interrupted through the same shutdown or deadline check as an upload.
            except Exception as exc:
                _LOGGER.warning("Local MESH recovery stopped for task %s (%s)", recovery["task_id"], type(exc).__name__)
            finally:
                active.release()

        acquire()
        deadline = monotonic() + _ANALYSIS_TIMEOUT_SECONDS
        try:
            submit(resume_recovery)
        except Exception:
            active.release()
            request_shutdown()
            raise
