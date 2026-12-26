#!/usr/bin/env python3
"""611 AI 使用量の見張り（毎日・ルールだけ・AI を呼ばない）。

枠ごと（Claude 5h/週・Codex 5h/週・Cursor 月・Grok 週・Gemini 週）に、
  (a) 値の古さ   … 測った時刻（observed_at）が閾値より古い
  (b) 取得の失敗 … 直接読めない・Cursor の Chrome 取得の失敗（黙らせない）
  (c) ペース超過 … 使用率が期間の経過率を大きく上回り、回復前に使い切る見込み
  (d) 方針の線   … Codex 残り10%以下・ホーク残り20%／10%・Cursor 月枠切れ
  (e) 画面の写し … /ai-usage への写し（sync_meta ai_usage_now）が止まっている
を判定し、見つけたら #ai-hub に1件1〜2行で「何が起きたか＋次の一手」を出す。
ホークの警告は知らせるだけで終わらせず、段階ごとに自動で振り替える（アイテム440・12/12 オーナー）:
  ペース超過 → S1 を Orca へ／残り20% → S2・S9 も番頭へ／残り10% → ホークを不在（返事だけ）／
  回復（回復時刻の後の読みで残りが戻った）→ ホークを在に戻し振り替えを戻す。
  同じ週・同じ段階は1回。交代ログ（agent_handoffs）と判断ログ（by=大佐(自動)）に残し、#ai-hub に1〜2行。
同じ問題は1日1回まで（段階が上がった時だけ同じ日でももう1回）。直ったら「復旧」を1行。
警告・復旧・対応は owner_decisions（surface=ai_usage_watch）に1行ずつ残す。

  python3 scripts/jarvis_ai_usage_watch.py                 # 判定と投稿文を表示するだけ（何も書かない）
  python3 scripts/jarvis_ai_usage_watch.py --post          # #ai-hub に出し、判断ログと状態を書く（launchd）
  python3 scripts/jarvis_ai_usage_watch.py --respond fetch:cursor_web --by owner --did '再ログインした'
  python3 scripts/jarvis_ai_usage_watch.py --respond policy:codex --by 大佐 --did '工兵を Codex から Claude へ替えた'
  python3 scripts/jarvis_ai_usage_watch.py --weekly [--push] [--post]   # 土曜の振り返り（314 週次 runner に相乗り）

起動: launchd/freshness_watch_runner.sh（毎日 08:20・18:20。新しいスケジューラは作らない）。
状態: ~/.local/state/ai-usage/watch_state.json（worktree をまたいで1つ）。秘密・トークンは出さない。
閾値は Miss Lemon の案（本人の確定基準ではない）。直す時は週次の候補を見て本人が決める。
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

JST = ZoneInfo("Asia/Tokyo")
STATE_DIR = Path(os.path.expanduser("~/.local/state/ai-usage"))
WATCH_STATE = STATE_DIR / "watch_state.json"
LAST_PUSH_PATH = STATE_DIR / "last_push.json"
CURSOR_STATE = REPO / ".jarvis_state" / "cursor_usage_watch.json"
GROK_DIR = Path.home() / "Library" / "Application Support" / "Grok Bot" / "sand-client-persistence"
POST = SCRIPTS / "jarvis_slack_webhook_post.py"
SURFACE = "ai_usage_watch"
EMPLOYEE = "611"
BOT_ACTOR = "611見張り"
WEEKLY_KEY = "ai_usage_watch_weekly"

# ---- 閾値（案）
LIVE_STALE_MIN = 180            # Claude/Codex/Gemini の値がこれより古い（直接読めず手元の記録）
CURSOR_WEB_STALE_DAYS = 8       # Chrome 取得は週1（土曜）。8日を超えたら古い
GROK_STALE_H = 48               # ホークの週枠の読みが2日より古い
SCREEN_STALE_H = 6              # /ai-usage への写しは約2時間ごと。6時間止まったら警告
PACE_MIN_ELAPSED = 0.15         # 期間の始めすぎる時はペースを出さない
PACE_MIN_USED = 25.0            # 使用率がこれ未満ならペースを出さない
PACE_OVER = 1.10                # 使用率 ÷ 経過率 がこれ以上、かつ回復前に使い切る見込み
FIVE_HOUR_HIGH = 90.0           # 5時間枠はペースでなく、この％以上で知らせる
CODEX_LOW_REMAIN = 10.0         # 方針: Codex 残り10%以下 → ChatGPT 枠はジュゲム専用
GROK_REMAIN_STAGES = (10.0, 20.0)  # 方針: ホーク残り20%・10%で番頭さんへ引き継ぎ
GROK_MUTE_BEFORE_RESET_H = 24   # 方針: 回復まで24時間を切ったらホークの残量・ペースの知らせは出さない（12/12 オーナー）
#   ただし自動の振り替え（grok_shift）は回復まで保つ。知らせを止めても振り替えは戻さない
GROK_RECOVER_REMAIN = 20.0      # 回復: 回復時刻より後の読みで残りがこれを超えたら振り替えを戻す
EVENTS_KEEP = 300
PERIOD_SEC = {"five_hour": 5 * 3600, "weekly": 7 * 86400, "monthly": 30 * 86400}

FETCH_CMD = "cd ~/git-repos && ~/selenium_env/venv/bin/python scripts/jarvis_cursor_usage_fetch.py --login"
SNAPSHOT_CMD = ("cd ~/git-repos && set -a && . ./.env.jarvis_private && set +a && "
                "~/selenium_env/venv/bin/python scripts/jarvis_ai_usage_snapshot.py --push")
LOGIN = {
    "claude": ("Mac で claude を開き /login でログインし直す", "claude"),
    "codex": ("Mac で codex に再ログイン", "codex login"),
    "cursor": ("Mac で cursor-agent に再ログイン", "cursor-agent login"),
    "antigravity": ("Mac で agy を開いてログインを確かめる", "~/.local/bin/agy"),
}
NAME = {"claude": "Claude", "codex": "Codex", "cursor": "Cursor", "antigravity": "Gemini（アングラ）",
        "grok": "ホーク", "cursor_web": "Cursor（Chrome 取得）", "ai_usage_now": "/ai-usage の写し"}
PACE_NEXT = {
    "claude": "重い作業を Codex・Cursor へ回す（土台は Claude Max）",
    "codex": "Codex に振る工兵を減らし Claude へ",
    "grok": "ホークの S1 を番頭さんへ前倒しで引き継ぐ",
    "antigravity": "アングラに振る軽作業を Claude へ",
}
# ---- ホークの自動の振り替え（アイテム440）
SHIFT_STAGES = ("pace", "remain20", "remain10")  # 軽い順。上の段階に飛んだ時は下の段階の一手もまとめて行う
SHIFT_BY = "大佐(自動)"
SHIFT_SOURCE = "ai_usage_watch_auto"
from jarvis_personal_config import personal_value  # noqa: E402

# 呼び名・Slack の ID は個人の値。SLACK_AI_USAGE_MENTION_USER_IDS（ホーク・番頭さん分の <@U…> を空白区切り）は
# .env.jarvis_private から読む（config/personal.example.env に名前だけ載せている）
MENTION = personal_value("SLACK_AI_USAGE_MENTION_USER_IDS")
_OWNER = personal_value("OWNER_NAME") or "オーナー"
OWNER_SAN = f"{_OWNER}さん"
SHIFT_HANDOFFS = {"pace": [("S1", "Orca")], "remain20": [("S2", "番頭"), ("S9", "番頭")], "remain10": []}
SHIFT_ALERT_KEY = {"pace": "pace:grok:weekly", "remain20": "policy:grok", "remain10": "policy:grok",
                   "recover": "policy:grok"}

KIND_LABEL = {"fetch": "取得失敗", "stale": "値が古い", "pace": "ペース超過", "policy": "方針の線",
              "five": "5時間枠", "screen": "画面の写し"}


# ------------------------------------------------------------------ 小道具
def iso(ts: float | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="seconds")


def parse_ts(s: Any) -> float | None:
    if s in (None, ""):
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        try:  # 2026-12-06T14:28:26+0900（コロンなし）
            dt = datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    return dt.timestamp()


def jst(ts: float, fmt: str = "%m/%d %H:%M") -> str:
    return datetime.fromtimestamp(ts, timezone.utc).astimezone(JST).strftime(fmt)


def day_of(ts: float) -> str:
    return jst(ts, "%Y-%m-%d")


def dur_text(minutes: float) -> str:
    m = int(round(minutes))
    if m < 60:
        return f"{m}分"
    if m < 48 * 60:
        return f"{m // 60}時間{m % 60:02d}分" if m % 60 else f"{m // 60}時間"
    return f"{m // 1440}日{(m % 1440) // 60}時間"


def alert(key: str, kind: str, agent: str, what: str, nxt: str, *, stage: str = "", cmd: str | None = None,
          value: float | None = None, observed_at: str | None = None) -> dict[str, Any]:
    return {"key": key, "kind": kind, "agent": agent, "what": what, "next": nxt, "stage": stage, "cmd": cmd,
            "value": value, "observed_at": observed_at}


# ------------------------------------------------------------------ 読む
def collect_live(now: float) -> list[dict[str, Any]]:
    """snapshot と同じ読み方（モデルは呼ばない）。直接読めなかった者だけ1回だけ読み直す。"""
    import jarvis_ai_usage_snapshot as snap
    raw = snap.collect(now)
    bad = [a for a, v in raw.items() if not isinstance(v, dict) or "error" in v or v.get("live_error")]
    if bad:
        time.sleep(5)
        again = snap.collect(time.time())
        for a in bad:
            v = again.get(a)
            if isinstance(v, dict) and "error" not in v and not v.get("live_error"):
                raw[a] = v
    return snap.normalize(raw, now)


def load_json(path: Path) -> dict[str, Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def grok_readings(cursor_state: dict[str, Any], base: Path = GROK_DIR,
                  problems: list[str] | None = None) -> list[dict[str, Any]]:
    """ホークの週枠の読み。測った時刻つき。古くても捨てない（古さを判定するため）。
    アプリの記録が読めない時は、理由を problems に足す（黙って抜けない・2026-12-26 アイテム440）。"""
    out: list[dict[str, Any]] = []
    try:
        import grok_usage as gu
        # 年齢で切らずに読む（読みの時刻 read_at だけ使い、古さはこちらで判定する）
        g, why = gu.read_app_cache_status(base)
        if g:
            out.append({"source": "Grok Bot アプリ", "used_percent": g["used_percent"],
                        "observed_ts": g["read_at_ts"], "resets_at_ts": g.get("resets_at_ts")})
        elif why and problems is not None:
            problems.append(why)
    except Exception as e:  # noqa: BLE001
        if problems is not None:
            problems.append(f"読む途中で失敗（{type(e).__name__}）")
    pct = cursor_state.get("grok_bot_weekly_pct")
    at = parse_ts(cursor_state.get("auto_fetched_at"))
    if pct is not None and at:
        out.append({"source": "cursor.com（Chrome 取得）", "used_percent": float(pct), "observed_ts": at,
                    "resets_at_ts": parse_ts(cursor_state.get("grok_bot_resets_at"))})
    return out


# ------------------------------------------------------------------ 判定
def pace_alert(agent: str, window: str, label: str, used: float, reset_ts: float, now: float,
               observed_at: str | None) -> dict[str, Any] | None:
    period = PERIOD_SEC.get(window)
    if not period or reset_ts <= now or used >= 100:
        return None
    elapsed = 1 - (reset_ts - now) / period
    if elapsed < PACE_MIN_ELAPSED or used < PACE_MIN_USED:
        return None
    elapsed = min(elapsed, 1.0)
    if used / elapsed < PACE_OVER * 100:
        return None
    rate = used / (elapsed * period)  # ％／秒
    runout = now + (100 - used) / rate
    if runout >= reset_ts:
        return None
    return alert(f"pace:{agent}:{window}", "pace", agent,
                 f"{NAME.get(agent, agent)} {label} {used:g}%（期間の{elapsed * 100:.0f}%）→ "
                 f"{jst(runout)} に切れる見込み（回復 {jst(reset_ts, '%m/%d')}）",
                 PACE_NEXT.get(agent, "振り先を見直す"), value=used, observed_at=observed_at)


def judge_live(rows: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen_fetch: set[str] = set()
    for r in rows:
        agent, window = r["agent"], r["window"]
        hint, cmd = LOGIN.get(agent, ("ログインを確かめる", None))
        if window == "error":
            out.append(alert(f"fetch:{agent}", "fetch", agent,
                             f"{NAME.get(agent, agent)} の使用量が読めない（{(r.get('note') or '')[:60]}）", hint, cmd=cmd))
            seen_fetch.add(agent)
            continue
        if r.get("stale") and r.get("age_min") is not None and r["age_min"] > LIVE_STALE_MIN and agent not in seen_fetch:
            seen_fetch.add(agent)
            why = "直接読めず手元の記録" if (r.get("note") or "").startswith("直接読めず") else "値が古い"
            kind = "fetch" if why.startswith("直接") else "stale"
            out.append(alert(f"{kind}:{agent}", kind, agent,
                             f"{NAME.get(agent, agent)} の値が{dur_text(r['age_min'])}前のまま（{why}）", hint, cmd=cmd,
                             observed_at=r.get("observed_at")))
            continue
        pct = r.get("used_percent")
        if pct is None or r.get("stale") or r.get("reset_passed"):
            continue
        base = window.split(":")[0]
        reset_ts = parse_ts(r.get("resets_at"))
        if window == "limit_error" and agent == "codex":
            out.append(alert("policy:codex", "policy", "codex", f"Codex が使用量の制限中（{r.get('note') or ''}）",
                             "Codex に工兵を振らない。ChatGPT 枠はジュゲム専用", stage="limit", value=100.0))
            continue
        if agent == "codex" and base == "weekly" and 100 - pct <= CODEX_LOW_REMAIN:
            out.append(alert("policy:codex", "policy", "codex", f"Codex 週枠 残り{100 - pct:g}%",
                             "Codex に工兵を振らない。ChatGPT 枠はジュゲム専用", stage="low10", value=pct,
                             observed_at=r.get("observed_at")))
            continue
        if agent == "cursor" and base == "monthly":
            if pct >= 100:
                out.append(alert("policy:cursor", "policy", "cursor",
                                 f"Cursor 月枠を使い切り（回復 {jst(reset_ts) if reset_ts else '不明'}）",
                                 "Cursor に振る工兵を Claude へ（使い切りは方針どおり）", stage="out", value=pct,
                                 observed_at=r.get("observed_at")))
            continue  # Cursor は使い切ってよい → ペースは見ない
        if base == "five_hour" or base == "session":
            if pct >= FIVE_HOUR_HIGH:
                out.append(alert(f"five:{agent}:{window}", "five", agent,
                                 f"{NAME.get(agent, agent)} {r.get('label') or '5時間枠'} {pct:g}%"
                                 f"（回復 {jst(reset_ts) if reset_ts else '不明'}）",
                                 "回復まで重い作業を別の者へ", value=pct, observed_at=r.get("observed_at")))
            continue
        if reset_ts:
            a = pace_alert(agent, base, r.get("label") or base, pct, reset_ts, now, r.get("observed_at"))
            if a:
                a["key"] = f"pace:{agent}:{window}"
                out.append(a)
    return out


def judge_cursor_web(st: dict[str, Any], now: float) -> list[dict[str, Any]]:
    if not st or st.get("disabled"):
        return []
    ok_ts = parse_ts(st.get("auto_fetched_at"))
    err = st.get("last_fetch_error") or {}
    err_ts = parse_ts(err.get("at"))
    if err_ts and (not ok_ts or err_ts > ok_ts):
        status = err.get("status")
        login = isinstance(status, dict) and any(v in (401, 403) for v in status.values())
        why = "ログイン切れ" if login else f"失敗（{json.dumps(status, ensure_ascii=False)[:40]}）"
        since = f"最後に取れたのは {jst(ok_ts)}" if ok_ts else "まだ一度も取れていない"
        return [alert("fetch:cursor_web", "fetch", "cursor_web",
                      f"Cursor・Grok の Chrome 取得が{why}（{jst(err_ts)}。{since}）",
                      "Mac で再ログイン（Chrome が開く→ログイン→⌘Q）", cmd=FETCH_CMD, observed_at=iso(ok_ts))]
    if ok_ts and now - ok_ts > CURSOR_WEB_STALE_DAYS * 86400:
        return [alert("stale:cursor_web", "stale", "cursor_web",
                      f"Cursor・Grok の Chrome 取得が {jst(ok_ts)} から止まっている（土曜の取得が回っていない）",
                      "Mac で取得を試し、だめなら再ログイン", cmd=FETCH_CMD, observed_at=iso(ok_ts))]
    return []


def current_week(readings: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """回復時刻を過ぎた読み（＝前の週の値）を外す。回復時刻の無い読みは残す。"""
    return [r for r in readings if not (r.get("resets_at_ts") and r["resets_at_ts"] <= now)]


def judge_grok(readings: list[dict[str, Any]], now: float,
               app_problem: str | None = None) -> list[dict[str, Any]]:
    pre: list[dict[str, Any]] = []
    if app_problem:
        pre.append(alert("fetch:grok", "fetch", "grok",
                         f"Grok Bot アプリの週枠が読めない（{app_problem}）",
                         "アプリの更新で記録の形式が変わっていないか、scripts/grok_usage.py の読み方を確かめる"))
    if not readings:
        return pre + [alert("stale:grok", "stale", "grok", "ホークの週枠の読みが1つも無い",
                            "Grok Bot アプリを開く（開くと週枠を読み直す）")]
    cur = current_week(readings, now)
    if not cur:
        # 前の週の値しか無い。回復直後はアプリを開くまで読みが無いのが普通なので、48時間までは黙る
        last_reset = max(r["resets_at_ts"] for r in readings)
        if now - last_reset > GROK_STALE_H * 3600:
            g = max(readings, key=lambda x: x["observed_ts"])
            return pre + [alert("stale:grok", "stale", "grok",
                                f"ホークの今週の週枠の読みが無い（回復 {jst(last_reset)} より前の値だけ。"
                                f"最後は{g['source']}・{jst(g['observed_ts'])}）",
                                "Grok Bot アプリを開く（開くと週枠を読み直す）",
                                observed_at=iso(g["observed_ts"]))]
        return pre
    g = max(cur, key=lambda x: x["observed_ts"])
    obs = iso(g["observed_ts"])
    age_h = (now - g["observed_ts"]) / 3600
    if age_h > GROK_STALE_H:
        return pre + [alert("stale:grok", "stale", "grok",
                            f"ホークの週枠が{dur_text(age_h * 60)}前の値のまま（{g['source']}・{g['used_percent']:g}%）",
                            "Grok Bot アプリを開く（開くと週枠を読み直す）", observed_at=obs)]
    reset = g.get("resets_at_ts")
    if reset and reset - now < GROK_MUTE_BEFORE_RESET_H * 3600:
        return pre  # 回復前24時間は残量・ペースの知らせを出さない（使い切ってよい）
    remain = 100 - float(g["used_percent"])
    out: list[dict[str, Any]] = list(pre)
    for line in GROK_REMAIN_STAGES:  # 10 → 20 の順に見る（厳しい方を先に）
        if remain <= line:
            out.append(alert("policy:grok", "policy", "grok",
                             f"ホーク週枠 残り{remain:g}%（{g['source']}・{jst(g['observed_ts'])} 測定）",
                             "番頭さんへ引き継ぐ（ホークの S1 は Orca へ）"
                             + ("。今週は新しい調査を振らない" if line <= 10 else ""),
                             stage=f"remain{line:g}", value=g["used_percent"], observed_at=obs,
                             cmd="cd ~/git-repos && python3 scripts/agent_handoff_log.py --task S1 --from ホーク "
                                 f"--to Orca --reason '残量{remain:g}%'"))
            break
    if len(out) == len(pre) and reset:
        a = pace_alert("grok", "weekly", "週枠", float(g["used_percent"]), reset, now, obs)
        if a:
            out.append(a)
    return out


def judge_screen(now: float, path: Path = LAST_PUSH_PATH) -> list[dict[str, Any]]:
    try:
        last = float(json.loads(path.read_text(encoding="utf-8"))["pushed_at"])
    except Exception:
        return [alert("screen:ai_usage_now", "screen", "ai_usage_now", "/ai-usage への写しの記録が読めない",
                      "Mac で写しを1回回す", cmd=SNAPSHOT_CMD)]
    if now - last > SCREEN_STALE_H * 3600:
        return [alert("screen:ai_usage_now", "screen", "ai_usage_now",
                      f"/ai-usage への写しが {jst(last)} から止まっている（{dur_text((now - last) / 60)}）",
                      "Mac で写しを1回回す（失敗なら Supabase の鍵・ネットを確かめる）", cmd=SNAPSHOT_CMD)]
    return []


def judge_all(rows: list[dict[str, Any]], cursor_state: dict[str, Any], grok: list[dict[str, Any]],
              now: float, last_push_path: Path = LAST_PUSH_PATH,
              grok_problem: str | None = None) -> list[dict[str, Any]]:
    out = judge_live(rows, now) + judge_cursor_web(cursor_state, now) + judge_grok(grok, now, grok_problem) \
        + judge_screen(now, last_push_path)
    seen: dict[str, dict[str, Any]] = {}
    for a in out:
        seen.setdefault(a["key"], a)
    return list(seen.values())


# ------------------------------------------------------------------ 1日1回・復旧
def plan(state: dict[str, Any], alerts: list[dict[str, Any]], now: float) -> dict[str, Any]:
    """state を変えずに、出すもの（新規・段階上がり・その日初回）と復旧を決める。
    ホークを振り替え中は、ホークの警告（policy:grok・pace:grok）を「復旧」にしない（回復前24時間の黙りで消えても保つ）。"""
    active = state.get("active") or {}
    hold = {"policy:grok", "pace:grok:weekly"} if (state.get("grok_shift") or {}).get("active") else set()
    today = day_of(now)
    post, recovered = [], []
    for a in alerts:
        cur = active.get(a["key"])
        if cur is None or cur.get("last_posted_day") != today or cur.get("stage", "") != a.get("stage", ""):
            post.append({**a, "since": (cur or {}).get("since") or iso(now), "first": cur is None})
    keys = {a["key"] for a in alerts}
    for k, cur in active.items():
        if k not in keys and k not in hold:
            since = parse_ts(cur.get("since")) or now
            recovered.append({"key": k, "kind": cur.get("kind"), "agent": cur.get("agent"), "since": cur.get("since"),
                              "posted": bool(cur.get("last_posted_day")), "duration_min": round((now - since) / 60),
                              "what": cur.get("what")})
    return {"post": post, "recovered": recovered}


def apply_plan(state: dict[str, Any], alerts: list[dict[str, Any]], p: dict[str, Any], now: float,
               posted_ok: bool) -> dict[str, Any]:
    active = dict(state.get("active") or {})
    events = list(state.get("events") or [])
    today = day_of(now)
    posted_keys = {a["key"] for a in p["post"]} if posted_ok else set()
    for a in alerts:
        cur = dict(active.get(a["key"]) or {"since": iso(now), "posts": 0})
        cur.update({"kind": a["kind"], "agent": a["agent"], "what": a["what"], "last_seen": iso(now)})
        if a["key"] in posted_keys:
            cur["last_posted_day"] = today
            cur["stage"] = a.get("stage", "")
            cur["posts"] = int(cur.get("posts") or 0) + 1
        active[a["key"]] = cur
    for r in p["recovered"]:
        if not posted_ok and r["posted"]:
            continue  # 復旧の投稿に失敗した → 次の回にもう一度
        cur = active.pop(r["key"], {})
        events.append({"key": r["key"], "kind": r["kind"], "agent": r["agent"], "since": r["since"],
                       "resolved_at": iso(now), "duration_min": r["duration_min"], "posts": cur.get("posts", 0)})
    out = {"active": active, "events": events[-EVENTS_KEEP:], "updated_at": iso(now)}
    if state.get("grok_shift"):
        out["grok_shift"] = state["grok_shift"]
    return out


def render_post(p: dict[str, Any], now: float, shift_lines: list[str] | None = None) -> str | None:
    rec = [r for r in p["recovered"] if r["posted"]]
    shift_lines = shift_lines or []
    if not p["post"] and not rec and not shift_lines:
        return None
    lines = [f"611 使用量の見張り（{jst(now)}）"]
    n = 0
    for ln in shift_lines:  # 自動の振り替え（何が起きたか→誰が何を引き取ったか）を先頭に
        n += 1
        lines.append(f"{n}. {ln}")
    for a in p["post"]:
        n += 1
        lines.append(f"{n}. {KIND_LABEL.get(a['kind'], a['kind'])}: {a['what']}")
        lines.append(f"→ {a['next']}")
        if a.get("cmd"):
            lines.append(f"```{a['cmd']}```")
    for r in rec:
        n += 1
        lines.append(f"{n}. 復旧: {NAME.get(r['agent'], r['agent'])}（{KIND_LABEL.get(r['kind'], r['kind'])}・"
                     f"{dur_text(r['duration_min'])}で戻った）")
    return "\n".join(lines)


def post_slack(text: str, *, signal: str, dry_run: bool) -> bool:
    cmd = [sys.executable, str(POST), "--channel", "hub", "--agent", EMPLOYEE, "--signal", signal,
           "--no-fb-footer", "--text", text]
    if dry_run:
        cmd.append("--dry-run")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    except Exception as e:  # noqa: BLE001
        print(f"# slack post failed: {type(e).__name__}", file=sys.stderr)
        return False
    print((r.stdout or "").strip())
    if r.returncode != 0:
        print((r.stderr or "").strip()[:300], file=sys.stderr)
    return r.returncode == 0


# ------------------------------------------------------------------ ホークの自動の振り替え（アイテム440）
def latest_grok(readings: list[dict[str, Any]], now: float | None = None) -> dict[str, Any] | None:
    """いちばん新しい読み。now を渡すと、回復時刻を過ぎた（前の週の）読みは選ばない。"""
    if now is not None:
        readings = current_week(readings, now)
    return max(readings, key=lambda x: x["observed_ts"]) if readings else None


def shift_week(g: dict[str, Any] | None, now: float) -> str:
    """週の見分け。回復時刻（JST の日付）があればそれ、無ければ ISO 週。"""
    reset = (g or {}).get("resets_at_ts")
    if reset:
        return "reset-" + jst(reset, "%Y-%m-%d")
    y, wk, _ = datetime.fromtimestamp(now, JST).isocalendar()
    return f"iso-{y}-W{wk:02d}"


def shift_stage(alerts: list[dict[str, Any]]) -> str | None:
    """今回のホークの警告から段階を決める（無ければ None。回復前24時間の黙りの間も None）。"""
    best = -1
    for a in alerts:
        st = None
        if a["key"] == "pace:grok:weekly":
            st = "pace"
        elif a["key"] == "policy:grok" and a.get("stage") in SHIFT_STAGES:
            st = a["stage"]
        if st:
            best = max(best, SHIFT_STAGES.index(st))
    return SHIFT_STAGES[best] if best >= 0 else None


def _handoff_row(argv: list[str], now: float) -> dict[str, Any]:
    import agent_handoff_log as hl
    return hl.build_row(hl.parse_args(argv + ["--source", SHIFT_SOURCE, "--note", "611見張りの自動の振り替え"]),
                        now=datetime.fromtimestamp(now, timezone.utc))


def _until(reset: float | None) -> str | None:
    return datetime.fromtimestamp(reset, JST).isoformat(timespec="seconds") if reset else None


def plan_shift(shift: dict[str, Any] | None, alerts: list[dict[str, Any]], readings: list[dict[str, Any]],
               now: float) -> dict[str, Any]:
    """state を変えずに、今回の自動の一手（交代ログの行・#ai-hub の行・判断ログ）と、成功した時の新しい状態を決める。"""
    shift = dict(shift or {})
    g = latest_grok(readings, now)
    fresh = bool(g) and (now - g["observed_ts"]) / 3600 <= GROK_STALE_H
    used = float(g["used_percent"]) if g else None
    remain = None if used is None else 100 - used
    acts: list[dict[str, Any]] = []
    if shift.get("active"):
        r = shift.get("resets_at_ts")
        if r and now >= r and fresh and g["observed_ts"] > r and remain > GROK_RECOVER_REMAIN:
            acts.append({"stage": "recover", "key": SHIFT_ALERT_KEY["recover"],
                         "rows": [_handoff_row(["--present", "ホーク", "--reason",
                                                f"週枠回復 残り{remain:g}%（振り替えを戻す）"], now)],
                         "did": f"ホークの週枠が回復（残り{remain:g}%）。ホークを在に戻し、S1・S2・S9 をホークへ戻した"})
            line = (f"振り替えを戻した: ホーク週枠が回復（残り{remain:g}%） {MENTION}\n"
                    "→ ホークが S1・S2・S9 を引き取り直す。Orca の S1 代行と番頭さんの S2・S9 はここまで")
            new = {**shift, "active": False, "recovered_at": iso(now)}
            return {"actions": acts, "line": line, "new_shift": new, "week": shift.get("week")}
    stage = shift_stage(alerts)
    if not stage or not g:
        return {"actions": [], "line": None, "new_shift": shift or None, "week": shift.get("week")}
    week = shift_week(g, now)
    done = set(shift.get("stages") or []) if shift.get("week") == week else set()
    todo = [s for s in SHIFT_STAGES[:SHIFT_STAGES.index(stage) + 1] if s not in done]
    if not todo:
        return {"actions": [], "line": None, "new_shift": shift, "week": week}
    reset = g.get("resets_at_ts")
    for st in todo:
        rows: list[dict[str, Any]] = []
        if st == "pace":
            why = f"ペース超過 使用{used:g}%"
        else:
            why = f"残り{remain:g}% 使用{used:g}%"
        for task, to in SHIFT_HANDOFFS[st]:
            rows.append(_handoff_row(["--task", task, "--from", "ホーク", "--to", to, "--reason", why,
                                      "--result", "done"], now))
        if st == "remain10":
            argv = ["--absent", "ホーク", "--reason", f"週枠 残り{remain:g}%（返事だけ）"]
            if reset:
                argv += ["--until", _until(reset)]
            rows.append(_handoff_row(argv, now))
        did = {"pace": "S1 を Orca へ振り替えた（117 が代行）",
               "remain20": "S2・S9 を番頭へ振り替えた",
               "remain10": "ホークを不在（返事だけ）にした"}[st]
        acts.append({"stage": st, "key": SHIFT_ALERT_KEY[st], "rows": rows, "did": f"{did}（{why}）"})
    top = todo[-1]
    back = f"回復 {jst(reset)}" if reset else "回復時刻は不明"
    if top == "pace":
        head = f"自動の振り替え: ホーク週枠がペース超過（使用{used:g}%・{back}）"
    else:
        head = f"自動の振り替え: ホーク週枠 残り{remain:g}%（{back}）"
    taken = {"pace": "S1（物件調査）は Orca が引き取った（117 が代行。ホークの取込は待たない）",
             "remain20": "S2・S9 は番頭さんが引き取った（S1 は Orca のまま）",
             "remain10": "ホークは回復まで不在・返事だけ。S1 は Orca、S2・S9 は番頭さん"}[top]
    if top == "remain20" and "pace" in todo:
        taken = "S1 は Orca（117 が代行）、S2・S9 は番頭さんが引き取った"
    line = f"{head} {MENTION}\n→ {taken}"
    new = {"active": True, "week": week, "stages": [s for s in SHIFT_STAGES if s in done or s in todo],
           "since": shift.get("since") if shift.get("week") == week and shift.get("active") else iso(now),
           "resets_at_ts": reset, "resets_at": iso(reset), "last_used": used, "updated_at": iso(now)}
    return {"actions": acts, "line": line, "new_shift": new, "week": week}


