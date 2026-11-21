# -*- coding: utf-8 -*-
"""出表引擎：把 Item 列表渲染成三份 xlsx（登记表 / 打印版 / 李行长版）。

一份工作簿里可以有多张工作表：
    第 1 张 = 本周（主表），表名形如「20261109-20261115」
    第 2 张 = 下周（预告），表名形如「20261116-20261122」
表名直接用周区间，打印、发人、存档时一眼能看出这是哪一周。
"""
from __future__ import annotations

import math
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from .core import Item, group_by_day, is_confirmed, week_label
from .merge import C_PEOPLE

THIN = Side(style="thin", color="FF000000")
DOUBLE = Side(style="double", color="FF000000")

# 渲染过程中值得回报给老爸的话（比如版式被迫改成竖版），由 build 取走打印
NOTES: list = []


def take_notes() -> list:
    """取走并清空这次渲染记下的提示。"""
    out = NOTES[:]
    NOTES.clear()
    return out
NO_SIDE = Side(style=None)

# 打开文件时的视图缩放。手工模板存的是 130%，跟着走，
# 否则同样的表打开后看着比模板小一号。
VIEW_ZOOM = 130


def _rgb(color: str) -> str:
    """把 6 位颜色补成 8 位 ARGB。

    openpyxl 遇到 6 位的 "294A93" 会在前面补 0 变成 "00294A93"，
    而这个 00 是 alpha（透明度）通道。Excel 通常忽略它，但 WPS 会按
    半透明渲染，表头看起来就没颜色了。所以统一补 FF。
    """
    s = str(color or "").strip().lstrip("#")
    if len(s) == 6:
        return "FF" + s.upper()
    if len(s) == 8:
        return s.upper()
    return "FF000000"

BODY_ALIGN = {
    1: ("center", False, 0),   # A 序号
    2: ("center", False, 0),   # B ●
    3: ("left", True, 0),      # C 事项
    4: ("center", True, 0),    # D 时间
    5: ("center", True, 0),    # E 地点
    6: ("left", True, 1),      # F 参会人员：左缩进 1 字符，不顶格（对齐原模板）
    7: ("left", True, 0),      # G 材料准备
    8: ("center", True, 0),    # H 备注（有内容时改左对齐，见下）
}
CN_PER_LINE = 2.0  # 一个汉字约等于 2 个宽度单位


def _est_lines(text: str, width: float) -> int:
    if not text:
        return 1
    cap = max(4.0, width / CN_PER_LINE)
    total = 0
    for seg in str(text).split("\n"):
        # 全角字符按 1 个汉字宽度，半角按 0.5
        units = sum(1.0 if ord(ch) > 127 else 0.5 for ch in seg)
        total += max(1, math.ceil(units / cap)) if seg else 1
    return max(1, total)


def _row_height(it: Item, cfg: dict) -> float:
    if it.src_height:
        return it.src_height
    widths = cfg["layout"]["columns"]
    lines = max(
        _est_lines(it.text, widths["C"]),
        _est_lines(it.time_raw, widths["D"]),
        _est_lines(it.place, widths["E"]),
        _est_lines(it.people, widths["F"]),
        _est_lines(it.material, widths["G"]),
        _est_lines(it.remark, widths["H"]),
    )
    return max(cfg["layout"]["height_new_row"], lines * 16 + 6)


