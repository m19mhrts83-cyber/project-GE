"""日銀・FOMC・米雇用統計の日付（公開の予定表から作る。events.csv に保存して検証を再現できるようにする）。

  python -m stock_fx_backtest.events   # 公式ページを読み直して events.csv を作り直す

出所:
- FOMC: https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm と fomchistoricalYYYY.htm
  2019年以降は記者会見のある会合日、2018年以前は声明の日（臨時の声明が少し混ざる）。
- 日銀: https://www.boj.or.jp/mopo/mpmdeci/mpr_YYYY/index.htm の決定の公表日。
- 米雇用統計: 毎月の第1金曜で近似（祝日・政府閉鎖でずれた月は合わない。推測を含む）。
"""
from __future__ import annotations

import re
import urllib.request
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
EVENTS_CSV = HERE / "events.csv"
UA = "Mozilla/5.0 (compatible; research-backtest/0.1)"


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def fetch_fomc(first_year: int = 2010) -> list[str]:
    days: set[str] = set()
    cal = _get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm")
    for m in re.findall(r"fomcpresconf(\d{8})", cal):
        if int(m[:4]) >= 2019:
            days.add(m)
    for m in re.findall(r"monetary(\d{8})a", cal):
        if int(m[:4]) >= 2025:  # 記者会見のリンクがまだ無い新しい会合
            days.add(m)
    for y in range(first_year, 2019):
        try:
            html = _get(f"https://www.federalreserve.gov/monetarypolicy/fomchistorical{y}.htm")
        except Exception as e:  # noqa: BLE001
            print(f"# FOMC {y} 読めず: {e}")
            continue
        days.update(re.findall(r"monetary(\d{8})a", html))
    return sorted(f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in days)


def fetch_boj(first_year: int = 2010, last_year: int = 2026) -> list[str]:
    days: set[str] = set()
    for y in range(first_year, last_year + 1):
        try:
            html = _get(f"https://www.boj.or.jp/mopo/mpmdeci/mpr_{y}/index.htm")
        except Exception as e:  # noqa: BLE001
            print(f"# 日銀 {y} 読めず: {e}")
            continue
        for m in re.findall(r"k(\d{6})a", html):
            days.add(f"20{m[:2]}-{m[2:4]}-{m[4:]}")
    return sorted(days)


def nfp_first_fridays(start: str = "2001-01-01", end: str = "2026-12-31") -> list[str]:
    out = []
    for p in pd.period_range(start, end, freq="M"):
        d = p.start_time
        while d.weekday() != 4:
            d += pd.Timedelta(days=1)
        out.append(str(d.date()))
    return out


def build() -> pd.DataFrame:
    rows = [("FOMC", d) for d in fetch_fomc()] + [("BOJ", d) for d in fetch_boj()] + [("NFP", d) for d in nfp_first_fridays()]
    df = pd.DataFrame(rows, columns=["kind", "date"]).drop_duplicates().sort_values(["date", "kind"])
    df.to_csv(EVENTS_CSV, index=False)
    return df


def load() -> pd.DataFrame:
    df = pd.read_csv(EVENTS_CSV, parse_dates=["date"])
    return df


if __name__ == "__main__":
    out = build()
    print(out.groupby("kind")["date"].agg(["count", "min", "max"]))
