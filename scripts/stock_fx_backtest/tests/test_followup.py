"""余剰の置き方・採点表 v2・仮の売買の台帳・レビュー2 の直しのテスト（ネットワークを使わない）。

  cd scripts && python -m unittest discover -s stock_fx_backtest/tests -t .
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from stock_fx_backtest import paper_ledger as pl
from stock_fx_backtest import scorecard as sc
from stock_fx_backtest.earnings_drift import era_members
from stock_fx_backtest.fund_nav import blend, parse_nav_csv, parse_weights
from stock_fx_backtest.run_surplus import compare_judges
from stock_fx_backtest.surplus import Ladder, after_tax, compare_surplus, leg_ladder, leg_now, next_hit_index, track

THIRD = 1.0 / 3.0
JST = ZoneInfo("Asia/Tokyo")


def _series(vals, start="2010-01-01"):
    return pd.Series(np.array(vals, float), index=pd.bdate_range(start, periods=len(vals)))


class SurplusTest(unittest.TestCase):
    def test_ladder_weights_must_sum_to_one(self):
        with self.assertRaises(ValueError):
            Ladder("x", ((0.1, 0.5), (0.2, 0.3)))

    def test_next_hit_index(self):
        dd = np.array([0.0, -0.05, -0.12, -0.03, -0.25, np.nan])
        self.assertEqual(list(next_hit_index(dd, 0.10)), [2, 2, 2, 4, 4, -1])
        self.assertEqual(list(next_hit_index(dd, 0.0)), [0, 1, 2, 3, 4, 5])

    def test_step_buys_the_day_after_the_line_and_only_once(self):
        v = np.array([100.0] * 5 + [89.0] * 5 + [100.0] * 5 + [89.0] * 5 + [100.0] * 5)
        dd = v / np.maximum.accumulate(v) - 1
        lad = Ladder("t", ((0.10, 1.0),), deadline_days=None, deadline_action="hold", cost=0.0, tax=0.0)
        r = leg_ladder(v, [next_hit_index(dd, 0.10)], np.ones(len(v)), 0, len(v) - 1, lad)
        self.assertEqual(r["filled"], 1)
        self.assertAlmostEqual(r["final"], 100.0 / 89.0, places=9)  # 線に届いた次の日に 89 で 1 回だけ買う（2 回目の下げでは買わない）

    def test_deadline_invests_the_rest_or_keeps_cash(self):
        v = np.array([100.0] * 10 + [200.0] * 10)
        dd = np.zeros(len(v))
        hits = [next_hit_index(dd, th) for th in (0.1, 0.2, 0.3)]
        steps = ((0.1, THIRD), (0.2, THIRD), (0.3, THIRD))
        inv = leg_ladder(v, hits, np.ones(len(v)), 0, 19, Ladder("a", steps, deadline_days=4, deadline_action="invest", cost=0.0, tax=0.0))
        hold = leg_ladder(v, hits, np.ones(len(v)), 0, 19, Ladder("b", steps, deadline_days=4, deadline_action="hold", cost=0.0, tax=0.0))
        self.assertTrue(inv["deadline_used"])
        self.assertAlmostEqual(inv["final"], 2.0, places=9)  # 期限の次の日（6 日目・100）に全部買い、200 になる
        self.assertAlmostEqual(hold["final"], 1.0, places=9)
        self.assertAlmostEqual(hold["cash_left"], 1.0, places=9)

    def test_immediate_step_equals_now(self):
        v = np.linspace(100, 150, 30)
        dd = np.zeros(30)
        lad = Ladder("now", ((0.0, 1.0),), cost=0.001, tax=0.0)
        r = leg_ladder(v, [next_hit_index(dd, 0.0)], np.ones(30), 3, 29, lad)
        self.assertAlmostEqual(r["final"], leg_now(v, 3, 29, 0.001), places=9)

    def test_tax_only_on_gain(self):
        self.assertAlmostEqual(after_tax(1.5, 0.2), 1.4)
        self.assertAlmostEqual(after_tax(0.8, 0.2), 0.8)

    def test_compare_in_a_rising_market_waiting_loses_and_cash_loses_more(self):
        px = _series(np.linspace(100, 400, 252 * 12))
        lad = Ladder("主", ((0.10, THIRD), (0.20, THIRD), (0.30, THIRD)), deadline_days=756)
        r = compare_surplus(px, px, lad, 5)
        self.assertGreater(r["n_starts"], 12)
        self.assertEqual(r["② vs ①"]["won_pct"], 0.0)
        self.assertEqual(r["③ vs ①"]["won_pct"], 0.0)
        self.assertLess(r["② vs ①"]["median_pct"], 0)
        self.assertGreater(r["② vs ③"]["median_pct"], 0)  # 期限で買うので、現金のままよりは良い
        self.assertEqual(r["deadline_used_pct"], 100.0)
        # 積立を重ねた全体での差は、余剰だけの差より小さい
        self.assertGreater(r["積立を重ねた全体での ② vs ①"]["median_pct"], r["② vs ①"]["median_pct"])

    def test_track_reports_fired_steps_from_a_paper_surplus_day(self):
        px = _series([100.0] * 300 + [88.0] * 10 + [79.0] * 10)
        lad = Ladder("主", ((0.10, THIRD), (0.20, THIRD), (0.30, THIRD)), cost=0.0)
        t = track(px, px, lad, str(px.index[295].date()))
        self.assertEqual([s["signal"] is not None for s in t["steps"]], [True, True, False])
        self.assertEqual(t["steps"][0]["buy"], str(px.index[301].date()))  # 線に届いた次の営業日
        self.assertAlmostEqual(t["cash_left_share"], THIRD, places=3)
        self.assertAlmostEqual(t["① その日に追加"], 0.79, places=4)
        self.assertGreater(t["② 段で待つ"], t["① その日に追加"])
        self.assertEqual(t["③ 現金のまま"], 1.0)


class ScorecardTest(unittest.TestCase):
    def _full(self, **over):
        inp = {
            "symbol": "TEST", "period": "1Q", "company_type": "一般",
            "roe": {"value": 12.0, "kind": "実績"},
            "fcf": {"value": 120.0, "net_income": 100.0},
            "dividend": {"change": "増配", "payout_pct": 30.0},
            "sales_yoy_pct": {"value": 12.0, "basis": "単四半期"},
            "margin_change_pt": {"value": 0.8, "basis": "単四半期"},
            "guidance": {"value": "上方修正"},
        }
        inp.update(over)
        return inp

    def test_boundaries_are_exclusive(self):
        f = lambda v: sc.score_margin_change({"value": v}).points  # noqa: E731
        self.assertEqual([f(0.5), f(0.49), f(0.3), f(-0.49), f(-0.5)], [2, 1, 1, 1, 0])
        g = lambda v: sc.score_sales({"value": v}).points  # noqa: E731
        self.assertEqual([g(10.0), g(9.99), g(0.0), g(-0.01)], [2, 1, 1, 0])
        h = lambda v: sc.score_roe({"value": v}).points  # noqa: E731
        self.assertEqual([h(10.0), h(9.9), h(8.0), h(7.9)], [2, 1, 1, 0])

    def test_dividend_table_has_no_gap(self):
        d = lambda ch, pay: sc.score_dividend({"change": ch, "payout_pct": pay}).points  # noqa: E731
        self.assertEqual(d("増配", 50.0), 2)
        self.assertEqual(d("増配", 65.0), 1)  # v1 では欄が無かった所（増配で配当性向 51〜80%）
        self.assertEqual(d("増配", 80.0), 1)
        self.assertEqual(d("増配", 80.1), 0)
        self.assertEqual(d("据え置き", 30.0), 1)
        self.assertEqual(d("減配", 10.0), 0)
        self.assertEqual(sc.score_dividend({"change": "無配"}).status, sc.NOT_APPLICABLE)

    def test_full_marks_and_change_counted_once(self):
        c = sc.score_card(self._full())
        self.assertEqual((c.level_points, c.level_max, c.change_points, c.total, c.total_max), (6.0, 6, 2.0, 8.0, 8))
        self.assertEqual(c.band, "高い")
        # 変化の 3 項目のうち 1 つだけ悪くても、真ん中の点で 1 回だけ数える
        c2 = sc.score_card(self._full(sales_yoy_pct={"value": -3.0}))
        self.assertEqual(c2.change_points, 2.0)

    def test_missing_value_is_pending_not_zero(self):
        c = sc.score_card(self._full(roe=None))
        self.assertEqual(c.band, sc.PENDING)
        self.assertIsNone(c.total)
        self.assertIn("ROE", c.pending)
        self.assertEqual(sc.shelf(c.band, ["高い"], "割安", prev_shelf="B 見張り"), "保留（B 見張りのまま）")

    def test_company_types(self):
        fin = sc.score_card(self._full(company_type="金融", fcf=None))
        self.assertEqual((fin.level_max, fin.total_max, fin.band), (4, 6, "高い"))
        order = sc.score_card(self._full(company_type="受注型"))
        self.assertEqual(order.band, sc.PENDING)  # 前受金の増えた分が分からない
        order2 = sc.score_card(self._full(company_type="受注型", fcf={"value": 120.0, "net_income": 100.0, "advances_change": 60.0}))
        self.assertEqual([i.points for i in order2.items if i.key == "fcf"], [1])  # 120-60=60 は黒字だが純利益より少ない
        red = sc.score_card(self._full(company_type="赤字成長"))
        self.assertEqual(red.band, "採点しない")

    def test_shelves(self):
        self.assertEqual(sc.shelf("高い", [], "割安"), "B 見張り（初回）")  # 初回は割安でも A にしない
        self.assertEqual(sc.shelf("高い", ["高い"], "割安"), "A 買いの候補")
        self.assertEqual(sc.shelf("高い", ["高い"], "割安でない"), "B 見張り")
        self.assertEqual(sc.shelf("高い", ["高い"], sc.PENDING), "B 見張り")
        self.assertEqual(sc.shelf("中", ["高い"], "割安"), "C 様子見")
        self.assertEqual(sc.shelf("低い", ["中"], "割安"), "C 様子見（低いの1期目）")
        self.assertEqual(sc.shelf("低い", ["低い"], "割安"), "D 外す")
        self.assertEqual(sc.shelf("高い", ["高い"], "割安", dividend_cut=True), "D 外す")

    def test_cheap_tag_needs_two_known(self):
        self.assertEqual(sc.cheap_tag(None, 15.0, 1.2, None, None), sc.PENDING)
        self.assertEqual(sc.cheap_tag(12.0, 15.0, 1.2, 1.0, 2.0), "割安")
        self.assertEqual(sc.cheap_tag(30.0, 15.0, 3.0, 1.0, 2.0), "割安でない")

    def test_notes_keep_basis_and_one_off(self):
        c = sc.score_card(self._full(sales_yoy_pct={"value": 19.4, "basis": "累計"}, fcf={"value": 120.0, "net_income": 100.0, "one_off": "事業の売却の入金を含む"}))
        self.assertTrue(any("累計" in n for n in c.notes))
        self.assertTrue(any("事業の売却" in n for n in c.notes))


class PaperLedgerTest(unittest.TestCase):
    def _stamps(self, **kw):
        base = {"announced_at": "2027-01-22 15:30", "material_at": "2027-01-22 16:00", "scored_at": "2027-01-23 10:00", "approved_at": "2027-01-25 12:40"}
        base.update(kw)
        return {k: pl.parse_local(v) for k, v in base.items()}

    def test_no_fill_until_all_four_timestamps(self):
        opens = pl.session_opens(pd.bdate_range("2027-01-22", periods=5), "JP")
        self.assertIsNone(pl.first_fill_session(self._stamps(approved_at=None), opens))

    def test_friday_announcement_approved_monday_noon_fills_tuesday_open(self):
        # 金曜の引け後に発表 → 月曜の昼に承認 → 月曜の朝の値段は使えない。火曜の寄り付き。
        opens = pl.session_opens(pd.bdate_range("2027-01-22", periods=5), "JP")
        o = pl.first_fill_session(self._stamps(), opens)
        self.assertEqual(o, datetime(2027, 1, 26, 9, 0, tzinfo=JST))

    def test_us_open_is_judged_in_new_york_time(self):
        opens = pl.session_opens(pd.bdate_range("2027-01-25", periods=3), "US")
        # 日本時間 1/25 23:00 = NY 9:00（寄り付き 9:30 の前）→ 同じ日の寄り付きで良い
        a = pl.first_fill_session(self._stamps(approved_at="2027-01-25 23:00"), opens)
        self.assertEqual(a.date().isoformat(), "2027-01-25")
        # 日本時間 1/25 23:40 = NY 9:40（寄り付きの後）→ 次の日
        b = pl.first_fill_session(self._stamps(approved_at="2027-01-25 23:40"), opens)
        self.assertEqual(b.date().isoformat(), "2027-01-26")

    def test_settle_uses_same_day_for_stock_and_benchmark_and_skips_score_only(self):
        idx = pd.bdate_range("2027-01-22", periods=6)
        stock = pd.Series([100, 101, np.nan, 103, 104, 105.0], index=idx)  # 26 日（火）は寄らず
        bench = pd.Series([10, 11, 12, 13, 14, 15.0], index=idx)
        row = pl.new_row(symbol="X.T", market="JP", period="3Q", decision="見送り", announced_at="2027-01-22 15:30", material_at="2027-01-22 16:00", scored_at="2027-01-23 10:00", approved_at="2027-01-25 12:40")
        out = pl.settle_row(row, stock, bench)
        self.assertEqual((out["fill_session"], out["fill_price"], out["bench_fill_price"]), ("2027-01-27", 103.0, 13.0))
        only = pl.new_row(symbol="Y.T", market="JP", period="3Q", decision="採点だけ", announced_at="2027-01-22 15:30", material_at="2027-01-22 16:00", scored_at="2027-01-23 10:00", approved_at="2027-01-25 12:40")
        self.assertEqual(pl.settle_row(only, stock, bench)["fill_price"], "")

    def test_ledger_roundtrip_and_two_separate_reports(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ledger.csv"
            rows = [
                pl.new_row(symbol="A.T", market="JP", period="3Q", sector="医療", decision="仮買い", band="高い", fields_scored="6", fields_corrected="1", owner_minutes="5", fill_session="2027-01-26", fill_price="100", bench_fill_price="10", announced_at="2027-01-22 15:30", material_at="2027-01-22 16:00", scored_at="2027-01-23 10:00", approved_at="2027-01-25 12:40"),
                pl.new_row(symbol="B.T", market="JP", period="3Q", sector="電力", decision="見送り", band="中", fields_scored="6", fields_corrected="0", owner_minutes="3", fill_session="2027-01-26", fill_price="50", bench_fill_price="10", announced_at="2027-01-22 15:30", material_at="2027-01-22 16:00", scored_at="2027-01-23 10:00", approved_at=""),
            ]
            pl.write_ledger(rows, path)
            back = pl.read_ledger(path)
            self.assertEqual(len(back), 2)
            q = pl.reading_quality(back)
            self.assertEqual((q["fields_scored"], q["fields_corrected_by_owner"], q["rows_with_all_four_timestamps"]), (12, 1, "1/2"))
            self.assertEqual(q["owner_reason_filled"], 0)
            perf = pl.performance(back, lambda s, day: {"A.T": 0.10, "B.T": 0.30, "1306.T": 0.05}[s])
            self.assertEqual(perf["仮買い"]["n"], 1)
            self.assertAlmostEqual(perf["仮買い"]["mean_excess_pct"], 5.0)
            self.assertAlmostEqual(perf["見送り"]["mean_excess_pct"], 25.0)  # 見送った物も同じ決まりで残る


class EraTest(unittest.TestCase):
    def test_era_members_uses_the_list_in_force_on_that_day(self):
        eras = {"2000-01-01": ["A", "B"], "2005-01-01": ["B", "C"]}
        self.assertEqual(era_members(eras, pd.Timestamp("1999-06-01")), set())
        self.assertEqual(era_members(eras, pd.Timestamp("2003-06-01")), {"A", "B"})
        self.assertEqual(era_members(eras, pd.Timestamp("2005-01-01")), {"B", "C"})  # C の 2003 年の決算は数えない


class FundNavTest(unittest.TestCase):
    def test_parse_nav_csv(self):
        body = "テスト ファンド\n基準日,基準価額(円),基準価額（分配金再投資）(円),分配金（税引前）(円),純資産総額（億円）\n2020/01/06,10000,10000,,1\n2020/01/07,10100,10100,,1\n".encode("shift_jis")
        name, df = parse_nav_csv(body)
        self.assertEqual(name, "テスト ファンド")
        self.assertEqual(list(df["px"]), [10000.0, 10100.0])
        self.assertEqual(df.index[1], pd.Timestamp("2020-01-07"))

    def test_weights_and_blend(self):
        w = parse_weights("111:7,222:1,333:1")
        self.assertAlmostEqual(sum(w.values()), 1.0)
        self.assertAlmostEqual(w["111"], 7 / 9)
        with self.assertRaises(ValueError):
            parse_weights("111:0")
        a = _series([100.0, 110.0, 110.0])
        b = _series([100.0, 100.0, 50.0])
        x = blend({"a": a, "b": b}, {"a": 0.5, "b": 0.5}, base=100.0)
        self.assertAlmostEqual(x.iloc[1], 105.0)  # +10% と 0% の半分ずつ
        self.assertAlmostEqual(x.iloc[2], 105.0 * 0.75)  # 0% と -50% の半分ずつ（毎日そろえ直す）

    def test_compare_judges_counts_days_below_line(self):
        a = _series([100.0] * 80 + [85.0] * 20)
        b = _series([100.0] * 80 + [95.0] * 20)
        r = compare_judges(a, b)
        self.assertEqual((r["-10%"]["a_days"], r["-10%"]["b_days"], r["-10%"]["only_a_days"]), (20, 0, 20))
        self.assertEqual(r["a_now_pct"], -15.0)


if __name__ == "__main__":
    unittest.main()
