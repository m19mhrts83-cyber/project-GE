"""本番シート・DB・承認・メール・Slack・git・DNS は全て置き換えて検証する。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kamiooya_application_runner as runner


class NetworkTests(unittest.TestCase):
    def test_waits_up_to_five_minutes_without_real_sleep(self):
        ticks = [0.0]
        probe = mock.Mock(return_value=False)
        def sleep(seconds):
            ticks[0] += seconds
        self.assertFalse(runner.wait_for_network(probe, clock=lambda: ticks[0], sleep=sleep))
        self.assertEqual(ticks[0], 300)
        self.assertEqual(probe.call_count, 30)

    def test_recovers_within_wait(self):
        ticks = [0.0]
        def sleep(seconds):
            ticks[0] += seconds
        self.assertTrue(runner.wait_for_network(mock.Mock(side_effect=[False, False, True]),
                                              clock=lambda: ticks[0], sleep=sleep))
        self.assertEqual(ticks[0], 20)

    def test_dns_probe_is_bounded_and_checks_all_dependencies(self):
        with mock.patch.object(runner.subprocess, "run", side_effect=subprocess.TimeoutExpired("dns", 7)) as run:
            self.assertFalse(runner.dns_ready(7))
        self.assertEqual(run.call_args.kwargs["timeout"], 7)
        self.assertEqual(tuple(run.call_args.args[0][-3:]), runner.HOSTS)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(mock.patch.stopall)
        mock.patch.dict(os.environ, {}, clear=True).start()
        # 2026-12-29 09:00 JST
        self.time = 1798502400
        self.output = "申込シート: 3 件\nqa_application_entries を反映しました\n自動承認: メール失敗 0 件・承認失敗 0 件"
        self.sync_rc = 0
        self.git_rc = 0
        self.run = mock.Mock(side_effect=self.fake_command)
        self.notify = mock.Mock(return_value={"status": "sent", "ts": "123.456", "channel": "TEST"})
        self.network = mock.Mock(return_value=True)
        self.handoff = mock.Mock()
        self.r = runner.Runner(Path(self.tmp.name), network=self.network, run=self.run,
                               sleep=mock.Mock(), now=lambda: self.time, notify=self.notify,
                               handoff=self.handoff)
        self.r.wt.mkdir(parents=True)
        (self.r.wt / ".git").touch()

    def fake_command(self, args, **kwargs):
        if args[0] == "git":
            return subprocess.CompletedProcess(args, self.git_rc, stdout="abc123\n")
        self.assertEqual(args[1:], ["scripts/kamiooya_application_sync.py"])
        return subprocess.CompletedProcess(args, self.sync_rc, stdout=self.output)

    def state(self):
        return json.loads(self.r.state_path.read_text())

    def seed(self, state):
        self.r.state = state
        self.r.save()

    def test_network_skip_preserves_failure_and_last_success_without_running_any_commands(self):
        before = {"last_success_date": "2026-12-28", "last_success_hour": "2026-12-28T23",
                  "consecutive_failures": 1, "auto_fail_alerted": "2026-12-28"}
        self.seed(before)
        self.network.return_value = False
        self.assertEqual(self.r.execute(force=True), 0)
        state = self.state()
        for key, value in before.items():
            self.assertEqual(state[key], value)
        self.assertEqual(state["network_skips"], 1)
        self.assertIn("NETWORK_SKIP", (self.r.logs / "sync.log").read_text())
        self.run.assert_not_called()
        self.notify.assert_not_called()

    def test_only_notify_after_three_hours_then_once(self):
        self.network.return_value = False
        self.r.execute(force=True)
        self.time += 10799
        self.r.execute(force=True)
        self.notify.assert_not_called()
        self.time += 1
        self.r.execute(force=True)
        self.r.execute(force=True)
        self.assertEqual(self.notify.call_count, 1)
        text = self.notify.call_args.args[0]
        self.assertIn("🟡", text)
        self.assertNotIn("🔴", text)
        self.assertIn("Mac自体の停止とは別", text)
        self.assertEqual(self.state().get("consecutive_failures", 0), 0)

    def test_network_recovery_resets_period_and_replies_to_original_thread(self):
        self.network.return_value = False
        self.r.execute(force=True)
        self.time += 10800
        self.r.execute(force=True)
        self.network.return_value = True
        self.assertEqual(self.r.execute(force=True), 0)
        self.assertEqual(self.notify.call_count, 2)
        self.assertEqual(self.notify.call_args.args[1], "123.456")
        self.assertIn("戻りました", self.notify.call_args.args[0])
        self.assertNotIn("network_unavailable_since", self.state())
        self.assertNotIn("network_alert", self.state())
        self.assertEqual(self.state()["network_skips"], 2)

    def test_real_failure_counts_through_network_skip_then_recovers_once(self):
        self.output, self.sync_rc = "読み取りに失敗", 1
        self.assertEqual(self.r.execute(force=True), 1)
        self.network.return_value = False
        self.r.execute(force=True)
        self.assertEqual(self.state()["consecutive_failures"], 1)
        self.network.return_value = True
        self.assertEqual(self.r.execute(force=True), 1)
        self.assertEqual(self.state()["consecutive_failures"], 2)
        self.assertEqual(self.notify.call_count, 1)
        self.assertIn("🔴", self.notify.call_args.args[0])
        self.output, self.sync_rc = "qa_application_entries を反映しました", 0
        self.r.execute(force=True)
        self.r.execute(force=True)
        self.assertEqual(self.notify.call_count, 2)
        self.assertEqual(self.notify.call_args.args[1], "123.456")
        self.assertEqual(self.state()["consecutive_failures"], 0)

    def test_approval_and_mail_failures_are_real_failures_without_immediate_rerun(self):
        for text in ("自動承認 失敗（on）", "自動承認: メール失敗 1 件・承認失敗 0 件",
                     "自動承認: メール失敗 0 件・承認失敗 2 件"):
            with self.subTest(text=text):
                self.seed({})
                self.run.reset_mock()
                self.output = "qa_application_entries を反映しました\n" + text
                self.assertEqual(self.r.execute(force=True), 1)
                self.assertEqual(self.state()["consecutive_failures"], 1)
                sync_calls = [c for c in self.run.call_args_list if c.args[0][0] != "git"]
                self.assertEqual(len(sync_calls), 1)
                self.assertNotIn("last_success_date", self.state())

    def test_nonzero_exit_with_success_text_is_failure(self):
        self.sync_rc = 1
        self.assertEqual(self.r.execute(force=True), 1)
        self.assertEqual(self.state()["consecutive_failures"], 1)

    def test_git_failure_after_dns_success_still_counts(self):
        self.git_rc = 1
        self.assertEqual(self.r.execute(force=True), 1)
        self.assertEqual(self.state()["consecutive_failures"], 1)
        self.assertTrue(all(c.args[0][0] == "git" for c in self.run.call_args_list))

    def test_normal_success_keeps_hourly_and_daily_duplicate_guards(self):
        self.assertEqual(self.r.execute(), 0)
        self.assertIn("申込シート: 3 件", (self.r.logs / "sync.log").read_text())
        self.network.reset_mock()
        self.r.execute()
        self.network.assert_not_called()
        with mock.patch.dict(os.environ, {"KAMIOOYA_APPLICATION_SYNC_HOURLY_UNTIL": "2026-12-01"}):
            self.time += 3600
            self.r.execute()
        self.network.assert_not_called()

    def test_legacy_red_finds_original_parent_without_new_top_level_message(self):
        self.seed({"consecutive_failures": 2})
        with mock.patch.object(self.r, "find_parent", return_value="100.200") as lookup:
            self.r.execute(force=True)
        self.assertEqual(lookup.call_args.args[0]["head"], runner.SYNC_HEAD)
        self.assertEqual(self.notify.call_args.args[1], "100.200")

    def test_unknown_parent_is_retained_for_next_success_without_wrong_thread(self):
        self.seed({"consecutive_failures": 2})
        with mock.patch.object(self.r, "find_parent", return_value=""):
            self.r.execute(force=True)
        self.notify.assert_not_called()
        self.assertIn("sync_alert", self.state())
        with mock.patch.object(self.r, "find_parent", return_value="100.200"):
            self.r.execute(force=True)
        self.assertEqual(self.notify.call_count, 1)

    def test_unknown_recovery_result_does_not_resend(self):
        self.seed({"sync_alert": {"status": "sent", "ts": "100.200"}})
        self.notify.side_effect = TimeoutError
        self.r.execute(force=True)
        self.r.execute(force=True)
        self.assertEqual(self.notify.call_count, 1)

    def test_failed_notification_is_retried_but_unknown_notification_is_not(self):
        self.notify.return_value = {"status": "failed"}
        self.r.record(False)
        self.r.record(False)
        self.r.record(False)
        self.assertEqual(self.notify.call_count, 2)
        self.notify.return_value = {"status": "unknown"}
        self.r.record(False)
        self.r.record(False)
        self.assertEqual(self.notify.call_count, 3)

    def test_missing_worktree_fetch_failure_does_not_run_importer(self):
        (self.r.wt / ".git").unlink()
        self.git_rc = 1
        self.assertEqual(self.r.execute(force=True), 1)
        self.assertTrue(all(c.args[0][0] == "git" for c in self.run.call_args_list))

    def test_parent_lookup_handles_webhook_fallback_parent_with_existing_replies(self):
        import jarvis_slack_captain as cap
        import kamiooya_qa_release as rel
        message = {"ts": "100.200", "thread_ts": "100.200", "text": "【#ops】\n" + runner.SYNC_HEAD}
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({"ok": True, "messages": [message]}).encode()
        with mock.patch.object(rel, "load_env"), mock.patch.object(cap, "token", return_value="test"), \
                mock.patch.object(cap, "channel_for_webhook", return_value="TEST"), \
                mock.patch.object(cap, "is_jarvis_app", return_value=True), \
                mock.patch("urllib.request.urlopen", return_value=response):
            self.assertEqual(self.r.find_parent({"since": 0, "head": runner.SYNC_HEAD}), "100.200")

    def test_recovery_definite_failure_retries_next_success(self):
        self.seed({"sync_alert": {"status": "sent", "ts": "100.200"}})
        self.notify.return_value = {"status": "failed"}
        self.r.execute(force=True)
        self.notify.return_value = {"status": "sent"}
        self.r.execute(force=True)
        self.assertEqual(self.notify.call_count, 2)
        self.assertNotIn("sync_alert", self.state())

    # ---- 人の確認が要る承認待ちを 002 へ渡す ----

    def pending(self, review=0, switch=0, unpaid=0, none=0, missing=0):
        import kamiooya_application_auto_approve as aa
        counts = {"approve": 0, "review_duplicate": review, "review_approved": 0, "switch_off": switch,
                  "unpaid": unpaid, "none": none, "missing": missing}
        done = {"approved": 0, "mail_failed": 0, "failed": 0, "skipped": 0}
        self.output = "qa_application_entries を反映しました\n" + aa.summary_line("on", sum(counts.values()), 0, counts, done)
        self.time += 3600
        self.assertEqual(self.r.execute(force=True), 0)

    def test_unpaid_only_is_not_handed_over(self):
        self.pending(unpaid=4)
        self.handoff.assert_not_called()

    def test_review_is_handed_over_once_then_on_increase(self):
        self.pending(none=1, unpaid=2)
        self.pending(none=1)
        self.assertEqual(self.handoff.call_count, 1)
        self.assertIn("シートになし 1人", self.handoff.call_args.args[1])
        self.pending(none=1, review=1)
        self.assertEqual(self.handoff.call_count, 2)
        self.pending(none=1)  # 減った時は渡さない
        self.assertEqual(self.handoff.call_count, 2)
        self.pending(none=1, review=1)  # また増えたら渡す
        self.assertEqual(self.handoff.call_count, 3)

    def test_review_left_for_three_days_is_reminded_and_cleared(self):
        self.pending(missing=1)
        self.time += runner.REVIEW_REMIND_SEC
        self.pending(missing=1)
        self.assertEqual(self.handoff.call_count, 2)
        self.pending()
        self.assertNotIn("review_handoff", self.state())

    def test_handoff_failure_retries_next_time_without_failing_the_sync(self):
        self.handoff.side_effect = RuntimeError("見本")
        self.pending(switch=1)
        self.assertNotIn("review_handoff", self.state())
        self.assertEqual(self.state()["consecutive_failures"], 0)
        self.handoff.side_effect = subprocess.TimeoutExpired("orca", 60)
        self.pending(switch=1)
        self.pending(switch=1)  # 結果不明の後は重ねて渡さない
        self.assertEqual(self.handoff.call_count, 2)

    def test_send_to_bot_goes_to_002_inside_orca_only(self):
        import jarvis_mail_action_dio as dio
        with mock.patch.object(dio, "find_orca", return_value="/fake/orca"), \
                mock.patch.object(dio.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            self.r.send_to_bot("件名", "本文")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:4], ["/fake/orca", "orchestration", "send", "--to"])
        self.assertTrue(cmd[4].startswith("bot:002"))
        self.assertEqual(cmd[cmd.index("--from") + 1], runner.REVIEW_SENDER)


if __name__ == "__main__":
    unittest.main()
