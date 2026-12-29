"""One-time Windows TEST rehearsal for independently reviewed V1 WMESH evidence."""

import os
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from threading import Event

from netconsole.application.rail_transit.v2_imported_wmesh_history import (
    LegacyWmeshHistoryGrant,
    _digest,
    _json,
    read_held_legacy_wmesh_segment,
    require_legacy_wmesh_site_id,
)
from netconsole.application.rail_transit.v2_legacy_wmesh_conversion import LegacyWmeshCandidate
from netconsole.application.rail_transit.v2_legacy_wmesh_history import (
    encode_legacy_wmesh_segment,
    publish_held_legacy_wmesh_segment,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import run_path
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _FORMAL_SYSLOG_SCHEMA,
    _SYSLOG_HISTORY_RANGE_DDL,
    _SYSLOG_SITE_RANGE_DDL,
    initialize_integer_site_from_snapshot,
    preflight_static_snapshot,
)
from netconsole.repositories.v2_persistent_catalog import (
    _no_live_journals,
    _ReadOnlySite,
    _rollback_header,
)
from netconsole.storage.v2_operator_evidence_profile import _create_native_directory
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import _Win32

_TASK = "v1-conversion"
_PLAN = "wmesh-test-plan.json"
_GUARD = ".wmesh-test.guard"
_MAX_PLAN = 2 * 1024 * 1024
_MAX_STORE = 128 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class LegacyWmeshTestSite:
    source_site: str
    target_site: int
    static_snapshot: bytes
    candidates: tuple[LegacyWmeshCandidate, ...]


def _segments(sites):
    if (type(sites) is not tuple or not 1 <= len(sites) <= 16
            or any(type(site) is not LegacyWmeshTestSite for site in sites)):
        raise ValueError("explicit bounded TEST sites required")
    if (len({site.source_site.casefold() for site in sites}) != len(sites)
            or len({site.target_site for site in sites}) != len(sites)):
        raise ValueError("distinct V1 source and TEST destination sites required")
    for site in sorted(sites, key=lambda item: item.target_site):
        require_legacy_wmesh_site_id(site.source_site)
        require_id(site.target_site)
        preflight_static_snapshot(site.static_snapshot, expected_site_id=site.target_site)
        if (type(site.candidates) is not tuple or len(site.candidates) > 10_000
                or any(type(item) is not LegacyWmeshCandidate for item in site.candidates)
                or len({item.legacy_event_id for item in site.candidates}) != len(site.candidates)
                or len({(item.raw_relative_path, item.raw_line_number) for item in site.candidates}) != len(site.candidates)):
            raise ValueError("bounded and unique V1 candidate evidence required")
        segments = []
        # Keep room for receipt framing and fixed per-record metadata.
        chunk, size, receipt_budget = [], 0, 0
        for candidate in site.candidates:
            cost = len(_json(candidate.raw_relative_path)) + 640
            if chunk and (len(chunk) == 64 or size + len(candidate.payload) > 1024 * 1024
                          or receipt_budget + cost > 63 * 1024):
                segments.append(tuple(chunk))
                chunk, size, receipt_budget = [], 0, 0
            chunk.append(candidate)
            size += len(candidate.payload)
            receipt_budget += cost
        if chunk:
            segments.append(tuple(chunk))
        yield site, tuple(encode_legacy_wmesh_segment(group, source_site=site.source_site,
                           target_site=site.target_site, run_id=i) for i, group in enumerate(segments, 1))


