"""無料の日足データの取得・修復・キャッシュ（yfinance・FRED の公開 CSV。従量課金の API は使わない）。

キャッシュはリポの外（既定 ~/.cache/stock_fx_backtest）。環境変数 SFB_CACHE で変えられる。

無料データの傷と、ここでしている修復（2026-12-13 に実データで確認した物）:
1. ETF の値段の桁ずれ: 分割の前後で値が 10 倍・100 倍ずれた日がある（例 1306 の 2015-01、2026-03）。
   → 前日比がほぼ 10 の累乗の日を「桁ずれ」とみなし、それより前を同じ倍率でそろえる。
2. 分配金・配当の桁ずれ: 利回りが 1 回で 6% を超える記録は 10 で割って直す（例 1306 の 2015-07）。
3. ETF の古い分配金が無い（2012年以前）: 年 1 回 7 月に ETF_IMPUTED_YIELD を仮置きする（推測）。
4. Yahoo の「調整後終値」は上の傷でマイナスになる銘柄があるので使わず、
   修復後の終値と配当から、配当込みの値（close）を自分で作る。px_close は配当を含まない値。
"""
from __future__ import annotations

import io
import math
import os
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

CACHE = Path(os.environ.get("SFB_CACHE", Path.home() / ".cache" / "stock_fx_backtest"))
UA = "Mozilla/5.0 (compatible; research-backtest/0.1)"
ETF_IMPUTED_YIELD = 0.018  # 分配金の記録が無い年の仮置き（年1回・7月）。推測。
DIV_SANE_MAX = 0.06  # 1回の配当利回りがこれを超えたら桁ずれとみなす


