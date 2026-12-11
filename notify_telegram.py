#!/usr/bin/env python3
"""Send the daily EMA report to Telegram.

Secrets come from environment variables, never from files or chat:
  TELEGRAM_BOT_TOKEN  token from @BotFather
  TELEGRAM_CHAT_ID    your chat id (find it with --find-chat-id after you message the bot)

Usage:
  python notify_telegram.py --report report.md [--dashboard URL]
  python notify_telegram.py --find-chat-id     # lists chats that have messaged the bot
  python notify_telegram.py --test             # sends a short test message
Only the standard library is used. Needs network access to api.telegram.org.
"""
import argparse
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"
LIMIT = 4000  # Telegram max is 4096 chars per message


def call(method, **params):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is not set")
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(API.format(token=token, method=method), data=data)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:  # do not echo the URL (it contains the token)
        sys.exit(f"Telegram {method} failed: HTTP {e.code} {e.read().decode(errors='replace')[:300]}")


def md_to_html(text):
    """report.md uses only **bold** and '- ' bullets; convert to Telegram HTML."""
    t = html.escape(text, quote=False)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?m)^- ", "• ", t)
    return t


def chunks(text):
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > LIMIT:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out


def send(text):
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not chat:
        sys.exit("TELEGRAM_CHAT_ID is not set (run --find-chat-id)")
    for part in chunks(text):
        r = call("sendMessage", chat_id=chat, text=part, parse_mode="HTML", disable_web_page_preview="true")
        if not r.get("ok"):
            sys.exit(f"Telegram error: {r}")
    print("sent")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--report")
    p.add_argument("--dashboard", default="")
    p.add_argument("--title", default="📈 Golf Trader · รายงานประจำวัน")
    p.add_argument("--find-chat-id", action="store_true")
    p.add_argument("--test", action="store_true")
    a = p.parse_args()
    if a.find_chat_id:
        r = call("getUpdates")
        seen = {}
        for u in r.get("result", []):
            m = u.get("message") or u.get("channel_post") or {}
            c = m.get("chat") or {}
            if c.get("id"):
                seen[c["id"]] = c.get("username") or c.get("title") or c.get("first_name")
        if not seen:
            print("No chats yet: open the bot in Telegram, press Start / send any message, then run again.")
        for cid, name in seen.items():
            print(cid, name)
        return
    if a.test:
        send("✅ ทดสอบการแจ้งเตือนจากระบบ EMA 12/26 สำเร็จ")
        return
    if not a.report:
        p.error("--report is required")
    with open(a.report, encoding="utf-8") as f:
        body = md_to_html(f.read())
    text = f"<b>{html.escape(a.title)}</b>\n\n{body}"
    if a.dashboard.startswith("https://"):
        text += f'\n\n<a href="{html.escape(a.dashboard)}">เปิด dashboard</a>'
    send(text)


if __name__ == "__main__":
    main()
