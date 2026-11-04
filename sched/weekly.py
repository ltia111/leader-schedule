# -*- coding: utf-8 -*-
"""按周归档成品 —— 每周五把这一周的最终三份表单独存一个文件夹。

目录长这样::

    归档/
    └── 行领导工作日程表（20261102-20261108）/
        ├── 南京分行班子成员日程表（20261102-20261108）-登记表.xlsx
        ├── 南京分行班子成员日程表（20261102-20261108）-打印版.xlsx
        └── 南京分行班子成员日程表（20261102-20261108）-李行长.xlsx

只存成品，不存中间文件。同一周重复跑会覆盖成最新的（幂等）。

文件名规矩
----------
日常输出按「生成日期」命名（``…（20261104）.xlsx``），是为了同一天多次生成不打架。
但归档是**按周**存的，文件名里的日期应该指这一周，否则三个月后看到
``（20261104）`` 还得自己倒推是哪个周一。所以复制进归档目录时统一改写成周区间：

    南京分行班子成员日程表（20261104）.xlsx      -> …（20261102-20261108）.xlsx
    南京分行班子成员日程表（20261104） - B.xlsx  -> …（20261102-20261108） - B.xlsx
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 文件名里的「（8 位日期）」，只认全角括号 —— 半角括号在路径里容易和别的混
RE_DAY = re.compile(r"（(\d{8})）")


def load_cfg() -> dict:
    """读配置，config.local.json 覆盖 config.json（与 build.py 用同一套规则）。"""
    with open(ROOT / "config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    local = ROOT / "config.local.json"
    if local.exists():
        try:
            with open(local, encoding="utf-8") as f:
                _merge(cfg, json.load(f))
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def _merge(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def week_name(name: str, tag: str) -> str:
    """把文件名里的生成日期换成周区间。

    - 已含周区间的原样返回（幂等，重复归档不会越改越乱）
    - 找不到日期括号的，在扩展名前补一个「（周区间）」
    """
    if not tag or tag in name:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:                      # 没有扩展名（正常不会）
        stem, dot, ext = name, "", ""
    new_stem, n = RE_DAY.subn(f"（{tag}）", stem, count=1)
    if n == 0:
        new_stem = f"{stem}（{tag}）"
    return f"{new_stem}{dot}{ext}"


def folder_name(tag: str, cfg: dict | None = None) -> str:
    cfg = cfg or load_cfg()
    ac = cfg.get("archive") or {}
    pattern = ac.get("name_pattern") or "行领导工作日程表（{tag}）"
    return pattern.format(tag=tag)


def target_dir(tag: str, cfg: dict | None = None) -> Path:
    cfg = cfg or load_cfg()
    ac = cfg.get("archive") or {}
    base = ac.get("dir") or "归档"
    p = Path(base)
    if not p.is_absolute():
        p = ROOT / p
    return p / folder_name(tag, cfg)


def archive_week(files: list, tag: str, cfg: dict | None = None,
                 stamp: bool = True, rename: bool = True) -> dict:
    """把这一周的成品复制到归档文件夹。

    files 传 Path 列表（就是 build.py 刚生成的那三份）。
    rename=True 时把文件名里的生成日期改成周区间（见模块顶部说明）。
    返回 {"dir": 目录, "copied": [...], "skipped": [...]}。
    """
    cfg = cfg or load_cfg()
    ac = cfg.get("archive") or {}
    if ac.get("enabled", True) is False:
        return {"dir": None, "copied": [], "skipped": list(files)}

    d = target_dir(tag, cfg)
    d.mkdir(parents=True, exist_ok=True)

    copied, skipped, renamed = [], [], []
    for f in files:
        f = Path(f)
        if not f.exists():
            skipped.append(f.name)
            continue
        dst_name = week_name(f.name, tag) if rename else f.name
        if dst_name != f.name:
            renamed.append((f.name, dst_name))
        try:
            shutil.copy2(f, d / dst_name)
            copied.append(dst_name)
        except OSError as e:
            skipped.append(f"{dst_name}（{e.strerror or e}）")

    # 留一张小纸条，说明这批是什么时候存的，方便日后翻
    if copied and stamp:
        info = d / "_归档说明.txt"
        lines = [
            f"归档时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
            f"周区间：  {tag}",
            f"文件数：  {len(copied)}",
            "",
            "文件：",
        ]
        lines += [f"  - {n}" for n in copied]
        if renamed:
            lines += ["", "文件名由生成日期改写为周区间："]
            lines += [f"  {a}  ->  {b}" for a, b in renamed]
        lines += ["", "说明：    本周最终版。同一周重新归档会覆盖为最新。"]
        info.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {"dir": d, "copied": copied, "skipped": skipped, "renamed": renamed}


def list_weeks(cfg: dict | None = None) -> list:
    """列出已经归档的周，新的在前。"""
    cfg = cfg or load_cfg()
    ac = cfg.get("archive") or {}
    base = Path(ac.get("dir") or "归档")
    if not base.is_absolute():
        base = ROOT / base
    if not base.is_dir():
        return []
    dirs = [d for d in base.iterdir() if d.is_dir()]
    return sorted(dirs, key=lambda d: d.name, reverse=True)


if __name__ == "__main__":
    for d in list_weeks():
        n = len(list(d.glob("*.xlsx")))
        print(f"{d.name}  （{n} 个文件）")
