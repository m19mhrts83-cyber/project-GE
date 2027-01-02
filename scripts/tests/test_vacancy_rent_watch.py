"""アイテム500 空室と近所の募集家賃の見張り — 読み取り・絞り込み・週報の下書き。

架空の建物・住所・金額だけ。サイトには触れない（playwright も使わない）。
"""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vacancy_rent_watch as v  # noqa: E402

SUUMO_HTML = """
<div class="cassetteitem"><div class="cassetteitem_content-title">テスト荘A</div>
<li class="cassetteitem_detail-col1">愛知県名古屋市緑区テスト町１</li>
<li class="cassetteitem_detail-col2"><div class="cassetteitem_detail-text">テスト線/テスト駅 歩5分</div></li>
<li class="cassetteitem_detail-col3"> <div>築10年</div><div>2階建</div></li>
<table><tbody>
<tr class="js-cassette_link"><td></td><td> 2階</td>
<td><ul><li><span class="cassetteitem_price cassetteitem_price--rent"><span class="x">6.1万円</span></span></li>
<li><span class="cassetteitem_price cassetteitem_price--administration">3000円</span></li></ul></td>
<td><ul><li><span class="cassetteitem_madori">1LDK</span></li><li><span class="cassetteitem_menseki">40.5m<sup>2</sup></span></li></ul></td>
<td><a href="/chintai/jnc_000000000001/?bc=1">詳細</a></td></tr>
<tr class="js-cassette_link"><td></td><td> 1階</td>
<td><ul><li><span class="cassetteitem_price cassetteitem_price--rent"><span class="x">5.5万円</span></span></li>
<li><span class="cassetteitem_price cassetteitem_price--administration">-</span></li></ul></td>
<td><ul><li><span class="cassetteitem_madori">2DK</span></li><li><span class="cassetteitem_menseki">45m<sup>2</sup></span></li></ul></td>
</tr></tbody></table></div>
"""

HOMES_HTML = """
<div class="mod-mergeBuilding--rent--photo"><span class="bukkenName prg-detailLinkTrigger">テストハイツ</span>
<table><tr><th>所在地</th><td>愛知県名古屋市緑区テスト台2丁目</td></tr>
<tr><th>交通</th><td><span class="prg-stationText">テスト線 テスト駅 徒歩6分</span></td></tr>
<tr><th>築年数/階数</th><td>7年 / 3階建</td></tr></table>
<tbody><tr data-href="https://www.homes.co.jp/chintai/room/abc/" class="prg-room"><td class="floar"><ul><li class="roomKaisuu">3階</li></ul></td>
<td class="price"><span id="x"><span class="priceLabel"><span class="num">6.4</span>万円</span>/4,000円</span><br>無/1ヶ月</td>
<td class="layout" id="y">1LDK<br>44.7m²</td></tr></tbody></div>
"""

ATHOME_HTML = """
<div _ngcontent-serverapp-c1="" class="property-card box"><h2 _ngcontent-serverapp-c1="" class="property-title">テストコーポ 3階建</h2>
<li class="info-item info-item--location">名古屋市緑区テスト山１丁目</li>
<li class="info-item info-item--station"> <p>テスト線 「テスト」駅 徒歩20分</p> </li>
<li class="info-item info-item--type"> 賃貸アパート</li>
<div class="room-info-section"><a href="/chintai/1000000001/?DOWN=1">
<li class="room-info-item room-number"> <span class="room-info-item__text">２０１</span> </li>
<li class="room-info-item price"> <span class="room-info-item__text rent"> <span class="rent-value">6.8</span>万円 </span> <span class="room-info-item__text">3,300円</span> </li>
<li class="room-info-item layout-size"> <span class="room-info-item__text">１LDK</span> <span class="room-info-item__text">49.54m²</span> </li>
</a></div></div>
"""

UCHICOMI_HTML = """
<div class="new_roomlist"><table><tr><th>建物名</th><td>テストヴィラ</td></tr>
<tr><th>住所</th><td>愛知県名古屋市緑区テスト町字テスト8番59</td></tr>
<tr><th>最寄駅</th><td>テスト線テスト駅 徒歩11分</td></tr></table>
<div class="room"><table><tbody>
<tr class="line"><th colspan="4"><a href="/chintai/tokai/aichi/23114/b1/r2/">テストヴィラ101</a></th>
<td><a href="/chintai/tokai/aichi/23114/b1/r2/" class="btn">詳細</a></td></tr>
<tr><td><span class="b">58,000</span>円</td><td>3,000円</td><td>敷金0/礼金0</td><td>2DK（41.62m<sup>2</sup>）</td><td></td></tr>
</tbody></table></div></div>
"""

FLT = {
    "address_contains": "緑区",
    "layouts": ["1LDK", "2K", "2DK"],
    "area_min": 35,
    "area_max": 50,
    "exclude_address_contains": ["テスト町字テスト8"],
    "near_towns": ["テスト台"],
    "near_stations": ["テスト駅 歩5分"],
}


