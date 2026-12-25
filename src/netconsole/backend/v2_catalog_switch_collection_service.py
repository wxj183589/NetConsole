"""Exact runtime child operations for Catalog switch collection owners."""

from netconsole.backend.v2_product_runtime_ssh_drain import run_native_finite_ssh_collection
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import require_id


_OWNER_TYPES = {
    "SWITCH_LLDP": ProductRuntimeSwitchLldpCoordinator,
    "SWITCH_PORT_INVENTORY": ProductRuntimeSwitchPortCoordinator,
}


class CatalogSwitchCollectionService:
    """Expose only exact single-target operations through existing Catalog owners."""

    def __init__(self, site, scheduler: CollectionScheduler, *, lldp_owner=None, port_owner=None):
        if type(scheduler) is not CollectionScheduler:
            raise ValueError("switch child service requires the shared Catalog scheduler")
        self.site = site
        self.scheduler = scheduler
        self._owners = {
            "SWITCH_LLDP": lldp_owner,
            "SWITCH_PORT_INVENTORY": port_owner,
        }
        for operation, owner in self._owners.items():
            expected = _OWNER_TYPES[operation]
            if owner is not None and (type(owner) is not expected or owner.operation != operation):
                raise ValueError("switch child service owner operation differs")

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
            and owner is not None
        )

    def prepare(self, operation, device_id, address_id, dispatch_id):
        """Prepare one exact owner without connecting or accepting credentials."""
        require_id(device_id)
        require_id(address_id)
        return self._owner(operation).prepare(device_id, address_id, dispatch_id)

    def run(self, operation, device_id, address_id, dispatch_id):
        """Run one prepared owner through the Catalog's shared finite scheduler."""
        require_id(device_id)
        require_id(address_id)
        owner = self._owner(operation)
        if not owner.has_request(dispatch_id):
            raise PermissionError("original exact switch child dispatch required")
        return run_native_finite_ssh_collection(
            self.scheduler,
            site=self.site,
            operation=operation,
            device_id=device_id,
            address_id=address_id,
            dispatch_id=dispatch_id,
            runtime_owner=owner,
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
