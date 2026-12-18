"""114 Bカードと判断ページに足りない材料を足す（2026-12-17 松野さん「全部」・アイテム481）。通信はしない。

1. 土地値: 土地面積を読み、路線価×土地面積。路線価が無ければ何を試したかと「土地値＝価格になる路線価」の目安
2. 戸数・間取り・延床・入居状況を元メールの本文・HTML の表・掲載ページから読む
3. 掲載ページの URL を元メールから選んでカードと判断ページに載せる（HTML の宣言・配信停止などは選ばない）
4. 想定利回りは 1室の家賃ではなく 戸数×家賃 か レントロールの合計で出す。戸数不明なら「戸数不明のため出さない」
"""
from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_property_gate_lib as lib  # noqa: E402
import jarvis_property_gate_precheck as pc  # noqa: E402

CFG = {
    "enabled": True,
    "required": list(pc.DEFAULT_REQUIRED),
    "hold_when_insufficient": False,
    "non_listing_to_c": True,
    "hazard_radius_m": 250,
}
TITLE = "新着物件：見本県見本市／JR見本線見本／2,800万円 8.0％"
LISTING = "https://www.example-portal.jp/pp2/t/mihon/mihon-shi/re_99999zzz/"
PLAIN_MAIL = (
    "「メール受信条件」に近い物件が登録されましたのでご連絡します。\n"
    "━━━━━━━━━━━━━━━━\n"
    "○ 見本県見本市 ／ JR見本線 見本駅 バス10分 一棟売りアパート\n"
    "物件種別   ：一棟売りアパート\n"
    "価格/利回り：2,800万円／8.0％\n"
    "住所       ：見本県見本市見本町12-3\n"
    "築年月     ：2005年4月\n"
    "建物       ：木造 (総戸数 4戸)\n"
    f"{LISTING}?utm_source=newmail&utm_medium=email\n"
    "━━━━━━━━━━━━━━━━\n"
    "売却査定なら https://www.example-portal.jp/sl/\n"
    "配信停止 https://www.example-portal.jp/user/condList/\n"
    "会員限定 https://www.example-portal.jp/pp0/meo=y/\n"
    "TOP https://www.example-portal.jp/\n"
)
PAGE_HTML = (
    "<html><body><div>価格</div><div>2,800 万円</div>"
    "<div>満室時年収/月収</div><div>240.0万円 / 20.0万円</div>"
    "<div>住所</div><div>見本県見本市見本町12-3</div>"
    "<div>建物構造</div><div>木造2階建 総戸数4戸</div>"
    "<div>土地面積</div><div>350.5m² 【 114坪 】</div>"
    "<div>建物面積</div><div>180.25m²</div>"
    "<div>間取り</div><div>1LDK×4戸</div>"
    "<div>現況</div><div>賃貸中</div>"
    "<p>現況収入：年間：1,200,000円（2026年12月現在）</p>"
    "<p>満室想定収入：年間：2,400,000円</p>"
    "<h2>物件情報の見方について解説いたします</h2>"
    "<div>間取り</div><div>部屋数及び間取りタイプ別の住戸数を表示。</div>"
    "<div>現況</div><div>土地の場合は、更地、古家あり、駐車場、その他を表示。</div>"
    "</body></html>"
)


class _Resp:
    def __init__(self, text: str, status: int = 200, url: str = LISTING) -> None:
        self.text, self.status_code, self.url = text, status, url


def page_getter(html: str = PAGE_HTML):
    def get(url, **kw):  # noqa: ANN001
        return _Resp(html)

    return get


def deal(title: str = TITLE, **kw) -> dict:
    sj = {"from": '"見本ポータル" <info@example.com>', "snippet": title, "research_source": "orca"}
    sj.update(kw.pop("sj", {}))
    return {
        "id": "00000000-0000-0000-0000-0000000000cc",
        "title": title,
        "source": "mail_estate",
        "area": "見本",
        "structure": None,
        "price_man": 2800.0,
        "yield_pct": None,
        "match_score": 7.5,
        "inquiry_status": "none",
        "first_seen_at": "2026-12-10T04:00:00+00:00",
        "summary_json": sj,
        **kw,
    }


def no_hazard_precheck(d: dict, mail: str, *, getter=None) -> dict:
    """ハザードの通信はさせない（地点の検索は getter が JSON を返さないので「見つからず」になる）。"""
    return pc.run_precheck(d, None, online=getter is not None, cfg=CFG, mail_text=mail, getter=getter)


