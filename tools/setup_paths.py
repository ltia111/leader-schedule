# -*- coding: utf-8 -*-
"""路径配置向导 —— 决定文件存在哪。

运行：python tools/setup_paths.py

问三件事：
    1. 登记表（源文件）放在哪个文件夹
    2. 每天出的三份表放哪（可以再按日期建一层子文件夹）
    3. 每周归档的成品放哪

结果写进 config.local.json，不入 Git。config.json 保持通用默认值不动。
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "config.local.json"

LINE = "=" * 64


def ask(prompt: str, default: str = "") -> str:
    tip = f"\n    （回车 = {default}）" if default else ""
    try:
        v = input(f"{prompt}{tip}\n  > ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n已取消，未做任何修改。")
        raise SystemExit(1)
    return v or default


def clean(p: str) -> str:
    """去引号、反斜杠转正斜杠，Windows 两种都能用。"""
    return p.strip().strip('"').strip("'").replace("\\", "/").rstrip("/")


def show_path(p: str) -> str:
    return str(Path(p))


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    print(LINE)
    print("日程表项目 —— 路径设置")
    print("决定三个文件夹放哪。设置只存本机 config.local.json，不会上传。")
    print(LINE)

    old = load_json(LOCAL)
    op = old.get("paths") or {}
    oa = old.get("archive") or {}

    cfg_default = load_json(ROOT / "config.json")
    dp = cfg_default.get("paths") or {}
    da = cfg_default.get("archive") or {}

    # ---------- 1. 源表 ----------
    print("\n【第 1 步】登记表（源文件）放在哪")
    print("  程序会在这个文件夹里找修改时间最新的 *登记表.xlsx")
    src_dir = clean(ask("源表文件夹", op.get("source_dir") or dp.get("source_dir") or str(ROOT / "示例")))
    if src_dir and not Path(src_dir).is_dir():
        print(f"  ⚠ 这个文件夹现在不存在：{show_path(src_dir)}")
        if ask("  要现在建吗？(y/N)", "n").lower().startswith("y"):
            Path(src_dir).mkdir(parents=True, exist_ok=True)
            print("  ✓ 已创建")

    # ---------- 2. 日常输出 ----------
    print("\n【第 2 步】每天出的三份表放哪")
    print("  可以再按日期建一层子文件夹，一天一包，比如 .../行领导工作日程表/20261103/")
    out_dir = clean(ask("输出目录", op.get("output_dir") or str(ROOT / dp.get("output_dir", "output"))))
    daily_default = "y" if op.get("output_daily", True) else "n"
    daily = ask("要按日期再建一层子文件夹吗？(Y/n)", daily_default).lower().startswith("y")
    if daily:
        fmt = ask("日期文件夹格式（%Y%m%d = 20261103）", op.get("output_date_fmt") or "%Y%m%d")
        today_demo = date.today().strftime(fmt)
        print(f"  → 今天的成品会放到：{Path(out_dir) / today_demo}")
    else:
        fmt = op.get("output_date_fmt") or "%Y%m%d"
        print(f"  → 成品直接放在：{Path(out_dir)}（每天覆盖）")

    # ---------- 3. 归档 ----------
    print("\n【第 3 步】每周归档的成品放哪")
    print("  每周五会在这里建「行领导工作日程表（周区间）」文件夹，存本周最终三份表")
    arc_dir = clean(ask("归档目录", oa.get("dir") or str(ROOT / da.get("dir", "归档"))))
    pattern = ask("归档文件夹名前缀（{tag} 会替换成 20261103-20261109）",
                  oa.get("name_pattern") or da.get("name_pattern") or "行领导工作日程表（{tag}）")
    print(f"  → 例如：{Path(arc_dir) / pattern.format(tag='20261103-20261109')}")

    # ---------- 写入 ----------
    new = dict(old)
    paths = dict(op)
    paths.update({
        "source_dir": src_dir,
        "output_dir": out_dir,
        "output_daily": bool(daily),
        "output_date_fmt": fmt,
    })
    new["paths"] = paths

    archive = dict(oa)
    archive["dir"] = arc_dir
    archive["name_pattern"] = pattern
    new["archive"] = archive

    new["_说明"] = ("个人设置，已被 .gitignore 忽略。这里的值覆盖 config.json 的同名项。"
                    "删掉本文件即回到通用默认值。")
    save_json(LOCAL, new)

    print("\n" + LINE)
    print(f"已写入 {LOCAL.name}")
    print("-" * 64)
    print(f"  源表文件夹：{show_path(src_dir)}")
    day_path = Path(out_dir) / date.today().strftime(fmt) if daily else Path(out_dir)
    print(f"  每日成品：  {day_path}")
    print(f"  每周归档：  {Path(arc_dir) / pattern.format(tag='周区间')}")
    print(LINE)
    print("\n下次跑 build.py 就按这些路径来。想改就再跑一次本脚本。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