def _paint(ws, items: list, note: str, meta: dict, mode: str, cfg: dict,
           tag: str) -> None:
    """把一组事项画到 ws 上（工作表名、列宽、标题、表头、表体、说明行、页面设置）。"""
    colors = cfg["colors"]
    layout = cfg["layout"]
    leader_mode = cfg.get("outputs", {}).get("leader_label", "领导版")
    year = cfg.get("year") or None

    rows = [it for it in items if it.li] if mode == leader_mode else list(items)
    groups = group_by_day(rows)

    ws.title = tag or "日程表"

    # ---- 列宽 ----
    for col, w in layout["columns"].items():
        ws.column_dimensions[col].width = w

    # ---- 标题 ----
    ws.merge_cells("A1:H1")
    c = ws.cell(1, 1, meta.get("title") or cfg.get("doc", {}).get("title")
                or "班子成员日程表")
    c.font = Font(name="黑体", size=20, bold=True, color=_rgb("000000"))
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = layout["height_title"]

    subtitle = meta.get("subtitle") or week_label(items, year)
    ws.merge_cells("A2:H2")
    c = ws.cell(2, 1, subtitle)
    c.font = Font(name="黑体", size=16, bold=True, color=_rgb("000000"))
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = layout["height_subtitle"]

    # ---- 表头 ----
    # 表头用 merge.C_PEOPLE，跟云文档填报表保持同一个词（2026-11-14 起叫「参加人员」）
    headers = ["序号", "事项", "", "时间", "地点", C_PEOPLE, "材料准备", "备注"]
    hfill = PatternFill("solid", fgColor=_rgb(colors["header_bg"]))
    hfont = Font(name="宋体", size=11, bold=True, color=_rgb(colors["header_fg"]))
    for i, h in enumerate(headers, 1):
        c = ws.cell(3, i, h if h else None)
        c.fill = hfill
        c.font = hfont
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=(i == 7))
        # B|C 之间、C 右边不画竖线（与原模板一致，那条线由 D 列左边提供）
        fl_side = NO_SIDE if i == 3 else THIN
        fr_side = NO_SIDE if i in (2, 3) else THIN
        c.border = Border(top=THIN, bottom=THIN, left=fl_side, right=fr_side)
    ws.merge_cells("B3:C3")
    ws.row_dimensions[3].height = layout["height_header"]

    # ---- 表体 ----
    r = 4
    seq_no = 0
    body_first = True
    last_dated_row = 0     # 最后一条「有日期」的记录，用来画日期段的封口双线
    fill_tbd = PatternFill("solid", fgColor=_rgb(colors["row_tbd"]))
    fill_new = PatternFill("solid", fgColor=_rgb(colors["row_new"]))

    for _, group in groups:
        is_first_of_day = True
        for it in group:
            seq_no += 1
            show_seq = seq_no          # 排序后按位置重排，永远 1..N
            values = [show_seq, "●" if it.li else None, it.text, it.time_raw,
                      it.place, it.people, it.material, it.remark]
            for ci, val in enumerate(values, 1):
                c = ws.cell(r, ci, val)
                size = 8 if ci == 2 else 10
                fnt_color = _rgb("000000")
                if (ci == 5 and colors.get("place_tbd_red")
                        and "待定" in str(val or "")):
                    fnt_color = _rgb(colors["text_red"])
                c.font = Font(name="宋体", size=size, bold=True, color=fnt_color)
                h_align, wrap, ind = BODY_ALIGN[ci]
                # 备注列有内容时左对齐（原模板习惯，长备注居中会跟别的列挤在一起）
                if ci == 8 and val:
                    h_align = "left"
                c.alignment = Alignment(horizontal=h_align, vertical="center",
                                        wrap_text=(wrap or None),
                                        indent=float(ind or 0))
                # 边框：B|C 之间、C 右边不画竖线；每行细线，换日首行上下双线
                left = NO_SIDE if ci == 3 else THIN
                right = NO_SIDE if ci in (2, 3) else THIN
                need_double = (is_first_of_day and it.info.day is not None
                               and not body_first)
                topside = DOUBLE if need_double else THIN
                c.border = Border(top=topside, bottom=THIN, left=left, right=right)
                if it.status == "tbd" and not is_confirmed(it):
                    c.fill = fill_tbd
                elif it.status == "new":
                    c.fill = fill_new
            ws.row_dimensions[r].height = _row_height(it, cfg)
            if it.info.day is not None:
                last_dated_row = r
            is_first_of_day = False
            body_first = False
            r += 1

    # ---- 日期段封口 ----
    # 模板的规矩：换日那一行顶边双线，日期部分最后一条底边也双线收口；
    # 后面的「时间待定」段单独一截，不再加双线。旧代码漏了收口这一笔。
    if last_dated_row:
        for ci in range(1, 9):
            c = ws.cell(last_dated_row, ci)
            b = c.border
            c.border = Border(top=b.top, bottom=DOUBLE, left=b.left, right=b.right)

    # ---- 空表提示（下周还没人填时，别让人以为是程序坏了）----
    if not rows:
        hint = meta.get("empty_hint") or ""
        if hint:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=8)
            c = ws.cell(r, 1, hint)
            c.font = Font(name="宋体", size=11, color="FF808080")
            c.alignment = Alignment(horizontal="center", vertical="center")
            ws.row_dimensions[r].height = 30
            r += 1

    # ---- 说明行 ----
    note_row = r
    ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=8)
    c = ws.cell(note_row, 1, note)
    c.font = Font(name="宋体", size=11, bold=True)
    c.alignment = Alignment(horizontal="left", vertical="center")
    c.border = Border()
    ws.row_dimensions[note_row].height = layout["height_note"]

    # ---- 页面设置 ----
    # page 里没配这个 mode 时，沿用打印版的页面设置，不至于改个名字就崩
    page = (cfg["page"].get(mode) or cfg["page"].get("打印版")
            or {"orientation": "portrait", "fit": True,
                "margin": [0.3542, 0.3542, 0.3222, 0.1375]})
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = page["orientation"]
    l, rr, t, b = page["margin"]
    ws.page_margins.left, ws.page_margins.right = l, rr
    ws.page_margins.top, ws.page_margins.bottom = t, b
    ws.page_margins.header = 0.3146
    ws.page_margins.footer = 0.3146

    if page.get("fit"):
        if page.get("auto_scale", True):
            # 自己算一个明确的缩放比例写进去。比 fitToPage 稳——
            # 后者由 Excel/WPS 各自计算，不同软件算出来的不一样，
            # 打印预览里看到的和实际打出来的容易对不上。
            ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=False)
            sc = _auto_scale(ws)
            # 默认横向，事项多到横向一页塞不下就退回竖版（竖版能多放几行）
            fallback = page.get("fallback_orientation")
            if fallback and sc < int(page.get("min_scale", 70)):
                ws.page_setup.orientation = fallback
                sc2 = _auto_scale(ws)
                if sc2 > sc:
                    NOTES.append(f"{mode}：事项偏多，横向排不下，已改用"
                                 f"{'纵向' if fallback == 'portrait' else '横向'}")
                    sc = sc2
                else:
                    ws.page_setup.orientation = page["orientation"]
            ws.page_setup.scale = sc
        else:
            ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
            ws.page_setup.fitToWidth = 1
            ws.page_setup.fitToHeight = 1
    ws.print_options.horizontalCentered = True
    ws.print_title_rows = "3:3"

    # ---- 打开时的视图 ----
    # 登记表：普通视图，从头到尾一条连续的表，不显示纸张分页（老爸 11-08 指定）。
    # 打印版 / 李行长版：pageLayout（页面布局），因为要照打印效果核对。
    sv = ws.sheet_view
    if str(page.get("view") or "pageLayout").lower() == "normal":
        sv.view = None
        z = int(page.get("zoom") or 115)
        sv.zoomScale = z
        sv.zoomScaleNormal = z
        sv.zoomScalePageLayoutView = 100
    else:
        sv.view = "pageLayout"
        sv.zoomScale = VIEW_ZOOM
        sv.zoomScaleNormal = 100
        sv.zoomScalePageLayoutView = VIEW_ZOOM

    # 模板没有冻结窗格，去掉以免多出一条冻结线
    # （页面布局视图本身就是整页可视，不需要锁表头）
    ws.freeze_panes = None
    ws.sheet_format.defaultRowHeight = 14.4
    ws.sheet_format.defaultColWidth = 9


