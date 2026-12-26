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
        self.assertEqual(r["steps"][-1]["would_post"], ["ops"])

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


class ApplyAndPost(Base):
    def setUp(self):
        super().setUp()
        self.sent = []

    def poster(self, channel, text):
        self.sent.append((channel, text))
        return True

    def versions(self):
        return sorted(p.name for p in self.fdir.glob("facts_*.json"))

    def adopt(self, **data):
        p = self.tmp / "adopt.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p

    def test_default_writes_and_sends_nothing(self):
        self.put(facts(catch=None))
        r = self.run_it(poster=self.poster)
        self.assertEqual(self.versions(), ["facts_101_20261220.json"])
        self.assertEqual((self.sent, r["summary"]["written"], r["summary"]["planned_versions"]), ([], 0, 1))
        self.assertEqual(r["steps"][-1]["would_post"], ["report"])

    def test_apply_adds_version_and_keeps_original(self):
        p = self.put(facts(catch=None))
        before = p.read_bytes()
        r = self.run_it(apply=True)
        self.assertEqual((r["status"], r["summary"]["written"]), ("ok", 1))
        self.assertEqual(p.read_bytes(), before)
        new = json.loads((self.fdir / "facts_101_20261226.json").read_text(encoding="utf-8"))
        self.assertEqual(new["_check_515"]["check"]["missing_text"], ["catch"])
        # 同じ結果なら版を増やさない
        self.assertEqual(self.run_it(apply=True)["summary"]["written"], 0)

    def test_same_day_version_is_picked_up(self):
        p = self.put(facts(catch=None), "facts_101_20261226.json")
        before = p.read_bytes()
        self.run_it(apply=True, adopt=self.adopt(room="101", text={"catch": "採った文"}))
        self.assertEqual(p.read_bytes(), before)
        new = self.fdir / "facts_101_20261226-2.json"
        self.assertEqual(json.loads(new.read_text(encoding="utf-8"))["flyer"]["catch"], "採った文")
        self.assertEqual(m.latest_per_room(self.fdir), [new])
        self.assertEqual(m.vf.latest_facts(self.fdir, "101", "20261226"), new)
        self.assertNotIn("_check_515", m.vf.draft_for_room(json.loads(new.read_text(encoding="utf-8")),
                                                           "見本荘", "102", "20261227"))

    def test_bad_adopt_writes_nothing(self):
        self.put(facts(catch=None))
        for data in ({"room": "999", "text": {"catch": "文"}}, {"room": "101", "text": {"campaign": "文"}}):
            r = self.run_it(apply=True, adopt=self.adopt(**data))
            self.assertEqual((r["status"], r["summary"]["written"]), ("failed", 0))
        self.assertEqual(len(self.versions()), 1)

    def test_post_only_when_issues(self):
        self.put(facts())
        self.run_it(post=True, poster=self.poster)
        self.assertEqual(self.sent, [])
        self.put(facts(catch=None))
        r = self.run_it(post=True, poster=self.poster)
        self.assertEqual([c for c, _t in self.sent], ["report"])
        self.assertNotIn("見本荘", self.sent[0][1])
        self.assertEqual(r["summary"]["sent"], 1)

    def test_post_unreadable_goes_to_ops(self):
        self.put(facts())
        (self.fdir / "facts_102_20261220.json").write_text("{", encoding="utf-8")
        self.run_it(post=True, poster=self.poster)
        self.assertEqual([c for c, _t in self.sent], ["ops"])

    def test_send_failure_is_not_ok(self):
        self.put(facts(catch=None))
        r = self.run_it(post=True, poster=lambda c, t: False)
        self.assertEqual((r["status"], r["summary"]["send_failed"]), ("partial", 1))

    def test_sample_never_writes_or_sends(self):
        r = self.run_it(sample=True, apply=True, post=True, poster=self.poster)
        self.assertEqual((r["mode"], r["post"], self.sent, r["summary"]["written"]), ("dry-run", False, [], 0))


if __name__ == "__main__":
    unittest.main()
