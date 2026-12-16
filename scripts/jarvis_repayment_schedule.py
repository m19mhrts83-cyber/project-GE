#!/usr/bin/env python3
"""返済予定表を出す（買付前・借換えの比べ・金利見直し用）。

標準ライブラリだけで動く純粋な計算。ネットにはつながず、ファイルも読まない。
円は整数。毎月の利息は四捨五入。元利均等の毎回返済額は銀行の慣行どおり円未満を切り捨て、
最終回で残高がちょうど 0 になるよう端数を調整する（元金均等の毎回の元金は四捨五入）。

使い方の例（数字はすべて架空）:

1. 買付前: 3,000万円・年2.0%・30年の元利均等。満室家賃 25万円、目標返済比率 50%
     python3 scripts/jarvis_repayment_schedule.py \\
       --principal 30000000 --rate 2.0 --years 30 --start 2027-04 \\
       --rent-monthly 250000 --target-ratio 0.5

2. 借換えの比べ: 残り 2,000万円・残 20年を、今の 2.5% と借換え先の 1.5% で並べる
     python3 scripts/jarvis_repayment_schedule.py --principal 20000000 --rate 2.5 --years 20 --json
     python3 scripts/jarvis_repayment_schedule.py --principal 20000000 --rate 1.5 --years 20 --json
   （両方の summary.total_interest の差が、借換えで減る利息。諸費用は別に引く）

3. 金利見直し: 1,000万円・年1.0%・25年、3年後に 2.0%、5年後に 2.5% へ上がったら
     python3 scripts/jarvis_repayment_schedule.py \\
       --principal 10000000 --rate 1.0 --years 25 --start 2027-01 \\
       --rate-change 2030-01:2.0 --rate-change 2032-01:2.5 --monthly

返済方法:
  annuity（元利均等・既定）: 毎月の返済額が一定。金利が変わった月から、残高と残期間で月返済を計算し直す。
  level（元金均等）: 毎月の元金が一定。利息は残高に応じて減る。

出力: 既定は Markdown（要約＋年ごとの表）。--monthly で月ごと全行、--csv で CSV、--json で JSON。
不正な入力は日本語のエラーを出して終了コード 2。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

MAX_MONTHS = 600  # 50 年
MAX_RATE = Decimal("30")


class InputError(ValueError):
    """利用者の入力が正しくない時。"""


def yen(value: Decimal) -> int:
    """四捨五入して円の整数にする。"""
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def yen_floor(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_FLOOR))


def monthly_rate(annual_pct: Decimal) -> Decimal:
    return annual_pct / Decimal(100) / Decimal(12)


def annuity_payment(balance: Decimal, annual_pct: Decimal, months: int) -> Decimal:
    """元利均等の月返済（丸める前）。"""
    r = monthly_rate(annual_pct)
    if r == 0:
        return balance / Decimal(months)
    return balance * r / (1 - (1 + r) ** -months)


def annuity_principal_for(payment: Decimal, annual_pct: Decimal, months: int) -> Decimal:
    """元利均等で、月返済 payment に収まる借入額（丸める前）。"""
    r = monthly_rate(annual_pct)
    if r == 0:
        return payment * months
    return payment * (1 - (1 + r) ** -months) / r


def level_principal_for(payment: Decimal, annual_pct: Decimal, months: int) -> Decimal:
    """元金均等で、初回（最大）の月返済が payment に収まる借入額（丸める前）。"""
    r = monthly_rate(annual_pct)
    return payment / (Decimal(1) / Decimal(months) + r)


def parse_ym(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", text.strip())
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise InputError(f"年月は YYYY-MM で書いてください（受け取った値: {text}）")
    return int(m.group(1)), int(m.group(2))


def ym_index(ym: tuple[int, int]) -> int:
    return ym[0] * 12 + (ym[1] - 1)


def ym_label(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def parse_rate(text: str, label: str = "年利") -> Decimal:
    try:
        value = Decimal(str(text).strip().rstrip("%"))
    except Exception:
        raise InputError(f"{label}は数字で書いてください（受け取った値: {text}）") from None
    if not value.is_finite() or value < 0 or value > MAX_RATE:
        raise InputError(f"{label}は 0〜{MAX_RATE}% の範囲で書いてください（受け取った値: {text}）")
    return value


@dataclass
class LoanInput:
    principal: int
    rate: Decimal
    months: int
    method: str = "annuity"
    start: tuple[int, int] | None = None
    rate_changes: list[tuple[tuple[int, int], Decimal]] = field(default_factory=list)
    rent_monthly: int | None = None
    other_monthly: int | None = None
    target_ratio: Decimal | None = None

    def validate(self) -> None:
        if self.principal <= 0:
            raise InputError("借入額（--principal）は 1 円以上にしてください")
        if not 1 <= self.months <= MAX_MONTHS:
            raise InputError(f"返済期間は 1〜{MAX_MONTHS} か月（50年）の範囲にしてください")
        if self.method not in ("annuity", "level"):
            raise InputError("返済方法（--method）は annuity（元利均等）か level（元金均等）です")
        if self.rate_changes and self.start is None:
            raise InputError("金利の変更（--rate-change）を使う時は、初回返済月（--start YYYY-MM）も入れてください")
        if self.rent_monthly is not None and self.rent_monthly <= 0:
            raise InputError("月家賃（--rent-monthly）は 1 円以上にしてください")
        if self.other_monthly is not None and self.other_monthly < 0:
            raise InputError("他の借入の月返済（--other-monthly）は 0 円以上にしてください")
        if self.target_ratio is not None:
            if self.rent_monthly is None:
                raise InputError("目標の返済比率（--target-ratio）を使う時は、月家賃（--rent-monthly）も入れてください")
            if not (Decimal(0) < self.target_ratio <= Decimal(1)):
                raise InputError("目標の返済比率（--target-ratio）は 0 より大きく 1 以下で書いてください（例: 0.5）")
        if self.start is not None:
            first = ym_index(self.start)
            last = first + self.months - 1
            seen = set()
            for ym, _ in self.rate_changes:
                idx = ym_index(ym)
                if idx in seen:
                    raise InputError(f"金利の変更月 {ym_label(idx)} が重複しています")
                seen.add(idx)
                if not first < idx <= last:
                    raise InputError(
                        f"金利の変更月 {ym_label(idx)} は、2回目の返済月 {ym_label(first + 1)}〜"
                        f"最終回 {ym_label(last)} の間にしてください")


def build_schedule(loan: LoanInput) -> list[dict]:
    """月ごとの行を返す。"""
    loan.validate()
    changes: dict[int, Decimal] = {}
    if loan.start is not None:
        first = ym_index(loan.start)
        for ym, rate in loan.rate_changes:
            changes[ym_index(ym) - first + 1] = rate

    balance = Decimal(loan.principal)
    rate = loan.rate
    n = loan.months
    level_principal = yen(Decimal(loan.principal) / Decimal(n))
    payment = yen_floor(annuity_payment(balance, rate, n))
    rows: list[dict] = []
    for k in range(1, n + 1):
        if k in changes:
            rate = changes[k]
            if loan.method == "annuity":
                payment = yen_floor(annuity_payment(balance, rate, n - k + 1))
        interest = yen(balance * monthly_rate(rate))
        if k == n:
            principal_part = int(balance)
        elif loan.method == "annuity":
            principal_part = min(payment - interest, int(balance))
        else:
            principal_part = min(level_principal, int(balance))
        balance -= principal_part
        rows.append({
            "no": k,
            "month": ym_label(ym_index(loan.start) + k - 1) if loan.start else None,
            "rate": float(rate),
            "payment": principal_part + interest,
            "principal": principal_part,
            "interest": interest,
            "balance": int(balance),
        })
    return rows


def yearly_rows(rows: list[dict]) -> list[dict]:
    out = []
    for i in range(0, len(rows), 12):
        chunk = rows[i:i + 12]
        out.append({
            "year": i // 12 + 1,
            "from": chunk[0]["month"],
            "to": chunk[-1]["month"],
            "payment": sum(r["payment"] for r in chunk),
            "principal": sum(r["principal"] for r in chunk),
            "interest": sum(r["interest"] for r in chunk),
            "balance": chunk[-1]["balance"],
        })
    return out


def ratio(value: int, rent: int) -> float:
    return float((Decimal(value) / Decimal(rent)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def summarize(loan: LoanInput, rows: list[dict]) -> dict:
    first_payment = rows[0]["payment"]
    summary: dict = {
        "principal": loan.principal,
        "rate": float(loan.rate),
        "months": loan.months,
        "method": loan.method,
        "start": rows[0]["month"],
        "monthly_payment": first_payment,
        "max_monthly_payment": max(r["payment"] for r in rows),
        "last_payment": rows[-1]["payment"],
        "total_payment": sum(r["payment"] for r in rows),
        "total_interest": sum(r["interest"] for r in rows),
        "balance_after_years": {
            str(y): (rows[y * 12 - 1]["balance"] if y * 12 <= len(rows) else 0) for y in (1, 5, 10)
        },
    }
    if loan.rate_changes:
        summary["rate_changes"] = [{"from": ym_label(ym_index(ym)), "rate": float(r)}
                                   for ym, r in sorted(loan.rate_changes)]
    if loan.rent_monthly is not None:
        summary["rent_monthly"] = loan.rent_monthly
        summary["repayment_ratio"] = ratio(first_payment, loan.rent_monthly)
        if loan.other_monthly is not None:
            summary["other_monthly"] = loan.other_monthly
            summary["total_repayment_ratio"] = ratio(first_payment + loan.other_monthly, loan.rent_monthly)
    if loan.target_ratio is not None:
        cap = Decimal(loan.rent_monthly) * loan.target_ratio - Decimal(loan.other_monthly or 0)
        cap_yen = max(yen_floor(cap), 0)
        if loan.method == "annuity":
            max_principal = annuity_principal_for(Decimal(cap_yen), loan.rate, loan.months)
        else:
            max_principal = level_principal_for(Decimal(cap_yen), loan.rate, loan.months)
        summary["target"] = {
            "ratio": float(loan.target_ratio),
            "max_monthly_payment": cap_yen,
            "max_principal": max(yen_floor(max_principal), 0),
            "includes_other_monthly": loan.other_monthly is not None,
        }
    return summary


def compute(loan: LoanInput) -> dict:
    rows = build_schedule(loan)
    return {"summary": summarize(loan, rows), "yearly": yearly_rows(rows), "monthly": rows}


# ---- 出力 ----

METHOD_LABEL = {"annuity": "元利均等", "level": "元金均等"}


def fmt_yen(v: int) -> str:
    return f"{v:,}円"


def fmt_pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def render_markdown(result: dict, monthly: bool = False) -> str:
    s = result["summary"]
    years, rem = divmod(s["months"], 12)
    term = f"{years}年" + (f"{rem}か月" if rem else "")
    lines = ["# 返済予定表", "", "## 要約", ""]
    lines.append(f"- 借入額: {fmt_yen(s['principal'])}／年利 {s['rate']:g}%／{term}（{s['months']}回）／{METHOD_LABEL[s['method']]}")
    if s.get("start"):
        lines.append(f"- 初回返済月: {s['start']}")
    for c in s.get("rate_changes", []):
        lines.append(f"- 金利の変更: {c['from']} から年利 {c['rate']:g}%")
    label = "月返済（初回）" if s["method"] == "level" or s.get("rate_changes") else "月返済"
    lines.append(f"- {label}: {fmt_yen(s['monthly_payment'])}")
    if s["method"] == "annuity" and not s.get("rate_changes"):
        if s["last_payment"] != s["monthly_payment"]:
            lines.append(f"- 最終回: {fmt_yen(s['last_payment'])}（端数の調整）")
    elif s["max_monthly_payment"] != s["monthly_payment"]:
        lines.append(f"- 月返済（最大）: {fmt_yen(s['max_monthly_payment'])}")
    lines.append(f"- 総返済: {fmt_yen(s['total_payment'])}")
    lines.append(f"- 利息総額: {fmt_yen(s['total_interest'])}")
    if "repayment_ratio" in s:
        lines.append(f"- 返済比率（この借入÷満室家賃 {fmt_yen(s['rent_monthly'])}）: {fmt_pct(s['repayment_ratio'])}")
    if "total_repayment_ratio" in s:
        lines.append(f"- 全体の返済比率（他の借入 {fmt_yen(s['other_monthly'])} を含む）: {fmt_pct(s['total_repayment_ratio'])}")
    b = s["balance_after_years"]
    lines.append(f"- 残高: 1年後 {fmt_yen(b['1'])}／5年後 {fmt_yen(b['5'])}／10年後 {fmt_yen(b['10'])}")
    if "target" in s:
        t = s["target"]
        note = "（他の借入の月返済を差し引いた枠）" if t["includes_other_monthly"] else ""
        lines.append(f"- 返済比率 {fmt_pct(t['ratio'])} に収まる月返済の上限: {fmt_yen(t['max_monthly_payment'])}{note}")
        lines.append(f"- 同じ金利・期間での借入額の上限: {fmt_yen(t['max_principal'])}")
    lines.append("")
    if monthly:
        lines += ["## 月ごと", "", "| 回 | 年月 | 年利 | 返済額 | 元金 | 利息 | 残高 |", "|---:|---|---:|---:|---:|---:|---:|"]
        for r in result["monthly"]:
            lines.append(f"| {r['no']} | {r['month'] or '-'} | {r['rate']:g}% | {r['payment']:,} | "
                         f"{r['principal']:,} | {r['interest']:,} | {r['balance']:,} |")
    else:
        lines += ["## 年ごと", "", "| 年 | 期間 | 返済額 | 元金 | 利息 | 年末残高 |", "|---:|---|---:|---:|---:|---:|"]
        for r in result["yearly"]:
            period = f"{r['from']}〜{r['to']}" if r["from"] else "-"
            lines.append(f"| {r['year']} | {period} | {r['payment']:,} | {r['principal']:,} | "
                         f"{r['interest']:,} | {r['balance']:,} |")
    return "\n".join(lines) + "\n"


def render_csv(result: dict, monthly: bool = False) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    if monthly:
        w.writerow(["回", "年月", "年利%", "返済額", "元金", "利息", "残高"])
        for r in result["monthly"]:
            w.writerow([r["no"], r["month"] or "", f"{r['rate']:g}", r["payment"], r["principal"], r["interest"], r["balance"]])
    else:
        w.writerow(["年", "開始月", "終了月", "返済額", "元金", "利息", "年末残高"])
        for r in result["yearly"]:
            w.writerow([r["year"], r["from"] or "", r["to"] or "", r["payment"], r["principal"], r["interest"], r["balance"]])
    return buf.getvalue()


def render_json(result: dict, monthly: bool = False) -> str:
    out = {"summary": result["summary"], "yearly": result["yearly"]}
    if monthly:
        out["monthly"] = result["monthly"]
    return json.dumps(out, ensure_ascii=False, indent=2) + "\n"


# ---- CLI ----

class JapaneseArgumentParser(argparse.ArgumentParser):
    def error(self, message: str):  # noqa: D401
        self.print_usage(sys.stderr)
        self.exit(2, f"エラー: 引数が正しくありません（{message}）\n")


def build_parser() -> argparse.ArgumentParser:
    p = JapaneseArgumentParser(
        description="返済予定表（元利均等・元金均等）を出す。計算だけでネットにはつながない。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--principal", required=True, help="借入額（円）")
    p.add_argument("--rate", required=True, help="年利（%%）。例: 2.0")
    term = p.add_mutually_exclusive_group(required=True)
    term.add_argument("--years", help="返済期間（年）")
    term.add_argument("--months", help="返済期間（か月）")
    p.add_argument("--method", default="annuity", choices=["annuity", "level"],
                   help="annuity=元利均等（既定）、level=元金均等")
    p.add_argument("--start", help="初回返済月 YYYY-MM（省略可）")
    p.add_argument("--rate-change", action="append", default=[], metavar="YYYY-MM:年利",
                   help="その月から年利を変える（複数可。--start が必要）")
    p.add_argument("--rent-monthly", help="満室の月家賃（円）。返済比率を出す")
    p.add_argument("--other-monthly", help="他の借入の月返済の合計（円）。全体の返済比率を出す")
    p.add_argument("--target-ratio", help="目標の返済比率（例: 0.5）。月返済と借入額の上限を出す")
    p.add_argument("--monthly", action="store_true", help="月ごと全行を出す")
    fmt = p.add_mutually_exclusive_group()
    fmt.add_argument("--csv", action="store_true", help="CSV で出す")
    fmt.add_argument("--json", action="store_true", help="JSON で出す")
    return p


def parse_int(text: str | None, label: str) -> int | None:
    if text is None:
        return None
    cleaned = str(text).replace(",", "").replace("_", "").strip()
    if not re.fullmatch(r"-?\d+", cleaned):
        raise InputError(f"{label}は整数で書いてください（受け取った値: {text}）")
    return int(cleaned)


def loan_from_args(args: argparse.Namespace) -> LoanInput:
    if args.years is not None:
        years = parse_int(args.years, "返済期間（--years）")
        months = years * 12
    else:
        months = parse_int(args.months, "返済期間（--months）")
    rate_changes = []
    for item in args.rate_change:
        if ":" not in item:
            raise InputError(f"--rate-change は YYYY-MM:年利 で書いてください（受け取った値: {item}）")
        ym_text, rate_text = item.split(":", 1)
        rate_changes.append((parse_ym(ym_text), parse_rate(rate_text, "変更後の年利")))
    target = None
    if args.target_ratio is not None:
        try:
            target = Decimal(args.target_ratio.strip())
        except Exception:
            raise InputError(f"目標の返済比率は数字で書いてください（受け取った値: {args.target_ratio}）") from None
        if not target.is_finite():
            raise InputError(f"目標の返済比率は数字で書いてください（受け取った値: {args.target_ratio}）")
    return LoanInput(
        principal=parse_int(args.principal, "借入額（--principal）"),
        rate=parse_rate(args.rate),
        months=months,
        method=args.method,
        start=parse_ym(args.start) if args.start else None,
        rate_changes=rate_changes,
        rent_monthly=parse_int(args.rent_monthly, "月家賃（--rent-monthly）"),
        other_monthly=parse_int(args.other_monthly, "他の借入の月返済（--other-monthly）"),
        target_ratio=target,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = compute(loan_from_args(args))
    except InputError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
    if args.json:
        sys.stdout.write(render_json(result, args.monthly))
    elif args.csv:
        sys.stdout.write(render_csv(result, args.monthly))
    else:
        sys.stdout.write(render_markdown(result, args.monthly))
    return 0


if __name__ == "__main__":
    sys.exit(main())
