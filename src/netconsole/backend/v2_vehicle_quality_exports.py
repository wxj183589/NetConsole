"""Native Catalog admission and supervised Export Worker for vehicle quality."""

from contextlib import ExitStack, contextmanager
from dataclasses import fields
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
from sqlite3 import DatabaseError
import subprocess
import sys
from tempfile import TemporaryFile
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import quote
from uuid import uuid4

from fastapi import Body, HTTPException, Request, Response

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories import v2_product_export_tasks as tasks
from netconsole.services.export.export_job import ExportCancelled, ExportJob
from netconsole.services.job_center.process_budget import default_process_budget
from netconsole.services.job_center.windows_process_tree import windows_process_tree_factory

_PATH = "/api/v2/integer/vehicle-quality/exports"
_HEADERS = {"Cache-Control": "no-store"}
_MAX_EVENT_BYTES = 64 * 1024
_WORKER_TIMEOUT = 120
_SCOPE_KEYS = {"site_id", "requested_launch_id"}
_IDS = {"vehicle_id", "assignment_id", "device_id", "address_id"}
_REQUEST_KEYS = {field.name for field in fields(tasks.VehicleQualityExportRequest)}
_LOG = logging.getLogger(__name__)


class _ExportSchemaUnavailable(ValueError):
    pass


class _ExportLocalSourceUnavailable(ValueError):
    pass


def _read_id(value):
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise ValueError("canonical Product ID required")
    return require_id(int(value))


def _wire(task, launch_id):
    result = {"task_id": str(task.task_id), "site_id": str(task.site_id), "status": task.state,
              "origin_launch_id": task.origin_launch_id, "launch_id": launch_id, "artifact_download": None}
    if task.artifact is not None:
        artifact = task.artifact
        result["artifact_download"] = {
            "artifact_id": str(artifact.artifact_id), "display_name": artifact.display_name,
            "media_type": artifact.media_type, "size_bytes": artifact.size_bytes, "sha256": artifact.sha256,
            "api_path": f"{_PATH}/{artifact.task_id}/artifacts/{artifact.artifact_id}",
            "query": {"site_id": str(task.site_id), "requested_launch_id": launch_id},
        }
    return result


def _wire_history_record(task, launch_id):
    request = task.request
    record = _wire(task, launch_id) | {"selection": {
        "vehicle_id": str(request.vehicle_id), "assignment_id": str(request.assignment_id),
        "kind": request.kind, "received_from": request.received_from, "received_before": request.received_before,
    }}
    if task.artifact is not None:
        # Snapshot preparation verified the persisted assignment before clipping the window.
        record["artifact_evidence"] = {
            "received_from": max(request.received_from, request.effective_from),
            "received_before": min(request.received_before, request.effective_until or request.received_before),
            "observation_count": task.artifact.row_count,
        }
    return record


def _run_worker(job, work: Path, cancel: Event):
    job_file = work / "job.json"
    job_file.write_text(json.dumps(job.to_dict(), ensure_ascii=False), encoding="utf-8")
    arguments = ["--export-worker"] if getattr(sys, "frozen", False) else ["-m", "netconsole.backend.v2_product_export_worker"]
    budget = default_process_budget().reserve()
    try:
        with TemporaryFile(dir=work) as stdout, subprocess.Popen(
            [sys.executable, *arguments, "--job", str(job_file)],
            stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ) as process:
            guard = None
            try:
                try:
                    guard = windows_process_tree_factory(process)
                except OSError:
                    if process.poll() is None:
                        raise
                deadline = monotonic() + _WORKER_TIMEOUT
                while process.poll() is None:
                    if cancel.wait(0.1):
                        Path(job.cancel_path).touch(exist_ok=True)
                        try:
                            process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            process.kill()
                        raise ExportCancelled("车辆探测报告已取消")
                    if monotonic() >= deadline:
                        raise TimeoutError("车辆探测报告生成超时")
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                if guard is not None:
                    guard.close()
            exit_code = process.returncode
            if cancel.is_set():
                raise ExportCancelled("车辆探测报告已取消")
            stdout.seek(0)
            stream = stdout.read(_MAX_EVENT_BYTES + 1)
    finally:
        budget.release()
    if exit_code != 0 or len(stream) > _MAX_EVENT_BYTES:
        raise ValueError("车辆探测报告生成进程未成功退出")
    transcript = [json.loads(line) for line in stream.splitlines() if line.strip()]
    if not transcript or any(event.get("job_id") != job.job_id for event in transcript):
        raise ValueError("Vehicle Quality Export Worker sent an unrelated report")
    receipts = [event.get("result") for event in transcript if event.get("type") == "finished"]
    if (len(receipts) != 1 or transcript[-1].get("type") != "finished" or type(receipts[0]) is not dict
            or set(receipts[0]) != {"row_count", "size_bytes", "sha256"}):
        raise ValueError("Vehicle Quality Export Worker did not return an exact receipt")
    return exit_code, receipts[0]


