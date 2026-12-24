from __future__ import annotations

from collections.abc import Sequence

from .models import (
    ApIdentityCandidate,
    ApMatchEvidence,
    ApMatchResult,
    ApMatchStatus,
    ApObservation,
)
from .normalizers import normalize_ap_name, normalize_identifier, normalize_mac, normalize_mileage


PEER_MAC_DUPLICATE_WARNING = "peer_mac 与 peer_radio_mac 规范化后重复"
PEER_AP_MAC_FALLBACK_WARNING = "peer observation 仅命中 AP MAC，未发现显式 Radio/BSSID 映射"


class _CandidateIndex:
    """Dictionary lookups for every resolver strategy key space.

    Built once per candidate collection so matching N observations against
    N candidates stays linear instead of rescanning every candidate for
    every strategy (the shadow adapters resolve one observation per row).
    Candidate order within each key list preserves the input order, and a
    candidate appears at most once per key, mirroring the previous scans.
    """

    __slots__ = (
        "by_ac_ap_id",
        "by_ac_ap_mac",
        "by_ac_ap_name",
        "by_ap_mac",
        "by_ap_name",
        "by_ap_uuid",
        "by_bssid",
        "by_peer_radio",
        "by_radio_mac",
    )

    def __init__(self, candidates: tuple[ApIdentityCandidate, ...]) -> None:
        self.by_ap_uuid: dict[str, list[ApIdentityCandidate]] = {}
        self.by_ac_ap_id: dict[str, list[ApIdentityCandidate]] = {}
        self.by_ac_ap_mac: dict[str, list[ApIdentityCandidate]] = {}
        self.by_ap_mac: dict[str, list[ApIdentityCandidate]] = {}
        self.by_radio_mac: dict[str, list[ApIdentityCandidate]] = {}
        self.by_bssid: dict[str, list[ApIdentityCandidate]] = {}
        self.by_peer_radio: dict[str, list[ApIdentityCandidate]] = {}
        self.by_ac_ap_name: dict[str, list[ApIdentityCandidate]] = {}
        self.by_ap_name: dict[str, list[ApIdentityCandidate]] = {}
        for candidate in candidates:
            identity = candidate.identity
            ac_key = _key(identity.ac_uuid)
            _add(self.by_ap_uuid, _key(identity.ap_uuid), candidate)
            ap_id_key = _key(identity.ap_id)
            if ac_key and ap_id_key:
                _add(self.by_ac_ap_id, f"{ac_key}:{ap_id_key}", candidate)
            ap_mac_key = normalize_mac(identity.ap_mac)
            if ac_key and ap_mac_key:
                _add(self.by_ac_ap_mac, f"{ac_key}:{ap_mac_key}", candidate)
            _add(self.by_ap_mac, ap_mac_key, candidate)
            name_key = _name_key(identity.ap_name)
            if ac_key and name_key:
                _add(self.by_ac_ap_name, f"{ac_key}:{name_key}", candidate)
            _add(self.by_ap_name, name_key, candidate)
            radio_mac_values: set[str] = set()
            bssid_values: set[str] = set()
            peer_values: set[str] = set()
            for radio in candidate.radios:
                radio_mac = normalize_mac(radio.radio_mac)
                bssid = normalize_mac(radio.bssid)
                bbssid = normalize_mac(radio.bbssid)
                if radio_mac:
                    radio_mac_values.add(radio_mac)
                if bssid:
                    bssid_values.add(bssid)
                if bbssid:
                    bssid_values.add(bbssid)
                peer_values.update(value for value in (radio_mac, bssid, bbssid) if value)
            for value in radio_mac_values:
                _add(self.by_radio_mac, value, candidate)
            for value in bssid_values:
                _add(self.by_bssid, value, candidate)
            for value in peer_values:
                _add(self.by_peer_radio, value, candidate)


def _add(index: dict[str, list[ApIdentityCandidate]], key: str | None, candidate: ApIdentityCandidate) -> None:
    if key:
        index.setdefault(key, []).append(candidate)


