"""Draw engineering plans and quantity tables as PDF vector graphics and text."""

from __future__ import annotations

import os
import re
from decimal import Decimal, InvalidOperation
from itertools import batched
from pathlib import Path
from unicodedata import east_asian_width

from matplotlib import rc_context
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties, findfont
from matplotlib.patches import Rectangle

from netconsole.services.export.common_exporters import ExportCancelled
from netconsole.services.rail_transit.ap_design_engineering import engineering_preview
from netconsole.services.rail_transit.ap_design_quantity_summary import engineering_quantity_summary

_A4 = (11.69, 8.27)
_INK, _BLUE, _LINE = "#172A43", "#0C5F80", "#D2DEE8"
_AP, _INTERVAL = "#4BA387", "#547086"
_SCOPE = {"all": "全线", "station": "车站", "interval": "物理区间", "conditions": "工程条件", "facilities": "场段统计"}
_SIDE = {"left": "左线", "right": "右线", "shared": "共用"}
_DIRECTION = {"up": "上行", "down": "下行", "not_applicable": "不适用"}
_STATUS = {"draft": "草稿", "published": "已发布", "archived": "归档"}
_LIMIT = 24


def _font() -> FontProperties:
    windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for candidate in (windows_fonts / "simhei.ttf", windows_fonts / "msyh.ttc"):
        if candidate.is_file():
            return FontProperties(fname=candidate)
    for family in ("Noto Sans CJK SC", "Noto Sans SC", "WenQuanYi Zen Hei"):
        try:
            return FontProperties(fname=findfont(family, fallback_to_default=False))
        except ValueError:
            continue
    raise ValueError("生成中文工程 PDF 需要系统黑体、微软雅黑或 Noto Sans CJK SC 字体")


def _shorten(value: object, max_width: int) -> str:
    display = "—" if value is None or value == "" else str(value).replace("\r", " ").replace("\n", " ")
    width = 0
    for index, character in enumerate(display):
        width += 2 if east_asian_width(character) in {"F", "W"} else 1
        if width > max_width:
            return display[:index] + "…"
    return display


def _mileage(value, *, prefix=None) -> str:
    try:
        meters = Decimal(str(value))
    except InvalidOperation:
        return "—"
    if not meters.is_finite() or not 0 <= meters < 10**12:
        return "—"
    km, remainder = divmod(meters, 1000)
    whole, _, part = format(remainder, "f").partition(".")
    suffix = f".{part.rstrip('0')}" if part.rstrip("0") else ""
    return f"{prefix or 'K'}{km}+{whole.zfill(3)}{suffix}"


def _point_mileage(row) -> str:
    prefix = row.get("chainage_prefix")
    if not isinstance(prefix, str) or not re.fullmatch(r"[A-Z]{0,8}K", prefix):
        prefix = None
    if not prefix and not row.get("auxiliary_id"):
        prefix = {"left": "ZDK", "right": "YDK"}.get(row.get("side"))
    return _mileage(row.get("mileage_m"), prefix=prefix)


