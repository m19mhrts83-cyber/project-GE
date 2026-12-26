"""中期の検証・データの清掃・手数料0円の回し直しの土台のテスト（ネットワークを使わない）。

  cd scripts && python -m unittest discover -s stock_fx_backtest/tests -t .
"""
from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from stock_fx_backtest import fx
from stock_fx_backtest.costs import no_commission
from stock_fx_backtest.data import add_dividend_accrual, clean_calendar, drop_untraded
from stock_fx_backtest.metrics import cost_drag
from stock_fx_backtest.midterm import DipConfig, dip_episodes, irr_annual, lump_wait, simulate_basket, simulate_dip
from stock_fx_backtest.run_cheapest import after_tax_cagr, block_bootstrap_p
from stock_fx_backtest.sim import SimConfig, SimResult, simulate


def _series(vals, start="2020-01-01"):
    return pd.Series(np.array(vals, float), index=pd.bdate_range(start, periods=len(vals)))


class CleaningTest(unittest.TestCase):
    def test_drop_untraded_rows(self):
        idx = pd.bdate_range("2020-01-01", periods=4)
        df = pd.DataFrame({"close": [1.0, 2.0, 3.0, 4.0], "volume": [10, 0, np.nan, 5]}, index=idx)
        out, n = drop_untraded(df)
        self.assertEqual(n, 2)
        self.assertEqual(list(out["close"]), [1.0, 4.0])

    def test_holiday_row_is_dropped(self):
        idx = pd.bdate_range("2020-01-01", periods=4)
        close = pd.DataFrame({"A": [1.0, np.nan, 1.0, 1.0], "B": [1.0, np.nan, 1.0, 1.0], "C": [1.0, 1.0, 1.0, 1.0]}, index=idx)
        panel = {k: close.copy() for k in ("open", "close", "px_close", "dividend", "volume")}
        out, dropped = clean_calendar(panel)
        self.assertEqual(dropped, [str(idx[1].date())])
        self.assertEqual(len(out["close"]), 3)

    def test_dividend_accrual_adds_yield(self):
        px = _series([100.0] * 253)
        tr = add_dividend_accrual(px, pd.Series([0.0252], index=[px.index[0]]))
        self.assertAlmostEqual(tr.iloc[-1] / tr.iloc[0], (1 + 0.0252 / 252) ** 252, places=6)


class TargetExitTest(unittest.TestCase):
    def test_sells_only_when_price_returns_to_high_seen_at_signal(self):
        idx = pd.bdate_range("2020-01-01", periods=8)
        px = pd.DataFrame({"A": [100.0, 70.0, 70.0, 60.0, 80.0, 99.0, 100.0, 100.0]}, index=idx)
        entry = pd.DataFrame({"A": [False, True] + [False] * 6}, index=idx)
        never = pd.DataFrame(False, index=idx, columns=["A"])
        high = px.cummax()  # サインの日（2日目）の高値は 100
        cfg = SimConfig(capital=1000.0, n_slots=1, slippage_bps=0.0, commission=no_commission)
        res = simulate(px, px, entry, never, None, cfg, str(idx[0].date()), exit_target=high, ref_px=px)
        self.assertEqual(len(res.trades), 1)
        self.assertEqual(res.trades.iloc[0]["exit_date"], idx[7])  # 100 に戻った 7 日目の翌営業日に売る（80 や 99 では売らない）


