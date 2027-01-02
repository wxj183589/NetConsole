from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Callable

from netconsole.models.ap_identity_index import ApIdentityMatch
from netconsole.services.ap_identity.normalizers import (
    normalize_mac as canonical_normalize_mac,
    normalize_mac_key,
)


if TYPE_CHECKING:
    from netconsole.services.ap_identity import ApIdentityMapService


class GroundApDisplayResolver:
    """通过统一 AP Identity 查询补全 WMESH 轨旁 AP 展示身份。"""

    def __init__(
        self,
        query_service: ApIdentityMapService | None = None,
        *,
        revision_check_interval_seconds: float = 30.0,
        monotonic_provider: Callable[[], float] = time.monotonic,
    ) -> None:
        self.query_service = query_service
        self._revision_check_interval_seconds = max(
            0.0,
            float(revision_check_interval_seconds),
        )
        self._monotonic = monotonic_provider
        self._matches: dict[str, ApIdentityMatch] = {}
        self._identity_revision: int | None = None
        self._last_revision_checked_at = float("-inf")
        self._lock = threading.RLock()

    @property
    def identity_revision(self) -> int:
        return int(self._identity_revision or 0)

    def refresh_revision(self, *, force: bool = False) -> int:
        with self._lock:
            self._refresh_revision_if_due(force=force)
            return self.identity_revision

    def preload_parsed(self, parsed_rows: Iterable[Mapping[str, Any]]) -> None:
        keys: list[str] = []
        for parsed in parsed_rows:
            details = parsed.get("details") or {}
            if not isinstance(details, Mapping):
                details = {}
            keys.extend(
                _observed_keys(
                    parsed.get("peer_mac") or details.get("new_peer_mac"),
                    details.get("peer_radio_mac") or details.get("new_peer_radio_mac"),
                )
            )
            keys.extend(
                _observed_keys(
                    parsed.get("previous_peer_mac") or details.get("old_peer_mac"),
                    details.get("previous_peer_radio_mac")
                    or details.get("old_peer_radio_mac"),
                )
            )
        self._resolve_keys(keys)

    def resolve(
        self,
        *,
        name: object = "",
        mac: object = "",
        radio_mac: object = "",
    ) -> dict[str, object]:
        name_text = str(name or "").strip()
        observed_keys = _observed_keys(mac, radio_mac)
        if not observed_keys:
            return _unresolved_result(
                name_text,
                mac,
                radio_mac,
                reason="invalid_peer_mac",
            )
        resolved = self._resolve_keys(observed_keys)
        match = next(
            (resolved[key] for key in observed_keys if resolved.get(key) and resolved[key].matched),
            resolved.get(observed_keys[0]),
        )
        if match is None:
            return _unresolved_result(
                name_text,
                mac,
                radio_mac,
                reason="identity_query_unavailable",
                identity_revision=self.identity_revision,
            )
        return _match_result(name_text, mac, radio_mac, match)

    def enrich_parsed(self, parsed: dict[str, Any]) -> dict[str, Any]:
        self.preload_parsed((parsed,))
        result = dict(parsed)
        details = dict(result.get("details") or {})
        current_name = result.get("peer_name")
        current_mac = result.get("peer_mac") or details.get("new_peer_mac")
        current_radio_mac = details.get("peer_radio_mac") or details.get(
            "new_peer_radio_mac"
        )
        current = self.resolve(
            name=current_name,
            mac=current_mac,
            radio_mac=current_radio_mac,
        )
        previous_name = result.get("previous_peer_name")
        previous_mac = result.get("previous_peer_mac") or details.get("old_peer_mac")
        previous_radio_mac = details.get("previous_peer_radio_mac") or details.get(
            "old_peer_radio_mac"
        )
        previous = self.resolve(
            name=previous_name,
            mac=previous_mac,
            radio_mac=previous_radio_mac,
        )
        if str(result.get("event_type") or "").upper() == "MESH_ACTIVELINK_SWITCH":
            if not any(
                str(value or "").strip()
                for value in (current_name, current_mac, current_radio_mac)
            ):
                current = _no_active_link("switch_new_peer_missing")
            if details.get("old_active_link_missing"):
                previous = _no_active_link("switch_old_peer_missing")
        result.update(
            {
                "peer_name": current["peer_ap_name"],
                "peer_mac": normalize_mac(
                    result.get("peer_mac") or details.get("new_peer_mac")
                ),
                "previous_peer_name": previous["peer_ap_name"],
                "previous_peer_mac": normalize_mac(
                    result.get("previous_peer_mac") or details.get("old_peer_mac")
                ),
                "station": current["station"],
                "section": current["section"],
            }
        )
        details.update(
            {
                "peer_ap_id": current["peer_ap_id"],
                "peer_ap_name": current["peer_ap_name"],
                "peer_ap_mac": current["peer_ap_mac"],
                "identity_entity_id": current["identity_entity_id"],
                "identity_revision": current["identity_revision"],
                "identity_status": current["identity_status"],
                "identity_source": current["identity_source"],
                "identity_reason": current["identity_reason"],
                "previous_peer_ap_id": previous["peer_ap_id"],
                "previous_peer_ap_name": previous["peer_ap_name"],
                "previous_peer_ap_mac": previous["peer_ap_mac"],
                "previous_identity_entity_id": previous["identity_entity_id"],
                "previous_identity_revision": previous["identity_revision"],
                "previous_identity_status": previous["identity_status"],
                "previous_identity_source": previous["identity_source"],
                "previous_identity_reason": previous["identity_reason"],
                "peer_radio_mac": normalize_mac(
                    details.get("peer_radio_mac") or details.get("new_peer_radio_mac")
                ),
                "peer_raw_mac": str(
                    result.get("peer_mac") or details.get("new_peer_mac") or ""
                ),
                "previous_peer_radio_mac": normalize_mac(
                    details.get("previous_peer_radio_mac")
                    or details.get("old_peer_radio_mac")
                ),
                "previous_peer_raw_mac": str(
                    result.get("previous_peer_mac")
                    or details.get("old_peer_mac")
                    or ""
                ),
                "previous_station": previous["station"],
                "previous_section": previous["section"],
                "resolution_status": current["resolution_status"],
                "resolution_rule": current["resolution_rule"],
                "resolution_confidence": current["resolution_confidence"],
                "display_name_source": current["display_name_source"],
                "resolved_radio_id": current["resolved_radio_id"],
                "previous_resolution_status": previous["resolution_status"],
                "previous_resolution_rule": previous["resolution_rule"],
                "previous_resolution_confidence": previous["resolution_confidence"],
                "previous_display_name_source": previous["display_name_source"],
                "previous_resolved_radio_id": previous["resolved_radio_id"],
            }
        )
        if str(result.get("event_type") or "").upper() == "MESH_ACTIVELINK_SWITCH":
            details.update(
                _switch_identity_summary(
                    previous,
                    current,
                    old_endpoint_present=(
                        not bool(details.get("old_active_link_missing"))
                        and _has_endpoint(
                            previous_mac,
                            previous_radio_mac,
                        )
                    ),
                    new_endpoint_present=_has_endpoint(
                        current_mac,
                        current_radio_mac,
                    ),
                )
            )
        result["details"] = details
        return result

    def project_switch(
        self,
        parsed: Mapping[str, Any],
        *,
        base: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Project one WMESH active-link switch with canonical old/new identity."""

        source = dict(parsed)
        source_details = dict(source.get("details") or {})
        old_raw = str(
            source.get("previous_peer_mac")
            or source_details.get("old_peer_mac")
            or ""
        )
        new_raw = str(
            source.get("peer_mac") or source_details.get("new_peer_mac") or ""
        )
        enriched = self.enrich_parsed(source)
        details = dict(enriched.get("details") or {})
        old_status = str(details.get("old_ap_identity_status") or "NOT_FOUND")
        new_status = str(details.get("new_ap_identity_status") or "NOT_FOUND")
        projected = dict(base or {})
        projected.update(
            {
                "old_ap_raw": old_raw,
                "new_ap_raw": new_raw,
                "old_ap_radio_mac": str(
                    details.get("previous_peer_radio_mac") or ""
                ),
                "new_ap_radio_mac": str(details.get("peer_radio_mac") or ""),
                "old_ap_id": str(details.get("previous_peer_ap_id") or ""),
                "new_ap_id": str(details.get("peer_ap_id") or ""),
                "old_ap_name": _switch_endpoint_name(
                    details.get("previous_peer_ap_name"),
                    old_status,
                ),
                "new_ap_name": _switch_endpoint_name(
                    details.get("peer_ap_name"),
                    new_status,
                ),
                "old_ap_mac": str(details.get("previous_peer_ap_mac") or ""),
                "new_ap_mac": str(details.get("peer_ap_mac") or ""),
                "old_station": str(details.get("previous_station") or ""),
                "new_station": str(enriched.get("station") or ""),
                "old_section": str(details.get("previous_section") or ""),
                "new_section": str(enriched.get("section") or ""),
                "old_ap_identity_status": old_status,
                "new_ap_identity_status": new_status,
                "old_match_source": str(details.get("old_match_source") or ""),
                "new_match_source": str(details.get("new_match_source") or ""),
                "old_match_rule": str(details.get("old_match_rule") or ""),
                "new_match_rule": str(details.get("new_match_rule") or ""),
                "old_identity_reason": str(
                    details.get("old_identity_reason") or ""
                ),
                "new_identity_reason": str(
                    details.get("new_identity_reason") or ""
                ),
                "identity_status": str(
                    details.get("switch_identity_status") or "BOTH_NOT_FOUND"
                ),
                "identity_source": str(
                    details.get("switch_identity_source") or ""
                ),
                "identity_revision": int(
                    details.get("switch_identity_revision") or 0
                ),
                "details": details,
            }
        )
        return projected

    def _resolve_keys(self, keys: Iterable[str]) -> dict[str, ApIdentityMatch]:
        compact_keys = tuple(
            dict.fromkeys(
                key for value in keys if (key := normalize_mac_key(value)) is not None
            )
        )
        if not compact_keys:
            return {}
        runtime = getattr(self.query_service, "runtime_context", None)
        if runtime is not None:
            snapshot = runtime.lookup(compact_keys)
            self._identity_revision = snapshot.revision
            if snapshot.status == "stale":
                return _unavailable_matches(compact_keys, identity_revision=snapshot.revision)
            return {key: context.identity for key, context in snapshot.contexts.items()}
        with self._lock:
            self._refresh_revision_if_due()
            missing = [key for key in compact_keys if key not in self._matches]
            if missing:
                matches = self._query_missing(missing)
                revisions = {match.identity_revision for match in matches.values()}
                batch_revision = (
                    next(iter(revisions))
                    if len(revisions) == 1
                    else int(self._identity_revision or 0)
                )
                if (
                    self._identity_revision is not None
                    and batch_revision != self._identity_revision
                ):
                    self._matches.clear()
                self._identity_revision = batch_revision
                self._last_revision_checked_at = self._monotonic()
                self._matches.update(matches)
            return {
                key: self._matches[key] for key in compact_keys if key in self._matches
            }

    def _query_missing(self, keys: list[str]) -> Mapping[str, ApIdentityMatch]:
        if self.query_service is None:
            return _unavailable_matches(
                keys,
                identity_revision=self.identity_revision,
            )
        try:
            # WMESH peer observations can be a physical AP MAC, radio MAC or
            # BSSID.  Use the Current-AP resolver so all registered aliases
            # remain valid evidence and keep one batch/revision for a query.
            batch = self.query_service.resolve_current_ap_macs(
                keys,
                ap_role="trackside",
            )
            matches = getattr(batch, "matches", None)
            return matches if isinstance(matches, Mapping) else batch
        except (sqlite3.Error, OSError, RuntimeError):
            return _unavailable_matches(
                keys,
                identity_revision=self.identity_revision,
            )

    def _refresh_revision_if_due(self, *, force: bool = False) -> None:
        if (getattr(self.query_service, "runtime_context", None) is not None
                or self.query_service is None or self._identity_revision is None):
            return
        now = self._monotonic()
        if not force and (
            now - self._last_revision_checked_at < self._revision_check_interval_seconds
        ):
            return
        try:
            state = self.query_service.index_state() or {}
        except (sqlite3.Error, OSError, RuntimeError):
            self._last_revision_checked_at = now
            return
        revision = int(state.get("revision") or 0)
        if revision != self._identity_revision:
            self._matches.clear()
            self._identity_revision = revision
        self._last_revision_checked_at = now


def normalize_mac(value: object) -> str:
    return canonical_normalize_mac(value) or ""


def _observed_keys(mac: object, radio_mac: object) -> tuple[str, ...]:
    keys: list[str] = []
    for value in (radio_mac, mac):
        key = normalize_mac_key(value)
        if key and key not in keys:
            keys.append(key)
    return tuple(keys)


def _has_endpoint(*values: object) -> bool:
    return any(str(value or "").strip() for value in values)


def _switch_endpoint_status(
    endpoint: Mapping[str, object],
    *,
    endpoint_present: bool,
) -> str:
    if not endpoint_present or endpoint.get("identity_status") == "not_applicable":
        return "NO_AP_ENDPOINT"
    status = str(endpoint.get("identity_status") or "").casefold()
    if status == "matched":
        return "MATCHED"
    if status == "ambiguous":
        return "CONFLICT"
    if str(endpoint.get("identity_reason") or "") == "invalid_peer_mac":
        return "INVALID_MAC"
    return "NOT_FOUND"


def _switch_identity_status(old_status: str, new_status: str) -> str:
    if old_status == "CONFLICT" and new_status == "CONFLICT":
        return "BOTH_CONFLICT"
    if old_status == "CONFLICT":
        return "OLD_CONFLICT"
    if new_status == "CONFLICT":
        return "NEW_CONFLICT"
    if "INVALID_MAC" in {old_status, new_status}:
        return "INVALID_MAC"
    if "NO_AP_ENDPOINT" in {old_status, new_status}:
        return "NO_AP_ENDPOINT"
    if old_status == "MATCHED" and new_status == "MATCHED":
        return "BOTH_MATCHED"
    if old_status == "MATCHED":
        return "OLD_ONLY_MATCHED"
    if new_status == "MATCHED":
        return "NEW_ONLY_MATCHED"
    return "BOTH_NOT_FOUND"


def _switch_identity_summary(
    previous: Mapping[str, object],
    current: Mapping[str, object],
    *,
    old_endpoint_present: bool,
    new_endpoint_present: bool,
) -> dict[str, object]:
    old_status = _switch_endpoint_status(
        previous,
        endpoint_present=old_endpoint_present,
    )
    new_status = _switch_endpoint_status(
        current,
        endpoint_present=new_endpoint_present,
    )
    sources = tuple(
        dict.fromkeys(
            str(value or "")
            for value in (
                previous.get("identity_source"),
                current.get("identity_source"),
            )
            if str(value or "")
        )
    )
    return {
        "old_ap_identity_status": old_status,
        "new_ap_identity_status": new_status,
        "old_match_source": str(previous.get("identity_source") or ""),
        "new_match_source": str(current.get("identity_source") or ""),
        "old_match_rule": str(previous.get("resolution_rule") or ""),
        "new_match_rule": str(current.get("resolution_rule") or ""),
        "old_identity_reason": str(previous.get("identity_reason") or ""),
        "new_identity_reason": str(current.get("identity_reason") or ""),
        "switch_identity_status": _switch_identity_status(
            old_status,
            new_status,
        ),
        "switch_identity_source": "/".join(sources),
        "switch_identity_revision": max(
            int(previous.get("identity_revision") or 0),
            int(current.get("identity_revision") or 0),
        ),
    }


def _switch_endpoint_name(value: object, status: str) -> str:
    if status == "NO_AP_ENDPOINT":
        return "无主链路"
    return str(value or "") if status == "MATCHED" else ""


def _match_result(
    name_text: str,
    mac: object,
    radio_mac: object,
    match: ApIdentityMatch,
) -> dict[str, object]:
    if not match.matched:
        return _unresolved_result(
            name_text,
            mac,
            radio_mac,
            ambiguous=match.status == "ambiguous",
            reason=match.unresolved_reason or "exact_alias_not_found",
            identity_revision=match.identity_revision,
        )
    return {
        "peer_ap_id": match.matched_entity_id,
        "peer_ap_name": match.effective_ap_name
        or name_text
        or normalize_mac(radio_mac)
        or normalize_mac(mac),
        "peer_ap_mac": normalize_mac(match.effective_ap_mac),
        "canonical_ap_mac": normalize_mac(match.effective_ap_mac),
        "station": match.station,
        "section": match.section,
        "resolution_status": (
            "PHYSICAL_AP"
            if match.matched_alias_type in {"ac_ap_mac", "base_ap_mac", "legacy_mac"}
            else "RADIO_BSSID"
        ),
        "resolution_rule": match.match_rule or match.matched_alias_type,
        "resolution_confidence": str(int(match.match_confidence or 0)),
        "identity_entity_id": match.matched_entity_id,
        "identity_revision": match.identity_revision,
        "identity_status": match.status,
        "identity_source": match.matched_source,
        "identity_reason": match.data_quality_warning or match.unresolved_reason,
        "display_name_source": _display_name_source(match),
        "resolved_radio_id": str(match.radio_id or ""),
    }


def _unresolved_result(
    name_text: str,
    mac: object,
    radio_mac: object,
    *,
    ambiguous: bool = False,
    reason: str,
    identity_revision: int = 0,
) -> dict[str, object]:
    return {
        "peer_ap_id": "",
        "peer_ap_name": name_text or normalize_mac(mac) or normalize_mac(radio_mac),
        "peer_ap_mac": "",
        "canonical_ap_mac": "",
        "station": "",
        "section": "",
        "resolution_status": "AMBIGUOUS" if ambiguous else "UNRESOLVED",
        "resolution_rule": "",
        "resolution_confidence": "",
        "identity_entity_id": "",
        "identity_revision": identity_revision,
        "identity_status": "ambiguous" if ambiguous else "unresolved",
        "identity_source": "",
        "identity_reason": reason,
        "display_name_source": "RAW_OBSERVATION",
        "resolved_radio_id": "",
    }


def _unavailable_matches(
    keys: Iterable[str],
    *,
    identity_revision: int,
) -> dict[str, ApIdentityMatch]:
    return {
        key: ApIdentityMatch(
            status="unresolved",
            identity_revision=identity_revision,
            query_mac=key,
            unresolved_reason="identity_query_unavailable",
        )
        for key in keys
    }


def _display_name_source(match: ApIdentityMatch) -> str:
    if match.matched_source == "ac_runtime":
        return "AC_AP_NAME"
    if match.matched_source in {"base_data", "legacy_cache"}:
        return "BASE_NAME"
    return "AP_IDENTITY_INDEX"


def _no_active_link(rule: str) -> dict[str, object]:
    return {
        "peer_ap_id": "",
        "peer_ap_name": "无主链路",
        "peer_ap_mac": "",
        "station": "",
        "section": "",
        "resolution_status": "NO_ACTIVE_LINK",
        "resolution_rule": rule,
        "resolution_confidence": "100",
        "identity_entity_id": "",
        "identity_revision": 0,
        "identity_status": "not_applicable",
        "identity_source": "",
        "identity_reason": rule,
        "display_name_source": "EVENT_STATE",
        "resolved_radio_id": "",
    }


__all__ = ["GroundApDisplayResolver", "normalize_mac"]