def _artifact_directory(root, site, held, *, create):
    path = site.directory
    for name in ("artifacts", "vehicle-quality"):
        path = path / name
        if create:
            path.mkdir(exist_ok=True)
        _pin_raw_object(root, path, held, directory=True)
    return path


@contextmanager
def _report_workspace(root, directory, task_id):
    work = directory / f".report-{task_id}-{uuid4().hex}"
    # Default mkdir inherits the verified parent DACL. The 0o700 used by
    # TemporaryDirectory on Windows replaces it starting in Python 3.13.
    work.mkdir()
    original = work.lstat()
    try:
        with ExitStack() as stage_pin:
            _pin_raw_object(root, work, stage_pin, directory=True)
            try:
                yield work
            finally:
                for name in ("input.json", "job.json", "report.xlsx", "report.xlsx.tmp", "cancel"):
                    path = work / name
                    try:
                        with ExitStack() as file_pin:
                            _pin_raw_object(root, path, file_pin)
                            original_file = path.lstat()
                    except FileNotFoundError:
                        continue
                    if os.path.samestat(original_file, path.lstat()):
                        path.unlink()
    finally:
        if os.path.samestat(original, work.lstat()):
            work.rmdir()


class VehicleQualityExports:
    def __init__(self, runtime):
        self._runtime = runtime
        self.launch_id = runtime.launch_id
        self._lock = Lock()
        self._stopping = Event()
        self._current = None
        self._worker = None
        self._unconfirmed = False
        self._recovered = False

    def _recover(self, site):
        if not self._recovered:
            tasks.settle_prior_vehicle_quality_exports(site, self.launch_id)
            self._recovered = True

    def submit(self, request, request_key):
        with self._lock, self._runtime.hold_site() as (site, _, __), ExitStack() as held:
            if self._stopping.is_set() or self._unconfirmed or self._current is not None:
                raise ValueError("车辆探测报告正在处理或运行环境正在关闭")
            if not tasks.vehicle_quality_export_schema_ready(site):
                raise _ExportSchemaUnavailable()
            try:
                held.enter_context(self._runtime.hold_local_source(site))
            except PermissionError as error:
                raise _ExportLocalSourceUnavailable() from error
            self._recover(site)
            task = tasks.create_vehicle_quality_export_task(
                site, launch_id=self.launch_id, request_key=request_key, request=request,
            )
            if task.state != "ADMITTED":
                return task
            cancel = Event()
            self._current = task.task_id, cancel
            self._worker = Thread(target=self._execute, args=(task, cancel), daemon=True, name="vehicle-quality-export")
            try:
                self._worker.start()
            except RuntimeError:
                self._current = None
                self._transition(site, task.task_id, "ADMITTED", "FAILED")
                raise
            return task

    def _transition(self, site, task_id, expected, state):
        tasks.transition_vehicle_quality_export_task(site, task_id, launch_id=self.launch_id,
                                                     expected=expected, state=state)

    def request_shutdown(self):
        self._stopping.set()
        with self._lock:
            if self._current is not None:
                self._current[1].set()

    @property
    def shutdown_drained(self):
        with self._lock:
            return not self._unconfirmed and (self._worker is None or not self._worker.is_alive())

    def cancel(self, task_id):
        with self._lock:
            if self._current is None or self._current[0] != task_id:
                return False
            with self._runtime.hold_site() as (site, _, __):
                task = tasks.read_vehicle_quality_export_task(site, task_id)
                if task is None or task.origin_launch_id != self.launch_id:
                    return False
                if task.state == "ADMITTED":
                    self._transition(site, task_id, "ADMITTED", "CANCELLED")
                elif task.state == "RUNNING":
                    self._transition(site, task_id, "RUNNING", "CANCEL_REQUESTED")
                elif task.state != "CANCEL_REQUESTED":
                    return False
            self._current[1].set()
            return True

    def read(self, task_id):
        with self._lock, self._runtime.hold_site() as (site, _, __):
            self._recover(site)
            return tasks.read_vehicle_quality_export_task(site, task_id)

    def page(self, cursor):
        with self._lock, self._runtime.hold_site() as (site, _, __):
            self._recover(site)
            return tasks.page_vehicle_quality_export_tasks(site, before_task_id=cursor)

    def download(self, task_id, artifact_id):
        with self._runtime.hold_site() as (site, root, held):
            artifact = tasks.read_vehicle_quality_artifact(site, task_id=task_id, artifact_id=artifact_id)
            if artifact is None:
                return None
            directory = _artifact_directory(root, site, held, create=False)
            handle, _ = _pin_raw_object(root, directory / f"{task_id}.xlsx", held)
            length = root.api.snapshot_length(handle, tasks._MAX_BYTES)
            if length != artifact.size_bytes:
                raise ValueError("持久报告制品长度已变化")
            payload = root.api.read_snapshot(handle, length)
            if sha256(payload).hexdigest() != artifact.sha256 or not site.active():
                raise ValueError("持久报告制品校验失败")
        return artifact, payload

    def _execute(self, task, cancel):
        from netconsole.backend.v2_vehicle_quality_report import prepare_vehicle_quality_snapshot

        started = False
        published = False
        try:
            with self._runtime.hold_site() as (site, root, held):
                with self._lock:
                    if cancel.is_set() or self._stopping.is_set():
                        raise ExportCancelled("车辆探测报告已取消")
                    self._transition(site, task.task_id, "ADMITTED", "RUNNING")
                    started = True
                directory = _artifact_directory(root, site, held, create=True)
                with _report_workspace(root, directory, task.task_id) as work:
                    # The worker receives only this snapshot and internal staging paths.
                    request = task.request
                    assignment = {name: getattr(request, name) for name in (
                        "device_id", "address_id", "role", "effective_from", "effective_until",
                    )}
                    snapshot = work / "input.json"
                    digest = prepare_vehicle_quality_snapshot(
                        self._runtime, snapshot, vehicle_id=request.vehicle_id, assignment_id=request.assignment_id,
                        kind=request.kind, received_from=request.received_from, received_before=request.received_before,
                        expected_assignment=assignment, should_cancel=cancel.is_set,
                    )
                    output = work / "report.xlsx"
                    job = ExportJob(str(task.task_id), "v2_vehicle_quality_xlsx", output_path=str(output),
                                    tmp_path=str(work / "pending.xlsx"), cancel_path=str(work / "cancel"),
                                    params={"snapshot_path": str(snapshot), "snapshot_sha256": digest})
                    exit_code, receipt = _run_worker(job, work, cancel)
                    with ExitStack() as output_pin:
                        handle, _ = _pin_raw_object(root, output, output_pin)
                        size = root.api.snapshot_length(handle, tasks._MAX_BYTES)
                        payload = root.api.read_snapshot(handle, size)
                if (size != receipt["size_bytes"] or sha256(payload).hexdigest() != receipt["sha256"]):
                    raise ValueError("车辆探测报告与生成回执不一致")
                with self._lock:
                    if cancel.is_set() or self._stopping.is_set():
                        raise ExportCancelled("车辆探测报告已取消")
                    destination = directory / f"{task.task_id}.xlsx"
                    owned = False
                    try:
                        with destination.open("xb") as stream:
                            owned = True
                            stream.write(payload)
                            stream.flush()
                            os.fsync(stream.fileno())
                        with ExitStack() as committed_pin:
                            handle, _ = _pin_raw_object(root, destination, committed_pin)
                            stored_size = root.api.snapshot_length(handle, tasks._MAX_BYTES)
                            stored = root.api.read_snapshot(handle, stored_size)
                            tasks.publish_vehicle_quality_export_artifact(
                                site, task.task_id, launch_id=self.launch_id, worker_exit_code=exit_code,
                                relative_path=tasks.vehicle_quality_artifact_locator(task.task_id), artifact_bytes=stored,
                                size_bytes=receipt["size_bytes"], sha256_hex=receipt["sha256"],
                                row_count=receipt["row_count"],
                            )
                            published = True
                    finally:
                        if owned and not published:
                            destination.unlink(missing_ok=True)
        except Exception as error:
            cancelled = isinstance(error, ExportCancelled) or cancel.is_set()
            if not cancelled:
                _LOG.warning("Vehicle quality export %d failed (%s)", task.task_id, type(error).__name__)
            if not published:
                try:
                    with self._lock, self._runtime.hold_site() as (site, _, __):
                        current = tasks.read_vehicle_quality_export_task(site, task.task_id)
                        if current is None:
                            raise ValueError("车辆探测报告 Task 已失效")
                        expected = current.state
                        cancelled = cancelled or expected in {"CANCELLED", "CANCEL_REQUESTED"}
                        if started and cancelled and expected == "RUNNING":
                            self._transition(site, task.task_id, expected, "CANCEL_REQUESTED")
                            expected = "CANCEL_REQUESTED"
                        if expected != "CANCELLED":
                            self._transition(site, task.task_id, expected, "CANCELLED" if cancelled else "FAILED")
                except Exception:
                    with self._lock:
                        self._unconfirmed = True
        finally:
            with self._lock:
                self._current = None


