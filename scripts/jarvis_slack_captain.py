#!/usr/bin/env python3
"""Jarvis AI Team の投稿を「室の隊長の名前とアイコン」で出す（2026-11-30 松野さん決定の案C）。

Jarvis アプリのまま、`chat:write.customize` で名前とアイコンだけを差し替える。
表（室→名前・アイコン）は apps/jarvis-dashboard/data/slackCaptainFaces.json の1か所
（Vercel 側は apps/jarvis-dashboard/lib/slackCaptain.ts が同じ表を読む）。

届かないのが一番悪い、を守る順番:
  1. 権限（chat:write.customize）を auth.test の応答ヘッダで確かめる。無ければ何もしない
     （権限が無いまま username を付けると Slack は黙って無視して Jarvis 名で出すため、先に確かめる）
  2. chat.postMessage で出す。送り先は今の Webhook と同じチャンネル
  3. 届いていないと確定した失敗（権限・招待漏れ・429・接続不可など）→ 呼び出し側が今の Webhook で出す
  4. 結果が分からない失敗（送った後の切断など）→ 履歴を読んで確かめ、無ければ Webhook、
     確かめられなければ再送しない（二重投稿を避ける。614 P1 と同じ扱い）

Webhook の URL が https://hooks.slack.com/ で、env の SLACK_WEBHOOK_AI_TEAM_* のどれかと
一致する時だけ使う（テスト用の URL や別の送り先では何もしない）。

  SLACK_CAPTAIN_BOT_TOKEN（無ければ SLACK_BOT_TOKEN）
  JARVIS_SLACK_CAPTAIN_DISABLE=1  … 全部 Webhook に戻す（止める時）

値（トークン・URL）は出力しない。
"""
from __future__ import annotations

import html
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FACES_PATH = Path(__file__).resolve().parents[1] / "apps" / "jarvis-dashboard" / "data" / "slackCaptainFaces.json"
SCOPE = "chat:write.customize"
TOKEN_ENVS = ("SLACK_CAPTAIN_BOT_TOKEN", "SLACK_BOT_TOKEN")
WEBHOOK_PREFIX = "https://hooks.slack.com/"
WEBHOOK_ENVS = {
    "report": "SLACK_WEBHOOK_AI_TEAM_REPORT",
    "consult": "SLACK_WEBHOOK_AI_TEAM_CONSULT",
    "ops": "SLACK_WEBHOOK_AI_TEAM_OPS",
    "hub": "SLACK_WEBHOOK_AI_TEAM_HUB",
    "deal": "SLACK_WEBHOOK_AI_TEAM_DEAL_ACTIVE",
}
API = "https://slack.com/api/"
AUTH_TIMEOUT = 5  # 呼び出し側の subprocess の時間切れ（25秒〜）より十分短くする
TIMEOUT = 10
CONFIRM_WAIT_SEC = 3
CONFIRM_LOOKBACK_SEC = 180
CONFIRM_LIMIT = 50

SENT = "sent"  # 隊長の名前で届いた
FALLBACK = "fallback"  # 届いていない → 呼び出し側が今の Webhook で出す
UNKNOWN = "unknown"  # 届いたか分からない → 再送しない

# ok:false でも「一部は実行された可能性がある」と Slack が書いている誤り
_AMBIGUOUS_ERRORS = {"fatal_error", "internal_error", "request_timeout", "service_unavailable"}

_scope_cache: dict[str, bool] = {}


@dataclass
class Result:
    status: str
    reason: str = ""
    ts: str = ""
    channel: str = ""

    @property
    def sent(self) -> bool:
        return self.status == SENT

    @property
    def unknown(self) -> bool:
        return self.status == UNKNOWN


