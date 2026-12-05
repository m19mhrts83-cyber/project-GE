"""周辺MAP（OpenStreetMap 版）の小さな部品のテスト。ネットワーク・OSM データは使わない。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import shuhen_osm_map as osm  # noqa: E402


def _toy_area() -> osm.Area:
    """十字路: 物件(0)─100m─(1)─100m─(2)、(1)から北へ 300m の(3)。駅は(3)の近く."""
    a = osm.Area()
    lat0, lng0 = 35.0, 137.0
    dlng = 100 / (111320 * 0.8191520443)  # 経度100m（緯度35度）
    dlat = 100 / 111195
    p = {0: (lat0, lng0), 1: (lat0, lng0 + dlng), 2: (lat0, lng0 + 2 * dlng), 3: (lat0 + 3 * dlat, lng0 + dlng)}
    a.roads.append({"cls": "residential", "coords": [p[0], p[1], p[2]], "nodes": [0, 1, 2], "walk": True,
                    "tunnel": False, "area": False})
    a.roads.append({"cls": "residential", "coords": [p[1], p[3]], "nodes": [1, 3], "walk": True,
                    "tunnel": False, "area": False})
    a.roads.append({"cls": "motorway", "coords": [p[0], p[3]], "nodes": [0, 3], "walk": False,
                    "tunnel": False, "area": False})
    a.pois.append({"name": "テスト駅", "lat": p[3][0], "lng": p[3][1], "tags": {"railway": "station"}})
    a.pois.append({"name": "コンビニテスト本町店", "lat": p[2][0], "lng": p[2][1],
                   "tags": {"shop": "convenience"}})
    return a


class WalkMinutesTest(unittest.TestCase):
    def test_80m_per_minute_rounded_up(self) -> None:
        self.assertEqual(osm.walk_minutes(80), 1)
        self.assertEqual(osm.walk_minutes(81), 2)
        self.assertEqual(osm.walk_minutes(1), 1)
        self.assertEqual(osm.walk_minutes(2400), 30)


class DisplayMinutesTest(unittest.TestCase):
    def test_owner_value_wins_and_measured_is_kept_apart(self) -> None:
        row = {"walk_min": 22, "display_min": "23"}
        self.assertEqual(osm.display_minutes(row), "徒歩23分")
        self.assertEqual(row["walk_min"], 22)
        self.assertEqual(osm.display_minutes({"walk_min": 22}), "徒歩22分")
        self.assertEqual(osm.display_minutes({"walk_min": 8, "show_min": False, "display_min": "3"}), "")
        self.assertEqual(osm.display_minutes({"walk_min": 8, "display_min": "徒歩約3分"}), "徒歩約3分")


class GraphTest(unittest.TestCase):
    def test_route_uses_walkable_roads_only(self) -> None:
        g = osm.WalkGraph(_toy_area())
        dist, _ = g.dijkstra(0)
        # 高速道路(0→3 直結)は歩けないので 100m + 300m を回る
        self.assertAlmostEqual(dist[3], 400, delta=3)
        self.assertAlmostEqual(dist[2], 200, delta=2)

    def test_walk_to_entrance_overrides_pin_position(self) -> None:
        ctx = osm.OsmContext.__new__(osm.OsmContext)
        ctx.area = _toy_area()
        ctx.graph = osm.WalkGraph(ctx.area)
        ctx.near = ctx.graph.pos[0]
        ctx.src, ctx.src_snap = 0, 0.0
        ctx.dist, ctx.prev = ctx.graph.dijkstra(0)
        p3, p2 = ctx.graph.pos[3], ctx.graph.pos[2]
        row = ctx.walk({"lat": p3[0], "lng": p3[1]})
        self.assertAlmostEqual(row["walk_m"], 400, delta=3)
        row = ctx.walk({"lat": p3[0], "lng": p3[1], "walk_to": {"lat": p2[0], "lng": p2[1]}})
        self.assertAlmostEqual(row["walk_m"], 200, delta=3)


class MatchTest(unittest.TestCase):
    def test_name_match_prefers_exact_then_contains(self) -> None:
        a = _toy_area()
        hit = osm.match_poi(a, "テスト駅", (35.0, 137.0))
        self.assertEqual(hit["matched"], "テスト駅")
        hit = osm.match_poi(a, "コンビニテスト 本町店", (35.0, 137.0))
        self.assertEqual(hit["matched"], "コンビニテスト本町店")
        self.assertIsNone(osm.match_poi(a, "存在しない店", (35.0, 137.0)))


class RenderTest(unittest.TestCase):
    def test_svg_keeps_text_editable_and_credit_present(self) -> None:
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow なし")
        a = _toy_area()
        proj = osm.Projector([(35.0, 137.0), (35.0027, 137.0011)], osm.PAGE_W, osm.PAGE_H)
        base = osm.build_base_shapes(a, proj, [])
        furn = osm.furniture(proj)
        x, y = proj(35.0, 137.0)
        pins = [{"id": "P0", "num": "★", "x": x, "y": y, "is_property": True, "color": "#c0392b",
                 "label": "テスト物件", "sub": ""},
                {"id": "P1", "num": "1", "x": x + 100, "y": y - 100, "is_property": False, "color": "#2c6e9b",
                 "label": "テスト駅", "sub": "徒歩5分"}]
        osm.layout_labels(pins)
        with tempfile.TemporaryDirectory() as d:
            svg = Path(d) / "map.svg"
            osm.write_svg(svg, base, furn, pins)
            text = svg.read_text(encoding="utf-8")
            self.assertIn('<g id="labels"', text)
            self.assertIn(">テスト駅</text>", text)
            self.assertIn(">徒歩5分</text>", text)
            self.assertIn("© OpenStreetMap contributors", text)
            # 土台の層には施設名を入れない
            base_part = text.split('<g id="pins">')[0]
            self.assertNotIn("テスト駅", base_part)


if __name__ == "__main__":
    unittest.main()
