"""Shared Heartbeat shard identity and immutable source description."""

from __future__ import annotations

import json
from uuid import UUID, uuid5

from netconsole.core.v2_collection_engine import CollectionMode


# Sorted, immutable roster: target address, MR identity, PRIMARY/BACKUP/UNKNOWN.
HeartbeatRoster = tuple[tuple[str, str, str], ...]
HEARTBEAT_NATIVE_PROFILE = "netconsole.heartbeat.fping_shard.v1"
HEARTBEAT_TIMED_PROFILE = "netconsole.heartbeat.fping_shard_timed.v1"


def heartbeat_shard_source(site_uuid: str, roster: HeartbeatRoster, *, timed: bool = False) -> str:
    profile = HEARTBEAT_TIMED_PROFILE if timed else HEARTBEAT_NATIVE_PROFILE
    role_order = json.dumps([profile, roster], ensure_ascii=True, separators=(",", ":"))
    return str(uuid5(UUID(site_uuid), role_order))


def heartbeat_shard_descriptor(site: str, mode: CollectionMode, roster: HeartbeatRoster, *, timed: bool = False) -> dict:
    return {
        "source_profile": HEARTBEAT_TIMED_PROFILE if timed else HEARTBEAT_NATIVE_PROFILE,
        "site_alias": site,
        "collection_mode": mode.value,
        "targets": [{"ip": ip, "mr_id": mr, "address_role": role} for ip, mr, role in roster],
    }
