"""114 路線価地域／倍率地域の判定と、最寄りの地価公示からの「路線価の目安」（2026-12-18・アイテム481）。通信はしない。

1. 国税庁の町名の索引に町があれば路線価地域、無ければ倍率地域（倍率表の無い市では決めつけない）
2. 最寄りの地価公示・地価調査 ×0.8 を目安として出す。遠い地点しか無ければ出さない
3. 目安は本物の路線価として扱わない（land_value・土地値の欄には入れない。行に「目安」「そのものではない」と書く）
4. 通信に失敗しても止めず、理由を「試して取れなかった物」に残す。元の目安の行は残る
"""
from __future__ import annotations

import io
import json
import sys
import unittest
import zipfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_property_gate_land_price as lp  # noqa: E402
import jarvis_property_gate_precheck as pc  # noqa: E402

BASE = "https://nta.example.test"
KSJ = "https://ksj.example.test/{yy}/{code}.zip"
KSJ2 = "https://ksj.example.test/chosa/{yy}/{code}.zip"
SRC = {"name": "地価公示", "url": KSJ, "price": "P", "year": "Y", "address": "A", "use": "U"}
SRC2 = {"name": "都道府県地価調査", "url": KSJ2, "price": "P", "year": "Y", "address": "A", "use": "U"}
LP_CFG = {
    "enabled": True,
    "nta_base": BASE,
    "nta_year_dir": "",
    "prefectures": {"見本県": {"nta": "kyoku/mihon", "code": "99"}},
    "public_price": {"enabled": True, "year": "2026", "max_distance_m": 1000, "rosenka_factor": 0.8, "sources": [SRC, SRC2]},
}
TODAY = datetime(2026, 12, 18)
PT = (35.0, 137.0)

TOP = '<a href="main_r07/index.htm">令和７年分</a><a href="main_r08/kyoku/mihon/pref_frm.htm">x</a><a href="main_h30/index.htm">平成30年分</a>'
PRICE_CITIES = '<a href="../ratios/city_frm.htm">倍率表</a><a href="f001fr.htm">見本市</a><a href="f002fr.htm">中区</a><a href="f003fr.htm">全域市</a>'
RATIO_CITIES = '<a href="html/f001rf.htm">見本市</a><a href="html/f009rf.htm">山奥町</a>'
TOWN_INDEX = (
    "<table><tr><th>ご注意</th><td>説明</td></tr>"
    '<tr><th class="th_idx">み</th><th>見本町</th><td><a href="html/00101f.htm">00101</a></td><td><a href="html/00102f.htm">00102</a></td></tr>'
    '<tr><th class="cell_empty"></th><th class="cell_empty"></th><td><a href="html/00103f.htm">00103</a></td></tr>'
    '<tr><th class="cell_empty"></th><th>緑台１</th><td><a href="html/00104f.htm">00104</a></td></tr>'
    '<tr><th class="cell_empty"></th><th>緑台２</th><td><a href="html/00105f.htm">00105</a></td></tr>'
    "</table>"
)


def zip_of(points: list[dict]) -> bytes:
    feats = [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [p.pop("lon"), p.pop("lat")]}, "properties": p}
        for p in (dict(x) for x in points)
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("L-99/L-99.geojson", json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False))
    return buf.getvalue()


NEAR = {"P": 50000, "Y": 2026, "A": "見本県　見本市見本町１２番３", "U": "住宅", "lat": 35.003, "lon": 137.0}  # 約334m
FAR = {"P": 90000, "Y": 2026, "A": "見本県　見本市遠方町１番", "U": "店舗", "lat": 35.05, "lon": 137.0}  # 約5.6km


class Resp:
    def __init__(self, body: bytes | str = b"", status: int = 200, js=None) -> None:
        self.content = body.encode("cp932") if isinstance(body, str) else body
        self.text = body if isinstance(body, str) else ""
        self.status_code, self._js, self.url = status, js, ""

    def json(self):  # noqa: ANN201
        if self._js is None:
            raise ValueError("no json")
        return self._js


