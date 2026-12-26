# -*- coding: utf-8 -*-
"""邮件版回归测试（2026-12-13 / 12-14 / 12-20 三处修正）。

① 段内排序：同一人同一时段，写了钟点的排前面，只写「上午/下午」的垫后；
② 名单：全体班子成员只展开四位（李智、秦正云、范力、王怀军），不含孙辉；
③ 简称别名：「范行长」「李书记」要能认出，参与部门里也要把它删干净。

跑法：
    python tools/test_bulletin.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sched import bulletin                         # noqa: E402
from sched.core import Item, parse_time           # noqa: E402

SORT_CFG = {"allday": 0, "morning": 540, "afternoon": 840,
            "evening": 1140, "no_date": 999999, "top_keywords": []}


def mk(seq, text, time_raw, people="", li=False):
    it = Item(seq=seq, li=li, text=text, time_raw=time_raw, place="16楼",
              people=people, material="", remark="")
    it.info = parse_time(time_raw, SORT_CFG)
    return it


def check(name, ok, got=None, want=None):
    print(f"[{'通过' if ok else '失败'}] {name}")
    if not ok:
        if want is not None:
            print(f"        期望 {want}")
        if got is not None:
            print(f"        实际 {got}")
    return ok


def main() -> int:
    cases = []

    # ① 段内排序：9:00 的行办会排只在「上午」的周例会前
    items = [
        mk(1, "零售板块部门周例会", "12月14日（周一） 上午", "王怀军副行长"),
        mk(2, "分行行办会、党委会", "12月14日（周一） 9:00", "全体班子成员"),
    ]
    lines = [ln for ln in bulletin.build_lines(items)
             if ln.leader == "王怀军副行长" and ln.slot == "上午"]
    got = [ln.text for ln in lines]
    cases.append(check("段内排序：钟点事项排笼统「上午」之前",
                       got == ["分行行办会、党委会", "零售板块部门周例会"],
                       got, ["分行行办会、党委会", "零售板块部门周例会"]))

    # ② 全体班子成员 → 四位，没有孙辉
    items = [mk(1, "分行行办会、党委会", "12月21日（周一） 9:00",
                "全体班子成员\n议题汇报部门")]
    lines = bulletin.build_lines(items)
    got = [ln.leader for ln in lines]
    cases.append(check("全体班子成员 → 四位行领导（不再有孙辉）",
                       got == ["李智书记", "秦正云副行长", "范力副行长", "王怀军副行长"],
                       got, ["李智书记", "秦正云副行长", "范力副行长", "王怀军副行长"]))

    # ③ 别名识别：「范行长」认成范力副行长，参与部门只剩「特资部」
    items = [mk(1, "东方资产座谈暨签约会议", "12月22日（周二） 上午",
                "范行长\n特资部")]
    lines = bulletin.build_lines(items)
    got = [(ln.leader, ln.others) for ln in lines]
    cases.append(check("简称「范行长」→ 范力副行长，参与部门剩「特资部」",
                       got == [("范力副行长", "特资部")], got,
                       [("范力副行长", "特资部")]))

    # ④ 「李书记」别名 + 斜杠残留清理
    items = [mk(1, "调研", "12月23日（周三） 上午", "李书记 / 特资部")]
    lines = bulletin.build_lines(items)
    got = [(ln.leader, ln.others) for ln in lines]
    cases.append(check("简称「李书记」→ 李智书记，残留斜杠清理为「特资部」",
                       got == [("李智书记", "特资部")], got,
                       [("李智书记", "特资部")]))

    # ⑤ 配置里的别名缺省时可关闭：aliases={} 则不认简称
    items = [mk(1, "调研", "12月23日（周三） 上午", "范行长\n特资部")]
    lines = bulletin.build_lines(items, cfg={"bulletin": {"aliases": {}}})
    cases.append(check("aliases 置空 → 不认简称（可回退）",
                       lines == [], [ln.leader for ln in lines], []))

    # ⑥ 「分行党委成员」= 全体班子成员，同样展开四位（12-31 年终结算慰问）
    items = [mk(1, "年终结算慰问", "12月31日（周四） 下午",
                "分行党委成员\n各相关部门负责人")]
    lines = bulletin.build_lines(items)
    got = [ln.leader for ln in lines]
    cases.append(check("「分行党委成员」→ 四位行领导",
                       got == ["李智书记", "秦正云副行长", "范力副行长", "王怀军副行长"],
                       got, ["李智书记", "秦正云副行长", "范力副行长", "王怀军副行长"]))

    n = sum(1 for c in cases if c)
    print(f"\n{n}/{len(cases)} 通过")
    return 0 if n == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
