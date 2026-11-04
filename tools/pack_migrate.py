#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本项目打包成可迁移的 zip，供换机器时整体搬走。

为什么不能只靠 git：
    config.local.json（个人路径/收件人）、data/current_doc.json（当前周记录）、
    snapshots/（基线快照）、secrets.json（凭证）都被 .gitignore 排除，
    clone 下来是拿不到的。少了 current_doc.json 会定错周，
    少了 snapshots 会把每一行都当成「当日更新」刷成浅蓝。

用法：
    python tools/pack_migrate.py                    # 打到项目上一级目录
    python tools/pack_migrate.py --out D:/迁移.zip   # 指定输出路径
    python tools/pack_migrate.py --no-git           # 不含 .git，体积更小
    python tools/pack_migrate.py --no-external      # 只打项目，不含 E 盘数据

产物里带一份 manifest.json，记录原路径，供 restore_migrate.py 复原时改配置。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_NAME = "manifest.json"

# 打包时跳过的目录名
SKIP_DIRS = {"__pycache__", ".archive", ".venv", "venv", "env", "node_modules", ".idea", ".vscode"}
# 打包时跳过的文件后缀
SKIP_SUFFIX = {".pyc", ".pyo", ".tmp", ".log", ".swp"}
# 打包时跳过的文件名前缀（Office 临时文件）
SKIP_PREFIX = ("~$", ".~")


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"  [警告] 读不了 {path.name}：{e}")
        return {}


def walk_strings(obj, prefix: str = ""):
    """递归取出 JSON 里所有字符串值，带上键路径。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{prefix}[{i}]")
    elif isinstance(obj, str):
        yield prefix, obj


def is_abs_path(s: str) -> bool:
    if not s or len(s) < 3:
        return False
    return (s[1] == ":" and s[2] in "\\/") or s.startswith("\\\\") or s.startswith("/")


def inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def common_root(paths: list[Path]) -> Path:
    """求一组路径的最深公共目录。"""
    if not paths:
        return Path()
    try:
        parts = [p.resolve().parts for p in paths]
    except OSError:
        parts = [p.parts for p in paths]
    shared: list[str] = []
    for group in zip(*parts):
        if len(set(group)) == 1:
            shared.append(group[0])
        else:
            break
    return Path(*shared) if shared else Path(parts[0][0] + os.sep)


def external_roots(cfg: dict, project: Path) -> list[Path]:
    """找出配置里指向项目之外的绝对路径，归并成互不包含的根目录。"""
    raw: list[Path] = []
    for key, val in walk_strings(cfg):
        if not is_abs_path(val):
            continue
        p = Path(val)
        if inside(p, project):
            continue
        # 文件取父目录
        if p.suffix and not p.is_dir():
            p = p.parent
        raw.append(p)

    if not raw:
        return []

    # 归并：只要某路径在另一个路径下面，就丢掉它
    roots: list[Path] = []
    for p in sorted(set(raw), key=lambda x: len(x.parts)):
        if not any(inside(p, r) for r in roots):
            roots.append(p)
    return roots


def should_skip(path: Path) -> bool:
    name = path.name
    if name in SKIP_DIRS:
        return True
    if path.suffix.lower() in SKIP_SUFFIX:
        return True
    if name.startswith(SKIP_PREFIX):
        return True
    return False


def add_tree(zf: zipfile.ZipFile, base: Path, arc_prefix: str, stats: dict) -> None:
    """把一个目录整棵写进 zip。"""
    if not base.exists():
        print(f"  [跳过] {base} 不存在")
        return
    if base.is_file():
        zf.write(base, f"{arc_prefix}/{base.name}")
        stats["files"] += 1
        return
    for cur, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        cur_p = Path(cur)
        for fn in files:
            fp = cur_p / fn
            if should_skip(fp):
                continue
            rel = fp.relative_to(base)
            arc = f"{arc_prefix}/{rel.as_posix()}"
            try:
                zf.write(fp, arc)
                stats["files"] += 1
                stats["bytes"] += fp.stat().st_size
            except OSError as e:
                print(f"  [跳过] {fp}：{e}")
                stats["skipped"] += 1


def safe_tag(p: Path) -> str:
    """把盘符路径变成 zip 内部的合法目录名。"""
    s = str(p.resolve()) if p.exists() else str(p)
    for ch in ':\\/*?"<>|':
        s = s.replace(ch, "_")
    return s.strip("_")


def main() -> int:
    ap = argparse.ArgumentParser(description="打包本项目用于换机器迁移")
    ap.add_argument("--out", help="输出的 zip 路径（默认放项目上一级目录）")
    ap.add_argument("--no-git", action="store_true", help="不打包 .git 目录")
    ap.add_argument("--no-external", action="store_true", help="不打包项目外的数据目录")
    args = ap.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out = Path(args.out) if args.out else ROOT.parent / f"日程表项目-迁移包-{stamp}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)

    cfg_local = load_json(ROOT / "config.local.json")
    cfg_base = load_json(ROOT / "config.json")
    exts = [] if args.no_external else external_roots(cfg_local, ROOT)

    print("=" * 58)
    print(" 打包迁移")
    print("=" * 58)
    print(f" 项目目录：{ROOT}")
    print(f" 输出文件：{out}")
    if exts:
        print(" 外部数据：")
        for e in exts:
            print(f"   - {e}")
    else:
        print(" 外部数据：(无)")

    stats = {"files": 0, "bytes": 0, "skipped": 0}
    manifest = {
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "project_root": str(ROOT),
        "host": os.environ.get("COMPUTERNAME", ""),
        "python": sys.version.split()[0],
        "external_roots": [],
        "has_git": not args.no_git,
        "has_local_config": (ROOT / "config.local.json").exists(),
        "has_secrets": (ROOT / "secrets.json").exists(),
    }
    try:
        import openpyxl  # noqa: F401
        manifest["openpyxl"] = openpyxl.__version__
    except Exception:
        manifest["openpyxl"] = "未安装"

    print("\n打包中……")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # 1) 项目本体
        skip_top = {".git"} if args.no_git else set()
        for cur, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and d not in skip_top]
            cur_p = Path(cur)
            for fn in files:
                fp = cur_p / fn
                if should_skip(fp):
                    continue
                rel = fp.relative_to(ROOT).as_posix()
                try:
                    zf.write(fp, rel)
                    stats["files"] += 1
                    stats["bytes"] += fp.stat().st_size
                except OSError as e:
                    print(f"  [跳过] {fp}：{e}")
                    stats["skipped"] += 1

        # 2) 项目外数据
        for idx, ext in enumerate(exts):
            arc = f"external/{idx}"
            add_tree(zf, ext, arc, stats)
            manifest["external_roots"].append({
                "index": idx,
                "orig_root": str(ext),
                "packed_as": arc,
            })

        # 3) manifest 放最后写
        zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))

    size_mb = out.stat().st_size / 1024 / 1024
    print(f"\n完成：{stats['files']} 个文件，原始 {stats['bytes']/1024/1024:.1f} MB，压缩后 {size_mb:.1f} MB")
    if stats["skipped"]:
        print(f"      另有 {stats['skipped']} 个文件因占用跳过")
    print(f"路径：{out}")
    print("\n下一步：把 zip 拷到新机器，解压后双击「恢复迁移.bat」。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
