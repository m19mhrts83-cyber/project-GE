"""「手数料が最も安い所なら結果が変わるか」を確かめる。

  python -m stock_fx_backtest.run_cheapest --out ~/.jarvis_reports/stock_midterm_plan_20261213

日本株（15 案）:
- 元の条件: 立花 e支店 個別コース・滑り 5bps
- 手数料 0 円: 国内株の売買手数料が 0 円の証券会社の条件。気配の差・滑り（片道 5bps）は残す
- 上限: 手数料 0 円・滑り 0（現実には無い。これで負けるなら費用のせいではない）
- 少額（仮の元手を 1/10）: 個別コース／e支店 定額コース（1日12万円まで無料）／手数料 0 円
- 税: 売って出た利益に毎年 20.315%（損は 3 年繰り越し）。持ちっぱなしは最後に 1 回だけ。
FX（10 案＋月末版）: 元の条件／滑り 0／費用 0。
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from . import events as ev  # noqa: F401  （FX の発表日は使わないが、読み込みの形をそろえる）
from . import fx, rules
from .costs import eshiten_teigaku, no_commission
from .data import load_panel
from .metrics import equity_metrics, excess_stats, expected_max_sharpe_by_luck, returns_to_equity, walk_forward_select
from .midterm import TAX_RATE
from .run_stock import LEARN_END, SPLIT, START, build_variants, run_one
from .sim import SimConfig, SimResult, simulate
from .universe import BENCH_TOPIX, ETFS, LARGE_CAPS


def after_tax_cagr(res: SimResult, capital: float, tax: float = TAX_RATE, carry_years: int = 3) -> float:
    """売って出た利益に毎年税を払った時の年率（近似）。

    年ごとの実現損益（往復の記録）から税を出し、その年の末の資産に対する割合だけ、それ以後の資産を縮める。
    最後に残っている含み益にも税をかける（持ちっぱなしと同じ扱いにするため）。
    """
    eq = res.equity
    years = sorted(set(eq.index.year))
    realized = res.trades.groupby(res.trades["exit_date"].dt.year)["pnl"].sum() if len(res.trades) else pd.Series(dtype=float)
    losses: list[list[float]] = []  # [年, 残っている損]
    factor = 1.0
    for y in years[:-1]:  # 最後の年の分は、下の「最後に全部売る」でまとめて課税する
        g = float(realized.get(y, 0.0))
        losses = [l for l in losses if y - l[0] <= carry_years and l[1] > 0]
        if g < 0:
            losses.append([y, -g])
            continue
        for l in losses:
            use = min(l[1], g)
            l[1] -= use
            g -= use
        if g > 0:
            e = float(eq[eq.index.year == y].iloc[-1])
            if e > 0:
                factor *= max(0.0, 1.0 - g * tax / e)
    end = float(eq.iloc[-1])
    settled = sum(float(realized.get(y, 0.0)) for y in years[:-1])  # もう税の計算を済ませた損益
    remain = (end - capital) - settled  # 最後の年の実現損益 ＋ 残っている含み損益
    carry = sum(l[1] for l in losses if years[-1] - l[0] <= carry_years and l[1] > 0)
    final_tax = max(0.0, remain - carry) * tax
    after = (end - final_tax) * factor
    yrs = (eq.index[-1] - eq.index[0]).days / 365.25
    return round(((after / capital) ** (1 / yrs) - 1) * 100, 2) if after > 0 else -100.0


def block_bootstrap_p(diff: pd.Series, block: int = 21, n: int = 2000, seed: int = 470) -> float:
    """日ごとの差の平均が 0 以下になる割合（21 営業日のかたまりで並べ替え。自己相関をある程度残す）。小さいほど「運ではなさそう」。"""
    x = diff.dropna().to_numpy(float)
    if len(x) < block * 4:
        return float("nan")
    rng = np.random.default_rng(seed)
    k = int(np.ceil(len(x) / block))
    starts = rng.integers(0, len(x) - block + 1, size=(n, k))
    means = np.array([np.concatenate([x[s : s + block] for s in row])[: len(x)].mean() for row in starts])
    return round(float((means <= 0).mean()), 3)


def stock_part(refresh: bool, capital: float) -> dict:
    panel = load_panel(ETFS + LARGE_CAPS, refresh=refresh, etfs=set(ETFS))
    stocks = [s for s in LARGE_CAPS if s in panel["close"].columns]
    close = panel["close"]
    variants = build_variants(close, stocks)
    scen = {
        "元の条件（e支店 個別・滑り5bps）": dict(),
        "手数料0円（滑り5bpsは残す）": dict(commission=no_commission),
        "上限（手数料0円・滑り0）": dict(commission=no_commission, slippage_bps=0.0),
        "少額・e支店 個別": dict(capital=capital / 10),
        "少額・e支店 定額（1日12万円まで無料）": dict(capital=capital / 10, daily_commission=eshiten_teigaku),
        "少額・手数料0円": dict(capital=capital / 10, commission=no_commission),
    }
    base = SimConfig(capital=capital)
    out: dict = {"cleaning": panel["cleaning"], "scenarios": list(scen), "variants": {}, "bench": {}}

    def hold(cols, n, **over):
        e, x, s = rules.always_hold(close[cols])
        return simulate(panel["open"][cols], close[cols], e, x, s, replace(base, n_slots=n, **over), START)

    bench = {k: hold([BENCH_TOPIX], 1, **o) for k, o in scen.items()}
    ew = {k: hold(stocks, len(stocks), **o) for k, o in scen.items()}
    for k, o in scen.items():
        cap = o.get("capital", capital)
        out["bench"][k] = {
            "topix_cagr_pct": equity_metrics(bench[k].equity)["cagr_pct"],
            "topix_valid_cagr_pct": equity_metrics(bench[k].equity.loc[SPLIT:])["cagr_pct"],
            "topix_after_tax_cagr_pct": after_tax_cagr(bench[k], cap),
            "ew_cagr_pct": equity_metrics(ew[k].equity)["cagr_pct"],
            "ew_valid_cagr_pct": equity_metrics(ew[k].equity.loc[SPLIT:])["cagr_pct"],
            "ew_after_tax_cagr_pct": after_tax_cagr(ew[k], cap),
        }
    rets0: dict[str, pd.Series] = {}
    for key, spec in variants.items():
        row: dict = {"rule": spec["rule"], "name": spec["name"], "canon": spec["canon"]}
        for k, o in scen.items():
            cap = o.get("capital", capital)
            r = run_one(panel, spec, base, **o)
            b, e = bench[k].equity, ew[k].equity
            m = {}
            for label, a, z in (("full", None, None), ("learn", None, LEARN_END), ("valid", SPLIT, None)):
                em = equity_metrics(r.equity.loc[a:z])
                m[label] = {
                    "cagr_pct": em["cagr_pct"],
                    "max_dd_pct": em["max_dd_pct"],
                    "vs_topix_pt": round(em["cagr_pct"] - equity_metrics(b.loc[a:z])["cagr_pct"], 2),
                    "vs_ew_pt": round(em["cagr_pct"] - equity_metrics(e.loc[a:z])["cagr_pct"], 2),
                    "vs_topix_t": excess_stats(r.equity.loc[a:z], b.loc[a:z]).get("excess_t"),
                    "vs_ew_t": excess_stats(r.equity.loc[a:z], e.loc[a:z]).get("excess_t"),
                }
            m["after_tax_cagr_pct"] = after_tax_cagr(r, cap)
            m["after_tax_vs_topix_pt"] = round(m["after_tax_cagr_pct"] - out["bench"][k]["topix_after_tax_cagr_pct"], 2)
            m["orders_per_year"] = round(r.n_orders / equity_metrics(r.equity)["years"], 1)
            if k.startswith("手数料0円"):
                d_t = (r.equity.pct_change() - b.pct_change()).dropna()
                d_e = (r.equity.pct_change() - e.pct_change()).dropna()
                m["boot_p_vs_topix"] = {"full": block_bootstrap_p(d_t), "learn": block_bootstrap_p(d_t.loc[:LEARN_END]), "valid": block_bootstrap_p(d_t.loc[SPLIT:])}
                m["boot_p_vs_ew"] = {"full": block_bootstrap_p(d_e), "learn": block_bootstrap_p(d_e.loc[:LEARN_END]), "valid": block_bootstrap_p(d_e.loc[SPLIT:])}
                rets0[key] = r.equity.pct_change().fillna(0)
            row[k] = m
        s0, s1 = row["元の条件（e支店 個別・滑り5bps）"], row["手数料0円（滑り5bpsは残す）"]
        row["wins_topix_only_when_free"] = bool(s0["full"]["vs_topix_pt"] <= 0 < s1["full"]["vs_topix_pt"])
        row["wins_topix_after_tax_when_free"] = bool(s1["after_tax_vs_topix_pt"] > 0)
        out["variants"][key] = row
        print(f"# {key}: 元 {s0['full']['cagr_pct']}% → 0円 {s1['full']['cagr_pct']}% （TOPIX比 {s0['full']['vs_topix_pt']:+} → {s1['full']['vs_topix_pt']:+}／税の後 {s1['after_tax_vs_topix_pt']:+}）", flush=True)
    r_wf, picks = walk_forward_select(rets0, 5)
    b_r = bench["手数料0円（滑り5bpsは残す）"].equity.pct_change().fillna(0)
    out["walk_forward_zero_fee"] = {
        "wf": equity_metrics(returns_to_equity(r_wf)),
        "bench_same_period": equity_metrics(returns_to_equity(b_r.reindex(r_wf.index))),
        "avg_train_sharpe": round(sum(p["train_sharpe"] for p in picks) / len(picks), 2),
        "avg_test_sharpe": round(sum(p["test_sharpe"] for p in picks) / len(picks), 2),
        "picks": picks,
    }
    yrs = equity_metrics(bench["元の条件（e支店 個別・滑り5bps）"].equity)["years"]
    out["luck_bar"] = {"n_trials": len(variants), "years": yrs, "expected_max_sharpe_if_no_skill": round(expected_max_sharpe_by_luck(len(variants), yrs), 2)}
    return out


def fx_part(refresh: bool) -> dict:
    from .run_fx import LEARN_END as FL, SPLIT as FS, START as F0

    df, notes = fx.load_usdjpy(refresh=refresh)
    t252 = fx.tsmom(df, 252, False)
    variants = {
        "①SMA|100日 買い/売り": fx.sma_trend(df, 100, True),
        "①SMA|200日 買い/売り*": fx.sma_trend(df, 200, True),
        "①SMA|200日 買い/なし": fx.sma_trend(df, 200, False),
        "②12か月の向き|126日 買い/売り": fx.tsmom(df, 126, True),
        "②12か月の向き|252日 買い/売り*": fx.tsmom(df, 252, True),
        "②12か月の向き|252日 買い/なし": t252,
        "③高値安値ブレイク|20/10": fx.donchian(df, 20, 10),
        "③高値安値ブレイク|55/20*": fx.donchian(df, 55, 20),
        "④金利差だけ|差1%超で買い*": fx.carry_only(df, 1.0),
        "⑤金利差＋流れ|差1%超かつSMA200上*": fx.carry_and_trend(df, 200, 1.0),
        "（別枠）12か月の向き 買い/なし・月末だけ・翌営業日": fx.delay(fx.month_end_only(t252)),
    }
    base = fx.FxCost()
    scen = {
        "元の条件（0.2銭＋滑り片道0.5銭）": base,
        "滑り0（0.2銭だけ）": replace(base, slippage_yen=0.0),
        "上限（売買の費用0）": replace(base, spread_yen=0.0, slippage_yen=0.0),
    }
    out: dict = {"rates": notes.get("rates"), "scenarios": list(scen), "bench": {}, "variants": {}}
    hold = {k: fx.simulate_fx(df, fx.hold_long(df), c, F0)["equity"] for k, c in scen.items()}
    for k in scen:
        out["bench"][k] = {"full": equity_metrics(hold[k], fx.FX_DAYS)["cagr_pct"], "valid": equity_metrics(hold[k].loc[FS:], fx.FX_DAYS)["cagr_pct"]}
    for name, pos in variants.items():
        row = {}
        for k, c in scen.items():
            r = fx.simulate_fx(df, pos, c, F0)
            eq = r["equity"]
            row[k] = {
                "full": equity_metrics(eq, fx.FX_DAYS)["cagr_pct"],
                "learn": equity_metrics(eq.loc[:FL], fx.FX_DAYS)["cagr_pct"],
                "valid": equity_metrics(eq.loc[FS:], fx.FX_DAYS)["cagr_pct"],
                "vs_hold_full_pt": round(equity_metrics(eq, fx.FX_DAYS)["cagr_pct"] - out["bench"][k]["full"], 2),
                "vs_hold_valid_pt": round(equity_metrics(eq.loc[FS:], fx.FX_DAYS)["cagr_pct"] - out["bench"][k]["valid"], 2),
                "cost_sum_pct": round(r["cost_sum"] * 100, 2),
                "changes": r["position_changes"],
            }
        out["variants"][name] = row
        a, z = row["元の条件（0.2銭＋滑り片道0.5銭）"], row["上限（売買の費用0）"]
        print(f"# FX {name}: 元 {a['full']}% → 費用0 {z['full']}% （持ちっぱなし比 {a['vs_hold_full_pt']:+} → {z['vs_hold_full_pt']:+}）", flush=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / ".jarvis_reports" / "stock_midterm_plan_20261213"))
    ap.add_argument("--capital", type=float, default=1_000_000, help="仮の元手（検証用）")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    res = {"stock": stock_part(args.refresh, args.capital), "fx": fx_part(args.refresh)}
    (out_dir / "cheapest_results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"# 保存: {out_dir / 'cheapest_results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
