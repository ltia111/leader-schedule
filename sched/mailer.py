# -*- coding: utf-8 -*-
"""SMTP 发信 —— 只用标准库，零第三方依赖。

设计要点
--------
1. 密钥（邮箱授权码）**只**从 ``secrets.json`` 或环境变量读，永远不写进 config.json。
   ``secrets.json`` 已在 .gitignore 里，不会被推到 GitHub。
2. 465 端口走 SSL，587/25 端口走 STARTTLS，自动判断。
3. 中文文件名附件用标准 MIME 编码，QQ 邮箱 / 企业邮箱都能正常显示。
4. 任何失败都只返回结果，不抛异常打断主流程 —— 表已经出好了，发不出去是通知问题，
   不是出表问题。

secrets.json 示例（放在项目根目录，与 build.py 同级）::

    {
      "mail": {
        "host": "smtp.qq.com",
        "port": 465,
        "user": "your-name@qq.com",
        "password": "这里填授权码不是登录密码",
        "from_name": "日程表助手"
      }
    }

也可以用环境变量（优先级高于 secrets.json）：
SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASSWORD / SMTP_FROM_NAME
"""
from __future__ import annotations

import json
import mimetypes
import os
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS_PATH = ROOT / "secrets.json"

# 常见邮箱的默认参数，省得每次填。企业邮箱按 smtp.<域名> 猜。
PRESETS = {
    "qq.com": {"host": "smtp.qq.com", "port": 465},
    "foxmail.com": {"host": "smtp.qq.com", "port": 465},
    "vip.qq.com": {"host": "smtp.qq.com", "port": 465},
    "163.com": {"host": "smtp.163.com", "port": 465},
    "126.com": {"host": "smtp.126.com", "port": 465},
    "yeah.net": {"host": "smtp.yeah.net", "port": 465},
    "sina.com": {"host": "smtp.sina.com", "port": 465},
    "sohu.com": {"host": "smtp.sohu.com", "port": 465},
    "139.com": {"host": "smtp.139.com", "port": 465},
    "aliyun.com": {"host": "smtp.aliyun.com", "port": 465},
    "mxhichina.com": {"host": "smtp.mxhichina.com", "port": 465},
    "outlook.com": {"host": "smtp-mail.outlook.com", "port": 587},
    "hotmail.com": {"host": "smtp-mail.outlook.com", "port": 587},
    "live.com": {"host": "smtp-mail.outlook.com", "port": 587},
    "gmail.com": {"host": "smtp.gmail.com", "port": 465},
}


def load_secrets(path: Path | None = None) -> dict:
    """读 secrets.json；不存在就返回空字典，不报错。"""
    p = Path(path) if path else SECRETS_PATH
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def guess_preset(user: str) -> dict:
    """根据邮箱域名猜 SMTP 服务器。"""
    domain = (user or "").split("@")[-1].lower()
    if domain in PRESETS:
        return dict(PRESETS[domain])
    # 企业邮箱通常是 smtp.<域名>
    return {"host": f"smtp.{domain}" if domain else "", "port": 465}


def smtp_conf(secrets: dict | None = None, overrides: dict | None = None) -> dict:
    """拼出最终 SMTP 参数。优先级：环境变量 > overrides > secrets.json > 域名猜测。"""
    sec = (secrets or load_secrets()).get("mail") or {}

    user = os.environ.get("SMTP_USER") or (overrides or {}).get("user") or sec.get("user") or ""
    conf = guess_preset(user)
    conf.update({k: v for k, v in sec.items() if v})
    conf.update({k: v for k, v in (overrides or {}).items() if v})

    # 环境变量最高
    for key, env in (
        ("host", "SMTP_HOST"),
        ("port", "SMTP_PORT"),
        ("user", "SMTP_USER"),
        ("password", "SMTP_PASSWORD"),
        ("from_name", "SMTP_FROM_NAME"),
    ):
        v = os.environ.get(env)
        if v:
            conf[key] = v

    conf["user"] = user
    conf.setdefault("from_name", "日程表助手")
    conf["from"] = conf.get("from") or user
    try:
        conf["port"] = int(conf.get("port") or 465)
    except (TypeError, ValueError):
        conf["port"] = 465
    return conf


def missing_keys(conf: dict) -> list:
    """返回还缺哪些必填项，用来给出人话提示。"""
    need = []
    if not conf.get("user"):
        need.append("user（发件邮箱）")
    if not conf.get("password"):
        need.append("password（SMTP 授权码）")
    if not conf.get("host"):
        need.append("host（SMTP 服务器）")
    return need


def _attach(msg: EmailMessage, path: Path) -> None:
    ctype, _ = mimetypes.guess_type(str(path))
    if ctype is None:
        ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    maintype, _, subtype = ctype.partition("/")
    with open(path, "rb") as f:
        data = f.read()
    # 中文文件名交给 EmailMessage 自己按 RFC2231 编码，不要手工拼 Header
    msg.add_attachment(data, maintype=maintype or "application",
                       subtype=subtype or "octet-stream", filename=path.name)


