# -*- coding: utf-8 -*-
"""填报表保护范围维护。

为什么不整表锁：保护范围的优先级高于文档权限，整表锁会让同事连正文都改不了，
表现就是"分享了还是不能编辑"。正确姿势是只锁表头那几行，正文完全放开。

接口限制：只能建"创建者可编辑、其他协作人只读"的范围，
"指定某个成员可编辑"必须人工在网页端设置，API 做不到。
"""
from __future__ import annotations

from . import tcloud as tc

REQUIRED = ("日期", "时间", "事项")
WHOLE_SHEET_LINE = 1000   # 起止行列都超过这个值，就认为是整表锁


def is_fill_sheet(rows: list) -> bool:
    """按表头认表，不看 Sheet 名——同事把「填写说明」改成「须知」也不会误判。"""
    if not rows:
        return False
    head = [str(x or "").strip() for x in rows[0]]
    return all(any(h.startswith(f) for h in head) for f in REQUIRED)


def ranges_of(file_id: str, sheet_id: str) -> list:
    try:
        return (tc.call("sheet-mcp", "get_protect_ranges",
                        {"file_id": file_id, "sheet_id": sheet_id}).get("ranges") or [])
    except Exception:  # noqa: BLE001
        return []


def is_whole(r: dict) -> bool:
    g = r.get("range", {})
    return (int(g.get("end_row", 0)) > WHOLE_SHEET_LINE
            and int(g.get("end_col", 0)) > WHOLE_SHEET_LINE)


def ensure(file_id: str, sum_name: str = "汇总", rows: int = 1, cols: int = 20,
           unlock: bool = False, verbose: bool = True) -> dict:
    """给所有填报表补表头锁；幂等，重复跑不会叠加。

    unlock=True 时，把已有的整表锁删掉再降级成表头锁（同事反馈改不了字时用）。
    返回 {"added": n, "fixed": n, "total": n, "skipped": [...]}
    """
    say = print if verbose else (lambda *a, **k: None)
    st = {"added": 0, "fixed": 0, "total": 0, "skipped": []}

    sheets = tc.sheet_list(file_id)
    if not sheets:
        return st
    st["total"] = len(sheets)

    for s in sheets:
        name, sid = s["sheet_name"], s["sheet_id"]
        if name == sum_name or name.startswith("_"):
            st["skipped"].append((name, "汇总/临时表"))
            say(f"  {name:10s} 汇总/临时表，跳过")
            continue

        r = tc.read_range(file_id, sid, 0, 0, 0, len(REQUIRED) + 6)
        if not is_fill_sheet(r):
            st["skipped"].append((name, "非填报表"))
            say(f"  {name:10s} 非填报表，跳过")
            continue

        rs = ranges_of(file_id, sid)
        whole = [x for x in rs if is_whole(x)]
        if rs and not (unlock and whole):
            st["skipped"].append((name, "已有保护"))
            say(f"  {name:10s} 已有保护（{len(rs)} 个范围），跳过")
            continue

        if unlock:
            for x in whole:
                try:
                    tc.call("sheet-mcp", "delete_protect_range", {
                        "file_id": file_id, "sheet_id": sid,
                        "protect_range_id": x["protect_range_id"]})
                except Exception as e:  # noqa: BLE001
                    say(f"  {name:10s} 解除整表锁失败：{e}")
                    continue
            st["fixed"] += 1

        try:
            tc.call("sheet-mcp", "add_protect_range", {
                "file_id": file_id, "sheet_id": sid,
                "range": {"start_row": 0, "start_col": 0,
                          "end_row": max(0, rows - 1), "end_col": cols}})
            say(f"  {name:10s} 已加表头锁（前 {rows} 行）")
            st["added"] += 1
        except Exception as e:  # noqa: BLE001
            say(f"  {name:10s} 加锁失败：{e}")

    return st
