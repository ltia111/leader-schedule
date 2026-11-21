# -*- coding: utf-8 -*-
"""每日快照 + 差异对比：自动识别"今天新增的任务"。

规则：
    每次生成时把当前全部事项存成当天快照（当天最后一次运行覆盖 = 当天最终版）。
    同时，当天第一次运行会另存一份"当天起点"副本（{日期}__{周}__first.json），
    之后当天内不再覆盖。

    基线怎么取（按优先级）：
        ① 有"同一周、早于今天"的快照  -> 用最近的那一份（当天最终版）
        ② 没有更早的，但今天的"当天起点"在 -> 用它
        ③ 都没有                        -> 没有基线，全部当基线，一条都不标蓝

    ① 是常规情况：第二天跑，只标今天新变的，昨天下午改的不再泛蓝。
    ② 是同日补录：今天上午跑过一次、下午同事又补了几条，再跑仍以"今天起点"为基线，
       于是当天所有变化持续标蓝，且反复运行颜色不会来回闪。

    比对规则：
        ① 同一天 + 事项文字完全相同        -> 不是新增
        ② 事项文字完全相同、日期变了        -> 改期，不是新增
        ③ 同一天 + 文字高度相似（默认≥75%） -> 文字调整，不是新增
        ④ 其余                             -> 新增，刷蓝
    基线里有、今天没有的 -> 报告为"删除"，仅提醒，不阻断。

跨周保护：上一周的快照绝不作为本周基线。每周第一次生成时没有基线，
全部条目当作基线，一条都不标蓝。
"""
from __future__ import annotations

import difflib
import json
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

FIELDS = ("text", "time", "place", "people", "material", "remark")
LABEL = {"time": "时间", "place": "地点", "people": "参加人员",
         "material": "材料准备", "remark": "备注", "li": "● 标记"}


# ---------- 归一化 ----------
def norm(s) -> str:
    """用于比对：全角转半角、去掉所有空白、转小写。"""
    s = unicodedata.normalize("NFKC", str(s or ""))
    return "".join(ch for ch in s if not ch.isspace()).lower()


def _key(rec: dict) -> str:
    return f"{rec.get('day', '')}|{norm(rec.get('text', ''))}"


def _brief(s, limit: int = 34) -> str:
    s = str(s or "").replace("\n", " ").replace("\r", " ").strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _hhmm(rec: dict) -> str:
    """从时间列里取一个好看的时刻，用作报告里的前缀。"""
    t = str(rec.get("time", "")).replace("\r", "")
    first = t.split("\n")[0].strip()
    return _brief(first, 26)


# ---------- 数据转换 ----------
def to_rec(it) -> dict:
    day = getattr(it.info, "day", None)
    return {
        "day": f"{day[0]:02d}-{day[1]:02d}" if day else "",
        "text": str(it.text or "").strip(),
        "time": str(it.time_raw or "").strip(),
        "place": str(it.place or "").strip(),
        "people": str(it.people or "").strip(),
        "material": str(it.material or "").strip(),
        "remark": str(it.remark or "").strip(),
        "li": bool(it.li),
        "tbd": getattr(it, "status", "") == "tbd",
    }


def as_rec(obj) -> dict:
    """Item 对象或已存的 dict 记录，统一成 dict。"""
    if isinstance(obj, dict):
        return {k: obj.get(k, "" if k != "li" and k != "tbd" else False)
                for k in ("day", "text", "time", "place", "people",
                          "material", "remark", "li", "tbd")}
    return to_rec(obj)


def _changes(old: dict, new: dict) -> list:
    """同一条事项上哪些字段变了（只比对有内容的差异）。"""
    out = []
    for f in FIELDS[1:]:
        a, b = str(old.get(f, "")), str(new.get(f, ""))
        if norm(a) != norm(b):
            out.append(f"{LABEL[f]}调整")
    if bool(old.get("li")) != bool(new.get("li")):
        out.append("● 标记变化")
    return out


