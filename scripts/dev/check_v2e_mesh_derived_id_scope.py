"""E21: isolated product MESH responses and workbook projection under bulk vs append."""
from __future__ import annotations

import json
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from zipfile import ZipFile

from scripts.dev import benchmark_v2e_mesh_existing_history as bench

from openpyxl import load_workbook
from netconsole.services.mesh_analysis_excel_report import MeshAnalysisExcelReportExporter
from netconsole.services.mesh_analysis_report import MeshAnalysisReportService, MeshReportOptions

base = bench.base


def zip_inputs(root):
    fixtures = root / "fixtures"
    fixtures.mkdir()
    drafts = []
    for ordinal, count in ((1, 22), (2, 27)):
        bucket = fixtures / str(ordinal)
        bucket.mkdir()
        archive, _ = base._fixture(bucket, count)
        with ZipFile(archive) as source:
            ct = source.read("01CTmeshlog.log")
        drafts.append((f"{ordinal}/01CTmeshlog.log", ct))
    output = {}
    for name, inputs in (("full", drafts), ("old", drafts[:1]), ("increment", drafts[1:])):
        path = fixtures / f"{name}.zip"
        with ZipFile(path, "w") as target:
            for filename, value in inputs:
                target.writestr(filename, value)
        output[name] = path
    return output, [base._sha(raw) for _, raw in drafts]


def import_zip(lab, path, expected):
    paths, __, client, adapter = lab
    with path.open("rb") as data:
        preview = base._response(client.post(base.URL + "/bundles/preview", files={
            "file": (path.name, data, "application/zip"),
        }), 200)["payload"]
    choice = [{field: entry[field] for field in ("member_id", "train_number", "role")} |
              {"profile_id": entry["selected_profile_id"]} for entry in preview["items"]]
    assert len(choice) == expected and all(row["profile_id"] for row in choice)
    accepted = base._response(client.post(base.URL + "/bundles/import", json={
        "preview_id": preview["preview_id"], "mappings": choice, "explicit_confirmation": True,
    }), 202)["payload"]
    job = adapter.jobs[accepted["task_id"]]
    assert job.task_type == "mesh_bundle_import"
    context = base.JobContext(job.job_id, job.task_type, dict(job.params), None, None, paths)
    worker = base.get_handler(job.task_type)
    result = worker(context)
    assert result["imported_count"] == expected and result["duplicate_count"] == 0
    adapter.complete(job.job_id, result)
    retry = worker(context)
    assert retry["idempotent"] and retry["imported_count"] == 0
    return result["created_session_ids"]


def workbook(paths, session, name, folder):
    service = base.MeshAnalysisQueryService(paths)
    ctx = service._context(base.SITE, session)
    options = MeshReportOptions(source_file_id=ctx.detail_source_id, export_mode="business")
    report = MeshAnalysisReportService(ctx.detail_db, ctx.mr_name).build_report(options)
    output = MeshAnalysisExcelReportExporter().export(report, folder / (name + ".xlsx"))
    with closing(load_workbook(output, read_only=True, data_only=True)) as book:
        sheets = ("主链路建链顺序", "主链路切换分析")
        return {name: list(book[name].values) for name in sheets}


