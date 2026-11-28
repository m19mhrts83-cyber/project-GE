#!/usr/bin/env python3
"""ホーク専用 Slack アプリ「Grok・ホーク」の共通部品（トークン・チャンネル・投稿）。

トークンは Mac のキーチェーンだけ（値は表示・ログ・ファイル・git に出さない）:
  security find-generic-password -s slack-hawk-bot-token -w   # xoxb
  security find-generic-password -s slack-hawk-app-token -w   # xapp
テスト用に環境変数 HAWK_SLACK_BOT_TOKEN / HAWK_SLACK_APP_TOKEN があればそれを優先。

設定（環境変数。.env.jarvis_private に書いてよい。ID は秘密ではない）:
  HAWK_SLACK_PARALLEL=1     既定 1。Webhook とホーク名義の両方を出す（比較期間）。0 でホーク名義のみ
  HAWK_SLACK_CHANNEL_IDS    例 "hub=C0XXXX,report=C0YYYY,consult=C0ZZZZ,ops=C0WWWW"
                            未設定の分は conversations.list で名前→ID を解決
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

BOT_SERVICE = "slack-hawk-bot-token"
APP_SERVICE = "slack-hawk-app-token"
CHANNEL_NAMES = {"hub": "ai-hub", "report": "report", "consult": "consult", "ops": "ops"}
HAWK_USERNAME = "ホーク"
API = "https://slack.com/api/"

_ID_CACHE: dict[str, str] = {}


def log(msg: str) -> None:
    print(f"[hawk-slack] {msg}", file=sys.stderr)


def keychain_get(service: str) -> str:
    """キーチェーンから取る。無ければ空文字（値は返すだけで出力しない）。"""
    try:
        r = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout or "").strip() if r.returncode == 0 else ""


def get_bot_token() -> str:
    return (os.environ.get("HAWK_SLACK_BOT_TOKEN") or "").strip() or keychain_get(BOT_SERVICE)


def get_app_token() -> str:
    return (os.environ.get("HAWK_SLACK_APP_TOKEN") or "").strip() or keychain_get(APP_SERVICE)


def parallel_mode() -> bool:
    return (os.environ.get("HAWK_SLACK_PARALLEL", "1").strip().lower()) not in ("0", "false", "no", "off")


def configured_channel_ids() -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (os.environ.get("HAWK_SLACK_CHANNEL_IDS") or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() and v.strip():
                out[k.strip()] = v.strip()
    return out


def _api(method: str, token: str, payload: dict[str, Any] | None = None, params: dict[str, str] | None = None) -> dict[str, Any]:
    url = API + method
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "error": f"{type(e).__name__}"}


def resolve_channel_id(key: str, token: str) -> str:
    """key は hub/report/consult/ops。設定 → キャッシュ → conversations.list の順。"""
    ids = configured_channel_ids()
    if key in ids:
        return ids[key]
    if key in _ID_CACHE:
        return _ID_CACHE[key]
    name = CHANNEL_NAMES.get(key)
    if not name or not token:
        return ""
    cursor = ""
    for _ in range(10):
        params = {"types": "public_channel,private_channel", "limit": "200", "exclude_archived": "true"}
        if cursor:
            params["cursor"] = cursor
        res = _api("conversations.list", token, params=params)
        if not res.get("ok"):
            log(f"conversations.list 失敗: {res.get('error')}")
            return ""
        for ch in res.get("channels", []):
            if ch.get("name") == name:
                _ID_CACHE[key] = ch["id"]
                return ch["id"]
        cursor = (res.get("response_metadata") or {}).get("next_cursor") or ""
        if not cursor:
            break
    return ""


def post_as_hawk(channel_key: str, text: str, *, dry_run: bool, thread_ts: str | None = None) -> dict[str, Any]:
    """ホーク名義で chat.postMessage。失敗は ok=False と理由を返す（呼び出し側が Webhook に戻す）。"""
    token = get_bot_token()
    if dry_run:
        have = "あり" if token else "なし→Webhookのみ"
        log(f"dry-run: #{CHANNEL_NAMES.get(channel_key, channel_key)} へ 名義=ホーク(bot) で出す予定 "
            f"(トークン{have}, {len(text)}字, 並走={'オン' if parallel_mode() else 'オフ'})")
        return {"ok": bool(token), "dry_run": True, "identity": "hawk", "channel": channel_key, "token": bool(token)}
    if not token:
        log("ホークのbotトークン無し（keychain: slack-hawk-bot-token）→ Webhookへ")
        return {"ok": False, "error": "no_token", "identity": "hawk", "channel": channel_key}
    cid = resolve_channel_id(channel_key, token)
    if not cid:
        log(f"チャンネルID解決できず({channel_key}) → Webhookへ")
        return {"ok": False, "error": "channel_unresolved", "identity": "hawk", "channel": channel_key}
    payload: dict[str, Any] = {"channel": cid, "text": text}
    if thread_ts:
        payload["thread_ts"] = thread_ts
    res = _api("chat.postMessage", token, payload)
    if not res.get("ok"):
        log(f"chat.postMessage 失敗: {res.get('error')} (#{channel_key}) → Webhookへ")
        return {"ok": False, "error": str(res.get("error")), "identity": "hawk", "channel": channel_key}
    log(f"投稿 #{CHANNEL_NAMES.get(channel_key, channel_key)} 名義=ホーク(bot)")
    return {"ok": True, "identity": "hawk", "channel": channel_key, "ts": res.get("ts")}
