"""Internal FIT replay task contract; not a Product grant or download capability.

Only the application preparation path reads the leased stores. The worker takes
an immutable verified snapshot, never a user destination or a live Current query.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from math import isfinite

from netconsole.application.rail_transit.v2_fit_ap_replay_export import (
    FitApReplaySelection, read_fit_ap_replay,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.services.export.export_task_builders import table_xlsx_spec

OWNER = "FIT_AP_REPLAY"
TASK_TYPE = "v2_fit_ap_replay_xlsx"
ARTIFACT_TYPE = "FIT_AP_REPLAY_XLSX"
MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_SNAPSHOT_BYTES = 1024 * 1024


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True, slots=True)
class FitReplayExportTask:
    task_id: int
    selection: FitApReplaySelection
    snapshot_json: str
    snapshot_sha256: str

    def __post_init__(self):
        require_id(self.task_id)
        if type(self.selection) is not FitApReplaySelection or type(self.snapshot_json) is not str:
            raise ValueError("invalid FIT replay task")
        data = self.snapshot_json.encode("utf-8")
        if len(data) > MAX_SNAPSHOT_BYTES or sha256(data).hexdigest() != self.snapshot_sha256:
            raise ValueError("invalid FIT replay snapshot digest or size")
        report = json.loads(self.snapshot_json)
        report_keys = {"status", "site_id", "fit_ap_id", "address_id", "ac_id", "task_id",
                       "session_id", "source_id", "generation_id", "role", "captured_at_ns",
                       "completed_at_ns", "raw_reference", "observations"}
        expected = {key: str(getattr(self.selection, key)) for key in (
            "site_id", "fit_ap_id", "address_id", "ac_id", "task_id", "session_id")}
        if (type(report) is not dict or set(report) != report_keys
                or report.get("status") != "VERIFIED_HISTORY"
                or any(report.get(key) != value for key, value in expected.items())
                or report.get("raw_reference", {}).get("receipt_sha256") != self.selection.receipt_sha256
                or not self.selection.from_ns <= int(report["completed_at_ns"]) < self.selection.before_ns
                or type(report.get("observations")) is not list
                or not 1 <= len(report["observations"]) <= 5000):
            raise ValueError("FIT replay snapshot differs from exact selection")
        for key in ("source_id", "generation_id", "captured_at_ns", "completed_at_ns"):
            value = report[key]
            if type(value) is not str or not re.fullmatch(r"[1-9][0-9]{0,18}", value):
                raise ValueError("invalid FIT replay snapshot identity")
            require_id(int(value))
        raw = report["raw_reference"]
        if (set(raw) != {"locator", "receipt_sha256"} or type(raw["locator"]) is not str
                or not raw["locator"].startswith("fit_ap_optical/session-")
                or ".." in raw["locator"] or "\\" in raw["locator"] or ":" in raw["locator"]):
            raise ValueError("invalid FIT replay Raw reference")
        for row in report["observations"]:
            if type(row) is not dict or set(row) != {"interface", "rx_dbm", "tx_dbm", "module_status", "optical_status"}:
                raise ValueError("invalid FIT replay observation")
            for key in ("rx_dbm", "tx_dbm"):
                if row[key] is not None and (type(row[key]) not in (int, float) or not isfinite(row[key])):
                    raise ValueError("invalid FIT replay measurement")
            for value in (report["role"], row["interface"], row["module_status"], row["optical_status"]):
                if type(value) is not str or not value or len(value) > 256 or value.startswith(("=", "+", "-", "@")):
                    raise ValueError("invalid FIT replay literal")

    def to_dict(self):
        return {"owner": OWNER, "task_type": TASK_TYPE, "artifact_type": ARTIFACT_TYPE,
                **asdict(self)}

    @classmethod
    def from_dict(cls, value):
        keys = {"owner", "task_type", "artifact_type", "task_id", "selection", "snapshot_json", "snapshot_sha256"}
        if (type(value) is not dict or set(value) != keys or value["owner"] != OWNER
                or value["task_type"] != TASK_TYPE or value["artifact_type"] != ARTIFACT_TYPE
                or type(value["selection"]) is not dict):
            raise ValueError("invalid FIT replay task contract")
        return cls(value["task_id"], FitApReplaySelection(**value["selection"]),
                   value["snapshot_json"], value["snapshot_sha256"])


def prepare_fit_replay_export(site, root, selection, *, task_id, should_cancel=None):
    report = read_fit_ap_replay(site, root, selection, should_cancel=should_cancel)
    if report["status"] != "VERIFIED_HISTORY":
        raise FileNotFoundError("FIT-AP replay Raw is missing; no successful report generated")
    snapshot = _canonical(report)
    return FitReplayExportTask(task_id, selection, snapshot, sha256(snapshot.encode("utf-8")).hexdigest())


class FitReplayExportOwner:
    """Application preparation owner, not a persistent scheduler or Host issuer.

    The host must supply its existing leased runtime and allocate the integer
    export task ID. No database is created and no output path is accepted here.
    """
    owner = OWNER

    def __init__(self, runtime):
        self._runtime = runtime

    def prepare(self, selection, *, task_id, should_cancel=None):
        with self._runtime.hold_site() as (site, root, _):
            return prepare_fit_replay_export(site, root, selection, task_id=task_id,
                                             should_cancel=should_cancel)


def fit_replay_xlsx_spec(task, artifact_path):
    # Revalidate at the process boundary; no caller-provided rows/columns/path in the task.
    task = FitReplayExportTask.from_dict(task.to_dict())
    if Path(artifact_path).suffix != ".xlsx":
        raise ValueError("FIT replay requires an XLSX internal artifact")
    report = json.loads(task.snapshot_json)
    keys = ("site_id", "fit_ap_id", "address_id", "ac_id", "task_id", "session_id",
            "source_id", "generation_id", "role", "captured_at_ns", "completed_at_ns")
    base = {key: report[key] for key in keys}
    base.update(from_ns=str(task.selection.from_ns), before_ns=str(task.selection.before_ns),
                receipt_sha256=task.selection.receipt_sha256,
                raw_locator=report["raw_reference"]["locator"],
                basis="VERIFIED_HISTORY; completion-time [from,before); not Current")
    rows = [{**base, **{key: row[key] for key in (
        "interface", "rx_dbm", "tx_dbm", "module_status", "optical_status")}}
        for row in report["observations"]]
    columns = [(key, key) for key in rows[0]]
    return table_xlsx_spec(artifact_path, columns=columns, rows=rows,
        sheet_name="FIT-AP 历史回放", open_dir_on_success=False,
        allow_inline_rows=True, inline_reason="单个精确任务的已核验有界 FIT 历史事实")
