#!/usr/bin/env python3
"""日割の元金均等の返済予定表を出す（「年365日の日割・元金均等」の借入向け）。

標準ライブラリだけで動く純粋な計算。ネットにはつながない。円は整数。

数え方（--day-count。既定は first_both_ends）:
  first_both_ends  初回だけ貸付日を含めて数える（貸付日〜初回の約定日を両端）。
                   2回目からは名目の約定日どうし（前回の約定日の翌日〜今回の約定日・片端）。
  one_end          毎回片端（初回も貸付日の翌日から）。
  both_ends        毎回両端。
  actual_debit     休日で翌営業日にずれた「引落の見込み日」どうしを片端で数える。
  どの数え方でも、うるう年も --year-basis（既定 365）で割る。利息は1円未満を切り捨てる
  （--rounding floor が既定。half_up も選べる）。

休日: 土日・12/31〜1/3 と、--holidays で渡した日（YYYY-MM-DD を1行に1つのファイル）を休みとみなし、
  引落の見込み日（expected_debit_date）を翌営業日にずらす。祝日の表は持たないので、
  渡さない祝日は平日として扱う（その行は「試算」の印のまま）。
  actual_debit 以外では、休日でずれても利息の日数・額は名目の約定日で数える。

確定・試算・実績の印（status）:
  実績  --actual で渡した回（回数,引落日,返済額,元金,利息 の CSV）。額は渡した値を出す。
  確定  --official で渡した正式な予定表（回数,約定日,返済額,元金,利息,残高,日数 の CSV）と
        1円まで一致した回。一致しない回は「試算」のまま、違いを mismatches に出す。
  試算  それ以外（この計算だけで出した回）。
  根拠（basis）の欄に、どの数え方・どの資料で出したかを書く。

使い方の例（数字はすべて架空）:
  python3 scripts/jarvis_day_count_schedule.py \\
    --principal 600000 --rate 1.8 --loan-date 2030-04-10 --first-payment 2030-05-25 \\
    --payment-day 25 --payments 60 --first-principal 4000 --principal-per-payment 10000
  … --official official.csv --json     正式な予定表と突き合わせる
  … --day-count one_end                数え方を替えて比べる

出力: 既定は Markdown（要約＋全行）。--csv で CSV、--json で JSON。
終了コード: 0=成功 / 2=入力が正しくない / 3=--official と違う行がある（--strict の時だけ）。
テスト: scripts/tests/test_day_count_schedule.py（架空の条件だけ）
"""
from __future__ import annotations

import argparse
import calendar
import csv
import io
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Iterable, Mapping, Optional

DAY_COUNT_MODES = ("first_both_ends", "one_end", "both_ends", "actual_debit")
DEFAULT_DAY_COUNT = "first_both_ends"
ROUNDING_MODES = {"floor": ROUND_FLOOR, "half_up": ROUND_HALF_UP}
MAX_PAYMENTS = 600


class InputError(ValueError):
    """利用者の入力が正しくない時。"""


@dataclass
class LoanTerms:
    principal: int
    annual_rate_pct: Decimal
    loan_date: date
    first_payment_date: date
    payment_day: int
    total_payments: int
    principal_per_payment: int
    first_principal: Optional[int] = None  # 初回だけ元金が違う時
    day_count: str = DEFAULT_DAY_COUNT
    year_basis: int = 365
    rounding: str = "floor"
    holidays: frozenset = field(default_factory=frozenset)

    def validate(self) -> None:
        if self.principal <= 0:
            raise InputError("元金は1円以上にしてください")
        if not (Decimal("0") <= self.annual_rate_pct <= Decimal("30")):
            raise InputError("年利は 0〜30% にしてください")
        if not (1 <= self.payment_day <= 31):
            raise InputError("約定日は 1〜31 にしてください")
        if not (1 <= self.total_payments <= MAX_PAYMENTS):
            raise InputError(f"回数は 1〜{MAX_PAYMENTS} にしてください")
        if self.principal_per_payment <= 0:
            raise InputError("毎回の元金は1円以上にしてください")
        if self.first_principal is not None and self.first_principal <= 0:
            raise InputError("初回の元金は1円以上にしてください")
        if self.first_payment_date <= self.loan_date:
            raise InputError("初回の約定日は貸付日より後にしてください")
        if self.day_count not in DAY_COUNT_MODES:
            raise InputError(f"数え方は {', '.join(DAY_COUNT_MODES)} のどれかにしてください")
        if self.rounding not in ROUNDING_MODES:
            raise InputError(f"端数は {', '.join(ROUNDING_MODES)} のどれかにしてください")
        if self.year_basis not in (360, 365, 366):
            raise InputError("年の日数は 360・365・366 のどれかにしてください")