def make_getter(*, points=(NEAR, FAR), drop: tuple[str, ...] = (), geocode: bool = True, calls: list[str] | None = None):
    """国税庁の索引・国土数値情報・住所検索の代わり。drop に入れた言葉を含む URL は 404。"""
    pages = {
        f"{BASE}/index.htm": TOP,
        f"{BASE}/main_r08/kyoku/mihon/prices/city_frm.htm": PRICE_CITIES,
        f"{BASE}/main_r08/kyoku/mihon/ratios/city_frm.htm": RATIO_CITIES,
        f"{BASE}/main_r08/kyoku/mihon/prices/f001fr.htm": TOWN_INDEX,
        f"{BASE}/main_r08/kyoku/mihon/prices/f003fr.htm": TOWN_INDEX,
    }

    def get(url, **kw):  # noqa: ANN001
        if calls is not None:
            calls.append(url)
        if any(d in url for d in drop):
            return Resp(status=404)
        if "AddressSearch" in url:
            return Resp(js=[{"geometry": {"coordinates": [PT[1], PT[0]]}}] if geocode else [])
        if url in pages:
            return Resp(pages[url])
        if url == KSJ.format(yy="26", code="99"):
            return Resp(zip_of(list(points)))
        return Resp(status=404)

    return get


def look(location: str, pt=PT, **kw) -> dict:
    return lp.lookup(location, pt, cfg=LP_CFG, getter=make_getter(**kw), use_cache=False, today=TODAY)


class IndexTest(unittest.TestCase):
    def test_town_index_rows(self) -> None:
        idx = lp.parse_town_index(TOWN_INDEX)
        self.assertEqual(idx["見本町"], ["00101", "00102", "00103"])  # 町名の無い行は前の町の続き
        self.assertEqual(idx["緑台1"], ["00104"])  # 全角の数字は半角にそろえる
        self.assertNotIn("ご注意", idx)

    def test_match_town(self) -> None:
        idx = {"広見": ["1"], "広見1": ["2"], "直江町": ["3"], "緑台1": ["4"], "緑台2": ["5"]}
        self.assertEqual(lp.match_town("広見1-2-3", idx)[0], "広見1")
        self.assertEqual(lp.match_town("広見12-3", idx)[0], "広見")  # 「広見1」を 12番地に当てない
        self.assertEqual(lp.match_town("直江5-1", idx)[0], "直江町")  # 「町」の有無の違い
        self.assertEqual(lp.match_town("直江台5-1", idx)[0], "")  # 別の町には当てない
        self.assertEqual(lp.match_town("緑台", idx), ("緑台（丁目不明）", ["4", "5"]))
        self.assertEqual(lp.match_town("無い町1-1", idx), ("", []))

    def test_town_part(self) -> None:
        self.assertEqual(lp.town_part("大字見本字屋敷"), "見本字屋敷")
        self.assertEqual(lp.town_part("緑台二丁目3-4"), "緑台2-3-4")  # 丁目と番地の数字をつなげない
        self.assertEqual(lp.match_town(lp.town_part("緑台2丁目3-4"), {"緑台2": ["5"]})[0], "緑台2")

    def test_latest_year(self) -> None:
        fx = lp.Fetcher(make_getter())
        self.assertEqual(lp.latest_year_dir(fx, BASE), "main_r08")
        self.assertEqual(lp.year_label("main_r08"), "令和8年分")


class AreaTest(unittest.TestCase):
    def test_rosenka_area(self) -> None:
        nta = look("見本県見本市見本町12-3")["nta"]
        self.assertEqual((nta["area"], nta["town"], nta["sheets"], nta["year"]), ("rosenka", "見本町", 3, "令和8年分"))
        self.assertTrue(nta["index_url"].endswith("/prices/f001fr.htm"))

    def test_bairitsu_when_town_not_in_index(self) -> None:
        nta = look("見本県見本市大字山田字屋敷100")["nta"]
        self.assertEqual(nta["area"], "bairitsu")
        self.assertIn("「山田字屋敷」が無い", nta["why"])
        self.assertTrue(nta["ratio_url"].endswith("/ratios/html/f001rf.htm"))

    def test_bairitsu_when_city_has_no_map(self) -> None:
        nta = look("見本県見本郡山奥町大字奥1")["nta"]
        self.assertEqual(nta["area"], "bairitsu")
        self.assertIn("全域が倍率地域", nta["why"])

    def test_city_without_ratio_table_is_not_called_bairitsu(self) -> None:
        r = look("見本県全域市山田1-1")
        self.assertEqual(r["nta"]["area"], "unknown")  # 倍率表の無い市＝全域が路線価地域。書き方の違いと見る
        self.assertTrue(any("書き方の違い" in t for t in r["tried"]))

    def test_ward_and_unknown_prefecture(self) -> None:
        href, name, rest = lp.match_city("見本市中区栄1-1", [("a", "中区"), ("b", "見本北市")])
        self.assertEqual((name, rest), ("中区", "栄1-1"))
        r = look("別の県別の市別町1-1")
        self.assertEqual(r["nta"]["area"], "unknown")
        self.assertIsNone(r["est_m2_man"])

    def test_nta_unreachable(self) -> None:
        r = look("見本県見本市見本町12-3", drop=("nta.example",))
        self.assertEqual(r["nta"]["area"], "unknown")
        self.assertTrue(any("届かなかった" in t for t in r["tried"]))
        self.assertEqual(r["est_m2_man"], 4.0)  # 片方が取れなくても、もう片方は出す


