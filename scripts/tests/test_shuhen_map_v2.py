"""周辺MAP v2（白地図＋施設表 → pptx）の部品のテスト。ネットワーク・OSM データは使わない。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import shuhen_map_v2 as v2  # noqa: E402


def _fac() -> dict:
    return {
        "title": "テスト物件", "title_sub": "周辺MAP", "area_copy": "一行目\n二行目",
        "property": {"name": "テスト物件", "lat": 35.0, "lng": 137.0},
        "access": [{"line": "テスト線「テスト駅」", "min": "徒歩5分"}],
        "places": [
            {"id": "sta", "name": "テスト駅", "category": "駅", "lat": 35.004, "lng": 137.003, "min": "徒歩5分"},
            {"id": "cafe", "name": "テストカフェ", "category": "cafe", "lat": 34.998, "lng": 136.997,
             "comment": "静かでゆっくりできるお店。朝から開いています"},
            {"id": "nowhere", "name": "位置なし"},
        ],
    }


class WrapTest(unittest.TestCase):
    def test_no_line_starts_with_punctuation(self) -> None:
        lines = v2.wrap_comment("広大な芝生と遊具が広がる県内で有数の県営公園。休日の家族のお出かけに最適", 11)
        self.assertTrue(all(ln[0] not in v2.NO_LINE_HEAD for ln in lines))
        self.assertEqual("".join(lines), "広大な芝生と遊具が広がる県内で有数の県営公園。休日の家族のお出かけに最適")
        self.assertTrue(all(len(ln) <= 12 for ln in lines))


class FacilitiesTest(unittest.TestCase):
    def test_pins_json_wins_and_missing_position_is_skipped(self) -> None:
        res = v2.resolve_facilities(_fac(), {"sta": {"lat": 35.01, "lng": 137.01}})
        ids = [p["id"] for p in res["places"]]
        self.assertEqual(ids, ["sta", "cafe"])
        self.assertEqual(res["places"][0]["lat"], 35.01)
        self.assertEqual(res["places"][0]["pos_from"], "pins.json")
        self.assertEqual(res["places"][0]["category"], "station")
        self.assertEqual(res["skipped"][0]["id"], "nowhere")


class ProjectorTest(unittest.TestCase):
    def test_points_fit_rect_and_inverse_round_trips(self) -> None:
        pts = [(35.0, 137.0), (35.01, 137.02), (34.99, 136.99)]
        pr = v2.FitProjector(pts, v2.PAGE_W, v2.PAGE_H, rect=(0.1, 0.1, 0.7, 0.9))
        for la, lo in pts:
            x, y = pr(la, lo)
            self.assertGreaterEqual(x, v2.PAGE_W * 0.1 - 1)
            self.assertLessEqual(x, v2.PAGE_W * 0.7 + 1)
            la2, lo2 = pr.inverse(x, y)
            self.assertAlmostEqual(la, la2, places=7)
            self.assertAlmostEqual(lo, lo2, places=7)


def _markers(fac: dict, places: list) -> dict:
    mk = {"property": {"icon": None, "kind": "builtin", "style": "circle", "size": 96, "color": "#c8601f"}}
    for p in places:
        mk[p["id"]] = {"icon": None, "kind": "builtin", "style": "circle", "size": 80, "color": "#2f5fd0"}
    return mk


class AssetTest(unittest.TestCase):
    def test_folder_by_category_with_icon_set_prefix_and_builtin_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "カフェ").mkdir()
            (root / "カフェ" / "fluent_cup.png").write_bytes(b"x")
            (root / "カフェ" / "irasutoya_cup.png").write_bytes(b"x")
            path, kind = v2.find_asset("cafe", root, "irasutoya")
            self.assertEqual((path.name, kind), ("irasutoya_cup.png", "asset"))
            path, kind = v2.find_asset("cafe", root, "fluent")
            self.assertEqual(path.name, "fluent_cup.png")
            # 素材集に無いカテゴリは同梱の代わりアイコン
            path, kind = v2.find_asset("bakery", root, "irasutoya")
            self.assertEqual(kind, "builtin")
            # builtin を選んだ時は素材集を見ない
            path, kind = v2.find_asset("cafe", root, "builtin")
            self.assertEqual(kind, "builtin")


class DefaultsTest(unittest.TestCase):
    def test_default_is_plan_a_irasutoya_with_hand_drawn_bubbles(self) -> None:
        a = v2.build_parser().parse_args(["--facilities", "f.json", "--out", "o"])
        self.assertEqual(a.icon_set, "irasutoya")
        self.assertEqual(a.bubble, "hand")
        import inspect
        sig = inspect.signature(v2.build)
        self.assertEqual(sig.parameters["icon_set"].default, "irasutoya")
        self.assertEqual(sig.parameters["bubble_style"].default, "hand")


class FontTest(unittest.TestCase):
    def test_missing_font_falls_back_to_mac_round_gothic(self) -> None:
        font, note = v2.resolve_font({"font": "No Such Font 123"})
        self.assertEqual(font, v2.FALLBACK_FONT)
        self.assertIn("No Such Font 123", note)


class PptxTest(unittest.TestCase):
    def test_all_text_is_editable_shapes_and_layout_keeps_clear(self) -> None:
        try:
            from PIL import Image
            from pptx import Presentation
        except ImportError:
            self.skipTest("Pillow / python-pptx なし")
        fac = _fac()
        res = v2.resolve_facilities(fac)
        prop, places = res["property"], res["places"]
        pr = v2.FitProjector([(prop["lat"], prop["lng"])] + [(p["lat"], p["lng"]) for p in places],
                             v2.PAGE_W, v2.PAGE_H)
        markers = _markers(fac, places)
        lay = v2.plan_layout(fac, prop, places, pr, [], markers)
        for pid, bub in lay["bubbles"].items():
            tip, base = v2.tail_tip(bub["box"], bub["target"], v2.TAIL_HARD, with_base=True)
            self.assertLessEqual(((tip[0] - base[0]) ** 2 + (tip[1] - base[1]) ** 2) ** 0.5, v2.TAIL_HARD + 1)
            for oid, cl in lay["clusters"].items():
                if oid == pid:
                    continue
                # 吹き出しはほかのアイコン・名前を隠さず、しっぽもまたがない
                self.assertEqual(v2.overlap(bub["box"], cl["icon"]), 0)
                self.assertEqual(v2.overlap(bub["box"], cl["label"]), 0)
                self.assertFalse(v2.seg_hits_box(base, tip, cl["icon"], 0))
        for cl in lay["clusters"].values():  # アイコンはピンの真上（空いている時）
            icon, pin = cl["icon"], cl["pin"]
            self.assertAlmostEqual((icon[0] + icon[2]) / 2, pin["x"], delta=1)
            self.assertLess(icon[3], pin["y"])
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "base.png"
            Image.new("RGB", (200, 140), "#efe6d7").save(base)
            for style in ("plain", "hand"):
                out = Path(d) / f"map_{style}.pptx"
                v2.write_pptx(out, base, fac, prop, places, lay, markers=markers, decor=[],
                              font="Hiragino Maru Gothic ProN", bubble_style=style, parts_dir=Path(d) / style)
                texts, names, fonts = [], [], set()
                for sh in Presentation(str(out)).slides[0].shapes:
                    names.append(sh.name)
                    subs = list(sh.shapes) if sh.shape_type == 6 else [sh]
                    for x in subs:
                        if x.has_text_frame:
                            texts.append(x.text_frame.text)
                            fonts |= {r.font.name for pa in x.text_frame.paragraphs for r in pa.runs}
                joined = "\n".join(texts)
                for s_ in ("テスト物件", "テスト駅", "徒歩5分", "テストカフェ", "Access", "一行目", "静かで"):
                    self.assertIn(s_, joined)
                self.assertTrue(any(n.startswith("吹き出し_テストカフェ") for n in names), names)
                self.assertIn("下地_白地図（OpenStreetMap）", names)
                self.assertNotIn("位置なし", joined)  # 施設表で位置の無い店は描かない
                self.assertEqual(fonts, {"Hiragino Maru Gothic ProN"})


if __name__ == "__main__":
    unittest.main()