class _Plan:
    def __init__(self, pdf, title: str, subtitle: str, font, progress, should_cancel):
        self.pdf, self.title, self.subtitle, self.font = pdf, title, subtitle, font
        self.progress, self.should_cancel, self.pages = progress, should_cancel, 0

    def page(self, heading: str):
        if self.should_cancel and self.should_cancel():
            raise ExportCancelled("导出已取消")
        self.pages += 1
        figure = Figure(figsize=_A4, facecolor="white")
        figure.add_artist(Rectangle((.038, .911), .924, .003, transform=figure.transFigure, color=_BLUE))
        self.text(figure, .045, .963, _shorten(self.title, 90), 16)
        self.text(figure, .045, .937, _shorten(self.subtitle, 120), 9, color=_BLUE)
        self.text(figure, .045, .880, heading, 12, color=_BLUE)
        self.text(figure, .045, .030, f"轨道交通 · 工程设计资料    |    第 {self.pages} 页", 8, color=_BLUE)
        return figure

    def text(self, figure, x, y, value, size=9, **kwargs):
        figure.text(x, y, value, fontproperties=self.font, fontsize=size, color=kwargs.pop("color", _INK), **kwargs)

    def save(self, figure):
        self.pdf.savefig(figure)
        figure.clear()
        if self.progress:
            self.progress("rendering", self.pages, self.pages, f"已生成工程报告第 {self.pages} 页")

    def table(self, title, headers, rows, widths):
        grouped = batched(rows, _LIMIT)
        for index, values in enumerate(grouped):
            figure = self.page(title if index == 0 else f"{title}（续）")
            positions = [.045]
            for width in widths:
                positions.append(positions[-1] + width)
            y = .844
            figure.add_artist(Rectangle((.039, y - .010), .924, .030, transform=figure.transFigure, color="#EBF4F8"))
            for left, header in zip(positions, headers):
                self.text(figure, left, y, header, 8, color=_BLUE)
            for row in values:
                y -= .031
                for value, left, width in zip(row, positions, widths):
                    self.text(figure, left, y, _shorten(value, int(width * 156)), 8)
                figure.add_artist(Rectangle((.039, y - .010), .924, .0006, transform=figure.transFigure, color=_LINE))
            self.save(figure)
        if not rows:
            figure = self.page(title)
            self.text(figure, .045, .831, "当前范围暂无可用记录")
            self.save(figure)


def _axis(plan, preview, point_ids, *, station_id="", interval_id=""):
    figure = plan.page("线路工程轴")
    rendered = False
    for index, side in enumerate(("left", "right")):
        alignment = preview["alignments"].get(side)
        axis = figure.add_axes((.09, .54 - index * .34, .82, .25))
        axis.set_axis_off()
        if not alignment:
            axis.text(.0, .54, f"{_SIDE[side]}工程轴待配置", transform=axis.transAxes, fontproperties=plan.font)
            continue
        items = alignment["intervals"]
        bounds = [interval for interval in items if interval_id and interval["id"] == interval_id]
        if station_id:
            bounds = [interval for interval in items if station_id in (interval.get("from_id"), interval.get("to_id"))]
        if interval_id and not bounds:
            mapped_points = [row for row in alignment["points"] if row["id"] in point_ids]
            if mapped_points:
                positions = [row["position_m"] for row in mapped_points]
                bounds = [row for row in items if row["start_m"] <= max(positions) and row["end_m"] >= min(positions)]
        if (station_id or interval_id) and not bounds:
            axis.text(.0, .54, f"{_SIDE[side]}所选范围暂无可核验工程轴", transform=axis.transAxes, fontproperties=plan.font)
            continue
        low = min((row["start_m"] for row in bounds), default=0)
        high = max((row["end_m"] for row in bounds), default=alignment["length_m"])
        if high <= low:
            continue
        rendered = True
        axis.set_xlim(low, high)
        axis.set_ylim(-.4, .95)
        direction = alignment["direction"]
        axis.annotate("", (high if direction == "up" else low, 0), (low if direction == "up" else high, 0),
                      arrowprops={"arrowstyle": "->", "color": _BLUE, "linewidth": 1.6})
        axis.text(low, .76, f"{_SIDE[side]} · {_DIRECTION.get(direction, '方向待确认')}", fontproperties=plan.font, color=_BLUE)
        boundaries = {item["start_m"] for item in items if low < item["start_m"] < high}
        axis.vlines(sorted(boundaries), 0, .11, colors=_INTERVAL, linewidth=.9)
        for index_anchor, anchor in enumerate(alignment["anchors"]):
            position = anchor["position_m"]
            if low <= position <= high:
                axis.scatter([position], [0], color=_BLUE, s=22, zorder=2)
                axis.text(position, .12 if index_anchor % 2 else .32, _shorten(anchor["name"], 16), rotation=35,
                          fontsize=7, fontproperties=plan.font, ha="left" if position == low else "right")
        positions = [item["position_m"] for item in alignment["points"] if item["id"] in point_ids and low <= item["position_m"] <= high]
        axis.vlines(positions, -.14, 0, colors=_AP, linewidth=.8)
        axis.text(low, -.36, f"连续工程坐标 {low:g} m", fontsize=7, fontproperties=plan.font, color=_BLUE)
        axis.text(high, -.36, f"{high:g} m", fontsize=7, fontproperties=plan.font, color=_BLUE, ha="right")
    if not rendered:
        plan.text(figure, .045, .165, "缺少可核验的工程几何，点位表保留源公里标。")
    else:
        plan.text(figure, .09, .12, "箭头  线路方向   ·   圆点  车站或端点", color=_BLUE)
        plan.text(figure, .40, .12, "上刻线  物理区间分界", color=_INTERVAL)
        plan.text(figure, .62, .12, "下刻线  AP 点位", color=_AP)
    plan.save(figure)


