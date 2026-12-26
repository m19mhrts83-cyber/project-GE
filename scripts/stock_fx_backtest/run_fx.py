"""USD/JPY のルールを、スプレッド・スワップ込み・レバレッジ 1 倍で検証する。

  python -m stock_fx_backtest.run_fx --out ~/.jarvis_reports/stock_fx_backtest_20261213

期間の分け方（先に決めた）: 学習 2001-01〜2013-12 ／ 検証 2014-01〜最新。発表日の検証は日付が揃う 2011 年以降。
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import pandas as pd

from . import events as ev
from . import fx
from .metrics import equity_metrics, excess_stats, expected_max_sharpe_by_luck, returns_to_equity, walk_forward_select

START = "2001-01-02"
SPLIT = "2014-01-01"
LEARN_END = "2013-12-31"
EVENT_START = "2011-02-01"


def periods(eq: pd.Series, bench: pd.Series) -> dict:
    out = {}
    for label, a, b in (("full", None, None), ("learn", None, LEARN_END), ("valid", SPLIT, None)):
        m = equity_metrics(eq.loc[a:b], fx.FX_DAYS)
        bm = equity_metrics(bench.loc[a:b], fx.FX_DAYS)
        m["vs_bench_cagr_pt"] = round(m["cagr_pct"] - bm["cagr_pct"], 2)
        m.update({f"vs_bench_{k}": v for k, v in excess_stats(eq.loc[a:b], bench.loc[a:b], fx.FX_DAYS).items()})
        out[label] = m
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / ".jarvis_reports" / "stock_fx_backtest_20261213"))
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    df, notes = fx.load_usdjpy(refresh=args.refresh)
    cost = fx.FxCost()
    events = ev.load()
    events = events[events["date"] >= EVENT_START]

    variants = {
        "①SMA|100日 買い/売り": fx.sma_trend(df, 100, True),
        "①SMA|200日 買い/売り*": fx.sma_trend(df, 200, True),
        "①SMA|200日 買い/なし": fx.sma_trend(df, 200, False),
        "②12か月の向き|126日 買い/売り": fx.tsmom(df, 126, True),
        "②12か月の向き|252日 買い/売り*": fx.tsmom(df, 252, True),
        "②12か月の向き|252日 買い/なし": fx.tsmom(df, 252, False),
        "③高値安値ブレイク|20/10": fx.donchian(df, 20, 10),
        "③高値安値ブレイク|55/20*": fx.donchian(df, 55, 20),
        "④金利差だけ|差1%超で買い*": fx.carry_only(df, 1.0),
        "⑤金利差＋流れ|差1%超かつSMA200上*": fx.carry_and_trend(df, 200, 1.0),
    }
    # 仮の売買に出す形（月末に 1 回だけ決める）と、終値を見た翌営業日に約定する形。
    # 2026-12-13 Astra の指摘で追加。上の 10 案とは別枠（選び直しの検証・運の目安には入れない）。
    t252 = variants["②12か月の向き|252日 買い/なし"]
    timing = {
        "②12か月の向き|252日 買い/なし・毎日・当日の終値（元）": t252,
        "②12か月の向き|252日 買い/なし・毎日・翌営業日": fx.delay(t252),
        "②12か月の向き|252日 買い/なし・月末だけ・当日の終値": fx.month_end_only(t252),
        "②12か月の向き|252日 買い/なし・月末だけ・翌営業日": fx.delay(fx.month_end_only(t252)),
    }
    bench = fx.simulate_fx(df, fx.hold_long(df), cost, START)
    bench_noswap = fx.simulate_fx(df, fx.hold_long(df), replace(cost, swap_on=False), START)
    res: dict = {
        "meta": {"start": START, "split": SPLIT, "cost": cost.__dict__, "data": notes, "last_px": round(float(df["px"].iloc[-1]), 2), "last_diff_pct": round(float(df["diff"].iloc[-1]), 2)},
        "bench": {
            "ドルを買って持ちっぱなし（スワップ込み）": {**periods(bench["equity"], bench["equity"]), "swap_sum_pct": round(bench["swap_sum"] * 100, 1)},
            "同（スワップなし＝値動きだけ）": periods(bench_noswap["equity"], bench["equity"]),
        },
        "variants": {},
    }
    rets = {}
    for name, pos in variants.items():
        r = fx.simulate_fx(df, pos, cost, START)
        gross = fx.simulate_fx(df, pos, replace(cost, spread_yen=0.0, slippage_yen=0.0), START)
        m = periods(r["equity"], bench["equity"])
        m.update(
            position_changes_per_year=round(r["position_changes"] / m["full"]["years"], 1),
            exposure_pct=round(r["exposure"] * 100, 1),
            cost_sum_pct=round(r["cost_sum"] * 100, 2),
            swap_sum_pct=round(r["swap_sum"] * 100, 1),
            cagr_gross_pct=equity_metrics(gross["equity"], fx.FX_DAYS)["cagr_pct"],
        )
        res["variants"][name] = m
        rets[name] = r["equity"].pct_change().fillna(0)
        print(f"# {name}: CAGR {m['full']['cagr_pct']}% DD {m['full']['max_dd_pct']}% Sharpe {m['full']['sharpe']} / 検証 {m['valid']['cagr_pct']}%", flush=True)

    res["timing_tsmom252_long_flat"] = {}
    for name, pos in timing.items():
        r = fx.simulate_fx(df, pos, cost, START)
        m = periods(r["equity"], bench["equity"])
        m["position_changes"] = r["position_changes"]
        res["timing_tsmom252_long_flat"][name] = m
        print(f"# {name}: CAGR {m['full']['cagr_pct']}% / 検証 {m['valid']['cagr_pct']}% / 変更 {r['position_changes']}回", flush=True)

    # コストの感度（標準の SMA200 買い/売り）
    base_pos = variants["①SMA|200日 買い/売り*"]
    sens = {}
    for label, c in (
        ("時間外スプレッド3.8銭", replace(cost, spread_yen=0.038)),
        ("スリッページ2銭", replace(cost, slippage_yen=0.02)),
        ("スワップの取り分1%", replace(cost, swap_markup_pct=1.0)),
        ("スワップなし", replace(cost, swap_on=False)),
    ):
        sens[label] = equity_metrics(fx.simulate_fx(df, base_pos, c, START)["equity"], fx.FX_DAYS)
    res["sensitivity_sma200"] = sens

    # 発表日（2011年〜）
    scope = df.loc[EVENT_START:]
    all_days = pd.DatetimeIndex(sorted(set(events["date"])))
    res["event_study"] = fx.event_study(scope, events)
    ev_cmp = {}
    for name in ("①SMA|200日 買い/売り*", "②12か月の向き|252日 買い/売り*"):
        base = fx.simulate_fx(df, variants[name], cost, EVENT_START)
        flat = fx.simulate_fx(df, fx.flat_on_events(variants[name], all_days), cost, EVENT_START)
        ev_cmp[name] = {
            "そのまま": equity_metrics(base["equity"], fx.FX_DAYS),
            "発表日は持たない": equity_metrics(flat["equity"], fx.FX_DAYS),
        }
    hb = fx.simulate_fx(df, fx.hold_long(df), cost, EVENT_START)
    hf = fx.simulate_fx(df, fx.flat_on_events(fx.hold_long(df), all_days), cost, EVENT_START)
    ev_cmp["持ちっぱなし"] = {"そのまま": equity_metrics(hb["equity"], fx.FX_DAYS), "発表日は持たない": equity_metrics(hf["equity"], fx.FX_DAYS)}
    res["event_filter"] = ev_cmp

    # ウォークフォワード
    r_wf, picks = walk_forward_select(rets, 5)
    b_r = bench["equity"].pct_change().fillna(0)
    res["walk_forward"] = {
        "wf": equity_metrics(returns_to_equity(r_wf), fx.FX_DAYS),
        "bench_same_period": equity_metrics(returns_to_equity(b_r.reindex(r_wf.index)), fx.FX_DAYS),
        "picks": picks,
        "avg_train_sharpe": round(sum(p["train_sharpe"] for p in picks) / len(picks), 2),
        "avg_test_sharpe": round(sum(p["test_sharpe"] for p in picks) / len(picks), 2),
    }
    yrs = equity_metrics(bench["equity"])["years"]
    res["luck_bar"] = {"n_trials": len(variants), "years": yrs, "expected_max_sharpe_if_no_skill": round(expected_max_sharpe_by_luck(len(variants), yrs), 2)}
    # 年ごとの成績（持ちっぱなし と SMA200）
    yearly = {}
    for nm, s in (("持ちっぱなし", bench["equity"]), ("SMA200 買い/売り", fx.simulate_fx(df, base_pos, cost, START)["equity"])):
        y = s.resample("YE").last().pct_change().dropna()
        yearly[nm] = {str(k.year): round(float(v) * 100, 1) for k, v in y.items()}
    res["yearly"] = yearly

    (out_dir / "fx_results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"# 保存: {out_dir / 'fx_results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
