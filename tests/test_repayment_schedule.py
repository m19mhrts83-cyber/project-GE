"""scripts/jarvis_repayment_schedule.py のテスト（数字はすべて架空）。

pytest でも python -m unittest でも動く。
"""
import contextlib
import csv
import importlib.util
import io
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("repay", ROOT / "scripts/jarvis_repayment_schedule.py")
repay = importlib.util.module_from_spec(spec)
sys.modules["repay"] = repay  # dataclass がモジュールを引けるように
spec.loader.exec_module(repay)


def loan(**kw):
    base = dict(principal=30_000_000, rate=Decimal("2.0"), months=360)
    base.update(kw)
    return repay.LoanInput(**base)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = repay.main(argv)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class AnnuityTests(unittest.TestCase):
    def test_known_value_30m_2pct_30y(self):
        result = repay.compute(loan())
        rows = result["monthly"]
        self.assertEqual(rows[0]["payment"], 110_885)
        self.assertEqual(result["summary"]["monthly_payment"], 110_885)
        self.assertEqual(rows[0]["interest"], 50_000)  # 3,000万 × 2% ÷ 12
        self.assertEqual(rows[0]["principal"], 60_885)
        self.assertEqual(len(rows), 360)

    def test_balance_ends_exactly_zero_and_sums_match(self):
        result = repay.compute(loan())
        rows = result["monthly"]
        s = result["summary"]
        self.assertEqual(rows[-1]["balance"], 0)
        self.assertEqual(sum(r["principal"] for r in rows), 30_000_000)
        self.assertEqual(s["total_payment"], s["total_interest"] + 30_000_000)
        self.assertTrue(all(r["payment"] == 110_885 for r in rows[:-1]))
        # 最終回の端数調整は小さい
        self.assertLess(abs(rows[-1]["payment"] - 110_885), 1_000)

    def test_yearly_rows_add_up(self):
        result = repay.compute(loan())
        yearly = result["yearly"]
        self.assertEqual(len(yearly), 30)
        self.assertEqual(sum(y["payment"] for y in yearly), result["summary"]["total_payment"])
        self.assertEqual(yearly[0]["balance"], result["monthly"][11]["balance"])
        b = result["summary"]["balance_after_years"]
        self.assertEqual(b["1"], result["monthly"][11]["balance"])
        self.assertEqual(b["5"], result["monthly"][59]["balance"])
        self.assertEqual(b["10"], result["monthly"][119]["balance"])


class LevelTests(unittest.TestCase):
    def test_level_principal_constant_interest_decreasing(self):
        result = repay.compute(loan(principal=12_000_000, rate=Decimal("1.2"), months=12, method="level"))
        rows = result["monthly"]
        self.assertTrue(all(r["principal"] == 1_000_000 for r in rows))
        self.assertEqual(rows[0]["interest"], 12_000)  # 1,200万 × 1.2% ÷ 12
        self.assertEqual(rows[0]["payment"], 1_012_000)
        self.assertEqual(rows[1]["interest"], 11_000)
        self.assertEqual(rows[-1]["interest"], 1_000)
        self.assertEqual(rows[-1]["balance"], 0)
        self.assertEqual(result["summary"]["total_interest"], 78_000)

    def test_level_remainder_adjusted_on_last(self):
        rows = repay.compute(loan(principal=10_000_000, rate=Decimal("1.0"), months=7, method="level"))["monthly"]
        self.assertEqual(rows[0]["principal"], 1_428_571)
        self.assertEqual(sum(r["principal"] for r in rows), 10_000_000)
        self.assertEqual(rows[-1]["balance"], 0)


class ZeroRateTests(unittest.TestCase):
    def test_zero_rate_annuity(self):
        result = repay.compute(loan(principal=10_000_000, rate=Decimal("0"), months=360))
        rows = result["monthly"]
        self.assertEqual(rows[0]["payment"], 27_777)
        self.assertEqual(result["summary"]["total_interest"], 0)
        self.assertEqual(result["summary"]["total_payment"], 10_000_000)
        self.assertEqual(rows[-1]["balance"], 0)

    def test_zero_rate_level(self):
        rows = repay.compute(loan(principal=1_200_000, rate=Decimal("0"), months=12, method="level"))["monthly"]
        self.assertTrue(all(r["payment"] == 100_000 for r in rows))


class RateChangeTests(unittest.TestCase):
    def test_annuity_recalculated_from_change_month(self):
        base = loan(principal=10_000_000, rate=Decimal("1.0"), months=300, start=(2027, 1))
        changed = loan(principal=10_000_000, rate=Decimal("1.0"), months=300, start=(2027, 1),
                       rate_changes=[((2030, 1), Decimal("2.0"))])
        rows0 = repay.compute(base)["monthly"]
        rows = repay.compute(changed)["monthly"]
        k = 36  # 2030-01 は 37 回目（index 36）
        self.assertEqual(rows[k]["month"], "2030-01")
        self.assertEqual(rows[:k], rows0[:k])
        balance = Decimal(rows[k - 1]["balance"])
        expected = repay.yen_floor(repay.annuity_payment(balance, Decimal("2.0"), 300 - k))
        self.assertEqual(rows[k]["payment"], expected)
        self.assertGreater(rows[k]["payment"], rows[k - 1]["payment"])
        self.assertEqual(rows[k]["interest"], repay.yen(balance * Decimal("0.02") / 12))
        self.assertEqual(rows[-1]["balance"], 0)

    def test_level_keeps_principal_changes_interest(self):
        rows = repay.compute(loan(principal=12_000_000, rate=Decimal("1.2"), months=12, method="level",
                                  start=(2027, 1), rate_changes=[((2027, 7), Decimal("2.4"))]))["monthly"]
        self.assertEqual(rows[6]["principal"], 1_000_000)
        self.assertEqual(rows[6]["interest"], 12_000)  # 残 600万 × 2.4% ÷ 12

    def test_rate_change_needs_start_and_range(self):
        with self.assertRaises(repay.InputError):
            repay.compute(loan(rate_changes=[((2030, 1), Decimal("2"))]))
        with self.assertRaises(repay.InputError):
            repay.compute(loan(start=(2027, 1), rate_changes=[((2027, 1), Decimal("2"))]))
        with self.assertRaises(repay.InputError):
            repay.compute(loan(start=(2027, 1), months=12, rate_changes=[((2028, 1), Decimal("2"))]))


