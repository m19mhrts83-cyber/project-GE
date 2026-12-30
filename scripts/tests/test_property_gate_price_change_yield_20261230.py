"""値下げした物件にも前の見送りを出す・掲載利回りの検算（アイテム802）。通信はしない。値はすべて架空。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_property_gate_lib as lib  # noqa: E402
import jarvis_property_gate_precheck as pc  # noqa: E402

CFG = {
    "enabled": True,
    "required": list(pc.DEFAULT_REQUIRED),
    "hold_when_insufficient": False,
    "non_listing_to_c": True,
    "hazard_radius_m": 250,
    "yield_mismatch": {"enabled": True, "min_diff_pt": 1.0},
}
LOC = "見本県見本市見本町3丁目12番5"
PRIOR = {
    "id": "00000000-0000-0000-0000-0000000000a1",
    "title": "見本町の戸建て",
    "status": "pass",
    "price_man": 1000.0,
    "inquiry_status": "none",
    "first_seen_at": "2026-11-01T00:00:00+00:00",
    "updated_at": "2026-11-02T00:00:00+00:00",
    "summary_json": {"location": "見本県見本市見本町3-12-5", "reason_line": "接道が足りない"},
}


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return type("R", (), {"data": self.rows})()


class FakeSb:
    def __init__(self, deals):
        self.deals = deals

    def table(self, name):
        return FakeQuery(self.deals)

    def rpc(self, name, params):
        return FakeQuery([])


def history(price: float | None, location: str = LOC, rows: list | None = None):
    return pc.same_property_history(
        {"id": "x"}, FakeSb(rows or [PRIOR]), location=location, price_man=price
    )


class PriceChangeTest(unittest.TestCase):
    def test_same_price_shows_prior_without_note(self) -> None:
        lines, flag, _, prior = history(1000.0)
        self.assertEqual(flag, "同じ物件は 11/02 に見送り済み")
        self.assertNotIn("price_change", prior)
        self.assertFalse(any("前回より" in ln for ln in lines))

    def test_price_down_20_percent_shows_prior_with_note(self) -> None:
        lines, flag, _, prior = history(800.0)
        note = "前回より20%下がった（前回 1,000万円・11/02）"
        self.assertEqual(flag, f"同じ物件は 11/02 に見送り済み・{note}")
        self.assertEqual(prior["reason"], "接道が足りない")
        self.assertTrue(any(note in ln and "接道が足りない" in ln for ln in lines))

    def test_price_up_is_noted(self) -> None:
        _, flag, _, _ = history(1100.0)
        self.assertIn("前回より10%上がった", flag)

    def test_within_one_percent_is_treated_as_same_price(self) -> None:
        _, flag, _, prior = history(995.0)
        self.assertEqual(flag, "同じ物件は 11/02 に見送り済み")
        self.assertNotIn("price_change", prior)

    def test_different_address_gets_nothing_when_price_differs(self) -> None:
        for loc in (
            "見本県見本市見本町3丁目12番8",  # 番が違う
            "見本県見本市見本町3丁目40番1",  # 丁目だけ同じ
            "見本県見本市見本町3丁目",  # 丁目までしか無い
            "見本県見本市見本町",  # 番地なし
            "見本県別例市見本町3丁目12番5",  # 市が違う
        ):
            lines, flag, _, _ = history(800.0, loc)
            self.assertEqual(flag, "", loc)
            self.assertFalse(any("前の判断：" in ln and "⚠️" in ln for ln in lines), loc)

    def test_price_in_title_is_not_read_as_lot_number(self) -> None:
        self.assertEqual(pc.lot_numbers("見本町480万", "見本町"), set())
        self.assertEqual(pc.lot_numbers("見本町10番地の3の土地", "見本町"), {(10, 3)})

    def test_card_shows_flag_and_note(self) -> None:
        deal = {
            "id": "00000000-0000-0000-0000-0000000000a2",
            "title": "見本町の戸建て 値下げ",
            "price_man": 800.0,
            "summary_json": {"snippet": f"価格：800万円\n住所：{LOC}\n"},
        }
        with mock.patch.object(pc, "history_lines", return_value=([], [])):
            pre = pc.run_precheck(deal, FakeSb([PRIOR]), online=False, cfg=CFG)
        card = lib.format_b_card(deal, {"reason": "x"}, include_action_links=False, pre=pre)
        self.assertIn("⚠️ *同じ物件は 11/02 に見送り済み・前回より20%下がった", card)
        self.assertIn("前の理由：接道が足りない", card)
        self.assertIn("前回より20%下がった", pc.compact(pre)["prior_flag"])


def facts(**kw: str) -> dict:
    return {k: {"value": v, "source": "見本"} for k, v in kw.items()}


class YieldMismatchTest(unittest.TestCase):
    def check(self, price=1000.0, units=None, min_diff=1.0, **kw):
        return pc.yield_mismatch(facts(**kw), price=price, units=units, cfg={"min_diff_pt": min_diff})

    def test_big_difference_is_reported(self) -> None:
        self.assertEqual(self.check(**{"yield": "15%", "rent_annual": "100万円"}), {"listed": 15.0, "calc": 10.0})

    def test_small_difference_is_quiet(self) -> None:
        self.assertIsNone(self.check(**{"yield": "10.5%", "rent_annual": "100万円"}))
        self.assertIsNotNone(self.check(min_diff=0.3, **{"yield": "10.5%", "rent_annual": "100万円"}))

    def test_missing_material_is_quiet(self) -> None:
        self.assertIsNone(self.check(**{"yield": "15%"}))
        self.assertIsNone(self.check(**{"rent_annual": "100万円"}))
        self.assertIsNone(self.check(price=None, **{"yield": "15%", "rent_annual": "100万円"}))

    def test_either_full_or_current_rent_matching_is_quiet(self) -> None:
        self.assertIsNone(self.check(**{"yield": "10%", "rent_annual": "100万円", "rent_current": "60万円"}))

    def test_monthly_rent_is_used_only_for_single_unit(self) -> None:
        kw = {"yield": "12%", "rent_monthly": "5万円"}
        self.assertIsNone(self.check(units=None, **kw))
        self.assertIsNone(self.check(units=6, **kw))
        self.assertEqual(self.check(units=1, **kw), {"listed": 12.0, "calc": 6.0})

    def test_range_yield_is_not_compared(self) -> None:
        self.assertIsNone(self.check(**{"yield": "10〜12%", "rent_annual": "50万円"}))

    def test_card_has_one_line(self) -> None:
        deal = {
            "id": "00000000-0000-0000-0000-0000000000a3",
            "title": "見本町の戸建て",
            "summary_json": {"snippet": f"価格：1,000万円\n利回り：15％\n満室想定賃料：100万円\n住所：{LOC}\n"},
        }
        with mock.patch.object(pc, "history_lines", return_value=([], [])):
            pre = pc.run_precheck(deal, FakeSb([]), online=False, cfg=CFG)
        lines = pc.card_sections(pre)
        self.assertEqual(lines.count("• 食い違い：掲載 15% ／ 計算 10%（賃料・値段から）"), 1)


if __name__ == "__main__":
    unittest.main()
