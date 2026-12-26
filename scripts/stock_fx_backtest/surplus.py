"""余剰が出た時の「追加の順番」を比べる道具（毎月の積立はそのまま続ける前提）。

2026-12-13 Astra のレビュー2 の指摘:「積立を継続した上での追加には、追加資金どうしの比較が要る」。
余剰が出た日と大きさ（1 単位）を固定して、同じ余剰を次の 3 通りに置いた時の、決めた年数の後の額を比べる。

  ① その日に追加（次の営業日に全部買う）
  ② 段で待つ（高値からの下げが線に来るたびに、決めた割合ずつ買う）
  ③ 現金のまま持つ

毎月の積立は 3 通りとも同じなので、差は余剰の分だけで決まる（積立を重ねた全体での差も出す）。

先に決めた決まり（結果を見る前に置いた物）:
- 線の判定は t 日の終値。買うのは次の営業日の終値（投資信託には指値が無く、日中の安値では買えないため）。
- 段は 1 つの余剰につき 1 回だけ使う。使った段は、値が戻ってもう一度線に来ても買い直さない。
- 余剰が出た日にもう線の下にいたら、その段は次の営業日に買う。
- 期限: 余剰が出てから deadline_days 営業日たっても残っている分は、deadline_action のとおりにする
  （invest=残りを全部買う / hold=現金のまま）。
- 待つ間の現金には cash_rate の金利が付く（マイナスにはしない）。
- 税: 余剰 1 単位の最後のもうけ（利息も値上がりも）に同じ率を掛ける近似。
  3 通りとも同じ扱いなので、税の有無で勝ち負けの順は変わらない（差の大きさだけが縮む）。
お金も DB も動かさない。金額は入れない（余剰は 1 単位、または「積立の何か月分」）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .midterm import TAX_RATE, cash_growth_factors, drawdown_from_high, month_start_flags


@dataclass(frozen=True)
class Ladder:
    """段の決まり。steps は (高値からの下げ, 余剰のうちの割合)。下げが 0 の段は「すぐ買う分」。"""

    name: str
    steps: tuple[tuple[float, float], ...]
    deadline_days: int | None = 756
    deadline_action: str = "invest"  # invest / hold
    high_window: int = 252
    cost: float = 0.001
    tax: float = TAX_RATE

    def __post_init__(self) -> None:
        total = sum(w for _, w in self.steps)
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"段の割合の合計が 1 でない: {total}")
        if any(th < 0 or w <= 0 for th, w in self.steps):
            raise ValueError("段の下げ幅は 0 以上、割合は正の数")
        if self.deadline_action not in ("invest", "hold"):
            raise ValueError("deadline_action は invest か hold")


def next_hit_index(dd: np.ndarray, threshold: float) -> np.ndarray:
    """各日 i について、i 以降で初めて下げが線に届く日の番号（無ければ -1）。下げ 0 の段は当日。"""
    n = len(dd)
    out = np.full(n, -1, dtype=np.int64)
    if threshold <= 0:
        return np.arange(n, dtype=np.int64)
    nxt = -1
    for i in range(n - 1, -1, -1):
        if not np.isnan(dd[i]) and dd[i] <= -threshold:
            nxt = i
        out[i] = nxt
    return out


def after_tax(final: float, tax: float) -> float:
    """余剰 1 単位の最後の額（税の前）から、もうけにだけ税を掛けた後の額。"""
    return final - max(0.0, final - 1.0) * tax


def leg_now(v: np.ndarray, s: int, e: int, cost: float) -> float:
    """① 余剰の日 s の次の営業日に全部買い、e の日に売った額（税の前）。"""
    return (1 - cost) / v[s + 1] * v[e] * (1 - cost)


def leg_cash(cum_cash: np.ndarray, s: int, e: int) -> float:
    """③ 現金のまま（金利つき）。"""
    return float(cum_cash[e] / cum_cash[s])


def leg_ladder(v: np.ndarray, hits: list[np.ndarray], cum_cash: np.ndarray, s: int, e: int, lad: Ladder) -> dict:
    """② 段で待つ。返り値: final（税の前）、filled（買えた段の数）、cash_days（現金で待った延べの割合×日）など。"""
    # 買う日（約定の日）の順に並べる。同じ日に複数の段が来たら同じ日に買う。
    plan: list[tuple[int, float, bool]] = []  # (約定の日, 割合, 期限での買いか)
    dl = None if lad.deadline_days is None else s + lad.deadline_days
    left = 0.0
    n_filled = 0
    for (th, w), hit in zip(lad.steps, hits):
        i = int(hit[s])
        ok = i >= 0 and i + 1 <= e and (dl is None or i <= dl)
        if ok:
            plan.append((i + 1, w, False))
            n_filled += 1
        else:
            left += w
    deadline_used = False
    if left > 0 and dl is not None and lad.deadline_action == "invest" and dl + 1 <= e:
        plan.append((dl + 1, left, True))
        left = 0.0
        deadline_used = True
    units = 0.0
    wait = 0.0  # 割合 × 待った営業日（現金の重さ）
    for day, w, _ in plan:
        cash = w * cum_cash[day] / cum_cash[s]
        units += cash * (1 - lad.cost) / v[day]
        wait += w * (day - s)
    wait += left * (e - s)
    final = units * v[e] * (1 - lad.cost) + left * cum_cash[e] / cum_cash[s]
    return {"final": float(final), "filled": n_filled, "deadline_used": deadline_used, "cash_left": float(left), "avg_wait_share": wait / max(1, e - s)}


def _dist(x: np.ndarray) -> dict:
    return {
        "median_pct": round(float(np.median(x)) * 100, 1),
        "p10_pct": round(float(np.percentile(x, 10)) * 100, 1),
        "p90_pct": round(float(np.percentile(x, 90)) * 100, 1),
        "worst_pct": round(float(x.min()) * 100, 1),
        "best_pct": round(float(x.max()) * 100, 1),
    }


def compare_surplus(
    tr: pd.Series,
    px: pd.Series,
    lad: Ladder,
    horizon_years: int,
    cash_rate_pct: pd.Series | None = None,
    start: str | None = None,
    surplus_months: float = 12.0,
) -> dict:
    """余剰の日を毎月の最初の営業日に 1 か月ずつずらして、①②③を比べる。

    surplus_months: 余剰の大きさ（毎月の積立の何か月分か）。積立を重ねた全体での差を出す時だけ使う。
    開始月は重なるので、月ごとの結果は互いに独立ではない（重ならない開始だけの数も出す）。
    """
    dd_all, _ = drawdown_from_high(px, lad.high_window)
    tr = tr.loc[start:].dropna()
    idx = tr.index
    v = tr.to_numpy(float)
    dd = dd_all.reindex(idx).to_numpy(float)
    cum_cash = np.cumprod(cash_growth_factors(idx, cash_rate_pct))
    hits = [next_hit_index(dd, th) for th, _ in lad.steps]
    ms = month_start_flags(idx)
    h = int(252 * horizon_years)
    # 積立（毎月 1 単位を、月の最初の営業日の次の営業日に買う）の口数の累計
    buy_day = np.where(ms)[0] + 1
    buy_day = buy_day[buy_day < len(idx)]
    inv = np.zeros(len(idx))
    inv[buy_day] = (1 - lad.cost) / v[buy_day]
    cum_units = np.cumsum(inv)
    bought = np.zeros(len(idx))
    bought[buy_day] = 1.0
    n_month = np.cumsum(bought)  # その日までに買った月の数

    rows = []
    for s in np.where(ms)[0]:
        e = s + 1 + h
        if e >= len(idx) or np.isnan(dd[s]):
            continue
        a = after_tax(leg_now(v, s, e, lad.cost), lad.tax)
        lg = leg_ladder(v, hits, cum_cash, s, e, lad)
        b = after_tax(lg["final"], lad.tax)
        c = after_tax(leg_cash(cum_cash, s, e), lad.tax)
        # 積立の分（余剰の日から e まで）。3 通りに共通。
        months = n_month[e] - n_month[s]
        dca_pre = (cum_units[e] - cum_units[s]) * v[e] * (1 - lad.cost)
        dca = dca_pre - max(0.0, dca_pre - months) * lad.tax
        rows.append((s, a, b, c, lg["filled"], lg["deadline_used"], lg["cash_left"], lg["avg_wait_share"], dca, dd[s]))
    if not rows:
        return {"n_starts": 0}
    r = np.array(rows, dtype=float)
    s_idx = r[:, 0].astype(int)
    a, b, c, dca = r[:, 1], r[:, 2], r[:, 3], r[:, 8]
    n = len(r)
    def nonoverlap(si: np.ndarray) -> np.ndarray:
        """重ならない開始（horizon 年おき）の番号。"""
        keep = [0]
        for k in range(1, len(si)):
            if si[k] - si[keep[-1]] >= h:
                keep.append(k)
        return np.array(keep)

    keep_all = nonoverlap(s_idx)

    def versus(x: np.ndarray, y: np.ndarray, si: np.ndarray | None = None) -> dict:
        si = s_idx if si is None else si
        d = x / y - 1
        half = len(d) // 2
        keep = nonoverlap(si)
        tie = np.abs(d) < 1e-12  # 余剰の日にもう全部の線の下だった時などは、2 つが同じ動きになる
        out = {"n": int(len(d)), "won_pct": round(float((d > 0).mean()) * 100, 0), "tie_pct": round(float(tie.mean()) * 100, 0), "lost_pct": round(float(((d < 0) & ~tie).mean()) * 100, 0), **_dist(d)}
        d = np.where(tie, 0.0, d)
        out["won_pct"] = round(float((d > 0).mean()) * 100, 0)
        out["won_pct_first_half"] = round(float((d[:half] > 0).mean()) * 100, 0)
        out["won_pct_second_half"] = round(float((d[half:] > 0).mean()) * 100, 0)
        out["nonoverlap_won"] = f"{int((d[keep] > 0).sum())}/{len(keep)}"
        return out

    def level(x: np.ndarray) -> dict:
        return {"median_multiple": round(float(np.median(x)), 3), "worst_multiple": round(float(x.min()), 3), "below_principal_pct": round(float((x < 1).mean()) * 100, 0)}

    total = lambda leg: dca + surplus_months * leg  # noqa: E731
    filled = r[:, 4].astype(int)
    below = r[:, 9] <= -min(th for th, _ in lad.steps if th > 0) if any(th > 0 for th, _ in lad.steps) else np.zeros(n, bool)
    return {
        "from": str(idx[s_idx[0]].date()),
        "to_last_start": str(idx[s_idx[-1]].date()),
        "horizon_years": horizon_years,
        "n_starts": n,
        "n_nonoverlap_starts": int(len(keep_all)),
        "level": {"① その日に追加": level(a), "② 段で待つ": level(b), "③ 現金のまま": level(c)},
        "② vs ①": versus(b, a),
        "③ vs ①": versus(c, a),
        "② vs ③": versus(b, c),
        "積立を重ねた全体での ② vs ①": {**_dist(total(b) / total(a) - 1), "surplus_months": surplus_months},
        "steps_filled_share_pct": {str(k): round(float((filled == k).mean()) * 100, 0) for k in range(len(lad.steps) + 1)},
        "deadline_used_pct": round(float(r[:, 5].mean()) * 100, 0),
        "cash_left_at_end_avg_pct": round(float(r[:, 6].mean()) * 100, 1),
        "avg_share_of_time_in_cash_pct": round(float(r[:, 7].mean()) * 100, 1),
        "starts_already_below_first_line_pct": round(float(below.mean()) * 100, 0),
        "② vs ①（余剰の日にもう最初の線の下だった月だけ）": versus(b[below], a[below], s_idx[below]) if below.sum() >= 12 else {"n": int(below.sum())},
        "② vs ①（余剰の日に線の上だった月だけ）": versus(b[~below], a[~below], s_idx[~below]) if (~below).sum() >= 12 else {"n": int((~below).sum())},
    }


def track(tr: pd.Series, px: pd.Series, lad: Ladder, arrival: str, cash_rate_pct: pd.Series | None = None) -> dict:
    """仮の売買用: 仮の余剰 1 単位が arrival の日に出たとして、今日までの ①②③ の額（税の前）と、使った段を出す。

    arrival が休みの日なら、その日以前で最後の営業日を「余剰の日」にする（買うのは次の営業日から）。
    """
    dd_all, _ = drawdown_from_high(px, lad.high_window)
    tr = tr.dropna()
    idx = tr.index
    v = tr.to_numpy(float)
    dd = dd_all.reindex(idx).to_numpy(float)
    cum_cash = np.cumprod(cash_growth_factors(idx, cash_rate_pct))
    s = int(idx.searchsorted(pd.Timestamp(arrival), side="right")) - 1
    e = len(idx) - 1
    out: dict = {"arrival": arrival, "as_of": str(idx[-1].date()), "from_1y_high_pct": round(float(dd[-1]) * 100, 1), "ladder": lad.name}
    if s < 0 or s + 1 > e:
        out["status"] = "まだ次の営業日が来ていない（①も②も買っていない）"
        return out
    hits = [next_hit_index(dd, th) for th, _ in lad.steps]
    steps = []
    for (th, w), hit in zip(lad.steps, hits):
        i = int(hit[s])
        fired = i >= 0 and i + 1 <= e and (lad.deadline_days is None or i <= s + lad.deadline_days)
        steps.append({"line_pct": -round(th * 100), "share": round(w, 3), "signal": str(idx[i].date()) if fired else None, "buy": str(idx[i + 1].date()) if fired else None})
    lg = leg_ladder(v, hits, cum_cash, s, e, lad)
    out.update({
        "surplus_day": str(idx[s].date()),
        "① その日に追加": round(leg_now(v, s, e, lad.cost), 4),
        "② 段で待つ": round(lg["final"], 4),
        "③ 現金のまま": round(leg_cash(cum_cash, s, e), 4),
        "steps": steps,
        "cash_left_share": round(lg["cash_left"], 3),
        "deadline": None if lad.deadline_days is None or s + lad.deadline_days >= len(idx) else str(idx[s + lad.deadline_days].date()),
        "deadline_days_left": None if lad.deadline_days is None else max(0, s + lad.deadline_days - e),
    })
    return out
