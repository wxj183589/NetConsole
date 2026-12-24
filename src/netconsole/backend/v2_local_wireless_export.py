"""Finite user-selected wireless observation export; no retained history or network I/O."""
import csv
import io

_COLUMNS=(("ssid","SSID"),("bssid","BSSID"),("quality","信号质量 (%)"),
          ("channel","频道"),("phy_type","无线类型"),("auth","认证"),("encryption","加密"))


def _csv_literal(value):
    # Spreadsheet clients can execute formula-like SSIDs. Protect their
    # CSV representation, but retain native strings in the source snapshot.
    if isinstance(value,str) and (value.startswith(("\t","\r","\n")) or value.lstrip().startswith(("=","+","-","@"))):
        return "'"+value
    return value


def build_wireless_observation_export(format,site_id,observed,rows,total):
    header=["局点","本机读取完成 UTC","来源","本次已解析条数","本次选定条数",*[label for _,label in _COLUMNS]]
    # Observation completion time is controller receipt time, not the AP
    # event time. Never infer connection status or full RF coverage.
    prefix=[site_id,observed,"本机 netsh 当前观测（非全部无线网络）",total,len(rows)]
    values=[prefix+[row[key] for key,_ in _COLUMNS] for row in rows]
    if format=="csv":
        stream=io.StringIO(newline="")
        writer=csv.writer(stream)
        writer.writerow(header)
        writer.writerows([_csv_literal(value) for value in row] for row in values)
        return stream.getvalue().encode("utf-8-sig"),"text/csv"
    if format!="xlsx":
        raise ValueError("unsupported observation export format")
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    book=Workbook()
    sheet=book.active
    sheet.title="本机无线观测"
    for row in [header,*values]:
        # Excel prohibits XML controls; represent them visibly, never as
        # formula or omitted/corrupted content.
        sheet.append([ILLEGAL_CHARACTERS_RE.sub(lambda m:f"\\u{ord(m.group()):04x}",value) if isinstance(value,str) else value for value in row])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value,str):
                cell.data_type="s"
    stream=io.BytesIO()
    book.save(stream)
    return stream.getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
