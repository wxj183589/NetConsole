"""Ordinary enrolled Heartbeat allocation and independent runtime seal evidence.

No operator per-run approval file is created. The consumed parent enrollment and
registered local collector source authorize selection of an exact live target.
The existing native finite window still owns durable per-slot Tasks and Facts.
"""
from contextlib import ExitStack, contextmanager
from functools import partial
import json
from os import scandir
import re

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_heartbeat import HeartbeatNativeSeal, TrustedHeartbeatNativeSlot
from netconsole.application.rail_transit.v2_persistent_heartbeat_desktop import TrustedHeartbeatNativeRun
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_heartbeat_facts import read_native_heartbeat_high_water, require_unused_native_heartbeat_run
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target
from netconsole.storage.v2_catalog_operator_receipt import _hex

_SLOT_COUNT, _PERIOD_MS, _TIMEOUT_MS, _WINDOW_MS = 16, 1000, 1000, 16000


def _write_proof(control, path, record, forbidden):
    data = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    if len(data) > 4096:
        raise ValueError("Heartbeat runtime evidence exceeds bounds")
    with ExitStack() as writers:
        handle, file_id = _create_file(control, path, writers, forbidden)
        _write_marker_handle(handle, data)
    with ExitStack() as readers:
        handle, actual = _pin_raw_object(control, path, readers)
        if actual != file_id or control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096)) != data:
            raise PermissionError("Heartbeat runtime evidence readback unconfirmed")


class RuntimeHeartbeatFactory:
    """One selected native window; authority retained across actual child exit."""

    def __init__(self, runtime, *, slots, identity):
        self.runtime, self.slots, self.identity = runtime, slots, identity
        self.run_id = slots[0].run_id
        self._active = None
        self._claimed = False

    def require_current(self):
        self.runtime.require_current()

    @contextmanager
    def _hold(self):
        with self.runtime.hold_identity(), hold_profile(self.runtime) as (control, _path, identity, profile_id):
            if identity != self.identity or profile_id != self.runtime._local_profile_id:
                raise PermissionError("Heartbeat local source changed")
            self._active = control
            try:
                yield
            finally:
                self._active = None

    def _record(self, kind):
        first = self.slots[0]
        return dict(kind=kind, schema=1, site_id=str(first.reservation.enrollment.site_id),
                    launch_id=self.runtime.launch_id, run_id=str(self.run_id),
                    source_id=str(first.source_id), generation_id=str(first.generation_id),
                    device_id=str(first.device_id), address_id=str(first.address_id), role=first.role)

    def _publish(self, suffix, record, *, task_binding=False):
        control = self._active
        if control is None:
            raise PermissionError("Heartbeat runtime authority not held")
        first = self.slots[0]
        forbidden = {control.file_id, first.reservation.enrollment.approved_root_file_id,
                     first.static_file_id, first.history_file_id, first.raw_layer_id, first.directory_id,
                     first.reservation.guard_file_id, self.runtime.pins.tasks_file_id, self.runtime.pins.dynamic_file_id,
                     *(value for slot in self.slots for value in (slot.raw_file_id, slot.receipt_file_id))}
        prefix = f"heartbeat-runtime-site-{first.reservation.enrollment.site_id}"
        name = f"{prefix}-{suffix}.proof" if task_binding else f"{prefix}-run-{self.run_id}-{suffix}.proof"
        _write_proof(control, control.canonical_root / name, record, forbidden)

    def _claim(self, *, resident_execution=None):
        if resident_execution is not None:
            resident_execution.require_current(self.runtime)
        if self._claimed:
            raise PermissionError("Heartbeat runtime window already consumed")
        self._publish("consumed", {**self._record("netconsole-v2-runtime-heartbeat-consumed"),
                                   "slots": len(self.slots)})
        self._claimed = True

    def _retain(self, slot, seal):
        if (not self._claimed or slot not in self.slots or type(seal) is not HeartbeatNativeSeal
                or not _hex(seal.raw_sha256, 64) or not _hex(seal.receipt_sha256, 64)):
            raise PermissionError("Heartbeat runtime seal differs from the consumed window")
        self._publish(f"slot-{slot.sequence}", {
            **self._record("netconsole-v2-runtime-heartbeat-seal"), "sequence": str(slot.sequence),
            "raw_file_id": slot.raw_file_id, "receipt_file_id": slot.receipt_file_id,
            "raw_sha256": seal.raw_sha256, "receipt_sha256": seal.receipt_sha256,
        })
        return True

    def _retain_task_binding(self, slot, seal, admission):
        if (not self._claimed or slot not in self.slots or admission.operation != "HEARTBEAT"
                or (admission.site_id, admission.source_id, admission.generation_id,
                    admission.device_id, admission.address_id, admission.role) != slot.scope()[2:8]):
            raise PermissionError("Heartbeat task differs from the consumed slot")
        self._publish(f"task-{admission.task_id}-session-{admission.session_id}", {
            **self._record("netconsole-v2-runtime-heartbeat-task"), "sequence": str(slot.sequence),
            "task_id": str(admission.task_id), "session_id": str(admission.session_id),
            "tasks_file_id": self.runtime.pins.tasks_file_id, "history_file_id": slot.history_file_id,
            "raw_layer_id": slot.raw_layer_id, "directory_id": slot.directory_id,
            "source_profile_file_id": self.runtime._local_profile_id, "receipt_sha256": seal.receipt_sha256,
        }, task_binding=True)

    def _retain_window_binding(self, admissions):
        if not self._claimed or len(admissions) != len(self.slots):
            raise PermissionError("Heartbeat Tasks differ from the consumed window")
        first = self.slots[0]
        for admission in admissions:
            if (admission.operation != "HEARTBEAT" or
                    (admission.site_id, admission.source_id, admission.generation_id,
                     admission.device_id, admission.address_id, admission.role) != first.scope()[2:8]):
                raise PermissionError("Heartbeat Task differs from the selected window")
        self._publish(f"launch-{self.runtime.launch_id}-window-{admissions[0].task_id}-{admissions[-1].task_id}", {
            **self._record("netconsole-v2-runtime-heartbeat-window"),
            "tasks_file_id": self.runtime.pins.tasks_file_id, "history_file_id": first.history_file_id,
            "raw_layer_id": first.raw_layer_id, "directory_id": first.directory_id,
            "source_profile_file_id": self.runtime._local_profile_id,
            "slots": [[str(admission.task_id), str(admission.session_id), slot.raw_file_id, slot.receipt_file_id]
                      for admission, slot in zip(admissions, self.slots, strict=True)],
        }, task_binding=True)

    def __call__(self, *, resident_execution=None):
        return IntegerHeartbeatDesktopApplication.from_native_run(TrustedHeartbeatNativeRun(
            self.slots, _PERIOD_MS, _TIMEOUT_MS, _WINDOW_MS, self._retain, self._hold,
            partial(self._claim, resident_execution=resident_execution),
            retain_task_binding=self._retain_task_binding, retain_window_binding=self._retain_window_binding,
            resident_execution=resident_execution,
        ))


