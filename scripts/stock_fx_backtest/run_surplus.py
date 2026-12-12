"""余剰が出た時の置き方の比べ: ① その日に追加 ／ ② 段で待つ ／ ③ 現金のまま（毎月の積立はそのまま）。

  python -m stock_fx_backtest.run_surplus --out ~/.jarvis_reports/stock_followup_plan_20261213

先に決めた「主の形」（結果を見る前に置いた。ほかは感度を見るための物で、良い物を選び直さない）:
  段 = 高値から -10% / -20% / -30% で余剰の 1/3 ずつ、期限 = 3年（756営業日）で残りを全部買う、
  待つ間の現金 = 短期金利、比べる時点 = 余剰の日から 10年後（5年後も出す）。
試した数は結果の meta に書く。
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from .midterm import drawdown_from_high
from .run_midterm import load_markets
from .surplus import Ladder, compare_surplus, track

THIRD = 1.0 / 3.0
LADDERS = (
    Ladder("主: -10/-20/-30% で 1/3 ずつ", ((0.10, THIRD), (0.20, THIRD), (0.30, THIRD))),
    Ladder("-15/-20/-30% で 1/3 ずつ", ((0.15, THIRD), (0.20, THIRD), (0.30, THIRD))),
    Ladder("前寄せ: -10/-20/-30% で 5割/3割/2割", ((0.10, 0.5), (0.20, 0.3), (0.30, 0.2))),
    Ladder("半分すぐ＋-10/-20% で 1/4 ずつ", ((0.0, 0.5), (0.10, 0.25), (0.20, 0.25))),
)
DEADLINES = (("期限1年で残りを買う", 252, "invest"), ("期限2年で残りを買う", 504, "invest"), ("期限3年で残りを買う", 756, "invest"), ("期限なし（現金のまま待つ）", None, "hold"))
HORIZONS = (5, 10)
PRIMARY = ("主: -10/-20/-30% で 1/3 ずつ", "期限3年で残りを買う", "短期金利", 10)
SURPLUS_MONTHS = 12.0  # 積立を重ねた全体での差を出す時の余剰の大きさ（積立の 12 か月分と置く）


def together(markets: dict, a: str, b: str, lines=(0.10, 0.20, 0.30)) -> dict:
    """2 つの指数が同じ日に線の下にいた割合（財布を分けるか 1 本で判定するかを決める材料）。"""
    da, _ = drawdown_from_high(markets[a]["px"])
    db, _ = drawdown_from_high(markets[b]["px"])
    j = pd.concat([da, db], axis=1, keys=["a", "b"], sort=True).dropna()
    out: dict = {"from": str(j.index[0].date()), "to": str(j.index[-1].date()), "days": int(len(j))}
    for th in lines:
        ia, ib = j["a"] <= -th, j["b"] <= -th
        out[f"-{int(th*100)}%"] = {
            "a_below_pct_of_days": round(float(ia.mean()) * 100, 1),
            "b_below_pct_of_days": round(float(ib.mean()) * 100, 1),
            "both_below_pct_of_days": round(float((ia & ib).mean()) * 100, 1),
            "when_a_below_b_also_pct": round(float((ia & ib).sum() / max(1, ia.sum())) * 100, 0),
            "when_b_below_a_also_pct": round(float((ia & ib).sum() / max(1, ib.sum())) * 100, 0),
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / ".jarvis_reports" / "stock_followup_plan_20261213"))
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--track", default=None, help="仮の余剰が出た日（例 2026-12-14）。その日からの ①②③ の今の位置を出す（仮の売買の記録用）")
    ap.add_argument("--market", default="全世界株", help="--track で見る市場の名前の一部（既定は全世界株・円換算）")
    args = ap.parse_args()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    markets, notes = load_markets(args.refresh)
    if args.track:
        name = next(n for n in markets if args.market in n)
        d = markets[name]
        rows = {l.name: track(d["tr"], d["px"], l, args.track, d["cash"]) for l in LADDERS}
        res = {"market": name, "arrival": args.track, "ladders": rows}
        path = out_dir / f"surplus_track_{args.track}.json"
        path.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
        print(f"# 保存: {path}")
        return 0
    res: dict = {
        "meta": {
            "primary": {"ladder": PRIMARY[0], "deadline": PRIMARY[1], "cash": PRIMARY[2], "horizon_years": PRIMARY[3]},
            "ladders": [{"name": l.name, "steps": l.steps} for l in LADDERS],
            "deadlines": [d[0] for d in DEADLINES],
            "cash": ["短期金利", "金利0"],
            "horizons": HORIZONS,
            "n_markets": len(markets),
            "n_variants_per_market": len(LADDERS) * len(DEADLINES) * 2 * len(HORIZONS),
            "surplus_months_for_total": SURPLUS_MONTHS,
            "cost_one_way": LADDERS[0].cost,
            "tax": LADDERS[0].tax,
            "notes": notes,
            "rule": "線の判定は終値、買うのは次の営業日の終値。段は 1 つの余剰につき 1 回。余剰の日にもう線の下なら次の営業日に買う。",
        },
        "markets": {},
    }
    for name, d in markets.items():
        row: dict = {}
        dd, _ = drawdown_from_high(d["px"])
        row["now_from_1y_high_pct"] = round(float(dd.iloc[-1]) * 100, 1)
        row["as_of"] = str(d["px"].index[-1].date())
        for lad0 in LADDERS:
            for dl_name, dl_days, dl_act in DEADLINES:
                lad = replace(lad0, deadline_days=dl_days, deadline_action=dl_act)
                for cash_name, cash in (("短期金利", d["cash"]), ("金利0", None)):
                    for h in HORIZONS:
                        key = f"{lad0.name}｜{dl_name}｜{cash_name}｜{h}年後"
                        row[key] = compare_surplus(d["tr"], d["px"], lad, h, cash, start=d["start"], surplus_months=SURPLUS_MONTHS)
        res["markets"][name] = row
        k = "｜".join(map(str, PRIMARY[:3])) + f"｜{PRIMARY[3]}年後"
        p = row[k]
        if p.get("n_starts"):
            print(f"# {name}: ②が①に勝った月 {p['② vs ①']['won_pct']}%（真ん中 {p['② vs ①']['median_pct']:+}%、重ならない開始 {p['② vs ①']['nonoverlap_won']}）／③が①に勝った月 {p['③ vs ①']['won_pct']}%", flush=True)
    names = list(markets)
    acwi = next(n for n in names if "全世界株" in n)
    topix = next(n for n in names if "TOPIX" in n)
    spy_jpy = next(n for n in names if "SPY を円" in n)
    ewj = next(n for n in names if "MSCIジャパン" in n)
    res["two_indices_together"] = {
        f"a={acwi} / b={topix}": together(markets, acwi, topix),
        f"a={spy_jpy} / b={ewj}": together(markets, spy_jpy, ewj),
    }
    (out_dir / "surplus_results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"# 保存: {out_dir / 'surplus_results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
