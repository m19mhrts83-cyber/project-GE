"""ふるい線の「材料の読み方」（2026-12-21 松野さん決定: 材料を直して試しを2週間延長）。

調査の結果が項目に入っていない時に、ホークが書いた件名・理由1行・本文の冒頭から拾えること。
線（条件の値）は変えていないこと。架空データだけを使う。DB は偽物、送信はしない。
"""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_inquiry_sieve as sieve  # noqa: E402
import jarvis_property_gate_lib as lib  # noqa: E402

CFG = {
    "inquiry_sieve": {
        "prefectures": ["愛知", "岐阜", "三重"],
        "area_aliases": [],
        "min_surface_yield_pct": 13.0,
        "detached_max_price_man": 500,
        "land_ratio_min_pct": 100,
        "flood_depth_max_m": 3.0,
        "urbanization_control_keywords": ["市街化調整"],
        "no_rebuild_keywords": ["再建築不可"],
        "building_always_b": True,
        "trial": {"id": "trial-test", "start": "2026-12-22", "days": 14,
                  "auto_daily_cap": 3, "auto_weekly_cap": 10},
    }
}
TITLE = ("[Grok調査] 見本市 見本町1丁目450万（土地160㎡・4DK 90㎡ 1985年築・表面約14.2%・"
         "土地値 路線価で約1.2〜1.5倍/公示で約1.7倍・ハザード地点色なし・聞く）")


def new_format(title=TITLE, **over):
    """新しい書式の調査（項目は 所在・建物・判定だけ。材料は件名と本文の冒頭にある）の架空の行。"""
    g = {"listen_value": "聞く", "location": "愛知県見本市見本町1丁目",
         "building": "1985年4月 木造2階建 90.00㎡・4DK"}
    d = {"id": "d-1", "title": title, "source": "mail_grok", "inquiry_status": "none",
         "price_man": 450, "summary_json": {"grok": g, "snippet": title}}
    for k, v in over.items():
        if k.startswith("grok_"):
            g[k[5:]] = v
        elif k.startswith("sj_"):
            d["summary_json"][k[3:]] = v
        else:
            d[k] = v
    return d


def check(d, key):
    sv = sieve.evaluate_sieve(d, CFG)
    c = next(c for c in sv["checks"] if c["key"] == key)
    return c["result"], c["detail"]


class NewFormatTitleTest(unittest.TestCase):
    def test_all_materials_from_title_pass(self):
        sv = sieve.evaluate_sieve(new_format(), CFG)
        self.assertEqual((sv["kind"], sv["fails"], sv["unknowns"]), ("detached", [], []))
        self.assertEqual(sieve.decide_lane(sv)[0], "A")

    def test_lines_are_unchanged(self):
        """線は変えない: 12.9% は外れ、13% は合う。501万は外れ。土地値 99% は外れ。3m は外れ。"""
        self.assertEqual(check(new_format(TITLE.replace("14.2%", "12.9%")), "yield")[0], sieve.FAIL)
        self.assertEqual(check(new_format(TITLE.replace("14.2%", "13%")), "yield")[0], sieve.PASS)
        self.assertEqual(check(new_format(price_man=501), "detached_price")[0], sieve.FAIL)
        self.assertEqual(check(new_format(TITLE.replace("1.2〜1.5倍", "0.99倍")), "land_value")[0], sieve.FAIL)
        self.assertEqual(check(new_format(TITLE.replace("ハザード地点色なし", "洪水3〜5m")), "flood")[0], sieve.FAIL)


class KindTest(unittest.TestCase):
    def test_land_area_in_title_is_not_land_for_sale(self):
        self.assertEqual(sieve.property_kind(new_format()), "detached")

    def test_real_land_is_still_land(self):
        d = new_format("[Grok調査] 見本市 売地 300万（土地200㎡）", grok_building="")
        self.assertEqual(sieve.property_kind(d), "land")
        d2 = new_format("見本市の土地 300万", grok_building="")
        self.assertEqual(sieve.property_kind(d2), "land")

    def test_building_words_win(self):
        d = new_format(grok_building="木造2階建 アパート 6戸 2DK")
        self.assertEqual(sieve.property_kind(d), "building")
        d2 = new_format(grok_building="RC造 マンション 3LDK 70㎡")
        self.assertEqual(sieve.property_kind(d2), "unit")

    def test_no_layout_stays_unknown(self):
        d = new_format("[Grok調査] 見本市 450万（土地160㎡）", grok_building="木造 倉庫 90㎡")
        self.assertEqual(sieve.property_kind(d), "unknown")
        self.assertEqual(check(d, "detached_price")[0], sieve.UNKNOWN)


