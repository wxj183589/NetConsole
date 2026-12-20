from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator

from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.paths import PathResolver


_JOURNAL_DIR_NAME = "site-package-staging-journal"
_REPLACEMENT_JOURNAL_DIR_NAME = "site-import-replacement-journal"
_SYNC_IMPORT_JOURNAL_DIR_NAME = "site-sync-import-journal"
_LIGHTWEIGHT_MERGE_DIR_NAME = "lightweight-merge-journal"
LIGHTWEIGHT_ASSET_COMMIT = "lightweight_asset_commit"
_IMPORT_STAGING_DIR_NAME = "site-import-staging"
_OPERATION_LOCK_NAME = "site-package-staging-operation.lock"
_INTERNAL_STAGING_PREFIXES = (
    "netconsole-site-export-",
    "netconsole-batch-lightweight-",
    "netconsole-field-package-",
    "netconsole-return-package-",
    "netconsole-return-inspect-",
    "netconsole-return-import-",
)
_OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def is_site_database_relative_path(relative: Path) -> bool:
    """Reserve the site's database directory, including SQLite sidecars."""
    return bool(relative.parts and relative.parts[0].casefold() == "db")


def _verified_raw_only_sync_import(payload: dict[str, object]) -> bool:
    # v1 predates protected Raw-only file admission; never infer DB ownership
    # from that journal's mode alone.
    return payload.get("schema_version") == 2 and payload.get("raw_only") is True


def _unknown_sync_database_outcome(payload: dict[str, object], *, before_database: bool = False) -> bool:
    return (
        payload["state"] == "APPLYING"
        and not _verified_raw_only_sync_import(payload)
        and not (before_database and payload["schema_version"] in {2, 3})
    )


# Local transaction receipts are never copied into a portable site package.
def strip_local_sync_receipts(connection: sqlite3.Connection) -> None:
    connection.execute("DROP TABLE IF EXISTS netconsole_sync_commit_receipt")


def write_local_sync_receipt(
    connection: sqlite3.Connection, receipt: tuple[str, str, str], role: str,
) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS netconsole_sync_commit_receipt ("
        "operation_id TEXT PRIMARY KEY, package_sha256 TEXT NOT NULL, "
        "site_uuid TEXT NOT NULL, role TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO netconsole_sync_commit_receipt VALUES (?, ?, ?, ?)", (*receipt, role),
    )


@dataclass
class SitePackageStagingRecovery:
    removed_internal_entries: int = 0
    removed_publish_files: int = 0
    removed_journals: int = 0
    restored_site_imports: int = 0
    completed_site_imports: int = 0
    restored_sync_imports: int = 0
    completed_sync_imports: int = 0
    pending_sync_imports: int = 0
    rolled_back_lightweight_assets: int = 0
    completed_lightweight_assets: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)

    @property
    def status(self) -> str:
        return "PARTIAL" if self.failures or self.pending_sync_imports else "PASS"

    def to_dict(self) -> dict[str, object]:
        return {"status": self.status, **asdict(self)}


