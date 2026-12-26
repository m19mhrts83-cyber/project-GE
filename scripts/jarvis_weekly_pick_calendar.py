#!/usr/bin/env python3
"""今週の9件（Nody /week）に出す Google カレンダー3週間分を sync_meta に置く（Mac で動かす）。

カレンダーの認証は Mac にしかないので、GHA ではなく launchd（日曜 16:30 と毎朝 6:30）で動かす。
置き場: sync_meta.weekly_pick_calendar（{generated_at, from, to, events:[{date,start,end,all_day,title,kind}]}）
- 家族の予定はタスクではなく「参考」として画面に薄く出す。本文・場所は持ち出さない（件名と時刻だけ）。
- 祝日は日本の祝日カレンダーから。

  python scripts/jarvis_weekly_pick_calendar.py --dry-run     # 読むだけ（sync_meta に置かない）
  python scripts/jarvis_weekly_pick_calendar.py --publish     # sync_meta に置く
  （launchd からは launchd/weekly_pick_calendar_runner.sh 経由。使い方・設定の正本はランナーの先頭コメント）

設定（環境変数。秘密の .env＝.env.jarvis_private に書いてもよい。見本 config/weekly_pick_calendar_runner.example.env）:
  WEEKLY_PICK_CALENDAR_LOGIN_HINT       ブラウザで認可し直す時に選ぶ Google アカウント（--login-hint でも可。無くても動く）
  WEEKLY_PICK_CALENDAR_ID               読むカレンダー（既定 primary。--calendar-id でも可）
  WEEKLY_PICK_CALENDAR_FAMILY_KEYWORDS  「家族」に色分けする語の追加分（カンマ区切り。子の名前・塾名などはここへ）
  WEEKLY_PICK_CALENDAR_NO_BROWSER=1     認可切れの時にブラウザを開かず 3 で終わる（--no-browser と同じ。ランナーは既定で 1）
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY   --publish の時だけ要る（値は出さない）
認証: 215_kamiooya/C1_cursor/1b_Cursorマニュアル/ の credentials.json と token_calendar.json（リポには入れない）。
終了コード: 0=成功 / 1=想定外の失敗 / 2=設定が足りない（Supabase の環境変数なし）/ 3=カレンダーの認可し直しが要る
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
KEY = "weekly_pick_calendar"
HOLIDAYS = "ja.japanese#holiday@group.v.calendar.google.com"
TODOIST_CAL_HINT = "Todoist"  # Todoist 連携カレンダーはタスクと二重になるので読まない
MANUAL_DIR = Path(__file__).resolve().parents[1] / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
# 「家族」に色分けする一般語。個人の名前・通う先などは WEEKLY_PICK_CALENDAR_FAMILY_KEYWORDS へ（リポに書かない）
BASE_FAMILY_KEYWORDS = ("家族", "学校", "中学", "高校", "塾", "説明会", "入試", "運動会", "クリニック")
EXIT_CONFIG = 2
EXIT_AUTH = 3


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


def family_keywords(env: dict[str, str] | None = None) -> tuple[str, ...]:
    env = os.environ if env is None else env
    extra = [w.strip() for w in (env.get("WEEKLY_PICK_CALENDAR_FAMILY_KEYWORDS") or "").split(",") if w.strip()]
    return BASE_FAMILY_KEYWORDS + tuple(extra)


def window(today: date) -> tuple[date, date]:
    """今日から、割り付ける週（次の月曜から）の3週間後の日曜まで。"""
    monday = today if today.weekday() == 0 else today + timedelta(days=7 - today.weekday())
    return today, monday + timedelta(days=20)


def slim(ev: dict[str, Any], kind: str) -> dict[str, Any] | None:
    if ev.get("status") == "cancelled":
        return None
    s, e = ev.get("start") or {}, ev.get("end") or {}
    if "date" in s:
        start = s["date"]
        return {"date": start, "start": None, "end": None, "all_day": True,
                "title": (ev.get("summary") or "(無題)")[:60], "kind": kind,
                "end_date": (date.fromisoformat(e.get("date", start)) - timedelta(days=1)).isoformat()}
    st = datetime.fromisoformat(s.get("dateTime")).astimezone(JST)
    en = datetime.fromisoformat(e.get("dateTime") or s.get("dateTime")).astimezone(JST)
    return {"date": st.date().isoformat(), "start": st.strftime("%H:%M"), "end": en.strftime("%H:%M"),
            "all_day": False, "title": (ev.get("summary") or "(無題)")[:60], "kind": kind}


def classify(title: str, keywords: tuple[str, ...] | None = None) -> str:
    """家族（子ども・学校・塾・通院）か、それ以外か。色分けだけに使う"""
    fam = family_keywords() if keywords is None else keywords
    return "family" if any(k in title for k in fam) else "event"


class AuthRequired(RuntimeError):
    """トークンが切れていて、ブラウザでの認可し直しが要る（画面なしでは進めない）"""


def fetch(today: date, login_hint: str | None, *, calendar_id: str = "primary",
          allow_browser: bool = True) -> list[dict[str, Any]]:
    sys.path.insert(0, str(MANUAL_DIR))
    from google_calendar_create import _load_credentials  # noqa: PLC0415
    from googleapiclient.discovery import build  # noqa: PLC0415

    try:
        creds = _load_credentials(login_hint=login_hint, auth_console=False, allow_browser=allow_browser)
    except (PermissionError, FileNotFoundError) as e:  # 認可し直し・credentials.json 置き直しが要る時
        raise AuthRequired(str(e)) from e
    svc = build("calendar", "v3", credentials=creds)
    a, b = window(today)
    tmin, tmax = f"{a.isoformat()}T00:00:00+09:00", f"{(b + timedelta(days=1)).isoformat()}T00:00:00+09:00"
    keywords = family_keywords()
    out: list[dict[str, Any]] = []
    for cal, kind in ((calendar_id, None), (HOLIDAYS, "holiday")):
        token = None
        for _ in range(5):
            resp = svc.events().list(calendarId=cal, timeMin=tmin, timeMax=tmax, singleEvents=True,
                                     orderBy="startTime", maxResults=250, pageToken=token).execute()
            for ev in resp.get("items") or []:
                k = kind or classify(ev.get("summary") or "", keywords)
                row = slim(ev, k)
                if row:
                    out.append(row)
            token = resp.get("nextPageToken")
            if not token:
                break
    out.sort(key=lambda r: (r["date"], r["start"] or ""))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--publish", action="store_true", help="sync_meta に置く")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--login-hint", default=os.environ.get("WEEKLY_PICK_CALENDAR_LOGIN_HINT") or None,
                    help="認可し直す時の Google アカウント（既定: WEEKLY_PICK_CALENDAR_LOGIN_HINT）")
    ap.add_argument("--calendar-id", default=os.environ.get("WEEKLY_PICK_CALENDAR_ID") or "primary",
                    help="読むカレンダー（既定: WEEKLY_PICK_CALENDAR_ID、無ければ primary）")
    ap.add_argument("--no-browser", action="store_true",
                    default=_truthy(os.environ.get("WEEKLY_PICK_CALENDAR_NO_BROWSER")),
                    help="認可切れでもブラウザを開かず終了コード 3 で終わる（launchd 向け）")
    a = ap.parse_args(argv)
    publish = a.publish and not a.dry_run
    if publish:
        missing = [k for k in ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY") if not os.environ.get(k)]
        if missing:
            print("設定が足りない（.env.jarvis_private を確かめる）: " + ", ".join(missing), file=sys.stderr)
            return EXIT_CONFIG
    today = datetime.now(JST).date()
    try:
        events = fetch(today, a.login_hint, calendar_id=a.calendar_id, allow_browser=not a.no_browser)
    except AuthRequired as e:
        print(f"カレンダーの認可し直しが要る（画面なしでは進めない）: {e}", file=sys.stderr)
        print("手で1回: python scripts/jarvis_weekly_pick_calendar.py --dry-run（ブラウザが開く）", file=sys.stderr)
        return EXIT_AUTH
    f, t = window(today)
    value = {"generated_at": datetime.now(JST).isoformat(timespec="seconds"), "from": f.isoformat(), "to": t.isoformat(), "events": events}
    print(f"calendar: {f}〜{t} {len(events)} 件")
    if not publish:
        print(json.dumps(events[:20], ensure_ascii=False, indent=1))
        return 0
    from supabase import create_client  # noqa: PLC0415

    sb = create_client(os.environ["JARVIS_SUPABASE_URL"], os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"])
    sb.table("sync_meta").upsert({"key": KEY, "value": json.dumps(value, ensure_ascii=False),
                                  "updated_at": datetime.now(JST).isoformat()}, on_conflict="key").execute()
    print("published sync_meta." + KEY)
    return 0


if __name__ == "__main__":
    sys.exit(main())
