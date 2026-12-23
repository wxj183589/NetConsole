"""Native AC resource workbook using the same Static filter as mature FIT-AP pages."""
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
