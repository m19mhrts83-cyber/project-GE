"""714 議事録整理係の試運転（jarvis_minutes_714_trial.py）。架空データだけ・通信なし。"""
from __future__ import annotations

import io
import json
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_minutes_714_dup as dup  # noqa: E402
import jarvis_minutes_714_trial as trial  # noqa: E402

NOW = "2030-01-15T10:00:00+09:00"


class TrialTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = datetime.fromisoformat(NOW)
        # 通信・本番書き込みの口はどれも呼ばれないこと
        boom = AssertionError("external call in dry-run")
        for target, name in ((trial.curate, "_notion_req"), (trial.curate.subprocess, "run"),
                             (trial.mt, "enqueue"), (trial.mt, "dispatch"),
                             (trial.curate.voice_fix, "fetch_rows"), (trial, "read_decisions")):
            p = patch.object(target, name, side_effect=boom)
            p.start()
            self.addCleanup(p.stop)

    def run_sample(self, **kw):
        state, prepared, owner = trial.make_sample(self.root / "in", self.now)
        args = {"state_path": state, "prepared_dir": prepared, "owner_config": owner,
                "out": self.root / "out", "run_id": "r", "sample": True,
                "places_path": trial.make_sample_places(self.root / "in"), **kw}
        return trial.run_trial(self.now, **args)

    def test_sample_stops_at_approval_and_writes_only_plans(self):
        r = self.run_sample()
        self.assertEqual(r["status"], "partial")  # 見本は読めない置き場が1つある
        self.assertEqual((r["scan"]["family"], r["scan"]["old_or_no_date"], r["scan"]["shown"]), (1, 1, 1))
        m = r["meetings"][0]
        self.assertEqual((m["status"], m["queued"], m["held"]), ("waiting_approval", 1, 1))
        files = sorted((self.root / "out").iterdir())
        self.assertEqual(len(files), 3)
        for f in files:
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        notion = next(f for f in files if f.name.endswith("_notion.dryrun.json"))
        self.assertFalse(json.loads(notion.read_text())["written"])

    def test_missing_owner_config_holds_everything(self):
        r = self.run_sample(owner_config=self.root / "none.json")
        self.assertEqual(r["status"], "partial")
        self.assertEqual((r["meetings"][0]["queued"], r["meetings"][0]["held"]), (0, 2))
        self.assertEqual(r["meetings"][0]["held_reasons"], ["policy_not_configured"])

    def test_without_prepared_minutes_waits_for_curation(self):
        r = self.run_sample(prepared_dir=self.root / "empty")
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["meetings"][0]["status"], "waiting_curate")
        place = r["meetings"][0]["place"]  # 整理待ちでも題と要約だけの仮の案を付ける
        self.assertEqual((place["key"], place["basis"]), ("sample-loan", "title_summary"))
        self.assertIn("置き場の案 sample-loan・題と要約だけの仮の案", trial.format_summary(r))

    def test_broken_state_is_failure_not_zero(self):
        bad = self.root / "bad.json"
        bad.write_text("{")
        r = self.run_sample(state_path=bad)
        self.assertEqual(r["status"], "failed")
        self.assertNotIn("scan", r)

    def test_stop_switch(self):
        with patch.dict("os.environ", {"JARVIS_MEETING_MINUTES_CURATE_DISABLE": "1"}):
            self.assertEqual(self.run_sample()["status"], "disabled")

    def test_limit_keeps_newer_first_within_same_score(self):
        state = {"proposals": [{"meeting_id": str(d), "created": f"2030-01-{d:02d}", "score": 3, "title": "架空"}
                               for d in range(10, 15)]}
        shown, counts = trial.pick(state, self.now, 14, 2)
        self.assertEqual([p["meeting_id"] for p in shown], ["14", "13"])
        self.assertEqual(counts["not_shown_by_limit"], 3)

    def test_skipped_meeting_is_not_shown_again(self):
        skips = self.root / "skipped.json"
        trial.dump(skips, {"version": 1, "skipped": {trial.SAMPLE_ID: {"skipped_at": NOW}}})
        r = self.run_sample(skips_path=skips)
        self.assertEqual((r["scan"]["skipped"], r["scan"]["shown"]), (1, 0))
        self.assertEqual(r["meetings"], [])

    def test_broken_skip_record_is_failure_not_empty(self):
        skips = self.root / "skipped.json"
        skips.write_text("{")
        r = self.run_sample(skips_path=skips)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["steps"][-1]["node"], "n03")
        self.assertEqual(r["meetings"], [])

    def test_place_proposal_by_terms(self):
        r = self.run_sample()
        self.assertEqual(r["places_config"], "present")
        self.assertEqual(r["meetings"][0]["place"], {"status": "proposed", "reason": "terms", "key": "sample-loan"})
        notion = next((self.root / "out").glob("*_notion.dryrun.json"))
        place = json.loads(notion.read_text())["place"]
        self.assertEqual(place["choices"][-1]["key"], "inbox")
        md = next((self.root / "out").glob("*_approval.md")).read_text()
        self.assertIn("案: 架空の置き場（融資）", md)

    def test_place_falls_back_to_inbox_and_broken_list_gives_no_proposal(self):
        inbox = {"key": "inbox", "title": "_Inbox", "page_id": "x"}
        places = [{"key": "a", "page_id": "1", "terms": ["融資"]}, {"key": "b", "page_id": "2", "terms": ["融資"]}]
        self.assertEqual(trial.propose_place("融資", places, "present", inbox)["reason"], "tie")
        self.assertEqual(trial.propose_place("修繕", places, "present", inbox)["proposal"]["key"], "inbox")
        self.assertEqual(trial.propose_place("融資", [], "missing", inbox)["reason"], "places_config_missing")
        broken = trial.propose_place("融資", [], "broken", inbox)
        self.assertEqual((broken["status"], broken["proposal"]), ("unconfirmed", None))
        bad = self.root / "places.json"
        bad.write_text('{"places": [{"key": "a"}]}')
        self.assertEqual(trial.load_places(bad), ([], "broken"))
        r = self.run_sample(places_path=bad)
        self.assertEqual(r["meetings"][0]["place"]["status"], "unconfirmed")

    def test_cli_skip_by_number_then_unskip(self):
        sd = self.root / "s"
        trial.dump(sd / "latest.json", {"run_id": "r1", "meetings": [
            {"meeting_id": "m1", "title": "架空1"}, {"meeting_id": "m2", "title": "架空2"}]})
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(trial.main(["skip", "2", "--state-dir", str(sd), "--now", NOW]), 0)
            self.assertEqual(trial.main(["skip", "--id", "m2", "--state-dir", str(sd)]), 0)  # 二重に足さない
            self.assertEqual(trial.main(["skip", "3", "--state-dir", str(sd)]), 2)
        f = sd / trial.SKIP_FILE
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        rec = json.loads(f.read_text())["skipped"]
        self.assertEqual(list(rec), ["m2"])
        self.assertEqual((rec["m2"]["run_id"], rec["m2"]["title"]), ("r1", "架空2"))
        self.assertNotIn("reason", rec["m2"])  # 理由は本人が言った時だけ
        with redirect_stdout(out):
            self.assertEqual(trial.main(["unskip", "--id", "m2", "--state-dir", str(sd)]), 0)
            self.assertEqual(trial.main(["unskip", "--id", "m9", "--state-dir", str(sd)]), 2)
        self.assertEqual(json.loads(f.read_text())["skipped"], {})

    def test_cli_sample_and_status(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(trial.main(["trial", "--sample", "--now", NOW, "--state-dir", str(self.root / "s")]), 0)
            self.assertEqual(trial.main(["status", "--state-dir", str(self.root / "s")]), 0)
        self.assertIn("承認待ち 1 件", out.getvalue())
        self.assertEqual(stat.S_IMODE((self.root / "s" / "runs").stat().st_mode), 0o700)

    def test_sample_reports_duplicate_and_unreadable_place(self):
        skips = self.root / "skipped.json"
        r = self.run_sample(skips_path=skips)
        d = r["meetings"][0]["duplicate"]
        self.assertEqual((d["status"], d["hits"][0]["level"]), ("suspected", "strong"))
        self.assertEqual(r["places_read"]["unreadable"], [{"no": 3, "key": "sample-closed", "reason": "http_404"}])
        text = trial.format_summary(r)
        self.assertIn("既にある恐れ・見送りの候補", text)
        self.assertIn("読めない置き場: 1 か所（3）", text)
        self.assertIn("既にある恐れ", next((self.root / "out").glob("*_approval.md")).read_text())
        self.assertFalse(skips.exists())  # 見送りは指示があるまで記録しない


PLACE = {"key": "a", "page_id": "place-a", "terms": []}
INBOX = {"key": "inbox", "page_id": "inbox-page"}
MEETING = {"meeting_id": "mid-000", "title": "架空の春の勉強と情報の共有会", "created": "2030-01-10T13:58:02.1"}


def child(pid, title, created="2029-01-01T00:00:00.000Z"):
    return {"type": "child_page", "id": pid, "created_time": created, "child_page": {"title": title}}


def para(text):
    return {"type": "paragraph", "id": "b", "paragraph": {"rich_text": [{"plain_text": text}]}}


class FakeNotion:
    def __init__(self, children=None, search=(), fail=()):
        self.children, self.search, self.fail, self.calls = children or {}, list(search), set(fail), []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path))
        if path == "/search":
            if "search" in self.fail:
                raise dup.Unreadable("http_500")
            return {"results": self.search}
        pid = path.split("/")[2]
        if pid in self.fail:
            raise dup.Unreadable("http_404")
        return {"results": self.children.get(pid, [])}


