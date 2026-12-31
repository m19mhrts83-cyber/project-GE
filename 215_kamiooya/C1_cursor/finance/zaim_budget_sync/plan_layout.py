"""Numbers「表1.月別予算設定」の列の並びを、1行目の見出しから決める。

表の作り:
  - 年計画金額B’17 … B’26 … 年ごとに1列。過去の年はここにしか計画が残らない
  - 日付の見出しが12列続く所 … 月別予算。中身はその年のファイルの計画年1年分だけ（見出しの年は古いまま）

以前は「2026年の1月＝AK、1年で2列ずれる」と数えていたので、過去の年を読むと
月別でない列（統制・区分・実績など）や別の月を拾っていた。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MONTHS = 12
# 月別の合計と年計の差の許し（円）。月ごとの四捨五入の分
SUM_TOLERANCE = 12
_ANNUAL_RE = re.compile(r"^年計画金額B\D?(\d{2})(?!\d)")
_MONTH_RE = re.compile(r"^@M(\d{1,2})$")


@dataclass(frozen=True)
class PlanLayout:
    """列は 0 始まり（A 列＝0）。"""

    month_cols: list[int]
    annual_cols: dict[int, int]


@dataclass
class PlanExtract:
    monthly_year: int
    records: list[dict] = field(default_factory=list)
    annual_only_years: list[int] = field(default_factory=list)
    missing_years: list[int] = field(default_factory=list)
    # 月別の合計が年計と合わない費目（計画年だけ見る）
    mismatched: list[str] = field(default_factory=list)


def detect_layout(headers: list[str]) -> PlanLayout:
    """headers は A 列から順。日付の見出しは「@M1」〜「@M12」で渡す。"""
    annual: dict[int, int] = {}
    for i, h in enumerate(headers):
        m = _ANNUAL_RE.match((h or "").strip())
        if not m:
            continue
        year = 2000 + int(m.group(1))
        if year in annual:
            raise ValueError(f"年計画金額の列が2つあります: {year}年")
        annual[year] = i
    if not annual:
        raise ValueError("年計画金額の列が見つかりません")

    months = [int(m.group(1)) if (m := _MONTH_RE.match((h or "").strip())) else 0 for h in headers]
    want = list(range(1, MONTHS + 1))
    starts = [i for i in range(len(months) - MONTHS + 1) if months[i : i + MONTHS] == want]
    if len(starts) != 1:
        raise ValueError(f"月別の12列が1か所に決まりません（{len(starts)}か所）")
    return PlanLayout(month_cols=[starts[0] + i for i in range(MONTHS)], annual_cols=annual)


def split_annual(total: int) -> list[int]:
    """年計を12か月へ。合計は必ず total に戻る。"""
    base, rem = divmod(total, MONTHS)
    return [base + (1 if i < rem else 0) for i in range(MONTHS)]


def pick_monthly_year(rows: list[tuple[list[int | None], dict[int, int | None]]]) -> int:
    """月別の合計と年計がいちばん多く一致する年＝月別の計画年。同点なら新しい年。

    次の年の年計の列だけ先に足して、月別がまだ前の年のままのファイルを取り違えないため。
    """
    score: dict[int, int] = {}
    for months, annual in rows:
        total = sum(v or 0 for v in months)
        for year, value in annual.items():
            hit = value is not None and total != 0 and abs(total - value) <= SUM_TOLERANCE
            score[year] = score.get(year, 0) + int(hit)
    best = max(score, key=lambda y: (score[y], y), default=None)
    if best is None or score[best] == 0:
        raise ValueError("月別の合計と一致する年計の列がありません（どの年の月別か決められない）")
    return best
