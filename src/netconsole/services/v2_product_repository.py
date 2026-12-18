"""Product-facing, site-pinned read access to the opt-in isolated V2 authorities."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import DataEnvironmentMode, RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_identity_contract import ObservationKey
from netconsole.repositories.v2_shadow import Shadow


class RepositoryUnavailable(RuntimeError):
    """A configured authority no longer passes its read guards."""


@dataclass(frozen=True)
class ProductRepositoryReader:
    shadow: Shadow

    @property
    def site(self) -> str:
        return self.shadow.site

    def domains(self) -> dict:
        try:
            versions = self.shadow.domain_versions()
        except (ValueError, OSError, sqlite3.Error) as exc:
            raise RepositoryUnavailable("V2 repository is unavailable") from exc
        return {
            "site_id": self.site,
            "access": "isolated_read_only",
            "domains": versions,
        }

    def observation(self, key: ObservationKey) -> dict | None:
        try:
            row = self.shadow.locate(key)
        except (ValueError, OSError, sqlite3.Error) as exc:
            raise RepositoryUnavailable("V2 catalog is unavailable") from exc
        if row is None:
            return None
        return {
            "site_id": key.stream.site_id,
            "source_id": key.stream.source_id,
            "session_id": key.stream.session_id,
            "generation_id": key.stream.generation_id,
            "sequence": key.sequence,
            "raw_sha256": row[0],
            "byte_length": row[1],
            "capture_format": row[2],
            "source_profile": row[3],
            "target_role": row[4],
        }


def product_reader_from_environment(
    mode: RuntimeMode, paths: PathResolver
) -> ProductRepositoryReader | None:
    """Reject a partial or unsafe opt-in before product startup/recovery can write anything."""
    root = os.environ.get("NETCONSOLE_V2_REPOSITORY_ROOT")
    site = os.environ.get("NETCONSOLE_V2_SITE_UUID")
    profile = os.environ.get("NETCONSOLE_V2_REPOSITORY_PROFILE")
    if root is None and site is None and profile is None:
        return None
    active = os.environ.get("NETCONSOLE_DATA_ROOT")
    profiles = {"base", "foundation", "legacy_history", "foundation+legacy_history"}
    if (
        not root
        or not site
        or (profile is not None and profile not in profiles)
        or not active
        or mode is not RuntimeMode.TEST
        or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise ValueError(
            "V2 repository requires an explicit isolated TEST configuration"
        )
    run_base = safe_path(
        repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
    )
    active_root = safe_path(Path(active))
    if (
        not Path(active).is_absolute()
        or active_root != paths.data_root
        or not active_root.is_relative_to(run_base)
        or len(active_root.relative_to(run_base).parts) < 3
        or paths.data_environment.mode is not DataEnvironmentMode.TEST
        or not paths.runtime_root.is_relative_to(active_root)
    ):
        raise ValueError("V2 product runtime requires an isolated active TEST DataRoot")
    variants = (profile or "base").split("+")
    reader = ProductRepositoryReader(
        Shadow(
            Path(root),
            site,
            foundation="foundation" in variants,
            legacy_history="legacy_history" in variants,
        )
    )
    reader.domains()
    return reader
