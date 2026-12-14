from __future__ import annotations

import hashlib
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from netconsole.core.paths import PathResolver
from netconsole.models.api.mesh_legacy import (
    LegacyMeshV1ReplayPageDTO,
    LegacyMeshV1SessionDTO,
    LegacyMeshV1SessionPageDTO,
    LegacyMeshV1SourceDTO,
    LegacyMeshV1SummaryDTO,
)
from netconsole.repositories.legacy_mesh_v1_reader import (
    LegacyMeshReadError,
    LegacyMeshV1Reader,
)


class LegacyMeshV1QueryCancelled(RuntimeError):
    """The client disconnected or replaced a bounded legacy query."""


class LegacyMeshV1QueryError(ValueError):
    """The selected source or legacy query could not be read."""


@contextmanager
def _translate_read_error():
    try:
        yield
    except LegacyMeshReadError as exc:
        raise LegacyMeshV1QueryError(str(exc)) from exc


@dataclass(frozen=True)
class _LegacySource:
    source_id: str
    display_name: str
    path: Path
    reader: LegacyMeshV1Reader
    summary: dict[str, object]


@dataclass(frozen=True)
class _SourceCatalog:
    roots: tuple[Path, ...]
    sources: tuple[_LegacySource, ...]
    database_count: int
    unsupported_database_count: int


