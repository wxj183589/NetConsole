"""Preview or apply a reconciled historical workbook in the development authority."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from netconsole.application.rail_transit.ap_design_application_service import RailApDesignApplicationService
from netconsole.core.paths import PathResolver
from netconsole.services.rail_transit.base_data_query_service import RailTransitBaseDataQueryService
from netconsole.services.rail_transit.base_data_write_guard import BaseDataWriteGuard
from netconsole.services.site_manager import SiteManager


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--site", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--full-name", required=True)
    parser.add_argument("--source-version", required=True)
    parser.add_argument("--source-date", required=True)
    parser.add_argument("--source-status", required=True)
    parser.add_argument("--imported-by", required=True)
    parser.add_argument("--alias", action="append", default=[])
    parser.add_argument("--station-evidence", action="append", default=[])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backfill-distance", action="store_true", help="仅按原始工作簿补录现有发布版本缺失的前序 AP 距离")
    parser.add_argument("--backfill-chainage-prefix", action="store_true", help="仅按原始工作簿补录现有发布版本缺失的线路公里标前缀")
    parser.add_argument("--backfill-distance-display", action="store_true", help="仅按原始工作簿补录现有发布版本缺失的精确公式距离显示值")
    parser.add_argument("--backfill-geometry-version", action="append", default=[], metavar="UUID",
                        help="按原始工作簿核对指定设计版本的辅助线路和断链投影元数据，可重复指定")
    parser.add_argument("--geometry-fingerprint", default="", help="几何元数据补录预览的指纹")
    args = parser.parse_args()
    if args.backfill_geometry_version:
        if args.backfill_distance or args.backfill_chainage_prefix or args.backfill_distance_display:
            parser.error("几何投影元数据补录须独立执行")
        if args.apply and not args.geometry_fingerprint:
            parser.error("应用几何补录前须使用预览指纹")
    elif args.geometry_fingerprint:
        parser.error("预览指纹须与指定设计版本一并使用")
    dev_root = Path(r"D:\NetConsoleData-dev")
    if dev_root.resolve() != dev_root or not dev_root.is_dir():
        parser.error("真实开发数据根不存在或指向其他路径")
    paths = PathResolver(data_root=dev_root)
    site = SiteManager(paths).validate_site_name(args.site)
    site_path = paths.site_dir(site)
    db_path = paths.site_db_path(site)
    if site_path.resolve() != site_path or db_path.resolve() != db_path or not db_path.is_file():
        parser.error("局点数据库不存在或路径被重定向")
    aliases = dict(item.split("=", 1) for item in args.alias)
    if aliases and not args.station_evidence:
        parser.error("工程别名必须附经确认的来源")
    identity = {
        "filename": args.file.name, "full_name": args.full_name, "sha256": args.sha256,
        "source_version": args.source_version, "source_date": args.source_date, "source_status": args.source_status,
        "imported_at": datetime.now(UTC).isoformat(), "imported_by": args.imported_by,
    }
    service = RailApDesignApplicationService(paths, guard=BaseDataWriteGuard(
        paths, feature_enabled=True, write_enabled=args.apply, real_write_enabled=args.apply,
    ))
    data, result = service.ingest_historical_workbook(
        site, args.project, args.file.read_bytes(), identity=identity,
        nodes=RailTransitBaseDataQueryService(paths).infrastructure(site).nodes,
        aliases=aliases, evidence=args.station_evidence, apply=args.apply, backfill_distance=args.backfill_distance,
        backfill_chainage_prefix=args.backfill_chainage_prefix,
        backfill_distance_display=args.backfill_distance_display,
        geometry_version_ids=args.backfill_geometry_version, geometry_fingerprint=args.geometry_fingerprint,
    )
    print(json.dumps({
        **result, "site_id": site,
        "stations": data.stations, "uncertain": [row["code"] for row in data.points if row.get("uncertain")],
        "interval_pending": [row["code"] for row in data.points if row.get("interval_source") == "pending"],
        "identity": identity,
    }, ensure_ascii=False, indent=2))
    return 2 if result["state"] == "conflict" else 0


if __name__ == "__main__":
    raise SystemExit(main())
