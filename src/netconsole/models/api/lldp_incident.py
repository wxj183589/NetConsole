from typing import Annotated, Literal

from pydantic import StringConstraints

from netconsole.models.api.common import ApiModel

LldpIncidentAction = Literal["processing", "measure", "close"]


class DeviceLldpIncidentActionRequest(ApiModel):
    action: LldpIncidentAction
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class DeviceLldpIncidentActionDTO(ApiModel):
    id: int
    action: LldpIncidentAction
    note: str
    actor: str | None
    actor_source: Literal["local_desktop_account", "unavailable"]
    created_at: str


class DeviceLldpIncidentDTO(ApiModel):
    id: int
    local_interface: str
    neighbor_sysname: str
    neighbor_interface: str
    neighbor_mac: str
    opened_at: str
    recovered_at: str | None
    status: Literal["open", "processing", "recovered", "closed"]
    actions: list[DeviceLldpIncidentActionDTO]


class DeviceLldpIncidentPageDTO(ApiModel):
    items: list[DeviceLldpIncidentDTO]
    total: int
    page: int
    page_size: int
