"""Numbers 予算表の列の決め方のテスト。見出しは実際の形、金額は作り物。Numbers は開かない。"""
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"))
import numbers_budget_extract as nb  # noqa: E402
import plan_layout as pl  # noqa: E402

EXACT = {"1. 住居費": "1F.住まい", "2. 食費": "2C.食費"}
SKIP = ["支出合計"]


def headers(years, extra=()):
    """A〜: 費目の列、古い「計画金額B22」（年計ではない）、年計の列、実績の列、月別、年間合計"""
    return ["家計費内訳", "", "計画金額B22", *(f"年計画金額B’{y % 100}" for y in years), "", "実績金額C25", *extra,
            "統制", "区分", *(f"@M{m}" for m in range(1, 13)), "年間合計"]


def rows(layout, plans):
    """plans: {費目: (月別12, {年: 年計})} → extract_raw_table と同じ形"""
    return [
        (i, label, [str(v) for v in months] + [str(annual[y]) for y in sorted(layout.annual_cols)])
        for i, (label, (months, annual)) in enumerate(plans.items(), start=2)
    ]


class LayoutTest(unittest.TestCase):
    def test_columns_from_headers_even_if_shifted(self):
        for extra in ((), ("実績金額C26（仮）",)):
            h = headers([2024, 2025, 2026], extra)
            layout = pl.detect_layout(h)
            self.assertEqual(h[layout.month_cols[0]], "@M1")
            self.assertEqual({y: h[c] for y, c in layout.annual_cols.items()},
                             {2024: "年計画金額B’24", 2025: "年計画金額B’25", 2026: "年計画金額B’26"})

    def test_ambiguous_headers_stop(self):
        for bad in (["家計費内訳"], headers([2025, 2025]), headers([2026])[:-3], headers([2026]) + headers([])):
            with self.assertRaises(ValueError):
                pl.detect_layout(bad)

    def test_split_annual_keeps_total(self):
        for total in (0, 1, 12, 1000, -5):
            self.assertEqual(sum(pl.split_annual(total)), total)


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.layout = pl.detect_layout(headers([2024, 2025, 2026]))
        self.plans = {
            "1. 住居費": ([10] * 12, {2024: 100, 2025: 110, 2026: 120}),
            "2. 食費": ([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], {2024: 50, 2025: 61, 2026: 78}),
            "支出合計": ([0] * 12, {2024: 150, 2025: 171, 2026: 198}),
        }

    def plan(self, years):
        return nb.plan_from_rows(rows(self.layout, self.plans), self.layout, years, EXACT, SKIP)

    def total(self, out, year, label):
        return sum(r["amount_yen"] for r in out.records if (r["year"], r["numbers_category"]) == (year, label))

    def test_each_year_total_matches_numbers(self):
        out = self.plan([2023, 2024, 2025, 2026, 2027])
        self.assertEqual((out.monthly_year, out.annual_only_years, out.missing_years, out.mismatched),
                         (2026, [2024, 2025], [2023, 2027], []))
        for label in EXACT:
            for year in (2024, 2025, 2026):
                self.assertEqual(self.total(out, year, label), self.plans[label][1][year])
        food = [r["amount_yen"] for r in out.records if r["year"] == 2026 and r["numbers_category"] == "2. 食費"]
        self.assertEqual(food, list(range(1, 13)))  # 計画年は月の値のまま
        self.assertEqual({r["year"] for r in out.records}, {2024, 2025, 2026})

    def test_new_annual_column_before_months_are_updated(self):
        # 2027 の年計の列だけ先に足しても、月別は 2026 のまま扱う
        self.layout = pl.detect_layout(headers([2024, 2025, 2026, 2027]))
        for _months, annual in self.plans.values():
            annual[2027] = 999
        self.assertEqual(self.plan([2026, 2027]).monthly_year, 2026)

    def test_mismatch_is_reported(self):
        self.plans["2. 食費"][1][2026] = 500
        self.assertEqual(self.plan([2026]).mismatched, ["2. 食費"])

    def test_no_match_stops(self):
        for _months, annual in self.plans.values():
            for y in annual:
                annual[y] = 12345
        with self.assertRaises(ValueError):
            self.plan([2026])

    def test_cli_stops_when_year_has_no_months(self):
        with mock.patch.object(nb, "extract_headers", return_value=headers([2024, 2025, 2026])), \
                mock.patch.object(nb, "extract_raw_table", return_value=rows(self.layout, self.plans)), \
                mock.patch.object(nb, "load_mapping", return_value=(EXACT, SKIP)), \
                mock.patch.object(nb, "mansion_split_records", return_value=[]), \
                mock.patch.object(nb, "write_csv") as write, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(nb.main(["--year", "2027"]), 1)
            write.assert_not_called()
            self.assertIn("2026年", err.getvalue())
            self.assertEqual(nb.main(["--year", "2026", "--output", "unused.csv"]), 0)
            records = write.call_args.args[0]
        self.assertEqual(sum(r["amount_yen"] for r in records), 120 + 78)


if __name__ == "__main__":
    unittest.main()