def build_message(conf: dict, to_addrs: list, cc_addrs: list, subject: str,
                  body: str, attachments: list) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((conf.get("from_name") or "", conf.get("from") or conf.get("user")))
    msg["To"] = ", ".join(to_addrs)
    if cc_addrs:
        msg["Cc"] = ", ".join(cc_addrs)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg.set_content(body, charset="utf-8")
    for a in attachments:
        p = Path(a)
        if p.exists():
            _attach(msg, p)
    return msg


def send(to_addrs: list, subject: str, body: str, attachments: list | None = None,
         cc_addrs: list | None = None, secrets: dict | None = None,
         conf: dict | None = None, dry_run: bool = False,
         timeout: int = 45) -> dict:
    """发信。返回 {"ok": bool, "msg": str, "to": [...], "attachments": [...]}。"""
    conf = conf or smtp_conf(secrets)
    to_addrs = [a.strip() for a in (to_addrs or []) if a and a.strip()]
    cc_addrs = [a.strip() for a in (cc_addrs or []) if a and a.strip()]
    attachments = [Path(a) for a in (attachments or []) if Path(a).exists()]

    if not to_addrs:
        return {"ok": False, "msg": "没有收件人", "to": [], "attachments": []}

    lack = missing_keys(conf)
    if lack and not dry_run:
        return {"ok": False, "to": to_addrs, "attachments": [p.name for p in attachments],
                "msg": "SMTP 还没配置好，缺：" + "、".join(lack)
                       + "。请在项目根目录建 secrets.json（格式见 sched/mailer.py 顶部注释）"}

    msg = build_message(conf, to_addrs, cc_addrs, subject, body, attachments)
    total_mb = sum(p.stat().st_size for p in attachments) / 1024 / 1024

    if dry_run:
        target = f"{conf.get('host') or '（待配置）'}:{conf.get('port')}"
        account = conf.get("user") or "（待配置）"
        return {"ok": True, "to": to_addrs, "attachments": [p.name for p in attachments],
                "msg": f"[演练] 账号 {account} 经 {target} 发送，"
                       f"收件人 {len(to_addrs)} 个，附件 {len(attachments)} 个（{total_mb:.2f} MB）"}

    if total_mb > 48:
        return {"ok": False, "to": to_addrs, "attachments": [p.name for p in attachments],
                "msg": f"附件共 {total_mb:.1f} MB，超过邮箱 50MB 上限，未发送"}

    ctx = ssl.create_default_context()
    last_err = ""
    for attempt in (1, 2):  # 断一次重连再试，避免偶发网络抖动
        try:
            if conf["port"] == 465:
                server = smtplib.SMTP_SSL(conf["host"], conf["port"], timeout=timeout, context=ctx)
            else:
                server = smtplib.SMTP(conf["host"], conf["port"], timeout=timeout)
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
            try:
                server.login(conf["user"], conf["password"])
                server.send_message(msg, from_addr=conf.get("from") or conf["user"],
                                    to_addrs=to_addrs + cc_addrs)
            finally:
                try:
                    server.quit()
                except Exception:  # noqa: BLE001
                    pass
            return {"ok": True, "to": to_addrs, "attachments": [p.name for p in attachments],
                    "msg": f"已发送给 {', '.join(to_addrs)}，附件 {len(attachments)} 个"}
        except smtplib.SMTPAuthenticationError as e:
            last_err = ("登录被拒（535）：多数邮箱要求用「授权码」而不是登录密码。"
                        f"原始信息：{e}")
            break  # 认证错重试没意义
        except (smtplib.SMTPException, socket.error, OSError) as e:
            last_err = f"{type(e).__name__}: {e}"
            if attempt == 1:
                continue
    return {"ok": False, "to": to_addrs, "attachments": [p.name for p in attachments],
            "msg": f"发送失败：{last_err}"}


def self_test(to: list | None = None, dry_run: bool = False) -> int:
    """命令行自测：python -m sched.mailer --to xxx@qq.com"""
    import argparse
    ap = argparse.ArgumentParser(description="SMTP 发信自测")
    ap.add_argument("--to", action="append", help="收件人，可重复")
    ap.add_argument("--dry-run", action="store_true", help="只检查配置不真发")
    a = ap.parse_args()
    conf = smtp_conf()
    print(f"SMTP：{conf.get('host')}:{conf.get('port')}  账号：{conf.get('user') or '(未配置)'}")
    r = send(a.to or [conf.get("user") or ""], "【自测】日程表邮件通道",
             "这是一封自测邮件，收到说明 SMTP 配置正确。\n", conf=conf, dry_run=a.dry_run)
    print(("OK  " if r["ok"] else "FAIL ") + r["msg"])
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(self_test())
