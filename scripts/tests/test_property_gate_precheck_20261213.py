"""114: Bカードを出す前の「最低限の調べ」（2026-12-13 松野さん依頼）。通信はしない（差し替えで確かめる）。"""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_kurashift_mail_not_listing as nl  # noqa: E402
import jarvis_property_gate_114 as gate  # noqa: E402
import jarvis_property_gate_lib as lib  # noqa: E402
import jarvis_property_gate_precheck as pc  # noqa: E402

CFG = {
    "enabled": True,
    "required": list(pc.DEFAULT_REQUIRED),
    "hold_when_insufficient": False,
    "non_listing_to_c": True,
    "hazard_radius_m": 250,
}

INTRO_MAIL = (
    "見本不動産の担当と申します。\n下記物件情報を入手致しましたのでお送り致します。\n\n"
    "見本ハイツ\nhttps://example.com/estate/info/abc\n↑レントロール等の資料はこちら\n\n"
    "●所在地　　　：愛知県見本市見本区\n●構造　　　　：鉄骨造\n●築年月　　　：1999年02月\n"
    "●販売価格　　：130,000,000円\n●表面利回り　：8.11％(満室時年間賃料）\n"
)
RECEIPT_MAIL = (
    "見本 太郎 様\n─────\n\nこの度はお問い合せ頂き誠にありがとうございました。\n\n"
    "改めて担当者よりご連絡をさせていただきます。\n\n─ご送信内容の確認───\n受付番号：0000\n"
    "[ お問い合わせ内容 ]\n戸建て物件の情報提供のお願い（愛知・岐阜・三重）\n価格帯500万円まで、岡崎・安城など\n"
)


def deal(title: str, snippet: str, **kw) -> dict:
    sj = {"from": '"見本不動産株式会社" <info@example.com>', "snippet": snippet, "research_source": "orca"}
    sj.update(kw.pop("sj", {}))
    return {
        "id": "00000000-0000-0000-0000-0000000000aa",
        "title": title,
        "source": "mail_estate",
        "area": "見本",
        "structure": None,
        "price_man": None,
        "yield_pct": None,
        "match_score": 4.5,
        "inquiry_status": "none",
        "first_seen_at": "2026-12-03T00:20:21+00:00",
        "summary_json": sj,
        **kw,
    }


class FormReceiptTest(unittest.TestCase):
    def test_receipt_is_detected(self) -> None:
        self.assertTrue(nl.is_own_form_receipt("[ 0000 ] お問い合せありがとうございました", RECEIPT_MAIL))
        self.assertTrue(nl.is_own_form_receipt("お問い合わせを受け付けました", "以下の内容で受け付けました。\nお名前: 見本"))

    def test_listing_mail_is_not_receipt(self) -> None:
        self.assertFalse(nl.is_own_form_receipt("物件のご紹介【見本ハイツ】", INTRO_MAIL))
        # お礼の言葉だけで、送った内容の写しが無い返信は外さない（物件の紹介が続くことがある）
        self.assertFalse(
            nl.is_own_form_receipt("Re: 物件の件", "お問い合わせありがとうございます。下記の物件はいかがでしょうか。\n価格：980万円")
        )

    def test_import_and_117_also_filter_receipts(self) -> None:
        # アイテム749: 取込と117の共通判定も受付控えを外す
        self.assertEqual(nl.not_listing_reason("[ 0000 ] お問い合せありがとうございました", RECEIPT_MAIL), "own_form_receipt")


