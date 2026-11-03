# -*- coding: utf-8 -*-
"""按周归档成品 —— 每周五把这一周的最终三份表单独存一个文件夹。

目录长这样::

    归档/
    └── 行领导工作日程表（20261102-20261108）/
        ├── 南京分行班子成员日程表（20261102-20261108）-登记表.xlsx
        ├── 南京分行班子成员日程表（20261102-20261108）-打印版.xlsx
        └── 南京分行班子成员日程表（20261102-20261108）-李行长.xlsx

只存成品，不存中间文件。同一周重复跑会覆盖成最新的（幂等）。
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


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
                 stamp: bool = True) -> dict:
    """把这一周的成品复制到归档文件夹。

    files 传 Path 列表（就是 build.py 刚生成的那三份）。
    返回 {"dir": 目录, "copied": [...], "skipped": [...]}。
    """
    cfg = cfg or load_cfg()
    ac = cfg.get("archive") or {}
    if ac.get("enabled", True) is False:
        return {"dir": None, "copied": [], "skipped": list(files)}

    d = target_dir(tag, cfg)
    d.mkdir(parents=True, exist_ok=True)

    copied, skipped = [], []
    for f in files:
        f = Path(f)
        if not f.exists():
            skipped.append(f.name)
            continue
        try:
            shutil.copy2(f, d / f.name)
            copied.append(f.name)
        except OSError as e:
            skipped.append(f"{f.name}（{e.strerror or e}）")

    # 留一张小纸条，说明这批是什么时候存的，方便日后翻
    if copied and stamp:
        info = d / "_归档说明.txt"
        info.write_text(
            f"归档时间：{datetime.now():%Y-%m-%d %H:%M:%S}\n"
            f"周区间：  {tag}\n"
            f"文件数：  {len(copied)}\n"
            f"说明：    本周最终版。同一周重新归档会覆盖为最新。\n",
            encoding="utf-8")

    return {"dir": d, "copied": copied, "skipped": skipped}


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
