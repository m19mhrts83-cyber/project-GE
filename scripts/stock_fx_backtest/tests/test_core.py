"""検証の道具の単体テスト（ネットワークを使わない）。

  cd scripts && uv run --with pandas --with numpy python -m unittest discover -s stock_fx_backtest/tests -t . -v
"""
from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from stock_fx_backtest import fx, rules
from stock_fx_backtest.costs import eshiten_kobetsu, eshiten_teigaku, no_commission
from stock_fx_backtest.data import pow10_jump, repair_dividends, repair_scale, total_return_factor
from stock_fx_backtest.metrics import equity_metrics, expected_max_sharpe_by_luck, walk_forward_select
from stock_fx_backtest.sim import SimConfig, simulate


def frame(values, cols=("A",), start="2020-01-01"):
    idx = pd.bdate_range(start, periods=len(values))
    return pd.DataFrame(np.array(values, float).reshape(len(values), -1), index=idx, columns=list(cols))


class CostTest(unittest.TestCase):
    def test_kobetsu_brackets(self):
        self.assertEqual(eshiten_kobetsu(0), 0)
        self.assertEqual(eshiten_kobetsu(100_000), 77)
        self.assertEqual(eshiten_kobetsu(100_001), 99)
        self.assertEqual(eshiten_kobetsu(500_000), 187)
        self.assertEqual(eshiten_kobetsu(20_000_000), 1_100)

    def test_teigaku_free_tier_and_overflow(self):
        self.assertEqual(eshiten_teigaku(120_000), 0)
        self.assertEqual(eshiten_teigaku(120_001), 176)
        self.assertEqual(eshiten_teigaku(10_000_000), 2_783)
        self.assertEqual(eshiten_teigaku(11_500_000), 2_783 + 253 * 2)


class SimTest(unittest.TestCase):
    def test_no_lookahead_signal_fills_next_open(self):
        # 2日目の終値でサイン → 3日目の始値(200)で買う。100→200 の上げは取れない。
        px = frame([100, 100, 200, 200])
        entry = frame([0, 1, 0, 0]).astype(bool)
        exit_ = frame([0, 0, 0, 0]).astype(bool)
        cfg = SimConfig(capital=1_000_000, n_slots=1, slippage_bps=0, commission=no_commission)
        res = simulate(px, px, entry, exit_, None, cfg, "2020-01-01")
        self.assertAlmostEqual(res.equity.iloc[-1], 1_000_000, places=6)
        self.assertEqual(res.n_orders, 1)

    def test_buy_and_hold_matches_price_ratio(self):
        px = frame([100, 100, 110, 121])
        e, x, s = rules.always_hold(px)
        cfg = SimConfig(capital=1_000_000, n_slots=1, slippage_bps=0, commission=no_commission)
        res = simulate(px, px, e, x, s, cfg, "2020-01-01")
        # 1日目の終値でサイン → 2日目の始値 100 で買う → 121 まで
        self.assertAlmostEqual(res.equity.iloc[-1] / 1_000_000, 1.21, places=9)

    def test_costs_reduce_equity_and_trades_are_recorded(self):
        px = frame([100, 100, 100, 100, 100])
        entry = frame([1, 0, 0, 0, 0]).astype(bool)
        exit_ = frame([0, 0, 1, 0, 0]).astype(bool)
        cfg = SimConfig(capital=1_000_000, n_slots=1, slippage_bps=10)
        res = simulate(px, px, entry, exit_, None, cfg, "2020-01-01")
        self.assertLess(res.equity.iloc[-1], 1_000_000)
        self.assertEqual(len(res.trades), 1)
        self.assertLess(res.trades["pnl"].iloc[0], 0)
        self.assertEqual(res.n_orders, 2)
        self.assertAlmostEqual(1_000_000 - res.equity.iloc[-1], res.commission_paid + res.slippage_paid, delta=1.0)

    def test_stop_and_max_hold(self):
        px = frame([100, 100, 90, 90, 90, 90])
        entry = frame([1, 0, 0, 0, 0, 0]).astype(bool)
        exit_ = frame([0] * 6).astype(bool)
        cfg = SimConfig(n_slots=1, slippage_bps=0, commission=no_commission, stop_pct=0.08)
        res = simulate(px, px, entry, exit_, None, cfg, "2020-01-01")
        self.assertEqual(len(res.trades), 1)  # -10% の終値で損切り → 翌日の始値で売り
        self.assertEqual(res.trades["days"].iloc[0], 2)

    def test_daily_flat_course_is_free_under_limit(self):
        from stock_fx_backtest.costs import eshiten_teigaku as flat

        px = frame([100, 100, 100, 100])
        e, x, s = rules.always_hold(px)
        cfg = SimConfig(capital=100_000, n_slots=1, slippage_bps=0, daily_commission=flat)
        res = simulate(px, px, e, x, s, cfg, "2020-01-01")
        self.assertEqual(res.commission_paid, 0)


