"""E19: attribute byte reads in the default Python MESH preview-confirm-worker path."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack
from functools import wraps
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns, thread_time_ns
from types import SimpleNamespace
from unittest.mock import patch

from scripts.dev import benchmark_v2e_mesh_archive_rust as e17


def observe(stack):
    stages = defaultdict(list)
    state = {"inspect_count": 0, "in_hash": False, "in_inspect": ""}
    bundle = e17.bundle
    service = bundle.MeshBundleImportService
    original_inspect = service.inspect
    original_hash = bundle._sha256_file
    original_stream_hash = bundle._sha256_stream
    original_copy = bundle._copy_limited

    @wraps(original_inspect)
    def inspect(*args, **kwargs):
        state["inspect_count"] += 1
        state["in_inspect"] = ("preview_scan", "confirm_scan", "worker_scan")[state["inspect_count"] - 1]
        try:
            return original_inspect(*args, **kwargs)
        finally:
            state["in_inspect"] = ""

    @wraps(original_hash)
    def hash_path(path):
        caller = sys._getframe(1).f_code.co_name
        dest = {
            "extract": "extracted_member_verify_read",
            "import_approved_preview": "extracted_member_provenance_rehash",
            "_finalize_archive": "final_zip_verify_read",
            "inspect": state["in_inspect"] + "_whole_zip_hash",
        }.get(caller)
        if dest is None:
            return original_hash(path)
        state["in_hash"] = True
        cpu, wall = thread_time_ns(), perf_counter_ns()
        try:
            result = original_hash(path)
            wall, cpu = perf_counter_ns() - wall, thread_time_ns() - cpu
            stages[dest].append({
                "read_bytes": state.pop("bytes"),
                "wall_us": round(wall / 1000, 3),
                "thread_cpu_us": round(cpu / 1000, 3),
            })
            return result
        finally:
            state["in_hash"] = False

    @wraps(original_stream_hash)
    def hash_stream(stream):
        result = original_stream_hash(stream)
        if state["in_hash"]:
            # The actual binary FD's offset after reading to EOF from byte zero.
            state["bytes"] = stream.tell()
        return result

    @wraps(original_copy)
    def copy_member(*args, **kwargs):
        cpu, wall = thread_time_ns(), perf_counter_ns()
        length = original_copy(*args, **kwargs)
        wall, cpu = perf_counter_ns() - wall, thread_time_ns() - cpu
        stages["zip_extract_copy"].append({
            "copied_bytes": length, "wall_us": round(wall / 1000, 3),
            "thread_cpu_us": round(cpu / 1000, 3),
        })
        return length

    def count_metadata(owner, label):
        native = owner.inspect_mesh_log_path

        @wraps(native)
        def inspect_path(*args, **kwargs):
            cpu, wall = thread_time_ns(), perf_counter_ns()
            result = native(*args, **kwargs)
            wall, cpu = perf_counter_ns() - wall, thread_time_ns() - cpu
            stages[label].append({"wall_us": round(wall / 1000, 3),
                                  "thread_cpu_us": round(cpu / 1000, 3)})
            return result
        stack.enter_context(patch.object(owner, "inspect_mesh_log_path", inspect_path))

    stack.enter_context(patch.object(service, "inspect", inspect))
    stack.enter_context(patch.object(bundle, "_sha256_file", hash_path))
    stack.enter_context(patch.object(bundle, "_sha256_stream", hash_stream))
    stack.enter_context(patch.object(bundle, "_copy_limited", copy_member))
    count_metadata(bundle, "staging_status_metadata_scan")
    count_metadata(e17.importer, "member_import_metadata_scan")
    return stages


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--snapshots", type=int, required=True, choices=(140, 2500))
    cli.add_argument("--profile-staged-reads", action="store_true")
    opt = cli.parse_args()
    args = SimpleNamespace(snapshots=opt.snapshots, arm="current", archived_parser=None,
                           native_extension=None, dump_receipt=False, profile=False)
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory(prefix="e19-mesh-staged-reads-")))
        attribution = observe(stack) if opt.profile_staged_reads else {}
        result = e17._run(root, args)
    if opt.profile_staged_reads:
        assert set(attribution) == {
            "preview_scan_whole_zip_hash", "confirm_scan_whole_zip_hash", "worker_scan_whole_zip_hash",
            "extracted_member_verify_read", "extracted_member_provenance_rehash", "zip_extract_copy",
            "final_zip_verify_read", "staging_status_metadata_scan", "member_import_metadata_scan",
        }
        assert [r["read_bytes"] for r in attribution["extracted_member_verify_read"]] == [
            r["read_bytes"] for r in attribution["extracted_member_provenance_rehash"]
        ] == [r["copied_bytes"] for r in attribution["zip_extract_copy"]]
    # Never retain temporary DB rows, original logs or a full synthetic API response.
    row = {key: result[key] for key in (
        "input_sha256", "zip_bytes", "members", "e2e", "phases",
        "peak_process_rss_kib_includes_imports_and_setup", "io_delta_kernel",
        "complete_receipt_sha256", "all_http_and_worker_fields_sha256",
        "complete_business_receipt_sha256", "full_http_reads", "all_response_bytes",
        "worker_counts", "raw_sha_by_profile",
    )}
    row.update(snapshots=opt.snapshots, attribution=attribution)
    print("E19_RECEIPT " + json.dumps(row, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