def _scan_runtime_heartbeat_high_water(directory, pattern, high):
    """Inspect every existing name with bounded enumeration memory.

    Keep CONTROL/Raw recovery authority exactly as before; no cached high
    water, index of known markers, timestamp inference or skipped prefix.
    """
    with scandir(directory) as entries:
        for entry in entries:
            match = pattern.fullmatch(entry.name)
            if match:
                high = max(high, require_id(int(match[1])))
    return high


def prepare_runtime_heartbeat(runtime, device_id, address_id):
    """Reserve native Raw pairs and mint only a runtime-bound native window."""
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    if type(runtime) is not ProductRuntimeAdmission:
        raise PermissionError("Heartbeat preparation requires trusted parent admission")
    runtime.allocate_target(device_id, address_id, "HEARTBEAT")
    p = runtime.pins
    with runtime.hold_site() as (site, root, held), site.transaction_guard(), runtime.hold_local_source(site) as identity, hold_profile(runtime) as (control, _, local, file_id):
        if local != identity or file_id != runtime._local_profile_id:
            raise PermissionError("Heartbeat local source changed during allocation")
        with site.transaction_guard():
            target = resolve_runtime_target(site, device_id, address_id, source_id=identity.source_id, generation_id=identity.generation_id)
            high = read_native_heartbeat_high_water(site)
        layer = site.directory / "raw"
        base = layer / "heartbeat"
        try:
            base.mkdir()
        except FileExistsError:
            pass
        _, base_id = _pin_raw_object(root, base, held, directory=True)
        forbidden = {root.file_id, p.static_file_id, p.dynamic_file_id, p.tasks_file_id, p.history_file_id,
                     p.raw_layer_id, p.reservation.guard_file_id, control.file_id, file_id}
        if base_id in forbidden:
            raise PermissionError("Heartbeat Raw container aliases enrolled objects")
        forbidden.add(base_id)
        # The independent CONTROL allocation names survive an ordinary DATA
        # restore. CREATE_NEW also rejects any occupied partial old run.
        proof_pattern = re.compile(rf"heartbeat-runtime-site-{site.site_id}-run-([1-9][0-9]*)-allocated\.proof")
        raw_pattern = re.compile(r"run-([1-9][0-9]*)")
        for directory, pattern in ((base, raw_pattern), (control.canonical_root, proof_pattern)):
            high = _scan_runtime_heartbeat_high_water(directory, pattern, high)
        run_id = require_id(high + 1)
        with site.transaction_guard():
            require_unused_native_heartbeat_run(site, run_id)
        allocation = control.canonical_root / f"heartbeat-runtime-site-{site.site_id}-run-{run_id}-allocated.proof"
        _write_proof(control, allocation, dict(kind="netconsole-v2-runtime-heartbeat-allocation", schema=1,
                     launch_id=runtime.launch_id, site_id=str(site.site_id), run_id=str(run_id),
                     source_id=str(identity.source_id), generation_id=str(identity.generation_id)), forbidden)
        folder = base / f"run-{run_id}"
        folder.mkdir()
        _, directory_id = _pin_raw_object(root, folder, held, directory=True)
        if directory_id in forbidden:
            raise PermissionError("Heartbeat Raw run aliases enrolled objects")
        forbidden.add(directory_id)
        slots = []
        for sequence in range(1, _SLOT_COUNT + 1):
            paths = tuple(folder / f"{sequence}.{suffix}" for suffix in ("raw", "receipt"))
            ids = []
            with ExitStack() as writers:
                for path in paths:
                    handle, file = _create_file(root, path, writers, forbidden)
                    _write_marker_handle(handle, b"")
                    forbidden.add(file)
                    ids.append(file)
            for path, expected in zip(paths, ids, strict=True):
                handle, actual = _pin_raw_object(root, path, held)
                if actual != expected or root.api.snapshot_length(handle, 0) != 0:
                    raise PermissionError("Heartbeat runtime Raw pair allocation not confirmed")
            slots.append(TrustedHeartbeatNativeSlot(
                p.reservation, run_id, sequence, identity.source_id, identity.generation_id, target.device_id,
                target.address_id, target.role, target.address, p.static_file_id, p.history_file_id,
                p.raw_layer_id, directory_id, *ids,
            ))
        return RuntimeHeartbeatFactory(runtime, slots=tuple(slots), identity=identity)
