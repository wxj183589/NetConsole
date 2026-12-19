from __future__ import annotations

import sqlite3
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from netconsole.core.paths import PathResolver
from netconsole.core.ap_identity.normalizers import EMPTY_VALUES, normalize_mac_key
from netconsole.services.site_manager import SiteManager


AC_MESH_LINK_ARCHIVE = "AC_MESH_LINK_ARCHIVE"
MR_RAW_MESH = "MR_RAW_MESH"
LIVE = "LIVE"

_SNAPSHOT_TABLE = "vehicle_mr_online_snapshots"
_LINK_TABLE = "vehicle_mr_online_links"
_REQUIRED_COLUMNS = {
    _SNAPSHOT_TABLE: {"id", "session_id", "ac_time", "local_time", "link_count", "parse_status"},
    _LINK_TABLE: {
        "id", "session_id", "snapshot_id", "ac_time", "peer_name", "peer_mac",
        "local_ap_name", "local_mac", "status", "rssi", "rx_packets", "tx_packets",
        "train_id", "train_display_name", "train_no", "car_end", "car_end_label",
        "matched_station", "matched_ap_name", "match_method",
    },
}


_AP_EVIDENCE_FIELDS = (
    "train_id", "car_end", "car_end_label", "ac_time", "identity_status", "identity_source",
    "identity_entity_id", "identity_reason", "identity_revision", "matched_ap_mac", "matched_section",
)
_VEHICLE_CONTEXT_LIMIT = 100


class AcMeshLinkArchiveError(ValueError):
    """The archive is unavailable, invalid, or was cancelled."""


class AcMeshLinkArchiveCancelled(AcMeshLinkArchiveError):
    pass


@dataclass(frozen=True)
class AcMeshLinkArchiveSource:
    source_type: str
    site_id: str
    available: bool
    read_only: bool
    snapshot_count: int = 0
    link_count: int = 0
    start_time: str = ""
    end_time: str = ""
    raw_snapshot_count: int = 0
    raw_reference_root: str = ""
    legacy_mr_raw_mesh_available: bool = False
    message: str = ""


@dataclass(frozen=True)
class AcMeshLinkArchiveSnapshot:
    id: int
    session_id: str
    ac_time: str
    local_time: str
    link_count: int
    parse_status: str
    raw_reference: str


@dataclass(frozen=True)
class AcMeshLinkArchiveLink:
    id: int
    snapshot_id: int
    session_id: str
    ac_time: str
    peer_name: str
    peer_mac: str
    local_ap_name: str
    local_mac: str
    status: str
    rssi: int | None
    rx_packets: int | None
    tx_packets: int | None
    train_id: str
    train_display_name: str
    train_no: str
    car_end: str
    car_end_label: str
    matched_station: str
    matched_ap_name: str
    match_method: str
    raw_reference: str


@dataclass(frozen=True)
class AcMeshLinkArchiveSnapshotPage:
    items: tuple[AcMeshLinkArchiveSnapshot, ...]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True)
class AcMeshLinkArchiveLinkPage:
    items: tuple[AcMeshLinkArchiveLink, ...]
    total: int
    page: int
    page_size: int
    next_cursor: str | None = None


