"""E20 isolated TEST: real MESH ZIP Worker with prior history and fixed increment."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack, closing
from functools import wraps
import gzip
import json
from pathlib import Path
import resource
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns, thread_time_ns
from urllib.parse import quote
from unittest.mock import patch
from zipfile import ZipFile

from scripts.dev import benchmark_v2e_mesh_archive_rust as base


def history_zip(root, n):
    path, _ = base._fixture(root, n)
    old = root / "older-01-mesh.zip"
    with ZipFile(path) as src, ZipFile(old, "w") as dest:
        for info in src.infolist():
            value = src.read(info)
            zipped = info.filename.endswith(".gz")
            value = (gzip.decompress(value) if zipped else value).replace(b"2026/10/20", b"2026/10/19")
            dest.writestr(info, gzip.compress(value, mtime=0) if zipped else value)
    return old


class _BackupConnection:
    def __init__(self, connection, progress):
        self.actual = connection
        self.progress = progress

    def __getattr__(self, name):
        return getattr(self.actual, name)

    def backup(self, target, *args, **kwargs):
        return self.actual.backup(target.actual, *args, progress=self.progress, **kwargs)


def install_attribution(stack):
    module = base.bundle
    native_sql, native_backup, native_copy = module.sqlite3, module._sqlite_backup, module.shutil.copy2
    samples = defaultdict(list)
    active = []

    class SQLiteProxy:
        def __getattr__(self, name):
            return getattr(native_sql, name)

        def connect(self, *args, **kwargs):
            db = native_sql.connect(*args, **kwargs)
            return _BackupConnection(db, active[-1]) if active else db

    def bucket(path):
        for part in path.parts:
            if part.startswith(".") and part.endswith((".staging", ".rollback")):
                return part.rsplit(".", 1)[-1]
        return "visible"

    def timing(start, cpu):
        return {"wall_ms": round((perf_counter_ns() - start) / 1e6, 3),
                "thread_cpu_ms": round((thread_time_ns() - cpu) / 1e6, 3)}

    def backup(source, target):
        steps = []
        active.append(lambda status, left, total: steps.append((status, left, total)))
        start, cpu = perf_counter_ns(), thread_time_ns()
        try:
            native_backup(source, target)
        finally:
            active.pop()
        stats = timing(start, cpu)
        # Same native SQLite backup, including default unlimited pages per step.
        # Progress supplies logical copied pages, not device reads/writes.
        assert steps and steps[-1][1] == 0 and steps[-1][2] > 0
        samples["backups"].append({
            "from": bucket(source), "to": bucket(target), "kind": source.name,
            "pages": steps[-1][2], "completed_page_image_bytes": target.stat().st_size, **stats,
        })

    def copy2(source, target, *args, **kwargs):
        start, cpu = perf_counter_ns(), thread_time_ns()
        value = native_copy(source, target, *args, **kwargs)
        stats = timing(start, cpu)
        if "raw" in Path(source).parts or Path(source).name == "source.zip":
            samples["copies"].append({"from": bucket(Path(source)), "to": bucket(Path(target)),
                                      "kind": "zip" if Path(source).name == "source.zip" else "raw",
                                      "bytes": Path(value).stat().st_size, **stats})
        return value

    def bind(owner, attr, label):
        native = getattr(owner, attr)

        @wraps(native)
        def counted(*args, **kwargs):
            start, cpu = perf_counter_ns(), thread_time_ns()
            try:
                return native(*args, **kwargs)
            finally:
                samples[label].append(timing(start, cpu))
        stack.enter_context(patch.object(owner, attr, counted))

    stack.enter_context(patch.object(module, "sqlite3", SQLiteProxy()))
    stack.enter_context(patch.object(module, "_sqlite_backup", backup))
    stack.enter_context(patch.object(module.shutil, "copy2", copy2))
    bind(module.MeshBundleImportService, "_prepare_transaction", "stage_snapshot")
    bind(module.MeshBundleImportService, "_import_staging_profiles", "stage_business")
    bind(module.MeshBundleImportService, "_rewrite_staging_paths", "provenance_rewrite")
    bind(module.MeshBundleImportService, "_checkpoint_tree", "checkpoint")
    bind(module.MeshBundleImportService, "_commit_transaction", "publication")
    bind(base.mr_repository.MeshMrRepository, "rebuild_derived_analysis", "derived_computation")
    bind(base.storage.MeshStorageService, "archive_raw_file_with_metadata", "increment_raw_archive")
    return samples


def prepare(root, stack):
    paths = base.PathResolver(app_root=root, data_root=root / "data")
    base.Database(paths.site_db_path(base.SITE)).initialize()
    store = base.storage.MeshStorageService(base.SITE, paths)
    profiles = [store.create_mr_profile(f"01-MR-{role}") for role in ("CT", "CW")]
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.app_config_path.write_text(json.dumps({"current_site": base.SITE}), encoding="utf-8")
    app = base.create_app(base.RuntimeMode.TEST, paths=paths, agent_service=base._NoopAsyncService(),
                          traffic_service=base._NoopAsyncService(), frontend_dist=root / "no-frontend")
    adapter = base.FakeLocalProcessAdapter(app.state.task_service)
    app.state.mesh_bundle_application_service.process_adapter = adapter
    client = base.TestClient(app)
    stack.callback(client.close)
    return paths, profiles, client, adapter


def ingest(client, adapter, paths, archive, times):
    def upload():
        with archive.open("rb") as file:
            return base._response(client.post(base.URL + "/bundles/preview", files={
                "file": (archive.name, file, "application/zip"),
            }), 200)
    preview = base._span(times, "preview", upload)
    mappings = [{
        "member_id": item["member_id"], "train_number": item["train_number"],
        "role": item["role"], "profile_id": item["selected_profile_id"],
    } for item in preview["payload"]["items"]]
    assert len(mappings) == 2 and all(row["profile_id"] for row in mappings)
    confirm = base._span(times, "confirm", lambda: base._response(client.post(base.URL + "/bundles/import", json={
        "preview_id": preview["payload"]["preview_id"], "mappings": mappings, "explicit_confirmation": True,
    }), 202))
    job = adapter.jobs[confirm["payload"]["task_id"]]
    assert job.task_type == "mesh_bundle_import"
    context = base.JobContext(job.job_id, job.task_type, dict(job.params), None, None, paths)
    handler = base.get_handler(job.task_type)
    result = base._span(times, "worker", lambda: handler(context))
    base._span(times, "completion", lambda: adapter.complete(job.job_id, result))
    return {"preview": preview, "confirm": confirm, "worker": result}, context, handler


def visible(client, sessions, *, top):
    result = {}
    if top:
        for suffix in ("/summary", "/profiles", "/sessions"):
            result[suffix] = base._response(client.get(base.URL + suffix, params={"site_id": base.SITE}), 200)
    for session in sessions:
        for suffix, params in [
            ("", {}), ("/links", {"page_size": 100}), ("/links", {"page": 10000, "page_size": 50}),
            ("/switch-events", {}), ("/charts/active-path", {"radio": 1, "max_points": 250}),
            ("/rssi", {"radio": 1, "max_points": 250}), ("/timeline", {}), ("/raw-sources", {}),
        ]:
            route = f"/sessions/{quote(session, safe='')}{suffix}"
            result[route + json.dumps(params, sort_keys=True)] = base._response(
                client.get(base.URL + route, params={"site_id": base.SITE, **params}), 200)
    return result


def stored_files(paths, profiles):
    result = {}
    for profile in profiles:
        raw = paths.mesh_mr_raw_dir(base.SITE, profile.safe_folder_name)
        for entry in raw.rglob("*"):
            if entry.is_file():
                result[profile.display_name + "/" + entry.relative_to(raw).as_posix()] = base._file_sha(entry)
    return result


def run(root, old_size, profile):
    old = history_zip(root, old_size)
    inc, inc_members = base._fixture(root, 140)
    old_sha, inc_sha = base._file_sha(old), base._file_sha(inc)
    with ZipFile(old) as archive:
        old_members = sorted(base._sha(archive.read(name)) for name in archive.namelist())
    with ExitStack() as stack:
        base._determinism(stack)
        paths, profiles, client, adapter = prepare(root, stack)
        old_result, _, _ = ingest(client, adapter, paths, old, {})
        assert old_result["worker"]["imported_count"] == 2
        old_ids = old_result["worker"]["created_session_ids"]
        prior_http = visible(client, old_ids, top=False)
        prior_raw = stored_files(paths, profiles)
        assert sorted(prior_raw.values()) == old_members
        times = {}
        with ExitStack() as probes:
            phases = install_attribution(probes) if profile else {}
            proc = base._io_stats()
            start, cpu = perf_counter_ns(), process_time_ns()
            inc_result, job, handler = ingest(client, adapter, paths, inc, times)
            ids = inc_result["worker"]["created_session_ids"]
            assert inc_result["worker"]["imported_count"] == 2 and not set(old_ids) & set(ids)
            all_http = base._span(times, "visible_queries", lambda: visible(client, old_ids + ids, top=True))
            wall_ms = round((perf_counter_ns() - start) / 1e6, 3)
            cpu_ms = round((process_time_ns() - cpu) / 1e6, 3)
            io_end = base._io_stats()
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # No tail/perf attribution from verification itself.
        repeat = handler(job)
        assert repeat["idempotent"] and repeat["imported_count"] == 0
        old_after_http = {key: all_http[key] for key in prior_http}
        changed = [key for key in prior_http if old_after_http[key] != prior_http[key]]
        # Existing rebuild reallocates derived event/segment table IDs.
        # Preserve those actual response fields in the equality receipts; separately
        # verify unchanged facts aside from those allocation/serialization observations.
        def old_facts(value):
            if isinstance(value, dict):
                return {k: old_facts(v) for k, v in value.items()
                        if k not in {"event_id", "segment_id", "payload_bytes", "json_bytes"}}
            if isinstance(value, list):
                return [old_facts(item) for item in value]
            return value

        assert old_facts(old_after_http) == old_facts(prior_http)
        assert all("switch-events" in key or "/charts/active-path" in key or "/timeline" in key for key in changed)
        raw = stored_files(paths, profiles)
        assert all(raw[key] == sha for key, sha in prior_raw.items())
        assert sorted(raw.values()) == sorted(old_members + [m["raw_sha256"] for m in inc_members])
        assert inc_sha == base._file_sha(inc) and old_sha == base._file_sha(old)
        module = base.bundle
        service = module.MeshBundleImportService(base.SITE, paths)
        assert base._file_sha(service._bundle_dir(inc_sha) / "source.zip") == inc_sha
        assert base._file_sha(service._bundle_dir(old_sha) / "source.zip") == old_sha
        with closing(base.Database(paths.mesh_catalog_path(base.SITE)).connect_readonly()) as cat:
            descriptors = {row["mr_id"]: row["safe_folder_name"] for row in cat.execute("SELECT * FROM mr_profiles")}
            revisions = cat.execute("SELECT mr_id, source_file_id, source_revision FROM mesh_session_index").fetchall()
            assert len(revisions) == 4
            for index in revisions:
                db = paths.mesh_mr_db_path(base.SITE, descriptors[index["mr_id"]])
                with closing(base.Database(db).connect_readonly()) as detail:
                    source = detail.execute("SELECT * FROM source_files WHERE id=?", (index["source_file_id"],)).fetchone()
                assert index["source_revision"] == base.catalog_index.MeshCatalogIndexService._source_revision(db, dict(source))
        evidence = {"responses": inc_result, "read": all_http, "old_read": prior_http, "repeat": repeat, "raw": raw}
        sqlite = {}
        for path in paths.site_mesh_root(base.SITE).rglob("*.sqlite"):
            key = path.relative_to(paths.site_mesh_root(base.SITE))
            if not any(part.startswith(".") for part in key.parts):
                sqlite[key.as_posix()] = base._sqlite_receipt(path, root)
        logical = {name: {"schema": data["schema_sha256"], "tables": {
            key: [row["rows"], row.get("business_sha256", row["sha256"])]
            for key, row in data["tables"].items()
        }} for name, data in sqlite.items()}
        return {
            "old_snapshots_per_mr": old_size, "old_zip": {"bytes": old.stat().st_size, "sha256": old_sha},
            "fixed_increment_zip": {"bytes": inc.stat().st_size, "sha256": inc_sha},
            "complete_response_receipt_sha256": base._digest(evidence, root),
            "complete_business_sqlite_and_response_sha256": base._digest({**evidence, "sqlite": logical}, root),
            "complete_physical_receipt_sha256": base._digest({**evidence, "sqlite": sqlite}, root),
            "old_raw_sha256": old_members, "new_raw_sha256": [row["raw_sha256"] for row in inc_members],
            "old_query_count": len(prior_http), "post_query_count": len(all_http),
            "old_queries_changed_derived_ids_or_sizes": len(changed),
            "worker_new_count": inc_result["worker"]["imported_count"],
            "worker_increment_links": inc_result["worker"]["parsed_record_count"],
            "replay_new_count": repeat["imported_count"],
            "peak_process_rss_kib_includes_prior_history_and_setup": rss, "e2e_wall_ms": wall_ms,
            "e2e_process_cpu_ms": cpu_ms, "phases": times,
            "inc_io": {key: io_end[key] - value for key, value in proc.items()},
            "probe": phases,
        }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--old-snapshots", type=int, choices=(140, 1800), required=True)
    ap.add_argument("--profile", action="store_true")
    args = ap.parse_args()
    with TemporaryDirectory(prefix="e20-existing-mesh-history-") as dst:
        row = run(Path(dst), args.old_snapshots, args.profile)
    print("E20_RECEIPT " + json.dumps(row, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
