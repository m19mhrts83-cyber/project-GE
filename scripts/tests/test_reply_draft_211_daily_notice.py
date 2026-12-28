"""211 朝便: 架空の共有ストアで Mac/GHA と dry-run を検証。外部送信なし。"""
import contextlib
import io
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_heartbeat as hb
import jarvis_reply_draft_211 as rd
import jarvis_gha_reply_draft_211 as gha


class DailyNoticeTest(unittest.TestCase):
    def setUp(self):
        self.rows = {}
        self.lock = threading.Lock()
        self.calls = []
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(hb, "load_env"))
        stack.enter_context(mock.patch.object(hb, "rest", side_effect=self.rest))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def rest(self, method, path, body=None, **kw):
        with self.lock:
            self.calls.append((method, path, kw))
            if method == "GET":
                key = path.split("key=eq.")[1]
                return [self.rows[key]] if key in self.rows else []
            self.assertEqual(method, "POST")
            self.assertEqual(path, "sync_meta?on_conflict=key")
            self.assertEqual(kw["prefer"], "resolution=ignore-duplicates,return=representation")
            if body["key"] in self.rows:
                return []
            self.rows[body["key"]] = body
            return [body]

    def test_two_machines_share_one_day(self):
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": ""}):
            self.assertEqual(rd._morning_notice(dry_run=False), "send")
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            self.assertEqual(rd._morning_notice(dry_run=False), "duplicate")
        self.assertEqual(len(self.rows), 1)

    def test_concurrent_claim_has_one_winner(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: rd._morning_notice(dry_run=False), range(16)))
        self.assertEqual(results.count("send"), 1)
        self.assertEqual(results.count("duplicate"), 15)

    def test_jst_boundary_and_next_day(self):
        before = datetime(2026, 12, 27, 14, 59, tzinfo=timezone.utc)
        after = datetime(2026, 12, 27, 15, 0, tzinfo=timezone.utc)
        for at in (before, after):
            self.assertEqual(rd._morning_notice(dry_run=False, now=at), "send")
        self.assertTrue(any(k.endswith("2026-12-28") for k in self.rows))
        self.assertEqual(rd._morning_notice(dry_run=False, now=after), "duplicate")

    def test_dry_run_reads_only_and_detects_second(self):
        with mock.patch.object(rd, "_slack") as slack, mock.patch.object(rd, "_record_run") as record:
            self.assertEqual(rd._deliver_morning_report([], 1, 0, 4, dry_run=True), 0)
            self.assertEqual(self.rows, {})
            self.assertEqual(rd._morning_notice(dry_run=False), "send")
            start = len(self.calls)
            self.assertEqual(rd._deliver_morning_report([], 1, 0, 0, dry_run=True), 0)
            self.assertEqual(self.calls[start][0], "GET")
            self.assertEqual(rd._morning_notice(dry_run=True), "duplicate")
            slack.assert_not_called()
            record.assert_not_called()

    def test_unavailable_does_not_post_hub_but_records_and_alerts(self):
        with mock.patch.object(hb, "rest", side_effect=RuntimeError("test")), \
                mock.patch.object(rd, "_slack", return_value=0) as slack, \
                mock.patch.object(rd, "_record_run") as record:
            self.assertEqual(rd._deliver_morning_report([], 1, 0, 4, dry_run=False), 1)
            self.assertEqual(slack.call_args.args[0], "ops")
            record.assert_called_once_with("error", 1, 0, 4, posted_to=None)
            slack.reset_mock()
            record.reset_mock()
            self.assertEqual(rd._deliver_morning_report([], 1, 0, 4, dry_run=True), 1)
            slack.assert_not_called()
            record.assert_not_called()

    def test_slack_failure_keeps_claim_and_alerts(self):
        with mock.patch.object(rd, "_slack", side_effect=[1, 0]) as slack, \
                mock.patch.object(rd, "_record_run") as record:
            self.assertEqual(rd._deliver_morning_report([], 1, 0, 4, dry_run=False), 1)
            self.assertEqual([c.args[0] for c in slack.call_args_list], ["hub", "ops"])
            record.assert_called_once_with("error", 1, 0, 4, posted_to=None)
            self.assertEqual(rd._deliver_morning_report([], 1, 0, 4, dry_run=False), 0)
            self.assertEqual(slack.call_count, 2)

    def test_main_second_run_still_writes_and_enqueues_and_records(self):
        item = {"id": "fake", "folder": "P101_Example", "draft_text": "example"}
        with mock.patch.object(sys, "argv", ["211", "--apply", "--report"]), \
                mock.patch.object(rd, "_load_queue", return_value={"items": [item]}), \
                mock.patch.object(rd, "_pm_candidates", return_value=([item], [], [])), \
                mock.patch.object(rd, "_attach_ledger_refs"), \
                tempfile.TemporaryDirectory() as td, mock.patch.object(rd, "REPO", Path(td)), \
                mock.patch.object(rd, "_apply_one", return_value="/fake/4.draft.txt") as apply, \
                mock.patch.object(rd, "_enqueue_311") as enqueue, \
                mock.patch.object(rd, "_slack", return_value=0) as slack, \
                mock.patch.object(rd, "_record_run") as record:
            self.assertEqual(rd.main(), 0)
            self.assertEqual(rd.main(), 0)
            self.assertEqual(apply.call_count, 2)
            self.assertEqual(enqueue.call_count, 2)
            self.assertEqual(record.call_count, 2)
            slack.assert_called_once()
            self.assertEqual(slack.call_args.args[0], "hub")
            self.assertEqual(record.call_args.kwargs["posted_to"], None)

    def test_empty_run_does_not_claim(self):
        with mock.patch.object(sys, "argv", ["211", "--report"]), \
                mock.patch.object(rd, "_load_queue", return_value={"items": []}), \
                mock.patch.object(rd, "_attach_ledger_refs"), \
                mock.patch.object(rd, "_record_run") as record:
            self.assertEqual(rd.main(), 0)
            self.assertEqual(self.rows, {})
            record.assert_called_once()

    def test_main_dry_run_second_report_is_suppressed_without_writes(self):
        rd._morning_notice(dry_run=False)
        snapshot = dict(self.rows)
        item = {"id": "fake", "folder": "P101_Example", "draft_text": "example"}
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["211", "--apply", "--report", "--dry-run"]), \
                mock.patch.object(rd, "_load_queue", return_value={"items": [item]}), \
                mock.patch.object(rd, "_pm_candidates", return_value=([item], [], [])), \
                mock.patch.object(rd, "_attach_ledger_refs"), \
                mock.patch.object(rd, "_apply_one") as apply, \
                mock.patch.object(rd, "_slack") as slack, \
                mock.patch.object(rd, "_record_run") as record, \
                contextlib.redirect_stdout(out):
            self.assertEqual(rd.main(), 0)
        self.assertIn("dry-run morning notice: duplicate", out.getvalue())
        self.assertEqual(self.rows, snapshot)
        apply.assert_not_called()
        slack.assert_not_called()
        record.assert_not_called()

    def test_duplicate_does_not_suppress_consult(self):
        rd._morning_notice(dry_run=False)
        item = {"id": "fake", "folder": "P101_Example"}
        with mock.patch.object(sys, "argv", ["211", "--report"]), \
                mock.patch.object(rd, "_load_queue", return_value={"items": [item]}), \
                mock.patch.object(rd, "_pm_candidates", return_value=([], [item], [])), \
                mock.patch.object(rd, "_attach_ledger_refs"), \
                mock.patch.object(rd, "_slack", return_value=0) as slack, \
                mock.patch.object(rd, "_record_run"):
            self.assertEqual(rd.main(), 0)
            slack.assert_called_once()
            self.assertEqual(slack.call_args.args[0], "consult")

    def test_gha_uses_same_report_entry_and_propagates_dry_run(self):
        with mock.patch.object(sys, "argv", ["gha", "--dry-run"]), \
                mock.patch.object(gha, "_disabled", return_value=False), \
                mock.patch.object(gha, "_materialize_partners", return_value=Path("/fake")), \
                tempfile.TemporaryDirectory() as td, mock.patch.object(gha, "REPO", Path(td)), \
                mock.patch.object(gha.subprocess, "call", return_value=0) as run:
            self.assertEqual(gha.main(), 0)
            cmd = run.call_args.args[0]
            self.assertTrue(cmd[1].endswith("jarvis_reply_draft_211.py"))
            self.assertIn("--report", cmd)
            self.assertIn("--dry-run", cmd)


if __name__ == "__main__":
    unittest.main()