# ---------- 对比结果 ----------
@dataclass
class Diff:
    baseline_date: str = ""
    baseline_count: int = 0
    matched: int = 0
    new_idx: set = field(default_factory=set)      # 当前列表下标，需刷蓝
    modified: list = field(default_factory=list)   # [(下标, 说明)]
    deleted: list = field(default_factory=list)    # [基线记录]

    @property
    def changed_count(self) -> int:
        return len(self.new_idx)

    def blue_idx(self, mark_modified: bool = True) -> set:
        """哪些行要刷蓝：新增必蓝；修改行是否标蓝看开关。"""
        s = set(self.new_idx)
        if mark_modified:
            s |= {j for j, _ in self.modified}
        return s

    def report(self, current_items: list, today: str = "",
               mark_modified: bool = True) -> str:
        lines = [f"对比基线：{self.baseline_date or '（无）'}　共 {self.baseline_count} 条",
                 f"今日事项：{len(current_items)} 条　延续 {self.matched} 条　"
                 f"新增 {len(self.new_idx)} 条　修改 {len(self.modified)} 条　"
                 f"消失 {len(self.deleted)} 条"]
        if self.new_idx:
            lines.append("")
            lines.append("[新增] 标浅蓝")
            for j in sorted(self.new_idx):
                n = as_rec(current_items[j])
                lines.append(f"  + {n['day'] or '--'}  {_hhmm(n)}  {_brief(n['text'])}")
        if self.modified:
            lines.append("")
            lines.append("[修改] " + ("标浅蓝（这些行今天和昨天不一样）"
                                     if mark_modified else "保持白底"))
            for j, why in sorted(self.modified):
                n = as_rec(current_items[j])
                lines.append(f"  ~ {n['day'] or '--'}  {_hhmm(n)}  {_brief(n['text'])}  ← {why}")
        if self.deleted:
            lines.append("")
            lines.append("[消失] 基线里有、今天表里没有了，请确认是否误删")
            for o in self.deleted:
                lines.append(f"  - {o.get('day') or '--'}  {_hhmm(o)}  {_brief(o.get('text'))}")
        return "\n".join(lines)


def apply_diff(items: list, d: Diff, mark_modified: bool = True) -> list:
    """把对比结论写回 status：黄（待定）优先，其次浅蓝（新增/修改），其余白底。

    有基线时以对比结果为准——源表里手工刷的蓝色会被清除，
    避免"前天刷的蓝今天还留着"。
    """
    blue = d.blue_idx(mark_modified)
    for i, it in enumerate(items):
        if it.status == "tbd":
            continue
        it.status = "new" if i in blue else "normal"
    return items


# ---------- 对比 ----------
def compare(baseline_items: list, current_items: list,
            threshold: float = 0.75, baseline_date: str = "") -> Diff:
    base = [as_rec(it) for it in baseline_items]
    cur = [as_rec(it) for it in current_items]
    d = Diff(baseline_date=baseline_date, baseline_count=len(base))

    used: set = set()

    # ① 同一天 + 同名
    by_key: dict = {}
    for i, o in enumerate(base):
        by_key.setdefault(_key(o), []).append(i)

    pending: list = []
    for j, n in enumerate(cur):
        bucket = by_key.get(_key(n)) or []
        if bucket:
            i = bucket.pop(0)
            used.add(i)
            ch = _changes(base[i], n)
            if ch:
                d.modified.append((j, "、".join(ch)))
        else:
            pending.append(j)

    # ② 同名但日期变了 -> 改期
    by_text: dict = {}
    for i, o in enumerate(base):
        if i in used:
            continue
        by_text.setdefault(norm(o.get("text")), []).append(i)

    pending2: list = []
    for j in pending:
        n = cur[j]
        bucket = by_text.get(norm(n.get("text"))) or []
        if bucket:
            i = bucket.pop(0)
            used.add(i)
            d.modified.append((j, f"改期 {base[i].get('day') or '--'} → {n.get('day') or '--'}"))
        else:
            pending2.append(j)

    # ③ 同一天 + 文字相近 -> 文字调整
    for j in pending2:
        n = cur[j]
        best, best_r = None, 0.0
        for i, o in enumerate(base):
            if i in used or o.get("day") != n.get("day"):
                continue
            a, b = norm(o.get("text")), norm(n.get("text"))
            if len(a) < 4 or len(b) < 4:
                continue
            r = difflib.SequenceMatcher(None, a, b).ratio()
            if r > best_r:
                best, best_r = i, r
        if best is not None and best_r >= threshold:
            used.add(best)
            d.modified.append((j, f"文字调整（相似度 {best_r:.0%}）"))
        else:
            d.new_idx.add(j)

    d.matched = len(used)
    d.deleted = [base[i] for i in range(len(base)) if i not in used]
    return d


# ---------- 快照读写 ----------
SEP = "__"      # 日期与周区间的分隔符，避免同一天出两周时互相覆盖


def snapshot_dir(root: Path, name: str = "snapshots") -> Path:
    return root / name


def stem_of(day: date, week: str = "") -> str:
    """快照文件名主干。带周区间时形如 2026-11-03__20261102-20261108。

    为什么要带周：同一天里如果先出本周表、再出下周表，只用日期当文件名
    会让后一份覆盖前一份，第二份就找不到自己的基线了。
    """
    return f"{day.isoformat()}{SEP}{week}" if week else day.isoformat()


