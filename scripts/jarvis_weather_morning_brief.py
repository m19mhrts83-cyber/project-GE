#!/usr/bin/env python3
"""朝の天気＋カレンダー＋交通ヒントを1枚の材料にまとめ、JarvisBox（target: weather）へ置く。

何をする物か:
  入力  天気（Open-Meteo・鍵なし）／今日の Google カレンダーの予定／予約メールの断片（Gmail・読むだけ）／
        乗換の候補（Yahoo!路線情報。jarvis_weather_transit_hints.py が引く）
  出力  JarvisBox の振り分け先（既定 weather）に置く MD 1枚。書くのは jarvis_bucho_outbox_write.py
  Slack へは投稿しない。置いた材料を天気お知らせの Bot が読んで投稿する。AI は呼ばない。

使い方（リポの直下で。Google API と PyYAML の入った Python を使う）:
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/jarvis_weather_morning_brief.py --check       # 設定の確認だけ（通信・書き込みなし）
  "$PY" scripts/jarvis_weather_morning_brief.py --dry-run     # 材料を画面に出すだけ（箱へ置かない）
  "$PY" scripts/jarvis_weather_morning_brief.py --skip-gmail  # ★予約メールを見ずに置く
  "$PY" scripts/jarvis_weather_morning_brief.py               # ★材料を箱へ置く（本番と同じ）
  --dry-run も天気・カレンダー・Gmail は読みに行く（カレンダーの token を更新した時はファイルに保存する）。
  予定と予約メールの中身が画面に出るので、公開の場所に貼らない。

設定（すべて任意。環境変数 → .env.jarvis_private の順に読む。名前の一覧は config/personal.example.env）:
  HOME_LAT・HOME_LON                   天気を見る地点。両方そろわない・数字でない時は市の範囲のおおまかな座標
  HOME_STATION                         乗換検索の出発駅。無ければ jarvis_weather_transit_hints.py の既定
  JARVIS_WEATHER_TRANSIT_BUFFER_MIN    予定の何分前に着く便を探すか（既定 15）
  JARVIS_WEATHER_OUTBOX_TARGET         JarvisBox の振り分け先（既定 weather）
  JARVIS_WEATHER_POST_TIME             材料に書く Bot の投稿時刻（既定 6:30。書くだけで、時刻は動かない）
  KURASHIFT_MAIL_TOKEN_DIR             Google の token の置き場（既定 リポの 215 のマニュアルフォルダ）
  GMAIL_CREDENTIALS_PATH               OAuth の credentials.json（既定 同上）
  JARVIS_PYTHON_MAC                    箱へ書く子スクリプトの Python（既定 ホーム直下の selenium_env → 起動した Python）

秘密:
  token_calendar.json（予定）と token_livingsupport.json（予約メール。無ければ token_calendar.json）だけ。
  値も置き場も表示しない。失敗の理由は例外の種類と HTTP の番号だけを出す。

画面（ブラウザ）:
  Selenium は使わない。API だけなので、画面なし・画面ロック中でも動く。
  カレンダーの token が使えない時は、ブラウザを開いて待たずに「取得失敗」と材料に書いて先へ進む。
  認可のやり直しは scripts/jarvis_todoist_calendar_sync.py --auth（同じ token_calendar.json を使う）。

定期実行: launchd/weather_morning_brief_runner.sh（毎日 6:05）。朝の更新 jarvis_morning_mac_refresh.py も呼ぶ。

終了コード:
  0 材料を置いた（天気・予定の片方が取れなくても、その旨を書いて置く。理由は標準エラーにも出す）
  1 箱へ書く子スクリプトを起動できない、--check で不足あり／2 設定・引数の誤り／ほかは子スクリプトの終了コード

テスト: scripts/tests/test_jarvis_weather_morning_brief.py（ネット・本物の token なし）
"""

from __future__ import annotations

import argparse
import functools
import importlib.util
import json
import math
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
OUTBOX = REPO / "scripts" / "jarvis_bucho_outbox_write.py"
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
CALENDAR_TOKEN = "token_calendar.json"
GMAIL_TOKENS = ("token_livingsupport.json", CALENDAR_TOKEN)  # 先にある方を使う

