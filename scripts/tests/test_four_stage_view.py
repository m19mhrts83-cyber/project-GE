"""全体の4段（scripts/jarvis_four_stage_view.py）のテスト。数は作り物で、実際の家計の額ではない。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_four_stage_view as v  # noqa: E402

OK = "常に集計に含める"


def row(date, method, category, amount, agg=OK):
    return {
        "日付": date,
        "方法": method,
        "カテゴリ": category,
        "集計の設定": agg,
        "収入": str(amount) if method == "income" else "0",
        "支出": str(amount) if method == "payment" else "0",
    }


def month_rows(ym, salary=600, living=1000, rent_c=300, rent_p=500, exp_c=250, exp_p=450, ai_in=0, ai_out=50, bonus=0):
    d = ym + "-15"
    rows = [
        row(d, "income", "0.1給与所得_本人", salary),
        row(d, "income", "0.5児童手当", 100),
        row(d, "payment", "β.2C.食費", living),
        row(d, "income", "19.1 家賃収入(法人)", rent_c),
        row(d, "income", "19.1 家賃収入(個人)", rent_p),
        row(d, "payment", "δ.19F.賃貸経営(法人)", exp_c),
        row(d, "payment", "δ.19F.賃貸経営(個人事業)", exp_p),
        row(d, "payment", "δ.21F.AIリスキリング", ai_out),
        # 数えない行
        row(d, "payment", "α.B.C.投資", 9999),
        row(d, "payment", "β.A.C.会社費用", 9999),
        row(d, "income", "H.株増収", 9999),
        row(d, "payment", "β.2C.食費", 9999, agg="集計に含めない"),
        row(d, "transfer", "-", 9999),
    ]
    if ai_in:
        rows.append(row(d, "income", "19.5 事業収入(AIコンサル)", ai_in))
    if bonus:
        rows.append(row(d, "income", "0.1賞与", bonus))
    return rows


def year_rows(**over):
    """2025-10〜2026-12 の15か月。over は {月: month_rows の引数}"""
    rows = []
    for ym in v.window("2026-12", 15):
        rows += month_rows(ym, **over.get(ym, {}))
    return rows


class ClassifyTest(unittest.TestCase):
    def test_category_code(self):
        self.assertEqual(v.category_code("δ.19F.賃貸経営(法人)"), "19F")
        self.assertEqual(v.category_code("0.1給与所得_本人"), "0")
        self.assertEqual(v.category_code("19.1 家賃収入(個人)"), "19")
        self.assertEqual(v.category_code("α.B.C.投資"), "B")

    def test_groups(self):
        c = v.classify
        self.assertEqual(c("income", "0.1給与所得_本人", OK), "hh_income")
        self.assertEqual(c("income", "0.7太陽光発電", OK), "hh_income")
        self.assertEqual(c("income", "0.1賞与", OK), "hh_bonus")
        self.assertEqual(c("income", "19.1 家賃収入(法人)", OK), "re_income_corp")
        self.assertEqual(c("income", "19.1 家賃収入(個人)", OK), "re_income_pers")
        for name in ("19.5 事業収入(AIコンサル)", "21 事業収入(AIコンサル)"):
            self.assertEqual(c("income", name, OK), "ai_income")
        for name in ("19.5_保険金収入", "19.6_保険金収入"):
            self.assertIsNone(c("income", name, OK))
        self.assertEqual(c("payment", "δ.21F.AIコンサル", OK), "ai_expense")
        self.assertEqual(c("payment", "δ.19F.賃貸経営(個人事業)", OK), "re_expense_pers")
        self.assertEqual(c("payment", "δ.21F.AIリスキリング", OK), "ai_expense")
        self.assertEqual(c("payment", "γ.10.2C.こども教育", OK), "living")
        self.assertIsNone(c("payment", "α.B.C.投資", OK))
        self.assertIsNone(c("income", "J.外国債増収", OK))
        self.assertIsNone(c("payment", "β.2C.食費", "集計に含めない"))
        self.assertIsNone(c("transfer", "-", OK))

    def test_window(self):
        self.assertEqual(v.window("2027-01", 3), ["2026-11", "2026-12", "2027-01"])
        self.assertEqual(v.window("2027-01", 3, offset=3), ["2026-08", "2026-09", "2026-10"])


class ComputeTest(unittest.TestCase):
    def test_numbers_and_bonus_smoothing(self):
        rows = year_rows(**{"2026-06": {"bonus": 1200}, "2026-12": {"bonus": 1200}})
        r = v.compute(v.aggregate_rows(rows), "2026-12", {
            "personal_deposit_jpy": 3000,
            "rental_debt_service_monthly_jpy": 500,
            "total_debt_service_monthly_jpy": 700,
            "vacancy_units": 0,
            "cf_target_jpy": 400,
        })
        # 家計の収入＝700＋賞与 2400÷12＝900。支出 1000 → 90%（注意）
        self.assertAlmostEqual(r["stage2"]["cover"], 0.9)
        self.assertEqual(r["stage2"]["signal"], v.WARN)
        self.assertAlmostEqual(r["stage2"]["gap"], -100)
        self.assertAlmostEqual(r["stage2"]["reserve_months"], 3.0)
        # 不動産の手残り 100。返済の余力 (100+500)/500=1.2（注意）
        self.assertAlmostEqual(r["stage1"]["realestate"]["net"], 100)
        self.assertAlmostEqual(r["stage1"]["realestate"]["dscr"], 1.2)
        self.assertEqual(r["stage1"]["realestate"]["signal"], v.WARN)
        # AI は入金なしでマイナス（悪い）
        self.assertEqual(r["stage1"]["ai"]["signal"], v.BAD)
        # 独立カバー率 (100-50)/1000=5%。前の3か月と同じ → 注意
        self.assertAlmostEqual(r["stage3"]["indep"], 0.05)
        self.assertEqual(r["stage3"]["signal"], v.WARN)
        self.assertAlmostEqual(r["stage3"]["whole_gap"], -50)
        # 道のり 100/400（目標は入力から読む）
        self.assertAlmostEqual(r["stage4"]["reach"], 0.25)
        self.assertAlmostEqual(r["stage4"]["remaining"], 300)
        self.assertEqual(r["stage4"]["signal"], v.WARN)
        # 余剰 3000-6*1000 <0（悪い）
        self.assertEqual(r["stage1"]["surplus"]["signal"], v.BAD)
        self.assertAlmostEqual(r["stage3"]["debt_weight"], 700 / (900 + 300 + 500 + 0))

    def test_good_signals(self):
        better = {"salary": 1000, "rent_p": 900, "ai_in": 100}
        rows = year_rows(**{m: better for m in v.window("2026-12", 3)})
        r = v.compute(v.aggregate_rows(rows), "2026-12", {
            "personal_deposit_jpy": 7000, "rental_debt_service_monthly_jpy": 500, "vacancy_units": 0})
        self.assertEqual(r["stage2"]["signal"], v.GOOD)
        self.assertEqual(r["stage1"]["realestate"]["signal"], v.GOOD)
        self.assertEqual(r["stage1"]["ai"]["signal"], v.GOOD)
        self.assertEqual(r["stage1"]["surplus"]["signal"], v.GOOD)
        self.assertEqual(r["stage3"]["signal"], v.GOOD)

    def test_vacancy_lowers_signal(self):
        better = {"rent_p": 900}
        rows = year_rows(**{m: better for m in v.window("2026-12", 3)})
        base = {"rental_debt_service_monthly_jpy": 500}
        sig = lambda extra: v.compute(v.aggregate_rows(rows), "2026-12", dict(base, **extra))["stage1"]["realestate"]["signal"]
        self.assertEqual(sig({"vacancy_units": 0}), v.GOOD)
        self.assertEqual(sig({"vacancy_units": 1}), v.WARN)
        self.assertEqual(sig({"vacancy_units": 1, "vacancy_over_60d": True}), v.BAD)
        self.assertEqual(sig({"vacancy_units": 2}), v.BAD)

    def test_negative_is_bad(self):
        worse = {"exp_p": 900}
        rows = year_rows(**{m: worse for m in v.window("2026-12", 3)})
        r = v.compute(v.aggregate_rows(rows), "2026-12", {"cf_target_jpy": 400})
        self.assertEqual(r["stage1"]["realestate"]["signal"], v.BAD)
        self.assertEqual(r["stage3"]["signal"], v.BAD)
        self.assertEqual(r["stage4"]["signal"], v.BAD)

    def test_missing_is_not_zero(self):
        # 入力なし: 預金・返済・空室は「まだ無い」。0 で埋めない
        r = v.compute(v.aggregate_rows(year_rows()), "2026-12", {})
        self.assertIsNone(r["stage2"]["reserve_months"])
        self.assertIsNone(r["stage1"]["realestate"]["dscr"])
        self.assertIsNone(r["stage3"]["debt_weight"])
        self.assertEqual(r["stage1"]["surplus"]["signal"], v.NONE)
        self.assertEqual(r["stage1"]["realestate"]["signal"], v.WARN)  # プラスでも「良い」は付けない
        # 目標が未入力: ④は「まだ無い」
        self.assertIsNone(r["stage4"]["reach"])
        self.assertIsNone(r["stage4"]["remaining"])
        self.assertEqual(r["stage4"]["signal"], v.NONE)
        self.assertTrue(any("cf_target_jpy" in n for n in r["notes"]))
        self.assertIn("④道のり ⚪ 月CFの目標がまだ無い", v.render_public(r).splitlines())
        self.assertIn("まだ無い", v.render_private(r))
        # 対象の月の明細が無い: その窓の数は出さない
        rows = [x for x in year_rows() if not x["日付"].startswith("2026-12")]
        r = v.compute(v.aggregate_rows(rows), "2026-12", {})
        self.assertIsNone(r["stage2"]["cover"])
        self.assertEqual(r["stage2"]["signal"], v.NONE)
        self.assertEqual(r["stage3"]["signal"], v.NONE)
        self.assertTrue(any("2026-12" in n for n in r["notes"]))


class RenderTest(unittest.TestCase):
    def setUp(self):
        rows = year_rows(**{"2026-12": {"bonus": 1234, "ai_in": 77}})
        self.r = v.compute(v.aggregate_rows(rows), "2026-12", {
            "personal_deposit_jpy": 345678, "rental_debt_service_monthly_jpy": 500,
            "total_debt_service_monthly_jpy": 700, "vacancy_units": 1, "big_payments_90d_jpy": 456789,
            "cf_target_jpy": 567890})

    def test_public_has_no_yen(self):
        text = v.render_public(self.r)
        self.assertEqual(len(text.splitlines()), 5)
        self.assertNotIn("円", text)
        # 入力した額も、目標の額も出ない
        for amount in ("345678", "345,678", "456789", "456,789", "567890", "567,890"):
            self.assertNotIn(amount, text)
        # 桁区切りの数（円の額の書き方）が無い
        import re
        self.assertEqual(re.findall(r"\d,\d{3}", text), [])
        for word in ("④道のり", "③全体", "②家計", "①事業", "独立カバー率", "家計の収入カバー率", "空室1戸"):
            self.assertIn(word, text)

    def test_private_has_yen(self):
        text = v.render_private(self.r)
        self.assertIn("345,678円", text)
        self.assertIn("非公開", text)

    def test_private_out_must_be_outside_repo(self):
        with self.assertRaises(SystemExit):
            v.safe_private_path(str(v.REPO / "docs" / "x.md"))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(v.safe_private_path(os.path.join(d, "x.md")).name, "x.md")


class MainTest(unittest.TestCase):
    def test_main_reads_csv(self):
        import csv
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            for y in (2025, 2026):
                folder = Path(d) / ("%d年度" % y)
                folder.mkdir()
                rows = [x for x in year_rows() if x["日付"].startswith(str(y))]
                with (folder / ("Zaim.%d年度.csv" % y)).open("w", encoding="utf-8-sig", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                    w.writeheader()
                    w.writerows(rows)
            out_path = Path(d) / "private.md"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                code = v.main(["--month", "2026-12", "--csv-base", d, "--private-out", str(out_path)])
            self.assertEqual(code, 0)
            self.assertIn("【全体の4段】2026年12月分", buf.getvalue())
            self.assertTrue(out_path.is_file())


if __name__ == "__main__":
    unittest.main()
