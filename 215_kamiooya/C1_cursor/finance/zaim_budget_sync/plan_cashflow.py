"""「<年>月別_資金繰り」シートから、不動産（個人事業・法人）と収入の月別予算を作る。

表1 の「19 マンションローン・管理費」は個人事業と法人が混ざっている。法人の分は資金繰りの表の
法人の支出の行、個人事業の分は表1 の月の値からそれを引いた残り。収入は資金繰りの表にしか無い。

作るのは、このシートがあるファイルの計画年（表1 の月別の年）だけ。ほかの年の行は作らない。
読み方は呼ぶ側の reader（ファイルを直接読む／Numbers.app）をそのまま使う。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from mansion_budget_split import ZAIM_CORPORATE, ZAIM_PERSONAL
from numbers_budget_extract import normalize_numbers_label, parse_amount
from plan_layout import SUM_TOLERANCE

SHEET_FORMAT = "{year}月別_資金繰り"
TABLE = "資金繰り"
# 表1 の行名
REALESTATE_LABEL = "19 マンションローン・管理費"
# 資金繰りの表の行名（前方一致。1行に決まらなければ止まる）
CORP_EXPENSE_LABEL = "うち法人の支出"
# (資金繰りの行名, 画面に出す名前, 費目キー)。キーを 0. で始めると画面で「収入」の区分になる
INCOME_ROWS = (
    ("個人 収入(経常)", "収入 個人(経常)", "0.収入(個人・経常)"),
    ("個人 収入(臨時", "収入 個人(臨時)", "0.収入(個人・臨時)"),
    ("法人 収入(家賃)", "収入 法人(家賃)", "0.収入(法人・家賃)"),
)
# 予算行の series。plan_income は DB のマイグレーションを当てるまで入れられない
EXPENSE_SERIES = "plan"
INCOME_SERIES = "plan_income"
_HEADER_RE = re.compile(r"^(\d{4})年(\d{1,2})月")


def month_columns(header: list[str], year: int) -> list[int]:
    """見出しの日付から、その年の1月〜12月の列（0 始まり）を決める。"""
    found = [
        (int(m.group(2)), i) for i, h in enumerate(header)
        if (m := _HEADER_RE.match((h or "").strip())) and int(m.group(1)) == year
    ]
    if [month for month, _ in found] != list(range(1, 13)):
        raise ValueError(f"資金繰りの見出しに {year}年の1〜12月がそろっていません")
    return [i for _, i in found]


def row_amounts(rows: list[list[str]], label: str, cols: list[int], total_col: int) -> list[int]:
    """行名が label で始まる行の12か月。年計の列と合わなければ止まる。"""
    hits = [r for r in rows if r and normalize_numbers_label(r[0]).startswith(label)]
    if len(hits) != 1:
        raise ValueError(f"資金繰りの行「{label}」が1つに決まりません（{len(hits)}行）")
    row = hits[0]
    amounts = [parse_amount(row[c]) for c in cols]
    total = parse_amount(row[total_col])
    if total is None or any(v is None for v in amounts):
        raise ValueError(f"資金繰りの行「{label}」に読めない金額があります")
    if abs(sum(amounts) - total) > SUM_TOLERANCE:
        raise ValueError(f"資金繰りの行「{label}」の月の合計が年計と違います")
    return amounts


def records_from(realestate: list[int], grid: list[list[str]], year: int) -> list[dict]:
    """realestate は表1 の不動産の12か月、grid は資金繰りの表（1行目が見出し）。"""
    header = grid[0]
    cols = month_columns(header, year)
    totals = [i for i, h in enumerate(header) if (h or "").strip() == "年計"]
    if len(totals) != 1:
        raise ValueError("資金繰りの「年計」の列が1つに決まりません")
    body = grid[1:]

    def rows(name: str, key: str, amounts: list[int], series: str) -> list[dict]:
        return [
            {"year": year, "month": m, "numbers_category": name, "category_key": key,
             "amount_yen": v, "series": series}
            for m, v in enumerate(amounts, start=1)
        ]

    corporate = row_amounts(body, CORP_EXPENSE_LABEL, cols, totals[0])
    personal = [a - c for a, c in zip(realestate, corporate)]
    if any(v < 0 for v in personal):
        raise ValueError("法人の支出が表1 の不動産より大きい月があります")
    out = rows(f"{REALESTATE_LABEL}(個人事業分)", ZAIM_PERSONAL, personal, EXPENSE_SERIES)
    out += rows(f"{REALESTATE_LABEL}(法人分)", ZAIM_CORPORATE, corporate, EXPENSE_SERIES)
    for label, name, key in INCOME_ROWS:
        out += rows(name, key, row_amounts(body, label, cols, totals[0]), INCOME_SERIES)
    return out


def extract_cashflow(reader: Any, path: Path, plan_sheet: str, plan_table: str, year: int) -> list[dict]:
    """資金繰りのシートが無いファイルは [] （これまでどおり、不動産と収入は入れない）。"""
    sheet = SHEET_FORMAT.format(year=year)
    if sheet not in reader.list_sheets(path):
        return []
    plan = reader.extract_plan(path, plan_sheet, plan_table, [year], {REALESTATE_LABEL: ZAIM_PERSONAL}, [])
    realestate = {r["month"]: r["amount_yen"] for r in plan.records}
    if (plan.monthly_year != year or plan.mismatched or len(plan.records) != 12
            or sorted(realestate) != list(range(1, 13))):
        raise ValueError(f"表1 の「{REALESTATE_LABEL}」の {year}年の月別が決まりません")
    grid = [row["cells"] for row in reader.dump_table(path, sheet, TABLE)["grid"]]
    return records_from([realestate[m] for m in range(1, 13)], grid, year)
