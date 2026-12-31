# -*- coding: utf-8 -*-
"""每周五「翻页」：把填报文档滚动到下一周，只留未来周的提前填报。

用法：
    python tools/rollover.py <file_id>                      # 翻到下一周
    python tools/rollover.py <file_id> --to-week 2026-11-16 # 指定翻到哪一周
    python tools/rollover.py <file_id> --dry-run            # 只看会删什么，不动数据

做什么：
    1. 读出每个人填报表里的全部内容
    2. 只保留日期落在新的一周及以后的（也就是你提前填的下周行程）
    3. 清掉上一周的行，把保留下来的内容重新排到顶部
    4. 清空汇总表，更新 data/current_doc.json 记的周区间

为什么不用新建文档：
    同一份文档滚动，链接永远不变，群里发一次就够；提前填的下周内容
    本来就在表里，翻页时天然留下来——不需要任何"搬运"。
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sched import tcloud as tc  # noqa: E402
from sched.core import resolve_year  # noqa: E402
from sched.merge import FILL_FIELDS, _header_map, parse_date  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NCOLS = len(FILL_FIELDS)
MAX_SCAN = 300          # 每张表最多看这么多行
KEEP_FROM_COL = 0       # 需要保留的列区间
KEEP_TO_COL = NCOLS - 1


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def tag_of(mon: date) -> str:
    return f"{mon:%Y%m%d}-{(mon + timedelta(days=6)):%Y%m%d}"


def doc_title(mon: date) -> str:
    """翻页后腾讯文档该叫什么名字。模板在 config.json 的 doc.fill_title。"""
    from sched import weekly
    doc = (weekly.load_cfg().get("doc") or {})
    tpl = doc.get("fill_title") or "{title}（{tag}）"
    name = doc.get("title") or "班子成员日程表"
    try:
        return tpl.format(title=name, tag=tag_of(mon))
    except (KeyError, IndexError, ValueError):
        return f"{name}（{tag_of(mon)}）"


def update_guide(file_id: str, sheets: list[dict], target: date) -> str | None:
    """把「填写说明」里的本周日期改成新的一周。

    说明表里写着「本周：11月9日（周一）— 11月15日（周日）」和示例「填 11-09」，
    翻页后不改就成了错的指引，同事照着填会把日期写到上周去。
    """
    import re
    sid = next((s["sheet_id"] for s in sheets if s["sheet_name"] == "填写说明"), None)
    if not sid:
        return None
    mon, sun = target, target + timedelta(days=6)
    span = f"本周：{mon.month}月{mon.day}日（周一）— {sun.month}月{sun.day}日（周日）"
    sample = f"填 {mon:%m-%d} 或 {mon.month}月{mon.day}日 都行"
    changed = 0
    rows = tc.read_range(file_id, sid, 0, 0, 40, 2)
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            s = str(v or "")
            if not s:
                continue
            new = re.sub(r"本周：\d+月\d+日（周一）[—–-]+\s*\d+月\d+日（周日）", span, s)
            new = re.sub(r"填 \d{1,2}-\d{1,2} 或 \d{1,2}月\d{1,2}日 都行", sample, new)
            if new != s:
                tc.write_cell(file_id, sid, i, j, new)
                changed += 1
    return span if changed else None


def current_week(file_id: str) -> date | None:
    """从 data/current_doc.json 读当前主周。"""
    p = ROOT / "data" / "current_doc.json"
    if not p.exists():
        return None
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if info.get("file_id") != file_id:
        return None
    head = str(info.get("week") or "").split("~")[0].strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return monday_of(datetime.strptime(head.replace("/", "-"), fmt).date())
        except ValueError:
            continue
    return None


def save_current_week(file_id: str, mon: date, people: list[str]) -> None:
    p = ROOT / "data" / "current_doc.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    sun = mon + timedelta(days=6)
    info = {
        "file_id": file_id,
        "week": f"{mon:%Y-%m-%d} ~ {sun:%Y-%m-%d}",
        "tag": tag_of(mon),
        "people": people,
        "updated_at": date.today().isoformat(),
    }
    p.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    file_id = sys.argv[1]
    to_week = None
    dry = "--dry-run" in sys.argv
    for i, a in enumerate(sys.argv):
        if a == "--to-week" and i + 1 < len(sys.argv):
            to_week = sys.argv[i + 1]

    ok, msg = tc.ready()
    if not ok:
        print(f"[错误] 腾讯文档连接器不可用：{msg}")
        return 2

    cur = current_week(file_id)
    if to_week:
        try:
            target = monday_of(datetime.strptime(
                to_week.replace("/", "-").replace(".", "-"), "%Y-%m-%d").date())
        except ValueError:
            print(f"[错误] --to-week 格式应为 2026-11-16，收到：{to_week}")
            return 2
    elif cur:
        target = cur + timedelta(days=7)
    else:
        print("[错误] 不知道当前是第几周。请用 --to-week 2026-11-16 指定。")
        return 2

    print(f"当前周：{tag_of(cur) if cur else '（未记录）'}")
    print(f"翻页到：{tag_of(target)}")
    if dry:
        print("（dry-run 模式，只报告不改动）\n")

    sheets = tc.sheet_list(file_id)
    sum_name = "汇总"
    people: list[str] = []
    plan: list[dict] = []
    backup: dict = {}

    for s in sheets:
        name, sid = s["sheet_name"], s["sheet_id"]
        if name.startswith("_"):
            continue
        rows = tc.read_range(file_id, sid, 0, 0, MAX_SCAN, NCOLS - 1)
        if not rows:
            continue
        hmap = _header_map(rows[0], FILL_FIELDS)
        if name != sum_name and all(f in hmap for f in ("日期", "时间", "事项")):
            di = hmap["日期"]
            keep, drop = [], []
            for ri, row in enumerate(rows[1:], start=1):
                vals = [(row[c] if c < len(row) else "") for c in range(NCOLS)]
                if not any((v or "").strip() for v in vals):
                    continue
                d = parse_date(vals[di] if di < len(vals) else "")
                if d and d[0]:
                    try:
                        # 跨年翻页：12/28~12/31 的旧行不能用目标年 2027 去套，
                        # 否则「12.28」变成 2027-12-28（未来）→ 上一周全留下。
                        # 按离目标周最近的年份认（12-31 翻 1-04 那一周时踩到）。
                        y = resolve_year(d[0], d[1], target.year, ref=target)
                        real = date(y, d[0], d[1])
                    except ValueError:
                        real = None
                else:
                    real = None
                # 日期解析不出来但有内容 -> 保守保留，宁可留着让人自己删
                if real is None or real >= target:
                    # 「下周」是相对说法：翻页之后新的一周自己就是「本周」。
                    # 不改写的话，下次解析又把「下周」往后推一周，
                    # 本该落在这周的事项会跑进下周预告里（2026-11-20 踩过）。
                    # 只改整格就是「下周/下星期/下个星期」的，像「下周一」这种
                    # 带具体星期的怕丢信息，原样留着，只提示。
                    if real is None and di < len(vals):
                        rv = (vals[di] or "").strip()
                        if rv in ("下周", "下星期", "下个星期"):
                            vals = list(vals)
                            vals[di] = "本周"
                        elif rv.startswith(("下周", "下星期", "下个星期")):
                            print(f"    [提示] {name} 「{rv}」翻页后可能错位，请人工核对该行日期")
                    keep.append(vals)
                else:
                    drop.append((ri, vals))
            people.append(name)
            plan.append({"name": name, "sid": sid, "keep": keep, "drop": drop,
                         "total": len(keep) + len(drop)})
            backup[name] = [[(v or "") for v in r] for r in rows[1:]]

    total_drop = sum(len(p["drop"]) for p in plan)
    total_keep = sum(len(p["keep"]) for p in plan)
    print(f"\n{'表':<8} {'现有':>4} {'清除':>4} {'保留':>4}")
    print("-" * 28)
    for p in plan:
        print(f"{p['name']:<8} {p['total']:>6} {len(p['drop']):>6} {len(p['keep']):>6}")
    print("-" * 28)
    print(f"{'合计':<8} {total_drop + total_keep:>6} {total_drop:>6} {total_keep:>6}")

    if total_keep:
        print("\n[保留] 下一周及以后的提前填报：")
        for p in plan:
            for v in p["keep"]:
                print(f"  {p['name']:<6} {v[0]:<10} {v[2][:24]}")

    if dry:
        print(f"\n[dry-run] 翻页后会把文档改名为：{doc_title(target)}")
        print("\ndry-run 结束，未改动任何数据。")
        return 0

    # 备份一份原始内容，翻错了还能捞回来
    bdir = ROOT / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    bp = bdir / f"rollover_{datetime.now():%Y%m%d_%H%M%S}.json"
    bp.write_text(json.dumps({"file_id": file_id, "week": tag_of(target),
                              "sheets": backup}, ensure_ascii=False, indent=1),
                  encoding="utf-8")
    print(f"\n备份：{bp.name}")

    # 逐表：清空 -> 把保留内容排到顶部
    for p in plan:
        if p["total"] == 0:
            continue
        tc.clear_cells(file_id, p["sid"], r1=1, c1=KEEP_FROM_COL,
                       rows=MAX_SCAN, cols=NCOLS)
        cells = []
        for k, vals in enumerate(p["keep"], start=1):
            for c, v in enumerate(vals):
                if (v or "").strip():
                    cells.append((k, c, v))
        tc.write_cells(file_id, p["sid"], cells)
        print(f"  {p['name']:<8} 清 {len(p['drop'])} 条，留 {len(p['keep'])} 条")

    # 汇总表清空（表头保留）
    for s in sheets:
        if s["sheet_name"] == sum_name:
            tc.clear_cells(file_id, s["sheet_id"], r1=1, c1=0, rows=MAX_SCAN, cols=12)
            tc.write_cell(file_id, s["sheet_id"], 1, 2,
                          "本表由程序自动生成，请勿手工编辑。各填报人的内容汇总在此处。")
            print(f"  {sum_name:<8} 已清空，等重新出表填充")

    save_current_week(file_id, target, sorted(people))

    # 填写说明里的「本周：X月X日—Y月Y日」要跟着改，否则同事照着旧日期填
    try:
        span = update_guide(file_id, sheets, target)
        if span:
            print(f"\n填写说明已更新：{span}")
    except Exception as e:  # noqa: BLE001
        print(f"\n[提醒] 填写说明更新失败（不影响填报）：{e}")

    # 文档标题跟着周次改名，免得文件名长期停在旧周、同事搞不清该填哪周
    try:
        title = doc_title(target)
        tc.call("tencent-docs", "manage.rename_file_title",
                {"file_id": file_id, "title": title})
        print(f"\n文档已改名：{title}")
    except Exception as e:  # noqa: BLE001
        print(f"\n[提醒] 文档改名失败（数据已翻好，不影响使用）：{e}")

    print(f"\n完成。现在这周是 {tag_of(target)}，提前填的内容已排到各表顶部。")
    print("下一步：跑 python build.py --doc %s 出这一周的三份表。" % file_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
