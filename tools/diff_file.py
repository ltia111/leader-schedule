# -*- coding: utf-8 -*-
"""把两份 xlsx 逐格比对，找出人工改过哪里。

典型用法（对比“系统出的表”和“我手工改过的表”）：
    python tools/diff_file.py 系统版.xlsx 手工版.xlsx
    python tools/diff_file.py A.xlsx B.xlsx --sheet 20261109-20261115
    python tools/diff_file.py A.xlsx B.xlsx --layout     # 连页面设置一起比

对比四类东西：
    1. 内容   每个单元格的文字（去首尾空格、换行归一）
    2. 底色   填充色（黄=待定、浅蓝=新增，是业务语义，必须比）
    3. 字色   字体颜色（地点含“待定”用红字）
    4. 版式   行高列宽、页面方向、缩放的纸张适配（--layout 才比）

行对不齐时（有人加了/删了行），先按文字做最长公共子序列对齐，
对不上的行单独列成“只在 A / 只在 B”。
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter


# ---------------------------------------------------------------- 取值工具

def _txt(v) -> str:
    if v is None:
        return ""
    s = str(v).replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.strip() for line in s.split("\n")).strip()


def _fill(cell) -> str:
    f = cell.fill
    if f is None or f.patternType is None:
        return ""
    c = f.fgColor
    if c is None:
        return ""
    if c.type == "rgb" and isinstance(c.rgb, str) and c.rgb not in ("00000000",):
        return c.rgb[-6:].upper()
    if c.type == "theme":
        return f"theme{c.theme}"
    if c.type == "indexed":
        return f"idx{c.indexed}"
    return ""


def _font_color(cell) -> str:
    c = cell.font.color if cell.font else None
    if c is None:
        return ""
    if c.type == "rgb" and isinstance(c.rgb, str):
        return c.rgb[-6:].upper()
    if c.type == "theme":
        return f"theme{c.theme}"
    return ""


def _row_key(ws, r: int, ncol: int) -> str:
    """整行文字的指纹，用来做行对齐。"""
    parts = [_txt(ws.cell(row=r, column=c).value) for c in range(1, ncol + 1)]
    return "\x1f".join(parts)


# ---------------------------------------------------------------- 行对齐

RE_DATE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")


def _date_key(cell_text: str) -> str:
    m = RE_DATE.search(cell_text)
    return f"{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else "--"


def _header_cols(ws) -> tuple[int, int]:
    """在前几行里找出「事项」和「时间」两列的位置（1 起）。"""
    for r in range(1, min(ws.max_row, 6) + 1):
        item_col = time_col = 0
        for c in range(1, ws.max_column + 1):
            v = _txt(ws.cell(row=r, column=c).value)
            if v == "事项" and not item_col:
                item_col = c
            elif v.startswith("时间") and not time_col:
                time_col = c
        if time_col:
            return (item_col or 2), time_col
    return 2, 4


def _rows(ws) -> list[dict]:
    """把数据行抽成 {row, date, text} 列表（跳过表头、说明行）。"""
    item_col, time_col = _header_cols(ws)
    out = []
    for r in range(1, ws.max_row + 1):
        # 事项是合并单元格，取事项列及其右边一格里较长的那个
        t1 = _txt(ws.cell(row=r, column=item_col).value)
        t2 = _txt(ws.cell(row=r, column=item_col + 1).value) if item_col + 1 != time_col else ""
        text = t1 if len(t1) >= len(t2) else t2
        if not text or text in ("事项", "序号", "●"):
            # 只有标记没有事项的行也保留（说明行会在这里被滤掉）
            if text != "●":
                continue
        d = _date_key(_txt(ws.cell(row=r, column=time_col).value))
        out.append({"row": r, "date": d, "text": text})
    return out


def align_rows(ra: list[dict], rb: list[dict]) -> list[tuple[int, int]]:
    """先按日期分组，组内按文字相似度贪心配对。

    返回 [(a下标, b下标)]，下标是 ra/rb 的位置；-1 表示另一边没有。
    """
    pairs: list[tuple[int, int]] = []
    used_b: set[int] = set()
    # 日期分组
    for i, a in enumerate(ra):
        best, best_score = -1, 0.0
        for j, b in enumerate(rb):
            if j in used_b:
                continue
            score = difflib.SequenceMatcher(None, a["text"], b["text"]).ratio()
            if a["date"] != b["date"]:
                score *= 0.55          # 日期不同还能配上，但降权
            if score > best_score:
                best, best_score = j, score
        if best >= 0 and best_score >= 0.45:
            pairs.append((i, best))
            used_b.add(best)
    # 按原始行序输出
    order = {ia: ib for ia, ib in pairs}
    rows = [(i, order.get(i, -1)) for i in range(len(ra))]
    rows += [(-1, j) for j in range(len(rb)) if j not in used_b]
    return rows


# ---------------------------------------------------------------- 主比对

def diff(path_a: Path, path_b: Path, sheet: str | None, want_layout: bool) -> int:
    wa = openpyxl.load_workbook(path_a)
    wb_ = openpyxl.load_workbook(path_b)

    names_a, names_b = wa.sheetnames, wb_.sheetnames
    if sheet:
        targets = [sheet]
    else:
        targets = [n for n in names_a if n in names_b]

    print(f"A（系统版）：{path_a.name}")
    print(f"B（手工版）：{path_b.name}")
    if set(names_a) != set(names_b):
        print(f"  ! 工作表不一致：A={names_a} B={names_b}")
    print()

    total = 0
    for name in targets:
        wsa, wsb = wa[name], wb_[name]
        ca, cb = wsa.max_column, wsb.max_column
        ncol = max(ca, cb)
        ra, rb = wsa.max_row, wsb.max_row
        rows_a, rows_b = _rows(wsa), _rows(wsb)
        pairs = align_rows(rows_a, rows_b)

        print(f"===== 工作表「{name}」  A {ra}行×{ca}列（{len(rows_a)}条）  "
              f"B {rb}行×{cb}列（{len(rows_b)}条） =====")
        hits = 0
        for ia, ib in pairs:
            if ia >= 0 and ib < 0:
                print(f"  [只在A] 第{rows_a[ia]['row']}行：{rows_a[ia]['text'][:46]}")
                hits += 1
                continue
            if ib >= 0 and ia < 0:
                print(f"  [只在B] 第{rows_b[ib]['row']}行：{rows_b[ib]['text'][:46]}")
                hits += 1
                continue
            r_a, r_b = rows_a[ia]["row"], rows_b[ib]["row"]
            label = rows_a[ia]["text"][:30]
            for c in range(1, ncol + 1):
                cell_a = wsa.cell(row=r_a, column=c)
                cell_b = wsb.cell(row=r_b, column=c)
                col = get_column_letter(c)
                ta, tb = _txt(cell_a.value), _txt(cell_b.value)
                if ta != tb:
                    if not ta and tb:
                        kind = "B新增内容"
                    elif ta and not tb:
                        kind = "B删掉内容"
                    else:
                        kind = "B改了文字"
                    print(f"  [{kind}] {col}{r_a}/{r_b}（{label}）："
                          f"\n      A: {ta[:90]!r}\n      B: {tb[:90]!r}")
                    hits += 1
                fa, fb = _fill(cell_a), _fill(cell_b)
                if fa != fb:
                    print(f"  [底色] {col}{r_a}/{r_b}： A={fa or '无'} → B={fb or '无'}"
                          f"   （{ta[:24]!r}）")
                    hits += 1
                xa, xb = _font_color(cell_a), _font_color(cell_b)
                if xa != xb:
                    print(f"  [字色] {col}{r_a}/{r_b}： A={xa or '默认'} → "
                          f"B={xb or '默认'}   （{ta[:24]!r}）")
                    hits += 1

        if want_layout:
            print("  --- 版式 ---")
            for k in ("orientation", "fitToWidth", "fitToHeight", "scale"):
                va = getattr(wsa.page_setup, k, None)
                vb = getattr(wsb.page_setup, k, None)
                if va != vb:
                    print(f"  [页面] {k}： A={va} → B={vb}")
                    hits += 1
            sa = getattr(wsa.sheet_properties.pageSetUpPr, "fitToPage", None)
            sb = getattr(wsb.sheet_properties.pageSetUpPr, "fitToPage", None)
            if sa != sb:
                print(f"  [页面] fitToPage： A={sa} → B={sb}")
                hits += 1
            for i in range(1, ncol + 1):
                col = get_column_letter(i)
                da = wsa.column_dimensions[col].width if col in wsa.column_dimensions else None
                db = wsb.column_dimensions[col].width if col in wsb.column_dimensions else None
                if (da or 0) - (db or 0) > 0.05 or (db or 0) - (da or 0) > 0.05:
                    print(f"  [列宽] {col}： A={da} → B={db}")
                    hits += 1
            for r in sorted({r for r in range(1, min(ra, rb) + 1)}):
                ha = wsa.row_dimensions[r].height if r in wsa.row_dimensions else None
                hb = wsb.row_dimensions[r].height if r in wsb.row_dimensions else None
                if (ha or 0) - (hb or 0) > 0.05 or (hb or 0) - (ha or 0) > 0.05:
                    print(f"  [行高] 第{r}行： A={ha} → B={hb}")
                    hits += 1

        if hits == 0:
            print("  完全一致 ✓")
        total += hits
        print()

    print(f"合计差异 {total} 处")
    return total


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="两份 xlsx 逐格比对")
    ap.add_argument("a", help="A（系统生成的）")
    ap.add_argument("b", help="B（手工改的）")
    ap.add_argument("--sheet", help="只比某一张工作表")
    ap.add_argument("--layout", action="store_true", help="连页面设置、行高列宽一起比")
    args = ap.parse_args(argv)
    return 0 if diff(Path(args.a), Path(args.b), args.sheet, args.layout) >= 0 else 1


if __name__ == "__main__":
    sys.exit(main())
