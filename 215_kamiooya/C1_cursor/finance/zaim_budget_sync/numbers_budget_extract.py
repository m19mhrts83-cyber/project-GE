#!/usr/bin/env python3
"""Apple Numbers 予算表 → 中間 CSV (year, month, category_key, amount_yen)。"""

from __future__ import annotations

import argparse
import csv
import re
import subprocess
import sys
from pathlib import Path

import yaml

from column_utils import num_to_col
from mansion_budget_split import mansion_split_records
from plan_layout import (
    SUM_TOLERANCE,
    PlanExtract,
    PlanLayout,
    detect_layout,
    pick_monthly_year,
    split_annual,
)

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_NUMBERS_PATH = Path(
    "/Users/matsunomasaharu2/Library/Mobile Documents/com~apple~Numbers/Documents/Life Plan/260621_松野家FinancePlan.numbers"
)
DEFAULT_MAP_PATH = SCRIPT_DIR / "budget_category_map.yaml"
DEFAULT_SHEET = "シングルインカム年収手取"
DEFAULT_TABLE = "表1.月別予算設定"
CATEGORY_COL = "B"
DATA_START_ROW = 2


def load_mapping(map_path: Path) -> tuple[dict[str, str], list[str]]:
    data = yaml.safe_load(map_path.read_text(encoding="utf-8"))
    exact = {m["numbers"]: m["zaim"] for m in data.get("mappings", [])}
    skip_patterns = list(data.get("skip_patterns", []))
    return exact, skip_patterns


def normalize_numbers_label(raw: str) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip())


def resolve_zaim_category(label: str, exact: dict[str, str], skip_patterns: list[str]) -> str | None:
    label = normalize_numbers_label(label)
    if not label:
        return None
    for pat in skip_patterns:
        if pat in label:
            return None
    if label in exact:
        return exact[label]
    # 表記ゆれ: 先頭数字+ピリオド付きラベルを部分一致
    for numbers_key, zaim in exact.items():
        if numbers_key in label or label in numbers_key:
            return zaim
    return None


def parse_amount(raw: str) -> int | None:
    s = (raw or "").strip()
    if not s or s in {"ERR", "missing value"}:
        return None
    try:
        return int(round(float(s.replace(",", ""))))
    except ValueError:
        return None


def build_applescript(numbers_path: Path, sheet: str, table: str, month_cols: list[str]) -> str:
    cols_literal = "{" + ", ".join(f'"{c}"' for c in month_cols) + "}"
    return f'''
set docPath to POSIX file "{numbers_path}"
tell application "Numbers"
    open docPath
    delay 1
    set theDoc to front document
    set theSheet to sheet "{sheet}" of theDoc
    set theTable to table "{table}" of theSheet
    set rowCount to row count of theTable
    set out to "ROW|" & rowCount & "\\n"
    repeat with r from {DATA_START_ROW} to rowCount
        set catCell to cell ("{CATEGORY_COL}" & (r as text)) of theTable
        try
            set catVal to value of catCell as text
        on error
            set catVal to ""
        end try
        set rowLine to (r as text) & "|" & catVal
        repeat with colL in {cols_literal}
            set c to cell (colL & (r as text)) of theTable
            try
                set v to value of c
                if v is missing value then
                    set t to ""
                else
                    set t to v as text
                end if
            on error
                set t to ""
            end try
            set rowLine to rowLine & "|" & t
        end repeat
        set out to out & rowLine & "\\n"
    end repeat
    return out
end tell
'''


def build_header_applescript(numbers_path: Path, sheet: str, table: str) -> str:
    """1行目の見出しを1列1行で出す。日付は言語設定で書き方が変わるので「@M<月>」にする。"""
    return f'''
set docPath to POSIX file "{numbers_path}"
tell application "Numbers"
    open docPath
    delay 1
    set theTable to table "{table}" of sheet "{sheet}" of front document
    set out to "HEAD\\n"
    repeat with i from 1 to (column count of theTable)
        set t to ""
        try
            set v to value of cell 1 of column i of theTable
            if class of v is date then
                set t to "@M" & ((month of v) as integer)
            else if v is not missing value then
                set t to v as text
            end if
        end try
        if (count of paragraphs of t) > 1 then set t to paragraph 1 of t
        set out to out & i & "|" & t & "\\n"
    end repeat
    return out
end tell
'''


def extract_headers(numbers_path: Path, sheet: str, table: str) -> list[str]:
    proc = subprocess.run(
        ["osascript", "-e", build_header_applescript(numbers_path, sheet, table)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"AppleScript failed: {proc.stderr.strip()}")
    lines = proc.stdout.strip().splitlines()
    if not lines or lines[0] != "HEAD":
        raise RuntimeError("unexpected AppleScript output")
    return [ln.partition("|")[2] for ln in lines[1:] if "|" in ln]


def extract_raw_table(numbers_path: Path, sheet: str, table: str, month_cols: list[str]) -> list[tuple[int, str, list[str]]]:
    script = build_applescript(numbers_path, sheet, table, month_cols)
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"AppleScript failed: {proc.stderr.strip()}")

    lines = [ln for ln in proc.stdout.strip().splitlines() if ln]
    if not lines or not lines[0].startswith("ROW|"):
        raise RuntimeError("unexpected AppleScript output")

    rows: list[tuple[int, str, list[str]]] = []
    for line in lines[1:]:
        parts = line.split("|")
        row_num = int(parts[0])
        category = parts[1]
        values = parts[2:]
        rows.append((row_num, category, values))
    return rows


