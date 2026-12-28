"""Native AC resource workbook using the same Static filter as mature FIT-AP pages."""
from datetime import datetime, timezone
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font
from netconsole.services.excel_autosize import apply_worksheet_autofit

MAX_ROWS=5000
MAX_BYTES=8*1024*1024

def _literal(sheet,values):
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value,str):cell.data_type="s"

def build_fit_ap_inventory_workbook(catalog,ac_id,*,mode,search=None,org_id=None,unassigned=False,selected=()):
    if mode not in {"filtered","selected","all"} or (mode=="selected")!=bool(selected):
        raise ValueError("explicit FIT-AP export scope required")
    if mode!="filtered" and (search is not None or org_id is not None or unassigned):
        raise ValueError("filter not allowed outside filtered FIT-AP export")
    site,controller,rows=catalog.export_fit_ap_inventory(ac_id,search=search,org_id=org_id,unassigned=unassigned,selected=selected)
    if len(rows)>MAX_ROWS:raise OverflowError("FIT-AP scope exceeds workbook limit")
    book=Workbook();sheet=book.active;sheet.title="AP资源清单"
    _literal(sheet,["局点","所属 AC","AP 名称","主管理 IP（首条）","备用 IP（首条）","组织","资源状态","在线状态","MAC","型号","Radio","光衰"])
    for row in rows:
        _literal(sheet,(site,controller,row[1],row[5],row[6],row[7],"已退役" if row[4] else "已登记",None,None,row[8],None,None))
    sheet.freeze_panes="A2";sheet.auto_filter.ref=sheet.dimensions
    for cell in sheet[1]:cell.font=Font(bold=True)
    apply_worksheet_autofit(sheet)
    note=book.create_sheet("导出说明")
    _literal(note,["项目","范围及数据完整性"])
    for pair in (("局点",site),("所属 AC",controller),("导出范围",{"filtered":"已应用筛选","selected":"明确勾选资源","all":"当前 AC 全部登记资源"}[mode]),
          ("实际资源条目",len(rows)),("名称或地址筛选",search),("组织筛选","未归属组织" if unassigned else "已选组织" if org_id is not None else "不限"),
          ("来源","V2 Static 实际登记及 AC/FIT-AP 关联；非现场采集/非在线率"),("缺失字段","MAC、Radio、在线状态与光衰无可核验的本次精确身份关联时保持空白；型号仅使用已确认设备资料；未合并 AC 原始响应。"),
          ("地址","每种角色首条已登记地址，与当前成熟页面一致；可无备用地址。")):_literal(note,pair)
    apply_worksheet_autofit(note)
    data=BytesIO();book.save(data);book.close()
    if not catalog.site.active():raise PermissionError("FIT-AP report lease ended")
    if data.tell()>MAX_BYTES:raise OverflowError("FIT-AP workbook exceeds byte limit")
    return data.getvalue()


# The native resource parser stores model/state_raw/group_name and ridN_*
# fields. Export those actual observed values, never Static or name joins.
_OBSERVATION_COLUMNS=(
    ("ap_name","AP 名称"),("ap_mac","AP MAC"),("ap_ip","报告 AP IP"),
    ("model","报告 AP 型号"),("serial_number","报告序列号"),("group_name","报告 AP 分组"),
    ("state_raw","报告 AP 状态"),("state_display","报告 AP 状态说明"),("online_time","报告在线时长"),
    ("connection_record_status","连接记录命令状态"),("connection_record_matched","逐 AP 连接记录匹配"),
    ("connection_state","连接记录状态"),
    ("connection_ip","连接记录 IP"),("connection_time","设备建链时间"),("resolved_time","解析建链时间"),
    *((f"rid{rid}_{field}",f"Radio {rid} {label}") for rid in (1,2,3) for field,label in (
        ("status","状态"),("channel","信道"),("bandwidth","带宽"),("usage","利用率"),
        ("tx_power","发送功率"),("clients","客户端数"),
    )),
)


def build_fit_ap_observation_workbook(current,*,site_name,ac_name,role,address):
    """Independent Current snapshot. Never infer a Static AP identity or join by name/MAC."""
    if current["status"]!="observed":raise PermissionError("AC current observation absent")
    items=current["items"]
    if len(items)>MAX_ROWS:raise OverflowError("AC observation exceeds workbook row limit")
    book=Workbook();sheet=book.active;sheet.title="AC采集资源快照"
    _literal(sheet,[label for _,label in _OBSERVATION_COLUMNS])
    for item in items:
        values=[]
        for field,_ in _OBSERVATION_COLUMNS:
            value=item.get(field)
            if field=="connection_record_matched":
                value=(item.get("connection_record_observed") is True
                       if item.get("connection_record_status")=="observed" else None)
            if value is not None and type(value) not in (str,int,float,bool):
                raise ValueError("AC snapshot field is not a supported scalar")
            if type(value) is str and len(value)>32767:raise ValueError("AC snapshot field exceeds XLSX cell")
            values.append(value)
        _literal(sheet,values)
    sheet.freeze_panes="A2";sheet.auto_filter.ref=sheet.dimensions
    for cell in sheet[1]:cell.font=Font(bold=True)
    apply_worksheet_autofit(sheet)
    note=book.create_sheet("导出说明")
    _literal(note,["项目","范围及数据完整性"])
    stamp=current["observed_at_ns"]
    second,nanosecond=divmod(stamp,1_000_000_000)
    stamp_utc=f"{datetime.fromtimestamp(second,timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')}.{nanosecond:09d}Z"
    for pair in (
        ("局点",site_name),("采集 AC",ac_name),("采集管理地址",address),("地址角色",role),
        ("采集时间（UTC）",stamp_utc),("采集时间（Unix ns）",str(stamp)),
        ("来源编号/代次",f'{current["source_id"]}/{current["generation_id"]}'),
        ("本次 Current 观测证据",current["evidence"]),("观测记录数",len(items)),
        ("范围","本次已登记 AC 指定管理地址完整 Current 快照；不是当前在线探测"),
        ("连接记录匹配","逐 AP 匹配仅在本次连接记录命令可解析时导出为 TRUE/FALSE；未采集、失败或无法解析时留空。命令成功不代表每台 AP 都匹配。"),
        ("关联","不与 Static 的 AP 身份猜测合并。不覆盖基础资源。采集未返回的字段为空白。"),
        ("原始数据","本工作簿是已提交 Current Facts 视图，不代替原始日志或现场验证。")):_literal(note,pair)
    apply_worksheet_autofit(note)
    data=BytesIO();book.save(data);book.close()
    if data.tell()>MAX_BYTES:raise OverflowError("AC observation exceeds workbook byte limit")
    return data.getvalue()
