"""KURASHIFT: 費目の αβγδ の印と区分（ライフプラン・年度サマリー・履歴取込で共用）。

正しい区分は Zaim の明細のカテゴリ先頭の印（例「γ.6.2C 自己投資」の γ）。
費目名からの推測（guess_abg）は、印が無い時だけに使う。
画面側の推測は apps/trade-desk/lib/abgClassify.ts の guessAbg で、同じ規則にそろえる
（scripts/tests/test_jarvis_kurashift_abg.py と lib/abgClassify.selftest.ts が同じ見本で確かめる）。
"""
from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Mapping

# サマリー CSV の印の列。Numbers へ貼る4列の並びを変えないため、最後の列に置く
MARK_COLUMN = "印"
MARK_BUCKET = {"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta_re", "ε": "other"}
_MARK_RE = re.compile(r"^([αβγδε])[.．]?\s*")
_AI_CONSULT_INCOME_RE = re.compile(r"事業収入.*AIコンサル")


def split_mark(category: str | None) -> tuple[str, str]:
    """「β.2C.食費」→ ("β", "2C.食費")。印が無ければ ("", 元の名前)。"""
    c = (category or "").strip()
    m = _MARK_RE.match(c)
    return (m.group(1), c[m.end():].strip()) if m else ("", c)


def is_total_row(category: str | None) -> bool:
    return (category or "").strip().startswith("合計")


def is_ai_consult_income(category: str | None) -> bool:
    """AIコンサルの収入（Zaim「21 事業収入(AIコンサル)」、前の名前は「19.5 事業収入(AIコンサル)」）。家計の収入。

    Zaim の番号は付け直しで変わるので、名前だけで見分ける（今の 19.5 は保険金、21F は支出）。
    画面側は apps/trade-desk/lib/aiConsultIncome.ts で、同じ規則にそろえる。支出の 21F は δ のまま。
    """
    return bool(_AI_CONSULT_INCOME_RE.search(category or ""))


def guess_abg(name: str) -> str:
    """印の無い費目を名前から推測する。実際の Zaim の印（2022〜2026年）と同じ結果になる規則。"""
    c = (name or "").strip()
    if not c or is_total_row(c):
        return "other"
    if c.startswith("0.") or is_ai_consult_income(c):
        return "income"
    if c.startswith("19") or any(x in c for x in ("不動産", "賃貸", "不労所得")):
        return "delta_re"
    if c.startswith("21") or "AIリスキリング" in c or "AIコンサル" in c:
        return "delta_re"
    if c.startswith("6.2") or "自己投資" in c:
        return "gamma"
    if c.startswith("B.") or "投資" in c:
        return "alpha"
    if c.startswith(("10.3", "13.1")) or "学資" in c or "生命保険" in c:
        return "alpha"
    if c.startswith("10.2") or "こども教育" in c or "こども学費" in c:
        return "gamma"
    if "会社費用" in c:
        return "other" if "収入" in c else "beta"
    if re.match(r"^[A-Z]\.", c) or "借換" in c or "株売却" in c:
        return "other"
    if re.match(r"^\d", c) or any(
        x in c for x in ("住まい", "食費", "水道", "通信", "医療", "交通", "保険", "帰省")
    ):
        return "beta"
    return "other"


def classify_abg(category: str | None, mark: str | None = None) -> str:
    """区分。mark（明細の印）→ 名前の先頭の印 → 名前からの推測、の順。AIコンサルの収入だけは先に決める。"""
    if is_ai_consult_income(category):
        return "income"
    own, name = split_mark(category)
    return MARK_BUCKET.get((mark or "").strip()) or MARK_BUCKET.get(own) or guess_abg(name)


def marks_from_zaim_csv(path: Path) -> dict[str, str]:
    """Zaim の明細 CSV から {印を外した費目名: 印}。同じ費目に複数の印があれば多い方。"""
    seen: dict[str, Counter[str]] = defaultdict(Counter)
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if (row.get("集計の設定") or "").strip() == "集計に含めない":
                continue
            mark, name = split_mark(row.get("カテゴリ"))
            if mark:
                seen[name][mark] += 1
    return {name: c.most_common(1)[0][0] for name, c in seen.items()}


def zaim_raw_csv_beside(summary_path: Path, year: int) -> Path | None:
    p = summary_path.parent / f"Zaim.{year}年度.csv"
    return p if p.is_file() else None


def summary_marks(summary_path: Path, year: int) -> tuple[dict[str, str], str]:
    """サマリー CSV の費目の印と、その出どころ（summary / raw / none）。

    印の列が無い古いサマリーは、同じフォルダの明細 CSV から補う。
    """
    with summary_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if MARK_COLUMN in (reader.fieldnames or []):
            rows: Mapping[str, str] = {
                split_mark(r.get("カテゴリ"))[1]: (r.get(MARK_COLUMN) or "").strip() for r in reader
            }
            return {k: v for k, v in rows.items() if v}, "summary"
    raw = zaim_raw_csv_beside(summary_path, year)
    return (marks_from_zaim_csv(raw), "raw") if raw else ({}, "none")