def run_shift(sp: dict[str, Any], *, dry_run: bool) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """交代ログを書く。書けた段階だけ状態に進める（書けない段階は次の回にやり直す）。戻り値: (新しい状態, できた一手)。"""
    if not sp["actions"]:
        return sp["new_shift"], []
    if dry_run:
        for a in sp["actions"]:
            for r in a["rows"]:
                print("# 交代ログ（dry-run・書かない）: " + json.dumps(r, ensure_ascii=False))
        return sp["new_shift"], sp["actions"]
    import agent_handoff_log as hl
    ok_acts = []
    for a in sp["actions"]:
        res = [hl.post_row(r) for r in a["rows"]]
        for good, msg in res:
            print(f"# 交代ログ {a['stage']}: {'記録した' if good else '記録できなかった'} {msg}"[:200],
                  file=sys.stdout if good else sys.stderr)
        if all(good for good, _ in res):
            ok_acts.append(a)
    new = dict(sp["new_shift"] or {})
    if len(ok_acts) == len(sp["actions"]):
        return new, ok_acts
    if sp["actions"][0]["stage"] == "recover":
        return {**new, "active": True, "recovered_at": None}, []  # 戻せなかった → 振り替え中のまま
    ok = {a["stage"] for a in ok_acts}
    prev = set(new.get("stages") or []) - {a["stage"] for a in sp["actions"]}
    new["stages"] = [s for s in SHIFT_STAGES if s in prev or s in ok]
    new["active"] = bool(new["stages"])
    return new, ok_acts


