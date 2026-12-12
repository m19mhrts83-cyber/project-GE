"""売買ルールの候補（株）。数字は本や論文でよく使われる標準の値をそのまま使い、当てはめで選んでいない。

どのルールも「t 日の終値までで判断 → 翌営業日の始値で約定」。返すのは entry / exit / score の表。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def month_end_flags(index: pd.DatetimeIndex) -> pd.Series:
    """その月の最後の営業日だけ True。"""
    s = pd.Series(index.to_period("M"), index=index)
    return s != s.shift(-1)


def rsi(close: pd.DataFrame, n: int) -> pd.DataFrame:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(dn > 0, 100.0).where(up.notna())


def _frame(flags: pd.Series, like: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(np.repeat(flags.to_numpy()[:, None], like.shape[1], axis=1), index=like.index, columns=like.columns)


def always_hold(close: pd.DataFrame):
    """持ちっぱなし（データがある日はいつでも買い、売らない）。"""
    entry = close.notna()
    exit_ = pd.DataFrame(False, index=close.index, columns=close.columns)
    return entry, exit_, None


def etf_trend(close: pd.DataFrame, sma_days: int = 200):
    """① 指数ETFの流れに乗る（Faber の 10か月平均。月末だけ見る）。"""
    me = _frame(month_end_flags(close.index), close)
    sma = close.rolling(sma_days, min_periods=sma_days).mean()
    entry = me & (close > sma)
    exit_ = me & (close < sma)
    return entry, exit_, None


def xs_momentum(close: pd.DataFrame, lookback: int = 252, skip: int = 21, top_n: int = 5):
    """② 強い銘柄に乗る（過去12か月・直近1か月を除く上位。月1回入れ替え。上がっている物だけ）。"""
    me = _frame(month_end_flags(close.index), close)
    mom = close.shift(skip) / close.shift(lookback) - 1
    rank = mom.rank(axis=1, ascending=False)
    in_top = (rank <= top_n) & (mom > 0)
    entry = me & in_top
    exit_ = me & ~in_top
    return entry, exit_, mom


def monthly_reversal(close: pd.DataFrame, lookback: int = 21, bottom_n: int = 5):
    """③ 売られすぎの戻り（月次）。直近1か月で一番下げた物を1か月持つ。"""
    me = _frame(month_end_flags(close.index), close)
    r = close / close.shift(lookback) - 1
    rank = r.rank(axis=1, ascending=True)
    in_bottom = rank <= bottom_n
    entry = me & in_bottom
    exit_ = me & ~in_bottom
    return entry, exit_, -r


def rsi2_pullback(close: pd.DataFrame, rsi_th: float = 10.0, trend_sma: int = 200, exit_sma: int = 5):
    """④ 上げ相場の中の押し目（Connors の RSI(2)）。長い平均より上で、短期に売られたら買い、5日平均を超えたら売る。"""
    r2 = rsi(close, 2)
    trend = close > close.rolling(trend_sma, min_periods=trend_sma).mean()
    entry = trend & (r2 < rsi_th)
    exit_ = close > close.rolling(exit_sma, min_periods=exit_sma).mean()
    return entry, exit_, -r2


def donchian_breakout(close: pd.DataFrame, entry_n: int = 55, exit_n: int = 20):
    """⑤ 高値を抜けたら買う（タートルズ流）。entry_n 日の高値更新で買い、exit_n 日の安値割れで売る。"""
    hi = close.shift(1).rolling(entry_n, min_periods=entry_n).max()
    lo = close.shift(1).rolling(exit_n, min_periods=exit_n).min()
    entry = close > hi
    exit_ = close < lo
    score = close / close.shift(entry_n) - 1
    return entry, exit_, score


def with_market_filter(entry: pd.DataFrame, market_close: pd.Series, sma_days: int = 200) -> pd.DataFrame:
    """指数が長い平均より上の日だけ新しく買う。"""
    ok = (market_close > market_close.rolling(sma_days, min_periods=sma_days).mean()).reindex(entry.index).fillna(False)
    return entry & _frame(ok, entry)
