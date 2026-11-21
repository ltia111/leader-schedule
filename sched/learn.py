"""从老爸手改过的确定稿里学「字面替换」，第二天出表时自动套用。

原则：**只记字面，不猜逻辑。**

老爸说过，有些改动他一时半会说不清道理，就是看着该这么写。那就不要
去归纳规则——把他改的那组「原写法 → 新写法」记下来，下次云文档里再出现
同一个原写法，直接换成他上次的写法。他改过的字一个不动，没改过的一个不碰。

几条硬边界：
  · 只学 text/people/material/remark 四个字段。
    时间、地点是事实，永远以云文档为准，不进记忆。
  · 只做字面替换，不做同义推断。片段太短（少于 2 字）的不记，免得误伤。
  · 改后的文字里如果冒出新日期，不记——那多半是把上周的日期带过来了。
  · 学到的规则先在候选清单里给老爸看，他说「入库」才生效。
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = "data/learn.json"

# 能学的字段。place（地点）和 time 不进——那是事实，不能因为改过一次就固化
FIELDS = ("text", "people", "material", "remark")
LABELS = {"text": "事项", "people": "参加人员", "material": "材料准备",
          "remark": "备注"}

RE_DAY = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")
RE_ANY_DAY = re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*日") 
RE_DIGIT_RUN = re.compile(r"\d{2,}")


# ---------------------------------------------------------------- 存取

def file_of(cfg: dict | None = None) -> Path:
    rel = ((cfg or {}).get("learn") or {}).get("file") or DEFAULT_FILE
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p


def load(cfg: dict | None = None) -> list[dict]:
    """读全部规则（含停用的，由调用方过滤）。"""
    p = file_of(cfg)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    rules = data.get("rules") if isinstance(data, dict) else data
    return list(rules or [])


def save(rules: list[dict], cfg: dict | None = None) -> None:
    p = file_of(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1,
               "_说明": "老爸手改过的写法对照。出表时在润色之后逐条套用。",
               "rules": rules}
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), "utf-8")


def active(cfg: dict | None = None) -> list[dict]:
    if not ((cfg or {}).get("learn") or {}).get("enabled", True):
        return []
    return [r for r in load(cfg) if r.get("enabled", True)]


# ---------------------------------------------------------------- 套用

def apply_items(items: list, rules: list[dict], today: str | None = None) -> list:
    """就地套用学到的写法。返回 [(条目, 规则), ...] 便于出表时汇报。"""
    if not rules:
        return []
    stamp = today or date.today().isoformat()
    hits = []
    for it in items:
        for r in rules:
            field = r.get("field")
            frm = str(r.get("from") or "")
            to = str(r.get("to") or "")
            if field not in FIELDS or not frm:
                continue
            cur = getattr(it, field, "") or ""
            if not cur:
                continue
            if r.get("mode") == "exact":
                if cur != frm:
                    continue
                new = to
            else:
                if frm not in cur:
                    continue
                new = cur.replace(frm, to)
            if new == cur:
                continue
            setattr(it, field, new)
            r["hits"] = int(r.get("hits") or 0) + 1
            r["last"] = stamp
            hits.append((it, r))
    return hits


# ---------------------------------------------------------------- 学习

def _s(v) -> str:
    if v is None:
        return ""
    return str(v).replace("\r\n", "\n").strip()


def _day(v) -> str:
    m = RE_DAY.search(str(v or ""))
    return f"{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else "??"


def read_body(path) -> list[dict]:
    """读一份成品表的表体，返回逐行字段。"""
    import openpyxl

    wb = openpyxl.load_workbook(str(path), data_only=True)
    ws = wb.worksheets[0]
    rows = []
    for r in range(4, ws.max_row + 1):
        seq = ws.cell(r, 1).value
        if isinstance(seq, str) and ("说明" in seq or "备注" in seq):
            break
        text = _s(ws.cell(r, 3).value)
        if not text:
            continue
        time_raw = _s(ws.cell(r, 4).value)
        rows.append({
            "date": _day(time_raw),
            "time": time_raw,
            "text": text,
            "place": _s(ws.cell(r, 5).value),
            "people": _s(ws.cell(r, 6).value),
            "material": _s(ws.cell(r, 7).value),
            "remark": _s(ws.cell(r, 8).value),
        })
    return rows


def _ratio(a: str, b: str) -> float:
    import difflib

    return difflib.SequenceMatcher(None, a, b).ratio()


def pair_rows(sys_rows: list[dict], final_rows: list[dict]):
    """把两份表的数据行配起来：先按日期分组，组内按事项相似度贪心配。"""
    used, pairs = set(), []
    for i, a in enumerate(sys_rows):
        best, best_r = -1, 0.0
        for j, b in enumerate(final_rows):
            if j in used or b["date"] != a["date"]:
                continue
            r = _ratio(a["text"], b["text"])
            if r > best_r:
                best, best_r = j, r
        if best >= 0 and best_r >= 0.45:
            used.add(best)
            pairs.append((i, best, best_r))
    return pairs


def minimal_diff(a: str, b: str) -> tuple[str, str]:
    """取公共前后缀，返回中间真正变了的那一段 (原, 新)。"""
    p = 0
    while p < len(a) and p < len(b) and a[p] == b[p]:
        p += 1
    s = 0
    while s < len(a) - p and s < len(b) - p and a[-1 - s] == b[-1 - s]:
        s += 1
    return a[p:len(a) - s], b[p:len(b) - s]


# 这些词到处都是，拿它当「原写法」去替换必然误伤。
# 典型例子：系统把「公司业务部蔡翔总经理」归成「公司业务部负责人」，
# 老爸又改回「蔡翔总经理」。若把「负责人 → 蔡翔总经理」记下来，
# 明天所有部门的「负责人」都会变成蔡翔。所以这类一律不学。
RISKY_FROM = {
    "负责人", "相关人员", "总经理", "副总经理", "经理", "主任", "部长",
    "处长", "科长", "及", "和", "、", "，", "；", "部门", "分行", "总行",
}


def risk_of(frm: str, to: str, field: str) -> str:
    """这条候选有什么风险。返回空串表示可以放心记。"""
    if frm in RISKY_FROM:
        return f"「{frm}」是通用词，替换会波及别处"
    if "\n" in to:
        return "改后带换行，可能是两行错配到一起了"
    if len(frm) < 2 or (len(frm) < 3 and field != "people"):
        return "片段太短，容易误伤"
    return ""


def scan(system_path, final_path) -> list[dict]:
    """比对「系统出的表」和「老爸改完的确定稿」，产出候选规则。"""
    A, B = read_body(system_path), read_body(final_path)
    cands, seen = [], set()
    for i, j, ratio in pair_rows(A, B):
        a, b = A[i], B[j]
        for field in FIELDS:
            av, bv = a[field], b[field]
            if av == bv:
                continue
            frm, to = minimal_diff(av, bv)
            frm, to = frm.strip(), to.strip()
            if len(frm) < 2:
                continue
            # 改后冒出日期 → 多半是从上一版带过来的旧日期，不学
            if RE_ANY_DAY.search(to) and not RE_ANY_DAY.search(frm):
                continue
            # 整段换掉的记 exact（要求整值相等才替换），局部改的记 segment
            if frm == av and to == bv:
                mode = "exact"
            else:
                mode = "segment"
            key = (field, frm, to)
            if key in seen:
                continue
            seen.add(key)
            cands.append({
                "field": field,
                "from": frm,
                "to": to,
                "mode": mode,
                "risk": risk_of(frm, to, field),
                "sample": av if len(av) <= 40 else av[:40] + "…",
                "where": b["text"][:24],
                "similarity": round(ratio, 2),
            })
    return cands


def merge_into(rules: list[dict], cands: list[dict],
               only_safe: bool = True) -> tuple[list[dict], int, int]:
    """把候选并进规则库，返回 (规则, 新增数, 已存在数)。

    only_safe=True 时跳过带风险的候选（通用词替换、错配的换行等）。
    """
    have = {(r.get("field"), r.get("from"), r.get("to")) for r in rules}
    nxt = max([int(r.get("id") or 0) for r in rules] + [0]) + 1
    added = dup = 0
    for c in cands:
        if only_safe and c.get("risk"):
            continue
        key = (c["field"], c["from"], c["to"])
        if key in have:
            dup += 1
            continue
        rules.append({
            "id": nxt,
            "field": c["field"],
            "from": c["from"],
            "to": c["to"],
            "mode": c["mode"],
            "note": f"学自 {c.get('where', '')}",
            "created": date.today().isoformat(),
            "hits": 0,
            "enabled": True,
        })
        have.add(key)
        nxt += 1
        added += 1
    return rules, added, dup


def describe(rule: dict) -> str:
    lab = LABELS.get(rule.get("field"), rule.get("field"))
    frm = str(rule.get("from") or "").replace("\n", " / ")
    to = str(rule.get("to") or "").replace("\n", " / ")
    arrow = "整条改成" if rule.get("mode") == "exact" else "改成"
    return f"[{lab}] {frm}  {arrow}  {to or '（删掉）'}"
