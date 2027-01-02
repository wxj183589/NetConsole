from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.services.site_manager import SiteManager
from netconsole.utils.text_encoding import read_text_with_fallback
from netconsole.models.api.ac_management import AcApDetailDTO, AcRadioDTO
from netconsole.models.api.ac_mesh_link import (
    AcMeshApDTO,
    AcMeshApPageDTO,
    AcMeshLinkPageDTO,
    AcMeshLinkRecordDTO,
    AcMeshLinkSummaryDTO,
    AcMeshMrDetailDTO,
    AcMeshMrEventDTO,
    AcMeshMrPageDTO,
    AcMeshMrStatusDTO,
    AcMeshRawTailDTO,
    AcMeshSnapshotDTO,
    AcMeshSnapshotDetailDTO,
    AcMeshSnapshotPageDTO,
)
from netconsole.services.ac.query_service import AcManagementQueryService
from netconsole.services.ap_identity import ApIdentityQueryService
from netconsole.repositories.ground_arp_repository import GroundArpRepository
from netconsole.services.ap_identity.normalizers import format_mac, normalize_mac_key
from netconsole.models.ap_identity_index import ApIdentityMatch


_FRESH_SECONDS = 30
_STALE_SECONDS = 300


def _first_nonempty_text(primary: object, fallback: object) -> str:
    """Return the first non-empty text value without treating valid falsey values as empty."""
    for value in (primary, fallback):
        if value is None:
            continue
        if isinstance(value, str):
            if value.strip():
                return value
            continue
        return str(value)
    return ""


def _normalize_vehicle_mac(value: object) -> str:
    from netconsole.services.vehicle_mr_online import normalize_mac

    return normalize_mac(value)


def _parse_train_identity(value: str):
    from netconsole.services.vehicle_mr_online import parse_train_identity

    return parse_train_identity(value)


def _online_link_statuses() -> set[str]:
    from netconsole.services.vehicle_mr_online import ONLINE_LINK_STATUSES

    return ONLINE_LINK_STATUSES


@dataclass(frozen=True)
class _MrDevice:
    id: int
    uuid: str
    name: str
    system_name: str
    mac_address: str
    management_ip: str
    train_no: str
    car_end: str
    backup_address: str = ""


@dataclass(frozen=True)
class _MrIdentityProjection:
    """The AC identity fields needed by cross-domain pages.

    This deliberately does not carry current MESH links.  Ground heartbeat
    pages can use the device registry and the AP identity index without
    materialising the latest (potentially very large) link snapshot.
    """

    mr_device_id: str
    resolved_ap: str = ""
    resolved_ap_station: str = ""
    resolved_ap_section: str = ""
    identity_status: str = "unresolved"
    data_status: str = "no_data"


@dataclass(frozen=True)
class _ApCandidate:
    detail: AcApDetailDTO
    radio: AcRadioDTO | None = None


class _StaticApCandidate:
    """Adapter for a formal static AP row when AC runtime data is absent."""

    radio = None

    def __init__(self, row: dict[str, object]) -> None:
        mac = _normalize_vehicle_mac(row.get("ap_mac_norm") or row.get("ap_mac_display"))
        self.detail = SimpleNamespace(
            ap=SimpleNamespace(
                id=f"ap:{row.get('id')}",
                name=str(row.get("ap_name") or ""),
                mac=format_mac(mac),
                station=str(row.get("station_name") or ""),
                section=str(row.get("section_name") or ""),
                mileage=str(row.get("mileage_text") or ""),
                direction=str(row.get("line_side") or ""),
                status="unknown", ip="", ac_id="", model="",
            ),
            optical=SimpleNamespace(rx_power="", switch_rx_power=""),
        )


_ApIndexes = dict[str, dict[str, list[_ApCandidate]]]


