#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""812 残り棚棚卸し係の試運転のテスト（ネットに出ない）。"""
from __future__ import annotations

import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_shelf_inventory_812 as t  # noqa: E402

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=timezone(timedelta(hours=9)))


def run(todoist=None, cfg=None, shelf=t.SAMPLE_SHELF, env=None, **kw):
    return t.run_trial(todoist or t.SampleTodoist(NOW), cfg or t.SAMPLE_CFG, shelf, NOW, env or {}, **kw)


class Broken:
    def tasks(self, project_id, owner):
        return None


class TrialTest(unittest.TestCase):
    def test_counts(self):
        r, report = run()
        s = r["summary"]
        self.assertEqual(r["status"], "ok")
        self.assertEqual((s["open"], s["stale"], s["close_check"], s["follow_up"], s["shelf"]), (3, 2, 1, 1, 1))
        self.assertEqual(s["priority"], {"高": 1, "中": 2})
        self.assertIn("見本のタスク3", report)

    def test_titles_stay_out_of_record_and_summary(self):
        r, _ = run()
        self.assertNotIn("見本の", str(r))
        self.assertNotIn("見本の", t.format_summary(r))

    def test_never_updates_or_posts(self):
        r, _ = run()
        states = {s["step"]: s["state"] for s in r["steps"]}
        self.assertEqual((states["n05"], states["n06"], states["n08"]), ("not_run",) * 3)

    def test_unreadable_is_partial_and_no_diff(self):
        prev = {"run_id": "812-prev", "open_ids": ["x1"], "stale_ids": []}
        r, report = run(Broken(), previous=prev)
        self.assertEqual(r["status"], "partial")
        self.assertIsNone(r["summary"]["diff"])
        self.assertIn("読めなかった物", report)
        self.assertEqual(run(Broken(), shelf=None)[0]["status"], "failed")

    def test_diff(self):
        r, _ = run(previous={"run_id": "812-prev", "open_ids": ["x1", "gone"], "stale_ids": ["x2"]})
        self.assertEqual(r["summary"]["diff"], {"since": "812-prev", "gone": 1, "added": 2, "new_stale": 1})

    def test_shelf_skips_done(self):
        text = ("# a\n\n### L-01 x\n- 状態: done\n\n### L-02 y\n- 状態: owner-confirm（2026-09-21）\n\n## 棚\n"
                "\n### L-03 z\n- 状態: parked（あと）\n")
        self.assertEqual([i["status"] for i in t.parse_shelf(text)], ["owner-confirm", "parked"])
        self.assertIsNone(t.parse_shelf("見出しだけ"))

    def test_owner_token_follows_lane(self):
        cfg = {"inbox": {"project_id": "a"}, "projects": {"b": {"project_id": "b"}},
               "lanes": {"b": {"project_id": "b", "use_owner_token": True}}}
        self.assertEqual([p["owner"] for p in t.project_list(cfg)], [False, True])

    def test_client_is_get_only_and_needs_token(self):
        self.assertIsNone(t.Todoist({}, "https://example.invalid").tasks("p", True))
        seen = []

        def fake(req, timeout):
            seen.append(req.get_method())
            raise OSError

        with mock.patch("urllib.request.urlopen", fake):
            self.assertIsNone(t.Todoist({"TODOIST_API_TOKEN": "dummy"}, "https://example.invalid").tasks("p", False))
        self.assertEqual(seen, ["GET"])

    def test_disabled(self):
        r, report = run(env={"JARVIS_SHELF_TRIAL_812_DISABLE": "1"})
        self.assertEqual((r["status"], report), ("skipped_disabled", ""))

    def test_save_private_and_previous(self):
        r, report = run()
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            t.save_run(r, report, state)
            md = state / "reports" / f"{r['run_id']}.md"
            self.assertEqual(stat.S_IMODE(md.stat().st_mode), 0o600)
            self.assertEqual(t.read_previous(state)["run_id"], r["run_id"])
            sample, rep = run(sample=True)
            t.save_run(sample, rep, state)
            self.assertEqual(t.read_previous(state)["run_id"], r["run_id"])


if __name__ == "__main__":
    unittest.main()
