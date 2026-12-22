#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""615 円動向報告係 — 取得結果の検証（n05）と急変の判定（n06）。本線と試運転で共通に使う。

松野さんの決定（2026-12-22・#ai-hub スレッド・アイテム520）:
  Q1 B: 本線の前に検証だけ足す（定時は増やさない）。→ jarvis_yen_rate_watch.py が取得の直後に呼ぶ
  Q2 A: 古さの許容は5日。検証の失敗は #ops に出す
  Q3 C: 前日比 ±3% 以上の時だけ #ops へ5行以内。同じ急変（同じ取引日）は繰り返し出さない
  Q4 A: 予備の取得元（Frankfurter）で取れた回は一部成功（partial）。記録のみで #ops には出さない
正本: docs/AIエージェントチーム/600_リソース・家計室/615_円動向報告係/flow.json（decisions・decided）

ネットに出ない・何も書かない（純粋な関数だけ）。売買の語は出さない。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterable

MAX_LAG_DAYS = 5  # Q2 A（決定）。最終日と今日の差の上限
MIN_ROWS = 30  # これ未満は「系列が足りない」
PX_MIN, PX_MAX = 50.0, 300.0  # USD/JPY として明らかにおかしい範囲
ROWS_DROP_RATIO = 0.9  # 前回より件数が1割超減ったら failed
SPIKE_PCT = 3.0  # Q3 C（決定）。前日比の絶対値がこれ以上で #ops
SPIKE_KEEP = 20  # 知らせた急変の取引日を覚えておく数
PRIMARY_SOURCES = ("yahoo", "sample")


def validate(rows: list[dict[str, Any]], source: str, now: datetime,
             prev_rows: int | None = None) -> dict[str, Any]:
    """0件・古い・欠損・値のおかしさを failed、予備の取得元を partial にする（0件を成功にしない）。"""
    if not rows:
        return {"verdict": "failed", "problems": ["系列が0件"], "rows": 0, "lag_days": None}
    problems: list[str] = []
    if len(rows) < MIN_ROWS:
        problems.append(f"系列が短い（{len(rows)}件 < {MIN_ROWS}）")
    dates: list[date] = []
    bad_px = 0
    for r in rows:
        try:
            dates.append(date.fromisoformat(str(r["trade_date"])))
            px = float(r["close"])
        except (KeyError, TypeError, ValueError):
            bad_px += 1
            continue
        if not (PX_MIN <= px <= PX_MAX):
            bad_px += 1
    if bad_px:
        problems.append(f"読めない・範囲外の値 {bad_px}件")
    lag: int | None = None
    if dates:
        if dates != sorted(dates):
            problems.append("日付が昇順でない")
        if len(set(dates)) != len(dates):
            problems.append("日付が重複している")
        lag = (now.date() - max(dates)).days
        if lag > MAX_LAG_DAYS:
            problems.append(f"最終日が古い（{lag}日前 > {MAX_LAG_DAYS}日）")
        if lag < 0:
            problems.append("最終日が未来")
    if prev_rows and len(rows) < prev_rows * ROWS_DROP_RATIO:
        problems.append(f"前回より件数が1割超減った（{prev_rows}→{len(rows)}）")
    if problems:
        verdict = "failed"
    elif source not in PRIMARY_SOURCES:
        verdict = "partial"  # Q4 A: 予備（Frankfurter）。高安は終値と同じになる。記録のみ
        problems.append("予備の取得元で取れた（高安は終値と同じ）")
    else:
        verdict = "ok"
    return {"verdict": verdict, "problems": problems, "rows": len(rows), "lag_days": lag}


def detect_spike(rows: list[dict[str, Any]], notified: Iterable[str] = ()) -> dict[str, Any] | None:
    """前日比 ±SPIKE_PCT% 以上なら急変を返す。既に知らせた取引日なら repeat=True（送らない）。"""
    if len(rows) < 2:
        return None
    try:
        last, prev = float(rows[-1]["close"]), float(rows[-2]["close"])
        last_date, prev_date = str(rows[-1]["trade_date"]), str(rows[-2]["trade_date"])
    except (KeyError, TypeError, ValueError):
        return None
    if not prev:
        return None
    pct = (last - prev) / prev * 100.0
    if abs(pct) < SPIKE_PCT:
        return None
    return {"trade_date": last_date, "prev_date": prev_date, "last": last, "prev": prev,
            "change_pct": round(pct, 2), "repeat": last_date in set(notified)}


def remember_spike(notified: Iterable[str], trade_date: str) -> list[str]:
    out = [d for d in notified if d != trade_date] + [trade_date]
    return out[-SPIKE_KEEP:]


def ops_text_validate_failed(agent: str, name: str, problems: list[str], source: str) -> str:
    """検証の失敗（Q2 A）。5行以内。"""
    lines = [f"【{agent} {name}｜検証で止めた】", f"・取得元 {source}。グラフ・控え・/yen は更新していない"]
    lines += [f"・{p}" for p in problems[:3]]
    return "\n".join(lines[:5])


def ops_text_spike(agent: str, name: str, sp: dict[str, Any], dashboard_url: str) -> str:
    """急変（Q3 C）。5行以内・売買の語なし。"""
    sign = "+" if sp["change_pct"] >= 0 else ""
    return "\n".join([
        f"【{agent} {name}｜急変】前日比 {sign}{sp['change_pct']:.2f}%（±{SPIKE_PCT:g}% 以上）",
        f"・{sp['prev_date']} {sp['prev']:.2f} → {sp['trade_date']} {sp['last']:.2f}",
        "・解釈と保有への影響は人が見る（この係は売買を勧めない）",
        f"・{dashboard_url}",
    ])
