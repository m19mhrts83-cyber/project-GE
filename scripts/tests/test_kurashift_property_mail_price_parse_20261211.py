"""python3 -m unittest scripts/tests/test_kurashift_property_mail_price_parse_20261211.py
メール本文からの価格（万円）解析。2026-12-11 の「1,090万→90万」先頭桁落ちの再発防止。データは架空。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_kurashift_property_mail_match as m  # noqa: E402

p = m.parse_price_man


class PriceParseTest(unittest.TestCase):
    def test_comma_thousands_keep_leading_digit(self):
        self.assertEqual(p("見本町 戸建 1,090万"), 1090)
        self.assertEqual(p("価格：1,480万円"), 1480)
        self.assertEqual(p("2,500万 利回り10%"), 2500)
        self.assertEqual(p("12,800万円"), 12800)

    def test_plain_numbers(self):
        self.assertEqual(p("700万"), 700)
        self.assertEqual(p("価格 1090 万円"), 1090)
        self.assertEqual(p("380万円（税込）"), 380)

    def test_oku(self):
        self.assertEqual(p("1億"), 10000)
        self.assertEqual(p("1億2,000万円"), 12000)
        self.assertEqual(p("1億2000万"), 12000)
        self.assertEqual(p("1.2億円"), 12000)
        self.assertEqual(p("2億500万"), 20500)

    def test_fullwidth(self):
        self.assertEqual(p("１，０９０万円"), 1090)
        self.assertEqual(p("５００万"), 500)

    def test_first_price_wins(self):
        self.assertEqual(p("1,090万 / 満室年収 120万"), 1090)
        self.assertEqual(p("家賃 5万 価格 1,480万"), 1480)
        self.assertEqual(p("年収120万 価格1億500万"), 120)

    def test_not_from_middle_of_number(self):
        # 小数の途中・1桁は拾わない（旧式と同じ）
        self.assertIsNone(p("家賃 5.5万/月"))
        self.assertIsNone(p("12.5万"))
        self.assertIsNone(p("5万"))
        # 6桁以上の途中から拾わない
        self.assertIsNone(p("123456万"))

    def test_none(self):
        self.assertIsNone(p(""))
        self.assertIsNone(p(None))  # type: ignore[arg-type]
        self.assertIsNone(p("価格未定"))


class ReparsePlanTest(unittest.TestCase):
    def setUp(self):
        import jarvis_kurashift_price_man_reparse as r

        self.plan = r.plan_fix

    def d(self, price, snippet, grok=None):
        sj = {"snippet": snippet}
        if grok is not None:
            sj["grok"] = grok
        return {"id": "x", "price_man": price, "summary_json": sj}

    def test_broken_row_gets_fixed(self):
        self.assertEqual(self.plan(self.d(90, "見本町 戸建 1,090万")), 1090)
        self.assertEqual(self.plan(self.d(500, "2,500万円")), 2500)

    def test_correct_row_untouched(self):
        self.assertIsNone(self.plan(self.d(700, "見本町 700万")))
        self.assertIsNone(self.plan(self.d(1090, "1,090万")))

    def test_research_price_not_overwritten(self):
        self.assertIsNone(self.plan(self.d(90, "1,090万", grok={"price_man": 1090})))

    def test_value_from_other_source_untouched(self):
        # 保存値が旧式の読みと違う（調査・手入力で入った値）は触らない
        self.assertIsNone(self.plan(self.d(1100, "1,090万")))


if __name__ == "__main__":
    unittest.main()
