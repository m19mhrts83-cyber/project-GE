#!/usr/bin/env python3
"""611 AI 使用量の見張り（毎日・ルールだけ・AI を呼ばない）。

枠ごと（Claude 5h/週・Codex 5h/週・Cursor 月・Grok 週・Gemini 週）に、
  (a) 値の古さ   … 測った時刻（observed_at）が閾値より古い
  (b) 取得の失敗 … 直接読めない・Cursor の Chrome 取得の失敗（黙らせない）
  (c) ペース超過 … 使用率が期間の経過率を大きく上回り、回復前に使い切る見込み
  (d) 方針の線   … Codex 残り10%以下・ホーク残り20%／10%・Cursor 月枠切れ
  (e) 画面の写し … /ai-usage への写し（sync_meta ai_usage_now）が止まっている
を判定し、見つけたら #ai-hub に1件1〜2行で「何が起きたか＋次の一手」を出す。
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
GROK_MUTE_BEFORE_RESET_H = 24   # 方針: 回復まで24時間を切ったらホークの残量・ペースの知らせは出さない（12/12 松野さん）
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


def grok_readings(cursor_state: dict[str, Any], base: Path = GROK_DIR) -> list[dict[str, Any]]:
    """ホークの週枠の読み。測った時刻つき。古くても捨てない（古さを判定するため）。"""
    out: list[dict[str, Any]] = []
    try:
        import grok_usage as gu
        # 年齢で切らずに読む（読みの時刻 read_at だけ使い、古さはこちらで判定する）
        g = gu.read_app_cache(base)
        if g:
            out.append({"source": "Grok Bot アプリ", "used_percent": g["used_percent"],
                        "observed_ts": g["read_at_ts"], "resets_at_ts": g.get("resets_at_ts")})
    except Exception:
        pass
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


def judge_grok(readings: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    if not readings:
        return [alert("stale:grok", "stale", "grok", "ホークの週枠の読みが1つも無い",
                      "Grok Bot アプリを開く（開くと週枠を読み直す）")]
    g = max(readings, key=lambda x: x["observed_ts"])
    obs = iso(g["observed_ts"])
    age_h = (now - g["observed_ts"]) / 3600
    if age_h > GROK_STALE_H:
        return [alert("stale:grok", "stale", "grok",
                      f"ホークの週枠が{dur_text(age_h * 60)}前の値のまま（{g['source']}・{g['used_percent']:g}%）",
                      "Grok Bot アプリを開く（開くと週枠を読み直す）", observed_at=obs)]
    reset = g.get("resets_at_ts")
    if reset and reset <= now:
        return []  # 回復済みのはず。次の読みを待つ
    if reset and reset - now < GROK_MUTE_BEFORE_RESET_H * 3600:
        return []  # 回復前24時間は残量・ペースの知らせを出さない（使い切ってよい）
    remain = 100 - float(g["used_percent"])
    out: list[dict[str, Any]] = []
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
    if not out and reset:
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
              now: float, last_push_path: Path = LAST_PUSH_PATH) -> list[dict[str, Any]]:
    out = judge_live(rows, now) + judge_cursor_web(cursor_state, now) + judge_grok(grok, now) \
        + judge_screen(now, last_push_path)
    seen: dict[str, dict[str, Any]] = {}
    for a in out:
        seen.setdefault(a["key"], a)
    return list(seen.values())


# ------------------------------------------------------------------ 1日1回・復旧
def plan(state: dict[str, Any], alerts: list[dict[str, Any]], now: float) -> dict[str, Any]:
    """state を変えずに、出すもの（新規・段階上がり・その日初回）と復旧を決める。"""
    active = state.get("active") or {}
    today = day_of(now)
    post, recovered = [], []
    for a in alerts:
        cur = active.get(a["key"])
        if cur is None or cur.get("last_posted_day") != today or cur.get("stage", "") != a.get("stage", ""):
            post.append({**a, "since": (cur or {}).get("since") or iso(now), "first": cur is None})
    keys = {a["key"] for a in alerts}
    for k, cur in active.items():
        if k not in keys:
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
    return {"active": active, "events": events[-EVENTS_KEEP:], "updated_at": iso(now)}


def render_post(p: dict[str, Any], now: float) -> str | None:
    rec = [r for r in p["recovered"] if r["posted"]]
    if not p["post"] and not rec:
        return None
    lines = [f"611 使用量の見張り（{jst(now)}）"]
    n = 0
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
    """警告を受けて誰が何をしたか。松野さん（owner）とボットを payload.decided_by で分ける。理由は本人の言葉だけ。"""
    from jarvis_owner_decision_log import contract_row
    owner = by.strip().lower() in ("owner", "松野", "松野さん", "matsuno")
    cur = (state.get("active") or {}).get(key) or next(
        (e for e in reversed(state.get("events") or []) if e.get("key") == key), {})
    return contract_row(
        surface=SURFACE, action="done", source="script", employee=EMPLOYEE,
        target_type="ai_usage_alert", target_id=key, subject=f"対応: {did}"[:500],
        note=reason or None,
        payload={"decided_by": "owner" if owner else "bot", "actor": "松野さん" if owner else by.strip(),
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
        "note": "ルールだけで集計（AI なし）。直しの候補は案で、決めるのは松野さん。",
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
    ap.add_argument("--by", help="owner（松野さん）か、ボットの名前（大佐・番頭・ホーク…）")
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
    alerts = judge_all(rows, cursor_state, grok_readings(cursor_state), now)
    p = plan(state, alerts, now)
    text = render_post(p, now)
    if args.json:
        print(json.dumps({"alerts": alerts, "plan": p}, ensure_ascii=False, indent=1))
    else:
        print(f"# 判定 {len(alerts)}件（出す {len(p['post'])}・復旧 {len(p['recovered'])}）")
        for a in alerts:
            print(f"- [{a['key']}] {a['what']} → {a['next']}")
    if text and not args.post:
        print("\n# 投稿文（まだ出していない）\n" + text)
        if args.dry_run:
            post_slack(text, signal="yellow" if p["post"] else "green", dry_run=True)
    if not args.post:
        return 0
    ok = True
    if text:
        ok = post_slack(text, signal="yellow" if p["post"] else "green", dry_run=False)
    if ok:
        write_decisions(decision_rows(p, now))
    save_state(apply_plan(state, alerts, p, now, posted_ok=ok))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
