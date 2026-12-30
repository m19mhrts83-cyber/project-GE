#!/usr/bin/env python3
"""今日（日本時間の 0:00〜24:00）の Google カレンダーの予定を一覧にする（読むだけ）。

何をする物か:
  入力  Google カレンダー1つ（既定は認可したアカウントの primary）
  出力  標準出力に Markdown の一覧。--json なら {"date", "events": [{summary, start, end, location, description}]}
  カレンダーには書き込まない。Slack へも出さない。AI は呼ばない。

使い方（リポの直下で。Google API の入った Python を使う）:
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/google_calendar_today.py --check  # 設定の確認だけ（通信・書き込みなし）
  "$PY" scripts/google_calendar_today.py          # Markdown で出す
  "$PY" scripts/google_calendar_today.py --json   # JSON で出す
  "$PY" scripts/google_calendar_today.py --auth   # Google の認可だけ（ブラウザを開く。--login-hint で選ぶ人を変えられる）
  予定の件名・場所・メモがそのまま出るので、公開の場所に貼らない。

設定（すべて任意。環境変数 → .env.jarvis_private の順に読む。名前の一覧は config/personal.example.env）:
  JARVIS_CALENDAR_TODAY_ID     読むカレンダーの ID（既定 primary）
  JARVIS_CALENDAR_TODAY_LABEL  Markdown の見出しに出す呼び名（既定「admin カレンダー」）
  KURASHIFT_MAIL_TOKEN_DIR     token_calendar.json の置き場（既定 リポの 215 のマニュアルフォルダ）
  GMAIL_CREDENTIALS_PATH       OAuth の credentials.json（既定 同上）
  GMAIL_ADMIN_EMAIL            認可の画面で選ぶ Google アカウント（--auth の時だけ使う）

秘密:
  token_calendar.json と credentials.json だけ。値も置き場も表示しない。失敗の理由は例外の種類と HTTP の番号だけを出す。
  token の期限が切れていれば更新して、同じファイルに保存する。

画面（ブラウザ）:
  Selenium は使わない。API だけなので、画面なし・画面ロック中でも動く。
  token が無い・更新できない時は、ブラウザを開いて待たずに終了コード 1 で止まる。
  認可だけは本人の同意の画面が要るので、画面なしにはできない（--auth）。

呼び出し元: scripts/jarvis_weather_morning_brief.py（import して fetch_events と format_md を使う）。単体の定期実行は無い。

終了コード: 0 出せた（予定なしも 0）／1 読めない・認可できない、--check で不足あり／2 引数の誤り

テスト: scripts/tests/test_google_calendar_today.py（ネット・本物の token なし）
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
MANUAL = (
    Path(__file__).resolve().parents[1]
    / "215_kamiooya"
    / "C1_cursor"
    / "1b_Cursorマニュアル"
)
TOKEN_NAME = "token_calendar.json"
DEFAULT_LABEL = "admin カレンダー"

CALENDAR_ENV = "JARVIS_CALENDAR_TODAY_ID"
LABEL_ENV = "JARVIS_CALENDAR_TODAY_LABEL"
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
CREDENTIALS_ENV = "GMAIL_CREDENTIALS_PATH"
ACCOUNT_ENV = "GMAIL_ADMIN_EMAIL"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402


def setting(name: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def token_path() -> Path:
    raw = setting(TOKEN_DIR_ENV)
    return (Path(raw).expanduser() if raw else MANUAL) / TOKEN_NAME


def credentials_path() -> Path:
    raw = setting(CREDENTIALS_ENV)
    return Path(raw).expanduser() if raw else MANUAL / "credentials.json"


def _load_credentials(
    *, login_hint: str | None = None, auth_console: bool = False, allow_browser: bool = False
) -> Any:
    """予定の登録スクリプトと同じ認可を使う。既定ではブラウザを開かず、使えなければ例外にする。"""
    if str(MANUAL) not in sys.path:
        sys.path.insert(0, str(MANUAL))
    import google_calendar_create as gcc

    # 置き場は向こうのモジュールの定数なので、設定に合わせて差し替える
    gcc.TOKEN_PATH = token_path()
    gcc.CREDENTIALS_PATH = credentials_path()
    return gcc._load_credentials(
        login_hint=login_hint or None, auth_console=auth_console, allow_browser=allow_browser
    )


def _reason(exc: Exception) -> str:
    """例外の本文には置き場やカレンダーの ID が混ざるので、種類と番号だけ出す。"""
    status = getattr(getattr(exc, "resp", None), "status", None)
    return type(exc).__name__ + (f" HTTP {status}" if status else "")


def today_bounds() -> tuple[str, str]:
    now = datetime.now(JST)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    fmt = "%Y-%m-%dT%H:%M:%S"
    return start.strftime(fmt), end.strftime(fmt)


def fetch_events(*, login_hint: str | None = None) -> list[dict]:
    """今日の予定。login_hint は認可の画面だけで使う物なので、ふだんは省く。"""
    # jarvis_weather_morning_brief.py が _load_credentials を差し替えるので、この名前と引数で呼ぶ
    creds = _load_credentials(login_hint=login_hint, auth_console=False)
    from googleapiclient.discovery import build

    service = build("calendar", "v3", credentials=creds, cache_discovery=False)
    tmin, tmax = today_bounds()
    query = {
        "calendarId": setting(CALENDAR_ENV) or "primary",
        "timeMin": f"{tmin}+09:00",
        "timeMax": f"{tmax}+09:00",
        "singleEvents": True,
        "orderBy": "startTime",
        "maxResults": 50,
    }
    items: list[dict] = []
    while True:
        resp = service.events().list(**query).execute()
        items.extend(resp.get("items") or [])
        if not resp.get("nextPageToken"):
            break
        query["pageToken"] = resp["nextPageToken"]
    out: list[dict] = []
    for ev in items:
        start = ev.get("start") or {}
        end = ev.get("end") or {}
        out.append(
            {
                "summary": ev.get("summary") or "(無題)",
                "start": start.get("dateTime") or start.get("date") or "",
                "end": end.get("dateTime") or end.get("date") or "",
                "location": ev.get("location") or "",
                "description": (ev.get("description") or "")[:4000],
            }
        )
    return out


def format_md(events: list[dict], day: str) -> str:
    lines = [f"# 本日の予定（{day} · {setting(LABEL_ENV) or DEFAULT_LABEL}）", ""]
    if not events:
        lines.append("- （予定なし）")
        return "\n".join(lines) + "\n"
    for ev in events:
        t = ev["start"].replace("T", " ")[:16] if ev["start"] else "終日"
        loc = f" @ {ev['location']}" if ev.get("location") else ""
        lines.append(f"- **{t}** {ev['summary']}{loc}")
        desc = (ev.get("description") or "").strip()
        if desc:
            one = " ".join(desc.split())
            if len(one) > 160:
                one = one[:157] + "…"
            lines.append(f"  - メモ: {one}")
    return "\n".join(lines) + "\n"


def check() -> int:
    """設定の確認だけ。通信も書き込みもしない。値と置き場は出さない。"""
    problems: list[str] = []
    print("設定の確認（通信・書き込みなし）")
    print(f"- カレンダー: {'設定したカレンダー' if setting(CALENDAR_ENV) else '既定（primary）'}")
    print(f"- 見出しの呼び名: {'設定あり' if setting(LABEL_ENV) else '既定'}")
    if token_path().is_file():
        print(f"- {TOKEN_NAME}: あり（期限切れかどうかは、つながないと分からない）")
    else:
        problems.append(f"{TOKEN_NAME} がありません（--auth で認可する。置き場は {TOKEN_DIR_ENV}）")
    # 認可し直す時に要る物。token が使えるうちは無くても読める
    print(f"- credentials.json: {'あり' if credentials_path().is_file() else f'無い（--auth の時に要る。{CREDENTIALS_ENV}）'}")
    for module in ("googleapiclient", "google_auth_oauthlib"):
        if importlib.util.find_spec(module) is None:
            problems.append(f"Python に {module} が入っていません")
    for p in problems:
        print(f"- 不足: {p}")
    print("結果: " + ("不足あり" if problems else "OK"))
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="今日の Google カレンダーの予定を一覧にする（読むだけ）")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="JSON で出す")
    mode.add_argument("--check", action="store_true", help="設定の確認だけ（通信・書き込みなし）")
    mode.add_argument("--auth", action="store_true", help="Google の認可だけ（ブラウザを開く）")
    ap.add_argument("--login-hint", help=f"認可の画面で選ぶ Google アカウント（既定 {ACCOUNT_ENV}。--auth の時だけ使う）")
    args = ap.parse_args(argv)

    if args.check:
        return check()
    try:
        if args.auth:
            _load_credentials(login_hint=args.login_hint or setting(ACCOUNT_ENV), allow_browser=True)
            print("認可 OK")
            return 0
        day = datetime.now(JST).strftime("%Y-%m-%d")
        events = fetch_events(login_hint=args.login_hint)
    except FileNotFoundError:
        print(f"calendar error: 使える {TOKEN_NAME} が無く、認可に要る credentials.json も無い（{CREDENTIALS_ENV}）", file=sys.stderr)
        return 1
    except PermissionError:
        print(f"calendar error: {TOKEN_NAME} が無いか更新できません（--auth で認可し直す）", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"calendar error: {_reason(exc)}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"date": day, "events": events}, ensure_ascii=False, indent=2))
        return 0
    print(format_md(events, day))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