class PublicPriceTest(unittest.TestCase):
    def test_nearest_within_limit(self) -> None:
        r = look("見本県見本市見本町12-3")
        self.assertEqual(r["nearest"]["price_m2"], 50000)
        self.assertEqual(r["nearest"]["kind"], "地価公示")
        self.assertTrue(300 < r["nearest"]["distance_m"] < 360)
        self.assertEqual(r["est_m2_man"], 4.0)  # 5万円/㎡ × 0.8

    def test_far_point_gives_no_estimate(self) -> None:
        r = look("見本県見本市見本町12-3", points=(FAR,))
        self.assertIsNone(r["est_m2_man"])
        self.assertTrue(any("1000m 以内に" in t for t in r["tried"]))

    def test_changed_columns_are_not_read_as_price(self) -> None:
        moved = {"P": "住宅", "Y": 2026, "A": 50000, "U": "x", "lat": 35.003, "lon": 137.0}
        self.assertEqual(lp.parse_points(zip_of([moved]), SRC), [])
        r = look("見本県見本市見本町12-3", points=(moved,))
        self.assertIsNone(r["est_m2_man"])
        self.assertTrue(any("地価公示のデータを読めなかった" in t for t in r["tried"]))

    def test_previous_year_when_new_one_is_missing(self) -> None:
        calls: list[str] = []
        cfg = {**LP_CFG, "public_price": {**LP_CFG["public_price"], "year": "2027"}}
        r = lp.lookup("見本県見本市見本町12-3", PT, cfg=cfg, getter=make_getter(calls=calls), use_cache=False)
        self.assertEqual(r["est_m2_man"], 4.0)
        self.assertIn(KSJ.format(yy="27", code="99"), calls)

    def test_no_point_no_estimate(self) -> None:
        r = look("見本県見本市見本町12-3", pt=None)
        self.assertIsNone(r["est_m2_man"])
        self.assertTrue(any("地点が決まらず" in t for t in r["tried"]))


class LinesTest(unittest.TestCase):
    def test_estimate_line_is_marked_as_estimate(self) -> None:
        r = look("見本県見本市見本町12-3")
        lines, est = lp.estimate_lines(r, 350.5, 2800.0)
        self.assertEqual(est, {"m2_man": 4.0, "value_man": 1402, "ratio_pct": 50})
        self.assertTrue(lines[0].startswith("• 路線価の目安：約4万円/㎡（2026年 地価公示 5万円/㎡ ×0.8"))
        self.assertIn("→ 土地値の目安 約1,402万円（価格の50%）", lines[0])
        self.assertIn("国土数値情報（国土交通省）を加工", lines[0])
        self.assertIn("路線価そのものではない", lines[0])
        self.assertIn("路線価地域", lines[1])
        self.assertIn("令和8年分", lines[1])
        self.assertEqual(lp.method_text(r), "路線価地域・値は目安（最寄りの地価公示×0.8）")

    def test_no_land_area_no_land_value(self) -> None:
        lines, est = lp.estimate_lines(look("見本県見本市見本町12-3"), None, 2800.0)
        self.assertEqual(est, {})
        self.assertNotIn("土地値の目安", lines[0])

    def test_bairitsu_with_near_point_is_not_called_route_price(self) -> None:
        shop = {**NEAR, "U": "店舗"}
        lines, est = lp.estimate_lines(look("見本県見本市大字山田字屋敷100", points=(shop,)), 350.5, 2800.0)
        self.assertTrue(lines[0].startswith("• 地価の目安（倍率地域のため路線価は無い）：約4万円/㎡"))
        self.assertIn("住宅地より高めのことがある", lines[0])
        self.assertEqual(est["value_man"], 1402)

    def test_bairitsu_line(self) -> None:
        r = look("見本県見本市大字山田字屋敷100", points=(FAR,))
        lines, est = lp.estimate_lines(r, 350.5, 2800.0)
        self.assertEqual(est, {})
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("• 路線価：倍率地域：固定資産税評価額×倍率"))
        self.assertIn("/ratios/html/f001rf.htm", lines[0])
        self.assertEqual(lp.method_text(r), "倍率地域（固定資産税評価額×倍率）")


