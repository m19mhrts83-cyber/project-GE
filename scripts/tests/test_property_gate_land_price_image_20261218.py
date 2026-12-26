"""114 路線価図・評価倍率表（画像の PDF）の読み取りと、倍率地域の評価額の問い合わせ（2026-12-18・アイテム481）。

文字読み取り（Mac）と通信は差し替える。見本の名前と数字だけ。

1. 倍率表：町の行の宅地の倍率を読む。2回読んで同じ値の時だけ採る（割れたら出さない）
2. 路線価図：地番の文字が「同じ町の所」にある時だけ候補にする（隣の町の同じ地番に当てない）。無ければ町の幅
3. 読んだ値は「画像から読み取り・要確認」と書き、本物の路線価（land_value）には入れない
4. 倍率地域は、紹介元へ固定資産税評価額を聞く項目と下書きを付ける（送らない）
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jarvis_property_gate_land_price as lp  # noqa: E402
import jarvis_property_gate_land_price_image as im  # noqa: E402
import jarvis_property_gate_precheck as pc  # noqa: E402
import test_property_gate_land_price_20261218 as base  # noqa: E402

YEAR = "令和8年分"


def item(t: str, x: float, y: float, h: float = 0.006, c: float = 1.0, w: float = 0.02, r: int = -1) -> dict:
    return {"t": t, "x": x, "y": y, "w": w, "h": h, "c": c, "r": r}


# 倍率表の1ページ（町名の欄 x<0.22、適用地域名の欄 0.23〜0.53）
RATIO_PAGE = [
    item("市区町村名:見本市", 0.08, 0.096),
    item("あ 朝日台1～3丁目", 0.06, 0.150),
    item("全域", 0.24, 0.150),
    item("〈山田", 0.076, 0.200),  # 音順の「く」を記号と読んだ形
    item("都市計画上の用途地域の定められている地", 0.24, 0.200),
    item("域", 0.238, 0.214),
    item("農業振興地域内の農用地区域", 0.24, 0.240),
    item("上記以外の地域", 0.24, 0.270),
    item("山田入会", 0.097, 0.300),
    item("全域", 0.24, 0.300),
]


def ratio_ocr(cells: dict[int, list[str]], pages: list[list[dict]] | None = None):
    """rects の番号 → 読めた文字。ページは RATIO_PAGE。"""
    calls: list[tuple] = []

    def ocr(pdf, page, scale, *, tile=None, rects=None, key=""):  # noqa: ANN001
        calls.append((page, bool(tile), len(rects or [])))
        src = pages or [RATIO_PAGE]
        meta = {"page_count": len(src), "w": 595, "h": 842}
        if rects:
            return meta, [item(t, 0.6, 0.2, r=n) for n, ts in cells.items() for t in ts]
        return meta, src[page]

    ocr.calls = calls  # type: ignore[attr-defined]
    return ocr


class RatioTest(unittest.TestCase):
    def test_town_candidates(self) -> None:
        self.assertEqual(im.town_candidates("山田字屋敷100"), ["山田字屋敷", "山田"])
        self.assertEqual(im.town_candidates("久々利1601-1他1筆"), ["久々利"])
        self.assertEqual(im.town_candidates("12-3"), [])

    def test_name_hit(self) -> None:
        self.assertTrue(im._name_hit("〈山田", "山田"))
        self.assertTrue(im._name_hit("い 石井", "石井"))
        self.assertTrue(im._name_hit("あ 朝日台1～3丁目", "朝日台"))
        self.assertFalse(im._name_hit("山田入会", "山田"))  # 名前の続きが違う町には当てない

    def test_rows_of_the_town_only(self) -> None:
        name, rows, last = im.ratio_rows(RATIO_PAGE, ["山田字屋敷", "山田"], {})
        self.assertEqual(name, "山田")
        self.assertEqual([r["area"] for r in rows], ["都市計画上の用途地域の定められている地域", "農業振興地域内の農用地区域", "上記以外の地域"])
        self.assertFalse(last)

    def test_cell(self) -> None:
        self.assertEqual(im.parse_ratio_cell(["1.1"]), "1.1")
        self.assertEqual(im.parse_ratio_cell(["Lー", "1.2 周比準"]), "1.2")
        self.assertEqual(im.parse_ratio_cell(["路線"]), "路線")
        self.assertEqual(im.parse_ratio_cell(["11", "9.9", "—"]), "")  # 小数点の無い数字・大きすぎる数字は採らない

    def test_same_twice_is_taken(self) -> None:
        rr = im.read_ratio(b"x", "山田字屋敷100", ocr=ratio_ocr({0: ["1.1"], 1: ["1.1"], 4: ["1.1"], 5: ["1.1"]}))
        self.assertTrue(rr["ok"])
        self.assertEqual([r["value"] for r in rr["rows"]], ["1.1", "", "1.1"])
        self.assertEqual(im.ratio_values(rr), ["1.1"])
        line = im.ratio_line(rr, YEAR, "https://x.test/r.pdf")
        self.assertTrue(line.startswith("• 倍率（画像から読み取り・要確認）：宅地 1.1倍。土地値＝固定資産税評価額×1.1倍"))
        self.assertIn("評価額は紹介元へ確認", line)
        self.assertIn("「山田」1ページ", line)

    def test_split_reading_is_not_output(self) -> None:
        rr = im.read_ratio(b"x", "山田1", ocr=ratio_ocr({0: ["1.1"], 1: ["1.7"]}))
        self.assertFalse(rr["ok"])
        self.assertTrue(rr["rows"][0]["split"])
        self.assertEqual(im.ratio_line(rr, YEAR, "u"), "")
        self.assertIn("2回とも同じに読めなかった", rr["why"])

    def test_different_ratios_listed_by_area(self) -> None:
        rr = im.read_ratio(b"x", "山田1", ocr=ratio_ocr({0: ["1.1"], 1: ["1.1"], 2: ["路線"], 3: ["路線"], 4: ["1.2"], 5: ["1.2"]}))
        line = im.ratio_line(rr, YEAR, "u")
        self.assertIn("都市計画上の用途地域の定められている地域 1.1倍／上記以外の地域 1.2倍", line)
        self.assertIn("町の一部は路線価地域", line)

    def test_town_on_second_page_and_missing(self) -> None:
        o = ratio_ocr({0: ["1.1"], 1: ["1.1"]}, pages=[[item("あ 朝日", 0.06, 0.15)], RATIO_PAGE])
        self.assertEqual(im.read_ratio(b"x", "山田1", ocr=o)["page"], 2)
        rr = im.read_ratio(b"x", "無い町1", ocr=ratio_ocr({}))
        self.assertFalse(rr["ok"])
        self.assertIn("「無い町」の行が見つからなかった", rr["why"])


NAMES = {"見本町", "隣町"}


def sheet(lots: list[tuple[str, float, float]], prices: list[tuple[str, float, float]], towns=(("見本町", 0.7, 0.5), ("隣町", 0.2, 0.5))) -> list[dict]:
    out = [item("46E", 0.5, 0.05, h=0.012)]  # 凡例の所（読まない）
    out += [item(t, x, y, h=0.011) for t, x, y in towns]
    out += [item(t, x, y, h=0.006) for t, x, y in lots]
    out += [item(t, x, y, h=0.012) for t, x, y in prices]
    return out


def classified(items: list[dict]) -> dict:
    return im.classify_sheet(items, NAMES, {"w": 753, "h": 581})


PRICES = [("30E", 0.72, 0.42), ("-28E", 0.66, 0.60), ("35E", 0.78, 0.55), ("46E", 0.22, 0.42), ("50E", 0.18, 0.60)]


class RouteTest(unittest.TestCase):
    def test_lot_of(self) -> None:
        self.assertEqual(im.lot_of("296-1"), "296-1")
        self.assertEqual(im.lot_of("1601番地1他1筆"), "1601-1")
        self.assertEqual(im.lot_of("字屋敷"), "")
        self.assertEqual(lp._after_town("緑台2-3-4", "緑台2"), "-3-4")  # 町名の中の数字を地番にしない

    def test_classify(self) -> None:
        d = classified(sheet([("296-1", 0.71, 0.44)], PRICES) + [item("29E", 0.5, 0.5, h=0.012, c=0.3), item("見本町", 0.6, 0.3, h=0.006)])
        self.assertEqual(sorted(p["sen"] for p in d["prices"]), [28, 30, 35, 46, 50])  # 凡例・確からしさの低い字は入れない
        self.assertEqual([t["t"] for t in d["towns"]], ["見本町", "隣町"])  # 小さい字（交差点の名前）は町名にしない
        self.assertEqual([x["t"] for x in d["lots"]], ["296-1"])
        twice = classified(sheet([], PRICES) + sheet([], PRICES))
        self.assertEqual(len(twice["prices"]), 5)  # 重なったタイルの二重読みは1つ

    def test_lot_in_the_same_town_gives_candidate(self) -> None:
        rt = im.read_route([("00101", classified(sheet([("296-1", 0.71, 0.44)], PRICES)))], "見本町", "296-1")
        self.assertEqual(rt["lot"]["nearest_sen"], 30)
        self.assertTrue(rt["lot"]["exact"])
        lines, est = im.route_lines(rt, "見本町", YEAR, "https://x.test/i.htm", 350.5, 2800.0)
        self.assertTrue(lines[0].startswith("• 路線価（画像から読み取り・要確認）：地番「296-1」の文字に最も近い道路 3万円/㎡"))
        self.assertIn("→ 土地値 約1,052万円（価格の38%）", lines[0])
        self.assertIn("どの道路に面するかは図で確認", lines[0])
        self.assertEqual(est["kind"], "lot")
        self.assertTrue(lines[1].startswith("• 路線価の幅（画像から読み取り・要確認）：「見本町」の近くの道路 2.8〜3.5万円/㎡（中央 3・3本）"))

    def test_same_lot_number_in_next_town_is_not_used(self) -> None:
        rt = im.read_route([("00101", classified(sheet([("296-1", 0.21, 0.44)], PRICES)))], "見本町", "296-1")
        self.assertIsNone(rt["lot"])
        self.assertTrue(any("「見本町」の所に見つからない" in w for w in rt["why"]))
        lines, est = im.route_lines(rt, "見本町", YEAR, "u", 350.5, 2800.0)
        self.assertEqual(len(lines), 1)
        self.assertIn("前面道路は決められない", lines[0])
        self.assertIn("→ 土地値 約981〜1,227万円（価格の35〜44%）", lines[0])
        self.assertEqual(est["kind"], "town_range")

    def test_two_places_is_ambiguous(self) -> None:
        d = classified(sheet([("296-1", 0.71, 0.44), ("296-1", 0.77, 0.57)], PRICES))
        rt = im.read_route([("00101", d)], "見本町", "296-1")
        self.assertIsNone(rt["lot"])
        self.assertTrue(any("2か所" in w for w in rt["why"]))

    def test_parent_lot_label(self) -> None:
        rt = im.read_route([("00101", classified(sheet([("296", 0.71, 0.44)], PRICES)))], "見本町", "296-1")
        self.assertFalse(rt["lot"]["exact"])
        self.assertIn("枝番の無い同じ番号の文字", im.route_lines(rt, "見本町", YEAR, "u", None, None)[0][0])

    def test_no_town_label_or_few_prices_gives_nothing(self) -> None:
        rt = im.read_route([("00101", classified(sheet([("296-1", 0.71, 0.44)], PRICES, towns=(("隣町", 0.2, 0.5),))))], "見本町", "296-1")
        self.assertEqual((rt["lot"], rt["town_range"]), (None, None))
        self.assertEqual(im.route_lines(rt, "見本町", YEAR, "u", 350.5, 2800.0), ([], {}))
        rt = im.read_route([("00101", classified(sheet([], PRICES[:2])))], "見本町", "")
        self.assertIsNone(rt["town_range"])
        self.assertTrue(any("2本だけ" in w for w in rt["why"]))

    def test_helper_only_on_mac(self) -> None:
        with mock.patch.object(im.sys, "platform", "linux"):
            self.assertEqual(im.helper_binary("/tmp/none"), (None, "画像の読み取りは Mac でだけ動く"))


RATIO_PDF = f"{base.BASE}/main_r08/kyoku/mihon/ratios/pdf/f001rt.pdf"
SHEET_PDF = f"{base.BASE}/main_r08/kyoku/mihon/prices/pdf/"


def getter_with_pdfs(calls: list[str] | None = None, **kw):
    inner = base.make_getter(**kw)

    def get(url, **k):  # noqa: ANN001
        if calls is not None:
            calls.append(url)
        if (url == RATIO_PDF or url.startswith(SHEET_PDF)) and not any(d in url for d in kw.get("drop", ())):
            return base.Resp(b"%PDF-mihon " + url.encode())
        return inner(url, **k)

    return get


def both_ocr(pdf, page, scale, *, tile=None, rects=None, key=""):  # noqa: ANN001
    """倍率表なら RATIO_PAGE と 1.1、路線価図なら 地番つきの図。"""
    if tile:
        lots = [("12-3", 0.71, 0.44)] if b"00101" in pdf else []  # 地番の文字は1枚にだけある
        return {"page_count": 1, "w": 753, "h": 581}, sheet(lots, PRICES, towns=(("見本町", 0.7, 0.5), ("緑台1", 0.2, 0.5)))
    return ratio_ocr({0: ["1.1"], 1: ["1.1"], 4: ["1.1"], 5: ["1.1"]})(pdf, page, scale, rects=rects)


def details(location: str, ocr=both_ocr, **kw) -> dict:
    g = getter_with_pdfs(**kw)
    look = lp.lookup(location, base.PT, cfg=base.LP_CFG, getter=g, use_cache=False, today=base.TODAY)
    return lp.image_details(look, 350.5, 2800.0, cfg=base.LP_CFG, getter=g, use_cache=False, ocr=ocr)


class DetailsTest(unittest.TestCase):
    def test_bairitsu_reads_ratio(self) -> None:
        d = details("見本県見本市大字山田字屋敷100")
        self.assertEqual(d["ratio"]["values"], ["1.1"])
        self.assertTrue(d["lines"][0].startswith("• 倍率（画像から読み取り・要確認）：宅地 1.1倍"))
        self.assertIn("/ratios/pdf/f001rt.pdf", d["lines"][0])

    def test_rosenka_reads_sheet(self) -> None:
        d = details("見本県見本市見本町12-3")
        self.assertEqual(d["route"]["lot"]["nearest_sen"], 30)
        self.assertEqual(d["est"]["kind"], "lot")
        self.assertEqual(d["route"]["sheets"], ["00101", "00102", "00103"])

    def test_pdf_missing_or_no_reader_gives_reason_only(self) -> None:
        d = details("見本県見本市大字山田字屋敷100", drop=("/ratios/pdf/",))
        self.assertEqual(d["lines"], [])
        self.assertTrue(any("倍率表の PDF を取れなかった" in t for t in d["tried"]))
        with mock.patch.object(im, "make_ocr", return_value=(None, "画像の読み取りは Mac でだけ動く")):
            d = details("見本県見本市見本町12-3", ocr=None)
        self.assertEqual(d["lines"], [])
        self.assertTrue(any("Mac でだけ動く" in t for t in d["tried"]))

    def test_disabled(self) -> None:
        g = getter_with_pdfs()
        cfg = {**base.LP_CFG, "image": {"enabled": False}}
        look = lp.lookup("見本県見本市見本町12-3", base.PT, cfg=cfg, getter=g, use_cache=False, today=base.TODAY)
        self.assertEqual(lp.image_details(look, 350.5, 2800.0, cfg=cfg, getter=g, use_cache=False, ocr=both_ocr)["lines"], [])


def precheck(mail: str, ocr=both_ocr) -> dict:
    reader = pc.TileReader(getter=lambda url, **k: base.Resp(status=404))
    with mock.patch.object(im, "make_ocr", return_value=(ocr, "")):
        return pc.run_precheck(base.deal(), None, online=True, cfg=base.CFG, mail_text=mail, getter=getter_with_pdfs(), reader=reader)


BAIRITSU_MAIL = base.MAIL.replace("見本県見本市見本町12-3", "見本県見本市大字山田字屋敷100")


class PrecheckTest(unittest.TestCase):
    def test_bairitsu_card_and_ask(self) -> None:
        pre = precheck(BAIRITSU_MAIL)
        card = pc.card_sections(pre)
        self.assertTrue(any(x.startswith("• 倍率（画像から読み取り・要確認）：宅地 1.1倍") for x in card))
        self.assertIn(pc.ASK_ITEMS["fixed_asset"], pre["ask_items"])
        self.assertNotIn(pc.ASK_ITEMS["route_price"], pre["ask_items"])
        self.assertTrue(pre["sufficient"])  # 材料が揃っていても、評価額を聞く下書きは付く
        self.assertIn("固定資産評価証明書", pre["ask_draft"])
        self.assertIn("下書きを付けています（未送信）", pre["proposal"])
        self.assertEqual(pc.compact(pre)["view"]["land_method"], "倍率地域（固定資産税評価額×1.1倍・画像から読み取り）・値は目安（最寄りの地価公示×0.8）")

    def test_route_read_is_not_real_land_value(self) -> None:
        pre = precheck(base.MAIL)
        card = pc.card_sections(pre)
        self.assertTrue(any(x.startswith("• 路線価（画像から読み取り・要確認）：地番「12-3」") for x in card))
        self.assertFalse(any(x.startswith("• 路線価図：") for x in card))  # 図を読めた時は「自動で読めない」の行を重ねない
        self.assertNotIn("land_value", pre)
        self.assertNotIn("land_appraisal_man", pc.compact(pre)["view"])
        self.assertEqual(pre["land_image_estimate"]["kind"], "lot")
        self.assertIn(pc.ASK_ITEMS["route_price"], pre["ask_items"])  # 路線価地域では今までの項目のまま
        self.assertEqual(pre["ask_draft"], "")
        self.assertNotIn("town_names", pre["land_price"]["nta"])

    def test_no_reader_keeps_previous_card(self) -> None:
        pre = precheck(base.MAIL, ocr=None)
        card = pc.card_sections(pre)
        self.assertTrue(any(x.startswith("• 路線価図：路線価地域") for x in card))
        self.assertFalse(any("画像から読み取り" in x for x in card if x.startswith("• 路線価")))


if __name__ == "__main__":
    unittest.main()
