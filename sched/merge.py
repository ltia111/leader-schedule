# -*- coding: utf-8 -*-
"""把腾讯文档里每人的填报 Sheet 合并成一份日程数据。

输入：一份腾讯文档（第一张"汇总" + 若干张以人名命名的填报 Sheet）
输出：list[Item]（与本地 xlsx 同一套模型，下游排序/渲染完全复用）
      顺便把结果写回"汇总" Sheet，你在网页上就能看到最终样子。

设计要点：
  - 列按表头名定位，不按顺序，你调整列顺序也不会错。
  - 日期支持 11-05 / 11月5日 / 11/5 / 11.5 四种写法。
  - 时间归一化成原表写法："上午8:30"、"下午13:00-17:00"、"全天"、"时间待定"。
  - 每条事项带"填报人"，出表后能追溯是谁报的。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Optional

from . import tcloud as tc
from .core import Item, TimeInfo, is_confirmed, parse_time, resolve_year

# 填报 Sheet 的列名（按名取，不按位置）
C_DATE, C_TIME, C_TEXT = "日期", "时间", "事项"
# 表头 2026-11-14 起统一叫「参加人员」（原「参会人员」）。旧表还要能读，
# 所以下面 ALIAS 里留一份旧写法，读取时两种都认。
C_PLACE, C_PEOPLE, C_MATERIAL = "地点", "参加人员", "材料准备"
C_TBD, C_REMARK = "待定", "备注"
# 表头别名：左边是现行写法，右边是历史写法（只用于读取，写出永远用现行写法）
HEAD_ALIAS = {C_PEOPLE: ("参会人员",)}
# 「领导是否参加」这一列的名字可配（各单位叫法不同），默认沿用「李行长参加」
DEFAULT_LEADER_COL = "李行长参加"
C_LI = DEFAULT_LEADER_COL
BASE_FIELDS = [C_DATE, C_TIME, C_TEXT, C_PLACE, C_PEOPLE, C_MATERIAL, C_TBD, C_REMARK]


def fill_fields(leader_col: str = DEFAULT_LEADER_COL) -> list[str]:
    """一张填报表应该有的列（领导列插在材料准备之后，便于刷卡顺序一致）。"""
    return [C_DATE, C_TIME, C_TEXT, C_PLACE, C_PEOPLE, C_MATERIAL,
            leader_col or DEFAULT_LEADER_COL, C_TBD, C_REMARK]


FILL_FIELDS = fill_fields()

SUM_HEAD = ["序号", "●", "事项", "时间", "地点", "参加人员", "材料准备", "备注", "填报人"]

CN_WEEK = "一二三四五六日"
RE_D_CN = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日?")
RE_D_NUM = re.compile(r"(\d{1,2})\s*[-/.]\s*(\d{1,2})(?!\d)")
# 带年份的写法要排在前面，否则 "2026/11/12" 会被 RE_D_NUM 截成 26 月 11 日
RE_D_FULL = re.compile(r"(\d{4})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{1,2})")
RE_CLOCK = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
# 时间段："9:00-17:30" / "13:00~15:00" / "8:30至11:00"。必须先于 RE_CLOCK 判断，
# 否则 17:30 会被丢掉，表里只剩开始时间。
RE_SPAN = re.compile(
    r"(\d{1,2})\s*[:：]\s*(\d{2})\s*[-~～—至到]\s*(\d{1,2})\s*[:：]\s*(\d{2})")


class MergeError(RuntimeError):
    pass


def parse_date(text: str) -> Optional[tuple[int, int]]:
    s = (text or "").strip()
    if not s:
        return None
    # 带年份的完整日期优先，避免 "2026/11/12" 被截成 "26/11"
    m = RE_D_FULL.search(s)
    if m:
        mo, d = int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return (mo, d)
    for rx in (RE_D_CN, RE_D_NUM):
        m = rx.search(s)
        if m:
            mo, d = int(m.group(1)), int(m.group(2))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                return (mo, d)
    # 只写了"5日"这种，靠外部的月份兜底
    m = re.fullmatch(r"(\d{1,2})\s*日", s)
    if m:
        return (0, int(m.group(1)))  # 0 表示月份待补
    # Excel 日期序列号：日期格在网页端偶尔以数字返回（如 46331 = 2026-11-05）。
    # 不处理就会变成"无日期"，整条被排到最后并标成时间待定。
    m = re.fullmatch(r"(\d{5})(?:\.0+)?", s)
    if m:
        n = int(m.group(1))
        if 30000 <= n <= 80000:      # 1982 ~ 2119 年，覆盖合理区间
            d = dt.date(1899, 12, 30) + dt.timedelta(days=n)
            return (d.month, d.day)
    return None


LI_KEYS = ("李智", "李书记", "班子全体", "班子成员", "李行长",
           "党委成员", "党委委员")


def judge_li(people: str, remark: str = "", manual: str = "",
             keys: Optional[tuple | list] = None) -> tuple[bool, str]:
    """判定领导是否参加，返回 (是否参加, 判定依据)。

    规则：参加人员 或 备注 里出现关键词（默认「李智」「班子全体」等）即参加。
    备注也要看——有的事项领导只出席其中一段，会写在备注里（如"李智书记参加午餐餐叙"）。
    三级优先：
      1. 「领导参加」列手工填了 是/否 → 以手工为准
      2. 参加人员 或 备注 命中关键词 → 参加
      3. 其余 → 不参加
    """
    m = (manual or "").strip()
    if m in ("是", "Y", "y", "√", "●", "参加"):
        return True, "手工指定"
    if m in ("否", "N", "n", "×", "不参加"):
        return False, "手工排除"
    ks = tuple(keys) if keys else LI_KEYS
    ppl = str(people or "")
    rem = str(remark or "")
    # 参加人员和备注都要看：备注常写"李智书记参加午餐餐叙"这类半程出席
    for k in ks:
        if k and k in ppl:
            return True, f"参加人员含「{k}」"
    for k in ks:
        if k and k in rem:
            return True, f"备注含「{k}」"
    return False, ""


def norm_time(text: str) -> str:
    """把填报的时间归一化成原表写法。"""
    s = (text or "").strip().replace("：", ":").replace("　", " ")
    if not s:
        return "时间待定"
    if "待定" in s:
        return "时间待定"
    if "全天" in s:
        return s if RE_CLOCK.search(s) else "全天"
    # 上午/下午 + 时刻
    seg = None
    for k in ("上午", "下午", "晚上", "中午"):
        if k in s:
            seg = k
            break
    # 时间段要整段保留：9:00-17:30 只留 9:00 会让人以为只到九点
    span = RE_SPAN.search(s)
    if span:
        h1, m1, h2, m2 = span.groups()
        rng = f"{int(h1)}:{m1}-{int(h2)}:{m2}"
        if seg:
            return f"{seg}{rng}" if s.index(seg) < span.start() else f"{rng}-{seg}"
        return rng
    clock = RE_CLOCK.search(s)
    if clock:
        hh, mm = clock.group(1), clock.group(2)
        base = f"{int(hh)}:{mm}"
        if seg:
            return f"{seg}{base}" if s.index(seg) < clock.start() else f"{base}-{seg}"
        return base
    if seg:
        return seg
    # 只有"8:30-10:00"这类区间，RE_CLOCK 会取到第一个
    return s


def _week_of(month: int, day: int, year: int) -> str:
    try:
        # 跨年：12 月表里填的「1月6日」按最近的那年算（resolve_year）
        y = resolve_year(month, day, year)
        return CN_WEEK[dt.date(y, month, day).weekday()]
    except ValueError:
        return ""


def _header_map(row: list[str], fields: Optional[list[str]] = None) -> dict[str, int]:
    """按表头名定位列。支持前缀，所以「李行长参加(留空自动)」也能认。

    表头改过名的（如「参会人员」→「参加人员」）靠 HEAD_ALIAS 兜住旧表。
    """
    flds = fields or FILL_FIELDS
    m: dict[str, int] = {}
    for i, v in enumerate(row):
        v = (v or "").strip()
        if not v:
            continue
        for f in flds:
            if f in m:
                continue
            names = (f,) + tuple(HEAD_ALIAS.get(f) or ())
            if any(v == n or v.startswith(n) for n in names):
                m[f] = i
    return m


def read_doc(file_id: str, year: int, sum_name: str = "汇总",
             leader_col: str = DEFAULT_LEADER_COL,
             li_keys: Optional[tuple | list] = None,
             require_sum: bool = True) -> tuple[list[Item], list[str], list[dict]]:
    """读取整份文档，返回 (事项列表, 警告, 各人的原始条数统计)。

    require_sum=False 用于个人填报表（V2.x 分片填报）：那种文档只有一张
    人员表加填写说明，本来就没有汇总表，不该因此报错。
    """
    flds = fill_fields(leader_col)
    sheets = tc.sheet_list(file_id)
    if not sheets:
        raise MergeError("文档里没有任何 Sheet")
    by_name = {s["sheet_name"]: s for s in sheets}
    if require_sum and sum_name not in by_name:
        raise MergeError(f"找不到名为「{sum_name}」的汇总 Sheet")

    items: list[Item] = []
    warns: list[str] = []
    stats: list[dict] = []
    seq = 0
    # 不再靠 Sheet 名字判断谁要读，只排除「汇总」和下划线开头的临时表。
    # 其余一律看表头：表头有 日期/时间/事项 就是一张填报表。
    # 这样人数从 5 变 4/6、Sheet 改名、新建草稿表，都不用改代码也不用改配置。

    for s in sheets:
        name = s["sheet_name"]
        if name == sum_name or name.startswith("_"):
            continue
        sid = s["sheet_id"]
        rows = tc.read_range(file_id, sid, 0, 0, 300, len(flds) - 1)
        hmap = _header_map(rows[0] if rows else [], flds)
        missing = [f for f in (C_DATE, C_TIME, C_TEXT) if f not in hmap]
        if missing:
            # 表头命中过填报字段 → 想填但表头写错了，要提醒；
            # 一个都没命中 → 说明表、草稿表或空表，静默跳过即可。
            if hmap:
                warns.append(f"「{name}」表头缺少 {missing}"
                             f"（只认到 {'、'.join(hmap)}），整张表已跳过，请检查表头")
            stats.append({"sheet": name, "count": 0, "valid": False, "kind": "skip"})
            continue

        got = 0
        for ri, row in enumerate(rows[1:], start=2):
            cell = lambda k: (row[hmap[k]] if k in hmap and hmap[k] < len(row) else "").strip()
            text = cell(C_TEXT)
            if not text:
                continue
            # 提示语行、示例说明行不当作数据
            if text.startswith("本表由程序") or "请勿手工编辑" in text:
                continue
            # 示例行：备注里带"示例"就跳过，填报人不用手动删
            if "示例" in cell(C_REMARK):
                continue
            raw_date = cell(C_DATE)
            d = parse_date(raw_date)
            t = norm_time(cell(C_TIME))
            tbd = cell(C_TBD) in ("是", "Y", "y", "√", "待定")
            # 同事常把"待定"直接写在时间列里而忘了勾选待定列，
            # 这种情况同样按待定处理，否则会被体检拦下来要求返工。
            if not tbd and "待定" in (cell(C_TIME) or ""):
                tbd = True
            next_hint = False
            if d is None:
                day_txt, tbd = "时间待定", True
                # 日期格写「下周」「下星期」的：归到下周预告，时间仍显示待定。
                # 老爸 2026-11-19：「拜访镇江市政府」是下周的事但还没定周几。
                if "下周" in raw_date or "下星期" in raw_date or "下个星期" in raw_date:
                    next_hint = True
            else:
                mo, dd = d
                if mo == 0:  # 只写了"5日"，按本周推断月份，交给调用方后处理
                    day_txt = f"{dd}日"
                else:
                    wk = _week_of(mo, dd, year)
                    day_txt = f"{mo}月{dd}日" + (f"（周{wk}）" if wk else "")
            time_raw = f"{day_txt}\n{t}"
            if day_txt == "时间待定":
                time_raw = "时间待定"

            seq += 1
            li, li_why = judge_li(cell(C_PEOPLE), cell(C_REMARK),
                                  cell(leader_col or DEFAULT_LEADER_COL), li_keys)
            it = Item(
                seq=seq,
                li=li,
                text=text,
                time_raw=time_raw,
                place=cell(C_PLACE),
                people=cell(C_PEOPLE),
                material=cell(C_MATERIAL),
                remark=cell(C_REMARK),
                status="tbd" if tbd else "normal",
                src_row=ri,
                next_hint=next_hint,
            )
            it.info = parse_time(time_raw, _SORT_CFG)
            it.info.tbd = it.info.tbd or tbd
            it.filler = name          # 供写汇总表用
            it.li_why = li_why
            items.append(it)
            got += 1
        stats.append({"sheet": name, "count": got, "valid": True, "kind": "fill"})
    return items, warns, stats


_SORT_CFG = {"allday": 0, "morning": 540, "afternoon": 840, "evening": 1140, "no_date": 9999}

# 填报里出现"时间待定"却填了具体时刻的，算矛盾
def audit(items: list[Item], people: list[str],
          optional: tuple | list = (), next_items: tuple | list = ()) -> list[str]:
    """填报体检。

    optional：选填人员（如机动记录下周行程的联络人），没填不告警。
    next_items：下周提前填报的事项。只填了下周的人不该被说成「还没填」，
    否则每周都会误报，真正该催的人反而被淹没。
    """
    out: list[str] = []
    opt = set(optional or ())
    per: dict[str, int] = {p: 0 for p in people}
    for it in items:
        per[getattr(it, "filler", "")] = per.get(getattr(it, "filler", ""), 0) + 1
        if it.status == "tbd" and RE_CLOCK.search(it.time_raw or "") and "时间待定" not in (it.time_raw or ""):
            if is_confirmed(it):
                out.append(f"「{it.text}」勾了待定，但时间地点都填全了，已按确定处理（不标黄）")
            else:
                out.append(f"「{it.text}」勾了待定，但时间填了 "
                           f"{it.time_raw.split(chr(10))[-1]}，请确认")
        if not it.place:
            out.append(f"「{it.text}」没填地点（填报人：{getattr(it, 'filler', '?')}）")
    per_next: dict[str, int] = {}
    for it in next_items:
        f = getattr(it, "filler", "")
        per_next[f] = per_next.get(f, 0) + 1
    for p in people:
        if p in opt:
            continue
        if per.get(p, 0) == 0:
            n = per_next.get(p, 0)
            if n:
                out.append(f"「{p}」本周暂无事项（已提前填了下周 {n} 条）")
            else:
                out.append(f"「{p}」还没填任何事项")
    return out


def write_sum(file_id: str, sum_id: str, items: list[Item],
              next_items: list[Item] | None = None,
              next_label: str = "") -> None:
    """把合并后的事项写回汇总 Sheet（保留表头，清掉旧内容）。

    本周写在前，下周（预告）用一行标签隔开写在后，网页上一眼分得清。
    """
    tc.clear_cells(file_id, sum_id, r1=1, rows=300, cols=len(SUM_HEAD))
    tc.write_csv(file_id, sum_id, 0, 0, [SUM_HEAD])
    if not items and not next_items:
        return

    def rows_of(group: list[Item], start: int) -> list[list[str]]:
        out = []
        for i, it in enumerate(group, start):
            out.append([str(i), "●" if it.li else "", it.text, "",
                        it.place, it.people, it.material, it.remark,
                        getattr(it, "filler", "")])
        return out

    # 序号跨本周和下周连续编，跟 Excel 里的一致
    if items:
        tc.write_csv(file_id, sum_id, 1, 0, rows_of(items, 1))
        for i, it in enumerate(items, 1):
            tc.write_cell(file_id, sum_id, i, 3, it.time_raw)

    if next_items:
        sep = 1 + len(items)
        label = next_label or "【下周预告】"
        tc.write_cell(file_id, sum_id, sep, 0, label)
        tc.call("sheet-mcp", "set_cell_style", {
            "file_id": file_id, "sheet_id": sum_id,
            "start_row": sep, "end_row": sep, "start_col": 0, "end_col": len(SUM_HEAD) - 1,
            "bold": True, "font_size": 10, "font_color": "FF294A93",
        })
        base = sep + 1
        tc.write_csv(file_id, sum_id, base, 0, rows_of(next_items, len(items) + 1))
        for k, it in enumerate(next_items):
            tc.write_cell(file_id, sum_id, base + k, 3, it.time_raw)
