# -*- coding: utf-8 -*-
"""远期事项库 —— 日期还远的行程先记下来，等它落到本周/下周时自动补进表。

老爸 2026-11-18 要求：
    「两条 12 月的行程你帮我记录下来，在生成下周的表的时候自动填入进去，
      以后这种日期较远的项目都帮我记录下来，然后接续填报到后面的每周记录中去。」

背景：同事会提前一两个月往云文档里填年底的论坛、大会（如 12-05 半导体行业论坛、
12-18 浦发银行船舶海工产融合作大会）。build.py 按「本周 / 下周 / 更远」三档切，
更远的那批只打印一行提醒就扔掉了。等到那一周真来临，若同事没重填、
或者翻页清理时被清掉，行程就凭空没了。

现在把这些写进 data/longterm.json，每周出表时把落在「本周 + 下周」窗口里的补回表里。
补的时候跟云文档现有条目按（日期 + 标题）去重 —— 云文档里有就以云文档为准，
库只是兜底，不会重复出行。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from . import core

PATH = Path(__file__).resolve().parent.parent / "data" / "longterm.json"

# 窗口：本周 7 天 + 下周 7 天。落在窗口里的才补进表。
WINDOW_DAYS = 14

# 这些字段原样保存、原样还原
FIELDS = ("text", "time_raw", "place", "people", "material", "remark",
          "status", "li", "filler")


def _load() -> list:
    if not PATH.is_file():
        return []
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("items", [])
    return [x for x in data if isinstance(x, dict) and x.get("date")]


def _save(rows: list) -> None:
    rows = sorted(rows, key=lambda r: (r.get("date", ""), r.get("text", "")))
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"version": 1, "items": rows},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(PATH)


def _key(date_s: str, text: str) -> tuple:
    return (str(date_s), core.clean_text(str(text)))


def absorb(items: list, year: Optional[int] = None) -> list:
    """把一批「日期更远」的条目写进库。返回本次真正新增的条目。

    已存在的（同日期同标题）只刷新 last_seen，不覆盖 first_seen。
    """
    rows = _load()
    index = {_key(r["date"], r.get("text", "")): r for r in rows}
    today = date.today().isoformat()
    fresh = []
    for it in items:
        d = core.item_date(it, year)
        if d is None:
            continue
        k = _key(d.isoformat(), it.text)
        hit = index.get(k)
        if hit is not None:
            hit["last_seen"] = today
            # 内容有更新就以新的为准（同事改了时间/参会人）
            for f in FIELDS:
                hit[f] = getattr(it, f, hit.get(f))
            continue
        rec = {"date": d.isoformat(), "first_seen": today, "last_seen": today}
        for f in FIELDS:
            rec[f] = getattr(it, f, "")
        rows.append(rec)
        index[k] = rec
        fresh.append(rec)
    _save(rows)
    return fresh


def augment(items: list, mon: date, cfg: dict, year: Optional[int] = None) -> list:
    """从库里取出落在 [mon, mon+WINDOW_DAYS) 的条目。

    返回需要补进表的新 Item；已经在 items 里的（同日期同标题）跳过。
    补回来的 Item 带 `from_longterm = True`，方便调用方提示。
    """
    have = set()
    for it in items:
        d = core.item_date(it, year)
        if d is not None:
            have.add(_key(d.isoformat(), it.text))

    out = []
    for rec in _load():
        try:
            d = date.fromisoformat(rec["date"])
        except (KeyError, ValueError):
            continue
        if not (0 <= (d - mon).days < WINDOW_DAYS):
            continue
        if _key(d.isoformat(), rec.get("text", "")) in have:
            continue
        it = core.Item(
            seq=0,
            li=bool(rec.get("li")),
            text=str(rec.get("text", "")),
            time_raw=str(rec.get("time_raw", "")),
            place=str(rec.get("place", "")),
            people=str(rec.get("people", "")),
            material=str(rec.get("material", "")),
            remark=str(rec.get("remark", "")),
            status=str(rec.get("status") or "normal"),
        )
        it.info = core.parse_time(it.time_raw, cfg["sort"])
        it.filler = str(rec.get("filler", ""))
        it.from_longterm = True
        out.append(it)
    return out


def prune(today: Optional[date] = None, keep_days: int = 1) -> int:
    """清掉已经过去的条目（默认留到昨天）。返回删除条数。

    已发生的事留在库里没意义，越攒越乱。
    """
    cut = (today or date.today()) - timedelta(days=keep_days)
    rows = _load()
    keep = []
    for r in rows:
        try:
            if date.fromisoformat(r["date"]) >= cut:
                keep.append(r)
        except (KeyError, ValueError):
            continue
    removed = len(rows) - len(keep)
    if removed:
        _save(keep)
    return removed


def dump() -> list:
    """给 tools 看的清单（按日期升序）。"""
    return _load()


def forget(date_s: str, text: Optional[str] = None) -> int:
    """删掉一条（text 为空时删该日期的全部）。返回删除条数。"""
    rows = _load()
    keep = [r for r in rows
            if not (r.get("date") == date_s
                    and (text is None or core.clean_text(r.get("text", ""))
                         == core.clean_text(text)))]
    removed = len(rows) - len(keep)
    if removed:
        _save(keep)
    return removed