def write_design_pdf(path: Path, payload: dict, progress=None, should_cancel=None) -> int:
    data = payload["data"]
    selection = payload["selection"]
    scope = selection["scope"]
    if should_cancel and should_cancel():
        raise ExportCancelled("导出已取消")
    preview = engineering_preview(data, payload["project_id"], payload.get("interval_labels"))
    summary = preview["engineering_summary"]
    stations = {row["id"]: row for row in data["stations"]}
    labels = payload.get("interval_labels") or {}
    mapped_ids = {row["id"]: row["interval_id"] for item in preview["alignments"].values() for row in item["points"]}
    station_id = selection.get("station_id", "") if scope == "station" else ""
    interval_id = selection.get("interval_id", "") if scope == "interval" else ""
    region_id = selection.get("region_id", "") if scope == "facilities" else ""
    all_points = [row for row in data["points"] if row.get("active") is not False]
    lines = {row["id"]: row for row in data["auxiliary"] if row.get("id")}
    owners = {row["id"]: row.get("owner_station_id") or lines.get(row.get("auxiliary_id"), {}).get("station_id")
              for row in all_points}
    points = [row for row in all_points
              if (not station_id or station_id in (owners[row["id"]], row.get("station_id")))
              and (not interval_id or interval_id in (row.get("interval_id"), mapped_ids.get(row["id"])))]
    geometry = {row["id"]: row.get("name") for item in preview["alignments"].values() for row in item["intervals"]}
    subtitle = f"版本 {payload['version']} · {_STATUS.get(payload.get('version_status'), '待确认')} · {_SCOPE[scope]}"
    if payload.get("revision") is not None:
        subtitle += f" · 修订 {payload['revision']}"
    if station_id:
        subtitle += f" · {stations[station_id]['name']}"
    if interval_id:
        interval_name = geometry.get(interval_id) or next((labels.get(row["id"]) for row in points if labels.get(row["id"])), None)
        subtitle += f" · {interval_name or '区间名称待确认'}"
    if region_id:
        region_lines = {uid: row for uid, row in lines.items() if row.get("region_id") == region_id}
        regions = [row for row in data["regions"] if row["id"] == region_id]
        summary = engineering_quantity_summary({
            "regions": regions,
            "auxiliary": list(region_lines.values()),
            "facility_counts": [row for row in data["facility_counts"] if row.get("region_id") == region_id],
            "points": [row for row in all_points if row.get("auxiliary_id") in region_lines],
        }, {})
        if regions:
            subtitle += f" · {regions[0]['name']}"

    with rc_context({"pdf.fonttype": 42}), PdfPages(path, metadata={"Title": payload["project_name"]}) as pdf:
        plan = _Plan(pdf, payload["project_name"], subtitle, _font(), progress, should_cancel)
        if scope in {"all", "station", "interval"}:
            _axis(plan, preview, {row["id"] for row in points}, station_id=station_id, interval_id=interval_id)
            points.sort(key=lambda row: (row.get("side", ""), row.get("mileage_m") is None, row.get("mileage_m") or 0, row.get("code", "")))
            plan.table("AP 点位与前序距离", ("编号", "公里标", "归属车站", "物理区间 / 辅助线路", "方向", "距上个 AP (m)", "数量"), [
                (row.get("code"), _point_mileage(row), stations.get(owners[row["id"]], {}).get("name"),
                 lines.get(row.get("auxiliary_id"), {}).get("name") or labels.get(row["id"]) or geometry.get(mapped_ids.get(row["id"])) or "待配置",
                 _DIRECTION.get(row.get("direction")), row.get("distance_to_prev_display_m") or row.get("distance_to_prev_m"), row.get("quantity", 1))
                for row in points
            ], (.15, .12, .13, .22, .08, .12, .07))
        if scope in {"all", "conditions"}:
            plan.table("线路工程条件", ("线别", "类型", "小里程", "大里程", "工程条件", "资料状态"), [
                (_SIDE[side], "正线", _mileage(data[side].get("start_m")), _mileage(data[side].get("end_m")),
                 f"{preview['alignments'][side]['length_m']:g} m" if side in preview["alignments"] else None,
                 "已配置" if side in preview["alignments"] else "待配置") for side in ("left", "right")
            ] + [
                (_SIDE[side], "曲线", _mileage(row.get("start_m")), _mileage(row.get("end_m")),
                 f"R {row.get('radius_m', '—')} m / 长度 {row.get('length_m', '—')} m", row.get("remark"))
                for side in ("left", "right") for row in data[side].get("curves", [])
            ] + [
                (_SIDE[side], "环境区段", _mileage(row.get("start_m")), _mileage(row.get("end_m")), row.get("environment"), "源资料")
                for side in ("left", "right") for row in data[side].get("environments", [])
            ] + [
                (_SIDE.get(row.get("side")), "长短链", _mileage(row.get("before_m")), _mileage(row.get("after_m")),
                 row.get("remark"), "待复核" if row.get("requires_review") else "源资料") for row in data["chainages"]
            ], (.09, .10, .14, .14, .32, .12))
            issues = [(_SIDE.get(row.get("side")), row.get("message")) for row in preview["issues"]]
            if issues:
                plan.table("工程校验与待配置项", ("线别", "检查结果"), issues, (.12, .76))
        if scope in {"all", "station"}:
            plan.table("车站归属数量", ("车站", "归属AP", "左线", "右线", "存车及折返", "辅助线", "出入线", "说明"), [
                (row["name"], row["count"], row["left"], row["right"], row["stabling"], row["auxiliary"], row["access"], row.get("remark"))
                for row in summary["stations"] if not station_id or row["id"] == station_id
            ], (.18, .10, .095, .095, .13, .105, .105, .09))
        if scope in {"all", "facilities"}:
            plan.table("工程数量汇总", ("类别", "数量", "来源"), [
                (row["name"], row["count"], "人工录入" if row["source"] == "manual" else "设计点位") for row in summary["totals"]
            ] + [("区域 AP 合计" if region_id else "全部 AP", summary["total"], "去重后合计")], (.49, .15, .25))
            plan.table("车辆段与停车场", ("工程区域", "库内", "场站内", "其他", "合计", "备注"), [
                (row["name"], row["indoor_count"], row["yard_count"], row["other_count"], row["count"], row.get("remark"))
                for row in summary["facilities"]
            ], (.24, .10, .10, .10, .10, .24))
            plan.table("出入线路", ("线路名称", "数量"), [(row["name"], row["count"]) for row in summary["access"]], (.61, .26))
    return len(points) if scope in {"all", "station", "interval"} else 0