LAT_ENV = "HOME_LAT"
LON_ENV = "HOME_LON"
STATION_ENV = "HOME_STATION"
BUFFER_ENV = "JARVIS_WEATHER_TRANSIT_BUFFER_MIN"
TARGET_ENV = "JARVIS_WEATHER_OUTBOX_TARGET"
POST_TIME_ENV = "JARVIS_WEATHER_POST_TIME"
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
CREDENTIALS_ENV = "GMAIL_CREDENTIALS_PATH"
PYTHON_ENV = "JARVIS_PYTHON_MAC"

sys.path.insert(0, str(REPO / "scripts"))
from jarvis_personal_config import personal_value  # noqa: E402
from jarvis_weather_transit_hints import (  # noqa: E402
    build_transit_section,
    gmail_reservation_snippets,
)

# 市の範囲の大まかな座標（HOME_LAT 未設定時の既定。正確な位置は公開リポに書かない）
DEFAULT_LAT = 35.1
DEFAULT_LON = 137.0
DEFAULT_BUFFER_MIN = 15
DEFAULT_TARGET = "weather"
DEFAULT_POST_TIME = "6:30"

# 降水確率の時間帯（JST）— Slack UI FB 2026-10-22
# 午前 5–11 / 午後 12–16 / 夕方 17–20 / 夜 21–4
POP_BUCKETS: tuple[tuple[str, range], ...] = (
    ("午前", range(5, 12)),
    ("午後", range(12, 17)),
    ("夕方", range(17, 21)),
    ("夜", range(21, 24)),  # 0–4 は別途 night_early
)


class SetupError(Exception):
    """設定が原因で進めない。文面に設定の値を入れない。"""


def setting(name: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def token_dir() -> Path:
    raw = setting(TOKEN_DIR_ENV)
    return Path(raw).expanduser() if raw else MANUAL


def credentials_path() -> Path:
    raw = setting(CREDENTIALS_ENV)
    return Path(raw).expanduser() if raw else MANUAL / "credentials.json"


def child_python() -> str:
    """箱へ書く子スクリプトの Python。設定 → ホーム直下の既定 → 起動した Python の順。"""
    raw = setting(PYTHON_ENV)
    if raw:
        return str(Path(raw).expanduser())
    default = Path.home() / "selenium_env" / "venv" / "bin" / "python"
    return str(default) if default.is_file() else sys.executable


def transit_options() -> dict:
    """build_transit_section に渡す設定。駅が未設定なら渡さず、向こうの既定に任せる。"""
    raw = setting(BUFFER_ENV)
    try:
        buffer_min = int(raw) if raw else DEFAULT_BUFFER_MIN
    except ValueError:
        buffer_min = -1
    if buffer_min < 0:
        raise SetupError(f"{BUFFER_ENV} は 0 以上の整数で書いてください")
    options: dict = {"buffer_min": buffer_min}
    station = setting(STATION_ENV)
    if station:
        options["home_station"] = station
    return options


def _reason(exc: Exception) -> str:
    """例外の本文には接続先・置き場・カレンダーの ID が混ざるので、種類と番号だけ出す。"""
    status = getattr(exc, "code", None) or getattr(getattr(exc, "resp", None), "status", None)
    return type(exc).__name__ + (f" HTTP {status}" if isinstance(status, int) else "")


def _warn(message: str) -> None:
    print(f"# {message}", file=sys.stderr)


def home_lat_lon_from_settings() -> tuple[float, float] | None:
    """設定した地点。両方そろい、緯度経度として読める時だけ返す。"""
    try:
        lat, lon = float(setting(LAT_ENV)), float(setting(LON_ENV))
    except ValueError:
        return None
    if not (math.isfinite(lat) and math.isfinite(lon) and abs(lat) <= 90 and abs(lon) <= 180):
        return None
    return lat, lon


def load_home_lat_lon() -> tuple[float, float]:
    return home_lat_lon_from_settings() or (DEFAULT_LAT, DEFAULT_LON)


def fetch_open_meteo(lat: float, lon: float) -> dict:
    params = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "daily": "weathercode,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "hourly": "precipitation_probability",
            "timezone": "Asia/Tokyo",
            "forecast_days": 2,
        }
    )
    url = f"https://api.open-meteo.com/v1/forecast?{params}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


