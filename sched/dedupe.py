"""识别「同一场会被不同人分别报名」的重复事项。

判据不是单看标题相似度——同事写标题的习惯差太多，
「总行人工智能讲坛」和「参加全行人工智能研讨班」字面相似度只有 0.53，
光靠阈值会漏掉一半。改用三个条件同时成立：

  1. 同一天
  2. 地点对得上（归一化后相同 / 一方包含另一方 / 有一方写着「待定」）
  3. 标题有共同关键词（2 字切片，剔除「总行、分行、参加、会议」这类泛词）

地点对不上就不合并，宁可漏也不合错。
"""

from __future__ import annotations

import re

# 这些切片没有辨识度，出现多少次都不算「同一场会」
GENERIC = {
    "总行", "分行", "支行", "参加", "举办", "召开", "会议", "专题",
    "活动", "工作", "相关", "进行", "全行", "我行", "组织", "安排",
    "关于", "以及", "研讨", "培训班", "视频",
}

RE_NOISE = re.compile(r"[^\u4e00-\u9fa5A-Za-z0-9]")

# 标题开头的部门名：「风险部专题会」→「风险部」。
# 用来拦一类必须拆开的情况：同一天、同一间会议室（李书记办公室），
# 各部门轮流开自己的专题会。
RE_DEPT_HEAD = re.compile(r"^([\u4e00-\u9fa5]{2,8}部)(?![门室])")

# 行领导姓名。默认值只是兜底，build/watch 会用 config.people.extra_leaders 覆盖。
# 用途见 is_pair 里的「两边点到不同行领导」判据。
# 2026-12-14 老爸更新班子名单：李智、秦正云、范力、王怀军四位，孙辉已不在其中。
DEFAULT_LEADERS = ("李智", "王怀军", "范力", "秦正云")
_LEADERS = DEFAULT_LEADERS


def configure(leaders=None) -> None:
    """注入行领导名单（config.people.extra_leaders）。空则退回内置默认。"""
    global _LEADERS
    names = tuple(n for n in (leaders or ()) if n)
    _LEADERS = names or DEFAULT_LEADERS


def _leaders_in(people: str) -> set:
    s = people or ""
    return {n for n in _LEADERS if n in s}


def _dept_head(text: str) -> str:
    m = RE_DEPT_HEAD.match(_bare(text))
    return m.group(1) if m else ""


def _norm_place(p: str) -> str:
    return re.sub(r"[\s\u3000]", "", p or "")


def _place_match(a: str, b: str) -> bool:
    """地点能不能对上。有一方写「待定」就算对得上——可能只是还没定。"""
    na, nb = _norm_place(a), _norm_place(b)
    if not na or not nb:
        return False                      # 地点缺一头，信息不足，不猜
    if "待定" in na or "待定" in nb:
        return True
    if na == nb:
        return True
    return na in nb or nb in na


def _grams(text: str) -> set:
    s = RE_NOISE.sub("", text or "")
    return {s[i:i + 2] for i in range(len(s) - 1)} - GENERIC


def _bare(text: str) -> str:
    return RE_NOISE.sub("", text or "")


def _lcs(a: str, b: str) -> tuple:
    """最长公共连续子串，返回 (子串, a 中起点, b 中起点)。标题都很短，O(n·m) 够用。"""
    if not a or not b:
        return "", 0, 0
    best, bi, bj = 0, 0, 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best, bi, bj = cur[j], i - cur[j], j - cur[j]
        prev = cur
    return a[bi:bi + best], bi, bj


