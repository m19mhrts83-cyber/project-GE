"""中期の「大きな下げで買う」を、毎月の積立と同じ物差しで比べる道具。

考え方:
- どの持ち方も、毎月の最初の営業日に同じ額（1 単位）を口座に入れる。
  - 積立: 入れたらすぐ買って持ち続ける。
  - 下げ待ち: 現金でためておき、値段が直近の高値から決めた割合まで下げた時だけ、ためた分を全部買う。
- 待っている間の現金には短期金利を付ける（預金より高めの置き方＝待つ側に甘い）。
- 売った時の利益には税（既定 20.315%）。損は後の利益と相殺する（期限を付けない＝待つ側に甘い）。
- 最後は全部売って税を払った後の額で比べる（積立も同じ）。

先読みを避ける決まり: サインは t 日の終値まで。約定は翌営業日の終値（合成した系列は始値が無いため）。
お金も DB も動かさない。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

TAX_RATE = 0.20315  # 上場株式等の譲渡益（所得税・復興特別所得税・住民税）


@dataclass
class DipConfig:
    threshold: float | None = 0.20  # 高値からの下げ幅。None = 待たずに毎月買う（積立）
    exit: str = "never"  # never=売らない / recover=買った時の高値に戻ったら全部売る / hold=買ってから hold_days 後に売る
    hold_days: int | None = None
    high_window: int = 252  # 「直近の高値」を見る営業日数
    cost: float = 0.001  # 片道のコスト（手数料＋気配の差＋滑り）の割合
    tax: float = TAX_RATE  # 0 にすると NISA の中の扱い
    monthly: float = 1.0


def drawdown_from_high(px: pd.Series, window: int = 252, min_periods: int = 60) -> tuple[pd.Series, pd.Series]:
    high = px.rolling(window, min_periods=min_periods).max()
    return px / high - 1, high


def month_start_flags(index: pd.DatetimeIndex) -> np.ndarray:
    m = pd.Series(index.year * 12 + index.month, index=index)
    return (m != m.shift(1)).to_numpy()


def cash_growth_factors(index: pd.DatetimeIndex, rate_pct: pd.Series | None) -> np.ndarray:
    """日ごとの現金の増え方（前の営業日 → その日）。rate_pct は年率 %。"""
    if rate_pct is None:
        return np.ones(len(index))
    r = rate_pct.reindex(index.union(rate_pct.index)).ffill().reindex(index).fillna(0.0).clip(lower=0.0).to_numpy(float) / 100.0
    days = np.r_[0.0, np.diff(index.values).astype("timedelta64[D]").astype(float)]
    prev = np.r_[r[0], r[:-1]]
    return 1.0 + prev * days / 365.0


def irr_annual(dates: list[pd.Timestamp], flows: list[float]) -> float:
    """お金の出し入れの時期を考えた年率（内部収益率）。flows は入金がマイナス、最後の受け取りがプラス。"""
    t0 = dates[0]
    yrs = np.array([(d - t0).days / 365.25 for d in dates])
    f = np.array(flows, float)

    def npv(rate: float) -> float:
        return float(np.sum(f / (1.0 + rate) ** yrs))

    lo, hi = -0.95, 1.0
    if npv(lo) * npv(hi) > 0:
        return float("nan")
    for _ in range(80):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def simulate_dip(tr: pd.Series, px: pd.Series, cfg: DipConfig, cash_rate_pct: pd.Series | None = None, start: str | None = None, end: str | None = None) -> dict:
    """tr: 配当込みの値（売買と評価に使う）。px: サインを見る値（配当なしの値段）。"""
    dd_all, high_all = drawdown_from_high(px, cfg.high_window)
    tr = tr.loc[start:end].dropna()
    idx = tr.index
    v = tr.to_numpy(float)
    p = px.reindex(idx).ffill().to_numpy(float)
    dd = dd_all.reindex(idx).to_numpy(float)
    high = high_all.reindex(idx).to_numpy(float)
    ms = month_start_flags(idx)
    cg = cash_growth_factors(idx, cash_rate_pct)
    n = len(idx)

    cash = 0.0
    lots: list[list[float]] = []  # [口数, 取得に払った額, 買った日の番号]
    loss_pool = 0.0
    target_high = 0.0
    pend_buy = False
    pend_sell_all = False
    wealth = np.zeros(n)
    flow = np.zeros(n)
    cash_w = np.zeros(n)
    contributed = 0.0
    tax_paid = cost_paid = 0.0
    n_buy = n_sell = 0
    buy_dates: list[pd.Timestamp] = []

    def sell(lot_idx: list[int], i: int) -> None:
        nonlocal cash, loss_pool, tax_paid, cost_paid, n_sell
        for k in sorted(lot_idx, reverse=True):
            units, basis, _ = lots.pop(k)
            gross = units * v[i]
            proceeds = gross * (1 - cfg.cost)
            cost_paid += gross * cfg.cost
            gain = proceeds - basis
            if gain > 0:
                used = min(loss_pool, gain)
                loss_pool -= used
                t = (gain - used) * cfg.tax
                tax_paid += t
                cash += proceeds - t
            else:
                loss_pool += -gain
                cash += proceeds
            n_sell += 1

    for i in range(n):
        cash *= cg[i]
        if ms[i]:
            cash += cfg.monthly
            contributed += cfg.monthly
            flow[i] = cfg.monthly
        # --- 前の日のサインをこの日の終値で約定（売りが先） ---
        if pend_sell_all and lots:
            sell(list(range(len(lots))), i)
            target_high = 0.0
        pend_sell_all = False
        if cfg.exit == "hold" and cfg.hold_days and lots:
            due = [k for k, lot in enumerate(lots) if i - lot[2] >= cfg.hold_days]
            if due:
                sell(due, i)
        if pend_buy and cash > 1e-12:
            units = cash * (1 - cfg.cost) / v[i]
            cost_paid += cash * cfg.cost
            lots.append([units, cash, i])
            cash = 0.0
            n_buy += 1
            buy_dates.append(idx[i])
        pend_buy = False
        held = sum(lot[0] for lot in lots) * v[i]
        wealth[i] = cash + held
        cash_w[i] = cash / wealth[i] if wealth[i] > 0 else 1.0
        # --- この日の終値でサイン ---
        in_dip = cfg.threshold is None or (not np.isnan(dd[i]) and dd[i] <= -cfg.threshold)
        if in_dip and cash > 1e-12:
            pend_buy = True
            if cfg.threshold is not None and not np.isnan(high[i]):
                target_high = max(target_high, high[i])
        if cfg.exit == "recover" and lots and target_high > 0 and p[i] >= target_high:
            pend_sell_all = True
            pend_buy = False

    # --- 最後に全部売った時の額（税の後） ---
    final_pre = wealth[-1]
    held_gross = sum(lot[0] for lot in lots) * v[-1]
    basis = sum(lot[1] for lot in lots)
    proceeds = held_gross * (1 - cfg.cost)
    gain = proceeds - basis - loss_pool
    final_after = cash + proceeds - max(0.0, gain) * cfg.tax

    # 入れた額の影響を除いた値動き（時間で重みを付けた成績）と、その最大の下げ
    prev = np.r_[0.0, wealth[:-1]]
    r = np.where(prev > 1e-9, (wealth - flow) / np.where(prev > 1e-9, prev, 1.0) - 1.0, 0.0)
    unit = np.cumprod(1.0 + r)
    max_dd = float((unit / np.maximum.accumulate(unit) - 1).min())
    contrib_cum = np.cumsum(flow)
    under = wealth / np.where(contrib_cum > 0, contrib_cum, np.nan) - 1
    dates = [d for d, f in zip(idx, flow) if f > 0] + [idx[-1]]
    flows = [-f for f in flow if f > 0] + [final_after]
    gaps = np.diff([d.value for d in buy_dates]) / 1e9 / 86400 / 365.25 if len(buy_dates) > 1 else np.array([])
    return {
        "from": str(idx[0].date()),
        "to": str(idx[-1].date()),
        "years": round((idx[-1] - idx[0]).days / 365.25, 1),
        "contributed": round(contributed, 1),
        "final_after_tax_multiple": round(final_after / contributed, 3),
        "final_pre_tax_multiple": round(final_pre / contributed, 3),
        "irr_pct": round(irr_annual(dates, flows) * 100, 2),
        "max_dd_pct": round(max_dd * 100, 1),
        "worst_vs_contributed_pct": round(float(np.nanmin(under[12:])) * 100, 1) if n > 12 else None,
        "cash_avg_pct": round(float(cash_w.mean()) * 100, 1),
        "n_buys": n_buy,
        "n_sells": n_sell,
        "longest_wait_between_buys_years": round(float(gaps.max()), 1) if len(gaps) else None,
        "first_buy": str(buy_dates[0].date()) if buy_dates else None,
        "tax_paid": round(tax_paid, 2),
        "cost_paid": round(cost_paid, 2),
        "wealth": pd.Series(wealth, index=idx),
    }


def dip_episodes(tr: pd.Series, px: pd.Series, threshold: float, window: int = 252, rearm: float = -0.05) -> pd.DataFrame:
    """高値から threshold 以上下げた「場面」の一覧。高値の 5% 以内に戻るまで次の場面は数えない。"""
    dd, high = drawdown_from_high(px, window)
    idx = px.index
    d = dd.to_numpy(float)
    p = px.to_numpy(float)
    t = tr.reindex(idx).ffill().to_numpy(float)
    rows = []
    armed = True
    i = 0
    n = len(idx)
    while i < n:
        if np.isnan(d[i]):
            i += 1
            continue
        if armed and d[i] <= -threshold:
            ref_high = float(high.iloc[i])
            j = i
            while j < n - 1 and not (d[j] >= rearm):
                j += 1
            seg = p[i : j + 1]
            k = int(np.argmin(seg))
            rec = None
            for m in range(i, n):
                if p[m] >= ref_high:
                    rec = m
                    break
            row = {
                "trigger": idx[i],
                "ref_high": ref_high,
                "further_fall_pct": round((seg[k] / p[i] - 1) * 100, 1),
                "days_to_bottom": int((idx[i + k] - idx[i]).days),
                "years_to_recover_high": round((idx[rec] - idx[i]).days / 365.25, 1) if rec is not None else None,
                "still_below_high": rec is None,
            }
            for label, h in (("1y", 252), ("3y", 756), ("5y", 1260)):
                if i + 1 + h < n:
                    row[f"ret_{label}_pct"] = round((t[i + 1 + h] / t[i + 1] - 1) * 100, 1)
            rows.append(row)
            armed = bool(d[j] >= rearm)
            i = j
        elif not armed and d[i] >= rearm:
            armed = True
        i += 1
    return pd.DataFrame(rows)


def episode_summary(tr: pd.Series, px: pd.Series, threshold: float, window: int = 252) -> dict:
    ep = dip_episodes(tr, px, threshold, window)
    idx = px.dropna().index
    span = (idx[-1] - idx[0]).days / 365.25
    out: dict = {"n_episodes": int(len(ep)), "span_years": round(span, 1)}
    if not len(ep):
        out["longest_wait_years"] = round(span, 1)
        return out
    marks = [idx[0]] + list(ep["trigger"]) + [idx[-1]]
    gaps = [(b - a).days / 365.25 for a, b in zip(marks[:-1], marks[1:])]
    out["longest_wait_years"] = round(max(gaps), 1)
    out["avg_years_between"] = round(span / len(ep), 1)
    out["further_fall_median_pct"] = round(float(ep["further_fall_pct"].median()), 1)
    out["further_fall_worst_pct"] = round(float(ep["further_fall_pct"].min()), 1)
    rec = ep["years_to_recover_high"].dropna()
    out["years_to_recover_median"] = round(float(rec.median()), 1) if len(rec) else None
    out["years_to_recover_longest"] = round(float(rec.max()), 1) if len(rec) else None
    out["still_below_high_now"] = int(ep["still_below_high"].sum())
    t = tr.reindex(px.index).ffill()
    for label, h in (("1y", 252), ("3y", 756)):
        col = f"ret_{label}_pct"
        if col in ep:
            x = ep[col].dropna()
            allr = (t.shift(-h) / t - 1).dropna() * 100
            out[label] = {
                "n": int(len(x)),
                "median_pct": round(float(x.median()), 1) if len(x) else None,
                "lost_money_pct": round(float((x < 0).mean()) * 100, 0) if len(x) else None,
                "any_day_median_pct": round(float(allr.median()), 1),
                "any_day_lost_money_pct": round(float((allr < 0).mean()) * 100, 0),
            }
    out["episodes"] = [
        {
            "trigger": str(r.trigger.date()),
            "further_fall_pct": r.further_fall_pct,
            "years_to_recover_high": None if pd.isna(r.years_to_recover_high) else r.years_to_recover_high,
            "ret_1y_pct": None if pd.isna(getattr(r, "ret_1y_pct", np.nan)) else r.ret_1y_pct,
            "ret_3y_pct": None if pd.isna(getattr(r, "ret_3y_pct", np.nan)) else r.ret_3y_pct,
        }
        for r in ep.itertuples()
    ]
    return out


def lump_wait(tr: pd.Series, px: pd.Series, threshold: float, horizon_years: int, cash_rate_pct: pd.Series | None = None, window: int = 252) -> dict:
    """まとまった資金を「すぐ買う」と「下げを待って買う」で、開始月を 1 か月ずつずらして比べる。"""
    dd, _ = drawdown_from_high(px, window)
    idx = tr.dropna().index
    v = tr.reindex(idx).to_numpy(float)
    d = dd.reindex(idx).to_numpy(float)
    cg = np.cumprod(cash_growth_factors(idx, cash_rate_pct))
    hit = np.where(~np.isnan(d) & (d <= -threshold))[0]
    h = int(252 * horizon_years)
    starts = np.where(month_start_flags(idx))[0]
    ratio, waits = [], []
    in_dip_at_start = never = 0
    for s in starts:
        if s + 1 + h >= len(idx) or np.isnan(d[s]):
            continue
        a = v[s + 1 + h] / v[s + 1]
        k = hit[np.searchsorted(hit, s)] if np.searchsorted(hit, s) < len(hit) else None
        if k is not None and k == s:
            in_dip_at_start += 1
            continue  # 始めた時にもう下げの中 = 2つは同じ動きになる
        if k is None or k + 1 >= s + 1 + h:
            b = cg[s + 1 + h] / cg[s]
            never += 1
        else:
            b = cg[k + 1] / cg[s] * v[s + 1 + h] / v[k + 1]
            waits.append((idx[k] - idx[s]).days / 365.25)
        ratio.append(b / a)
    r = np.array(ratio)
    if not len(r):
        return {"n_starts": 0}
    return {
        "n_starts": int(len(r)),
        "skipped_already_in_dip": int(in_dip_at_start),
        "wait_won_pct": round(float((r > 1).mean()) * 100, 0),
        "median_wait_vs_now_pct": round(float(np.median(r) - 1) * 100, 1),
        "worst_wait_vs_now_pct": round(float(r.min() - 1) * 100, 1),
        "best_wait_vs_now_pct": round(float(r.max() - 1) * 100, 1),
        "never_triggered_pct": round(never / len(r) * 100, 0),
        "median_wait_years": round(float(np.median(waits)), 1) if waits else None,
        "longest_wait_years": round(float(max(waits)), 1) if waits else None,
    }


# ---------- 銘柄の束（観察リスト）で同じ事をする ----------

def simulate_basket(close: pd.DataFrame, buy_mask: pd.DataFrame, cost: float = 0.001, tax: float = TAX_RATE, cash_rate_pct: pd.Series | None = None, start: str | None = None, monthly: float = 1.0) -> dict:
    """毎月 1 単位を入れ、buy_mask が真の銘柄がある日に、ためた現金を真の銘柄へ均等に買う。売らない。

    buy_mask は t 日の終値までの情報で作る。約定は翌営業日の終値。
    """
    c = close.loc[start:]
    idx = c.index
    v = c.to_numpy(float)
    vm = c.ffill().to_numpy(float)
    mask = buy_mask.reindex(index=idx, columns=c.columns).fillna(False).to_numpy(bool)
    ms = month_start_flags(idx)
    cg = cash_growth_factors(idx, cash_rate_pct)
    n, k = v.shape
    units = np.zeros(k)
    basis = 0.0
    cash = 0.0
    contributed = 0.0
    wealth = np.zeros(n)
    flow = np.zeros(n)
    cash_w = np.zeros(n)
    pend: np.ndarray | None = None
    n_buy_days = 0
    buy_days: list[pd.Timestamp] = []
    for i in range(n):
        cash *= cg[i]
        if ms[i]:
            cash += monthly
            contributed += monthly
            flow[i] = monthly
        if pend is not None and cash > 1e-12:
            ok = pend & ~np.isnan(v[i])
            if ok.any():
                each = cash / ok.sum()
                units[ok] += each * (1 - cost) / v[i, ok]
                basis += cash
                cash = 0.0
                n_buy_days += 1
                buy_days.append(idx[i])
        pend = None
        wealth[i] = cash + float(np.nansum(units * vm[i]))
        cash_w[i] = cash / wealth[i] if wealth[i] > 0 else 1.0
        if cash > 1e-12 and mask[i].any():
            pend = mask[i].copy()
    held = float(np.nansum(units * vm[-1]))
    proceeds = held * (1 - cost)
    final_after = cash + proceeds - max(0.0, proceeds - basis) * tax
    prev = np.r_[0.0, wealth[:-1]]
    r = np.where(prev > 1e-9, (wealth - flow) / np.where(prev > 1e-9, prev, 1.0) - 1.0, 0.0)
    unit = np.cumprod(1.0 + r)
    dates = [d for d, f in zip(idx, flow) if f > 0] + [idx[-1]]
    flows = [-f for f in flow if f > 0] + [final_after]
    gaps = np.diff([d.value for d in buy_days]) / 1e9 / 86400 / 365.25 if len(buy_days) > 1 else np.array([])
    return {
        "from": str(idx[0].date()),
        "to": str(idx[-1].date()),
        "contributed": round(contributed, 1),
        "final_after_tax_multiple": round(final_after / contributed, 3),
        "irr_pct": round(irr_annual(dates, flows) * 100, 2),
        "max_dd_pct": round(float((unit / np.maximum.accumulate(unit) - 1).min()) * 100, 1),
        "cash_avg_pct": round(float(cash_w.mean()) * 100, 1),
        "n_buy_days": n_buy_days,
        "longest_wait_between_buys_years": round(float(gaps.max()), 1) if len(gaps) else None,
        "n_names_held": int((units > 0).sum()),
        "wealth": pd.Series(wealth, index=idx),
    }
