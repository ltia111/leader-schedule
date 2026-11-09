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


def is_pair(a, b) -> bool:
    """两条事项是不是同一场会。"""
    if not _place_match(a.place, b.place):
        return False
    # 两边各自点名了不同的部门，就是两场会，不用再看关键词。
    # 不加这条，「风险部专题会」和「公司部专题会」会因为地点同为「李书记办公室」、
    # 又共有「部专」「题会」两个切片，被合成一条，真实事项就丢了
    # ——2026-11-09 正是这么丢的「风险部专题会」。
    da, db = _dept_head(a.text), _dept_head(b.text)
    if da and db and da != db:
        return False
    ta, tb = _bare(a.text), _bare(b.text)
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
    for it in items:
        d = it.info.day
        if d:
            by_day.setdefault(d, []).append(it)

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
    """
    drop = set()
    dropped = []
    for g in groups:
        main = g[0]
        for sub in g[1:]:
            drop.add(id(sub))
            dropped.append((main, sub))
    return [it for it in items if id(it) not in drop], dropped
