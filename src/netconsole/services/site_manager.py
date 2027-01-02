from __future__ import annotations

import json
import os
import sqlite3
import uuid
from collections.abc import Callable
from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path

from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import persistent_storage
from netconsole.core.site_identity import (
    DEFAULT_SITE,
    load_site_metadata,
    save_site_metadata,
    validate_site_name,
)


@dataclass(frozen=True)
class Site:
    name: str
    root_path: Path
    database_path: Path
    display_name: str = ""
    line_name: str = ""
    system_type: str = ""
    network_domain: str = "default"
    remark: str = ""
    schema_version: int = 1


class SiteManager:
    def __init__(self, paths: PathResolver) -> None:
        self.paths = paths

    def ensure_demo_site(self) -> Site:
        return self.init_site_database(DEFAULT_SITE, with_demo_data=True)

    def ensure_default_site(self) -> Site:
        return self.ensure_demo_site()

    def ensure_site(self, site_name: str) -> Site:
        return self.init_site_database(site_name, with_demo_data=(site_name == DEFAULT_SITE))

    def create_site(
        self,
        site_name: str,
        *,
        line_name: str = "",
        system_type: str = "",
        network_domain: str = "default",
        display_name: str = "",
        remark: str = "",
        mesh_analysis_params: dict[str, object] | None = None,
    ) -> Site:
        site_name = self.validate_site_name(site_name)
        if site_name in self.list_sites():
            raise ValueError(f"Site already exists: {site_name}")
        self.init_site_database(site_name, with_demo_data=False)
        self.save_site_metadata(
            site_name,
            {
                "display_name": display_name or site_name,
                "line_name": line_name,
                "system_type": system_type,
                "network_domain": network_domain or "default",
                "remark": remark,
                "mesh_analysis_params": mesh_analysis_params,
            },
        )
        self.switch_site(site_name)
        return self.ensure_site(site_name)

    def list_sites(self) -> list[str]:
        self.paths.sites_dir.mkdir(parents=True, exist_ok=True)
        sites = [path.name for path in self.paths.sites_dir.iterdir() if path.is_dir()]
        return sorted(sites, key=lambda name: (name != DEFAULT_SITE, name.casefold()))

    def switch_site(self, site_name: str, *, site_id: str = "") -> Site:
        site_name = self.validate_site_name(site_name)
        if site_name == DEFAULT_SITE:
            self.ensure_demo_site()
        if site_name not in self.list_sites():
            raise ValueError(f"Site does not exist: {site_name}")
        site = self.init_site_database(site_name, with_demo_data=(site_name == DEFAULT_SITE))
        self.set_current_site_reference(site_name, site_id=site_id)
        return site

    def trackside_publication_scope(self) -> tuple[str, str, str]:
        """Read the physical site, stable identity, and transition token together."""
        config = self._load_config()
        return tuple(str(config.get(key) or "") for key in (
            "current_site", "active_site_id", "trackside_site_activation",
        ))

    def active_pointer_lock(self):
        # Outer lifecycle locks -> this pointer lock -> outgoing database.
        # Trackside workers read the atomic pointer without taking this lock.
        return interprocess_file_lock(self.paths.runtime_dir / "locks" / "site-pointer.lock")

    def set_current_site_reference(self, site_name: str, *, site_id: str = "") -> None:
        """Persist the physical compatibility pointer and its stable ID together."""
        with self.active_pointer_lock():
            self._set_current_site_reference(site_name, site_id=site_id)

    def recover_current_site_reference(self, site_name: str, *, site_id: str) -> None:
        """Switch at authorized cold startup after validating the registered target."""
        with self.active_pointer_lock():
            self._set_current_site_reference(site_name, site_id=site_id, allow_unreadable_outgoing=True)

    def _set_current_site_reference(
        self, site_name: str, *, site_id: str, allow_unreadable_outgoing: bool = False,
    ) -> None:
        from netconsole.core.database import Database
        from netconsole.repositories.trackside_switch_publication import TracksideSwitchPublicationRepository

        site_name = self.validate_site_name(site_name)
        stable_id = str(site_id or "").strip()

        def save(config: dict[str, object]) -> None:
            if (config.get("current_site"), str(config.get("active_site_id") or "")) != (site_name, stable_id):
                config["trackside_site_activation"] = uuid.uuid4().hex
            config["current_site"] = site_name
            if stable_id:
                config["active_site_id"] = stable_id
            else:
                config.pop("active_site_id", None)
            recent_sites = [site_name]
            for name in config.get("recent_sites", []):
                if isinstance(name, str) and name != site_name and (self.paths.site_dir(name)).is_dir():
                    recent_sites.append(name)
            config["recent_sites"] = recent_sites[:10]
            self._save_config(config)

        config = self._load_config()
        outgoing = config.get("current_site")
        if (
            not isinstance(outgoing, str) or outgoing not in self.list_sites()
            or (outgoing, str(config.get("active_site_id") or "")) == (site_name, stable_id)
        ):
            save(config)
            return
        path = self.paths.site_db_path(outgoing)
        if not path.is_file():
            save(config)
            return
        # Use the same write boundary as the outgoing site's worker. A worker
        # either publishes before the reference changes or observes revocation.
        with ExitStack() as stack:
            try:
                conn = stack.enter_context(closing(Database(path).connect()))
                stack.enter_context(conn)
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.DatabaseError as exc:
                # A non-SQLite outgoing file cannot publish through this DB.
                # Never treat a busy, inaccessible, or partially corrupt DB
                # as equivalent to it, and do not catch publication failures.
                if not allow_unreadable_outgoing or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_NOTADB:
                    raise
                conn = None
            current = self._load_config()
            if (current.get("current_site"), current.get("active_site_id"), current.get("trackside_site_activation")) != (
                outgoing, config.get("active_site_id"), config.get("trackside_site_activation"),
            ):
                raise RuntimeError("Current site changed before the site transition could finish")
            if conn is not None:
                TracksideSwitchPublicationRepository.invalidate_site_in_transaction(conn, outgoing)
            save(current)

    def get_current_site(self, *, before_selection: Callable[[str], None] | None = None) -> str:
        snapshot_site = self._read_only_snapshot_site()
        if snapshot_site:
            if before_selection is not None:
                before_selection(snapshot_site)
            return snapshot_site
        config = self._load_config()
        existing = self.list_sites()
        current_site = config.get("current_site")
        if isinstance(current_site, str) and current_site in existing:
            if before_selection is not None:
                before_selection(current_site)
            return current_site
        with self.active_pointer_lock():
            return self._select_current_site(before_selection)

    def _select_current_site(self, before_selection: Callable[[str], None] | None) -> str:
        # A different process may have published a selection while we waited.
        config = self._load_config()
        existing = self.list_sites()
        current_site = config.get("current_site")
        if isinstance(current_site, str) and current_site in existing:
            if before_selection is not None:
                before_selection(current_site)
            return current_site
        seed_demo = False
        if len(existing) == 1:
            current_site = existing[0]
        elif not existing or not persistent_storage():
            current_site = DEFAULT_SITE
            seed_demo = True
        else:
            raise RuntimeError("当前数据根包含多个局点，但没有有效的当前局点配置")
        if before_selection is not None:
            before_selection(current_site)
        if seed_demo:
            self.ensure_demo_site()
        if current_site == DEFAULT_SITE and not persistent_storage() and not self.paths.site_db_path(DEFAULT_SITE).is_file():
            self.ensure_demo_site()
        config["current_site"] = current_site
        config["recent_sites"] = self._normalize_recent_sites(config.get("recent_sites", []), current_site)
        self._save_config(config)
        return current_site

    def get_current_site_id(self) -> str:
        """Read the optional stable active-site reference without path guessing."""

        if self._read_only_snapshot_site():
            return str(os.environ.get("NETCONSOLE_ACTIVE_SITE_ID") or "").strip()
        value = self._load_config().get("active_site_id")
        return str(value).strip() if isinstance(value, str) else ""

    def _read_only_snapshot_site(self) -> str:
        """Resolve the explicit playback site without changing snapshot config."""

        if not (
            os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
            and os.environ.get("NETCONSOLE_SITE_DATA_MODE", "").strip().casefold() == "read_only"
        ):
            return ""
        preferred = str(os.environ.get("NETCONSOLE_ACTIVE_SITE_ID") or "").strip()
        if not preferred:
            return ""
        direct = self.paths.sites_dir / preferred
        if direct.is_dir() and not direct.is_symlink():
            return preferred
        registry_path = self.paths.config_dir / "site_registry.json"
        try:
            payload = json.loads(registry_path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            return ""
        records = payload.get("sites") if isinstance(payload, dict) else None
        if not isinstance(records, list):
            return ""
        for record in records:
            if not isinstance(record, dict) or str(record.get("site_id") or "").strip() != preferred:
                continue
            relative_path = str(record.get("relative_path") or "").strip()
            if not relative_path:
                return ""
            candidate = (self.paths.data_root / relative_path).resolve()
            try:
                candidate.relative_to(self.paths.sites_dir.resolve())
            except ValueError:
                return ""
            if candidate.is_dir() and not candidate.is_symlink():
                return candidate.name
        return ""

    def validate_site_name(self, site_name: str) -> str:
        return validate_site_name(site_name)

    def ensure_site_dirs(self, site_name: str) -> Path:
        return self.paths.ensure_site_dirs(self.validate_site_name(site_name))

    def init_site_database(self, site_name: str, with_demo_data: bool = False) -> Site:
        from netconsole.core.database import Database
        from netconsole.repositories.device_group_repository import DeviceGroupRepository
        from netconsole.repositories.device_repository import DeviceRepository
        from netconsole.services.demo_data import insert_demo_devices

        site_name = self.validate_site_name(site_name)
        root_path = self.ensure_site_dirs(site_name)
        database = Database(self.paths.site_db_path(site_name))
        first_database = not database.exists()
        database.initialize()
        if first_database and with_demo_data:
            insert_demo_devices(DeviceRepository(database))
        DeviceGroupRepository(database, site_name).ensure_default_groups()
        metadata = self.load_site_metadata(site_name)
        return Site(
            name=site_name,
            root_path=root_path,
            database_path=database.path,
            display_name=str(metadata.get("display_name") or site_name),
            line_name=str(metadata.get("line_name") or ""),
            system_type=str(metadata.get("system_type") or ""),
            network_domain=str(metadata.get("network_domain") or "default"),
            remark=str(metadata.get("remark") or ""),
            schema_version=int(metadata.get("schema_version") or 1),
        )

    def load_site_metadata(self, site_name: str) -> dict[str, object]:
        return load_site_metadata(self.paths, site_name)

    def save_site_metadata(self, site_name: str, metadata: dict[str, object]) -> None:
        save_site_metadata(self.paths, site_name, metadata)

    def ensure_app_config(self) -> dict[str, object]:
        with self.active_pointer_lock():
            current_site = self.get_current_site()
            config = self._load_config()
            normalized = {
                "current_site": current_site,
                "recent_sites": self._normalize_recent_sites(config.get("recent_sites", []), current_site),
            }
            if config.get("current_site") == current_site:
                for key in ("active_site_id", "trackside_site_activation"):
                    value = config.get(key)
                    if isinstance(value, str) and value.strip():
                        normalized[key] = value.strip()
            self._save_config(normalized)
            return normalized

    def _load_config(self) -> dict[str, object]:
        self.paths.config_dir.mkdir(parents=True, exist_ok=True)
        config_path = self.paths.app_config_path
        if not config_path.exists() and self.paths.legacy_app_config_path.is_file():
            config_path = self.paths.legacy_app_config_path
        if not config_path.exists():
            return {}
        try:
            with config_path.open("r", encoding="utf-8") as file:
                data = json.load(file)
        except (json.JSONDecodeError, OSError):
            data = {}
        return data if isinstance(data, dict) else {}

    def _save_config(self, config: dict[str, object]) -> None:
        self.paths.config_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.paths.app_config_path.with_name(f".{self.paths.app_config_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.paths.app_config_path)
        finally:
            temporary.unlink(missing_ok=True)

    def _normalize_recent_sites(self, value: object, current_site: str) -> list[str]:
        recent_sites = [current_site]
        if isinstance(value, list):
            for name in value:
                if isinstance(name, str) and name != current_site and (self.paths.site_dir(name)).is_dir():
                    recent_sites.append(name)
        if DEFAULT_SITE not in recent_sites and self.paths.site_dir(DEFAULT_SITE).is_dir():
            recent_sites.append(DEFAULT_SITE)
        return recent_sites[:10]