WMO_LABELS = {
    0: "快晴",
    1: "おおむね晴れ",
    2: "一部曇り",
    3: "曇り",
    45: "霧",
    48: "霧氷",
    51: "弱い霧雨",
    53: "霧雨",
    55: "強い霧雨",
    61: "雨",
    63: "やや強い雨",
    65: "強い雨",
    80: "にわか雨",
    81: "強いのにわか雨",
    95: "雷雨",
}


def _day_prefix(iso_day: str) -> str:
    return iso_day[:10]


def precip_buckets_for_day(data: dict, day: str) -> dict[str, int | None]:
    """指定日の時間帯別・最大降水確率（%）。"""
    hourly = data.get("hourly") or {}
    times = hourly.get("time") or []
    pops = hourly.get("precipitation_probability") or []
    buckets: dict[str, list[int]] = {name: [] for name, _ in POP_BUCKETS}
    target = _day_prefix(day)
    for t, p in zip(times, pops):
        if not isinstance(t, str) or len(t) < 13:
            continue
        if _day_prefix(t) != target:
            continue
        if p is None:
            continue
        try:
            h = int(t[11:13])
            val = int(p)
        except (TypeError, ValueError):
            continue
        if h < 5:
            buckets["夜"].append(val)
            continue
        for name, hours in POP_BUCKETS:
            if h in hours:
                buckets[name].append(val)
                break
    return {k: (max(v) if v else None) for k, v in buckets.items()}


def format_pop_buckets(buckets: dict[str, int | None]) -> str:
    parts: list[str] = []
    for name, _ in POP_BUCKETS:
        v = buckets.get(name)
        if v is None:
            parts.append(f"{name}—")
        else:
            parts.append(f"{name}{v}%")
    return " / ".join(parts)


def weather_summary(data: dict, *, day: str | None = None) -> str:
    """材料用・複数行。項目間は空行前提で Grok が Slack に載せる。"""
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    idx = 0
    if day and dates:
        target = _day_prefix(day)
        for i, d in enumerate(dates):
            if _day_prefix(str(d)) == target:
                idx = i
                break
    code = (daily.get("weathercode") or [0] * (idx + 1))[idx]
    tmax = (daily.get("temperature_2m_max") or [None] * (idx + 1))[idx]
    tmin = (daily.get("temperature_2m_min") or [None] * (idx + 1))[idx]
    day_key = day or (str(dates[idx]) if dates else datetime.now(JST).strftime("%Y-%m-%d"))
    buckets = precip_buckets_for_day(data, day_key)
    label = WMO_LABELS.get(int(code), f"コード{code}")
    lines = [f"天気: {label}"]
    if tmax is not None and tmin is not None:
        lines.append(f"気温: {tmin:.0f}〜{tmax:.0f}℃")
    pop_line = format_pop_buckets(buckets)
    if any(v is not None for v in buckets.values()):
        lines.append(f"降水確率: {pop_line}")
    else:
        pop = (daily.get("precipitation_probability_max") or [None] * (idx + 1))[idx]
        if pop is not None:
            lines.append(f"降水確率: {pop}%（日最大・時間帯不明）")
    return "\n".join(lines)


def weather_summary_tomorrow(data: dict, *, today: str) -> str | None:
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    if len(dates) < 2:
        return None
    tomorrow = str(dates[1])
    if _day_prefix(tomorrow) == _day_prefix(today):
        return None
    return weather_summary(data, day=tomorrow)


