"""E17: TEST-only real MESH ZIP HTTP → registered worker → SQLite → history/DTO.

Run an arm in a fresh process. The optional assets are the SHA-pinned v8.6 files,
never installed or added to the V2 product import path.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack, closing, contextmanager
import atexit
from datetime import datetime, timedelta, timezone
from functools import wraps
import gc
import gzip
import hashlib
import importlib.util
from itertools import count
import json
import os
from pathlib import Path
import resource
import re
import sqlite3
from stat import S_ISREG
import sys
from tempfile import TemporaryDirectory
from threading import RLock, local
from time import perf_counter, process_time, thread_time
from types import ModuleType
from unittest.mock import patch
from urllib.parse import quote
from uuid import UUID
import zipfile

# Runtime initialization reads this root at import time. Never inherit one.
# ruff: noqa: E402
if (os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test" or
        os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0" or
        os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"):
    raise SystemExit("explicit TEST with production writes and collection disabled is required")
_process_logs = TemporaryDirectory(prefix="e17-mesh-runtime-test-")
atexit.register(_process_logs.cleanup)
os.environ["NETCONSOLE_DATA_ROOT"] = _process_logs.name

import fastapi.routing
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import mesh_bundle_application_service as bundle_app
from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.parsers import mesh_log_parser as parser
from netconsole.repositories import mesh_catalog_repository as catalog_repository
from netconsole.repositories import mesh_mr_repository as mr_repository
from netconsole.services import mesh_bundle_import_service as bundle
from netconsole.services import mesh_catalog_index_service as catalog_index
from netconsole.services import mesh_peer_mapping_service as peer_mapping
from netconsole.services import mesh_import_service as importer
from netconsole.services import mesh_storage_service as storage
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.job_center.job_registry import get_handler
from netconsole.services.rail_transit import mesh_analysis_query_service as queries
from netconsole.services.rail_transit.mesh_analysis_query_service import MeshAnalysisQueryService
from tests.support.job_process_test_support import FakeLocalProcessAdapter


SITE = "demo"
URL = "/api/rail-transit/mesh-analysis"
FROZEN_SOURCE = "058d6cd458298b6c245db88031ddd9061a6b79823a52e6c6ee20db986b885048"
FROZEN_NATIVE = "a53eca222fb806ed7a197053a5b86dd4b819259234140ca351d329ac6611b92b"
FIXED = datetime(2027, 1, 12, 10, tzinfo=timezone.utc)
TIMESTAMP = FIXED.timestamp()


class _NoopAsyncService:
    async def start(self):
        pass

    async def stop(self):
        pass


class _RecognizeDateTime(type):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class _FixedClock(datetime, metaclass=_RecognizeDateTime):
    @classmethod
    def now(cls, tz=None):
        return FIXED.astimezone(tz) if tz else FIXED.astimezone().replace(tzinfo=None)

    @classmethod
    def utcnow(cls):
        return FIXED.replace(tzinfo=None)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _fixture(root, snapshots):
    source_stamp = datetime(2026, 10, 20, 3, 4, 5)
    metrics = "36/43 2%/4% 45%/47% 3/1 15/27 60/72060 88/105 0/5000 2/297 314/0 0/93 0/0 0/0 0/0"
    path = root / "e17-01-mesh.zip"
    members = []
    with zipfile.ZipFile(path, "w") as archive:
        for ci, role in enumerate(("CT", "CW")):
            lines = []
            for n in range(snapshots):
                radio = n % 2 + 1
                stamp = source_stamp + timedelta(seconds=n + ci)
                timestamp = stamp.strftime("%Y/%m/%d %H:%M:%S")
                lines.append(f"[{radio}] {timestamp}.{n % 1000:03d} ({n % 997})")
                if n % 125 == 0:
                    lines.append("合成说明：多字节编码边界")
                peer = f"0200-{ci:04x}-{((n // 4) % 32 + 1):04x}"
                values = metrics.replace("36/43", "1_000/２") if n % 53 == 7 else metrics
                link_count = 0 if n % 37 == 5 else 2 if n % 11 == 3 else 1
                line = f"[{radio}] Active {peer} {timestamp} 0d 00h 00m 02s {link_count} {values}"
                lines.append(line)
                if link_count == 2:
                    standby_peer = f"0200-{ci + 10:04x}-{(n % 8 + 1):04x}"
                    lines.append(f"[{radio}] Standby {standby_peer} {timestamp} 0d 00h 00m 01s 2 {metrics}")
                if n % 101 == 9:
                    lines.append(f"[{radio}] malformed fixture")
                if n % 83 == 3:
                    lines.append(line)
            data = ("\n".join(lines) + "\n").encode("utf-8" if ci == 0 else "gb18030")
            expected = (data if ci == 0 else gzip.compress(data, mtime=0))
            name = f"01{role}meshlog.log" + (".gz" if ci else "")
            info = zipfile.ZipInfo(name, date_time=(2026, 10, 20, 3, 4, 4))
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, expected)
            members.append({"name": name, "raw_bytes": len(expected), "raw_sha256": _sha(expected),
                            "expanded_bytes": len(data), "expanded_sha256": _sha(data),
                            "input_lines": len(lines), "snapshots": snapshots})
    return path, members


class _Stages:
    def __init__(self, enabled):
        self.enabled = enabled
        self.thread = local()
        self.guard = RLock()
        self.metrics = defaultdict(lambda: {"calls": 0, "wall": 0., "cpu": 0., "self_wall": 0., "self_cpu": 0.})
        self.native_counts = {"attempts": 0, "hit": 0, "fallback": 0, "accepted_after_abi_guard": 0}
        self.sql = defaultdict(int)

    @contextmanager
    def scope(self, name):
        if not self.enabled:
            yield
            return
        stack = getattr(self.thread, "stack", None)
        if stack is None:
            stack = self.thread.stack = []
        child = [0., 0.]
        stack.append(child)
        wall, cpu = perf_counter(), thread_time()
        try:
            yield
        finally:
            wall, cpu = perf_counter() - wall, thread_time() - cpu
            stack.pop()
            if stack:
                stack[-1][0] += wall
                stack[-1][1] += cpu
            with self.guard:
                m = self.metrics[name]
                m["calls"] += 1
                m["wall"] += wall
                m["cpu"] += cpu
                m["self_wall"] += max(0., wall - child[0])
                m["self_cpu"] += max(0., cpu - child[1])

    def bind(self, exit_stack, owner, name, label, *, kind="sync"):
        if not self.enabled:
            return
        original = getattr(owner, name)
        if kind == "async":
            @wraps(original)
            async def timed(*args, **kwargs):
                with self.scope(label):
                    return await original(*args, **kwargs)
        elif kind == "iterator":
            @wraps(original)
            def timed(*args, **kwargs):
                iterator = original(*args, **kwargs)
                try:
                    while True:
                        with self.scope(label):
                            try:
                                row = next(iterator)
                            except StopIteration:
                                return
                        yield row
                finally:
                    iterator.close()
        else:
            @wraps(original)
            def timed(*args, **kwargs):
                with self.scope(label):
                    return original(*args, **kwargs)
        descriptor = vars(owner).get(name)
        exit_stack.enter_context(patch.object(owner, name, staticmethod(timed) if isinstance(descriptor, staticmethod) else timed))

    def observe_gc(self, phase, info):
        del info
        if phase == "start":
            timer = self.scope("python_gc")
            self.thread.gc_timer = timer
            timer.__enter__()
        else:
            timer = getattr(self.thread, "gc_timer", None)
            if timer is not None:
                self.thread.gc_timer = None
                timer.__exit__(None, None, None)

    def observe_sql(self, label):
        def trace(statement):
            word = next(iter(statement.split(None, 1)), "").upper()
            with self.guard:
                self.sql[f"{label}:{word}"] += 1
        return trace

    def receipt(self):
        return {stage: {k if k == "calls" else f"{k}_ms": v if k == "calls" else round(v * 1000, 4)
                        for k, v in timers.items()} for stage, timers in self.metrics.items()}


def _install_probes(stack, profile, frozen):
    for owner, attr, label, kind in [
        (bundle.MeshBundleImportService, "inspect", "zip_scan_and_verify", "sync"),
        (bundle, "_copy_upload", "zip_upload_write", "sync"),
        (bundle, "_copy_limited", "zip_extract_and_copy", "sync"),
        (bundle, "_sha256_file", "bundle_raw_hash_pass", "sync"),
        (bundle.MeshBundleImportService, "_prepare_transaction", "stage_snapshot_and_identity_copy", "sync"),
        (bundle.MeshBundleImportService, "_commit_transaction", "publish_staging", "sync"),
        (bundle.MeshBundleImportService, "_finalize_archive", "archive_manifest_and_zip_publish", "sync"),
        (importer.MeshImportService, "import_files", "import_files", "sync"),
        (importer, "inspect_mesh_log_path", "log_hash_scan", "sync"),
        (storage.MeshStorageService, "archive_raw_file_with_metadata", "source_archive_write", "sync"),
        (parser.MeshLogParser, "parse_file", "parse_file", "sync"),
        (parser, "_iter_decoded_lines", "parser_read_plus_decode", "iterator"),
        (parser, "decode_bytes_with_fallback", "text_decode", "sync"),
        (mr_repository.MeshMrRepository, "insert_file_result", "sqlite_write_pipeline", "sync"),
        (mr_repository.MeshMrRepository, "rebuild_derived_analysis", "sqlite_derived_analysis", "sync"),
        (importer.MeshPeerMappingService, "refresh_repository", "peer_identity_projection", "sync"),
        (fastapi.routing, "serialize_response", "response_validation_and_serialization", "async"),
        (MeshAnalysisQueryService, "get_active_path_chart", "chart_query_and_dto", "sync"),
        (MeshAnalysisQueryService, "list_switch_events", "events_query_and_dto", "sync"),
        (MeshAnalysisQueryService, "list_link_details", "links_query_and_dto", "sync"),
    ]:
        profile.bind(stack, owner, attr, label, kind=kind)
    row_owner = frozen if frozen is not None else parser
    profile.bind(stack, row_owner, "parse_duration_seconds", "python_duration", kind="sync")
    profile.bind(stack, row_owner, "parse_pair_token", "python_metric_pair", kind="sync")
    profile.bind(stack, parser.MeshLogParser, "_parse_record_line", "single_record_parse", kind="sync")
    if profile.enabled:
        gc_hook = profile.observe_gc
        gc.callbacks.append(gc_hook)
        stack.callback(gc.callbacks.remove, gc_hook)
        original_write = mr_repository.MeshMrRepository._connect
        original_read = MeshAnalysisQueryService._connect_readonly

        def write_connect(repo):
            conn = original_write(repo)
            conn.set_trace_callback(profile.observe_sql("mesh_mr"))
            return conn

        def read_connect(path):
            conn = original_read(path)
            conn.set_trace_callback(profile.observe_sql("query"))
            return conn

        stack.enter_context(patch.object(mr_repository.MeshMrRepository, "_connect", write_connect))
        stack.enter_context(patch.object(MeshAnalysisQueryService, "_connect_readonly", staticmethod(read_connect)))


def _pinned_asset(path: Path, digest: str, limit: int) -> bytes:
    # Hash the same bounded byte buffer that the experiment will actually load.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("frozen benchmark asset must be a bounded regular file")
        payload = handle.read(limit + 1)
    if len(payload) > limit or _sha(payload) != digest:
        raise ValueError("frozen benchmark asset SHA-256 mismatch")
    return payload


def _set_variant(stack, arm, archived, extension, profile):
    if arm == "current":
        return None
    if archived is None:
        raise ValueError("the archived arm requires the pinned source")
    source = _pinned_asset(archived, FROZEN_SOURCE, 1024 * 1024)
    frozen = ModuleType("_e17_frozen_mesh_parser")
    stack.enter_context(patch.dict(sys.modules, {frozen.__name__: frozen}))
    stack.enter_context(patch.dict(os.environ, {"NETCONSOLE_MESH_NATIVE": "0"}))
    exec(compile(source, archived.name, "exec"), vars(frozen))  # the SHA-pinned committed product parser
    if arm == "archive-rust":
        if extension is None:
            raise ValueError("the archived Rust arm requires the pinned local extension")
        native_bytes = _pinned_asset(extension, FROZEN_NATIVE, 8 * 1024 * 1024)
        # A path can be replaced between hashing and import. Load a private
        # copy of the exact hashed bytes, outside the timed product pipeline.
        private = Path(stack.enter_context(TemporaryDirectory(prefix="e17-native-")))
        verified_extension = private / "_netconsole_mesh_fast.so"
        with verified_extension.open("xb") as handle:
            handle.write(native_bytes)
        spec = importlib.util.spec_from_file_location("_netconsole_mesh_fast", verified_extension)
        if spec is None or spec.loader is None:
            raise RuntimeError("cannot load the existing native ELF")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if type(module.API_VERSION) is not int or module.API_VERSION != 1 or sys.version_info[:2] != (3, 13):
            raise RuntimeError("expected CPython 3.13 and exact native ABI 1")
        if profile.enabled:
            def counted(parts):
                with profile.scope("native_kernel_call"):
                    result = module.parse_metrics(parts)
                profile.native_counts["attempts"] += 1
                profile.native_counts["hit" if result is not None else "fallback"] += 1
                return result
            frozen._NATIVE_MESH_METRICS = counted
            native_guard = frozen._try_native_mesh_metrics

            def counted_guard(parts):
                with profile.scope("native_plus_abi_guard"):
                    result = native_guard(parts)
                if result is not None:
                    profile.native_counts["accepted_after_abi_guard"] += 1
                return result

            frozen._try_native_mesh_metrics = counted_guard
        else:
            frozen._NATIVE_MESH_METRICS = module.parse_metrics
    stack.enter_context(patch.object(parser.MeshLogParser, "_parse_record_line", frozen.MeshLogParser._parse_record_line))
    return frozen


def _determinism(stack):
    # Only the query DTO's self-reported elapsed field is frozen. External
    # wall/CPU recording stays live and no field is dropped from the equality receipt.
    stack.enter_context(patch.object(queries, "perf_counter", lambda: 0.0))
    modules = (bundle_app, bundle, importer, storage, mr_repository, parser,
               catalog_repository, catalog_index, peer_mapping)
    for mod in modules:
        if vars(mod).get("datetime") is datetime:
            stack.enter_context(patch.object(mod, "datetime", _FixedClock))
        if callable(vars(mod).get("uuid4")):
            def factory(start=32):
                numbers = count(start)
                return lambda: UUID(int=next(numbers) << 64)
            stack.enter_context(patch.object(mod, "uuid4", factory()))
    extract = bundle.MeshBundleImportService.extract

    @contextmanager
    @wraps(extract)
    def fixed_mtimes(*args, **kwargs):
        with extract(*args, **kwargs) as extracted:
            for _member, path in extracted:
                os.utime(path, (TIMESTAMP, TIMESTAMP))
            yield extracted

    stack.enter_context(patch.object(bundle.MeshBundleImportService, "extract", fixed_mtimes))


def _io_stats():
    try:
        return {k: int(v) for k, v in (line.split(":") for line in Path("/proc/self/io").read_text().splitlines())}
    except OSError:
        return {}


def _canonical(value, root):
    if isinstance(value, str):
        return value.replace(str(root), "<TEST_ROOT>")
    if isinstance(value, dict):
        return {k: _canonical(v, root) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_canonical(i, root) for i in value]
    return value


def _digest(value, root):
    return _sha(json.dumps(_canonical(value, root), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def _sqlite_receipt(path, root, *, debug=False):
    with closing(Database(path).connect_readonly()) as conn:
        schema = conn.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
        tables = {}
        for row in schema:
            if row[0] != "table":
                continue
            name = row[1]
            if re.fullmatch(r"[a-zA-Z0-9_]+", name) is None:
                raise ValueError("unexpected SQLite identifier")
            cursor = conn.execute(f'SELECT * FROM "{name}"')
            rows = [dict(r) for r in cursor]
            # Retain the complete row hash, and independently account for the
            # two physical layout observations that are not business fields.
            columns = tuple(d[0] for d in cursor.description)
            digests = sorted(_digest(r, root) for r in rows)
            tables[name] = {"rows": len(rows), "sha256": _digest((columns, digests), root)}
            physical = {"source_files": "parsed_db_size", "mesh_session_index": "source_revision"}.get(name)
            if physical and physical in columns:
                tables[name]["physical"] = [r[physical] for r in rows]
                logical = [{**r, physical: f"<observed:{physical}>"} for r in rows]
                tables[name]["business_sha256"] = _digest((columns, sorted(_digest(r, root) for r in logical)), root)
            if debug and name in ("source_files", "mesh_session_index"):
                tables[name]["debug_rows"] = rows
        return {"bytes": path.stat().st_size, "schema_sha256": _digest([tuple(r) for r in schema], root), "tables": tables}


def _span(stats, name, fn):
    start_wall, start_cpu = perf_counter(), process_time()
    try:
        return fn()
    finally:
        stats[name] = {"wall_ms": round((perf_counter() - start_wall) * 1000, 3),
                       "cpu_ms": round((process_time() - start_cpu) * 1000, 3)}


def _response(response, status):
    assert response.status_code == status, f"{response.request.url.path}: {response.status_code} {response.text[:2000]}"
    return {"code": status, "payload": response.json(), "json_bytes": len(response.content)}


def _run(root, args):
    payload, members = _fixture(root, args.snapshots)
    input_sha = _file_sha(payload)
    profile = _Stages(args.profile)
    io_startup = _io_stats()
    with ExitStack() as stack:
        _determinism(stack)
        frozen = _set_variant(stack, args.arm, args.archived_parser, args.native_extension, profile)
        paths = PathResolver(app_root=root, data_root=root / "data")
        Database(paths.site_db_path(SITE)).initialize()
        profile_store = storage.MeshStorageService(SITE, paths)
        profiles = [profile_store.create_mr_profile(f"01-MR-{role}") for role in ("CT", "CW")]
        paths.config_dir.mkdir(parents=True, exist_ok=True)
        paths.app_config_path.write_text(json.dumps({"current_site": SITE}), encoding="utf-8")
        app = create_app(RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
                         traffic_service=_NoopAsyncService(), frontend_dist=root / "no-frontend")
        adapter = FakeLocalProcessAdapter(app.state.task_service)
        app.state.mesh_bundle_application_service.process_adapter = adapter
        _install_probes(stack, profile, frozen)
        client = TestClient(app)
        stack.callback(client.close)
        stats = {}
        process_io_start = _io_stats()
        measure_start = perf_counter()
        cpu_start = process_time()

        def preview_call():
            with payload.open("rb") as file:
                return _response(client.post(f"{URL}/bundles/preview", files={
                    "file": (payload.name, file, "application/zip"),
                }), 200)

        preview = _span(stats, "http_preview", preview_call)
        approved = [
            {"member_id": item["member_id"], "train_number": item["train_number"],
             "role": item["role"], "profile_id": item["selected_profile_id"]}
            for item in preview["payload"]["items"]
        ]
        assert len(approved) == 2 and all(item["profile_id"] for item in approved)
        accepted = _span(stats, "http_confirm", lambda: _response(client.post(f"{URL}/bundles/import", json={
            "preview_id": preview["payload"]["preview_id"], "mappings": approved, "explicit_confirmation": True,
        }), 202))
        submitted = adapter.jobs[accepted["payload"]["task_id"]]
        assert submitted.task_type == "mesh_bundle_import"
        context = JobContext(submitted.job_id, submitted.task_type, dict(submitted.params), None, None, paths)
        result = _span(stats, "worker", lambda: get_handler(submitted.task_type)(context))
        assert result["imported_count"] == 2 and result["duplicate_count"] == 0
        _span(stats, "record_worker_completion", lambda: adapter.complete(submitted.job_id, result))
        sessions = result["created_session_ids"]
        assert len(sessions) == 2

        def query():
            output = {}
            for route in ["/summary", "/profiles", "/sessions"]:
                output[route] = _response(client.get(URL + route, params={"site_id": SITE}), 200)
            for session in sessions:
                for suffix, params in [
                    ("", {}), ("/links", {"page_size": 100}), ("/links", {"page": 2, "page_size": 100}),
                    ("/links", {"page": 10000, "page_size": 50}), ("/switch-events", {}),
                    ("/charts/active-path", {"radio": 1, "max_points": 250}),
                    ("/rssi", {"radio": 1, "max_points": 250}),
                    ("/timeline", {}), ("/raw-sources", {}),
                ]:
                    route = f"/sessions/{quote(session, safe='')}{suffix}"
                    reply = _response(client.get(URL + route, params={"site_id": SITE, **params}), 200)
                    output[route + json.dumps(params, sort_keys=True)] = reply
            return output

        history = _span(stats, "http_query_all", query)
        e2e = {"wall_ms": round((perf_counter() - measure_start) * 1000, 3),
               "cpu_ms": round((process_time() - cpu_start) * 1000, 3)}
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        io_end = _io_stats()
        # Verification is outside perf/RSS/IO reporting; canonicalize absolute isolated prefixes only.
        readback = {}
        for path in sorted(paths.site_mesh_root(SITE).rglob("*.sqlite")):
            if any(part.startswith(".") for part in path.relative_to(paths.site_mesh_root(SITE)).parts):
                continue
            readback[str(path.relative_to(paths.site_mesh_root(SITE)))] = _sqlite_receipt(path, root)
        archived_raw = {}
        for mr in profiles:
            stored = [p for p in paths.mesh_mr_raw_dir(SITE, mr.safe_folder_name).rglob("*") if p.is_file()]
            assert len(stored) == 1 and stored[0].is_file()
            archived_raw[mr.display_name] = _file_sha(stored[0])
        assert sorted(archived_raw.values()) == sorted(item["raw_sha256"] for item in members)
        assert _file_sha(payload) == input_sha
        if args.arm == "archive-rust" and args.profile:
            assert profile.native_counts["hit"] == profile.native_counts["accepted_after_abi_guard"] > 0
            assert profile.native_counts["fallback"] > 0
        full_http_worker = {"preview": preview, "confirm": accepted, "worker": result, "reads": history,
                            "raw_sha_by_profile": archived_raw}
        receipt = {**full_http_worker, "sqlite": readback}
        business_db = {name: {"schema_sha256": db["schema_sha256"], "tables": {
            t: (v["rows"], v.get("business_sha256", v["sha256"])) for t, v in db["tables"].items()
        }} for name, db in readback.items()}
        # The catalog's version token is intentionally a location/physical
        # revision. Validate the published token against the actual source file
        # before comparing logical results across scratch destinations.
        catalog_path = paths.mesh_catalog_path(SITE)
        with closing(Database(catalog_path).connect_readonly()) as cat:
            descriptors = {r["mr_id"]: r["safe_folder_name"] for r in cat.execute("SELECT * FROM mr_profiles")}
            for index in cat.execute("SELECT mr_id, source_file_id, source_revision FROM mesh_session_index"):
                index_db = paths.mesh_mr_db_path(SITE, descriptors[index["mr_id"]])
                with closing(Database(index_db).connect_readonly()) as conn:
                    source = conn.execute("SELECT * FROM source_files WHERE id=?", (index["source_file_id"],)).fetchone()
                assert source is not None
                assert index["source_revision"] == catalog_index.MeshCatalogIndexService._source_revision(index_db, dict(source))
        debug_receipt = None
        if args.dump_receipt:
            debug_receipt = {
                **receipt, "sqlite": {
                    key: _sqlite_receipt(paths.site_mesh_root(SITE) / key, root, debug=True)
                    for key in readback
                },
            }
        return {
            "arm": args.arm, "profiled": args.profile,
            "python": sys.version.split()[0], "sqlite_version": sqlite3.sqlite_version,
            "input_sha256": input_sha, "zip_bytes": payload.stat().st_size, "members": members,
            "e2e": e2e, "phases": stats, "stages": profile.receipt(), "trace_counts": dict(profile.sql),
            "peak_process_rss_kib_includes_imports_and_setup": rss,
            "io_delta_kernel": {k: io_end[k] - v for k, v in process_io_start.items()},
            "io_setup_delta_kernel": {k: process_io_start[k] - v for k, v in io_startup.items()},
            "native_calls": profile.native_counts, "native_abi": 1 if args.arm == "archive-rust" else None,
            "native_sha256": FROZEN_NATIVE if args.arm == "archive-rust" else None,
            "complete_receipt_sha256": _digest(receipt, root),
            "all_http_and_worker_fields_sha256": _digest(full_http_worker, root),
            "complete_business_receipt_sha256": _digest({**full_http_worker, "sqlite": business_db}, root),
            "full_http_reads": len(history),
            "all_response_bytes": sum(x["json_bytes"] for x in history.values()),
            "worker_counts": {k: v for k,v in result.items() if "count" in k},
            "sqlite": readback, "raw_sha_by_profile": archived_raw,
            **({"debug_receipt": _canonical(debug_receipt, root)} if args.dump_receipt else {}),
        }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arm", choices=("current", "archive-python", "archive-rust"), default="current")
    ap.add_argument("--snapshots", type=int, default=4000, help="synthetic snapshots per each of two MR profiles")
    ap.add_argument("--archived-parser", type=Path)
    ap.add_argument("--native-extension", type=Path)
    ap.add_argument("--profile", action="store_true", help="instrumented attribution, not the timing sample")
    ap.add_argument("--dump-receipt", action="store_true", help="transient full canonical synthetic DTO evidence")
    args = ap.parse_args()
    if not 120 <= args.snapshots <= 12000:
        ap.error("synthetic snapshots per MR must be 120..12000")
    if (os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test" or
            os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0" or
            os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"):
        ap.error("explicit TEST with production writes and collection disabled is required")
    with TemporaryDirectory(prefix="e17-mesh-rust-test-") as directory:
        result = _run(Path(directory), args)
    print("E17_RECEIPT " + json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