def _lookup(
    index: dict[str, list[ApIdentityCandidate]],
    field: str,
    observation_value: str | None,
    confidence: int,
    reason: str,
):
    if not observation_value:
        return (), ()
    matched = tuple(index.get(observation_value, ()))
    evidence = tuple(
        ApMatchEvidence(field, observation_value, observation_value, confidence, reason)
        for _candidate in matched
    )
    return matched, evidence


class ApIdentityResolver:
    def __init__(self) -> None:
        # Single-entry identity cache: shadow adapters resolve many
        # observations against the same immutable candidates tuple, so the
        # index is built once and reused until a different tuple arrives.
        # The strong reference prevents id reuse while entries are cached.
        self._cached_candidates: tuple[ApIdentityCandidate, ...] | None = None
        self._cached_index: _CandidateIndex | None = None

    def resolve(
        self,
        observation: ApObservation,
        candidates: Sequence[ApIdentityCandidate],
    ) -> ApMatchResult:
        index = self._index_for(candidates)
        base_evidence, warnings = _observation_warnings(observation)
        strategies = (
            self._match_ap_uuid,
            self._match_scoped_ap_id,
            self._match_scoped_ap_mac,
            self._match_ap_mac,
            self._match_radio_mac,
            self._match_bssid,
            self._match_peer_radio,
            self._match_scoped_ap_name,
            self._match_ap_name,
        )
        for strategy in strategies:
            matched, evidence = strategy(observation, index)
            if not matched:
                continue
            return _result_for_matches(matched, (*base_evidence, *evidence), warnings, observation)

        peer_candidates, peer_evidence = self._peer_ap_mac_fallback(observation, index)
        if peer_candidates:
            return ApMatchResult(
                status=ApMatchStatus.UNRESOLVED,
                candidates=peer_candidates,
                evidence=(*base_evidence, *peer_evidence),
                warnings=(*warnings, PEER_AP_MAC_FALLBACK_WARNING),
            )
        return ApMatchResult(status=ApMatchStatus.UNRESOLVED, evidence=base_evidence, warnings=warnings)

    def _index_for(self, candidates: Sequence[ApIdentityCandidate]) -> _CandidateIndex:
        if not isinstance(candidates, tuple):
            return _CandidateIndex(tuple(candidates))
        if candidates is self._cached_candidates and self._cached_index is not None:
            return self._cached_index
        index = _CandidateIndex(candidates)
        self._cached_candidates = candidates
        self._cached_index = index
        return index

    @staticmethod
    def _match_ap_uuid(observation: ApObservation, index: _CandidateIndex):
        return _lookup(index.by_ap_uuid, "ap_uuid", _key(observation.ap_uuid), 100, "ap_uuid 精确匹配")

    @staticmethod
    def _match_scoped_ap_id(observation: ApObservation, index: _CandidateIndex):
        ac_uuid = _key(observation.ac_uuid)
        ap_id = _key(observation.ap_id)
        key = f"{ac_uuid}:{ap_id}" if ac_uuid and ap_id else None
        return _lookup(index.by_ac_ap_id, "ac_uuid+ap_id", key, 98, "AC 作用域内 APID 精确匹配")

    @staticmethod
    def _match_scoped_ap_mac(observation: ApObservation, index: _CandidateIndex):
        ac_uuid = _key(observation.ac_uuid)
        ap_mac = normalize_mac(observation.ap_mac)
        key = f"{ac_uuid}:{ap_mac}" if ac_uuid and ap_mac else None
        return _lookup(index.by_ac_ap_mac, "ac_uuid+ap_mac", key, 96, "AC 作用域内 AP MAC 精确匹配")

    @staticmethod
    def _match_ap_mac(observation: ApObservation, index: _CandidateIndex):
        return _lookup(index.by_ap_mac, "ap_mac", normalize_mac(observation.ap_mac), 92, "AP MAC 精确匹配")

    @staticmethod
    def _match_scoped_ap_name(observation: ApObservation, index: _CandidateIndex):
        ac_uuid = _key(observation.ac_uuid)
        ap_name = _name_key(observation.ap_name)
        key = f"{ac_uuid}:{ap_name}" if ac_uuid and ap_name else None
        return _lookup(index.by_ac_ap_name, "ac_uuid+ap_name", key, 85, "AC 作用域内 AP 名称精确匹配")

    @staticmethod
    def _match_ap_name(observation: ApObservation, index: _CandidateIndex):
        return _lookup(index.by_ap_name, "ap_name", _name_key(observation.ap_name), 75, "AP 名称精确匹配")

    @staticmethod
    def _match_radio_mac(observation: ApObservation, index: _CandidateIndex):
        return _lookup(index.by_radio_mac, "radio_mac", normalize_mac(observation.radio_mac), 90, "显式 Radio MAC 映射")

    @staticmethod
    def _match_bssid(observation: ApObservation, index: _CandidateIndex):
        return _lookup(index.by_bssid, "bssid", normalize_mac(observation.bssid), 90, "显式 BSSID/BBSSID 映射")

    @staticmethod
    def _match_peer_radio(observation: ApObservation, index: _CandidateIndex):
        for field, value in (("peer_radio_mac", observation.peer_radio_mac), ("peer_mac", observation.peer_mac)):
            matched, evidence = _lookup(
                index.by_peer_radio,
                field,
                normalize_mac(value),
                80,
                "Peer observation 命中显式 Radio/BSSID 映射",
            )
            if matched:
                return matched, evidence
        return (), ()

    @staticmethod
    def _peer_ap_mac_fallback(observation: ApObservation, index: _CandidateIndex):
        for field, value in (("peer_radio_mac", observation.peer_radio_mac), ("peer_mac", observation.peer_mac)):
            matched, evidence = _lookup(
                index.by_ap_mac,
                field,
                normalize_mac(value),
                55,
                "Peer observation 低置信命中 AP MAC",
            )
            if matched:
                return matched, evidence
        return (), ()


