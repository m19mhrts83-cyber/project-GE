"""日本株の売買ルールを、立花証券 e支店の手数料とスリッページ込みで検証する。

  uv run --with pandas --with numpy --with yfinance python -m scripts.stock_fx_backtest.run_stock --out ~/.jarvis_reports/stock_fx_backtest_20261213

期間の分け方（先に決めた。結果を見て動かしていない）:
- 学習: 2010-01 〜 2017-12 ／ 検証: 2018-01 〜 最新
- ウォークフォワード: 毎年の初めに直前5年で一番良かった案を選び、その年だけ使う
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import pandas as pd

from . import rules
from .costs import eshiten_teigaku, no_commission
from .data import load_panel
from .metrics import (
    cost_drag,
    equity_metrics,
    excess_stats,
    expected_max_sharpe_by_luck,
    returns_to_equity,
    slice_trades,
    trade_metrics,
    walk_forward_select,
)
from .sim import SimConfig, simulate
from .universe import BENCH_N225, BENCH_TOPIX, ETFS, LARGE_CAPS

START = "2010-01-04"
SPLIT = "2018-01-01"
LEARN_END = "2017-12-31"


def build_variants(close: pd.DataFrame, stocks: list[str]) -> dict[str, dict]:
    """ルール → 案（標準の案に canon=True）。数字は標準の値とその前後だけ。"""
    etf = close[[BENCH_TOPIX]]
    st = close[stocks]
    market = close[BENCH_TOPIX]
    v: dict[str, dict] = {}

    def add(rule: str, name: str, sig, cols, n_slots: int, canon: bool = False, **cfg):
        v[f"{rule}|{name}"] = {"rule": rule, "name": name, "sig": sig, "cols": cols, "n_slots": n_slots, "canon": canon, "cfg": cfg}

    for n in (150, 200, 250):
        add("①ETFトレンド", f"SMA{n}", rules.etf_trend(etf, n), [BENCH_TOPIX], 1, canon=(n == 200))
    for lb in (126, 252):
        add("②モメンタム", f"{lb}日-21日 上位5", rules.xs_momentum(st, lb, 21, 5), stocks, 5, canon=(lb == 252))
    add("②モメンタム", "252日-21日 上位10", rules.xs_momentum(st, 252, 21, 10), stocks, 10)
    for lb in (10, 21):
        add("③月次リバーサル", f"{lb}日 下位5", rules.monthly_reversal(st, lb, 5), stocks, 5, canon=(lb == 21))
    e, x, s = rules.monthly_reversal(st, 21, 5)
    add("③月次リバーサル", "21日 下位5＋指数フィルタ", (rules.with_market_filter(e, market), x, s), stocks, 5)
    for th in (5, 10, 15):
        add("④RSI2押し目", f"RSI2<{th}", rules.rsi2_pullback(st, th), stocks, 5, canon=(th == 10), max_hold_days=10)
    for en, ex in ((20, 10), (55, 20), (100, 50)):
        add("⑤高値ブレイク", f"{en}/{ex}", rules.donchian_breakout(st, en, ex), stocks, 5, canon=(en == 55))
    return v


def run_one(panel, spec: dict, base: SimConfig, **over):
    cfg = replace(base, n_slots=spec["n_slots"], **{**spec["cfg"], **over})
    e, x, s = spec["sig"]
    cols = spec["cols"]
    return simulate(panel["open"][cols], panel["close"][cols], e, x, s, cfg, START)


def summarize(res, gross, bench_eq: pd.Series, ew_eq: pd.Series | None) -> dict:
    out = {}
    for label, a, b in (("full", None, None), ("learn", None, LEARN_END), ("valid", SPLIT, None)):
        eq = res.equity.loc[a:b]
        m = equity_metrics(eq)
        m.update(trade_metrics(slice_trades(res.trades, a, b), m.get("years", 0)))
        bm = equity_metrics(bench_eq.loc[a:b])
        m["bench_cagr_pct"] = bm.get("cagr_pct")
        m["vs_bench_cagr_pt"] = round(m["cagr_pct"] - bm["cagr_pct"], 2)
        m.update({f"vs_bench_{k}": val for k, val in excess_stats(eq, bench_eq.loc[a:b]).items()})
        if ew_eq is not None:
            em = equity_metrics(ew_eq.loc[a:b])
            m["vs_ew_cagr_pt"] = round(m["cagr_pct"] - em["cagr_pct"], 2)
            m.update({f"vs_ew_{k}": val for k, val in excess_stats(eq, ew_eq.loc[a:b]).items()})
        m["invested_avg_pct"] = round(float(res.invested.loc[a:b].mean()) * 100, 1)
        if gross is not None:
            m.update(cost_drag(eq, gross.equity.loc[a:b]))
        out[label] = m
    out["orders"] = res.n_orders
    out["commission_paid"] = round(res.commission_paid)
    out["slippage_paid"] = round(res.slippage_paid)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / ".jarvis_reports" / "stock_fx_backtest_20261213"))
    ap.add_argument("--capital", type=float, default=1_000_000, help="仮の元手（検証用）")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    panel = load_panel(ETFS + LARGE_CAPS, refresh=args.refresh, etfs=set(ETFS))
    stocks = [s for s in LARGE_CAPS if s in panel["close"].columns]
    close = panel["close"]
    base = SimConfig(capital=args.capital)
    zero = dict(commission=no_commission, slippage_bps=0.0)

    # --- データの点検 ---
    r = close.pct_change()
    big = r.where(r.abs() > 0.35).stack().dropna()
    data_notes = {
        "symbols": len(close.columns),
        "missing": panel["missing"],
        "first_dates": {s: str(close[s].first_valid_index().date()) for s in close.columns},
        "last_date": str(close.index[-1].date()),
        "abs_return_over_35pct": [(str(d.date()), s, round(float(val), 3)) for (d, s), val in big.items()],
    }

    # --- 基準（持ちっぱなし） ---
    def hold(cols, n_slots, **over):
        e, x, s = rules.always_hold(close[cols])
        return simulate(panel["open"][cols], close[cols], e, x, s, replace(base, n_slots=n_slots, **over), START)

    bench = hold([BENCH_TOPIX], 1)
    bench225 = hold([BENCH_N225], 1)
    ew = hold(stocks, len(stocks))
    results: dict = {
        "meta": {"start": START, "split": SPLIT, "capital": args.capital, "slippage_bps": base.slippage_bps, "commission": "立花証券 e支店 現物 個別手数料コース（電子交付）"},
        "data": data_notes,
        "bench": {
            "TOPIX連動ETF(1306)持ちっぱなし": summarize(bench, None, bench.equity, None),
            "日経225連動ETF(1321)持ちっぱなし": summarize(bench225, None, bench.equity, None),
            f"大型{len(stocks)}銘柄を均等に持ちっぱなし": summarize(ew, None, bench.equity, None),
        },
    }

    # --- ルールの案 ---
    variants = build_variants(close, stocks)
    rets: dict[str, pd.Series] = {}
    rows = {}
    for key, spec in variants.items():
        net = run_one(panel, spec, base)
        gross = run_one(panel, spec, base, **zero)
        rows[key] = {"rule": spec["rule"], "name": spec["name"], "canon": spec["canon"], **summarize(net, gross, bench.equity, ew.equity)}
        rets[key] = net.equity.pct_change().fillna(0)
        print(f"# {key}: CAGR {rows[key]['full']['cagr_pct']}% DD {rows[key]['full']['max_dd_pct']}% (基準 {rows[key]['full']['bench_cagr_pct']}%)", flush=True)
    results["variants"] = rows
    results["n_trials"] = len(variants)

    # --- 感度（標準の案だけ）: 元手・スリッページ・損切り ---
    sens = {}
    for key, spec in variants.items():
        if not spec["canon"]:
            continue
        s: dict = {}
        for label, over in (
            ("元手10万", dict(capital=100_000)),
            ("元手10万＋定額コース", dict(capital=100_000, daily_commission=eshiten_teigaku)),
            ("定額コース", dict(daily_commission=eshiten_teigaku)),
            ("元手300万", dict(capital=3_000_000)),
            ("スリッページ0", dict(slippage_bps=0.0)),
            ("スリッページ15bps", dict(slippage_bps=15.0)),
            ("損切り-8%", dict(stop_pct=0.08)),
        ):
            res = run_one(panel, spec, base, **over)
            m = equity_metrics(res.equity)
            mv = equity_metrics(res.equity.loc[SPLIT:])
            s[label] = {"cagr_pct": m["cagr_pct"], "max_dd_pct": m["max_dd_pct"], "sharpe": m["sharpe"], "valid_cagr_pct": mv["cagr_pct"], "valid_max_dd_pct": mv["max_dd_pct"]}
        sens[key] = s
    results["sensitivity"] = sens

    # --- ウォークフォワード（ルールごとに案を選ぶ／全部の中から選ぶ） ---
    wf = {}
    bench_r = bench.equity.pct_change().fillna(0)
    for rule in sorted({s["rule"] for s in variants.values()}):
        fam = {k: rets[k] for k, s in variants.items() if s["rule"] == rule}
        r_wf, picks = walk_forward_select(fam, 5)
        if r_wf.empty:
            continue
        eq = returns_to_equity(r_wf)
        b = returns_to_equity(bench_r.reindex(r_wf.index))
        canon_key = next(k for k, s in variants.items() if s["rule"] == rule and s["canon"])
        canon_eq = returns_to_equity(rets[canon_key].reindex(r_wf.index))
        wf[rule] = {
            "wf": equity_metrics(eq),
            "canon_same_period": equity_metrics(canon_eq),
            "bench_same_period": equity_metrics(b),
            "picks": picks,
            "avg_train_sharpe": round(sum(p["train_sharpe"] for p in picks) / len(picks), 2),
            "avg_test_sharpe": round(sum(p["test_sharpe"] for p in picks) / len(picks), 2),
        }
    r_all, picks_all = walk_forward_select(rets, 5)
    if not r_all.empty:
        wf["全案から前年までの一番を選ぶ"] = {
            "wf": equity_metrics(returns_to_equity(r_all)),
            "bench_same_period": equity_metrics(returns_to_equity(bench_r.reindex(r_all.index))),
            "picks": picks_all,
            "avg_train_sharpe": round(sum(p["train_sharpe"] for p in picks_all) / len(picks_all), 2),
            "avg_test_sharpe": round(sum(p["test_sharpe"] for p in picks_all) / len(picks_all), 2),
        }
    results["walk_forward"] = wf
    yrs = equity_metrics(bench.equity)["years"]
    results["luck_bar"] = {
        "n_trials": len(variants),
        "years": yrs,
        "expected_max_sharpe_if_no_skill": round(expected_max_sharpe_by_luck(len(variants), yrs), 2),
    }

    # --- 単元（100株）で買えるか。調整前の終値 × 100 ---
    raw = panel["px_close"][stocks].ffill().iloc[-1] * 100
    results["lot_check"] = {
        "as_of": str(panel["px_close"].index[-1].date()),
        "n_stocks": len(stocks),
        "median_lot_cost": round(float(raw.median())),
        "buyable_count_by_budget": {str(b): int((raw <= b).sum()) for b in (20_000, 100_000, 200_000, 500_000, 1_000_000)},
        "etf_1share": {s: round(float(panel["px_close"][s].ffill().iloc[-1])) for s in ETFS},
    }

    (out_dir / "stock_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"# 保存: {out_dir / 'stock_results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
