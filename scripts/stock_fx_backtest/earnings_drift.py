"""決算の後に買っても遅くないかの検証（決算の上振れ・下振れの後、3か月の成績を指数と比べる）。

  python -m stock_fx_backtest.earnings_drift --out ~/.jarvis_reports/stock_midterm_plan_20261213

- 決算の日付と「予想との差（%）」は無料データ（yfinance の決算日一覧）。過去の予想値は後から直されていない保証が無い。
- 入口: 発表の日付の次の営業日の始値（引け後の発表なら翌朝。寄り前の発表でも翌日に回す＝遅い側に倒す）。
- 出口: 63 営業日後の終値。同じ期間の指数（米国 SPY／日本 TOPIX 連動 ETF）との差を見る。
- 分け方（先に決めた）: 予想より上（>0）／下（<0）、大きく上（>+5%）／大きく下（<-5%）。
注意: 米国は「買う日に、その時代（5年刻み）の上位10社の一覧に入っていた会社」の決算だけを主に見る（一覧を全期間まとめた物は参考）。
日本は今も残っている大型株で、勝ち残りの偏りがある。
同じ時期の決算は互いに似た動きをするので、t 値は実際より大きく出る。
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .data import CACHE, drop_untraded, fetch_symbol
from .universe import BENCH_TOPIX, LARGE_CAPS, US_BENCH, US_MEGACAP_BY_ERA

HOLD_DAYS = 63


def fetch_earnings(symbol: str, refresh: bool = False) -> pd.DataFrame:
    path = CACHE / f"earnings_{symbol.replace('^', '_')}.csv"
    if path.exists() and not refresh:
        return pd.read_csv(path, parse_dates=["date"])
    import yfinance as yf

    e = yf.Ticker(symbol).get_earnings_dates(limit=100)
    time.sleep(0.5)
    if e is None or not len(e):
        df = pd.DataFrame(columns=["date", "surprise_pct"])
    else:
        df = pd.DataFrame({"date": pd.to_datetime(e.index.tz_localize(None).normalize()), "surprise_pct": e["Surprise(%)"].to_numpy(float)})
        df = df.dropna().drop_duplicates("date").sort_values("date")
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return df


def era_members(eras: dict[str, list[str]], d: pd.Timestamp) -> set[str]:
    """d の日に効いている「時代」の一覧（d より前で一番新しい区切り）。区切りより前の日は空。"""
    keys = sorted(pd.Timestamp(k) for k in eras)
    cur = [k for k in keys if k <= d]
    if not cur:
        return set()
    return set(eras[str(cur[-1].date())])


def study(symbols: list[str], bench_sym: str, repair: bool, etf_bench: bool, refresh: bool, eras: dict[str, list[str]] | None = None) -> tuple[pd.DataFrame, list[str]]:
    """eras を渡すと、各イベントに in_era（買う日に、その時代の一覧に入っていたか）を付ける。

    2026-12-13 Astra のレビュー2 の重大3: 一覧を全期間まとめて使うと「後で上位に入る会社」の昔の決算が混じる。
    """
    b = fetch_symbol(bench_sym, etf=etf_bench, repair=repair) if repair else fetch_symbol(bench_sym, start="1998-01-01", repair=False)
    b, _ = drop_untraded(b)
    rows, missing = [], []
    for s in symbols:
        try:
            e = fetch_earnings(s, refresh)
            p = fetch_symbol(s) if repair else fetch_symbol(s, start="1998-01-01", repair=False)
            p, _ = drop_untraded(p)
        except Exception:  # noqa: BLE001
            missing.append(s)
            continue
        idx = p.index
        for d, sp in zip(e["date"], e["surprise_pct"]):
            i = idx.searchsorted(d, side="right")  # 発表の日付より後の最初の営業日
            j = i + HOLD_DAYS
            if j >= len(idx) or np.isnan(p["open"].iloc[i]):
                continue
            d0, d1 = idx[i], idx[j]
            if d0 not in b.index or d1 not in b.index or np.isnan(b["open"].loc[d0]):
                continue
            r = p["close"].iloc[j] / p["open"].iloc[i] - 1
            rb = b["close"].loc[d1] / b["open"].loc[d0] - 1
            row = {"symbol": s, "date": d0, "surprise_pct": float(sp), "ret": float(r), "excess": float(r - rb)}
            if eras is not None:
                row["in_era"] = s in era_members(eras, d0)
            rows.append(row)
    return pd.DataFrame(rows), missing


def summarize(ev: pd.DataFrame) -> dict:
    out: dict = {"n_events": int(len(ev)), "n_symbols": int(ev["symbol"].nunique()) if len(ev) else 0}
    if not len(ev):
        return out
    out["from"], out["to"] = str(ev["date"].min().date()), str(ev["date"].max().date())
    mid = ev["date"].sort_values().iloc[len(ev) // 2]
    groups = {
        "予想より上（>0）": ev["surprise_pct"] > 0,
        "予想より下（<0）": ev["surprise_pct"] < 0,
        "大きく上（>+5%）": ev["surprise_pct"] > 5,
        "大きく下（<-5%）": ev["surprise_pct"] < -5,
    }

    def stat(x: pd.Series) -> dict:
        if len(x) < 5:
            return {"n": int(len(x))}
        return {
            "n": int(len(x)),
            "mean_excess_pct": round(float(x.mean()) * 100, 2),
            "median_excess_pct": round(float(x.median()) * 100, 2),
            "beat_index_pct": round(float((x > 0).mean()) * 100, 0),
            "t": round(float(x.mean() / (x.std() / math.sqrt(len(x)))), 2),
        }

    for name, m in groups.items():
        out[name] = {"全期間": stat(ev.loc[m, "excess"]), "前半": stat(ev.loc[m & (ev["date"] < mid), "excess"]), "後半": stat(ev.loc[m & (ev["date"] >= mid), "excess"])}
    for a, b_ in (("予想より上（>0）", "予想より下（<0）"), ("大きく上（>+5%）", "大きく下（<-5%）")):
        for per in ("全期間", "前半", "後半"):
            x, y = out[a][per], out[b_][per]
            if "mean_excess_pct" in x and "mean_excess_pct" in y:
                out.setdefault(f"差（{a[:4]}−{b_[:4]}）", {})[per] = round(x["mean_excess_pct"] - y["mean_excess_pct"], 2)
    out["split_date"] = str(mid.date())
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / ".jarvis_reports" / "stock_midterm_plan_20261213"))
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    us = sorted({s for v in US_MEGACAP_BY_ERA.values() for s in v})
    ev_us, miss_us = study(us, US_BENCH, repair=False, etf_bench=False, refresh=args.refresh, eras=US_MEGACAP_BY_ERA)
    ev_jp, miss_jp = study(LARGE_CAPS, BENCH_TOPIX, repair=True, etf_bench=True, refresh=args.refresh)
    ev_us_era = ev_us[ev_us["in_era"]] if len(ev_us) else ev_us
    res = {
        "hold_days": HOLD_DAYS,
        "米国（買う日に、その時代の上位10社の一覧に入っていた決算だけ）": {**summarize(ev_us_era), "missing": miss_us, "note": "5年刻みの一覧での近似。各四半期の時価総額の順位を復元した物ではない"},
        "米国（25社の決算を全期間まとめた物・参考。後で上位に入る会社の昔の決算を含む）": {**summarize(ev_us), "missing": miss_us},
        "日本（大型株）": {**summarize(ev_jp), "missing": miss_jp},
    }
    (out_dir / "earnings_drift_results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
