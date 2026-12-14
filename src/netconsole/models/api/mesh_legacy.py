from __future__ import annotations

from typing import Any

from pydantic import Field

from netconsole.models.api.common import ApiModel


class LegacyMeshV1SourceDTO(ApiModel):
    source_id: str
    display_name: str
    schema_version: str = "1"
    session_count: int = 0
    link_count: int = 0
    event_count: int = 0
    read_only: bool = True


class LegacyMeshV1SummaryDTO(ApiModel):
    site_id: str
    available: bool = False
    database_count: int = 0
    readable_database_count: int = 0
    unsupported_database_count: int = 0
    session_count: int = 0
    link_count: int = 0
    event_count: int = 0
    schema_versions: list[str] = Field(default_factory=list)
    sources: list[LegacyMeshV1SourceDTO] = Field(default_factory=list)
    read_only: bool = True
    message: str = ""


class LegacyMeshV1SessionDTO(ApiModel):
    session_ref: str
    source_id: str
    source_name: str
    raw_session_id: str
    radio: int | None = None
    peer_mac: str = ""
    first_sample_time: str = ""
    last_sample_time: str = ""
    sample_count: int = 0
    active_sample_count: int = 0
    standby_sample_count: int = 0
    schema_version: str = "1"
    capabilities: list[str] = Field(default_factory=lambda: ["links", "events", "replay"])
    read_only: bool = True


class LegacyMeshV1SessionPageDTO(ApiModel):
    items: list[LegacyMeshV1SessionDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    read_only: bool = True


class LegacyMeshV1ReplayPageDTO(ApiModel):
    session_ref: str
    source_id: str
    raw_session_id: str
    page: int = 1
    page_size: int = 100
    link_total: int = 0
    event_total: int = 0
    links: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
    has_more_links: bool = False
    read_only: bool = True
