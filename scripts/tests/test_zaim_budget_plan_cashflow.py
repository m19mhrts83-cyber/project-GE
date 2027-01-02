"""資金繰りのシートから作る、不動産（個人事業・法人）と収入の予算行のテスト。金額はすべて作り物。Numbers は開かない。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"))
import numbers_budget_extract as nb  # noqa: E402
import numbers_file_read as nf  # noqa: E402
import plan_cashflow as pc  # noqa: E402
import plan_layout as pl  # noqa: E402

# 作り物の金額（月ごと）
REALESTATE = [900 + m for m in range(1, 13)]
CORPORATE = [300 + m for m in range(1, 13)]
SALARY = [1000 + m for m in range(1, 13)]
BONUS = [500 if m in (6, 12) else 10 for m in range(1, 13)]
RENT = [400] * 12
HOUSEHOLD = [200] * 12


def grid(year=2027, **override):
    rows = {
        "個人 収入(経常)": SALARY,
        "個人 収入(臨時: 賞与など)": BONUS,
        "個人 収入 計": [a + b for a, b in zip(SALARY, BONUS)],
        "うち法人の支出(別枠)": CORPORATE,
        "法人 収入(家賃)": RENT,
        "法人 支出": CORPORATE,
    }
    rows.update(override)
    header = ["項目", *(f"{year}年{m}月1日 金曜日 0:00:00" for m in range(1, 13)), "年計", "最小(月末)"]
    return [header, *([name, *(f"{v}.0" for v in values), f"{sum(values)}.0", ""] for name, values in rows.items())]


def plan_cells():
    """表1: 見出し、住居費、不動産。2026 は年計だけ、2027 が月別"""
    head = ["", "家計費内訳", "年計画金額B’26", "年計画金額B’27(案)",
            *({nf.DATE_KEY: f"2019-{m:02d}-01T00:00:00"} for m in range(1, 13))]
    return [
        head,
        ["", "1. 住居費", 2400, sum(HOUSEHOLD), *HOUSEHOLD],
        ["", pc.REALESTATE_LABEL, 8000, sum(REALESTATE), *REALESTATE],
    ]


def fake_reader(cashflow=None, cells=None, sheets=("家計", "2027月別_資金繰り")):
    cells = cells or plan_cells()

    def extract_plan(_path, _sheet, _table, years, exact, skip):
        layout = pl.detect_layout([nf.header_text(v) for v in cells[0]])
        cols = [*layout.month_cols, *(layout.annual_cols[y] for y in sorted(layout.annual_cols))]
        raw = [(i, row[1], [nf.cell_text(row[c]) for c in cols]) for i, row in enumerate(cells[1:], start=2)]
        return nb.plan_from_rows(raw, layout, years, exact, skip)

    return SimpleNamespace(
        list_sheets=lambda _p: list(sheets),
        extract_plan=extract_plan,
        dump_table=lambda _p, _s, _t: {"grid": [{"cells": row} for row in (cashflow or grid())]},
    )


def extract(reader, year=2027):
    return pc.extract_cashflow(reader, Path("x.numbers"), "家計", "表1", year)


class CashflowTest(unittest.TestCase):
    def setUp(self):
        self.records = extract(fake_reader())

    def amounts(self, key):
        return [r["amount_yen"] for r in self.records if r["category_key"] == key]

    def test_realestate_is_split_into_personal_and_corporate(self):
        self.assertEqual(self.amounts("19F.賃貸経営(法人)"), CORPORATE)
        self.assertEqual(self.amounts("19F.賃貸経営(個人事業)"), [a - c for a, c in zip(REALESTATE, CORPORATE)])
        expense = [r for r in self.records if r["series"] == "plan"]
        self.assertEqual((len(expense), sum(r["amount_yen"] for r in expense)), (24, sum(REALESTATE)))

    def test_income_is_three_rows_of_plan_income(self):
        income = [r for r in self.records if r["series"] == "plan_income"]
        self.assertEqual((len(income), sum(r["amount_yen"] for r in income)),
                         (36, sum(SALARY) + sum(BONUS) + sum(RENT)))
        self.assertEqual(self.amounts("0.収入(個人・臨時)"), BONUS)
        self.assertTrue(all(r["category_key"].startswith("0.") for r in income))

    def test_one_year_only_and_no_duplicates(self):
        self.assertEqual({r["year"] for r in self.records}, {2027})
        keys = [(r["year"], r["month"], r["numbers_category"]) for r in self.records]
        self.assertEqual(len(keys), len(set(keys)))

    def test_file_without_the_sheet_adds_nothing(self):
        self.assertEqual(extract(fake_reader(sheets=("家計",))), [])

    def test_stops_instead_of_guessing(self):
        bad_total = grid()
        bad_total[1][13] = "1.0"
        cases = [
            fake_reader(cashflow=grid(year=2026)),                          # 見出しの年が違う
            fake_reader(cashflow=bad_total),                                # 月の合計と年計が違う
            fake_reader(cashflow=[r for r in grid() if r[0] != "法人 収入(家賃)"]),  # 行が無い
            fake_reader(cashflow=grid(**{"うち法人の支出(別枠)": [5000] * 12})),      # 法人が不動産より大きい
        ]
        for reader in cases:
            with self.assertRaises(ValueError):
                extract(reader)
        # 表1 の月別がその年でない時
        with self.assertRaises(ValueError):
            cells = plan_cells()
            cells[0][3] = "年計画金額B’28"
            cells[2][3] = 1
            extract(fake_reader(cells=cells))


if __name__ == "__main__":
    unittest.main()
