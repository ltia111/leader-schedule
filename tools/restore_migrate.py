#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在新机器上恢复迁移包：把数据放回位、把配置里的路径改成新机器的实际路径。

用法（解压后在项目目录里双击「恢复迁移.bat」，或）：
    python tools/restore_migrate.py            # 交互式
    python tools/restore_migrate.py --check    # 只体检，不改任何东西

做的事：
    1. 读 manifest.json，确认包是不是完整的
    2. 把 external/ 下的数据放回指定位置（原路径可用就直接用原路径）
    3. 改写 config.local.json 里的路径前缀
    4. 体检：openpyxl、腾讯文档 CLI、关键状态文件、源表能不能读到
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "manifest.json"


def load_json(p: Path) -> dict:
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def has_drive(p: str) -> bool:
    """判断路径所在盘符在当前机器上存不存在。"""
    if len(p) > 1 and p[1] == ":":
        return Path(p[:3]).exists()
    return False


def ask(prompt: str, default: str = "") -> str:
    tip = f"\n  （直接回车 = {default}）" if default else ""
    try:
        v = input(f"{prompt}{tip}\n  > ").strip().strip('"')
    except (EOFError, KeyboardInterrupt):
        print("\n已取消。")
        raise SystemExit(1)
    return v or default


def copy_tree(src: Path, dst: Path, dry: bool) -> tuple[int, int]:
    """把 src 内容合并进 dst，返回 (复制文件数, 跳过文件数)。"""
    n = skip = 0
    for cur, _dirs, files in __import__("os").walk(src):
        cur_p = Path(cur)
        rel = cur_p.relative_to(src)
        target_dir = dst / rel
        if not dry:
            target_dir.mkdir(parents=True, exist_ok=True)
        for fn in files:
            s = cur_p / fn
            d = target_dir / fn
            # 目标已存在且更新，就不覆盖（避免把用户新做的版本冲掉）
            if d.exists() and d.stat().st_mtime >= s.stat().st_mtime:
                skip += 1
                continue
            if not dry:
                try:
                    shutil.copy2(s, d)
                except OSError as e:
                    print(f"    [跳过] {d.name}：{e}")
                    continue
            n += 1
    return n, skip


def _path_pattern(p: str) -> str:
    """把路径编成正则：段与段之间容许任意个正/反斜杠，避免写法差异导致匹配不上。"""
    import re as _re
    parts = [x for x in _re.split(r"[/\\]+", p) if x]
    return r"[/\\]*".join(_re.escape(x) for x in parts)


def rewrite_config(orig: str, new: str, dry: bool) -> int:
    """把 config.local.json 里的 orig 前缀全部换成 new（容忍斜杠写法差异）。"""
    import re as _re
    p = ROOT / "config.local.json"
    if not p.exists():
        print("  [注意] 没有 config.local.json")
        return 0
    text = p.read_text(encoding="utf-8")
    orig_n = orig.replace("\\", "/").rstrip("/")
    new_n = new.replace("\\", "/").rstrip("/")
    if orig_n == new_n:
        return 0
    pat = _path_pattern(orig_n)
    if not pat:
        return 0
    new_text, touched = _re.subn(pat, lambda m: new_n, text)
    if touched and not dry:
        p.write_text(new_text, encoding="utf-8")
    return touched