def load_faces() -> dict[str, Any]:
    try:
        data = json.loads(FACES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def captain_key(who: Any, faces: dict[str, Any] | None = None) -> str:
    """室（"300"）・社員番号（"114" や "315 連携健全性" のような表示名）・"hawk" → 表のキー。

    分からないもの（番号なし・知らない番号）は default（000 シャア大佐）。
    """
    data = load_faces() if faces is None else faces
    default = str(data.get("default") or "000")
    captains = data.get("captains") or {}
    rooms = data.get("rooms") or {}
    raw = str(who or "").strip()
    if not raw:
        return default
    if raw.lower() in captains:
        return raw.lower()
    for alias, agent in (data.get("agent_aliases") or {}).items():
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])", raw):
            raw = str(agent)
            break
    m = re.search(r"(?<!\d)(\d{3})(?!\d)", raw)
    if not m:
        return default
    num = m.group(1)
    room = num if num in rooms else f"{num[0]}00"
    key = str(rooms.get(room) or default)
    return key if key in captains else default


def face_for(who: Any) -> dict[str, str]:
    """{"username": …, "icon_url": …}。表が読めなければ空。"""
    data = load_faces()
    face = (data.get("captains") or {}).get(captain_key(who, data)) or {}
    if not face.get("username") or not face.get("icon_url"):
        return {}
    return {"username": str(face["username"]), "icon_url": str(face["icon_url"])}


def disabled() -> bool:
    return (os.environ.get("JARVIS_SLACK_CAPTAIN_DISABLE") or "").strip().lower() in {"1", "true", "yes", "on"}


def token() -> str:
    for name in TOKEN_ENVS:
        v = (os.environ.get(name) or "").strip()
        if v:
            return v
    return ""