@dataclass
class Row:
    number: int
    scheduled_date: str  # 名目の約定日
    expected_debit_date: str  # 休日で翌営業日にずらした引落の見込み日
    days: int
    payment: int
    principal: int
    interest: int
    balance_after: int
    status: str  # 確定 / 試算 / 実績
    basis: str


def add_months(d: date, months: int, day: int) -> date:
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def is_holiday(d: date, holidays: Iterable[date]) -> bool:
    if d.weekday() >= 5:
        return True
    if (d.month == 12 and d.day == 31) or (d.month == 1 and d.day <= 3):
        return True
    return d in holidays


def next_business_day(d: date, holidays: Iterable[date]) -> date:
    hs = set(holidays)
    while is_holiday(d, hs):
        d += timedelta(days=1)
    return d


def scheduled_dates(terms: LoanTerms) -> list:
    return [add_months(terms.first_payment_date, i, terms.payment_day) for i in range(terms.total_payments)]


def count_days(prev: date, cur: date, *, first: bool, mode: str) -> int:
    base = (cur - prev).days
    if mode == "both_ends" or (mode == "first_both_ends" and first):
        return base + 1
    return base


def interest_for(balance: int, terms: LoanTerms, days: int) -> int:
    raw = Decimal(balance) * terms.annual_rate_pct * Decimal(days) / (Decimal(100) * Decimal(terms.year_basis))
    return int(raw.quantize(Decimal("1"), rounding=ROUNDING_MODES[terms.rounding]))


def basis_label(terms: LoanTerms) -> str:
    return f"生成（数え方={terms.day_count}・年{terms.year_basis}日・{terms.rounding}）"


def build_schedule(terms: LoanTerms) -> list:
    """全回の行を出す（印はすべて「試算」。確定・実績は apply_* で付ける）。"""
    terms.validate()
    dates = scheduled_dates(terms)
    debit = [next_business_day(d, terms.holidays) for d in dates]
    rows: list = []
    balance = terms.principal
    prev_nominal = terms.loan_date
    prev_debit = terms.loan_date
    basis = basis_label(terms)
    for i, nominal in enumerate(dates):
        first = i == 0
        if terms.day_count == "actual_debit":
            days = count_days(prev_debit, debit[i], first=first, mode=terms.day_count)
        else:
            days = count_days(prev_nominal, nominal, first=first, mode=terms.day_count)
        interest = interest_for(balance, terms, days)
        if i == len(dates) - 1:
            principal = balance
        elif first and terms.first_principal is not None:
            principal = min(terms.first_principal, balance)
        else:
            principal = min(terms.principal_per_payment, balance)
        balance -= principal
        rows.append(
            Row(
                number=i + 1,
                scheduled_date=nominal.isoformat(),
                expected_debit_date=debit[i].isoformat(),
                days=days,
                payment=principal + interest,
                principal=principal,
                interest=interest,
                balance_after=balance,
                status="試算",
                basis=basis,
            )
        )
        prev_nominal, prev_debit = nominal, debit[i]
    return rows


OFFICIAL_FIELDS = ("payment", "principal", "interest", "balance_after", "days")