def check_env() -> list[str]:
    """体检，返回问题清单。"""
    problems: list[str] = []

    try:
        import openpyxl
        print(f"  openpyxl      {openpyxl.__version__}  OK")
    except Exception:
        print("  openpyxl      未安装")
        problems.append("缺 openpyxl：python -m pip install openpyxl")

    try:
        sys.path.insert(0, str(ROOT))
        from sched import tcloud  # type: ignore
        cli = tcloud.find_cli()
        print(f"  腾讯文档 CLI   OK  {cli.name}")
        ok, state = tcloud.ready()
        print(f"  授权状态       {state}")
        if not ok:
            problems.append("腾讯文档未就绪：在 WorkBuddy 里重新连接一次腾讯文档")
    except Exception as e:
        print(f"  腾讯文档 CLI   找不到（{type(e).__name__}）")
        problems.append("装了 WorkBuddy 但没连腾讯文档连接器，或连接器被禁用")

    cur = load_json(ROOT / "data" / "current_doc.json")
    if cur.get("week"):
        print(f"  当前周记录     {cur['week']}  （{cur.get('tag')}）")
    else:
        print("  当前周记录     缺失")
        problems.append("data/current_doc.json 缺失，出表时可能定错周")

    snap = ROOT / "snapshots"
    n = len(list(snap.glob("*.json"))) if snap.exists() else 0
    print(f"  基线快照       {n} 份")
    if n == 0:
        problems.append("snapshots 为空，第一天的表会把所有行当成「新增」标浅蓝（可以接受，跑一天后自动恢复）")

    cfg = load_json(ROOT / "config.local.json")
    src = (cfg.get("paths") or {}).get("source") or (cfg.get("paths") or {}).get("source_dir")
    if src:
        if Path(src).exists():
            print(f"  源表位置       OK  {src}")
        else:
            print(f"  源表位置       找不到  {src}")
            problems.append("源表路径无效：跑「设置保存路径.bat」重设，或调整盘符")
    else:
        problems.append("config.local.json 里没有源表路径")

    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description="恢复迁移包")
    ap.add_argument("--check", action="store_true", help="只体检，不改动")
    ap.add_argument("--yes", action="store_true", help="不做确认，按默认路径执行")
    ap.add_argument("--dest", help="把项目外的数据统一放到这个目录（不给则按原路径）")
    args = ap.parse_args()
    dry = args.check

    print("=" * 60)
    print(" 恢复迁移包" + ("（演练模式，不改动任何文件）" if dry else ""))
    print("=" * 60)
    print(f" 项目位置：{ROOT}\n")

    # 非交互场景（管道、--check、--yes）不提问，否则会卡死在 input()
    interactive = sys.stdin.isatty() and not args.check and not args.yes

    man = load_json(MANIFEST)
    if man:
        print(f" 迁移包信息：{man.get('created_at')} 打包自 {man.get('host') or '未知机器'}")
        print(f"             Python {man.get('python')} / openpyxl {man.get('openpyxl')}")
        print(f"             源路径 {man.get('project_root')}\n")
    else:
        print(" 没有 manifest.json —— 可能是直接复制的文件夹，跳过数据复原，只做体检。\n")

    exts = man.get("external_roots") or []
    if exts:
        print("-" * 60)
        print(" 第 1 步：项目外的数据目录")
        print("-" * 60)
        for item in exts:
            orig = item["orig_root"]
            packed = ROOT / item["packed_as"]
            print(f"\n原位置：{orig}")
            if not packed.exists():
                print("  包里没有这部分数据，跳过")
                continue
            default = orig if has_drive(orig) else ""
            if args.dest:
                # 多个外部目录时，在 dest 下各建一个子目录，避免混在一起
                new = str(Path(args.dest)) if len(exts) == 1 else str(Path(args.dest) / Path(orig).name)
                print(f"  放到指定的：{new}")
            elif interactive:
                new = ask("  放到新机器的哪个位置？", default)
            elif default:
                new = default
                print(f"  按原路径处理：{new}")
            else:
                print("  原盘符在这台机器上不存在 —— 正式恢复时会把包里的数据放到你指定的位置")
                new = ""
            if not new:
                print("  跳过（之后可跑「设置保存路径.bat」重设）")
                continue
            new_p = Path(new)
            same = str(new_p).replace("\\", "/").rstrip("/") == orig.replace("\\", "/").rstrip("/")
            # 路径相同但目标目录已经不在了，仍然要从包里重建，不能只看字符串就跳过
            if same and new_p.exists():
                print(f"  与原来一致，无需复制（{new_p}）")
            else:
                if same:
                    print(f"  路径一致但目录不存在，按包内数据重建：{new_p}")
                n, skip = copy_tree(packed, new_p, dry)
                print(f"  {'将' if dry else '已'}复制 {n} 个文件到 {new_p}" + (f"，跳过 {skip} 个同名较新的" if skip else ""))
            k = rewrite_config(orig, str(new_p).replace("\\", "/"), dry)
            if k:
                print(f"  {'将' if dry else '已'}改写 config.local.json 中 {k} 处路径")

    print("\n" + "-" * 60)
    print(" 第 2 步：环境体检")
    print("-" * 60)
    problems = check_env()

    print("\n" + "=" * 60)
    if problems:
        print(f" 还有 {len(problems)} 个问题要处理：")
        for i, p in enumerate(problems, 1):
            print(f"   {i}. {p}")
    else:
        print(" 全部就绪，可以正常使用。")
    print("=" * 60)

    if not dry and not problems:
        print("\n试跑一条命令确认：")
        print("  python build.py --check")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