class ParseTest(unittest.TestCase):
    def test_labelled_lines(self) -> None:
        f = pc.parse_listing_facts(INTRO_MAIL)
        self.assertEqual(f["location"], "愛知県見本市見本区")
        self.assertEqual(f["structure"], "鉄骨造")
        self.assertEqual(pc.price_to_man(f["price"]), 13000.0)
        self.assertEqual(pc.pct_of(f["yield"]), 8.11)
        self.assertEqual(pc.built_year(f["built"]), 1999)
        self.assertIn("一棟もの", f["kind"])

    def test_price_forms(self) -> None:
        self.assertEqual(pc.price_to_man("1億3,000万円"), 13000.0)
        self.assertEqual(pc.price_to_man("５００万円"), 500.0)
        self.assertEqual(pc.price_to_man("4,800,000円"), 480.0)
        self.assertIsNone(pc.price_to_man("応相談"))

    def test_built_and_area(self) -> None:
        self.assertEqual(pc.built_year("昭和56年3月"), 1981)
        self.assertEqual(pc.built_year("平成11年"), 1999)
        self.assertAlmostEqual(pc.area_m2("120.5㎡") or 0, 120.5)
        self.assertAlmostEqual(pc.area_m2("30坪") or 0, 99.17, places=1)

    def test_town_level(self) -> None:
        self.assertFalse(pc.town_level("愛知県名古屋市名東区"))
        self.assertFalse(pc.town_level("岡崎"))
        self.assertFalse(pc.town_level("愛知県知多郡東浦町"))
        self.assertTrue(pc.town_level("愛知県知多郡東浦町緒川"))
        self.assertTrue(pc.town_level("名古屋市名東区高針1丁目"))
        self.assertTrue(pc.town_level("三重県四日市市日永"))


class FakeResp:
    def __init__(self, status_code=200, text="", content=b"", url="", data=None):
        self.status_code, self.text, self.content, self.url, self._data = status_code, text, content, url, data

    def json(self):
        return self._data


def png(rgba: tuple[int, int, int, int]) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGBA", (256, 256), rgba).save(buf, format="PNG")
    return buf.getvalue()


class HazardTest(unittest.TestCase):
    def test_flood_band_and_landslide(self) -> None:
        def getter(url, **kw):
            if pc.FLOOD_LAYER in url:
                return FakeResp(200, content=png((255, 183, 183, 255)))
            if "05_dosekiryukeikaikuiki" in url:
                return FakeResp(200, content=png((200, 100, 0, 255)))
            return FakeResp(404)

        hz = pc.hazard_at(35.0, 137.0, reader=pc.TileReader(getter=getter))
        self.assertTrue(hz["ok"])
        self.assertEqual(hz["flood_here"], "3〜5m")
        self.assertEqual(hz["flood_here_floor_m"], 3.0)
        self.assertEqual(hz["slide_here"], ["土石流"])

    def test_no_colour_means_none_and_errors_are_not_none(self) -> None:
        hz = pc.hazard_at(35.0, 137.0, reader=pc.TileReader(getter=lambda url, **kw: FakeResp(404)))
        self.assertTrue(hz["ok"])
        self.assertIn("色なし", hz["flood_here"])
        hz = pc.hazard_at(35.0, 137.0, reader=pc.TileReader(getter=lambda url, **kw: FakeResp(500)))
        self.assertFalse(hz["ok"])  # 読めなかった時は「なし」と言わない


class HazardTileFormatTest(unittest.TestCase):
    def test_non_png_tile_is_an_error_not_a_colour(self) -> None:
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGBA", (256, 256), (255, 183, 183, 255)).save(buf, format="TIFF")
        reader = pc.TileReader(getter=lambda url, **kw: FakeResp(200, content=buf.getvalue()))
        self.assertIsNone(reader.pixel(pc.FLOOD_LAYER, 35.0, 137.0))
        self.assertEqual(reader.errors, 1)  # PNG 以外は読み取り部に通さず、読めなかったとして数える（アイテム570）


class ListingPageTest(unittest.TestCase):
    def test_login_wall_is_recorded_not_read(self) -> None:
        html = '<form><input type="password" name="p"/></form>ログイン'
        text, why = pc.fetch_listing_page(
            "https://example.com/x", getter=lambda url, **kw: FakeResp(200, text=html, url="https://example.com/login")
        )
        self.assertEqual(text, "")
        self.assertIn("ログイン", why)

    def test_public_page_is_parsed(self) -> None:
        html = "<table><tr><th>所在地</th><td>：愛知県見本市見本町1-2</td></tr><tr><th>価格</th><td>：980万円</td></tr></table>"
        text, why = pc.fetch_listing_page(
            "https://example.com/x", getter=lambda url, **kw: FakeResp(200, text=html, url="https://example.com/x")
        )
        self.assertEqual(why, "")
        self.assertEqual(pc.price_to_man(pc.parse_listing_facts(text)["price"]), 980.0)