class LegacyMeshV1ApplicationService:
    """Site-scoped, read-only application boundary for legacy MESH v1.

    The page consumes this service instead of teaching the current compact MESH
    repository about the old schema.  The cache contains only file metadata and
    reader handles; session/link payloads are never retained between requests.
    """

    _MAX_CATALOGS = 8
    _MAX_SESSION_SCAN = 20_000

    def __init__(self, paths: PathResolver) -> None:
        self.paths = paths
        self._catalogs: OrderedDict[
            tuple[str, ...], tuple[tuple[tuple[str, int, int], ...], _SourceCatalog]
        ] = OrderedDict()

    def summary(self, site_id: str) -> LegacyMeshV1SummaryDTO:
        catalog = self._catalog(site_id)
        sources = [
            LegacyMeshV1SourceDTO(
                source_id=item.source_id,
                display_name=item.display_name,
                session_count=self._count(item.summary, "mesh_sessions"),
                link_count=self._count(item.summary, "mesh_links"),
                event_count=self._count(item.summary, "mesh_events"),
            )
            for item in catalog.sources
        ]
        return LegacyMeshV1SummaryDTO(
            site_id=site_id,
            available=bool(catalog.sources),
            database_count=catalog.database_count,
            readable_database_count=len(catalog.sources),
            unsupported_database_count=catalog.unsupported_database_count,
            session_count=sum(item.session_count for item in sources),
            link_count=sum(item.link_count for item in sources),
            event_count=sum(item.event_count for item in sources),
            schema_versions=["1"] if catalog.sources else [],
            sources=sources,
            message=(
                "旧 MESH v1 只读回放可用"
                if catalog.sources
                else "当前局点没有可识别的旧 MESH v1 数据"
            ),
        )

    def list_sessions(
        self,
        site_id: str,
        *,
        page: int = 1,
        page_size: int = 50,
        start_time: str = "",
        end_time: str = "",
        query: str = "",
        should_cancel: Callable[[], bool] | None = None,
    ) -> LegacyMeshV1SessionPageDTO:
        page = max(1, min(int(page), 10_000))
        page_size = max(1, min(int(page_size), 200))
        wanted = query.strip().casefold()
        rows: list[LegacyMeshV1SessionDTO] = []
        for source in self._catalog(site_id).sources:
            self._check_cancel(should_cancel)
            source_page = 1
            while True:
                self._check_cancel(should_cancel)
                with _translate_read_error():
                    result = source.reader.list_sessions(
                        page=source_page,
                        page_size=500,
                        start_time=start_time,
                        end_time=end_time,
                    )
                if not result.items:
                    break
                for item in result.items:
                    self._check_cancel(should_cancel)
                    raw_id = str(item.get("session_id") or "")
                    if not raw_id:
                        continue
                    if wanted and wanted not in f"{source.display_name} {raw_id}".casefold():
                        continue
                    rows.append(self._session_dto(source, item))
                    if len(rows) >= self._MAX_SESSION_SCAN:
                        break
                if len(rows) >= self._MAX_SESSION_SCAN or len(result.items) < result.page_size:
                    break
                source_page += 1
        rows.sort(key=lambda item: (
            item.first_sample_time or "9999",
            item.source_id,
            item.raw_session_id,
        ))
        offset = (page - 1) * page_size
        return LegacyMeshV1SessionPageDTO(
            items=rows[offset:offset + page_size],
            total=len(rows),
            page=page,
            page_size=page_size,
        )

    def replay(
        self,
        site_id: str,
        session_ref: str,
        *,
        page: int = 1,
        page_size: int = 100,
        start_time: str = "",
        end_time: str = "",
        should_cancel: Callable[[], bool] | None = None,
    ) -> LegacyMeshV1ReplayPageDTO:
        source, raw_session_id = self._resolve_session(site_id, session_ref)
        self._check_cancel(should_cancel)
        with _translate_read_error():
            page_result = source.reader.query_session_links(
                raw_session_id,
                page=max(1, min(int(page), 10_000)),
                page_size=max(1, min(int(page_size), 500)),
                start_time=start_time,
                end_time=end_time,
                should_cancel=should_cancel,
            )
            self._check_cancel(should_cancel)
            event_result = source.reader.query_session_events(
                raw_session_id,
                page=page_result.page,
                page_size=page_result.page_size,
                start_time=start_time,
                end_time=end_time,
                should_cancel=should_cancel,
            )
        return LegacyMeshV1ReplayPageDTO(
            session_ref=session_ref,
            source_id=source.source_id,
            raw_session_id=raw_session_id,
            page=page_result.page,
            page_size=page_result.page_size,
            link_total=page_result.total,
            event_total=event_result.total,
            links=page_result.items,
            events=event_result.items,
            has_more_links=page_result.page * page_result.page_size < page_result.total,
        )

    def _catalog(self, site_id: str) -> _SourceCatalog:
        roots = self._mesh_roots(site_id)
        key = (site_id.casefold(), *(str(root) for root in roots))
        discovered: dict[str, tuple[int, int]] = {}
        for root in roots:
            if not root.is_dir():
                continue
            for path in root.rglob("mesh.sqlite"):
                if not path.is_file() or path.is_symlink():
                    continue
                resolved = str(path.resolve())
                stat = path.stat()
                discovered[resolved] = (int(stat.st_size), int(stat.st_mtime_ns))
        files = tuple(
            (path, size, modified)
            for path, (size, modified) in sorted(discovered.items())
        )
        cached = self._catalogs.get(key)
        if cached is not None and cached[0] == files:
            self._catalogs.move_to_end(key)
            return cached[1]
        sources: list[_LegacySource] = []
        for path_text, _, _ in files:
            path = Path(path_text)
            try:
                reader = LegacyMeshV1Reader(path)
                summary = reader.summary()
            except LegacyMeshReadError:
                continue
            # Scope references to the concrete site-owned path.  A copied
            # database with the same relative name/session in another site
            # must not resolve through a stale UI/API reference.
            identity = f"{site_id.casefold()}\0{path}".casefold()
            source_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
            sources.append(
                _LegacySource(
                    source_id=source_id,
                    display_name=path.parent.name,
                    path=path,
                    reader=reader,
                    summary=summary,
                )
            )
        catalog = _SourceCatalog(
            roots=roots,
            sources=tuple(sources),
            database_count=len(files),
            unsupported_database_count=max(0, len(files) - len(sources)),
        )
        self._catalogs[key] = (files, catalog)
        self._catalogs.move_to_end(key)
        while len(self._catalogs) > self._MAX_CATALOGS:
            self._catalogs.popitem(last=False)
        return catalog

    def _resolve_session(
        self, site_id: str, session_ref: str
    ) -> tuple[_LegacySource, str]:
        prefix, separator, raw = session_ref.partition(":")
        if prefix != "legacy-v1" or not separator:
            raise LegacyMeshV1QueryError("旧 MESH v1 会话标识无效")
        source_id, separator, raw_session_id = raw.partition(":")
        if not separator or not raw_session_id:
            raise LegacyMeshV1QueryError("旧 MESH v1 会话标识无效")
        source = next(
            (item for item in self._catalog(site_id).sources if item.source_id == source_id),
            None,
        )
        if source is None:
            raise LegacyMeshV1QueryError("旧 MESH v1 来源不存在或已变化")
        return source, raw_session_id

    @staticmethod
    def _session_dto(source: _LegacySource, item: dict[str, object]) -> LegacyMeshV1SessionDTO:
        return LegacyMeshV1SessionDTO(
            session_ref=f"legacy-v1:{source.source_id}:{item.get('session_id')}",
            source_id=source.source_id,
            source_name=source.display_name,
            raw_session_id=str(item.get("session_id") or ""),
            radio=int(item["radio"]) if item.get("radio") is not None else None,
            peer_mac=str(item.get("peer_mac_normalized") or item.get("peer_mac_raw") or ""),
            first_sample_time=str(item.get("first_sample_time") or ""),
            last_sample_time=str(item.get("last_sample_time") or ""),
            sample_count=int(item.get("sample_count") or 0),
            active_sample_count=int(item.get("active_sample_count") or 0),
            standby_sample_count=int(item.get("standby_sample_count") or 0),
        )

    @staticmethod
    def _count(summary: dict[str, object], table: str) -> int:
        counts = summary.get("counts")
        return int(counts.get(table, 0)) if isinstance(counts, dict) else 0

    @staticmethod
    def _check_cancel(should_cancel: Callable[[], bool] | None) -> None:
        if should_cancel is not None and should_cancel():
            raise LegacyMeshV1QueryCancelled

    def _mesh_roots(self, site_id: str) -> tuple[Path, ...]:
        # Current layout and historical v1 archives are both observed in the
        # field. Keep the candidates explicit and bound to the requested site.
        return (
            self.paths.site_mesh_root(site_id).resolve(),
            (self.paths.get_site_root(site_id) / "rail_transit" / "mesh").resolve(),
        )


__all__ = ["LegacyMeshV1ApplicationService", "LegacyMeshV1QueryCancelled", "LegacyMeshV1QueryError"]
