"""日足の売買シミュレーター（現物・買いだけ・枠の数で資金を割る）。

先読みを避ける決まり:
- サインは t 日の終値までの情報で出す。
- 約定は t+1 営業日の始値（不利な向きにスリッページ）。
- 手数料は 1 注文ごとに料金表から引く（定額コースを選ぶと 1 日の約定代金の合計で引く。この時は往復ごとの損益に手数料を割り振らない）。
お金も DB も動かさない。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from .costs import eshiten_kobetsu


@dataclass
class SimConfig:
    capital: float = 1_000_000.0  # 仮の元手（検証用の数字。実際の資金ではない）
    n_slots: int = 5  # 同時に持つ銘柄の上限。1枠 = 資産 / n_slots
    slippage_bps: float = 5.0  # 片道。始値から不利な向きへ
    commission: Callable[[float], float] = eshiten_kobetsu  # 1注文ごと
    daily_commission: Callable[[float], float] | None = None  # 入れると 1日の合計で計算（定額コース）。1注文ごとは 0 にする
    stop_pct: float | None = None  # 例 0.08 = 取得値から -8% の終値で翌日売り
    max_hold_days: int | None = None  # 営業日


@dataclass
class SimResult:
    equity: pd.Series
    trades: pd.DataFrame  # 1往復ごと
    n_orders: int
    commission_paid: float
    slippage_paid: float
    turnover: float  # 約定代金の合計
    invested: pd.Series = field(default_factory=pd.Series)  # 株に入っている割合


def simulate(
    open_: pd.DataFrame,
    close: pd.DataFrame,
    entry: pd.DataFrame,
    exit_: pd.DataFrame,
    score: pd.DataFrame | None,
    cfg: SimConfig,
    start: str,
    end: str | None = None,
    exit_target: pd.DataFrame | None = None,
    ref_px: pd.DataFrame | None = None,
) -> SimResult:
    """exit_target / ref_px を渡すと「買いのサインが出た日の exit_target の値を覚えておき、
    ref_px の終値がそれ以上になったら翌日売る」を足す（例: 買う前の高値に戻ったら売る）。"""
    cols = list(close.columns)
    idx = close.loc[start:end].index
    o = open_.reindex(index=idx, columns=cols).to_numpy(float)
    c_raw = close.reindex(index=idx, columns=cols).to_numpy(float)
    c_mark = close.reindex(columns=cols).ffill().reindex(idx).to_numpy(float)
    ent = entry.reindex(index=idx, columns=cols).fillna(False).to_numpy(bool)
    ext = exit_.reindex(index=idx, columns=cols).fillna(False).to_numpy(bool)
    if score is None:
        sc = np.zeros_like(c_raw)
    else:
        sc = score.reindex(index=idx, columns=cols).to_numpy(float)
    n_days, n_sym = c_raw.shape
    slip = cfg.slippage_bps / 10_000.0
    use_target = exit_target is not None and ref_px is not None
    if use_target:
        tgt = exit_target.reindex(index=idx, columns=cols).to_numpy(float)
        ref = ref_px.reindex(index=idx, columns=cols).to_numpy(float)
    sig_target = np.full(n_sym, np.nan)  # 買いのサインの日に覚えた目標

    cash = float(cfg.capital)
    shares = np.zeros(n_sym)
    entry_px = np.zeros(n_sym)
    entry_cost = np.zeros(n_sym)  # 買いに払った総額（手数料・スリッページ込み）
    entry_i = np.full(n_sym, -1)
    pend_sell = np.zeros(n_sym, bool)
    pend_buy: list[int] = []  # 優先順

    equity = np.zeros(n_days)
    invested = np.zeros(n_days)
    trades: list[dict] = []
    n_orders = 0
    comm_paid = 0.0
    slip_paid = 0.0
    turnover = 0.0

    per_order = (lambda n: 0.0) if cfg.daily_commission is not None else cfg.commission

    for i in range(n_days):
        day_turnover_before = turnover
        # --- 前日のサインを今日の始値で約定（売りが先） ---
        for j in np.flatnonzero(pend_sell):
            px = o[i, j]
            if np.isnan(px) or shares[j] <= 0:
                continue  # 値が付かない日は持ち越し
            notional = shares[j] * px
            fee = per_order(notional)
            proceeds = notional * (1 - slip) - fee
            cash += proceeds
            n_orders += 1
            comm_paid += fee
            slip_paid += notional * slip
            turnover += notional
            trades.append(
                {
                    "symbol": cols[j],
                    "entry_date": idx[entry_i[j]],
                    "exit_date": idx[i],
                    "entry_px": entry_px[j],
                    "exit_px": px,
                    "pnl": proceeds - entry_cost[j],
                    "ret": proceeds / entry_cost[j] - 1 if entry_cost[j] > 0 else 0.0,
                    "days": i - entry_i[j],
                }
            )
            shares[j] = 0.0
            pend_sell[j] = False
        if pend_buy:
            mkt = np.nansum(shares * np.where(np.isnan(o[i]), c_mark[max(i - 1, 0)], o[i]))
            eq_open = cash + mkt
            still: list[int] = []
            for j in pend_buy:
                px = o[i, j]
                if np.isnan(px):
                    still.append(j)
                    continue
                budget = min(eq_open / cfg.n_slots, cash)
                if budget <= 0:
                    continue
                # 手数料は約定代金の段で決まるので 2 回で収束させる
                notional = budget / (1 + slip)
                fee = per_order(notional)
                notional = max(0.0, (budget - fee) / (1 + slip))
                fee = per_order(notional)
                if notional <= 0:
                    continue
                qty = notional / px
                cost = notional * (1 + slip) + fee
                cash -= cost
                shares[j] = qty
                entry_px[j] = px
                entry_cost[j] = cost
                entry_i[j] = i
                n_orders += 1
                comm_paid += fee
                slip_paid += notional * slip
                turnover += notional
            pend_buy = still

        if cfg.daily_commission is not None and turnover > day_turnover_before:
            fee_day = cfg.daily_commission(turnover - day_turnover_before)
            cash -= fee_day
            comm_paid += fee_day

        # --- 終値で評価 ---
        mkt = float(np.nansum(shares * c_mark[i]))
        equity[i] = cash + mkt
        invested[i] = mkt / equity[i] if equity[i] > 0 else 0.0

        # --- 今日の終値でサイン（明日の始値で約定） ---
        held = shares > 0
        for j in np.flatnonzero(held & ~pend_sell):
            px = c_raw[i, j]
            if np.isnan(px):
                continue
            hit = ext[i, j]
            if cfg.stop_pct is not None and px <= entry_px[j] * (1 - cfg.stop_pct):
                hit = True
            if cfg.max_hold_days is not None and (i - entry_i[j]) >= cfg.max_hold_days:
                hit = True
            if use_target and not np.isnan(sig_target[j]) and not np.isnan(ref[i, j]) and ref[i, j] >= sig_target[j]:
                hit = True
            if hit:
                pend_sell[j] = True
        keep = int((held & ~pend_sell).sum())
        free = cfg.n_slots - keep - len(pend_buy)
        if free > 0:
            cand = [
                j
                for j in np.flatnonzero(ent[i])
                if not held[j] and j not in pend_buy and not np.isnan(c_raw[i, j])
            ]
            # 今日売りサインが出た銘柄を同じ日に買い直さない
            cand = [j for j in cand if not pend_sell[j]]
            cand.sort(key=lambda j: -(sc[i, j] if not np.isnan(sc[i, j]) else -1e18))
            pend_buy.extend(cand[:free])
            if use_target:
                for j in cand[:free]:
                    sig_target[j] = tgt[i, j]

    eq = pd.Series(equity, index=idx, name="equity")
    tr = pd.DataFrame(trades)
    return SimResult(
        equity=eq,
        trades=tr,
        n_orders=n_orders,
        commission_paid=comm_paid,
        slippage_paid=slip_paid,
        turnover=turnover,
        invested=pd.Series(invested, index=idx, name="invested"),
    )
