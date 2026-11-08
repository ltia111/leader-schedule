# -*- coding: utf-8 -*-
"""把云文档填报数据跟一份成品表逐条对账，并标出每条是谁填的。

用途：核对「同事在云文档里填的」和「最终交出去的这张表」差在哪。

    python tools/reconcile.py 成品表.xlsx
    python tools/reconcile.py 成品表.xlsx --doc WDgpZLEjRwaG --md 对账.md

输出四块：
    1. 逐条对照    成品表每行对应云文档哪条，谁报的，改了什么
    2. 被删掉的    云文档里有、成品表里没有的（通常是重复）
    3. 凭空多的    成品表有、云文档里找不到出处的（人工补写）
    4. 字数统计
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sched import merge                                   # noqa: E402

RE_DATE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")


def _d(text: str) -> str:
    m = RE_DATE.search(text or "")
    return f"{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else "--"


def _t(v) -> str:
    if v is None:
        return ""
    return "\n".join(x.strip() for x in str(v).replace("\r", "").split("\n")).strip()


def read_sheet(path: Path) -> list[dict]:
    """读成品表的数据行。列序：序号 ● 事项 时间 地点 参会人员 材料准备 备注"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    out = []
    for r in range(4, ws.max_row + 1):
        item = _t(ws.cell(row=r, column=3).value)
        if not item:
            continue
        out.append({
            "row": r,
            "seq": _t(ws.cell(row=r, column=1).value),
            "dot": _t(ws.cell(row=r, column=2).value),
            "text": item,
            "time": _t(ws.cell(row=r, column=4).value),
            "place": _t(ws.cell(row=r, column=5).value),
            "people": _t(ws.cell(row=r, column=6).value),
            "material": _t(ws.cell(row=r, column=7).value),
            "remark": _t(ws.cell(row=r, column=8).value),
        })
    return out


