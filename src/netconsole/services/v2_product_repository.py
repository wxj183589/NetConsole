"""Product-facing, site-pinned read access to the opt-in isolated V2 authorities."""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import DataEnvironmentMode, RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_identity_contract import (
    BatchKey,
    ObservationKey,
    StreamKey,
    _num,
    _token,
    _uuid,
)
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.h3c_command_journal import IsolatedH3CJournal
from netconsole.services.v2_raw_response_store import require_isolated_raw_workspace
from netconsole.storage.v2_shadow_switch import GenerationPin
from netconsole.storage.v2_windows_detached_shadow import (
    resolve_windows_test_detached_binding,
    verify_windows_test_detached_migration,
)


class RepositoryUnavailable(RuntimeError):
    """A configured authority no longer passes its read guards."""


@dataclass(frozen=True)
class ProductRepositoryReader:
    shadow: Shadow
    command_workspace: Path | None = None
    command_site: str | None = None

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

    def device_binding(
        self, authority: str, incarnation: str, domain: str, local_id: int
    ) -> dict | None:
        _uuid(authority)
        _uuid(incarnation)
        _token(domain)
        _num(local_id)
        try:
            device = self.shadow.device_id_for_binding(
                authority, incarnation, domain, local_id
            )
        except (ValueError, OSError, sqlite3.Error) as exc:
            raise RepositoryUnavailable("V2 Static unavailable") from exc
        return _binding_result(self.site, authority, incarnation, domain, local_id, device)

    def receipts(self, batch: BatchKey) -> dict | None:
        try:
            stages = self.shadow.batch_receipts(batch)
        except (ValueError, OSError, sqlite3.Error) as exc:
            raise RepositoryUnavailable("V2 Tasks unavailable") from exc
        if not stages:
            return None
        return {
            "site_id": self.site,
            "source_id": batch.stream.source_id,
            "session_id": batch.stream.session_id,
            "generation_id": batch.stream.generation_id,
            "first_sequence": batch.first_sequence,
            "last_sequence": batch.last_sequence,
            "receipts": stages,
        }

    def current_projection(
        self, stream: StreamKey, kind: str, subject: str, parser: str
    ) -> dict | None:
        category = FactKind(kind)
        _uuid(subject)
        _token(parser)
        try:
            row = self.shadow.current_for_stream(stream, category, subject, parser)
            if row is None:
                return None
            key = ObservationKey(stream, row[0])
            if self.shadow.locate(key) is None:
                raise RepositoryUnavailable(
                    "Current projection has no visible catalog evidence"
                )
            fields = json.loads(row[1])
        except (ValueError, OSError, sqlite3.Error) as exc:
            raise RepositoryUnavailable("V2 Dynamic unavailable") from exc
        return {
            "site_id": self.site,
            "source_id": stream.source_id,
            "session_id": stream.session_id,
            "generation_id": stream.generation_id,
            "observed_sequence": row[0],
            "kind": kind,
            "subject": subject,
            "parser_version": parser,
            "fields": fields,
        }

    def command_evidence(
        self, site: str, session: str, device: str, sequence: int
    ) -> dict | None:
        # Product legacy keys are explicitly separate from all V2 site/stream UUIDs.
        if self.command_site != site or self.command_workspace is None:
            return None
        if not 1 <= sequence <= 4 or not (
            0 < len(session) <= 256 and 0 < len(device) <= 256
        ):
            raise ValueError("invalid product command scope")
        try:
            if os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0":
                raise RepositoryUnavailable("Command authority unavailable")
            item = IsolatedH3CJournal.read_existing(
                self.command_workspace, site, session, device, sequence
            )
            data = item.text.encode("utf-8") if item.text is not None else None
            if item.capture_format != "cli_response_text" or (
                (data is None) != bool(item.failure_type)
            ):
                raise ValueError("unsupported command evidence")
        except FileNotFoundError:
            return None
        except (ValueError, OSError, KeyError, TypeError, RecursionError) as exc:
            raise RepositoryUnavailable("Command artifact failed verification") from exc
        return {
            "identity_scope": "product_site_session_device",
            "site_key": site,
            "session_key": session,
            "device_key": device,
            "sequence": sequence,
            "artifact_verified": True,
            "has_response": data is not None,
            "capture_format": "cli_response_text" if data is not None else None,
            "encoding": "utf-8" if data is not None else None,
            "byte_length": len(data) if data is not None else None,
            "response_sha256": sha256(data).hexdigest() if data is not None else None,
            "transport_bytes_verified": False,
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


def _binding_result(
    site: str, authority: str, incarnation: str, domain: str, local_id: int, device: str | None,
) -> dict | None:
    if device is None:
        return None
    return {
        "site_id": site, "authority": authority, "incarnation": incarnation,
        "domain": domain, "local_id": local_id, "device_id": device,
    }


@dataclass(frozen=True, slots=True)
class WindowsDetachedBindingReader:
    """Explicit TEST authority for the existing device-binding response only."""

    capture_root: Path
    pin: GenerationPin

    @property
    def site(self) -> str:
        return self.pin.site

    def require_app_scope(self, paths: PathResolver) -> None:
        if (
            not isinstance(self.capture_root, Path)
            or type(self.pin) is not GenerationPin
            or paths.data_root != self.capture_root.parent / "active"
            or paths.data_environment.mode is not DataEnvironmentMode.TEST
            or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
            or product_repository_is_requested()
        ):
            raise ValueError("detached binding requires the sole isolated TEST authority")
        verify_windows_test_detached_migration(self.capture_root, self.pin)

    def device_binding(self, authority: str, incarnation: str, domain: str, local_id: int) -> dict | None:
        _uuid(authority)
        _uuid(incarnation)
        _token(domain)
        _num(local_id)
        try:
            if os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1" or product_repository_is_requested():
                raise ValueError("isolated TEST authority changed")
            device = resolve_windows_test_detached_binding(
                self.capture_root, self.pin, authority, incarnation, domain, local_id,
            )
        except (ValueError, OSError, sqlite3.Error) as exc:
            raise RepositoryUnavailable("V2 Static unavailable") from exc
        return _binding_result(self.site, authority, incarnation, domain, local_id, device)


_PRODUCT_REPOSITORY_SETTINGS = (
    "NETCONSOLE_V2_REPOSITORY_ROOT",
    "NETCONSOLE_V2_SITE_UUID",
    "NETCONSOLE_V2_REPOSITORY_PROFILE",
)


def product_repository_is_requested() -> bool:
    """An explicitly present setting is an opt-in attempt, even if empty."""
    return any(name in os.environ for name in _PRODUCT_REPOSITORY_SETTINGS)


def product_reader_from_environment(
    mode: RuntimeMode, paths: PathResolver
) -> ProductRepositoryReader | None:
    """Reject a partial or unsafe opt-in before product startup/recovery can write anything."""
    if not product_repository_is_requested():
        return None
    root, site, profile = (os.environ.get(name) for name in _PRODUCT_REPOSITORY_SETTINGS)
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
    raw_workspace = os.environ.get("NETCONSOLE_V2_H3C_CAPTURE_ROOT")
    raw_site = os.environ.get("NETCONSOLE_V2_H3C_SITE_KEY")
    if raw_workspace is not None or raw_site is not None:
        if (
            not raw_workspace
            or not raw_site
            or len(raw_site) > 256
            or Path(raw_site).name != raw_site
            or raw_site in {".", ".."}
        ):
            raise ValueError(
                "V2 command reader requires a separate pinned product site and workspace"
            )
        require_isolated_raw_workspace(Path(raw_workspace))
    reader = ProductRepositoryReader(
        Shadow(
            Path(root),
            site,
            foundation="foundation" in variants,
            legacy_history="legacy_history" in variants,
        ),
        Path(raw_workspace) if raw_workspace else None,
        raw_site,
    )
    reader.domains()
    return reader