def _auto_scale(ws, ncols: int = 8) -> int:
    """按内容估算打印缩放百分比，让整张表刚好落在一页里。

    宽度：openpyxl 的列宽单位是「字符」，1 字符 ≈ 7px，每列再加 5px 内边距。
    高度：行高单位是磅，72 磅 = 1 英寸。
    两个方向分别算能放大/缩小到多少，取小的那个。
    """
    total_chars = 0.0
    for i in range(1, ncols + 1):
        w = ws.column_dimensions[get_column_letter(i)].width
        total_chars += (w or 8.43)
    width_in = (total_chars * 7 + 5 * (ncols + 1)) / 96.0

    height_pt = 0.0
    for r in range(1, ws.max_row + 1):
        rd = ws.row_dimensions.get(r)
        height_pt += (rd.height if rd and rd.height else 14.25)
    height_in = height_pt / 72.0

    if width_in <= 0 or height_in <= 0:
        return 100

    # A4：210×297mm
    landscape = ws.page_setup.orientation == "landscape"
    page_w, page_h = (11.69, 8.27) if landscape else (8.27, 11.69)
    m = ws.page_margins
    avail_w = page_w - (m.left or 0) - (m.right or 0)
    avail_h = page_h - (m.top or 0) - (m.bottom or 0)

    pct = min(avail_w / width_in, avail_h / height_in) * 100
    return max(30, min(100, int(pct)))


def build(items: list, note: str, meta: dict, mode: str, cfg: dict,
          extra: Optional[list] = None) -> Workbook:
    """mode: 登记表 / 打印版 / 领导版（最后一份叫什么由 outputs.leader_label 决定）

    extra：追加的工作表，元素为 (表名, 事项列表, 副标题, 说明行, 空表提示)。
            用来放「后续行程」（本周之后的全部事项），主表永远是第 1 张。
    """
    wb = Workbook()
    _paint(wb.active, items, note, meta, mode, cfg, meta.get("tag"))

    for spec in (extra or []):
        tag, its, sub, nt = spec[0], spec[1], spec[2], spec[3]
        hint = spec[4] if len(spec) > 4 else ""
        ws = wb.create_sheet()
        m = dict(meta)
        m["subtitle"] = sub
        m["empty_hint"] = hint
        _paint(ws, its, nt or note, m, mode, cfg, tag)

    wb.active = 0          # 打开就停在本周那张
    # tabSelected 要和 active 对齐，否则 WPS 打开时可能停在下周那张
    for i, ws in enumerate(wb.worksheets):
        ws.sheet_view.tabSelected = (i == 0)
    return wb