def shift_decision_rows(acts: list[dict[str, Any]], week: str | None, state: dict[str, Any],
                        now: float) -> list[dict[str, Any]]:
    """自動の一手を判断ログへ（--respond 相当・by=大佐(自動)）。同じ週・同じ段階は1行。"""
    rows = []
    for a in acts:
        r = respond_row(a["key"], SHIFT_BY, a["did"], None, state, now)
        r["payload"].update({"auto": True, "stage": a["stage"], "week": week,
                             "idem_key": f"{SURFACE}:{a['key']}:auto:{a['stage']}:{week}"})
        rows.append(r)
    return rows


# ------------------------------------------------------------------ 判断ログ（owner_decisions）
def decision_rows(p: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """警告（その日初回・段階上がり）と復旧を、ボットの判断として1行ずつ。"""
    from jarvis_owner_decision_log import contract_row
    today = day_of(now)
    rows = []
    for a in p["post"]:
        rows.append(contract_row(
            surface=SURFACE, action="alert", source="script", employee=EMPLOYEE,
            target_type="ai_usage_alert", target_id=a["key"],
            subject=f"{KIND_LABEL.get(a['kind'], a['kind'])}: {a['what']}"[:500], ai_proposal=a["next"],
            payload={"decided_by": "bot", "actor": BOT_ACTOR, "kind": a["kind"], "agent": a["agent"],
                     "stage": a.get("stage") or None, "value": a.get("value"), "observed_at": a.get("observed_at"),
                     "since": a["since"], "day": today, "cmd": a.get("cmd")},
            idem_key=f"{SURFACE}:{a['key']}:{a['since']}:alert:{today}:{a.get('stage') or '-'}", now=now))
    for r in p["recovered"]:
        rows.append(contract_row(
            surface=SURFACE, action="recovered", source="script", employee=EMPLOYEE,
            target_type="ai_usage_alert", target_id=r["key"],
            subject=f"復旧: {NAME.get(r['agent'], r['agent'])}（{dur_text(r['duration_min'])}）",
            payload={"decided_by": "bot", "actor": BOT_ACTOR, "kind": r["kind"], "agent": r["agent"],
                     "since": r["since"], "resolved_at": iso(now), "duration_min": r["duration_min"],
                     "posted": r["posted"]},
            idem_key=f"{SURFACE}:{r['key']}:{r['since']}:recovered", now=now))
    return rows


def respond_row(key: str, by: str, did: str, reason: str | None, state: dict[str, Any], now: float) -> dict[str, Any]:
    """警告を受けて誰が何をしたか。オーナー（owner）とボットを payload.decided_by で分ける。理由は本人の言葉だけ。"""
    from jarvis_owner_decision_log import contract_row
    owner = by.strip().lower() in {"owner", _OWNER.lower(), OWNER_SAN.lower()}
    cur = (state.get("active") or {}).get(key) or next(
        (e for e in reversed(state.get("events") or []) if e.get("key") == key), {})
    return contract_row(
        surface=SURFACE, action="done", source="script", employee=EMPLOYEE,
        target_type="ai_usage_alert", target_id=key, subject=f"対応: {did}"[:500],
        note=reason or None,
        payload={"decided_by": "owner" if owner else "bot", "actor": OWNER_SAN if owner else by.strip(),
                 "did": did, "kind": cur.get("kind"), "agent": cur.get("agent"), "since": cur.get("since"),
                 "reason_is_owner_words": bool(reason) and owner},
        idem_key=f"{SURFACE}:{key}:respond:{by}:{int(now // 60)}", now=now)


def write_decisions(rows: list[dict[str, Any]]) -> int:
    """owner_decisions へ。失敗しても見張りは止めない。同じ idem_key は重ねない。"""
    if not rows:
        return 0
    try:
        from agent_handoff_log import load_env
        load_env()
        n = 0
        for row in rows:
            pl = row["payload"]
            q = urllib.parse.urlencode({"select": "id", "payload->>idem_key": f"eq.{pl['idem_key']}", "limit": "1"})
            if _rest(f"owner_decisions?{q}"):
                continue
            _rest("owner_decisions", method="POST", body=row, prefer="return=minimal")
            n += 1
        return n
    except Exception as e:  # noqa: BLE001
        print(f"# owner_decisions soft-fail: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return -1


def _rest(path: str, *, method: str = "GET", body: Any = None, prefer: str | None = None) -> Any:
    url = os.environ["JARVIS_SUPABASE_URL"].strip().rstrip("/")
    key = os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"].strip()
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if prefer:
        headers["Prefer"] = prefer
    req = urllib.request.Request(f"{url}/rest/v1/{path}", method=method, headers=headers,
                                 data=None if body is None else json.dumps(body, ensure_ascii=False).encode())
    with urllib.request.urlopen(req, timeout=30) as res:
        raw = res.read().decode("utf-8")
    return json.loads(raw) if raw else None


# ------------------------------------------------------------------ 週次の振り返り（AI なし）
def weekly_summary(rows: list[dict[str, Any]], now: float) -> dict[str, Any]:
    """rows = owner_decisions（surface=ai_usage_watch）の直近14日。今週＝直近7日、先週＝その前の7日。"""
    week_start = now - 7 * 86400

    def ts(r: dict[str, Any]) -> float:
        return parse_ts(r.get("decided_at")) or 0.0

    cur = [r for r in rows if ts(r) >= week_start]
    prev = [r for r in rows if ts(r) < week_start]
    alerts = [r for r in cur if r.get("action") == "alert"]
    episodes = {(r.get("target_id"), (r.get("payload") or {}).get("since")) for r in alerts}
    prev_keys = {r.get("target_id") for r in prev if r.get("action") == "alert"}
    causes = Counter()
    for key, _since in episodes:
        k = key or "?"
        kind, _, rest = k.partition(":")
        causes[f"{KIND_LABEL.get(kind, kind)}・{NAME.get(rest.split(':')[0], rest.split(':')[0])}"] += 1
    rec = [r for r in cur if r.get("action") == "recovered"]
    durs = [float((r.get("payload") or {}).get("duration_min") or 0) for r in rec]
    by_key = Counter(k for k, _ in episodes)
    days_by_key: dict[str, set[str]] = defaultdict(set)
    for r in alerts:
        days_by_key[r.get("target_id") or "?"].add((r.get("payload") or {}).get("day") or "")
    repeats = sorted({k for k, n in by_key.items() if n >= 2} | {k for k, d in days_by_key.items() if len(d) >= 3}
                     | {k for k, _ in episodes if k in prev_keys})
    responses = [r for r in cur if r.get("action") == "done"]
    resp_by = Counter((r.get("payload") or {}).get("decided_by") or "?" for r in responses)

    sugg: list[str] = []
    for k in repeats:
        kind, _, rest = (k or "?").partition(":")
        who = NAME.get(rest.split(":")[0], rest)
        if kind in ("fetch", "stale") and rest.startswith("cursor_web"):
            sugg.append("Cursor・Grok の Chrome 取得が繰り返し止まる。取得を土曜だけでなく毎朝にするか、ログインの持ち方を見直す候補")
        elif kind in ("fetch", "stale"):
            sugg.append(f"{who} の取得が繰り返し止まる。再ログイン手順を1コマンドにまとめるか、閾値（古さ）を見直す候補")
        elif kind == "pace":
            sugg.append(f"{who} のペース超過が繰り返し。割り振りの土台（誰に何を振るか）を見直す候補")
        elif kind == "policy":
            sugg.append(f"{who} の方針の線に繰り返し触れた。線（残り％）か引き継ぎ手順を見直す候補")
        else:
            sugg.append(f"{who}（{KIND_LABEL.get(kind, kind)}）が繰り返し。手順を見直す候補")
        if len(sugg) >= 2:
            break
    if durs and statistics.median(durs) > 24 * 60 and len(sugg) < 3:
        sugg.append(f"直るまでの中央値が{dur_text(statistics.median(durs))}。#ai-hub の一手が届いているか、手順の書き方を見直す候補")
    def planned_out(r: dict[str, Any]) -> bool:  # 方針どおりの使い切り（Cursor 月枠）は「直っていない」に数えない
        return r.get("target_id") == "policy:cursor" and (r.get("payload") or {}).get("stage") == "out"

    open_long = [r for r in alerts if not planned_out(r)
                 and (now - (parse_ts((r.get("payload") or {}).get("since")) or now)) > 3 * 86400]
    if open_long and len(sugg) < 3:
        sugg.append("3日以上直っていない警告がある。持ち主を決めるか、閾値が厳しすぎないか見直す候補")
    if not sugg:
        sugg.append("警告0件。閾値・手順は今のまま" if not episodes else "繰り返しなし。閾値・手順は今のまま")
    return {
        "generated_at": iso(now),
        "week_end": day_of(now),
        "alerts": {"episodes": len(episodes), "notices": len(alerts)},
        "causes": [{"cause": c, "count": n} for c, n in causes.most_common(10)],
        "recovery": {"count": len(rec), "median_min": round(statistics.median(durs)) if durs else None,
                     "max_min": round(max(durs)) if durs else None},
        "repeats": repeats,
        "responses": {"count": len(responses), "by": dict(resp_by)},
        "suggestions": sugg[:3],
        "note": f"ルールだけで集計（AI なし）。直しの候補は案で、決めるのは{OWNER_SAN}。",
    }


def weekly_rows_local(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Supabase が読めない時の代わり（復旧の記録だけ。警告の回数は分からない）。"""
    out = []
    for e in state.get("events") or []:
        out.append({"action": "recovered", "decided_at": e.get("resolved_at"), "target_id": e.get("key"),
                    "payload": {"since": e.get("since"), "duration_min": e.get("duration_min")}})
        out.append({"action": "alert", "decided_at": e.get("since"), "target_id": e.get("key"),
                    "payload": {"since": e.get("since"), "day": (e.get("since") or "")[:10]}})
    return out


def render_weekly(rep: dict[str, Any]) -> str:
    a, rc = rep["alerts"], rep["recovery"]
    lines = [f"611 使用量の見張り 週の振り返り（〜{rep['week_end'][5:]}）",
             f"1. 警告 {a['episodes']}件（のべ通知 {a['notices']}回）"
             + (f"・直るまで 中央値{dur_text(rc['median_min'])}／最長{dur_text(rc['max_min'])}" if rc["median_min"] is not None else "")]
    if rep["causes"]:
        lines.append("2. 多い順: " + "、".join(f"{c['cause']} {c['count']}" for c in rep["causes"][:3]))
    if rep["repeats"]:
        lines.append(f"3. 繰り返し: {'、'.join(rep['repeats'][:3])}")
    lines += [f"→ {s}" for s in rep["suggestions"]]
    return "\n".join(lines)


def run_weekly(args: argparse.Namespace, now: float) -> int:
    from agent_handoff_log import load_env
    load_env()
    source = "owner_decisions"
    try:
        since = iso(now - 14 * 86400)
        q = urllib.parse.urlencode({"select": "decided_at,action,target_id,payload", "surface": f"eq.{SURFACE}",
                                    "decided_at": f"gte.{since}", "order": "decided_at.asc", "limit": "2000"})
        rows = _rest(f"owner_decisions?{q}") or []
    except Exception as e:  # noqa: BLE001
        print(f"# owner_decisions 読めず、手元の記録で集計: {type(e).__name__}", file=sys.stderr)
        rows, source = weekly_rows_local(load_json(WATCH_STATE)), "local_state"
    rep = weekly_summary(rows, now)
    rep["source"] = source
    text = render_weekly(rep)
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else text)
    if args.push:
        try:
            _rest("sync_meta?on_conflict=key", method="POST", prefer="resolution=merge-duplicates",
                  body={"key": WEEKLY_KEY, "value": json.dumps(rep, ensure_ascii=False), "updated_at": rep["generated_at"]})
        except Exception as e:  # noqa: BLE001
            print(f"# sync_meta skip: {type(e).__name__}", file=sys.stderr)
    if (args.post or args.dry_run) and rep["alerts"]["episodes"]:
        post_slack(text, signal="yellow" if rep["repeats"] else "green", dry_run=args.dry_run)
    return 0


# ------------------------------------------------------------------ 入口
def save_state(state: dict[str, Any], path: Path = WATCH_STATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--post", action="store_true", help="#ai-hub に出し、判断ログと状態を書く")
    ap.add_argument("--dry-run", action="store_true", help="投稿の出し方まで表示（書かない）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--cursor-state", type=Path, default=Path(os.environ.get("JARVIS_CURSOR_USAGE_STATE", CURSOR_STATE)))
    ap.add_argument("--respond", metavar="KEY", help="警告のキー（fetch:cursor_web など）への対応を残す")
    ap.add_argument("--by", help="owner（オーナー本人）か、ボットの名前（大佐・番頭・ホーク…）")
    ap.add_argument("--did", help="何をしたか（再ログインした など）")
    ap.add_argument("--reason", help="本人が述べた理由（補作しない。無ければ空）")
    ap.add_argument("--weekly", action="store_true", help="週の振り返り")
    ap.add_argument("--push", action="store_true", help="--weekly の結果を sync_meta へ")
    args = ap.parse_args(argv)
    now = time.time()

    if args.weekly:
        return run_weekly(args, now)
    state = load_json(WATCH_STATE)
    if args.respond:
        if not (args.by and args.did):
            print("--respond には --by と --did が要る", file=sys.stderr)
            return 2
        row = respond_row(args.respond, args.by, args.did, args.reason, state, now)
        if args.dry_run:
            print(json.dumps(row, ensure_ascii=False, indent=1))
            return 0
        n = write_decisions([row])
        print("記録した" if n >= 0 else "記録できなかった（Supabase）")
        return 0 if n >= 0 else 1

    from agent_handoff_log import load_env
    load_env()
    rows = collect_live(now)
    cursor_state = load_json(args.cursor_state)
    grok_problems: list[str] = []
    grok = grok_readings(cursor_state, problems=grok_problems)
    alerts = judge_all(rows, cursor_state, grok, now, grok_problem="・".join(grok_problems) or None)
    sp = plan_shift(state.get("grok_shift"), alerts, grok, now)
    if args.post:  # 交代ログを書けた段階だけ進める（書けなければ次の回にやり直す）
        new_shift, done_acts = run_shift(sp, dry_run=False)
    else:
        new_shift, done_acts = sp["new_shift"], sp["actions"]
    if new_shift is not None:
        state = {**state, "grok_shift": new_shift}
    p = plan(state, alerts, now)
    shift_lines = [sp["line"]] if sp["line"] and len(done_acts) == len(sp["actions"]) else []
    if sp["actions"] and len(done_acts) < len(sp["actions"]):
        shift_lines = [f"自動の振り替え: 交代ログを書けなかった（{'・'.join(a['stage'] for a in sp['actions'])}）"
                       f"。次の回にやり直す {MENTION}"]
    text = render_post(p, now, shift_lines)
    if args.json:
        print(json.dumps({"alerts": alerts, "plan": p, "shift": {k: v for k, v in sp.items()}},
                         ensure_ascii=False, indent=1, default=str))
    else:
        print(f"# 判定 {len(alerts)}件（出す {len(p['post'])}・復旧 {len(p['recovered'])}）")
        for a in alerts:
            print(f"- [{a['key']}] {a['what']} → {a['next']}")
        sh = state.get("grok_shift") or {}
        print(f"# ホークの振り替え: {'中' if sh.get('active') else 'なし'}"
              f"（段階 {','.join(sh.get('stages') or []) or '-'}・週 {sh.get('week') or '-'}）"
              f"／今回の一手 {len(sp['actions'])}件")
    if not args.post:
        if args.dry_run:
            run_shift(sp, dry_run=True)
            for r in shift_decision_rows(sp["actions"], sp["week"], state, now):
                print("# 判断ログ（dry-run・書かない）: " + json.dumps(r["payload"], ensure_ascii=False))
        if text:
            print("\n# 投稿文（まだ出していない）\n" + text)
            if args.dry_run:
                post_slack(text, signal="yellow" if (p["post"] or shift_lines) else "green", dry_run=True)
        return 0
    ok = True
    if text:
        ok = post_slack(text, signal="yellow" if (p["post"] or shift_lines) else "green", dry_run=False)
    # 自動の一手の判断ログは、交代ログを書けたら投稿の成否にかかわらず残す（同じ週・段階は1行）
    write_decisions(shift_decision_rows(done_acts, sp["week"], state, now))
    if ok:
        write_decisions(decision_rows(p, now))
    save_state(apply_plan(state, alerts, p, now, posted_ok=ok))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