def rows_to_budget_records(
    raw_rows: list[tuple[int, str, list[str]]],
    year: int,
    exact: dict[str, str],
    skip_patterns: list[str],
) -> tuple[list[dict], list[str]]:
    records: list[dict] = []
    unmapped: list[str] = []

    for _row_num, category_raw, values in raw_rows:
        zaim = resolve_zaim_category(category_raw, exact, skip_patterns)
        if zaim is None:
            if normalize_numbers_label(category_raw):
                unmapped.append(normalize_numbers_label(category_raw))
            continue
        for month_idx, raw_val in enumerate(values, start=1):
            amount = parse_amount(raw_val)
            if amount is None:
                continue
            records.append(
                {
                    "year": year,
                    "month": month_idx,
                    "numbers_category": normalize_numbers_label(category_raw),
                    "category_key": zaim,
                    "amount_yen": amount,
                }
            )
    return records, unmapped


def plan_from_rows(
    raw_rows: list[tuple[int, str, list[str]]],
    layout: PlanLayout,
    years: list[int],
    exact: dict[str, str],
    skip_patterns: list[str],
) -> PlanExtract:
    """raw_rows の値は「月別12列 → 年計の列（年の順）」の並び。

    月別の計画年は月の値のまま、ほかの年は年計を12等分する。見出しに無い年は入れない。
    """
    annual_years = sorted(layout.annual_cols)
    rows: list[tuple[str, str, list[int | None], dict[int, int | None]]] = []
    for _row_num, category_raw, values in raw_rows:
        zaim = resolve_zaim_category(category_raw, exact, skip_patterns)
        if zaim is None:
            continue
        nums = [parse_amount(v) for v in values]
        months, annual = nums[:12], dict(zip(annual_years, nums[12:]))
        rows.append((normalize_numbers_label(category_raw), zaim, months, annual))

    out = PlanExtract(monthly_year=pick_monthly_year([(m, a) for _, _, m, a in rows]))
    for year in years:
        if year not in layout.annual_cols:
            out.missing_years.append(year)
            continue
        if year != out.monthly_year:
            out.annual_only_years.append(year)
        for label, zaim, months, annual in rows:
            total = annual.get(year)
            if year == out.monthly_year:
                amounts = months
                if abs(sum(v or 0 for v in months) - (total or 0)) > SUM_TOLERANCE:
                    out.mismatched.append(label)
            else:
                amounts = split_annual(total) if total is not None else []
            out.records.extend(
                {
                    "year": year,
                    "month": i,
                    "numbers_category": label,
                    "category_key": zaim,
                    "amount_yen": amount,
                }
                for i, amount in enumerate(amounts, start=1)
                if amount is not None
            )
    return out


def extract_plan(
    numbers_path: Path,
    sheet: str,
    table: str,
    years: list[int],
    exact: dict[str, str],
    skip_patterns: list[str],
) -> PlanExtract:
    layout = detect_layout(extract_headers(numbers_path, sheet, table))
    cols = [*layout.month_cols, *(layout.annual_cols[y] for y in sorted(layout.annual_cols))]
    raw = extract_raw_table(numbers_path, sheet, table, [num_to_col(c + 1) for c in cols])
    return plan_from_rows(raw, layout, years, exact, skip_patterns)


def write_csv(records: list[dict], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["year", "month", "numbers_category", "category_key", "amount_yen"]
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Numbers 予算表 → 中間 CSV")
    parser.add_argument("--year", type=int, default=2026, help="予算年度（月別の列がその年の分でなければ止まる）")
    parser.add_argument("--numbers", type=Path, default=DEFAULT_NUMBERS_PATH)
    parser.add_argument("--sheet", default=DEFAULT_SHEET)
    parser.add_argument("--table", default=DEFAULT_TABLE)
    parser.add_argument("--map", type=Path, default=DEFAULT_MAP_PATH)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="出力 CSV（未指定時: 同ディレクトリ budget_YYYY.csv）",
    )
    args = parser.parse_args(argv)

    exact, skip_patterns = load_mapping(args.map)
    layout = detect_layout(extract_headers(args.numbers, args.sheet, args.table))
    month_cols = [num_to_col(c + 1) for c in layout.month_cols]
    annual_cols = [num_to_col(layout.annual_cols[y] + 1) for y in sorted(layout.annual_cols)]
    raw = extract_raw_table(args.numbers, args.sheet, args.table, month_cols + annual_cols)
    monthly_year = plan_from_rows(raw, layout, [], exact, skip_patterns).monthly_year
    if monthly_year != args.year:
        print(
            f"❌ この Numbers の月別予算は {monthly_year}年の分です。{args.year}年の月別はありません（書き出しません）",
            file=sys.stderr,
        )
        return 1
    print(f"📎 {args.year}年度: 1月={month_cols[0]} … 12月={month_cols[11]}")

    raw = [(n, label, values[:12]) for n, label, values in raw]
    records, unmapped = rows_to_budget_records(raw, args.year, exact, skip_patterns)
    records.extend(mansion_split_records(args.year, args.numbers, args.sheet))

    out_path = args.output or (SCRIPT_DIR / f"budget_{args.year}.csv")
    write_csv(records, out_path)

    print(f"✅ {len(records)} 行を書き出し: {out_path}")
    if unmapped:
        unique = sorted(set(unmapped))
        print(f"⚠️  マッピング対象外（{len(unique)} 件）: {', '.join(unique[:8])}{'…' if len(unique) > 8 else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
