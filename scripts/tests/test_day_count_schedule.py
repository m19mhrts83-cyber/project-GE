"""jarvis_day_count_schedule のテスト（架空の条件だけ・通信なし）。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_day_count_schedule as s  # noqa: E402

# 架空: 60万円・年1.8%・貸付 2030-04-10・初回 2030-05-25・毎月25日・12回・初回元金4万・以後5万
TERMS = s.LoanTerms(
    principal=600_000,
    annual_rate_pct=Decimal("1.8"),
    loan_date=date(2030, 4, 10),
    first_payment_date=date(2030, 5, 25),
    payment_day=25,
    total_payments=12,
    principal_per_payment=50_000,
    first_principal=40_000,
)


class DayCountTest(unittest.TestCase):
    def test_default_first_period_counts_loan_date(self) -> None:
        rows = s.build_schedule(TERMS)
        # 4/10〜5/25 は片端で45日。初回だけ貸付日を含めて46日
        self.assertEqual(rows[0].days, 46)
        # 600,000 × 1.8% × 46 ÷ 365 = 1,361.09… → 切り捨て 1,361
        self.assertEqual(rows[0].interest, 1361)
        self.assertEqual(rows[0].payment, 41_361)
        # 2回目は名目の約定日どうしの片端（5/25→6/25 = 31日）。560,000 × 1.8% × 31 ÷ 365 = 856.1… → 856
        self.assertEqual(rows[1].days, 31)
        self.assertEqual(rows[1].interest, 856)

    def test_modes_are_switchable(self) -> None:
        one_end = s.build_schedule(replace(TERMS, day_count="one_end"))
        both = s.build_schedule(replace(TERMS, day_count="both_ends"))
        self.assertEqual(one_end[0].days, 45)
        self.assertEqual(one_end[0].interest, 1331)  # 1,331.5… → 切り捨て
        self.assertEqual(both[1].days, 32)
        # 2回目以降は first_both_ends と one_end で同じ
        default = s.build_schedule(TERMS)
        self.assertEqual([r.interest for r in default[1:]], [r.interest for r in one_end[1:]])

    def test_half_up_rounding(self) -> None:
        rows = s.build_schedule(replace(TERMS, day_count="one_end", rounding="half_up"))
        self.assertEqual(rows[0].interest, 1332)

    def test_balance_reaches_zero_and_principal_split(self) -> None:
        rows = s.build_schedule(TERMS)
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[-1].balance_after, 0)
        self.assertEqual(sum(r.principal for r in rows), 600_000)
        self.assertEqual(rows[-1].principal, 600_000 - 40_000 - 50_000 * 10)
        self.assertTrue(all(r.status == "試算" for r in rows))

    def test_leap_year_still_divides_by_365(self) -> None:
        terms = replace(TERMS, loan_date=date(2031, 12, 1), first_payment_date=date(2032, 1, 20), payment_day=20)
        rows = s.build_schedule(terms)
        march = next(r for r in rows if r.scheduled_date == "2032-03-20")
        self.assertEqual(march.days, 29)  # 2/20→3/20（うるう年）
        bal_before = march.balance_after + march.principal
        self.assertEqual(march.interest, int(Decimal(bal_before) * Decimal("1.8") * 29 / Decimal(36500)))

    def test_holiday_moves_debit_date_only(self) -> None:
        # 2030-05-25 は土曜 → 引落の見込みは 5/27（月）。利息の日数は名目のまま
        rows = s.build_schedule(TERMS)
        self.assertEqual(rows[0].scheduled_date, "2030-05-25")
        self.assertEqual(rows[0].expected_debit_date, "2030-05-27")
        self.assertEqual(rows[0].days, 46)
        # 年末年始は 1/3 まで休み
        self.assertEqual(s.next_business_day(date(2030, 12, 31), frozenset()), date(2031, 1, 6))
        # 渡した祝日も休む
        self.assertEqual(s.next_business_day(date(2030, 7, 15), frozenset({date(2030, 7, 15)})), date(2030, 7, 16))

    def test_actual_debit_mode_counts_shifted_dates(self) -> None:
        rows = s.build_schedule(replace(TERMS, day_count="actual_debit"))
        # 4/10→5/27（引落の見込み）= 47日、5/27→6/25 = 29日
        self.assertEqual(rows[0].days, 47)
        self.assertEqual(rows[1].days, 29)

    def test_official_match_marks_confirmed_and_reports_mismatch(self) -> None:
        rows = s.build_schedule(TERMS)
        official = {
            r.number: {"payment": r.payment, "principal": r.principal, "interest": r.interest,
                       "balance_after": r.balance_after, "days": r.days}
            for r in rows
        }
        official[3] = dict(official[3], interest=official[3]["interest"] + 1, payment=official[3]["payment"] + 1)
        mismatches = s.apply_official(rows, official, label="架空の予定表")
        self.assertEqual([m["number"] for m in mismatches], [3])
        self.assertIn("interest", mismatches[0]["diffs"])
        self.assertEqual(rows[2].status, "試算")
        self.assertEqual(sum(1 for r in rows if r.status == "確定"), 11)
        self.assertIn("架空の予定表と一致", rows[0].basis)

    def test_actuals_override_and_keep_label(self) -> None:
        rows = s.build_schedule(TERMS)
        diffs = s.apply_actuals(rows, {1: {"debit_date": "2030-05-27", "payment": 41_461, "principal": 40_000, "interest": 1461}})
        self.assertEqual(rows[0].status, "実績")
        self.assertEqual(rows[0].payment, 41_461)
        self.assertEqual(diffs[0]["diffs"]["interest"], {"actual": 1461, "generated": 1361})
        s.apply_official(rows, {1: {"payment": 41_361}})
        self.assertEqual(rows[0].status, "実績")  # 実績は確定で上書きしない

    def test_invalid_input(self) -> None:
        with self.assertRaises(s.InputError):
            s.build_schedule(replace(TERMS, day_count="xyz"))
        with self.assertRaises(s.InputError):
            s.build_schedule(replace(TERMS, first_payment_date=date(2030, 4, 1)))

    def test_cli_json_and_strict(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            off = Path(td) / "official.csv"
            off.write_text("回数,約定日,返済額,元金,利息,残高,日数\n1,2030-05-25,41361,40000,1361,560000,46\n2,2030-06-25,99999,,,,\n", encoding="utf-8")
            base = ["--principal", "600000", "--rate", "1.8", "--loan-date", "2030-04-10", "--first-payment", "2030-05-25",
                    "--payment-day", "25", "--payments", "12", "--first-principal", "40000", "--principal-per-payment", "50000"]
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = s.main(base + ["--official", str(off), "--json", "--strict"])
            self.assertEqual(code, 3)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["summary"]["status_counts"]["確定"], 1)
            self.assertEqual([m["number"] for m in data["mismatches"]], [2])
            with redirect_stdout(io.StringIO()):
                self.assertEqual(s.main(base), 0)
                self.assertEqual(s.main(base[:-2] + ["--principal-per-payment", "0"]), 2)


if __name__ == "__main__":
    unittest.main()
