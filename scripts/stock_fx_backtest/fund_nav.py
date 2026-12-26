"""投資信託の基準価額（運用会社が公開している CSV。鍵なし・無料）と、決めた配分の合成指数。

余剰の「追加の順番表」の判定を、実際に積み立てている投資信託の値そのものに合わせるための道具。
ETF にドル円を掛けた代わりの値と違い、買う物と同じ値で線を見られる。
- 出所: 三菱UFJアセットマネジメントの「設定来データ」CSV（ファンドごとのコード）。
- 合成: 決めた割合を毎営業日そろえ直した形（毎月同じ割合で買い足す積立の、買う物の値動きに当たる）。
  持っている残高の割合は値動きでずれていくので、残高そのものの値動きとは少し違う。
"""
from __future__ import annotations

import io
import subprocess

import pandas as pd

from .data import UA, _cache_path

MUFG_URL = "https://www.am.mufg.jp/fund_file/setteirai/{code}.csv"


def parse_nav_csv(body: bytes) -> tuple[str, pd.DataFrame]:
    """1 行目 = ファンド名、2 行目 = 見出し、3 行目から 日付, 基準価額, 基準価額（分配金再投資）, 分配金, 純資産。"""
    text = body.decode("shift_jis", errors="replace")
    name, _, rest = text.partition("\n")
    df = pd.read_csv(io.StringIO(rest), header=0)
    if df.shape[1] < 3:
        raise RuntimeError("基準価額の表の列が想定と違う")
    out = pd.DataFrame(
        {"px": pd.to_numeric(df.iloc[:, 1], errors="coerce").to_numpy(), "tr": pd.to_numeric(df.iloc[:, 2], errors="coerce").to_numpy()},
        index=pd.to_datetime(df.iloc[:, 0], format="%Y/%m/%d", errors="coerce"),
    )
    out = out[out.index.notna()].dropna().sort_index()
    out = out[~out.index.duplicated(keep="last")]
    if not len(out):
        raise RuntimeError("基準価額が 1 行も読めない")
    return name.strip(), out


def fetch_mufg_nav(code: str, refresh: bool = False) -> tuple[str, pd.DataFrame]:
    """列: px（基準価額）, tr（分配金を再投資した基準価額）。"""
    if not code.isdigit():
        raise ValueError("ファンドのコードは数字")
    path = _cache_path(f"nav_mufg_{code}")
    if not path.exists() or refresh:
        body = subprocess.run(["curl", "-sfL", "--max-time", "30", "-A", UA, MUFG_URL.format(code=code)], capture_output=True, check=True).stdout
        parse_nav_csv(body)  # 読めない中身は保存しない
        path.write_bytes(body)
    return parse_nav_csv(path.read_bytes())


def parse_weights(spec: str) -> dict[str, float]:
    """'252653:2,252634:1' → 合計 1 の割合。"""
    raw: dict[str, float] = {}
    for part in spec.split(","):
        code, _, w = part.strip().partition(":")
        if not code or not w or float(w) <= 0:
            raise ValueError(f"割合の書き方が違う: {part!r}")
        raw[code] = float(w)
    total = sum(raw.values())
    return {k: v / total for k, v in raw.items()}


def blend(series: dict[str, pd.Series], weights: dict[str, float], base: float = 10000.0) -> pd.Series:
    """割合を毎営業日そろえ直した合成の値。全部の系列に値がある日だけ使う（一番新しいファンドの設定日から）。"""
    if set(series) != set(weights):
        raise ValueError("系列と割合の名前が合わない")
    df = pd.DataFrame(series).dropna()
    r = df.pct_change().fillna(0.0)
    w = pd.Series(weights)
    return base * (1.0 + (r[w.index] * w).sum(axis=1)).cumprod()


def load_blend(spec: str, refresh: bool = False) -> dict:
    weights = parse_weights(spec)
    names, px, tr = {}, {}, {}
    for code in weights:
        names[code], df = fetch_mufg_nav(code, refresh)
        px[code], tr[code] = df["px"], df["tr"]
    return {"names": names, "weights": weights, "px": blend(px, weights), "tr": blend(tr, weights)}
