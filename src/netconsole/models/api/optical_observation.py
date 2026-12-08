"""Shared current and last-known receive power DTO for AP-related views."""

from netconsole.core.optical_rx_threshold import (
    evaluate_optical_rx, normalize_optical_rx_status, parse_optical_rx_dbm,
)
from netconsole.models.api.common import ApiModel


class OpticalObservationDTO(ApiModel):
    rx_power: str = ""
    status: str = "unknown"
    collected_at: str = ""
    freshness: str = "unknown"
    collection_status: str = ""
    error: str = ""
    last_known_status: str = "unknown"
    last_known_rx_power: str = ""
    last_known_collected_at: str = ""

    @classmethod
    def from_evidence(
        cls, *, rx_power: object, status: object, collected_at: object,
        freshness: object, threshold_dbm: float, collection_status: object = "",
        error: object = "", last_known_rx_power: object = None,
        last_known_collected_at: object = "", last_known_status: object = "",
    ) -> "OpticalObservationDTO":
        freshness = str(freshness or "").strip().casefold()
        state = str(collection_status or "").strip().casefold()
        if freshness == "not_applicable":
            return cls(status="not_applicable", freshness="not_applicable")
        if freshness == "stale" and parse_optical_rx_dbm(rx_power) is not None:
            last_known_rx_power = rx_power
            last_known_collected_at = collected_at
            last_known_status = status
        failed = state in {"failed", "error", "timeout"}
        current = freshness in {"fresh", "current"} and not failed
        visible_rx = rx_power if current or (freshness == "unknown" and not failed) else None
        known_rx = parse_optical_rx_dbm(last_known_rx_power)
        evidence_rx = visible_rx if parse_optical_rx_dbm(visible_rx) is not None else known_rx
        reported = normalize_optical_rx_status(status if not failed else last_known_status)
        historical_reported = normalize_optical_rx_status(last_known_status)
        historical = evaluate_optical_rx(
            known_rx, reported_status=historical_reported, threshold_dbm=threshold_dbm,
        ).status
        evaluated = evaluate_optical_rx(evidence_rx, reported_status=reported, threshold_dbm=threshold_dbm)
        if reported == "critical" and evaluated.status == "abnormal":
            observation_status = "critical"
        else:
            observation_status = evaluated.status
        return cls(
            rx_power=str(visible_rx) if parse_optical_rx_dbm(visible_rx) is not None else "",
            status=observation_status,
            collected_at=str(collected_at or "") if current else "",
            freshness="fresh" if current else "stale" if freshness == "stale" else "unknown",
            collection_status=state,
            error=str(error or ""),
            last_known_status="critical" if historical_reported == "critical" and historical == "abnormal" else historical,
            last_known_rx_power=(
                str(last_known_rx_power) if known_rx is not None else ""
            ),
            last_known_collected_at=(
                str(last_known_collected_at or "") if known_rx is not None else ""
            ),
        )
