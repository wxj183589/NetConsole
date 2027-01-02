from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr

from netconsole.models.api.common import ApiModel


class SiteCreateRequest(ApiModel):
    site_id: str = Field(min_length=1, max_length=63)
    display_name: str = Field(min_length=1, max_length=128)
    remark: str = Field(default="", max_length=500)
    activate: bool = False
    authorization_token: str = Field(default="", max_length=128)


class SiteActivateRequest(ApiModel):
    confirmed: bool = True
    authorization_token: str = Field(default="", max_length=128)


class SiteUpdateRequest(ApiModel):
    display_name: str = Field(min_length=1, max_length=64)
    line_name: str | None = Field(default=None, max_length=128)
    project_type: str | None = Field(default=None, max_length=128)
    authorization_token: str = Field(default="", max_length=128)


class SiteSSHRelayUpdateRequest(ApiModel):
    enabled: bool = False
    host: str = Field(default="", max_length=255)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(default="", max_length=128)
    password: SecretStr | None = Field(default=None, repr=False)


class SiteSSHRelayResponse(ApiModel):
    site_id: str
    enabled: bool
    host: str
    port: int
    username: str
    credential_ref: str
    revision: str
    password_configured: bool
    complete: bool
    runtime_status: str = "DISABLED"
    runtime_message: str = ""
    host_key_status: str = ""
    host_key_fingerprint_sha256: str = ""
    host_key_updated_at: str = ""


class SiteTrashRequest(ApiModel):
    confirm_display_name: str = Field(min_length=1, max_length=128)
    authorization_token: str = Field(default="", max_length=128)


class SiteTrashResponse(ApiModel):
    site_id: str
    display_name: str
    trash_path: str
    recoverable: bool


class SiteMigrateRequest(ApiModel):
    destination_root: str = Field(min_length=1, max_length=32_767)


class SiteExportRequest(ApiModel):
    destination_path: str = Field(default="", max_length=32_767)
    package_type: Literal[
        "full_migration", "sanitized_share", "field_collection", "collection_return", "lightweight"
    ] = "full_migration"
    table_preferences: dict[str, object] = Field(default_factory=dict)


class SiteBatchLightweightExportRequest(ApiModel):
    destination_path: str = Field(min_length=1, max_length=32_767)
    site_ids: list[str] = Field(min_length=1, max_length=100)
    table_preferences: dict[str, object] = Field(default_factory=dict)


class SiteCollectionReturnAuthority(ApiModel):
    """Pin obtained outside the return ZIP from the issuer and the collecting party."""

    package_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    site_uuid: str = Field(min_length=1, max_length=64)
    baseline_id: str = Field(min_length=36, max_length=36)
    source_package_id: str = Field(min_length=36, max_length=36)


class SiteImportInspectRequest(ApiModel):
    package_path: str = Field(min_length=1, max_length=32_767)
    target_site_id: str = Field(default="", max_length=63)
    return_authority: SiteCollectionReturnAuthority | None = None


class SiteConflictResolution(ApiModel):
    conflict_id: str = Field(min_length=1, max_length=128)
    choice: Literal["local", "returned", "manual"]
    manual_value: object | None = None


class SiteImportRequest(ApiModel):
    return_authority: SiteCollectionReturnAuthority | None = None
    engineering_preview_token: str = Field(default="", max_length=64)
    package_path: str = Field(min_length=1, max_length=32_767)
    site_id: str = Field(default="", max_length=63)
    display_name: str = Field(default="", max_length=128)
    replace_site_id: str = Field(default="", max_length=63)
    raw_only: bool = False
    conflict_resolutions: list[SiteConflictResolution] = Field(
        default_factory=list, max_length=2_000
    )
    authorization_token: str = Field(default="", max_length=128)


class DataRootPathRequest(ApiModel):
    path: str = Field(min_length=1, max_length=32_767)
    authorization_token: str = Field(default="", max_length=128)


class SiteTaskResponse(ApiModel):
    task_id: str
    task_type: str


class SiteCleanupApplyRequest(ApiModel):
    cleanup_token: str = Field(min_length=16, max_length=128)
    confirmed: bool = False
    authorization_token: str = Field(default="", max_length=128)


class SiteCleanupRestoreRequest(ApiModel):
    confirmed: bool = False
    authorization_token: str = Field(default="", max_length=128)


class SiteDemoRebuildRequest(ApiModel):
    confirmed: bool = False
    allow_user_data: bool = False
    authorization_token: str = Field(default="", max_length=128)


class SiteAuditSummaryResponse(ApiModel):
    display_name: str
    site_id: str
    total_size: int
    file_count: int
    directory_count: int
    is_current: bool
    is_registered: bool
    is_referenced_by_bootstrap: bool
    is_demo: bool
    managed_demo: bool
    demo_seed_version: str
    migration_status: str
    raw_log_count: int
    parsed_database_count: int
    report_count: int
    artifact_count: int
    task_count: int
    online_mr_session_count: int
    mesh_source_count: int
    unique_business_data: bool
    duplicate_candidates: list[str]
    referenced_records: list[str]
    classification: str
    recommended_action: str
    can_delete: bool
    safe_to_replace: bool
    demo_pristine: bool = False
    legacy_demo_replaceable: bool = False
    unsafe_entry_count: int = 0
    unknown_file_count: int = 0


class SiteCleanupPlanResponse(ApiModel):
    cleanup_token: str
    site_id: str
    classification: str
    blocking_reasons: list[str]
    recoverable: bool
    can_delete: bool


class SiteRetentionExecuteRequest(ApiModel):
    scan_token: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    candidate_ids: list[str] = Field(min_length=1, max_length=500)
    confirmed: bool = False
    authorization_token: str = Field(default="", max_length=128)


class SiteRetentionCandidateResponse(ApiModel):
    candidate_id: str
    category: str
    relative_path: str
    display_name: str
    size_bytes: int
    estimated_release_bytes: int
    age_days: int
    status: str
    recommended_action: str
    safe: bool
    reason: str
    details: dict[str, object] = Field(default_factory=dict)


class SiteRetentionSummaryResponse(ApiModel):
    total_bytes: int
    current_database_bytes: int
    raw_bytes: int
    parsed_bytes: int
    backup_bytes: int
    other_bytes: int
    safe_cleanup_bytes: int
    compressible_bytes: int
    actionable_count: int


class SiteRetentionReportResponse(ApiModel):
    scan_token: str
    site_id: str
    display_name: str
    generated_at: str
    policy: dict[str, object]
    summary: SiteRetentionSummaryResponse
    candidates: list[SiteRetentionCandidateResponse]


__all__ = [
    "DataRootPathRequest",
    "SiteActivateRequest",
    "SiteUpdateRequest",
    "SiteSSHRelayUpdateRequest",
    "SiteSSHRelayResponse",
    "SiteTrashRequest",
    "SiteTrashResponse",
    "SiteCreateRequest",
    "SiteExportRequest",
    "SiteConflictResolution",
    "SiteImportInspectRequest",
    "SiteImportRequest",
    "SiteMigrateRequest",
    "SiteTaskResponse",
    "SiteCleanupApplyRequest",
    "SiteCleanupRestoreRequest",
    "SiteDemoRebuildRequest",
    "SiteAuditSummaryResponse",
    "SiteCleanupPlanResponse",
    "SiteRetentionCandidateResponse",
    "SiteRetentionExecuteRequest",
    "SiteRetentionReportResponse",
    "SiteRetentionSummaryResponse",
]