class RatioTests(unittest.TestCase):
    def test_repayment_ratio_and_total(self):
        s = repay.compute(loan(rent_monthly=250_000, other_monthly=50_000))["summary"]
        self.assertAlmostEqual(s["repayment_ratio"], 0.4435)  # 110,885 ÷ 250,000
        self.assertAlmostEqual(s["total_repayment_ratio"], 0.6435)

    def test_target_ratio_caps(self):
        s = repay.compute(loan(rent_monthly=250_000, target_ratio=Decimal("0.5")))["summary"]
        t = s["target"]
        self.assertEqual(t["max_monthly_payment"], 125_000)
        cap = t["max_principal"]
        # その借入額なら月返済が上限内、少し増やすと超える
        at_cap = repay.compute(loan(principal=cap))["summary"]["monthly_payment"]
        over = repay.compute(loan(principal=cap + 10_000))["summary"]["monthly_payment"]
        self.assertLessEqual(at_cap, 125_000)
        self.assertGreater(over, 125_000)

    def test_target_ratio_subtracts_other_loans(self):
        t = repay.compute(loan(rent_monthly=250_000, other_monthly=30_000,
                               target_ratio=Decimal("0.5")))["summary"]["target"]
        self.assertEqual(t["max_monthly_payment"], 95_000)
        self.assertTrue(t["includes_other_monthly"])

    def test_target_ratio_level(self):
        t = repay.compute(loan(method="level", rent_monthly=250_000,
                               target_ratio=Decimal("0.5")))["summary"]["target"]
        first = repay.compute(loan(method="level", principal=t["max_principal"]))["summary"]["monthly_payment"]
        self.assertLessEqual(first, 125_000)
        self.assertGreater(first, 124_000)

    def test_target_ratio_zero_rate(self):
        t = repay.compute(loan(rate=Decimal("0"), months=120, rent_monthly=200_000,
                               target_ratio=Decimal("0.5")))["summary"]["target"]
        self.assertEqual(t["max_principal"], 12_000_000)


class CliTests(unittest.TestCase):
    def test_markdown_default(self):
        code, out, _ = run(["--principal", "30000000", "--rate", "2.0", "--years", "30",
                            "--start", "2027-04", "--rent-monthly", "250000", "--target-ratio", "0.5"])
        self.assertEqual(code, 0)
        self.assertIn("月返済: 110,885円", out)
        self.assertIn("## 年ごと", out)
        self.assertIn("| 1 | 2027-04〜2028-03 |", out)
        self.assertIn("借入額の上限", out)

    def test_monthly_csv(self):
        code, out, _ = run(["--principal", "1200000", "--rate", "0", "--months", "12",
                            "--method", "level", "--monthly", "--csv"])
        self.assertEqual(code, 0)
        rows = list(csv.reader(io.StringIO(out)))
        self.assertEqual(rows[0][0], "回")
        self.assertEqual(len(rows), 13)
        self.assertEqual(rows[-1][-1], "0")

    def test_json(self):
        code, out, _ = run(["--principal", "10000000", "--rate", "1.0", "--years", "25",
                            "--start", "2027-01", "--rate-change", "2030-01:2.0", "--json", "--monthly"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(len(data["monthly"]), 300)
        self.assertEqual(len(data["yearly"]), 25)
        self.assertEqual(data["summary"]["rate_changes"], [{"from": "2030-01", "rate": 2.0}])

    def test_invalid_inputs_exit_2_in_japanese(self):
        cases = [
            ["--principal", "abc", "--rate", "2", "--years", "30"],
            ["--principal", "-1", "--rate", "2", "--years", "30"],
            ["--principal", "1000000", "--rate", "-1", "--years", "30"],
            ["--principal", "1000000", "--rate", "2", "--years", "0"],
            ["--principal", "1000000", "--rate", "2", "--years", "30", "--rate-change", "2030-01:3"],
            ["--principal", "1000000", "--rate", "2", "--years", "30", "--start", "2027-13"],
            ["--principal", "1000000", "--rate", "2", "--years", "30", "--target-ratio", "0.5"],
            ["--principal", "1000000", "--rate", "2", "--years", "30", "--rent-monthly", "100000",
             "--target-ratio", "1.5"],
            ["--principal", "1000000", "--rate", "2"],
            ["--principal", "1000000", "--rate", "2", "--years", "30", "--months", "12"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, out, err = run(argv)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("エラー", err)


if __name__ == "__main__":
    unittest.main()
