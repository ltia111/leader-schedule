# -*- coding: utf-8 -*-
"""一次性配置向导 —— 生成 secrets.json（凭证）和 config.local.json（个人设置）。

运行：python tools/setup_mail.py

任何人 clone 这个项目后跑一次这个脚本，填自己的发件邮箱、
授权码和目标邮箱，就能用完整流程。

- 凭证（授权码、推送 token）→ secrets.json，已被 .gitignore 忽略
- 个人设置（收件人、附件范围）→ config.local.json，同样不入库
- config.json 保持原样，是所有人共享的默认值

输入不回显，也不会进入命令行历史。
"""
from __future__ import annotations

import getpass
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / "secrets.json"
LOCAL = ROOT / "config.local.json"
sys.path.insert(0, str(ROOT))

LINE = "=" * 64

# 服务器预设与 mailer 共用一份，避免两处不一致
sys.path.insert(0, str(ROOT))
from sched.mailer import PRESETS  # noqa: E402

# 按域名给「去哪拿授权码」的提示
PWD_HINT = {
    "qq.com": "QQ邮箱网页版 → 设置 → 账号 → 开启「IMAP/SMTP服务」→ 按提示发短信 → 显示 16 位授权码",
    "foxmail.com": "同 QQ 邮箱：设置 → 账号 → 开启「IMAP/SMTP服务」→ 16 位授权码",
    "vip.qq.com": "同 QQ 邮箱：设置 → 账号 → 开启「IMAP/SMTP服务」→ 16 位授权码",
    "163.com": "163邮箱 → 设置 → POP3/SMTP/IMAP → 开启 SMTP → 设置「客户端授权密码」",
    "126.com": "126邮箱 → 设置 → POP3/SMTP/IMAP → 开启 SMTP → 设置「客户端授权密码」",
    "gmail.com": "Google 账号 → 安全性 → 开启两步验证 → 应用专用密码",
    "outlook.com": "微软账号 → 安全 → 高级安全选项 → 应用密码（需先开两步验证）",
    "hotmail.com": "微软账号 → 安全 → 高级安全选项 → 应用密码（需先开两步验证）",
}
HINT_DEFAULT = ("登录邮箱网页版 → 设置/账户 → 开启 SMTP 服务 → 生成「授权码」或「客户端专用密码」。"
                "绝大多数邮箱不认登录密码。")


def ask(prompt: str, default: str = "", secret: bool = False) -> str:
    """读一行输入。secret=True 时在真终端下不回显；管道/重定向时退化成普通 input。"""
    tip = f"（{default}）" if default else ""
    try:
        if secret and sys.stdin.isatty():
            v = getpass.getpass(f"{prompt}{tip}: ")
        else:
            v = input(f"{prompt}{tip}: ")
    except (EOFError, KeyboardInterrupt):
        print("\n已取消，未做任何修改。")
        raise SystemExit(1)
    return v.strip() or default


def ask_yes(prompt: str, default: str = "y") -> bool:
    return ask(prompt, default).lower().startswith("y")


def split_addr(text: str) -> list:
    """把 'a@x.com, b@y.com b@z.com' 拆成列表。"""
    for sep in ("，", ";", "；", "\n", "\t"):
        text = text.replace(sep, ",")
    return [x.strip() for x in text.replace(" ", ",").split(",") if x.strip()]


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_json(path: Path, data: dict, private: bool = False) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if private:
        try:
            path.chmod(0o600)
        except OSError:
            pass