CFG = {
    "enabled": True,
    "required": list(pc.DEFAULT_REQUIRED),
    "hold_when_insufficient": False,
    "non_listing_to_c": True,
    "hazard_radius_m": 250,
    "land_price": LP_CFG,
}
MAIL = (
    "物件種別   ：一棟売りアパート\n"
    "価格/利回り：2,800万円／8.0％\n"
    "住所       ：見本県見本市見本町12-3\n"
    "築年月     ：2005年4月\n"
    "建物       ：木造 (総戸数 4戸)\n"
    "土地面積：350.5㎡\n"
)


def deal() -> dict:
    title = "新着物件：見本県見本市／JR見本線見本／2,800万円 8.0％"
    return {
        "id": "00000000-0000-0000-0000-0000000000dd",
        "title": title,
        "source": "mail_estate",
        "area": "見本",
        "structure": None,
        "price_man": 2800.0,
        "yield_pct": None,
        "match_score": 7.5,
        "inquiry_status": "none",
        "first_seen_at": "2026-12-10T04:00:00+00:00",
        "summary_json": {"from": '"見本ポータル" <info@example.com>', "snippet": title, "research_source": "orca"},
    }


def precheck(mail: str = MAIL, cfg: dict = CFG, **kw) -> tuple[dict, list[str]]:
    calls: list[str] = []
    getter = make_getter(calls=calls, **kw)
    reader = pc.TileReader(getter=lambda url, **k: Resp(status=404))
    return pc.run_precheck(deal(), None, online=True, cfg=cfg, mail_text=mail, getter=getter, reader=reader), calls


class PrecheckTest(unittest.TestCase):
    def test_card_and_page_get_the_lines(self) -> None:
        pre, _ = precheck()
        card = pc.card_sections(pre)
        self.assertTrue(any(x.startswith("• 土地値の目安：路線価が 約7.99万円/㎡") for x in card))  # 元の行は残る
        self.assertTrue(any(x.startswith("• 路線価の目安：約4万円/㎡") and "価格の50%" in x for x in card))
        self.assertTrue(any(x.startswith("• 路線価図：路線価地域") for x in card))
        page = pc.compact(pre)
        self.assertTrue(any(x.startswith("• 路線価の目安") for x in page["lines"]))
        self.assertEqual(page["view"]["land_method"], "路線価地域・値は目安（最寄りの地価公示×0.8）")

    def test_estimate_is_not_stored_as_real_land_value(self) -> None:
        pre, _ = precheck()
        self.assertNotIn("land_value", pre)
        self.assertEqual(pre["land_estimate"]["value_man"], 1402)
        self.assertNotIn("land_appraisal_man", pc.compact(pre)["view"])
        t = next(x for x in pre["tried"] if x.startswith("土地値"))
        self.assertIn("数字を自動で読めない", t)

    def test_real_route_price_in_mail_skips_lookup(self) -> None:
        pre, calls = precheck(MAIL + "路線価：100千円/㎡\n")
        self.assertIn("land_value", pre)
        self.assertNotIn("land_price", pre)
        self.assertFalse(any("nta.example" in c or "ksj.example" in c for c in calls))

    def test_disabled_keeps_old_card(self) -> None:
        pre, calls = precheck(cfg={**CFG, "land_price": {**LP_CFG, "enabled": False}})
        self.assertNotIn("land_price_lines", pre)
        self.assertIn("land_breakeven", pre)
        self.assertFalse(any("nta.example" in c for c in calls))

    def test_everything_unreachable_keeps_breakeven_and_reason(self) -> None:
        pre, _ = precheck(drop=("nta.example", "ksj.example"))
        self.assertEqual(pre["land_price_lines"], [])
        self.assertIn("land_breakeven", pre)
        t = next(x for x in pre["tried"] if x.startswith("土地値"))
        self.assertIn("届かなかった", t)
        self.assertIn("地価公示のデータを読めなかった", t)

    def test_offline_does_not_call(self) -> None:
        pre = pc.run_precheck(deal(), None, online=False, cfg=CFG, mail_text=MAIL)
        self.assertNotIn("land_price", pre)
        self.assertIn("land_breakeven", pre)


if __name__ == "__main__":
    unittest.main()
