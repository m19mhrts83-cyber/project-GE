"""中期の案の検証: 市場の大きな下げで買う／観察リスト（配当の記録で選ぶ）を大きな下げの時だけ買う。

  python -m stock_fx_backtest.run_midterm --out ~/.jarvis_reports/stock_midterm_plan_20261213

A. 指数（日本株・S&P500・全世界株）で「高値から -15/-20/-30% で買う」を、毎月の積立と同じ入金で比べる。
   出口は 4 通り: 売らない／買った時の高値に戻ったら売る／1年持って売る／3年持って売る。
   税あり（20.315%）と税なし（NISA の中の扱い）の両方。
B. 場面の数・待った年数・買った後さらにどれだけ下げたか。
C. まとまった資金を「すぐ買う」と「下げを待つ」で、開始月をずらして比べる。
D. 観察リスト × 下げ待ち（大型株。配当の記録だけで年1回選ぶ。勝ち残りの偏りあり）。

数字（下げ幅・持つ年数）はきりの良い値を先に決めて、結果を見て動かしていない。試した数は結果に書く。
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from . import fx
from .data import add_dividend_accrual, drop_untraded, fetch_fred, fetch_shiller_dividend_yield, fetch_symbol, load_panel
from .midterm import DipConfig, drawdown_from_high, episode_summary, lump_wait, simulate_basket, simulate_dip
from .run_longhold import dividend_tables
from .universe import BENCH_TOPIX, ETFS, LARGE_CAPS

THRESHOLDS = (0.15, 0.20, 0.30)
EXITS = (("売らない", "never", None), ("高値に戻ったら売る", "recover", None), ("1年持って売る", "hold", 252), ("3年持って売る", "hold", 756))
VALUE_START = "2010-01-04"


def jp_cash_rate() -> pd.Series:
    """日本の短期金利（年率 %）。1985-06 までは公定歩合、その後は無担保コール翌日物（どちらも FRED）。預金より高め＝待つ側に甘い。"""
    call = fetch_fred("IRSTCI01JPM156N")
    disc = fetch_fred("INTDSRJPM193N")
    return pd.concat([disc[disc.index < call.index[0]], call]).sort_index()


def load_markets(refresh: bool) -> tuple[dict, dict]:
    notes: dict = {}
    usd, fx_notes = fx.load_usdjpy(refresh=refresh)
    usdjpy = usd["px"]
    notes["usdjpy"] = fx_notes
    jp = jp_cash_rate()
    us = fetch_fred("DFF")

    untraded: dict = {}

    def get(sym, start, traded: bool = True, **kw):
        """traded=True（実際に売買される ETF）は出来高 0・欠けた行を落とす。指数（^N225 など）は出来高の欄が当てにならないので落とさない。

        2026-12-13 Astra のレビュー2 の重大1: 1306 に休場日の行が 21 行残り、252・756「営業日」の数え方がずれていた。
        """
        f = fetch_symbol(sym, start=start, refresh=refresh, **kw)
        if traded:
            f, n = drop_untraded(f)
            untraded[sym] = n
        return f

    def to_jpy(s: pd.Series) -> pd.Series:
        f = usdjpy.reindex(s.index.union(usdjpy.index)).ffill().reindex(s.index)
        return (s * f).dropna()

    spy = get("SPY", "1993-01-01", repair=False, tag="_long")
    ewj = get("EWJ", "1996-01-01", repair=False, tag="_long")
    acwi = get("ACWI", "2008-01-01", repair=False)
    n225 = get("^N225", "1965-01-01", traded=False, repair=False, tag="_long")
    gspc = get("^GSPC", "1950-01-01", traded=False, repair=False, tag="_long")
    topix = get(BENCH_TOPIX, "2004-01-01", etf=True)
    m = {
        "日本株 TOPIX連動ETF（1306・円）": dict(tr=topix["close"], px=topix["px_close"], cash=jp, start=None),
        "日本株 MSCIジャパン（EWJ を円に直した物）": dict(tr=to_jpy(ewj["close"]), px=to_jpy(ewj["px_close"]), cash=jp, start=None),
        "日経平均（指数・配当なし・円）": dict(tr=n225["px_close"], px=n225["px_close"], cash=jp, start="1970-01-01"),
        "S&P500（SPY・ドルのまま）": dict(tr=spy["close"], px=spy["px_close"], cash=us, start=None),
        "S&P500（SPY を円に直した物）": dict(tr=to_jpy(spy["close"]), px=to_jpy(spy["px_close"]), cash=jp, start=None),
        "全世界株（ACWI を円に直した物）": dict(tr=to_jpy(acwi["close"]), px=to_jpy(acwi["px_close"]), cash=jp, start=None),
    }
    try:
        gspc_tr = add_dividend_accrual(gspc["px_close"].dropna(), fetch_shiller_dividend_yield(refresh))
        m["S&P500（指数＋月次の配当の記録・ドル）"] = dict(tr=gspc_tr, px=gspc["px_close"], cash=us, start="1955-01-01")
        notes["sp500_long"] = "配当は Shiller 氏の月次の表を毎営業日に均して足した近似"
    except Exception as e:  # noqa: BLE001
        m["S&P500（指数・配当なし・ドル）"] = dict(tr=gspc["px_close"], px=gspc["px_close"], cash=us, start="1955-01-01")
        notes["sp500_long"] = f"配当の表が読めず配当なし（待つ側に甘い）: {type(e).__name__}"
    for name, d in m.items():
        d["tr"] = d["tr"].dropna()
        d["px"] = d["px"].dropna()
    notes["untraded_rows_dropped"] = untraded
    return m, notes


def slim(res: dict) -> dict:
    return {k: v for k, v in res.items() if k != "wealth"}


def part_index(markets: dict) -> dict:
    out: dict = {}
    for name, d in markets.items():
        tr, px, cash = d["tr"], d["px"], d["cash"]
        tr = tr.loc[d["start"] :]
        row: dict = {"from": str(tr.index[0].date()), "to": str(tr.index[-1].date())}
        dd, _ = drawdown_from_high(px)
        row["now_from_1y_high_pct"] = round(float(dd.iloc[-1]) * 100, 1)
        for tax_label, tax in (("税あり", None), ("税なし（NISAの中）", 0.0)):
            sims = {}
            base = DipConfig(threshold=None) if tax is None else DipConfig(threshold=None, tax=0.0)
            dca = simulate_dip(tr, px, base, cash, start=d["start"])
            sims["毎月の積立（すぐ買って持ち続ける）"] = slim(dca)
            for th in THRESHOLDS:
                for label, ex, hd in EXITS:
                    cfg = replace(base, threshold=th, exit=ex, hold_days=hd)
                    r = simulate_dip(tr, px, cfg, cash, start=d["start"])
                    s = slim(r)
                    s["vs_dca_final_pct"] = round((r["final_after_tax_multiple"] / dca["final_after_tax_multiple"] - 1) * 100, 1)
                    s["vs_dca_irr_pt"] = round(r["irr_pct"] - dca["irr_pct"], 2)
                    sims[f"高値から-{int(th*100)}%で買う→{label}"] = s
            row[tax_label] = sims
        # 期間を半分に分けて（税あり・売らない）
        mid = tr.index[len(tr) // 2]
        halves = {}
        for hl, a, b in (("前半", None, mid), ("後半", mid, None)):
            sub = tr.loc[a:b]
            dca = simulate_dip(sub, px, DipConfig(threshold=None), cash)
            h = {"from": dca["from"], "to": dca["to"], "積立_irr_pct": dca["irr_pct"]}
            for th in THRESHOLDS:
                r = simulate_dip(sub, px, DipConfig(threshold=th), cash)
                h[f"-{int(th*100)}%_売らない_vs積立_最後の額_pct"] = round((r["final_after_tax_multiple"] / dca["final_after_tax_multiple"] - 1) * 100, 1)
                h[f"-{int(th*100)}%_買った回数"] = r["n_buys"]
            halves[hl] = h
        row["期間を半分に分けて"] = halves
        row["場面"] = {f"-{int(th*100)}%": episode_summary(tr, px.loc[d["start"] :], th) for th in THRESHOLDS}
        row["まとまった資金_すぐ買うvs待つ"] = {
            f"-{int(th*100)}%・{h}年後": lump_wait(tr, px.loc[d["start"] :], th, h, cash) for th in THRESHOLDS for h in (5, 10)
        }
        out[name] = row
        dca_tax = row["税あり"]["毎月の積立（すぐ買って持ち続ける）"]
        best = max(((k, v["vs_dca_final_pct"]) for k, v in row["税あり"].items() if "vs_dca_final_pct" in v), key=lambda kv: kv[1])
        print(f"# {name}: 積立 年{dca_tax['irr_pct']}% ／ 一番良い下げ待ち {best[0]} 積立比 {best[1]:+}%", flush=True)
    return out


def yearly_members(streak: pd.DataFrame, yld: pd.DataFrame, top_n: int = 10, min_streak: int = 3) -> dict[int, list[str]]:
    """y 年の末までの配当の記録で選び、y+1 年に使う一覧。"""
    out = {}
    for y in yld.index:
        s = yld.loc[y].where(streak.loc[y] >= min_streak).dropna()
        s = s[s > 0]
        out[int(y) + 1] = list(s.sort_values(ascending=False).head(top_n).index)
    return out


def part_value(refresh: bool) -> dict:
    panel = load_panel(ETFS + LARGE_CAPS, refresh=refresh, etfs=set(ETFS))
    stocks = [s for s in LARGE_CAPS if s in panel["close"].columns]
    close = panel["close"][stocks]
    px = panel["px_close"][stocks].ffill()
    cash = jp_cash_rate()
    dps, streak, yld = dividend_tables(panel["dividend"][stocks].fillna(0.0), px)
    members = yearly_members(streak, yld)
    idx = close.index
    member = pd.DataFrame(False, index=idx, columns=stocks)
    for y, names in members.items():
        member.loc[idx.year == y, names] = True
    member &= close.notna()
    everyone = close.notna()
    own_dd = px / px.rolling(252, min_periods=60).max() - 1
    t_px = panel["px_close"][BENCH_TOPIX]
    t_tr = panel["close"][BENCH_TOPIX]
    mkt_dd, _ = drawdown_from_high(t_px)
    mkt_dd = mkt_dd.reindex(idx)

    def bcast(flag: pd.Series) -> pd.DataFrame:
        return pd.DataFrame(np.repeat(flag.fillna(False).to_numpy(bool)[:, None], len(stocks), axis=1), index=idx, columns=stocks)

    rows: dict = {}
    topix_dca = simulate_dip(t_tr, t_px, DipConfig(threshold=None), cash, start=VALUE_START)
    rows["TOPIX連動ETF を毎月積立"] = slim(topix_dca)
    for th in THRESHOLDS:
        rows[f"TOPIX連動ETF を市場が-{int(th*100)}%の時だけ買う"] = slim(simulate_dip(t_tr, t_px, DipConfig(threshold=th), cash, start=VALUE_START))
    specs = {f"大型{len(stocks)}銘柄を均等に毎月積立": everyone, "観察リスト（連続増配3年以上×利回り上位10）を毎月積立": member}
    for th in THRESHOLDS:
        specs[f"観察リストを市場（TOPIX）が-{int(th*100)}%の時だけ買う"] = member & bcast(mkt_dd <= -th)
    for th in THRESHOLDS:
        specs[f"観察リストのうち自分の高値から-{int(th*100)}%の銘柄だけ買う"] = member & (own_dd <= -th)
    for th in (0.20, 0.30):
        specs[f"大型{len(stocks)}銘柄のうち自分の高値から-{int(th*100)}%の銘柄だけ買う（リストなし）"] = everyone & (own_dd <= -th)
    base_ew = None
    for name, mask in specs.items():
        r = simulate_basket(close, mask, cash_rate_pct=cash, start=VALUE_START)
        s = slim(r)
        if base_ew is None:
            base_ew = r
        s["vs_topix_dca_final_pct"] = round((r["final_after_tax_multiple"] / topix_dca["final_after_tax_multiple"] - 1) * 100, 1)
        s["vs_ew_dca_final_pct"] = round((r["final_after_tax_multiple"] / base_ew["final_after_tax_multiple"] - 1) * 100, 1)
        # 期間を半分に分けて（2010-2017 に始めた分 / 2018- に始めた分）
        r2 = simulate_basket(close, mask, cash_rate_pct=cash, start="2018-01-04")
        e2 = simulate_basket(close, everyone, cash_rate_pct=cash, start="2018-01-04")
        s["from2018_irr_pct"] = r2["irr_pct"]
        s["from2018_vs_ew_dca_final_pct"] = round((r2["final_after_tax_multiple"] / e2["final_after_tax_multiple"] - 1) * 100, 1)
        rows[name] = s
        print(f"# {name}: 年{s['irr_pct']}% 均等積立比 {s['vs_ew_dca_final_pct']:+}%", flush=True)
    last_year = int(idx[-1].year)  # 今年使っている一覧（前の年の末までの記録で選んだ物）
    now = {
        "as_of": str(idx[-1].date()),
        "list_year": last_year,
        "members": [
            {"symbol": s, "streak_years": int(streak.loc[last_year - 1, s]), "yield_pct": round(float(yld.loc[last_year - 1, s]) * 100, 2), "from_1y_high_pct": round(float(own_dd[s].iloc[-1]) * 100, 1)}
            for s in members[last_year]
        ],
        "topix_from_1y_high_pct": round(float(mkt_dd.dropna().iloc[-1]) * 100, 1),
    }
    return {"rows": rows, "members_by_year": {str(k): v for k, v in members.items() if k >= 2010}, "now": now, "n_stocks": len(stocks), "n_variants": len(specs) + len(THRESHOLDS)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / ".jarvis_reports" / "stock_midterm_plan_20261213"))
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    markets, notes = load_markets(args.refresh)
    res = {
        "meta": {
            "cost_one_way": DipConfig().cost,
            "tax": DipConfig().tax,
            "high_window_days": DipConfig().high_window,
            "thresholds": THRESHOLDS,
            "exits": [e[0] for e in EXITS],
            "n_variants_per_market": len(THRESHOLDS) * len(EXITS),
            "n_markets": len(markets),
            "notes": notes,
        },
        "index": part_index(markets),
        "value": part_value(args.refresh),
    }
    (out_dir / "midterm_results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"# 保存: {out_dir / 'midterm_results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