def match(cloud: list[dict], sheet: list[dict]) -> tuple[dict, set]:
    """每一行成品表 ──> 云文档条目下标（取最像的一条）。"""
    used: set[int] = set()
    pair: dict[int, int] = {}
    for si, srow in enumerate(sheet):
        best, score = -1, 0.0
        for ci, crow in enumerate(cloud):
            if ci in used:
                continue
            r = difflib.SequenceMatcher(None, srow["text"], crow["text"]).ratio()
            if _d(srow["time"]) != _d(crow["time_raw"]):
                r *= 0.55
            if r > score:
                best, score = ci, r
        if best >= 0 and score >= 0.45:
            pair[si] = best
            used.add(best)
    return pair, used


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="云文档 vs 成品表 逐条对账")
    ap.add_argument("sheet", help="成品表 xlsx")
    ap.add_argument("--doc", default="WDgpZLEjRwaG", help="云文档 file_id")
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--md", help="同时写一份 markdown 到指定路径")
    args = ap.parse_args(argv)

    items, warns, stats = merge.read_doc(args.doc, args.year)
    cloud = [{
        "text": it.text, "time_raw": it.time_raw, "place": it.place,
        "people": it.people, "material": it.material, "remark": it.remark,
        "who": getattr(it, "filler", ""), "status": it.status, "li": it.li,
    } for it in items]

    sheet = read_sheet(Path(args.sheet))
    pair, used = match(cloud, sheet)

    lines: list[str] = []

    def w(s: str = "") -> None:
        print(s)
        lines.append(s)

    w(f"云文档 {len(cloud)} 条　成品表 {len(sheet)} 条　"
      f"对不上 {len(cloud) - len(used)} 条")
    w()
    w("【一】逐条对照（成品表这一行 ← 云文档哪条·谁报的）")
    w()
    for si, srow in enumerate(sheet):
        ci = pair.get(si)
        if ci is None:
            w(f"  {srow['seq']:>2}. {srow['time'].splitlines()[0]:<10} {srow['text']}")
            w(f"      ← 云文档里找不到出处（人工补写）")
            continue
        crow = cloud[ci]
        tag = []
        if srow["text"] != crow["text"]:
            tag.append(f"事项名改：{crow['text']} → {srow['text']}")
        if _t(srow["time"]) != _t(crow["time_raw"]):
            tag.append(f"时间改：{crow['time_raw'].replace(chr(10),' ')} → "
                       f"{srow['time'].replace(chr(10),' ')}")
        if srow["place"] != crow["place"]:
            tag.append(f"地点改：{crow['place'] or '(空)'} → {srow['place'] or '(空)'}")
        if srow["people"] != crow["people"]:
            tag.append("参会人员改")
        if srow["material"] != crow["material"]:
            tag.append(f"材料准备改：{crow['material'] or '(空)'} → {srow['material'] or '(空)'}")
        if srow["remark"] != crow["remark"]:
            tag.append(f"备注改：{crow['remark'] or '(空)'} → {srow['remark'] or '(空)'}")
        w(f"  {srow['seq']:>2}. {srow['time'].splitlines()[0]:<10} {srow['text']}"
          f"　〔{crow['who'] or '?'}〕")
        for t in tag:
            w(f"      · {t}")
        for label, a, b in (("参会人员", srow["people"], crow["people"]),):
            if a != b:
                w(f"      云文档：{b.replace(chr(10), ' / ') or '(空)'}")
                w(f"      成品表：{a.replace(chr(10), ' / ') or '(空)'}")

    w()
    w("【二】云文档里有、成品表里没有的")
    w()
    left = [i for i in range(len(cloud)) if i not in used]
    for ci in left:
        c = cloud[ci]
        # 找出它可能跟谁重复
        near = max(((difflib.SequenceMatcher(None, c["text"], s["text"]).ratio(), s)
                    for s in sheet), default=(0, None))
        hint = ""
        if near[1] is not None and near[0] >= 0.4:
            hint = f"　↔ 疑似与「{near[1]['text']}」重复（相似 {near[0]:.2f}）"
        w(f"  - {c['time_raw'].splitlines()[0]:<10} {c['text']}　〔{c['who'] or '?'}〕{hint}")
        w(f"      {c['time_raw'].replace(chr(10), ' ')}　{c['place']}"
          f"　{c['people'].replace(chr(10), ' / ')}")
    w()
    w("【三】成品表改过的文字（参会人员/材料/备注/地点）")
    w()
    norm = lambda s: re.sub(r"[\s、，,；;及和]", "", s or "")   # noqa: E731
    fmt_n, real_n = 0, 0
    for si, srow in enumerate(sheet):
        ci = pair.get(si)
        if ci is None:
            continue
        crow = cloud[ci]
        for f, lab in (("people", "参会人员"), ("material", "材料准备"),
                       ("remark", "备注"), ("place", "地点")):
            a, b = srow[f], crow[f]
            if a == b:
                continue
            if norm(a) == norm(b):
                fmt_n += 1          # 只是顿号改成了换行，不算改内容
                continue
            real_n += 1
            w(f"  {srow['seq']:>2}. {srow['text'][:24]}　〔{crow['who'] or '?'}〕{lab}")
            w(f"      云文档：{b.replace(chr(10), ' / ') or '(空)'}")
            w(f"      成品表：{a.replace(chr(10), ' / ') or '(空)'}")
    if not real_n:
        w("  无")
    w()
    w(f"  另有 {fmt_n} 处只是把顿号改成换行（一人一行），内容没变")
    w()
    w("【四】各人填报条数（云文档）")
    w()
    for s in stats:
        if s.get("kind") != "fill":
            continue
        n = sum(1 for c in cloud if c["who"] == s["sheet"])
        w(f"  {s['sheet']:<6} {n} 条")

    if args.md:
        Path(args.md).write_text("\n".join(lines), encoding="utf-8")
        print(f"\n已写入 {args.md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
