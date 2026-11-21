# -*- coding: utf-8 -*-
"""清空填报文档里的所有内容，只留表头和格式。

用在正式启用前（或某一周彻底重来）：
    python tools/reset_doc.py <file_id> --dry-run    # 只看会清掉什么
    python tools/reset_doc.py <file_id>              # 确认后清空

做什么：
    1. 把每张填报表的全部内容备份到 backups/reset_<时间戳>.json
    2. 清掉第 1 行以下的全部内容（表头、列宽、下拉、保护范围都不动）
    3. 汇总表同样清空，只留表头

不动什么：
    工作表本身、表头、列宽、冻结、数据验证（下拉）、保护范围、填写说明。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sched import tcloud as tc  # noqa: E402
from sched.merge import FILL_FIELDS, _header_map  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NCOLS = len(FILL_FIELDS)
MAX_SCAN = 300
SUM_HEAD = ["序号", "●", "事项", "时间", "地点", "参加人员",
            "材料准备", "备注", "填报人"]


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1].startswith("-"):
        print(__doc__)
        return 2
    file_id = sys.argv[1]
    dry = "--dry-run" in sys.argv
    keep_sum_head = "--keep-sum-head" in sys.argv

    ok, msg = tc.ready()
    if not ok:
        print(f"[错误] 腾讯文档连接器不可用：{msg}")
        return 2

    sheets = tc.sheet_list(file_id)
    if not sheets:
        print("[错误] 文档里没有任何 Sheet")
        return 2

    backup: dict = {}
    plan: list = []

    for s in sheets:
        name, sid = s["sheet_name"], s["sheet_id"]
        if name.startswith("_"):
            continue
        rows = tc.read_range(file_id, sid, 0, 0, MAX_SCAN, NCOLS - 1)
        if not rows:
            continue
        head = rows[0]
        hmap = _header_map(head, FILL_FIELDS)
        is_fill = all(f in hmap for f in ("日期", "时间", "事项"))
        if name == "汇总":
            kind = "汇总"
        elif is_fill:
            kind = "填报表"
        else:
            plan.append({"name": name, "sid": sid, "kind": "跳过", "n": 0})
            continue
        data = [r for r in rows[1:] if any((x or "").strip() for x in r)]
        plan.append({"name": name, "sid": sid, "kind": kind, "n": len(data)})
        backup[name] = [[(v or "") for v in r] for r in data]

    total = sum(p["n"] for p in plan)
    print(f"\n{'表':<10} {'类型':<8} {'清掉行数':>8}")
    print("-" * 32)
    for p in plan:
        print(f"{p['name']:<10} {p['kind']:<8} {p['n']:>8}")
    print("-" * 32)
    print(f"{'合计':<10} {'':<8} {total:>8}")

    if dry:
        print("\ndry-run 结束，未改动任何数据。")
        return 0

    if total == 0:
        print("\n文档已经是空的，无需清理。")
        return 0

    bdir = ROOT / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    bp = bdir / f"reset_{datetime.now():%Y%m%d_%H%M%S}.json"
    bp.write_text(json.dumps({"file_id": file_id, "sheets": backup},
                             ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n备份：{bp.name}")

    for p in plan:
        if p["kind"] == "跳过" or p["n"] == 0:
            continue
        tc.clear_cells(file_id, p["sid"], r1=1, c1=0,
                       rows=MAX_SCAN, cols=NCOLS)
        print(f"  {p['name']:<10} 已清空")
        if p["kind"] == "汇总" and keep_sum_head:
            tc.write_csv(file_id, p["sid"], 0, 0, [SUM_HEAD])

    print("\n完成。表头、列宽、下拉、保护范围均未改动。")
    print("下一步：把链接发给同事，让他们开始填新一周的事项。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