class YieldTest(unittest.TestCase):
    def y(self, **over):
        return sieve.surface_yield(new_format(**over))[0]

    def test_column_first(self):
        self.assertEqual(self.y(yield_pct=0.2), 20.0)
        self.assertEqual(self.y(yield_pct="15％"), 15.0)

    def test_text_variants(self):
        base = "[Grok調査] 見本市 450万（{}・聞く）"
        for text, want in (
            ("表面25%", 25.0),
            ("表面約14.2％", 14.2),
            ("表面利回り 13.5〜14%", 13.5),
            ("表面 約10.4～12.2%", 10.4),
            ("利回り：12％", 12.0),
            ("想定利回り 15%", 15.0),
        ):
            self.assertEqual(self.y(title=base.format(text), sj_snippet=""), want, text)

    def test_range_uses_low_side(self):
        d = new_format("[Grok調査] 見本市 450万（表面 約12.5〜14%）", sj_snippet="")
        self.assertEqual(check(d, "yield")[0], sieve.FAIL)

    def test_net_yield_and_other_percent_are_not_surface(self):
        base = "[Grok調査] 見本市 450万（{}・聞く）"
        for text in ("実質利回り15%", "ネット利回り 15%", "修繕後15%には交渉が要る", "土地値約298%", "表面積 120㎡"):
            self.assertIsNone(self.y(title=base.format(text), sj_snippet=""), text)

    def test_reason_line_and_snippet(self):
        t = "[Grok調査] 見本市 450万"
        self.assertEqual(self.y(title=t, sj_snippet="", grok_reason_line="土地値約150%・表面22%・450万"), 22.0)
        self.assertEqual(
            self.y(title=t, sj_snippet="<html><pre>想定家賃 5〜6万円 → 表面 約13.3〜16%</pre></html>"), 13.3
        )

    def test_portal_subject(self):
        self.assertEqual(self.y(title="新着物件：愛知県見本市／見本線見本駅／450万円 14.2％", sj_snippet=""), 14.2)

    def test_estimated_low_side_and_withheld(self):
        t = "[Grok調査] 見本市 450万"
        yi = {"type": "estimated", "yield_range": "9.2%〜11.1%"}
        self.assertEqual(sieve.surface_yield(new_format(t, sj_snippet="", sj_yield_info=yi)), (9.2, "想定の低い側"))
        held = {"type": "withheld", "note": "戸数不明", "yield_range": "20%"}
        self.assertIsNone(self.y(title=t, sj_snippet="", sj_yield_info=held))

    def test_nothing_is_unknown(self):
        d = new_format("[Grok調査] 見本市 450万", sj_snippet="")
        self.assertEqual(check(d, "yield"), (sieve.UNKNOWN, "表面利回りなし"))


class PriceTest(unittest.TestCase):
    def test_text_to_man(self):
        for text, want in (
            ("1,090万円", 1090.0), ("１，０９０万", 1090.0), ("980万", 980.0), ("1億2,000万", 12000.0),
            ("1.2億", 12000.0), ("13,000,000円", 1300.0), ("月8.14万", None), ("", None),
        ):
            self.assertEqual(sieve.price_text_to_man(text), want, text)

    def test_string_column_and_title_fallback(self):
        self.assertEqual(sieve._price_man(new_format(price_man="1,090万円")), 1090.0)
        self.assertEqual(sieve._price_man(new_format(price_man="450")), 450.0)
        d = new_format()
        d.pop("price_man")
        self.assertEqual(sieve._price_man(d), 450.0)


class FloodTest(unittest.TestCase):
    def f(self, text, **over):
        return check(new_format(f"[Grok調査] 見本市 450万（{text}・聞く）", sj_snippet="", **over), "flood")

    def test_title_variants(self):
        self.assertEqual(self.f("ハザード色なし")[0], sieve.PASS)
        self.assertEqual(self.f("地点に色なし（急傾斜が約55m先）")[0], sieve.PASS)
        self.assertEqual(self.f("洪水0.5〜1m"), (sieve.PASS, "0.5m（調査の文から）"))
        self.assertEqual(self.f("洪水3m以上")[0], sieve.FAIL)

    def test_pending_or_other_hazard_stays_unknown(self):
        self.assertEqual(self.f("ハザードは地番確認待ち")[0], sieve.UNKNOWN)
        self.assertEqual(self.f("土砂は色なし")[0], sieve.UNKNOWN)
        self.assertEqual(self.f("駅徒歩5分")[0], sieve.UNKNOWN)

    def test_deepest_of_several(self):
        self.assertEqual(self.f("ハザード色なし", grok_reason_line="洪水3〜5mの帯に掛かる")[0], sieve.FAIL)

    def test_field_wins_over_title(self):
        r = self.f("ハザード色なし", grok_hazard_flood="該当（3.0〜5.0m帯）")
        self.assertEqual(r, (sieve.FAIL, "3m"))


