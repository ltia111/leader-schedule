# -*- coding: utf-8 -*-
"""邮件版：发给各部门正副总经理、二级分行行长的发布版日程表。

跟三份主表的关系：**数据同源**（云文档本周事项，走同一套润色 / 学习 / 去重合并），
**排版另起一套** —— 按行领导逐人展开、只显示时段不显示钟点、不设地点列。

版式规格照老爸 2026-11-21 提供的样稿（`南京分行行领导日程表（20261123-20261129）.xlsx`）：

    A 列 行领导（同日同领导纵向合并）
    B 列 时段（同日同领导同时段纵向合并）
    C:D 合并 = 事项
    E 列 参与人员／部门

一句话记法：**日期 → 行领导 → 时段 → 事项**，不按领导跨日期汇总。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .core import Item, is_confirmed

# ---------- 版式常量（照样稿量出来的，改这里就是改版式） ----------

FONT = "微软雅黑"

C_TITLE = "FF000073"        # 标题、表头字、日期字（浦发深蓝）
C_BODY = "FF263442"         # 正文
C_SUB = "FF657481"          # 次要说明文字
BG_HEAD = "FFF1F2F8"        # 表头底
BG_DAY = "FFE9EDF7"         # 日期行底
BG_LEADER = "FFF2F5FA"      # 行领导列底
BG_SLOT = "FFF7F9FC"        # 时段列 / 参与人员列底
BG_ITEM_A = "FFFFFFFF"      # 事项列交替底色 A
BG_ITEM_B = "FFFBFCFE"      # 事项列交替底色 B
BG_TBD = "FFFFF3CC"         # 待定（淡黄）
BG_NEW = "FFE7F1FF"         # 新增（淡蓝）

BD_INNER = "FFDFE6EF"       # 明细内线（浅灰蓝）
BD_EDGE = "FFB9C5D8"        # 分隔线 / 外框（稍深灰蓝）
BD_DOUBLE = "FF7180AC"      # 日期行上方的双线
BD_RED = "FFB5222D"         # 副标题下方的红线

H_TITLE = 42
H_SUB = 29
H_NOTE = 26
H_HEAD = 30
H_DAY = 29
H_ROW = 37
H_TOP = 15                  # 第 1 行留给标识

COL_W = {"A": 22, "B": 12, "C": 18, "D": 54, "E": 55}

DEFAULT_TITLE = "南京分行班子成员日程表"
NOTE_LINE = ("按日期、行领导、时段排列；同一事项有多位行领导参加时分别列示。"
             "黄色为待定，浅蓝色为新增。")
SHEET_NAME = "行领导日程"

# 默认行领导顺序与显示名。照样稿的次序：书记 → 秦 → 王 → 孙 → 范。
# 孙晖是老稿里的错写，一并映射到「孙辉副行长」，免得同一个人出现两次。
DEFAULT_LEADERS = [
    ("李智", "李智书记"),
    ("秦正云", "秦正云副行长"),
    ("王怀军", "王怀军副行长"),
    ("孙辉", "孙辉副行长"),
    ("孙晖", "孙辉副行长"),
    ("范力", "范力副行长"),
]

WHOLE_WORDS = ("全体班子成员", "班子全体成员", "班子成员", "全体行领导",
               "行领导", "班子全体")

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
        t = ln.strip().strip("、，,；;：: 　")
        if t and t not in ("、", "，", "；"):
            parts.append(t)
    return "；".join(parts) if parts else "—"


def _is_tbd(it: Item, slot: str) -> bool:
    if slot == "待定":
        return True
    return it.status == "tbd" and not is_confirmed(it)


def build_lines(items: list, cfg: Optional[dict] = None,
                new_ids: Optional[set] = None) -> list:
    """把本周事项展开成发布版的行。

    - 一个事项有几位行领导参加就拆几行（样稿规则 4）
    - 同一天 / 同一领导 / 同一时段，且参与人员文字相同的几件事，合并成一格，
      用「；」连接（样稿规则 5）
    """
    cfg = cfg or {}
    bcfg = cfg.get("bulletin") or {}
    leaders = bcfg.get("leaders") or DEFAULT_LEADERS
    order = {disp: i for i, (_n, disp) in enumerate(leaders)}

    raw: list = []
    for it in items:
        day = getattr(getattr(it, "info", None), "day", None)
        # 连日期都没写的（"时间待定"）不丢，单独挂到最后一块「时间待定」里。
        # 发布版是给中层看"领导这周在哪"，漏掉一场会就是信息缺口。
        slot = _slot_of(it)
        others = _others(it.people, leaders)
        infos = getattr(it, "info", None)
        minutes = getattr(infos, "minutes", 999999)
        # 发布版只标「新增」淡蓝，不标「修改」——改了时间和地点不需要惊动全行中层。
        # 调用方给了 new_ids 就严格按它判；没给（无基线）才退回看 status。
        is_new = (id(it) in new_ids) if new_ids is not None else (it.status == "new")
        for disp in _leaders_in(it.people, leaders):
            raw.append(Line(
                day=day, leader=disp, slot=slot, text=str(it.text or "").strip(),
                others=others, minutes=minutes, seq=it.seq,
                tbd=_is_tbd(it, slot), new=is_new,
            ))

    # 日期 → 领导 → 时段 → 具体时间 → 原顺序
    # 没日期的排最后（day 用 (99,99) 兜底），它们本来就要人工确认
    raw.sort(key=lambda r: (r.day or (99, 99), order.get(r.leader, 99),
                            SLOT_ORDER.get(r.slot, 9), r.minutes, r.seq))

    # 同一天 / 同领导 / 同时段 / 同参与人员 → 合并到一格
    out: list = []
    for ln in raw:
        if out:
            prev = out[-1]
            if (prev.day == ln.day and prev.leader == ln.leader
                    and prev.slot == ln.slot and prev.others == ln.others):
                if ln.text and ln.text not in prev.text.split("；"):
                    prev.text = f"{prev.text}；{ln.text}"
                prev.tbd = prev.tbd or ln.tbd
                prev.new = prev.new or ln.new
                continue
        out.append(Line(**{**ln.__dict__}))
    return out


# ---------- 渲染 ----------


def _style(cell, *, font=None, size=10, bold=False, color=C_BODY,
           bg=None, h="left", v="center", wrap=True, indent=0):
    cell.font = Font(name=FONT, size=size, bold=bold, color=_rgb(color))
    if bg:
        cell.fill = _fill(bg)
    cell.alignment = Alignment(horizontal=h, vertical=v, wrap_text=wrap, indent=indent)


def _borders(cell, *, left=None, right=None, top=None, bottom=None):
    cell.border = Border(
        left=left or Side(style=None), right=right or Side(style=None),
        top=top or Side(style=None), bottom=bottom or Side(style=None))


def render(lines: list, *, span: str, source_note: str, path, year: int,
           title: str = DEFAULT_TITLE, subtitle: str = "") -> int:
    """写出一份发布版 xlsx，返回写入了多少条行领导安排。"""
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_NAME
    ws.sheet_view.showGridLines = False

    for col, w in COL_W.items():
        ws.column_dimensions[col].width = w

    inner = _side(BD_INNER)
    edge = _side(BD_EDGE)

    # ---- 第 1 行：标识位（留给浦发 logo，暂空） ----
    ws.row_dimensions[1].height = H_TOP

    # ---- 第 2 行：标题 ----
    ws.merge_cells("A2:E2")
    ws.row_dimensions[2].height = H_TITLE
    c = ws["A2"]
    c.value = title
    _style(c, size=17, bold=True, color=C_TITLE, bg="FFFFFF", h="center")

    # ---- 第 3 行：周区间（下方一条红线） ----
    ws.merge_cells("A3:E3")
    ws.row_dimensions[3].height = H_SUB
    for col in "ABCDE":
        _borders(ws[f"{col}3"], bottom=_side(BD_RED, "medium"))
    c = ws["A3"]
    c.value = subtitle or span
    _style(c, size=9, color=C_SUB, bg="FFFFFF", h="center")

    # ---- 第 4 行：说明 ----
    ws.merge_cells("A4:E4")
    ws.row_dimensions[4].height = H_NOTE
    c = ws["A4"]
    c.value = NOTE_LINE
    _style(c, size=9, color=C_SUB, bg="FFFFFF", h="left")

    # ---- 第 5 行：表头 ----
    ws.row_dimensions[5].height = H_HEAD
    ws.merge_cells("C5:D5")
    for col, txt in (("A", "行领导"), ("B", "时段"), ("C", "事项"),
                     ("E", "参与人员／部门")):
        cell = ws[f"{col}5"]
        cell.value = txt
        _style(cell, size=10, bold=True, color=C_TITLE, bg=BG_HEAD, h="center")
    _style(ws["D5"], size=10, bold=True, color=C_TITLE, bg=BG_HEAD, h="center")
    for col in "ABCDE":
        _borders(ws[f"{col}5"], bottom=_side(BD_DOUBLE, "medium"))

    # ---- 明细 ----
    r = 6
    n = len(lines)
    i = 0
    tone = 0                    # 事项列交替底色
    while i < n:
        day = lines[i].day
        # 同一天的整段
        j = i
        while j < n and lines[j].day == day:
            j += 1
        block = lines[i:j]

        # 日期行
        day_row = r
        ws.row_dimensions[day_row].height = H_DAY
        for col in range(1, 6):
            cell = ws.cell(row=day_row, column=col)
            cell.fill = _fill(BG_DAY)
            _borders(cell, top=_side(BD_DOUBLE, "double"))
        ws.merge_cells(start_row=day_row, start_column=1,
                       end_row=day_row, end_column=4)
        dc = ws.cell(row=day_row, column=1)
        if day:
            wd = WEEK[date(year, day[0], day[1]).weekday()]
            label = "%d月%d日（周%s）" % (day[0], day[1], wd)
        else:
            label = "时间待定"
        dc.value = "\u3000" + label
        _style(dc, size=10, bold=True, color=C_TITLE, bg=BG_DAY, h="left")
        ec = ws.cell(row=day_row, column=5)
        ec.value = "%d 条行领导安排\u3000" % len(block)
        _style(ec, size=9, color=C_SUB, bg=BG_DAY, h="right")

        # 明细行：block 里的第 idx 条就落在 base_row + idx 行。
        # 合并范围一律用绝对行号算，别用「当前行指针」——
        # 同一天第二个领导组会算回当天第一行，把整列合成一片（11-21 踩过）。
        base_row = day_row + 1
        k = 0
        while k < len(block):
            led = block[k].leader
            m = k
            while m < len(block) and block[m].leader == led:
                m += 1

            # 该领导组内按时段分段（连续的算一段）
            s = k
            while s < m:
                slot = block[s].slot
                t = s
                while t < m and block[t].slot == slot:
                    t += 1

                for idx in range(s, t):
                    ln = block[idx]
                    row = base_row + idx
                    ws.row_dimensions[row].height = H_ROW
                    base = BG_TBD if ln.tbd else (BG_NEW if ln.new else None)
                    item_bg = base or (BG_ITEM_A if tone % 2 == 0 else BG_ITEM_B)

                    # A 列 行领导
                    a = ws.cell(row=row, column=1)
                    a.value = led
                    _style(a, size=10, color=C_BODY, bg=BG_LEADER, h="center")
                    # B 列 时段
                    b = ws.cell(row=row, column=2)
                    b.value = ln.slot
                    _style(b, size=10, color=C_BODY, bg=BG_SLOT, h="center")
                    # C 列 事项（原生缩进 2 级 + 自动换行）
                    cc = ws.cell(row=row, column=3)
                    cc.value = ln.text
                    _style(cc, size=10, bold=True, color=C_BODY, bg=item_bg,
                           h="left", indent=2)
                    # D 列随后并入 C（合并区右侧那半格，样式给到才不留白）
                    cd = ws.cell(row=row, column=4)
                    _style(cd, size=10, bold=True, color=C_BODY, bg=item_bg,
                           h="left", indent=2)
                    # E 列 参与人员／部门
                    e = ws.cell(row=row, column=5)
                    e.value = ln.others
                    _style(e, size=10, color=C_SUB, bg=base or BG_SLOT,
                           h="left", indent=2)

                    for col in range(1, 6):
                        _borders(ws.cell(row=row, column=col),
                                 left=edge if col == 1 else inner,
                                 right=edge if col == 5 else inner,
                                 top=inner, bottom=inner)

                    ws.merge_cells(start_row=row, start_column=3,
                                   end_row=row, end_column=4)
                    tone += 1

                # 时段列合并（同领导、同时段、多行时）
                if t - s > 1:
                    ws.merge_cells(start_row=base_row + s, start_column=2,
                                   end_row=base_row + t - 1, end_column=2)
                s = t

            # 领导列合并（同一天、同领导、多行时）
            if m - k > 1:
                ws.merge_cells(start_row=base_row + k, start_column=1,
                               end_row=base_row + m - 1, end_column=1)
            k = m

        r = base_row + len(block)
        i = j                       # 推进到第二天，别忘了，否则死循环

    # ---- 落款 ----
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=5)
    ws.row_dimensions[r].height = H_DAY
    c = ws.cell(row=r, column=1)
    c.value = source_note
    _style(c, size=9, color=C_SUB, bg="FFFFFF", h="left")

    from .xlsxio import save_xlsx
    save_xlsx(wb, path)
    return n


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
