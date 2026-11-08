"""把老爸手改的确定稿「学」进规则库。

用法：
    python tools/learn.py scan   系统版.xlsx 确定稿.xlsx     # 只列候选，不入库
    python tools/learn.py commit 系统版.xlsx 确定稿.xlsx     # 列出来并入入库
    python tools/learn.py list                              # 看学到了什么
    python tools/learn.py forget 3                          # 删掉第 3 条
    python tools/learn.py toggle 3                          # 停用/启用第 3 条

「系统版」是 build.py 当天出的表，「确定稿」是老爸改完、经领导审核的那一版。
程序只记「原写法 → 新写法」的字面对应，不理解改动的原因。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sched import learn  # noqa: E402


def _out():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:      # noqa: BLE001
        pass


def show_cands(cands: list[dict]) -> None:
    if not cands:
        print("没有可学的东西——两份表的文字一模一样。")
        return
    safe = [c for c in cands if not c.get("risk")]
    risky = [c for c in cands if c.get("risk")]
    print(f"共 {len(cands)} 处改动：能放心记的 {len(safe)} 处，"
          f"有风险不记的 {len(risky)} 处。\n")
    for n, c in enumerate(safe, 1):
        lab = learn.LABELS.get(c["field"], c["field"])
        how = "整条替换" if c["mode"] == "exact" else "片段替换"
        print(f"{n:2d}. [{lab}·{how}] 出现在「{c['where']}」")
        print(f"      原：{c['from']}")
        print(f"      改：{c['to'] or '（删掉）'}")
    if risky:
        print("\n下面这些没记，原因写在后面：")
        for c in risky:
            lab = learn.LABELS.get(c["field"], c["field"])
            print(f"  · [{lab}] {c['from']} → {c['to'] or '（删掉）'}")
            print(f"      {c['risk']}")
    print()


def cmd_scan(a, commit: bool) -> int:
    for p in (a.system, a.final):
        if not Path(p).exists():
            print(f"找不到文件：{p}")
            return 2
    cands = learn.scan(a.system, a.final)
    show_cands(cands)
    if not cands:
        return 0
    if not commit:
        print("（只是看一眼，没有入库。确认后把 scan 换成 commit）")
        return 0
    rules = learn.load()
    want_all = bool(getattr(a, "all", False))
    rules, added, dup = learn.merge_into(rules, cands, only_safe=not want_all)
    learn.save(rules)
    skipped = 0 if want_all else len([c for c in cands if c.get("risk")])
    print(f"已入库：新增 {added} 条，原来就有 {dup} 条"
          + (f"，跳过有风险 {skipped} 条" if skipped else "") + "。")
    print(f"当前共 {len([r for r in rules if r.get('enabled', True)])} 条规则在跑；"
          "出表时自动套用。不想要某条就 python tools/learn.py forget <编号>。")
    return 0


def cmd_list(a) -> int:
    rules = learn.load()
    if not rules:
        print("规则库是空的。用 scan/commit 让它学点东西。")
        return 0
    on = sum(1 for r in rules if r.get("enabled", True))
    print(f"共 {len(rules)} 条，启用 {on} 条\n")
    for r in rules:
        flag = "  " if r.get("enabled", True) else "停"
        used = f"用过 {r.get('hits', 0)} 次" if r.get("hits") else "还没用上"
        print(f"{flag} {int(r.get('id') or 0):3d}. {learn.describe(r)}")
        print(f"        {used}　建于 {r.get('created', '?')}")
    return 0


def _one(rules: list[dict], rid: int):
    for r in rules:
        if int(r.get("id") or 0) == rid:
            return r
    return None


def cmd_forget(a) -> int:
    rules = learn.load()
    r = _one(rules, a.id)
    if not r:
        print(f"没有编号 {a.id} 的规则")
        return 2
    rules = [x for x in rules if x is not r]
    learn.save(rules)
    print(f"已删除：{learn.describe(r)}")
    return 0


def cmd_toggle(a) -> int:
    rules = learn.load()
    r = _one(rules, a.id)
    if not r:
        print(f"没有编号 {a.id} 的规则")
        return 2
    r["enabled"] = not r.get("enabled", True)
    learn.save(rules)
    print(f"{'启用' if r['enabled'] else '停用'}：{learn.describe(r)}")
    return 0


def main(argv=None) -> int:
    _out()
    ap = argparse.ArgumentParser(description="学老爸的手改写法")
    sub = ap.add_subparsers(dest="cmd", required=True)

    for name in ("scan", "commit"):
        sp = sub.add_parser(name, help="比对系统版与确定稿")
        sp.add_argument("system", help="系统当天出的表")
        sp.add_argument("final", help="老爸改完的确定稿")
        if name == "commit":
            sp.add_argument("--all", action="store_true",
                            help="连有风险的候选一起入库（默认跳过）")

    sub.add_parser("list", help="看规则库")

    for name in ("forget", "toggle"):
        sp = sub.add_parser(name)
        sp.add_argument("id", type=int)

    a = ap.parse_args(argv)
    if a.cmd == "scan":
        return cmd_scan(a, commit=False)
    if a.cmd == "commit":
        return cmd_scan(a, commit=True)
    if a.cmd == "list":
        return cmd_list(a)
    if a.cmd == "forget":
        return cmd_forget(a)
    if a.cmd == "toggle":
        return cmd_toggle(a)
    return 1


if __name__ == "__main__":
    sys.exit(main())
