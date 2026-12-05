"""Preview or apply a reconciled historical workbook in the development authority."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from netconsole.application.rail_transit.ap_design_application_service import RailApDesignApplicationService
from netconsole.core.paths import PathResolver
from netconsole.services.rail_transit.ap_design_historical_import import prepare_historical_design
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
    args = parser.parse_args()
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
    data, audit = prepare_historical_design(
        args.file.read_bytes(), identity=identity, nodes=RailTransitBaseDataQueryService(paths).infrastructure(site).nodes,
        aliases=aliases, evidence=args.station_evidence,
    )
    service = RailApDesignApplicationService(paths, guard=BaseDataWriteGuard(
        paths, feature_enabled=True, write_enabled=args.apply, real_write_enabled=args.apply,
    ))
    result = service.ingest_historical_workbook(site, args.project, data, apply=args.apply)
    print(json.dumps({
        **result, **audit, "site_id": site,
        "stations": data.stations, "uncertain": [row["code"] for row in data.points if row.get("uncertain")],
        "interval_pending": [row["code"] for row in data.points if row.get("interval_source") == "pending"],
        "identity": identity,
    }, ensure_ascii=False, indent=2))
    return 2 if result["state"] == "conflict" else 0


if __name__ == "__main__":
    raise SystemExit(main())
