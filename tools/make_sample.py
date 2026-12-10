# -*- coding: utf-8 -*-
"""生成一份"含新增/修改颜色标记"的样表，用于目视检查排版与配色。

不写快照、不动 output，只把三份表输出到 示例 目录。
用法：python tools/make_sample.py
"""
from __future__ import annotations

import json
import shutil
import sys
from copy import copy
from pathlib import Path

import openpyxl
from openpyxl.styles import PatternFill

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sched import core                                            # noqa: E402
from sched.core import read_items, sort_items                     # noqa: E402
from sched.render import build                                   # noqa: E402
from sched.snapshot import apply_diff, compare                   # noqa: E402

SRC = Path("E:/工作/行领导工作日程表/自动化项目制作/"
           "南京分行班子成员日程表（20261101）-登记表.xlsx")
OUT = ROOT / "示例"
TMP = ROOT / "tmp"


def make_nextday(src: Path, dst: Path) -> None:
    """在真实登记表基础上模拟"第二天"：加 2 条、删 1 条、改时间/文字/日期各 1 条。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    wb = openpyxl.load_workbook(dst)
    ws = wb["日程表"]

    note_r = next(r for r in range(4, ws.max_row + 1)
                  if isinstance(ws.cell(r, 1).value, str)
                  and "说明" in str(ws.cell(r, 1).value))
    note_text, note_h = ws.cell(note_r, 1).value, ws.row_dimensions[note_r].height
    for rng in list(ws.merged_cells.ranges):
        if rng.min_row == note_r:
            ws.unmerge_cells(str(rng))

    white = next(r for r in range(4, note_r) if ws.cell(r, 1).fill.patternType is None)

    def style_from(a: int, b: int) -> None:
        for c in range(1, 9):
            s, d = ws.cell(a, c), ws.cell(b, c)
            d.font, d.alignment = copy(s.font), copy(s.alignment)
            d.border = copy(s.border)
            d.fill = PatternFill(fill_type=None)
        ws.row_dimensions[b].height = 48

    ws.cell(note_r, 1).value = None
    for i, row in enumerate([
        [24, "●", "与江苏国信集团战略合作签约仪式", "11月5日 14:00", "江苏国信集团",
         "公司业务部、战略客户部", "战略客户部准备材料", ""],
        [25, "", "反洗钱工作专题会", "11月6日 10:30", "16楼多功能厅",
         "秦行长、合规部、各支行", "", ""],
    ]):
        r = note_r + i
        for c in range(1, 9):
            ws.cell(r, c).value = row[c - 1]
        style_from(white, r)

    r = note_r + 2
    ws.cell(r, 1).value = note_text
    ws.row_dimensions[r].height = note_h

    for rr in range(4, r):
        t = str(ws.cell(rr, 3).value or "")
        if "睿众博芯" in t:
            for c in range(1, 9):
                ws.cell(rr, c).value = None
            ws.cell(rr, 1).fill = PatternFill(fill_type=None)
        elif "零售" in t and "旺季" in t:
            ws.cell(rr, 4).value = "11月4日 09:30"
        elif "党委" in t:
            ws.cell(rr, 3).value = t + "【视频】"
        elif "信达" in t:
            ws.cell(rr, 4).value = "11月6日（周五）\n上午"

    wb.save(dst)


def main() -> int:
    cfg = json.load(open(ROOT / "config.json", encoding="utf-8"))
    base_path = ROOT / "snapshots" / "2026-11-02.json"
    if not base_path.exists():
        print("缺少基线快照 snapshots/2026-11-02.json，先跑一次 build.py")
        return 2

    tmp = TMP / "样例源表.xlsx"
    make_nextday(SRC, tmp)

    wb = openpyxl.load_workbook(tmp)
    ws = wb["日程表"] if "日程表" in wb.sheetnames else wb.active
    items, note, meta = read_items(ws, cfg)
    core.configure_sort(cfg)
    items = sort_items(items)

    base = json.loads(base_path.read_text(encoding="utf-8"))
    mark_mod = cfg.get("snapshot", {}).get("mark_modified", True)
    mark_dtl = cfg.get("snapshot", {}).get("mark_detail_changes", False)
    diff = compare(base["items"], items,
                   threshold=cfg.get("snapshot", {}).get("similarity", 0.75),
                   baseline_date=base["date"])
    apply_diff(items, diff, mark_modified=mark_mod, mark_detail=mark_dtl)
    print(diff.report(items, mark_modified=mark_mod, mark_detail=mark_dtl))

    OUT.mkdir(parents=True, exist_ok=True)
    tag = "20261102-20261108"
    for mode, suffix in [("登记表", "-登记表"), ("打印版", "-打印版"), ("李行长", "-李行长")]:
        p = OUT / f"样例（含颜色标记）{suffix}.xlsx"
        build(items, note, meta, mode, cfg).save(p)
        print("生成:", p.name)

    for f in TMP.glob("*"):
        f.unlink(missing_ok=True)
    TMP.rmdir()
    return 0


if __name__ == "__main__":
    sys.exit(main())
