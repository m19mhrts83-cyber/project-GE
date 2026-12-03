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


class PptxTest(unittest.TestCase):
    def test_all_text_is_editable_shapes_and_bubbles_do_not_overlap_pins(self) -> None:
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
        lay = v2.plan_layout(fac, prop, places, pr, [])
        for bub in lay["bubbles"].values():
            for pn in lay["pins"]:
                pin_box = (pn["x"] - 22, pn["y"] - 56, pn["x"] + 22, pn["y"] + 4)
                self.assertEqual(v2.overlap(bub["box"], pin_box), 0)
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "base.png"
            Image.new("RGB", (200, 140), "#efe6d7").save(base)
            out = Path(d) / "map.pptx"
            v2.write_pptx(out, base, fac, prop, places, lay, icons_dir=None, decor=[])
            texts = []
            names = []
            for sh in Presentation(str(out)).slides[0].shapes:
                names.append(sh.name)
                if sh.has_text_frame:
                    texts.append(sh.text_frame.text)
            joined = "\n".join(texts)
            for s in ("テスト物件", "テスト駅", "徒歩5分", "テストカフェ", "Access", "一行目"):
                self.assertIn(s, joined)
            self.assertIn("吹き出し_テストカフェ", names)
            self.assertIn("下地_白地図（OpenStreetMap）", names)
            self.assertNotIn("位置なし", joined)  # 施設表で位置の無い店は描かない


if __name__ == "__main__":
    unittest.main()