@contextmanager
def _hold_root(run_id, *, create=False):
    if (os.name != "nt" or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test"
            or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
            or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or os.environ.get("NETCONSOLE_DEV_REAL_DATA") not in (None, "0")
            or any(key in os.environ for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT", "NETCONSOLE_PROJECT_ROOT"))):
        raise PermissionError("WMESH rehearsal requires unoverridden isolated Windows TEST")
    base = repository_workspace_root() / "test-data" / "NetConsole"
    run = run_path(base, "_runs", _TASK, run_id)
    if not run.parent.is_dir():
        raise ValueError("the Workspace V1 conversion task container must already exist")
    api, acl = _Win32(), _PrivateCaptureAcl()
    with ExitStack() as held:
        volume = None
        for path in reversed(run.parents):
            handle, identity = api.open_checked(path, held, directory=True)
            if volume is None:
                api._require_local_ntfs(path.anchor, handle)
                volume = identity.volume
            if identity.volume != volume:
                raise ValueError("WMESH TEST ancestry crossed the approved volume")
        if create:
            _create_native_directory(run, acl._owner)
        handle, identity = api.open_checked(run, held, directory=True, read_control=True)
        acl.check(handle, protected=True)
        if identity.volume != volume:
            raise ValueError("WMESH TEST root crossed the approved volume")
        root = HeldPrivateWindowsDirectory(run, api, acl, held, f"{volume:016x}", bytes(identity.file_id).hex())
        if create:
            with ExitStack() as setup:
                api.create_empty_raw_slot(run / _GUARD, setup)
        guard, _ = _pin_raw_object(root, run / _GUARD, held, write=True)
        api.snapshot_length(guard, 0)
        yield root


def _run_directory(directory, run_id):
    return directory / "raw" / "syslog" / f"run-{run_id}-session-{run_id}-stream-{run_id}"


def _initialize(root, source, segments):
    site = initialize_integer_site_from_snapshot(root.canonical_root, source.target_site, source.static_snapshot)
    records = preflight_static_snapshot(source.static_snapshot, expected_site_id=source.target_site).records
    snapshot = site.export_static_snapshot(
        include_rail="rail_segments" in records, include_site_profile="site_profile" in records,
        include_collection_config="syslog_settings" in records, include_device_metadata="device_metadata" in records,
        include_organization_retirement="organization_retirements" in records,
        include_unattended_plan="unattended_plan_options" in records,
        include_device_engineering="device_engineering_attributes" in records,
        include_vehicle_assignments="vehicle_device_address_assignments" in records,
    )
    if snapshot != source.static_snapshot:
        raise ValueError("new TEST Static differs from the approved source snapshot")
    with closing(site._open("history", writable=True)) as db, db:
        for _, _, _, ddl in _FORMAL_SYSLOG_SCHEMA["history"]:
            db.execute(ddl)
        db.execute(_SYSLOG_HISTORY_RANGE_DDL)
        db.execute(_SYSLOG_SITE_RANGE_DDL)
    for run_id in range(1, len(segments) + 1):
        run = _run_directory(site.directory, run_id)
        run.mkdir(parents=True)
        with ExitStack() as created:
            for suffix in ("raw", "receipt"):
                root.api.create_empty_raw_slot(run / f"1.{suffix}", created)


def _lease_and_bind(root, source, segments, held):
    directory = root.canonical_root / str(source.target_site)
    _, directory_id = _pin_raw_object(root, directory, held, directory=True)
    ready, ready_id = _pin_raw_object(root, directory / "ready", held)
    root.api.snapshot_length(ready, 0)
    stores = {}
    for domain in ("history", "static", "tasks", "dynamic"):
        path = directory / f"{domain}.sqlite3"
        _no_live_journals(path)
        if domain == "history":
            handle, identity = root.api.open_checked(path, held, directory=False, read_control=True, pinned_index=True)
            root.acl.check(handle, protected=False)
            if f"{identity.volume:016x}" != root.volume_id:
                raise ValueError("WMESH TEST History crossed its approved volume")
            file_id = bytes(identity.file_id).hex()
            _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, _MAX_STORE)), b""))
            stores[domain] = {"file_id": file_id}
        else:
            handle, file_id = _pin_raw_object(root, path, held)
            chunks = root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, _MAX_STORE))
            header = next(chunks, b"")
            _rollback_header(header)
            digest = sha256(header)
            for chunk in chunks:
                digest.update(chunk)
            stores[domain] = {"file_id": file_id, "sha256": digest.hexdigest()}
    _, raw_layer_id = _pin_raw_object(root, directory / "raw", held, directory=True)
    closed = Event()
    held.callback(closed.set)
    site = _ReadOnlySite(directory, source.target_site, closed)
    grants = []
    if segments:
        _pin_raw_object(root, directory / "raw" / "syslog", held, directory=True)
    for run_id, (_, receipt) in enumerate(segments, 1):
        run = _run_directory(directory, run_id)
        with ExitStack() as batch:
            _, run_directory_id = _pin_raw_object(root, run, batch, directory=True)
            _, raw_file_id = _pin_raw_object(root, run / "1.raw", batch)
            _, receipt_file_id = _pin_raw_object(root, run / "1.receipt", batch)
        grants.append(LegacyWmeshHistoryGrant(source.source_site, source.target_site, run_id,
                      root.volume_id, root.file_id, stores["history"]["file_id"], raw_layer_id,
                      run_directory_id, raw_file_id, receipt_file_id, sha256(receipt).hexdigest()))
    return {"source_site": source.source_site, "target_site": source.target_site,
            "site_directory_id": directory_id, "ready_id": ready_id, "raw_layer_id": raw_layer_id,
            "snapshot_sha256": sha256(source.static_snapshot).hexdigest(), "stores": stores,
            "record_count": len(source.candidates), "segments": [asdict(grant) for grant in grants]}, site, grants