class DataRepairTest(unittest.TestCase):
    def test_pow10_jump(self):
        self.assertEqual(pow10_jump(0.098), -1)
        self.assertEqual(pow10_jump(10.48), 1)
        self.assertEqual(pow10_jump(99.3), 2)
        self.assertEqual(pow10_jump(1.4), 0)
        self.assertEqual(pow10_jump(0.5), 0)

    def test_repair_scale_and_glitch(self):
        idx = pd.bdate_range("2020-01-01", periods=6)
        raw = pd.DataFrame({c: [1000, 1010, 101, 1030, 104, 105] for c in ("Open", "High", "Low", "Close")}, index=idx, dtype=float)
        fixed, fixes = repair_scale(raw)
        np.testing.assert_allclose(fixed["Close"].to_numpy(), [100, 101, 101, 103, 104, 105])
        self.assertEqual(len(fixes), 3)

    def test_dividend_repair_and_total_return(self):
        idx = pd.bdate_range("2020-01-01", periods=4)
        close = pd.Series([100.0, 100.0, 98.0, 98.0], index=idx)
        div = pd.Series([0.0, 0.0, 20.0, 0.0], index=idx)  # 20% は桁ずれ → 2.0
        fixed, fixes = repair_dividends(div, close)
        self.assertAlmostEqual(fixed.iloc[2], 2.0)
        f = total_return_factor(close, fixed)
        tr = close * f
        self.assertAlmostEqual(tr.iloc[-1] / tr.iloc[0], 1.0, places=9)  # 2円の配当で 2円下げ → 配当込みは横ばい


class RuleTest(unittest.TestCase):
    def test_month_end_flags(self):
        idx = pd.bdate_range("2020-01-27", "2020-02-05")
        flags = rules.month_end_flags(idx)
        self.assertTrue(flags.loc["2020-01-31"])
        self.assertFalse(flags.loc["2020-01-30"])

    def test_donchian_uses_only_past(self):
        px = frame(list(range(100, 160)) + [300])
        e, _, _ = rules.donchian_breakout(px, 55, 20)
        self.assertTrue(e.iloc[-1, 0])
        # 最後の値を変えても、それより前のサインは変わらない
        px2 = px.copy()
        px2.iloc[-1, 0] = 1
        e2, _, _ = rules.donchian_breakout(px2, 55, 20)
        pd.testing.assert_frame_equal(e.iloc[:-1], e2.iloc[:-1])


class FxTest(unittest.TestCase):
    def _df(self, px, diff=3.65):
        idx = pd.date_range("2020-01-01", periods=len(px), freq="D")
        return pd.DataFrame({"px": px, "r_us": diff, "r_jp": 0.0, "diff": diff}, index=idx)

    def test_swap_accrues_for_long_and_costs_for_short(self):
        df = self._df([100.0] * 11)
        cost = fx.FxCost(spread_yen=0, slippage_yen=0, swap_markup_pct=0)
        long_ = fx.simulate_fx(df, pd.Series(1.0, index=df.index), cost)["equity"].iloc[-1]
        short = fx.simulate_fx(df, pd.Series(-1.0, index=df.index), cost)["equity"].iloc[-1]
        self.assertAlmostEqual(long_, (1 + 0.0365 / 365) ** 10, places=9)
        self.assertLess(short, 1.0)

    def test_spike_cleaning(self):
        s = pd.Series([100.0, 100.0, 117.0, 100.5, 100.0], index=pd.date_range("2020-01-01", periods=5))
        cleaned, fixed = fx.clean_spikes(s)
        self.assertEqual(len(fixed), 1)
        self.assertLess(cleaned.iloc[2], 101)

    def test_flat_on_events_skips_event_day_move(self):
        df = self._df([100.0, 100.0, 110.0, 110.0], diff=0.0)
        pos = pd.Series(1.0, index=df.index)
        cost = fx.FxCost(spread_yen=0, slippage_yen=0, swap_markup_pct=0)
        flat = fx.flat_on_events(pos, pd.DatetimeIndex([df.index[2]]))
        self.assertAlmostEqual(fx.simulate_fx(df, flat, cost)["equity"].iloc[-1], 1.0)
        self.assertAlmostEqual(fx.simulate_fx(df, pos, cost)["equity"].iloc[-1], 1.1)


class MetricsTest(unittest.TestCase):
    def test_cagr(self):
        idx = pd.to_datetime(["2020-01-01", "2021-01-01", "2022-01-01"])
        m = equity_metrics(pd.Series([100.0, 110.0, 121.0], index=idx))
        self.assertAlmostEqual(m["cagr_pct"], 10.0, delta=0.05)

    def test_luck_bar_grows_with_trials(self):
        self.assertGreater(expected_max_sharpe_by_luck(50, 10), expected_max_sharpe_by_luck(5, 10))

    def test_walk_forward_uses_only_prior_years(self):
        idx = pd.bdate_range("2015-01-01", "2021-12-31")
        rng = np.random.default_rng(0)
        a = pd.Series(rng.normal(0.001, 0.01, len(idx)), index=idx)
        b = pd.Series(rng.normal(-0.001, 0.01, len(idx)), index=idx)
        r, picks = walk_forward_select({"a": a, "b": b}, 5)
        self.assertEqual([p["year"] for p in picks], [2020, 2021])
        self.assertTrue(all(p["pick"] == "a" for p in picks))


if __name__ == "__main__":
    unittest.main()
