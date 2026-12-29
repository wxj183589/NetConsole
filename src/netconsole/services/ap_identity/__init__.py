from typing import TYPE_CHECKING

from netconsole.models.ap_identity_index import (
    ApIdentityBatchResult,
    ApIdentityRevisionState,
)

from .adapters import (
    candidate_from_ap_entity_row,
    candidate_from_extension_row,
    candidate_from_fit_ap_resource_row,
    observation_from_mesh_peer,
    observation_from_online_mr_sample,
    observation_from_wireless_bssid,
)
from .models import (
    ApIdentityCandidate,
    ApMatchEvidence,
    ApMatchResult,
    ApMatchStatus,
    ApObservation,
    CanonicalApIdentity,
    CanonicalApLocation,
    CanonicalApRadioIdentity,
)
from .normalizers import (
    format_mac,
    is_mac_like,
    mac_prefix,
    normalize_ap_name,
    normalize_mac,
    normalize_mac_key,
    normalize_mileage,
    parse_line_direction,
    same_mac,
)
from .resolver import ApIdentityResolver

if TYPE_CHECKING:
    from .query_service import ApIdentityMapService, ApIdentityQueryService

__all__ = [
    "ApIdentityCandidate",
    "ApIdentityBatchResult",
    "ApIdentityResolver",
    "ApIdentityMapService",
    "ApIdentityQueryService",
    "ApIdentityRevisionState",
    "ApMatchEvidence",
    "ApMatchResult",
    "ApMatchStatus",
    "ApObservation",
    "CanonicalApIdentity",
    "CanonicalApLocation",
    "CanonicalApRadioIdentity",
    "candidate_from_ap_entity_row",
    "candidate_from_extension_row",
    "candidate_from_fit_ap_resource_row",
    "format_mac",
    "is_mac_like",
    "mac_prefix",
    "normalize_ap_name",
    "normalize_mac",
    "normalize_mac_key",
    "normalize_mileage",
    "observation_from_mesh_peer",
    "observation_from_online_mr_sample",
    "observation_from_wireless_bssid",
    "parse_line_direction",
    "same_mac",
]


def __getattr__(name: str):
    # Parsers import the normalizers without opening the site's identity service.
    if name in {"ApIdentityMapService", "ApIdentityQueryService"}:
        from . import query_service

        return getattr(query_service, name)
    raise AttributeError(name)