def fetch_calendar(day: str) -> tuple[list[dict], str]:
    """今日の予定と、その MD。token が使えない時はブラウザを開かずに例外にする。"""
    if str(MANUAL) not in sys.path:
        sys.path.insert(0, str(MANUAL))
    import google_calendar_create as gcc
    import google_calendar_today as gct

    # 置き場とブラウザの可否は向こうのモジュールの中で決まるので、ここで差し替える。
    # そのままだと、token が切れた朝に launchd の裏でブラウザの認可を待ち続ける
    gcc.TOKEN_PATH = token_dir() / CALENDAR_TOKEN
    gcc.CREDENTIALS_PATH = credentials_path()
    gct._load_credentials = functools.partial(gcc._load_credentials, allow_browser=False)
    # login_hint は認可の画面だけで使う物なので、ここでは空でよい
    events = gct.fetch_events(login_hint="")
    return events, gct.format_md(events, day)


def gmail_token_path() -> Path | None:
    for name in GMAIL_TOKENS:
        path = token_dir() / name
        if path.is_file():
            return path
    return None


def _gmail_service_admin():
    """予約メールを読む Gmail。使えない時は None（予約メールなしで材料を作る）。"""
    token = gmail_token_path()
    if token is None:
        _warn("予約メール: token が無いので見ない")
        return None
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        scopes = [
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/calendar.readonly",
            "https://www.googleapis.com/auth/calendar.events",
        ]
        creds = Credentials.from_authorized_user_file(str(token), scopes)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        return build("gmail", "v1", credentials=creds)
    except Exception as exc:  # noqa: BLE001 予約メールは参考なので、無くても続ける
        _warn(f"予約メール: 読めない（{_reason(exc)}）")
        return None


def build_body(
    calendar_md: str,
    weather_today: str,
    transit_md: str,
    gmail_lines: list[str],
    *,
    weather_tomorrow: str | None = None,
    target: str = DEFAULT_TARGET,
    post_time: str = DEFAULT_POST_TIME,
) -> str:
    day = datetime.now(JST).strftime("%Y-%m-%d")
    gmail_block = ""
    if gmail_lines:
        gmail_block = "## 予約メール断片（Gmail · 参考）\n" + "\n".join(gmail_lines) + "\n\n"
    tomorrow_block = ""
    if weather_tomorrow:
        tomorrow_block = f"## 明日の天気\n{weather_tomorrow}\n\n"
    return (
        f"## 天気（{day}）\n{weather_today}\n\n"
        f"{tomorrow_block}"
        f"## 予定\n{calendar_md}\n"
        f"{transit_md}\n"
        f"{gmail_block}"
        f"---\n"
        f"target: {target} · ホーク参謀傘下 · @天気お知らせ Bot が {post_time} に投稿\n"
        f"指示: 「## 乗る便（何時何分）」の発時刻・列車名／便名をそのまま投稿に載せる。"
        f"予約があれば予約優先。パスワード禁止。時刻をでっち上げない。\n"
        f"投稿レイアウト（Slack UI FB 2026-10-22）:\n"
        f"- 各項目（今日の天気／予定／乗る便／明日／メモ）は1行ずつ。項目のあいだに空行を入れる。\n"
        f"- 本日の降水確率は 午前／午後／夕方／夜 の4帯で書く"
        f"（材料の「降水確率: 午前…」をそのまま使う。ざっくり1値にまとめない）。\n"
    )


