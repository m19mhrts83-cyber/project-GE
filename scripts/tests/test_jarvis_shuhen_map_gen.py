"""周辺MAP素材の生成 CLI の試験。物件・住所・施設はすべて架空。ネット・claude・地図データは使わない。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_shuhen_map_gen as m  # noqa: E402

PROP = "見本ハイツ"
ADDR = "見本県見本市見本町1丁目1番地1"


class FakeImage:
    def save(self, path):
        Path(path).write_bytes(b"png")


def fake_pipeline(missing=()):
    """shuhen_auto_pipeline の代わり。呼ばれた中身は calls に残す。"""
    calls = {"find": [], "run": [], "render": []}

    def find_place(name, *, lat, lng):
        calls["find"].append(name)
        return {"ok": False} if name in missing else {"ok": True, "name": name, "lat": lat, "lng": lng}

    def annotate_distance(rows, *, prop_lat, prop_lng):
        return [{**r, "distance_m": 160, "walk_min_approx": 2} for r in rows]

    def run_pipeline(**kw):
        calls["run"].append(kw)
        return {
            "job_id": "job-x",
            "property_pin": {"id": "P0", "name": kw["property_name"], "lat": 1.0, "lng": 2.0, "ok": True},
            "facilities": [{"name": "自動の店", "walk_min_approx": 3, "category": "買物"}],
        }

    def render_c0_pair(pins, *, out_dir=None):
        calls["render"].append((pins, out_dir))
        return FakeImage(), FakeImage(), FakeImage()

    return types.SimpleNamespace(
        calls=calls,
        geocode=lambda address: {"lat": 1.0, "lng": 2.0},
        find_place=find_place,
        annotate_distance=annotate_distance,
        run_pipeline=run_pipeline,
        render_c0_pair=render_c0_pair,
    )


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        # 手元の本物の設定を読ませない
        self.settings = {}
        for p in (
            mock.patch.object(m, "personal_value", lambda key: self.settings.get(key, "")),
            mock.patch.dict(os.environ, {"HOME": str(self.tmp)}),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, *argv, sap=None):
        sap = sap or fake_pipeline()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(m, "load_pipeline", return_value=sap), \
                mock.patch.object(sys, "argv", ["x", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = m.main()
        return code, out.getvalue(), err.getvalue(), sap


class OutBaseTest(Base):
    def test_order_is_own_setting_then_onedrive_root_then_home(self):
        home_root = self.tmp / "Library" / "CloudStorage" / m.DEFAULT_ONEDRIVE_NAME
        home_root.mkdir(parents=True)
        self.assertEqual(m.default_out_base(), home_root / m.OUT_REL)
        other = self.tmp / "od"
        other.mkdir()
        self.settings["JARVIS_ONEDRIVE_ROOT"] = str(other)
        self.assertEqual(m.default_out_base(), other / m.OUT_REL)
        self.settings["SHUHEN_MAP_OUT_DIR"] = "~/maps"
        self.assertEqual(m.default_out_base(), self.tmp / "maps")

    def test_without_onedrive_stops_before_work_and_makes_no_folder(self):
        code, _, err, sap = self.run_main("--property", PROP, "--address", ADDR)
        self.assertEqual(code, 1)
        self.assertIn("SHUHEN_MAP_OUT_DIR", err)
        self.assertEqual(sap.calls["run"], [])
        self.assertEqual(list(self.tmp.iterdir()), [])


class LoadPipelineTest(Base):
    def test_only_named_settings_are_passed_on(self):
        self.settings.update({"SHUHEN_OSM_PBF": "~/a.osm.pbf", "SHUHEN_CLAUDE_MODEL": "opus", "OTHER_TOKEN": "x"})
        fake = types.ModuleType("shuhen_auto_pipeline")
        with mock.patch.dict(sys.modules, {"shuhen_auto_pipeline": fake}):
            self.assertIs(m.load_pipeline(), fake)
        self.assertEqual(os.environ["SHUHEN_OSM_PBF"], str(self.tmp / "a.osm.pbf"))
        self.assertEqual(os.environ["SHUHEN_CLAUDE_MODEL"], "opus")
        self.assertNotIn("OTHER_TOKEN", os.environ)


class CardTest(unittest.TestCase):
    WANT = {"property_name": PROP, "address": ADDR, "facilities": ["見本駅", "見本スーパー"]}

    def test_quoted_unquoted_fenced_and_json(self):
        quoted = f'property_name: "{PROP}"\naddress: "{ADDR}"\nfacilities:\n  - name: "見本駅"\n  - name: "見本スーパー"\n'
        plain = quoted.replace('"', "")
        for text in (
            quoted,
            plain,
            f"## カード\n```yaml\n{quoted}```\nおわり\n",
            json.dumps({"property_name": PROP, "address": ADDR,
                        "facilities": [{"name": "見本駅"}, "見本スーパー"]}, ensure_ascii=False),
        ):
            with self.subTest(text=text):
                self.assertEqual(m.parse_card(text), self.WANT)

    def test_line_reading_without_pyyaml_or_with_wide_colon(self):
        text = f"property_name: {PROP}\naddress: {ADDR}\nfacilities:\n  - name: 見本駅\n  - name: 見本スーパー\n"
        with mock.patch.dict(sys.modules, {"yaml": None}):
            self.assertEqual(m.parse_card(text), self.WANT)
        self.assertEqual(m.parse_card(text.replace(": ", "：")), self.WANT)


class MainTest(Base):
    def test_named_facilities_write_all_files(self):
        out = self.tmp / "out"
        code, _, _, sap = self.run_main(
            "--property", PROP, "--address", ADDR, "--out", str(out),
            "--facilities", "見本駅,無い店,見本スーパー", "--blurbs", "駅の文||店の文",
            sap=fake_pipeline(missing=("無い店",)))
        self.assertEqual(code, 0)
        self.assertEqual(sap.calls["run"], [])
        self.assertEqual({p.name for p in out.iterdir()}, {
            "01_クリーン地図_A4横.png", "02_ピン位置合わせ用ガイド_A4横.png", "03_Canva組立シート.md", "result.json"})
        self.assertEqual(sap.calls["render"][0][1], out / "00_編集用")
        meta = json.loads((out / "result.json").read_text(encoding="utf-8"))
        self.assertEqual([(f["name"], f["blurb"]) for f in meta["facilities"]],
                         [("見本駅", "駅の文"), ("見本スーパー", "店の文")])
        sheet = (out / "03_Canva組立シート.md").read_text(encoding="utf-8")
        self.assertIn("| 1 | 見本駅 | 約2分 |", sheet)

    def test_auto_selection_uses_default_place(self):
        self.settings["SHUHEN_MAP_OUT_DIR"] = str(self.tmp / "maps")
        code, _, _, sap = self.run_main("--property", "見本 ハイツ", "--address", ADDR, "--target", "単身")
        self.assertEqual(code, 0)
        self.assertEqual(sap.calls["run"], [{"property_name": "見本 ハイツ", "address": ADDR, "target": "単身"}])
        folders = list((self.tmp / "maps").iterdir())
        self.assertEqual(len(folders), 1)
        self.assertRegex(folders[0].name, r"^見本_ハイツ_\d{8}$")

    def test_card_wins_for_property_and_option_wins_for_facilities(self):
        card = self.tmp / "card.yaml"
        card.write_text(f"property_name: {PROP}\naddress: {ADDR}\nfacilities:\n  - name: 見本駅\n", encoding="utf-8")
        out = self.tmp / "out"
        base = ("--property", "別の名前", "--card", str(card), "--out", str(out))
        _, _, _, sap = self.run_main(*base)
        self.assertEqual(sap.calls["find"], ["見本駅"])
        self.assertEqual(json.loads((out / "result.json").read_text(encoding="utf-8"))["property_name"], PROP)
        _, _, _, sap = self.run_main(*base, "--facilities", "見本公園")
        self.assertEqual(sap.calls["find"], ["見本公園"])

    def test_missing_inputs(self):
        self.assertEqual(self.run_main("--property", PROP)[0], 1)
        code, _, err, _ = self.run_main("--card", str(self.tmp / "none.yaml"))
        self.assertEqual(code, 1)
        self.assertIn("カードのファイルがありません", err)


class HelpTest(unittest.TestCase):
    def test_help_works_from_another_folder(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, str(SCRIPTS / "jarvis_shuhen_map_gen.py"), "--help"],
                               cwd=d, capture_output=True, text=True, encoding="utf-8",
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--card", r.stdout)


if __name__ == "__main__":
    unittest.main()