class UrlTest(unittest.TestCase):
    def test_picks_listing_and_strips_tracking(self) -> None:
        self.assertEqual(pc.pick_listing_url(PLAIN_MAIL), LISTING)

    def test_skips_html_declaration_and_junk(self) -> None:
        html_head = '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0" "http://www.w3.org/TR/xhtml1/DTD/xhtml1.dtd">'
        self.assertEqual(pc.pick_listing_url(html_head + " https://www.example-portal.jp/user/condList/"), "")
        d = deal(sj={"snippet": TITLE + "\n" + html_head})
        self.assertEqual(pc.listing_url_of(d), "")
        self.assertEqual(pc.listing_url_of(d, PLAIN_MAIL), LISTING)

    def test_url_on_card_and_page(self) -> None:
        pre = no_hazard_precheck(deal(), PLAIN_MAIL)
        self.assertEqual(pre["listing_url"], LISTING)
        lines = pc.card_sections(pre)
        self.assertIn(f"• 掲載ページ：{LISTING}〔元メールの本文〕", lines)
        self.assertEqual(pc.compact(pre)["view"]["url"], LISTING)
        rows = dict(lib.judgment_rows(pc.view_deal(deal(), pre)))
        self.assertEqual(rows["掲載URL"], LISTING)


class MaterialTest(unittest.TestCase):
    def test_units_from_mail(self) -> None:
        pre = no_hazard_precheck(deal(), PLAIN_MAIL)
        self.assertEqual(pre["facts"]["units"]["value"], "4戸")
        self.assertEqual(pre["units"], 4)
        self.assertEqual(pre["facts"]["location"]["value"], "見本県見本市見本町12-3")

    def test_units_patterns(self) -> None:
        self.assertEqual(pc.units_of("建物：RC造 (総戸数 10戸)"), 10)
        self.assertEqual(pc.units_of("全6室満室稼働中"), 6)
        self.assertEqual(pc.units_of("間取り：1LDK×4戸・2DK×2戸"), 6)
        self.assertEqual(pc.units_of("4戸中3戸入居"), 4)
        self.assertIsNone(pc.units_of("駐車場3台・徒歩5分"))

    def test_html_table_mail(self) -> None:
        html = (
            "<html><body><table>"
            "<tr><th>物件種別</th><td>一棟アパート</td></tr>"
            "<tr><th>所在地：</th><td>見本県見本市見本町1-2</td></tr>"
            "<tr><th>総戸数</th><td>6戸</td></tr>"
            "<tr><th>延床面積</th><td>200.5㎡</td></tr>"
            "<tr><th>間取り</th><td>1K×6</td></tr>"
            "<tr><th>入居状況</th><td>5戸入居中</td></tr>"
            f'</table><a href="{LISTING}">物件ページ</a></body></html>'
        )
        payload = {
            "mimeType": "text/html",
            "body": {"data": base64.urlsafe_b64encode(html.encode()).decode()},
        }
        text = pc.decode_mail_body(payload)
        self.assertIn(f"[リンク] {LISTING}", text)
        f = pc.parse_listing_facts(text)
        self.assertEqual(f["units"], "6戸")
        self.assertEqual(pc.area_m2(f["building_area"]), 200.5)
        self.assertEqual(f["occupancy"], "5戸入居中")
        self.assertEqual(f["location"], "見本県見本市見本町1-2")
        self.assertEqual(pc.pick_listing_url(text), LISTING)

    def test_listing_page_fills_area_layout_occupancy(self) -> None:
        pre = no_hazard_precheck(deal(), PLAIN_MAIL, getter=page_getter())
        facts = pre["facts"]
        self.assertEqual(pc.area_m2(facts["land_area"]["value"]), 350.5)
        self.assertEqual(pc.area_m2(facts["building_area"]["value"]), 180.25)
        self.assertEqual(facts["layout"]["value"], "1LDK×4戸")
        self.assertEqual(facts["occupancy"]["value"], "賃貸中")
        self.assertEqual(facts["occupancy"]["source"], "掲載ページ（公開）")
        self.assertIn("満室想定の50%", pre["occupancy_note"])
        b = pc.compact(pre)["view"]["building"]
        for word in ("総戸数 4戸", "延床 180.25", "間取り 1LDK×4戸", "入居 賃貸中"):
            self.assertIn(word, b)

    def test_glossary_not_read(self) -> None:
        page = PAGE_HTML.replace("<div>間取り</div><div>1LDK×4戸</div>", "").replace(
            "<div>現況</div><div>賃貸中</div>", ""
        )
        text, why = pc.fetch_listing_page(LISTING, getter=page_getter(page))
        self.assertEqual(why, "")
        f = pc.parse_listing_facts(text)
        self.assertNotIn("layout", f)
        self.assertNotIn("occupancy", f)