class DipTest(unittest.TestCase):
    def test_dca_buys_every_month_and_dip_rule_waits(self):
        px = _series([100.0] * 300)
        dca = simulate_dip(px, px, DipConfig(threshold=None, cost=0.0, tax=0.0))
        wait = simulate_dip(px, px, DipConfig(threshold=0.2, cost=0.0, tax=0.0))
        self.assertAlmostEqual(dca["final_after_tax_multiple"], 1.0, places=6)
        self.assertGreater(dca["n_buys"], 10)
        self.assertEqual(wait["n_buys"], 0)
        self.assertAlmostEqual(wait["cash_avg_pct"], 100.0, places=3)

    def test_dip_rule_buys_the_day_after_the_signal(self):
        vals = [100.0] * 80 + [75.0] * 40
        px = _series(vals)
        r = simulate_dip(px, px, DipConfig(threshold=0.2, cost=0.0, tax=0.0))
        self.assertEqual(r["first_buy"], str(px.index[81].date()))

    def test_recover_exit_pays_tax_on_gain(self):
        vals = [100.0] * 80 + [75.0] * 40 + [100.0] * 40
        px = _series(vals)
        free = simulate_dip(px, px, DipConfig(threshold=0.2, exit="recover", cost=0.0, tax=0.0))
        taxed = simulate_dip(px, px, DipConfig(threshold=0.2, exit="recover", cost=0.0, tax=0.2))
        self.assertGreater(free["n_sells"], 0)
        self.assertGreater(taxed["tax_paid"], 0)
        self.assertLess(taxed["final_after_tax_multiple"], free["final_after_tax_multiple"])

    def test_episode_and_lump_wait(self):
        vals = [100.0] * 80 + [70.0] * 300 + [120.0] * 1400
        px = _series(vals, "2010-01-01")
        ep = dip_episodes(px, px, 0.2)
        self.assertEqual(len(ep), 1)
        self.assertEqual(ep.iloc[0]["trigger"], px.index[80])
        lw = lump_wait(px, px, 0.2, 5)
        self.assertGreater(lw["n_starts"], 0)

    def test_irr(self):
        d = [pd.Timestamp("2020-01-01"), pd.Timestamp("2021-01-01")]
        self.assertAlmostEqual(irr_annual(d, [-100.0, 110.0]), 0.10, places=3)

    def test_basket_buys_only_masked_names(self):
        idx = pd.bdate_range("2020-01-01", periods=60)
        close = pd.DataFrame({"A": 100.0, "B": 100.0}, index=idx)
        mask = pd.DataFrame({"A": True, "B": False}, index=idx)
        r = simulate_basket(close, mask, cost=0.0, tax=0.0)
        self.assertEqual(r["n_names_held"], 1)


class TimingAndTaxTest(unittest.TestCase):
    def test_month_end_only_and_delay(self):
        idx = pd.bdate_range("2020-01-01", "2020-03-31")
        pos = pd.Series(np.where(np.arange(len(idx)) % 2 == 0, 1.0, 0.0), index=idx)
        m = fx.month_end_only(pos)
        jan_last = idx[idx.month == 1][-1]
        self.assertTrue((m[idx.month == 2] == pos[jan_last]).iloc[:-1].all())
        self.assertEqual(fx.delay(pos).iloc[1], pos.iloc[0])

    def test_after_tax_for_buy_and_hold_taxes_only_final_gain(self):
        idx = pd.to_datetime(["2020-01-01", "2021-01-01", "2022-01-01"])
        res = SimResult(equity=pd.Series([100.0, 110.0, 121.0], index=idx), trades=pd.DataFrame(), n_orders=0, commission_paid=0, slippage_paid=0, turnover=0)
        after = 121.0 - 21.0 * 0.20315
        self.assertAlmostEqual(after_tax_cagr(res, 100.0), round(((after / 100.0) ** 0.5 - 1) * 100, 2), delta=0.02)

    def test_cost_drag_aligns_start(self):
        idx = pd.to_datetime(["2020-01-01", "2021-01-01"])
        gross = pd.Series([200.0, 220.0], index=idx)
        net = pd.Series([100.0, 108.0], index=idx)
        self.assertAlmostEqual(cost_drag(net, gross)["cost_eaten_pct_of_gross_profit"], 20.0, delta=0.1)

    def test_bootstrap_p_small_for_clear_edge(self):
        rng = np.random.default_rng(1)
        d = pd.Series(rng.normal(0.002, 0.005, 1500))
        self.assertLess(block_bootstrap_p(d, n=300), 0.05)


if __name__ == "__main__":
    unittest.main()
