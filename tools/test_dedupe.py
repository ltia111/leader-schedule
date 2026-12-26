"""dedupe 判据回归测试。

用法：python tools/test_dedupe.py
每个用例都是历史上真实踩过的坑，或者差点踩的坑。改 is_pair 前后都跑一遍。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sched import core, dedupe  # noqa: E402

CFG_LEADERS = ("李智", "王怀军", "范力", "孙辉", "孙晖", "秦正云")
dedupe.configure(CFG_LEADERS)


def mk(text, people="", place="", t="上午", day=(11, 24), band=1, minutes=600):
    info = core.TimeInfo(day=day, band=band, minutes=minutes, vague=0)
    return core.Item(seq=1, li=False, text=text, time_raw=t, place=place,
                     people=people, material="", remark="", info=info)


CASES = [
    # (说明, a, b, 期望同一场会吗)
    ("11-09 风险部专题会 vs 公司部专题会（同室，部门不同）",
     mk("风险部专题会", "范力副行长", "李书记办公室"),
     mk("公司部专题会", "范力副行长", "李书记办公室"), False),

    ("11-18 拜访中交城投：黄盛胜 vs 刘涛 各报一条",
     mk("拜访中交城市投资控股有限公司", "李智书记 / 常州分行负责人", "深圳"),
     mk("拜访中交城市投资控股有限公司", "李智书记 / 常州分行负责人", "深圳"), True),

    ("11-19 总行11月经营形势分析会（一方地点空）",
     mk("总行11月经营形势分析会", "孙辉副行长", "16楼多功能厅", t="全天", band=0),
     mk("总行11月经营形势分析会", "孙辉副行长、范力副行长", "", t="全天", band=0), True),

    ("11-21 年终决算会 vs 金市培训（行领导完全不同）",
     mk("总行2026年年终决算工作会议", "王怀军副行长 / 相关部门负责人", "待定", t="全天", band=0),
     mk("总行2026年度金融市场业务主管行长培训", "孙辉副行长", "总行", t="全天", band=0), False),

    ("11-23 纪检工作专题会 vs 投行工作专题会（同一模板，主体不同）",
     mk("纪检工作专题会议", "李书记 / 纪律检查室负责人", "李书记办公室",
        t="11月24日 10:00-11:30", minutes=630),
     mk("投行工作专题会议", "李书记 / 投行部负责人", "李书记办公室",
        t="11月24日 8:30-10:00", minutes=510), False),

    ("11-23 拜访江苏移动 vs 拜访江苏电信（只差主体）",
     mk("拜访江苏移动", "王怀军副行长", "江苏移动"),
     mk("拜访江苏电信", "王怀军副行长", "江苏电信"), False),

    ("方言差：总行人工智能讲坛 vs 参加全行人工智能研讨班（同一场会）",
     mk("总行人工智能讲坛", "李智书记", "16楼多功能厅"),
     mk("参加全行人工智能研讨班", "李智书记", "16楼多功能厅"), True),

    ("浦发直管干部培训班 同日两人各报一条（标题一字不差）",
     mk("浦发直管干部战略深化实战能力提升专题培训班", "范力副行长", "华为杭州培训中心",
        t="全天", band=0),
     mk("浦发直管干部战略深化实战能力提升专题培训班", "范力副行长", "华为杭州培训中心",
        t="全天", band=0), True),

    ("一条标题包住另一条：拜访中交城投 vs 全称",
     mk("拜访中交城投", "李智书记", "深圳"),
     mk("拜访中交城市投资控股有限公司", "李智书记", "深圳"), True),

    ("11-14 上午/下午两组拜访（地点都是泰州，时段不同）",
     mk("拜访泰州市委市政府", "黄盛胜", "泰州", t="上午", band=1),
     mk("拜访泰州人行、监管", "黄盛胜", "泰州", t="下午", band=2), False),

    ("11-26 长三角联席会议：两人各报一条，参会部门写法不同",
     mk("参加总行长三角联席会议", "秦正云副行长 / 公司业务管理部负责人", "苏州", t="下午", band=2),
     mk("参加总行长三角联席会议", "秦正云副行长 / 公司部负责人", "苏州", t="下午", band=2), True),

    ("不同地点、不同标题，绝不能并",
     mk("接待蜂巢能源", "王怀军副行长", "分行"),
     mk("拜访江苏阿里", "秦正云副行长", "阿里江苏总部"), False),
]


def main():
    ok = 0
    for i, (desc, a, b, want) in enumerate(CASES, 1):
        got = dedupe.is_pair(a, b)
        flag = "OK  " if got == want else "FAIL"
        if got == want:
            ok += 1
        print("[%s] %2d. %s" % (flag, i, desc))
        if got != want:
            print("        a=%r  地点=%r  时间=%r" % (a.text, a.place, a.time_raw))
            print("        b=%r  地点=%r  时间=%r" % (b.text, b.place, b.time_raw))
            print("        期望 %s，实际 %s" % (want, got))
            print("        公共子串：%r" % (dedupe._lcs(dedupe._bare(a.text),
                                                    dedupe._bare(b.text))[0],))
    print("\n%d/%d 通过" % (ok, len(CASES)))

    # 附加用例：合并时 ● 跟着继承（12-26「李智书记的慰问怎么没有了」）
    main_it = mk("年终结算慰问", "分行党委成员 / 各相关部门负责人", "同城机构",
                 t="12月31日（周四） 下午", day=(12, 31), band=2, minutes=840)
    sub_it = mk("同城机构年终决算慰问", "李智书记 / 相关部门负责人", "支行清单待定",
                t="12月31日（周四） 时间待定", day=(12, 31), band=9, minutes=999999)
    sub_it.li, sub_it.li_why, sub_it.filler = True, "参加人员含「李智」", "刘涛"
    left, away = dedupe.apply_merge([main_it, sub_it], [[main_it, sub_it]])
    got = (len(left), main_it.li, bool(main_it.li_why))
    want = (1, True, True)
    if got == want:
        ok += 1
        print("[OK  ] 合并继承 ●：被并掉那条点了李智，留下的那条也要标 ●")
    else:
        print("[FAIL] 合并继承 ●：期望 %r，实际 %r" % (want, got))
    print("\n%d/%d 通过" % (ok, len(CASES) + 1))
    return 0 if ok == len(CASES) + 1 else 1


if __name__ == "__main__":
    sys.exit(main())
