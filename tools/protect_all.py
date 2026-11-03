# -*- coding: utf-8 -*-
"""给文档里所有填报表补「表头锁」。

平时不用手动跑——build.py 读在线填报表格时会自动调用 sched.protect.ensure()。
只有人员变动、或同事反馈"改不了字"时，才需要单独跑这个脚本。

用法：
    python tools/protect_all.py <file_id>
    python tools/protect_all.py <file_id> --unlock    # 把整表锁降级成只锁表头

规则：
  - 只锁前 N 行（默认第 1 行表头），正文完全放开，协作者能填能加行。
  - 「汇总」和下划线开头的表不动。
  - 「是不是填报表」按表头判断（含 日期/时间/事项 三列），不看 Sheet 名。

注意：接口只能建"创建者可编辑、其他协作人只读"的范围，
"指定某个成员可编辑"必须人工在网页端设置，API 做不到。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sched import protect, tcloud as tc  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="给所有填报表补表头锁")
    ap.add_argument("file_id", help="腾讯文档 file_id")
    ap.add_argument("--sum", default="汇总", help="汇总表名，默认「汇总」")
    ap.add_argument("--rows", type=int, default=1, help="锁前几行，默认 1（表头）")
    ap.add_argument("--cols", type=int, default=20, help="锁到第几列，默认 20")
    ap.add_argument("--unlock", action="store_true",
                    help="把整表锁降级成只锁表头（同事改不了字时用这个）")
    args = ap.parse_args()

    ok, msg = tc.ready()
    if not ok:
        print(f"[错误] 腾讯文档连接器不可用：{msg}")
        return 2

    st = protect.ensure(args.file_id, sum_name=args.sum, rows=args.rows,
                        cols=args.cols, unlock=args.unlock)
    if st["total"] == 0:
        print("[错误] 文档里没有任何 Sheet")
        return 2

    print(f"\n完成：新加 {st['added']} 张，整表锁降级 {st['fixed']} 张")
    if st["added"] or st["fixed"]:
        print("提醒：如要指定「谁能编辑」，仍需在网页端逐个设置（接口不支持）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
