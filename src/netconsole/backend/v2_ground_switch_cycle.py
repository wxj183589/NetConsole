"""Adapt a launch-local Ground selection to the native Catalog switch cycle."""

from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_switch_ports import confirmed_switch_port_vendor
from netconsole.backend.v2_persistent_collection_admission import CatalogCollectionNotStarted
from netconsole.backend.v2_product_quick_ping_batch import parse_quick_ping_batch
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
from netconsole.core.v2_integer_identity import encode_id
from netconsole.core.v2_unattended_plan_contract import validate_unattended_switch_operations
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
from netconsole.repositories.v2_switch_collection_admission import require_switch_device_available


SWITCH_CYCLE_OWNERS = {"SWITCH_LLDP": "switch_lldp", "SWITCH_PORT_INVENTORY": "switch_port_inventory"}
SWITCH_CYCLE_RESULT_OWNER = "switch_collection"
SWITCH_ROUND_UNCONFIRMED = "SWITCH_ROUND_UNCONFIRMED"


def parse_unattended_switch_targets(raw):
    """Accept only bounded, explicit switch operations and exact decimal IDs."""
    if type(raw) is not list or len(raw) > 4:
        raise ValueError("select at most two devices and four switch operations")
    targets = []
    for row in raw:
        if (type(row) is not dict or set(row) != {"operation", "device_id", "address_id"}
                or type(row["operation"]) is not str or row["operation"] not in SWITCH_CYCLE_OWNERS):
            raise ValueError("select an exact switch operation and address")
        target, = parse_quick_ping_batch({"targets": [{"device_id": row["device_id"], "address_id": row["address_id"]}]})
        targets.append((row["operation"], target.device_id, target.address_id))
    validate_unattended_switch_operations(targets)
    return tuple(targets)


def reserve_ground_switch_cycle(service, runtime, targets, *, expected_endpoints=None):
    """Recheck the reviewed endpoints and current credentials before reserving."""
    if (service is None or not service.site.active() or service.site.site_id != runtime.enrollment.site_id
            or service.site.directory != runtime.enrollment.root / str(runtime.enrollment.site_id)):
        raise PermissionError("current Ground switch owner unavailable")
    credentials = ProductSshCredentialStore(runtime)
    selected = dict.fromkeys((device, address) for _, device, address in targets)
    if expected_endpoints is not None and expected_endpoints.keys() != selected.keys():
        raise ValueError("each Ground switch selection requires its reviewed endpoint")
    previews = {}
    with runtime.hold_site() as (site, _, __), site.transaction_guard(), runtime.hold_local_source(site) as source:
        source_scope = source.source_id, source.generation_id
        for device, address in selected:
            target = preview_runtime_target(site, device, address)
            if target.kind != "switch":
                raise PermissionError("Ground switch selection requires a current switch")
            if expected_endpoints is not None and expected_endpoints[device, address] != (target.role, target.address):
                raise PermissionError("reviewed Ground switch endpoint changed")
            confirmed_switch_port_vendor(site, device)
            require_switch_device_available(site, source_id=source.source_id, generation_id=source.generation_id, device_id=device)
            previews[device, address] = target
    for target in previews.values():
        status = credentials.status(target.device_id, target.address_id)
        if (status["configured"], status["unreadable"], status["role"], status["address"]) != (
            True, False, target.role, target.address,
        ):
            raise PermissionError("current saved SSH credential required for the selected switch address")
    cycle = service.reserve_cycle(targets, expected_targets=previews)
    try:
        cycle.persist_origin(runtime, source_scope)
    except (OSError, ValueError, RuntimeError, TypeError, DatabaseError):
        cycle.stop()
        raise
    return GroundSwitchCycle(cycle, targets)


def _wire_evidence(evidence):
    return [{
        "operation": item.operation, "outcome": item.outcome, "role": item.role,
        "task_id": encode_id(item.task_id), "session_id": encode_id(item.session_id),
        "device_id": encode_id(item.device_id), "address_id": encode_id(item.address_id),
        "source_id": encode_id(item.source_id), "generation_id": encode_id(item.generation_id),
        "fact_count": item.fact_count, "raw_receipt_sha256": item.raw_receipt_sha256,
    } for item in evidence]


class GroundSwitchCycle:
    def __init__(self, cycle, targets):
        self._cycle = cycle
        self._target_count = len(targets)
        self.reserved_owners = tuple(dict.fromkeys(SWITCH_CYCLE_OWNERS[operation] for operation, _, _ in targets))

    @property
    def cycle_id(self):
        return self._cycle.cycle_id

    def last_round_items(self):
        """Return native evidence already confirmed, including results recovered at stop."""
        return _wire_evidence(self._cycle.last_round_evidence)

    def close_admission(self):
        self._cycle.close_admission()

    def begin_ac_round(self, batch_id, *, activation_sha256):
        self._cycle.begin_ac_round(batch_id, activation_sha256=activation_sha256)

    def run_round(self, *, ac_batch_id=None, confirm_listener=None):
        """Provide a round result for the existing Ground continuation."""
        try:
            evidence = self._cycle.run_round(ac_batch_id=ac_batch_id, confirm_listener=confirm_listener)
        except (CatalogCollectionNotStarted, OSError, RuntimeError, ValueError, DatabaseError):
            return [{"owner": SWITCH_CYCLE_RESULT_OWNER, "status": "UNCONFIRMED", "items": self.last_round_items()}], SWITCH_ROUND_UNCONFIRMED
        result, fault = self._confirmed_round_result(_wire_evidence(evidence))
        return [result], fault

    def drained_round_result(self):
        return self._confirmed_round_result(self.last_round_items())

    def _confirmed_round_result(self, items):
        if len(items) == self._target_count and all(item["outcome"] == "OBSERVED" for item in items):
            status, fault = "COMPLETED", None
        elif all(item["outcome"] == "CANCELLED" for item in items):
            status, fault = "CANCELLED", "SWITCH_ROUND_INCOMPLETE"
        else:
            status, fault = "PARTIAL", "SWITCH_ROUND_INCOMPLETE"
        return {"owner": SWITCH_CYCLE_RESULT_OWNER, "status": status, "items": items}, fault

    def stop(self):
        """Retry the same native handle until its exact work drains."""
        return self._cycle.stop()
