#!/usr/bin/env python
"""批量生成个人填报表（方案 V2.1 · 分片填报）。

从总表复制出每人一份独立文档，每份只留他自己的表和填写说明，
表头加锁，权限设为「获得链接的人可编辑」。链接永久不变，长期复用。

用法：
    python tools/setup_personal.py --dry-run      # 只看会做什么
    python tools/setup_personal.py                # 补齐缺的人（已有的跳过）
    python tools/setup_personal.py --rebuild      # 全部重做（换周或数据要重刷时）
    python tools/setup_personal.py --names 李敏,马爽

做完会把结果写回 config.json 的 personal.docs，并打印「人名 → 文档名 → 链接」对照表。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sched import tcloud as tc  # noqa: E402

SKIP_SHEETS = {"汇总", "填写说明"}
NOTE_SHEET = "填写说明"
HDR_COLS = 8          # 表头保护到第 9 列（0..8）


def _deep_update(base: dict, patch: dict) -> None:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = v


def load_cfg() -> dict:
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


def save_docs(docs: dict[str, str]) -> None:
    """只改 personal.docs，其余原样保留。"""
    p = ROOT / "config.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.setdefault("personal", {})["docs"] = docs
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def tag_of(title: str) -> str:
    m = re.search(r"[（(]\s*(\d{8}-\d{8})\s*[）)]", title or "")
    return m.group(1) if m else ""


def people_of(total: str) -> list[str]:
    """总表里哪些 Sheet 是填报表——认表头，不认名字。"""
    out = []
    for s in tc.sheet_list(total):
        nm = s["sheet_name"]
        if nm in SKIP_SHEETS or nm.startswith("_"):
            continue
        head = tc.read_range(total, s["sheet_id"], 0, 0, 0, 20)
        cols = "".join(head[0]) if head else ""
        if "事项" in cols and "日期" in cols:
            out.append(nm)
    return out


def polish_note(fid: str) -> None:
    """个人表里「填写说明」两句话要改：单人场景不该再提「底部找名字」之外的表。"""
    for s in tc.sheet_list(fid):
        if s["sheet_name"] != NOTE_SHEET:
            continue
        sid = s["sheet_id"]
        rows = tc.read_range(fid, sid, 0, 0, 26, 1)
        for i, r in enumerate(rows):
            text = (r[0] or "").strip() if r else ""
            if text.startswith("在底部找到写着你名字的那张表"):
                tc.write_cell(fid, sid, i, 0,
                              "在底部切换到写着你名字的那张表，从第 2 行开始填，一条事项一行。"
                              "表头已锁定，改不动，不用担心误删。")
            elif text.startswith("2. 没有事项的同事"):
                tc.write_cell(fid, sid, i, 0, "2. 本周没有事项，整张表空着就行，不用填“无”。")
        return


def build_one(total: str, name: str, title: str, dry: bool) -> dict:
    """复制 → 删多余表 → 锁表头 → 改说明 → 设权限。返回 {file_id,url,rows}。"""
    if dry:
        return {"file_id": "(预览)", "url": "(预览)", "rows": -1}

    r = tc.call("tencent-docs", "manage.copy_file", {"file_id": total, "title": title})
    fid = r.get("id") or r.get("file_id")
    if not fid:
        raise RuntimeError(f"复制失败：{r}")

    keep = {name, NOTE_SHEET}
    for s in tc.sheet_list(fid):
        if s["sheet_name"] not in keep:
            tc.call("sheet-mcp", "delete_sheet", {"file_id": fid, "sheet_id": s["sheet_id"]})

    rows = -1
    for s in tc.sheet_list(fid):
        if s["sheet_name"] != name:
            continue
        body = tc.read_range(fid, s["sheet_id"], 1, 0, 300, HDR_COLS)
        rows = sum(1 for x in body if (x[2] or "").strip())
        tc.call("sheet-mcp", "add_protect_range", {
            "file_id": fid, "sheet_id": s["sheet_id"],
            "range": {"start_row": 0, "start_col": 0, "end_row": 0, "end_col": HDR_COLS},
        })

    polish_note(fid)
    tc.call("tencent-docs", "manage.set_privilege", {"file_id": fid, "policy": 3})
    return {"file_id": fid, "url": r.get("url") or "", "rows": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="批量生成个人填报表")
    ap.add_argument("--doc", help="总表文档 ID（默认 config.personal.total_doc）")
    ap.add_argument("--names", help="只做这几个人，逗号分隔")
    ap.add_argument("--rebuild", action="store_true", help="已存在的也重做")
    ap.add_argument("--dry-run", action="store_true", help="只看计划，不动文档")
    args = ap.parse_args(argv)

    cfg = load_cfg()
    pc = cfg.get("personal") or {}
    total = args.doc or pc.get("total_doc") or (cfg.get("doc") or {}).get("file_id")
    if not total:
        print("[错误] 没有总表 ID，用 --doc 传入或在 config.json 的 personal.total_doc 写死。")
        return 2

    info = tc.call("tencent-docs", "manage.query_file_info", {"file_id": total})
    tag = tag_of(info.get("title", ""))
    if not tag:
        print("[错误] 总表标题里读不出周区间，请确认标题形如「…（20261109-20261115）」。")
        return 2

    people = people_of(total)
    if args.names:
        want = {x.strip() for x in args.names.split(",") if x.strip()}
        people = [p for p in people if p in want]

    docs: dict[str, str] = dict(pc.get("docs") or {})
    print(f"总表：{total}")
    print(f"周区间：{tag}")
    print(f"待处理：{len(people)} 人{'（预览）' if args.dry_run else ''}\n")

    results = []
    for name in people:
        title = f"{name}的日程填报表（{tag}）"
        if docs.get(name) and not args.rebuild:
            print(f"  {name:<6} 已存在，跳过")
            results.append({"name": name, "file_id": docs[name], "url": "", "rows": -2})
            continue
        try:
            r = build_one(total, name, title, args.dry_run)
        except Exception as e:
            print(f"  {name:<6} 【失败】{e}")
            results.append({"name": name, "file_id": "", "url": "", "rows": -3, "err": str(e)})
            continue
        if not args.dry_run:
            docs[name] = r["file_id"]
        print(f"  {name:<6} 完成  数据 {r['rows']} 条")
        results.append({"name": name, **r})

    if not args.dry_run and docs != (pc.get("docs") or {}):
        save_docs(docs)
        print("\n已写入 config.json 的 personal.docs")

    # 对照表
    print("\n" + "=" * 78)
    print(f"{'填报人':<8}{'文档名':<34}链接")
    print("-" * 78)
    for r in results:
        name = r["name"]
        title = f"{name}的日程填报表（{tag}）"
        link = r.get("url") or "（已存在，见 config.json）"
        print(f"{name:<8}{title:<34}{link}")

    ok = sum(1 for r in results if r.get("rows", -1) >= 0)
    print("-" * 78)
    print(f"新建成功 {ok} 份，共 {len(results)} 人")
    return 0


if __name__ == "__main__":
    sys.exit(main())