class AcMeshLinkQueryService:
    """读取 AC Mesh-Link 已落盘快照，不执行采集或写入。"""

    def __init__(
        self,
        paths: PathResolver,
        *,
        now_provider: Callable[[], datetime] | None = None,
        fresh_seconds: int = _FRESH_SECONDS,
        stale_seconds: int = _STALE_SECONDS,
    ) -> None:
        self.paths = paths
        self.ac_query = AcManagementQueryService(paths)
        self.now_provider = now_provider or datetime.now
        self.fresh_seconds = max(1, int(fresh_seconds))
        self.stale_seconds = max(self.fresh_seconds, int(stale_seconds))
        self._ap_cache: dict[str, tuple[tuple[int, int, int, int], _ApIndexes]] = {}
        self._ap_projection_cache: dict[
            tuple[str, tuple[int, int, int, int], tuple[str, ...]], _ApIndexes
        ] = {}
        self._ap_cache_lock = threading.Lock()
        self.runtime_context_for_site = None

    def _peer_matches(self, site_id: str, identity_query, macs):
        if self.runtime_context_for_site is not None:
            snapshot = self.runtime_context_for_site(site_id, peer=True).lookup(macs)
            if snapshot.status == "ready":
                return {key: context.identity for key, context in snapshot.contexts.items()}
        return identity_query.resolve_peer_macs(macs).matches

    def current_site_id(self) -> str:
        return self.ac_query.current_site_id()

    def get_summary(self, site_id: str) -> AcMeshLinkSummaryDTO:
        snapshot = self._latest_snapshot(site_id)
        mrs = self._mr_rows(site_id, snapshot=snapshot)
        links = self._link_rows(site_id, snapshot=snapshot)
        if snapshot is None:
            return AcMeshLinkSummaryDTO(
                site_id=site_id,
                registered_mrs=len(mrs),
                unknown_mrs=len(mrs),
                message="暂无 AC Mesh-Link 快照，请先执行 Mesh-Link 刷新。",
            )
        offline_ap_ids = self._offline_ap_ids(site_id)
        return AcMeshLinkSummaryDTO(
            site_id=site_id,
            controller_id=snapshot.controller_id,
            controller_name=snapshot.controller_name,
            registered_mrs=sum(bool(item.mr_device_id) for item in mrs),
            online_mrs=sum(item.online_status == "online" for item in mrs),
            offline_mrs=sum(item.online_status == "offline" for item in mrs),
            stale_mrs=sum(item.online_status == "stale" for item in mrs),
            unknown_mrs=sum(item.online_status == "unknown" for item in mrs),
            active_links=sum(item.data_status == "fresh" and item.mr_online_status == "online" for item in links),
            link_total=len(links),
            unmatched_links=sum(item.match_method == "unmatched" for item in links),
            offline_ap_links=sum(item.peer_ap_id in offline_ap_ids for item in links),
            updated_at=snapshot.collected_at,
            age_seconds=snapshot.age_seconds,
            data_status=snapshot.data_status,
            source_type=snapshot.source_type,
            raw_available=self._raw_path(site_id, snapshot).is_file(),
            message=snapshot.error_summary,
            unique_peer_aps=len({item.peer_ap_id or item.peer_ap_mac for item in links if item.peer_ap_id or item.peer_ap_mac}),
            abnormal_mrs=sum(any(peer.match_warning for peer in item.peer_aps) for item in mrs),
            device_time=snapshot.device_time,
            received_at=snapshot.received_at,
        )

    def list_current_links(
        self,
        site_id: str,
        *,
        controller_id: str = "",
        mr_name: str = "",
        mr_mac: str = "",
        peer_ap_name: str = "",
        peer_ap_mac: str = "",
        station: str = "",
        section: str = "",
        line_side: str = "",
        match_status: str = "",
        query: str = "",
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "mr_name",
        sort_order: str = "asc",
    ) -> AcMeshLinkPageDTO:
        items = self._link_rows(site_id)
        filters = {
            "controller_id": controller_id,
            "mr_name": mr_name,
            "mr_mac": mr_mac,
            "peer_ap_name": peer_ap_name,
            "peer_ap_mac": peer_ap_mac,
            "station": station,
            "section": section,
            "line_side": line_side,
        }
        for field, value in filters.items():
            if value:
                needle = value.casefold()
                items = [item for item in items if needle in str(getattr(item, field)).casefold()]
        if match_status == "matched":
            items = [item for item in items if item.match_method != "unmatched"]
        elif match_status == "unmatched":
            items = [item for item in items if item.match_method == "unmatched"]
        if query:
            needle = query.casefold()
            items = [
                item
                for item in items
                if needle
                in " ".join(
                    (item.mr_name, item.mr_mac, item.peer_ap_name, item.peer_ap_mac, item.station, item.section)
                ).casefold()
            ]
        items.sort(key=lambda item: self._link_sort_key(item, sort_by), reverse=sort_order == "desc")
        return self._page_links(items, page, page_size)

    def list_all_current_links(self, site_id: str) -> list[AcMeshLinkRecordDTO]:
        """Read one complete current snapshot for internal relation consumers."""
        db_path = self._snapshot_db_path(site_id)
        if not db_path.is_file():
            return []
        with closing(self._connect(db_path)) as conn:
            # Keep the selected snapshot and its links together even during retention cleanup.
            conn.execute("BEGIN")
            row = self._snapshot_row(conn, None)
            if row is None:
                return []
            raw_rows = self._snapshot_link_rows(conn, int(row["id"]))
        if not raw_rows:
            return []
        snapshot = self._snapshot_dto(site_id, dict(row), self._device_rows(site_id))
        items = self._link_rows(site_id, snapshot=snapshot, raw_rows=raw_rows)
        items.sort(key=lambda item: self._link_sort_key(item, "mr_name"))
        return items

    def current_links_for_fit_ap(
        self, site_id: str, *, controller_id: str, ap_id: str,
    ) -> list[AcMeshLinkRecordDTO]:
        """Read the selected controller's latest snapshot and exact AP matches."""
        if not controller_id or not ap_id:
            return []
        db_path = self._snapshot_db_path(site_id)
        if not db_path.is_file():
            return []
        devices = self._device_rows(site_id)
        controller = next((row for row in devices if row.get("device_uuid") == controller_id), None)
        if controller is None:
            return []
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "vehicle_mr_online_snapshots"):
                return []
            row = conn.execute(
                """
                SELECT snapshot.*, session.ac_device_id, session.ac_name
                FROM vehicle_mr_online_snapshots snapshot
                JOIN vehicle_mr_online_sessions session ON session.session_id = snapshot.session_id
                WHERE session.ac_device_id = ?
                ORDER BY snapshot.local_time DESC, snapshot.id DESC LIMIT 1
                """,
                (controller["id"],),
            ).fetchone()
        if row is None:
            return []
        snapshot = self._snapshot_dto(site_id, dict(row), devices)
        return [
            item for item in self._link_rows(site_id, snapshot=snapshot)
            if item.controller_id == controller_id and item.peer_ap_id == ap_id
            and item.match_method != "unmatched"
        ]

    def current_link_summaries_for_ap_macs(
        self,
        site_id: str,
        ap_macs: list[str],
    ) -> dict[str, dict[str, object]]:
        """按页内物理 AP MAC 返回轻量 MESH 摘要，不构建全量链路 DTO。"""
        physical_keys = sorted(
            {
                key
                for value in ap_macs
                if (key := normalize_mac_key(value))
            }
        )
        if not physical_keys:
            return {}
        alias_candidates: dict[str, set[str]] = {
            key: {key}
            for key in physical_keys
        }
        site_db = self.paths.site_db_path(site_id)
        if site_db.is_file():
            with closing(self._connect(site_db)) as conn:
                if self._table_exists(conn, "ap_identity_entities") and self._table_exists(
                    conn,
                    "ap_identity_mac_aliases",
                ):
                    placeholders = ", ".join("?" for _ in physical_keys)
                    rows = conn.execute(
                        f"""
                        SELECT e.effective_ap_mac_key AS physical_mac_key,
                               a.mac_key AS alias_mac_key
                        FROM ap_identity_entities e
                        JOIN ap_identity_mac_aliases a
                          ON a.site_id = e.site_id
                         AND a.entity_id = e.entity_id
                        WHERE e.site_id = 'current'
                          AND e.effective_ap_mac_key IN ({placeholders})
                          AND a.is_active = 1
                          AND a.is_exact = 1
                        """,
                        physical_keys,
                    ).fetchall()
                    for row in rows:
                        physical = normalize_mac_key(row["physical_mac_key"])
                        alias = normalize_mac_key(row["alias_mac_key"])
                        if physical in alias_candidates and alias:
                            alias_candidates[physical].add(alias)
        physicals_by_alias: dict[str, set[str]] = {}
        for physical, aliases in alias_candidates.items():
            for alias in aliases:
                physicals_by_alias.setdefault(alias, set()).add(physical)
        unique_aliases = {
            alias: next(iter(physicals))
            for alias, physicals in physicals_by_alias.items()
            if len(physicals) == 1
        }
        snapshot = self._latest_snapshot(site_id)
        snapshot_db = self._snapshot_db_path(site_id)
        if snapshot is None or not snapshot_db.is_file() or not unique_aliases:
            return {}
        aliases = sorted(unique_aliases)
        placeholders = ", ".join("?" for _ in aliases)
        expression = "replace(replace(replace(lower(COALESCE(local_mac, '')), ':', ''), '-', ''), ' ', '')"
        with closing(self._connect(snapshot_db)) as conn:
            if not self._table_exists(conn, "vehicle_mr_online_links"):
                return {}
            rows = conn.execute(
                f"""
                SELECT peer_name, local_mac, ac_time, created_at
                FROM vehicle_mr_online_links
                WHERE snapshot_id = ?
                  AND {expression} IN ({placeholders})
                ORDER BY id
                """,
                [snapshot.id, *aliases],
            ).fetchall()
        summaries: dict[str, dict[str, object]] = {}
        for row in rows:
            alias = normalize_mac_key(row["local_mac"])
            physical = unique_aliases.get(alias)
            if not physical:
                continue
            summary = summaries.setdefault(
                physical,
                {"mr_names": set(), "updated_at": ""},
            )
            name = str(row["peer_name"] or "").strip()
            if name:
                names = summary["mr_names"]
                if isinstance(names, set):
                    names.add(name)
            updated_at = max(
                str(summary.get("updated_at") or ""),
                str(row["ac_time"] or row["created_at"] or snapshot.collected_at),
            )
            summary["updated_at"] = updated_at
        return summaries

    def list_unmatched_links(self, site_id: str, **kwargs) -> AcMeshLinkPageDTO:
        return self.list_current_links(site_id, match_status="unmatched", **kwargs)

    def list_mrs(
        self,
        site_id: str,
        *,
        online_status: str = "",
        train_no: str = "",
        mr_name: str = "",
        station: str = "",
        section: str = "",
        line_side: str = "",
        peer_ap_name: str = "",
        unmatched_only: bool = False,
        query: str = "",
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "train_no",
        sort_order: str = "asc",
        car_end: str = "",
        data_status: str = "",
        match_status: str = "",
        multiple_peers: bool = False,
        abnormal_only: bool = False,
    ) -> AcMeshMrPageDTO:
        items = self._mr_rows(site_id)
        if car_end:
            items = [item for item in items if item.car_end == car_end]
        if data_status:
            items = [item for item in items if item.data_status == data_status]
        if multiple_peers:
            items = [item for item in items if len(item.peer_aps) > 1]
        if abnormal_only:
            items = [item for item in items if item.match_warning or any(peer.match_warning for peer in item.peer_aps)]
        if match_status:
            items = [item for item in items if any(
                (peer.match_method != "unmatched" if match_status == "matched" else
                 "多个" in peer.match_warning if match_status == "conflict" else peer.match_method == "unmatched")
                for peer in item.peer_aps
            )]
        filters = {
            "online_status": online_status,
            "train_no": train_no,
            "mr_name": mr_name,
            "station": station,
            "section": section,
            "line_side": line_side,
            "peer_ap_name": peer_ap_name,
        }
        for field, value in filters.items():
            if value:
                needle = value.casefold()
                items = [item for item in items if needle in str(getattr(item, field)).casefold()
                         or (field == "peer_ap_name" and any(needle in peer.peer_ap_name.casefold() for peer in item.peer_aps))]
        if unmatched_only:
            items = [item for item in items if item.match_method == "unmatched"]
        if query:
            needle = query.casefold()
            items = [
                item
                for item in items
                if needle
                in " ".join(
                    (item.train_display_name, item.mr_id, item.mr_name, item.mr_mac, *item.management_ips,
                     item.peer_ap_name, item.station, item.section,
                     *(f"{peer.peer_ap_name} {peer.peer_ap_mac} {peer.bssid}" for peer in item.peer_aps))
                ).casefold()
            ]
        items.sort(key=lambda item: self._mr_sort_key(item, sort_by), reverse=sort_order == "desc")
        return self._page_mrs(items, page, page_size)

    def list_mr_identity_projection(
        self,
        site_id: str,
        mr_ids: Iterable[str] | None = None,
    ) -> dict[str, _MrIdentityProjection]:
        """Resolve MR-to-AP identity without loading the current MESH links.

        Consumers such as Ground heartbeat need only the registered MR's
        resolved AP and identity status.  Calling ``list_mrs`` for that small
        projection also parses every link in the latest AC snapshot, which is
        needlessly expensive for large sites and can be unrelated to a
        selected historical Ground run.
        """
        requested = None if mr_ids is None else {str(value) for value in mr_ids}
        if requested == set():
            return {}

        devices = [
            device for device in self._mr_devices(site_id)
            if requested is None or device.uuid in requested
        ]
        if not devices:
            return {}

        snapshot = self._latest_snapshot(site_id)
        data_status = snapshot.data_status if snapshot is not None else "no_data"
        identity_query = ApIdentityQueryService(Database(self.paths.site_db_path(site_id)))
        identity_batch = identity_query.resolve_ap_macs(
            [device.mac_address for device in devices]
        ).matches
        result: dict[str, _MrIdentityProjection] = {}
        for device in devices:
            identity = self._batch_identity_match(identity_batch, device.mac_address)
            result[device.uuid] = _MrIdentityProjection(
                mr_device_id=device.uuid,
                resolved_ap=(identity.effective_ap_name if identity and identity.matched else ""),
                resolved_ap_station=(str(identity.station or "").strip() if identity and identity.matched else ""),
                resolved_ap_section=(str(identity.section or "").strip() if identity and identity.matched else ""),
                identity_status=identity.status if identity else "unresolved",
                data_status=data_status,
            )
        return result

    def list_offline_mrs(self, site_id: str, **kwargs) -> AcMeshMrPageDTO:
        return self.list_mrs(site_id, online_status="offline", **kwargs)

    def get_mr_link_detail(
        self, site_id: str, mr_id: str, *, start_time: str = "", end_time: str = "",
        page: int = 1, page_size: int = 100,
    ) -> AcMeshMrDetailDTO | None:
        mr = next((item for item in self._mr_rows(site_id) if item.mr_id == mr_id), None)
        if mr is None:
            return None
        links = [item for item in self._link_rows(site_id) if item.mr_id == mr_id]
        history, total = self._history_links(site_id, mr, start_time, end_time, page, page_size)
        return AcMeshMrDetailDTO(
            mr=mr, current_links=links, recent_events=self._recent_events(site_id, mr),
            history_links=history, history_total=total, history_page=max(1, page),
            history_page_size=max(1, min(page_size, 200)),
        )

    @staticmethod
    def _ap_key(link: AcMeshLinkRecordDTO) -> str:
        # Unresolved names never merge distinct observations or grant an AP identity.
        return link.peer_ap_id or link.peer_ap_mac or link.bssid or f"observation:{link.id}"

    @staticmethod
    def _batch_identity_match(batch: dict[str, ApIdentityMatch], value: object) -> ApIdentityMatch | None:
        """Resolve both canonical and vehicle-MAC key forms from one batch."""
        canonical = normalize_mac_key(value)
        vehicle = _normalize_vehicle_mac(value)
        return batch.get(canonical) or batch.get(vehicle)

    def list_peer_aps(self, site_id: str, *, query: str = "", station: str = "", section: str = "",
                      page: int = 1, page_size: int = 50) -> AcMeshApPageDTO:
        groups: dict[str, AcMeshApDTO] = {}
        for link in self._link_rows(site_id):
            if query and query.casefold() not in " ".join((link.peer_ap_name, link.peer_ap_mac, link.bssid,
                                                           link.mr_id, link.mr_name, link.train_no)).casefold():
                continue
            if station and station.casefold() not in link.station.casefold():
                continue
            if section and section.casefold() not in link.section.casefold():
                continue
            key = self._ap_key(link)
            group = groups.setdefault(key, AcMeshApDTO(ap_key=key, ap_name=link.peer_ap_name,
                mac=link.peer_ap_mac, station=link.station, section=link.section))
            group.relations.append(link)
            if link.bssid and link.bssid not in group.bssids:
                group.bssids.append(link.bssid)
        items = sorted(groups.values(), key=lambda item: (item.ap_name, item.ap_key))
        size, current = max(1, min(page_size, 200)), max(1, page)
        return AcMeshApPageDTO(items=items[(current-1)*size:current*size], total=len(items), page=current, page_size=size)

    def _history_links(self, site_id: str, mr: AcMeshMrStatusDTO, start_time: str, end_time: str,
                       page: int, page_size: int) -> tuple[list[AcMeshLinkRecordDTO], int]:
        """Page existing snapshot observations; no interpolation or inferred start/end events."""
        if start_time and end_time and datetime.fromisoformat(start_time) > datetime.fromisoformat(end_time):
            raise ValueError("历史查询开始时间不得晚于结束时间")
        db_path = self._snapshot_db_path(site_id)
        if not db_path.is_file():
            return [], 0
        devices = self._mr_devices(site_id)
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "vehicle_mr_online_links"):
                return [], 0
            device = next((item for item in devices if item.uuid == mr.mr_id), None)
            observed_mac = _normalize_vehicle_mac(mr.mr_mac)
            registered_mac = device.mac_address if device else None
            history_mac = observed_mac or registered_mac
            names = (mr.mr_name, device.system_name if device else mr.mr_name)
            if history_mac:
                conn.create_function("mesh_peer_mac", 1, _normalize_vehicle_mac, deterministic=True)
                clauses = [
                    "(mesh_peer_mac(peer_mac) = ? OR (TRIM(COALESCE(peer_mac, '')) = ''"
                    " AND (peer_name = ? OR peer_name = ?)))"
                ]
                params: list[object] = [history_mac, *names]
            else:
                clauses = ["(peer_name = ? OR peer_name = ?)"]
                params = list(names)
            if registered_mac and not observed_mac:
                # An absent current link leaves the catalog as the identity source.
                # Apply its existing resolution rules before COUNT and pagination.
                unique_names = {
                    name for name in names if name and sum(
                        name.casefold() in {item.name.casefold(), item.system_name.casefold()}
                        for item in devices
                    ) == 1
                }

                def matches_registered_mr(peer_name: str | None, peer_mac: str | None) -> bool:
                    if not str(peer_mac or "").strip():
                        return peer_name in unique_names
                    match = self._match_mr_device(
                        {"peer_name": peer_name, "peer_mac": peer_mac},
                        devices,
                        _parse_train_identity(peer_name or ""),
                    )
                    return match is not None and match.uuid == mr.mr_id

                conn.create_function("matches_registered_mr", 2, matches_registered_mr, deterministic=True)
                clauses.append("matches_registered_mr(peer_name, peer_mac)")
            if start_time:
                datetime.fromisoformat(start_time)
                clauses.append("COALESCE(NULLIF(ac_time, ''), created_at) >= ?")
                params.append(start_time.replace("T", " "))
            if end_time:
                datetime.fromisoformat(end_time)
                clauses.append("COALESCE(NULLIF(ac_time, ''), created_at) <= ?")
                params.append(end_time.replace("T", " "))
            where = " AND ".join(clauses)
            total = int(conn.execute(f"SELECT COUNT(*) FROM vehicle_mr_online_links WHERE {where}", params).fetchone()[0])
            size, current = max(1, min(page_size, 200)), max(1, page)
            rows = conn.execute(f"SELECT id, snapshot_id FROM vehicle_mr_online_links WHERE {where} "
                                "ORDER BY COALESCE(NULLIF(ac_time, ''), created_at) DESC, id DESC LIMIT ? OFFSET ?",
                                [*params, size, (current-1)*size]).fetchall()
        ids = {int(row["id"]) for row in rows}
        snapshot_ids = sorted({int(row["snapshot_id"]) for row in rows})
        if not ids or not snapshot_ids:
            return [], total
        snapshot_placeholders = ", ".join("?" for _ in snapshot_ids)
        id_placeholders = ", ".join("?" for _ in ids)
        with closing(self._connect(db_path)) as conn:
            snapshot_rows = conn.execute(
                """
                SELECT snapshot.*, session.ac_device_id, session.ac_name
                FROM vehicle_mr_online_snapshots snapshot
                LEFT JOIN vehicle_mr_online_sessions session ON session.session_id = snapshot.session_id
                WHERE snapshot.id IN (""" + snapshot_placeholders + ")",
                snapshot_ids,
            ).fetchall()
            selected_rows = conn.execute(
                "SELECT * FROM vehicle_mr_online_links WHERE id IN (" + id_placeholders + ") ORDER BY id",
                sorted(ids),
            ).fetchall()
        raw_by_snapshot: dict[int, list[dict[str, object]]] = {}
        for row in selected_rows:
            raw = dict(row)
            raw_by_snapshot.setdefault(int(raw["snapshot_id"]), []).append(raw)
        device_rows = self._device_rows(site_id)
        ap_indexes = self._ap_indexes(site_id)
        identity_query = ApIdentityQueryService(Database(self.paths.site_db_path(site_id)))
        resolver = getattr(type(identity_query), "resolve_peer_mac", None)
        selected_dicts = [dict(row) for row in selected_rows]
        identity_batch = (
            self._peer_matches(site_id, identity_query, [row.get("local_mac") for row in selected_dicts])
            if str(getattr(resolver, "__module__", "")).startswith("netconsole.")
            else {}
        )
        static_by_mac = self._static_ap_index(site_id)
        peer_macs = {
            _normalize_vehicle_mac(row.get("peer_mac"))
            for row in selected_dicts
            if _normalize_vehicle_mac(row["peer_mac"])
        }
        arp_identity_index = GroundArpRepository.find_identity_index_by_mac_readonly(
            self.paths.ground_unattended_db_path(site_id),
            site_id=site_id,
            identity_macs=peer_macs,
        )
        preloaded = (
            devices,
            ap_indexes,
            identity_query,
            identity_batch,
            static_by_mac,
            arp_identity_index,
        )
        result = []
        for snapshot_row in snapshot_rows:
            snapshot = self._snapshot_dto(site_id, dict(snapshot_row), device_rows)
            for item in self._link_rows(
                site_id,
                snapshot=snapshot,
                raw_rows=raw_by_snapshot.get(snapshot.id, []),
                preloaded=preloaded,
            ):
                if item.id in ids and item.mr_id == mr.mr_id:
                    result.append(item.model_copy(update={"relation_status": "historical"}))
        result.sort(key=lambda item: (item.device_time, item.id), reverse=True)
        return result, total

    def list_recent_snapshots(
        self,
        site_id: str,
        *,
        page: int = 1,
        page_size: int = 30,
    ) -> AcMeshSnapshotPageDTO:
        db_path = self._snapshot_db_path(site_id)
        if not db_path.is_file():
            return AcMeshSnapshotPageDTO(page=page, page_size=page_size)
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "vehicle_mr_online_snapshots"):
                return AcMeshSnapshotPageDTO(page=page, page_size=page_size)
            total = int(conn.execute("SELECT COUNT(*) FROM vehicle_mr_online_snapshots").fetchone()[0])
            size = max(1, min(int(page_size), 100))
            current = max(1, int(page))
            rows = conn.execute(
                """
                SELECT snapshot.*, session.ac_device_id, session.ac_name
                FROM vehicle_mr_online_snapshots snapshot
                LEFT JOIN vehicle_mr_online_sessions session ON session.session_id = snapshot.session_id
                ORDER BY COALESCE(NULLIF(snapshot.local_time, ''), snapshot.created_at) DESC,
                         snapshot.id DESC LIMIT ? OFFSET ?
                """,
                (size, (current - 1) * size),
            ).fetchall()
        devices = self._device_rows(site_id)
        return AcMeshSnapshotPageDTO(
            items=[self._snapshot_dto(site_id, dict(row), devices) for row in rows],
            total=total,
            page=current,
            page_size=size,
        )

    def list_latest_snapshots_by_controller(
        self, site_id: str
    ) -> list[AcMeshSnapshotDTO]:
        db_path = self._snapshot_db_path(site_id)
        if not db_path.is_file():
            return []
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "vehicle_mr_online_snapshots"):
                return []
            rows = conn.execute(
                """
                SELECT *
                FROM (
                    SELECT snapshot.*, session.ac_device_id, session.ac_name,
                           ROW_NUMBER() OVER (
                               PARTITION BY COALESCE(CAST(session.ac_device_id AS TEXT), '')
                               ORDER BY COALESCE(NULLIF(snapshot.local_time, ''), snapshot.created_at) DESC,
                                        snapshot.id DESC
                           ) AS controller_rank
                    FROM vehicle_mr_online_snapshots snapshot
                    LEFT JOIN vehicle_mr_online_sessions session
                        ON session.session_id = snapshot.session_id
                ) ranked
                WHERE controller_rank = 1
                ORDER BY COALESCE(NULLIF(local_time, ''), created_at) DESC, id DESC
                """
            ).fetchall()
        devices = self._device_rows(site_id)
        latest: dict[str, AcMeshSnapshotDTO] = {}
        for row in rows:
            snapshot = self._snapshot_dto(site_id, dict(row), devices)
            latest.setdefault(str(snapshot.controller_id or ""), snapshot)
        return list(latest.values())

    def list_mrs_for_snapshot(
        self,
        site_id: str,
        snapshot_id: int,
    ) -> list[AcMeshMrStatusDTO]:
        snapshot = self._snapshot(site_id, int(snapshot_id))
        return self._mr_rows(site_id, snapshot=snapshot) if snapshot else []

    def get_snapshot(self, site_id: str, snapshot_id: int) -> AcMeshSnapshotDetailDTO | None:
        snapshot = self._snapshot(site_id, snapshot_id)
        if snapshot is None:
            return None
        return AcMeshSnapshotDetailDTO(snapshot=snapshot, links=self._link_rows(site_id, snapshot=snapshot))

    def get_raw_tail(self, site_id: str, *, snapshot_id: int | None = None, limit: int = 300) -> AcMeshRawTailDTO:
        snapshot = self._snapshot(site_id, snapshot_id) if snapshot_id else self._latest_snapshot(site_id)
        if snapshot is None:
            return AcMeshRawTailDTO(message="暂无 Mesh-Link 快照。")
        raw_path = self._raw_path(site_id, snapshot)
        if raw_path.is_file():
            try:
                lines = read_text_with_fallback(raw_path, replace_on_failure=False).splitlines()
            except ValueError:
                return AcMeshRawTailDTO(
                    snapshot_id=snapshot.id,
                    source_reference=self._raw_reference(site_id, snapshot),
                    updated_at=snapshot.collected_at,
                    message="现有 AC Mesh-Link 原始回显编码无法识别，未返回损坏文本。",
                )
            selected = lines[-max(1, min(int(limit), 300)) :]
            return AcMeshRawTailDTO(
                snapshot_id=snapshot.id,
                available=True,
                lines=selected,
                line_count=len(lines),
                source_reference=self._raw_reference(site_id, snapshot),
                updated_at=snapshot.collected_at,
                message="",
            )
        return AcMeshRawTailDTO(
            snapshot_id=snapshot.id,
            source_reference=snapshot.source_reference,
            updated_at=snapshot.collected_at,
            message="现有 AC Mesh-Link 采集器仅持久化结构化快照，暂无可读取的原始回显。",
        )

    def _mr_rows(
        self,
        site_id: str,
        *,
        snapshot: AcMeshSnapshotDTO | None = None,
    ) -> list[AcMeshMrStatusDTO]:
        snapshot = snapshot or self._latest_snapshot(site_id)
        links = self._link_rows(site_id, snapshot=snapshot)
        devices = self._mr_devices(site_id)
        states = self._current_state_rows(site_id)
        links_by_device: dict[str, AcMeshLinkRecordDTO] = {}
        for item in sorted(links, key=lambda value: (value.mr_online_status == "online", value.rssi or -999), reverse=True):
            if item.mr_device_id:
                links_by_device.setdefault(item.mr_device_id, item)
        states_by_train = {str(row.get("train_no") or "").zfill(2): row for row in states if row.get("train_no")}
        result: list[AcMeshMrStatusDTO] = []
        used_mr_ids: set[str] = set()
        identity_query = ApIdentityQueryService(Database(self.paths.site_db_path(site_id))) if devices else None
        identity_batch = (
            identity_query.resolve_ap_macs([device.mac_address for device in devices]).matches
            if identity_query
            else {}
        )
        for device in devices:
            link = links_by_device.get(device.uuid)
            state = states_by_train.get(device.train_no, {})
            end_prefix = "tc1" if device.car_end == "CT" else "tc2"
            last_seen = str(state.get(f"{end_prefix}_last_seen_at") or "")
            seen = bool(state.get(f"{end_prefix}_seen"))
            status = self._mr_status(snapshot, link, bool(last_seen or seen))
            row = self._mr_from_link(device, link, status, last_seen, state, end_prefix, snapshot)
            row.peer_aps = [item for item in links if item.mr_id == device.uuid]
            row.management_ips = list(dict.fromkeys(ip for ip in (device.management_ip, device.backup_address) if ip))
            row.device_time = snapshot.device_time if snapshot else ""
            row.received_at = snapshot.received_at if snapshot else ""
            if identity_query and device.mac_address:
                identity = self._batch_identity_match(identity_batch, device.mac_address)
                row.identity_status = identity.status if identity else "unresolved"
                if identity and identity.matched:
                    row.resolved_ap = identity.effective_ap_name
                    row.resolved_ap_station = str(identity.station or "").strip()
                    row.resolved_ap_section = str(identity.section or "").strip()
            result.append(row)
            used_mr_ids.add(row.mr_id)
        for link in links:
            if link.mr_id in used_mr_ids:
                continue
            row = self._mr_from_unregistered_link(link)
            row.peer_aps = [item for item in links if item.mr_id == link.mr_id]
            row.device_time = snapshot.device_time if snapshot else ""
            row.received_at = snapshot.received_at if snapshot else ""
            result.append(row)
            used_mr_ids.add(link.mr_id)
        return result

    def _mr_from_link(
        self,
        device: _MrDevice,
        link: AcMeshLinkRecordDTO | None,
        status: str,
        last_seen: str,
        state: dict[str, object],
        end_prefix: str,
        snapshot: AcMeshSnapshotDTO | None,
    ) -> AcMeshMrStatusDTO:
        if link is not None:
            return AcMeshMrStatusDTO(
                mr_id=device.uuid,
                train_no=device.train_no,
                train_display_name=f"{device.train_no}车",
                car_end=device.car_end,
                mr_name=device.name,
                mr_mac=link.mr_mac,
                mr_device_id=device.uuid,
                management_ip=device.management_ip,
                online_status=status,
                peer_ap_id=link.peer_ap_id,
                peer_ap_name=link.peer_ap_name,
                peer_ap_mac=link.peer_ap_mac,
                mesh_radio=link.peer_radio,
                rssi=link.rssi,
                station=link.station,
                section=link.section,
                mileage=link.mileage,
                line_side=link.line_side,
                ap_rx_power=link.ap_rx_power,
                switch_rx_power=link.switch_rx_power,
                last_seen_at=link.last_seen_at,
                match_method=link.match_method,
                match_warning=link.match_warning,
                data_status=link.data_status,
            )
        ap_name = str(state.get(f"{end_prefix}_ap_name") or "")
        return AcMeshMrStatusDTO(
            mr_id=device.uuid,
            train_no=device.train_no,
            train_display_name=f"{device.train_no}车",
            car_end=device.car_end,
            mr_name=device.name,
            mr_device_id=device.uuid,
            management_ip=device.management_ip,
            online_status=status,
            peer_ap_name=ap_name,
            rssi=self._optional_int(state.get(f"{end_prefix}_rssi")),
            station=str(state.get(f"{end_prefix}_station") or ""),
            last_seen_at=last_seen,
            match_warning="最近快照未包含该 MR，显示历史状态。" if last_seen else "",
            data_status=snapshot.data_status if snapshot else "no_data",
        )

    @staticmethod
    def _mr_from_unregistered_link(link: AcMeshLinkRecordDTO) -> AcMeshMrStatusDTO:
        return AcMeshMrStatusDTO(
            mr_id=link.mr_id,
            train_no=link.train_no,
            train_display_name=f"{link.train_no}车" if link.train_no else "未登记 MR",
            car_end=link.car_end,
            mr_name=link.mr_name,
            mr_mac=link.mr_mac,
            online_status=link.mr_online_status,
            peer_ap_id=link.peer_ap_id,
            peer_ap_name=link.peer_ap_name,
            peer_ap_mac=link.peer_ap_mac,
            mesh_radio=link.peer_radio,
            rssi=link.rssi,
            station=link.station,
            section=link.section,
            mileage=link.mileage,
            line_side=link.line_side,
            ap_rx_power=link.ap_rx_power,
            switch_rx_power=link.switch_rx_power,
            last_seen_at=link.last_seen_at,
            match_method=link.match_method,
            match_warning=link.match_warning or "MR 未匹配设备管理记录。",
            data_status=link.data_status,
        )

    def _link_rows(
        self,
        site_id: str,
        *,
        snapshot: AcMeshSnapshotDTO | None = None,
        raw_rows: list[dict[str, object]] | None = None,
        preloaded: tuple | None = None,
    ) -> list[AcMeshLinkRecordDTO]:
        snapshot = snapshot or self._latest_snapshot(site_id)
        if snapshot is None:
            return []
        if raw_rows is None:
            db_path = self._snapshot_db_path(site_id)
            with closing(self._connect(db_path)) as conn:
                if not self._table_exists(conn, "vehicle_mr_online_links"):
                    return []
                raw_rows = self._snapshot_link_rows(conn, snapshot.id)
        if preloaded is None:
            devices = self._mr_devices(site_id)
            identity_query = ApIdentityQueryService(
                Database(self.paths.site_db_path(site_id))
            )
            resolver = getattr(type(identity_query), "resolve_peer_mac", None)
            use_batch_identity = str(getattr(resolver, "__module__", "")).startswith("netconsole.")
            identity_batch = (
                self._peer_matches(site_id, identity_query, [row.get("local_mac") for row in raw_rows])
                if use_batch_identity
                else {}
            )
            identity_macs = {
                _normalize_vehicle_mac(match.effective_ap_mac)
                for match in identity_batch.values()
                if match.matched and _normalize_vehicle_mac(match.effective_ap_mac)
            }
            identity_macs.update(
                _normalize_vehicle_mac(row.get("local_mac"))
                for row in raw_rows
                if _normalize_vehicle_mac(row.get("local_mac"))
            )
            ap_indexes = self._ap_indexes_for_macs(site_id, identity_macs)
            static_by_mac = self._static_ap_index(site_id)
            peer_macs = {
                _normalize_vehicle_mac(row.get("peer_mac"))
                for row in raw_rows
                if _normalize_vehicle_mac(row.get("peer_mac"))
            }
            arp_identity_index = GroundArpRepository.find_identity_index_by_mac_readonly(
                self.paths.ground_unattended_db_path(site_id),
                site_id=site_id,
                identity_macs=peer_macs,
            )
        else:
            (
                devices,
                ap_indexes,
                identity_query,
                identity_batch,
                static_by_mac,
                arp_identity_index,
            ) = preloaded
        controller_id = snapshot.controller_id
        controller_name = snapshot.controller_name
        result: list[AcMeshLinkRecordDTO] = []
        for raw in raw_rows:
            identity = _parse_train_identity(str(raw.get("peer_name") or ""))
            device = self._match_mr_device(raw, devices, identity)
            arp_identity_warning = ""
            if device is None:
                peer_mac = _normalize_vehicle_mac(raw.get("peer_mac"))
                conflicts = arp_identity_index.get("conflicts", {}).get(peer_mac, []) if peer_mac else []
                confirmed = arp_identity_index.get("confirmed", {}).get(peer_mac, []) if peer_mac else []
                relation_ids = sorted({str(item.get("mr_uuid") or "") for item in confirmed if item.get("mr_uuid")})
                relation = confirmed[0] if len(relation_ids) == 1 else None
                if conflicts or len(relation_ids) > 1:
                    arp_identity_warning = "ARP 身份存在未解决冲突，未自动匹配 MR"
                    relation = None
                relation_uuid = str(relation.get("mr_uuid") or "") if relation else ""
                if relation_uuid:
                    device = next((item for item in devices if item.uuid == relation_uuid), None)
                    if device is None:
                        device = self._mr_device_from_registry_relation(site_id, relation_uuid)
            candidate, identity_match, method, warning = self._match_ap(
                raw,
                ap_indexes,
                identity_query,
                static_by_mac=static_by_mac,
                identity_match=self._batch_identity_match(identity_batch, raw.get("local_mac")),
            )
            radio = candidate.radio if candidate else None
            ap = candidate.detail.ap if candidate else None
            optical = candidate.detail.optical if candidate else None
            identity_matched = bool(identity_match and identity_match.matched)
            radio_id = (
                radio.radio_id
                if radio is not None
                else identity_match.radio_id
                if identity_matched
                else None
            )
            # Identity matching proves the AP identity only; topology fields can still be incomplete.
            # Resolve each field independently so fallback never changes the matched AP or source.
            identity_station = identity_match.station if identity_matched else ""
            identity_section = identity_match.section if identity_matched else ""
            identity_mileage = identity_match.mileage if identity_matched else ""
            identity_line_side = identity_match.direction if identity_matched else ""
            ap_station = ap.station if ap else ""
            ap_section = ap.section if ap else ""
            ap_mileage = ap.mileage if ap else ""
            ap_line_side = ap.direction if ap else ""
            mr_id = device.uuid if device else _normalize_vehicle_mac(raw.get("peer_mac")) or self._normalize_name(raw.get("peer_name")) or f"link-{raw['id']}"
            link_status = str(raw.get("status") or "")
            if arp_identity_warning:
                warning = "；".join(filter(None, (warning, arp_identity_warning)))
                method = "arp_identity_conflict"
            result.append(
                AcMeshLinkRecordDTO(
                    id=int(raw["id"]),
                    snapshot_id=snapshot.id,
                    controller_id=controller_id,
                    controller_name=controller_name,
                    mr_id=mr_id,
                    train_no=device.train_no if device else (identity.train_no if identity else str(raw.get("train_no") or "")),
                    car_end=device.car_end if device else (identity.car_end if identity else str(raw.get("car_end") or "")),
                    mr_name=device.name if device else str(raw.get("peer_name") or ""),
                    mr_mac=format_mac(raw.get("peer_mac")),
                    mr_device_id=device.uuid if device else "",
                    mr_management_ip=device.management_ip if device else "",
                    mr_online_status=("online" if self._is_active(link_status) else "offline") if snapshot.data_status == "fresh" else "stale",
                    peer_ap_id=(
                        ap.id
                        if ap
                        else identity_match.matched_entity_id
                        if identity_matched
                        else ""
                    ),
                    peer_ap_name=(
                        identity_match.effective_ap_name
                        if identity_matched
                        else ap.name
                        if ap
                        else str(raw.get("local_ap_name") or "")
                    ),
                    peer_ap_mac=(
                        identity_match.effective_ap_mac
                        if identity_matched
                        else ap.mac
                        if ap
                        else ""
                    ),
                    peer_radio=f"Mesh Radio {radio_id}" if radio_id else "",
                    mesh_interface=f"Mesh Radio {radio_id}" if radio_id else "",
                    rssi=self._optional_int(raw.get("rssi")),
                    station=_first_nonempty_text(identity_station, ap_station),
                    section=_first_nonempty_text(identity_section, ap_section),
                    mileage=_first_nonempty_text(identity_mileage, ap_mileage),
                    line_side=_first_nonempty_text(identity_line_side, ap_line_side),
                    ap_rx_power=optical.rx_power if optical else "",
                    switch_rx_power=optical.switch_rx_power if optical else "",
                    last_seen_at=str(raw.get("ac_time") or raw.get("created_at") or snapshot.collected_at),
                    match_method=method,
                    match_warning=warning,
                    data_status=snapshot.data_status,
                    bssid=format_mac(raw.get("local_mac")),
                    relation_status=("stale" if snapshot.data_status == "stale" else "unknown"
                                     if snapshot.data_status in {"error", "unknown", "no_data"} else
                                     "current" if self._is_active(link_status) else "disconnected"),
                    device_time=str(raw.get("ac_time") or snapshot.device_time),
                    received_at=str(raw.get("created_at") or snapshot.received_at),
                    source_type=snapshot.source_type,
                )
            )
        return result

    def _ap_indexes(self, site_id: str) -> _ApIndexes:
        signature = self._path_signature(self.paths.site_db_path(site_id))
        with self._ap_cache_lock:
            cached = self._ap_cache.get(site_id)
            if cached and cached[0] == signature:
                return cached[1]
            indexes = self._build_ap_indexes(self.ac_query.list_all_ap_details(site_id))
            self._ap_cache[site_id] = (signature, indexes)
            return indexes

    def _ap_indexes_for_macs(self, site_id: str, macs: set[str]) -> _ApIndexes:
        """Build a link-match index from only the AP identities in a snapshot.

        The legacy fallback remains available when a snapshot contains no
        resolvable MACs.  Normal AC snapshots carry exact AP identity aliases,
        so a link page does not need to materialise every AP detail and radio
        in the site before it can render the current page.
        """
        if not macs:
            return self._ap_indexes(site_id)
        signature = self._path_signature(self.paths.site_db_path(site_id))
        mac_key = tuple(sorted(macs))
        cache_key = (site_id, signature, mac_key)
        with self._ap_cache_lock:
            cached = self._ap_projection_cache.get(cache_key)
            if cached is not None:
                return cached
        details = self.ac_query.list_ap_details_for_macs(site_id, sorted(macs))
        if not details:
            return self._ap_indexes(site_id)
        indexes = self._build_ap_indexes(details)
        with self._ap_cache_lock:
            self._ap_projection_cache[cache_key] = indexes
            if len(self._ap_projection_cache) > 8:
                oldest = next(iter(self._ap_projection_cache))
                self._ap_projection_cache.pop(oldest, None)
        return indexes

    def _build_ap_indexes(self, details: list[AcApDetailDTO]) -> _ApIndexes:
        by_mac: dict[str, list[_ApCandidate]] = {}
        for detail in details:
            candidate = _ApCandidate(detail)
            self._append_index(by_mac, _normalize_vehicle_mac(detail.ap.mac), candidate)
            for radio in detail.radios:
                self._append_index(by_mac, _normalize_vehicle_mac(radio.bssid), _ApCandidate(detail, radio))
        return {"mac": by_mac}

    def _offline_ap_ids(self, site_id: str) -> set[str]:
        return {
            candidate.detail.ap.id
            for candidates in self._ap_indexes(site_id)["mac"].values()
            for candidate in candidates
            if candidate.detail.ap.status == "offline"
        }

    @staticmethod
    def _path_signature(path: Path) -> tuple[int, int, int, int]:
        wal_path = path.with_name(f"{path.name}-wal")

        def values(candidate: Path) -> tuple[int, int]:
            try:
                stat = candidate.stat()
            except FileNotFoundError:
                return 0, 0
            return stat.st_mtime_ns, stat.st_size

        return (*values(path), *values(wal_path))

    def _match_ap(
        self,
        row: dict[str, object],
        indexes: dict[str, dict[str, list[_ApCandidate]]],
        identity_query: ApIdentityQueryService,
        *,
        static_by_mac: dict[str, list[dict[str, object]]],
        identity_match: ApIdentityMatch | None = None,
    ) -> tuple[_ApCandidate | None, ApIdentityMatch | None, str, str]:
        mac = _normalize_vehicle_mac(row.get("local_mac"))
        identity_match = identity_match or identity_query.resolve_peer_mac(mac)
        if identity_match.matched:
            effective_mac = _normalize_vehicle_mac(
                identity_match.effective_ap_mac
            )
            candidate, detail_warning = self._unique(
                indexes["mac"].get(effective_mac, []),
                "统一 AP Identity 对应物理 AP",
            )
            warnings = [
                value
                for value in (
                    identity_match.data_quality_warning,
                    detail_warning,
                )
                if value
            ]
            if candidate is not None:
                return (
                    candidate,
                    identity_match,
                    identity_match.match_rule
                    or identity_match.matched_alias_type,
                    "；".join(warnings),
                )
            static_candidates = static_by_mac.get(effective_mac, [])
            if len(static_candidates) == 1:
                static = static_candidates[0]
                return (
                    _StaticApCandidate(static),
                    identity_match,
                    "static_base_data",
                    "；".join(warnings),
                )
            if len(static_candidates) > 1:
                warnings.append("正式 AP 静态资料中同一 MAC 存在多个记录，未自动选择。")
            return (
                candidate,
                identity_match,
                identity_match.match_rule
                or identity_match.matched_alias_type,
                "；".join(warnings),
            )
        if identity_match.status == "ambiguous":
            return (
                None,
                identity_match,
                "unmatched",
                "统一 AP Identity 匹配到多个物理 AP，未自动选择。",
            )
        return (
            None,
            identity_match,
            "unmatched",
            "统一 AP Identity 索引未找到匹配。",
        )

    def _static_ap_index(self, site_id: str) -> dict[str, list[dict[str, object]]]:
        path = self.paths.site_db_path(site_id)
        if not path.is_file():
            return {}
        try:
            with closing(self._connect(path)) as conn:
                if not self._table_exists(conn, "ap_extension_points"):
                    return {}
                rows = conn.execute(
                    """
                    SELECT id, ap_name, ap_mac_norm, ap_mac_display, station_name,
                           section_name, mileage_text, line_side
                    FROM ap_extension_points
                    WHERE COALESCE(belong_type, '') NOT IN ('__base_station__', '__base_section__')
                      AND TRIM(COALESCE(ap_mac_norm, ap_mac_display, '')) <> ''
                    """
                ).fetchall()
        except (OSError, sqlite3.Error):
            return {}
        result: dict[str, list[dict[str, object]]] = {}
        for row in rows:
            item = dict(row)
            key = _normalize_vehicle_mac(item.get("ap_mac_norm") or item.get("ap_mac_display"))
            if key:
                result.setdefault(key, []).append(item)
        return result

    @staticmethod
    def _unique(candidates: list[_ApCandidate], label: str) -> tuple[_ApCandidate | None, str]:
        unique = {(item.detail.ap.id, item.radio.radio_id if item.radio else 0): item for item in candidates}
        ap_ids = {item.detail.ap.id for item in unique.values()}
        if len(ap_ids) == 1 and unique:
            return next(iter(unique.values())), ""
        if len(ap_ids) > 1:
            return None, f"{label}匹配到多个轨旁 AP，未自动选择。"
        return None, ""

    def _latest_snapshot(self, site_id: str) -> AcMeshSnapshotDTO | None:
        return self._snapshot(site_id, None)

    def _snapshot(self, site_id: str, snapshot_id: int | None) -> AcMeshSnapshotDTO | None:
        db_path = self._snapshot_db_path(site_id)
        if not db_path.is_file():
            return None
        with closing(self._connect(db_path)) as conn:
            row = self._snapshot_row(conn, snapshot_id)
        return self._snapshot_dto(site_id, dict(row), self._device_rows(site_id)) if row else None

    def _snapshot_row(self, conn: sqlite3.Connection, snapshot_id: int | None) -> sqlite3.Row | None:
        if not self._table_exists(conn, "vehicle_mr_online_snapshots"):
            return None
        clause = "WHERE snapshot.id = ?" if snapshot_id is not None else ""
        params = (int(snapshot_id),) if snapshot_id is not None else ()
        return conn.execute(
            f"""
            SELECT snapshot.*, session.ac_device_id, session.ac_name
            FROM vehicle_mr_online_snapshots snapshot
            LEFT JOIN vehicle_mr_online_sessions session ON session.session_id = snapshot.session_id
            {clause}
            ORDER BY COALESCE(NULLIF(snapshot.local_time, ''), snapshot.created_at) DESC,
                     snapshot.id DESC LIMIT 1
            """,
            params,
        ).fetchone()

    @staticmethod
    def _snapshot_link_rows(conn: sqlite3.Connection, snapshot_id: int) -> list[dict[str, object]]:
        rows = conn.execute(
            "SELECT * FROM vehicle_mr_online_links WHERE snapshot_id = ? ORDER BY id",
            (snapshot_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def _snapshot_dto(
        self,
        site_id: str,
        row: dict[str, object],
        devices: list[dict[str, object]],
    ) -> AcMeshSnapshotDTO:
        controller = next((item for item in devices if int(item.get("id") or 0) == int(row.get("ac_device_id") or 0)), None)
        collected_at = str(row.get("local_time") or row.get("created_at") or "")
        device_time = str(row.get("ac_time") or "")
        ages = [age for value in (collected_at, device_time) if (age := self._age_seconds(value)) is not None]
        age = max(ages) if ages else None
        parse_status = str(row.get("parse_status") or "")
        if parse_status and parse_status.casefold() not in {"ok", "success"}:
            data_status = "error"
        elif age is None:
            data_status = "unknown"
        elif age <= self.fresh_seconds:
            data_status = "fresh"
        elif age <= self.stale_seconds:
            data_status = "recent"
        else:
            data_status = "stale"
        snapshot_dir = self.paths.ac_mesh_link_snapshot_dir(site_id, str(row.get("session_id") or ""))
        live_raw = (snapshot_dir / "raw" / "mesh_link_raw.log").is_file()
        return AcMeshSnapshotDTO(
            id=int(row["id"]),
            session_id=str(row.get("session_id") or ""),
            controller_id=str(controller.get("device_uuid") or "") if controller else "",
            controller_name=str(row.get("ac_name") or (controller or {}).get("name") or ""),
            site_id=site_id,
            collected_at=collected_at,
            ac_time=device_time,
            device_time=device_time,
            received_at=collected_at,
            source_type="ac_live_refresh" if live_raw else "vehicle_mr_online_snapshot",
            source_reference=(
                self._raw_reference_from_session(site_id, str(row.get("session_id") or ""))
                if live_raw
                else f"vehicle_mr_online.sqlite#snapshot:{row['id']}"
            ),
            data_status=data_status,
            age_seconds=age,
            link_count=int(row.get("link_count") or 0),
            parse_status=parse_status,
            error_summary=str(row.get("error_message") or ""),
        )

    def _mr_devices(self, site_id: str) -> list[_MrDevice]:
        result: list[_MrDevice] = []
        for row in self._device_rows(site_id):
            name = str(row.get("name") or "")
            system_name = str(row.get("system_name") or "")
            identity = _parse_train_identity(name) or _parse_train_identity(system_name)
            if identity is None:
                continue
            result.append(
                _MrDevice(
                    id=int(row.get("id") or 0),
                    uuid=str(row.get("device_uuid") or ""),
                    name=name or system_name,
                    system_name=system_name,
                    mac_address=_normalize_vehicle_mac(row.get("mac_address")),
                    management_ip=str(row.get("primary_address") or ""),
                    train_no=identity.train_no,
                    car_end=identity.car_end,
                    backup_address=str(row.get("backup_address") or ""),
                )
            )
        return result

    def _mr_device_from_registry_relation(self, site_id: str, relation_uuid: str) -> _MrDevice | None:
        for row in self._device_rows(site_id):
            if str(row.get("device_uuid") or "") != relation_uuid:
                continue
            identity = _parse_train_identity(str(row.get("name") or "")) or _parse_train_identity(str(row.get("system_name") or ""))
            if identity is None:
                return None
            return _MrDevice(
                id=int(row.get("id") or 0), uuid=relation_uuid,
                name=str(row.get("name") or row.get("system_name") or ""),
                system_name=str(row.get("system_name") or ""),
                mac_address=_normalize_vehicle_mac(row.get("mac_address")),
                management_ip=str(row.get("primary_address") or ""),
                train_no=identity.train_no, car_end=identity.car_end,
                backup_address=str(row.get("backup_address") or ""),
            )
        return None

    def _device_rows(self, site_id: str) -> list[dict[str, object]]:
        db_path = self.paths.site_db_path(site_id)
        if not db_path.is_file():
            return []
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "devices"):
                return []
            rows = conn.execute(
                """
                SELECT id, device_uuid, name, system_name, mac_address, primary_address, backup_address, device_type
                FROM devices
                WHERE COALESCE(work_scope_status, 'included') = 'included'
                """
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _match_mr_device(
        row: dict[str, object],
        devices: list[_MrDevice],
        identity,
    ) -> _MrDevice | None:
        name = str(row.get("peer_name") or "").strip().casefold()
        exact = [item for item in devices if name and name in {item.name.casefold(), item.system_name.casefold()}]
        if len(exact) == 1:
            return exact[0]
        if identity is not None:
            by_end = [item for item in devices if item.train_no == identity.train_no and item.car_end == identity.car_end]
            if len(by_end) == 1:
                return by_end[0]
        peer_mac = _normalize_vehicle_mac(row.get("peer_mac"))
        by_mac = [item for item in devices if peer_mac and item.mac_address == peer_mac]
        if len(by_mac) == 1:
            return by_mac[0]
        return None

    def _raw_path(self, site_id: str, snapshot: AcMeshSnapshotDTO) -> Path:
        return self.paths.ac_mesh_link_snapshot_dir(site_id, snapshot.session_id) / "raw" / "mesh_link_raw.log"

    def _raw_reference(self, site_id: str, snapshot: AcMeshSnapshotDTO) -> str:
        return self._raw_reference_from_session(site_id, snapshot.session_id)

    def _raw_reference_from_session(self, site_id: str, session_id: str) -> str:
        path = self.paths.ac_mesh_link_snapshot_dir(site_id, session_id) / "raw" / "mesh_link_raw.log"
        return path.relative_to(self.paths.site_dir(site_id)).as_posix()

    def _current_state_rows(self, site_id: str) -> list[dict[str, object]]:
        db_path = self._snapshot_db_path(site_id)
        if not db_path.is_file():
            return []
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "vehicle_mr_train_current_state"):
                return []
            rows = conn.execute("SELECT * FROM vehicle_mr_train_current_state").fetchall()
        return [dict(row) for row in rows]

    def _recent_events(self, site_id: str, mr: AcMeshMrStatusDTO) -> list[AcMeshMrEventDTO]:
        db_path = self._snapshot_db_path(site_id)
        if not db_path.is_file():
            return []
        end_label = "TC1" if mr.car_end == "CT" else "TC2" if mr.car_end == "CW" else ""
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "vehicle_mr_train_pass_events"):
                return []
            clauses = ["train_no = ?"]
            params: list[object] = [mr.train_no]
            if end_label:
                clauses.append("car_end_label = ?")
                params.append(end_label)
            params.append(50)
            rows = conn.execute(
                f"SELECT * FROM vehicle_mr_train_pass_events WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [
            AcMeshMrEventDTO(
                id=int(row["id"]),
                event_time=str(row["event_time"] or row["created_at"] or ""),
                event_type=str(row["event_type"] or ""),
                status=str(row["status"] or ""),
                station=str(row["station"] or ""),
                ap_name=str(row["ap_name"] or ""),
                rssi=self._optional_int(row["rssi"]),
                car_end=str(row["car_end_label"] or row["car_end"] or ""),
            )
            for row in rows
        ]

    def _mr_status(
        self,
        snapshot: AcMeshSnapshotDTO | None,
        link: AcMeshLinkRecordDTO | None,
        has_history: bool,
    ) -> str:
        if snapshot is None or snapshot.data_status in {"error", "unknown", "no_data"}:
            return "unknown"
        if snapshot.data_status == "fresh":
            return "online" if link and link.mr_online_status == "online" else "offline"
        return "stale" if link or has_history else "unknown"

    @staticmethod
    def _is_active(status: str) -> bool:
        return str(status or "").strip().casefold() in _online_link_statuses()

    @staticmethod
    def _append_index(index: dict[str, list[_ApCandidate]], key: str, candidate: _ApCandidate) -> None:
        if key:
            index.setdefault(key, []).append(candidate)

    @staticmethod
    def _normalize_name(value: object) -> str:
        return re.sub(r"[\s_-]+", "", str(value or "").strip()).casefold()

    def _age_seconds(self, value: str) -> int | None:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            now = self.now_provider()
            if parsed.tzinfo is not None and now.tzinfo is None:
                parsed = parsed.replace(tzinfo=None)
            return max(0, int((now - parsed).total_seconds()))
        except (TypeError, ValueError):
            return None

    def _snapshot_db_path(self, site_id: str) -> Path:
        selected = SiteManager(self.paths).validate_site_name(site_id)
        return self.paths.online_mr_root(selected) / "parsed" / "vehicle_mr_online.sqlite"

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
            (table,),
        ).fetchone() is not None

    @staticmethod
    def _optional_int(value: object) -> int | None:
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _link_sort_key(item: AcMeshLinkRecordDTO, field: str) -> object:
        if field == "rssi":
            return item.rssi if item.rssi is not None else -999
        if field == "updated_at":
            return item.last_seen_at
        if field in {"peer_ap_name", "station", "section"}:
            return str(getattr(item, field)).casefold()
        return (item.train_no, item.car_end, item.mr_name.casefold())

    @staticmethod
    def _mr_sort_key(item: AcMeshMrStatusDTO, field: str) -> object:
        if field == "rssi":
            return item.rssi if item.rssi is not None else -999
        if field in {"online_status", "station", "section", "peer_ap_name", "last_seen_at"}:
            return str(getattr(item, field)).casefold()
        return (int(item.train_no) if item.train_no.isdigit() else 9999, item.car_end, item.mr_name.casefold())

    @staticmethod
    def _page_links(items: list[AcMeshLinkRecordDTO], page: int, page_size: int) -> AcMeshLinkPageDTO:
        current = max(1, int(page))
        size = max(1, min(int(page_size), 200))
        start = (current - 1) * size
        return AcMeshLinkPageDTO(items=items[start : start + size], total=len(items), page=current, page_size=size)

    @staticmethod
    def _page_mrs(items: list[AcMeshMrStatusDTO], page: int, page_size: int) -> AcMeshMrPageDTO:
        current = max(1, int(page))
        size = max(1, min(int(page_size), 200))
        start = (current - 1) * size
        return AcMeshMrPageDTO(items=items[start : start + size], total=len(items), page=current, page_size=size)


__all__ = ["AcMeshLinkQueryService"]