def _cache_path(name: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    return CACHE / f"{name.replace('=', '_').replace('^', '_')}.csv"


def pow10_jump(ratio: float, tol: float = 0.08) -> int:
    """前日比がほぼ 10^k（k≠0）なら k、そうでなければ 0。"""
    if not (ratio > 0) or math.isnan(ratio):
        return 0
    lg = math.log10(ratio)
    k = round(lg)
    return k if k != 0 and abs(lg - k) < tol else 0


def repair_scale(df: pd.DataFrame, cols=("Open", "High", "Low", "Close")) -> tuple[pd.DataFrame, list[tuple[str, int]]]:
    """桁ずれの修復。最新の桁を正として、ずれた日より前を 10^k 倍する。"""
    close = df["Close"].to_numpy(float)
    scale = np.ones(len(df))
    fixes: list[tuple[str, int]] = []
    cum = 1.0
    for i in range(len(df) - 1, 0, -1):
        scale[i] = cum
        k = pow10_jump(close[i] / close[i - 1]) if close[i - 1] > 0 else 0
        if k:
            cum *= 10.0 ** k
            fixes.append((str(df.index[i].date()), k))
    scale[0] = cum
    out = df.copy()
    for c in cols:
        out[c] = out[c] * scale
    return out, fixes


def repair_dividends(div: pd.Series, close: pd.Series) -> tuple[pd.Series, list[str]]:
    """配当の桁ずれを利回りで直す。"""
    prev = close.shift(1)
    out = div.copy()
    fixes: list[str] = []
    for d in div[div > 0].index:
        p = prev.get(d)
        if p is None or not (p > 0):
            continue
        a = float(div[d])
        n = 0
        while a / p > DIV_SANE_MAX and n < 4:
            a /= 10.0
            n += 1
        if n:
            fixes.append(str(d.date()))
            out[d] = a
    return out, fixes


def impute_etf_dividends(div: pd.Series, close: pd.Series) -> tuple[pd.Series, list[int]]:
    """最初の分配金の記録より前の年に、7月の最初の営業日で仮の分配金を置く。"""
    paid = div[div > 0]
    first_year = paid.index[0].year if len(paid) else close.index[-1].year + 1
    out = div.copy()
    years: list[int] = []
    for y in sorted(set(close.index.year)):
        if y >= first_year:
            break
        july = close[(close.index.year == y) & (close.index.month == 7)]
        if len(july) < 2:
            continue
        d = july.index[1]
        out[d] = float(close.shift(1)[d]) * ETF_IMPUTED_YIELD
        years.append(y)
    return out, years


def total_return_factor(close: pd.Series, div: pd.Series) -> pd.Series:
    """配当落ち日より前の値に掛ける係数（配当を再投資した扱い）。"""
    prev = close.shift(1)
    step = pd.Series(1.0, index=close.index)
    ex = div[div > 0].index
    step.loc[ex] = (1 - div.loc[ex] / prev.loc[ex]).clip(lower=0.5)
    # ある日の係数 = その日より後の配当落ちの積
    return step.iloc[::-1].cumprod().iloc[::-1].shift(-1).fillna(1.0)


def fetch_symbol(symbol: str, start: str = "2004-01-01", refresh: bool = False, etf: bool = False, repair: bool = True) -> pd.DataFrame:
    """1銘柄の日足。列: open, high, low, close（配当込み）, px_close（配当なし・分割調整済み）, dividend, volume。"""
    path = _cache_path(symbol)
    if path.exists() and not refresh:
        return pd.read_csv(path, index_col=0, parse_dates=True)
    import yfinance as yf

    last_err: Exception | None = None
    raw = None
    for attempt in range(3):
        try:
            raw = yf.Ticker(symbol).history(start=start, auto_adjust=False, actions=True)
            if len(raw):
                break
        except Exception as e:  # noqa: BLE001
            last_err = e
        time.sleep(1.5 * (attempt + 1))
    if raw is None or not len(raw):
        raise RuntimeError(f"取得できません: {symbol}: {last_err}")
    raw = raw.dropna(subset=["Close"])
    raw = raw[raw["Close"] > 0]
    raw.index = pd.to_datetime(raw.index).tz_localize(None).normalize()
    raw = raw[~raw.index.duplicated(keep="last")].sort_index()
    # 金利・為替の系列は 0 近くで 10 倍動くことが本当にあるので、桁ずれの修復は株・ETF だけ
    fixed, scale_fixes = repair_scale(raw) if repair else (raw, [])
    # 米国株は大きな特別配当が本当にあるので（例: 1回で 7〜10%）、配当の桁の修復も東証の銘柄だけ
    div, div_fixes = repair_dividends(raw["Dividends"].fillna(0.0), fixed["Close"]) if repair else (raw["Dividends"].fillna(0.0), [])
    imputed: list[int] = []
    if etf:
        div, imputed = impute_etf_dividends(div, fixed["Close"])
    f = total_return_factor(fixed["Close"], div)
    op = fixed["Open"].where(fixed["Open"] > 0, fixed["Close"])
    df = pd.DataFrame(
        {
            "open": op * f,
            "high": fixed["High"] * f,
            "low": fixed["Low"] * f,
            "close": fixed["Close"] * f,
            "px_close": fixed["Close"],
            "dividend": div,
            "volume": raw["Volume"],
        }
    )
    if scale_fixes or div_fixes or imputed:
        print(f"# 修復 {symbol}: 桁ずれ {scale_fixes} / 配当の桁 {div_fixes} / 分配金の仮置き年 {imputed}", flush=True)
    df.to_csv(path)
    return df


def load_panel(symbols: list[str], start: str = "2004-01-01", refresh: bool = False, etfs: set[str] | None = None) -> dict:
    """open / close / px_close / dividend / volume の横持ち（日付 × 銘柄）。取れない銘柄は飛ばして知らせる。"""
    etfs = etfs or set()
    frames: dict[str, pd.DataFrame] = {}
    missing: list[str] = []
    for sym in symbols:
        try:
            frames[sym] = fetch_symbol(sym, start=start, refresh=refresh, etf=sym in etfs)
        except Exception as e:  # noqa: BLE001
            print(f"# 取得失敗 {sym}: {e}")
            missing.append(sym)
    out: dict = {}
    for col in ("open", "close", "px_close", "dividend", "volume"):
        out[col] = pd.DataFrame({s: f[col] for s, f in frames.items()}).sort_index()
    out["missing"] = missing
    return out


def fetch_fred(series_id: str, refresh: bool = False) -> pd.Series:
    """FRED の公開 CSV（鍵なし）。"""
    path = _cache_path(f"fred_{series_id}")
    if not path.exists() or refresh:
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=25) as resp:
            path.write_bytes(resp.read())
    df = pd.read_csv(io.StringIO(path.read_text()), index_col=0, parse_dates=True)
    s = pd.to_numeric(df.iloc[:, 0], errors="coerce").dropna()
    s.name = series_id
    return s