def archive_dir(dir_path: Path, day: date, week: str = "") -> Path:
    """当天最终版归档目录，同样按周区分。"""
    return dir_path / stem_of(day, week)


SEP_FIRST = "__first"   # "当天起点"副本后缀，不参与普通快照扫描


def first_path(dir_path: Path, day: date, week: str = "") -> Path:
    """当天"起点"快照路径：当天第一次运行时写一次，之后不再覆盖。

    同一天内重复运行以它为基线——既不漏掉当天补录的内容，
    也不会因为反复运行让颜色来回闪（第二次跑时基线还停在"今天刚开始的样子"）。
    """
    return dir_path / f"{stem_of(day, week)}{SEP_FIRST}.json"


def _read_snap(path: Path) -> Optional[dict]:
    """读一份快照；损坏或没有条目时返回 None。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if (not isinstance(data, dict) or not isinstance(data.get("items"), list)
            or not data["items"]):
        return None
    return data


def save_snapshot(dir_path: Path, day: date, week: str, src_name: str,
                  items: list, report: str = "",
                  keep_first: bool = True, force_first: bool = False) -> Path:
    dir_path.mkdir(parents=True, exist_ok=True)
    payload = {
        "date": day.isoformat(),
        "week": week,
        "source": src_name,
        "count": len(items),
        "items": [to_rec(it) for it in items],
    }

    # 当天第一次运行：先把"今天开始时的样子"留一份，之后当天不再覆盖
    # force_first：明确声明"这是首版"时重写起点副本，让这一版成为后续比较的基准
    if keep_first:
        fp = first_path(dir_path, day, week)
        if force_first or not fp.exists():
            with open(fp, "w", encoding="utf-8") as f:
                json.dump(dict(payload, role="first"), f, ensure_ascii=False, indent=1)

    path = dir_path / f"{stem_of(day, week)}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    if report:
        adir = archive_dir(dir_path, day, week)
        adir.mkdir(parents=True, exist_ok=True)
        (adir / "对比说明.txt").write_text(report, encoding="utf-8")
    return path


def load_all(dir_path: Path) -> list:
    """返回 [(日期, 数据, 路径)]，按日期升序；坏文件跳过。

    兼容两种文件名：老格式 2026-11-03.json、新格式 2026-11-03__20261102-20261108.json。
    取日期只看 SEP 之前那半截。"当天起点"副本（__first）不在此列，由
    latest_baseline 单独取，否则同一天会冒出两条、选谁是随机的。
    """
    out = []
    if not dir_path.is_dir():
        return out
    for f in sorted(dir_path.glob("*.json")):
        if f.stem.endswith(SEP_FIRST):
            continue
        try:
            d = date.fromisoformat(f.stem.split(SEP)[0])
        except ValueError:
            continue
        data = _read_snap(f)
        if data is None:
            continue
        out.append((d, data, f))
    return out


def latest_baseline(dir_path: Path, today: date, week: str,
                    force: Optional[str] = None) -> tuple:
    """取基线快照。

    优先"同一周、早于今天"的最近一份；没有的话退到今天的"起点"副本。
    force 指定日期时按那天取，若指定的正是今天则同样优先用"起点"，
    保证手动指定当天和默认行为看到的是同一件事。
    """
    if force:
        try:
            want = date.fromisoformat(force)
        except ValueError:
            return None, None
        if want == today:
            fp = first_path(dir_path, today, week)
            data = _read_snap(fp)
            if data is not None:
                data["_today_first"] = True
                return data, fp
        hits = [x for x in load_all(dir_path) if x[0] == want]
        # 同一天可能有多周的快照，优先取同一周的那份
        hits.sort(key=lambda x: x[1].get("week") != week)
        if hits:
            return hits[0][1], hits[0][2]
        return None, None

    # 今天的"起点"副本最优先：当天第二次及以后的运行都跟今早首次出表比，
    # 这样"今天改了什么"才标得准。放在更早日期之前，否则只要昨天出过表，
    # 起点副本就永远用不上，整张表会被判成"全新"而刷成一片浅蓝。
    fp = first_path(dir_path, today, week)
    data = _read_snap(fp)
    if data is not None:
        data["_today_first"] = True
        return data, fp

    # 今天还没出过表：取同一周、早于今天的最近一份
    cands = [x for x in load_all(dir_path)
             if x[0] < today and x[1].get("week") == week]
    if cands:
        sd, data, f = max(cands, key=lambda x: x[0])
        return data, f
    return None, None