class LandTest(unittest.TestCase):
    def land(self, text, **over):
        return check(new_format(f"[Grok調査] 見本市 450万（{text}・聞く）", sj_snippet="", **over), "land_value")

    def test_route_price_ratio(self):
        self.assertEqual(self.land("土地値 路線価で約1.5倍/公示で約1.9倍"), (sieve.PASS, "150%（調査の文から・路線価）"))
        self.assertEqual(self.land("路線価で約1.07〜1.23倍")[1][:4], "107%")
        self.assertEqual(self.land("路線価で約0.8〜1.3倍")[0], sieve.FAIL)
        self.assertEqual(self.land("", grok_reason_line="路線価で土地値約131〜161%")[0], sieve.PASS)

    def test_public_price_or_multiplier_area_is_not_used(self):
        """地価公示だけ・倍率地域は土地値として使わない（不明のまま＝B）。"""
        self.assertEqual(self.land("土地値 公示で約1.5倍")[0], sieve.UNKNOWN)
        self.assertEqual(self.land("路線価は倍率地域（宅地1.1）・公示で約1.3倍")[0], sieve.UNKNOWN)

    def test_field_wins_over_title(self):
        r = self.land("路線価で約2.0倍", grok_land100_ratio="約90%")
        self.assertEqual(r, (sieve.FAIL, "90%"))


class LaneAndStatsTest(unittest.TestCase):
    def setUp(self):
        import jarvis_kurashift_re_inquiry_rules as rules

        self.patches = [
            mock.patch.object(sieve, "sieve_config", side_effect=lambda cfg=None: _sc()),
            mock.patch.object(rules, "evaluate_inquiry_candidate",
                              return_value={"tier3": False, "has_to": True, "badges": []}),
            mock.patch.object(sieve, "trial_status",
                              return_value={"active": True, "trial_id": "trial-test", "reason": ""}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_new_format_reaches_a(self):
        r = lib.classify_lane(new_format())
        self.assertEqual((r["lane"], r.get("auto_send")), ("A", True))

    def test_orca_stays_b(self):
        r = lib.classify_lane(new_format(source="orca"))
        self.assertEqual(r["lane"], "B")

    def test_stats_counts_only(self):
        deals = [
            new_format(),
            new_format(id="d-2", price_man=800),
            new_format("[Grok調査] 見本市 450万", id="d-3", sj_snippet=""),
            {"id": "d-4", "title": "新着物件", "source": "mail_admin", "inquiry_status": "none", "summary_json": {}},
        ]
        r = lib.sieve_stats(deals)
        self.assertEqual((r["count"], r["sieve_evaluated"], r["auto_send"]), (4, 3, 1))
        self.assertEqual(r["lanes"], {"A": 1, "B": 2, "C": 1})
        self.assertEqual(r["not_evaluated"], {"no_grok_verdict": 1})
        self.assertEqual(r["checks"]["detached_price"], {"pass": 2, "fail": 1, "unknown": 0})
        self.assertEqual(r["checks"]["yield"]["unknown"], 1)
        self.assertEqual(r["unknown_count"], {"0": 2, "3": 1})
        self.assertNotIn("見本", json.dumps(r, ensure_ascii=False))


def _sc():
    raw = CFG["inquiry_sieve"]
    return {**sieve.DEFAULTS, **raw, "trial": {**sieve.DEFAULTS["trial"], **raw["trial"]}, "_configured": True}


class TrialSummaryCliTest(unittest.TestCase):
    def run_cli(self, argv):
        import jarvis_property_gate_114 as g

        seen = {}

        def fake_summary(_sb, trial_id):
            seen["trial_id"] = trial_id
            return {"trial_id": trial_id, "queued": 0}

        buf = io.StringIO()
        with mock.patch.object(g, "sb_client", return_value=object()), \
                mock.patch.object(g, "os_disabled", return_value=False), \
                mock.patch.object(g, "load_state", return_value={"deals": {}}), \
                mock.patch.object(lib, "trial_summary", side_effect=fake_summary), \
                mock.patch.object(sieve, "trial_status", return_value={"active": False, "trial_id": "trial-now"}), \
                mock.patch.object(sys, "argv", ["gate114", *argv]), redirect_stdout(buf):
            rc = g.main()
        line = [x for x in buf.getvalue().splitlines() if x.startswith("KURASHIFT_RESULT:")][-1]
        return rc, json.loads(line.split(":", 1)[1]), seen

    def test_default_is_current_trial(self):
        rc, r, seen = self.run_cli(["--trial-summary"])
        self.assertEqual((rc, seen["trial_id"], r["trial"]["trial_id"]), (0, "trial-now", "trial-now"))

    def test_trial_id_can_be_given(self):
        rc, r, seen = self.run_cli(["--trial-summary", "trial-old"])
        self.assertEqual((rc, seen["trial_id"], r["trial_id"]), (0, "trial-old", "trial-old"))

    def test_sieve_stats_cli_reads_only(self):
        import jarvis_property_gate_114 as g

        buf = io.StringIO()
        with mock.patch.object(g, "sb_client", return_value=object()), \
                mock.patch.object(g, "os_disabled", return_value=False), \
                mock.patch.object(g, "load_state", return_value={"deals": {}}), \
                mock.patch.object(g, "fetch_gate_candidates", return_value=[]), \
                mock.patch.object(g, "heal_handoff_status") as heal, \
                mock.patch.object(g, "save_state") as save, \
                mock.patch.object(sys, "argv", ["gate114", "--sieve-stats"]), redirect_stdout(buf):
            rc = g.main()
        self.assertEqual(rc, 0)
        self.assertIn('"count": 0', buf.getvalue())
        heal.assert_not_called()
        save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
