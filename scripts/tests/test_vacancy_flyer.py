"""vacancy_flyer.py（facts.json → 募集図面 pptx・周辺MAPの施設表）。

架空の値だけ。型の pptx はテストの中で作る（物件の図面・写真は使わない）。LibreOffice・OSM は使わない。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vacancy_flyer as vf  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "vacancy_dummy_facts.json"

try:
    import pptx  # noqa: F401
    HAS_PPTX = True
except ImportError:  # CI に python-pptx が無い時は pptx を作る試験だけ飛ばす
    HAS_PPTX = False


class FactsTests(unittest.TestCase):
    def test_wrap_items_never_splits_an_item(self):
        lines = vf.wrap_items(["エアコン", "バス・トイレ別", "室内洗濯機置場", "宅配BOX"], 10)
        self.assertEqual("".join(lines), "エアコン、バス・トイレ別、室内洗濯機置場、宅配BOX")
        for ln in lines:
            self.assertTrue(vf.text_units(ln) <= 10 or "、" not in ln.rstrip("、"))

    def test_unknown_fields_lists_null_and_youkakunin(self):
        facts = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(vf.unknown_fields(facts), ["access[1].min", "conditions[3].value", "parking"])

    def test_left_rows_show_youkakunin_and_two_columns(self):
        facts = json.loads(FIXTURE.read_text(encoding="utf-8"))
        rows = dict(vf.left_rows(facts))
        self.assertEqual(rows["交通"][1], "市バス／ダミー停 要確認")
        self.assertIn(("間取り", "1K"), rows["建物"])
        self.assertIn(("築年", "2015年4月築"), rows["建物"])
        self.assertEqual(rows["駐車場"], ["要確認"])

    def test_facilities_use_only_facts_values(self):
        facts = json.loads(FIXTURE.read_text(encoding="utf-8"))
        fac = vf.facts_to_facilities(facts, FIXTURE.parent)
        self.assertEqual(fac["title"], "ダミー荘")
        self.assertEqual(fac["access"], [{"line": "地下鉄東山線「本山駅」", "min": "徒歩8分"},
                                         {"line": "市バス「ダミー停」", "min": "要確認"}])
        self.assertEqual([p["name"] for p in fac["places"]], ["本山駅", "ダミー公園", "ダミースーパー"])


@unittest.skipUnless(HAS_PPTX, "python-pptx が無い")
class BuildTests(unittest.TestCase):
    def _make_type(self, d: Path):
        from PIL import Image
        from pptx import Presentation
        from pptx.util import Emu

        img = d / "old.png"
        Image.new("RGB", (40, 30), "red").save(img)
        prs = Presentation()
        prs.slide_width, prs.slide_height = Emu(38976300), Emu(27559000)
        s = prs.slides.add_slide(prs.slide_layouts[6])
        ids = {}
        for role, (x, y, text) in {"name": (300000, 6700000, "前の物件"), "catch": (13000000, 120000, "前の見出し"),
                                   "campaign": (10700000, 2700000, "前のキャンペーン"),
                                   "caption": (10700000, 13300000, "前の写真の説明"),
                                   "left": (700000, 9000000, "所在地 前の住所")}.items():
            tb = s.shapes.add_textbox(x, y, 4000000, 500000)
            tb.text_frame.text = text
            ids[role] = tb.shape_id
        pic = s.shapes.add_picture(str(img), 10300000, 9000000, 6600000, 4200000)
        ids["pic"] = pic.shape_id
        tp = d / "type.pptx"
        prs.save(tp)
        lay = {"text": {"name": ids["name"], "catch": ids["catch"], "campaign": ids["campaign"]},
               "photos": {"A": {"pic": ids["pic"], "caption": ids["caption"]}},
               "left": {"region_emu": [0, 8300000, 10134000, 27559000], "font": "Hiragino Sans"}}
        tl = d / "type.json"
        tl.write_text(json.dumps(lay), encoding="utf-8")
        return tp, tl

    def test_build_replaces_everything_from_facts_and_keeps_type(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            tp, tl = self._make_type(d)
            before = tp.read_bytes()
            out = d / "out.pptx"
            log = vf.build_flyer(FIXTURE, out, type_pptx=tp, type_layout=tl)
            self.assertEqual(tp.read_bytes(), before)  # 型は読むだけ
            texts = vf.pptx_texts(out)
            self.assertIn("ダミー荘", texts)
            self.assertIn("はじめての一人暮らしに、ちょうどいい。", texts)
            self.assertIn("写真（要差し替え）", texts)  # 写真が無い枠は灰色の札
            self.assertIn("コンロ2口で自炊もできる", texts)
            self.assertNotIn("前のキャンペーン", texts)  # facts に無い → 外す
            self.assertNotIn("所在地 前の住所", texts)  # 左欄は描き直し
            self.assertIn("愛知県名古屋市千種区（ダミー）1-2-3", texts)
            self.assertEqual(vf.residue(out, tp, facts=json.loads(FIXTURE.read_text(encoding="utf-8"))), [])
            self.assertIn("campaign: facts に無いので外した", log["actions"])
            with self.assertRaises(SystemExit):  # 既存ファイルは上書きしない
                vf.build_flyer(FIXTURE, out, type_pptx=tp, type_layout=tl)

    def test_soft_line_break_becomes_a_br(self):
        from pptx import Presentation

        prs = Presentation()
        s = prs.slides.add_slide(prs.slide_layouts[6])
        tb = s.shapes.add_textbox(0, 0, 100, 100)
        tb.text_frame.text = "x"
        vf.set_lines(tb, ["一行目", "二行目\x0b続き"])
        self.assertEqual(tb.text_frame.text, "一行目\n二行目\x0b続き")


if __name__ == "__main__":
    unittest.main()
