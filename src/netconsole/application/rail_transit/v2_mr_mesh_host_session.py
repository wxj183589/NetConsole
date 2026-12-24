"""Finite direct SSH transport for the independently authorized MR command."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Event

from netconsole.application.rail_transit.v2_fit_ap_host_session import _check_start, _close_owned, _open_direct
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _reserve_persistent_v2_collector
from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import ApprovedMrMeshRawSlot
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_mr_mesh_link import current_mr_mesh_scope


@dataclass(frozen=True, slots=True, repr=False)
class HostMrMeshSshCredential:
    slot: ApprovedMrMeshRawSlot
    port: int
    username: str
    password: str

    def __post_init__(self):
        if (
            type(self.slot) is not ApprovedMrMeshRawSlot
            or type(self.port) is not int or not 1 <= self.port <= 65535
            or type(self.username) is not str or not 1 <= len(self.username) <= 255 or "\0" in self.username
            or type(self.password) is not str or not 1 <= len(self.password) <= 1024 or "\0" in self.password
        ):
            raise ValueError("exact ephemeral MR Mesh-Link SSH credential required")


HostMrMeshCredentialProvider = Callable[[ApprovedMrMeshRawSlot], HostMrMeshSshCredential]


@contextmanager
def open_native_mr_mesh_ssh_session(
    slot: ApprovedMrMeshRawSlot, *, credential_provider: HostMrMeshCredentialProvider,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event, connector=None,
) -> Iterator:
    if (
        runtime_mode() is not RuntimeMode.DESKTOP or type(slot) is not ApprovedMrMeshRawSlot
        or not callable(credential_provider) or type(budget) is not ResourceBudget
        or not callable(sample) or type(stop) is not Event
    ):
        raise PermissionError("MR Mesh-Link SSH requires exact native Host scope")
    if connector is None:
        from netmiko import ConnectHandler
        connector = ConnectHandler
    if not callable(connector):
        raise ValueError("MR Mesh-Link requires a Host connector")
    _check_start(stop, budget, sample)
    session = owned = None
    try:
        with _reserve_persistent_v2_collector(
            slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
        ) as site:
            address, state = current_mr_mesh_scope(site, slot.target, slot.task_id, slot.session_id,operation=slot.operation)
            if address != slot.address or state != "RUNNING":
                raise PermissionError("MR Mesh-Link SSH target/task no longer current")
            try:
                credential = credential_provider(slot)
            except Exception:
                raise PermissionError("approved MR Mesh-Link SSH credential unavailable") from None
            if type(credential) is not HostMrMeshSshCredential or credential.slot != slot:
                raise PermissionError("MR Mesh-Link credential differs from approved slot")
            _check_start(stop, budget, sample)
            try:
                session, owned = _open_direct(slot.address, credential, stop, connector=connector)
            finally:
                del credential
        if stop.is_set():
            raise InterruptedError("MR Mesh-Link SSH setup cancelled")
        yield session
    finally:
        if owned is not None:
            _close_owned(session, owned)
