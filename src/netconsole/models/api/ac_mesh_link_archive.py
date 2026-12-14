from __future__ import annotations

from pydantic import Field

from netconsole.models.api.common import ApiModel


class AcMeshLinkArchiveSourceDTO(ApiModel):
    source_type: str
    site_id: str
    available: bool
    read_only: bool = True
    snapshot_count: int = 0
    link_count: int = 0
    start_time: str = ""
    end_time: str = ""
    raw_snapshot_count: int = 0
    raw_reference_root: str = ""
    legacy_mr_raw_mesh_available: bool = False
    message: str = ""


class AcMeshLinkArchiveSnapshotDTO(ApiModel):
    id: int
    session_id: str
    ac_time: str = ""
    local_time: str = ""
    link_count: int = 0
    parse_status: str = ""
    raw_reference: str = ""


class AcMeshLinkArchiveSnapshotPageDTO(ApiModel):
    items: list[AcMeshLinkArchiveSnapshotDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 30


class AcMeshLinkArchiveLinkDTO(ApiModel):
    id: int
    snapshot_id: int
    session_id: str
    ac_time: str = ""
    peer_name: str = ""
    peer_mac: str = ""
    local_ap_name: str = ""
    local_mac: str = ""
    status: str = ""
    rssi: int | None = None
    rx_packets: int | None = None
    tx_packets: int | None = None
    train_id: str = ""
    train_display_name: str = ""
    train_no: str = ""
    car_end: str = ""
    car_end_label: str = ""
    matched_station: str = ""
    matched_ap_name: str = ""
    match_method: str = ""
    raw_reference: str = ""


class AcMeshLinkArchiveLinkPageDTO(ApiModel):
    items: list[AcMeshLinkArchiveLinkDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 100
    next_cursor: str | None = None


__all__ = [
    "AcMeshLinkArchiveLinkDTO", "AcMeshLinkArchiveLinkPageDTO",
    "AcMeshLinkArchiveSnapshotDTO", "AcMeshLinkArchiveSnapshotPageDTO",
    "AcMeshLinkArchiveSourceDTO",
]