def install_vehicle_quality_exports(app, runtime, *, lease_active):
    # The composite vehicle report shares this admission lease and the native
    # Export Worker. It is installed here so Catalog shutdown drains both
    # report paths together without introducing a second task owner.
    from netconsole.backend.v2_cross_source_vehicle_quality import install_cross_source_vehicle_quality
    install_cross_source_vehicle_quality(app, runtime, lease_active=lease_active)
    owner = VehicleQualityExports(runtime)
    site = str(runtime.enrollment.site_id)
    launch = runtime.launch_id

    def scope(request, extra=frozenset()):
        keys = [key for key, _ in request.query_params.multi_items()]
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_HEADERS)
        if len(keys) != len(set(keys)) or set(keys) - extra != _SCOPE_KEYS:
            raise HTTPException(400, "精确局点及运行身份必填", headers=_HEADERS)
        if (request.query_params["site_id"], request.query_params["requested_launch_id"]) != (site, launch) or not lease_active():
            raise HTTPException(409, "车辆探测报告的局点或运行身份已变化", headers=_HEADERS)

    def operation(callback):
        try:
            return callback()
        except _ExportSchemaUnavailable:
            raise HTTPException(409, "请先通过文件菜单启用车辆探测质量报告，备份并升级当前局点。",
                                headers=_HEADERS) from None
        except _ExportLocalSourceUnavailable:
            raise HTTPException(409, "请先为当前局点登记本机采集来源，再生成车辆探测报告。",
                                headers=_HEADERS) from None
        except (OSError, DatabaseError, RuntimeError, TypeError, ValueError):
            raise HTTPException(409, "车辆探测报告不可用，或导出范围、任务和制品状态已变化", headers=_HEADERS) from None

    @app.post(_PATH, status_code=202)
    def submit(request: Request, response: Response, payload: object = Body(...)):
        scope(request)
        response.headers.update(_HEADERS)
        if type(payload) is not dict or set(payload) != _REQUEST_KEYS | {"request_key"}:
            raise HTTPException(422, "车辆探测报告请求字段不匹配", headers=_HEADERS)
        try:
            exact = tasks.VehicleQualityExportRequest(**{
                key: _read_id(payload[key]) if key in _IDS else payload[key] for key in _REQUEST_KEYS
            })
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(422, "请选择有效的车辆地址分配、探测类型和时间范围", headers=_HEADERS) from None
        return _wire(operation(lambda: owner.submit(exact, payload["request_key"])), launch)

    @app.get(_PATH)
    def history(request: Request, response: Response, before_task_id: str | None = None):
        scope(request, {"before_task_id"})
        response.headers.update(_HEADERS)
        items, cursor = operation(lambda: owner.page(None if before_task_id is None else _read_id(before_task_id)))
        return {"site_id": site, "launch_id": launch, "items": [_wire_history_record(task, launch) for task in items],
                "next_before_task_id": None if cursor is None else str(cursor)}

    @app.get(_PATH + "/{task_id}")
    def read(request: Request, response: Response, task_id: str):
        scope(request)
        response.headers.update(_HEADERS)
        task = operation(lambda: owner.read(_read_id(task_id)))
        if task is None:
            raise HTTPException(404, "车辆探测报告任务不存在", headers=_HEADERS)
        return _wire(task, launch)

    @app.post(_PATH + "/{task_id}/cancel")
    def cancel(request: Request, response: Response, task_id: str):
        scope(request)
        response.headers.update(_HEADERS)
        if not operation(lambda: owner.cancel(_read_id(task_id))):
            raise HTTPException(409, "该任务已结束或不属于本次运行", headers=_HEADERS)
        return {"status": "CANCEL_REQUESTED"}

    @app.get(_PATH + "/{task_id}/artifacts/{artifact_id}")
    def download(request: Request, task_id: str, artifact_id: str):
        scope(request)
        result = operation(lambda: owner.download(_read_id(task_id), _read_id(artifact_id)))
        if result is None:
            raise HTTPException(404, "车辆探测报告制品不存在", headers=_HEADERS)
        artifact, payload = result
        return Response(payload, media_type=artifact.media_type, headers={
            **_HEADERS, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(artifact.display_name)}",
            "X-Content-Sha256": artifact.sha256,
        })

    return owner
