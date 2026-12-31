# -*- coding: utf-8 -*-
"""跨年日期回归测试（2026-12-31 踩到）。

12 月底翻到 2027 年第一周：同事提前填「1月6日」「1月8日」，
按当年 2026 算是快一年前 → 算成周三变周二、主表收不进来、远期库一进就被清；
rollover 反过来把旧周的「12.28」按目标年 2027 算成未来 → 上一周一条都不清。

跑法：
    python tools/test_year.py
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sched.core import day_date, item_date, resolve_year  # noqa: E402
from sched.core import Item, parse_time                   # noqa: E402

SORT_CFG = {"allday": 0, "morning": 540, "afternoon": 840,
            "evening": 1140, "no_date": 999999, "top_keywords": []}


def check(name, ok, got=None, want=None):
    print(f"[{'通过' if ok else '失败'}] {name}")
    if not ok:
        print(f"        期望 {want}  实际 {got}")
    return ok


def main() -> int:
    cases = []
    # ① 12 月底看「1月6日」→ 明年
    got = resolve_year(1, 6, 2026, ref=date(2026, 12, 31))
    cases.append(check("12-31 看 1月6日 → 2027", got == 2027, got, 2027))
    # ② 翻页目标 2027-01-04 看旧周「12.28」→ 2026（不是 2027）
    got = resolve_year(12, 28, 2027, ref=date(2027, 1, 4))
    cases.append(check("目标 1-04 看 12月28日 → 2026", got == 2026, got, 2026))
    # ③ 同月内不误伤
    got = resolve_year(12, 30, 2026, ref=date(2026, 12, 31))
    cases.append(check("12-31 看 12月30日 → 2026", got == 2026, got, 2026))
    # ④ 年中正常
    got = resolve_year(6, 1, 2027, ref=date(2027, 6, 15))
    cases.append(check("年中 6月1日 → 2027", got == 2027, got, 2027))
    # ⑤ day_date 与 item_date 一致（用显式年份 + 今天锚定会随日期变，这里只查类型/月日）
    it = Item(seq=1, li=False, text="x", time_raw="1月6日（周三） 15:00",
              place="", people="", material="", remark="")
    it.info = parse_time(it.time_raw, SORT_CFG)
    d = item_date(it)
    cases.append(check("item_date 1月6日 → 1 月 6 日", d is not None and (d.month, d.day) == (1, 6), d, "1-6"))
    cases.append(check("day_date 单日返回 date", isinstance(day_date((1, 6), 2027), date), None, None))

    n = sum(1 for c in cases if c)
    print(f"\n{n}/{len(cases)} 通过")
    return 0 if n == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
