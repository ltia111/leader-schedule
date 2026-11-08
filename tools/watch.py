# -*- coding: utf-8 -*-
"""云文档改动监测 —— 看“交出去的那一版”之后，别人又改了什么。

思路（省调用的关键）：
    第一步只查文件元信息（1 次接口调用），拿 `last_modify_time`。
    跟“已发布版本”的时间戳一样 → 没人动过，直接结束。
    不一样 → 才去读 8 张人员表（约 9 次调用），跟已发布版本的快照逐条比，
    算出新增/修改/消失了哪几条，然后发邮件提醒。

三个锚点，互不覆盖：
    published.modify_time   最后一次出表发邮件时的文档时间戳（判断“有没有新改动”）
    notified_modify_time    最后一次已经提醒过的时间戳（避免同一次改动反复轰炸）
    快照文件                 已发布版本的内容（判断“改了哪几条”）

用法：
    python tools/watch.py --check          # 单次检测（计划任务调这个）
    python tools/watch.py --check --mail   # 检测到变化就发邮件
    python tools/watch.py --bind           # 把当前文档状态认作“已发布版本”
    python tools/watch.py --ack            # 把当前改动记为“已知”，不再提醒
    python tools/watch.py --status         # 看状态与累计调用次数
    python tools/watch.py --report         # 强制全量比对并打印（不写状态、不发信）
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sched import mailer, merge                              # noqa: E402
from sched import tcloud as tc                               # noqa: E402
from sched.snapshot import compare                           # noqa: E402

STATE = ROOT / "data" / "watch_state.json"
LOCK = ROOT / "data" / "watch.lock"
LOGDIR = ROOT / "logs"
LOGFILE = LOGDIR / "watch.log"
TASK_NAME = "日程表-云文档变更监测"


# ---------------------------------------------------------------- 基础工具

def _merge(base: dict, extra: dict) -> dict:
    """逐层合并，让 config.local.json 只覆盖它写到的键，不把整段冲掉。"""
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_cfg() -> dict:
    cfg = {}
    base = ROOT / "config.json"
    if base.exists():
        cfg = json.loads(base.read_text(encoding="utf-8"))
    local = ROOT / "config.local.json"
    if local.exists():
        try:
            _merge(cfg, json.loads(local.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            pass
    return cfg


def load_state() -> dict:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"doc": "", "published": {}, "notified_modify_time": 0,
            "stats": {"checks": 0, "calls": 0, "last_check": "", "month": ""}}


def save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def log(msg: str) -> None:
    LOGDIR.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    with open(LOGFILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def _count_call(st: dict, n: int = 1) -> None:
    s = st.setdefault("stats", {})
    month = datetime.now().strftime("%Y-%m")
    if s.get("month") != month:
        s["month"], s["calls"] = month, 0
    s["calls"] = s.get("calls", 0) + n


def doc_meta(doc: str) -> dict:
    """文件元信息：1 次调用，含 last_modify_time / last_modify_name。"""
    return tc.call("tencent-docs", "manage.query_file_info", {"file_id": doc})


def ts_text(ms) -> str:
    try:
        v = int(ms)
    except (TypeError, ValueError):
        return "未记录"
    if v <= 0:
        return "未记录"
    try:
        return datetime.fromtimestamp(v / 1000).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return "未记录"


def latest_snapshot() -> Path | None:
    """最近一次出表写下的快照（排除 __first 副本与 collect_ 快照）。"""
    cands = [p for p in (ROOT / "snapshots").glob("*.json")
             if "__first" not in p.name and not p.name.startswith("collect_")]
    if not cands:
        return None
    return max(cands, key=lambda p: p.stat().st_mtime)


def find_published_snapshot(st: dict) -> Path | None:
    """已发布版本对应的快照文件。优先用状态里记的，其次找最新一份。"""
    rec = (st.get("published") or {}).get("snapshot")
    if rec:
        p = ROOT / rec
        if p.exists():
            return p
    return latest_snapshot()


def snapshot_items(path: Path | None) -> list:
    if not path or not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("items", [])
    except json.JSONDecodeError:
        return []


# ---------------------------------------------------------------- 报告

def render_report(meta: dict, base_rec: dict, diff, cur: list) -> tuple[bool, str]:
    """把差异整理成给人看的文字。返回 (是否有实质变化, 正文)。"""
    n_new = len(diff.new_idx)
    n_mod = len(diff.modified)
    n_del = len(diff.deleted)
    has = bool(n_new or n_mod or n_del)

    head = [
        f"检测时间：{datetime.now():%Y-%m-%d %H:%M}",
        f"文档最后修改：{ts_text(meta.get('last_modify_time'))}"
        f"（{meta.get('last_modify_name') or '未知'}）",
        f"对比基线：已发布版本 {base_rec.get('at') or '（未知）'}"
        f"，{base_rec.get('count') or diff.baseline_count} 条",
        f"当前文档：{len(cur)} 条",
        "",
        f"本次变化：新增 {n_new} 条　修改 {n_mod} 条　消失 {n_del} 条",
    ]
    if not has:
        head.append("")
        head.append("结论：文档被打开/编辑过，但内容与已发布版本一致（可能是格式改动或改了又撤消）。")
        return False, "\n".join(head)

    body = []
    if diff.new_idx:
        body.append("")
        body.append("【新增】这些是已发布版本里没有的")
        for j in sorted(diff.new_idx):
            it = cur[j]
            body.append(f"  + {it.info.day and '%02d-%02d' % it.info.day or '--'}  "
                        f"{it.text}　[{getattr(it, 'filler', '') or ''}]")

    if diff.modified:
        body.append("")
        body.append("【修改】")
        for j, why in diff.modified:
            it = cur[j]
            body.append(f"  ~ {it.info.day and '%02d-%02d' % it.info.day or '--'}  "
                        f"{it.text}　[{getattr(it, 'filler', '') or ''}]  ← {why}")

    if diff.deleted:
        body.append("")
        body.append("【消失】已发布版本里有、现在没了")
        for r in diff.deleted:
            body.append(f"  - {r.get('day') or '--'}  {r.get('text')}")

    tail = [
        "",
        "—" * 30,
        "这封只是提醒，不会自动改任何文件。",
        "要更新交给领导的材料，跑一次 build.py --doc <文档> --mail 并重发即可；",
        "如果这些改动你已知晓、决定不重发，运行 tools/watch.py --ack 就不再提醒。",
    ]
    return True, "\n".join(head + body + tail)


# ---------------------------------------------------------------- 子命令

def cmd_bind(doc: str, st: dict) -> int:
    meta = doc_meta(doc)
    _count_call(st)
    snap = latest_snapshot()
    items = snapshot_items(snap)
    st["doc"] = doc
    st["published"] = {
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "modify_time": int(meta.get("last_modify_time") or 0),
        "by": meta.get("last_modify_name") or "",
        "snapshot": str(snap.relative_to(ROOT)).replace("\\", "/") if snap else "",
        "count": len(items),
    }
    st["notified_modify_time"] = int(meta.get("last_modify_time") or 0)
    save_state(st)
    log(f"已绑定发布版本：{st['published']['at']}　{len(items)} 条　"
        f"快照 {snap.name if snap else '（无）'}　"
        f"文档修改于 {ts_text(meta.get('last_modify_time'))}（{meta.get('last_modify_name')}）")
    return 0


def cmd_ack(doc: str, st: dict) -> int:
    meta = doc_meta(doc)
    _count_call(st)
    st["notified_modify_time"] = int(meta.get("last_modify_time") or 0)
    save_state(st)
    log(f"已把当前改动记为已知，不再提醒（文档修改于 "
        f"{ts_text(meta.get('last_modify_time'))}）")
    return 0


def cmd_status(st: dict) -> int:
    pub = st.get("published") or {}
    s = st.get("stats") or {}
    print("文档　　：", st.get("doc") or "（未绑定）")
    print("已发布版本：", pub.get("at") or "（无，先跑 --bind）",
          f"｜{pub.get('count', 0)} 条",
          f"｜文档修改于 {ts_text(pub.get('modify_time'))}（{pub.get('by') or '未知'}）")
    print("快照文件　：", pub.get("snapshot") or "（无）")
    print("已提醒至　：", ts_text(st.get("notified_modify_time")))
    print("累计检查　：", s.get("checks", 0), "次　本月接口调用：", s.get("calls", 0), "次")
    print("上次检查　：", s.get("last_check") or "（还没跑过）")
    if LOGFILE.exists():
        print("日志文件　：", LOGFILE)
    return 0


def cmd_report(doc: str, st: dict) -> int:
    meta = doc_meta(doc)
    _count_call(st)
    snap = find_published_snapshot(st)
    base_rec = st.get("published") or {"at": str(snap.name if snap else ""), "count": 0}
    cur, _warns, _stats = merge.read_doc(doc, int(load_cfg().get("year") or datetime.now().year))
    _count_call(st, 9)
    diff = compare(snapshot_items(snap), cur, baseline_date=base_rec.get("at", ""))
    _has, text = render_report(meta, base_rec, diff, cur)
    print(text)
    return 0


def cmd_check(doc: str, st: dict, want_mail: bool) -> int:
    cfg = load_cfg()
    wcfg = cfg.get("watch") or {}

    # 时段控制：不在工作时段直接退出，一次接口都不调
    hours = wcfg.get("hours") or [8, 21]
    now_h = datetime.now().hour
    if not (int(hours[0]) <= now_h < int(hours[1])):
        print(f"当前 {now_h} 点，不在监测时段 {hours[0]}-{hours[1]} 点内，跳过")
        return 0

    # 防重入：上一次还没跑完就跳过（接口慢时不至于堆起来）
    if LOCK.exists():
        age = datetime.now().timestamp() - LOCK.stat().st_mtime
        if age < 600:
            print("上一次检测还在进行，跳过这一轮")
            return 0
        LOCK.unlink(missing_ok=True)
    LOCK.write_text(str(datetime.now()), encoding="utf-8")

    try:
        pub = st.get("published") or {}
        if not (pub.get("at") or pub.get("snapshot")):
            log("[跳过] 还没绑定发布版本，先跑一次 tools/watch.py --bind")
            return 0

        meta = doc_meta(doc)
        _count_call(st)
        st.setdefault("stats", {})["checks"] = st["stats"].get("checks", 0) + 1
        st["stats"]["last_check"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cur_ts = int(meta.get("last_modify_time") or 0)
        pub_ts = int(pub.get("modify_time") or 0)
        notified = int(st.get("notified_modify_time") or 0)

        if cur_ts == pub_ts:
            save_state(st)
            print(f"无变化（文档最后修改仍为 {ts_text(cur_ts)}）")
            return 0
        if cur_ts == notified:
            save_state(st)
            print(f"改动已提醒过（{ts_text(cur_ts)}），本轮不重复")
            return 0

        # 有变化，全量读一遍算差异
        year = int(cfg.get("year") or datetime.now().year)
        cur, _warns, _stats = merge.read_doc(doc, year)
        _count_call(st, 9)
        snap = find_published_snapshot(st)
        diff = compare(snapshot_items(snap), cur, baseline_date=pub.get("at", ""))
        has, text = render_report(meta, pub, diff, cur)

        st["notified_modify_time"] = cur_ts
        save_state(st)
        log(f"检测到改动：新增 {len(diff.new_idx)}、修改 {len(diff.modified)}、"
            f"消失 {len(diff.deleted)}　（{ts_text(cur_ts)} {meta.get('last_modify_name')}）")

        if not has:
            log("内容与已发布版本无实质差异，不发送提醒")
            return 0

        if want_mail:
            # 提醒只发管理员自己，绝不抄送领导——这是内部预警，不是对外材料
            to = wcfg.get("mail_to") or (cfg.get("mail") or {}).get("to") or []
            if not to:
                log("[警告] config 里没有收件人，跳过发信")
                return 0
            subject = f"【提醒】日程表有改动（{pub.get('at', '')[:10]} 之后）"
            res = mailer.send(to, subject, text)
            log(f"提醒邮件：{'已发送' if res.get('ok') else '失败'}　{res.get('msg')}　"
                f"收件人 {'、'.join(to)}")
        else:
            log("（未加 --mail，只记录不发送）")
        return 0
    finally:
        LOCK.unlink(missing_ok=True)


def cmd_install(py: str, script: Path) -> int:
    """注册 Windows 计划任务，每 15 分钟跑一次 --check --mail。"""
    import os
    cmd = f'"{py}" "{script}" --check --mail'
    user = os.environ.get("USERNAME", "")
    args = ["schtasks", "/Create", "/TN", TASK_NAME, "/TR", cmd,
            "/SC", "MINUTE", "/MO", "15", "/F"]
    if user:
        args += ["/RU", user, "/IT"]      # 只在本人登录时运行，不需要存密码
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="gbk",
                           errors="replace")
    except OSError as e:
        print("注册失败：", e)
        return 1
    if r.returncode == 0:
        print(f"已注册计划任务「{TASK_NAME}」，每 15 分钟检查一次。")
        print("查看/删除：schtasks /Query /TN \"" + TASK_NAME + "\"　或　--uninstall")
        return 0
    print("注册失败，可手动在「任务计划程序」里新建：")
    print("  触发器：每天 08:00 起每 15 分钟，持续时间 13 小时")
    print("  操作：启动程序 " + cmd)
    print("  输出：", (r.stderr or r.stdout or "").strip()[:300])
    return 1


def cmd_uninstall() -> int:
    r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                       capture_output=True, text=True, encoding="gbk", errors="replace")
    print("已删除计划任务" if r.returncode == 0 else f"删除失败：{(r.stderr or '').strip()[:200]}")
    return 0 if r.returncode == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="云文档改动监测")
    ap.add_argument("--doc", help="文档 ID，默认取 config 里的 doc.file_id")
    ap.add_argument("--check", action="store_true", help="单次检测（默认动作）")
    ap.add_argument("--mail", action="store_true", help="检测到变化时发邮件")
    ap.add_argument("--bind", action="store_true", help="把当前状态认作已发布版本")
    ap.add_argument("--ack", action="store_true", help="把当前改动记为已知，不再提醒")
    ap.add_argument("--status", action="store_true", help="查看状态")
    ap.add_argument("--report", action="store_true", help="强制全量比对并打印")
    ap.add_argument("--install", action="store_true", help="注册计划任务（每 15 分钟）")
    ap.add_argument("--uninstall", action="store_true", help="删除计划任务")
    args = ap.parse_args(argv)

    if args.install:
        return cmd_install(sys.executable, Path(__file__).resolve())
    if args.uninstall:
        return cmd_uninstall()

    st = load_state()
    doc = args.doc or (load_cfg().get("doc") or {}).get("file_id") or st.get("doc")
    if not doc:
        print("没有文档 ID，用 --doc 指定，或在 config.json 的 doc.file_id 里配置")
        return 2

    if args.status:
        return cmd_status(st)
    if args.bind:
        return cmd_bind(doc, st)
    if args.ack:
        return cmd_ack(doc, st)
    if args.report:
        return cmd_report(doc, st)
    return cmd_check(doc, st, args.mail or bool((load_cfg().get("watch") or {}).get("notify_mail")))


if __name__ == "__main__":
    sys.exit(main())