def _result_for_matches(
    matches: tuple[ApIdentityCandidate, ...],
    evidence: tuple[ApMatchEvidence, ...],
    warnings: tuple[str, ...],
    observation: ApObservation,
) -> ApMatchResult:
    if len(matches) != 1:
        return ApMatchResult(status=ApMatchStatus.AMBIGUOUS, candidates=matches, evidence=evidence, warnings=warnings)
    candidate = matches[0]
    return ApMatchResult(
        status=ApMatchStatus.MATCHED,
        candidate=candidate,
        candidates=matches,
        evidence=(*evidence, *_location_evidence(observation, candidate)),
        warnings=warnings,
    )


def _location_evidence(observation: ApObservation, candidate: ApIdentityCandidate) -> tuple[ApMatchEvidence, ...]:
    result: list[ApMatchEvidence] = []
    fields = (
        ("site", normalize_ap_name(observation.site), normalize_ap_name(candidate.location.site)),
        ("station", normalize_ap_name(observation.station), normalize_ap_name(candidate.location.station)),
        ("section", normalize_ap_name(observation.section), normalize_ap_name(candidate.location.section)),
        ("mileage", normalize_mileage(observation.mileage), normalize_mileage(candidate.location.mileage)),
    )
    for field, observed, expected in fields:
        if observed and expected and observed.casefold() == expected.casefold():
            result.append(ApMatchEvidence(field, observed, expected, 10, "位置字段仅作为辅助证据"))
    return tuple(result)


def _observation_warnings(observation: ApObservation) -> tuple[tuple[ApMatchEvidence, ...], tuple[str, ...]]:
    peer_mac = normalize_mac(observation.peer_mac)
    peer_radio_mac = normalize_mac(observation.peer_radio_mac)
    if not peer_mac or peer_mac != peer_radio_mac:
        return (), ()
    evidence = ApMatchEvidence(
        field="peer_mac+peer_radio_mac",
        observation_value=peer_mac,
        candidate_value=peer_radio_mac,
        confidence=0,
        reason="两个 observation 字段规范化后重复，仅记录提示",
    )
    return (evidence,), (PEER_MAC_DUPLICATE_WARNING,)


def _key(value: object) -> str | None:
    normalized = normalize_identifier(value)
    return normalized.casefold() if normalized else None


def _name_key(value: object) -> str | None:
    normalized = normalize_ap_name(value)
    return normalized.casefold() if normalized else None
