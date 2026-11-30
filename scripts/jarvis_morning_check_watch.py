#!/usr/bin/env python3
"""9:00 の朝確認の見張り（AI を呼ばない）。2026-11-30 松野さん了承（相互カバー15点の15）。

#ai-hub の当日 0:00 以降のトップレベル投稿を読み、次が無い時だけ #ai-hub に1行出す。ある時は何も出さない。
  1. ホークか番頭の「朝確認」（本文に「朝確認」「朝の確認」「本日の担当」のどれか）
  2. 「Grok・不動産部長」アプリの本日分（環境変数 MORNING_WATCH_BUCHO が空なら見ない）

GitHub Actions の schedule は数時間遅れるので、早めに起動して --wait で 9:00 JST まで待つ。
正本: docs/AIエージェントチーム/62_ボット共通ルール入口_20261123.md「ホークと番頭の相互カバー」

  SLACK_BOT_TOKEN             読み取り（channels:history。ボットが #ai-hub に参加していること）。
                              chat:write.customize があれば、1行は 000 シャア大佐の名前で出る
  SLACK_WEBHOOK_AI_TEAM_HUB   #ai-hub への1行（未設定なら #report へ逃がさず失敗）
  MORNING_WATCH_BUCHO         部長アプリの表示名／ユーザーID／ボットID（カンマ区切り。任意）

  python scripts/jarvis_morning_check_watch.py --dry-run                      # 今の判定を標準出力へ
  python scripts/jarvis_morning_check_watch.py --dry-run --date 2026-11-27    # 過去の日の 9:00 時点

公開リポのログは誰でも読めるので、投稿の本文は出さない（時刻と出し手の区分だけ）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import jarvis_slack_captain as captain  # noqa: E402

JST = timezone(timedelta(hours=9))
HUB_CHANNEL = "C0CA3M5SNNS"  # #ai-hub
OWNER = "U0C7X79N4P7"  # 本人の名前で出る代筆投稿（Grok・Cursor 経由）
SENDERS = {"U0CMQMUALDP": "ホーク", "U0CM0MLFBGT": "番頭"}
SENDER_NAMES = {"hawk": "ホーク", "grok・ホーク": "ホーク", "banto": "番頭", "番頭": "番頭"}

CHECK_HOUR = 9
MAX_WAIT_SEC = 5 * 3600 + 45 * 60  # job の上限6時間に収める
LATE_LIMIT_HOUR = 18  # 起動がこれより遅い日は見ない

MORNING_RE = re.compile(r"朝\s*の?\s*確認|本日の担当")
# 「朝確認が出ていません」と伝えるだけの短い知らせは朝確認ではない（中身がある代行の投稿は has_substance で数える）
ABSENT_RE = re.compile(r"朝の?確認(が|は)[^。\n]{0,30}(出ていません|出ていない|ありません|未投稿|未着|見当たりません|確認できません)")
# 朝確認の中身（■の見出し・天気・本日の担当）
SUBSTANCE_RE = re.compile(r"^[ \t*_>]*■|天気|本日の担当", re.M)
# 代筆投稿の出し手は、1行目か末尾の署名で名乗っているものだけ数える
HEAD_SENDER_RE = re.compile(r"^【\s*(?:Grok[・･]\s*)?(ホーク|Banto|番頭)|(Banto|番頭(?:さん)?)代行|^【(ホーク|Banto|番頭)[^】]*より】", re.I)
TAIL_SENDER_RE = re.compile(r"^【\s*(?:Grok[・･]\s*)?(ホーク|Banto|番頭)[^】]*より】$", re.I)
SENT_WITH_RE = re.compile(r"使用して送信されました")
ALERT_HEAD = "【見張り】"
ALERT_MORNING = "朝確認がホーク・番頭どちらからも出ていません（15点の13）"
ALERT_BUCHO = "部長の本日分なし"


def message_text(m: dict[str, Any]) -> str:
    """本文。text が空なら blocks／attachments から集める。"""
    t = (m.get("text") or "").strip()
    if t:
        return t
    out: list[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("text", "fallback", "pretext") and isinstance(v, str):
                    out.append(v)
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(m.get("blocks") or [])
    walk(m.get("attachments") or [])
    return "\n".join(out).strip()


def is_top_level(m: dict[str, Any]) -> bool:
    return not m.get("thread_ts") or m.get("thread_ts") == m.get("ts")


def names_of(m: dict[str, Any]) -> list[str]:
    prof = m.get("bot_profile") or {}
    return [str(v).strip() for v in (m.get("username"), prof.get("name")) if v]


def _label(name: str) -> str:
    return "番頭" if name.lower() == "banto" or name.startswith("番頭") else "ホーク"


def sender_of(m: dict[str, Any]) -> str | None:
    """ホーク／番頭の投稿ならその呼び名。他の人・他のボットは None。

    Jarvis アプリの投稿（共通送信。隊長やホークの名前・アイコンを付けて出す）は、
    表示名では数えず、本文の名乗りで見分ける（Webhook で出していた時と同じ）。
    """
    user = m.get("user") or ""
    if not captain.is_jarvis_app(m):
        if user in SENDERS:
            return SENDERS[user]
        for n in names_of(m):
            if n.lower() in SENDER_NAMES:
                return SENDER_NAMES[n.lower()]
        # 他のボットユーザー（大佐・隊長など）は、本文でホークに触れていても数えない
        if user and user != OWNER:
            return None
    lines = [ln.strip().strip("*_ ") for ln in message_text(m).splitlines() if ln.strip()]
    lines = [ln for ln in lines if not SENT_WITH_RE.search(ln)]
    if not lines:
        return None
    hit = HEAD_SENDER_RE.search(lines[0]) or TAIL_SENDER_RE.search(lines[-1])
    if not hit:
        return None
    return _label(next(g for g in hit.groups() if g))


def has_substance(text: str) -> bool:
    """「出ていない」の行を除いた残りに中身があるか。代行の投稿は、残りが2行以上あれば中身ありとする。"""
    rest = [
        ln for ln in text.splitlines()
        if ln.strip() and not ABSENT_RE.search(ln) and not SENT_WITH_RE.search(ln)
        and not TAIL_SENDER_RE.search(ln.strip().strip("*_ "))
    ]
    if SUBSTANCE_RE.search("\n".join(rest)):
        return True
    return "代行" in text and len(rest) >= 2


def is_morning_check(m: dict[str, Any]) -> bool:
    """出し手の確認は呼び出し側（sender_of）で済ませる。"""
    text = message_text(m)
    first = (text.splitlines() or [""])[0]
    if "見張り" in first or (ABSENT_RE.search(text) and not has_substance(text)):
        return False
    return bool(MORNING_RE.search(text))


def is_bucho_today(m: dict[str, Any], bucho: list[str]) -> bool:
    keys = {k.lower() for k in bucho}
    who = [m.get("user") or "", m.get("bot_id") or "", *names_of(m)]
    if not any(w.lower() in keys for w in who if w):
        return False
    return "本日分" in message_text(m)


def already_alerted(messages: list[dict[str, Any]]) -> bool:
    """この見張り（Jarvis アプリの投稿）が当日すでに1行出したか。"""
    for m in messages:
        t = message_text(m)
        if (not m.get("user") or captain.is_jarvis_app(m)) and t.startswith(ALERT_HEAD) and (ALERT_MORNING in t or ALERT_BUCHO in t):
            return True
    return False


def judge(messages: list[dict[str, Any]], bucho: list[str], time_label: str) -> dict[str, Any]:
    """当日の投稿から判定する。alert が None なら何も出さない。"""
    top = sorted((m for m in messages if is_top_level(m)), key=lambda m: float(m.get("ts") or 0))
    morning = next(((m, sender_of(m)) for m in top if sender_of(m) and is_morning_check(m)), None)
    bucho_hit = next((m for m in top if is_bucho_today(m, bucho)), None) if bucho else None

    parts: list[str] = []
    if not morning:
        parts.append(ALERT_MORNING)
    if bucho and not bucho_hit:
        parts.append(ALERT_BUCHO)
    alert = f"{ALERT_HEAD}{time_label} 時点で{'／'.join(parts)}" if parts else None
    return {
        "posts": len(top),
        "morning": (float(morning[0]["ts"]), morning[1]) if morning else None,
        "bucho": "skip" if not bucho else ("found" if bucho_hit else "missing"),
        "alert": alert,
        "duplicate": bool(alert) and already_alerted(top),
    }


def plan_wait(now: datetime) -> tuple[str, float]:
    """定時起動の時刻から (check|sleep|skip, 待つ秒) を決める。"""
    target = now.replace(hour=CHECK_HOUR, minute=0, second=0, microsecond=0)
    if target <= now:
        if now.hour < LATE_LIMIT_HOUR:
            return "check", 0
        target += timedelta(days=1)
    wait = (target - now).total_seconds()
    if wait <= MAX_WAIT_SEC:
        return "sleep", wait
    return "skip", wait


def time_label(as_of: datetime) -> str:
    """ほぼ 9:00 なら 9:00。遅れて起動した時は実際の時刻。"""
    if as_of.hour == CHECK_HOUR and as_of.minute < 15:
        return f"{CHECK_HOUR}:00"
    return f"{as_of.hour}:{as_of.minute:02d}"


def fetch_history(token: str, oldest: float, latest: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(20):
        params = {"channel": HUB_CHANNEL, "oldest": f"{oldest:.6f}", "latest": f"{latest:.6f}", "inclusive": "true", "limit": "200"}
        if cursor:
            params["cursor"] = cursor
        req = urllib.request.Request(
            "https://slack.com/api/conversations.history?" + urllib.parse.urlencode(params),
            headers={"Authorization": f"Bearer {token}"},
        )
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 2:
                    raise
                time.sleep(20)
        if not data.get("ok"):
            raise RuntimeError(str(data.get("error") or "slack_api_error"))
        out.extend(data.get("messages") or [])
        cursor = (data.get("response_metadata") or {}).get("next_cursor") or ""
        if not cursor:
            return out
    raise RuntimeError("too_many_pages")


def post_hub(text: str) -> int:
    if not (os.environ.get("SLACK_WEBHOOK_AI_TEAM_HUB") or "").strip():
        print("❌ SLACK_WEBHOOK_AI_TEAM_HUB がありません（#report に落ちないよう止める）", file=sys.stderr)
        return 2
    return subprocess.run(
        [sys.executable, str(HERE / "jarvis_slack_webhook_post.py"), "--channel", "hub", "--text", text,
         "--signal", "off", "--no-fb-footer", "--username", "朝の見張り", "--agent", "000"],
    ).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="Slack に出さず標準出力へ")
    ap.add_argument("--date", default="", help="YYYY-MM-DD の 9:00 時点で判定（--dry-run のみ）")
    ap.add_argument("--wait", action="store_true", help="9:00 JST まで待ってから判定（定時起動用）")
    args = ap.parse_args(argv)
    if args.date and not args.dry_run:
        ap.error("--date は --dry-run と一緒に使う")

    if args.wait:
        action, sec = plan_wait(datetime.now(JST))
        if action == "skip":
            print(f"⏭ 次の 9:00 まで {sec / 3600:.1f} 時間。後の定時起動に任せる")
            return 0
        if action == "sleep":
            print(f"⏳ 9:00 JST まで {sec / 60:.0f} 分待つ", flush=True)
            time.sleep(sec + 5)

    now = datetime.now(JST)
    if args.date:
        day = date.fromisoformat(args.date)
        as_of = min(now, datetime(day.year, day.month, day.day, CHECK_HOUR, tzinfo=JST))
    else:
        as_of = now
    start = as_of.replace(hour=0, minute=0, second=0, microsecond=0)
    if args.date and as_of.date() != date.fromisoformat(args.date):
        ap.error("--date に未来の日は指定できない")

    token = (os.environ.get("SLACK_BOT_TOKEN") or "").strip()
    if not token:
        print("❌ SLACK_BOT_TOKEN がありません", file=sys.stderr)
        return 2
    try:
        messages = fetch_history(token, start.timestamp(), as_of.timestamp())
    except Exception as e:  # noqa: BLE001 — 読めない時は「無い」と判定せず失敗にする
        hint = "（ボットを #ai-hub に招待する）" if str(e) == "not_in_channel" else ""
        print(f"❌ #ai-hub を読めません: {e}{hint}。判定せず、投稿もしない", file=sys.stderr)
        return 1

    bucho = [s.strip() for s in (os.environ.get("MORNING_WATCH_BUCHO") or "").split(",") if s.strip()]
    r = judge(messages, bucho, time_label(as_of))
    print(f"判定対象: {start:%Y-%m-%d %H:%M} 〜 {as_of:%H:%M} JST・トップレベル投稿 {r['posts']} 件")
    if r["morning"]:
        ts, who = r["morning"]
        print(f"朝確認: あり（{datetime.fromtimestamp(ts, JST):%H:%M} {who}）")
    else:
        print("朝確認: なし")
    print("部長の本日分: " + {"skip": "見ない（未設定）", "found": "あり", "missing": "なし"}[r["bucho"]])
    if not r["alert"]:
        print("結果: 何も出さない")
        return 0
    if r["duplicate"]:
        print("結果: 当日の見張りは投稿済み → 何も出さない")
        return 0
    if args.dry_run:
        print(f"--- dry-run（#ai-hub には出さない）---\n{r['alert']}\n---")
        return 0
    print("結果: #ai-hub に1行出す")
    return post_hub(r["alert"])


if __name__ == "__main__":
    raise SystemExit(main())
