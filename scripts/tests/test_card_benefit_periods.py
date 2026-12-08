"""614 年間特典: 段ごとの集計期間と年会費の消費税の除外（架空の値だけ）。"""
import csv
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


HEAD = ["日付", "方法", "支払元", "お店", "品目", "支出", "集計の設定"]


def write_csv(d, rows):
    p = d / "zaim.csv"
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEAD)
        for r in rows:
            w.writerow([r["date"], r.get("method", "payment"), r["pay"], r["shop"], r["item"],
                        r["amount"], r.get("flag", "常に集計に含める")])
    return p


def refresh(rows, today=TODAY, state=None, cfg=CFG):
    d = Path(tempfile.mkdtemp())
    # index の行は使わない（CSV の場所と更新日だけ）
    (d / "zaim_learn_csv_index.json").write_text(json.dumps(
        {"updated_at": today.isoformat(), "csv": str(write_csv(d, rows)), "rows": {}}), encoding="utf-8")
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


class CsvNetTests(unittest.TestCase):
    def usage(self, rows):
        state, _ = refresh(rows)
        return state["bonvoy"]["zaim"]["usage_yen"]

    def test_negative_rows_are_netted(self):
        self.assertEqual(self.usage([row("2026-04-10", 1_000), row("2026-04-10", -300, shop="店")]), 700)

    def test_identical_lines_are_not_merged(self):
        self.assertEqual(self.usage([row("2026-04-10", 200), row("2026-04-10", 200),
                                     row("2026-04-10", -50), row("2026-04-10", -50)]), 300)

    def test_rows_excluded_from_zaim_totals_still_count_as_card_usage(self):
        self.assertEqual(self.usage([row("2026-04-10", 800) | {"flag": "集計に含めない"}]), 800)

    def test_non_payment_rows_are_not_added(self):
        self.assertEqual(self.usage([row("2026-04-10", 100),
                                     row("2026-04-11", 9_000) | {"method": "balance"},
                                     row("2026-04-12", 9_000) | {"method": "income"}]), 100)

    def test_unexpected_columns_fail_instead_of_zero(self):
        d = Path(tempfile.mkdtemp())
        (d / "bad.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        (d / "zaim_learn_csv_index.json").write_text(
            json.dumps({"csv": str(d / "bad.csv"), "rows": {}}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": str(d)}):
            src = c.refresh_bonvoy_checked({}, CFG, TODAY)
        self.assertEqual((src["status"], src["error_code"]), (c.SRC_FAILED, "zaim_csv_unreadable"))


NEW_MAIL = (
    "本メールでは、2026年11月15日現在のご利用状況と継続特典の達成状況をご案内します。\n"
    " 123,456円（税込）\n現時点では、進呈予定ポイントはございません\n"
    "集計期間：2026年6月1日～2027年6月30日\n"
)
OLD_MAIL = NEW_MAIL.replace("集計期間：", "集計期間：2026年6月1日～2026年9月30日\n集計期間：")
OLIVE_CFG = {"pace": {}, "cards": {"olive": {
    "name": "カードO", "short": "O", "usage_source": "gmail_monthly", "stale_days": 45,
    "period": {"type": "fixed", "start": "2026-06-01", "end": "2027-06-30"},
    "tiers": [{"id": "t", "label": "目標", "threshold_yen": 1_000_000, "reward": "r",
               "threshold_status": "estimated"}]}}}


class OliveMailTests(unittest.TestCase):
    TODAY = date(2026, 12, 1)

    def fetch(self, body, state):
        queries = []

        def orca(args, timeout=60):
            if args[0] == "search":
                queries.append(args[1])
                return {"ok": True, "result": {"threads": [{"ref": "r0"}]}}
            return {"ok": True, "result": {"messages": [{"body": body}]}}

        with mock.patch.object(c, "_orca_json", orca):
            return c.fetch_olive_checked(state, cfg=OLIVE_CFG, today=self.TODAY), queries[0]

    def test_searches_both_subjects_and_reads_new_mail(self):
        state = {}
        r, q = self.fetch(NEW_MAIL, state)
        self.assertIn("subject:継続特典条件達成状況 OR subject:各種特典条件達成状況", q)
        self.assertEqual((r["status"], r["added"]), (c.SRC_OK, 1))
        snap = state["olive"]["snapshots"][0]
        self.assertEqual(
            (snap["as_of"], snap["usage_yen"], snap["period_start"], snap["period_end"]),
            ("2026-11-15", 123_456, "2026-06-01", "2027-06-30"))
        self.assertTrue(c.compute_card("olive", OLIVE_CFG, state, self.TODAY)["reliable"])

    def test_old_mail_with_two_periods_takes_the_continuous_one(self):
        self.assertEqual(c.parse_olive_period(OLD_MAIL), ("2026-06-01", "2027-06-30"))
        self.assertIsNone(c.parse_olive_period("期間の記載なし"))

    def test_other_period_is_not_used_for_recommendation(self):
        state = {}
        self.fetch(NEW_MAIL.replace("2027年6月30日", "2027年3月31日"), state)
        card = c.compute_card("olive", OLIVE_CFG, state, self.TODAY)
        self.assertFalse(card["reliable"])
        self.assertIn("集計期間が設定と違う", card["unreliable_reason"])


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
