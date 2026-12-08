"""Preview the three project drafts in the verified Hangde engineering workbook."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from collections import Counter
from pathlib import Path
from io import BytesIO

from openpyxl import load_workbook

from netconsole.core.ap_design_geometry import engineering_references
from netconsole.core.ap_design_workflow import engineering_workflow_error
from netconsole.core.sqlite_utils import configure_sqlite_connection
from netconsole.models.api.rail_ap_design import DesignData, DesignPublish
from netconsole.repositories.ap_design_repository import ApDesignRepository
from netconsole.services.rail_transit.ap_design_workbook import read_design_workbook, write_design_workbook

SOURCE_SHA256 = "3b2d98a1dcf2fb964f80275d66eabf9c8745dbffe5a24a35dac9f6280387eab3"
PHASE_2 = "杭州10号线二期"
PHASE_3 = "杭州10号线三期"
HANGDE = "杭德线"
AUXILIARY_SCOPE = {
    "折返线&存车线": (PHASE_3, "turnback"),
    "岔道": (HANGDE, "switch"),
    "车辆段&停车场地下出入线": (HANGDE, "depot_access"),
    "试车线": (HANGDE, "test_track"),
    "咽喉区&运用库": (HANGDE, "depot_other"),
}


def load_drafts(content: bytes) -> tuple[dict[str, DesignData], dict]:
    if hashlib.sha256(content).hexdigest() != SOURCE_SHA256:
        raise ValueError("工程工作簿与任务附件 SHA-256 不一致")
    parsed = read_design_workbook(content, identity_scope=SOURCE_SHA256)
    source = parsed["data"]
    projects = {
        scope: DesignData(
            stations=[
                row for row in source["stations"]
                if row["source_project"] == scope and row["name"] != "区间风景"
            ],
            left=source["left"],
            right=source["right"],
            project_engineering={
                "source_sha256": SOURCE_SHA256,
                "fiber_quantities": [
                    row for row in source["project_engineering"].get("fiber_quantities", [])
                    if row["source_project"] == scope
                ],
            },
        )
        for scope in (PHASE_2, PHASE_3, HANGDE)
    }
    for line in source["auxiliary"]:
        mapping = AUXILIARY_SCOPE.get(line["source_sheet"])
        if mapping:
            scope, kind = mapping
            projects[scope].auxiliary.append({**line, "type": kind})

    for row in source["points"]:
        point = dict(row)
        sheet = point["source_sheet"]
        if point.get("auxiliary_id"):
            scope = AUXILIARY_SCOPE[sheet][0]
        else:
            scope = point["source_project"]
        draft = projects[scope]
        if point.get("owner_station_id") not in {station["id"] for station in draft.stations}:
            point.pop("owner_station_id", None)
        if sheet == "岔道" and point["source_row"] in range(2, 6):
            point.update(active=False, change_reason="八字桥露天无遮挡，由正线 AP 覆盖")
        if sheet == "咽喉区&运用库" and point["code"] == "CLD-SCX01-06":
            point.update(active=False, change_reason="汇总引用试车线六条明细")
        draft.points.append(point)

    for draft in projects.values():
        data = draft.model_dump()
        if error := engineering_references(data) or engineering_workflow_error(data):
            raise ValueError(error)

    audit = {
        "source_sha256": SOURCE_SHA256,
        "interval_landmark": next(row for row in source["stations"] if row["name"] == "区间风景"),
        "issues": parsed["issues"],
        "counts": {
            scope: dict(Counter(row["source_sheet"] for row in draft.points))
            for scope, draft in projects.items()
        },
        "source_totals": {"phase_2": 90, "phase_3_mainline": 74, "hangde": 498, "depot_access": 18},
        "reconciled_details": {"phase_3_turnback": 10, "hangde_cancelled_switch": 4, "depot_access": 24, "depot_internal": 49},
    }
    return projects, audit


def reconcile_ledger(content: bytes, projects: dict[str, DesignData]) -> dict:
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        rows = workbook["合并命名台账"].values
        header = next(rows)
        required = ("归属站点", "交换机接口", "目标AP名称", "核对结果")
        columns = {key: header.index(key) for key in required}
        codes = {str(point["code"]).strip().casefold() for project in projects.values() for point in project.points}
        result = []
        for index, row in enumerate(rows, start=2):
            if not any(row):
                continue
            values = {key: str(row[pos] or "").strip() for key, pos in columns.items()}
            result.append({
                "row": index,
                **values,
                "exact_design_code": bool(values["目标AP名称"] and values["目标AP名称"].casefold() in codes),
            })
        return {
            "sha256": hashlib.sha256(content).hexdigest(),
            "status_counts": dict(Counter(row["核对结果"] for row in result)),
            "matched_design_code_count": sum(row["exact_design_code"] for row in result),
            "rows": result,
            "engineering_fields_absent": ["curve", "chainage", "direction", "endpoints", "design_quantity"],
        }
    finally:
        workbook.close()


class IsolatedDesignDatabase:
    def connect(self):
        db = sqlite3.connect("file:hangde-design-rehearsal?mode=memory&cache=shared", uri=True)
        db.row_factory = sqlite3.Row
        configure_sqlite_connection(db, foreign_keys=True, temp_store_memory=True)
        return db

    def connect_readonly(self):
        db = self.connect()
        db.execute("PRAGMA query_only = ON")
        return db


def rehearse_drafts(projects: dict[str, DesignData]) -> dict:
    database = IsolatedDesignDatabase()
    repository = ApDesignRepository(database)
    results = {}
    with (
        closing(database.connect()) as anchor,
        closing(sqlite3.connect(":memory:")) as backup,
        closing(sqlite3.connect(":memory:")) as restored,
    ):
        for name, draft in projects.items():
            workspace = repository.create_project(name, DesignData())
            saved = repository.save(workspace.project.id, workspace.version.id, workspace.version.revision, draft)
            preview = repository.publish_preview(saved.project.id, saved.version.id, saved.version.revision)
            published = repository.publish(
                saved.project.id,
                saved.version.id,
                DesignPublish(
                    revision=saved.version.revision,
                    explicit_confirmation=True,
                    expected_published_version_id=preview.expected_published_version_id,
                ),
            )
            content = write_design_workbook(published.version.data.model_dump(), project_name=name)
            roundtrip = read_design_workbook(content)["data"]["points"]
            if {row["id"] for row in roundtrip} != {row["id"] for row in published.version.data.points}:
                raise ValueError(f"{name} 导出点位 ID 不一致")
            results[name] = {
                "status": published.version.status,
                "point_count": len(roundtrip),
                "export_sha256": hashlib.sha256(content).hexdigest(),
            }
        anchor.backup(backup)
        backup.backup(restored)
        if list(anchor.iterdump()) != list(restored.iterdump()):
            raise ValueError("隔离单库回灌读回不一致")
        if restored.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("回灌库完整性检查失败")
        if restored.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("回灌库存在外键违规")
    return {"projects": results, "backup_restore_verified": True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--rehearse", action="store_true")
    args = parser.parse_args()
    projects, audit = load_drafts(args.file.read_bytes())
    if args.ledger:
        audit["ledger"] = reconcile_ledger(args.ledger.read_bytes(), projects)
    if args.rehearse:
        audit["rehearsal"] = rehearse_drafts(projects)
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
