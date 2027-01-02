"""Export a bounded, closed-scope V2 trackside AP workbook without legacy derivation."""
from dataclasses import dataclass
from io import BytesIO
import math
import re

from openpyxl import Workbook
from openpyxl.styles import Font

from netconsole.application.rail_transit.v2_static_catalog_publish import _publish_approved_export_bytes
from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.repositories.v2_persistent_trackside_ap import (iter_trackside_ap_snapshot_pages,
    matches_trackside_ap_evidence, matches_trackside_ap_query, validate_trackside_ap_evidence_filters)
from netconsole.services.excel_autosize import apply_worksheet_autofit
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory

# Exact mature visible/export columns (TracksideApBusinessView and
# TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS Chinese labels); no inferred fields.
_COLUMNS = (
    ("site", "站点"), ("device_name", "车站交换机"), ("switch_vendor", "交换机厂商"),
    ("interface_name", "接口"), ("link_status", "链路"), ("ap_mac", "AP MAC"),
    ("ap_name", "AP名称"), ("switch_rx_power", "交换机侧收光光衰"),
    ("switch_port_status", "交换机端口报告状态"),
    ("switch_optical_status", "交换机侧光衰状态"), ("ap_rx_power", "AP侧收光光衰"),
    ("ap_optical_status", "AP侧光衰状态"), ("updated_at", "业务更新时间"),
    ("optical_abnormal", "光衰异常"),
)
_MAX_ROWS = 10_000
_MAX_BYTES = 16 * 1024 * 1024
_FILE = re.compile(r"[\w-][\w -]{0,95}\.xlsx", re.ASCII)
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.xlsx", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class TracksideApWorkbook:
    site_id: int
    launch_id: str
    row_count: int
    data: bytes


def _append_literal(sheet, values):
    # Preserve user/device-controlled names exactly but as text, never as an
    # executable Excel formula. Unknown numeric power stays a blank cell.
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def _append_business(sheet, row):
    fields = []
    for field, _ in _COLUMNS:
        value = row[field]
        # Numeric unknown is blank; all other missing evidence is explicitly
        # marked unknown. Timestamp stays exact Unix ns text.
        if value is None and field not in {"switch_rx_power", "ap_rx_power"}:
            value = "未知"
        fields.append(value)
    _append_literal(sheet, fields)


