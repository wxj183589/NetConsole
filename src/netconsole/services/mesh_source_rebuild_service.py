from __future__ import annotations

import gc
import hashlib
import json
import re
import shutil
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping
from uuid import uuid4

from netconsole.core.paths import PathResolver
from netconsole.models.mesh_analysis_params import mesh_analysis_params_to_json
from netconsole.models.mesh_log_models import summarize_parse_issues
from netconsole.parsers.mesh_log_parser import MeshLogParser, sha256_file
from netconsole.repositories.mesh_catalog_repository import MeshCatalogRepository
from netconsole.repositories.mesh_mr_repository import PARSER_VERSION, SCHEMA_VERSION, MeshMrRepository
from netconsole.repositories.mesh_source_index_repository import MeshSourceIndexRepository
from netconsole.services.mesh_analysis_params_service import load_site_mesh_analysis_params
from netconsole.services.mesh_import_limits import MESH_SINGLE_FILE_MAX_BYTES
from netconsole.services.mesh_peer_mapping_service import MeshPeerMappingService
from netconsole.services.mesh_source_locator import MeshSourceLocation, MeshSourceLocator
from netconsole.services.ap_identity.normalizers import normalize_mac_key


ProgressCallback = Callable[[str, int, int, str], None]
CancelCallback = Callable[[], bool]
_SESSION_RE = re.compile(r"^(?P<mr_id>[0-9a-fA-F-]{8,64}):(?P<source_id>[1-9][0-9]*)$")
_MAX_RECOVERY_BYTES = MESH_SINGLE_FILE_MAX_BYTES


class MeshSourceRebuildCancelled(RuntimeError):
    pass


