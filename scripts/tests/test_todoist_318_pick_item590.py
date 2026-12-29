#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""318: 古くて期日のある物を1日3件拾う・拾い直しの間隔・済みらしい根拠の優先順（アイテム590）."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_todoist_318_done as dn  # noqa: E402
import jarvis_todoist_318_triage as tr  # noqa: E402
from test_todoist_318_triage import NOW, TODAY, Base, FakeReader, task  # noqa: E402

OLD = (TODAY - timedelta(days=45)).isoformat() + "T00:00:00Z"
CFG = {"old_stale_per_day": 3, "old_days": 30, "old_cooldown_days": 30, "old_nodue_per_day": 3}


def old_task(i, days_over=None, ahead=None, added=OLD, updated=OLD, **kw):
    t = task(i, **kw)
    d = TODAY - timedelta(days=days_over) if days_over is not None else TODAY + timedelta(days=ahead or 9)
    t["due"] = {"date": d.isoformat()}
    t["added_at"], t["updated_at"] = added, updated
    return t


class SettingsTest(unittest.TestCase):
    def test_defaults_and_yaml(self):
        got = tr.load_pick_settings()
        self.assertEqual(got["old_stale_per_day"], 3)
        self.assertEqual(got["old_days"], 30)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.yaml"
            p.write_text("old_stale_per_day: 5\nold_days: bad\n", encoding="utf-8")
            got = tr.load_pick_settings(p)
        self.assertEqual((got["old_stale_per_day"], got["old_days"]), (5, 30))  # 形が違う項目は既定値
        self.assertEqual(tr.load_pick_settings(Path("/nonexistent.yaml"))["old_stale_per_day"], 3)


class PickStaleTest(unittest.TestCase):
    def test_overdue_old_tasks_are_picked_oldest_first_up_to_3(self):
        ts = [old_task(f"s{i}", days_over=40 + i, updated=(TODAY - timedelta(days=40 + i)).isoformat() + "T00:00:00Z") for i in range(6)]
        got = tr.pick_old(ts, "u1", TODAY, {}, {t["id"] for t in ts}, CFG)  # 毎日の候補に入っている物も対象
        self.assertEqual([t["id"] for t, k in got if k == "old_stale"], ["s5", "s4", "s3"])

    def test_cooldown_skips_recently_picked(self):
        ts = [old_task(f"s{i}", days_over=40) for i in range(4)]
        hist = {"s0": {"last_old_pick": (TODAY - timedelta(days=1)).isoformat()}}
        got = [t["id"] for t, _ in tr.pick_old(ts, "u1", TODAY, hist, set(), CFG)]
        self.assertNotIn("s0", got)
        self.assertEqual(len(got), 3)
        hist = {"s0": {"last_old_pick": (TODAY - timedelta(days=31)).isoformat()}}
        self.assertIn("s0", [t["id"] for t, _ in tr.pick_old(ts, "u1", TODAY, hist, set(), CFG)])

    def test_per_day_is_a_setting(self):
        ts = [old_task(f"s{i}") for i in range(6)]
        got = tr.pick_old(ts, "u1", TODAY, {}, set(), {**CFG, "old_stale_per_day": 2, "old_nodue_per_day": 0})
        self.assertEqual(len(got), 2)


class RunTest(Base):
    def test_unchanged_old_task_is_reclassified_then_not_picked_next_day(self):
        ts = [old_task("a", days_over=40, content="古い件 見直し")]
        r1 = self.run_once(FakeReader(ts), slot_cfg_path=self.slot_off())
        r2 = self.run_once(FakeReader(ts), slot_cfg_path=self.slot_off())  # 2回目は「変化なし」になる状態
        e2 = [e for e in r2["tasks"] if e["task_id"] == "a"]
        self.assertTrue(all(e.get("pick") != "old_stale" for e in e2))
        hist = json.loads(self.paths.history.read_text())["tasks"]["a"]
        self.assertEqual(hist["last_old_pick"], TODAY.isoformat())
        self.assertEqual(r1["counts"]["picked_old_stale"], 1)
        self.assertEqual(r2["counts"]["picked_old_stale"], 0)

    def test_unchanged_stale_pick_is_not_skipped(self):
        ts = [old_task("a", ahead=9, content="古い件 見直し")]
        self.run_once(FakeReader(ts), slot_cfg_path=self.slot_off())  # 履歴にスナップショットを作る
        hist = json.loads(self.paths.history.read_text())
        hist["tasks"]["a"].pop("last_old_pick", None)
        hist["tasks"]["a"].pop("last_evaluated", None)
        self.paths.history.write_text(json.dumps(hist), encoding="utf-8")
        run = self.run_once(FakeReader(ts), slot_cfg_path=self.slot_off())
        e = [x for x in run["tasks"] if x["task_id"] == "a"][0]
        self.assertEqual(e.get("pick"), "old_stale")
        self.assertNotEqual(e["status"], "unchanged")
        self.assertEqual(e["changed_fields"], ["old_pick"])


class EvidenceTest(unittest.TestCase):
    def test_orca_and_github_come_before_gmail_and_slack(self):
        text = "請求書 支払い 手続き 完了"
        docs = [
            {"source": "gmail", "url": "g1", "text": "請求書 支払い 送信", "strong_done": True},
            {"source": "slack", "url": "s1", "text": "請求書 支払い 済みました"},
            {"source": "github", "url": "p1", "text": "請求書 支払い 対応", "number": 12, "strong_done": True},
            {"source": "orca", "url": "o1", "title": "請求書 支払い 作業", "text": "請求書 支払い 作業", "strong_done": True},
        ]
        ev = dn.find_evidence("請求書 支払い", docs)
        self.assertEqual([e["source"] for e in ev], ["orca", "github", "slack"])
        self.assertIn("Orca のアイテムが done", ev[0]["relates"])
        self.assertIn("PR #12 がマージ済み", ev[1]["relates"])
        self.assertTrue(all(len(e["relates"]) < 80 for e in ev))
        self.assertIn("→ Orca のアイテムが done", dn.format_done_comment(ev, "r1", "処理ID: ", "【318】"))
        self.assertTrue(text)

    def test_orca_source_reads_only_completed(self):
        def fake(argv):
            if "run-list" in argv:
                return json.dumps({"result": {"runs": [{"id": "run_1"}]}})
            self.assertIn("completed", argv)
            return json.dumps({"result": {"tasks": [
                {"id": "t1", "status": "completed", "title": "請求書 支払い"},
                {"id": "t2", "status": "failed", "title": "別件"},
            ]}})
        docs = dn.OrcaSource(runner=fake).fetch(NOW)
        self.assertEqual([d["url"] for d in docs], ["orca://orchestration/run_1/t1"])
        self.assertTrue(dn.match_doc("請求書 支払い", docs[0]))


if __name__ == "__main__":
    unittest.main()