def build_trackside_ap_workbook(site, *, launch_id: str, ap_name=None, station=None, station_id=None,
                               organization_id=None, include_descendants=False, selected_ids=(),
                               optical_state=None, association_state=None, planning_state=None, query=None,
                               optical_anomaly_only: bool = False,
                               optical_threshold_dbm=None, optical_settings_version=None,
                               _verify_optical=None, _verify_ports=None, _verify_lldp=None) -> TracksideApWorkbook:
    """Read all bounded pages only with a closed full native Catalog lease.

    The caller's read-only native share pins must remain held across all
    pages. A live Static-only collector lease cannot authorize a site-wide
    Dynamic export. Refuse unavailable/truncated data instead of writing a
    workbook claiming completeness.
    """
    site_id = require_id(site.site_id)
    if (optical_threshold_dbm is not None and (
            type(optical_threshold_dbm) not in (int, float) or not math.isfinite(optical_threshold_dbm)
        ) or (optical_settings_version is not None and (
            type(optical_settings_version) is not str or re.fullmatch(r"[a-f0-9]{64}", optical_settings_version) is None
        )) or (optical_threshold_dbm is not None and optical_settings_version is None)):
        raise ValueError("invalid pinned optical Settings snapshot")
    if (
        not site.active() or "static" not in site.domains or "dynamic" not in site.domains
        or type(launch_id) is not str or re.fullmatch(r"[0-9a-f]{32}", launch_id) is None
    ):
        raise PermissionError("trackside AP workbook requires a closed exact site Catalog")
    validate_trackside_ap_evidence_filters(optical_state, association_state, planning_state)
    if type(optical_anomaly_only) is not bool or (optical_anomaly_only and optical_threshold_dbm is None):
        raise ValueError("trackside AP anomaly export requires available optical Settings")
    if query is not None and (type(query) is not str or len(query) > 200):
        raise ValueError("invalid trackside AP search query")
    query = query.strip() if query and query.strip() else None
    bounded_scope = optical_anomaly_only or any(value is not None for value in (ap_name,station,station_id,organization_id,planning_state,query))
    evidence_filtered = optical_state is not None or association_state is not None or planning_state is not None
    if selected_ids and (bounded_scope or evidence_filtered):
        raise ValueError("explicit AP selection cannot be mixed with filters")
    if evidence_filtered and not bounded_scope:
        raise ValueError("evidence filter requires explicit AP inventory scope")
    workbook = Workbook()
    business = workbook.active
    business.title = "轨旁AP业务"
    notes = workbook.create_sheet("证据范围")
    detail = workbook.create_sheet("观测证据")
    _append_literal(business, [label for _, label in _COLUMNS])
    _append_literal(detail, [
        "业务表行号", "FIT-AP整数ID", "AC整数ID", "区间资料状态", "LLDP关联状态", "AP收光观测状态",
        "LLDP观测时间（Unix ns）", "AP光衰观测时间（Unix ns）", "交换机端口观测时间（Unix ns）",
        "交换机厂商来源", "交换机档案确认时间（Unix ns）", "AP光衰业务状态", "AP光衰业务判定原因",
    ])
    try:
        total, scanned, cursor, zero_count = 0, 0, None, None
        actual=set()
        for page in iter_trackside_ap_snapshot_pages(site,ap_name=ap_name,station=station,station_id=station_id,
                organization_id=organization_id,include_descendants=include_descendants,selected_ids=selected_ids,
                optical_threshold_dbm=optical_threshold_dbm,optical_settings_version=optical_settings_version,
                _verify_optical=_verify_optical, _verify_ports=_verify_ports, _verify_lldp=_verify_lldp):
            if not site.active():
                raise PermissionError("trackside AP Catalog closed during export")
            if page["facts_status"] != "available" or page["verified_zero_switch_observations"] is None:
                raise ValueError("trackside AP Dynamic facts unavailable; workbook not exported")
            if zero_count is None:
                zero_count = page["verified_zero_switch_observations"]
            elif zero_count != page["verified_zero_switch_observations"]:
                raise ValueError("trackside AP evidence changed between export pages")
            for row in page["items"]:
                ap_id = decode_id(row["fit_ap_id"])
                if cursor is not None and ap_id <= cursor:
                    raise ValueError("trackside AP workbook page order changed")
                cursor = ap_id
                scanned += 1
                # Bound the complete inventory traversal even if the requested
                # evidence filter matches very few (or zero) rows.
                if scanned > _MAX_ROWS:
                    raise ValueError("trackside AP full export exceeds bounded row limit")
                actual.add(ap_id)
                if (not matches_trackside_ap_evidence(row,optical_state,association_state,planning_state,
                        optical_anomaly_only=optical_anomaly_only)
                    or not matches_trackside_ap_query(row,query)):
                    continue
                total += 1
                _append_business(business, row)
                _append_literal(detail, [
                    total + 1, str(ap_id), None if row["ac_id"] is None else str(decode_id(row["ac_id"])),
                    row["planning_state"], row["association_state"], row["ap_optical_state"],
                    row["lldp_observed_at_ns"], row["ap_optical_observed_at_ns"], row["switch_port_observed_at_ns"],
                    row.get("switch_vendor_source"), row.get("switch_vendor_updated_at_ns"),
                    row.get("ap_business_optical_status"), row.get("ap_business_optical_reason"),
                ])
            next_cursor = page["next_cursor"]
            if next_cursor is None:
                break
            if not page["items"] or decode_id(next_cursor) != cursor:
                raise ValueError("trackside AP workbook page continuation changed")
        if selected_ids and actual!=set(selected_ids):
            raise PermissionError("selected trackside AP identity changed")
        scope_description=("仅本次明确选中的有效 FIT-AP 资源" if selected_ids else
            "当前局点已应用名称/站点/组织范围及明确选定的区间资料与观测状态筛选" if bounded_scope
            else "当前局点有效 FIT-AP 资源及可核实当前事实；包括未登记区间资料的候选 AP。")
        _append_literal(notes, ["项目", "说明"])
        for key, value in (
            ("局点整数ID", str(site_id)), ("启动ID", launch_id), ("业务记录数", total),
            ("已核查范围内 AP 数", scanned),
            ("区间资料状态筛选", planning_state or "全部"),
            ("AP光衰观测状态筛选", optical_state or "全部"), ("LLDP关联状态筛选", association_state or "全部"),
            ("AP光衰业务筛选", "仅业务异常" if optical_anomaly_only else "全部"),
            ("已验证零邻居交换机管理地址观测数", zero_count),
            ("导出范围", scope_description),
            ("AP名称筛选",ap_name),("全局检索",query),("站点名称筛选",station),("站点/组织整数编号",str(station_id or organization_id) if station_id or organization_id else None),
            ("未登记区间", "不代表已经确认轨旁归属，查阅观测证据表。"),
            ("未知", "未知文本标注为未知；未核实的光功率留空，不等于零、正常或离线。"),
            ("业务更新时间", "所显示已核实事实的 Unix ns 时间（精确文本），不是本次采集成功证明。"),
            ("关联证据", "仅接受唯一 LLDP 报告管理 IP；重复或未核实关系不推断。MAC 为报告值。"),
            ("交换机厂商", "仅来自唯一已关联交换机的用户确认 Static 档案，不由协议/光衰推断；该时间不计入业务更新时间。"),
            ("交换机端口证据", "链路及收光仅为同一已核实 LLDP 关联交换机、管理地址及端口的独立观测；不代表 AP 在线。"),
            ("完整范围限制", "AP侧光衰状态按已确认型号、固定阈值与已核实 Current 判定；交换机侧完整异常谓词和 AP 在线率尚未接管。"),
        ):
            _append_literal(notes, [key, value])
        _append_literal(notes, ["Optical threshold dBm", optical_threshold_dbm])
        _append_literal(notes, ["Optical settings version", optical_settings_version])
        for sheet in workbook.worksheets:
            sheet.freeze_panes = "A2"
            for cell in sheet[1]:
                cell.font = Font(bold=True)
            apply_worksheet_autofit(sheet, maximum=60)
        business.auto_filter.ref = business.dimensions
        detail.auto_filter.ref = detail.dimensions
        buffer = BytesIO()
        workbook.save(buffer)
        data = buffer.getvalue()
        if not site.active() or not 1 <= len(data) <= _MAX_BYTES:
            raise ValueError("trackside AP workbook exceeds bounded verified export")
        return TracksideApWorkbook(site_id, launch_id, total, data)
    finally:
        workbook.close()


def publish_trackside_ap_workbook(
    held: HeldPrivateWindowsDirectory, filename: str, workbook: TracksideApWorkbook, *, site_id: int, launch_id: str,
) -> None:
    """Native operator-only publication in an independently approved output folder."""
    if (
        type(filename) is not str or not _FILE.fullmatch(filename) or _RESERVED.fullmatch(filename)
        or type(workbook) is not TracksideApWorkbook or (workbook.site_id, workbook.launch_id) != (site_id, launch_id)
        or type(workbook.row_count) is not int or not 0 <= workbook.row_count <= _MAX_ROWS
        or type(workbook.data) is not bytes or not 1 <= len(workbook.data) <= _MAX_BYTES
        or not workbook.data.startswith(b"PK\x03\x04")
    ):
        raise ValueError("invalid trackside AP native export filename or scope")
    _publish_approved_export_bytes(held, filename, workbook.data, site_id=require_id(site_id))
