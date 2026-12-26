"""決算の採点の「仮の売買」の台帳（実際のお金は動かさない。発注もしない）。

  python -m stock_fx_backtest.paper_ledger add --symbol 6954.T --market JP --period 2026年度3Q --decision 仮買い \\
      --announced "2027-01-25 15:30" --material "2027-01-25 16:10" --scored "2027-01-26 08:20" --approved "2027-01-26 12:40" \\
      --band 高い --shelf "B 見張り（初回）"
  python -m stock_fx_backtest.paper_ledger settle     # 約定の日と値段を無料データで埋める
  python -m stock_fx_backtest.paper_ledger report     # 「読み取りの精度・作業時間」と「投資の成績」を分けて出す

決まり（2026-12-13 Astra のレビュー2 の重大4）:
- 仮の買値は「発表・資料の入手・採点の固定・本人の承認」の 4 つの時刻が全部そろった後の、最初の寄り付き。
  1 つでも時刻が空なら約定させない（人の判断より先に値段が決まるのを防ぐ）。
- 見送った銘柄も同じ決まりで「買っていたら」の値段を残す（選んだ物だけ後から良く見せない）。
- 指数（日本株は TOPIX 連動 ETF、米国株は S&P500 の ETF）も、同じ寄り付き・同じ額・同じ通貨で仮に買って並べる。
- 評価は 2 つに分ける: ①読み取りの精度・作業時間 ②投資の成績。①が悪いうちは②を判断に使わない。
- 本人の理由の欄は、本人が言った言葉だけを入れる。AI が補って書かない。
台帳は非公開の場所（既定 ~/.jarvis_reports/stock_paper_ledger/ledger.csv。環境変数 SFB_LEDGER で変えられる）。金額は入れない（1 回 = 1 単位）。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import uuid
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

JST = ZoneInfo("Asia/Tokyo")
MARKETS = {
    "JP": {"tz": JST, "open": time(9, 0), "bench": "1306.T", "currency": "JPY"},
    "US": {"tz": ZoneInfo("America/New_York"), "open": time(9, 30), "bench": "SPY", "currency": "USD"},
}
DECISIONS = ("仮買い", "見送り", "採点だけ")  # 採点だけ = 物差しの会社など、売買の候補にしない物
STAMPS = ("announced_at", "material_at", "scored_at", "approved_at")
FIELDS = [
    "run_id", "symbol", "market", "period", "sector", "decision",
    *STAMPS,
    "band", "total", "total_max", "shelf", "cheap", "pending_items",
    "owner_reason", "ai_minutes", "owner_minutes", "fields_scored", "fields_corrected",
    "fill_session", "fill_price", "bench_symbol", "bench_fill_price", "usdjpy_at_fill", "note",
]


def ledger_path() -> Path:
    return Path(os.environ.get("SFB_LEDGER", Path.home() / ".jarvis_reports" / "stock_paper_ledger" / "ledger.csv")).expanduser()


def parse_local(s: str | None, tz=JST) -> datetime | None:
    """'2027-01-25 15:30' を tz の時刻として読む（空なら None）。入力は日本時間で統一する。"""
    if not s or not s.strip():
        return None
    d = datetime.fromisoformat(s.strip())
    return d.replace(tzinfo=tz) if d.tzinfo is None else d


def ready_time(stamps: dict[str, datetime | None]) -> datetime | None:
    """4 つの時刻が全部そろっていれば、その一番遅い時刻。1 つでも欠けていれば None。"""
    vals = [stamps.get(k) for k in STAMPS]
    if any(v is None for v in vals):
        return None
    return max(vals)


def session_opens(dates, market: str) -> list[datetime]:
    """売買のあった日（日付の並び）を、その市場の寄り付きの時刻にする。"""
    m = MARKETS[market]
    return [datetime.combine(pd.Timestamp(d).date(), m["open"], tzinfo=m["tz"]) for d in dates]


def first_fill_session(stamps: dict[str, datetime | None], opens: list[datetime]) -> datetime | None:
    """4 つの時刻がそろった時刻より「後」の最初の寄り付き（同じ時刻は不可）。そろっていなければ None。"""
    ready = ready_time(stamps)
    if ready is None:
        return None
    for o in sorted(opens):
        if o > ready:
            return o
    return None


def fill_from_prices(stamps: dict[str, datetime | None], open_px: pd.Series, market: str) -> tuple[pd.Timestamp, float] | None:
    """open_px: 日付 → 始値（寄らなかった日は NaN）。そろった後で、始値のある最初の日と、その値段。"""
    px = open_px.dropna()
    px = px[px > 0]
    o = first_fill_session(stamps, session_opens(px.index, market))
    if o is None:
        return None
    d = pd.Timestamp(o.date())
    return d, float(px.loc[d])


def read_ledger(path: Path | None = None) -> list[dict]:
    path = path or ledger_path()
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_ledger(rows: list[dict], path: Path | None = None) -> None:
    path = path or ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})


def new_row(**kw) -> dict:
    if kw.get("market") not in MARKETS:
        raise ValueError("market は JP か US")
    if kw.get("decision") not in DECISIONS:
        raise ValueError(f"decision は {DECISIONS} のどれか")
    row = {k: "" for k in FIELDS}
    row.update({k: ("" if v is None else v) for k, v in kw.items() if k in FIELDS})
    row["run_id"] = kw.get("run_id") or datetime.now(JST).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    row["bench_symbol"] = MARKETS[row["market"]]["bench"]
    return row


def _stamps_of(row: dict) -> dict[str, datetime | None]:
    return {k: parse_local(row.get(k)) for k in STAMPS}


def settle_row(row: dict, open_px: pd.Series, bench_open: pd.Series, usdjpy: pd.Series | None = None) -> dict:
    """約定の日と値段を埋める。採点だけの行・時刻が欠けた行は埋めない。指数は同じ日の始値。"""
    out = dict(row)
    if row["decision"] == "採点だけ":
        out["note"] = (row.get("note") or "") or "採点だけ（仮の売買なし）"
        return out
    hit = fill_from_prices(_stamps_of(row), open_px, row["market"])
    if hit is None:
        return out
    d, px = hit
    # 指数にその日の始値が無ければ、両方とも次にそろう日へ送る（片方だけ別の日の値にしない）
    both = pd.concat([open_px, bench_open], axis=1, keys=["s", "b"], sort=True).dropna()
    both = both[(both["s"] > 0) & (both["b"] > 0)]
    both = both[both.index >= d]
    if not len(both):
        return out
    d = both.index[0]
    out["fill_session"] = str(d.date())
    out["fill_price"] = round(float(both["s"].iloc[0]), 6)
    out["bench_fill_price"] = round(float(both["b"].iloc[0]), 6)
    if usdjpy is not None and row["market"] == "US":
        fx = usdjpy[usdjpy.index <= d]
        if len(fx):
            out["usdjpy_at_fill"] = round(float(fx.iloc[-1]), 4)
    return out


def performance(rows: list[dict], ret_since, fx_ratio=None) -> dict:
    """投資の成績（約定した行だけ）。

    ret_since(symbol, fill_session) → 約定の日の始値から今までの成績（配当込み。小数）。取れなければ None。
    fx_ratio(fill_session) → 今のドル円 ÷ 約定の日のドル円（米国株を円に直すため。無ければ円の欄は出さない）。
    指数との差は同じ通貨・同じ日・同じ額で出す。
    """
    out: dict = {}
    for dec in ("仮買い", "見送り"):
        rs, by_sector, by_period = [], {}, {}
        for r in rows:
            if r["decision"] != dec or not r.get("fill_session"):
                continue
            ret, bret = ret_since(r["symbol"], r["fill_session"]), ret_since(r["bench_symbol"], r["fill_session"])
            if ret is None or bret is None:
                continue
            item = {"symbol": r["symbol"], "ret": ret, "bench": bret, "excess": ret - bret, "excess_jpy": ret - bret}
            if r["market"] == "US" and fx_ratio is not None:
                k = fx_ratio(r["fill_session"])
                if k is not None:
                    item["excess_jpy"] = (ret - bret) * k
            rs.append(item)
            by_sector[r.get("sector") or "不明"] = by_sector.get(r.get("sector") or "不明", 0) + 1
            by_period[r.get("period") or "不明"] = by_period.get(r.get("period") or "不明", 0) + 1
        if not rs:
            out[dec] = {"n": 0}
            continue
        ex = np.array([x["excess"] for x in rs])
        exj = np.array([x["excess_jpy"] for x in rs])
        out[dec] = {
            "n": len(rs),
            "mean_excess_pct": round(float(ex.mean()) * 100, 2),
            "median_excess_pct": round(float(np.median(ex)) * 100, 2),
            "mean_excess_jpy_pct": round(float(exj.mean()) * 100, 2),
            "beat_index_pct": round(float((ex > 0).mean()) * 100, 0),
            "worst_ret_pct": round(float(min(x["ret"] for x in rs)) * 100, 1),
            "by_sector": by_sector,
            "by_period": by_period,
            "note": "配当込みの比べ。売買の費用は入れていない。件数が少ないうちは運と区別できない。同じ期・同じ分野に寄っていないかを by_sector / by_period で見る",
        }
    return out


def reading_quality(rows: list[dict]) -> dict:
    """読み取りの精度・作業時間（投資の成績とは別の物差し）。"""

    def num(r: dict, k: str) -> float | None:
        try:
            return float(r[k]) if r.get(k) not in ("", None) else None
        except ValueError:
            return None

    scored = [r for r in rows if r.get("band")]
    fs = sum(num(r, "fields_scored") or 0 for r in scored)
    fc = sum(num(r, "fields_corrected") or 0 for r in scored)
    ai = [x for x in (num(r, "ai_minutes") for r in scored) if x is not None]
    ow = [x for x in (num(r, "owner_minutes") for r in scored) if x is not None]
    complete = [r for r in rows if r["decision"] != "採点だけ" and ready_time(_stamps_of(r)) is not None]
    tradable = [r for r in rows if r["decision"] != "採点だけ"]
    return {
        "n_scored": len(scored),
        "n_pending_band": sum(1 for r in scored if r["band"] == "保留"),
        "fields_scored": int(fs),
        "fields_corrected_by_owner": int(fc),
        "correction_rate_pct": round(fc / fs * 100, 1) if fs else None,
        "ai_minutes_median": float(np.median(ai)) if ai else None,
        "owner_minutes_median": float(np.median(ow)) if ow else None,
        "owner_minutes_total": float(sum(ow)) if ow else None,
        "rows_with_all_four_timestamps": f"{len(complete)}/{len(tradable)}",
        "decisions": {d: sum(1 for r in rows if r["decision"] == d) for d in DECISIONS},
        "owner_reason_filled": sum(1 for r in rows if (r.get("owner_reason") or "").strip()),
    }


def _load_open(symbol: str, market: str) -> pd.DataFrame:
    """無料データを取り直す。raw_open = 配当で調整していない始値（台帳に残す値段。後から変わらない）。"""
    from .data import drop_untraded, fetch_symbol

    f = fetch_symbol(symbol, refresh=True, repair=market == "JP", etf=symbol == "1306.T", tag="_paper")
    f, _ = drop_untraded(f)
    f = f.copy()
    f["raw_open"] = f["open"] * f["px_close"] / f["close"]
    return f


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    for k in ("symbol", "market", "period", "decision"):
        a.add_argument(f"--{k}", required=True)
    for k in ("sector", "announced", "material", "scored", "approved", "band", "total", "total-max", "shelf", "cheap", "pending-items", "owner-reason", "ai-minutes", "owner-minutes", "fields-scored", "fields-corrected", "note"):
        a.add_argument(f"--{k}", default="")
    sub.add_parser("settle")
    sub.add_parser("report")
    args = ap.parse_args()
    rows = read_ledger()
    if args.cmd == "add":
        kw = {k.replace("-", "_"): v for k, v in vars(args).items() if k != "cmd"}
        for k in ("announced", "material", "scored", "approved"):
            kw[f"{k}_at"] = kw.pop(k)
        row = new_row(**kw)
        rows.append(row)
        write_ledger(rows)
        print(f"# 追加: {row['run_id']} {row['symbol']} {row['decision']}（そろった時刻: {ready_time(_stamps_of(row))}）")
        return 0
    if args.cmd == "settle":
        cache: dict[str, pd.DataFrame] = {}

        def get(sym: str, market: str) -> pd.DataFrame:
            if sym not in cache:
                cache[sym] = _load_open(sym, market)
            return cache[sym]

        from . import fx

        usd = fx.load_usdjpy()[0]["px"]
        done = 0
        for i, r in enumerate(rows):
            if r.get("fill_price") or r["decision"] == "採点だけ" or ready_time(_stamps_of(r)) is None:
                continue
            new = settle_row(r, get(r["symbol"], r["market"])["raw_open"], get(r["bench_symbol"], r["market"])["raw_open"], usd)
            done += int(bool(new.get("fill_price")))
            rows[i] = new
        write_ledger(rows)
        print(f"# 約定を埋めた行: {done}")
        return 0
    frames: dict[str, pd.DataFrame] = {}

    def ret_since(sym: str, day: str) -> float | None:
        market = "JP" if sym.endswith(".T") else "US"
        if sym not in frames:
            frames[sym] = _load_open(sym, market)
        f = frames[sym]
        d = pd.Timestamp(day)
        if d not in f.index or np.isnan(f["open"].loc[d]):
            return None
        return float(f["close"].iloc[-1] / f["open"].loc[d] - 1)

    from . import fx

    usd = fx.load_usdjpy()[0]["px"]

    def fx_ratio(day: str) -> float | None:
        past = usd[usd.index <= pd.Timestamp(day)]
        return float(usd.iloc[-1] / past.iloc[-1]) if len(past) else None

    print(json.dumps({"①読み取りの精度・作業時間": reading_quality(rows), "②投資の成績": performance(rows, ret_since, fx_ratio)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
