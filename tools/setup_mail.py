# -*- coding: utf-8 -*-
"""一次性配置向导 —— 生成 secrets.json（发件邮箱授权码 + 推送 token）。

运行：python tools/setup_mail.py

密钥只写到 secrets.json，该文件已在 .gitignore 里，不会进 Git。
输入时不回显，也不会留在命令行历史里。
"""
from __future__ import annotations

import getpass
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / "secrets.json"
sys.path.insert(0, str(ROOT))

LINE = "=" * 62


def ask(prompt: str, default: str = "", secret: bool = False) -> str:
    tip = f"（{default}）" if default else ""
    try:
        if secret:
            v = getpass.getpass(f"{prompt}{tip}: ").strip()
        else:
            v = input(f"{prompt}{tip}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n已取消。")
        raise SystemExit(1)
    return v or default


def main() -> int:
    print(LINE)
    print("日程表项目 —— 邮件与推送配置向导")
    print(LINE)

    old = {}
    if SECRETS.exists():
        try:
            old = json.loads(SECRETS.read_text(encoding="utf-8"))
            print(f"检测到已有 secrets.json，将就地更新（直接回车=保留原值）\n")
        except json.JSONDecodeError:
            print("已有 secrets.json 但格式不对，将重建\n")

    om = old.get("mail") or {}
    on = old.get("notify") or {}

    # ---------- 1. 发件邮箱 ----------
    print("【第 1 步】发件邮箱")
    print("  QQ 邮箱拿授权码：网页版 mail.qq.com → 设置 → 账号 →")
    print("  「POP3/IMAP/SMTP 服务」→ 开启「IMAP/SMTP服务」→ 按提示验证 → 得到 16 位授权码")
    print("  注意：授权码不是 QQ 登录密码。")
    print()
    user = ask("发件邮箱", om.get("user") or "405790528@qq.com")
    pwd = ask("SMTP 授权码（16位，输入不显示）", "", secret=True) or om.get("password", "")
    host = ask("SMTP 服务器", om.get("host") or "smtp.qq.com")
    port = ask("端口（465=SSL / 587=STARTTLS）", str(om.get("port") or 465))
    from_name = ask("发件人显示名", om.get("from_name") or "日程表助手")
    print()

    # ---------- 2. 推送 ----------
    print("【第 2 步】PushPlus 微信推送")
    print("  电脑打开 pushplus.plus → 微信扫码登录 → 首页复制「token」")
    print("  手机关注它的微信服务号后，才能收到消息。")
    print()
    token = ask("PushPlus token（留空=不启用推送）", on.get("pushplus") or "")
    print()

    secrets = {
        "mail": {
            "host": host,
            "port": int(port) if port.isdigit() else 465,
            "user": user,
            "password": pwd,
            "from_name": from_name,
        },
        "notify": {
            "pushplus": token,
        },
    }
    # 保留其它已有通道（比如之前配过企业微信机器人）
    for k, v in on.items():
        if k != "pushplus" and v:
            secrets["notify"][k] = v

    SECRETS.write_text(json.dumps(secrets, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        SECRETS.chmod(0o600)
    except OSError:
        pass

    print(LINE)
    print(f"已写入 {SECRETS.name}")
    print(f"  发件：{user} @ {host}:{port}")
    print(f"  授权码：{'已填（' + str(len(pwd)) + ' 位）' if pwd else '⚠ 空，发信会失败'}")
    print(f"  推送：{'PushPlus 已配' if token else '未配（只写本地日志）'}")
    print(LINE)

    if not pwd:
        print("\n⚠ 授权码为空，先补齐再发信。")
        return 1

    if ask("\n现在发一封测试邮件 + 一条测试推送？(y/n)", "y").lower().startswith("y"):
        from sched import mailer, notify
        to = ask("测试收件人", user)
        print("\n--- 发测试邮件 ---")
        r = mailer.send([to], "【测试】日程表邮件通道",
                        "这是一封测试邮件。收到说明 SMTP 配置正确，以后每周五出表会自动发送。\n")
        print(("OK   " if r["ok"] else "FAIL ") + r["msg"])
        if r["ok"] and token:
            print("\n--- 发测试推送 ---")
            notify.push("【测试】日程表推送通道",
                        "收到这条说明手机推送已打通。以后邮件发送成功会推一条。")
        return 0 if r["ok"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
