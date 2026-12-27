"""Desktop-only inspection of bytes from a file the user selected."""

import asyncio
import re
import zlib
from threading import Lock, Timer
from time import monotonic

from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from netconsole.application.rail_transit.v2_local_mesh_log import (
    MAX_MESH_LOG_BYTES,
    LocalMeshLogInspection,
    MeshInspectionLimit,
)

LOCAL_MESH_INSPECT_PATH = "/api/v2/integer/local-mesh-log/inspect"
_HEADERS = {"Cache-Control": "no-store"}
_SHA256 = re.compile(r"[a-f0-9]{64}")
_BLOCK = 64 * 1024
_REPORT_TTL_SECONDS = 300


def install_local_mesh_log_inspection(app: FastAPI, site, launch_id: str) -> None:
    active = Lock()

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
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_HEADERS)
        if not active.acquire(blocking=False):
            raise HTTPException(409, "another MESH inspection is running", headers=_HEADERS)

        try:
            scanner = LocalMeshLogInspection(compressed=format == "gzip", search_from=search_from)
            async with asyncio.timeout(60):
                async for chunk in request.stream():
                    for start in range(0, len(chunk), _BLOCK):
                        if not site.active():
                            raise HTTPException(503, "persistent V2 lease ended", headers=_HEADERS)
                        await run_in_threadpool(scanner.feed, chunk[start:start + _BLOCK])
                if length is not None and scanner.raw_size != int(length):
                    raise ValueError("incomplete MESH file upload")
                result = await run_in_threadpool(scanner.result, expected_sha256=expected_sha256)
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_HEADERS)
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
            active.release()

    reports: dict[str, tuple[bytes, str, float]] = {}
    report_lock = Lock()
    report_timer: Timer | None = None

    def clear_reports() -> None:
        nonlocal report_timer
        with report_lock:
            if report_timer is not None:
                report_timer.cancel()
                report_timer = None
            reports.clear()

    def expire_report(report_id: str, expires_at: float) -> None:
        nonlocal report_timer
        with report_lock:
            report = reports.get(report_id)
            if report is not None and report[2] == expires_at and monotonic() >= expires_at:
                reports.clear()
                report_timer = None

    app.state.clear_local_mesh_reports = clear_reports

    @app.post(LOCAL_MESH_INSPECT_PATH + "/analyze")
    async def analyze(request: Request, response: Response, site_id: str, requested_launch_id: str,
                      format: str, source_name: str, expected_sha256: str | None = None):
        nonlocal report_timer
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
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_HEADERS)
        if not active.acquire(blocking=False):
            raise HTTPException(409, "another MESH inspection is running", headers=_HEADERS)
        try:
            scanner = LocalMeshLogInspection(compressed=format == "gzip", retain_content=True)

            def check_active() -> None:
                if not site.active():
                    raise HTTPException(503, "persistent V2 lease ended", headers=_HEADERS)

            async with asyncio.timeout(120):
                async for chunk in request.stream():
                    check_active()
                    await run_in_threadpool(scanner.feed, chunk)
                if length is not None and scanner.raw_size != int(length):
                    raise ValueError("incomplete MESH file upload")
                result, payload = await run_in_threadpool(
                    scanner.analyze_report, expected_sha256=expected_sha256, source_name=source_name,
                    check_active=check_active,
                )
            check_active()
            expires_at = monotonic() + _REPORT_TTL_SECONDS
            with report_lock:
                if report_timer is not None:
                    report_timer.cancel()
                reports.clear()
                reports[result["report_id"]] = (payload, result["report_sha256"], expires_at)
                report_timer = Timer(
                    _REPORT_TTL_SECONDS, expire_report, args=(result["report_id"], expires_at),
                )
                report_timer.daemon = True
                report_timer.start()
            return result
        except (ClientDisconnect, TimeoutError):
            raise HTTPException(408, "MESH analysis interrupted", headers=_HEADERS) from None
        except MeshInspectionLimit as exc:
            raise HTTPException(413, str(exc), headers=_HEADERS) from None
        except zlib.error:
            raise HTTPException(422, "invalid gzip MESH log", headers=_HEADERS) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc), headers=_HEADERS) from None
        finally:
            active.release()

    @app.get(LOCAL_MESH_INSPECT_PATH + "/reports/{report_id}")
    def download_report(request: Request, report_id: str, site_id: str, requested_launch_id: str):
        nonlocal report_timer
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_HEADERS)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "MESH report scope changed", headers=_HEADERS)
        if not re.fullmatch(r"[a-f0-9]{32}", report_id):
            raise HTTPException(404, "MESH report is unavailable", headers=_HEADERS)
        if not site.active():
            clear_reports()
            raise HTTPException(404, "MESH report is unavailable", headers=_HEADERS)
        with report_lock:
            report = reports.get(report_id)
            if report is not None and report[2] < monotonic():
                reports.pop(report_id, None)
                if report_timer is not None:
                    report_timer.cancel()
                    report_timer = None
                report = None
            if report is None:
                raise HTTPException(404, "MESH report is unavailable", headers=_HEADERS)
        payload, digest, _expires_at = report
        return Response(payload, media_type="application/json", headers={
            **_HEADERS, "Content-Length": str(len(payload)), "X-Content-SHA256": digest,
        })