def _template_differs(a: str, b: str) -> bool:
    """两条标题是不是「同一个模板、各自不同的主体」。

    2026-11-23 踩过：刘涛同一天在李书记办公室先后填了
    「纪检工作专题会议」（10:00-11:30）和「投行工作专题会议」（8:30-10:00）。
    两条共用的尾巴是「工作专题会议」这 6 个字，切片交集正好是「作专」「题会」
    两个**跨词边界切出来的碎片**，凑够 2 个就被判成重复报名，
    投行那场直接从表里消失 —— 和 11-09「风险部专题会 vs 公司部专题会」是同一个病。
    那次靠 RE_DEPT_HEAD 拦住了，这次「纪检」「投行」不是「XX部」的写法，漏了过去。

    判法：公共部分贴在两条的同一侧（都在开头或都在结尾），
    长度足够长（≥4 字），而且两边剩下的那一段都还有 2 个字以上的实义内容
    —— 这就是「同一个模板、不同主体」，两场会，不合并。

    真正的重复报名不会长这样：标题要么一字不差（走 same_title 早退），
    要么一条把另一条整个包住（剩下那段是空的，这里返回 False）。
    """
    if not a or not b or a == b:
        return False
    s, ia, ib = _lcs(a, b)
    if len(s) < 4:
        return False
    if ia + len(s) == len(a) and ib + len(s) == len(b):
        return len(a[:ia].strip()) >= 2 and len(b[:ib].strip()) >= 2    # 共同尾巴
    if ia == 0 and ib == 0:
        return len(a[len(s):].strip()) >= 2 and len(b[len(s):].strip()) >= 2  # 共同开头
    return False


def _clock_range(txt: str):
    """从时间原文里取钟点区间（分钟）。'14:30-16:30' -> (870, 990)。"""
    clocks = re.findall(r"(\d{1,2})[:：](\d{2})", txt or "")
    if not clocks:
        return None
    mins = [int(h) * 60 + int(m) for h, m in clocks]
    return (min(mins), max(mins))


def _different_slot(a, b) -> bool:
    """同一天里，时段明显不同的就是两场会，不合并。

    2026-11-14 踩的坑：黄盛胜 11-18 填了「上午 拜访泰州市委市政府」和
    「下午 拜访泰州人行、监管」，两条地点都写「泰州」、标题都有「拜访泰州」，
    被判成重复报名，下午那场直接从表里消失了。
    上下午跑两个地方是正常行程，不是重复。
    """
    ba = getattr(a.info, "band", 9)
    bb = getattr(b.info, "band", 9)
    if ba in (1, 2, 3) and bb in (1, 2, 3) and ba != bb:
        return True                       # 上午 vs 下午/晚上
    ra, rb = _clock_range(a.time_raw), _clock_range(b.time_raw)
    if ra and rb and (ra[1] < rb[0] or rb[1] < ra[0]):
        return True                       # 两边都精确到钟点，且首尾不重叠
    return False


def is_pair(a, b) -> bool:
    """两条事项是不是同一场会。"""
    ta, tb = _bare(a.text), _bare(b.text)
    # 标题一个字不差（同一天内）就是同一场会，地点缺一头也不能否决。
    # 2026-11-19 踩过：张哲华报「总行11月经营形势分析会」（16楼多功能厅，全体班子成员），
    # 朱曲隽报同名会（地点空，孙辉副行长+金市条线）—— 老爸确认是一个会，
    # 但 _place_match 见一方地点为空就直接 False，漏并了。
    # 只在标题完全相同这个强信号下放行，别的一律还按地点判。
    same_title = bool(ta) and ta == tb
    if not same_title and not _place_match(a.place, b.place):
        return False
    if _different_slot(a, b):
        return False
    # 强信号：标题一个字不差（同一天已由 find_groups 保证）→ 就是同一场会，
    # 后面的软判据都不再看。11-19 老爸确认「总行11月经营形势分析会」两条是一个会。
    if same_title:
        return True
    # 两边各自点名了不同的部门，就是两场会，不用再看关键词。
    # 不加这条，「风险部专题会」和「公司部专题会」会因为地点同为「李书记办公室」、
    # 又共有「部专」「题会」两个切片，被合成一条，真实事项就丢了
    # ——2026-11-09 正是这么丢的「风险部专题会」。
    da, db = _dept_head(a.text), _dept_head(b.text)
    if da and db and da != db:
        return False
    # 两边各自点到了**不同的**行领导，就是两场会。
    # 2026-11-21 踩过：刘涛报「总行2026年年终决算工作会议」（王怀军副行长）、
    # 朱曲隽报「总行2026年度金融市场业务主管行长培训」（孙辉副行长），
    # 同一天、地点一头写「待定」一头写「总行」（_place_match 放行）、
    # 标题共用「总行」「2026」两个切片 —— 被并成一条，孙辉那场直接从表里消失。
    # 参会领导都对不上，绝不可能是同一场会。
    la, lb = _leaders_in(a.people), _leaders_in(b.people)
    if la and lb and not (la & lb):
        return False
    # 「同一个模板、不同主体」→ 两场会。见 _template_differs 的注释（11-23 踩的坑）。
    if _template_differs(ta, tb):
        return False
    if ta and tb and (ta in tb or tb in ta):
        return True                       # 一条标题把另一条整个包住了
    return len(_grams(a.text) & _grams(b.text)) >= 2


