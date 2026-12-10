# -*- coding: utf-8 -*-
"""标蓝口径回归测试（2026-12-10 定）。

规则：只有「事项本身」有变化才标浅蓝 —— 新增、改名、改期、文字调整。
      仅仅参加人员、时间、地点、材料、备注、● 标记变动，不算更新事项，保持白底。

跑法：
    python tools/test_marks.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sched.snapshot import apply_diff, compare        # noqa: E402


class Fake:
    """够 snapshot 用的最小 Item 替身。"""

    def __init__(self, day, text, time="", place="", people="",
                 material="", remark="", li=False, status="normal"):
        self.info = type("I", (), {"day": day})()
        self.text = text
        self.time_raw = time
        self.place = place
        self.people = people
        self.material = material
        self.remark = remark
        self.li = li
        self.status = status


def run(name: str, base: list, cur: list, expect_status: list) -> bool:
    d = compare(base, cur, baseline_date="测试")
    apply_diff(cur, d)
    got = [it.status for it in cur]
    ok = got == expect_status
    flag = "通过" if ok else "失败"
    print(f"[{flag}] {name}")
    if not ok:
        print(f"        期望 {expect_status}")
        print(f"        实际 {got}")
        for i, it in enumerate(cur):
            print(f"          {i} [{it.status}] {it.text}")
    return ok


def main() -> int:
    cases = []

    # ① 只改地点、参加人员 —— 不标蓝
    cases.append(run(
        "只改地点 + 参加人员 → 白底",
        [Fake((12, 11), "省金融办来访", "下午", "16楼", "秦正云副行长")],
        [Fake((12, 11), "省金融办来访", "下午", "17楼会议室", "秦正云副行长、公司板块")],
        ["normal"],
    ))

    # ② 只改时间（含待定补成具体钟点）—— 不标蓝
    cases.append(run(
        "只改时间 → 白底",
        [Fake((12, 11), "拜访理财子", "下午", "待定", "零售业务部负责人")],
        [Fake((12, 11), "拜访理财子", "上午", "待定", "零售业务部负责人")],
        ["normal"],
    ))

    # ③ 只改材料、备注、● 标记 —— 不标蓝
    cases.append(run(
        "只改材料/备注/● → 白底",
        [Fake((12, 8), "党建考核会议", "9:00", "16楼", "全体班子成员")],
        [Fake((12, 8), "党建考核会议", "9:00", "16楼", "全体班子成员",
              material="考核表", remark="着正装", li=True)],
        ["normal"],
    ))

    # ④ 改期 —— 标蓝（事项换了一天，属于实质变化）
    cases.append(run(
        "改期 → 浅蓝",
        [Fake((12, 8), "党建考核会议", "9:00", "16楼", "全体班子成员")],
        [Fake((12, 9), "党建考核会议", "9:00", "16楼", "全体班子成员")],
        ["new"],
    ))

    # ⑤ 新增 —— 标蓝
    cases.append(run(
        "新增 → 浅蓝",
        [Fake((12, 11), "省金融办来访", "下午", "16楼", "秦正云副行长")],
        [Fake((12, 11), "省金融办来访", "下午", "16楼", "秦正云副行长"),
         Fake((12, 12), "总行月度经营形势分析会", "下午", "视频", "各部室")],
        ["normal", "new"],
    ))

    # ⑥ 改名（公共子串够长）—— 标蓝，且不算「消失 + 新增」
    cases.append(run(
        "改名 → 浅蓝",
        [Fake((12, 1), "接待国泰海通证券", "下午", "16楼", "秦正云副行长")],
        [Fake((12, 1), "国泰海通证券来访交流", "下午", "16楼", "秦正云副行长")],
        ["new"],
    ))

    # ⑦ 细节调整 + 真待定 —— 黄色优先，也不该蓝
    cases.append(run(
        "细节调整且真待定 → 保持 tbd（黄）",
        [Fake((12, 11), "部分同城机构专题会议", "时间待定", "李书记办公室", "李智书记")],
        [Fake((12, 11), "部分同城机构专题会议", "时间待定", "李书记办公室",
              "李智书记、机构部负责人", status="tbd")],
        ["tbd"],
    ))

    # ⑧ 开关打开时回到旧口径（有变化就蓝）
    d = compare([Fake((12, 11), "省金融办来访", "下午", "16楼", "秦正云副行长")],
                [Fake((12, 11), "省金融办来访", "下午", "17楼", "秦正云副行长")],
                baseline_date="测试")
    ok = d.blue_idx(mark_modified=True, mark_detail=False) == set() \
        and d.blue_idx(mark_modified=True, mark_detail=True) == {0}
    print(f"[{'通过' if ok else '失败'}] mark_detail_changes 开关：关=白底，开=蓝")
    cases.append(ok)

    # ⑨ 报告里要把「新增但真待定」的标出来（表上染黄，控制台不能还说标浅蓝）
    base9 = [Fake((12, 11), "省金融办来访", "下午", "16楼", "秦正云副行长")]
    cur9 = base9 + [Fake((12, 11), "私人银行部专题会议", "时间待定",
                         "李书记办公室", "李智书记", status="tbd")]
    d9 = compare(base9, cur9, baseline_date="测试")
    rtbd9 = [False, True]
    apply_diff(cur9, d9, real_tbd=rtbd9)
    rep = d9.report(cur9, real_tbd=rtbd9)
    ok = cur9[1].status == "tbd" and "按黄上色" in rep
    print(f"[{'通过' if ok else '失败'}] 报告标注：新增的真待定 → 说明按黄上色")
    if not ok:
        print(f"        状态={cur9[1].status}")
        print(rep)
    cases.append(ok)

    total, passed = len(cases), sum(1 for c in cases if c)
    print(f"\n{passed}/{total} 通过")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
