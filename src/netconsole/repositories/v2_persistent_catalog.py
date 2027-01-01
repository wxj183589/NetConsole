"""Pinned catalog reader for one trusted persistent integer V2 enrollment."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import dataclass
import hashlib
from hmac import compare_digest
import json
from pathlib import Path
import re
import sqlite3
from threading import Event

from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, _DATA_LAYERS, _SCHEMA_VERSION
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import _Win32

_MARKER = ".netconsole-v2-persistent"
_ADDITIVE_MARKER = ".netconsole-v2-site-ready"
_MARKER_KEYS = {
    "kind", "schema", "profile", "state", "root_volume_id", "root_file_id",
    "site_id", "site_schema", "static_snapshot_sha256",
}
_DOMAINS = ("static", "dynamic", "tasks", "history")
_SQLITE = b"SQLite format 3\x00"
_MAX_MARKER = 4096


class StaticPublicationUnconfirmed(PermissionError):
    """A recoverable Static publication has no verified generation."""


def require_published_static_extensions(site, db, expected_digest: str | None) -> None:
    """Reader-side proof for extensions with a protected publish-after-commit window."""
    with db:
        db.execute("BEGIN")
        recoverable = db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name IN ('device_replacements', 'fit_ap_mac_periods') LIMIT 1"
        ).fetchone()
        if recoverable is None:
            return
        catalog = PersistentIntegerSite(site.directory.parent, site.site_id)
        try:
            digest = hashlib.sha256(catalog._export_complete_static_snapshot(connection=db)).hexdigest()
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError) as exc:
            raise StaticPublicationUnconfirmed("approved Static publication cannot be verified") from exc
        if digest != expected_digest:
            raise StaticPublicationUnconfirmed("Static database is not the approved published generation")


def _hex(value: object, width: int) -> bool:
    return isinstance(value, str) and len(value) == width and re.fullmatch("[0-9a-f]+", value) is not None


@dataclass(frozen=True, slots=True)
class TrustedV2CatalogEnrollment:
    """Out-of-band operator enrollment, not a request DTO or auto-discovery."""

    root: Path
    site_id: int
    approved_ready_marker_sha256: str
    approved_root_volume_id: str | None = None
    approved_root_file_id: str | None = None
    approved_snapshot_sha256: str | None = None
    primary_site_id: int | None = None
    approved_primary_marker_sha256: str | None = None
    approved_primary_current_marker_sha256: str | None = None
    site_schema: int = _SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.root, Path) or not self.root.is_absolute() or ".." in self.root.parts:
            raise ValueError("persistent V2 Catalog requires an absolute enrolled root")
        require_id(self.site_id)
        if type(self.site_schema) is not int:
            raise ValueError("unrecognized Catalog site schema")
        if self.site_schema != _SCHEMA_VERSION:
            from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

            if self.site_schema != FIT_AP_SPLIT_SITE_VERSION:
                raise ValueError("unrecognized Catalog site schema")
        if self.site_schema != _SCHEMA_VERSION and (self.primary_site_id is not None or not all((
            self.approved_root_volume_id, self.approved_root_file_id, self.approved_snapshot_sha256,
        ))):
            raise ValueError("split Catalog requires an independently pinned primary receipt")
        if not _hex(self.approved_ready_marker_sha256, 64):
            raise ValueError("independent persistent V2 enrollment pin is required")

        values = (self.approved_root_volume_id, self.approved_root_file_id, self.approved_snapshot_sha256)
        if any(value is not None for value in values) and not all(
            _hex(value, width) for value, width in zip(values, (16, 32, 64), strict=True)
        ):
            raise ValueError("incomplete approved Catalog receipt identity")
        if self.primary_site_id is not None or self.approved_primary_marker_sha256 is not None:
            if (
                require_id(self.primary_site_id) == self.site_id
                or not _hex(self.approved_primary_marker_sha256, 64)
                or self.approved_primary_marker_sha256 == self.approved_ready_marker_sha256
                or not all(values)
            ):
                raise ValueError("additive Catalog enrollment requires an independently pinned primary scope")
        if self.approved_primary_current_marker_sha256 is not None and (
            self.primary_site_id is None or not _hex(self.approved_primary_current_marker_sha256, 64)
            or self.approved_primary_current_marker_sha256 == self.approved_ready_marker_sha256
        ):
            raise ValueError("primary successor anchor requires an approved additive enrollment")


def _ready_marker(
    enrollment: TrustedV2CatalogEnrollment, raw: bytes, volume: str, root_id: str, *, primary: bool = False,
) -> None:
    additive = enrollment.primary_site_id is not None and not primary
    digest = (enrollment.approved_primary_current_marker_sha256 or enrollment.approved_primary_marker_sha256) if primary else enrollment.approved_ready_marker_sha256
    site_id = enrollment.primary_site_id if primary else enrollment.site_id
    if digest is None or len(raw) > _MAX_MARKER or not compare_digest(hashlib.sha256(raw).hexdigest(), digest):
        raise ValueError("persistent V2 enrollment pin mismatch")

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        fields: dict[str, object] = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError("persistent V2 enrollment has duplicate fields")
            fields[key] = value
        return fields

    marker = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    extra_fields = {"primary_ready_marker_sha256"} if additive else set()
    if type(marker) is dict and "catalog_generation" in marker:
        extra_fields.add("catalog_generation")
    if (
        type(marker) is not dict or marker.keys() != _MARKER_KEYS | extra_fields
        or ("catalog_generation" in marker and (
            type(marker["catalog_generation"]) is not int or not 1 <= marker["catalog_generation"] <= (1 << 63) - 1
        ))
        or marker["kind"] != ("netconsole-v2-site-ready" if additive else "netconsole-v2-persistent")
        or marker["profile"] != "integer-v2"
        or (additive and marker["primary_ready_marker_sha256"] != enrollment.approved_primary_marker_sha256)
        or ((primary or additive) and
            json.dumps(marker, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") != raw)
        or type(marker["schema"]) is not int or marker["schema"] != 1 or marker["state"] != "READY"
        or type(marker["site_schema"]) is not int or marker["site_schema"] != enrollment.site_schema
        or decode_id(marker["site_id"]) != site_id
        or not _hex(marker["root_volume_id"], 16) or marker["root_volume_id"] != volume
        or not _hex(marker["root_file_id"], 32) or marker["root_file_id"] != root_id
        or not _hex(marker["static_snapshot_sha256"], 64)
        or (not primary and enrollment.approved_snapshot_sha256 is not None and (
            (volume, root_id, marker["static_snapshot_sha256"]) != (
                enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
                enrollment.approved_snapshot_sha256,
            )
        ))
    ):
        raise ValueError("persistent V2 enrollment is not the approved READY site")


class PersistentCatalogSidecarsPresent(ValueError):
    """A protected Catalog database has an unexamined SQLite sidecar."""


def _no_live_journals(database: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            database.with_name(database.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise PersistentCatalogSidecarsPresent("persistent V2 Catalog requires closed, checkpointed databases")


def _rollback_header(prefix: bytes) -> None:
    # WAL-format SQLite can create sidecars even when opened mode=ro. First
    # profile admits only closed rollback-format DBs, not WAL DBs lacking files.
    if len(prefix) < 100 or prefix[:16] != _SQLITE or prefix[18:20] != b"\x01\x01":
        raise ValueError("persistent V2 Catalog requires rollback-format SQLite")


@dataclass(frozen=True, slots=True)
class _ReadOnlySite:
    directory: Path
    site_id: int
    closed: Event
    domains: tuple[str, ...] = _DOMAINS
    _transaction_gate: object | None = None
    site_schema: int = _SCHEMA_VERSION

    @property
    def runtime_shared(self) -> bool:
        return self._transaction_gate is not None

    def transaction_guard(self):
        return self._transaction_gate if self.runtime_shared else nullcontext()

    def active(self) -> bool:
        return not self.closed.is_set()

    def _open(self, store: str) -> sqlite3.Connection:
        if not self.active() or store not in self.domains:
            raise ValueError("persistent V2 Catalog lease or domain is not active")
        database = self.directory / (store + ".sqlite3")
        _no_live_journals(database)
        db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("PRAGMA query_only=ON")
            if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
                (self.site_id, store, self.site_schema),
            ]:
                raise ValueError("persistent V2 database identity mismatch")
            return db
        except BaseException:
            db.close()
            raise


@contextmanager
def _open_pinned_catalog_scope(
    enrollment: TrustedV2CatalogEnrollment, *, approved_static_file_id: str | None,
    hold_files: bool = True,
) -> Iterator[_ReadOnlySite]:
    # The bootstrap owner supplies the real local NTFS root-pin implementation;
    # this import intentionally grants no fallback when that owner is missing.
    try:
        from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root
    except ImportError as exc:
        raise RuntimeError("native persistent V2 enrollment authority is not available") from exc

    with pin_persistent_windows_root(enrollment.root) as root, ExitStack() as held:
        if enrollment.approved_root_volume_id is not None and (root.volume_id, root.file_id) != (
            enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        ):
            raise ValueError("persistent V2 root differs from operator receipt")
        api = _Win32()
        acl = _PrivateCaptureAcl()

        def pin(
            path: Path, *, directory: bool = False, expected_file_id: str | None = None,
            read_full: bool = False,
        ) -> bytes:
            def checked(stack: ExitStack) -> bytes:
                handle, identity = api.open_checked(
                    path, stack, directory=directory, read_control=True, snapshot_reader=not directory,
                )
                acl.check(handle, protected=False)
                if f"{int(identity.volume):016x}" != root.volume_id:
                    raise ValueError("persistent V2 child crossed its approved volume")
                if expected_file_id is not None and bytes(identity.file_id).hex() != expected_file_id:
                    raise ValueError("live Static Catalog file differs from operator receipt")
                if directory:
                    return b""
                length = api.snapshot_length(handle, _MAX_MARKER if read_full else 1 << 50)
                return api.read_snapshot(handle, length) if read_full else next(api.snapshot_chunks(handle, length), b"")
            if hold_files:
                return checked(held)
            with ExitStack() as probe:
                return checked(probe)

        raw = pin(enrollment.root / _MARKER, read_full=True)
        primary_id = enrollment.primary_site_id
        _ready_marker(enrollment, raw, root.volume_id, root.file_id, primary=primary_id is not None)

        def pin_ready(site_id: int) -> Path:
            directory = enrollment.root / str(site_id)
            pin(directory, directory=True)
            ready = pin(directory / "ready", read_full=True)
            if ready != b"":
                raise ValueError("invalid persistent V2 site readiness file")
            return directory

        if primary_id is not None:
            # Hold both receipts and directory anchors, but open only selected site stores.
            pin_ready(primary_id)
        directory = pin_ready(enrollment.site_id)
        if enrollment.site_schema != _SCHEMA_VERSION:
            from netconsole.storage.v2_persistent_bootstrap import PERSISTENT_COLLECTOR_GUARD_NAME

            if not hold_files or approved_static_file_id is not None:
                raise PermissionError("split Catalog requires a pinned four-store lease")
            guard, identity = api.open_checked(directory / PERSISTENT_COLLECTOR_GUARD_NAME, held,
                                               directory=False, read_control=True, raw_writer=True)
            acl.check(guard, protected=False)
            if f"{int(identity.volume):016x}" != root.volume_id or api.snapshot_length(guard, 0) != 0:
                raise PermissionError("split Catalog collector guard differs")
        for layer in _DATA_LAYERS:
            pin(directory / layer, directory=True)
        if primary_id is not None:
            candidate_raw = pin(directory / _ADDITIVE_MARKER, read_full=True)
            _ready_marker(enrollment, candidate_raw, root.volume_id, root.file_id)
        domains = ("static",) if approved_static_file_id is not None else _DOMAINS
        for domain in domains:
            path = directory / (domain + ".sqlite3")
            static_prefix = pin(path, expected_file_id=approved_static_file_id)
            _no_live_journals(path)
            _rollback_header(static_prefix)
        closed = Event()
        held.callback(closed.set)
        site = _ReadOnlySite(directory, enrollment.site_id, closed, domains, site_schema=enrollment.site_schema)
        for domain in domains:
            with closing(site._open(domain)) as db:
                if enrollment.site_schema != _SCHEMA_VERSION and db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise ValueError("split Catalog has inconsistent references")
                if enrollment.site_schema != _SCHEMA_VERSION:
                    from netconsole.repositories.v2_integer_foundation import _verify_fit_ap_subjects_for_site_schema

                    _verify_fit_ap_subjects_for_site_schema(db, domain, version=enrollment.site_schema)
                if domain == "static":
                    if enrollment.site_schema == _SCHEMA_VERSION:
                        require_published_static_extensions(site, db, enrollment.approved_snapshot_sha256)
                    else:
                        from netconsole.repositories.v2_integer_foundation import _split_static_bytes, _verify_split_static_ddl

                        db.execute("BEGIN")
                        _verify_split_static_ddl(db)
                        if hashlib.sha256(_split_static_bytes(db, enrollment.site_id)).hexdigest() != enrollment.approved_snapshot_sha256:
                            raise ValueError("split Static differs from its published receipt")
        yield site


@contextmanager
def open_pinned_catalog_scope(
    enrollment: TrustedV2CatalogEnrollment, *, hold_files: bool = True,
) -> Iterator[_ReadOnlySite]:
    """Existing four-domain closed reader; product callers are unchanged."""
    with _open_pinned_catalog_scope(enrollment, approved_static_file_id=None, hold_files=hold_files) as site:
        yield site


@dataclass(frozen=True, slots=True)
class TrustedLiveStaticCatalogEnrollment:
    """Explicit operator lease separation, not a renderer/profile fallback."""

    catalog: TrustedV2CatalogEnrollment
    approved_static_file_id: str

    def __post_init__(self) -> None:
        if (
            type(self.catalog) is not TrustedV2CatalogEnrollment
            or self.catalog.approved_root_volume_id is None
            or self.catalog.approved_root_file_id is None
            or self.catalog.approved_snapshot_sha256 is None
            or not _hex(self.approved_static_file_id, 32)
        ):
            raise ValueError("live Static requires an independently pinned original-site enrollment")


@contextmanager
def open_pinned_live_static_catalog_scope(
    enrollment: TrustedLiveStaticCatalogEnrollment, *, hold_files: bool = True,
) -> Iterator[_ReadOnlySite]:
    """Hold only the authenticated Static domain, not a peer writer grant.

    This does not permit reads/writes/journal recovery in Tasks, Dynamic,
    History or Raw. Existing guarded collectors remain solely responsible
    for their files and for confirming exit before any site switch.
    """
    if type(enrollment) is not TrustedLiveStaticCatalogEnrollment:
        raise ValueError("explicit live Static enrollment is required")
    with _open_pinned_catalog_scope(
        enrollment.catalog, approved_static_file_id=enrollment.approved_static_file_id, hold_files=hold_files,
    ) as site:
        yield site
