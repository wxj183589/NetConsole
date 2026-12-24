from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime, timezone
import json
import sqlite3
from netconsole.repositories.rail_device_engineering_repository import device_engineering_read_source
from netconsole.repositories.rail_ap_engineering_repository import engineering_read_source
from time import monotonic

from netconsole.core import app_logger
from netconsole.core.database import Database
from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.models.ap_identity_index import (
    ApIdentityBuildResult,
    ApIdentityIndexBuild,
)
from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.ap_topology import AP_TOPOLOGY_PROJECTION_VERSION


IndexBuilder = Callable[
    [Sequence[Mapping[str, object]], Sequence[Mapping[str, object]]],
    ApIdentityIndexBuild,
]


class ApIdentityRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    def clear_initialized_migration_state(connection: sqlite3.Connection) -> None:
        """Remove default index rows from a newly initialized migration snapshot."""
        connection.execute("DELETE FROM main.ap_identity_index_state")
        connection.execute("DELETE FROM main.ap_identity_source_state")

    def rebuild_index(
        self,
        builder: Callable[..., ApIdentityIndexBuild],
        *,
        site_id: str = "current",
        reason: str,
    ) -> ApIdentityBuildResult:
        started = monotonic()
        built_at = _now()
        with self.database.connect_readonly() as connection:
            connection.execute("BEGIN")
            source_revision, base_rows, ac_rows = self._load_sources(
                connection, site_id=site_id
            )
            connection.commit()
        build = builder(base_rows, ac_rows, site_id=site_id)
        diagnostics = _build_diagnostics(build)
        build_duration_ms = round((monotonic() - started) * 1000, 3)
        rebuilt_under_write_lock = False
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                current_source_revision = self._source_revision(
                    connection,
                    site_id=site_id,
                )
                if current_source_revision != source_revision:
                    # Collectors commit sources concurrently, e.g. switch LLDP while
                    # the AC branch publishes.  Rebuild once under this write lock:
                    # other writers wait, so the index cannot go stale again.
                    source_revision, base_rows, ac_rows = self._load_sources(
                        connection, site_id=site_id
                    )
                    build = builder(base_rows, ac_rows, site_id=site_id)
                    diagnostics = _build_diagnostics(build)
                    build_duration_ms = round((monotonic() - started) * 1000, 3)
                    rebuilt_under_write_lock = True
                state_row = connection.execute(
                    """
                    SELECT revision
                    FROM ap_identity_index_state
                    WHERE site_id = ?
                    """,
                    (site_id,),
                ).fetchone()
                current_revision = int(state_row["revision"] or 0) if state_row else 0
                revision = current_revision + 1
                self._replace_index(
                    connection,
                    build,
                    site_id=site_id,
                    reason=reason,
                    revision=revision,
                    built_at=built_at,
                    source_revision=source_revision,
                    diagnostics=diagnostics,
                    build_duration_ms=build_duration_ms,
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        if rebuilt_under_write_lock:
            app_logger.log_info(
                "AP_IDENTITY_INDEX_REBUILT_UNDER_WRITE_LOCK",
                f"site_id={site_id}; reason={reason}; build_ms={build_duration_ms}",
            )
        return ApIdentityBuildResult(
            site_id=site_id,
            revision=revision,
            reason=reason,
            built_at=built_at,
            base_record_count=build.base_record_count,
            ac_record_count=build.ac_record_count,
            entity_count=len(build.entities),
            alias_count=len(build.aliases),
            prefix_count=len(build.prefixes),
            conflict_count=len(build.conflicts),
            source_revision=source_revision,
            actual_radio_alias_count=diagnostics["actual_radio_alias_count"],
            actual_bssid_alias_count=diagnostics["actual_bssid_alias_count"],
            actual_bbssid_alias_count=diagnostics["actual_bbssid_alias_count"],
            derived_alias_count=diagnostics["derived_alias_count"],
            ambiguous_alias_count=diagnostics["ambiguous_alias_count"],
            build_duration_ms=build_duration_ms,
        )

    def index_state(self, *, site_id: str = "current") -> dict[str, object] | None:
        with self.database.connect_readonly() as connection:
            row = connection.execute(
                "SELECT * FROM ap_identity_index_state WHERE site_id = ?",
                (site_id,),
            ).fetchone()
        return _index_state_with_projection_version(row)

    def source_revision(self, *, site_id: str = "current") -> int:
        with self.database.connect_readonly() as connection:
            return self._source_revision(connection, site_id=site_id)

    def index_health(
        self,
        *,
        site_id: str = "current",
    ) -> tuple[dict[str, object] | None, int]:
        with self.database.connect_readonly() as connection:
            state = connection.execute(
                "SELECT * FROM ap_identity_index_state WHERE site_id = ?",
                (site_id,),
            ).fetchone()
            source_revision = self._source_revision(connection, site_id=site_id)
        return (_index_state_with_projection_version(state), source_revision)

    def _load_sources(
        self,
        connection: sqlite3.Connection,
        *,
        site_id: str,
    ) -> tuple[int, list[dict[str, object]], list[dict[str, object]]]:
        """Read the source revision and rows inside the caller's transaction."""
        return (
            self._source_revision(connection, site_id=site_id),
            self._load_base_rows(connection),
            self._load_ac_rows(connection),
        )

    @staticmethod
    def _source_revision(
        connection: sqlite3.Connection,
        *,
        site_id: str,
    ) -> int:
        row = connection.execute(
            "SELECT revision FROM ap_identity_source_state WHERE site_id = ?",
            (site_id,),
        ).fetchone()
        return int(row["revision"] or 0) if row is not None else 0

    def has_source_rows(self) -> bool:
        with self.database.connect_readonly() as connection:
            row = connection.execute(
                """
                SELECT EXISTS(
                    SELECT 1 FROM ap_extension_points
                    UNION ALL
                    SELECT 1 FROM ac_fit_ap_resources
                    UNION ALL
                    SELECT 1 FROM ap_entities
                    UNION ALL
                    SELECT 1 FROM ac_fit_ap_optical
                    UNION ALL
                    SELECT 1 FROM trackside_ap_view_cache
                ) AS has_rows
                """
            ).fetchone()
        return bool(row and row["has_rows"])

    def exact_alias_rows(
        self,
        mac_key: str,
        *,
        site_id: str = "current",
    ) -> list[dict[str, object]]:
        with self.database.connect_readonly() as connection:
            rows = connection.execute(
                """
                SELECT a.*, e.*
                FROM ap_identity_mac_aliases a
                JOIN ap_identity_entities e ON e.entity_id = a.entity_id
                WHERE a.site_id = ?
                  AND a.mac_key = ?
                  AND a.is_active = 1
                ORDER BY a.match_priority DESC, a.alias_id
                """,
                (site_id, mac_key),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_alias_entity_rows(
        self,
        *,
        site_id: str = "current",
    ) -> list[dict[str, object]]:
        """Return active radio aliases and entity projections for read-only consumers."""

        with self.database.connect_readonly() as connection:
            rows = connection.execute(
                """
                SELECT a.mac_key, a.alias_type, a.source, a.match_priority,
                       a.confidence, a.radio_id, a.derivation_rule,
                       e.entity_id, e.effective_ap_name, e.effective_ap_mac_display,
                       e.effective_station, e.effective_section, e.effective_location,
                       e.effective_mileage, e.effective_direction,
                       e.effective_belong_type, e.effective_source,
                       e.data_quality_warning
                FROM ap_identity_mac_aliases a
                JOIN ap_identity_entities e ON e.entity_id = a.entity_id
                WHERE a.site_id = ? AND a.is_active = 1
                  AND a.alias_type IN (
                      'ac_radio_mac', 'ac_bssid', 'ac_bbssid',
                      'h3c_r1_derived', 'h3c_r2_derived'
                  )
                ORDER BY a.mac_key, a.match_priority DESC, a.alias_id
                """,
                (site_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def exact_alias_snapshot(
        self,
        mac_keys: Sequence[str],
        *,
        site_id: str = "current",
    ) -> tuple[dict[str, object] | None, int, list[dict[str, object]]]:
        keys = tuple(dict.fromkeys(str(key or "").strip() for key in mac_keys))
        keys = tuple(key for key in keys if key)
        with self.database.connect_readonly() as connection:
            connection.execute("BEGIN")
            state = connection.execute(
                "SELECT * FROM ap_identity_index_state WHERE site_id = ?",
                (site_id,),
            ).fetchone()
            source_revision = self._source_revision(
                connection,
                site_id=site_id,
            )
            rows: list[sqlite3.Row] = []
            for start in range(0, len(keys), 900):
                chunk = keys[start : start + 900]
                placeholders = ", ".join("?" for _ in chunk)
                rows.extend(
                    connection.execute(
                        f"""
                        SELECT a.*, e.*
                        FROM ap_identity_mac_aliases a
                        JOIN ap_identity_entities e ON e.entity_id = a.entity_id
                        WHERE a.site_id = ?
                          AND a.mac_key IN ({placeholders})
                          AND a.is_active = 1
                        ORDER BY a.mac_key, a.match_priority DESC, a.alias_id
                        """,
                        (site_id, *chunk),
                    ).fetchall()
                )
            connection.commit()
        return (
            _index_state_with_projection_version(state),
            source_revision,
            [dict(row) for row in rows],
        )

    def prefix_rows(
        self,
        mac_key: str,
        *,
        site_id: str = "current",
        prefix_bits: int = 36,
    ) -> list[dict[str, object]]:
        prefix_key = _normalized_prefix(mac_key, prefix_bits)
        if not prefix_key:
            return []
        with self.database.connect_readonly() as connection:
            rows = connection.execute(
                """
                SELECT p.*, e.*
                FROM ap_identity_h3c_prefixes p
                JOIN ap_identity_entities e ON e.entity_id = p.entity_id
                WHERE p.site_id = ?
                  AND p.prefix_bits = ?
                  AND p.prefix_key = ?
                  AND p.is_active = 1
                ORDER BY p.match_priority DESC, p.prefix_id
                """,
                (site_id, prefix_bits, prefix_key),
            ).fetchall()
        return [dict(row) for row in rows]

    def exact_name_rows(
        self,
        name: str,
        *,
        site_id: str = "current",
    ) -> list[dict[str, object]]:
        key = str(name or "").strip().casefold()
        if not key:
            return []
        with self.database.connect_readonly() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM ap_identity_entities
                WHERE site_id = ?
                  AND (
                    lower(trim(effective_ap_name)) = ?
                    OR lower(trim(effective_point_code)) = ?
                    OR lower(trim(ac_ap_name)) = ?
                    OR lower(trim(base_ap_name)) = ?
                  )
                ORDER BY effective_source = 'ac_runtime' DESC, entity_id
                """,
                (site_id, key, key, key, key),
            ).fetchall()
        return [dict(row) for row in rows]

    def entity_row(
        self,
        entity_id: str,
        *,
        site_id: str = "current",
    ) -> dict[str, object] | None:
        with self.database.connect_readonly() as connection:
            row = connection.execute(
                """
                SELECT *
                FROM ap_identity_entities
                WHERE site_id = ? AND entity_id = ?
                """,
                (site_id, str(entity_id or "")),
            ).fetchone()
        return dict(row) if row is not None else None

    def relation_identity_rows(
        self,
        *,
        site_id: str = "current",
    ) -> list[dict[str, object]] | None:
        """Read the identity fields needed by physical relation projection."""

        with self.database.connect_readonly() as connection:
            if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ap_identity_entities'"
            ).fetchone() is None:
                return None
            rows = connection.execute(
                """
                SELECT entity_id, effective_ap_mac_key, effective_serial_number,
                       ac_ap_uuid, ac_device_uuid
                FROM ap_identity_entities
                WHERE site_id = 'current' OR site_id = ?
                ORDER BY entity_id
                """,
                (site_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def runtime_entity_context_rows(
        self,
        entity_ids: Sequence[str],
        *,
        site_id: str = "current",
    ) -> dict[str, dict[str, object]]:
        """Read the identity/entity fields needed by runtime context enrichment."""
        ids = [str(entity_id or "") for entity_id in entity_ids if str(entity_id or "")]
        if not ids:
            return {}
        with self.database.connect_readonly() as connection:
            has_design_association = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_ap_design_association'"
            ).fetchone() is not None
            design_columns = "NULL AS point_id,NULL AS version_id"
            design_join = ""
            if has_design_association:
                design_columns = "a.point_id,a.version_id"
                design_join = (
                    "LEFT JOIN rail_ap_design_association a "
                    "ON a.ap_uuid=e.ac_ap_uuid AND a.status='active' AND a.review_required=0 "
                )
            rows = {}
            for offset in range(0, len(ids), 500):
                batch = ids[offset:offset + 500]
                placeholders = ",".join("?" for _ in batch)
                for row in connection.execute(
                    f"SELECT e.entity_id,e.ac_ap_uuid,e.ac_device_uuid,{design_columns} "
                    f"FROM ap_identity_entities e {design_join}"
                    f"WHERE e.site_id=? AND e.entity_id IN ({placeholders})",
                    (site_id, *batch),
                ):
                    rows[str(row["entity_id"])] = dict(row)
        return rows

    def identity_key_rows(self, keys: Sequence[str], *, site_id: str):
        """Read exact stable IDs, serials and controller-scoped names in a single snapshot."""
        with self.database.connect_readonly() as conn:
            conn.create_function("serial_key", 1, fit_ap_serial_identity_key, deterministic=True)
            conn.execute("BEGIN")
            state = conn.execute(
                "SELECT * FROM ap_identity_index_state WHERE site_id=?", (site_id,)
            ).fetchone()
            revision = self._source_revision(conn, site_id=site_id)
            rows = conn.execute(
                """
                WITH requested AS (
                    SELECT value AS lookup_key, json_extract(value,'$[0]') AS kind,
                           json_extract(value,'$[1]') AS controller,
                           json_extract(value,'$[2]') AS wanted FROM json_each(:keys)
                ), candidates AS (
                    SELECT k.lookup_key, e.entity_id FROM ap_identity_entities e
                    JOIN requested k ON k.kind='serial' AND serial_key(e.effective_serial_number)=k.wanted
                    WHERE e.site_id=:site
                    UNION ALL
                    SELECT k.lookup_key, e.entity_id FROM requested k JOIN ap_identity_entities e
                    ON (e.entity_id=k.wanted OR e.ac_ap_uuid=k.wanted)
                    WHERE k.kind='ap_id' AND e.site_id=:site
                    UNION ALL
                    SELECT k.lookup_key, e.entity_id FROM requested k JOIN ac_fit_ap_resources r
                    ON r.ac_device_uuid=k.controller AND r.ap_name=k.wanted
                    JOIN ap_identity_entities e ON e.ac_ap_uuid=r.ap_uuid
                    WHERE k.kind='ac_name' AND e.site_id=:site
                )
                SELECT c.lookup_key,e.* FROM candidates c JOIN ap_identity_entities e
                ON c.entity_id=e.entity_id ORDER BY c.lookup_key,e.entity_id
                """,
                {"keys": json.dumps(keys), "site": site_id},
            ).fetchall()
        return _index_state_with_projection_version(state), revision, [dict(row) for row in rows]

    def list_entity_rows(
        self,
        *,
        site_id: str = "current",
    ) -> list[dict[str, object]]:
        with self.database.connect_readonly() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM ap_identity_entities
                WHERE site_id = ?
                ORDER BY effective_station, effective_ap_name, entity_id
                """,
                (site_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def search_entity_rows(
        self,
        query: str,
        *,
        site_id: str = "current",
        limit: int = 200,
    ) -> list[dict[str, object]]:
        text = str(query or "").strip()
        like = f"%{text}%"
        with self.database.connect_readonly() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM ap_identity_entities
                WHERE site_id = ?
                  AND (
                    effective_ap_name LIKE ?
                    OR effective_point_code LIKE ?
                    OR effective_station LIKE ?
                    OR effective_section LIKE ?
                    OR ac_ap_name LIKE ?
                    OR base_ap_name LIKE ?
                  )
                ORDER BY effective_station, effective_ap_name, entity_id
                LIMIT ?
                """,
                (site_id, like, like, like, like, like, like, max(1, limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def conflict_rows(
        self,
        *,
        site_id: str = "current",
        active_only: bool = True,
    ) -> list[dict[str, object]]:
        resolved_clause = "AND c.resolved_at IS NULL" if active_only else ""
        with self.database.connect_readonly() as connection:
            rows = connection.execute(
                f"""
                SELECT c.*, e.effective_ap_name, e.effective_ap_mac_display,
                       e.effective_station, e.ac_ap_mac_key, e.base_ap_mac_key,
                       e.base_record_id
                FROM ap_identity_conflicts c
                JOIN ap_identity_entities e ON e.entity_id = c.entity_id
                WHERE c.site_id = ?
                {resolved_clause}
                ORDER BY c.detected_at DESC, c.conflict_id DESC
                """,
                (site_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _load_base_rows(connection: sqlite3.Connection) -> list[dict[str, object]]:
        return [
            dict(row)
            for row in connection.execute(
                """
                SELECT *
                FROM ap_extension_points
                ORDER BY updated_at DESC, id DESC
                """
            ).fetchall()
        ]

    @staticmethod
    def _load_ac_rows(connection: sqlite3.Connection) -> list[dict[str, object]]:
        rows = [
            dict(row)
            for row in connection.execute(
                f"""
                SELECT r.*,
                       d.device_vendor AS vendor,
                       f.model AS ac_model,
                       f.software_version AS ac_software_version,
                       COALESCE(NULLIF(m.site_name, ''), r.site) AS site_name,
                       m.belong_type AS metadata_belong_type,
                       m.belong_section AS metadata_belong_section,
                       m.section_start_station AS metadata_section_start_station,
                       m.section_end_station AS metadata_section_end_station,
                       m.mileage AS metadata_mileage,
                       m.location_note AS metadata_location_note,
                       m.direction AS metadata_direction
                FROM ac_fit_ap_resources r
                LEFT JOIN {engineering_read_source(connection)} m ON m.ap_uuid = r.ap_uuid
                LEFT JOIN devices d ON d.device_uuid = r.ac_device_uuid
                LEFT JOIN device_facts f ON f.device_uuid = r.ac_device_uuid
                ORDER BY r.updated_at DESC, r.id DESC
                """
            ).fetchall()
        ]
        by_uuid = {
            str(row.get("ap_uuid") or ""): row
            for row in rows
            if row.get("ap_uuid")
        }
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            ("ap_identity_radio_evidence",),
        ).fetchone() is not None:
            evidence_rows = connection.execute(
                "SELECT ap_uuid, rid, bbssid FROM ap_identity_radio_evidence"
            ).fetchall()
        else:
            evidence_rows = connection.execute(
                """
                SELECT h.ap_uuid, h.rid, h.bbssid
                FROM ac_fit_ap_radio_history h
                JOIN (
                    SELECT ap_uuid, rid, MAX(id) AS latest_id
                    FROM ac_fit_ap_radio_history
                    WHERE bbssid IS NOT NULL AND trim(bbssid) != ''
                    GROUP BY ap_uuid, rid
                ) latest ON latest.latest_id = h.id
                """
            ).fetchall()
        for evidence in evidence_rows:
            row = by_uuid.get(str(evidence["ap_uuid"] or ""))
            rid = int(evidence["rid"] or 0)
            if row is not None and rid > 0:
                row[f"rid{rid}_bbssid_history"] = evidence["bbssid"]
        lldp_by_mac = ApIdentityRepository._load_lldp_station_evidence(connection)
        for row in rows:
            ap_mac = normalize_mac_key(row.get("ap_mac") or row.get("ap_mac_norm"))
            if ap_mac and ap_mac in lldp_by_mac:
                row.update(lldp_by_mac[ap_mac])
        rows.extend(
            ApIdentityRepository._load_legacy_rows(
                connection,
                table="ap_entities",
                columns=(
                    "id",
                    "ap_uuid",
                    "ac_device_uuid",
                    "ap_name",
                    "ap_mac",
                    "serial_number",
                    "station",
                    "milestone",
                    "direction",
                    "location_note",
                    "last_resource_update_at",
                    "updated_at",
                ),
                aliases={
                    "station": "site_name",
                    "milestone": "mileage",
                    "last_resource_update_at": "collected_at",
                },
            )
        )
        rows.extend(
            ApIdentityRepository._load_legacy_rows(
                connection,
                table="ac_fit_ap_optical",
                columns=(
                    "id",
                    "ap_uuid",
                    "ac_device_uuid",
                    "ap_name",
                    "ap_mac",
                    "site",
                    "collected_at",
                    "updated_at",
                ),
                aliases={"site": "site_name"},
            )
        )
        rows.extend(
            ApIdentityRepository._load_legacy_rows(
                connection,
                table="trackside_ap_view_cache",
                columns=(
                    "id",
                    "ap_uuid",
                    "ap_name",
                    "ap_mac",
                    "station",
                    "last_collected_at",
                    "updated_at",
                ),
                aliases={
                    "station": "site_name",
                    "last_collected_at": "collected_at",
                },
            )
        )
        return rows

    @staticmethod
    def _load_lldp_station_evidence(
        connection: sqlite3.Connection,
    ) -> dict[str, dict[str, object]]:
        """Load only unique structured switch/station evidence for AP MACs."""

        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if not {"device_lldp_neighbors", "devices"}.issubset(tables):
            return {}
        rows = connection.execute(
            f"""
            SELECT l.neighbor_mac,
                   d.device_uuid AS switch_device_uuid,
                   d.station_id AS switch_station_id,
                   d.station AS device_station,
                   formal.station_name AS formal_station_name
            FROM device_lldp_neighbors l
            JOIN {device_engineering_read_source(connection)} d ON d.device_uuid = l.device_uuid
            LEFT JOIN ap_extension_points formal
              ON formal.belong_type = '__base_station__'
             AND formal.station_id = d.station_id
            WHERE l.neighbor_present=1 AND LOWER(TRIM(d.device_type)) IN ('sw', 'switch', '交换机')
            """
        ).fetchall()
        candidates: dict[str, list[tuple[str, str, str]]] = {}
        for row in rows:
            mac_key = normalize_mac_key(row["neighbor_mac"])
            switch_uuid = str(row["switch_device_uuid"] or "").strip()
            if not mac_key or not switch_uuid:
                continue
            candidates.setdefault(mac_key, []).append(
                (
                    switch_uuid,
                    str(row["switch_station_id"] or "").strip(),
                    str(row["formal_station_name"] or row["device_station"] or "").strip(),
                )
            )
        result: dict[str, dict[str, object]] = {}
        for mac_key, values in candidates.items():
            unique = tuple(dict.fromkeys(values))
            switch_uuids = {item[0] for item in unique}
            station_ids = {item[1] for item in unique if item[1]}
            stations = {item[2] for item in unique if item[2]}
            station_conflict = len(station_ids) > 1 or len(stations) > 1
            switch_conflict = len(switch_uuids) > 1
            selected = unique[0]
            result[mac_key] = {
                "_lldp_valid": bool(switch_uuids),
                "_lldp_conflict": station_conflict,
                "_lldp_switch_uuid": selected[0] if not station_conflict else "",
                "_lldp_station_id": selected[1] if not station_conflict else "",
                "_lldp_station": selected[2] if not station_conflict else "",
                "_lldp_switch_conflict": switch_conflict,
            }
        return result

    @staticmethod
    def _load_legacy_rows(
        connection: sqlite3.Connection,
        *,
        table: str,
        columns: Sequence[str],
        aliases: Mapping[str, str],
    ) -> list[dict[str, object]]:
        available = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        selected = [column for column in columns if column in available]
        if not selected:
            return []
        result: list[dict[str, object]] = []
        for row in connection.execute(
            f"SELECT {', '.join(selected)} FROM {table}"
        ).fetchall():
            payload = dict(row)
            for source, target in aliases.items():
                if payload.get(source) not in (None, ""):
                    payload[target] = payload[source]
            payload["_identity_source"] = "legacy_cache"
            payload["_identity_source_id"] = f"{table}:{payload.get('id')}"
            payload["_identity_legacy_table"] = table
            result.append(payload)
        return result

    @staticmethod
    def _replace_index(
        connection: sqlite3.Connection,
        build: ApIdentityIndexBuild,
        *,
        site_id: str,
        reason: str,
        revision: int,
        built_at: str,
        source_revision: int,
        diagnostics: Mapping[str, int],
        build_duration_ms: float,
    ) -> None:
        for table in (
            "ap_identity_conflicts",
            "ap_identity_mac_aliases",
            "ap_identity_h3c_prefixes",
            "ap_identity_entities",
        ):
            connection.execute(f"DELETE FROM {table} WHERE site_id = ?", (site_id,))

        entity_columns = tuple(ApIdentityEntityRecordColumns)
        for entity in build.entities:
            values = asdict(entity)
            values["created_at"] = built_at
            values["updated_at"] = built_at
            _insert(connection, "ap_identity_entities", (*entity_columns, "created_at", "updated_at"), values)

        for alias in build.aliases:
            values = asdict(alias)
            values["is_exact"] = int(bool(values["is_exact"]))
            values["is_active"] = 1
            values["created_at"] = built_at
            values["updated_at"] = built_at
            _insert(
                connection,
                "ap_identity_mac_aliases",
                (
                    "site_id",
                    "entity_id",
                    "mac_key",
                    "mac_display",
                    "alias_type",
                    "source",
                    "match_priority",
                    "confidence",
                    "radio_id",
                    "derivation_rule",
                    "is_exact",
                    "is_active",
                    "created_at",
                    "updated_at",
                ),
                values,
            )

        for prefix in build.prefixes:
            values = asdict(prefix)
            values["is_active"] = 1
            values["created_at"] = built_at
            values["updated_at"] = built_at
            _insert(
                connection,
                "ap_identity_h3c_prefixes",
                (
                    "site_id",
                    "entity_id",
                    "base_mac_key",
                    "prefix_key",
                    "prefix_bits",
                    "derivation_rule",
                    "source",
                    "match_priority",
                    "confidence",
                    "is_active",
                    "created_at",
                    "updated_at",
                ),
                values,
            )

        for conflict in build.conflicts:
            values = asdict(conflict)
            values["detected_at"] = built_at
            values["resolved_at"] = None
            values["details_json"] = json.dumps(
                values.pop("details"),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            _insert(
                connection,
                "ap_identity_conflicts",
                (
                    "site_id",
                    "entity_id",
                    "conflict_type",
                    "ac_value",
                    "base_value",
                    "effective_source",
                    "detected_at",
                    "resolved_at",
                    "details_json",
                ),
                values,
            )

        connection.execute(
            """
            INSERT INTO ap_identity_index_state (
                site_id, revision, source_revision,
                base_record_count, ac_record_count,
                entity_count, alias_count, prefix_count, conflict_count,
                actual_radio_alias_count, actual_bssid_alias_count,
                actual_bbssid_alias_count, derived_alias_count,
                ambiguous_alias_count, build_duration_ms, diagnostics_json,
                build_reason, built_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(site_id) DO UPDATE SET
                revision = excluded.revision,
                source_revision = excluded.source_revision,
                base_record_count = excluded.base_record_count,
                ac_record_count = excluded.ac_record_count,
                entity_count = excluded.entity_count,
                alias_count = excluded.alias_count,
                prefix_count = excluded.prefix_count,
                conflict_count = excluded.conflict_count,
                actual_radio_alias_count = excluded.actual_radio_alias_count,
                actual_bssid_alias_count = excluded.actual_bssid_alias_count,
                actual_bbssid_alias_count = excluded.actual_bbssid_alias_count,
                derived_alias_count = excluded.derived_alias_count,
                ambiguous_alias_count = excluded.ambiguous_alias_count,
                build_duration_ms = excluded.build_duration_ms,
                diagnostics_json = excluded.diagnostics_json,
                build_reason = excluded.build_reason,
                built_at = excluded.built_at
            """,
            (
                site_id,
                revision,
                source_revision,
                build.base_record_count,
                build.ac_record_count,
                len(build.entities),
                len(build.aliases),
                len(build.prefixes),
                len(build.conflicts),
                diagnostics["actual_radio_alias_count"],
                diagnostics["actual_bssid_alias_count"],
                diagnostics["actual_bbssid_alias_count"],
                diagnostics["derived_alias_count"],
                diagnostics["ambiguous_alias_count"],
                build_duration_ms,
                json.dumps(diagnostics, ensure_ascii=False, separators=(",", ":")),
                reason,
                built_at,
            ),
        )


ApIdentityEntityRecordColumns = (
    "entity_id",
    "site_id",
    "effective_ap_name",
    "effective_ap_mac_key",
    "effective_ap_mac_display",
    "effective_station",
    "effective_section",
    "effective_point_code",
    "effective_serial_number",
    "effective_location",
    "effective_mileage",
    "effective_direction",
    "effective_belong_type",
    "station_source",
    "section_source",
    "location_source",
    "mileage_source",
    "direction_source",
    "belong_type_source",
    "ac_ap_uuid",
    "ac_device_uuid",
    "ac_ap_name",
    "ac_ap_mac_key",
    "ac_station",
    "ac_section",
    "ac_updated_at",
    "base_record_id",
    "base_ap_name",
    "base_ap_mac_key",
    "base_station",
    "base_section",
    "base_updated_at",
    "effective_source",
    "identity_status",
    "data_quality_warning",
    "topology_warning",
)


def _normalized_prefix(value: object, bits: int) -> str | None:
    key = str(value or "").strip().casefold()
    if (
        len(key) != 12
        or any(char not in "0123456789abcdef" for char in key)
        or bits <= 0
        or bits > 48
        or bits % 4
    ):
        return None
    return key[: bits // 4]


def _insert(
    connection: sqlite3.Connection,
    table: str,
    columns: Sequence[str],
    values: Mapping[str, object],
) -> None:
    names = ", ".join(columns)
    placeholders = ", ".join("?" for _ in columns)
    connection.execute(
        f"INSERT INTO {table} ({names}) VALUES ({placeholders})",
        [values.get(column) for column in columns],
    )


def _build_diagnostics(build: ApIdentityIndexBuild) -> dict[str, int]:
    counts = {
        "topology_projection_version": AP_TOPOLOGY_PROJECTION_VERSION,
        "actual_radio_alias_count": 0,
        "actual_bssid_alias_count": 0,
        "actual_bbssid_alias_count": 0,
        "derived_alias_count": 0,
        "ambiguous_alias_count": 0,
    }
    entities_by_mac: dict[str, set[str]] = {}
    for alias in build.aliases:
        if alias.alias_type == "ac_radio_mac":
            counts["actual_radio_alias_count"] += 1
        elif alias.alias_type == "ac_bssid":
            counts["actual_bssid_alias_count"] += 1
        elif alias.alias_type == "ac_bbssid":
            counts["actual_bbssid_alias_count"] += 1
        elif alias.alias_type in {"h3c_r1_derived", "h3c_r2_derived"}:
            counts["derived_alias_count"] += 1
        if alias.alias_type in {
            "ac_radio_mac",
            "ac_bssid",
            "ac_bbssid",
            "h3c_r1_derived",
            "h3c_r2_derived",
        }:
            entities_by_mac.setdefault(alias.mac_key, set()).add(alias.entity_id)
    counts["ambiguous_alias_count"] = sum(
        1 for entities in entities_by_mac.values() if len(entities) > 1
    )
    return counts


def _index_state_with_projection_version(
    row: sqlite3.Row | None,
) -> dict[str, object] | None:
    if row is None:
        return None
    state = dict(row)
    try:
        diagnostics = json.loads(str(state.get("diagnostics_json") or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        diagnostics = {}
    state["topology_projection_version"] = int(
        diagnostics.get("topology_projection_version") or 0
    ) if isinstance(diagnostics, dict) else 0
    return state


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


__all__ = ["ApIdentityRepository"]
