# -*- coding: utf-8 -*-
"""日程表生成器 —— 命令行入口。

用法：
    python build.py                    # 自动找最新的登记表，对比昨天，出三份表
    python build.py --source xxx.xlsx  # 指定源文件
    python build.py --doc <file_id>    # 从腾讯文档在线填报表格读取
    python build.py --week 2026-11-09  # 指定本周（默认取事项最早的周）
    python build.py --check            # 只体检，不出表
    python build.py --no-snapshot      # 不读也不写快照（纯排版，不标新增）
    python build.py --no-next          # 不生成「后续行程」工作表
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

from sched import bulletin, dedupe, learn, longterm, polish, protect
from sched.core import (check_li, format_people, is_confirmed, item_date,
                        monday_of, read_items, sort_items, split_by_week,
                        tag_of_week, validate, week_dates, week_range_label)
from sched.render import build, take_notes
from sched.snapshot import (apply_diff, archive_dir, compare, latest_baseline,
                            save_snapshot, snapshot_dir)
from sched.xlsxio import save_xlsx

ROOT = Path(__file__).resolve().parent

# 第二张表的名字。老爸 2026-11-21：原来是「下周预告 20261130-20261206」，
# 现在装的是本周之后的全部行程，横跨几周，用日期当表名已不合适。
LATER_SHEET = "后续行程"


def modes_of(cfg: dict) -> list:
    """三份输出的 (渲染模式, 默认后缀, 命名键)。第三份的叫法可配，默认「领导版」。"""
    leader = cfg.get("outputs", {}).get("leader_label", "领导版")
    return [("登记表", "-登记表", "登记表"),
            ("打印版", "-打印版", "打印版"),
            (leader, f"-{leader}", "leader")]


def file_name(key: str, suffix: str, cfg: dict, title: str, day: date, tag: str) -> str:
    """按 outputs.name_patterns 生成文件名。

    模板里可用 {title} {date} {tag}：
        "{title}（{date}）"        -> 南京分行班子成员日程表（20261103）.xlsx
        "{title}（{date}） - B"    -> 南京分行班子成员日程表（20261103） - B.xlsx
    没配模板时退回老规则「表名（周区间）+后缀」。
    """
    pats = (cfg.get("outputs") or {}).get("name_patterns") or {}
    pat = pats.get(key)
    if pat:
        try:
            return pat.format(title=title, date=f"{day:%Y%m%d}", tag=tag) + ".xlsx"
        except (KeyError, IndexError, ValueError):
            pass
    return f"{title}（{tag}）{suffix}.xlsx"


def _deep_update(base: dict, extra: dict) -> dict:
    """把 extra 递归合并进 base，value 是字典就往下钻，否则直接覆盖。"""
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = v
    return base


def load_cfg() -> dict:
    """读 config.json，再用 config.local.json 覆盖。

    config.json      = 通用默认值，随仓库分发，所有人一样
    config.local.json = 个人设置（收件人、路径等），已在 .gitignore 里
    这样别人 clone 下来不用改 config.json，也不会把表发到原作者邮箱。
    """
    with open(ROOT / "config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    local = ROOT / "config.local.json"
    if local.exists():
        try:
            with open(local, encoding="utf-8") as f:
                _deep_update(cfg, json.load(f))
        except (OSError, json.JSONDecodeError) as e:
            print(f"[提醒] config.local.json 有问题，已忽略：{e}")
    return cfg


def resolve_out_dir(cfg: dict, explicit: str | None = None) -> Path:
    """成品放哪个目录。

    paths.output_daily 打开时，会在 output_dir 下按当天日期再建一层，
    变成 .../行领导工作日程表/20261103/，一天一包，互不覆盖。
    """
    if explicit:
        p = Path(explicit)
        return p if p.is_absolute() else ROOT / p
    pc = cfg.get("paths") or {}
    base = pc.get("output_dir") or "output"
    p = Path(base)
    if not p.is_absolute():
        p = ROOT / p
    if pc.get("output_daily"):
        p = p / datetime.now().strftime(pc.get("output_date_fmt") or "%Y%m%d")
    return p


def parse_monday(text: str) -> date | None:
    """把 2026-11-09 / 20261109 之类解析成那周的周一。"""
    s = (text or "").strip().replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return monday_of(datetime.strptime(s, fmt).date())
        except ValueError:
            continue
    return None


def doc_week_hint(doc_id: str) -> date | None:
    """读 data/current_doc.json 里记的周区间（同一份文档才认）。"""
    p = ROOT / "data" / "current_doc.json"
    if not doc_id or not p.exists():
        return None
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if info.get("file_id") != doc_id:
        return None
    head = str(info.get("week") or "").split("~")[0].strip()
    return parse_monday(head) if head else None


def later_span_label(items: list, year: int | None) -> str:
    """第二张表（后续行程）的副标题：把跨度写成「（11.30-12.18）」。

    老爸 2026-11-21 把这张表从「只放下周」改成「放本周之后的全部行程」，
    条目可能横跨好几周，所以副标题不能再是某一周，改成一个日期跨度。
    """
    days = sorted({d for d in (item_date(it, year) for it in items) if d})
    if not days:
        return "（暂无）"
    lo, hi = days[0], days[-1]
    if lo == hi:
        return f"（{lo.month}.{lo.day}）"
    return f"（{lo.month}.{lo.day}-{hi.month}.{hi.day}）"


def resolve_main_week(items: list, year: int, forced: str | None,
                      doc_id: str = "", allow_hint: bool = True) -> tuple:
    """确定「本周」是哪一周，返回 (周一日期, 依据说明)。

    优先级：命令行 --week > data/current_doc.json > 最早事项所在周 > 今天所在周。
    必须只认一个周，否则表里混了后续行程时，区间会被算成横跨两周。

    allow_hint=False 用于「本地本周 + 云文档下周」的双源模式：
    这时 current_doc.json 记的是云文档那一周，拿来当主周会把本周顶掉。
    """
    if forced:
        mon = parse_monday(forced)
        if mon:
            return mon, "命令行 --week"
    if allow_hint:
        hint = doc_week_hint(doc_id)
        if hint:
            return hint, "data/current_doc.json"
    dates = [d for d in (item_date(it, year) for it in items) if d]
    if dates:
        return monday_of(min(dates)), "最早事项所在周"
    return monday_of(date.today()), "今天所在周"


def resolve_source(cfg: dict, explicit: str | None) -> Path:
    """确定源文件：优先命令行，其次目录里最新的登记表，最后用配置里的固定路径。"""
    if explicit:
        return Path(explicit)
    p = cfg["paths"]
    folder = p.get("source_dir")
    pattern = p.get("source_pattern", "*登记表.xlsx")
    if folder and Path(folder).is_dir():
        hits = [f for f in Path(folder).glob(pattern)
                if "模板" not in f.name and not f.name.startswith("~$")]
        if hits:
            return max(hits, key=lambda f: f.stat().st_mtime)
    src = (p.get("source") or "").strip()
    if not src:
        raise SystemExit(
            "[错误] 没找到要处理的登记表。三种办法：\n"
            "  1. 命令行指定：python build.py --source 路径/xxx登记表.xlsx\n"
            "  2. 用在线填报：python build.py --doc 你的腾讯文档ID\n"
            "  3. 在 config.local.json 里配 paths.source_dir（放登记表的文件夹）")
    return Path(src)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成班子成员日程表三份版本")
    ap.add_argument("--source", help="登记表路径")
    ap.add_argument("--doc", help="腾讯文档 file_id，从在线填报表格读取（代替 --source）")
    ap.add_argument("--week", help="指定本周周一，如 2026-11-09（默认取事项最早的周）")
    ap.add_argument("--check", action="store_true", help="只体检不生成")
    ap.add_argument("--no-backup", action="store_true", help="不备份源文件")
    ap.add_argument("--baseline", help="指定对比基线日期，如 2026-11-01")
    ap.add_argument("--no-snapshot", action="store_true", help="不读写快照，不标新增")
    ap.add_argument("--first", action="store_true",
                    help="本周首版：不与历史比较，整表不标浅蓝，并把它作为后续比较基准")
    ap.add_argument("--no-next", action="store_true",
                    help="不生成「后续行程」工作表（第二张表）")
    ap.add_argument("--out", help="输出目录（默认用配置里的 output）")
    ap.add_argument("--bulletin", action="store_true",
                    help="只出「邮件版」：发给各部门正副总经理、二级分行行长的发布版。"
                         "不动三份主表，也不改快照与已发布版本")
    ap.add_argument("--mail", action="store_true", help="出表后把结果邮件发给收件人，并推送到手机")
    ap.add_argument("--mail-to", action="append", metavar="邮箱",
                    help="临时指定收件人（可重复，覆盖配置里的 to）")
    ap.add_argument("--mail-dry", action="store_true", help="只演练邮件内容，不真发")
    ap.add_argument("--archive", action="store_true",
                    help="出表后把三份成品按周存到「归档/行领导工作日程表（周区间）/」")
    ap.add_argument("--dedupe", choices=["ask", "merge", "keep"],
                    help="同一场会被多人报名时怎么办：ask=列清单等确认（默认），"
                         "merge=按信息最全的一条合并，keep=都保留")
    ap.add_argument("--no-longterm", action="store_true",
                    help="不读写远期事项库（data/longterm.json）")
    args = ap.parse_args()

    _lt_on = not args.no_longterm

    cfg = load_cfg()
    # 置顶关键词：行办会、党委会这类全体会议不按时间排，放当天第一条
    from sched import core as _core
    _kw = (cfg.get("sort") or {}).get("top_keywords")
    if _kw is not None:
        _core.TOP_KEYWORDS = tuple(x for x in _kw if x)
    # 排序口径（全天/半天内「李书记参加优先」的判定关键词）
    _core.configure_sort(cfg)
    year = int(cfg.get("year") or date.today().year)
    ppl_cfg = cfg.get("people", {})
    leader_label = cfg.get("outputs", {}).get("leader_label", "领导版")
    leader_col = ppl_cfg.get("leader_column") or "李行长参加"
    li_keys = ppl_cfg.get("leader_keys") or None
    optional_people = tuple(ppl_cfg.get("optional", []) or [])
    default_title = cfg.get("doc", {}).get("title") or "班子成员日程表"
    sum_name = cfg.get("doc", {}).get("sum_sheet", "汇总")

    doc_id = args.doc or cfg.get("doc", {}).get("file_id") or ""
    stats: list = []

    # ---------- 取数：本地源与云文档可以同时给 ----------
    # 只给 --source      -> 全部按本地产出（原有用法）
    # 只给 --doc         -> 全部按云文档产出（原有用法）
    # 两个都给           -> 本地是本周定稿，云文档补后续行程（新）
    from sched import merge
    local_items: list = []
    doc_items: list = []
    note = ""
    src = None
    use_local = bool(args.source) or not doc_id

    if use_local:
        src = resolve_source(cfg, args.source)
        if not src.exists():
            print(f"[错误] 找不到源文件：{src}")
            return 2
        wb = openpyxl.load_workbook(src)
        # 第一张就是本周表（后面的「后续行程」不参与读取）
        local_items, note, _meta = read_items(wb.worksheets[0], cfg)
        if not local_items:
            print(f"[错误] {src.name} 的表体没有事项")
            return 2
        print(f"读取本地：{src.name}（{len(local_items)} 条）")

    if doc_id:
        if not merge.tc.ready()[0]:
            print(f"[错误] 腾讯文档连接器不可用：{merge.tc.ready()[1]}")
            return 2
        print(f"读取在线填报：{doc_id}")
        doc_items, warns, stats = merge.read_doc(
            doc_id, year=year, sum_name=sum_name,
            leader_col=leader_col, li_keys=li_keys)
        fills = [s for s in stats if s.get("valid")]
        skips = [s for s in stats if not s.get("valid")]
        for s in fills:
            print(f"  {s['sheet']}：{s['count']} 条")
        if skips:
            print(f"  （另有 {len(skips)} 张非填报表未读取："
                  f"{'、'.join(s['sheet'] for s in skips)}）")
        for w in warns:
            print(f"  [提醒] {w}")
        if not doc_items:
            if use_local:
                print("  （云文档里还没有提前填报，下周工作表会是空的）")
            else:
                if not fills:
                    print("[错误] 文档里没找到任何填报表（表头需含 日期、时间、事项 三列）")
                else:
                    print("[错误] 填报表都是空的，没有可生成的内容")
                return 2
        if not note:
            note = cfg.get("doc", {}).get("note", "")

    items = sort_items(local_items + doc_items)

    # ---------- 文字润色 ----------
    # 只整理「说法」：称谓补全、部门后面的人名换成「负责人」、去掉开头的动词。
    # 时间、地点、日期、参会人名单一律不动，吃不准的原样留着。
    bare = polish.unknown_terms(items)
    touched = polish.apply_all(items, cfg)
    if touched:
        print(f"\n文字润色：{len(touched)} 条（称谓补全 / 部门去人名 / 去动词前缀）")
    if bare:
        print("  这几处称呼没有把握，原样留着，请你顺手看一眼：")
        for word, who in bare[:8]:
            print(f"    · {word}　（{who or '他人'}报送）")

    # ---------- 套用学到的写法 ----------
    # 老爸手改过、又说不出规则的，逐字记在 data/learn.json 里。
    # 这里在润色之后套用——记的是润色后的样子，顺序不能反。
    lrules = learn.load(cfg)
    if (cfg.get("learn") or {}).get("enabled", True):
        lactive = [r for r in lrules if r.get("enabled", True)]
    else:
        lactive = []
    learned = learn.apply_items(items, lactive)
    if learned:
        print(f"\n按你以前的改法自动调整：{len(learned)} 处")
        for it, rule in learned[:6]:
            print(f"    · {learn.describe(rule)}")
        if len(learned) > 6:
            print(f"    …… 另有 {len(learned) - 6} 处")
        try:
            learn.save(lrules, cfg)               # 记下命中次数
        except Exception:                          # noqa: BLE001
            pass

    # ---------- 定周 + 切成本周 / 下周 ----------
    # 双源时不用 current_doc.json 的周，否则本地的本周会被判成"更远的周"
    main_mon, why = resolve_main_week(items, year, args.week, doc_id,
                                      allow_hint=not use_local)
    next_mon = main_mon + timedelta(days=7)
    tag = tag_of_week(main_mon)
    next_tag = tag_of_week(next_mon)

    # 这一周还没开始（周五翻页后到周日出的「下周表」）→ 一律按首版处理，不标浅蓝。
    # 老爸 11-28 原话：「为什么还会有更新的蓝色部分，这是下周的基线」。
    # 一周的事一条都还没发生，不存在「今天比昨天改了什么」，拿前一天的表当基线
    # 只会把同事的正常补填全刷成蓝，等于噪声。11-21（周六）也踩过同一条。
    if not args.first and main_mon > date.today():
        print(f"\n[首版] 本周（{tag}）还没开始，自动按首版处理，不标浅蓝")
        args.first = True

    # ---------- 远期事项库：把落在「本周+下周」窗口里的条目补回来 ----------
    # 老爸 11-18：「以后这种日期较远的项目都帮我记录下来，然后接续填报到
    # 后面的每周记录中去。」补的时候跟云文档现有条目按（日期+标题）去重，
    # 云文档里有就以云文档为准 —— 库只兜底，不会重复出行。
    _lt_back: list = []
    if _lt_on:
        _lt_src = local_items if (use_local and doc_id) else items
        _lt_back = longterm.augment(_lt_src, main_mon, cfg, year)
        if _lt_back:
            print(f"\n[远期库] 带入 {len(_lt_back)} 条（日期落在本周/下周）：")
            for it in _lt_back:
                print(f"  + {item_date(it, year)}  {it.text[:26]}")

    if use_local and doc_id:
        # 双源：本地出本周，云文档的内容一律当「后续行程」
        # （云文档里写的日期可能跨到再下一周，那也是后续安排，不该丢）
        local_items = local_items + _lt_back
        main_items, local_next, far_items = split_by_week(local_items, main_mon, year)
        next_items = sort_items(local_next + doc_items)
    else:
        items = items + _lt_back
        main_items, next_items, far_items = split_by_week(items, main_mon, year)

    # ---------- 第二张表：本周之后的全部行程 ----------
    # 老爸 2026-11-21：「第二个 sheet 改成显示当周之后的所有行程，按时间排序」。
    # 原来只放「下周」那 7 天，12 月的论坛、大会得等到落进下周才看得见，
    # 年底这种提前一两个月定下来的事在表里长期隐身。现在把这些一律并进来。
    later_items = sort_items(next_items + far_items)
    # 日期格写「下周」的那几种（没定周几），语义上是最靠近的一周，
    # 但解析不出日期会被排到最末，比 12 月的大会还靠后，看着不对。
    # 这里把它们拎到最前面，其余仍按日期升序。
    later_items = ([it for it in later_items if getattr(it, "next_hint", False)]
                   + [it for it in later_items if not getattr(it, "next_hint", False)])

    # ---------- 远期事项库：把更远的存起来，等它落到本周/下周再补 ----------
    # 老爸 11-18：年底的论坛、大会这种日期远的项目要「接续填报」，
    # 不能因为这一版看不见就丢掉。
    if _lt_on and far_items:
        far_fresh = longterm.absorb(far_items, year)
        longterm.prune()
        if far_fresh:
            print(f"\n[远期库] 记事 {len(far_fresh)} 条（日期还远，到那周自动补进表）：")
            for r in far_fresh:
                print(f"  · {r['date']}  {r['text'][:26]}")

    # ---------- 同一场会被多人分别报名 ----------
    # 默认只列清单不合并，等老爸定；--dedupe merge 才真合并，keep 就都留着。
    dcfg = cfg.get("dedupe") or {}
    dmode = (args.dedupe or dcfg.get("mode") or "ask").lower()
    merged_away: list = []
    # 行领导名单喂给 dedupe：「两边点到不同行领导 → 不是同一场会」要用它。
    dedupe.configure((cfg.get("people") or {}).get("extra_leaders"))
    groups = dedupe.find_groups(main_items) if main_items else []
    if groups and dmode != "keep":
        total = sum(len(g) for g in groups)
        print(f"\n[疑似重复] 有 {len(groups)} 组像是同一场会，共 {total} 条：")
        for i, g in enumerate(groups, 1):
            d = g[0].info.day
            day = f"{d[0]}月{d[1]}日" if d else "日期待定"
            print(f"\n  第 {i} 组　{day}　{len(g)} 条")
            for x in g:
                star = "★" if x is g[0] else " "
                t = (x.time_raw or "").replace("\n", " ")
                print(f"   {star} [{x.filler}] {x.text}")
                print(f"         {t}　{x.place or '(地点空)'}")
                print(f"         参会：{(x.people or '(空)').replace(chr(10), ' / ')}")
            print(f"   　建议留：{g[0].text}（信息最全的一条）")
        if dmode == "ask" and not args.check:
            print("\n先不出表。你定了之后加 --dedupe merge 合并，或 --dedupe keep 都保留。")
            return 3
        if dmode == "merge":
            main_items, merged_away = dedupe.apply_merge(main_items, groups)
            print(f"\n已合并：{total} 条并为 {len(groups)} 条，"
                  f"本周共 {len(main_items)} 条")
            for main, sub in merged_away:
                who = sub.filler or "他人"
                brief = (sub.people or "").replace("\n", "、").strip()
                print(f"  · 并入「{main.text[:20]}」：{who} 报的 "
                      f"{sub.text[:16]}" + (f"（{brief[:24]}）" if brief else ""))
            print("  （备注列不写合并说明，以上仅供核对）")

    # ---------- 后续行程同样要过一遍去重 ----------
    # 2026-12-10 发现：12-14「全行人工智能专题研讨班」被两份填报表各报了一次，
    # 内容一字不差，但去重只跑了 main_items，于是后续行程里并排两行一模一样的。
    # 判据跟本周完全同一套（dedupe.configure 已在上面注入），只是单独跑一遍。
    later_away: list = []
    if later_items and dmode != "keep":
        lgroups = dedupe.find_groups(later_items)
        if lgroups:
            later_items, later_away = dedupe.apply_merge(later_items, lgroups)
            if later_away:
                print(f"\n[后续行程] 合并掉 {len(later_away)} 条重复报名：")
                for main, sub in later_away:
                    who = sub.filler or "他人"
                    print(f"  · 并入「{main.text[:20]}」：{who} 报的 {sub.text[:16]}")

    meta = {"title": default_title,
            "subtitle": week_range_label(main_mon),
            "tag": tag}
    if not args.week:
        print(f"本周：{tag}（按{why}）")

    print(f"\n本周 {tag}：{len(main_items)} 条，其中 ● {leader_label}参加 "
          f"{sum(1 for i in main_items if i.li)} 条")
    print(f"日期：{week_dates(main_items, year)}")
    print(f"后续行程：{len(later_items)} 条{later_span_label(later_items, year)}"
          f"（本周之后全部，按下周 {next_tag} 起的日期排）")
    if far_items:
        print(f"\n[远期] 其中 {len(far_items)} 条日期在两周以外，本版已列在「后续行程」表里：")
        for it in far_items[:8]:
            print(f"  · {item_date(it, year)}  {it.text[:26]}")
        if _lt_on:
            print("       同时记在远期库，到那一周会自动升到主表。")
        else:
            print("       （远期库已关闭，只在后续行程里显示，不跨周保留。）")

    if not main_items:
        print(f"\n[提醒] 本周 {tag} 没有任何事项，主表会是空表。")

    # 把 ● 的判定依据列出来（只有云文档自动判定的才有依据，本地表的 ● 是原表带的）
    lis = [it for it in main_items if it.li]
    if doc_id and not use_local and lis:
        print("\n● 判定明细（留空按参加人员自动判断）：")
        for it in lis:
            print(f"  · {it.text[:28]:30s} ← {getattr(it, 'li_why', '') or '—'}")

    # ---------- 参加人员排版：行领导独立首行，其余部门逐行 ----------
    if ppl_cfg.get("format", True):
        extra_leaders = tuple(ppl_cfg.get("extra_leaders", []))
        fixed = 0
        for it in items:
            new = format_people(it.people, extra_leaders)
            if new != (it.people or ""):
                it.people = new
                fixed += 1
        if fixed:
            print(f"参加人员排版：整理 {fixed} 条（领导独立成首行）")

    # ---------- 与基线对比，识别新增（只比本周，下周是预告不参与） ----------
    snap_cfg = cfg.get("snapshot", {})
    snap_on = snap_cfg.get("enabled", True) and not args.no_snapshot
    sdir = snapshot_dir(ROOT, snap_cfg.get("dir", "snapshots"))
    today = date.today()
    diff = None

    if snap_on and main_items:
        if args.first:
            print("\n[首版] 本次作为该周第一版，不与历史比较，不标浅蓝")
        else:
            base, base_path = latest_baseline(sdir, today, tag, args.baseline)
            if base is None:
                if args.baseline:
                    print(f"\n[对比] 找不到 {args.baseline} 的快照，本次不标新增")
                else:
                    print("\n[对比] 本周首次生成（无历史快照），全部作为基线，不标新增")
                manual = sum(1 for i in items if i.status == "new")
                if manual:
                    print(f"       源表里手工标蓝的 {manual} 条暂按原样保留")
            else:
                mark_mod = snap_cfg.get("mark_modified", True)
                mark_dtl = snap_cfg.get("mark_detail_changes", False)
                base_label = base.get("date", base_path.stem)
                if base.get("_today_first"):
                    base_label += "（今日起点）"
                    # 当天已经出过表时，「今日起点」是今早那版，跟它比只标今天之后的新变化。
                    # 周中老爸要的是「跟前一天比」（蓝格反映相对昨天发布的全部变化），
                    # 所以这里明说一句，省得又对着控制台猜为什么蓝少了。
                    if (sdir / f"{today.isoformat()}__{tag}.json").exists():
                        prev = today - timedelta(days=1)
                        print("\n[提示] 今天已经出过表，本次以「今日起点」为基线，只标今天之后的新变化；")
                        print(f"       要跟前一版比，请加 --baseline {prev.isoformat()}")
                diff = compare(base["items"], main_items,
                               threshold=snap_cfg.get("similarity", 0.75),
                               baseline_date=base_label)
                rtbd = [not is_confirmed(it) for it in main_items]
                apply_diff(main_items, diff, mark_modified=mark_mod,
                           real_tbd=rtbd, mark_detail=mark_dtl)
                print()
                print(diff.report(main_items, mark_modified=mark_mod,
                                  mark_detail=mark_dtl, real_tbd=rtbd))
                if merged_away:
                    names = "、".join(sub.text for _, sub in merged_away[:6])
                    print(f"  （上面的「消失」里，有 {len(merged_away)} 条是本次合并掉的，"
                          f"不算误删：{names}）")

    problems = validate(main_items, note, year) if main_items else []
    if problems:
        print("\n[体检未通过]")
        for p in problems:
            print("  -", p)
        if args.check:
            return 1
        print("\n仍生成，但请核对以上问题。")
    else:
        print("\n体检：通过")

    # ---------- 汇总 Sheet 与保护（有云文档就做） ----------
    if doc_id:
        try:
            ids = {s["sheet_name"]: s["sheet_id"] for s in merge.tc.sheet_list(doc_id)}
            if sum_name in ids:
                merge.write_sum(doc_id, ids[sum_name], main_items,
                                next_items=later_items,
                                next_label=f"【{LATER_SHEET}】")
                print(f"汇总 Sheet 已同步（本周 {len(main_items)} 行"
                      f" + {LATER_SHEET} {len(later_items)} 行）")
        except Exception as e:  # noqa: BLE001
            print(f"  [提醒] 汇总 Sheet 同步失败：{e}")

        pc = cfg.get("protect", {})
        if pc.get("enabled", True):
            try:
                print("\n保护范围检查：")
                pst = protect.ensure(
                    doc_id, sum_name=pc.get("sum_sheet", sum_name),
                    rows=pc.get("rows", 1), cols=pc.get("cols", 20))
                if pst["added"]:
                    print(f"  → 已给 {pst['added']} 张填报表补上表头锁")
                else:
                    print("  → 填报表都已加锁，无需变动")
            except Exception as e:  # noqa: BLE001
                print(f"  [提醒] 保护范围检查失败（不影响出表）：{e}")

        # 双源时云文档只承担"后续行程"，不该催本周的填报人
        audit_problems = [] if use_local else merge.audit(
            main_items, [s["sheet"] for s in stats if s.get("valid")],
            optional=optional_people, next_items=later_items)
        if audit_problems:
            print("\n[填报提醒]")
            for p in audit_problems:
                print("  -", p)

    if args.check:
        return 0 if not problems else 1

    out_dir = resolve_out_dir(cfg, args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 只有用本地源文件时才备份；云文档模式下 src 为 None，源数据在线上
    if not args.no_backup and src is not None:
        bdir = ROOT / cfg["paths"]["backup_dir"]
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = bdir / f"登记表_{stamp}.xlsx"
        shutil.copy2(src, dst)
        print(f"备份：{dst.name}")

    # ---------- 邮件版（发布版）：手动触发，只出这一份 ----------
    # 老爸 2026-11-21 定：每周一上午、每周三下午发给各部门正副总经理和
    # 二级分行行长。三份主表一个字节都不动，也不碰快照和「已发布版本」，
    # 免得上午出一份邮件版，下午正常出表时基线被顶掉。
    if args.bulletin:
        return make_bulletin(cfg, main_items, main_mon, today, tag, out_dir, diff)

    # ---------- 出表：第 1 张本周，第 2 张「后续行程」 ----------
    next_note = cfg.get("doc", {}).get("note_next") or note
    extra = []
    if not args.no_next:
        extra.append((
            LATER_SHEET, later_items,
            f"{LATER_SHEET}{later_span_label(later_items, year)}", next_note,
            "本周之后暂无已知事项，本周五收集下周安排后补齐。",
        ))

    produced = []
    locked = []
    for mode, suffix, key in modes_of(cfg):
        wb_out = build(main_items, note, meta, mode, cfg, extra=extra)
        name = file_name(key, suffix, cfg, default_title, today, tag)
        path = out_dir / name
        if not save_xlsx(wb_out, path):
            locked.append(name)
            print(f"写入失败（文件正被占用）：{name}")
            continue
        produced.append(path)
        print(f"生成：{name}")

    for line in take_notes():
        print(f"  [版式] {line}")

    if locked:
        print("\n[错误] 下面这些文件正被占用，无法写入：")
        for n in locked:
            print("  -", n)
        print("       常见原因：Excel/WPS 打开着；或预览窗口开着这份 xlsx。")
        print("       关掉后重新运行一次即可（不想改文件时用「只读方式打开」）。")
        if not produced:
            return 3

    li_items = [it for it in main_items if it.li]
    li_problems = check_li(main_items, li_items, leader_label)
    if li_problems:
        print(f"\n[{leader_label}版自检]")
        for p in li_problems:
            print("  -", p)

    # ---------- 存快照 + 归档当天最终版 ----------
    if snap_on and main_items:
        rep = diff.report(main_items,
                          mark_modified=snap_cfg.get("mark_modified", True),
                          mark_detail=snap_cfg.get("mark_detail_changes", False)) if diff else (
            "本周首版，未标新增（首版无可比对象）。" if args.first else
            "本周首次生成，全部作为基线，未标新增。")
        src_label = src.name if src else f"腾讯文档 {doc_id}"
        rep = f"生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}\n源文件：{src_label}\n\n" + rep
        sp = save_snapshot(sdir, today, tag, src_label, main_items, report=rep,
                           force_first=bool(args.first))
        print(f"\n快照：{sp.name}（{len(main_items)} 条）")
        if snap_cfg.get("archive_output", True):
            adir = archive_dir(sdir, today, tag)
            adir.mkdir(parents=True, exist_ok=True)
            for f in produced:
                shutil.copy2(f, adir / f.name)
            print(f"当天最终版归档：{adir}")

    if locked and produced:
        print(f"\n完成 {len(produced)} 个，另有 {len(locked)} 个因文件被占用未写入。")
    else:
        print(f"\n完成，共 {len(produced)} 个文件，输出目录：{out_dir}")

    # ---------- 按周归档成品 ----------
    if args.archive and produced:
        from sched import weekly
        ar = weekly.archive_week(produced, tag, cfg)
        if ar["dir"]:
            print(f"\n归档：{ar['dir']}")
            print(f"  {len(ar['copied'])} 个文件已存入这一周的文件夹")
            for old, new in ar.get("renamed") or []:
                print(f"    改名：{old} -> {new}")
            if ar["skipped"]:
                print("  [提醒] 未归档：" + "、".join(ar["skipped"]))
        else:
            print("\n归档：已在配置里关闭，跳过")

    # ---------- 标记已发布版本 ----------
    # 出表会同步云端「汇总」Sheet，云文档的修改时间因此变化；
    # 若只在这时发邮件才绑定，没发邮件的那些次就会被监测误判成同事的改动。
    if produced:
        bind_published()

    # ---------- 发邮件 + 推送到手机 ----------
    if (args.mail or args.mail_dry) and produced:
        if mail_and_notify(cfg, args, produced, default_title, tag, main_mon,
                           main_items, li_items, leader_label, dry=args.mail_dry):
            return 0
        return 4
    return 0


def make_bulletin(cfg: dict, items: list, mon: date, today: date,
                  tag: str, out_dir: Path, diff=None) -> int:
    """生成「邮件版」：发给各部门正副总经理、二级分行行长的发布版。

    只读不写：不存快照、不绑发布版本、不归档，三份主表也不重出。
    """
    bcfg = cfg.get("bulletin") or {}
    # 只把「真新增」标蓝；有 diff 就按它的 new_idx，没有就交给 status
    new_ids = ({id(items[j]) for j in diff.new_idx if 0 <= j < len(items)}
               if diff is not None else None)
    lines = bulletin.build_lines(items, cfg, new_ids=new_ids)
    if not lines:
        print("\n[邮件版] 本周还没有带日期的安排，暂时出不了。")
        return 0

    name = (bcfg.get("name")
            or "南京分行行领导日程表（{tag}）-邮件版.xlsx").format(tag=tag)
    path = out_dir / name
    span = bulletin.span_text(mon)
    note = bcfg.get("source_note") or (
        f"来源：{today.month}月{today.day}日登记表。"
        "事项和参与信息按原表整理；材料准备及备注未纳入此发布版。")
    title = bcfg.get("title") or bulletin.DEFAULT_TITLE

    n = bulletin.render(lines, span=span, source_note=note, path=path,
                        year=mon.year, title=title, subtitle=span)
    days = len({ln.day for ln in lines if ln.day})
    leaders = len({ln.leader for ln in lines})
    print(f"\n[邮件版] {span}")
    print(f"  本周事项 {len(items)} 条 → 按行领导展开 {n} 条安排，"
          f"{days} 天、{leaders} 位行领导")
    tbd = sum(1 for ln in lines if ln.tbd)
    new = sum(1 for ln in lines if ln.new)
    print(f"  待定（淡黄）{tbd} 条　新增（淡蓝）{new} 条")
    print(f"生成：{name}")
    print(f"  位置：{path}")
    return 0


def bind_published() -> None:
    """把刚生成的这一版记作「已发布版本」，作为改动监测的比对基线。"""
    try:
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "watch.py"), "--bind"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        tail = (r.stdout or "").strip().splitlines()
        if r.returncode == 0 and tail:
            print("  " + tail[-1])
        elif r.returncode != 0:
            print(f"  [提醒] 发布版本标记失败：{(r.stderr or '').strip()[:120]}")
    except Exception as e:                       # noqa: BLE001
        print(f"  [提醒] 发布版本标记失败：{e}")


def mail_and_notify(cfg: dict, args, produced: list, title: str, tag: str,
                    mon: date, main_items: list, li_items: list,
                    leader_label: str, dry: bool = False) -> bool:
    """把出表结果发邮件，成功后推到手机。返回是否成功。"""
    from sched import mailer, notify

    mcfg = cfg.get("mail") or {}
    to = [a for a in (args.mail_to or mcfg.get("to") or []) if a]

    # 第一次用：一个收件人都没有，直接把配置向导拉起来，免得还要翻文档
    if not to:
        if dry:
            print("\n还没设置收件人，本次只预览不发。")
            print("  一次性配置：python tools/setup_mail.py")
            print("  临时指定：  --mail-to 你的邮箱@example.com")
            return True
        print("\n还没设置收件人，先花一分钟配一下（只做一次）")
        print("-" * 40)
        import subprocess
        subprocess.run([sys.executable, str(ROOT / "tools" / "setup_mail.py")])
        cfg = load_cfg()
        mcfg = cfg.get("mail") or {}
        to = [a for a in (mcfg.get("to") or []) if a]
        print("-" * 40)
        if not to:
            print("[跳过] 仍然没有收件人，本次只出表不发邮件。")
            return True

    cc = [a for a in (mcfg.get("cc") or []) if a]

    # attach: "all" 或 ["登记表", "打印版", "李行长"] 这种按文件名后缀挑
    picks = mcfg.get("attach") or "all"
    if picks == "all":
        att = list(produced)
    else:
        att = [p for p in produced if any(p.stem.endswith(f"-{k}") for k in picks)] or list(produced)

    span = week_range_label(mon)          # 形如（11.2-11.8），自带全角括号
    n, nli = len(main_items), len(li_items)
    name_list = "\n".join(f"  - {p.name}" for p in att)
    body = (
        f"班子成员日程表{span}已生成。\n\n"
        f"事项合计 {n} 项，其中{leader_label}参加 {nli} 项。\n\n"
        f"附件 {len(att)} 个：\n{name_list}\n\n"
        f"说明：待定日程以「黄色」标注，时间地点以最终通知为准；"
        f"当日更新的日程以「浅蓝色」标注。\n"
        f"周区间：{tag}\n"
        f"生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}\n"
    )
    subject = (mcfg.get("subject") or "南京分行班子成员日程表（{tag}）").format(tag=tag, span=span)

    print("\n发邮件：")
    print(f"  收件人：{'、'.join(to) or '(未配置)'}")
    print(f"  附件：{'、'.join(p.name for p in att)}")
    if dry:
        print("\n----- 邮件预览 -----")
        print(f"主题：{subject}")
        print(f"正文：\n{body}")
        print("-" * 40)
    res = mailer.send(to, subject, body, attachments=att, cc_addrs=cc, dry_run=dry)
    if not res["ok"]:
        print(f"  [失败] {res['msg']}")
        notify.push("日程表邮件发送失败",
                    f"{span} 日程表已生成但邮件没发出去。\n原因：{res['msg']}\n"
                    f"文件位置：{produced[0].parent}", verbose=True)
        return False

    print(f"  [成功] {res['msg']}")

    if dry:
        return True

    # 邮件发成功 → 推手机
    ncfg = cfg.get("notify") or {}
    if ncfg.get("enabled", True):
        msg = (f"本周{span}\n"
               f"事项 {n} 项，{leader_label} {nli} 项\n"
               f"邮件已发至 {'、'.join(to)}\n"
               f"附件 {len(att)} 个 · {datetime.now():%H:%M}")
        print("推送到手机：")
        pr = notify.push(ncfg.get("title", "日程表已发送"), msg,
                         channels=ncfg.get("channels") or None, verbose=True)
        if not pr["ok"]:
            print("  [提醒] 没有一个推送通道成功，邮件本身已发出，结果只记在 logs/notify.log")

    # 这一版算"已发布版本"的绑定放在 main 里统一做（不管有没有发邮件），
    # 否则不发邮件的出表会被改动监测误判成同事的改动。
    return True



if __name__ == "__main__":
    sys.exit(main())
