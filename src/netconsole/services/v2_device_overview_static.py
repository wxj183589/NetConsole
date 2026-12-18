"""Isolated V2 Static authority for published display fields of the existing device overview."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import validate_site_name
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_identity_contract import DeviceKey, LocalDeviceBinding, _uuid
from netconsole.models.device import Device
from netconsole.models.device_detail import AttestedDisplayFields
from netconsole.repositories.v2_shadow_foundation import FoundationExchange
from netconsole.services.site_storage import (
    SiteRegistryRepository,
    SiteStorageError,
    validate_site_id,
)
from netconsole.services.v2_product_repository import ProductRepositoryReader


class OverviewStaticConflict(RuntimeError):
    """No fully matched enrolled authority for the current site or device."""


class OverviewStaticUnavailable(RuntimeError):
    """The selected TEST authority cannot be read safely."""


_ENV = tuple(
    "NETCONSOLE_V2_STATIC_OVERVIEW_" + suffix
    for suffix in (
        "PRODUCT_SITE",
        "DIRECTORY",
        "AUTHORITY_UUID",
        "INCARNATION_UUID",
    )
)


def _isolated() -> bool:
    return (
        runtime_mode() is RuntimeMode.TEST
        and os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") == "0"
        and os.environ.get("NETCONSOLE_COLLECTION_MODE") == "disabled"
        and os.environ.get("NETCONSOLE_DEV_REAL_DATA") != "1"
    )


def _private_file(path: Path, *, optional: bool = False) -> Path:
    path = safe_path(path)
    try:
        info = path.stat()
    except FileNotFoundError:
        if optional:
            return path
        raise
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("non-private TEST overview input")
    return path


@dataclass(frozen=True, slots=True)
class DeviceOverviewStatic:
    paths: PathResolver
    foundation: FoundationExchange
    product_site: str
    directory: str
    authority: str
    incarnation: str
    include_location: bool

    def require_active_scope(self) -> None:
        try:
            active = Path(os.environ["NETCONSOLE_DATA_ROOT"])
            if (
                not _isolated()
                or not active.is_absolute()
                or safe_path(active) != self.paths.data_root
            ):
                raise ValueError("inactive isolated TEST configuration")
            config = json.loads(
                _private_file(self.paths.app_config_path).read_text(encoding="utf-8")
            )
            if type(config) is not dict:
                raise ValueError("invalid active site selection")
            if (
                config.get("active_site_id") != self.product_site
                or config.get("current_site") != self.directory
            ):
                raise OverviewStaticConflict(
                    "active product site differs from enrollment"
                )
            db = self.paths.site_db_path(self.directory)
            for path in (db, self.paths.site_tasks_db_path(self.directory)):
                _private_file(path)
                for suffix in ("-wal", "-shm", "-journal"):
                    _private_file(Path(str(path) + suffix), optional=True)
            registry = SiteRegistryRepository(self.paths)
            _private_file(registry.path)
            record = next(
                (
                    item
                    for item in registry.persisted_records()
                    if item.site_id == self.product_site
                ),
                None,
            )
            if record is None or record.root_path != db.parent.parent:
                raise OverviewStaticConflict(
                    "persisted product site alias differs from enrollment"
                )
        except (KeyError, OSError, ValueError, SiteStorageError) as exc:
            raise OverviewStaticUnavailable(
                "isolated device overview scope unavailable"
            ) from exc

    def display_for(self, device: Device) -> AttestedDisplayFields:
        try:
            binding = LocalDeviceBinding(
                self.authority,
                device.id,
                DeviceKey(self.foundation.shadow.site, device.device_uuid),
                self.incarnation,
                "static",
            )
        except ValueError as exc:
            raise OverviewStaticConflict(
                "device has no canonical enrolled identity"
            ) from exc
        try:
            fields = self.foundation.attested_display_fields(
                binding, include_location=self.include_location
            )
        except (AttributeError, OSError, TypeError, ValueError, sqlite3.Error) as exc:
            raise OverviewStaticUnavailable(
                "V2 Static overview authority unavailable"
            ) from exc
        if fields is None:
            raise OverviewStaticConflict("unattested enrolled display fields")
        name = fields.get("name")
        if (
            type(name) is not str
            or not 1 <= len(name) <= 120
            or name.strip() != name
            or any(ord(character) < 32 or ord(character) == 127 for character in name)
        ):
            raise OverviewStaticConflict(
                "bound V2 Static owner did not attest a valid name"
            )
        labels: AttestedDisplayFields = {"name": name}
        if self.include_location:
            # Repository requires explicit presence in both baseline and current.
            location = fields["location"]
            if location is not None and (
                type(location) is not str
                or not 1 <= len(location) <= 512
                or location.strip() != location
                or not location.isprintable()
            ):
                raise OverviewStaticConflict("invalid attested location")
            labels["location"] = location
        return labels


def device_overview_static_from_environment(
    paths: PathResolver, reader: ProductRepositoryReader | None
):
    site, directory, authority, incarnation = (os.environ.get(key) for key in _ENV)
    scope = os.environ.get("NETCONSOLE_V2_STATIC_OVERVIEW_LOCATION")
    if scope not in (None, "1"):
        raise ValueError("invalid V2 Static overview location enrollment")
    if site is directory is authority is incarnation is scope is None:
        return None
    if not (
        site
        and directory
        and authority
        and incarnation
        and reader
        and reader.shadow.foundation
        and _isolated()
    ):
        raise ValueError(
            "device overview requires all Static enrollment pins and disabled TEST collection"
        )
    if validate_site_id(site) != site or validate_site_name(directory) != directory:
        raise ValueError("exact product site and directory required")
    _uuid(authority)
    _uuid(incarnation)
    return DeviceOverviewStatic(
        paths,
        FoundationExchange(reader.shadow),
        site,
        directory,
        authority,
        incarnation,
        scope == "1",
    )