class AcMeshLinkArchiveReader:
    """Bounded immutable reader for the AC resident Mesh-Link archive."""

    _SCHEMA_CONTRACT = "vehicle_mr_online.required-columns.v1"
    _TOTAL_CACHE_LIMIT = 32

    def __init__(self, paths: PathResolver, *, site_id: str, max_cached_pages: int = 12) -> None:
        self.paths = paths
        self.site_id = SiteManager(paths).validate_site_name(site_id)
        self.max_cached_pages = max(1, int(max_cached_pages))
        self._page_cache: OrderedDict[tuple[object, ...], AcMeshLinkArchiveLinkPage] = OrderedDict()
        self._total_cache: OrderedDict[tuple[object, ...], int] = OrderedDict()
        self._raw_available_cache: tuple[tuple[int, int], bool] | None = None
        self._raw_count_cache: tuple[tuple[int, int], int] | None = None
        self._snapshot_range_cache: tuple[tuple[int, int], tuple[str, str]] | None = None

    def _cache_identity(self) -> tuple[object, ...]:
        """Separate cache entries by site, source contract, and file revision."""
        try:
            stat_result = self.database_path.stat()
            revision = (stat_result.st_size, stat_result.st_mtime_ns)
        except OSError:
            revision = (0, 0)
        return (self.site_id, AC_MESH_LINK_ARCHIVE, self._SCHEMA_CONTRACT, *revision)

    @property
    def database_path(self) -> Path:
        return self.paths.online_mr_root(self.site_id) / "parsed" / "vehicle_mr_online.sqlite"

    @property
    def raw_root(self) -> Path:
        return self.paths.ac_mesh_link_snapshots_root(self.site_id)

    def _raw_snapshot_count(self) -> int:
        revision = self._raw_root_revision()
        if self._raw_count_cache is not None and self._raw_count_cache[0] == revision:
            return self._raw_count_cache[1]
        if revision == (0, 0):
            return 0
        count = sum(
            1 for path in self.raw_root.iterdir()
            if path.is_dir() and not path.is_symlink()
            and (path / "raw" / "mesh_link_raw.log").is_file()
        )
        self._raw_available_cache = (revision, count > 0)
        self._raw_count_cache = (revision, count)
        return count

    def _raw_root_revision(self) -> tuple[int, int]:
        try:
            stat_result = self.raw_root.stat()
        except OSError:
            return (0, 0)
        if not self.raw_root.is_dir() or self.raw_root.is_symlink():
            return (0, 0)
        return (stat_result.st_mtime_ns, stat_result.st_size)

    def _has_raw_snapshot(self) -> bool:
        revision = self._raw_root_revision()
        if self._raw_available_cache is not None and self._raw_available_cache[0] == revision:
            return self._raw_available_cache[1]
        if revision == (0, 0):
            self._raw_available_cache = (revision, False)
            return False
        available = any(
            path.is_dir() and not path.is_symlink()
            and (path / "raw" / "mesh_link_raw.log").is_file()
            for path in self.raw_root.iterdir()
        )
        self._raw_available_cache = (revision, available)
        return available

    def _ensure_archive_available(self) -> None:
        if not self.database_path.is_file() or self.database_path.is_symlink():
            raise AcMeshLinkArchiveError("SOURCE DATA UNAVAILABLE: archive database is missing")
        if not self._has_raw_snapshot():
            raise AcMeshLinkArchiveError(
                "SOURCE DATA UNAVAILABLE: AC Mesh-Link Raw snapshot archive is missing; "
                "Online-MR is not treated as AC Mesh-Link."
            )

    def _query_identity(
        self,
        *,
        snapshot_id: int | None,
        start_time: str,
        end_time: str,
        peer_name: str,
        ap_name: str,
        status: str,
        query: str,
    ) -> tuple[object, ...]:
        return (
            *self._cache_identity(), snapshot_id, start_time, end_time,
            peer_name, ap_name, status, query,
        )

    def _time_range_excludes_links(self, start_time: str, end_time: str) -> bool:
        """Avoid scanning millions of links for an obviously empty window."""
        normalized_start = _normalize_time(start_time)
        normalized_end = _normalize_time(end_time)
        if not normalized_start and not normalized_end:
            return False
        first, last = self._snapshot_time_range()
        if not first or not last:
            return True
        return bool(
            (normalized_end and normalized_end < first)
            or (normalized_start and normalized_start > last)
        )

    def _snapshot_time_range(self) -> tuple[str, str]:
        """Read and cache the snapshot range used by empty-window short circuits."""
        try:
            stat_result = self.database_path.stat()
            revision = (stat_result.st_size, stat_result.st_mtime_ns)
        except OSError:
            revision = (0, 0)
        cached = self._snapshot_range_cache
        if cached is not None and cached[0] == revision:
            return cached[1]
        with self._connect() as connection:
            self._require_schema(connection)
            first, last = connection.execute(
                f"SELECT MIN(ac_time), MAX(ac_time) FROM {_SNAPSHOT_TABLE}"
            ).fetchone()
        result = (str(first or ""), str(last or ""))
        self._snapshot_range_cache = (revision, result)
        return result

    def source(self, cancel: Callable[[], bool] | None = None) -> AcMeshLinkArchiveSource:
        self._check_cancel(cancel)
        database = self.database_path
        raw_root = self.raw_root
        legacy_root = self.paths.site_mesh_root(self.site_id)
        if not database.is_file() or database.is_symlink():
            return AcMeshLinkArchiveSource(
                source_type=AC_MESH_LINK_ARCHIVE,
                site_id=self.site_id,
                available=False,
                read_only=True,
                raw_reference_root=str(raw_root),
                legacy_mr_raw_mesh_available=legacy_root.is_dir(),
                message="SOURCE DATA UNAVAILABLE: AC Mesh-Link SQLite archive is missing.",
            )
        raw_count = self._raw_snapshot_count()
        if raw_count == 0:
            return AcMeshLinkArchiveSource(
                source_type=AC_MESH_LINK_ARCHIVE,
                site_id=self.site_id,
                available=False,
                read_only=True,
                raw_reference_root=str(raw_root),
                legacy_mr_raw_mesh_available=legacy_root.is_dir(),
                message=(
                    "SOURCE DATA UNAVAILABLE: AC Mesh-Link Raw snapshot archive is missing; "
                    "Online-MR is not treated as AC Mesh-Link."
                ),
            )
        with self._connect() as connection:
            self._require_schema(connection)
            snapshot_count, link_count, start_time, end_time = connection.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM vehicle_mr_online_snapshots),
                    (SELECT COUNT(*) FROM vehicle_mr_online_links),
                    (SELECT COALESCE(MIN(ac_time), '' ) FROM vehicle_mr_online_snapshots),
                    (SELECT COALESCE(MAX(ac_time), '' ) FROM vehicle_mr_online_snapshots)
                """
            ).fetchone()
        return AcMeshLinkArchiveSource(
            source_type=AC_MESH_LINK_ARCHIVE,
            site_id=self.site_id,
            available=True,
            read_only=True,
            snapshot_count=int(snapshot_count or 0),
            link_count=int(link_count or 0),
            start_time=str(start_time or ""),
            end_time=str(end_time or ""),
            raw_snapshot_count=raw_count,
            raw_reference_root=str(raw_root),
            legacy_mr_raw_mesh_available=legacy_root.is_dir(),
            message="ARCHIVE / READ ONLY",
        )

    def list_snapshots(
        self, *, start_time: str = "", end_time: str = "", page: int = 1,
        page_size: int = 30, cancel: Callable[[], bool] | None = None,
    ) -> AcMeshLinkArchiveSnapshotPage:
        self._check_cancel(cancel)
        self._ensure_archive_available()
        current, size = self._page(page, page_size, maximum=100)
        where, params = self._time_filter("ac_time", start_time, end_time)
        with self._connect() as connection:
            self._require_schema(connection)
            total = int(connection.execute(
                f"SELECT COUNT(*) FROM {_SNAPSHOT_TABLE} WHERE {where}", params
            ).fetchone()[0])
            rows = connection.execute(
                f"""
                SELECT id, session_id, ac_time, local_time, link_count, parse_status
                FROM {_SNAPSHOT_TABLE} WHERE {where}
                ORDER BY ac_time DESC, id DESC LIMIT ? OFFSET ?
                """,
                (*params, size, (current - 1) * size),
            ).fetchall()
        items = tuple(
            AcMeshLinkArchiveSnapshot(
                id=int(row[0]), session_id=str(row[1] or ""), ac_time=str(row[2] or ""),
                local_time=str(row[3] or ""), link_count=int(row[4] or 0),
                parse_status=str(row[5] or ""), raw_reference=self._raw_reference(str(row[1] or "")),
            ) for row in rows
        )
        return AcMeshLinkArchiveSnapshotPage(items, total, current, size)

    def list_links(
        self, *, snapshot_id: int | None = None, start_time: str = "", end_time: str = "",
        peer_name: str = "", ap_name: str = "", status: str = "", query: str = "",
        page: int = 1, page_size: int = 100, cursor: str = "",
        cancel: Callable[[], bool] | None = None,
    ) -> AcMeshLinkArchiveLinkPage:
        self._check_cancel(cancel)
        self._ensure_archive_available()
        current, size = self._page(page, page_size, maximum=200)
        query_identity = self._query_identity(
            snapshot_id=snapshot_id,
            start_time=start_time,
            end_time=end_time,
            peer_name=peer_name,
            ap_name=ap_name,
            status=status,
            query=query,
        )
        key = (*query_identity, current, size, cursor)
        cached = self._page_cache.get(key)
        if cached is not None:
            self._page_cache.move_to_end(key)
            return cached
        if self._time_range_excludes_links(start_time, end_time):
            result = AcMeshLinkArchiveLinkPage((), 0, current, size, None)
            self._page_cache[key] = result
            return result
        base_clauses: list[str] = []
        base_params: list[object] = []
        if snapshot_id is not None:
            base_clauses.append("snapshot_id = ?")
            base_params.append(int(snapshot_id))
        time_clause, time_params = self._time_filter("ac_time", start_time, end_time)
        if time_clause != "1":
            base_clauses.append(time_clause)
            base_params.extend(time_params)
        for column, value in (("peer_name", peer_name), ("local_ap_name", ap_name), ("status", status)):
            if value:
                base_clauses.append(f"{column} = ?")
                base_params.append(value)
        if query:
            base_clauses.append("(peer_name LIKE ? OR peer_mac LIKE ? OR local_ap_name LIKE ? OR local_mac LIKE ?)")
            needle = f"%{query}%"
            base_params.extend((needle, needle, needle, needle))
        base_where = " AND ".join(base_clauses) or "1"
        clauses = [*base_clauses]
        params = [*base_params]
        if cursor:
            try:
                clauses.append("id > ?")
                params.append(int(cursor))
            except ValueError as exc:
                raise AcMeshLinkArchiveError("invalid archive cursor") from exc
        where = " AND ".join(clauses) or "1"
        with self._connect() as connection:
            self._require_schema(connection)
            total = self._total_cache.get(query_identity)
            if total is None:
                total = int(connection.execute(
                    f"SELECT COUNT(*) FROM {_LINK_TABLE} WHERE {base_where}", base_params
                ).fetchone()[0])
                self._total_cache[query_identity] = total
                while len(self._total_cache) > self._TOTAL_CACHE_LIMIT:
                    self._total_cache.popitem(last=False)
            else:
                self._total_cache.move_to_end(query_identity)
            row_params: tuple[object, ...]
            if cursor:
                row_params = (*params, size)
                page_sql = "LIMIT ?"
            else:
                row_params = (*params, size, (current - 1) * size)
                page_sql = "LIMIT ? OFFSET ?"
            rows = connection.execute(
                f"""
                SELECT id, snapshot_id, session_id, ac_time, peer_name, peer_mac,
                       local_ap_name, local_mac, status, rssi, rx_packets, tx_packets,
                       train_id, train_display_name, train_no, car_end, car_end_label,
                       matched_station, matched_ap_name, match_method
                FROM {_LINK_TABLE} WHERE {where} ORDER BY id {page_sql}
                """,
                row_params,
            ).fetchall()
        items = tuple(self._link(row) for row in rows)
        result = AcMeshLinkArchiveLinkPage(
            items, total, current, size, str(items[-1].id) if len(items) == size else None
        )
        self._page_cache[key] = result
        while len(self._page_cache) > self.max_cached_pages:
            self._page_cache.popitem(last=False)
        return result

    def get_link(self, link_id: int, cancel: Callable[[], bool] | None = None) -> AcMeshLinkArchiveLink | None:
        self._check_cancel(cancel)
        self._ensure_archive_available()
        with self._connect() as connection:
            self._require_schema(connection)
            row = connection.execute(
                """
                SELECT id, snapshot_id, session_id, ac_time, peer_name, peer_mac,
                       local_ap_name, local_mac, status, rssi, rx_packets, tx_packets,
                       train_id, train_display_name, train_no, car_end, car_end_label,
                       matched_station, matched_ap_name, match_method
                FROM vehicle_mr_online_links WHERE id = ?
                """, (int(link_id),)
            ).fetchone()
        return self._link(row) if row is not None else None

    def read_ap_evidence(self, link_id: int, snapshot_id: int, session_id: str) -> dict | None:
        """Inspect only this stored link, never resolve an archive against today's inventory."""
        self._ensure_archive_available()
        with closing(self._connect()) as connection:
            columns = self._require_schema(connection)
            row = self._ap_evidence_row(connection, columns, link_id, snapshot_id, session_id)
        if row is None:
            return None
        return {
            "site_id": self.site_id, "link_id": link_id, "snapshot_id": snapshot_id,
            "session_id": session_id, **_project_ap_evidence(dict(row)),
        }

    @staticmethod
    def _ap_evidence_row(connection, columns, link_id, snapshot_id, session_id):
        # Only fixed column names may enter SQL; never fetch payload or unrelated columns.
        selected = ", ".join("l." + key for key in _AP_EVIDENCE_FIELDS if key in columns)
        return connection.execute(
            f"""SELECT {selected}, s.ac_time AS snapshot_clock
                FROM vehicle_mr_online_links AS l
                JOIN vehicle_mr_online_snapshots AS s
                 ON s.id = l.snapshot_id AND s.session_id = l.session_id
                WHERE l.id = ? AND l.snapshot_id = ? AND l.session_id = ?""",
            (link_id, snapshot_id, session_id),
        ).fetchone()

    def read_vehicle_ap_context(self, link_id: int, snapshot_id: int, session_id: str) -> dict | None:
        """Bounded inspection of one train in the same AC sample, without a cross-source join."""
        self._ensure_archive_available()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN")
            columns = self._require_schema(connection)
            row = self._ap_evidence_row(connection, columns, link_id, snapshot_id, session_id)
            if row is None:
                return None
            anchor = dict(row)
            evidence = _project_ap_evidence(anchor)
            scope = _stored_mapping(anchor, evidence)
            if (not scope or not evidence["train_id"] or not evidence["ac_time"]
                    or anchor["ac_time"] != anchor["snapshot_clock"]):
                raise AcMeshLinkArchiveError("该归档行缺少可校验的车辆、AP、区间或同快照时钟证据")
            selected = ", ".join(key for key in _AP_EVIDENCE_FIELDS if key in columns)
            candidates = connection.execute(
                f"""SELECT id, status, rssi, {selected}
                    FROM vehicle_mr_online_links
                    WHERE snapshot_id = ? AND session_id = ? AND train_id = ? COLLATE BINARY
                      AND ac_time = ? COLLATE BINARY
                    ORDER BY id LIMIT ?""",
                (snapshot_id, session_id, anchor["train_id"], anchor["ac_time"], _VEHICLE_CONTEXT_LIMIT + 1),
            ).fetchall()
        # Inspect labels only within the already returned batch. Comparing the
        # same AP at one stored identity revision is not an engineering join.
        labels = {_section_label_identity(scope): {scope[-1]}}
        observations = []
        for row in candidates[:_VEHICLE_CONTEXT_LIMIT]:
            candidate = dict(row)
            projected = _project_ap_evidence(candidate)
            mapping = _stored_mapping(candidate, projected)
            if mapping:
                labels.setdefault(_section_label_identity(mapping), set()).add(mapping[-1])
            observations.append((candidate, projected, mapping))

        items = [{
            "link_id": candidate["id"],
            "car_end_label": projected["car_end_label"],
            "link_status": _evidence_text(candidate, "status"),
            "rssi": candidate["rssi"] if type(candidate["rssi"]) is int else None,
            "scope_status": "same_mapping" if mapping == scope else (
                "other_mapping" if mapping else "unlocated"
            ),
            "section_label": mapping[-1] if mapping else None,
            "section_label_status": _section_label_status(mapping, labels),
            **({"ap_identity_status": "archive_match_without_label"}
               if projected["resolution"] == "matched" and projected["section"] is None else {}),
        } for candidate, projected, mapping in observations]
        return {
            "site_id": self.site_id, "link_id": link_id, "snapshot_id": snapshot_id,
            "session_id": session_id, "source_type": AC_MESH_LINK_ARCHIVE,
            **evidence, "items": items, "truncated": len(candidates) > _VEHICLE_CONTEXT_LIMIT,
            "section_label_status": _section_label_status(scope, labels),
        }

    def _link(self, row: sqlite3.Row | tuple[object, ...]) -> AcMeshLinkArchiveLink:
        values = list(row)
        return AcMeshLinkArchiveLink(
            id=int(values[0]), snapshot_id=int(values[1]), session_id=str(values[2] or ""),
            ac_time=str(values[3] or ""), peer_name=str(values[4] or ""), peer_mac=str(values[5] or ""),
            local_ap_name=str(values[6] or ""), local_mac=str(values[7] or ""), status=str(values[8] or ""),
            rssi=_optional_int(values[9]), rx_packets=_optional_int(values[10]), tx_packets=_optional_int(values[11]),
            train_id=str(values[12] or ""), train_display_name=str(values[13] or ""), train_no=str(values[14] or ""),
            car_end=str(values[15] or ""), car_end_label=str(values[16] or ""), matched_station=str(values[17] or ""),
            matched_ap_name=str(values[18] or ""), match_method=str(values[19] or ""),
            raw_reference=self._raw_reference(str(values[2] or "")),
        )

    def _raw_reference(self, session_id: str) -> str:
        return f"sites/{self.site_id}/files/rail_transit/ac_mesh_link/snapshots/{session_id}/raw/mesh_link_raw.log"

    def _connect(self) -> sqlite3.Connection:
        path = self.database_path
        if not path.is_file() or path.is_symlink():
            raise AcMeshLinkArchiveError("SOURCE DATA UNAVAILABLE: archive database is missing")
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        return connection

    @staticmethod
    def _require_schema(connection: sqlite3.Connection) -> set[str]:
        link_columns: set[str] = set()
        for table, required in _REQUIRED_COLUMNS.items():
            columns = {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}
            if table == _LINK_TABLE:
                link_columns = columns
            missing = sorted(required - columns)
            if missing:
                raise AcMeshLinkArchiveError(
                    f"SOURCE DATA UNAVAILABLE: {table} missing fields: {', '.join(missing)}"
                )

        return link_columns

    @staticmethod
    def _time_filter(column: str, start_time: str, end_time: str) -> tuple[str, list[object]]:
        start_time = _normalize_time(start_time)
        end_time = _normalize_time(end_time)
        clauses: list[str] = []
        params: list[object] = []
        if start_time:
            clauses.append(f"{column} >= ?")
            params.append(start_time)
        if end_time:
            clauses.append(f"{column} <= ?")
            params.append(end_time)
        return " AND ".join(clauses) or "1", params

    @staticmethod
    def _page(page: int, page_size: int, *, maximum: int) -> tuple[int, int]:
        return max(1, int(page)), max(1, min(int(page_size), maximum))

    @staticmethod
    def _check_cancel(cancel: Callable[[], bool] | None) -> None:
        if cancel is not None and cancel():
            raise AcMeshLinkArchiveCancelled("AC Mesh-Link archive query cancelled")