def _bind(root, prepared, source_evidence_sha256, held):
    scopes = [_lease_and_bind(root, source, segments, held) for source, segments in prepared]
    body = _json({"kind": "netconsole-wmesh-windows-test-plan", "schema": 1,
                  "run": root.canonical_root.name, "volume_id": root.volume_id, "root_file_id": root.file_id,
                  "source_evidence_sha256": source_evidence_sha256, "sites": [scope[0] for scope in scopes]})
    if len(body) > _MAX_PLAN:
        raise ValueError("WMESH TEST plan exceeds its bounded size")
    return body, scopes


def _require_evidence_digest(value):
    if not _digest(value):
        raise ValueError("explicit SHA-256 of V1 reconciliation evidence required")


def prepare_wmesh_test_history(run_id, sites, *, source_evidence_sha256):
    """Create only blank TEST History and Raw reservations, then emit a plan for review."""
    _require_evidence_digest(source_evidence_sha256)
    prepared = tuple(_segments(sites))
    with _hold_root(run_id, create=True) as root, ExitStack() as held:
        for source, segments in prepared:
            _initialize(root, source, segments)
        body, _ = _bind(root, prepared, source_evidence_sha256, held)
        with (root.canonical_root / _PLAN).open("xb") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        return sha256(body).hexdigest()


def _run_approved(run_id, sites, source_evidence_sha256, approved_plan_sha256, *, publish):
    _require_evidence_digest(source_evidence_sha256)
    if not _digest(approved_plan_sha256):
        raise PermissionError("separately reviewed WMESH TEST plan digest required")
    prepared = tuple(_segments(sites))
    with _hold_root(run_id) as root, ExitStack() as held:
        handle, _ = _pin_raw_object(root, root.canonical_root / _PLAN, held)
        approved = root.api.read_snapshot(handle, root.api.snapshot_length(handle, _MAX_PLAN))
        if sha256(approved).hexdigest() != approved_plan_sha256:
            raise PermissionError("WMESH TEST plan differs from separately approved digest")
        current, scopes = _bind(root, prepared, source_evidence_sha256, held)
        if current != approved:
            raise PermissionError("WMESH TEST source or target differs from the approved plan")
        results = {}
        for (source, segments), (_, site, grants) in zip(prepared, scopes, strict=True):
            verified = []
            for (raw, receipt), grant in zip(segments, grants, strict=True):
                if publish:
                    result = publish_held_legacy_wmesh_segment(site, root, grant, raw=raw, receipt=receipt)
                else:
                    result = read_held_legacy_wmesh_segment(site, root, grant)
                verified.append(result)
            with closing(site._open("history")) as db:
                if (db.execute("SELECT COUNT(*) FROM syslog_facts").fetchone() != (len(source.candidates),)
                        or db.execute("SELECT 1 FROM collection_history_index LIMIT 1").fetchone() is not None):
                    raise ValueError("WMESH TEST History contains missing or unapproved rows")
            with closing(site._open("tasks")) as db:
                for table in ("tasks", "sessions", "collection_admissions"):
                    if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None:
                        raise ValueError("WMESH TEST rehearsal has unexpected Tasks activity")
            results[source.target_site] = tuple(verified)
        return results


def publish_wmesh_test_history(run_id, sites, *, source_evidence_sha256, approved_plan_sha256):
    """Publish exact plan contents; never add a product CONTROL proof or binding."""
    return _run_approved(run_id, sites, source_evidence_sha256, approved_plan_sha256, publish=True)


def verify_wmesh_test_history(run_id, sites, *, source_evidence_sha256, approved_plan_sha256):
    """Reopen the stopped lease and cold-read all original evidence and History rows."""
    return _run_approved(run_id, sites, source_evidence_sha256, approved_plan_sha256, publish=False)
