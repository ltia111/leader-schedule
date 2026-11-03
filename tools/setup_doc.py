# -*- coding: utf-8 -*-
"""初始化一份"按人分 Sheet"的腾讯文档填报表格。

用法：
    python tools/setup_doc.py <file_id> [--people 张三,李四,王五] [--sample]

做四件事：
    1. 建汇总 Sheet + 每人一张填报 Sheet（已存在则复用）
    2. 写表头、设列宽、冻结首行、配下拉
    3. 每人 Sheet 加整表保护（创建者可编辑，其他协作人只读）
    4. 汇总 Sheet 加整表保护（只有你能写，程序写入）
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sched import protect
from sched import tcloud as tc  # noqa: E402


def _leader_col() -> str:
    """「领导是否参加」列名跟 config 保持一致，换单位不用改代码。"""
    import json
    try:
        p = Path(__file__).resolve().parent.parent / "config.json"
        c = json.loads(p.read_text(encoding="utf-8"))
        return c.get("people", {}).get("leader_column") or "李行长参加"
    except Exception:  # noqa: BLE001
        return "李行长参加"


# 填报 Sheet 列定义： (表头, 像素宽)
FILL_COLS = [
    ("日期", 88), ("时间", 78), ("事项", 200), ("地点", 140),
    ("参会人员", 240), ("材料准备", 140), (f"{_leader_col()}(留空自动)", 118),
    ("待定", 68), ("备注", 100),
]
# 汇总 Sheet 列定义
SUM_COLS = [
    ("序号", 46), ("●", 28), ("事项", 177), ("时间", 151), ("地点", 130),
    ("参会人员", 247), ("材料准备", 97), ("备注", 113), ("填报人", 90),
]
HEAD_BG = "FF294A93"      # 深蓝，跟 Excel 表头 header_bg 保持一致
HEAD_FG = "FFFFFFFF"
YESNO = ["是", "否"]
COL_LI = 6      # 李行长参加
COL_TBD = 7     # 待定


def ensure_sheet(file_id: str, name: str) -> str:
    for s in tc.sheet_list(file_id):
        if s["sheet_name"] == name:
            return s["sheet_id"]
    d = tc.call("sheet-mcp", "add_sheet", {"file_id": file_id, "name": name, "append_index": True})
    return d["sheet_id"]


def style_header(file_id: str, sheet_id: str, ncols: int) -> None:
    tc.call("sheet-mcp", "set_cell_style", {
        "file_id": file_id, "sheet_id": sheet_id,
        "start_row": 0, "end_row": 0, "start_col": 0, "end_col": ncols - 1,
        "bg_color": HEAD_BG, "font_color": HEAD_FG,
        "bold": True, "font_size": 11,
        "horizontal_align": "center", "vertical_align": "center", "wrap_text": True,
    })


def style_body(file_id: str, sheet_id: str, ncols: int, nrows: int = 60) -> None:
    tc.call("sheet-mcp", "set_cell_style", {
        "file_id": file_id, "sheet_id": sheet_id,
        "start_row": 1, "end_row": nrows, "start_col": 0, "end_col": ncols - 1,
        "bold": False, "font_size": 10,
        "horizontal_align": "left", "vertical_align": "center", "wrap_text": True,
    })


def set_widths(file_id: str, sheet_id: str, cols: list[tuple[str, int]]) -> None:
    tc.call("sheet-mcp", "set_dimension_size", {
        "file_id": file_id, "sheet_id": sheet_id,
        "dimensions": [{"dimension_type": "col", "index": i, "size": w}
                       for i, (_, w) in enumerate(cols)],
    })


def setup_fill_sheet(file_id: str, sheet_id: str, sample: bool = False) -> None:
    tc.write_csv(file_id, sheet_id, 0, 0, [[h for h, _ in FILL_COLS]])
    set_widths(file_id, sheet_id, FILL_COLS)
    style_header(file_id, sheet_id, len(FILL_COLS))
    style_body(file_id, sheet_id, len(FILL_COLS))
    tc.call("sheet-mcp", "set_freeze", {"file_id": file_id, "sheet_id": sheet_id,
                                        "row_count": 1, "col_count": 0})
    # 两列下拉：是/否
    for col in (COL_LI, COL_TBD):
        tc.dropdown(file_id, sheet_id, col, YESNO, ignore_rows=1)
    # 行高：给足两行文字的空间
    tc.call("sheet-mcp", "set_dimension_size", {
        "file_id": file_id, "sheet_id": sheet_id,
        "dimensions": [{"dimension_type": "row", "index": 0, "size": 32},
                       {"dimension_type": "row", "start_index": 1, "end_index": 60, "size": 40}],
    })
    if sample:
        _write_sample(file_id, sheet_id)


def _write_sample(file_id: str, sheet_id: str) -> None:
    """两行示例，参会人员含换行所以逐格写。"""
    rows = [
        ["11-05", "14:00", "拜访江苏国信集团", "江苏国信集团",
         "李书记、秦行长\n公司业务部、金融市场部、战略客户部", "战略客户部准备材料", "是", "否", "示例行，请删除"],
        ["11-06", "上午", "反洗钱工作专题会", "16楼多功能厅",
         "秦行长\n合规部、各支行", "", "否", "是", "示例行，请删除"],
    ]
    for i, row in enumerate(rows, start=1):
        for c, val in enumerate(row):
            tc.write_cell(file_id, sheet_id, i, c, val)
    # 示例行弱化显示，跟真数据区分
    tc.call("sheet-mcp", "set_cell_style", {
        "file_id": file_id, "sheet_id": sheet_id,
        "start_row": 1, "end_row": len(rows), "start_col": 0, "end_col": len(FILL_COLS) - 1,
        "font_color": "FF8C8C8C", "italic": True,
    })


def setup_sum_sheet(file_id: str, sheet_id: str) -> None:
    tc.write_csv(file_id, sheet_id, 0, 0, [[h for h, _ in SUM_COLS]])
    set_widths(file_id, sheet_id, SUM_COLS)
    style_header(file_id, sheet_id, len(SUM_COLS))
    style_body(file_id, sheet_id, len(SUM_COLS))
    tc.call("sheet-mcp", "set_freeze", {"file_id": file_id, "sheet_id": sheet_id,
                                        "row_count": 1, "col_count": 0})
    # 汇总表写好提示语，免得点进来一片空白
    tc.call("sheet-mcp", "set_cell_value", {
        "file_id": file_id, "sheet_id": sheet_id, "row": 1, "col": 2,
        "value_type": "STRING",
        "string_value": "本表由程序自动生成，请勿手工编辑。各填报人的内容汇总在此处。",
    })


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    file_id = sys.argv[1]
    people: list[str] = []
    for i, a in enumerate(sys.argv):
        if a == "--people" and i + 1 < len(sys.argv):
            people = [x.strip() for x in sys.argv[i + 1].split(",") if x.strip()]
    sample = "--sample" in sys.argv

    ok, msg = tc.ready()
    print(f"连接器状态：{msg}")
    if not ok:
        return 1

    sum_id = ensure_sheet(file_id, "汇总")
    setup_sum_sheet(file_id, sum_id)
    print(f"汇总表就绪  {sum_id}")

    created = []
    for idx, name in enumerate(people, 1):
        sid = ensure_sheet(file_id, name)
        setup_fill_sheet(file_id, sid, sample=sample and idx == 1)
        created.append((name, sid))
        print(f"填报表就绪  {name}  {sid}")

    # 保护分两种，千万别搞反：
    #   填报表 → 只锁表头那一行。整表锁会让保护范围盖过文档权限，
    #            表现就是"明明分享了，同事还是改不了字"。
    #   汇总表 → 整表锁。只有程序会写，同事不该动。
    st = protect.ensure(file_id, sum_name="汇总")
    print(f"填报表表头锁：新加 {st['added']} 张")

    exist = protect.ranges_of(file_id, sum_id)
    if exist:
        print(f"保护  汇总  -> 已有 {len(exist)} 个范围，跳过")
    else:
        pid = tc.protect_whole(file_id, sum_id)
        print(f"保护  汇总  -> {pid}")

    print("\n完成。剩余一步只能手动：进文档把每位同事设为可编辑（接口不支持指定成员）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
