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

    def test_family_decor_on_1k_is_warned(self):
        facts = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(vf.decor_warnings(facts), [])  # ダミーは飾りなし
        facts["flyer"]["decor"] = ["family"]
        facts["map"]["decor"] = [{"category": "people", "image": "assets/family.png"}]
        w = vf.decor_warnings(facts)
        self.assertEqual(len(w), 2)
        self.assertTrue(w[0].startswith("flyer: 間取り 1K"))
        facts["building"]["layout"] = "3LDK"
        self.assertEqual(vf.decor_warnings(facts), [])

    def test_decor_choice(self):
        self.assertEqual(vf.decor_choice({}), {})  # 書かなければ全部外す
        self.assertIsNone(vf.decor_choice({"decor": "@keep"}))
        self.assertEqual(vf.decor_choice({"decor": ["family", {"slot": "cat", "image": "c.png"}]}),
                         {"family": None, "cat": "c.png"})

    def test_draft_for_room_drops_previous_room_values(self):
        base = json.loads(FIXTURE.read_text(encoding="utf-8"))
        base["flyer"]["photos"]["A"]["path"] = "前の部屋.jpg"
        base["flyer"]["campaign"] = "前のキャンペーン"
        f = vf.draft_for_room(base, "ダミー荘", "305", "20261219")
        self.assertEqual(f["property"]["room"], "305")
        self.assertEqual(f["building"]["status"], "要確認")
        self.assertTrue(all(c["value"] == "要確認" for c in f["conditions"]))
        self.assertIsNone(f["flyer"]["photos"]["A"]["path"])
        self.assertIsNone(f["flyer"]["campaign"])
        self.assertEqual(f["building"]["layout"], "1K")  # 同じ型の部屋なら同じ
        self.assertEqual(base["property"]["room"], "203")  # 元は変えない
        t = vf.draft_for_room(None, "新しい荘", "101", "20261219")
        self.assertEqual((t["property"]["name"], t["property"]["room"]), ("新しい荘", "101"))

    def test_start_makes_facts_from_latest_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            fdir = d / "物件" / "募集チラシ" / "facts"
            fdir.mkdir(parents=True)
            base = json.loads(FIXTURE.read_text(encoding="utf-8"))
            (fdir / "facts_203_20261101.json").write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
            old = dict(base, _note="古い")
            (fdir / "facts_201_20250101.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
            cfg = {"managers": [{"name": "x", "from": ["a.example"]}],
                   "properties": [{"name": "ダミー荘", "aliases": ["ダミー"], "flyer_dir": "物件/募集チラシ"}]}
            cp = d / "notice_config.json"
            r = vf.start(cfg, cp, "ダミーの305号室が空く", "305号室", today="20261219", build=False)
            self.assertEqual(r["facts_from"], "facts_203_20261101.json")
            self.assertEqual(r["room"], "305")
            made = fdir / "facts_305_20261219.json"
            f = json.loads(made.read_text(encoding="utf-8"))
            self.assertEqual(f["property"]["room"], "305")
            self.assertIn("building.status", r["unknown"])
            made.write_text(json.dumps(dict(f, _note="人が直した"), ensure_ascii=False), encoding="utf-8")
            r2 = vf.start(cfg, cp, "ダミー荘", "305", today="20261219", build=False)
            self.assertEqual(r2["facts_from"], "既存（上書きしない）")
            self.assertEqual(json.loads(made.read_text(encoding="utf-8"))["_note"], "人が直した")
            with self.assertRaises(SystemExit):
                vf.start(cfg, cp, "知らない荘", "101", build=False)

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
        fam = s.shapes.add_picture(str(img), 28000000, 21000000, 4000000, 3000000)
        ids["family"] = fam.shape_id
        tp = d / "type.pptx"
        prs.save(tp)
        lay = {"text": {"name": ids["name"], "catch": ids["catch"], "campaign": ids["campaign"]},
               "photos": {"A": {"pic": ids["pic"], "caption": ids["caption"]}},
               "decor": {"family": {"pic": ids["family"]}},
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
            self.assertIn("decor family: facts で選んでいないので外した（1 図形）", log["actions"])
            with self.assertRaises(SystemExit):  # 既存ファイルは上書きしない
                vf.build_flyer(FIXTURE, out, type_pptx=tp, type_layout=tl)

    def test_decor_chosen_in_facts_is_kept(self):
        from pptx import Presentation

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            tp, tl = self._make_type(d)
            facts = json.loads(FIXTURE.read_text(encoding="utf-8"))
            facts["flyer"]["decor"] = ["family"]
            fp = d / "facts.json"
            fp.write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")
            out = d / "out.pptx"
            log = vf.build_flyer(fp, out, type_pptx=tp, type_layout=tl)
            self.assertIn("decor family: 型のまま（facts で選んだ）", log["actions"])
            self.assertEqual(len(log["decor_warnings"]), 1)  # 1K に家族の絵
            pics = [s for s in Presentation(str(out)).slides[0].shapes if s.shape_type == 13]
            self.assertEqual(len(pics), 1)  # 家族の絵（写真の枠は灰色の札になる）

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