def apply_official(rows: list, official: Mapping[int, Mapping[str, int]], label: str = "正式な予定表") -> list:
    """正式な予定表と1円まで一致した回を「確定」にする。違う回の一覧を返す。"""
    mismatches: list = []
    for row in rows:
        ref = official.get(row.number)
        if ref is None:
            continue
        diffs = {
            k: {"official": ref[k], "generated": getattr(row, k)}
            for k in OFFICIAL_FIELDS
            if k in ref and ref[k] is not None and int(ref[k]) != getattr(row, k)
        }
        if diffs:
            mismatches.append({"number": row.number, "diffs": diffs})
        elif row.status != "実績":
            row.status = "確定"
            row.basis = f"{label}と一致（{row.basis}）"
    return mismatches


def apply_actuals(rows: list, actuals: Mapping[int, Mapping[str, object]]) -> list:
    """実績の回を「実績」にし、引落日と額を実績で置く。生成と違う回の一覧を返す。"""
    diffs: list = []
    for row in rows:
        act = actuals.get(row.number)
        if act is None:
            continue
        gen = {"payment": row.payment, "principal": row.principal, "interest": row.interest}
        for k in ("payment", "principal", "interest"):
            if act.get(k) is not None:
                setattr(row, k, int(act[k]))  # type: ignore[arg-type]
        if act.get("debit_date"):
            row.expected_debit_date = str(act["debit_date"])
        changed = {k: {"actual": getattr(row, k), "generated": v} for k, v in gen.items() if getattr(row, k) != v}
        if changed:
            diffs.append({"number": row.number, "diffs": changed})
        row.status = "実績"
        row.basis = "実績（引落）"
    return diffs


def summarize(rows: list) -> dict:
    return {
        "payments": len(rows),
        "total_interest": sum(r.interest for r in rows),
        "total_payment": sum(r.payment for r in rows),
        "max_payment": max((r.payment for r in rows), default=0),
        "last_scheduled_date": rows[-1].scheduled_date if rows else None,
        "status_counts": {s: sum(1 for r in rows if r.status == s) for s in ("確定", "実績", "試算")},
    }


def _int(v: str) -> Optional[int]:
    v = (v or "").strip().replace(",", "")
    return int(v) if v else None


def read_official_csv(path: Path) -> dict:
    """回数,約定日,返済額,元金,利息,残高,日数（見出し行は任意・# の行は飛ばす）。"""
    out: dict = {}
    for rec in csv.reader(io.StringIO(path.read_text(encoding="utf-8"))):
        if not rec or rec[0].strip().startswith("#") or not rec[0].strip().isdigit():
            continue
        rec = rec + [""] * (7 - len(rec))
        out[int(rec[0])] = {
            "payment": _int(rec[2]),
            "principal": _int(rec[3]),
            "interest": _int(rec[4]),
            "balance_after": _int(rec[5]),
            "days": _int(rec[6]),
        }
    return out


def read_actuals_csv(path: Path) -> dict:
    """回数,引落日,返済額,元金,利息（見出し行は任意）。"""
    out: dict = {}
    for rec in csv.reader(io.StringIO(path.read_text(encoding="utf-8"))):
        if not rec or not rec[0].strip().isdigit():
            continue
        rec = rec + [""] * (5 - len(rec))
        out[int(rec[0])] = {
            "debit_date": rec[1].strip() or None,
            "payment": _int(rec[2]),
            "principal": _int(rec[3]),
            "interest": _int(rec[4]),
        }
    return out


def read_holidays(path: Path) -> frozenset:
    days = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            days.add(date.fromisoformat(line))
    return frozenset(days)


