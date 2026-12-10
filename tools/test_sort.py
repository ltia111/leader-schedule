# -*- coding: utf-8 -*-
"""当日排序回归测试（2026-12-10 定的新规则）。

规则：
    ① 全天事项：参加人员含李智书记 → 放当天所有事项**第一个**；
                 其他人 → 放当天**已确定事项之后**（待定仍在它后面）。
    ② 按半天分段；上午／下午／晚上段内，李书记参加的排该段**最前**，
       其余按原来的时间顺序（钟点在前、笼统时段垫后）。

跑法：
    python tools/test_sort.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sched.core import Item, parse_time, sort_items        # noqa: E402

SORT_CFG = {"allday": 0, "morning": 540, "afternoon": 840,
            "evening": 1140, "no_date": 999999, "top_keywords": []}


def mk(seq, text, time_raw, people="", li=False):
    it = Item(seq=seq, li=li, text=text, time_raw=time_raw, place="16楼",
              people=people, material="", remark="")
    it.info = parse_time(time_raw, SORT_CFG)
    return it


def show(items):
    return [f"{it.text}({it.time_raw}{'·●' if it.with_secretary else ''})"
            for it in items]


def check(name, items, expect_texts):
    got = [it.text for it in sort_items(items)]
    ok = got == expect_texts
    print(f"[{'通过' if ok else '失败'}] {name}")
    if not ok:
        print(f"        期望 {expect_texts}")
        print(f"        实际 {got}")
    return ok


def main() -> int:
    cases = []

    # ① 全天（无李书记）排当天已确定事项之后，待定之前
    cases.append(check(
        "全天（无李书记）→ 已确定之后、待定之前",
        [
            mk(1, "全天例会", "12月11日（周五） 全天", "秦正云副行长"),
            mk(2, "上午拜访", "12月11日（周五） 上午", "范力副行长"),
            mk(3, "下午座谈", "12月11日（周五） 15:00", "王怀军副行长"),
            mk(4, "待定事项", "12月11日（周五） 时间待定", "孙辉副行长"),
        ],
        ["上午拜访", "下午座谈", "全天例会", "待定事项"],
    ))

    # ② 全天含李书记 → 当天第一条（连待定也排它后面）
    cases.append(check(
        "全天（含李书记）→ 当天第一条",
        [
            mk(1, "上午拜访", "12月11日（周五） 上午", "范力副行长"),
            mk(2, "李书记全天会", "12月11日（周五） 全天", "李智书记"),
            mk(3, "待定事项", "12月11日（周五） 时间待定", "孙辉副行长"),
        ],
        ["李书记全天会", "上午拜访", "待定事项"],
    ))

    # ③ ● 勾了也算李书记参加（people 没写名字）
    cases.append(check(
        "全天 + ● 勾选 → 当天第一条",
        [
            mk(1, "上午拜访", "12月11日（周五） 上午", "范力副行长"),
            mk(2, "总行经营形势分析会", "12月11日（周五） 全天",
               "各部室负责人", li=True),
        ],
        ["总行经营形势分析会", "上午拜访"],
    ))

    # ④ 上午段内：李书记优先，其余按钟点
    cases.append(check(
        "上午段内李书记优先",
        [
            mk(1, "9:00 贷审会", "12月11日（周五） 9:00", "范力副行长"),
            mk(2, "11:00 李书记听汇报", "12月11日（周五） 11:00", "李智书记"),
            mk(3, "8:30 视频会", "12月11日（周五） 8:30", "秦正云副行长"),
        ],
        ["11:00 李书记听汇报", "8:30 视频会", "9:00 贷审会"],
    ))

    # ⑤ 下午段内：李书记优先，且笼统的「下午」仍垫段尾
    cases.append(check(
        "下午段内李书记优先 + 笼统垫尾",
        [
            mk(1, "13:30 经营分析会", "12月11日（周五） 13:30", "王怀军副行长"),
            mk(2, "15:00 李书记调研", "12月11日（周五） 15:00", "李智书记"),
            mk(3, "下午 拜访客户", "12月11日（周五） 下午", "秦正云副行长"),
        ],
        ["15:00 李书记调研", "13:30 经营分析会", "下午 拜访客户"],
    ))

    # ⑥ 上午的李书记事项不会跑到下午去（分段优先于李书记优先）
    cases.append(check(
        "分段优先：上午的李书记事项仍在上半天",
        [
            mk(1, "下午 李书记座谈", "12月11日（周五） 下午", "李智书记"),
            mk(2, "9:00 贷审会", "12月11日（周五） 9:00", "范力副行长"),
        ],
        ["9:00 贷审会", "下午 李书记座谈"],
    ))

    # ⑦ 跨天不受影响
    cases.append(check(
        "跨天：按日期先后",
        [
            mk(1, "12-12 李书记全天", "12月12日（周六） 全天", "李智书记"),
            mk(2, "12-11 上午会", "12月11日（周五） 上午", "范力副行长"),
        ],
        ["12-11 上午会", "12-12 李书记全天"],
    ))

    total, passed = len(cases), sum(1 for c in cases if c)
    print(f"\n{passed}/{total} 通过")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
