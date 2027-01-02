"""Single-use internal Product FIT replay admission; no public task or issuer.

A trusted composition owns this object and a fresh internal tasks root. State is
process-local: no restart recovery, automatic retry, HTTP/IPC or download API.
Failed/cancelled work stays quarantined in the launcher's evidence directory;
only COMPLETED exposes unsigned metadata, never a save/download capability.
"""
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event, Lock, Thread

from netconsole.application.rail_transit.v2_fit_ap_replay_export import FitApReplaySelection
from netconsole.application.rail_transit.v2_fit_ap_replay_xlsx import (
    OWNER, TASK_TYPE, prepare_fit_replay_export,
)
from netconsole.backend.v2_fit_ap_replay_export_worker import FitReplayArtifact
from netconsole.backend.v2_fit_ap_replay_launcher import launch_fit_replay
from netconsole.core.v2_integer_identity import require_id
from netconsole.models.task_state import TaskState, TERMINAL_TASK_STATES
from netconsole.services.export.export_job import ExportCancelled, check_export_cancelled


@dataclass(frozen=True, slots=True)
class InternalFitReplayTask:
    task_id: int
    launch_id: str
    selection: FitApReplaySelection
    state: TaskState
    artifact: FitReplayArtifact | None = None
    error: str | None = None


class ProductFitReplayAdmission:
    """One bounded task per owner; caller allocates a positive integer task ID.

    The runtime supplies the existing leased site, not business authorization.
    Keep this owner alive until shutdown_drained. Never reuse task directories
    after a crash: a new internal owner is not a persistent task recovery path.
    """
    owner = OWNER
    task_type = TASK_TYPE

    def __init__(self, runtime, internal_tasks_directory):
        root = Path(internal_tasks_directory)
        if not root.is_absolute() or not root.is_dir() or root.is_symlink() or root.resolve() != root:
            raise ValueError("canonical internal tasks root required")
        self._runtime, self._root = runtime, root
        self._launch = runtime.launch_id
        self._lock, self._cancel = Lock(), Event()
        self._task = self._thread = None
        self._stopping = False

    def submit(self, selection, *, task_id, requested_launch_id):
        require_id(task_id)
        if type(selection) is not FitApReplaySelection:
            raise TypeError("exact FIT replay selection required")
        with self._lock:
            if requested_launch_id != self._launch or self._runtime.launch_id != self._launch:
                raise PermissionError("FIT replay launch differs")
            if self._stopping or self._task is not None:
                raise ValueError("internal FIT replay owner is closed or already used")
            # Check the active site before admitting; full history verification
            # belongs to the background preparation path, not the submitter.
            with self._runtime.hold_site() as (site, _, __):
                if site.site_id != selection.site_id or not site.active():
                    raise PermissionError("FIT replay site scope differs")
            self._task = InternalFitReplayTask(task_id, self._launch, selection, TaskState.PENDING)
            self._thread = Thread(target=self._execute, name="fit-replay-export", daemon=True)
            try:
                self._thread.start()
            except RuntimeError:
                self._task = replace(self._task, state=TaskState.FAILED, error="START_FAILED")
                raise
            return self._task

    def read(self):
        with self._lock:
            return self._task

    def cancel(self, task_id):
        with self._lock:
            if self._task is None or self._task.task_id != task_id or self._task.state in TERMINAL_TASK_STATES:
                return False
            self._cancel.set()
            self._task = replace(self._task, state=TaskState.STOPPING)
            return True

    def request_shutdown(self):
        with self._lock:
            self._stopping = True
            if self._task is not None and self._task.state not in TERMINAL_TASK_STATES:
                self._cancel.set()
                self._task = replace(self._task, state=TaskState.STOPPING)

    @property
    def shutdown_drained(self):
        with self._lock:
            return self._thread is None or not self._thread.is_alive()

    def wait(self, timeout):
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                raise TimeoutError("internal FIT replay is not drained")
        return self.read()

    def _execute(self):
        artifact, error, state = None, None, TaskState.FAILED
        try:
            with self._lock:
                check_export_cancelled(self._cancel.is_set)
                self._task = replace(self._task, state=TaskState.STARTING)
                task = self._task
            # Keep the real Product lease through preparation, subprocess exit
            # and the final scope check. Never substitute Current or today's AC.
            with self._runtime.hold_site() as (site, root, _):
                prepared = prepare_fit_replay_export(site, root, task.selection,
                    task_id=task.task_id, should_cancel=self._cancel.is_set)
                with self._lock:
                    check_export_cancelled(self._cancel.is_set)
                    self._task = replace(self._task, state=TaskState.RUNNING)
                artifact = launch_fit_replay(prepared, self._root, self._cancel)
                if not site.active() or self._runtime.launch_id != self._launch:
                    raise PermissionError("FIT replay runtime scope ended")
            state = TaskState.COMPLETED
        except ExportCancelled:
            state = TaskState.CANCELLED
        except Exception:
            # No exception text (paths, identities or credentials) escapes.
            error = "EXECUTION_FAILED"
        finally:
            with self._lock:
                if self._cancel.is_set():
                    state, error = TaskState.CANCELLED, None
                self._task = replace(self._task, state=state,
                    artifact=artifact if state == TaskState.COMPLETED else None, error=error)
