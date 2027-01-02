"""One independently scoped ephemeral SSH session for an approved switch capture."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from threading import Event
from typing import Protocol

from netconsole.application.rail_transit.v2_fit_ap_host_session import (
    _check_start, _close_owned, _open_direct,
)
from netconsole.application.rail_transit.v2_integer_trackside_switch import _read_current_switch_address
from netconsole.application.rail_transit.v2_persistent_switch_lldp import (
    ApprovedSwitchLldpSlot, _held_switch_capture_scope, _pin_switch_dynamic,
)
from netconsole.application.rail_transit.v2_persistent_switch_port_capture import (
    ApprovedSwitchPortSlot, _held_switch_port_capture_scope,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.services.netmiko_params import H3C_NETMIKO_DEVICE_TYPE, ZTE_NETMIKO_DEVICE_TYPE


class H3cSwitchSession(Protocol):
    host: str

    def send_command_timing(self, command: str, **kwargs) -> str: ...


@dataclass(frozen=True, slots=True, repr=False)
class HostSwitchSshCredential:
    slot: ApprovedSwitchLldpSlot
    port: int
    username: str
    password: str

    def __post_init__(self):
        if (
            type(self.slot) is not ApprovedSwitchLldpSlot or self.slot.static_file_id is None
            or type(self.port) is not int or not 1 <= self.port <= 65535
            or type(self.username) is not str or not 1 <= len(self.username) <= 255 or "\0" in self.username
            or type(self.password) is not str or not 1 <= len(self.password) <= 1024 or "\0" in self.password
        ):
            raise ValueError("explicit scoped switch SSH credential required")


HostSwitchCredentialProvider = Callable[[ApprovedSwitchLldpSlot], HostSwitchSshCredential]


@contextmanager
def _held_switch_port_ssh_scope(slot: ApprovedSwitchLldpSlot, port_slot: ApprovedSwitchPortSlot):
    target = port_slot.target
    request = slot.request
    if (
        slot.reservation, slot.static_file_id, slot.dynamic_file_id, slot.session_id,
        slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id,
        request.site_id, request.source_id, request.generation_id, request.device_id, request.address_id,
        slot.approved_address,
    ) != (
        port_slot.reservation, port_slot.static_file_id, port_slot.dynamic_file_id, port_slot.session_id,
        port_slot.raw_directory_id, port_slot.raw_file_id, port_slot.receipt_file_id,
        target.site_id, target.source_id, target.generation_id, target.device_id, target.address_id,
        target.approved_address,
    ):
        raise PermissionError("switch port SSH credential scope differs from the approved capture")
    with _held_switch_port_capture_scope(port_slot) as (root, site, held, _):
        with site.transaction_guard(), closing(site._open("static")) as static:
            if _read_current_switch_address(static, request) != (target.approved_address,):
                raise PermissionError("switch port SSH target is no longer current")
        _pin_switch_dynamic(root, site, slot, held)
        yield


@contextmanager
def open_native_switch_ssh_session(
    slot: ApprovedSwitchLldpSlot, *, credential_provider: HostSwitchCredentialProvider,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event, connector=None, vendor="H3C",
    port_slot: ApprovedSwitchPortSlot | None = None,
) -> Iterator:
    if (
        runtime_mode() is not RuntimeMode.DESKTOP or type(slot) is not ApprovedSwitchLldpSlot
        or slot.static_file_id is None or not callable(credential_provider)
        or type(budget) is not ResourceBudget or not callable(sample) or type(stop) is not Event
    ):
        raise PermissionError("switch SSH requires exact native Host scope")
    if port_slot is not None and (type(port_slot) is not ApprovedSwitchPortSlot or port_slot.target.vendor != vendor):
        raise PermissionError("switch port SSH requires an exact native capture slot and vendor")
    device_type = {"H3C": H3C_NETMIKO_DEVICE_TYPE, "ZTE": ZTE_NETMIKO_DEVICE_TYPE}.get(vendor)
    if device_type is None:
        raise PermissionError("switch SSH vendor is unsupported")
    if connector is None:
        from netmiko import ConnectHandler

        connector = ConnectHandler
    if not callable(connector):
        raise ValueError("switch SSH requires an explicit Host connector")
    _check_start(stop, budget, sample)
    session = owned = None
    try:
        # The guard, exact current Static target, Dynamic and empty Raw pair
        # must all verify before the independent credential is even requested.
        capture_scope = _held_switch_capture_scope(slot) if port_slot is None else _held_switch_port_ssh_scope(slot, port_slot)
        with capture_scope:
            try:
                credential = credential_provider(slot)
            except Exception:
                raise PermissionError("approved switch SSH credential unavailable") from None
            if type(credential) is not HostSwitchSshCredential or credential.slot != slot:
                raise PermissionError("switch SSH credential differs from approved request")
            _check_start(stop, budget, sample)
            try:
                session, owned = _open_direct(slot.approved_address, credential, stop, connector=connector, device_type=device_type)
                # Netmiko timing acquisition starts with any pending bytes.
                # Drain setup-only prompt fragments before issuing the first
                # capture command; captured command text stays unmodified.
                session.clear_buffer(backoff=False)
            finally:
                del credential
        if stop.is_set():
            raise InterruptedError("switch SSH setup cancelled")
        yield session
    finally:
        if owned is not None:
            _close_owned(session, owned)