class PrecheckTest(unittest.TestCase):
    def run_pre(self, d: dict, **kw) -> dict:
        return pc.run_precheck(d, None, online=False, cfg=CFG, **kw)

    def test_receipt_is_not_a_listing(self) -> None:
        d = deal("[ 0000 ] お問い合せありがとうございました", RECEIPT_MAIL, area="岡崎", price_man=500.0, structure="戸建")
        pre = self.run_pre(d)
        self.assertEqual(pre["kind"], "own_form_receipt")
        self.assertFalse(pre["sufficient"])
        self.assertIn("物件の紹介ではありません", pre["proposal"])
        self.assertTrue(any("自分が送った内容" in ln for ln in pre["history"]))

    def test_intro_mail_facts_are_read_and_missing_is_named(self) -> None:
        d = deal("物件のご紹介【見本ハイツ】", INTRO_MAIL[:500])
        pre = self.run_pre(d)
        self.assertEqual(pre["kind"], pc.KIND_LISTING)
        self.assertEqual(pre["price_man"], 13000.0)
        self.assertEqual(pre["missing"], ["所在（町名まで）"])
        self.assertFalse(pre["sufficient"])
        self.assertTrue(any("所在地" in x for x in pre["ask_items"]))
        self.assertIn("所在地", pre["ask_draft"])
        self.assertTrue(any("ハザード" in t and "町名" in t for t in pre["tried"]))

    def test_117_unknown_values_become_tried_not_facts(self) -> None:
        f = {"value": "不明", "basis": "掲載ページはログインが必要", "source_url": ""}
        d = deal("物件のご紹介【見本ハイツ】", INTRO_MAIL[:500], sj={"research_117": {"fields": {"price_man": f, "rebuild": f}}})
        pre = self.run_pre(d)
        self.assertEqual(pre["facts"]["price"]["source"], "元メールの本文")
        self.assertTrue(any(t.startswith("117 の調査（2項目）") for t in pre["tried"]))

    def test_sufficient_with_town_address_rent_and_hazard(self) -> None:
        mail = (
            "所在地：愛知県見本市見本町1-2\n種別：戸建\n構造：木造\n築年月：1990年4月\n"
            "価格：480万円\n土地面積：150㎡\n建物面積：90㎡\n月額賃料：5.5万円\n"
        )

        def getter(url, **kw):
            if "AddressSearch" in url:
                return FakeResp(200, data=[{"geometry": {"coordinates": [137.0, 35.0]}}])
            return FakeResp(404)

        d = deal("見本町の戸建", mail)
        pre = pc.run_precheck(
            d, None, online=True, cfg=CFG, mail_text=mail, getter=getter, reader=pc.TileReader(getter=getter)
        )
        self.assertTrue(pre["sufficient"], pre["missing"])
        self.assertAlmostEqual(pre["yield_calc"]["pct"], 13.75)
        self.assertIn("色なし", pre["hazard"]["flood_here"])

    def test_view_deal_does_not_touch_original(self) -> None:
        d = deal("物件のご紹介【見本ハイツ】", INTRO_MAIL[:500])
        pre = self.run_pre(d)
        v = pc.view_deal(d, pre)
        self.assertEqual(v["price_man"], 13000.0)
        self.assertIsNone(d["price_man"])
        self.assertNotIn("location", d["summary_json"])


