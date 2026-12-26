# -*- coding: utf-8 -*-
"""邮件版：发给各部门正副总经理、二级分行行长的发布版日程表。

跟三份主表的关系：**数据同源**（云文档本周事项，走同一套润色 / 学习 / 去重合并），
**排版另起一套** —— 按行领导逐人归并、不显示钟点、不设地点列。

版式（2026-11-21 老爸第二次改版后）：

    A 列 行领导（同一天一位领导只占一行）
    B:D 合并 = 事项，一位领导当天所有事项并在一格，用「1、」「2、」「3、」分行，
               每条前面带时段（上午／下午／全天／晚上／待定）
    E 列 参与人员／部门，同样按「1、」「2、」分行，一行对一条事项

一句话记法：**日期 → 行领导 → 若干条事项（同格分行编号）**。
原来「一人一时段一行」的碎格子已废弃（老爸嫌一天翻好几行看不全）。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from .core import Item, is_confirmed

# ---------- 版式常量（照老爸 11-21「细节优化版」量的，改这里就是改版式） ----------

FONT = "微软雅黑"

C_TEXT = "FF111111"         # 全部文字（近黑，不分层次）
BG_HEAD = "FFC8DAEF"        # 表头底（浅蓝）
BG_SEP = "FFD9D9D9"         # 日期段之间的灰色分隔条
BG_TBD = "FFFFF3CC"         # 待定（淡黄）
BG_NEW = "FFE7F1FF"         # 新增（淡蓝）
BG_ROW = "FFFFFFFF"         # 明细底

BD = "FF111111"             # 全部框线都是黑色细线

H_TITLE = 33.95
H_SUB = 24.95
H_HEAD = 30
H_SEP = 3.95                # 灰色分隔条的高度
H_ROW = 35.1                # 一行内容（含上下留白）
H_STEP = 10                 # 每多一行内容往上加的高
                            # 模板里 1 行 35.1、3 行 53（老爸把多行压紧了），
                            # 用 10 时 2 行 45.1、3 行 55.1，跟模板视觉一致又不会切字
H_TOP = 12                  # 第 1 行只是留白

# A、G 两列是左右留白（老爸版里各宽 5），真正的内容在 B~F。
# 列宽照 2026-11-22 老爸手调的模板：B/C 收窄给日期和名字，E/F 也一起收窄，
# 整张表比上一版窄了 40 个单位左右，横向 A4 上留白更匀。
COL_W = {"A": 5, "B": 11.32, "C": 17.7, "D": 10, "E": 41.18, "F": 46.89, "G": 5}
ITEM_W = COL_W["E"]         # 41.18，事项安排
PEOPLE_W = COL_W["F"]       # 46.89，参与部门/机构
INDENT_W = 6                # 原生缩进 2 级吃掉 6 个单位

DEFAULT_TITLE = "南京分行行领导日程表"
SHEET_NAME = "行领导日程"

# 默认行领导顺序与显示名。
# 每天的行领导显示顺序（2026-11-21 老爸定）：
# **李智书记 → 秦正云副行长 → 范力副行长 → 王怀军副行长**。
# 2026-12-14 老爸更新名单：班子成员就是上面四位，**孙辉副行长已不在名单内**。
# （原来这里还挂着「孙辉/孙晖」，于是凡参加人员写「全体班子成员」的事项，
#   都会被展开出一行孙辉 —— 12-14 的邮件版周一就是这么冒出来的。）
# 这个顺序同时决定「同一天里先列谁」，不是按事项时间混排。
# config.bulletin.leaders 给了就覆盖这里，没给用这份默认。
DEFAULT_LEADERS = [
    ("李智", "李智书记"),
    ("秦正云", "秦正云副行长"),
    ("范力", "范力副行长"),
    ("王怀军", "王怀军副行长"),
]

# 简称别名 → 显示名。2026-12-20 补：同事填报时还常写「范行长」「李书记」这类简称，
# 之前只认全名（config.collision.leaders 里有别名但邮件版没用上），
# 导致「范行长」报的 4 条事项在邮件版里整条消失。只参与匹配、不参与排序。
DEFAULT_ALIASES = {
    "李书记": "李智书记",
    "秦行长": "秦正云副行长",
    "范行长": "范力副行长",
    "王行长": "王怀军副行长",
}

WHOLE_WORDS = ("全体班子成员", "班子全体成员", "班子成员", "全体行领导",
               "行领导", "班子全体", "分行党委成员", "党委成员", "党委委员")

SLOT_ORDER = {"全天": 0, "上午": 1, "下午": 2, "晚上": 3, "待定": 9}
SLOT_BY_BAND = {0: "全天", 1: "上午", 2: "下午", 3: "晚上", 9: "待定"}
WEEK = "一二三四五六日"


def _rgb(color: str) -> str:
    s = str(color or "").strip().lstrip("#")
    if len(s) == 6:
        return "FF" + s.upper()
    if len(s) == 8:
        return s.upper()
    return "FF000000"


def _fill(color: str) -> PatternFill:
    return PatternFill("solid", start_color=_rgb(color), end_color=_rgb(color))


def _side(color: str, style: str = "thin") -> Side:
    return Side(style=style, color=_rgb(color))


# ---------- 数据整理 ----------


@dataclass
class Line:
    """发布版的一行：一个领导、一个时段、一件（或合并后的若干件）事。"""
    day: Optional[tuple]
    leader: str
    slot: str
    text: str
    others: str
    minutes: int = 999999
    seq: int = 0
    vague: int = 1          # 1=只写「上午/下午」，0=写了钟点。段内先排写了钟点的
    tbd: bool = False
    new: bool = False


def _slot_of(it: Item) -> str:
    """时段：只到上午／下午／全天／晚上／待定，不带钟点。"""
    info = getattr(it, "info", None)
    if info is None:
        return "待定"
    k = info.kind
    if k == "allday":
        return "全天"
    if k == "morning":
        return "上午"
    if k == "afternoon":
        return "下午"
    if k == "evening":
        return "晚上"
    if k == "clock":
        return SLOT_BY_BAND.get(info.band, "下午")
    return "待定"


def _leaders_in(people: str, leaders) -> list:
    """这条事项涉及哪几位行领导（按配置顺序，去重）。

    写「全体班子成员」时展开为全部人 —— 样稿就是这么处理的。
    """
    s = people or ""
    if any(w in s for w in WHOLE_WORDS):
        out, seen = [], set()
        for _name, disp in leaders:
            if disp not in seen:
                seen.add(disp)
                out.append(disp)
        return out
    out, seen = [], set()
    for name, disp in leaders:
        if name and name in s and disp not in seen:
            seen.add(disp)
            out.append(disp)
    return out


def _others(people: str, leaders) -> str:
    """参与人员／部门：原文去掉行领导之后的那些文字。空则破折号。"""
    s = people or ""
    for name, _disp in leaders:
        if not name:
            continue
        for suf in ("纪委书记", "副行长", "书记", "行长"):
            s = s.replace(name + suf, "")
        s = s.replace(name, "")
    for w in sorted(WHOLE_WORDS, key=len, reverse=True):
        s = s.replace(w, "")
    # 收拾残留的分隔符
    s = re.sub(r"[、，,；;]\s*(?=[、，,；;])", "", s)
    parts = []
    for ln in s.split("\n"):
        t = ln.strip().strip("、，,；;：: 　/／")
        if t and t not in ("、", "，", "；", "/", "／"):
            parts.append(t)
    return "；".join(parts) if parts else "—"


def _is_tbd(it: Item, slot: str) -> bool:
    if slot == "待定":
        return True
    return it.status == "tbd" and not is_confirmed(it)


def build_lines(items: list, cfg: Optional[dict] = None,
                new_ids: Optional[set] = None) -> list:
    """把本周事项展开成「一人一事一时段一行」的中间结果。

    - 一个事项有几位行领导参加就拆几行
    - **「全天」拆成「上午」「下午」两条**（2026-11-21 老爸定：
      发布版只说上午、下午，不出现「全天」这种笼统说法）
    - 但拆完若上午下午恰好是同一件事，渲染前会由 `merge_full_day` 合回「全天」
    """
    cfg = cfg or {}
    bcfg = cfg.get("bulletin") or {}
    leaders = bcfg.get("leaders") or DEFAULT_LEADERS
    order = {}
    for _n, disp in leaders:
        order.setdefault(disp, len(order))
    # 别名只用于识别参加人员，不改变四人排序
    aliases = bcfg.get("aliases")
    if aliases is None:
        aliases = DEFAULT_ALIASES
    match = list(leaders) + [(a, d) for a, d in aliases.items() if d in order]

    raw: list = []
    for it in items:
        day = getattr(getattr(it, "info", None), "day", None)
        # 连日期都没写的（"时间待定"）不丢，单独挂到最后一块「时间待定」里。
        # 发布版是给中层看"领导这周在哪"，漏掉一场会就是信息缺口。
        slot = _slot_of(it)
        # 全天的事项在上午、下午各挂一条，两条同 seq 相邻排序
        slots = ("上午", "下午") if slot == "全天" else (slot,)
        others = _others(it.people, match)
        infos = getattr(it, "info", None)
        minutes = getattr(infos, "minutes", 999999)
        vague = getattr(infos, "vague", 1)
        tbd = _is_tbd(it, slot)
        # 发布版只标「新增」淡蓝，不标「修改」——改了时间和地点不需要惊动全行中层。
        # 调用方给了 new_ids 就严格按它判；没给（无基线）才退回看 status。
        is_new = (id(it) in new_ids) if new_ids is not None else (it.status == "new")
        for disp in _leaders_in(it.people, match):
            for sl in slots:
                raw.append(Line(
                    day=day, leader=disp, slot=sl,
                    text=str(it.text or "").strip(),
                    others=others, minutes=minutes, seq=it.seq,
                    vague=vague, tbd=tbd, new=is_new,
                ))

    # 日期 → 领导 → 时段 → 具体/笼统 → 具体时间 → 原顺序
    # vague 这一位是 2026-12-13 补的：12-14 王怀军上午，9:00 的「分行行办会」原来
    # 排在只写「上午」的「零售板块周例会」之后 —— 两者 minutes 都是 540，只能按 seq
    # 定先后，而 seq 是同事填报的先后，跟时间无关。跟主表 sort_key 用同一套口径。
    # 没日期的排最后（day 用 (99,99) 兜底），它们本来就要人工确认
    raw.sort(key=lambda r: (r.day or (99, 99), order.get(r.leader, 99),
                            SLOT_ORDER.get(r.slot, 9), r.vague, r.minutes, r.seq))
    return raw


@dataclass
class SlotRow:
    """发布版真正的一行：某一天、某位领导、某个时段；同段内多条事项收进一格。"""
    day: Optional[tuple]
    leader: str
    slot: str
    items: list                 # list[Line]

    @property
    def tbd(self) -> bool:
        return any(x.tbd for x in self.items)

    @property
    def new(self) -> bool:
        return any(x.new for x in self.items)


def group_rows(lines: list) -> list:
    """把「一事一行」收成「一时段一行」。输入必须已排好序。"""
    out: list = []
    for ln in lines:
        if (out and out[-1].day == ln.day and out[-1].leader == ln.leader
                and out[-1].slot == ln.slot):
            out[-1].items.append(ln)
        else:
            out.append(SlotRow(day=ln.day, leader=ln.leader, slot=ln.slot,
                               items=[ln]))
    return out


def merge_full_day(rows: list) -> list:
    """把「上午、下午恰好是同样几条事项」的两行合回一行「全天」。

    背景（2026-11-21 老爸定）：发布版原则上不写「全天」，全天事项在上午、
    下午各挂一条。但拆完如果这位领导当天上午和下午**就是同一件事**，
    分开写反而啰嗦，合回一条「全天」更清楚。

    判据是「上午那格的事项集合」与「下午那格的事项集合」完全相等
    （事项文字 + 参与人员都一致）。只要上午或下午还夹着别的事，
    集合就不相等，保持拆分 —— 这样才看得出「这项全天，另外下午还多一个会」。

    例：范力 11-24 上午只有贷审会、下午也只有贷审会 → 合「全天」；
        孙辉 11-24 上午只有培训、下午是培训 + 行办会党委会 → 保持拆分。
    """
    out: list = []
    i = 0
    n = len(rows)
    while i < n:
        cur = rows[i]
        # 同一 (日期, 领导) 的连续块
        j = i
        while j < n and rows[j].day == cur.day and rows[j].leader == cur.leader:
            j += 1
        block = rows[i:j]

        am = next((x for x in block if x.slot == "上午"), None)
        pm = next((x for x in block if x.slot == "下午"), None)
        if am is not None and pm is not None:
            sig = lambda r: sorted((x.text, x.others) for x in r.items)
            if sig(am) == sig(pm):
                am.slot = "全天"
                block = [x for x in block
                         if x is not pm]          # 下午那条已被上午那条吸收
                block.sort(key=lambda r: SLOT_ORDER.get(r.slot, 9))

        out.extend(block)
        i = j
    return out


# ---------- 渲染 ----------


def _style(cell, *, size=10, bold=False, bg=None, h="center", v="center",
           wrap=True, indent=0):
    cell.font = Font(name=FONT, size=size, bold=bold, color=_rgb(C_TEXT))
    if bg:
        cell.fill = _fill(bg)
    cell.alignment = Alignment(horizontal=h, vertical=v, wrap_text=wrap,
                               indent=indent)


def _box(cell):
    """黑色细线四边框。老爸版里全表就这一种线，不分内外。"""
    s = Side(style="thin", color=_rgb(BD))
    cell.border = Border(left=s, right=s, top=s, bottom=s)


def _est_rows(text: str, width_units: float, size: float = 10) -> int:
    """估一段文字在给定列宽下要占几行（中文按 1 字、半角按 0.55 字算）。

    合并单元格 Excel 不会自动调行高，只能自己算，否则长条目会被切掉。
    """
    # 10pt 微软雅黑下一个汉字约占 2.0 个列宽单位
    cap = max(6.0, width_units / (2.0 * size / 10.0))
    rows = 0
    for ln in str(text).split("\n"):
        w = 0.0
        for ch in ln:
            w += 1.0 if ord(ch) > 0x2E80 else 0.55
        rows += max(1, math.ceil(w / cap - 1e-9))
    return max(1, rows)


def render(lines: list, *, span: str, source_note: str, path, year: int,
           title: str = DEFAULT_TITLE, subtitle: str = "") -> int:
    """写出一份发布版 xlsx，返回写入了多少条行领导安排。

    版式照老爸 2026-11-21 的「细节优化版」：
    A/G 两列留白，B 日期（纵向合并）｜C 行领导（同人合并）｜D 时段｜E 事项安排｜F 参与部门。
    日期段之间插一条灰色分隔条；全表黑色细线、白底，只有待定/新增才上色。
    他那一版没有「来源：××日登记表」的落款，这里也不写（source_note 只留作接口）。
    """
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_NAME
    ws.sheet_view.showGridLines = False

    for col, w in COL_W.items():
        ws.column_dimensions[col].width = w

    def box_row(row, cols="BCDEF"):
        for col in cols:
            _box(ws[f"{col}{row}"])

    # ---- 第 1 行：留白 ----
    ws.row_dimensions[1].height = H_TOP

    # ---- 第 2 行：标题 ----
    ws.row_dimensions[2].height = H_TITLE
    c = ws["B2"]
    c.value = title
    _style(c, size=17, bold=True, bg=BG_ROW, h="center")
    for col in "CDEF":
        _style(ws[f"{col}2"], size=17, bold=True, bg=BG_ROW, h="center")
    ws.merge_cells("B2:F2")

    # ---- 第 3 行：周区间 ----
    ws.row_dimensions[3].height = H_SUB
    c = ws["B3"]
    c.value = subtitle or span
    _style(c, size=11, bg=BG_ROW, h="center")
    for col in "CDEF":
        _style(ws[f"{col}3"], size=11, bg=BG_ROW, h="center")
    ws.merge_cells("B3:F3")

    # ---- 第 4 行：表头（「事项安排」是 D:E 两列的合称） ----
    ws.row_dimensions[4].height = H_HEAD
    for col, txt in (("B", "日期"), ("C", "行领导"),
                     ("D", "事项安排"), ("F", "参与部门/机构")):
        cell = ws[f"{col}4"]
        cell.value = txt
        _style(cell, size=10, bold=True, bg=BG_HEAD, h="center")
    _style(ws["E4"], size=10, bold=True, bg=BG_HEAD, h="center")
    box_row(4)
    ws.merge_cells("D4:E4")

    # ---- 第 5 行：表头下的灰色分隔条（不画上边框） ----
    _sep(ws, 5, top=False)

    # ---- 明细：一天一段 ----
    rows = merge_full_day(group_rows(lines))
    r = 6
    i = 0
    n = len(rows)
    while i < n:
        day = rows[i].day
        j = i
        while j < n and rows[j].day == day:
            j += 1
        block = rows[i:j]

        first = r
        for sr in block:
            # 一条事项不编号，多条才用「1. 2.」分行（半角点，2026-11-22 模板口径）；
            # 事项之间带分号，参与人员不带
            if len(sr.items) == 1:
                e_text = sr.items[0].text
                f_text = sr.items[0].others
            else:
                e_text = "；\n".join("%d.%s" % (k, x.text)
                                    for k, x in enumerate(sr.items, 1))
                f_text = "\n".join("%d.%s" % (k, x.others)
                                   for k, x in enumerate(sr.items, 1))
            need = max(_est_rows(e_text, ITEM_W - INDENT_W),
                       _est_rows(f_text, PEOPLE_W - INDENT_W))
            ws.row_dimensions[r].height = H_ROW + (need - 1) * H_STEP

            bg = BG_TBD if sr.tbd else (BG_NEW if sr.new else BG_ROW)
            _style(ws.cell(row=r, column=2), bg=BG_ROW)          # B 日期留空
            cc = ws.cell(row=r, column=3)
            cc.value = sr.leader
            _style(cc, bg=BG_ROW)                                 # C 行领导
            dc = ws.cell(row=r, column=4)
            dc.value = sr.slot
            _style(dc, bg=bg)                                     # D 时段
            ec = ws.cell(row=r, column=5)
            ec.value = e_text
            _style(ec, bg=bg, h="left", bold=True, indent=2)       # E 事项
            fc = ws.cell(row=r, column=6)
            fc.value = f_text
            _style(fc, bg=bg, h="left", indent=2)                  # F 参与部门
            box_row(r)
            r += 1

        # ---- B 列日期（覆盖该日全部明细行） ----
        if day:
            wd = WEEK[date(year, day[0], day[1]).weekday()]
            label = "%d月%d日\n（周%s）" % (day[0], day[1], wd)
        else:
            label = "时间待定"
        bc = ws.cell(row=first, column=2)
        bc.value = label
        _style(bc, bg=BG_ROW)
        if r - first > 1:
            ws.merge_cells(start_row=first, start_column=2,
                           end_row=r - 1, end_column=2)

        # ---- C 列同一领导纵向合并（他一天有两个时段时） ----
        k = first
        while k < r:
            led = block[k - first].leader
            m = k + 1
            while m < r and block[m - first].leader == led:
                m += 1
            if m - k > 1:
                ws.merge_cells(start_row=k, start_column=3,
                               end_row=m - 1, end_column=3)
            k = m

        # ---- 段间灰色分隔条（最后一天后面也要，2026-11-22 模板口径） ----
        _sep(ws, r)
        r += 1

        i = j                       # 推进到第二天，别忘了，否则死循环

    # 打印：A4 横向、按宽度缩到一页
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_options.horizontalCentered = True

    from .xlsxio import save_xlsx
    save_xlsx(wb, path)
    # 返回「安排条数」：全天回并后两条算一条，跟表里实际看到的条数一致。
    return sum(len(x.items) for x in rows)


def _sep(ws, row: int, top: bool = True) -> None:
    """日期段之间的灰色分隔条：3.95 高、B:F 合并、灰底黑框。

    表头下面那条（第一条）不画上边框 —— 表头已经自带下边框，
    照模板量出来的就是这样，画重了会显得粗一档。
    """
    ws.row_dimensions[row].height = H_SEP
    for col in "BCDEF":
        cell = ws[f"{col}{row}"]
        _style(cell, bg=BG_SEP, h="left")
        _box(cell)
        if not top:
            bd = cell.border
            cell.border = Border(left=bd.left, right=bd.right,
                                 top=Side(style=None), bottom=bd.bottom)
    ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=6)


def span_text(mon: date) -> str:
    """2026年11月23日—11月29日"""
    end = date.fromordinal(mon.toordinal() + 6)
    return "%d年%d月%d日—%d月%d日" % (mon.year, mon.month, mon.day,
                                     end.month, end.day)


def tag_text(mon: date) -> str:
    """20261123-20261129（文件名用）"""
    end = date.fromordinal(mon.toordinal() + 6)
    return "%04d%02d%02d-%04d%02d%02d" % (mon.year, mon.month, mon.day,
                                         end.year, end.month, end.day)
