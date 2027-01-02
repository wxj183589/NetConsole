"""Persist exact LLDP based FIT-AP physical organization relations.

This service deliberately does not write ``rail_infra_ap_assignment``.  That
table is the engineering ownership authority; this relation is a physical
observation projection sourced from switch LLDP and the AC identity index.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.database import Database
from netconsole.repositories.ap_identity_repository import ApIdentityRepository
from netconsole.repositories.rail_infrastructure_repository import RailInfrastructureRepository
from netconsole.utils.interface_normalize import normalize_interface_name

RELATION_TYPE = "ap_physical"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _text(value: object) -> str:
    return str(value or "").strip()


def _relation_id(entity_id: str) -> str:
    return json.dumps([RELATION_TYPE, entity_id], ensure_ascii=False, separators=(",", ":"))


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load_json(value: object) -> dict[str, Any]:
    try:
        parsed = json.loads(_text(value) or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


@dataclass
class AutoApOrganizationResult:
    site_id: str
    scanned_rows: int = 0
    observed_entities: int = 0
    current_relations: int = 0
    historical_relations: int = 0
    conflicts: int = 0
    pending: int = 0
    unmatched_rows: int = 0
    history_events: int = 0
    skipped: bool = False
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "site_id": self.site_id,
            "scanned_rows": self.scanned_rows,
            "observed_entities": self.observed_entities,
            "current_relations": self.current_relations,
            "historical_relations": self.historical_relations,
            "conflicts": self.conflicts,
            "pending": self.pending,
            "unmatched_rows": self.unmatched_rows,
            "history_events": self.history_events,
            "skipped": self.skipped,
            "reasons": list(self.reasons),
        }


class AutomaticApOrganizationService:
    """Batch-reconcile switch LLDP observations into durable AP relations."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def sync(
        self,
        site_id: str,
        *,
        device_uuid: str | None = None,
        complete_snapshot: bool = False,
        reason: str = "switch_lldp_refresh",
        transaction: sqlite3.Connection | None = None,
        complete_interfaces: set[str] | None = None,
    ) -> AutoApOrganizationResult:
        result = AutoApOrganizationResult(site_id=_text(site_id) or "current")
        if not self.database.exists():
            result.skipped = True
            result.reasons.append("database_missing")
            return result
        connection = self.database.connect() if transaction is None else nullcontext(transaction)
        with connection as conn:
            if not self._schema_available(conn):
                result.skipped = True
                result.reasons.append("organization_schema_missing")
                return result
            identity_rows = ApIdentityRepository(self.database).relation_identity_rows(
                site_id=result.site_id
            )
            if identity_rows is None:
                result.skipped = True
                result.reasons.append("identity_schema_missing")
                return result
            station_affiliations = RailInfrastructureRepository(
                self.database
            ).station_device_affiliations()
            if transaction is None:
                conn.execute("BEGIN IMMEDIATE")
            identities_by_mac: dict[str, list[dict[str, Any]]] = defaultdict(list)
            identities_by_uuid: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in identity_rows:
                if (mac := normalize_mac_key(row.get("effective_ap_mac_key"))):
                    identities_by_mac[mac].append(row)
                for value in (row.get("entity_id"), row.get("ac_ap_uuid")):
                    if _text(value):
                        identities_by_uuid[_text(value)].append(row)

            resources_by_ap: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in conn.execute(
                "SELECT ap_uuid, serial_number, ac_device_uuid FROM ac_fit_ap_resources"
            ):
                resources_by_ap[_text(row["ap_uuid"])].append(dict(row))

            scope_sql = ""
            scope_params: list[object] = []
            if _text(device_uuid):
                scope_sql = " AND l.device_uuid = ?"
                scope_params.append(_text(device_uuid))
            observations = [
                dict(row)
                for row in conn.execute(
                    "SELECT l.*, link.node_uid AS station_uid, n.code AS station_id, "
                    "n.official_name AS station_name "
                    "FROM device_lldp_neighbors l "
                    "JOIN rail_infra_device_link link ON link.device_uuid=l.device_uuid "
                    "JOIN rail_infra_node n ON n.node_uid=link.node_uid "
                    "AND n.node_type IN ('station','depot','parking_yard') "
                    "WHERE COALESCE(l.neighbor_present, 1)=1" + scope_sql + " "
                    "ORDER BY l.device_uuid, l.local_interface, l.id",
                    scope_params,
                )
            ]
            result.scanned_rows = len(observations)
            by_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)

            def add_observations(
                rows: list[dict[str, Any]],
                *,
                allowed_entities: set[str] | None = None,
            ) -> None:
                for observation in rows:
                    affiliation = station_affiliations.get(
                        _text(observation.get("device_uuid"))
                    )
                    if affiliation and affiliation.status == "matched":
                        observation["station_id"] = affiliation.station_id
                        observation["station_name"] = (
                            affiliation.station_name
                            or _text(observation.get("station_name"))
                        )
                    else:
                        observation["station_id"] = ""
                        if affiliation:
                            observation["identity_conflict"] = (
                                affiliation.reason or "STABLE_STATION_ID_MISSING"
                            )
                    matched, identity_conflict = self._resolve_identity(
                        observation, identities_by_mac, identities_by_uuid
                    )
                    if identity_conflict:
                        observation["identity_conflict"] = identity_conflict
                    if matched is None:
                        if allowed_entities is None:
                            result.unmatched_rows += 1
                        continue
                    # LLDP writers may use abbreviated or expanded spellings
                    # for the same physical port.  Persist and compare only
                    # the shared canonical interface identity.
                    observation["local_interface"] = normalize_interface_name(
                        observation.get("local_interface")
                    )
                    if not observation["local_interface"]:
                        observation["identity_conflict"] = "LOCAL_INTERFACE_MISSING"
                    entity_id = _text(matched["entity_id"])
                    if allowed_entities is not None and entity_id not in allowed_entities:
                        continue
                    observation["identity"] = matched
                    observation["serial_conflict"] = self._serial_conflict(
                        matched, resources_by_ap.get(_text(matched.get("ac_ap_uuid")), [])
                    )
                    candidate_key = (
                        _text(observation.get("device_uuid")),
                        _text(observation.get("local_interface")),
                        _text(observation.get("station_uid")),
                    )
                    if not any(
                        (
                            _text(existing_row.get("device_uuid")),
                            _text(existing_row.get("local_interface")),
                            _text(existing_row.get("station_uid")),
                        )
                        == candidate_key
                        for existing_row in by_entity[entity_id]
                    ):
                        by_entity[entity_id].append(observation)

            add_observations(observations)

            existing = {
                _text(row["source_uid"]): (dict(row), _load_json(row["state_json"]))
                for row in conn.execute(
                    "SELECT * FROM rail_infra_relation_state WHERE relation_type=?",
                    (RELATION_TYPE,),
                )
                if _text(row["source_uid"])
            }
            if _text(device_uuid):
                relevant_entities = set(by_entity)
                relevant_entities.update(
                    entity_id
                    for entity_id, (old_row, _old_state) in existing.items()
                    if _text(old_row.get("target_uid")) == _text(device_uuid)
                )
                if relevant_entities:
                    all_observations = [
                        dict(row)
                        for row in conn.execute(
                            "SELECT l.*, link.node_uid AS station_uid, n.code AS station_id, "
                            "n.official_name AS station_name "
                            "FROM device_lldp_neighbors l "
                            "JOIN rail_infra_device_link link ON link.device_uuid=l.device_uuid "
                            "JOIN rail_infra_node n ON n.node_uid=link.node_uid "
                            "AND n.node_type IN ('station','depot','parking_yard') "
                            "WHERE COALESCE(l.neighbor_present, 1)=1 "
                            "ORDER BY l.device_uuid, l.local_interface, l.id"
                        )
                    ]
                    add_observations(all_observations, allowed_entities=relevant_entities)

            changed_at = _now()
            for entity_id, rows in by_entity.items():
                result.observed_entities += 1
                old_row, old_state = existing.get(entity_id, (None, {}))
                state, target_uid, action = self._reconcile_state(
                    entity_id,
                    rows,
                    old_state,
                    site_id=result.site_id,
                    changed_at=changed_at,
                )
                if state["status"] == "current":
                    result.current_relations += 1
                elif state["status"] == "historical":
                    result.historical_relations += 1
                elif state["status"] == "conflict":
                    result.conflicts += 1
                elif state["status"] == "pending":
                    result.pending += 1
                result.history_events += self._persist_state(
                    conn,
                    entity_id,
                    old_row,
                    old_state,
                    state,
                    target_uid,
                    action,
                    changed_at,
                    result.site_id,
                    reason,
                )

            if _text(device_uuid) and complete_snapshot:
                observed_ids = set(by_entity)
                for entity_id, (old_row, old_state) in existing.items():
                    if entity_id in observed_ids or _text(old_row.get("target_uid")) != _text(device_uuid):
                        continue
                    if complete_interfaces is not None and (
                        normalize_interface_name(old_state.get("interface_name")).casefold() not in complete_interfaces
                    ):
                        continue
                    if _text(old_state.get("status")) == "historical":
                        result.historical_relations += 1
                        continue
                    state = dict(old_state)
                    state.update(
                        {
                            "status": "historical",
                            "last_missing_at": _text(old_state.get("last_missing_at"))
                            or changed_at,
                        }
                    )
                    result.historical_relations += 1
                    result.history_events += self._persist_state(
                        conn,
                        entity_id,
                        old_row,
                        old_state,
                        state,
                        _text(old_row.get("target_uid")),
                        "update",
                        changed_at,
                        result.site_id,
                        "lldp_complete_snapshot_missing",
                    )
            if transaction is None:
                conn.commit()
        return result

    @staticmethod
    def _schema_available(conn: sqlite3.Connection) -> bool:
        tables = {
            _text(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        required = {
            "ac_fit_ap_resources",
            "device_lldp_neighbors",
            "rail_infra_device_link",
            "rail_infra_node",
            "rail_infra_relation_state",
            "rail_infra_relation_history",
            "rail_infra_relation_audit",
        }
        return required <= tables

    @staticmethod
    def _resolve_identity(
        observation: dict[str, Any],
        by_mac: dict[str, list[dict[str, Any]]],
        by_uuid: dict[str, list[dict[str, Any]]],
    ) -> tuple[dict[str, Any] | None, str]:
        neighbor_mac = normalize_mac_key(observation.get("neighbor_mac"))
        chassis_id = normalize_mac_key(observation.get("chassis_id"))
        neighbor_uuid = _text(observation.get("neighbor_device_uuid"))
        if neighbor_mac and chassis_id and neighbor_mac != chassis_id:
            return None, "MAC_CHASSIS_MISMATCH"
        matches: dict[str, dict[str, Any]] = {}
        for row in by_mac.get(neighbor_mac or chassis_id or "", []):
            matches[_text(row["entity_id"])] = row
        for row in by_uuid.get(neighbor_uuid, []):
            matches[_text(row["entity_id"])] = row
        if len(matches) != 1:
            return (next(iter(matches.values())) if len(matches) == 1 else None), (
                "IDENTITY_AMBIGUOUS" if len(matches) > 1 else "IDENTITY_NOT_FOUND"
            )
        return next(iter(matches.values())), ""

    @staticmethod
    def _serial_conflict(identity: dict[str, Any], resources: list[dict[str, Any]]) -> str:
        expected = _text(identity.get("effective_serial_number")).casefold()
        if not expected:
            return ""
        observed = {
            _text(row.get("serial_number")).casefold()
            for row in resources
            if _text(row.get("serial_number"))
        }
        return "SERIAL_MISMATCH" if observed and expected not in observed else ""

    @classmethod
    def _reconcile_state(
        cls,
        entity_id: str,
        rows: list[dict[str, Any]],
        old_state: dict[str, Any],
        *,
        site_id: str,
        changed_at: str,
    ) -> tuple[dict[str, Any], str, str]:
        old_state = dict(old_state)
        old_interface = normalize_interface_name(old_state.get("interface_name"))
        if old_interface != _text(old_state.get("interface_name")):
            old_state["interface_name"] = old_interface
        candidates: dict[tuple[str, str, str], dict[str, Any]] = {}
        conflicts = sorted(
            {
                _text(row.get("identity_conflict")) or _text(row.get("serial_conflict"))
                for row in rows
                if _text(row.get("identity_conflict")) or _text(row.get("serial_conflict"))
            }
        )
        for row in rows:
            key = (
                _text(row.get("device_uuid")),
                _text(row.get("local_interface")),
                _text(row.get("station_uid")),
            )
            candidates.setdefault(key, row)
        if len({(key[0], key[1], key[2]) for key in candidates}) > 1:
            conflicts.append("MULTIPLE_PHYSICAL_CANDIDATES")
        if not candidates:
            conflicts.append("NO_PHYSICAL_CANDIDATE")
        chosen = next(iter(candidates.values())) if len(candidates) == 1 else None
        old_target = _text(old_state.get("switch_device_uuid")) or _text(old_state.get("target_uid"))
        ownership = _text(old_state.get("ownership_mode")) or "auto"
        status = "current" if chosen is not None and not conflicts else "conflict" if old_state else "pending"
        if chosen is None and not old_state:
            status = "pending"
        if chosen is not None and not conflicts:
            source = "exact_mac"
            mac = normalize_mac_key(chosen.get("neighbor_mac"))
            chassis = normalize_mac_key(chosen.get("chassis_id"))
            if not mac and chassis:
                source = "exact_chassis"
            elif not mac and _text(chosen.get("neighbor_device_uuid")):
                source = "exact_uuid"
            state = {
                "entity_id": entity_id,
                "status": status,
                "ownership_mode": ownership,
                "switch_device_uuid": _text(chosen.get("device_uuid")),
                "interface_name": _text(chosen.get("local_interface")),
                "station_uid": _text(chosen.get("station_uid")),
                "station_id": _text(chosen.get("station_id")),
                "station_name": _text(chosen.get("station_name")),
                "source": source,
                "neighbor_mac": mac or "",
                "chassis_id": chassis or "",
                "neighbor_device_uuid": _text(chosen.get("neighbor_device_uuid")),
                "serial_number": _text(chosen.get("identity", {}).get("effective_serial_number")),
                "first_seen_at": _text(old_state.get("first_seen_at")) or changed_at,
                "last_seen_at": changed_at,
                "last_missing_at": "",
                "collected_at": _text(chosen.get("collected_at")),
                "collect_run_uuid": _text(chosen.get("collect_run_uuid")),
                "observed_candidates": sorted(
                    {f"{key[0]}|{key[1]}|{key[2]}" for key in candidates}
                ),
                "conflict_reason": "",
            }
        else:
            state = dict(old_state)
            state.update(
                {
                    "entity_id": entity_id,
                    "status": status,
                    "ownership_mode": ownership,
                    "last_seen_at": changed_at if chosen is not None else _text(old_state.get("last_seen_at")),
                    "observed_candidates": sorted(
                        {f"{key[0]}|{key[1]}|{key[2]}" for key in candidates}
                    ),
                    "conflict_reason": ";".join(dict.fromkeys(conflicts)),
                    "observed_at": changed_at,
                }
            )
            if chosen is None and not old_state:
                state.update(
                    {
                        "switch_device_uuid": "",
                        "interface_name": "",
                        "station_uid": "",
                        "station_id": "",
                        "station_name": "",
                        "source": "",
                        "first_seen_at": changed_at,
                        "last_missing_at": "",
                    }
                )
        if old_state.get("ownership_mode") == "manual":
            state["ownership_mode"] = "manual"
            if chosen is not None and (
                _text(chosen.get("device_uuid")) != old_target
                or normalize_interface_name(chosen.get("local_interface")) != old_interface
            ):
                state["status"] = "conflict"
                state["conflict_reason"] = "MANUAL_RELATION_PROTECTED"
            for key in ("switch_device_uuid", "interface_name", "station_uid", "station_id", "station_name"):
                state[key] = old_state.get(key, "")
            old_target = _text(old_state.get("target_uid")) or old_target
        target_uid = _text(state.get("switch_device_uuid")) or old_target
        if state.get("status") == "conflict" and old_state and ownership == "auto":
            for key in ("switch_device_uuid", "interface_name", "station_uid", "station_id", "station_name"):
                state[key] = old_state.get(key, state.get(key, ""))
            target_uid = _text(old_state.get("target_uid")) or target_uid
        state["site_id"] = site_id
        return state, target_uid, cls._action(old_state, state)

    @staticmethod
    def _action(old_state: dict[str, Any], state: dict[str, Any]) -> str:
        if not old_state:
            return "create"
        old_effective = {
            key: old_state.get(key)
            for key in (
                "status", "ownership_mode", "switch_device_uuid", "interface_name",
                "station_uid", "station_id", "conflict_reason", "source",
            )
        }
        new_effective = {key: state.get(key) for key in old_effective}
        if old_effective == new_effective:
            return ""
        if (
            old_state.get("switch_device_uuid") != state.get("switch_device_uuid")
            or normalize_interface_name(old_state.get("interface_name"))
            != normalize_interface_name(state.get("interface_name"))
        ):
            return "replace"
        return "update"

    @staticmethod
    def _persist_state(
        conn: sqlite3.Connection,
        entity_id: str,
        old_row: dict[str, Any] | None,
        old_state: dict[str, Any],
        state: dict[str, Any],
        target_uid: str,
        action: str,
        changed_at: str,
        site_id: str,
        reason: str,
    ) -> int:
        relation_id = _text(old_row.get("relation_id")) if old_row else ""
        relation_id = relation_id or _relation_id(entity_id)
        conn.execute(
            "INSERT INTO rail_infra_relation_state(relation_id,relation_type,source_uid,target_uid,state_json) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(relation_id) DO UPDATE SET "
            "target_uid=excluded.target_uid, state_json=excluded.state_json",
            (relation_id, RELATION_TYPE, entity_id, target_uid, _json(state)),
        )
        if not action:
            return 0
        event_id = uuid4().hex
        revision_row = conn.execute(
            "SELECT value FROM schema_metadata WHERE key='base_data_revision'"
        ).fetchone()
        revision = _text(revision_row[0]) if revision_row else ""
        conn.execute(
            "INSERT INTO rail_infra_relation_history "
            "(event_id,relation_type,relation_id,action,source_uid,target_uid,before_json,after_json,"
            "effective_from,reason,actor,changed_at,revision) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                event_id,
                RELATION_TYPE,
                relation_id,
                action,
                entity_id,
                target_uid,
                _json(old_state),
                _json(state),
                changed_at,
                reason,
                "auto-ap-organization",
                changed_at,
                revision,
            ),
        )
        payload = {
            "entity_id": entity_id,
            "relation_id": relation_id,
            "action": action,
            "reason": reason,
        }
        conn.execute(
            "INSERT INTO rail_infra_relation_audit "
            "(audit_id,event_id,site_id,operation,payload_json,response_json,request_hash,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                uuid4().hex,
                event_id,
                site_id,
                "auto_ap_organization",
                _json(payload),
                _json({"status": state.get("status"), "target_uid": target_uid}),
                hashlib.sha256(_json(payload).encode("utf-8")).hexdigest(),
                changed_at,
            ),
        )
        return 1
