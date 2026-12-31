# -*- coding: utf-8 -*-
"""日程表核心模型：读取、时间解析、排序、着色判定、自检。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

WEEK_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# ---------- 颜色解析（openpyxl 的 theme+tint 转 RGB） ----------
_THEME_FALLBACK = {
    0: "FFFFFF", 1: "000000", 2: "E7E6E6", 3: "44546A",
    4: "4874CB", 5: "ED7D31", 6: "ED7D31", 7: "70AD47",
    8: "0563C1", 9: "954F72",
}


def _hex_to_rgb(h: str) -> tuple:
    h = h.lstrip("#")[-6:]
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgb_to_hex(t) -> str:
    return "%02X%02X%02X" % t


def _apply_tint(rgb: tuple, tint: float) -> tuple:
    """按 Excel 规则对 RGB 施加 tint（在 HSL 亮度通道上）。"""
    r, g, b = [v / 255.0 for v in rgb]
    mx, mn = max(r, g, b), min(r, g, b)
    lum = (mx + mn) / 2
    if mx == mn:
        h = s = 0.0
    else:
        d = mx - mn
        s = d / (2 - mx - mn) if lum > 0.5 else d / (mx + mn)
        if mx == r:
            h = ((g - b) / d) % 6
        elif mx == g:
            h = (b - r) / d + 2
        else:
            h = (r - g) / d + 4
        h /= 6
    lum = lum * (1 + tint) if tint < 0 else lum + (1 - lum) * tint
    lum = min(1.0, max(0.0, lum))
    if s == 0:
        r = g = b = lum
    else:
        q = lum * (1 + s) if lum < 0.5 else lum + s - lum * s
        p = 2 * lum - q

        def hue(t):
            t = t % 1
            if t < 1 / 6:
                return p + (q - p) * 6 * t
            if t < 1 / 2:
                return q
            if t < 2 / 3:
                return p + (q - p) * (2 / 3 - t) * 6
            return p

        r, g, b = hue(h + 1 / 3), hue(h), hue(h - 1 / 3)
    return tuple(int(round(v * 255)) for v in (r, g, b))


def cell_fill_rgb(cell, theme_map=None) -> Optional[str]:
    """返回单元格填充色的 RRGGBB；无填充返回 None。"""
    fill = cell.fill
    if fill is None or fill.patternType != "solid":
        return None
    c = fill.fgColor
    try:
        if c.type == "rgb" and c.rgb and c.rgb != "00000000":
            return c.rgb[-6:].upper()
        if c.type == "theme":
            base = (theme_map or _THEME_FALLBACK).get(c.theme, "FFFFFF")
            return _rgb_to_hex(_apply_tint(_hex_to_rgb(base), c.tint or 0.0))
        if c.type == "indexed":
            idx = {64: None, 5: "FFFF00", 44: "FFC000"}.get(c.indexed)
            return idx
    except Exception:
        return None
    return None


def classify_fill(rgb: Optional[str]) -> Optional[str]:
    """把填充色归类为 tbd(黄) / new(蓝) / None。"""
    if not rgb:
        return None
    r, g, b = _hex_to_rgb(rgb)
    if b > r + 12 and b > g + 12 and b > 150:      # 偏蓝
        return "new"
    if r > 190 and g > 180 and b < r - 25 and b < 225:  # 偏黄
        return "tbd"
    return None


# ---------- 时间解析 ----------
RE_DATE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")
RE_CLOCK = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")


@dataclass
class TimeInfo:
    day: Optional[tuple] = None          # (month, day)
    day2: Optional[tuple] = None         # 跨天事项的结束日
    minutes: int = 999999                # 当日排序权重（分钟）
    kind: str = "unknown"                # allday/morning/afternoon/evening/clock/none
    tbd: bool = False                    # 时间待定
    # 当日排序（老爸 11-09 修正，12-10 再调）：
    #   先按半天分段　1 上午段 → 2 下午段 → 3 晚上段 → 9 没写时间
    #   「全天」在 sort_key 里再定位：含李书记 → -1（当天最前），
    #   其余 → 5（已确定事项之后、待定之前）。
    #   段内再分「具体/笼统」：vague=0 的按钟点先后排在前面，
    #   vague=1（只写"上午""下午"）的垫在该段末尾。
    # 旧算法拿"下午"当 14:00 用，导致 15:00 被顶到"下午"后面，
    # 现在"下午"只落到时段末尾，不再抢占中间位置。
    band: int = 9
    vague: int = 1
    tier: int = 3                        # 保留字段，已不参与排序


def _band_of(minute: int) -> int:
    """把一个钟点归到半天时段：上午段 / 下午段 / 晚上段。"""
    if minute < 12 * 60:
        return 1
    if minute < 18 * 60:
        return 2
    return 3


def parse_time(text: str, cfg_sort: dict) -> TimeInfo:
    """从"时间"列文本解析出日期与当日排序权重。"""
    info = TimeInfo()
    if not text:
        info.tbd = True
        return info
    s = str(text).replace("\r", "")
    dates = RE_DATE.findall(s)
    if dates:
        info.day = (int(dates[0][0]), int(dates[0][1]))
        if len(dates) > 1:
            info.day2 = (int(dates[1][0]), int(dates[1][1]))
    clocks = RE_CLOCK.findall(s)
    has_clock = bool(clocks)
    clock_min = None
    if has_clock:
        hh, mm = int(clocks[0][0]), int(clocks[0][1])
        if 0 <= hh < 24 and 0 <= mm < 60:
            clock_min = hh * 60 + mm

    if "全天" in s:
        info.kind, info.minutes, info.tier = "allday", 0, 0
        info.band, info.vague = 0, 0
    elif clock_min is not None:
        info.kind, info.minutes, info.tier = "clock", clock_min, 1
        info.band, info.vague = _band_of(clock_min), 0
    elif "上午" in s:
        info.kind, info.minutes, info.tier = "morning", 0, 2
        info.band, info.vague = 1, 1
    elif "下午" in s:
        info.kind, info.minutes, info.tier = "afternoon", 0, 2
        info.band, info.vague = 2, 1
    elif "晚" in s:
        info.kind, info.minutes, info.tier = "evening", 0, 2
        info.band, info.vague = 3, 1

    if info.day is None:
        info.minutes = 999999
        info.tier = 3
        info.band, info.vague = 9, 1
    if "时间待定" in s and not has_clock:
        info.tbd = True
    if info.day is None:
        info.tbd = True
    return info


# ---------- 数据模型 ----------
# 置顶关键词：命中的事项不按时间排、直接放当天第一条。
# 老爸 11-08 定：不再给任何事项开后门，全部按时间排（党委会也一样），
# 所以默认为空。要恢复某条置顶，往 config.json 的 sort.top_keywords 里加词即可。
TOP_KEYWORDS: tuple = ()

# 「李书记参加」的判定关键词（2026-12-10 老爸定的排序规则要用它）：
#   · 全天 + 李书记参加 → 放当天所有事项之前
#   · 上午／下午／晚上 段内 → 李书记参加的排在该段最前
# 判定两条路：● 勾了，或参加人员里点了他的名。
# 为什么两条都要：12-12「总行月度经营形势分析会」people 只写了"各部室负责人"、
# 但 ● 是勾上的；反过来也有人只写了「李智书记」忘了勾 ●。
SECRETARY_KEYS: tuple = ("李智", "李书记")


def configure_sort(cfg: dict) -> None:
    """从配置注入排序口径（build.py / tools 双入口都要调，口径必须一致）。"""
    global SECRETARY_KEYS
    keys = ((cfg or {}).get("sort") or {}).get("secretary_keywords")
    if keys:
        SECRETARY_KEYS = tuple(str(k) for k in keys if str(k).strip())

# 事项里常自带「（时间待定）」「(待定)」这类括注。表格已经用浅黄标出待定，
# 再在正文里写一遍是重复信息，出表前统一抹掉。
# 只匹配"纯粹的待定说明"——括号里除待定与时间/地点/顿号/逗号外没有别的字，
# 像「（时间待定，具体另行通知）」这种带信息的，原样保留。
RE_TBD_NOTE = re.compile(
    r"[（(【\[]\s*(?:时间|地点|日期|及|、|，|,|\s){0,10}待定"
    r"(?:时间|地点|日期|及|、|，|,|\s){0,10}[）)】\]]"
)


def clean_text(text: str) -> str:
    """去掉事项文字里冗余的「（时间待定）」类括注。"""
    if not text:
        return text
    raw = str(text)
    out = RE_TBD_NOTE.sub("", raw)
    out = re.sub(r"[ \t\u3000]{2,}", " ", out).strip(" \t\u3000")
    out = re.sub(r"[，,、；;]\s*。", "。", out)      # 删完括号后"，，。"这种病句
    return out or raw


@dataclass
class Item:
    seq: int
    li: bool                      # ● 李行长参加
    text: str                     # 事项
    time_raw: str
    place: str
    people: str
    material: str
    remark: str
    status: str = "normal"        # normal / tbd / new
    src_row: Optional[int] = None
    src_height: Optional[float] = None
    info: TimeInfo = field(default_factory=TimeInfo)
    issues: list = field(default_factory=list)
    top: int = 1                  # 0 = 置顶（行办会、党委会），1 = 正常按时间排
    # 日期格写的是「下周」这种模糊写法时置 True：归到下周预告，时间仍显示待定。
    # 老爸 2026-11-19：「拜访镇江市政府」是下周的事但还没定周几。
    next_hint: bool = False

    def __post_init__(self):
        self.text = clean_text(self.text)
        if TOP_KEYWORDS and any(w in self.text for w in TOP_KEYWORDS):
            self.top = 0

    @property
    def with_secretary(self) -> bool:
        """李智书记是否参加这条（● 勾了，或参加人员里点了他的名）。"""
        if self.li:
            return True
        s = self.people or ""
        return any(k in s for k in SECRETARY_KEYS)

    @property
    def sort_key(self):
        # 当日排序：全天 → 上午段 → 下午段 → 晚上段 → 没写时间；
        # 段内先按钟点先后排确定的事项，笼统的「上午/下午/晚上」垫在段尾。
        # 老爸 11-09：「周三下午」要先把 13:30、14:00、15:00 排完，
        # 再把没定钟点的「下午」放后面。
        #
        # 老爸 12-10 加了两条（band 数值按"先排先后"重新分配）：
        #   全天 + 李书记参加 → band -1，当天所有事项之前；
        #   全天（其他人）     → band 5，当天已确定事项之后、待定(9)之前。
        #   半天段内           → lead 0/1，李书记参加的排该段最前，其余按原时间顺序。
        d = self.info.day or (99, 99)
        band = self.info.band
        if band == 0:                       # 全天
            band = -1 if self.with_secretary else 5
            lead = 0
        else:
            lead = 0 if self.with_secretary else 1
        return (d[0], d[1], self.top, band, lead,
                self.info.vague, self.info.minutes, self.seq)


# 地点里出现这些词，说明还没定死
RE_PLACE_TBD = re.compile(r"待定|另行通知|另定|未定|再定|待确认")


def is_confirmed(it: "Item") -> bool:
    """这条日程算不算「已经确定」。

    填报时勾了「时间待定」，但时间已经精确到钟点（14:00、16:30-17:30）、
    地点也具体（不为空、不写着「待定」），那就是定了——不该再刷黄。
    只有时间笼统（上午／下午／全天）或地点没定的，才是真待定。
    """
    if it.info.kind != "clock":
        return False
    place = (it.place or "").strip()
    if not place:
        return False
    return not RE_PLACE_TBD.search(place)


def group_by_day(items: list) -> list:
    """按日期分组，返回 [(day, [items]), ...]；无日期的归到 None 组，排最后。"""
    buckets, order = {}, []
    for it in items:
        key = it.info.day
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(it)
    # 有日期的按日期排序，None 组永远最后
    dated = sorted([k for k in order if k is not None])
    keys = dated + ([None] if None in buckets else [])
    return [(k, sorted(buckets[k], key=lambda x: x.sort_key)) for k in keys]


def sort_items(items: list) -> list:
    return [it for _, group in group_by_day(items) for it in group]


# ---------- 读取 ----------
HEADER_ROW = 3
BODY_FIRST = 4

# 列位置：A序号 B● C事项 D时间 E地点 F参会 G材料 H备注
COL_SEQ, COL_LI, COL_TEXT, COL_TIME, COL_PLACE, COL_PEOPLE, COL_MATERIAL, COL_REMARK = range(1, 9)


def read_items(ws, cfg: dict):
    """从工作表读取全部事项。返回 (items, note_text, meta)。"""
    items, note = [], ""
    max_row = ws.max_row
    for r in range(BODY_FIRST, max_row + 1):
        seq_v = ws.cell(r, COL_SEQ).value
        text_v = ws.cell(r, COL_TEXT).value
        # 说明行：A 列是文字而不是数字
        if isinstance(seq_v, str) and ("说明" in seq_v or "备注" in seq_v):
            note = seq_v
            break
        if all(ws.cell(r, c).value in (None, "") for c in range(1, 9)):
            continue
        if text_v in (None, "") and seq_v in (None, ""):
            continue
        # 判断黄色/蓝色：取整行第一个有填充的单元格
        status = "normal"
        for c in range(1, 9):
            cls = classify_fill(cell_fill_rgb(ws.cell(r, c)))
            if cls == "tbd":
                status = "tbd"
                break
            if cls == "new" and status == "normal":
                status = "new"
        li_raw = ws.cell(r, COL_LI).value
        it = Item(
            seq=int(seq_v) if isinstance(seq_v, (int, float)) else (len(items) + 1),
            li=bool(li_raw) and "●" in str(li_raw),
            text=str(text_v or "").strip(),
            time_raw=str(ws.cell(r, COL_TIME).value or "").strip(),
            place=str(ws.cell(r, COL_PLACE).value or "").strip(),
            people=str(ws.cell(r, COL_PEOPLE).value or "").strip(),
            material=str(ws.cell(r, COL_MATERIAL).value or "").strip(),
            remark=str(ws.cell(r, COL_REMARK).value or ""),
            status=status,
            src_row=r,
            src_height=ws.row_dimensions[r].height,
        )
        it.info = parse_time(it.time_raw, cfg["sort"])
        items.append(it)

    # 标题与副标题
    title = str(ws.cell(1, 1).value or "").strip()
    subtitle = str(ws.cell(2, 1).value or "").strip()
    return items, note, {"title": title, "subtitle": subtitle}


def _y(year: Optional[int] = None) -> int:
    """年份兜底：调用方没指定就用当前年，避免跨年后表还是旧的。"""
    return int(year) if year else date.today().year


def resolve_year(month: int, day: int, base_year: Optional[int] = None,
                 ref: Optional[date] = None) -> int:
    """只有月、日时该算哪一年 —— 跨年用，取离参考日（默认今天）最近的那年。

    12 月底翻到 2027 年第一周，同事提前填「1月6日」，按当年（2026）算就变成
    快一年前的日期，会被当远期/过期：星期几算错、主表收不进来、远期库一进就清。
    2026-12-31 出 2027-01-04 那一周时踩到。
    """
    ref = ref or date.today()
    y0 = _y(base_year)
    best_y, best_gap = y0, None
    for y in (y0 - 1, y0, y0 + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        gap = abs((d - ref).days)
        if best_gap is None or gap < best_gap:
            best_y, best_gap = y, gap
    return best_y


def day_date(day, year: Optional[int] = None) -> date:
    """(月, 日) + 年 → date，跨年自动归到最近的那一年。"""
    m, d = int(day[0]), int(day[1])
    return date(resolve_year(m, d, _y(year)), m, d)


# ---------- 自检 ----------
def validate(items: list, note: str, year: Optional[int] = None) -> list:
    """返回问题清单；空列表表示通过。"""
    problems = []
    if not items:
        problems.append("表体没有任何事项")
        return problems

    for it in items:
        if not it.text:
            problems.append(f"第 {it.src_row} 行缺事项名称")
        if not it.time_raw:
            problems.append(f"第 {it.src_row} 行「{it.text}」缺时间")
        # 体检必须跟出表用同一套判定：勾了「待定」但时间精确到钟点、地点也具体的，
        # is_confirmed 认作已确定，渲染时不刷黄——体检不能只认原始勾选，
        # 否则每天都会报这一条假警（11-24 踩过）。
        if it.info.tbd and not is_confirmed(it) and it.status != "tbd":
            problems.append(f"第 {it.src_row} 行「{it.text}」时间待定但没标黄")
        if it.status == "tbd" and not it.info.tbd and it.info.kind == "clock":
            problems.append(
                f"第 {it.src_row} 行「{it.text}」标了黄底但时间是具体时刻"
                f"（{it.time_raw.splitlines()[0][:18]}），"
                f"如果是复制上一行带来的底色，请清除——否则会被当成待定事项")
        if it.info.day is None and it.status != "tbd":
            problems.append(f"第 {it.src_row} 行「{it.text}」解析不出日期，已当作待定排到最后")
        if it.info.day is not None and it.info.kind == "unknown" and not it.info.tbd:
            problems.append(f"第 {it.src_row} 行「{it.text}」只写了日期没写时段，会排在当天最后")

    # 日期必须落在同一周内且连续可识别
    y = _y(year)
    days = sorted({it.info.day for it in items if it.info.day})
    if days:
        span = (day_date(days[-1], y) - day_date(days[0], y)).days
        if span > 6:
            problems.append(f"事项跨越 {span + 1} 天，超出一周范围，请确认是否含下周事项")
    return problems


def check_li(items: list, lis: list, label: str = "") -> list:
    """领导版自检：条数与 ● 数一致（序号在渲染时按位置重排 1..N）。"""
    tag = f"{label}版" if label else "领导版"
    problems = []
    marked = [it for it in items if it.li]
    if len(marked) != len(lis):
        problems.append(f"{tag}条数 {len(lis)} 与登记表 ● 数 {len(marked)} 不一致")
    if not lis:
        problems.append(f"登记表里没有任何 ● 标记，{tag}将是空表")
    return problems


def week_span(items: list, year: Optional[int] = None):
    """返回本周的周一和周日 (月, 日)。

    以最早事项所在周的周一、最晚事项所在周的周日为准，所以一周之内
    无论增删事项，范围都固定不变——标题和文件名不会天天跟着变。
    """
    days = sorted({it.info.day for it in items if it.info.day})
    if not days:
        return None
    y = _y(year)
    first = day_date(days[0], y)
    last = day_date(days[-1], y)
    mon = first - timedelta(days=first.weekday())
    sun = last + timedelta(days=6 - last.weekday())
    return (mon.month, mon.day), (sun.month, sun.day)


def week_label(items: list, year: Optional[int] = None) -> str:
    """生成 (11.2-11.8) 形式的副标题，固定为周一至周日。"""
    span = week_span(items, year)
    if not span:
        return ""
    a, b = span
    return f"（{a[0]}.{a[1]}-{b[0]}.{b[1]}）"


# ---------- 周区间（工作表命名 / 本周下周切分都用这一套） ----------
def monday_of(d: date) -> date:
    """取某天所在周的周一。"""
    return d - timedelta(days=d.weekday())


def tag_of_week(mon: date) -> str:
    """周区间标签，用于工作表名和文件名：20261109-20261115。"""
    sun = mon + timedelta(days=6)
    return f"{mon:%Y%m%d}-{sun:%Y%m%d}"


def week_range_label(mon: date) -> str:
    """副标题：本周 (11.9-11.15)。"""
    sun = mon + timedelta(days=6)
    return f"（{mon.month}.{mon.day}-{sun.month}.{sun.day}）"


def item_date(it, year: Optional[int] = None) -> Optional[date]:
    """把事项的 (月, 日) 还原成日期；解析不出的返回 None。"""
    day = getattr(getattr(it, "info", None), "day", None)
    if not day:
        return None
    y = _y(year)
    try:
        return day_date(day, y)
    except (ValueError, TypeError):
        return None


def split_by_week(items: list, mon: date, year: Optional[int] = None) -> tuple:
    """按「本周 / 下周 / 更远」三档切开。

    返回 (本周, 下周, 更远)。无日期的事项归入本周——它们本来就是
    要人工确认的，放在主表上最容易被看见。
    """
    this_week, next_week, far = [], [], []
    for it in items:
        d = item_date(it, year)
        if d is None:
            # 日期写成「下周」这类模糊说法的，归到下周预告（时间仍显示待定）；
            # 其余无日期的留在本周，它们本来就是要人工确认的。
            if getattr(it, "next_hint", False):
                next_week.append(it)
            else:
                this_week.append(it)
            continue
        delta = (d - mon).days
        if 0 <= delta <= 6:
            this_week.append(it)
        elif 7 <= delta <= 13:
            next_week.append(it)
        else:
            far.append(it)
    return this_week, next_week, far


# ---------- 参加人员排版 ----------
# 原表规律：第一行行领导，第二行起是部门/其他人。
# 填报人常写成「李智书记 机构部」挤在一行，这里统一拆成两行。
# 2026-11-14 起行领导一律写「姓名+职务」（李智书记 / 王怀军副行长…），
# 全名同时在 config.people.extra_leaders 里登记一份，兜住这里认不出的写法。
LEADER_WORDS = ("班子全体成员", "班子成员", "行领导班子", "班子全体",
                "全体行领导", "行领导")
LEADER_NOT = {"分管行长", "各分管行长", "机构分管行长", "零售分管行长"}
# 机构负责人的头衔不是「班子成员」（老爸 2026-11-15 指出）：
# 「泰州分行行长」「扬州分行行长」和「科技金融部负责人」一样是中层，
# 不能跟李智书记、秦正云副行长并排放在第一行。
# 本行行领导一律写「姓名+职务」，不会带「分行/支行/总行/省行」这种机构前缀。
INSTITUTION_WORDS = ("分行", "支行", "总行", "省行", "营业部")


def is_leader(seg: str, extra=()) -> bool:
    """判断一个片段是不是行领导。"""
    s = (seg or "").strip()
    if not s:
        return False
    for k in LEADER_WORDS:
        if k in s:
            return True
    for k in extra or ():
        if k and k in s:
            return True
    if s in LEADER_NOT:
        return False
    # 机构负责人（泰州分行行长、扬州分行行长、总行某部总经理）→ 中层，不算班子成员
    for k in INSTITUTION_WORDS:
        if k in s:
            return False
    # 姓+职务：李书记 / 秦行长 / 李副行长 / 张纪委书记
    # 2026-11-14 起填报统一写「姓名+职务」，如「王怀军副行长」（6 字），
    # 所以长度上限从 6 放宽到 8，四字姓名的全称也认。
    for suf in ("书记", "行长"):
        if s.endswith(suf) and 2 <= len(s) <= 8:
            return True
    return False


def format_people(text, extra_leaders=()) -> str:
    """把参会人员整理成「第一行领导、其余部门各占一行」。"""
    raw = str(text or "").strip()
    if not raw:
        return raw
    blocks = [b for b in re.split(r"[\n\r\t\u3000 ]+", raw) if b.strip()]
    leaders, others = [], []
    for b in blocks:
        segs = [x for x in re.split(r"[、，,；;／/]+", b) if x.strip()]
        lead = [x for x in segs if is_leader(x, extra_leaders)]
        rest = [x for x in segs if not is_leader(x, extra_leaders)]
        if not lead:
            others.append(b)          # 整块没有领导：原样保留，不重新拼接
        elif not rest:
            leaders.extend(lead)      # 整块都是领导
        else:
            leaders.extend(lead)      # 混合块才拆开
            others.append("、".join(rest))
    out = []
    if leaders:
        merged = []
        for x in leaders:
            if x not in merged:
                merged.append(x)
        out.append("、".join(merged))
    out.extend(others)
    return "\n".join(out)


def week_dates(items: list, year: Optional[int] = None) -> list:
    """返回本周七个日期（补齐缺失的日子）。"""
    days = sorted({it.info.day for it in items if it.info.day})
    if not days:
        return []
    y = _y(year)
    start = day_date(days[0], y)
    end = day_date(days[-1], y)
    out, cur = [], start
    while cur <= end:
        out.append((cur.month, cur.day, WEEK_CN[cur.weekday()]))
        cur += timedelta(days=1)
    return out