class MeshSourceRebuildService:
    def __init__(self, paths: PathResolver) -> None:
        self.paths = paths
        self.locator = MeshSourceLocator(paths)

    def rebuild_source(
        self,
        site_id: str,
        session_id: str,
        *,
        force_reparse: bool = False,
        allow_raw_recovery: bool = True,
        progress: ProgressCallback | None = None,
        should_cancel: CancelCallback | None = None,
    ) -> dict[str, object]:
        profile, source, repository = self._source(site_id, session_id)
        profile_root = self.paths.mesh_mr_root(site_id, profile.safe_folder_name).resolve()
        raw_root = self.paths.mesh_mr_raw_dir(site_id, profile.safe_folder_name).resolve()
        parsed_root = self.paths.mesh_mr_parsed_dir(site_id, profile.safe_folder_name).resolve()
        for path in (raw_root, parsed_root):
            self._require_inside(path, profile_root)
            path.mkdir(parents=True, exist_ok=True)

        # Identity changes only affect the projection fields in a healthy detail
        # database. Reuse the parsed facts even when the original raw file was
        # removed; raw parsing is reserved for missing, corrupt, or old details.
        detail_path = None if force_reparse else self._existing_healthy_detail_path(parsed_root, source)
        if detail_path is not None:
            detail = MeshMrRepository(detail_path)
            before = detail.summary()
            if progress:
                progress("mesh_identity_remap", 1, 1, "正在按最新 AP Identity 索引重映射当前 MESH 来源")
            self._check_cancel(should_cancel)
            mapping_service = MeshPeerMappingService(site_id, self.paths)
            mapping_service.refresh_repository(detail)
            remap = mapping_service.last_remap_summary
            _require_verified_identity_remap(
                remap,
                expected_link_count=int(before.get("link_record_count") or 0),
            )
            detail.update_identity_mapping_metadata(
                identity_index_revision=int(remap.get("identity_index_revision") or 0),
                identity_mapped_at=str(remap.get("identity_mapped_at") or ""),
                identity_mapping_status=str(remap.get("identity_mapping_status") or "unknown"),
            )
            repository.update_identity_mapping(
                int(source["id"]),
                identity_index_revision=int(remap.get("identity_index_revision") or 0),
                identity_mapped_at=str(remap.get("identity_mapped_at") or ""),
                identity_mapping_status=str(remap.get("identity_mapping_status") or "unknown"),
            )
            self._checkpoint(detail_path)
            after = detail.summary()
            if int(after.get("link_record_count") or 0) != int(before.get("link_record_count") or 0):
                raise RuntimeError("MESH 身份重映射改变了原始链路记录数量")
            remap_message = _identity_remap_completion_message(remap)
            if progress:
                progress("mesh_source_done", 1, 1, remap_message)
            return {
                "archive_sha256": str(source.get("archive_sha256") or ""),
                "raw_archived_count": 0,
                "parsed_source_count": 1,
                "parsed_record_count": int(after.get("link_record_count") or 0),
                "issue_count": int(source.get("issue_count") or 0),
                "created_session_ids": [session_id],
                "recovery_source": "identity_only_remap",
                "identity_remap": dict(mapping_service.last_remap_summary),
                "message": remap_message,
            }

        location = self.locator.locate(site_id, profile, source)
        self._check_cancel(should_cancel)
        recovered = False
        raw_path = location.raw_path
        if raw_path is None and location.recoverable and allow_raw_recovery:
            if progress:
                progress("mesh_source_restore", 0, 3, "正在从受保护 ZIP 归档恢复原始 MESH 日志")
            raw_path = self._restore_from_bundle(site_id, profile.mr_id, profile_root, raw_root, source, location)
            recovered = True
        if raw_path is None:
            raise ValueError(location.missing_reason or "未找到原始日志或归档 ZIP，请重新导入该日志")
        self._require_inside(raw_path, raw_root)
        expected_sha = str(source.get("sha256") or "").strip().casefold()
        actual_sha = sha256_file(raw_path)
        if expected_sha and actual_sha != expected_sha:
            raise ValueError("恢复后的 MESH 原始日志 SHA-256 与来源记录不一致")
        self._check_cancel(should_cancel)
        if progress:
            progress("mesh_source_parse", 1, 3, "正在解析当前 MESH 原始日志")
        info, records, issues = MeshLogParser().parse_file(
            raw_path,
            source_label=profile.display_name,
            precomputed_hash=actual_sha,
            should_cancel=should_cancel,
        )
        if not records:
            raise ValueError("当前原始日志未解析到合法 MESH 记录")
        issue_counts = summarize_parse_issues(issues)
        source_order = int(source.get("source_file_order") or source["id"])
        for index, record in enumerate(records, start=1):
            record.source_label = profile.display_name
            record.source_file = str(raw_path)
            record.source_file_order = source_order
            record.record_seq = index
        for issue in issues:
            issue.source_file = str(raw_path)
        target = self._target_detail_path(parsed_root, source)
        temporary = parsed_root / f".{target.name}.{uuid4().hex}.rebuild.sqlite"
        backup = parsed_root / f".{target.name}.{uuid4().hex}.backup.sqlite"
        detail = MeshMrRepository(temporary)
        detail.insert_file_result(
            profile.mr_id,
            Path(str(source.get("original_filename") or raw_path.name)),
            raw_path,
            actual_sha,
            raw_path.stat().st_size,
            datetime.fromtimestamp(raw_path.stat().st_mtime),
            PARSER_VERSION,
            "imported",
            min((record.sample_time for record in records), default=None),
            max((record.sample_time for record in records), default=None),
            info.lines_read,
            len(records),
            info.skipped_count,
            0,
            len(issues),
            "",
            records,
            [],
            issues,
            mesh_analysis_params_to_json(load_site_mesh_analysis_params(self.paths, site_id)),
        )
        # SQLite intentionally de-duplicates repeated source rows through the
        # compact schema's UNIQUE constraint.  Identity remap validates the
        # persisted projection, so its invariant must use the database count
        # instead of the parser's pre-deduplication list length.
        persisted_link_count = int(detail.summary().get("link_record_count") or 0)
        mapping_service = MeshPeerMappingService(site_id, self.paths)
        mapping_service.refresh_repository(detail)
        remap = mapping_service.last_remap_summary
        _require_verified_identity_remap(
            remap,
            expected_link_count=persisted_link_count,
        )
        detail.update_identity_mapping_metadata(
            identity_index_revision=int(remap.get("identity_index_revision") or 0),
            identity_mapped_at=str(remap.get("identity_mapped_at") or ""),
            identity_mapping_status=str(remap.get("identity_mapping_status") or "unknown"),
        )
        detail.rebuild_derived_analysis(should_cancel=should_cancel)
        self._checkpoint(temporary)
        self._check_cancel(should_cancel)
        if detail.summary()["link_record_count"] < 1 or self._schema_version(temporary) != SCHEMA_VERSION:
            temporary.unlink(missing_ok=True)
            raise RuntimeError("当前来源重建结果校验失败")
        replaced = False
        try:
            gc.collect()
            if target.exists():
                try:
                    self._checkpoint(target)
                except sqlite3.Error:
                    pass
                target.replace(backup)
                self._move_sidecars(target, backup)
            temporary.replace(target)
            self._move_sidecars(temporary, target)
            replaced = True
            repository.update_rebuilt_source(
                int(source["id"]),
                raw_path=raw_path,
                raw_relative_path=raw_path.relative_to(profile_root).as_posix(),
                parsed_path=target,
                parsed_relative_path=target.relative_to(profile_root).as_posix(),
                parser_version=PARSER_VERSION,
                first_sample_time=min((record.sample_time for record in records), default=None),
                last_sample_time=max((record.sample_time for record in records), default=None),
                lines_read=info.lines_read,
                records_parsed=persisted_link_count,
                records_skipped=info.skipped_count,
                issue_count=issue_counts["total"],
                info_count=issue_counts["info"],
                warning_count=issue_counts["warning"],
                error_count=issue_counts["error"],
            )
            repository.update_source_provenance(
                int(source["id"]),
                raw_relative_path=raw_path.relative_to(profile_root).as_posix(),
                parsed_relative_path=target.relative_to(profile_root).as_posix(),
                archive_sha256=location.archive_sha256,
                bundle_member_id=location.bundle_member_id,
                bundle_member_sha256=location.bundle_member_sha256,
            )
            repository.update_identity_mapping(
                int(source["id"]),
                identity_index_revision=int(remap.get("identity_index_revision") or 0),
                identity_mapped_at=str(remap.get("identity_mapped_at") or ""),
                identity_mapping_status=str(remap.get("identity_mapping_status") or "unknown"),
            )
            MeshCatalogRepository(self.paths.mesh_catalog_path(site_id)).update_summary(
                profile.mr_id,
                repository.aggregate_summary(),
            )
        except Exception:
            repository.restore_source_metadata(int(source["id"]), source)
            if replaced:
                target.unlink(missing_ok=True)
                self._remove_sidecars(target)
            if backup.exists():
                backup.replace(target)
                self._move_sidecars(backup, target)
            raise
        finally:
            temporary.unlink(missing_ok=True)
            backup.unlink(missing_ok=True)
            self._remove_sidecars(temporary)
            self._remove_sidecars(backup)
        if progress:
            progress("mesh_source_done", 3, 3, "当前 MESH 来源恢复并重新解析完成")
        return {
            "archive_sha256": location.archive_sha256,
            "raw_archived_count": 1 if recovered else 0,
            "parsed_source_count": 1,
            "parsed_record_count": persisted_link_count,
            "issue_count": issue_counts["total"],
            "info_count": issue_counts["info"],
            "warning_count": issue_counts["warning"],
            "error_count": issue_counts["error"],
            "created_session_ids": [session_id],
            "recovery_source": "bundle_archive" if recovered else "raw_reparse",
            "identity_remap": dict(remap),
            "message": _identity_remap_completion_message(remap),
        }

    def remap_identity_only(
        self,
        site_id: str,
        session_id: str,
        *,
        expected_identity_index_revision: int,
        expected_peer_keys: set[str] | frozenset[str],
        progress: ProgressCallback | None = None,
        should_cancel: CancelCallback | None = None,
    ) -> dict[str, object]:
        """Refresh only the identity projection of a healthy parsed detail.

        This entry point is intentionally separate from ``rebuild_source``:
        missing, corrupt, or old detail databases fail closed instead of
        falling through to raw/bundle/parser recovery.
        """

        profile, source, index_path = self._source_readonly(site_id, session_id)
        safe_folder_name = str(profile["safe_folder_name"])
        profile_root = self.paths.mesh_mr_root(site_id, safe_folder_name).resolve()
        parsed_root = self.paths.mesh_mr_parsed_dir(site_id, safe_folder_name).resolve()
        self._require_inside(parsed_root, profile_root)
        detail_path = self._existing_healthy_detail_path(parsed_root, source)
        if detail_path is None:
            raise RuntimeError(
                "MESH identity-only remap requires a healthy parsed detail; refusing raw fallback"
            )

        live_detail = MeshMrRepository(detail_path, read_only=True)
        actual_peer_keys = {
            key
            for peer in live_detail.distinct_peer_macs()
            if (key := normalize_mac_key(peer))
        }
        expected_keys = {
            key
            for peer in expected_peer_keys
            if (key := normalize_mac_key(peer))
        }
        if actual_peer_keys != expected_keys:
            raise RuntimeError("MESH identity-only remap peer set changed after plan")

        mapping_service = MeshPeerMappingService(site_id, self.paths)
        expected_revision = int(expected_identity_index_revision)
        if mapping_service.current_identity_revision() != expected_revision:
            raise RuntimeError("MESH identity-only remap identity revision changed after plan")
        before = live_detail.summary()
        if progress:
            progress("mesh_identity_remap", 1, 1, "正在按计划 Identity revision 重映射当前 MESH 来源")
        self._check_cancel(should_cancel)
        backup = parsed_root / f".{detail_path.name}.{uuid4().hex}.backup.sqlite"
        repository = MeshSourceIndexRepository(index_path, migrate_schema=False)
        candidate: MeshMrRepository | None = None
        try:
            self._copy_sqlite_snapshot(detail_path, backup)
            candidate = MeshMrRepository(detail_path)
            mapping_service.refresh_repository(
                candidate,
                ensure_identity_index=False,
                expected_identity_revision=expected_revision,
            )
            remap = mapping_service.last_remap_summary
            actual_revision = int(remap.get("identity_index_revision") or 0)
            if actual_revision != expected_revision:
                raise RuntimeError("MESH identity-only remap identity revision no longer matches plan")
            _require_verified_identity_remap(
                remap,
                expected_link_count=int(before.get("link_record_count") or 0),
            )
            candidate.update_identity_mapping_metadata(
                identity_index_revision=actual_revision,
                identity_mapped_at=str(remap.get("identity_mapped_at") or ""),
                identity_mapping_status=str(remap.get("identity_mapping_status") or "unknown"),
            )
            self._checkpoint(detail_path)
            candidate_after = MeshMrRepository(detail_path, read_only=True).summary()
            if int(candidate_after.get("link_record_count") or 0) != int(before.get("link_record_count") or 0):
                raise RuntimeError("MESH identity-only remap changed source link count")
            repository.update_identity_mapping(
                int(source["id"]),
                identity_index_revision=actual_revision,
                identity_mapped_at=str(remap.get("identity_mapped_at") or ""),
                identity_mapping_status=str(remap.get("identity_mapping_status") or "unknown"),
            )
            after = MeshMrRepository(detail_path, read_only=True).summary()
        except Exception as operation_error:
            # Drop repository objects before replacing the live SQLite file on
            # Windows; their last read connection may still hold a WAL handle.
            candidate = None
            live_detail = None
            gc.collect()
            rollback_errors: list[str] = []
            if backup.exists():
                try:
                    self._restore_sqlite_snapshot(backup, detail_path)
                except Exception as exc:  # pragma: no cover - catastrophic I/O path
                    rollback_errors.append(f"detail={exc}")
            try:
                repository.restore_source_metadata(int(source["id"]), source)
            except Exception as exc:  # pragma: no cover - catastrophic I/O path
                rollback_errors.append(f"source_metadata={exc}")
            if rollback_errors:
                raise RuntimeError(
                    "MESH identity-only remap rollback failed: "
                    + "; ".join(rollback_errors)
                ) from operation_error
            raise
        finally:
            gc.collect()
            backup.unlink(missing_ok=True)
            self._remove_sidecars(backup)
        return {
            "archive_sha256": str(source.get("archive_sha256") or ""),
            "raw_archived_count": 0,
            "parsed_source_count": 1,
            "parsed_record_count": int(after.get("link_record_count") or 0),
            "issue_count": int(source.get("issue_count") or 0),
            "created_session_ids": [session_id],
            "recovery_source": "identity_only_remap",
            "identity_remap": dict(remap),
            "message": _identity_remap_completion_message(remap),
        }

    def _source_readonly(
        self,
        site_id: str,
        session_id: str,
    ) -> tuple[dict[str, object], dict[str, object], Path]:
        match = _SESSION_RE.fullmatch(session_id)
        if not match:
            raise ValueError("MESH 来源标识无效")
        catalog_path = self.paths.mesh_catalog_path(site_id).resolve()
        with closing(sqlite3.connect(f"{catalog_path.as_uri()}?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM mr_profiles WHERE mr_id = ?",
                (match.group("mr_id"),),
            ).fetchone()
        if row is None:
            raise ValueError("MESH Profile 不存在")
        profile = dict(row)
        index_path = self.paths.mesh_mr_db_path(
            site_id,
            str(profile["safe_folder_name"]),
        ).resolve()
        with closing(sqlite3.connect(f"{index_path.as_uri()}?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM source_files WHERE id = ?",
                (int(match.group("source_id")),),
            ).fetchone()
        if row is None:
            raise ValueError("MESH 来源不存在")
        return profile, dict(row), index_path

    @staticmethod
    def _copy_sqlite_snapshot(source: Path, target: Path) -> None:
        target.unlink(missing_ok=True)
        MeshSourceRebuildService._remove_sidecars(target)
        shutil.copy2(source, target)
        for suffix in ("-wal", "-shm"):
            source_sidecar = source.with_name(source.name + suffix)
            if source_sidecar.exists():
                shutil.copy2(source_sidecar, target.with_name(target.name + suffix))

    @staticmethod
    def _restore_sqlite_snapshot(source: Path, target: Path) -> None:
        MeshSourceRebuildService._remove_sidecars(target)
        shutil.copy2(source, target)
        for suffix in ("-wal", "-shm"):
            source_sidecar = source.with_name(source.name + suffix)
            if source_sidecar.exists():
                shutil.copy2(source_sidecar, target.with_name(target.name + suffix))

    def _source(self, site_id: str, session_id: str):
        match = _SESSION_RE.fullmatch(session_id)
        if not match:
            raise ValueError("MESH 来源标识无效")
        profile = MeshCatalogRepository(self.paths.mesh_catalog_path(site_id)).get_profile(match.group("mr_id"))
        if profile is None:
            raise ValueError("MESH Profile 不存在")
        repository = MeshSourceIndexRepository(self.paths.mesh_mr_db_path(site_id, profile.safe_folder_name))
        source = repository.get_source_file(int(match.group("source_id")))
        if source is None:
            raise ValueError("MESH 来源不存在")
        return profile, source, repository

    def _restore_from_bundle(
        self,
        site_id: str,
        profile_id: str,
        profile_root: Path,
        raw_root: Path,
        source: Mapping[str, object],
        location: MeshSourceLocation,
    ) -> Path:
        bundle = self.locator.find_bundle(site_id, profile_id, source)
        if bundle is None:
            raise ValueError("受保护 ZIP 归档不存在")
        directory = (self.paths.site_mesh_root(site_id) / "bundles" / bundle["archive_sha256"]).resolve()
        archive = directory / "source.zip"
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        members = {
            str(item.get("member_id") or ""): str(item.get("original_name") or "")
            for item in manifest.get("members") or ()
            if isinstance(item, Mapping)
        }
        original_name = members.get(bundle["bundle_member_id"], "")
        if not original_name:
            raise ValueError("ZIP 归档缺少对应成员")
        target_name = Path(str(source.get("archived_filename") or bundle["bundle_member_id"])).name
        target_dir = raw_root / "recovered"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = (target_dir / target_name).resolve()
        self._require_inside(target, raw_root)
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            with zipfile.ZipFile(archive) as bundle_zip:
                info = bundle_zip.getinfo(original_name)
                if info.file_size > _MAX_RECOVERY_BYTES:
                    raise ValueError("ZIP 中的 MESH 日志超过恢复大小上限")
                digest = hashlib.sha256()
                total = 0
                with bundle_zip.open(info) as source_file, temporary.open("xb") as output:
                    while chunk := source_file.read(1024 * 1024):
                        total += len(chunk)
                        if total > _MAX_RECOVERY_BYTES:
                            raise ValueError("ZIP 中的 MESH 日志超过恢复大小上限")
                        digest.update(chunk)
                        output.write(chunk)
            if digest.hexdigest() != bundle["bundle_member_sha256"]:
                raise ValueError("ZIP 恢复成员 SHA-256 校验失败")
            if target.exists() and sha256_file(target) != digest.hexdigest():
                target = target.with_name(f"{target.stem}_{digest.hexdigest()[:8]}{target.suffix}")
            temporary.replace(target)
            return target
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _target_detail_path(parsed_root: Path, source: Mapping[str, object]) -> Path:
        recorded = Path(str(source.get("parsed_relative_path") or source.get("parsed_db_path") or ""))
        name = recorded.name
        if not name:
            stem = re.sub(r"[^0-9A-Za-z._-]+", "_", Path(str(source.get("archived_filename") or "mesh")).stem)
            name = f"{stem}.mesh.sqlite"
        target = (parsed_root / name).resolve()
        MeshSourceRebuildService._require_inside(target, parsed_root)
        return target

    @classmethod
    def _existing_healthy_detail_path(
        cls,
        parsed_root: Path,
        source: Mapping[str, object],
    ) -> Path | None:
        try:
            target = cls._target_detail_path(parsed_root, source)
            if not target.is_file() or cls._schema_version(target) != SCHEMA_VERSION:
                return None
            # Opening the repository validates the compact schema and catches
            # malformed databases before the identity transaction starts.
            MeshMrRepository(target, read_only=True)
            return target
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            return None

    @staticmethod
    def _checkpoint(path: Path) -> None:
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    @staticmethod
    def _schema_version(path: Path) -> str:
        with closing(sqlite3.connect(path)) as connection:
            row = connection.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        return str(row[0] or "") if row else ""

    @staticmethod
    def _remove_sidecars(path: Path) -> None:
        for suffix in ("-wal", "-shm"):
            path.with_name(path.name + suffix).unlink(missing_ok=True)

    @staticmethod
    def _move_sidecars(source: Path, target: Path) -> None:
        for suffix in ("-wal", "-shm"):
            source_sidecar = source.with_name(source.name + suffix)
            if source_sidecar.exists():
                source_sidecar.replace(target.with_name(target.name + suffix))

    @staticmethod
    def _check_cancel(callback: CancelCallback | None) -> None:
        if callback and callback():
            raise MeshSourceRebuildCancelled("MESH 来源重建任务已取消")

    @staticmethod
    def _require_inside(candidate: Path, root: Path) -> None:
        if candidate != root and not candidate.is_relative_to(root):
            raise ValueError("MESH 来源路径越过允许目录")


def _require_verified_identity_remap(
    remap: Mapping[str, object],
    *,
    expected_link_count: int,
) -> None:
    if remap.get("validation_status") != "passed" or not remap.get(
        "facts_unchanged"
    ):
        raise RuntimeError("MESH 身份重映射数据库回读验证未通过")
    if int(remap.get("link_row_count") or 0) != int(expected_link_count):
        raise RuntimeError("MESH 身份重映射改变了原始链路记录数量")
    if int(remap.get("updated_link_row_count") or 0) != int(
        remap.get("covered_link_row_count") or 0
    ):
        raise RuntimeError("MESH 身份重映射投影状态与映射摘要不一致")


def _identity_remap_completion_message(remap: Mapping[str, object]) -> str:
    station_sources = remap.get("station_source_counts") or {}
    station_source_text = "、".join(
        f"{source}={int(count or 0)}"
        for source, count in sorted(station_sources.items())
    )
    station_summary = (
        f"站点已解析 {int(remap.get('station_resolved_mapping_count') or 0)}，"
        f"未解析 {int(remap.get('station_unresolved_mapping_count') or 0)}"
    )
    if station_source_text:
        station_summary += f"（来源：{station_source_text}）"
    return (
        "AP 身份重映射完成："
        f"{int(remap.get('matched_mapping_count') or 0)} 个 Peer 已映射，"
        f"{int(remap.get('updated_link_row_count') or 0)} 条链路身份投影已更新，"
        f"Identity revision {int(remap.get('identity_index_revision') or 0)}。{station_summary}。"
    )


__all__ = ["MeshSourceRebuildCancelled", "MeshSourceRebuildService"]