def score(it) -> int:
    """信息完整度。合并时留分最高的那条。"""
    s = 0
    for v in (it.time_raw, it.place, it.people, it.material, it.remark):
        if v and str(v).strip():
            s += 10
    s += min(len(it.people or ""), 60)
    if it.place and "待定" not in it.place:
        s += 15                            # 地点已确定，比「待定」值钱
    if it.info.kind == "clock":
        s += 15                            # 时间精确到分钟
    return s


def find_groups(items: list) -> list:
    """找出疑似重复的事项组，返回 [[Item, ...], ...]（每组按信息量从全到少）。"""
    by_day: dict = {}
    undated: dict = {}
    for it in items:
        d = it.info.day
        if d:
            by_day.setdefault(d, []).append(it)
        else:
            # 日期解析不出来的（翻页把「下周」改成「本周」以后就是这种）
            # 单独按标题一字不差归堆，见文件末尾的说明。
            t = _bare(it.text)
            if t:
                undated.setdefault(t, []).append(it)

    groups = []
    for d, lst in sorted(by_day.items()):
        n = len(lst)
        if n < 2:
            continue
        parent = list(range(n))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i in range(n):
            for j in range(i + 1, n):
                if is_pair(lst[i], lst[j]):
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[rj] = ri

        bucket: dict = {}
        for i in range(n):
            bucket.setdefault(find(i), []).append(lst[i])
        for g in bucket.values():
            if len(g) > 1:
                groups.append(sorted(g, key=score, reverse=True))

    # 无日期的条目（日期格写「本周/下周」、解析不出具体哪天）也要去重。
    # 2026-12-04 踩过：刘涛表里「机构部…专题会议」填了两行，一行「本周」
    # 一行「下周」，翻页后都变成「本周」→ 表上同一场会连着出现两次。
    # 这里**只用「标题一字不差」**：它们同处「李书记办公室」、人员都是
    # 「李智书记 …」，走地点/关键词判据会把「机构部…会议」和「部分同城
    # 机构专题会议」这两场不同的会并成一场。
    for _t, lst in undated.items():
        if len(lst) > 1:
            groups.append(sorted(lst, key=score, reverse=True))
    return groups


def describe(group: list) -> str:
    """一行文字概括这一组，给控制台和邮件看。"""
    first = group[0]
    d = first.info.day
    day = f"{d[0]}月{d[1]}日" if d else "日期待定"
    people = "、".join(sorted({i.filler for i in group if i.filler}))
    return f"{day}　{first.text}　{len(group)} 条（{people}）"


def apply_merge(items: list, groups: list) -> tuple:
    """按「留最全那条」合并，其余条目不进表。返回 (留下的, 被并掉的)。

    被并掉的条目**不写进主条备注**——老爸 11-08 的确定稿把「某某另报：…」
    全删了，他要的是干净的备注列。被并掉的是谁，写在控制台里供他核对即可。

    ● （李行长参加）跟着继承：被并掉的那条点了行领导、留下的那条没点
    （只写了「分行党委成员」这类泛称，或根本没写领导），合并后 ● 要补上，
    否则领导的行程在表上就"消失"了。
    2026-12-26 踩过：12-31「同城机构年终决算慰问」（刘涛报，李智书记）并进
    「年终结算慰问」（李敏报，分行党委成员）后 ● 没了，老爸问「李智书记的
    慰问怎么没有了」。
    """
    drop = set()
    dropped = []
    for g in groups:
        main = g[0]
        for sub in g[1:]:
            drop.add(id(sub))
            dropped.append((main, sub))
            if getattr(sub, "li", False) and not getattr(main, "li", False):
                main.li = True
                why = getattr(sub, "li_why", "") or "手工/自动判定"
                main.li_why = (f"合并自 {sub.filler or '他人'} 报的"
                               f"「{sub.text[:16]}」（{why}）")
    return [it for it in items if id(it) not in drop], dropped
