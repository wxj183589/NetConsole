"""Standalone V2 worker for a Catalog-sealed vehicle quality snapshot."""

from argparse import ArgumentParser
from dataclasses import asdict
import json
from pathlib import Path
import re

from netconsole.backend.v2_vehicle_quality_workbook import render_vehicle_quality_report
from netconsole.services.export.common_exporters import ExportCancelled
from netconsole.services.export.export_job import ExportJob
from netconsole.services.job_center.job_events import cancelled_event, error_event, finished_event


def main(argv=None) -> int:
    parser = ArgumentParser()
    parser.add_argument("--job", type=Path, required=True)
    job_path = parser.parse_args(argv).job
    job_id = ""
    try:
        with job_path.open("rb") as stream:
            payload = stream.read(8193)
        if not payload or len(payload) > 8192:
            raise ValueError("invalid Product Export Job size")
        job = ExportJob.from_dict(json.loads(payload))
        job_id = job.job_id
        work = job_path.parent
        if (not job_path.is_absolute() or job_path.name != "job.json"
                or job.job_type != "v2_vehicle_quality_xlsx" or re.fullmatch(r"[1-9][0-9]{0,18}", job_id) is None
                or set(job.params) != {"snapshot_path", "snapshot_sha256"}
                or Path(job.params["snapshot_path"]) != work / "input.json"
                or Path(job.output_path) != work / "report.xlsx"
                or Path(job.cancel_path) != work / "cancel"):
            raise ValueError("invalid Product Export Job scope")
        receipt = render_vehicle_quality_report(
            work / "input.json", job.params["snapshot_sha256"], work / "report.xlsx",
            should_cancel=(work / "cancel").exists,
        )
    except ExportCancelled:
        print(json.dumps(cancelled_event(job_id, "车辆探测报告已取消")), flush=True)
        return 1
    except Exception:
        print(json.dumps(error_event(job_id, "车辆探测报告生成失败")), flush=True)
        return 1
    print(json.dumps(finished_event(job_id, asdict(receipt))), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
