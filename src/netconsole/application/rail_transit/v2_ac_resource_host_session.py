"""One bounded direct H3C session for an approved AC resource slot."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Event

from netconsole.application.rail_transit.v2_fit_ap_host_session import _check_start, _close_owned, _open_direct
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _reserve_persistent_v2_collector
from netconsole.application.rail_transit.v2_persistent_ac_resources import ApprovedAcResourceSlot, _read_current_address
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample


@dataclass(frozen=True, slots=True, repr=False)
class HostAcResourceSshCredential:
    slot: ApprovedAcResourceSlot
    port: int
    username: str
    password: str

    def __post_init__(self) -> None:
        if (
            type(self.slot) is not ApprovedAcResourceSlot
            or type(self.port) is not int or not 1 <= self.port <= 65535
            or type(self.username) is not str or not 1 <= len(self.username) <= 255 or "\0" in self.username
            or type(self.password) is not str or not 1 <= len(self.password) <= 1024 or "\0" in self.password
        ):
            raise ValueError("explicit scoped AC resource SSH credential required")


HostAcResourceCredentialProvider = Callable[[ApprovedAcResourceSlot], HostAcResourceSshCredential]


@contextmanager
def open_native_ac_resource_ssh_session(
    slot: ApprovedAcResourceSlot, *, credential_provider: HostAcResourceCredentialProvider,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event, connector=None,
) -> Iterator:
    if (
        runtime_mode() is not RuntimeMode.DESKTOP or type(slot) is not ApprovedAcResourceSlot
        or not callable(credential_provider) or type(budget) is not ResourceBudget
        or not callable(sample) or type(stop) is not Event
    ):
        raise PermissionError("AC resource SSH requires exact native Host scope")
    if connector is None:
        from netmiko import ConnectHandler
        connector = ConnectHandler
    if not callable(connector):
        raise ValueError("AC resource SSH requires an explicit Host connector")
    _check_start(stop, budget, sample)
    session = owned = None
    try:
        with _reserve_persistent_v2_collector(
            slot.reservation, approved_static_file_id=slot.static_file_id,
        ) as site:
            if _read_current_address(site, slot.capture) != slot.capture.approved_address:
                raise PermissionError("AC resource SSH target is no longer current")
            try:
                credential = credential_provider(slot)
            except Exception:
                raise PermissionError("approved AC resource SSH credential unavailable") from None
            if type(credential) is not HostAcResourceSshCredential or credential.slot != slot:
                raise PermissionError("AC resource SSH credential differs from approved slot")
            _check_start(stop, budget, sample)
            try:
                session, owned = _open_direct(slot.capture.approved_address, credential, stop, connector=connector)
            finally:
                del credential
        if stop.is_set():
            raise InterruptedError("AC resource SSH setup cancelled")
        yield session
    finally:
        if owned is not None:
            _close_owned(session, owned)
