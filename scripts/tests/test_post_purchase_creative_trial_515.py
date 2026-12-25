"""515 購入後クリエイティブ係（試運転）: 架空の facts と一時フォルダだけ。ネット・Slack・OneDrive には触れない。"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_post_purchase_creative_trial_515 as m  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=JST)
CAPTIONS = {"A": "居室", "B": "キッチン", "C": "浴室", "D": "トイレ", "E": "洗面台"}


def facts(**flyer):
    fl = {"catch": "見本の文", "headline": "見出し", "subcatch": "添え書き",
          "photos": {k: {"path": f"{k}.jpg", "caption": v} for k, v in CAPTIONS.items()},
          "cards": [{"label": "収納", "path": "s.jpg"}, {"label": "玄関", "path": "g.jpg"}], "decor": []}
    fl.update(flyer)
    return {"property": {"name": "見本荘", "room": "101"}, "building": {"layout": "1K"}, "flyer": fl}


class Base(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.fdir = self.tmp / "prop" / "募集チラシ" / "facts"
        self.fdir.mkdir(parents=True)
        for name in list(CAPTIONS) + ["s", "g"]:
            (self.fdir / f"{name}.jpg").write_bytes(b"x")
        self.state = self.tmp / "state"

    def put(self, data, name="facts_101_20261220.json"):
        p = self.fdir / name
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p

    def config(self, *dirs):
        p = self.tmp / "notice_config.json"
        p.write_text(json.dumps({"properties": [{"name": "見本荘", "flyer_dir": d} for d in dirs]}),
                     encoding="utf-8")
        return p

    def run_it(self, env=None, **kw):
        if "config" not in kw:
            kw["config"] = self.config("prop/募集チラシ")
        return m.run_trial(NOW, env or {}, **kw)


class Trial(Base):
    def test_complete_has_no_issue(self):
        self.put(facts())
        r = self.run_it()
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["summary"]["rooms_with_issues"], 0)

    def test_gaps_and_ng_words(self):
        f = facts(catch=None, bubble=["完\u000b全な部屋"])
        f["flyer"]["photos"]["C"]["path"] = None
        self.put(f)
        s = self.run_it()["summary"]
        self.assertEqual((s["missing_text"], s["empty_slots"], s["missing_cuts"], s["ng_words"]), (1, 1, 1, 1))

    def test_only_latest_per_room(self):
        self.put(facts(catch=None), "facts_101_20261201.json")
        self.put(facts())
        s = self.run_it()["summary"]
        self.assertEqual((s["rooms"], s["missing_text"]), (1, 0))

    def test_no_config_and_zero_facts_fail(self):
        self.assertEqual(self.run_it(config=self.tmp / "none.json")["status"], "failed")
        r = self.run_it()
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["steps"][-1]["would_post"], "#ops")

    def test_no_material_vs_broken_folder(self):
        self.put(facts())
        (self.tmp / "prop2").mkdir()
        r = self.run_it(config=self.config("prop/募集チラシ", "prop2/募集チラシ", "none/x/募集チラシ"))
        self.assertEqual(r["summary"]["no_material"], 1)
        self.assertEqual(r["status"], "partial")

    def test_broken_facts_is_partial(self):
        self.put(facts())
        (self.fdir / "facts_102_20261220.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.run_it()["status"], "partial")

    def test_stop_switch(self):
        r = self.run_it(env={"JARVIS_CREATIVE_515_DISABLE": "1"})
        self.assertEqual(r["status"], "skipped_disabled")

    def test_save_writes_only_state_and_hides_names(self):
        p = self.put(facts(photos={}, cards=[]))
        before = p.read_bytes()
        tree = sorted(self.fdir.parent.parent.rglob("*"))
        r = self.run_it()
        m.save_run(r, self.state)
        self.assertEqual(p.read_bytes(), before)
        self.assertEqual(sorted(self.fdir.parent.parent.rglob("*")), tree)
        self.assertEqual(len(list((self.state / "outputs" / r["run_id"]).glob("*.md"))), 1)
        for text in (m.format_summary(r), r["steps"][-1]["text"]):
            self.assertNotIn("見本荘", text)

    def test_sample(self):
        code = m.main(["trial", "--sample", "--state-dir", str(self.state), "--now", NOW.isoformat()])
        self.assertEqual(code, 0)
        self.assertFalse((self.state / "latest.json").exists())


if __name__ == "__main__":
    unittest.main()