class YieldTest(unittest.TestCase):
    S3_RENT = {"type": "estimated", "yield_range": "2.0%〜2.4%", "monthly_rent_range": "5.0〜6.0万円/月",
               "source": "S3需給本線試算 (家賃5.0〜6.0万/月)"}

    def test_units_times_rent(self) -> None:
        d = deal(sj={"yield_info": self.S3_RENT, "s3_investigation": {"address": "見本県見本市見本町12-3"}})
        pre = no_hazard_precheck(d, PLAIN_MAIL)
        self.assertEqual(pre["yield_est"]["range"], "8.6%〜10.3%")
        self.assertIn("× 4戸 × 12か月", pre["yield_est"]["basis"])
        v = pc.view_deal(d, pre)
        est, _, _ = lib._yield_estimate(v)
        self.assertEqual(est, "8.6%〜10.3%")
        card = "\n".join(lib.yield_eval_lines(v))
        self.assertNotIn("2.0%", card)

    def test_rent_roll_total(self) -> None:
        pre = no_hazard_precheck(deal(), PLAIN_MAIL, getter=page_getter())
        self.assertEqual(pre["yield_est"]["range"], "8.57%")
        self.assertIn("レントロールの合計", pre["yield_est"]["basis"])
        self.assertEqual(pc.compact(pre)["view"]["yield_est_range"], "8.57%")

    def test_units_unknown_withheld(self) -> None:
        mail = PLAIN_MAIL.replace("木造 (総戸数 4戸)", "木造")
        d = deal(sj={"yield_info": self.S3_RENT})
        pre = no_hazard_precheck(d, mail)
        self.assertEqual(pre["yield_est"]["withheld"], "戸数不明のため出さない")
        self.assertIn("• 想定利回り：戸数不明のため出さない〔", "\n".join(pc.card_sections(pre)))
        v = pc.view_deal(d, pre)
        self.assertEqual(lib._yield_estimate(v)[0], "")
        self.assertIn("• 想定（独自調査）：出さない（戸数不明のため出さない）", lib.yield_eval_lines(v))
        self.assertIn("想定 —（戸数不明のため出さない）", lib._yield_summary_line(v))
        self.assertEqual(pc.compact(pre)["view"]["yield_est_note"], "戸数不明のため出さない")
        card = lib.format_b_card(d, {"reason": "test", "listen": ""}, include_action_links=False, pre=pre)
        self.assertNotIn("2.0%", card)

    def test_house_is_one_unit(self) -> None:
        mail = "物件種別：中古戸建\n所在地：見本県見本市見本町5\n価格：600万円\n築年月：1990年1月\n"
        d = deal(title="戸建のご紹介", price_man=600.0, sj={"yield_info": self.S3_RENT})
        pre = no_hazard_precheck(d, mail)
        self.assertEqual(pre["units"], 1)
        self.assertEqual(pre["yield_est"]["range"], "10.0%〜12.0%")

    def test_s3_from_other_property_not_used(self) -> None:
        d = deal(sj={"yield_info": self.S3_RENT, "s3_investigation": {"address": "見本県見本市別町3丁目5"}})
        pre = no_hazard_precheck(d, PLAIN_MAIL)
        self.assertEqual(pre["yield_est"]["withheld"], "この物件の想定家賃が無いため出さない")
        self.assertTrue(any("S3 の調べは別の物件" in t for t in pre["tried"]))
        pre2 = no_hazard_precheck(d, PLAIN_MAIL, getter=page_getter())  # レントロールがあればそちら
        self.assertEqual(pre2["yield_est"]["range"], "8.57%")


class LandTest(unittest.TestCase):
    def test_route_price_units(self) -> None:
        self.assertAlmostEqual(pc.route_price_tsubo("85千円/㎡"), 28.09913, places=3)
        self.assertAlmostEqual(pc.route_price_tsubo("8.5万円/㎡"), 28.09913, places=3)
        self.assertAlmostEqual(pc.route_price_tsubo("85,000円/㎡"), 28.09913, places=3)
        self.assertEqual(pc.route_price_tsubo("28万円/坪"), 28.0)
        self.assertIsNone(pc.route_price_tsubo("路線価図で確認"))

    def test_land_value_from_route_price(self) -> None:
        mail = PLAIN_MAIL + "土地面積：330.578㎡\n路線価：100千円/㎡\n"
        pre = no_hazard_precheck(deal(), mail)
        lv = pre["land_value"]
        self.assertEqual(lv["value_man"], 3306)  # 10万円/㎡ × 330.578㎡
        self.assertEqual(lv["ratio_pct"], 118)
        self.assertEqual(pc.compact(pre)["view"]["land_appraisal_man"], "3306")

    def test_no_route_price_says_what_was_tried(self) -> None:
        pre = no_hazard_precheck(deal(), PLAIN_MAIL, getter=page_getter())
        t = next(x for x in pre["tried"] if x.startswith("土地値"))
        self.assertIn("土地面積 350.5㎡", t)
        self.assertIn("元メール・掲載ページ・ホーク／117 の調査", t)
        self.assertIn("全国地価マップ", t)
        be = pre["land_breakeven"]
        self.assertEqual(be["m2_man"], 7.99)
        self.assertEqual(be["target_pct"], 150)
        self.assertTrue(any(x.startswith("• 土地値の目安：路線価が 約7.99万円/㎡") for x in pc.card_sections(pre)))


if __name__ == "__main__":
    unittest.main()