def _evidence_text(record: dict, key: str) -> str | None:
    text = record.get(key)
    return text.strip() if isinstance(text, str) and text.strip().casefold() not in EMPTY_VALUES else None


def _project_ap_evidence(record: dict) -> dict:
    status = _evidence_text(record, "identity_status")
    source = _evidence_text(record, "identity_source")
    entity = _evidence_text(record, "identity_entity_id")
    raw_revision = record.get("identity_revision")
    revision = raw_revision if type(raw_revision) is int and raw_revision > 0 else None
    matched = bool(status == "matched" and entity and source and revision
                   and normalize_mac_key(record.get("matched_ap_mac")) and not str(record.get("identity_reason") or "").strip())
    resolution = "matched" if matched else (
        status if status in {"ambiguous", "invalid", "unresolved"} else
        "incomplete" if status else "not_recorded"
    )
    label = _evidence_text(record, "car_end_label")
    expected = {"CT": "TC1", "CW": "TC2"}.get(_evidence_text(record, "car_end") or "")
    side = label if label in {"TC1", "TC2"} and label == expected else None
    return {
        "ac_time": _evidence_text(record, "ac_time"), "train_id": _evidence_text(record, "train_id"),
        "car_end_label": side, "resolution": resolution,
        "entity_id": entity if matched else None,
        # A historical label, not a stable engineering interval ID.
        "section": _evidence_text(record, "matched_section") if matched else None,
        "identity_source": source if matched else None, "identity_revision": revision,
    }