def to_markdown(rows: list, summary: dict, mismatches: list) -> str:
    lines = [
        f"- 回数 {summary['payments']}・総利息 {summary['total_interest']:,}円・返済総額 {summary['total_payment']:,}円"
        f"・最大の回 {summary['max_payment']:,}円・最終 {summary['last_scheduled_date']}",
        f"- 印: " + "・".join(f"{k} {v}" for k, v in summary["status_counts"].items()),
    ]
    if mismatches:
        lines.append(f"- 正式な予定表と違う回: {', '.join(str(m['number']) for m in mismatches)}")
    lines += ["", "| 回 | 約定日 | 引落見込み | 日数 | 返済額 | 元金 | 利息 | 残高 | 印 |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(
            f"| {r.number} | {r.scheduled_date} | {r.expected_debit_date} | {r.days} | {r.payment:,} | "
            f"{r.principal:,} | {r.interest:,} | {r.balance_after:,} | {r.status} |"
        )
    return "\n".join(lines)


def to_csv(rows: list) -> str:
    buf = io.StringIO()
    names = list(asdict(rows[0]).keys()) if rows else []
    w = csv.DictWriter(buf, fieldnames=names)
    w.writeheader()
    for r in rows:
        w.writerow(asdict(r))
    return buf.getvalue()


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="日割の元金均等の返済予定表（確定・試算・実績の印つき）")
    ap.add_argument("--principal", type=int, required=True, help="借りた元金（円）")
    ap.add_argument("--rate", type=Decimal, required=True, help="年利（%%）")
    ap.add_argument("--loan-date", type=date.fromisoformat, required=True, help="貸付日 YYYY-MM-DD")
    ap.add_argument("--first-payment", type=date.fromisoformat, required=True, help="初回の約定日 YYYY-MM-DD")
    ap.add_argument("--payment-day", type=int, required=True, help="毎月の約定日（日）")
    ap.add_argument("--payments", type=int, required=True, help="回数")
    ap.add_argument("--principal-per-payment", type=int, required=True, help="毎回の元金（円）")
    ap.add_argument("--first-principal", type=int, help="初回だけ違う元金（円）")
    ap.add_argument("--day-count", choices=DAY_COUNT_MODES, default=DEFAULT_DAY_COUNT)
    ap.add_argument("--year-basis", type=int, default=365)
    ap.add_argument("--rounding", choices=tuple(ROUNDING_MODES), default="floor")
    ap.add_argument("--holidays", type=Path, help="休みの日の一覧（YYYY-MM-DD を1行に1つ）")
    ap.add_argument("--official", type=Path, help="正式な予定表の CSV（回数,約定日,返済額,元金,利息,残高,日数）")
    ap.add_argument("--actual", type=Path, help="実績の CSV（回数,引落日,返済額,元金,利息）")
    ap.add_argument("--strict", action="store_true", help="--official と違う回があれば終了コード 3")
    fmt = ap.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true")
    fmt.add_argument("--csv", action="store_true")
    return ap.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as e:  # argparse の誤りは 2 にそろえる
        return int(e.code or 0)
    try:
        terms = LoanTerms(
            principal=args.principal,
            annual_rate_pct=args.rate,
            loan_date=args.loan_date,
            first_payment_date=args.first_payment,
            payment_day=args.payment_day,
            total_payments=args.payments,
            principal_per_payment=args.principal_per_payment,
            first_principal=args.first_principal,
            day_count=args.day_count,
            year_basis=args.year_basis,
            rounding=args.rounding,
            holidays=read_holidays(args.holidays) if args.holidays else frozenset(),
        )
        rows = build_schedule(terms)
        actual_diffs = apply_actuals(rows, read_actuals_csv(args.actual)) if args.actual else []
        mismatches = apply_official(rows, read_official_csv(args.official)) if args.official else []
    except (InputError, OSError, ValueError) as e:
        print(f"入力エラー: {e}", file=sys.stderr)
        return 2
    summary = summarize(rows)
    if args.json:
        print(json.dumps(
            {"summary": summary, "mismatches": mismatches, "actual_diffs": actual_diffs, "rows": [asdict(r) for r in rows]},
            ensure_ascii=False, indent=2,
        ))
    elif args.csv:
        print(to_csv(rows), end="")
    else:
        print(to_markdown(rows, summary, mismatches))
    if args.strict and mismatches:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