class ParseTest(unittest.TestCase):
    def test_suumo(self):
        ls = v.parse_suumo(SUUMO_HTML)
        self.assertEqual(len(ls), 2)
        a, b = ls
        self.assertEqual((a.rent, a.admin_fee, a.layout, a.area_m2, a.floor), (61000, 3000, "1LDK", 40.5, "2階"))
        self.assertTrue(a.url.startswith("https://suumo.jp/chintai/jnc_"))
        self.assertEqual((b.rent, b.admin_fee, b.layout), (55000, 0, "2DK"))
        self.assertEqual(a.address, "愛知県名古屋市緑区テスト町1")

    def test_homes(self):
        (l,) = v.parse_homes(HOMES_HTML)
        self.assertEqual((l.rent, l.admin_fee, l.layout, l.area_m2, l.floor), (64000, 4000, "1LDK", 44.7, "3階"))
        self.assertEqual(l.url, "https://www.homes.co.jp/chintai/room/abc/")

    def test_athome(self):
        (l,) = v.parse_athome(ATHOME_HTML)
        self.assertEqual((l.rent, l.admin_fee, l.layout, l.area_m2), (68000, 3300, "1LDK", 49.54))
        self.assertEqual(l.building, "テストコーポ")
        self.assertEqual(l.url, "https://www.athome.co.jp/chintai/1000000001/")

    def test_uchicomi(self):
        (l,) = v.parse_uchicomi(UCHICOMI_HTML)
        self.assertEqual((l.rent, l.admin_fee, l.layout, l.area_m2), (58000, 3000, "2DK", 41.62))
        self.assertTrue(l.url.endswith("/r2/"))


class FilterReportTest(unittest.TestCase):
    def test_matches_excludes_own_and_out_of_range(self):
        own = v.parse_uchicomi(UCHICOMI_HTML)[0]
        self.assertTrue(v.is_own(own, FLT))
        self.assertFalse(v.matches(own, FLT))
        small = v.Listing(site="x", address="名古屋市緑区", rent=50000, layout="1LDK", area_m2=30)
        self.assertFalse(v.matches(small, FLT))
        other_ward = v.Listing(site="x", address="名古屋市南区", rent=50000, layout="1LDK", area_m2=40)
        self.assertFalse(v.matches(other_ward, FLT))
        ok = v.parse_homes(HOMES_HTML)[0]
        self.assertTrue(v.matches(ok, FLT))
        self.assertTrue(v.is_near(ok, FLT))

    def test_challenge_detection(self):
        self.assertTrue(v.is_challenge("認証にご協力ください。", "<html></html>"))
        self.assertFalse(v.is_challenge("一覧", "<p>6.1万円</p>"))

    def test_page_urls(self):
        spec = {"max_pages": 3, "urls": [{"url": "https://e.test/l", "page_url": "https://e.test/l?page={page}"}, "https://e.test/one"]}
        self.assertEqual(v.page_urls(spec), ["https://e.test/l", "https://e.test/l?page=2", "https://e.test/l?page=3", "https://e.test/one"])

    def test_stats_and_report(self):
        self.assertEqual(v.stats([1, 3, 2])["median"], 2)
        self.assertIsNone(v.stats([]))
        self.assertEqual(v.vacancy_days("2026-01-01", date(2026, 1, 11)), 10)
        ls = v.parse_suumo(SUUMO_HTML) + v.parse_homes(HOMES_HTML)
        for l in ls:
            l.near = v.is_near(l, FLT)
        cfg = {"filter": FLT, "units": [{"name": "架空101", "move_out": "2026-01-01", "move_out_source": "テスト",
                                         "rents": {"1年目": 60000}, "common_fee": 5000}]}
        res = [v.SiteResult(site="suumo", pages=[{"rows": 2}]), v.SiteResult(site="athome", error="認証画面")]
        md = v.build_report(cfg, res, ls, date(2026, 1, 11), "vrw-test", own_found=[])
        self.assertIn("| 架空101 | 2026-01-01 | 10日 |", md)
        self.assertIn("認証画面", md)
        self.assertIn("中央値との差", md)
        self.assertIn("送信・投稿はしていない", md)


    def test_partial_site_warned_even_if_total_nonzero(self):
        """2ページ目で HTTP 405 → 途中まで。合計が0件でなくても週報の先頭に出す（2026-12-25）。"""
        ls = v.parse_suumo(SUUMO_HTML)
        cfg = {"filter": FLT, "units": []}
        homes = v.SiteResult(site="homes", pages=[{"rows": 45, "status": 200}, {"status": 405}],
                             listings=v.parse_homes(HOMES_HTML), error="HTTP 405")
        res = [v.SiteResult(site="suumo", pages=[{"rows": 2}], listings=ls), homes,
               v.SiteResult(site="uchicomi", pages=[{"status": 200}], error="一覧を読めなかった（ページの形が変わった可能性）"),
               v.SiteResult(site="athome", error="設定で停止中")]
        self.assertEqual(v.site_status(res[0])[0], "ok")
        self.assertEqual(v.site_status(homes)[0], "partial")
        self.assertIn("2ページ目で止まった", v.site_status(homes)[1])
        self.assertIn("回避はしない", v.site_status(homes)[1])
        self.assertEqual(v.site_status(res[2])[0], "failed")
        self.assertEqual(v.site_status(res[3])[0], "off")
        self.assertEqual([r.site for r, _, _ in v.incomplete_sites(res)], ["homes", "uchicomi"])
        md = v.build_report(cfg, res, ls, date(2026, 1, 11), "vrw-test", own_found=[])
        self.assertIn("## ⚠ 取れなかったサイト（2／4サイト）", md)
        self.assertIn("LIFULL HOME'S: 途中まで", md)
        self.assertIn("取れた分だけで計算", md)
        self.assertIn("（取れなかったサイトあり）", md)
        self.assertLess(md.index("取れなかったサイト"), md.index("## 1. 空室の日数"))

    def test_all_ok_has_no_warning(self):
        ls = v.parse_suumo(SUUMO_HTML)
        res = [v.SiteResult(site="suumo", pages=[{"rows": 2}], listings=ls)]
        md = v.build_report({"filter": FLT, "units": []}, res, ls, date(2026, 1, 11), "vrw-test", own_found=[])
        self.assertNotIn("取れなかったサイト", md)
        self.assertEqual(v.incomplete_sites(res), [])


if __name__ == "__main__":
    unittest.main()