def observe(lab, session, name, folder):
    paths, profiles, client, _ = lab
    root = base.URL + "/sessions/" + quote(session, safe="")

    def get(suffix, **params):
        return base._response(client.get(root + suffix, params={"site_id": base.SITE, **params}), 200)["payload"]

    raw, = get("/raw-sources")
    raw_sha = raw["raw_sha256"]
    assert raw_sha in bench.stored_files(paths, profiles).values()
    events = get("/switch-events")
    assert 1 < events["total"] < 100 and len(events["items"]) == events["total"]
    paged = [get("/switch-events", page=page, page_size=1) for page in range(1, events["total"] + 2)]
    assert all(view["total"] == events["total"] for view in paged)
    assert [row for view in paged for row in view["items"]] == events["items"]
    timeline = get("/timeline")
    assert timeline["total"] == len(timeline["items"])
    for limit in (1, min(3, timeline["total"])):
        clipped = get("/timeline", limit=limit)
        assert clipped == {"total": timeline["total"], "items": timeline["items"][:limit]}
    chart = get("/charts/active-path", radio=1, max_points=100)
    assert chart["events"] and len({row["event_id"] for row in chart["events"]}) == len(chart["events"])
    default_build = get("/active-build-order", page=1, page_size=100, sort_order="asc")
    # Use the same selector as Vue ("查看建链顺序"), not the event/segment ROWID.
    ordered_selection = []
    for event in chart["events"][:2]:
        result = get("/active-build-order", page=1, page_size=100, sort_order="asc",
                     radio=event["local_radio"], time_from=event["timestamp"], time_to=event["timestamp"])
        rows = result["items"]
        chosen = next((row for row in rows if row["sequence"] == event["segment_sequence"]), None)
        assert chosen is not None
        ordered_selection.append(chosen)

    assert [row["event_id"] for row in events["items"]]
    assert all(type(row["event_id"]) is int and 0 < row["event_id"] <= (1 << 63) - 1 for row in events["items"])
    assert all(type(row["segment_id"]) is int and 0 < row["segment_id"] <= (1 << 63) - 1 for row in timeline["items"])
    assert any(row["from_identity_status"] == row["to_identity_status"] == "unresolved" and
               row["from_ap_name"] is None and row["to_ap_name"] is None for row in events["items"])
    structure = client.app.openapi()["paths"]
    for resource in ("switch-events", "timeline", "charts/active-path"):
        params = structure[base.URL + "/sessions/{session_id}/" + resource]["get"]["parameters"]
        assert not ({"event_id", "segment_id"} & {item["name"] for item in params})
    book = workbook(paths, session, name, folder)
    # Content comes from actual Excel worksheet values, not whole-file XML/ZIP timestamps.
    assert len(book["主链路切换分析"]) > 4, book["主链路切换分析"]
    return raw_sha, {
        "events": events, "timeline": timeline, "chart_events": chart["events"], "build_order": default_build,
        "vue_selected": ordered_selection, "report_rows": book,
    }


def remove_snapshot_ids(payload):
    if isinstance(payload, dict):
        return {k: remove_snapshot_ids(v) for k, v in payload.items()
                if k not in {"event_id", "segment_id", "query_duration_ms", "query_id"}}
    if isinstance(payload, list):
        return [remove_snapshot_ids(row) for row in payload]
    return payload


def run():
    with TemporaryDirectory(prefix="e21-mesh-ids-") as scratch:
        root = Path(scratch)
        source, shas = zip_inputs(root)
        clean, append = root / "clean", root / "append"
        clean.mkdir()
        append.mkdir()
        with ExitStack() as append_stack:
            base._determinism(append_stack)
            app = bench.prepare(append, append_stack)
            old, = import_zip(app, source["old"], 1)
            old_source, before = observe(app, old, "before", append)
            assert old_source == shas[0]
            fresh, = import_zip(app, source["increment"], 1)
            assert fresh != old
            after = dict(observe(app, session, name, append) for session, name in ((old, "after-old"), (fresh, "after-new")))
        with ExitStack() as clean_stack:
            base._determinism(clean_stack)
            lab = bench.prepare(clean, clean_stack)
            sessions = import_zip(lab, source["full"], 2)
            bulk = dict(observe(lab, session, str(idx), clean) for idx, session in enumerate(sessions))
        assert set(bulk) == set(after) == set(shas)
        assert remove_snapshot_ids(before) == remove_snapshot_ids(after[old_source])
        assert remove_snapshot_ids(bulk) == remove_snapshot_ids(after)
        first_after = [after[digest]["events"]["items"][0] for digest in shas]
        traits = ("timestamp", "event_type", "local_radio", "from_peer_mac", "to_peer_mac")
        assert tuple(first_after[0][k] for k in traits) == tuple(first_after[1][k] for k in traits)
        original = before["events"]["items"][0]
        assert original["event_id"] != first_after[0]["event_id"]
        assert before["timeline"]["items"][0]["segment_id"] != after[old_source]["timeline"]["items"][0]["segment_id"]
        return {
            "baseline": "cee2bf7be8245d072820e315484ccf4733ab6c5e",
            "source_sha256": shas, "old_event_id_before_after": [original["event_id"], first_after[0]["event_id"]],
            "old_first_segment_id_before_after": [before["timeline"]["items"][0]["segment_id"],
                                                  after[old_source]["timeline"]["items"][0]["segment_id"]],
            "similar_distinct_event": {key: first_after[0][key] for key in traits},
            "event_count_by_raw_sha256": {sha: row["events"]["total"] for sha, row in after.items()},
            "segment_count_by_raw_sha256": {sha: row["timeline"]["total"] for sha, row in after.items()},
            "bulk_complete": base._digest(bulk, root), "incremental_complete": base._digest(after, root),
            "old_complete_before": base._digest(before, root),
            "old_complete_after": base._digest(after[old_source], root),
            "semantic_rows_and_report_sha256": base._digest(remove_snapshot_ids(after), root),
        }


if __name__ == "__main__":
    print("E21_RECEIPT " + json.dumps(run(), ensure_ascii=False, sort_keys=True))