class SitePackageStagingLifecycle:
    """Own Site Package staging cleanup, including post-termination recovery."""

    def __init__(self, paths: PathResolver) -> None:
        self.paths = paths

    @property
    def journal_dir(self) -> Path:
        return self.paths.temp_dir / _JOURNAL_DIR_NAME

    @property
    def replacement_journal_dir(self) -> Path:
        return self.paths.temp_dir / _REPLACEMENT_JOURNAL_DIR_NAME

    @property
    def sync_import_journal_dir(self) -> Path:
        return self.paths.temp_dir / _SYNC_IMPORT_JOURNAL_DIR_NAME

    @contextmanager
    def publish_path(self, destination: Path) -> Iterator[Path]:
        with self.operation_lease():
            staging, journal = self.begin_publish_path(destination)
            try:
                yield staging
            finally:
                self.finish_publish_path(staging, journal)

    @contextmanager
    def operation_lease(self) -> Iterator[None]:
        lock = self.paths.runtime_dir / "locks" / _OPERATION_LOCK_NAME
        with interprocess_file_lock(lock):
            yield

    def begin_publish_path(self, destination: Path) -> tuple[Path, Path]:
        target = Path(destination).expanduser().resolve()
        operation_id = uuid.uuid4().hex
        staging = target.with_name(f".{target.name}.{operation_id}.tmp")
        journal = self._write_publish_journal(
            operation_id=operation_id,
            staging=staging,
            destination=target,
        )
        return staging, journal

    @staticmethod
    def finish_publish_path(staging: Path, journal: Path) -> None:
        staging.unlink(missing_ok=True)
        journal.unlink(missing_ok=True)

    def recover_orphans(self) -> SitePackageStagingRecovery:
        result = SitePackageStagingRecovery()
        lock = self.paths.runtime_dir / "locks" / "site-package-staging-recovery.lock"
        with self.operation_lease():
            with interprocess_file_lock(lock):
                self._recover_replacement_journals(result)
                self._recover_sync_import_journals(result)
                self._recover_lightweight_merges(result)
                self._recover_internal_staging(result)
                self._recover_publish_journals(result)
        return result

    def begin_lightweight_merge(self, target: Path, files: dict[str, str]) -> Path:
        journal = self.paths.temp_dir / _LIGHTWEIGHT_MERGE_DIR_NAME / f"{uuid.uuid4().hex}.json"
        payload = {"schema_version": 1, "site_id": target.name, "files": files}
        if target != self.paths.sites_dir / target.name:
            raise ValueError("lightweight merge target must be an owned site directory")
        list(self._lightweight_paths(journal, payload))
        self._write_journal(journal, payload)
        return journal

    def publish_lightweight_files(self, journal: Path, source: Path) -> None:
        payload = json.loads(journal.read_text(encoding="utf-8"))
        for relative, destination, temporary, digest in self._lightweight_paths(journal, payload):
            destination.parent.mkdir(parents=True, exist_ok=True)
            with (source / relative).open("rb") as reader, temporary.open("xb") as writer:
                shutil.copyfileobj(reader, writer)
                writer.flush()
                os.fsync(writer.fileno())
            if _file_sha256(temporary) != digest:
                raise ValueError("lightweight staged file changed")
            # Keep the second link until reconciliation can prove ownership.
            os.link(temporary, destination)

    def reconcile_lightweight_merge(self, journal: Path) -> bool:
        if journal.parent != self.paths.temp_dir / _LIGHTWEIGHT_MERGE_DIR_NAME:
            raise ValueError("invalid lightweight merge journal")
        _check_lightweight_path(journal, self.paths.temp_dir)
        payload = json.loads(journal.read_text(encoding="utf-8"))
        files = list(self._lightweight_paths(journal, payload))
        target = self.paths.sites_dir / payload["site_id"]
        database = target / "db" / "devices.db"
        _check_lightweight_path(database, self.paths.sites_dir)
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
            committed = connection.execute(
                "SELECT 1 FROM rail_infra_relation_audit WHERE audit_id=? AND operation=?",
                (journal.stem, LIGHTWEIGHT_ASSET_COMMIT),
            ).fetchone() is not None
        if committed:
            for _, destination, _, digest in files:
                if not destination.is_file() or _file_sha256(destination) != digest:
                    raise ValueError("committed lightweight file missing or changed")
        for _, destination, temporary, _ in files:
            if not committed and temporary.is_file() and destination.is_file() and destination.samefile(temporary):
                destination.unlink()
            temporary.unlink(missing_ok=True)
        journal.unlink()
        return committed

    def _lightweight_paths(self, journal: Path, payload: dict):
        site_id = payload["site_id"]
        if (payload.get("schema_version") != 1
                or not _OPERATION_ID_RE.fullmatch(journal.stem)
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", site_id)):
            raise ValueError("invalid lightweight transaction identity")
        target = self.paths.sites_dir / site_id
        for relative, digest in sorted(payload["files"].items()):
            parts = relative.split("/")
            if (parts[0] != "files" or len(parts) < 2
                    or any(not part or part in {".", ".."} or part.endswith((".", " "))
                           or any(char in part for char in '\\:<>"|?*') for part in parts)
                    or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                raise ValueError("invalid lightweight transaction path")
            destination = target.joinpath(*parts)
            suffix = hashlib.sha256(relative.encode()).hexdigest()[:16]
            temporary = destination.with_name(f".nc-import-{journal.stem}-{suffix}.tmp")
            _check_lightweight_path(destination, self.paths.sites_dir)
            _check_lightweight_path(temporary, self.paths.sites_dir)
            yield relative, destination, temporary, digest

    def _recover_lightweight_merges(self, result: SitePackageStagingRecovery) -> None:
        for journal in (self.paths.temp_dir / _LIGHTWEIGHT_MERGE_DIR_NAME).glob("*.json"):
            try:
                if self.reconcile_lightweight_merge(journal):
                    result.completed_lightweight_assets += 1
                else:
                    result.rolled_back_lightweight_assets += 1
            except (OSError, AttributeError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
                result.failures.append({"path": str(journal), "error": exc.__class__.__name__})

    def begin_site_replacement(self, target: Path, backup: Path | None) -> Path:
        operation_id = uuid.uuid4().hex
        journal = self.replacement_journal_dir / f"{operation_id}.json"
        self._write_journal(
            journal,
            {
                "schema_version": 1,
                "operation_id": operation_id,
                "state": "PREPARED",
                "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
                "target_path": str(Path(target).resolve()),
                "backup_path": str(Path(backup).resolve()) if backup is not None else "",
                "operation_kind": "REPLACE" if backup is not None else "CREATE",
            },
        )
        return journal

    def mark_site_replacement(self, journal: Path, state: str) -> None:
        if state not in {
            "BACKUP_PUBLISHED",
            "TARGET_PUBLISHED",
            "APPLICATION_COMMITTED",
        }:
            raise ValueError("invalid Site Package replacement state")
        payload = json.loads(Path(journal).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("invalid Site Package replacement journal")
        payload["state"] = state
        payload["updated_at_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
        self._write_journal(Path(journal), payload)

    def bind_site_replacement_registry(
        self,
        journal: Path,
        *,
        site_id: str,
        preimage: dict[str, object] | None,
        expected: dict[str, object],
    ) -> None:
        payload = json.loads(Path(journal).read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ValueError("invalid Site Package replacement journal")
        if not _valid_registry_record(expected, site_id):
            raise ValueError("invalid expected Site Registry record")
        if preimage is not None and not _valid_registry_record(preimage, site_id):
            raise ValueError("invalid Site Registry preimage")
        target = Path(str(payload.get("target_path") or ""))
        target_identity = _directory_identity(target)
        payload.update(
            {
                "schema_version": 3,
                "site_id": site_id,
                "registry_preimage": preimage,
                "registry_expected": expected,
                "target_identity": target_identity,
                "updated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )
        self._write_journal(Path(journal), payload)

    def reconcile_site_replacement(self, journal: Path) -> str:
        result = SitePackageStagingRecovery()
        outcome = self._recover_one_replacement(Path(journal), result)
        if result.failures:
            raise ValueError("Site Package replacement recovery failed")
        return outcome

    def promote_persisted_registry_commit(self, journal: Path) -> bool:
        """Bind a post-write registry exception to an explicit commit state.

        ``SiteRegistry.register`` can persist the record and then raise while
        flushing/returning.  The caller may safely promote the journal only
        when the expected registry record and target identity both match.
        Recovery itself still requires the resulting APPLICATION_COMMITTED
        state, so an actual process interruption remains fail-closed.
        """

        path = Path(journal)
        target, _backup, state, payload = self._validated_replacement_paths(path)
        if int(payload.get("schema_version") or 1) != 3:
            return False
        if state != "TARGET_PUBLISHED":
            return state == "APPLICATION_COMMITTED"
        site_id = str(payload.get("site_id") or "")
        if not _registry_record_matches(
            self._registry_record(site_id), payload.get("registry_expected")
        ):
            return False
        if not target.is_dir() or target.is_symlink():
            return False
        expected_identity = payload.get("target_identity")
        if not isinstance(expected_identity, str) or _directory_identity(target) != expected_identity:
            return False
        self.mark_site_replacement(path, "APPLICATION_COMMITTED")
        return True

    @staticmethod
    def finish_site_replacement(journal: Path | None) -> None:
        if journal is not None:
            Path(journal).unlink(missing_ok=True)

    def begin_sync_import(
        self,
        *,
        operation_id: str,
        target: Path,
        recovery: Path,
        package_id: str,
        package_sha256: str,
        base_revision: int,
        raw_only: bool,
        devices_existed: bool,
        tasks_existed: bool,
        metadata_existed: bool,
        audit_path: Path,
        staged_asset_phase: bool = False,
        receipt_site_uuid: str | None = None,
    ) -> Path:
        if staged_asset_phase and (os.name != "posix" or raw_only):
            raise ValueError("durable Site Sync asset phase requires structured POSIX import")
        if receipt_site_uuid is not None and (raw_only or not self._valid_receipt_site_uuid(receipt_site_uuid)):
            raise ValueError("invalid structured sync receipt scope")
        normalized_operation = operation_id.replace("-", "")
        if not _OPERATION_ID_RE.fullmatch(normalized_operation):
            raise ValueError("invalid Site Sync import operation id")
        journal = self.sync_import_journal_dir / f"{normalized_operation}.json"
        target = Path(target).resolve()
        recovery = Path(recovery).resolve()
        audit_path = Path(audit_path).resolve()
        self._validate_sync_import_paths(target, recovery, audit_path)
        self._write_sync_import_journal(
            journal,
            {
                "schema_version": 3 if staged_asset_phase else 2,
                "operation_id": normalized_operation,
                "state": "PREPARING",
                "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
                "target_path": str(target),
                "recovery_path": str(recovery),
                "audit_path": str(audit_path),
                "package_id": str(package_id),
                "package_sha256": str(package_sha256),
                "base_revision": int(base_revision),
                "raw_only": bool(raw_only),
                **({"receipt_site_uuid": receipt_site_uuid} if receipt_site_uuid is not None else {}),
                "devices_existed": bool(devices_existed),
                "tasks_existed": bool(tasks_existed),
                "metadata_existed": bool(metadata_existed),
                "created_paths": [],
            },
        )
        return journal

    def mark_sync_import(
        self,
        journal: Path,
        state: str,
        *,
        applied_revision: int | None = None,
    ) -> None:
        if state not in {"PREPARED", "ASSETS_APPLYING", "APPLYING", "APPLIED"}:
            raise ValueError("invalid Site Sync import state")
        path, payload = self._validated_sync_import_journal(Path(journal))
        del path
        if payload["schema_version"] == 3:
            previous = {
                "PREPARED": "PREPARING", "ASSETS_APPLYING": "PREPARED",
                "APPLYING": "ASSETS_APPLYING", "APPLIED": "APPLYING",
            }
            if payload["state"] != previous[state]:
                raise ValueError("invalid durable Site Sync stage transition")
        elif state == "ASSETS_APPLYING":
            raise ValueError("Site Sync journal version does not support the asset phase")
        payload["state"] = state
        if applied_revision is not None:
            payload["applied_revision"] = int(applied_revision)
        payload["updated_at_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
        self._write_sync_import_journal(Path(journal), payload)

    def record_sync_import_created_path(self, journal: Path, created: Path) -> None:
        target, payload = self._validated_sync_import_journal(Path(journal))
        path = Path(created).resolve()
        try:
            relative = path.relative_to(target).as_posix()
        except ValueError as exc:
            raise ValueError("Site Sync created path escaped target") from exc
        if not relative or relative.startswith("../"):
            raise ValueError("invalid Site Sync created path")
        if (_verified_raw_only_sync_import(payload) or payload["schema_version"] == 3) and is_site_database_relative_path(Path(relative)):
            raise ValueError("Site Sync asset phase cannot register a database path")
        created_paths = payload.get("created_paths")
        if not isinstance(created_paths, list):
            raise ValueError("invalid Site Sync created path journal")
        if relative not in created_paths:
            created_paths.append(relative)
            payload["updated_at_utc"] = datetime.now(UTC).isoformat(
                timespec="seconds"
            )
            self._write_sync_import_journal(Path(journal), payload)

    def record_sync_finalization_evidence(
        self, journal: Path, site_uuid: str, *, audit_bytes: bytes, metadata_bytes: bytes,
    ) -> None:
        """Bind exact authored bytes before publishing the operation's audit."""
        target, payload = self._validated_sync_import_journal(journal)
        if (
            payload["state"] != "APPLYING" or payload.get("raw_only") is not False or payload["created_paths"]
            or payload.get("receipt_site_uuid") != site_uuid
        ):
            raise ValueError("Sync return is outside asset-free finalization scope")
        audit_path = Path(str(payload["audit_path"]))
        if os.path.lexists(audit_path):
            raise ValueError("Sync return audit path already exists")
        if len(audit_bytes) > 256 * 1024:
            raise ValueError("oversized sync finalization evidence")
        metadata_hash, _ = self._sync_final_file(target / "site_meta.json")
        if metadata_hash != hashlib.sha256(metadata_bytes).hexdigest():
            raise ValueError("Sync return metadata changed before audit publication")
        payload["finalization"] = {
            "site_uuid": site_uuid,
            "audit_sha256": hashlib.sha256(audit_bytes).hexdigest(),
            "metadata_sha256": metadata_hash,
        }
        self._write_sync_import_journal(journal, payload)

    @staticmethod
    def _sync_final_file(path: Path) -> tuple[str, dict]:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        attributes = path.lstat()
        if not stat.S_ISREG(attributes.st_mode) or (
            getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("invalid sync finalization evidence file")
        with os.fdopen(os.open(path, flags), "rb") as handle:
            data = handle.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            raise ValueError("oversized sync finalization evidence")
        payload = json.loads(data.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("invalid sync finalization evidence")
        return hashlib.sha256(data).hexdigest(), payload

    def _can_finalize_structured_sync(self, target: Path, payload: dict[str, object]) -> int | None:
        evidence = payload.get("finalization")
        if (
            not isinstance(evidence, dict) or payload.get("raw_only") is not False
            or payload.get("schema_version") not in {2, 3} or payload.get("created_paths") != []
        ):
            return None
        site_uuid = evidence.get("site_uuid")
        if not self._valid_receipt_site_uuid(site_uuid) or payload.get("receipt_site_uuid", site_uuid) != site_uuid:
            return None
        operation_id = str(payload["operation_id"])
        package_sha = str(payload["package_sha256"])
        try:
            audit_hash, audit = self._sync_final_file(Path(str(payload["audit_path"])))
            metadata_hash, metadata = self._sync_final_file(target / "site_meta.json")
            revision = metadata.get("revision")
            result = audit.get("result")
            if (
                audit_hash != evidence.get("audit_sha256") or metadata_hash != evidence.get("metadata_sha256")
                or type(revision) is not int or revision < 1 or revision != audit.get("applied_revision")
                or audit.get("raw_only") is not False or audit.get("format") != "netconsole-site-sync-import"
                or audit.get("package_id") != payload.get("package_id") or audit.get("package_sha256") != package_sha
                or audit.get("site_uuid") != site_uuid or audit.get("base_revision") != payload.get("base_revision")
                or str(audit.get("import_id") or "").replace("-", "") != operation_id
                or not isinstance(result, dict) or result.get("import_id") != audit.get("import_id")
            ):
                return None
            for role in ("devices", "tasks"):
                database = target / "db" / (role + ".db")
                _check_lightweight_path(database, target)
                with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
                    row = connection.execute(
                        "SELECT role FROM netconsole_sync_commit_receipt "
                        "WHERE operation_id=? AND package_sha256=? AND site_uuid=?",
                        (operation_id, package_sha, site_uuid),
                    ).fetchone()
                    if row != (role,):
                        return None
        except (OSError, ValueError, UnicodeError, sqlite3.Error):
            return None
        return revision

    @staticmethod
    def _valid_receipt_site_uuid(value: object) -> bool:
        if not isinstance(value, str):
            return False
        try:
            # Site packages historically use a site- namespace prefix.
            literal = value.removeprefix('site-')
            identity = uuid.UUID(literal)
            return literal in {identity.hex, str(identity)}
        except ValueError:
            return False

    def _pending_receipt_stage(self, target: Path, payload: dict[str, object]) -> str:
        site_uuid = payload.get("receipt_site_uuid")
        if not self._valid_receipt_site_uuid(site_uuid) or payload.get("raw_only") is not False:
            return "UNKNOWN"
        matched = []
        for role in ("devices", "tasks"):
            database = target / "db" / (role + ".db")
            try:
                _check_lightweight_path(database, target)
                with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
                    exists = connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='netconsole_sync_commit_receipt'"
                    ).fetchone()
                    row = connection.execute(
                        "SELECT package_sha256, site_uuid, role FROM netconsole_sync_commit_receipt WHERE operation_id=?",
                        (payload["operation_id"],),
                    ).fetchone() if exists is not None else None
            except (OSError, ValueError, sqlite3.Error):
                return "UNKNOWN"
            if row is not None and row != (payload["package_sha256"], site_uuid, role):
                return "UNKNOWN"
            matched.append(row is not None)
        if matched == [True, True]:
            return "DATABASES_CONFIRMED_FINALIZATION_UNCONFIRMED"
        if matched == [True, False]:
            return "DEVICES_CONFIRMED_TASKS_UNCONFIRMED"
        if matched == [False, True]:
            # The importer writes devices first. This is evidence of a task
            # commit, not proof that device changes were never committed.
            return "TASKS_CONFIRMED_DEVICES_UNCONFIRMED"
        return "UNKNOWN"

    def _pending_structured_sync_journals(self, site: Path) -> Iterator[dict[str, object]]:
        for journal in self.sync_import_journal_dir.glob("*.json"):
            try:
                owner, payload = self._validated_sync_import_journal(journal)
            except (OSError, ValueError, UnicodeError):
                # Unvalidated metadata is not an authority over any site.
                continue
            if owner == site and _unknown_sync_database_outcome(payload):
                yield payload

    def pending_structured_sync_stage(self, target: Path) -> str | None:
        """After package/site leases; absence of a receipt is not proof of non-commit."""
        site = target.resolve()
        pending_operations = self._pending_structured_sync_journals(site)
        pending = next(pending_operations, None)
        if pending is None:
            return None
        if next(pending_operations, None) is not None:
            return "UNKNOWN"
        return self._pending_receipt_stage(site, pending)

    def has_pending_structured_sync_import(self, target: Path) -> bool:
        """Read-only preview hint; not a write admission or recovery decision."""
        return next(self._pending_structured_sync_journals(target.resolve()), None) is not None

    def reconcile_sync_import(self, journal: Path, *, before_database: bool = False) -> str:
        result = SitePackageStagingRecovery()
        outcome = self._recover_one_sync_import(Path(journal), result, before_database=before_database)
        if result.failures:
            raise ValueError("Site Sync import recovery failed")
        return outcome

    @staticmethod
    def finish_sync_import(journal: Path | None) -> None:
        if journal is not None:
            Path(journal).unlink(missing_ok=True)

    def _write_publish_journal(
        self,
        *,
        operation_id: str,
        staging: Path,
        destination: Path,
    ) -> Path:
        journal = self.journal_dir / f"{operation_id}.json"
        payload = {
            "schema_version": 1,
            "operation_id": operation_id,
            "pid": os.getpid(),
            "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "staging_path": str(staging),
            "destination_path": str(destination),
        }
        self._write_journal(journal, payload)
        return journal

    @staticmethod
    def _write_sync_import_journal(journal: Path, payload: dict[str, object]) -> None:
        SitePackageStagingLifecycle._write_journal(journal, payload)
        if payload["schema_version"] == 3:
            for directory in (journal.parent, journal.parent.parent):
                fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)

    @staticmethod
    def _write_journal(journal: Path, payload: dict[str, object]) -> None:
        journal.parent.mkdir(parents=True, exist_ok=True)
        temporary = journal.with_name(f".{journal.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, journal)
        finally:
            temporary.unlink(missing_ok=True)

    def _recover_internal_staging(
        self, result: SitePackageStagingRecovery
    ) -> None:
        root = self.paths.temp_dir
        if not root.is_dir():
            return
        for child in root.iterdir():
            if child.name.startswith(_INTERNAL_STAGING_PREFIXES):
                if self._remove_internal_entry(child, root, result):
                    result.removed_internal_entries += 1
        import_root = root / _IMPORT_STAGING_DIR_NAME
        if import_root.is_dir() and not import_root.is_symlink():
            for child in import_root.iterdir():
                if self._remove_internal_entry(child, import_root, result):
                    result.removed_internal_entries += 1
            try:
                import_root.rmdir()
            except OSError:
                pass

    @staticmethod
    def _remove_internal_entry(
        path: Path,
        root: Path,
        result: SitePackageStagingRecovery,
    ) -> bool:
        try:
            if path.parent.resolve() != root.resolve():
                raise ValueError("staging entry escaped its owner directory")
            if path.is_symlink() or path.is_file():
                path.unlink(missing_ok=True)
            elif path.is_dir():
                shutil.rmtree(path)
            else:
                return False
            return True
        except (OSError, ValueError) as exc:
            result.failures.append(
                {"path": str(path), "error": exc.__class__.__name__}
            )
            return False

    def _recover_publish_journals(
        self, result: SitePackageStagingRecovery
    ) -> None:
        if not self.journal_dir.is_dir():
            return
        for journal in sorted(self.journal_dir.glob("*.json")):
            try:
                staging = _validated_publish_staging(journal)
                if staging.is_dir() and not staging.is_symlink():
                    raise ValueError("publish staging must not be a directory")
                if staging.exists() or staging.is_symlink():
                    staging.unlink()
                    result.removed_publish_files += 1
                journal.unlink()
                result.removed_journals += 1
            except (OSError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
                result.failures.append(
                    {"path": str(journal), "error": exc.__class__.__name__}
                )
        try:
            self.journal_dir.rmdir()
        except OSError:
            pass

    def _recover_replacement_journals(
        self, result: SitePackageStagingRecovery
    ) -> None:
        if not self.replacement_journal_dir.is_dir():
            return
        for journal in sorted(self.replacement_journal_dir.glob("*.json")):
            try:
                self._recover_one_replacement(journal, result)
            except (OSError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
                result.failures.append(
                    {"path": str(journal), "error": exc.__class__.__name__}
                )
        try:
            self.replacement_journal_dir.rmdir()
        except OSError:
            pass

    def _recover_sync_import_journals(
        self, result: SitePackageStagingRecovery
    ) -> None:
        if not self.sync_import_journal_dir.is_dir():
            return
        for journal in sorted(self.sync_import_journal_dir.glob("*.json")):
            try:
                self._recover_one_sync_import(journal, result)
            except (OSError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
                result.failures.append(
                    {"path": str(journal), "error": exc.__class__.__name__}
                )
        try:
            self.sync_import_journal_dir.rmdir()
        except OSError:
            pass

    def _recover_one_sync_import(
        self,
        journal: Path,
        result: SitePackageStagingRecovery,
        *,
        before_database: bool = False,
    ) -> str:
        target, payload = self._validated_sync_import_journal(journal)
        recovery = Path(str(payload["recovery_path"])).resolve()
        audit_path = Path(str(payload["audit_path"])).resolve()
        state = str(payload.get("state") or "")
        if _unknown_sync_database_outcome(payload, before_database=before_database):
            # An independent writer may have committed after our snapshot.
            # Preserve the whole evidence set without replacing either live database.
            revision = self._can_finalize_structured_sync(target, payload)
            if revision is None:
                result.pending_sync_imports += 1
                return "PENDING_REVIEW"
            self.mark_sync_import(journal, "APPLIED", applied_revision=revision)
            payload["applied_revision"] = revision
            state = "APPLIED"
        # Only the live importer can attest that a failed intent update or
        # rejected pre-write check never made database changes. Startup must
        # treat APPLYING as potentially written.
        assets_only = state == "ASSETS_APPLYING" or (
            before_database and payload["schema_version"] in {2, 3} and state == "APPLYING"
        )
        if state == "APPLIED":
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            metadata_path = target / "site_meta.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            applied_revision = int(payload.get("applied_revision") or 0)
            if (
                not isinstance(audit, dict)
                or not isinstance(metadata, dict)
                or str(audit.get("package_id") or "")
                != str(payload.get("package_id") or "")
                or str(audit.get("package_sha256") or "")
                != str(payload.get("package_sha256") or "")
                or int(audit.get("applied_revision") or 0)
                != applied_revision
                or int(metadata.get("revision") or 0) != applied_revision
            ):
                raise ValueError(
                    "Site Sync committed audit or target revision does not match journal"
                )
            result.completed_sync_imports += 1
            outcome = "COMMITTED"
        else:
            if state == "APPLYING" or assets_only:
                self._verify_sync_non_database_assets(target, payload)
                if not assets_only:
                    metadata_backup = recovery / "site_meta.json"
                    metadata_target = target / "site_meta.json"
                    if bool(payload.get("metadata_existed")):
                        if not metadata_backup.is_file():
                            raise ValueError("Site Sync metadata rollback snapshot is missing")
                        shutil.copy2(metadata_backup, metadata_target)
                    else:
                        metadata_target.unlink(missing_ok=True)
                created_paths = payload.get("created_paths")
                if not isinstance(created_paths, list):
                    raise ValueError("invalid Site Sync created paths")
                for relative_text in reversed(created_paths):
                    relative = Path(str(relative_text))
                    if (
                        not relative.parts
                        or relative.is_absolute()
                        or ".." in relative.parts
                    ):
                        raise ValueError("invalid Site Sync created path")
                    created = (target / relative).resolve()
                    try:
                        created.relative_to(target)
                    except ValueError as exc:
                        raise ValueError("Site Sync created path escaped target") from exc
                    _remove_sync_created_path(created, target)
                if not assets_only:
                    audit_path.unlink(missing_ok=True)
                result.restored_sync_imports += 1
            if recovery.exists():
                if recovery.is_symlink() or not recovery.is_dir():
                    raise ValueError("Site Sync recovery snapshot is not a directory")
                _remove_directory_with_retry(recovery)
            outcome = "ROLLED_BACK"
        journal.unlink()
        result.removed_journals += 1
        return outcome

    @staticmethod
    def _verify_sync_non_database_assets(target: Path, payload: dict[str, object]) -> None:
        created_paths = payload.get("created_paths")
        if not isinstance(created_paths, list):
            raise ValueError("invalid Site Sync created paths")
        for relative in created_paths:
            if not isinstance(relative, str):
                raise ValueError("invalid Site Sync created path")
            path = Path(relative)
            if not path.parts or path.is_absolute() or ".." in path.parts:
                raise ValueError("invalid Site Sync created path")
            actual = (target / path).resolve().relative_to(target)
            if is_site_database_relative_path(path) or is_site_database_relative_path(actual):
                raise ValueError("Site Sync asset journal includes a database path")

    def _validated_sync_import_journal(
        self, journal: Path
    ) -> tuple[Path, dict[str, object]]:
        payload = json.loads(Path(journal).read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or type(payload.get("schema_version")) is not int or payload["schema_version"] not in {1, 2, 3}:
            raise ValueError("invalid Site Sync import journal")
        if (
            (payload["schema_version"] == 2 and type(payload.get("raw_only")) is not bool)
            or (payload["schema_version"] == 3 and payload.get("raw_only") is not False)
        ):
            raise ValueError("invalid Site Sync import mode")
        operation_id = str(payload.get("operation_id") or "")
        if not _OPERATION_ID_RE.fullmatch(operation_id):
            raise ValueError("invalid Site Sync import operation id")
        if Path(journal).name != f"{operation_id}.json":
            raise ValueError("Site Sync journal name does not match operation id")
        allowed_states = {"PREPARING", "PREPARED", "APPLYING", "APPLIED"}
        if payload["schema_version"] == 3:
            allowed_states.add("ASSETS_APPLYING")
        if str(payload.get("state") or "") not in allowed_states:
            raise ValueError("invalid Site Sync import state")
        package_sha256 = str(payload.get("package_sha256") or "")
        if not re.fullmatch(r"[0-9a-f]{64}", package_sha256):
            raise ValueError("invalid Site Sync package identity")
        target = Path(str(payload.get("target_path") or "")).resolve()
        recovery = Path(str(payload.get("recovery_path") or "")).resolve()
        audit_path = Path(str(payload.get("audit_path") or "")).resolve()
        self._validate_sync_import_paths(target, recovery, audit_path)
        return target, payload

    def _validate_sync_import_paths(
        self,
        target: Path,
        recovery: Path,
        audit_path: Path,
    ) -> None:
        sites_root = self.paths.sites_dir.resolve()
        if target.parent != sites_root or target == sites_root:
            raise ValueError("Site Sync target is outside sites root")
        backup_root = (target / "files" / "backups").resolve()
        if recovery.parent != backup_root or not re.fullmatch(
            r"sync-import-[0-9a-f-]{36}", recovery.name
        ):
            raise ValueError("Site Sync recovery path is outside its owner")
        imports_root = (target / "sync" / "imports").resolve()
        if audit_path.parent != imports_root or audit_path.suffix.casefold() != ".json":
            raise ValueError("Site Sync audit path is outside its owner")

    def _recover_one_replacement(
        self,
        journal: Path,
        result: SitePackageStagingRecovery,
    ) -> str:
        target, backup, state, payload = self._validated_replacement_paths(journal)
        schema_version = int(payload.get("schema_version") or 1)
        registry_committed = False
        registry_preimage = False
        if schema_version in {2, 3}:
            site_id = str(payload["site_id"])
            current = self._registry_record(site_id)
            registry_committed = _registry_record_matches(
                current, payload.get("registry_expected")
            )
            registry_preimage = _registry_record_matches(
                current, payload.get("registry_preimage")
            )
            if not registry_committed and not registry_preimage:
                raise ValueError("Site Registry no longer matches replacement journal")

        if schema_version in {1, 2}:
            # Legacy journals have no cryptographic target binding.  They may
            # still be rolled back, but a journal state alone cannot retain a
            # published target after restart.
            committed = False
        else:
            target_identity = payload.get("target_identity")
            actual_identity = (
                _directory_identity(target)
                if target.is_dir() and not target.is_symlink()
                else ""
            )
            committed = bool(
                state == "APPLICATION_COMMITTED"
                and registry_committed
                and isinstance(target_identity, str)
                and target_identity == actual_identity
            )
        if committed and target.exists():
            result.completed_site_imports += 1
            outcome = "COMMITTED"
        else:
            if schema_version in {2, 3} and registry_committed:
                self._restore_registry_preimage(payload)
            if backup is not None and backup.exists():
                if target.exists():
                    shutil.rmtree(target)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(backup, target)
                result.restored_site_imports += 1
            elif backup is None and target.exists():
                shutil.rmtree(target)
                result.restored_site_imports += 1
            elif state == "PREPARED":
                pass
            else:
                raise ValueError("site replacement has neither target nor backup")
            outcome = "ROLLED_BACK"
        journal.unlink()
        result.removed_journals += 1
        return outcome

    def _validated_replacement_paths(
        self, journal: Path
    ) -> tuple[Path, Path | None, str, dict[str, object]]:
        payload = json.loads(journal.read_text(encoding="utf-8"))
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") not in {1, 2, 3}
        ):
            raise ValueError("invalid Site Package replacement journal")
        operation_id = str(payload.get("operation_id") or "")
        if not _OPERATION_ID_RE.fullmatch(operation_id):
            raise ValueError("invalid Site Package replacement operation id")
        if journal.name != f"{operation_id}.json":
            raise ValueError("replacement journal name does not match operation id")
        state = str(payload.get("state") or "")
        if state not in {
            "PREPARED",
            "BACKUP_PUBLISHED",
            "TARGET_PUBLISHED",
            "APPLICATION_COMMITTED",
        }:
            raise ValueError("invalid Site Package replacement state")
        target = Path(str(payload.get("target_path") or ""))
        backup_text = str(payload.get("backup_path") or "")
        backup = Path(backup_text) if backup_text else None
        operation_kind = str(payload.get("operation_kind") or "REPLACE")
        if operation_kind not in {"CREATE", "REPLACE"}:
            raise ValueError("invalid Site Package replacement operation kind")
        if not target.is_absolute() or (
            backup is not None and not backup.is_absolute()
        ):
            raise ValueError("Site Package replacement paths must be absolute")
        if (operation_kind == "CREATE") != (backup is None):
            raise ValueError("Site Package replacement operation does not match backup")
        sites_root = self.paths.sites_dir.resolve()
        archive_root = self.paths.archive_dir.resolve()
        if target.resolve().parent != sites_root:
            raise ValueError("Site Package replacement target is outside sites root")
        if backup is not None:
            if backup.resolve().parent != archive_root:
                raise ValueError("Site Package replacement backup is outside archive root")
            expected_prefix = f"site-import-{target.name}-"
            if not backup.name.startswith(expected_prefix):
                raise ValueError("Site Package replacement backup name is invalid")
        if payload.get("schema_version") in {2, 3}:
            site_id = str(payload.get("site_id") or "")
            expected = payload.get("registry_expected")
            preimage = payload.get("registry_preimage")
            if not _valid_registry_record(expected, site_id):
                raise ValueError("invalid expected Site Registry record")
            if preimage is not None and not _valid_registry_record(preimage, site_id):
                raise ValueError("invalid Site Registry preimage")
            if payload.get("schema_version") == 3:
                identity = payload.get("target_identity")
                if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{64}", identity):
                    raise ValueError("invalid Site Package target identity")
        return target, backup, state, payload

    def _registry_record(self, site_id: str) -> dict[str, object] | None:
        registry = self.paths.config_dir / "site_registry.json"
        if not registry.is_file():
            return None
        payload = json.loads(registry.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("invalid Site Registry")
        matches = [
            item
            for item in payload.get("sites", [])
            if isinstance(item, dict) and str(item.get("site_id") or "") == site_id
        ]
        if len(matches) > 1:
            raise ValueError("duplicate Site Registry record")
        return dict(matches[0]) if matches else None

    def _restore_registry_preimage(self, journal: dict[str, object]) -> None:
        site_id = str(journal["site_id"])
        registry = self.paths.config_dir / "site_registry.json"
        payload: dict[str, object]
        if registry.is_file():
            loaded = json.loads(registry.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("invalid Site Registry")
            payload = loaded
        else:
            payload = {"schema_version": 2, "sites": []}
        current = self._registry_record(site_id)
        if not _registry_record_matches(current, journal.get("registry_expected")):
            raise ValueError("Site Registry changed before rollback")
        retained = [
            item
            for item in payload.get("sites", [])
            if not isinstance(item, dict)
            or str(item.get("site_id") or "") != site_id
        ]
        preimage = journal.get("registry_preimage")
        if isinstance(preimage, dict):
            retained.append(preimage)
        payload["schema_version"] = max(2, int(payload.get("schema_version") or 1))
        payload["updated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        payload["sites"] = retained
        self._write_journal(registry, payload)


def _valid_registry_record(value: object, site_id: str) -> bool:
    if not isinstance(value, dict) or not site_id:
        return False
    if str(value.get("site_id") or "") != site_id:
        return False
    relative = Path(str(value.get("relative_path") or ""))
    return (
        bool(relative.parts)
        and not relative.is_absolute()
        and ".." not in relative.parts
    )


def _registry_record_matches(actual: object, expected: object) -> bool:
    if actual is None or expected is None:
        return actual is expected
    if not isinstance(actual, dict) or not isinstance(expected, dict):
        return False
    return all(actual.get(key) == value for key, value in expected.items())


def _directory_identity(path: Path) -> str:
    """Return a deterministic identity for the published site tree."""

    root = Path(path).resolve()
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Site Package target identity requires a real directory")
    digest = hashlib.sha256()
    for child in sorted(root.rglob("*"), key=lambda value: value.relative_to(root).as_posix()):
        if child.is_symlink() or not child.is_file():
            continue
        relative = child.relative_to(root).as_posix()
        file_digest = hashlib.sha256()
        with child.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                file_digest.update(chunk)
        marker = f"{relative}\0{child.stat().st_size}\0{file_digest.hexdigest()}\n".encode("utf-8")
        digest.update(marker)
    return digest.hexdigest()


def _file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _check_lightweight_path(path: Path, root: Path) -> None:
    for candidate in (path, *path.parents):
        if candidate == root.parent:
            return
        try:
            attributes = candidate.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(attributes.st_mode)
                or getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("lightweight transaction path uses a reparse point")
        if candidate == path and not stat.S_ISREG(attributes.st_mode):
            raise ValueError("lightweight transaction path must be a regular file")
    raise ValueError("lightweight transaction path escaped sites root")


def _remove_sync_created_path(path: Path, target_root: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.exists():
        raise ValueError("Site Sync created path is not a regular file")
    parent = path.parent
    while parent != target_root and parent.is_relative_to(target_root):
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def _replace_with_retry(source: Path, destination: Path) -> None:
    last_error: OSError | None = None
    for _attempt in range(20):
        try:
            os.replace(source, destination)
            return
        except (OSError, PermissionError) as exc:
            last_error = exc
            time.sleep(0.05)
    raise PermissionError(f"unable to replace {destination.name}") from last_error


def _remove_directory_with_retry(path: Path) -> None:
    last_error: OSError | None = None
    for _attempt in range(20):
        if not path.exists():
            return
        try:
            shutil.rmtree(path)
        except (OSError, PermissionError) as exc:
            last_error = exc
        if not path.exists():
            return
        time.sleep(0.05)
    raise PermissionError(f"unable to remove {path.name}") from last_error


def _validated_publish_staging(journal: Path) -> Path:
    payload = json.loads(journal.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ValueError("invalid Site Package staging journal")
    operation_id = str(payload.get("operation_id") or "")
    if not _OPERATION_ID_RE.fullmatch(operation_id):
        raise ValueError("invalid Site Package staging operation id")
    if journal.name != f"{operation_id}.json":
        raise ValueError("journal name does not match operation id")
    staging = Path(str(payload.get("staging_path") or ""))
    destination = Path(str(payload.get("destination_path") or ""))
    if not staging.is_absolute() or not destination.is_absolute():
        raise ValueError("Site Package staging paths must be absolute")
    if staging.parent.resolve() != destination.parent.resolve():
        raise ValueError("Site Package staging parent does not match destination")
    expected_name = f".{destination.name}.{operation_id}.tmp"
    if staging.name != expected_name:
        raise ValueError("Site Package staging name does not match destination")
    return staging
