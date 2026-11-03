# -*- coding: utf-8 -*-
"""腾讯文档读写层。

只做三件事：找 tencentdocs.py、发调用、拿结果。
不关心日程表业务，业务在 merge 里做。
"""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

# tencentdocs.py 带版本号，版本升级后路径会变，所以用 glob 找最新
def _patterns() -> list[str]:
    """候选安装路径。不写死用户名，换台电脑也能找到。"""
    rel = os.path.join("plugins", "cache", "workbuddy-builtin",
                       "tencent-docs-plugin", "*", "skills", "tencent-docs",
                       "tencentdocs.py")
    pats = [str(Path.home() / ".workbuddy" / rel)]
    for env in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            pats.append(os.path.join(base, "workbuddy", rel))
    return pats


class TencentDocError(RuntimeError):
    pass


def find_cli() -> Path:
    hits: list[str] = []
    pats = _patterns()
    for pat in pats:
        hits.extend(glob.glob(pat))
    if not hits:
        raise TencentDocError(
            "找不到 tencentdocs.py，请确认腾讯文档连接器已安装。\n"
            "搜索路径：" + " | ".join(pats)
        )
    hits.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return Path(hits[0])


def _run(args: list[str], timeout: int = 90) -> dict:
    cli = find_cli()
    cmd = [sys.executable, str(cli)] + args
    p = subprocess.run(
        cmd, cwd=str(cli.parent), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    out = (p.stdout or "").strip()
    if not out:
        raise TencentDocError(f"无输出（exit={p.returncode}）：{(p.stderr or '')[:300]}")
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        raise TencentDocError(f"返回不是 JSON：{out[:300]}")


def call(service: str, tool: str, args: dict, timeout: int = 90) -> dict:
    """调用一个 MCP 工具，返回已解析的业务结果（去掉 content 包装）。"""
    raw = _run(["tdoc_call", service, tool, json.dumps(args, ensure_ascii=False)], timeout)
    res = raw.get("result") or raw
    content = res.get("content")
    if not content:
        raise TencentDocError(f"{tool} 无 content：{json.dumps(raw, ensure_ascii=False)[:300]}")
    txt = content[0].get("text", "")
    try:
        payload = json.loads(txt)
    except json.JSONDecodeError:
        return {"_raw": txt}
    if isinstance(payload, dict) and payload.get("error"):
        # 不同接口的 error 形态不一，有的是空串
        raise TencentDocError(f"{tool} 失败：{payload['error']}")
    return payload


def ready() -> tuple[bool, str]:
    """检查连接器授权状态。tdoc_init 成功时直接输出纯文本 READY。"""
    cli = find_cli()
    p = subprocess.run(
        [sys.executable, str(cli), "tdoc_init"], cwd=str(cli.parent),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    if "READY" in out:
        return True, "READY"
    if "connector_disabled" in out:
        return False, "连接器未启用，请在左下角 + → 连接器 → 腾讯文档 中启用授权"
    return False, out[:200]


# ---------- 常用动作 ----------

def sheet_list(file_id: str) -> list[dict]:
    d = call("sheet-mcp", "get_sheet_info", {"file_id": file_id})
    return d.get("sheets") or []


def read_range(file_id: str, sheet_id: str, r1: int, c1: int, r2: int, c2: int) -> list[list[str]]:
    """读一块区域，返回二维字符串数组（0-based 闭区间）。"""
    d = call("sheet-mcp", "get_cell_data", {
        "file_id": file_id, "sheet_id": sheet_id,
        "start_row": r1, "start_col": c1, "end_row": r2, "end_col": c2,
        "return_csv": True,
    })
    csv_text = d.get("csv_data")
    if csv_text is None:
        # 结构化返回
        cells = d.get("cells") or []
        grid: dict[tuple[int, int], str] = {}
        mr = mc = 0
        for c in cells:
            r, col = int(c.get("row", 0)), int(c.get("col", 0))
            grid[(r, col)] = str(c.get("string_value") or c.get("value") or "")
            mr, mc = max(mr, r), max(mc, col)
        return [[grid.get((r, c), "") for c in range(c1, mc + 1)] for r in range(r1, mr + 1)]
    return _parse_csv(csv_text)


def _parse_csv(text: str) -> list[list[str]]:
    import csv
    import io
    rows = list(csv.reader(io.StringIO(text)))
    return [[("" if v is None else str(v)) for v in row] for row in rows]


def write_csv(file_id: str, sheet_id: str, r1: int, c1: int, rows: list[list[str]]) -> None:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for row in rows:
        w.writerow(["" if v is None else str(v) for v in row])
    call("sheet-mcp", "set_range_value_by_csv", {
        "file_id": file_id, "sheet_id": sheet_id,
        "start_row": r1, "start_col": c1, "csv_data": buf.getvalue(),
    }, timeout=120)


def write_cell(file_id: str, sheet_id: str, row: int, col: int, text: str) -> None:
    """单格写入，支持换行（CSV 模式做不到）。"""
    call("sheet-mcp", "set_range_value", {
        "file_id": file_id, "sheet_id": sheet_id,
        "values": [{"row": row, "col": col, "value_type": "STRING", "string_value": text}],
    })


def write_cells(file_id: str, sheet_id: str, cells: list[tuple[int, int, str]]) -> None:
    """批量写多格，一次调用。cells 为 [(row, col, text)]，0-based。

    含换行的内容必须走这条路——CSV 模式下换行会把一行拆成两行。
    """
    if not cells:
        return
    call("sheet-mcp", "set_range_value", {
        "file_id": file_id, "sheet_id": sheet_id,
        "values": [{"row": r, "col": c, "value_type": "STRING", "string_value": v}
                   for r, c, v in cells],
    }, timeout=120)


def sheet_size(file_id: str, sheet_id: str) -> tuple[int, int]:
    """返回 (行数, 列数)，取不到就给保守值。"""
    for s in sheet_list(file_id):
        if s["sheet_id"] == sheet_id:
            r = int(s.get("row_count") or 0)
            c = int(s.get("column_count") or s.get("col_count") or 0)
            return (r or 200, c or 20)
    return (200, 20)


def clear_cells(file_id: str, sheet_id: str, r1: int = 0, c1: int = 0,
                rows: int | None = None, cols: int | None = None) -> None:
    """只清内容，保留格式（表头底色、列宽这些不会被破坏）。"""
    max_r, max_c = sheet_size(file_id, sheet_id)
    r2 = min(r1 + (rows or max_r), max_r) - 1
    c2 = min(c1 + (cols or max_c), max_c) - 1
    call("sheet-mcp", "clear_range_cells", {
        "file_id": file_id, "sheet_id": sheet_id,
        "start_row": r1, "start_col": c1, "end_row": r2, "end_col": c2,
    }, timeout=120)


def clear(file_id: str, sheet_id: str, rows: int | None = None, cols: int | None = None) -> None:
    """清空整表内容与样式。范围自动收敛到子表真实边界，避免越界报错。"""
    max_r, max_c = sheet_size(file_id, sheet_id)
    r = min(rows or max_r, max_r)
    c = min(cols or max_c, max_c)
    call("sheet-mcp", "clear_range_all", {
        "file_id": file_id, "sheet_id": sheet_id,
        "start_row": 0, "start_col": 0, "end_row": r - 1, "end_col": c - 1,
    }, timeout=120)


def protect_whole(file_id: str, sheet_id: str) -> str:
    d = call("sheet-mcp", "add_protect_range", {
        "file_id": file_id, "sheet_id": sheet_id, "whole_sheet": True,
    })
    return d.get("protect_range_id") or ""


def dropdown(file_id: str, sheet_id: str, col: int, options: list[str],
             ignore_rows: int = 1, bg: dict | None = None) -> None:
    """给整列加下拉（列模式，新写入的行自动继承）。"""
    opts = []
    for o in options:
        item = {"id": o, "text": o}
        if bg and o in bg:
            item["bg_color"] = bg[o]
            item["text_color"] = "#333333"
        opts.append(item)
    call("sheet-mcp", "set_data_validation", {
        "file_id": file_id, "sheet_id": sheet_id,
        "col_indexes": [{"start": col, "end": col}],
        "type": "LIST",
        "select_options": opts,
        "ignore_rows": ignore_rows,
    })
