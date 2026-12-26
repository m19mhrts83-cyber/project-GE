"""成績表の物差し。"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

TRADING_DAYS = 245  # 東証のおよその営業日数


def equity_metrics(eq: pd.Series, periods_per_year: int = TRADING_DAYS) -> dict:
    eq = eq.dropna()
    if len(eq) < 3:
        return {}
    rets = eq.pct_change().dropna()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    if eq.iloc[-1] <= 0 or eq.iloc[0] <= 0:
        cagr = -1.0  # 資金が尽きた
    else:
        cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1 if years > 0 else float("nan")
    vol = rets.std() * math.sqrt(periods_per_year)
    sharpe = rets.mean() / rets.std() * math.sqrt(periods_per_year) if rets.std() > 0 else 0.0
    peak = eq.cummax()
    dd = (eq / peak - 1).min()
    return {
        "cagr_pct": round(cagr * 100, 2),
        "vol_pct": round(vol * 100, 2),
        "sharpe": round(sharpe, 2),
        "max_dd_pct": round(dd * 100, 2),
        "total_return_pct": round((eq.iloc[-1] / eq.iloc[0] - 1) * 100, 1),
        "years": round(years, 2),
    }


def trade_metrics(trades: pd.DataFrame, years: float) -> dict:
    if trades is None or len(trades) == 0:
        return {"round_trips": 0, "win_rate_pct": None, "payoff": None, "trades_per_year": 0.0, "avg_days": None}
    wins = trades[trades["pnl"] > 0]
    losses = trades[trades["pnl"] <= 0]
    avg_win = wins["ret"].mean() if len(wins) else 0.0
    avg_loss = losses["ret"].mean() if len(losses) else 0.0
    payoff = abs(avg_win / avg_loss) if avg_loss else None
    return {
        "round_trips": int(len(trades)),
        "win_rate_pct": round(100 * len(wins) / len(trades), 1),
        "payoff": round(payoff, 2) if payoff is not None else None,
        "avg_win_pct": round(avg_win * 100, 2),
        "avg_loss_pct": round(avg_loss * 100, 2),
        "trades_per_year": round(len(trades) / years, 1) if years > 0 else None,
        "avg_days": round(float(trades["days"].mean()), 1),
    }


def slice_trades(trades: pd.DataFrame, start: str | None, end: str | None) -> pd.DataFrame:
    if trades is None or len(trades) == 0:
        return trades
    t = trades
    if start:
        t = t[t["exit_date"] >= pd.Timestamp(start)]
    if end:
        t = t[t["exit_date"] <= pd.Timestamp(end)]
    return t


def excess_stats(eq: pd.Series, bench: pd.Series, periods_per_year: int = TRADING_DAYS) -> dict:
    """基準（持ちっぱなし）との差。t 値は日次の差の平均が 0 と区別できるかの目安。"""
    a = eq.pct_change()
    b = bench.reindex(eq.index).pct_change()
    d = (a - b).dropna()
    if len(d) < 30 or d.std() == 0:
        return {}
    ir = d.mean() / d.std() * math.sqrt(periods_per_year)
    t = d.mean() / (d.std() / math.sqrt(len(d)))
    return {"info_ratio": round(ir, 2), "excess_t": round(t, 2)}


def cost_drag(net_eq: pd.Series, gross_eq: pd.Series) -> dict:
    """コスト負け率 = コストで消えた分 ÷ コスト前の利益。コスト前が赤字なら None。"""
    # 期間の初めで 2 本を同じ額にそろえる（途中の期間を切り出した時、それより前のコストを持ち込まないため）
    gross_eq = gross_eq / gross_eq.iloc[0]
    net_eq = net_eq / net_eq.iloc[0]
    g0, g1 = gross_eq.iloc[0], gross_eq.iloc[-1]
    n1 = net_eq.iloc[-1]
    gross_profit = g1 - g0
    lost = g1 - n1
    years = (net_eq.index[-1] - net_eq.index[0]).days / 365.25
    if g1 <= 0 or n1 <= 0:
        return {"cost_eaten_pct_of_gross_profit": None, "cagr_gross_pct": None, "cost_drag_pct_per_year": None}
    g_cagr = (g1 / g0) ** (1 / years) - 1
    n_cagr = (n1 / net_eq.iloc[0]) ** (1 / years) - 1
    return {
        "cost_eaten_pct_of_gross_profit": round(100 * lost / gross_profit, 1) if gross_profit > 0 else None,
        "cagr_gross_pct": round(g_cagr * 100, 2),
        "cost_drag_pct_per_year": round((g_cagr - n_cagr) * 100, 2),
    }


def expected_max_sharpe_by_luck(n_trials: int, years: float) -> float:
    """本当の実力が 0 の案を n 個試した時、一番良く見える案の年率シャープの目安。

    Bailey & López de Prado の「試した数だけ良く見える」話の一番簡単な近似（√(2 ln N) / √年数）。
    """
    if n_trials < 2 or years <= 0:
        return 0.0
    return math.sqrt(2 * math.log(n_trials)) / math.sqrt(years)


def walk_forward_select(returns: dict[str, pd.Series], train_years: int = 5, first_test_year: int | None = None) -> tuple[pd.Series, list[dict]]:
    """毎年の初めに、直前 train_years 年のシャープが一番良い案を選び、その年はその案の成績を使う。"""
    df = pd.DataFrame(returns).dropna(how="all")
    years = sorted(set(df.index.year))
    out = []
    picks: list[dict] = []
    for y in years:
        if first_test_year and y < first_test_year:
            continue
        train = df[(df.index.year >= y - train_years) & (df.index.year < y)]
        if len(set(train.index.year)) < train_years:
            continue
        sd = train.std().replace(0, np.nan)
        sh = (train.mean() / sd * math.sqrt(TRADING_DAYS)).dropna()
        if sh.empty:
            continue
        best = sh.idxmax()
        test = df.loc[df.index.year == y, best]
        out.append(test)
        test_sh = test.mean() / test.std() * math.sqrt(TRADING_DAYS) if test.std() > 0 else 0.0
        picks.append({"year": y, "pick": best, "train_sharpe": round(float(sh[best]), 2), "test_sharpe": round(float(test_sh), 2)})
    if not out:
        return pd.Series(dtype=float), picks
    r = pd.concat(out)
    return r, picks


def returns_to_equity(r: pd.Series, start_value: float = 1.0) -> pd.Series:
    return start_value * (1 + r.fillna(0)).cumprod()
