# -*- coding: utf-8 -*-
"""远期事项库的查看与清理。

用法：
    python tools/longterm.py list                    列出现在记着哪些远期事项
    python tools/longterm.py forget 2026-12-18       删掉那天记的（全删）
    python tools/longterm.py forget 2026-12-18 浦发   删掉指定的那一条
    python tools/longterm.py prune                   清掉已经过去的日子

库文件：data/longterm.json。出表时自动写入，落到本周/下周窗口自动补进表。
"""

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sched import longterm  # noqa: E402


def cmd_list() -> int:
    rows = longterm.dump()
    if not rows:
        print("远期库里还没有东西。")
        return 0
    today = date.today()
    print(f"远期事项库　共 {len(rows)} 条\n")
    for r in rows:
        try:
            d = date.fromisoformat(r["date"])
            days = (d - today).days
            when = f"还有 {days} 天" if days >= 0 else f"已过 {-days} 天"
        except ValueError:
            when = "日期异常"
        print(f"  {r['date']}（{when}）　{r.get('text', '')}")
        print(f"      时间：{(r.get('time_raw') or '').replace(chr(10), ' ')}")
        print(f"      地点：{(r.get('place') or '(空)').replace(chr(10), ' ')}　"
              f"{'● ' if r.get('li') else ''}{(r.get('people') or '').replace(chr(10), ' / ')}")
        print(f"      填报：{r.get('filler') or '?'}　首次记于 {r.get('first_seen', '?')}")
    return 0


def main(argv: list) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "list":
        return cmd_list()
    if cmd == "prune":
        n = longterm.prune()
        print(f"清掉已过去的 {n} 条。")
        return 0
    if cmd == "forget":
        if len(argv) < 2:
            print("用法：forget <日期 YYYY-MM-DD> [标题片段]")
            return 2
        ds = argv[1]
        if len(argv) >= 3:
            frag = "".join(argv[2:])
            hits = [r for r in longterm.dump()
                    if r.get("date") == ds and frag in str(r.get("text", ""))]
            if not hits:
                print(f"没找到 {ds} 且标题含「{frag}」的记录。")
                return 1
            n = 0
            for r in hits:
                n += longterm.forget(ds, r.get("text"))
            print(f"删掉 {n} 条。")
            return 0
        n = longterm.forget(ds)
        print(f"删掉 {n} 条（{ds} 的全部）。" if n else f"{ds} 没有记录。")
        return 0
    print(f"不认识的命令：{cmd}")
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
