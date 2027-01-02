"""αβγδ の印と推測のテスト。費目名は実際の並び、金額は作り物。通信なし。"""
import csv
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_kurashift_abg as abg  # noqa: E402
import jarvis_zaim_lifeplan_summary as summary  # noqa: E402

# apps/trade-desk/lib/lifeplanBudget.selftest.ts の GUESS と同じ見本
GUESS = {
    "0.1給与所得": "income", "1F.住まい": "beta", "2C.食費": "beta", "6.1C.エ/交際/被服/趣味": "beta",
    "6.2C 自己投資・寄付": "gamma", "10.1C.こども服/雑貨/写真": "beta", "10.2C.こども教育": "gamma",
    "10.2F.こども学費/結婚_固定": "gamma", "10.3F.学資保険": "alpha", "11.1F.クルマ維持": "beta",
    "12.C.その他/使途不明": "beta", "13.1F.生命保険": "alpha", "13.2F.自動車保険": "beta",
    "15F.奨学金返済": "beta", "17S.帰省・旅行": "beta", "19F.賃貸経営(法人)": "delta_re",
    "19.1 家賃収入(個人)": "delta_re", "19.4 事業収入(不動産)": "delta_re", "19.5 事業収入(AIコンサル)": "income",
    "21 事業収入(AIコンサル)": "income", "19.5_保険金収入": "delta_re", "19.6_保険金収入": "delta_re",
    "20.1S.大型出費": "beta", "21F.AIリスキリング": "delta_re", "21F.AIコンサル": "delta_re",
    "A.C.会社費用": "beta", "A.会社費用(収入)": "other", "B.C.投資": "alpha", "D.保険増加分": "other",
    "E.車売却": "other", "G.ローン借換/新規": "other", "J.外国債受取": "other", "合計": "other",
}


class AbgTest(unittest.TestCase):
    def test_guess(self):
        for name, want in GUESS.items():
            self.assertEqual(abg.guess_abg(name), want, name)

    def test_mark_wins_over_guess(self):
        self.assertEqual(abg.classify_abg("3C.水道/光熱"), "beta")
        self.assertEqual(abg.classify_abg("3C.水道/光熱", "α"), "alpha")
        self.assertEqual(abg.classify_abg("γ.3C.水道/光熱"), "gamma")
        self.assertEqual(abg.classify_abg("3C.水道/光熱", ""), "beta")

    def test_ai_consult_income(self):
        for name in ("21 事業収入(AIコンサル)", "19.5 事業収入(AIコンサル)", "δ.19.5 事業収入(AIコンサル)", "事業収入（AIコンサル）"):
            self.assertTrue(abg.is_ai_consult_income(name), name)
            self.assertEqual(abg.classify_abg(name, "δ"), "income")
        for name in ("19.5_保険金収入", "19.6_保険金収入", "19.5", "21", "19.4 事業収入(不動産)", "19.1 家賃収入(個人)",
                     "21F.AIコンサル", "21F.AIリスキリング", "", None):
            self.assertFalse(abg.is_ai_consult_income(name), name)

    def test_split_mark(self):
        self.assertEqual(abg.split_mark("β.2C.食費"), ("β", "2C.食費"))
        self.assertEqual(abg.split_mark(" 2C.食費 "), ("", "2C.食費"))
        self.assertEqual(abg.split_mark(None), ("", ""))


class SummaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raw = Path(self.tmp.name) / "Zaim.2030年度.csv"
        with self.raw.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日付", "方法", "カテゴリ", "収入", "支出", "集計の設定"])
            w.writerows([
                ["2030-01-01", "payment", "γ.6.2C 自己投資・寄付", "0", "1,000", "常に集計に含める"],
                ["2030-01-02", "payment", "β.2C.食費", "0", "200", ""],
                ["2030-01-03", "payment", "β.2C.食費", "0", "300", ""],
                ["2030-01-04", "payment", "β.2C.食費", "0", "9999", "集計に含めない"],
                ["2030-01-05", "transfer", "-", "0", "0", ""],
                ["2030-01-06", "income", "0.1給与所得", "7000", "0", ""],
                ["2030-01-07", "payment", "β.10.1C.こども服/雑貨/写真", "0", "50", ""],
            ])
        self.out = self.raw.parent / "Zaim_ライフプラン_サマリー_2030年度.csv"

    def run_main(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(summary.main([str(self.raw), *argv]), 0)
        return buf.getvalue()

    def test_marks_reach_csv_and_order(self):
        self.run_main()
        with self.out.open(encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], summary.HEADER)
        self.assertEqual(rows[1:], [
            ["0.1給与所得", "7000", "0", "7000", ""],
            ["2C.食費", "0", "500", "-500", "β"],
            ["6.2C 自己投資・寄付", "0", "1000", "-1000", "γ"],
            ["10.1C.こども服/雑貨/写真", "0", "50", "-50", "β"],
            [],
            ["合計", "7000", "1550", "5450", ""],
        ])
        self.assertEqual(abg.summary_marks(self.out, 2030)[1], "summary")

    def test_dry_run_writes_nothing_and_hides_amounts(self):
        text = self.run_main("--dry-run")
        self.assertFalse(self.out.exists())
        self.assertNotIn("7000", text)

    def test_old_summary_takes_marks_from_raw(self):
        self.out.write_text("カテゴリ,収入（円）,支出（円）\n2C.食費,0,500\n", encoding="utf-8")
        marks, source = abg.summary_marks(self.out, 2030)
        self.assertEqual((marks["6.2C 自己投資・寄付"], source), ("γ", "raw"))
        self.raw.unlink()
        self.assertEqual(abg.summary_marks(self.out, 2030), ({}, "none"))


if __name__ == "__main__":
    unittest.main()