def check() -> int:
    """設定の確認だけ。通信も書き込みもしない。地点・駅・置き場の値は出さない。"""
    problems: list[str] = []
    print("設定の確認（通信・書き込みなし）")
    if home_lat_lon_from_settings():
        print("- 地点: 設定あり")
    elif setting(LAT_ENV) or setting(LON_ENV):
        problems.append(f"{LAT_ENV}・{LON_ENV} は両方を緯度経度の数字で書く（今は既定のおおまかな座標になる）")
    else:
        print("- 地点: 既定のおおまかな座標")
    try:
        options = transit_options()
        station = "設定あり" if "home_station" in options else "既定"
        print(f"- 乗換: 出発駅は{station}・予定の {options['buffer_min']} 分前に着く便")
    except SetupError as exc:
        problems.append(str(exc))
    if (token_dir() / CALENDAR_TOKEN).is_file():
        print(f"- カレンダー: {CALENDAR_TOKEN} あり")
    else:
        problems.append(f"{CALENDAR_TOKEN} がありません（置き場は {TOKEN_DIR_ENV}）")
    gmail = gmail_token_path()
    print(f"- 予約メール: {gmail.name + ' を使う' if gmail else 'token が無いので見ない'}")
    for module in ("googleapiclient", "google_auth_oauthlib"):
        if importlib.util.find_spec(module) is None:
            problems.append(f"Python に {module} が入っていません")
    target = setting(TARGET_ENV) or DEFAULT_TARGET
    try:
        from jarvis_bucho_bridge_lib import list_target_ids

        if target in list_target_ids():
            print("- 振り分け先: OK")
        else:
            problems.append(f"{TARGET_ENV} の振り分け先が JarvisBox の設定にありません")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"JarvisBox の設定を読めません（{_reason(exc)}）")
    if Path(child_python()).is_file():
        print("- 子スクリプトの Python: あり")
    else:
        problems.append(f"子スクリプトの Python がありません（{PYTHON_ENV}）")
    for p in problems:
        print(f"- 不足: {p}")
    print("結果: " + ("不足あり" if problems else "OK"))
    return 1 if problems else 0


def write_outbox(body: str, *, day: str, target: str) -> int:
    """箱へ置く。本文には予定が入るので、引数（ps で見える）ではなく標準入力で渡す。"""
    cmd = [
        child_python(),
        str(OUTBOX),
        "--title",
        f"朝の天気と予定_{day}",
        "--action",
        "weather_brief",
        "--target",
        target,
        "--stdin",
    ]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    try:
        return subprocess.run(cmd, cwd=str(REPO), input=body.encode("utf-8"), env=env).returncode
    except OSError as exc:
        print(f"ERROR: 箱へ書く子スクリプトを起動できません（{_reason(exc)}）", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Morning weather + calendar → JarvisBox weather")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="設定の確認だけ（通信・書き込みなし）")
    mode.add_argument("--dry-run", action="store_true", help="材料を画面に出すだけ（箱へ置かない）")
    ap.add_argument("--skip-gmail", action="store_true", help="予約メールを見ない")
    args = ap.parse_args(argv)

    if args.check:
        return check()
    try:
        options = transit_options()
    except SetupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    target = setting(TARGET_ENV) or DEFAULT_TARGET

    lat, lon = load_home_lat_lon()
    day = datetime.now(JST).strftime("%Y-%m-%d")
    wx_tomorrow: str | None = None
    try:
        wx = fetch_open_meteo(lat, lon)
        wx_today = weather_summary(wx, day=day)
        wx_tomorrow = weather_summary_tomorrow(wx, today=day)
    except Exception as exc:  # noqa: BLE001 片方が取れなくても材料は置く
        wx_today = f"（天気 API 失敗: {_reason(exc)}）"
        _warn(f"天気: 取得失敗（{_reason(exc)}）")

    try:
        events, cal = fetch_calendar(day)
        transit = build_transit_section(events, **options)
    except Exception as exc:  # noqa: BLE001
        cal = f"（カレンダー取得失敗: {_reason(exc)}）"
        transit = "## 交通・予約ヒント\n- （カレンダー失敗のためスキップ）\n"
        _warn(f"カレンダー: 取得失敗（{_reason(exc)}）")

    gmail_lines: list[str] = []
    if not args.skip_gmail:
        svc = _gmail_service_admin()
        if svc is not None:
            gmail_lines = gmail_reservation_snippets(service=svc, day=day)

    body = build_body(
        cal,
        wx_today,
        transit,
        gmail_lines,
        weather_tomorrow=wx_tomorrow,
        target=target,
        post_time=setting(POST_TIME_ENV) or DEFAULT_POST_TIME,
    )

    if args.dry_run:
        print(body)
        return 0
    return write_outbox(body, day=day, target=target)


if __name__ == "__main__":
    raise SystemExit(main())
