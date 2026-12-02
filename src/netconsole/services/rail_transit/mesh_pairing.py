"""Pair exact peer identities in two independently selected MESH sources."""

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta

from netconsole.models.api.mesh_analysis import MeshLinkDetailDTO, MeshPairedLinkDTO
from netconsole.services.ap_identity.normalizers import normalize_mac_key


def _groups(rows: list[MeshLinkDetailDTO]) -> dict[tuple[str, str], list[tuple[datetime, MeshLinkDetailDTO]]]:
    groups: dict[tuple[str, str], list[tuple[datetime, MeshLinkDetailDTO]]] = defaultdict(list)
    for row in rows:
        ap = normalize_mac_key(row.peer_ap_mac)
        radio = normalize_mac_key(row.peer_radio_mac)
        if not (ap and radio and row.link_role in {"ACTIVE", "STANDBY"} and (row.link_count or 0) > 0):
            continue
        try:
            timestamp = datetime.fromisoformat(row.timestamp)
        except ValueError:
            continue
        if timestamp.tzinfo is None:
            groups[ap, radio].append((timestamp, row))
    for group in groups.values():
        group.sort(key=lambda item: item[0])
    return groups


def _nearest(times: list[datetime], target: datetime, window: timedelta) -> int | None:
    index = bisect_left(times, target)
    candidates = [i for i in (index - 1, index) if 0 <= i < len(times)]
    candidates.sort(key=lambda i: abs(times[i] - target))
    if not candidates:
        return None
    best = candidates[0]
    distance = abs(times[best] - target)
    if distance > window:
        return None
    if any(
        abs(times[i] - target) == distance
        for i in (best - 1, best + 1)
        if 0 <= i < len(times)
    ):
        return None
    return best


def pair_mesh_links(
    left: list[MeshLinkDetailDTO], right: list[MeshLinkDetailDTO], tolerance_ms: int
) -> list[MeshPairedLinkDTO]:
    """Keep only mutual unique nearest samples. Preserve unpaired evidence."""
    left_groups, right_groups = _groups(left), _groups(right)
    window = timedelta(milliseconds=tolerance_ms)
    matches = {}
    used_right = set()
    for identity in left_groups.keys() & right_groups.keys():
        a, b = left_groups[identity], right_groups[identity]
        a_times = [time for time, _ in a]
        b_times = [time for time, _ in b]
        for i, (time, row) in enumerate(a):
            j = _nearest(b_times, time, window)
            if j is not None and _nearest(a_times, b_times[j], window) == i:
                peer = b[j][1]
                matches[row.record_id] = (peer, round((b_times[j] - time).total_seconds() * 1000))
                used_right.add(peer.record_id)
    results = []
    for row in left:
        match = matches.get(row.record_id)
        results.append(MeshPairedLinkDTO(
            a=row, b=match[0] if match else None, delta_ms=match[1] if match else None,
            status="matched" if match else "unmatched",
        ))
    results.extend(MeshPairedLinkDTO(b=row, status="unmatched") for row in right if row.record_id not in used_right)
    return results
