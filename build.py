# -*- coding: utf-8 -*-
"""日程表生成器 —— 命令行入口。

用法：
    python build.py                    # 自动找最新的登记表，对比昨天，出三份表
    python build.py --source xxx.xlsx  # 指定源文件
    python build.py --check            # 只体检，不出表
    python build.py --baseline 2026-11-01   # 指定对比基线（默认取同周最近一份快照）
    python build.py --no-snapshot      # 不读也不写快照（纯排版，不标新增）
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

import openpyxl

from sched import protect
from sched.core import (check_li, format_people, read_items, sort_items,
                        validate, week_dates, week_label, week_span)
from sched.render import build
from sched.snapshot import (apply_diff, compare, latest_baseline, save_snapshot,
                            snapshot_dir)

ROOT = Path(__file__).resolve().parent


def modes_of(cfg: dict) -> list:
    """三份输出的 (内部标识, 文件名后缀)。第三份的叫法可配，默认「领导版」。"""
    leader = cfg.get("outputs", {}).get("leader_label", "领导版")
    return [("登记表", "-登记表"), ("打印版", "-打印版"), (leader, f"-{leader}")]


def load_cfg() -> dict:
    with open(ROOT / "config.json", encoding="utf-8") as f:
        return json.load(f)


def week_tag(items, year: int | None = None) -> str:
    """文件名用的周区间，固定周一至周日，一周内不随事项增减而变。"""
    span = week_span(items, year)
    if not span:
        return "未识别日期"
    a, b = span
    y = year or date.today().year
    return f"{y}{a[0]:02d}{a[1]:02d}-{y}{b[0]:02d}{b[1]:02d}"


def resolve_source(cfg: dict, explicit: str | None) -> Path:
    """确定源文件：优先命令行，其次目录里最新的登记表，最后用配置里的固定路径。"""
    if explicit:
        return Path(explicit)
    p = cfg["paths"]
    folder = p.get("source_dir")
    pattern = p.get("source_pattern", "*登记表.xlsx")
    if folder and Path(folder).is_dir():
        hits = [f for f in Path(folder).glob(pattern)
                if "模板" not in f.name and not f.name.startswith("~$")]
        if hits:
            return max(hits, key=lambda f: f.stat().st_mtime)
    return Path(p["source"])


def subtitle_of(items, year: int | None = None) -> str:
    """按整周生成副标题，如（11.2-11.8）。"""
    return week_label(items, year)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成班子成员日程表三份版本")
    ap.add_argument("--source", help="登记表路径")
    ap.add_argument("--doc", help="腾讯文档 file_id，从在线填报表格读取（代替 --source）")
    ap.add_argument("--check", action="store_true", help="只体检不生成")
    ap.add_argument("--no-backup", action="store_true", help="不备份源文件")
    ap.add_argument("--baseline", help="指定对比基线日期，如 2026-11-01")
    ap.add_argument("--no-snapshot", action="store_true", help="不读写快照，不标新增")
    ap.add_argument("--out", help="输出目录（默认用配置里的 output）")
    args = ap.parse_args()

    cfg = load_cfg()
    year = int(cfg.get("year") or date.today().year)
    ppl_cfg = cfg.get("people", {})
    leader_label = cfg.get("outputs", {}).get("leader_label", "领导版")
    leader_col = ppl_cfg.get("leader_column") or "李行长参加"
    li_keys = ppl_cfg.get("leader_keys") or None
    default_title = cfg.get("doc", {}).get("title") or "班子成员日程表"

    doc_id = args.doc or cfg.get("doc", {}).get("file_id") or ""

    if doc_id and not args.source:
        from sched import merge
        print(f"读取在线填报表格：{doc_id}")
        ok, msg = merge.tc.ready()
        if not ok:
            print(f"[错误] 腾讯文档连接器不可用：{msg}")
            return 2
        items, warns, stats = merge.read_doc(
            doc_id, year=year,
            sum_name=cfg.get("doc", {}).get("sum_sheet", "汇总"),
            leader_col=leader_col, li_keys=li_keys)
        fills = [s for s in stats if s.get("valid")]
        skips = [s for s in stats if not s.get("valid")]
        for s in fills:
            print(f"  {s['sheet']}：{s['count']} 条")
        if skips:
            print(f"  （另有 {len(skips)} 张非填报表未读取："
                  f"{'、'.join(s['sheet'] for s in skips)}）")
        for w in warns:
            print(f"  [提醒] {w}")
        if not items:
            if not fills:
                print("[错误] 文档里没找到任何填报表（表头需含 日期、时间、事项 三列）")
            else:
                print("[错误] 填报表都是空的，没有可生成的内容")
            return 2
        note = cfg.get("doc", {}).get("note", "")
        meta = {"title": default_title, "subtitle": subtitle_of(items, year)}
        src = None
        items = sort_items(items)
        tag = week_tag(items, year)
        print(f"\n合计：{len(items)} 条，其中 ● {leader_label}参加 "
              f"{sum(1 for i in items if i.li)} 条")
        print(f"日期：{week_dates(items, year)}")
        # 把 ● 的判定依据列出来，方便一眼核对
        lis = [it for it in items if it.li]
        if lis:
            print("\n● 判定明细（留空按参会人员自动判断）：")
            for it in lis:
                why = getattr(it, "li_why", "") or "—"
                print(f"  · {it.text[:28]:30s} ← {why}")
        # 汇总 Sheet 同步一份，你在网页上看到的就是最终顺序
        try:
            ids = {s["sheet_name"]: s["sheet_id"] for s in merge.tc.sheet_list(doc_id)}
            sum_name = cfg.get("doc", {}).get("sum_sheet", "汇总")
            if sum_name in ids:
                merge.write_sum(doc_id, ids[sum_name], items)
                print(f"汇总 Sheet 已同步（{len(items)} 行）")
        except Exception as e:  # noqa: BLE001
            print(f"  [提醒] 汇总 Sheet 同步失败：{e}")

        # 填报表补表头锁：人员变动后新增的 Sheet 会自动补上，幂等
        pc = cfg.get("protect", {})
        if pc.get("enabled", True):
            try:
                print("\n保护范围检查：")
                pst = protect.ensure(
                    doc_id,
                    sum_name=pc.get("sum_sheet",
                                    cfg.get("doc", {}).get("sum_sheet", "汇总")),
                    rows=pc.get("rows", 1), cols=pc.get("cols", 20))
                if pst["added"]:
                    print(f"  → 已给 {pst['added']} 张填报表补上表头锁")
                else:
                    print("  → 填报表都已加锁，无需变动")
            except Exception as e:  # noqa: BLE001
                print(f"  [提醒] 保护范围检查失败（不影响出表）：{e}")
        audit_problems = merge.audit(items, [s["sheet"] for s in stats if s.get("valid")])
        if audit_problems:
            print("\n[填报提醒]")
            for p in audit_problems:
                print("  -", p)
    else:
        src = resolve_source(cfg, args.source)
        if not src.exists():
            print(f"[错误] 找不到源文件：{src}")
            return 2

        wb = openpyxl.load_workbook(src)
        ws = wb["日程表"] if "日程表" in wb.sheetnames else wb.active
        items, note, meta = read_items(ws, cfg)
        items = sort_items(items)
        tag = week_tag(items, year)
        # 副标题统一按整周，不用原表里可能写错的区间
        meta["subtitle"] = subtitle_of(items, year)
        meta["title"] = meta.get("title") or default_title

        print(f"读取：{src.name}")
        print(f"事项：{len(items)} 条，其中 ● {leader_label}参加 "
              f"{sum(1 for i in items if i.li)} 条")
        print(f"日期：{week_dates(items, year)}")

    # ---------- 参会人员排版：行领导独立首行，其余部门逐行 ----------
    if ppl_cfg.get("format", True):
        extra = tuple(ppl_cfg.get("extra_leaders", []))
        fixed = 0
        for it in items:
            new = format_people(it.people, extra)
            if new != (it.people or ""):
                it.people = new
                fixed += 1
        if fixed:
            print(f"参会人员排版：整理 {fixed} 条（领导独立成首行）")

    # ---------- 与基线对比，识别新增 ----------
    snap_cfg = cfg.get("snapshot", {})
    snap_on = snap_cfg.get("enabled", True) and not args.no_snapshot
    sdir = snapshot_dir(ROOT, snap_cfg.get("dir", "snapshots"))
    today = date.today()
    diff = None

    if snap_on and tag != "未识别日期":
        base, base_path = latest_baseline(sdir, today, tag, args.baseline)
        if base is None:
            if args.baseline:
                print(f"\n[对比] 找不到 {args.baseline} 的快照，本次不标新增")
            else:
                print(f"\n[对比] 本周首次生成（无历史快照），全部作为基线，不标新增")
            manual = sum(1 for i in items if i.status == "new")
            if manual:
                print(f"       源表里手工标蓝的 {manual} 条暂按原样保留")
        else:
            mark_mod = snap_cfg.get("mark_modified", True)
            diff = compare(base["items"], items,
                           threshold=snap_cfg.get("similarity", 0.75),
                           baseline_date=base.get("date", base_path.stem))
            apply_diff(items, diff, mark_modified=mark_mod)
            print()
            print(diff.report(items, mark_modified=mark_mod))

    problems = validate(items, note, year)
    if problems:
        print("\n[体检未通过]")
        for p in problems:
            print("  -", p)
        if args.check:
            return 1
        print("\n仍生成，但请核对以上问题。")
    else:
        print("\n体检：通过")

    if args.check:
        return 0 if not problems else 1

    out_dir = Path(args.out) if args.out else ROOT / cfg["paths"]["output_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)

    # 只有用本地源文件时才备份；云文档模式下 src 为 None，源数据在线上
    if not args.no_backup and src is not None:
        bdir = ROOT / cfg["paths"]["backup_dir"]
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = bdir / f"登记表_{stamp}.xlsx"
        shutil.copy2(src, dst)
        print(f"备份：{dst.name}")

    produced = []
    locked = []
    for mode, suffix in modes_of(cfg):
        wb_out = build(items, note, meta, mode, cfg)
        name = f"{default_title}（{tag}）{suffix}.xlsx"
        path = out_dir / name
        try:
            wb_out.save(path)
        except PermissionError:
            locked.append(name)
            print(f"写入失败（文件正被占用）：{name}")
            continue
        produced.append(path)
        print(f"生成：{name}")

    if locked:
        print("\n[错误] 下面这些文件正被 Excel/WPS 打开，无法写入：")
        for n in locked:
            print("  -", n)
        print("       请先关掉它们，再重新运行一次。")
        if not produced:
            return 3

    li_items = [it for it in items if it.li]
    li_problems = check_li(items, li_items, leader_label)
    if li_problems:
        print(f"\n[{leader_label}版自检]")
        for p in li_problems:
            print("  -", p)

    # ---------- 存快照 + 归档当天最终版 ----------
    if snap_on and tag != "未识别日期":
        rep = diff.report(items, mark_modified=snap_cfg.get("mark_modified", True)) if diff else (
            "本周首次生成，全部作为基线，未标新增。")
        src_label = src.name if src else f"腾讯文档 {doc_id}"
        rep = f"生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}\n源文件：{src_label}\n\n" + rep
        sp = save_snapshot(sdir, today, tag, src_label, items, report=rep)
        print(f"\n快照：{sp.name}（{len(items)} 条）")
        if snap_cfg.get("archive_output", True):
            adir = sdir / today.isoformat()
            adir.mkdir(parents=True, exist_ok=True)
            for f in produced:
                shutil.copy2(f, adir / f.name)
            print(f"当天最终版归档：{adir}")

    if locked and produced:
        print(f"\n完成 {len(produced)} 个，另有 {len(locked)} 个因文件被占用未写入。")
    else:
        print(f"\n完成，共 {len(produced)} 个文件，输出目录：{out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