def has_customize(tok: str) -> bool:
    """トークンに chat:write.customize があるか。読めない時は False（＝今のまま）。投稿はしない。"""
    if not tok.startswith("xoxb-"):  # ボットのトークンだけ（テストの仮の値では通信しない）
        return False
    if tok in _scope_cache:
        return _scope_cache[tok]
    req = urllib.request.Request(API + "auth.test", data=b"", headers={"Authorization": f"Bearer {tok}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=AUTH_TIMEOUT) as resp:
            scopes = str(resp.headers.get("x-oauth-scopes") or "")
            ok = bool(json.loads(resp.read().decode("utf-8")).get("ok"))
    except Exception:  # noqa: BLE001 — 確かめられなければ今の送り方のまま
        return False
    has = ok and SCOPE in {s.strip() for s in scopes.split(",")}
    _scope_cache[tok] = has
    return has


def face_fields(who: Any, tok: str | None = None) -> dict[str, str]:
    """もともとボットで出している投稿（ボタン付き・スレ返信）に足す username / icon_url。

    権限が無い・止めている時は空（投稿の中身は今までどおり）。chat.update には足さない。
    """
    if disabled():
        return {}
    tok = token() if tok is None else tok
    if not has_customize(tok):
        return {}
    return face_for(who)


def channel_for_webhook(url: str) -> str:
    """今の Webhook と同じ送り先のチャンネル ID。分からなければ空。"""
    url = (url or "").strip()
    if not url.startswith(WEBHOOK_PREFIX):
        return ""
    channels = load_faces().get("channels") or {}
    for key, env in WEBHOOK_ENVS.items():
        if (os.environ.get(env) or "").strip() == url:
            return str(channels.get(key) or "")
    return ""


def is_jarvis_app(msg: dict[str, Any]) -> bool:
    """この投稿は Jarvis アプリ（Webhook かボット）から出たものか。

    隊長の名前で出すと username と bot_id が今までと変わるので、送り主を見分けるコードは
    名前ではなくこれで判定する。
    """
    app = load_faces().get("jarvis_app") or {}
    if msg.get("user") and msg.get("user") == app.get("user_id"):
        return True
    if msg.get("app_id") and msg.get("app_id") == app.get("app_id"):
        # 本人名義の代筆（user が本人）は、app_id が同じでも Jarvis の投稿とは数えない
        return not msg.get("user")
    return bool(msg.get("bot_id")) and msg.get("bot_id") in (app.get("bot_ids") or []) and not msg.get("user")


def _norm(text: str) -> str:
    """Slack が保存する形（<url|label>・&amp;）と送った本文をそろえる。"""
    t = re.sub(r"<([^<>|]+)\|([^<>]*)>", r"\2", text or "")
    t = re.sub(r"<((?:https?://|mailto:)[^<>]*)>", r"\1", t)
    return " ".join(html.unescape(t).split())


def _landed(tok: str, channel: str, text: str, thread_ts: str | None) -> bool | None:
    """True=届いている／False=読めて無かった／None=確かめられない。"""
    time.sleep(CONFIRM_WAIT_SEC)
    method = "conversations.replies" if thread_ts else "conversations.history"
    params = {"channel": channel, "oldest": f"{time.time() - CONFIRM_LOOKBACK_SEC:.6f}", "limit": str(CONFIRM_LIMIT)}
    if thread_ts:
        params["ts"] = thread_ts
    req = urllib.request.Request(
        API + method + "?" + urllib.parse.urlencode(params), headers={"Authorization": f"Bearer {tok}"}
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not data.get("ok"):
        return None
    want = _norm(text)[:200]
    msgs = data.get("messages") or []
    if want and any(_norm(str(m.get("text") or "")).startswith(want) for m in msgs):
        return True
    return None if len(msgs) >= CONFIRM_LIMIT or data.get("has_more") else False


def _post_message(tok: str, body: dict[str, Any]) -> Result:
    """chat.postMessage を1回。例外は投げず、届いたかどうかの3通りで返す。"""
    req = urllib.request.Request(
        API + "chat.postMessage",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        return Result(UNKNOWN if e.code >= 500 else FALLBACK, f"http_{e.code}")
    except urllib.error.URLError:
        return Result(FALLBACK, "connect_failed")  # 接続段階の失敗＝届いていない
    except (OSError, http.client.HTTPException, ValueError) as e:
        return Result(UNKNOWN, type(e).__name__)
    if data.get("ok"):
        return Result(SENT, ts=str(data.get("ts") or ""), channel=str(data.get("channel") or body["channel"]))
    err = str(data.get("error") or "slack_api_error")
    return Result(UNKNOWN if err in _AMBIGUOUS_ERRORS else FALLBACK, err)


def route(webhook_url: str) -> tuple[str, str]:
    """(チャンネル ID, 使わない理由)。理由が空なら隊長の名前で出せる。投稿はしない。"""
    if disabled():
        return "", "disabled"
    tok = token()
    if not tok:
        return "", "no_bot_token"
    channel = channel_for_webhook(webhook_url)
    if not channel:
        return "", "unknown_destination"
    if not has_customize(tok):
        return channel, f"missing_scope:{SCOPE}"
    return channel, ""


def post_as_captain(
    webhook_url: str, payload: dict[str, Any], who: Any = None, *, thread_ts: str | None = None
) -> Result:
    """今 webhook_url へ出そうとしている payload を、隊長の名前とアイコンで出す。

    戻りが FALLBACK の時は、呼び出し側が今までどおり webhook_url へ出すこと。
    """
    try:
        channel, why = route(webhook_url)
        if why:
            return Result(FALLBACK, why)
        face = face_for(who or payload.get("username"))
        if not face:
            return Result(FALLBACK, "no_face")
        body: dict[str, Any] = {k: v for k, v in payload.items() if k not in ("username", "icon_url", "icon_emoji")}
        body.update(face)
        body["channel"] = channel
        if thread_ts:
            body["thread_ts"] = thread_ts
        tok = token()
        res = _post_message(tok, body)
        if res.status != UNKNOWN:
            return res
        landed = _landed(tok, channel, str(body.get("text") or ""), thread_ts)
        if landed is True:
            return Result(SENT, f"confirmed_after_{res.reason}", channel=channel)
        if landed is False:
            return Result(FALLBACK, f"not_delivered_after_{res.reason}")
        return res
    except Exception as e:  # noqa: BLE001 — 隊長の名前づけで報告そのものを落とさない（送信前の失敗）
        return Result(FALLBACK, f"captain_error:{type(e).__name__}")


def deliver(webhook_url: str, payload: dict[str, Any], who: Any = None) -> bool:
    """Webhook へ直接出していた所の置き換え用。True=隊長の名前で届いた／False=今の Webhook で出すこと。

    届いたか分からない時は例外（呼び出し側の失敗扱いに乗せる。再送しない）。
    """
    res = post_as_captain(webhook_url, payload, who)
    if res.sent:
        return True
    if res.unknown:
        raise TimeoutError(f"slack delivery unknown ({res.reason}); not resent")
    return False