class DuplicateTests(unittest.TestCase):
    def check(self, fake, places=(PLACE,), status="present"):
        index = dup.read_places(fake, list(places), INBOX)
        return dup.find_duplicates(fake, MEETING, index, places_status=status)

    def test_none_only_when_everything_is_readable(self):
        self.assertEqual(self.check(FakeNotion())["status"], "none")
        for fail, gap in (("place-a", "unreadable_places"), ("inbox-page", "unreadable_inbox"),
                          ("search", "search_failed")):
            r = self.check(FakeNotion(fail={fail}))
            self.assertEqual(r["status"], "unconfirmed", fail)
            self.assertIn(gap, r["gaps"])
        self.assertEqual(self.check(FakeNotion(), places=(), status="missing")["status"], "unconfirmed")

    def test_different_title_is_found_by_date_and_genspark_time(self):
        fake = FakeNotion({"place-a": [child("p1", "架空の会 第1回@2030年1月10日")],
                           "p1": [{"type": "quote", "id": "q1", "has_children": True, "quote": {"rich_text": []}}],
                           "q1": [para("録音の長さ 約1時間（Genspark の記録作成時刻は 22:58 JST）")]})
        hit = self.check(fake)["hits"][0]
        self.assertEqual(hit["level"], "strong")
        self.assertIn("Genspark の作成時刻が同じ", hit["reasons"])

    def test_date_only_is_weak_and_only_inside_places(self):
        fake = FakeNotion({"place-a": [child("p1", "別の架空メモ 2030/1/10")]})
        self.assertEqual(self.check(fake)["hits"][0]["level"], "weak")
        outside = {"id": "p2", "properties": {"n": {"type": "title", "title": [{"plain_text": "別の架空メモ 2030-01-10"}]}}}
        self.assertEqual(self.check(FakeNotion(search=[outside]))["status"], "none")

    def test_title_or_meeting_id_found_by_search_even_with_unreadable_place(self):
        page = {"id": "p2", "url": "https://example.invalid/p2", "created_time": "2030-01-11T00:00:00.000Z",
                "properties": {"n": {"type": "title", "title": [{"plain_text": "[SB] 2030-01-10 " + MEETING["title"]}]}}}
        r = self.check(FakeNotion({"p2": [para("meeting_id: mid-000")]}, search=[page], fail={"place-a"}))
        self.assertEqual(r["status"], "suspected")
        self.assertIn("本文に会議ID", r["hits"][0]["reasons"])
        self.assertIn("unreadable_places", r["gaps"])  # 当たりがあっても全部は見ていない

    def test_database_place_is_queried_and_family_pages_ignored(self):
        fake = FakeNotion()
        dup.list_place(fake, {"page_id": "db1", "parent_type": "database"})
        self.assertEqual(fake.calls, [("POST", "/databases/db1/query")])
        fam = FakeNotion({"place-a": [child("p1", "Journal週次 2030-01-10")]})
        self.assertEqual(self.check(fam)["status"], "none")

    def test_reader_refuses_writes_and_keeps_404_distinct(self):
        with patch.object(trial.curate, "_notion_req",
                          side_effect=SystemExit("Notion HTTP 404: {}")) as req:
            read = dup.notion_reader("t")
            for method, path in (("POST", "/pages"), ("PATCH", "/blocks/x/children"), ("DELETE", "/blocks/x")):
                with self.assertRaises(ValueError):
                    read(method, path, {})
            self.assertEqual(req.call_count, 0)
            with self.assertRaisesRegex(dup.Unreadable, "http_404"):
                read("GET", "/blocks/x/children", None)
        with self.assertRaisesRegex(dup.Unreadable, "no_token"):
            dup.notion_reader("")("GET", "/blocks/x/children", None)


if __name__ == "__main__":
    unittest.main()
