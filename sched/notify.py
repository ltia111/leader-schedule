# -*- coding: utf-8 -*-
"""结果推送 —— 把「邮件已发送」这类状态推到手机。

支持四种通道，全部零第三方依赖（urllib 足够）：

============ ============================================== ==================
通道         拿到什么就能用                                  手机在哪收
============ ============================================== ==================
wecom_bot    企业微信群机器人 Webhook 地址（群里加机器人就有）  企业微信 / 微信插件
pushplus     pushplus.plus 的 token                           微信服务号
serverchan   Server酱 SendKey（sctapi.ftqq.com）              微信服务号
mail         直接复用 mailer，给自己邮箱发一封                  邮箱 App
log          什么都不用配                                      写 logs/notify.log
============ ============================================== ==================

密钥同样只放 ``secrets.json`` 的 ``notify`` 段，不进 config.json、不进 Git::

    {
      "notify": {
        "wecom_bot": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx",
        "pushplus": "你的token",
        "serverchan": "SCTxxxxxx"
      }
    }

任何通道失败都只是少一条通知，绝不打断出表主流程。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from .mailer import load_secrets

ROOT = Path(__file__).resolve().parent.parent
LOG_PATH = ROOT / "logs" / "notify.log"
TIMEOUT = 12


def _post_json(url: str, payload: dict) -> tuple[bool, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            text = r.read().decode("utf-8", "replace")
            if "errcode" in text:
                try:
                    j = json.loads(text)
                    if j.get("errcode") not in (0, None):
                        return False, f"errcode={j.get('errcode')} {j.get('errmsg', '')}"
                except json.JSONDecodeError:
                    pass
            return True, text[:120]
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return False, f"{type(e).__name__}: {e}"


def _post_form(url: str, fields: dict) -> tuple[bool, str]:
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return True, r.read().decode("utf-8", "replace")[:120]
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return False, f"{type(e).__name__}: {e}"


# ---------- 各通道 ----------

def _send_wecom(conf: dict, title: str, content: str) -> tuple[bool, str]:
    url = conf.get("wecom_bot") or ""
    if not url:
        return False, "未配置 wecom_bot"
    payload = {"msgtype": "text", "text": {"content": f"{title}\n{content}"}}
    return _post_json(url, payload)


def _send_pushplus(conf: dict, title: str, content: str) -> tuple[bool, str]:
    token = conf.get("pushplus") or ""
    if not token:
        return False, "未配置 pushplus"
    return _post_json("https://www.pushplus.plus/send",
                      {"token": token, "title": title, "content": content, "template": "txt"})


def _send_serverchan(conf: dict, title: str, content: str) -> tuple[bool, str]:
    key = conf.get("serverchan") or ""
    if not key:
        return False, "未配置 serverchan"
    return _post_form(f"https://sctapi.ftqq.com/{key}.send",
                      {"title": title, "desp": content})


def _send_mail(conf: dict, title: str, content: str) -> tuple[bool, str]:
    from . import mailer
    to = conf.get("mail_to") or []
    if isinstance(to, str):
        to = [to]
    if not to:
        return False, "未配置 notify.mail_to"
    r = mailer.send(to, title, content)
    return r["ok"], r["msg"]


def _log_only(conf: dict, title: str, content: str) -> tuple[bool, str]:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {title}\n{content}\n{'-' * 40}\n")
    return True, f"已写入 {LOG_PATH.relative_to(ROOT)}"


CHANNELS = {
    "wecom_bot": _send_wecom,
    "pushplus": _send_pushplus,
    "serverchan": _send_serverchan,
    "mail": _send_mail,
    "log": _log_only,
}


def push(title: str, content: str, channels: list | None = None,
         secrets: dict | None = None, verbose: bool = True) -> dict:
    """按顺序推送到各通道。只要有一个成功就算成功。"""
    sec = (secrets or load_secrets()).get("notify") or {}
    channels = channels or ["wecom_bot", "pushplus", "serverchan", "log"]

    results = []
    for name in channels:
        fn = CHANNELS.get(name)
        if not fn:
            results.append({"channel": name, "ok": False, "msg": "未知通道"})
            continue
        ok, msg = fn(sec, title, content)
        results.append({"channel": name, "ok": ok, "msg": msg})
        if verbose:
            mark = "OK  " if ok else "跳过"
            print(f"  [{mark}] {name}: {msg}")
        if ok and name != "log":
            break  # 推到一个真通道就够，不用全发一遍

    return {"ok": any(r["ok"] for r in results), "results": results}


def available(secrets: dict | None = None) -> list:
    """列出当前 secrets.json 里真正配好的通道。"""
    sec = (secrets or load_secrets()).get("notify") or {}
    keys = {"wecom_bot": "wecom_bot", "pushplus": "pushplus",
            "serverchan": "serverchan", "mail": "mail_to"}
    return [n for n, k in keys.items() if sec.get(k)]


if __name__ == "__main__":
    sec = load_secrets()
    have = available(sec)
    print("已配置通道：", "、".join(have) if have else "（无，请填 secrets.json 的 notify 段）")
    print(push("【自测】推送通道", f"测试时间 {datetime.now():%Y-%m-%d %H:%M:%S}\n收到说明通道正常。"))
