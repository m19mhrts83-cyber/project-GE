"""USD/JPY の検証（レバレッジ 1 倍・円の口座・スプレッドとスワップ込み）。

決まり:
- 持ち高は t 日の終値で決め、t → t+1 の値動きとスワップを受け取る（FX は 24 時間なので終値近くで約定できる前提）。
- 持ち高を変えた分だけ、スプレッドの半分＋スリッページを払う。
- スワップ = 日米の短期金利の差 − 業者の取り分（買い）／＋取り分（売り）。業者の取り分は仮置き（推測）。

データの傷と修復:
- Yahoo の JPY=X は日付が 1 営業日うしろにずれている（例: 日銀が動いた 2022-12-20 の下げが 12-21 の行に出る）。
  → 1 営業日前へ付け直す。付け直した後の終値は NY の夕方ごろで、その日の日銀・雇用統計・FOMC を含む。
- 2008 年に明らかな誤った値（1日で±5〜17%動いて翌日に戻る）がある → 前後の値でならす。
- 金利: FRED（DFF・日本のコール翌日物）が取れればそれを、取れなければ米 13 週 TB（^IRX）と日銀の政策金利の表で代える。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .costs import FX_SPREAD_YEN_DAY
from .data import fetch_fred, fetch_symbol

FX_DAYS = 260

# 日銀の政策金利（公表された誘導目標のおおよその段。FRED が読めない時の代わり）。2026年は FRED の月次の値から置いた近似。
BOJ_POLICY_STEPS = [
    ("1999-02-12", 0.0), ("2000-08-11", 0.25), ("2001-03-19", 0.0), ("2006-07-14", 0.25), ("2007-02-21", 0.5),
    ("2008-10-31", 0.3), ("2008-12-19", 0.1), ("2010-10-05", 0.05), ("2016-02-16", -0.05), ("2024-03-21", 0.05),
    ("2024-08-01", 0.25), ("2025-01-27", 0.5), ("2025-12-22", 0.75), ("2026-07-01", 1.0), ("2026-10-01", 1.25),
]


def clean_spikes(px: pd.Series, jump: float = 0.03, back: float = 0.015) -> tuple[pd.Series, list[str]]:
    """1日で大きく動いて翌日ほぼ戻る値を、前後の幾何平均に置き換える。"""
    p = px.copy()
    fixed: list[str] = []
    v = p.to_numpy(float).copy()
    for i in range(1, len(v) - 1):
        r1 = v[i] / v[i - 1] - 1
        r2 = v[i + 1] / v[i] - 1
        if abs(r1) > jump and abs((1 + r1) * (1 + r2) - 1) < back:
            v[i] = math.sqrt(v[i - 1] * v[i + 1])
            fixed.append(str(p.index[i].date()))
    return pd.Series(v, index=p.index, name=px.name), fixed


def load_usdjpy(refresh: bool = False) -> tuple[pd.DataFrame, dict]:
    raw = fetch_symbol("JPY=X", start="1996-01-01", refresh=refresh, repair=False)["px_close"].dropna()
    raw = raw[raw.index.dayofweek < 5]
    shifted = pd.Series(raw.to_numpy()[1:], index=raw.index[:-1], name="px")  # 1 営業日前へ付け直し
    px, fixed = clean_spikes(shifted)
    notes: dict = {"spike_fixed": fixed, "from": str(px.index[0].date()), "to": str(px.index[-1].date())}
    try:
        us = fetch_fred("DFF", refresh=refresh)
        jp = fetch_fred("IRSTCI01JPM156N", refresh=refresh)
        notes["rates"] = "FRED: DFF／IRSTCI01JPM156N"
    except Exception as e:  # noqa: BLE001
        irx = fetch_symbol("^IRX", start="1996-01-01", refresh=refresh, repair=False)["px_close"]
        us = irx
        jp = pd.Series({pd.Timestamp(d): v for d, v in BOJ_POLICY_STEPS})
        notes["rates"] = f"代わりの出所: 米13週TB（^IRX）／日銀の政策金利の表（FRED が読めず: {type(e).__name__}）"
    df = pd.DataFrame({"px": px})
    df["r_us"] = us.reindex(df.index.union(us.index)).ffill().reindex(df.index)
    df["r_jp"] = jp.reindex(df.index.union(jp.index)).ffill().reindex(df.index)
    df = df.dropna()
    df["diff"] = df["r_us"] - df["r_jp"]  # 年率 %
    return df, notes


@dataclass
class FxCost:
    spread_yen: float = FX_SPREAD_YEN_DAY  # 往復 1 回分
    slippage_yen: float = 0.005  # 片道 0.5 銭（仮置き）
    swap_markup_pct: float = 0.25  # 業者の取り分（年率 %・片側。仮置き）
    swap_on: bool = True


def simulate_fx(df: pd.DataFrame, pos: pd.Series, cost: FxCost, start: str | None = None, end: str | None = None) -> dict:
    """pos: t 日の終値で決めた持ち高（-1〜+1）。戻り値は資産の推移など。"""
    d = df.loc[start:end]
    p = pos.reindex(d.index).fillna(0.0).to_numpy(float)
    px = d["px"].to_numpy(float)
    diff = d["diff"].to_numpy(float) / 100.0
    days = np.diff(d.index.values).astype("timedelta64[D]").astype(float)
    n = len(d)
    eq = np.ones(n)
    cost_paid = 0.0
    swap_sum = 0.0
    trades = 0
    prev = 0.0
    for i in range(n - 1):
        turn = abs(p[i] - prev)
        c = turn * (cost.spread_yen / 2 + cost.slippage_yen) / px[i]
        if turn > 0:
            trades += 1
        prev = p[i]
        r = p[i] * (px[i + 1] / px[i] - 1)
        sw = 0.0
        if cost.swap_on and p[i] != 0:
            m = cost.swap_markup_pct / 100.0
            rate = (diff[i] - m) if p[i] > 0 else -(diff[i] + m)
            sw = abs(p[i]) * rate * days[i] / 365.0
        eq[i + 1] = eq[i] * (1 + r + sw - c)
        cost_paid += c
        swap_sum += sw
    s = pd.Series(eq, index=d.index, name="equity")
    return {"equity": s, "cost_sum": cost_paid, "swap_sum": swap_sum, "position_changes": trades, "exposure": float(np.mean(np.abs(p)))}


# ---------- ルール（返すのは t 日の終値で決める持ち高） ----------

def hold_long(df: pd.DataFrame) -> pd.Series:
    return pd.Series(1.0, index=df.index)


def sma_trend(df: pd.DataFrame, n: int = 200, short: bool = True) -> pd.Series:
    sma = df["px"].rolling(n, min_periods=n).mean()
    pos = np.where(df["px"] > sma, 1.0, -1.0 if short else 0.0)
    return pd.Series(pos, index=df.index).where(sma.notna(), 0.0)


def tsmom(df: pd.DataFrame, n: int = 252, short: bool = True) -> pd.Series:
    r = df["px"] / df["px"].shift(n) - 1
    pos = np.where(r > 0, 1.0, -1.0 if short else 0.0)
    return pd.Series(pos, index=df.index).where(r.notna(), 0.0)


def donchian(df: pd.DataFrame, entry_n: int = 55, exit_n: int = 20) -> pd.Series:
    px = df["px"]
    hi = px.shift(1).rolling(entry_n).max()
    lo = px.shift(1).rolling(entry_n).min()
    xhi = px.shift(1).rolling(exit_n).max()
    xlo = px.shift(1).rolling(exit_n).min()
    pos = np.zeros(len(px))
    cur = 0.0
    v = px.to_numpy()
    for i in range(len(px)):
        if np.isnan(hi.iloc[i]):
            continue
        if cur == 0:
            if v[i] > hi.iloc[i]:
                cur = 1.0
            elif v[i] < lo.iloc[i]:
                cur = -1.0
        elif cur > 0 and v[i] < xlo.iloc[i]:
            cur = -1.0 if v[i] < lo.iloc[i] else 0.0
        elif cur < 0 and v[i] > xhi.iloc[i]:
            cur = 1.0 if v[i] > hi.iloc[i] else 0.0
        pos[i] = cur
    return pd.Series(pos, index=px.index)


def month_end_only(pos: pd.Series) -> pd.Series:
    """持ち高を決めるのを月の最後の営業日だけにする（それ以外の日は前の月末の持ち高のまま）。"""
    m = pd.Series(pos.index.year * 12 + pos.index.month, index=pos.index)
    is_last = (m != m.shift(-1)).to_numpy()
    out = pos.where(is_last).ffill().fillna(0.0)
    return out


def delay(pos: pd.Series, days: int = 1) -> pd.Series:
    """決めた持ち高を days 営業日あとから使う（終値を見てから、その終値では約定できない前提）。"""
    return pos.shift(days).fillna(0.0)


def carry_only(df: pd.DataFrame, min_diff: float = 1.0) -> pd.Series:
    """金利差が min_diff % を超える間だけドルを買って持つ。"""
    return pd.Series(np.where(df["diff"] > min_diff, 1.0, 0.0), index=df.index)


def carry_and_trend(df: pd.DataFrame, n: int = 200, min_diff: float = 1.0) -> pd.Series:
    """金利差があり、かつ流れも上の時だけ買う。"""
    return carry_only(df, min_diff) * sma_trend(df, n, short=False)


def flat_on_events(pos: pd.Series, event_days: pd.DatetimeIndex) -> pd.Series:
    """発表のある日は持たない（前の日の終値で外し、当日の終値で戻す）。"""
    idx = pos.index
    locs = idx.searchsorted(event_days)
    out = pos.copy()
    for k, ev in zip(locs, event_days):
        if 0 < k < len(idx) and idx[k] == ev:
            out.iloc[k - 1] = 0.0  # t-1 の終値で決める持ち高 = 発表日の値動きを受ける分
    return out


def event_study(df: pd.DataFrame, events: pd.DataFrame) -> dict:
    """発表日の値動きの大きさと、その後の続き方。"""
    r = df["px"].pct_change()
    fwd5 = df["px"].shift(-5) / df["px"] - 1
    out = {}
    all_ev = pd.DatetimeIndex([])
    for kind, g in events.groupby("kind"):
        days = pd.DatetimeIndex(g["date"]).intersection(df.index)
        all_ev = all_ev.union(days)
        x = r.reindex(days).dropna()
        cont = (np.sign(x) * fwd5.reindex(x.index)).dropna()
        out[kind] = {
            "n": int(len(x)),
            "abs_move_pct": round(float(x.abs().mean()) * 100, 3),
            "mean_pct": round(float(x.mean()) * 100, 3),
            "t_mean": round(float(x.mean() / (x.std() / math.sqrt(len(x)))), 2) if len(x) > 2 else None,
            "follow_5d_pct": round(float(cont.mean()) * 100, 3),
            "follow_5d_t": round(float(cont.mean() / (cont.std() / math.sqrt(len(cont)))), 2) if len(cont) > 2 else None,
        }
    scope = r.loc[events["date"].min():]
    normal = scope[~scope.index.isin(all_ev)].dropna()
    out["発表の無い日"] = {"n": int(len(normal)), "abs_move_pct": round(float(normal.abs().mean()) * 100, 3), "mean_pct": round(float(normal.mean()) * 100, 3)}
    return out
