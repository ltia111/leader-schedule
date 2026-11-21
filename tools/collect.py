#!/usr/bin/env python
"""汇总：把各人的个人填报表合并进总表（方案 V2.1 · 分片填报）。

同事各自在自己那份文档里填，本工具负责：
    读各人个人表 → 覆盖写入总表对应 Sheet → 差异报告 → 撞会提示 → JSON 快照

用法：
    python tools/collect.py                       # 汇总到配置里的总表
    python tools/collect.py --dry-run             # 只看差异，一个字都不写
    python tools/collect.py --doc WDgpZLEjRwaG    # 指定总表

原则：
    覆盖式——个人表是唯一权威源，总表跟着个人表走。
    幂等——连跑三次结果完全一致，不叠加、不重复。
    只动数据区——表头、列宽、下拉选项一律不碰。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sched import merge, tcloud as tc  # noqa: E402

MAX_ROWS = 300
C_TEXT = "事项"


# ---------------------------------------------------------------- 配置

def _deep_update(base: dict, patch: dict) -> None:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = v


def load_cfg() -> dict:
    """与 build.py 同口径：config.json 打底，config.local.json 覆盖。"""
    with open(ROOT / "config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    local = ROOT / "config.local.json"
    if local.exists():
        try:
            with open(local, encoding="utf-8") as f:
                _deep_update(cfg, json.load(f))
        except (OSError, json.JSONDecodeError) as e:
            print(f"[提醒] config.local.json 有问题，已忽略：{e}")
    return cfg


# ---------------------------------------------------------------- 读个人表

def _header_map(row: list[str]) -> dict[str, int]:
    """表头文字 → 列号。带 * 或空格的写法也能认。"""
    out: dict[str, int] = {}
    for i, cell in enumerate(row):
        name = re.sub(r"[\s*＊　]", "", str(cell or ""))
        if name and name not in out:
            out[name] = i
    return out


def read_person(file_id: str, flds: list[str]) -> dict | None:
    """读一份个人表，返回 {'name','head','hmap','rows','skipped'}。

    返回 None 表示这份文档里没找到填报表（可能只建了壳、或表头被改坏）。
    """
    sheets = tc.sheet_list(file_id)
    for s in sheets:
        sid = s["sheet_id"]
        head_rows = tc.read_range(file_id, sid, 0, 0, 0, 20)
        head = [(c or "").strip() for c in (head_rows[0] if head_rows else [])]
        hmap = _header_map(head)
        # 认表不认名字：表头有「事项」和「日期」就是填报表
        if C_TEXT not in hmap or "日期" not in hmap:
            continue
        if len(head) < len(flds):
            head = head + [""] * (len(flds) - len(head))
        rows = tc.read_range(file_id, sid, 1, 0, MAX_ROWS, max(len(head), len(flds)) - 1)
        ti = hmap[C_TEXT]
        kept, skipped = [], 0
        for r in rows:
            text = (r[ti] if ti < len(r) else "").strip()
            if not text:
                continue
            if text.startswith("本表由程序") or "请勿手工编辑" in text:
                skipped += 1
                continue
            if "示例" in "".join(r):
                skipped += 1
                continue
            kept.append(list(r) + [""] * (len(head) - len(r)))
        return {"name": s["sheet_name"], "sheet_id": sid, "head": head,
                "hmap": hmap, "rows": kept, "skipped": skipped}
    return None


# ---------------------------------------------------------------- 差异

def _key_of(row: list[str], hmap: dict[str, int]) -> tuple[str, str]:
    get = lambda k: (row[hmap[k]] if k in hmap and hmap[k] < len(row) else "").strip()
    return (get("日期"), get(C_TEXT))


def diff_sheet(old: list[list[str]], new: list[list[str]],
               hmap: dict[str, int]) -> dict:
    """按 (日期, 事项) 比对。

    事项文字被改写时 key 会变，直接比会显示成「删一条 + 加一条」，
    看着像多了个错误。所以同一天的新增/删除再做一次配对，配上的算修改。
    """
    o = {_key_of(r, hmap): r for r in old if _key_of(r, hmap)[1]}
    n = {_key_of(r, hmap): r for r in new if _key_of(r, hmap)[1]}
    added = [k for k in n if k not in o]
    removed = [k for k in o if k not in n]
    changed = [k for k in n
               if k in o and "".join(n[k]).strip() != "".join(o[k]).strip()]

    used: set = set()
    for a in list(added):
        for r in removed:
            if r in used or a[0] != r[0]:
                continue
            used.add(r)
            added.remove(a)
            removed.remove(r)
            changed.append(a)
            break

    return {"added": added, "removed": removed, "changed": changed,
            "old_n": len(o), "new_n": len(n)}


# ---------------------------------------------------------------- 写入

def write_into(dst_doc: str, dst_sheet: dict, src_head: list[str],
               src_hmap: dict[str, int], src_rows: list[list[str]],
               dry: bool) -> dict:
    """把 src_rows 按「字段名」对齐后覆盖写进 dst_sheet，只动数据区。

    按字段名对齐而不是按列号硬搬 —— 谁插过一列、调过顺序，都不会错位。
    """
    sid = dst_sheet["sheet_id"]
    head_rows = tc.read_range(dst_doc, sid, 0, 0, 0, 20)
    head = [(c or "").strip() for c in (head_rows[0] if head_rows else [])]
    hmap = _header_map(head)
    if C_TEXT not in hmap:
        raise RuntimeError(f"「{dst_sheet['sheet_name']}」表头不认识，跳过")

    old_rows = tc.read_range(dst_doc, sid, 1, 0, MAX_ROWS,
                             max(len(head), len(src_head)) - 1)
    old_rows = [list(r) + [""] * (len(head) - len(r)) for r in old_rows]

    out: list[list[str]] = []
    for row in src_rows:
        line = [""] * len(head)
        for fname, j in hmap.items():
            i = src_hmap.get(fname)
            if i is not None and i < len(row):
                line[j] = row[i]
        out.append(line)

    d = diff_sheet([r for r in old_rows if (r[hmap[C_TEXT]] or "").strip()], out, hmap)
    if not dry:
        tc.clear_cells(dst_doc, sid, r1=1, rows=MAX_ROWS, cols=len(head))
        if out:
            tc.write_csv(dst_doc, sid, 1, 0, out)
    return d


def write_person(total: str, g_sheet: dict, person: dict, dry: bool) -> dict:
    """个人表 → 总表。"""
    return write_into(total, g_sheet, person["head"], person["hmap"],
                      person["rows"], dry)


# ---------------------------------------------------------------- 撞会

_MONTH_DAY = re.compile(r"(\d{1,2})\s*[月\-/.]\s*(\d{1,2})")


def _day_key(text: str) -> tuple[int, int] | None:
    m = _MONTH_DAY.search(str(text or ""))
    if not m:
        return None
    mo, dd = int(m.group(1)), int(m.group(2))
    if not (1 <= mo <= 12 and 1 <= dd <= 31):
        return None
    return (mo, dd)


def find_collisions(data: dict[str, dict], leaders: list[str]) -> list[str]:
    """同一天、不同填报人、涉及同一位行领导 → 提示。

    规则刻意放宽到「同一天同一领导」，因为多数人时间只写「上午/待定」，
    按时段判会大量漏报。宁可多提示一句，也不要漏掉真冲突。
    """
    buckets: dict[tuple, list[tuple[str, str]]] = {}
    for person, info in data.items():
        hmap = info["hmap"]
        ci = hmap.get("参加人员") if hmap.get("参加人员") is not None else hmap.get("参会人员")
        di = hmap.get("日期")
        ti = hmap.get(C_TEXT)
        if ci is None or di is None or ti is None:
            continue
        for row in info["rows"]:
            day = _day_key(row[di] if di < len(row) else "")
            if not day:
                continue
            people = row[ci] if ci < len(row) else ""
            text = (row[ti] if ti < len(row) else "").strip()
            for who in leaders:
                if who in people:
                    buckets.setdefault((day, who), []).append((person, text))
    out = []
    for (day, who), hits in sorted(buckets.items()):
        names = {p for p, _ in hits}
        if len(names) < 2:
            continue
        detail = "；".join(f"{p}：{t[:16]}" for p, t in hits)
        out.append(f"撞会 {day[0]}月{day[1]}日 · {who} —— {detail}")
    return out


# ---------------------------------------------------------------- 主流程

def distribute(total: str, docs: dict[str, str], dry: bool) -> int:
    """总表 → 个人表（切换前补差用）。

    测试期间同事可能还在总表里填，这时个人表是旧快照。
    正式切换前跑一次，把总表最新内容刷进各人的表，两边对齐后再关总表。
    """
    g_sheets = {s["sheet_name"]: s for s in tc.sheet_list(total)}
    print(f"{'填报人':<8}{'条数':>4}  {'新增':>4}{'修改':>4}{'删除':>4}   状态")
    print("-" * 52)
    touched = 0
    for name, fid in docs.items():
        g = g_sheets.get(name)
        if not g:
            print(f"{name:<8}   —   总表没有这张表，跳过")
            continue
        head_rows = tc.read_range(total, g["sheet_id"], 0, 0, 0, 20)
        head = [(c or "").strip() for c in (head_rows[0] if head_rows else [])]
        hmap = _header_map(head)
        if C_TEXT not in hmap:
            print(f"{name:<8}   —   表头不认识，跳过")
            continue
        rows = tc.read_range(total, g["sheet_id"], 1, 0, MAX_ROWS, len(head) - 1)
        rows = [list(r) + [""] * (len(head) - len(r)) for r in rows]
        rows = [r for r in rows if (r[hmap[C_TEXT]] or "").strip()]

        dst = None
        for s in tc.sheet_list(fid):
            hr = tc.read_range(fid, s["sheet_id"], 0, 0, 0, 20)
            cols = "".join(hr[0]) if hr else ""
            if C_TEXT in cols and "日期" in cols:
                dst = s
                break
        if not dst:
            print(f"{name:<8}   —   个人表里找不到填报表")
            continue

        try:
            d = write_into(fid, dst, head, hmap, rows, dry)
        except Exception as e:
            print(f"{name:<8}   —   写入失败（{e}）")
            continue
        flag = "预览" if dry else ("有变化" if (d["added"] or d["removed"] or d["changed"]) else "无变化")
        if d["added"] or d["removed"] or d["changed"]:
            touched += 1
        print(f"{name:<8}{d['new_n']:>4}  {len(d['added']):>4}{len(d['changed']):>4}"
              f"{len(d['removed']):>4}   {flag}")
        for k in d["added"]:
            print(f"          + {k[0]} {k[1][:30]}")
        for k in d["changed"]:
            print(f"          ~ {k[0]} {k[1][:30]}")
        for k in d["removed"]:
            print(f"          - {k[0]} {k[1][:30]}")
    print(f"\n{touched} 人需要同步{'（预览，未写入）' if dry else ''}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="汇总个人填报表到总表")
    ap.add_argument("--doc", help="总表文档 ID（默认取 config 里的 personal.total_doc）")
    ap.add_argument("--dry-run", action="store_true", help="只报差异，不写入")
    ap.add_argument("--distribute", action="store_true",
                    help="反向：把总表数据刷进各人个人表（切换前补差用）")
    args = ap.parse_args(argv)

    cfg = load_cfg()
    pc = cfg.get("personal") or {}
    docs: dict[str, str] = pc.get("docs") or {}
    total = args.doc or pc.get("total_doc") or (cfg.get("doc") or {}).get("file_id")
    if not total:
        print("[错误] 没有指定总表。用 --doc 传入，或在 config.json 的 personal.total_doc 里写死。")
        return 2
    if not docs:
        print("[错误] config.json 的 personal.docs 是空的，没有可汇总的个人表。")
        return 2

    if args.distribute:
        print(f"总表：{total}")
        print(f"方向：总表 → {len(docs)} 份个人表{'（预览）' if args.dry_run else ''}\n")
        return distribute(total, docs, args.dry_run)

    flds = merge.fill_fields((cfg.get("people") or {}).get("leader_column") or "李行长参加")
    print(f"总表：{total}")
    print(f"待汇总：{len(docs)} 份个人表\n")

    # 总表工作表索引
    g_sheets = {s["sheet_name"]: s for s in tc.sheet_list(total)}

    data: dict[str, dict] = {}
    problems: list[str] = []
    for name, fid in docs.items():
        try:
            info = read_person(fid, flds)
        except Exception as e:  # 网络或权限问题不该中断整批
            problems.append(f"{name}：读取失败（{e}）")
            continue
        if not info:
            problems.append(f"{name}：没找到填报表（表头可能被改坏）")
            continue
        if info["name"] != name:
            problems.append(f"{name}：表名是「{info['name']}」，与配置不一致，已按表名归类")
        data[info["name"]] = info

    if not data:
        print("[中止] 一份都没读成功，总表未做任何改动。")
        for p in problems:
            print("  ·", p)
        return 1

    # 逐人写总表
    print(f"{'填报人':<8}{'条数':>4}  {'新增':>4}{'修改':>4}{'删除':>4}   状态")
    print("-" * 52)
    snap: dict[str, list] = {}
    total_rows = 0
    for name in sorted(data):
        info = data[name]
        g = g_sheets.get(name)
        if not g:
            print(f"{name:<8}{len(info['rows']):>4}   {'':>12}   总表没有这张表，跳过")
            problems.append(f"{name}：总表里没有同名 Sheet")
            continue
        d = write_person(total, g, info, args.dry_run)
        total_rows += d["new_n"]
        flag = "预览" if args.dry_run else ("有变化" if (d["added"] or d["removed"] or d["changed"]) else "无变化")
        print(f"{name:<8}{d['new_n']:>4}  {len(d['added']):>4}{len(d['changed']):>4}"
              f"{len(d['removed']):>4}   {flag}")
        for k in d["added"]:
            print(f"          + {k[0]} {k[1][:30]}")
        for k in d["changed"]:
            print(f"          ~ {k[0]} {k[1][:30]}")
        for k in d["removed"]:
            print(f"          - {k[0]} {k[1][:30]}")
        snap[name] = info["rows"]

    # 谁没填
    print()
    empty = [n for n in g_sheets if n not in ("汇总", "填写说明")
             and not n.startswith("_") and n not in data]
    optional = set((cfg.get("people") or {}).get("optional") or ())
    for n in empty:
        if n in optional:
            print(f"  · 「{n}」选填，未填不催")
        else:
            print(f"  · 「{n}」还没交（个人表未配置或为 0 条）")

    # 撞会
    col = cfg.get("collision") or {}
    leaders = col.get("leaders") or ["李书记", "秦行长", "王行长", "孙行长", "范行长"]
    hits = find_collisions(data, leaders)
    if hits:
        print(f"\n撞会提示（同一天同一领导，共 {len(hits)} 处）：")
        for h in hits:
            print("  ⚠", h)

    # 快照
    if not args.dry_run:
        snapdir = ROOT / ((cfg.get("snapshot") or {}).get("dir") or "snapshots")
        snapdir.mkdir(parents=True, exist_ok=True)
        p = snapdir / f"collect_{datetime.now():%Y%m%d_%H%M%S}.json"
        p.write_text(json.dumps({
            "时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "总表": total,
            "数据": snap,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n快照：{p.relative_to(ROOT)}")

    if problems:
        print("\n需要处理：")
        for p in problems:
            print("  ·", p)

    print(f"\n合计 {total_rows} 条已{'预演' if args.dry_run else '写入'}总表")
    return 0


if __name__ == "__main__":
    sys.exit(main())
