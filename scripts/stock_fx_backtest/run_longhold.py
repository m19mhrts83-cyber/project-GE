"""長く持つ道（配当・連続増配・質）と、メガ企業の押し目買いの検証。

  python -m stock_fx_backtest.run_longhold --out ~/.jarvis_reports/stock_fx_backtest_20261213

A. 日本の実在 ETF（高配当・配当貴族・JPX日経400）を TOPIX 連動 ETF と比べる（実在の成績＝勝ち残りの偏りなし）。
B. 大型株の中で、その時点までの配当の記録だけで選ぶ年1回入れ替え（連続増配／高配当）。
   注意: 銘柄の一覧が「今も残っている大型株」なので、勝ち残りの偏りがある。
   低PBR・高ROE は、無料データに過去の時点の数字が無いので検証していない。
C. 米国の実在 ETF・会社（配当貴族・連続増配・バークシャー・コストコ）と S&P500。
D. メガ企業の押し目買い（その時点の時価総額上位。直近高値から 20%・30% 下げたら買う）。
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from . import rules
from .data import load_panel
from .metrics import cost_drag, equity_metrics, excess_stats, slice_trades, trade_metrics
from .costs import no_commission
from .sim import SimConfig, simulate
from .universe import BENCH_TOPIX, ETFS, JP_STYLE_ETFS, LARGE_CAPS, US_BENCH, US_MEGACAP_BY_ERA, US_STYLE

START = "2010-01-04"
SPLIT = "2018-01-01"


def us_commission(notional_usd: float) -> float:
    """米国株の手数料の仮置き: 約定代金の 0.495%・上限 22 ドル（国内の主なネット証券の水準。立花 e支店は米国株を扱わない）。"""
    return min(0.00495 * max(notional_usd, 0.0), 22.0)


def year_end_flags(index: pd.DatetimeIndex) -> pd.Series:
    s = pd.Series(index.year, index=index)
    return s != s.shift(-1)


def dividend_tables(div: pd.DataFrame, px: pd.DataFrame):
    """年ごとの 1 株配当と、連続増配の年数（その年の末までの記録だけで数える）。"""
    dps = div.groupby(div.index.year).sum()
    up = dps > dps.shift(1) * 1.001
    streak = pd.DataFrame(0, index=dps.index, columns=dps.columns)
    for i in range(1, len(dps)):
        streak.iloc[i] = np.where(up.iloc[i], streak.iloc[i - 1] + 1, 0)
    ye_px = px.groupby(px.index.year).last()
    yld = dps / ye_px
    return dps, streak, yld


def annual_pick(close: pd.DataFrame, table: pd.DataFrame, top_n: int, min_value: float | None = None, eligible: pd.DataFrame | None = None):
    """年末に table（年 × 銘柄）の上位 top_n を選び、翌年 1 年持つ。"""
    ye = year_end_flags(close.index)
    sc = table.reindex(close.index.year).set_axis(close.index).astype(float)
    if eligible is not None:
        el = eligible.reindex(close.index.year).set_axis(close.index).fillna(False).astype(bool)
        sc = sc.where(el)
    sc = sc.where(close.notna())
    rank = sc.rank(axis=1, ascending=False, method="first")
    sel = rank <= top_n
    if min_value is not None:
        sel &= sc >= min_value
    flag = pd.DataFrame(np.repeat(ye.to_numpy()[:, None], close.shape[1], axis=1), index=close.index, columns=close.columns)
    return flag & sel, flag & ~sel, sc


def summarize(res, gross, bench_eq, ew_eq=None, split=SPLIT) -> dict:
    out = {}
    for label, a, b in (("full", None, None), ("first", None, str(pd.Timestamp(split) - pd.Timedelta(days=1))[:10]), ("second", split, None)):
        eq = res.equity.loc[a:b]
        if len(eq) < 30:
            continue
        m = equity_metrics(eq)
        bm = equity_metrics(bench_eq.loc[a:b])
        m["bench_cagr_pct"] = bm["cagr_pct"]
        m["vs_bench_cagr_pt"] = round(m["cagr_pct"] - bm["cagr_pct"], 2)
        m.update({f"vs_bench_{k}": v for k, v in excess_stats(eq, bench_eq.loc[a:b]).items()})
        if ew_eq is not None:
            em = equity_metrics(ew_eq.loc[a:b])
            m["vs_ew_cagr_pt"] = round(m["cagr_pct"] - em["cagr_pct"], 2)
            m.update({f"vs_ew_{k}": v for k, v in excess_stats(eq, ew_eq.loc[a:b]).items()})
        m.update(trade_metrics(slice_trades(res.trades, a, b), m["years"]))
        m["invested_avg_pct"] = round(float(res.invested.loc[a:b].mean()) * 100, 1)
        if gross is not None:
            m.update(cost_drag(eq, gross.equity.loc[a:b]))
        out[label] = m
    return out


def part_jp(out: dict, refresh: bool) -> None:
    syms = ETFS + list(JP_STYLE_ETFS) + LARGE_CAPS
    panel = load_panel(syms, refresh=refresh, etfs=set(ETFS) | set(JP_STYLE_ETFS))
    close, open_ = panel["close"], panel["open"]
    base = SimConfig()

    # A. 実在 ETF
    etf_rows = {}
    for sym, label in JP_STYLE_ETFS.items():
        s = close[sym].dropna()
        b = close[BENCH_TOPIX].reindex(s.index).dropna()
        s = s.reindex(b.index)
        row = {"from": str(s.index[0].date()), "to": str(s.index[-1].date()), "style": equity_metrics(s), "topix": equity_metrics(b)}
        row["vs_topix_cagr_pt"] = round(row["style"]["cagr_pct"] - row["topix"]["cagr_pct"], 2)
        row.update(excess_stats(s, b))
        etf_rows[f"{label}（{sym[:4]}）"] = row
    out["jp_etfs"] = etf_rows

    # B. 配当の記録で選ぶ（年1回）
    stocks = [s for s in LARGE_CAPS if s in close.columns]
    c, o = close[stocks], open_[stocks]
    dps, streak, yld = dividend_tables(panel["dividend"][stocks].fillna(0.0), panel["px_close"][stocks].ffill())

    def hold(cols, n):
        e, x, s = rules.always_hold(close[cols])
        return simulate(open_[cols], close[cols], e, x, s, replace(base, n_slots=n), START)

    bench = hold([BENCH_TOPIX], 1)
    ew = hold(stocks, len(stocks))
    specs = {
        "連続増配の年数が長い上位10（3年以上）": annual_pick(c, streak, 10, min_value=3),
        "配当利回りの高い上位10": annual_pick(c, yld, 10),
        "連続増配3年以上の中で利回り上位10": annual_pick(c, yld, 10, eligible=streak >= 3),
    }
    rows = {
        "TOPIX連動ETF 持ちっぱなし": summarize(bench, None, bench.equity),
        f"大型{len(stocks)}銘柄を均等に持ちっぱなし": summarize(ew, None, bench.equity),
    }
    for name, (e, x, s) in specs.items():
        cfg = replace(base, n_slots=10)
        net = simulate(o, c, e, x, s, cfg, START)
        gross = simulate(o, c, e, x, s, replace(cfg, commission=no_commission, slippage_bps=0.0), START)
        rows[name] = summarize(net, gross, bench.equity, ew.equity)
    out["jp_dividend_rules"] = rows
    out["jp_dividend_note"] = {
        "streak_ge5_count_by_year": {int(y): int((streak.loc[y] >= 5).sum()) for y in streak.index if y >= 2009},
        "n_stocks": len(stocks),
    }


def part_us(out: dict, refresh: bool) -> None:
    eras = {pd.Timestamp(k): v for k, v in US_MEGACAP_BY_ERA.items()}
    mega = sorted({s for v in eras.values() for s in v})
    syms = sorted(set(mega) | set(US_STYLE) | {US_BENCH, "QQQ"})
    frames = {}
    from .data import fetch_symbol

    missing = []
    for s in syms:
        try:
            frames[s] = fetch_symbol(s, start="1998-01-01", refresh=refresh, repair=False)
        except Exception as e:  # noqa: BLE001
            missing.append(s)
            print(f"# 取得失敗 {s}: {e}")
    close = pd.DataFrame({s: f["close"] for s, f in frames.items()}).sort_index()
    open_ = pd.DataFrame({s: f["open"] for s, f in frames.items()}).sort_index()
    px = pd.DataFrame({s: f["px_close"] for s, f in frames.items()}).sort_index()
    out["us_missing"] = missing

    # C. 実在 ETF・会社（ドル建て・配当込み）
    style = {}
    for a in ("2013-11-01", "2006-06-01"):
        row = {}
        for sym, label in US_STYLE.items():
            if sym not in close:
                continue
            s = close[sym].loc[a:].dropna()
            if s.index[0] > pd.Timestamp(a) + pd.Timedelta(days=40):
                continue
            row[f"{label}（{sym}）"] = equity_metrics(s, 252)
        style[f"{a}〜"] = row
    out["us_style"] = style

    # D. メガ企業の押し目
    mega = [s for s in mega if s in close.columns]
    idx = close.index
    member = pd.DataFrame(False, index=idx, columns=mega)
    era_keys = sorted(eras)
    for i, k in enumerate(era_keys):
        end = era_keys[i + 1] if i + 1 < len(era_keys) else idx[-1] + pd.Timedelta(days=1)
        rows_ = (idx >= k) & (idx < end)
        for s in eras[k]:
            if s in member.columns:
                member.loc[rows_, s] = True
    high = px[mega].rolling(252, min_periods=200).max()
    dd = px[mega] / high - 1
    spy = close[US_BENCH]

    def trigger_flags(th: float) -> pd.DataFrame:
        """上位にいる間に、1年の高値から th 以上下げた最初の日だけ真（高値の 5% 以内に戻るまで次は数えない）。"""
        out = pd.DataFrame(False, index=idx, columns=mega)
        for c, s in enumerate(mega):
            armed = True
            d = dd[s].to_numpy()
            m = member[s].to_numpy()
            for i in range(len(idx)):
                if np.isnan(d[i]):
                    continue
                if armed and m[i] and d[i] <= -th:
                    out.iat[i, c] = True
                    armed = False
                elif not armed and d[i] >= -0.05:
                    armed = True
        return out

    def events(th: float) -> pd.DataFrame:
        """場面ごとの、その後の成績。入口は売買の試算と同じ「サインの翌営業日の始値」。"""
        flags = trigger_flags(th)
        spy_open = open_[US_BENCH]
        ev = []
        for s in mega:
            for i in np.flatnonzero(flags[s].to_numpy()):
                if i + 1 >= len(idx):
                    continue
                entry = open_[s].iloc[i + 1]
                b0 = spy_open.iloc[i + 1]
                if np.isnan(entry) or np.isnan(b0):
                    continue
                rec = {"symbol": s, "date": idx[i], "high_px": float(high[s].iloc[i])}
                for label, h in (("1y", 252), ("3y", 756), ("5y", 1260)):
                    j = i + 1 + h
                    if j < len(idx):
                        r = close[s].iloc[j] / entry - 1
                        b = spy.iloc[j] / b0 - 1
                        rec[f"ret_{label}"] = float(r)
                        rec[f"ex_{label}"] = float(r - b)
                j3 = min(i + 1 + 756, len(idx) - 1)
                path = close[s].iloc[i + 1 : j3 + 1] / entry - 1
                rec["worst_3y"] = float(path.min()) if len(path) else np.nan
                rec["full_3y_window"] = bool(i + 1 + 756 < len(idx))
                j5 = min(i + 1 + 1260, len(idx) - 1)
                rec["recovered_5y"] = bool((px[s].iloc[i + 1 : j5 + 1] >= rec["high_px"]).any())
                rec["full_5y_window"] = bool(i + 1 + 1260 < len(idx))
                ev.append(rec)
        return pd.DataFrame(ev)

    ev_out = {}
    for th in (0.2, 0.3):
        e = events(th)
        row = {"n_events": int(len(e)), "n_symbols": int(e["symbol"].nunique())}
        for label in ("1y", "3y", "5y"):
            x = e[f"ex_{label}"].dropna()
            r = e[f"ret_{label}"].dropna()
            row[label] = {
                "n": int(len(x)),
                "median_ret_pct": round(float(r.median()) * 100, 1),
                "mean_ret_pct": round(float(r.mean()) * 100, 1),
                "median_excess_vs_sp500_pt": round(float(x.median()) * 100, 1),
                "mean_excess_vs_sp500_pt": round(float(x.mean()) * 100, 1),
                "beat_sp500_pct": round(float((x > 0).mean()) * 100, 1),
                "lost_money_pct": round(float((r < 0).mean()) * 100, 1),
            }
        full3 = e[e["full_3y_window"]]  # 3年たっていない最近の場面は分母に入れない
        row["fell_another_30pct_within_3y_pct"] = round(float((full3["worst_3y"] <= -0.30).mean()) * 100, 1) if len(full3) else None
        row["n_full_3y"] = int(len(full3))
        full = e[e["full_5y_window"]]
        row["n_full_5y"] = int(len(full))
        row["not_recovered_to_high_within_5y_pct"] = round(float((~full["recovered_5y"]).mean()) * 100, 1) if len(full) else None
        worst = e.dropna(subset=["ret_5y"]).sort_values("ret_5y").head(6)
        best = e.dropna(subset=["ret_5y"]).sort_values("ret_5y").tail(4)
        row["worst_5y"] = [(r_.symbol, str(r_.date.date()), round(r_.ret_5y * 100)) for r_ in worst.itertuples()]
        row["best_5y"] = [(r_.symbol, str(r_.date.date()), round(r_.ret_5y * 100)) for r_ in best.itertuples()]
        ev_out[f"高値から-{int(th*100)}%"] = row
    out["megacap_dip_events"] = ev_out

    # 売買として回した場合（5 枠・ドル建て）
    base = SimConfig(capital=10_000.0, n_slots=5, commission=us_commission)
    start = "2000-01-03"
    e0, x0, _ = rules.always_hold(close[[US_BENCH]])
    bench = simulate(open_[[US_BENCH]], close[[US_BENCH]], e0, x0, None, replace(base, n_slots=1), start)
    eq0, xq0, _ = rules.always_hold(close[["QQQ"]])
    qqq = simulate(open_[["QQQ"]], close[["QQQ"]], eq0, xq0, None, replace(base, n_slots=1), start)
    never = pd.DataFrame(False, index=idx, columns=mega)
    sims = {"S&P500（SPY）持ちっぱなし": summarize(bench, None, bench.equity, split="2013-01-01"), "NASDAQ100（QQQ）持ちっぱなし": summarize(qqq, None, bench.equity, split="2013-01-01")}
    # その時点の上位 10 社を均等に持つ（5 年ごとに入れ替え）
    mem_entry = member & close[mega].notna()
    mem = simulate(open_[mega], close[mega], mem_entry, ~member, None, replace(base, n_slots=10), start)
    sims["その時点の上位10社を均等に持つ（5年ごと入れ替え）"] = summarize(mem, None, bench.equity, split="2013-01-01")
    # 買うのは場面ごとに 1 回（下げの線を越えた最初の日のサイン → 翌営業日の始値）。
    # 「戻ったら売る」は、サインの日に見ていた 1 年の高値（買う前の高値）を覚えておき、終値がそこへ戻ったら売る。
    for th in (0.2, 0.3):
        entry = trigger_flags(th)
        for label, hold_days, target in (
            ("買う前の高値に戻ったら売る（期限なし）", None, True),
            ("買う前の高値に戻ったら売る（最長3年）", 756, True),
            ("3年持って売る", 756, False),
        ):
            cfg = replace(base, max_hold_days=hold_days)
            kw = dict(exit_target=high, ref_px=px[mega]) if target else {}
            net = simulate(open_[mega], close[mega], entry, never, -dd, cfg, start, **kw)
            gross = simulate(open_[mega], close[mega], entry, never, -dd, replace(cfg, commission=no_commission, slippage_bps=0.0), start, **kw)
            row = summarize(net, gross, bench.equity, split="2013-01-01")
            free = simulate(open_[mega], close[mega], entry, never, -dd, replace(cfg, commission=no_commission), start, **kw)
            row["commission_zero_full_cagr_pct"] = equity_metrics(free.equity)["cagr_pct"]
            row["still_held_at_end"] = int(len(net.trades) and 0) + int(round(float(net.invested.iloc[-1]) * base.n_slots))
            sims[f"高値から-{int(th*100)}%で買う→{label}"] = row
    out["megacap_dip_sims"] = sims


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / ".jarvis_reports" / "stock_fx_backtest_20261213"))
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    out: dict = {}
    part_jp(out, args.refresh)
    part_us(out, args.refresh)
    (out_dir / "longhold_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"# 保存: {out_dir / 'longhold_results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
