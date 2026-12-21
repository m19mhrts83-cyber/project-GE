#!/usr/bin/env python3
"""113 停滞案件の見回り（試運転・dry-run）の単体テスト。架空データ・一時フォルダのみ。ネットワーク不要。"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_deal_stall_113 as m  # noqa: E402

TODAY = dt.date(2026, 12, 21)


def deal(did="x1", status="offer", updated="2026-12-20T09:00:00+09:00", **sj):
    return {"id": did, "status": status, "updated_at": updated, "summary_json": sj, "_events": [], "_comms": []}


class AnalyzeTest(unittest.TestCase):
    def test_fresh_deal_not_stalled(self):
        r = m.analyze([deal()], TODAY)
        self.assertEqual((r["targets"], r["stalled"]), (1, 0))

    def test_14_days_is_stalled_low(self):
        r = m.analyze([deal(updated="2026-12-07T09:00:00+09:00")], TODAY)
        self.assertEqual(r["stalled"], 1)
        self.assertEqual(r["by_priority"], {"high": 0, "mid": 0, "low": 1})

    def test_priority_bands(self):
        self.assertEqual(m.priority_for(30, False, False), "high")
        self.assertEqual(m.priority_for(21, False, False), "mid")
        self.assertEqual(m.priority_for(14, False, False), "low")
        self.assertEqual(m.priority_for(14, False, True), "mid")

    def test_event_or_comm_resets_idle(self):
        d = deal(updated="2026-10-01T09:00:00+09:00")
        d["_comms"] = ["2026-12-19T09:00:00+09:00"]
        self.assertEqual(m.analyze([d], TODAY)["stalled"], 0)

    def test_due_check_date_counts(self):
        d = deal(status="info", updated="2026-12-20T09:00:00+09:00", pursue=True,
                 slack_deal_active={"ts": "1.1", "state": "active", "next_check_at": "2026-12-20"})
        r = m.analyze([d], TODAY)
        self.assertEqual((r["stalled"], r["due"]), (1, 1))

    def test_viewing_date_passed(self):
        d = deal(status="viewing", viewing={"step": "scheduled", "date": "2026-12-10"})
        r = m.analyze([d], TODAY)
        self.assertEqual((r["stalled"], r["viewing_overdue"]), (1, 1))
        d2 = deal(status="viewing", viewing={"step": "done", "date": "2026-12-10"})
        self.assertEqual(m.analyze([d2], TODAY)["viewing_overdue"], 0)

    def test_auto_candidate_and_passed_excluded(self):
        ds = [deal("a", "viewing", viewing={"step": "candidate"}), deal("b", "passed"), deal("c", "purchased")]
        r = m.analyze(ds, TODAY)
        self.assertEqual((r["targets"], r["not_target"]), (0, 3))

    def test_no_date_is_counted_not_hidden(self):
        d = deal(updated=None)
        r = m.analyze([d], TODAY)
        self.assertEqual((r["targets"], r["no_date"], r["stalled"]), (1, 1, 0))

    def test_items_have_no_names_or_ids(self):
        d = deal("real-id-123", updated="2026-10-01T09:00:00+09:00")
        d["title"] = "架空タイトル"
        d["price_man"] = 999
        r = m.analyze([d], TODAY)
        dumped = json.dumps(r, ensure_ascii=False)
        for bad in ("real-id-123", "架空タイトル", "999"):
            self.assertNotIn(bad, dumped)


class TrialTest(unittest.TestCase):
    def test_sample_run_and_log(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td)
            res = m.run_trial(sample=True, state_dir=st, today=TODAY, env={})
            m.save_run(res, st)
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["summary"]["targets"], 4)
            self.assertEqual(res["summary"]["stalled"], 3)
            self.assertTrue((st / "daily_log.jsonl").is_file())
            self.assertFalse((st / "latest.json").exists(), "見本は latest.json を上書きしない")
            for n in ("n06", "n07"):
                self.assertEqual(next(s for s in res["steps"] if s["step"] == n)["state"], "not_run")

    def test_real_run_writes_latest(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td)
            res = m.run_trial(sample=False, state_dir=st, today=TODAY, env={}, deals_override=[deal()])
            m.save_run(res, st)
            self.assertTrue((st / "latest.json").is_file())

    def test_disabled_switch(self):
        res = m.run_trial(sample=True, state_dir=Path("/nonexistent"), today=TODAY,
                          env={"JARVIS_DEAL_STALL_113_DISABLE": "1"})
        self.assertEqual(res["status"], "skipped_disabled")

    def test_read_failure_is_failed_not_zero(self):
        with mock.patch.object(m, "fetch_live", return_value=([], "接続情報なし:x", 0)):
            res = m.run_trial(sample=False, state_dir=Path("/nonexistent"), today=TODAY, env={})
        self.assertEqual(res["status"], "failed")
        self.assertIsNone(res["summary"]["stalled"])
        self.assertIn("停滞 0 件ではない", m.format_summary(res))

    def test_no_write_functions_touched(self):
        """試運転は書き込み系（save_state・Slack）を呼ばない。"""
        with mock.patch.object(m.base, "save_state") as ss, mock.patch.object(m.base, "Slack") as sl:
            m.run_trial(sample=True, state_dir=Path("/nonexistent"), today=TODAY, env={})
        ss.assert_not_called()
        sl.assert_not_called()

    def test_no_apply_flag(self):
        with self.assertRaises(SystemExit):
            m.main(["trial", "--apply"])

    def test_summary_format(self):
        res = m.run_trial(sample=True, state_dir=Path("/nonexistent"), today=TODAY, env={})
        text = m.format_summary(res)
        self.assertTrue(text.startswith("【113 物件買進め確認係"))
        self.assertIn("停滞 3件", text)


if __name__ == "__main__":
    unittest.main()
