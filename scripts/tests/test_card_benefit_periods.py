"""614 年間特典: 段ごとの集計期間と年会費の消費税の除外（架空の値だけ）。"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_card_benefit_watch as c  # noqa: E402

CARD = {
    "name": "カードB", "short": "B", "usage_source": "zaim_estimate",
    "period": {"type": "annual_from", "month": 3, "day": 1},
    "zaim_pay_contains": "FOO CARD", "zaim_exclude_keywords": ["年会費"],
    "zaim_fee_tax": {"fee_keyword": "年会費", "tax_shop": "消費税"},
    "tiers": [
        {"id": "night", "label": "宿泊", "threshold_yen": 200_000, "reward": "r",
         "threshold_status": "confirmed"},
        {"id": "elite", "label": "上級会員", "threshold_yen": 300_000, "reward": "r",
         "threshold_status": "confirmed", "period": {"type": "annual_from", "month": 1, "day": 1}},
    ],
}
CFG = {"pace": {"reach_ratio": 1.0, "tight_ratio": 1.5}, "zaim_stale_days": 10, "cards": {"bonvoy": CARD}}
TODAY = date(2026, 10, 1)


def row(day, amount, shop="店", pay="FOO CARD"):
    return {"date": day, "amount": amount, "shop": shop, "item": "", "pay": pay}


def refresh(rows, today=TODAY, state=None, cfg=CFG):
    d = Path(tempfile.mkdtemp())
    (d / "zaim_learn_csv_index.json").write_text(json.dumps(
        {"updated_at": today.isoformat(), "rows": {str(i): r for i, r in enumerate(rows)}}), encoding="utf-8")
    state = {} if state is None else state
    with mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": str(d)}):
        src = c.refresh_bonvoy_checked(state, cfg, today)
    state.setdefault("sources", {})["bonvoy"] = src
    return state, src


def tiers(state, today=TODAY, cfg=CFG):
    card = c.compute_card("bonvoy", cfg, state, today)
    return card, {t["id"]: t for t in card["tiers"]}


class ConfigTests(unittest.TestCase):
    def test_platinum_is_calendar_year_and_free_night_from_march(self):
        card = c.load_config()["cards"]["bonvoy"]
        by_id = {t["id"]: t for t in card["tiers"]}
        today = date(2026, 12, 8)
        self.assertEqual(c.tier_period(card, by_id["platinum"], today), (date(2026, 1, 1), date(2026, 12, 31)))
        self.assertEqual(c.tier_period(card, by_id["free_night"], today), (date(2026, 3, 1), date(2027, 2, 28)))


class TierPeriodTests(unittest.TestCase):
    ROWS = [row("2026-01-10", 50_000), row("2026-02-10", 40_000), row("2026-04-10", 100_000),
            row("2026-09-28", 20_000)]

    def test_each_tier_uses_its_own_period(self):
        state, src = refresh(self.ROWS)
        self.assertEqual(src["status"], c.SRC_OK)
        card, t = tiers(state)
        self.assertEqual((t["night"]["usage_yen"], t["elite"]["usage_yen"]), (120_000, 210_000))
        self.assertEqual((t["night"]["achieved_pct"], t["elite"]["achieved_pct"]), (60.0, 70.0))
        self.assertEqual((t["night"]["remaining_yen"], t["elite"]["remaining_yen"]), (80_000, 90_000))
        self.assertEqual((t["night"]["period_end"], t["elite"]["period_end"]), ("2027-02-28", "2026-12-31"))
        self.assertGreater(t["night"]["months_left"], t["elite"]["months_left"])
        # 残り約4.9か月と約3.0か月で、月あたり必要額もそれぞれ
        self.assertEqual(t["night"]["need_per_month_yen"], 16_234)
        self.assertEqual(t["elite"]["need_per_month_yen"], 30_104)
        self.assertTrue(card["tiers_own_period"])
        self.assertTrue(card["reliable"])

    def test_recommendation_looks_at_every_tier_period(self):
        # 先の段（宿泊）は届かないが、後の段（暦年）は届く
        cfg = {**CFG, "cards": {"bonvoy": {**CARD, "tiers": [
            {**CARD["tiers"][0], "threshold_yen": 5_000_000}, CARD["tiers"][1]]}}}
        state, _ = refresh(self.ROWS, cfg=cfg)
        card, t = tiers(state, cfg=cfg)
        self.assertEqual(t["night"]["verdict"], c.VERDICT_FAR)
        rec = c.recommend([card])
        self.assertEqual((rec["tier"], rec["verdict"]), ("上級会員", c.VERDICT_TIGHT))
        self.assertIn("12/31まで", rec["line"])

    def test_zero_rows_in_one_period_is_zero_not_missing(self):
        # 3月の起点直後: 宿泊の期間は 0 件、暦年には行がある
        today = date(2026, 3, 2)
        state, src = refresh([row("2026-01-10", 50_000)], today=today)
        self.assertEqual(src["status"], c.SRC_OK)
        _, t = tiers(state, today=today)
        self.assertEqual((t["night"]["usage_yen"], t["elite"]["usage_yen"]), (0, 50_000))

    def test_old_state_without_periods_waits_for_recount(self):
        state = {"bonvoy": {"zaim": {"usage_yen": 100_000, "as_of": "2026-09-28"}}}
        card, t = tiers(state)
        self.assertEqual(t["night"]["usage_yen"], 100_000)
        self.assertEqual(t["elite"]["verdict"], c.VERDICT_SHORT)
        self.assertIsNone(t["elite"]["achieved_pct"])
        self.assertFalse(card["reliable"])
        self.assertIn("再集計待ち", card["unreliable_reason"])

    def test_new_year_before_refresh_does_not_reuse_last_year(self):
        state, _ = refresh(self.ROWS)
        _, t = tiers(state, today=date(2027, 1, 5))
        self.assertEqual(t["elite"]["verdict"], c.VERDICT_SHORT)
        self.assertEqual(t["night"]["usage_yen"], 120_000)

    def test_previous_year_missing_from_data_is_not_shown_as_usage(self):
        # 年が替わって取込が今年分だけ: 3月始まりの期間は過少になるので数字を出さない
        today = date(2027, 1, 20)
        state, src = refresh([row("2027-01-15", 30_000)], today=today)
        self.assertEqual((src["status"], src["error_code"]), (c.SRC_PARTIAL, "zaim_period_not_covered"))
        card, t = tiers(state, today=today)
        self.assertEqual(t["night"]["verdict"], c.VERDICT_SHORT)
        self.assertIsNone(t["night"]["usage_yen"])
        self.assertEqual(t["elite"]["usage_yen"], 30_000)
        self.assertIn("前年分が未取込", card["unreliable_reason"])

    def test_slack_text_has_one_item_per_tier_with_deadline(self):
        state, _ = refresh(self.ROWS)
        text = c.build_slack_text(c.compute(CFG, state, TODAY), header="H", dash_url="u", mask=True)
        lines = text.splitlines()
        self.assertEqual(lines[1], "1. B: 宿泊 60%（概算・10/01時点）")
        self.assertTrue(lines[2].startswith("   2/28まで あと"))
        self.assertEqual(lines[3], "2. B: 上級会員 70%（概算・10/01時点）")
        self.assertTrue(lines[4].startswith("   12/31まで あと"))


class FeeTaxTests(unittest.TestCase):
    PERIOD = (date(2026, 3, 1), date(2027, 2, 28))

    def total(self, *rows):
        agg = c.aggregate_zaim({"rows": {str(i): r for i, r in enumerate(rows)}}, CARD, self.PERIOD)
        return agg["usage_yen"] if agg else 0

    def test_tax_row_next_to_annual_fee_is_excluded(self):
        self.assertEqual(self.total(
            row("2026-05-15", 10_000, shop="基本カード年会費"),
            row("2026-05-15", 1_000, shop="消費税"),
            row("2026-05-15", 700),
        ), 700)

    def test_other_tax_rows_are_kept(self):
        fee = row("2026-05-15", 10_000, shop="基本カード年会費")
        self.assertEqual(self.total(fee, row("2026-05-16", 11, shop="消費税")), 11)  # 別の日
        self.assertEqual(self.total(fee, row("2026-05-15", 22, shop="消費税", pay="FOO CARD 家族")), 22)  # 別のカード
        self.assertEqual(self.total(fee, row("2026-05-15", 33, shop="店 消費税（外税）")), 33)  # 他の店の外税
        self.assertEqual(self.total(row("2026-04-01", 44, shop="消費税")), 44)  # 年会費が無い日


if __name__ == "__main__":
    unittest.main()
