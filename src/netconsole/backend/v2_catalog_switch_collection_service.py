"""Exact runtime child operations for Catalog switch collection owners."""

from collections import OrderedDict
from threading import Lock

from netconsole.backend.v2_product_runtime_ssh_drain import run_native_finite_ssh_collection
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.backend.v2_product_switch_cycle import SwitchCollectionCycle
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_product_runtime_targets import RuntimeTargetPreview


_OWNER_TYPES = {
    "SWITCH_LLDP": ProductRuntimeSwitchLldpCoordinator,
    "SWITCH_PORT_INVENTORY": ProductRuntimeSwitchPortCoordinator,
}
_FIXED_TERMINAL_LIMIT = 64


class CatalogSwitchCollectionService:
    """Coordinate preparations and dispatch through the existing Catalog owners."""

    def __init__(self, site, scheduler: CollectionScheduler, *, lldp_owner=None, port_owner=None):
        if type(scheduler) is not CollectionScheduler:
            raise ValueError("switch child service requires the shared Catalog scheduler")
        self.site = site
        self.scheduler = scheduler
        self._lock = Lock()
        self._cycle = None
        self._fixed_devices: set[int] = set()
        self._fixed_dispatches = {}
        self._fixed_terminal = OrderedDict()
        self._owners = {
            "SWITCH_LLDP": lldp_owner,
            "SWITCH_PORT_INVENTORY": port_owner,
        }
        for operation, owner in self._owners.items():
            expected = _OWNER_TYPES[operation]
            if owner is not None and (type(owner) is not expected or owner.operation != operation
                                      or owner._admission.enrollment.site_id != site.site_id):
                raise ValueError("switch child service owner operation differs")
        for owner in self._owners.values():
            if owner is not None:
                owner.bind_switch_collection_service(self)

    def _owner(self, operation):
        if type(operation) is not str or operation not in _OWNER_TYPES:
            raise PermissionError("exact switch child operation required")
        owner = self._owners[operation]
        if owner is None:
            raise PermissionError("exact runtime switch child owner unavailable")
        return owner

    def matches(self, site, scheduler, operation, owner):
        return (
            self.site is site
            and self.scheduler is scheduler
            and operation in _OWNER_TYPES
            and self._owners.get(operation) is owner
        )

    def prepare(self, operation, device_id, address_id, dispatch_id):
        """Prepare one exact owner without connecting or accepting credentials."""
        require_id(device_id)
        require_id(address_id)
        return self._owner(operation).prepare(device_id, address_id, dispatch_id)

    def _require_unreserved(self, device_id):
        if self._cycle is not None and device_id in self._cycle.devices:
            raise PermissionError("switch device is reserved by a collection cycle")

    def reserve_cycle(self, targets, *, expected_targets=None):
        """Reserve one or two exact devices across both switch operations."""
        if type(targets) is not tuple or not 1 <= len(targets) <= 4:
            raise ValueError("bounded switch cycle targets required")
        addresses = {}
        selections = set()
        for target in targets:
            if type(target) is not tuple or len(target) != 3:
                raise ValueError("exact switch cycle target required")
            operation, device_id, address_id = target
            self._owner(operation)
            require_id(device_id)
            require_id(address_id)
            if addresses.setdefault(device_id, address_id) != address_id or (operation, device_id) in selections:
                raise ValueError("switch cycle requires one address and distinct operations per device")
            selections.add((operation, device_id))
        if len(addresses) > 2:
            raise ValueError("switch cycle requires at most two devices")
        previews = {} if expected_targets is None else dict(expected_targets)
        if expected_targets is not None and (
            previews.keys() != addresses.items()
            or any(type(preview) is not RuntimeTargetPreview for preview in previews.values())
        ):
            raise ValueError("exact preview required for each reserved switch selection")
        reserved_targets = tuple(
            (operation, device, address, previews.get((device, address))) for operation, device, address in targets
        )
        devices = frozenset(addresses)
        with self._lock:
            if not self.site.active():
                raise PermissionError("switch collection site lease ended")
            if self._cycle is not None or devices & self._fixed_devices or any(
                devices & owner.unresolved_switch_devices() for owner in self._owners.values() if owner is not None
            ):
                raise RuntimeError("switch cycle or device already occupied")
            self._cycle = SwitchCollectionCycle(self, reserved_targets, devices)
            return self._cycle

    def _require_cycle(self, cycle):
        with self._lock:
            if self._cycle is not cycle:
                raise PermissionError("exact switch collection cycle required")

    def _release_cycle(self, cycle):
        with self._lock:
            if self._cycle is not cycle:
                raise PermissionError("exact switch collection cycle required")
            self._cycle = None

    def run(self, operation, device_id, address_id, dispatch_id):
        """Run one prepared owner through the Catalog's shared finite scheduler."""
        require_id(device_id)
        require_id(address_id)
        owner = self._owner(operation)
        if not owner.has_request(dispatch_id):
            raise PermissionError("original exact switch child dispatch required")
        return self._run(owner, device_id, address_id, dispatch_id)

    def run_fixed(self, operation, owner, dispatch_id):
        """Register an approved fixed dispatch before it enters the shared scheduler."""
        request = owner.request
        device_id = require_id(request.device_id)
        address_id = require_id(request.address_id)
        if (operation not in _OWNER_TYPES or request.site_id != self.site.site_id
                or type(dispatch_id) is not str or len(dispatch_id) != 32):
            raise PermissionError("exact fixed switch scope required")
        with self._lock:
            self._require_unreserved(device_id)
            if device_id in self._fixed_devices:
                raise RuntimeError("fixed switch device already occupied")
            if dispatch_id in self._fixed_dispatches or dispatch_id in self._fixed_terminal:
                raise PermissionError("fixed switch dispatch already registered")
            self._fixed_devices.add(device_id)
            self._fixed_dispatches[dispatch_id] = (operation, device_id, address_id, owner)
        try:
            return run_native_finite_ssh_collection(
                self.scheduler, site=self.site, operation=operation, device_id=device_id,
                address_id=address_id, dispatch_id=dispatch_id, fixed_owner=owner,
            )
        finally:
            parked = self.scheduler.owns_parked_device(f"{self.site.site_id}:{device_id}", owner)
            if not parked:
                terminal = self._fixed_terminal_readback(operation, device_id, address_id, owner)
                with self._lock:
                    self._fixed_devices.discard(device_id)
                    self._fixed_dispatches.pop(dispatch_id, None)
                    if terminal is not None:
                        self._fixed_terminal[dispatch_id] = terminal
                        self._fixed_terminal.move_to_end(dispatch_id)
                        while len(self._fixed_terminal) > _FIXED_TERMINAL_LIMIT:
                            self._fixed_terminal.popitem(last=False)

    def _fixed_terminal_readback(self, operation, device_id, address_id, owner):
        """Keep verified scalar evidence after releasing a completed fixed owner."""
        task_id = owner.last_task_id
        proof = owner._readback
        if task_id is None or proof is None:
            return None
        session_id = owner._grant.slot.session_id
        if (proof.admission.task_id, proof.admission.session_id, proof.admission.operation,
                proof.admission.device_id, proof.admission.address_id) != (
            task_id, session_id, operation, device_id, address_id,
        ):
            return None
        state = "COMPLETED" if proof.outcome == "OBSERVED" else proof.outcome
        if state not in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"}:
            return None
        receipt = None
        if proof.receipt_sha256:
            try:
                evidence = owner.read_collection_evidence(task_id)
            except (OSError, RuntimeError, ValueError):
                return None
            if (evidence.item.task_id, evidence.item.session_id, evidence.item.operation,
                    evidence.item.device_id, evidence.item.address_id, evidence.item.outcome,
                    evidence.item.fact_count, evidence.item.raw_receipt_sha256) != (
                task_id, session_id, operation, device_id, address_id, proof.outcome, proof.count,
                proof.receipt_sha256,
            ):
                return None
            receipt = evidence.item.raw_receipt_sha256
        return (operation, device_id, address_id, task_id, session_id, state, proof.outcome, proof.count, receipt)

    def cancel_fixed(self, operation, device_id, address_id, dispatch_id):
        """Stop only the fixed grant currently bound to this exact dispatch."""
        require_id(device_id)
        require_id(address_id)
        with self._lock:
            selected = self._fixed_dispatches.get(dispatch_id)
            terminal = self._fixed_terminal.get(dispatch_id)
        if selected is None:
            if terminal is None or terminal[:3] != (operation, device_id, address_id):
                raise PermissionError("original fixed switch dispatch required")
            from netconsole.core.v2_integer_identity import encode_id

            return {
                "state": terminal[5], "outcome": terminal[6],
                "task_id": encode_id(terminal[3]), "session_id": encode_id(terminal[4]),
                "fact_count": terminal[7], "raw_receipt_sha256": terminal[8], "drain": "DRAINED",
            }
        if selected[:3] != (operation, device_id, address_id):
            raise PermissionError("original fixed switch dispatch required")
        owner = selected[3]
        owner.request_shutdown()
        from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id

        key = catalog_collection_job_id(operation, self.site.site_id, device_id)
        self.scheduler.cancel_owned(
            key, owner,
        )
        task_id = owner.last_task_id
        if task_id is None:
            drained = owner.shutdown_drained and not self.scheduler.owns_job(key, owner)
            return {
                "state": "CANCELLED" if drained else "RUNNING",
                "outcome": "CANCELLED" if drained else None,
                "task_id": None, "session_id": None, "fact_count": None,
                "raw_receipt_sha256": None, "drain": "DRAINED" if drained else "DRAIN_PENDING",
            }
        from netconsole.core.v2_integer_identity import encode_id

        proof = owner._readback
        session_id = owner._grant.slot.session_id
        if proof is not None and (proof.admission.task_id, proof.admission.session_id, proof.admission.operation) != (
            task_id, session_id, operation,
        ):
            raise PermissionError("fixed switch task differs from its original session")
        state = "RUNNING" if proof is None else (
            "COMPLETED" if proof.outcome == "OBSERVED" else proof.outcome
        )
        outcome = None if proof is None else proof.outcome
        fact_count = None if proof is None else proof.count
        drained = (owner.shutdown_drained and not self.scheduler.owns_job(key, owner)
                   and proof is not None and state in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"})
        receipt = None
        if drained and proof.receipt_sha256:
            try:
                evidence = owner.read_collection_evidence(task_id)
                if (evidence.item.task_id, evidence.item.session_id, evidence.item.operation,
                        evidence.item.outcome, evidence.item.fact_count) == (
                    task_id, session_id, operation, outcome, fact_count,
                ):
                    receipt = evidence.item.raw_receipt_sha256
            except (OSError, RuntimeError, ValueError):
                pass
        return {
            "state": state, "outcome": outcome,
            "task_id": encode_id(task_id), "session_id": encode_id(session_id),
            "fact_count": fact_count, "raw_receipt_sha256": receipt,
            "drain": "DRAINED" if drained else "DRAIN_PENDING",
        }

    def _run(self, owner, device_id, address_id, dispatch_id, *, connection_hold_stop=None,
             admission_active=lambda: True, prepare_connection=None):
        return run_native_finite_ssh_collection(
            self.scheduler,
            site=self.site,
            operation=owner.operation,
            device_id=device_id,
            address_id=address_id,
            dispatch_id=dispatch_id,
            runtime_owner=owner,
            connection_hold_stop=connection_hold_stop,
            admission_active=admission_active,
            prepare_connection=prepare_connection,
        )

    def recover(self, operation, device_id, address_id, dispatch_id):
        """Recover only the retained exact owner's drain state."""
        require_id(device_id)
        require_id(address_id)
        owner = self._owner(operation)
        if not owner.has_request(dispatch_id):
            raise PermissionError("original exact switch child dispatch required")
        return owner.recover_exact(device_id, address_id, dispatch_id)

    def cancel(self, operation, device_id, address_id, dispatch_id):
        """Cancel only the exact persisted task admitted by the retained owner."""
        require_id(device_id)
        require_id(address_id)
        owner = self._owner(operation)
        selected = owner.exact_dispatch_owner(device_id, address_id, dispatch_id)
        admission = selected._drain_admission()
        return owner.cancel_exact_task(self.scheduler, admission.task_id, admission.session_id)