class CardAndLaneTest(unittest.TestCase):
    def setUp(self) -> None:
        p = mock.patch(
            "jarvis_kurashift_re_inquiry_rules.evaluate_inquiry_candidate", return_value={"has_to": True}
        )
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(pc, "load_config", return_value=dict(CFG))
        p2.start()
        self.addCleanup(p2.stop)

    def test_card_shows_facts_tried_history_and_proposal(self) -> None:
        d = deal("物件のご紹介【見本ハイツ】", INTRO_MAIL[:500])
        pre = pc.run_precheck(d, None, online=False, cfg=CFG)
        text = lib.format_b_card(d, lib.classify_lane(d), include_action_links=False, pre=pre)
        self.assertIn("材料不足：まず紹介元へ聞く案", text)
        self.assertIn("価格：1.3億円", text)
        self.assertIn("利回り 表面 8.11%", text)
        self.assertIn("■ 試して取れなかった物", text)
        self.assertIn("■ これまでのやり取り", text)
        self.assertIn("■ 案", text)

    def test_card_without_precheck_is_unchanged(self) -> None:
        d = deal("物件のご紹介【見本ハイツ】", INTRO_MAIL[:500])
        text = lib.format_b_card(d, lib.classify_lane(d), include_action_links=False)
        self.assertIn("— 要あなたの判断", text)
        self.assertNotIn("最低限の調べ", text)

    def test_receipt_goes_to_c_and_no_b_card(self) -> None:
        d = deal("[ 0000 ] お問い合せありがとうございました", RECEIPT_MAIL)
        with mock.patch.object(gate, "heal_handoff_status", return_value=None), mock.patch.object(
            gate, "post_slack"
        ) as post:
            out = gate.process_deal(
                None, d, st={"deals": {}}, post=True, dry_run=True, force=False, run_a511=False
            )
        post.assert_not_called()
        self.assertIn("_c_pair", out)
        self.assertIn("受付控えあり・再問合せしない", out["reason"])
        self.assertEqual(lib._c_reason_bucket(out["_c_pair"][1]), "受付控えあり・再問合せしない")

    def test_listing_still_goes_to_b_with_precheck(self) -> None:
        d = deal("物件のご紹介【見本ハイツ】", INTRO_MAIL[:500])
        pre = pc.run_precheck(d, None, online=False, cfg=CFG)
        with mock.patch.object(gate, "heal_handoff_status", return_value=None), mock.patch.object(
            pc, "run_precheck", return_value=pre
        ), mock.patch.object(gate, "post_slack", return_value={"ok": True, "dry_run": True}) as post:
            out = gate.process_deal(
                None, d, st={"deals": {}}, post=True, dry_run=True, force=False, run_a511=False
            )
        self.assertEqual(out["lane"], "B")
        self.assertEqual(out["precheck"]["missing"], ["所在（町名まで）"])
        self.assertIn("最低限の調べ", post.call_args.args[1])

    def test_hold_when_insufficient_is_opt_in(self) -> None:
        d = deal("物件のご紹介【見本ハイツ】", INTRO_MAIL[:500])
        pre = pc.run_precheck(d, None, online=False, cfg=CFG)
        with mock.patch.object(gate, "heal_handoff_status", return_value=None), mock.patch.object(
            pc, "load_config", return_value={**CFG, "hold_when_insufficient": True}
        ), mock.patch.object(pc, "run_precheck", return_value=pre), mock.patch.object(gate, "post_slack") as post:
            out = gate.process_deal(
                None, d, st={"deals": {}}, post=True, dry_run=True, force=False, run_a511=False
            )
        post.assert_not_called()
        self.assertEqual(out["lane"], "C")
        self.assertIn("材料不足", out["reason"])

    def test_precheck_failure_does_not_stop_the_card(self) -> None:
        d = deal("物件のご紹介【見本ハイツ】", INTRO_MAIL[:500])
        with mock.patch.object(gate, "heal_handoff_status", return_value=None), mock.patch.object(
            pc, "run_precheck", side_effect=RuntimeError("x")
        ), mock.patch.object(gate, "post_slack", return_value={"ok": True, "dry_run": True}) as post:
            out = gate.process_deal(
                None, d, st={"deals": {}}, post=True, dry_run=True, force=False, run_a511=False
            )
        self.assertEqual(out["lane"], "B")
        post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