def _stored_mapping(record: dict, evidence: dict) -> tuple | None:
    if evidence["resolution"] != "matched" or not evidence["section"]:
        return None
    return (
        evidence["entity_id"], normalize_mac_key(record.get("matched_ap_mac")),
        evidence["identity_source"], evidence["identity_revision"], evidence["section"],
    )


def _section_label_identity(mapping: tuple) -> tuple:
    entity, physical_mac, _source, revision, _label = mapping
    return entity, physical_mac, revision


def _section_label_status(mapping: tuple | None, labels: dict[tuple, set[str]]) -> str:
    if not mapping:
        return "archive_label_missing"
    if len(labels[_section_label_identity(mapping)]) > 1:
        return "archive_labels_disagree"
    return "archive_label_only"


def _optional_int(value: object) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _normalize_time(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("T", " ").replace("Z", "")


__all__ = [
    "AC_MESH_LINK_ARCHIVE", "LIVE", "MR_RAW_MESH", "AcMeshLinkArchiveCancelled",
    "AcMeshLinkArchiveError", "AcMeshLinkArchiveLink", "AcMeshLinkArchiveLinkPage",
    "AcMeshLinkArchiveReader", "AcMeshLinkArchiveSnapshot", "AcMeshLinkArchiveSnapshotPage",
    "AcMeshLinkArchiveSource",
]
