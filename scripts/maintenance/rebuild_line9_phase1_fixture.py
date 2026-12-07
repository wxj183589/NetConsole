"""Rebuild the Line 9 phase-one fixture using its manifest and NetConsole repositories."""

import argparse
import hashlib
import json
from contextlib import closing
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.api.rail_ap_design import DesignData
from netconsole.repositories.ap_design_repository import ApDesignRepository
from netconsole.repositories.rail_transit_base_data_repository import RailTransitBaseDataRepository
from netconsole.services.rail_transit.ap_design_workbook import read_design_workbook, write_design_workbook

SITE = "line9-phase1"


def rebuild(root: Path, reset: bool, database_root: Path | None = None) -> dict:
    root = root.resolve(strict=True)
    if tuple(part.lower() for part in root.parts[-3:]) != ("test-data", "netconsole", "line9-phase1-490"):
        raise ValueError("只允许在指定的 line9-phase1-490 隔离数据根重建")
    source = (root / "staging" / "line9-phase1-source").resolve(strict=True)
    if not source.is_relative_to(root):
        raise ValueError("数据集来源路径被重定向")
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    for name, sha256 in manifest["files"].items():
        path = (source / name).resolve(strict=True)
        if not path.is_relative_to(source) or hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
            raise ValueError(f"数据集文件校验失败：{name}")
    def read(name: str):
        return json.loads((source / name).read_text(encoding="utf-8"))
    data = DesignData.model_validate(read("design.json"))
    sections = read("formal-intervals.json")
    stations = read("stations.json")
    verified = [station for station in stations if station["status"] == "verified"]
    if database_root is not None:
        database_root = database_root.resolve()
        if database_root.parent != root.parent or database_root.name != "line9-phase2-acceptance":
            raise ValueError("Phase 2 验收库必须是同一测试容器中的 line9-phase2-acceptance")
    paths = PathResolver(data_root=database_root or root)
    db_path = paths.site_db_path(SITE)
    if db_path.resolve() != db_path:
        raise ValueError("隔离数据库路径被重定向")
    if reset:
        for suffix in ("-wal", "-shm", ""):
            path = db_path.with_name(db_path.name + suffix)
            if path.resolve() != path:
                raise ValueError("隔离数据库附件路径被重定向")
            path.unlink(missing_ok=True)
    database = Database(db_path)
    database.initialize()
    base = RailTransitBaseDataRepository(paths)
    with closing(database.connect()) as conn, conn:
        for station in verified:
            uid = station["station_uid"]
            conn.execute("INSERT OR IGNORE INTO rail_infra_node VALUES (?, 'station', ?, ?)",
                         (uid, station["code"], station["official_name"]))
            if station["engineering_name"] != station["official_name"]:
                alias_id = str(uuid5(NAMESPACE_URL, f"{uid}:engineering:{station['engineering_name']}"))
                conn.execute(
                    "INSERT OR IGNORE INTO rail_infra_node_name(name_id,node_uid,name,name_type,source) "
                    "VALUES (?,?,?,'engineering',?)",
                    (alias_id, uid, station["engineering_name"], station.get("mapping_source", {}).get("file", "V1.7")),
                )
            base._replace_metadata_row(conn, SITE, "station", "", {
                "station_id": uid, "node_uid": uid, "name": station["official_name"], "code": station["code"],
                "sort_order": station["sequence"], "path_code": "MAIN", "participates_in_direction": True,
                "enabled": True, "center_mileage_m": station["left_m"],
            })
        for pair in sections:
            for section in pair.get("sections", []):
                base._replace_metadata_row(conn, SITE, "section", "", section)
    repository = ApDesignRepository(database)
    imported = repository.ingest_published_workbook("杭州地铁9号线一期", data, apply=True)
    if imported["state"] not in {"exists", "published"}:
        raise ValueError(f"隔离数据库包含不一致的设计：{imported['state']}")
    reloaded = repository.workspace(imported["project_id"]).version.data
    restored = read_design_workbook(write_design_workbook(reloaded.model_dump()))["data"]
    expected = {point["id"]: point for point in data.points}
    if len(expected) != 490 or {point["id"] for point in restored["points"]} != expected.keys():
        raise ValueError("490 点身份重建或 Excel 往返失败")
    with closing(database.connect_readonly()) as conn:
        count, distinct = conn.execute(
            "SELECT count(*), count(DISTINCT section_id) FROM ap_extension_points WHERE belong_type = '__base_section__'",
        ).fetchone()
        if count != distinct or count != sum(len(pair.get("sections", [])) for pair in sections):
            raise ValueError("正式区段数量或身份不一致")
    return {**imported, "verified_stations": len(verified), "directional_sections": count}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--reset", action="store_true", help="关闭使用本数据集的 Electron 后，仅重建该隔离库")
    parser.add_argument("--database-root", type=Path, help="使用独立 Phase 2 验收库")
    args = parser.parse_args()
    print(json.dumps(rebuild(args.root, args.reset, args.database_root), ensure_ascii=False))


if __name__ == "__main__":
    main()