def main() -> int:
    print(LINE)
    print("日程表项目 —— 邮件与推送配置向导")
    print("凭证只存在本机 secrets.json，不会上传到 GitHub。")
    print(LINE)

    old_sec = load_json(SECRETS)
    old_loc = load_json(LOCAL)
    om = old_sec.get("mail") or {}
    on = old_sec.get("notify") or {}
    olm = old_loc.get("mail") or {}
    if om or on:
        print("检测到已有配置，直接回车可保留原值。\n")

    # ---------- 第 1 步：发件邮箱 ----------
    print("【第 1 步】你的发件邮箱")
    print("  支持 QQ / 163 / 126 / Gmail / Outlook / 公司企业邮箱等任意邮箱。")
    print()
    user = ask("发件邮箱地址", om.get("user") or "")
    if not user or "@" not in user:
        print("⚠ 邮箱地址格式不对，退出。")
        return 1
    domain = user.split("@")[-1].lower()

    preset = PRESETS.get(domain) or {"host": f"smtp.{domain}", "port": 465}
    guess_host, guess_port = preset["host"], preset["port"]
    print(f"  已按域名识别：{guess_host}:{guess_port}")
    host = ask("SMTP 服务器（回车用上面的）", om.get("host") or guess_host)
    port = ask("端口（465=SSL，587=STARTTLS）", str(om.get("port") or guess_port))
    print()
    print("  授权码怎么拿：")
    print("   " + PWD_HINT.get(domain, HINT_DEFAULT))
    print()
    pwd = ask("SMTP 授权码（输入不显示）", "", secret=True) or om.get("password", "")
    from_name = ask("发件人显示名", om.get("from_name") or "日程表助手")
    print()

    # ---------- 第 2 步：收件人 ----------
    print("【第 2 步】收件人（表要发给谁）")
    print("  多个用逗号隔开，例：zhang@qq.com, li@company.com")
    print()
    old_to = olm.get("to") or []
    to = split_addr(ask("收件人", "、".join(old_to) if old_to else ""))
    if not to:
        print("⚠ 至少要有一个收件人，退出。")
        return 1
    cc = split_addr(ask("抄送（可留空）", "、".join(olm.get("cc") or [])))
    print()

    attach = olm.get("attach") or "all"
    print(f"  附件范围当前是：{attach}（all=三份都发）")
    if ask_yes("  要改成只发部分吗？(y/N)", "n"):
        print("  可填：打印版 / 李行长 / 登记表，多个用逗号隔开")
        parts = split_addr(ask("  发哪几份", ""))
        attach = parts or "all"
    print()

    # ---------- 第 3 步：手机推送 ----------
    print("【第 3 步】手机推送（可选，回车跳过）")
    print("  电脑打开 pushplus.plus → 微信扫码登录 → 首页复制 token")
    print("  记得关注它的微信服务号，否则手机收不到。")
    print()
    token = ask("PushPlus token", on.get("pushplus") or "")
    print()

    # ---------- 写入 ----------
    new_sec = dict(old_sec)
    new_sec["mail"] = {
        "host": host,
        "port": int(port) if str(port).isdigit() else 465,
        "user": user,
        "password": pwd,
        "from_name": from_name,
    }
    notify = dict(on)
    notify["pushplus"] = token
    new_sec["notify"] = {k: v for k, v in notify.items() if v}
    save_json(SECRETS, new_sec, private=True)

    new_loc = dict(old_loc)
    mail_loc = dict(olm)
    mail_loc.update({"to": to, "cc": cc, "attach": attach})
    new_loc["mail"] = mail_loc
    new_loc["_说明"] = ("个人设置，已被 .gitignore 忽略。这里的值覆盖 config.json 的同名项。"
                        "删掉本文件即回到通用默认值。")
    save_json(LOCAL, new_loc)

    print(LINE)
    print("配置已保存")
    print(f"  {SECRETS.name}：SMTP 凭证 + 推送 token（不入库）")
    print(f"  {LOCAL.name}：收件人 / 抄送 / 附件范围（不入库）")
    print("-" * 64)
    print(f"  发件：{user}  @ {host}:{port}")
    print(f"  授权码：{'已填（' + str(len(pwd)) + ' 位）' if pwd else '⚠ 空，发信会失败'}")
    print(f"  收件人：{'、'.join(to)}")
    if cc:
        print(f"  抄送：{'、'.join(cc)}")
    print(f"  附件：{attach}")
    print(f"  推送：{'PushPlus 已配' if token else '未配（只写本地日志）'}")
    print(LINE)

    if not pwd:
        print("\n⚠ 授权码为空。QQ/163 等邮箱必须用授权码，不能填登录密码。重跑本脚本补齐。")
        return 1

    # ---------- 测试 ----------
    if not ask_yes("\n现在发一封测试邮件" + ("+ 一条测试推送" if token else "") + "？(Y/n)", "y"):
        print("\n先不测。以后随时可以：")
        print("  python -m sched.mailer --to 你的邮箱     # 单独测发信")
        print("  python -m sched.notify                   # 单独测推送")
        return 0

    from sched import mailer, notify
    print("\n--- 发测试邮件 ---")
    r = mailer.send(
        to, "【测试】日程表邮件通道已打通",
        "这是一封测试邮件。\n\n收到说明 SMTP 配置正确。"
        "以后每次出表加 --mail 参数，就会自动把三份日程表发到这个邮箱。\n")
    print(("成功  " if r["ok"] else "失败  ") + r["msg"])

    if r["ok"] and token:
        print("\n--- 发测试推送 ---")
        notify.push("【测试】日程表推送通道已打通",
                    "收到这条说明手机推送正常。以后邮件发送成功会推一条结果。")

    if r["ok"]:
        print("\n全部就绪。以后出表直接：")
        print("  python build.py --doc <你的文档ID> --mail")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
