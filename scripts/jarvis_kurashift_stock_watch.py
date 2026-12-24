#!/usr/bin/env python3
"""KURASHIFT 株式ウォッチ — 提案・閾値評価・Todoist(Theme株式)通知。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_stock_watch.py --dry-run --eval
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_stock_watch.py --fetch --eval --notify
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_stock_watch.py --propose-weekly --notify
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_stock_watch.py --activate-theme THEME_ID

自動発注はしない。判断ログは Todoist lane theme_stock。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from jarvis_trade_common import JST, load_watchlist, sb_client, sma

REPO = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO / "config" / "kurashift_stock_watch.yaml"
STATE_PATH = REPO / ".jarvis_state" / "kurashift_stock_watch.json"
EXAMPLE_STATE = REPO / ".jarvis_state" / "kurashift_stock_watch.example.json"
PY = Path(os.environ.get("JARVIS_PYTHON") or sys.executable)
TODOIST_CLI = REPO / "scripts" / "jarvis_todoist_api.py"
FETCH_CLI = REPO / "scripts" / "jarvis_trade_fetch_prices.py"


def now_jst() -> datetime:
    return datetime.now(JST)


def now_iso() -> str:
    return now_jst().isoformat(timespec="seconds")


def load_config() -> dict[str, Any]:
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}


def load_state() -> dict[str, Any]:
    if STATE_PATH.is_file():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    if EXAMPLE_STATE.is_file():
        return json.loads(EXAMPLE_STATE.read_text(encoding="utf-8"))
    return {
        "version": 1,
        "disabled": False,
        "watches": {},
        "todoist_tasks_by_theme": {},
        "todoist_tasks_by_symbol": {},
        "fired": {},
        "last_eval_at": None,
        "last_propose_at": None,
        "last_summary": None,
    }


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def merge_seed_watches(cfg: dict[str, Any], state: dict[str, Any]) -> None:
    watches = state.setdefault("watches", {})
    for w in cfg.get("seed_watches") or []:
        sym = str(w.get("symbol") or "").strip()
        if not sym or sym in watches:
            continue
        watches[sym] = {
            "symbol": sym,
            "name": w.get("name") or sym,
            "theme_title": w.get("theme_title") or f"Watch {sym}",
            "theme_id": w.get("theme_id"),
            "active": bool(w.get("active", True)),
            "bottom_hint": w.get("bottom_hint"),
            "upside_target_pct": w.get("upside_target_pct"),
            "sell_drawdown_pct": w.get("sell_drawdown_pct"),
            "peak_since_watch": None,
            "activated_at": now_iso(),
        }


def run_fetch(*, range_: str = "6mo") -> int:
    cmd = [str(PY), str(FETCH_CLI), "--range", range_]
    print(f"# fetch: {' '.join(cmd)}", flush=True)
    return subprocess.call(cmd, cwd=str(REPO))


def load_closes(sb: Any, symbol: str, limit: int = 90) -> list[dict[str, Any]]:
    res = (
        sb.table("trade_prices")
        .select("trade_date,open,high,low,close,volume")
        .eq("symbol", symbol)
        .order("trade_date", desc=True)
        .limit(limit)
        .execute()
    )
    rows = list(res.data or [])
    rows.reverse()
    return rows


def compute_levels(
    closes: list[dict[str, Any]], thr: dict[str, Any]
) -> dict[str, Any] | None:
    if len(closes) < 10:
        return None
    lookback = int(thr.get("lookback_days") or 60)
    window = closes[-lookback:] if len(closes) >= lookback else closes
    lows = [float(r["low"] if r.get("low") is not None else r["close"]) for r in window]
    highs = [float(r["high"] if r.get("high") is not None else r["close"]) for r in window]
    close_vals = [float(r["close"]) for r in window]
    period_low = min(lows)
    period_high = max(highs)
    last = close_vals[-1]
    bottom_buf = float(thr.get("bottom_buffer_pct") or 2.0) / 100.0
    bottom_hint = period_low * (1.0 + bottom_buf)
    sma20 = sma(close_vals, min(20, len(close_vals)))
    rebound_from_low = (
        (last - period_low) / period_low * 100.0 if period_low > 0 else 0.0
    )
    return {
        "close": last,
        "trade_date": window[-1]["trade_date"],
        "period_low": period_low,
        "period_high": period_high,
        "bottom_hint": bottom_hint,
        "sma20": sma20,
        "rebound_from_low_pct": rebound_from_low,
    }


def _norm_symbol(symbol: str) -> str:
    return str(symbol or "").strip().upper()


def load_open_positions(
    sb: Any, *, prefer_modes: list[str] | None = None
) -> dict[str, dict[str, Any]]:
    """trade_positions の open を symbol→1件に畳む（prefer_modes 先頭優先）。

    live = 立花等の実弾記録（--record-fill）。paper = Lab／検証用。
    """
    modes = [str(m).strip() for m in (prefer_modes or ["live", "paper"]) if str(m).strip()]
    if not modes:
        modes = ["live", "paper"]
    out: dict[str, dict[str, Any]] = {}
    try:
        res = (
            sb.table("trade_positions")
            .select("id,mode,symbol,qty,avg_price,opened_at,status,payload")
            .eq("status", "open")
            .in_("mode", modes)
            .execute()
        )
    except Exception as e:
        print(f"# load_open_positions soft-fail: {e}", file=sys.stderr)
        return out
    rank = {m: i for i, m in enumerate(modes)}
    rows = sorted(
        res.data or [],
        key=lambda r: (rank.get(str(r.get("mode")), 99), str(r.get("symbol") or "")),
    )
    for row in rows:
        sym = _norm_symbol(str(row.get("symbol") or ""))
        if not sym:
            continue
        qty = int(row.get("qty") or 0)
        if qty <= 0:
            continue
        existing = out.get(sym)
        if existing is not None:
            # 既に優先モードが入っている
            continue
        avg = float(row.get("avg_price") or 0)
        out[sym] = {
            "id": row.get("id"),
            "mode": str(row.get("mode") or ""),
            "symbol": sym,
            "qty": qty,
            "avg_price": avg,
            "opened_at": row.get("opened_at"),
            "source": "trade_positions",
        }
    return out


def resolve_position(
    positions: dict[str, dict[str, Any]], symbol: str
) -> dict[str, Any] | None:
    sym = _norm_symbol(symbol)
    if not sym:
        return None
    if sym in positions:
        return positions[sym]
    alt = sym + ".T" if not sym.endswith(".T") else sym[:-2]
    return positions.get(alt)


def existing_watch_for_symbol(
    state: dict[str, Any], symbol: str
) -> dict[str, Any] | None:
    """watches に同一銘柄があれば返す（active/提案待ちどちらも二重起票防止）。"""
    sym = _norm_symbol(symbol)
    watches = state.get("watches") or {}
    if sym in watches:
        return watches[sym]
    alt = sym + ".T" if not sym.endswith(".T") else sym[:-2]
    return watches.get(alt)


def resolve_todoist_task_id(
    state: dict[str, Any], *, theme_title: str | None, symbol: str | None = None
) -> str | None:
    """Themeタイトル → なければ銘柄キーで既存 Todoist 親タスクを返す。"""
    by_theme = state.get("todoist_tasks_by_theme") or {}
    if theme_title and theme_title in by_theme:
        return str(by_theme[theme_title])
    by_sym = state.get("todoist_tasks_by_symbol") or {}
    if symbol:
        sym = _norm_symbol(symbol)
        if sym in by_sym:
            return str(by_sym[sym])
        alt = sym + ".T" if not sym.endswith(".T") else sym[:-2]
        if alt in by_sym:
            return str(by_sym[alt])
    # theme_title が無くても watches 経由
    if symbol:
        w = existing_watch_for_symbol(state, symbol)
        if w and w.get("theme_title") and w["theme_title"] in by_theme:
            return str(by_theme[w["theme_title"]])
    return None


def remember_todoist_task(
    state: dict[str, Any],
    *,
    task_id: str,
    theme_title: str | None,
    symbol: str | None = None,
) -> None:
    tid = str(task_id)
    if theme_title:
        state.setdefault("todoist_tasks_by_theme", {})[str(theme_title)] = tid
    if symbol:
        state.setdefault("todoist_tasks_by_symbol", {})[_norm_symbol(symbol)] = tid


def core_symbol_set(cfg: dict[str, Any]) -> set[str]:
    oc = cfg.get("order") or {}
    return {_norm_symbol(s) for s in (oc.get("core_symbols") or []) if str(s).strip()}


def eval_symbol(
    watch: dict[str, Any],
    levels: dict[str, Any],
    thr: dict[str, Any],
    *,
    position: dict[str, Any] | None = None,
    position_cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    close = float(levels["close"])
    bottom = float(watch.get("bottom_hint") or levels["bottom_hint"])
    near_pct = float(thr.get("near_bottom_pct") or 1.5) / 100.0
    upside_ready = float(thr.get("upside_ready_pct") or 5.0)
    upside_target = float(
        watch.get("upside_target_pct") or thr.get("upside_target_pct") or 12.0
    )
    sell_dd = float(
        watch.get("sell_drawdown_pct") or thr.get("sell_drawdown_pct") or 8.0
    )
    pos_cfg = position_cfg or {}
    require_pos = bool(pos_cfg.get("require_for_sell", True))
    tp_cost = pos_cfg.get("take_profit_from_cost_pct")
    stop_cost = pos_cfg.get("stop_from_cost_pct")
    take_profit_pct = float(tp_cost if tp_cost is not None else upside_target)
    stop_pct = float(stop_cost if stop_cost is not None else sell_dd)

    if close <= bottom * (1.0 + near_pct):
        signals.append(
            {
                "kind": "near_bottom",
                "message": (
                    f"底値近く close={close:.1f} 底値目安={bottom:.1f}"
                    f"（期間安={levels['period_low']:.1f}）"
                ),
            }
        )

    rebound = float(levels.get("rebound_from_low_pct") or 0.0)
    if rebound >= upside_ready and close > bottom:
        signals.append(
            {
                "kind": "upside_ready",
                "message": (
                    f"安値から反発 {rebound:.1f}%（目安≥{upside_ready}%）"
                    f" close={close:.1f} 上昇目標={upside_target}%"
                ),
            }
        )

    peak = watch.get("peak_since_watch")
    peak_f = float(peak) if peak is not None else float(levels["period_high"])
    peak_f = max(peak_f, close)
    watch["peak_since_watch"] = peak_f

    pos_qty = int((position or {}).get("qty") or 0)
    pos_avg = float((position or {}).get("avg_price") or 0)
    pos_mode = str((position or {}).get("mode") or "")
    has_pos = pos_qty > 0 and pos_avg > 0

    # 監視ピークからの押し（従来）
    peak_dd = (peak_f - close) / peak_f * 100.0 if peak_f > 0 else 0.0
    # 取得単価からの含み損益（ポジション連動）
    cost_pnl_pct = ((close - pos_avg) / pos_avg * 100.0) if has_pos else None

    def _pos_tail() -> str:
        if not has_pos:
            return ""
        return (
            f" 保有={pos_qty}株@{pos_avg:.1f}（{pos_mode or '—'}"
            f" 含み{cost_pnl_pct:+.1f}%）"
        )

    if require_pos and not has_pos:
        # 保有なしでは売りサインを出さない（価格だけの押しはノイズ）
        return signals

    if has_pos and cost_pnl_pct is not None:
        # 利確: 取得単価から目標％到達＋監視高値から半閾値以上の押し
        if cost_pnl_pct >= take_profit_pct and peak_dd >= sell_dd * 0.5:
            signals.append(
                {
                    "kind": "sell_signal",
                    "message": (
                        f"取得単価から利確候補 +{cost_pnl_pct:.1f}%≥{take_profit_pct}% "
                        f"押し={peak_dd:.1f}% close={close:.1f} peak={peak_f:.1f}"
                        f"{_pos_tail()}"
                    ),
                    "position": {
                        "qty": pos_qty,
                        "avg_price": pos_avg,
                        "mode": pos_mode,
                        "cost_pnl_pct": cost_pnl_pct,
                    },
                }
            )
        # 損切り: 取得単価からの含み損
        elif cost_pnl_pct <= -stop_pct:
            signals.append(
                {
                    "kind": "sell_signal",
                    "message": (
                        f"取得単価から損切り候補 {cost_pnl_pct:.1f}%≤-{stop_pct}% "
                        f"close={close:.1f} avg={pos_avg:.1f}"
                        f"{_pos_tail()}"
                    ),
                    "position": {
                        "qty": pos_qty,
                        "avg_price": pos_avg,
                        "mode": pos_mode,
                        "cost_pnl_pct": cost_pnl_pct,
                    },
                }
            )
        # トレーリング: 監視高値からの下落（保有あり）
        elif peak_dd >= sell_dd:
            signals.append(
                {
                    "kind": "sell_signal",
                    "message": (
                        f"高値からの下落 {peak_dd:.1f}%≥{sell_dd}% "
                        f"close={close:.1f} peak={peak_f:.1f}"
                        f"{_pos_tail()}"
                    ),
                    "position": {
                        "qty": pos_qty,
                        "avg_price": pos_avg,
                        "mode": pos_mode,
                        "cost_pnl_pct": cost_pnl_pct,
                    },
                }
            )
        elif rebound >= upside_target and peak_dd >= sell_dd * 0.5:
            signals.append(
                {
                    "kind": "sell_signal",
                    "message": (
                        f"目標近傍後の押し close={close:.1f} 監視高値={peak_f:.1f}"
                        f" 下落={peak_dd:.1f}%（売閾値={sell_dd}%）"
                        f"{_pos_tail()}"
                    ),
                    "position": {
                        "qty": pos_qty,
                        "avg_price": pos_avg,
                        "mode": pos_mode,
                        "cost_pnl_pct": cost_pnl_pct,
                    },
                }
            )
    elif peak_f > 0:
        # require_for_sell=false のフォールバック（旧挙動）
        if rebound >= upside_target and peak_dd >= sell_dd * 0.5:
            signals.append(
                {
                    "kind": "sell_signal",
                    "message": (
                        f"目標近傍後の押し close={close:.1f} 監視高値={peak_f:.1f}"
                        f" 下落={peak_dd:.1f}%（売閾値={sell_dd}%）"
                    ),
                }
            )
        elif peak_dd >= sell_dd:
            signals.append(
                {
                    "kind": "sell_signal",
                    "message": (
                        f"高値からの下落 {peak_dd:.1f}%≥{sell_dd}% "
                        f"close={close:.1f} peak={peak_f:.1f}"
                    ),
                }
            )
    return signals


def score_instrument(it: dict[str, Any], levels: dict[str, Any] | None) -> float:
    if not levels:
        return 0.0
    score = 0.4
    rebound = float(levels.get("rebound_from_low_pct") or 0.0)
    # 沈み寄り（底付近）を高スコア
    if rebound <= 3.0:
        score += 0.35
    elif rebound <= 8.0:
        score += 0.2
    close = float(levels["close"])
    bottom = float(levels["bottom_hint"])
    if close <= bottom * 1.03:
        score += 0.2
    theme = str(it.get("theme") or "")
    if theme in {"ai", "space", "mega_us", "japan_core"}:
        score += 0.05
    return min(score, 1.0)


def kurashift_urls(cfg: dict[str, Any], theme_id: str | None = None) -> list[str]:
    base = str((cfg.get("kurashift") or {}).get("base_url") or "").rstrip("/")
    path = str((cfg.get("kurashift") or {}).get("stock_watch_path") or "/stock-watch")
    links = [f"{base}{path}"]
    if theme_id:
        links.append(f"{base}/themes/{theme_id}")
    return links


def comment_body(
    *,
    summary: str,
    confirm: str,
    cfg: dict[str, Any],
    theme_id: str | None = None,
) -> str:
    lines = [
        f"サマリ: {summary}",
        f"確認: {confirm}",
        "アウトプット:",
    ]
    for u in kurashift_urls(cfg, theme_id):
        label = "Theme" if "/themes/" in u else "stock-watch"
        lines.append(f"- [{label}]({u})")
    return "\n".join(lines)


def todoist_env() -> dict[str, str]:
    """Theme株式は admin 所有。OWNER があれば CLI はそちらを使う。"""
    env = os.environ.copy()
    owner = (os.environ.get("TODOIST_API_TOKEN_OWNER") or "").strip()
    if owner:
        env["TODOIST_API_TOKEN"] = owner
    return env


def todoist_create(
    *,
    lane: str,
    title: str,
    status: str,
    note: str,
    comment: str,
    dry_run: bool,
) -> dict[str, Any]:
    if dry_run:
        print(f"# dry-run todoist create lane={lane} status={status} title={title}")
        return {"id": None, "dry_run": True}
    cmd = [
        str(PY),
        str(TODOIST_CLI),
        "create-task",
        "--lane",
        lane,
        "--title",
        title,
        "--status",
        status,
        "--note",
        note,
        "--comment",
        comment,
        "--json",
    ]
    proc = subprocess.run(
        cmd, cwd=str(REPO), capture_output=True, text=True, env=todoist_env()
    )
    if proc.returncode != 0:
        print(proc.stderr or proc.stdout, file=sys.stderr)
        raise RuntimeError(f"todoist create-task failed rc={proc.returncode}")
    out = (proc.stdout or "").strip().splitlines()
    raw = out[-1] if out else "{}"
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": proc.stdout}


def todoist_comment(*, task_id: str, comment: str, dry_run: bool) -> None:
    if dry_run:
        print(f"# dry-run todoist comment task={task_id}")
        return
    cmd = [
        str(PY),
        str(TODOIST_CLI),
        "comment",
        "--task-id",
        task_id,
        "--comment",
        comment,
    ]
    proc = subprocess.run(
        cmd, cwd=str(REPO), capture_output=True, text=True, env=todoist_env()
    )
    if proc.returncode != 0:
        print(proc.stderr or proc.stdout, file=sys.stderr)
        raise RuntimeError(f"todoist comment failed rc={proc.returncode}")


def todoist_owner_confirm(*, task_id: str, lane: str, dry_run: bool) -> None:
    if dry_run:
        print(f"# dry-run todoist owner_confirm task={task_id}")
        return
    cmd = [
        str(PY),
        str(TODOIST_CLI),
        "update-status",
        "--task-id",
        task_id,
        "--lane",
        lane,
        "--status",
        "オーナー確認",
    ]
    proc = subprocess.run(
        cmd, cwd=str(REPO), capture_output=True, text=True, env=todoist_env()
    )
    if proc.returncode != 0:
        print(proc.stderr or proc.stdout, file=sys.stderr)
        raise RuntimeError(f"todoist update-status failed rc={proc.returncode}")


def fired_key(kind: str, symbol: str, day: str) -> str:
    return f"{kind}:{symbol}:{day}"


def is_deduped(state: dict[str, Any], key: str, hours: float) -> bool:
    fired = state.get("fired") or {}
    rec = fired.get(key)
    if not rec:
        return False
    try:
        at = datetime.fromisoformat(str(rec.get("at")))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=JST)
    return now_jst() - at < timedelta(hours=hours)


def mark_fired(state: dict[str, Any], key: str, meta: dict[str, Any]) -> None:
    state.setdefault("fired", {})[key] = {"at": now_iso(), **meta}


def upsert_sync_meta(
    sb: Any, summary: dict[str, Any], *, watches: dict[str, Any] | None = None
) -> None:
    ts = now_iso()
    rows = [
        {"key": "stock_watch_at", "value": ts, "updated_at": ts},
        {
            "key": "stock_watch_summary",
            "value": json.dumps(summary, ensure_ascii=False)[:8000],
            "updated_at": ts,
        },
    ]
    if watches is not None:
        slim = {
            k: {
                "symbol": v.get("symbol"),
                "name": v.get("name"),
                "theme_title": v.get("theme_title"),
                "theme_id": v.get("theme_id"),
                "active": v.get("active"),
                "bottom_hint": v.get("bottom_hint"),
                "upside_target_pct": v.get("upside_target_pct"),
                "sell_drawdown_pct": v.get("sell_drawdown_pct"),
                "position_qty": v.get("position_qty"),
                "position_avg": v.get("position_avg"),
                "position_mode": v.get("position_mode"),
            }
            for k, v in watches.items()
        }
        rows.append(
            {
                "key": "stock_watch_watches",
                "value": json.dumps(slim, ensure_ascii=False)[:12000],
                "updated_at": ts,
            }
        )
    sb.table("sync_meta").upsert(rows, on_conflict="key").execute()


def insert_theme_draft(
    sb: Any,
    *,
    title: str,
    hypothesis: str,
    payload: dict[str, Any],
    dry_run: bool,
) -> dict[str, Any]:
    row = {
        "title": title,
        "hypothesis": hypothesis,
        "amount_jpy": None,
        "duration_note": "衛星スリーブ・閾値監視",
        "funding_path": "立花等（未承認では実行しない）",
        "status": "draft",
        "payload": {**payload, "proposed_at": now_iso(), "kind": "stock_watch"},
        "updated_at": now_iso(),
    }
    if dry_run:
        return {"dry_run": True, **row}
    res = sb.table("kurashift_themes").insert(row).execute()
    return (res.data or [row])[0]


def cmd_eval_notify(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    notify: bool,
    dry_run: bool,
) -> dict[str, Any]:
    thr = cfg.get("thresholds") or {}
    notify_cfg = cfg.get("notify") or {}
    pos_cfg = cfg.get("position") or {}
    lane = str(notify_cfg.get("todoist_lane") or "theme_stock")
    dedupe_h = float(notify_cfg.get("dedupe_hours") or 48)
    owner_kinds = set(notify_cfg.get("owner_confirm_kinds") or [])
    sb = sb_client()
    positions = load_open_positions(
        sb, prefer_modes=list(pos_cfg.get("prefer_modes") or ["live", "paper"])
    )
    signals_out: list[dict[str, Any]] = []
    evaluated = 0
    with_position = 0

    for sym, watch in list((state.get("watches") or {}).items()):
        if not watch.get("active", True):
            continue
        closes = load_closes(sb, sym)
        levels = compute_levels(closes, thr)
        if not levels:
            continue
        evaluated += 1
        if watch.get("bottom_hint") is None:
            watch["bottom_hint"] = levels["bottom_hint"]
        pos = resolve_position(positions, sym)
        if pos:
            with_position += 1
            watch["position_qty"] = pos.get("qty")
            watch["position_avg"] = pos.get("avg_price")
            watch["position_mode"] = pos.get("mode")
        else:
            watch.pop("position_qty", None)
            watch.pop("position_avg", None)
            watch.pop("position_mode", None)
        sigs = eval_symbol(
            watch, levels, thr, position=pos, position_cfg=pos_cfg
        )
        for sig in sigs:
            day = str(levels["trade_date"])
            key = fired_key(sig["kind"], sym, day)
            if is_deduped(state, key, dedupe_h):
                continue
            item = {
                "symbol": sym,
                "name": watch.get("name") or sym,
                "kind": sig["kind"],
                "message": sig["message"],
                "theme_title": watch.get("theme_title"),
                "theme_id": watch.get("theme_id"),
                "close": levels["close"],
                "trade_date": day,
            }
            if sig.get("position"):
                item["position"] = sig["position"]
            signals_out.append(item)
            if notify and notify_cfg.get("on_threshold", True):
                theme_key = str(watch.get("theme_title") or sym)
                task_id = resolve_todoist_task_id(
                    state, theme_title=theme_key, symbol=sym
                )
                body = comment_body(
                    summary=f"{sig['kind']} {sym} {watch.get('name') or ''} {sig['message']}",
                    confirm="買う／見送り／閾値修正？",
                    cfg=cfg,
                    theme_id=watch.get("theme_id"),
                )
                if task_id:
                    todoist_comment(task_id=str(task_id), comment=body, dry_run=dry_run)
                    if sig["kind"] in owner_kinds:
                        todoist_owner_confirm(
                            task_id=str(task_id), lane=lane, dry_run=dry_run
                        )
                else:
                    created = todoist_create(
                        lane=lane,
                        title=f"[株式] {theme_key}",
                        status="オーナー確認" if sig["kind"] in owner_kinds else "進行中",
                        note="KURASHIFT 株式ウォッチ閾値アラート",
                        comment=body,
                        dry_run=dry_run,
                    )
                    tid = created.get("id") or created.get("task_id")
                    if tid:
                        remember_todoist_task(
                            state,
                            task_id=str(tid),
                            theme_title=theme_key,
                            symbol=sym,
                        )
                mark_fired(
                    state,
                    key,
                    {"kind": sig["kind"], "symbol": sym, "task_theme": theme_key},
                )

    summary = {
        "evaluated": evaluated,
        "with_position": with_position,
        "positions_loaded": len(positions),
        "signals": len(signals_out),
        "kinds": [s["kind"] for s in signals_out],
        "at": now_iso(),
    }
    state["last_eval_at"] = now_iso()
    state["last_summary"] = summary
    if not dry_run:
        try:
            upsert_sync_meta(
                sb, summary, watches=state.get("watches") or {}
            )
        except Exception as e:
            print(f"# sync_meta soft-fail: {e}", file=sys.stderr)
    return {"summary": summary, "signals": signals_out, "positions": list(positions.keys())}


def cmd_propose(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    notify: bool,
    dry_run: bool,
) -> dict[str, Any]:
    propose_cfg = cfg.get("propose") or {}
    if not propose_cfg.get("enabled", True):
        # 12/13 決定4: 観察リスト＋1社メモだけ。Theme 下書き・Todoist [提案] は自動で作らない。
        print("# propose disabled (config propose.enabled=false): skip", file=sys.stderr)
        return {
            "created": [],
            "disabled": True,
            "candidates_scanned": 0,
            "skipped_core": 0,
            "skipped_dup": 0,
        }
    thr = cfg.get("thresholds") or {}
    notify_cfg = cfg.get("notify") or {}
    lane = str(notify_cfg.get("todoist_lane") or "theme_stock")
    min_score = float(propose_cfg.get("min_score") or 0.55)
    max_themes = int(propose_cfg.get("max_themes") or 3)
    exclude_themes = set(propose_cfg.get("exclude_themes") or [])
    exclude_ac = set(propose_cfg.get("exclude_asset_classes") or [])
    core_syms = core_symbol_set(cfg)

    sb = sb_client()
    candidates: list[dict[str, Any]] = []
    skipped_core = 0
    skipped_dup = 0
    for it in load_watchlist():
        if not it.get("enabled", True):
            continue
        if (it.get("theme") or "") in exclude_themes:
            continue
        if (it.get("asset_class") or "") in exclude_ac:
            continue
        sym = it["symbol"]
        if _norm_symbol(sym) in core_syms:
            skipped_core += 1
            continue
        closes = load_closes(sb, sym)
        levels = compute_levels(closes, thr)
        sc = score_instrument(it, levels)
        if sc < min_score or not levels:
            continue
        candidates.append({"instrument": it, "levels": levels, "score": sc})

    candidates.sort(key=lambda x: x["score"], reverse=True)
    created: list[dict[str, Any]] = []
    for c in candidates[:max_themes]:
        it = c["instrument"]
        lv = c["levels"]
        title = f"衛星_{it.get('theme') or 'stock'}_{it.get('ticker_jp') or it['symbol']}"
        # 既存監視・提案待ち・既存 Todoist 親タスクと重複回避（銘柄キー含む）
        if existing_watch_for_symbol(state, it["symbol"]):
            skipped_dup += 1
            continue
        if resolve_todoist_task_id(
            state, theme_title=title, symbol=it["symbol"]
        ):
            skipped_dup += 1
            continue
        hyp = (
            f"{it.get('name')}（{it['symbol']}）close={lv['close']:.1f} "
            f"底値目安={lv['bottom_hint']:.1f} 安値反発={lv['rebound_from_low_pct']:.1f}% "
            f"上昇目標目安={thr.get('upside_target_pct')}% 売下落={thr.get('sell_drawdown_pct')}%。"
            "衛星スリーブのみ。NISAコアは対象外。未承認では発注しない。"
        )
        theme = insert_theme_draft(
            sb,
            title=title,
            hypothesis=hyp,
            payload={
                "symbol": it["symbol"],
                "name": it.get("name"),
                "bottom_hint": lv["bottom_hint"],
                "upside_target_pct": thr.get("upside_target_pct"),
                "sell_drawdown_pct": thr.get("sell_drawdown_pct"),
                "score": c["score"],
                "trade_date": lv["trade_date"],
            },
            dry_run=dry_run,
        )
        theme_id = theme.get("id")
        state.setdefault("watches", {})[it["symbol"]] = {
            "symbol": it["symbol"],
            "name": it.get("name"),
            "theme_title": title,
            "theme_id": theme_id,
            "active": False,  # Theme 承認後 --activate-theme で ON
            "bottom_hint": lv["bottom_hint"],
            "upside_target_pct": thr.get("upside_target_pct"),
            "sell_drawdown_pct": thr.get("sell_drawdown_pct"),
            "peak_since_watch": lv["close"],
            "proposed_at": now_iso(),
            "score": c["score"],
        }
        if notify and notify_cfg.get("on_propose", True):
            body = comment_body(
                summary=(
                    f"提案 score={c['score']:.2f} {it.get('name')} "
                    f"底値目安={lv['bottom_hint']:.1f} close={lv['close']:.1f}"
                ),
                confirm="採用して監視ON／見送り／閾値修正？",
                cfg=cfg,
                theme_id=str(theme_id) if theme_id else None,
            )
            created_t = todoist_create(
                lane=lane,
                title=f"[提案] {title}",
                status="オーナー確認",
                note="KURASHIFT 株式ウォッチ Theme 提案。承認後に監視ON。",
                comment=body,
                dry_run=dry_run,
            )
            tid = created_t.get("id") or created_t.get("task_id")
            if tid:
                remember_todoist_task(
                    state,
                    task_id=str(tid),
                    theme_title=title,
                    symbol=it["symbol"],
                )
        created.append(
            {
                "title": title,
                "symbol": it["symbol"],
                "score": c["score"],
                "theme_id": theme_id,
            }
        )

    state["last_propose_at"] = now_iso()
    return {
        "created": created,
        "candidates_scanned": len(candidates),
        "skipped_core": skipped_core,
        "skipped_dup": skipped_dup,
    }


def cmd_diagnose_propose(cfg: dict[str, Any]) -> dict[str, Any]:
    """週次提案のノイズ診断（掲載／除外理由を全銘柄列挙）。通知・DB書込なし。"""
    propose_cfg = cfg.get("propose") or {}
    thr = cfg.get("thresholds") or {}
    min_score = float(propose_cfg.get("min_score") or 0.55)
    exclude_themes = set(propose_cfg.get("exclude_themes") or [])
    exclude_ac = set(propose_cfg.get("exclude_asset_classes") or [])
    cores = core_symbol_set(cfg)
    sb = sb_client()
    rows: list[dict[str, Any]] = []
    for it in load_watchlist():
        sym = it["symbol"]
        reasons: list[str] = []
        if not it.get("enabled", True):
            reasons.append("disabled")
        if (it.get("theme") or "") in exclude_themes:
            reasons.append("exclude_theme")
        if (it.get("asset_class") or "") in exclude_ac:
            reasons.append("exclude_ac")
        if _norm_symbol(sym) in cores:
            reasons.append("core")
        levels = None
        score = 0.0
        if not reasons:
            closes = load_closes(sb, sym)
            levels = compute_levels(closes, thr)
            score = score_instrument(it, levels)
            if not levels:
                reasons.append("no_levels")
            elif score < min_score:
                reasons.append(f"below_min:{score:.2f}")
            else:
                reasons.append("candidate")
        rows.append(
            {
                "symbol": sym,
                "name": it.get("name"),
                "theme": it.get("theme"),
                "asset_class": it.get("asset_class"),
                "enabled": bool(it.get("enabled", True)),
                "score": round(score, 3),
                "rebound_from_low_pct": (
                    None
                    if not levels
                    else round(float(levels.get("rebound_from_low_pct") or 0), 2)
                ),
                "close": None if not levels else levels.get("close"),
                "reason": ",".join(reasons),
            }
        )
    rows.sort(
        key=lambda r: (
            0 if r["reason"] == "candidate" else 1,
            -float(r["score"] or 0),
            str(r["symbol"]),
        )
    )
    candidates = [r for r in rows if r["reason"] == "candidate"]
    return {
        "min_score": min_score,
        "exclude_themes": sorted(exclude_themes),
        "exclude_asset_classes": sorted(exclude_ac),
        "core_symbols": sorted(cores),
        "instruments": len(rows),
        "candidates": len(candidates),
        "candidate_symbols": [r["symbol"] for r in candidates],
        "rows": rows,
    }


def cmd_activate_theme(
    cfg: dict[str, Any], state: dict[str, Any], theme_id: str, *, dry_run: bool
) -> dict[str, Any]:
    sb = sb_client()
    row = (
        sb.table("kurashift_themes")
        .select("id,title,status,payload")
        .eq("id", theme_id)
        .limit(1)
        .execute()
    )
    themes = row.data or []
    if not themes:
        raise SystemExit(f"theme not found: {theme_id}")
    th = themes[0]
    payload = th.get("payload") or {}
    sym = str(payload.get("symbol") or "").strip()
    if not sym:
        # state から theme_id 逆引き
        for s, w in (state.get("watches") or {}).items():
            if str(w.get("theme_id")) == theme_id:
                sym = s
                break
    if not sym:
        raise SystemExit("payload.symbol がなく watches にも theme_id がありません")
    watch = (state.get("watches") or {}).get(sym) or {
        "symbol": sym,
        "name": payload.get("name") or sym,
        "theme_title": th.get("title"),
        "theme_id": theme_id,
        "bottom_hint": payload.get("bottom_hint"),
        "upside_target_pct": payload.get("upside_target_pct"),
        "sell_drawdown_pct": payload.get("sell_drawdown_pct"),
    }
    watch["active"] = True
    watch["theme_id"] = theme_id
    watch["theme_title"] = th.get("title") or watch.get("theme_title")
    watch["activated_at"] = now_iso()
    state.setdefault("watches", {})[sym] = watch
    if not dry_run and th.get("status") in {"draft", "consulting"}:
        sb.table("kurashift_themes").update(
            {"status": "approved", "updated_at": now_iso()}
        ).eq("id", theme_id).execute()
    print(f"# activated watch symbol={sym} theme={watch.get('theme_title')}")
    return {"symbol": sym, "theme_id": theme_id, "active": True}


def main() -> int:
    ap = argparse.ArgumentParser(description="KURASHIFT 株式ウォッチ")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--notify", action="store_true")
    ap.add_argument("--propose-weekly", action="store_true")
    ap.add_argument(
        "--diagnose-propose",
        action="store_true",
        help="週次提案のノイズ診断（全銘柄の score / 除外理由）",
    )
    ap.add_argument("--activate-theme", default="", help="Theme UUID を監視ON")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--range", default="6mo")
    args = ap.parse_args()

    cfg = load_config()
    if not cfg.get("enabled", True):
        print("📎 stock_watch: disabled in config")
        return 0
    state = load_state()
    if state.get("disabled"):
        print("📎 stock_watch: disabled in state")
        return 0

    merge_seed_watches(cfg, state)
    results: dict[str, Any] = {}

    if args.fetch:
        rc = run_fetch(range_=args.range)
        results["fetch_rc"] = rc
        if rc != 0 and not args.dry_run:
            print("# fetch failed; continue eval if prices exist", file=sys.stderr)

    if args.diagnose_propose:
        results["diagnose_propose"] = cmd_diagnose_propose(cfg)

    if args.propose_weekly:
        results["propose"] = cmd_propose(
            cfg, state, notify=args.notify, dry_run=args.dry_run
        )

    if args.activate_theme:
        results["activate"] = cmd_activate_theme(
            cfg, state, args.activate_theme.strip(), dry_run=args.dry_run
        )

    if args.eval:
        results["eval"] = cmd_eval_notify(
            cfg, state, notify=args.notify, dry_run=args.dry_run
        )

    if not args.dry_run and (
        args.eval or args.propose_weekly or args.activate_theme
    ):
        save_state(state)
    elif args.dry_run:
        print("# dry-run: state not saved")

    print("📎 KURASHIFT 株式ウォッチ")
    print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())