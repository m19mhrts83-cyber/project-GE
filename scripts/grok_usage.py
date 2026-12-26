"""ホーク（Grok Bot）の週枠の読み。611 週次・AI 使用量の写し・/agent-handoffs で同じ決まりを使う。

取り先（2026-12-06 決定）:
  1. 主: Grok Bot アプリが自分で保存している weekly-usage キャッシュ
     （~/Library/Application Support/Grok Bot/sand-client-persistence。percentUsed・readAtMs・expiresAtMs）
     *.blob（1.14 まで）と *.kblob（1.15.0〜・2026-12-23）の両方を読む。
     アプリが画面を更新した時しか書かれないので、測った時刻（readAtMs）を必ず一緒に出す。
  2. 従: .jarvis_state/cursor_usage_watch.json の grok_bot_weekly_pct（jarvis_cursor_usage_fetch.py が入れる）。
     測った時刻がアプリの読みより新しい時だけ使う。

古い値の決まり（推測で埋めない。値は出すが「古い値」と書き、残量の判断には使わない）:
  - 測った時刻が 7 日より前
  - アプリのキャッシュの期限（expiresAtMs）を過ぎた
  - 週のリセット時刻を過ぎた（その値は前の週のもの）
  - 測った時刻が分からない

標準ライブラリだけ。アカウント名・メールは読まない／出さない。
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GROK_DIR = Path.home() / "Library" / "Application Support" / "Grok Bot" / "sand-client-persistence"
STALE_DAYS = 7
SRC_APP = "grok_app_cache"
SRC_CURSOR = "cursor_usage_watch"


def _b32_name(fname: str) -> str:
    n = fname.rsplit(".", 1)[0].upper()
    try:
        return base64.b32decode(n + "=" * (-len(n) % 8)).decode("utf-8", "replace")
    except Exception:
        return ""


def _ts(v: Any) -> float | None:
    """ISO 文字列（+0900 / +09:00 / Z）か epoch 秒を epoch 秒に。読めなければ None。"""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("Z", "+00:00")
    if len(s) >= 5 and s[-5] in "+-" and s[-3] != ":":  # +0900 → +09:00
        s = s[:-2] + ":" + s[-2:]
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        return None  # 時差の無い時刻は推測しない
    return d.timestamp()


WEEKLY_KEY_SUFFIX = ".weekly-usage.cache"
# アプリが記録を置く形式（2026-12-23 の Grok Bot 1.15.0 で .kblob に移った）
#   *.blob  … ファイル名が鍵の base32（1.14 まで）。中身は JSON だけ
#   *.kblob … ファイル名は鍵と関係ない。1行目が鍵（JSON 文字列）、2行目から JSON（1.15.0〜）
PROBLEM_NO_DIR = "Grok Bot アプリのフォルダが無い"
PROBLEM_NO_FILE = "週枠の記録が見つからない（アプリの保存形式が変わった可能性）"
PROBLEM_BAD_FILE = "週枠の記録はあるが中身が読めない（アプリの保存形式が変わった可能性）"


def _weekly_entries(base: Path) -> list[tuple[Path, str]]:
    """週枠の記録らしいファイルと、その中身（JSON 文字列）。鍵の名前で見分ける。"""
    out: list[tuple[Path, str]] = []
    for f in sorted(base.glob("*.blob")):
        if _b32_name(f.name).endswith(WEEKLY_KEY_SUFFIX):
            try:
                out.append((f, f.read_text(encoding="utf-8")))
            except OSError:
                out.append((f, ""))
    for f in sorted(base.glob("*.kblob")):
        try:
            with f.open(encoding="utf-8") as fh:
                head = fh.readline()
                if WEEKLY_KEY_SUFFIX not in head:
                    continue
                rest = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        try:
            key = json.loads(head)
        except ValueError:
            key = head.strip().strip('"')
        if isinstance(key, str) and key.endswith(WEEKLY_KEY_SUFFIX):
            out.append((f, rest))
    return out


def read_app_cache_status(base: Path = GROK_DIR) -> tuple[dict[str, Any] | None, str | None]:
    """(読み, 読めない理由)。読めた時は理由 None。年齢では切らない（古いかどうかは freshness で決める）。"""
    if not base.is_dir():
        return None, PROBLEM_NO_DIR
    entries = _weekly_entries(base)
    if not entries:
        return None, PROBLEM_NO_FILE
    best: dict[str, Any] | None = None
    for f, text in entries:
        try:
            d = json.loads(text)
            reading = d["value"]["reading"]
            u = reading["usage"]
            pct = float(u["percentUsed"])
            read_at = float(reading.get("readAtMs") or f.stat().st_mtime * 1000) / 1000
        except Exception:
            continue
        if best is None or read_at > best["read_at_ts"]:
            reset = u.get("nextResetMs")
            exp = d.get("expiresAtMs") or (d.get("value") or {}).get("expiresAtMs")
            best = {"used_percent": pct, "read_at_ts": read_at,
                    "resets_at_ts": float(reset) / 1000 if reset else None,
                    "expires_at_ts": float(exp) / 1000 if exp else None,
                    "plan": u.get("grokPlanLabel"), "source": SRC_APP}
    return best, (None if best else PROBLEM_BAD_FILE)


def read_app_cache(base: Path = GROK_DIR) -> dict[str, Any] | None:
    """アプリのキャッシュを年齢で切らずに読む。無い・形が違う時は None（理由は read_app_cache_status）。"""
    return read_app_cache_status(base)[0]


def read_cursor_state(st: dict[str, Any] | None) -> dict[str, Any] | None:
    """cursor_usage_watch.json の Grok の値。測った時刻は grok_bot_fetched_at（無ければ auto_fetched_at → updated_at）。"""
    if not st or not isinstance(st.get("grok_bot_weekly_pct"), (int, float)):
        return None
    observed = None
    for k in ("grok_bot_fetched_at", "auto_fetched_at", "updated_at"):
        observed = _ts(st.get(k))
        if observed is not None:
            break
    return {"used_percent": float(st["grok_bot_weekly_pct"]), "read_at_ts": observed,
            "resets_at_ts": _ts(st.get("grok_bot_resets_at")), "expires_at_ts": None,
            "plan": None, "source": SRC_CURSOR}


def pick(app: dict[str, Any] | None, cur: dict[str, Any] | None) -> dict[str, Any] | None:
    """アプリを主に。Cursor 側は測った時刻がアプリより新しい時（アプリが無い時を含む）だけ。"""
    if app is None:
        return cur
    if cur is not None and cur.get("read_at_ts") is not None and cur["read_at_ts"] > app["read_at_ts"]:
        return cur
    return app


def freshness(g: dict[str, Any] | None, now: float) -> dict[str, Any]:
    """{"stale": bool, "reasons": [...]}。値が無い時は stale=True・理由「値なし」。"""
    if not g:
        return {"stale": True, "reasons": ["値なし"]}
    reasons: list[str] = []
    obs = g.get("read_at_ts")
    if obs is None:
        reasons.append("測った時刻が不明")
    elif now - obs > STALE_DAYS * 86400:
        reasons.append(f"{STALE_DAYS}日より前に測った値")
    exp = g.get("expires_at_ts")
    if exp is not None and now > exp:
        reasons.append("アプリの期限切れ")
    rst = g.get("resets_at_ts")
    if rst is not None and now > rst:
        reasons.append("週のリセット後（前の週の値）")
    return {"stale": bool(reasons), "reasons": reasons}


def iso(ts: float | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="seconds")


def current(now: float, cursor_state: dict[str, Any] | None, base: Path = GROK_DIR) -> dict[str, Any] | None:
    """選んだ読み＋古さ。値が無ければ None。"""
    g = pick(read_app_cache(base), read_cursor_state(cursor_state))
    if g is None:
        return None
    return {**g, **freshness(g, now)}


def payload(g: dict[str, Any]) -> dict[str, Any]:
    """metrics の payload に載せる形（時刻は ISO）。"""
    return {"source": g.get("source"), "observed_at": iso(g.get("read_at_ts")),
            "resets_at": iso(g.get("resets_at_ts")), "expires_at": iso(g.get("expires_at_ts")),
            "plan": g.get("plan"), "stale": bool(g.get("stale")), "stale_reasons": list(g.get("reasons") or [])}
