"""611 運用口。外への送信・DB書込は全て差し替える。"""
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_resource_611 as r

NOW = r.trial.now_jst("2026-12-29T09:00:00+09:00")


class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        collector = r.trial.run_trial
        self.collect = mock.Mock(side_effect=lambda *a, **k: collector(NOW, {}, sample=True))
        self.writer = mock.Mock(return_value="sent")
        self.poster = mock.Mock(return_value="sent")
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def run_week(self, **kwargs):
        return r.operate(NOW, self.state, collect=self.collect, memo_writer=self.writer,
                         poster=self.poster, **kwargs)

    def test_run_writes_only_memo_and_posts_ops_and_changes(self):
        result = self.run_week()
        self.assertEqual(result["delivery"]["status"], "ok")
        self.assertEqual(result["mode"], "run")
        row = self.writer.call_args.args[0]
        self.assertEqual(row["key"], r.trial.MEMO_KEY)
        self.assertEqual(set(row), {"key", "value", "updated_at"})
        self.assertEqual(json.loads(row["value"])["changes"], [{"id": "901", "proposal": "減"}])
        self.assertEqual([c.args[0] for c in self.poster.call_args_list], ["ops", "consult"])
        self.assertNotIn("試運転", self.poster.call_args_list[0].args[1])
        self.assertNotIn("未送信", self.poster.call_args_list[1].args[1])
        self.assertIn("松野さんの OK の後", self.poster.call_args_list[1].args[1])
        self.assertEqual(next(s for s in result["steps"] if s["step"] == "n07")["delivery"],
                         {"ops": "sent", "consult": "sent"})

    def test_same_week_does_not_repeat_any_exit_and_next_week_runs(self):
        self.run_week()
        self.run_week()
        self.collect.assert_called_once()
        self.writer.assert_called_once()
        self.assertEqual(self.poster.call_count, 2)
        r.operate(NOW + r.trial.timedelta(days=7), self.state, collect=self.collect,
                  memo_writer=self.writer, poster=self.poster)
        self.assertEqual(self.writer.call_count, 2)
        self.assertEqual(self.poster.call_count, 4)

    def test_only_failed_exit_retries_with_frozen_input(self):
        self.writer.side_effect = ["failed", "sent"]
        self.poster.side_effect = ["sent", "failed", "sent"]
        first = self.run_week()
        self.assertEqual(first["delivery"]["status"], "failed")
        second = self.run_week()
        self.assertEqual(second["delivery"]["status"], "ok")
        self.collect.assert_called_once()
        self.assertEqual([c.args[0] for c in self.poster.call_args_list], ["ops", "consult", "consult"])

    def test_unknown_and_interrupted_slack_are_not_resent(self):
        self.poster.return_value = "unknown"
        self.run_week()
        self.run_week()
        self.assertEqual(self.poster.call_count, 2)
        path = next(self.state.glob("delivery-*.json"))
        data = json.loads(path.read_text())
        data["exits"]["ops"] = "sending"
        path.write_text(json.dumps(data))
        self.assertEqual(self.run_week()["delivery"]["status"], "failed")
        self.assertEqual(self.poster.call_count, 2)

    def test_no_changes_only_posts_ops(self):
        result = r.trial.run_trial(NOW, {}, sample=True)
        result["consult_text"] = None
        self.collect.side_effect = lambda *a, **k: copy.deepcopy(result)
        self.run_week()
        self.assertEqual([c.args[0] for c in self.poster.call_args_list], ["ops"])

    def test_partial_is_reportable_not_a_failed_run(self):
        result = r.trial.run_trial(NOW, {}, sample=True)
        result["status"] = "partial"
        self.collect.side_effect = lambda *a, **k: copy.deepcopy(result)
        got = self.run_week()
        self.assertEqual(got["status"], "partial")
        self.assertEqual(got["delivery"]["status"], "ok")
        self.assertEqual(self.poster.call_args_list[0].args[3], "yellow")

    def test_failed_input_and_disabled_do_not_write_or_send(self):
        result = r.trial.run_trial(NOW, {}, sample=True)
        result["status"] = "failed"
        self.collect.side_effect = lambda *a, **k: copy.deepcopy(result)
        self.run_week()
        self.writer.assert_not_called()
        self.poster.assert_not_called()
        self.assertFalse(list(self.state.glob("delivery-*.json")))
        os.environ["JARVIS_RESOURCE_611_DISABLE"] = "1"
        self.collect.side_effect = lambda now, env: r.trial.run_trial(now, env)
        self.assertEqual(self.run_week()["status"], "skipped_disabled")
        self.writer.assert_not_called()

    def test_dry_run_does_not_touch_exits_or_delivery_ledger(self):
        self.assertEqual(self.run_week(dry_run=True)["mode"], "dry-run")
        self.writer.assert_not_called()
        self.poster.assert_not_called()
        self.assertFalse(list(self.state.glob("delivery*")))

    def test_corrupt_ledger_stops_without_send(self):
        (self.state / "delivery-2026-W53.json").write_text("broken")
        with self.assertRaises(RuntimeError):
            self.run_week()
        self.collect.assert_not_called()
        self.poster.assert_not_called()

    def test_cli_dry_run_with_real_collector_sample_is_local(self):
        with mock.patch.object(r, "load_env"), mock.patch.object(r.trial, "run_trial", self.collect), \
             mock.patch.object(r, "write_memo") as db, mock.patch.object(r, "post_slack") as post, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = r.main(["run", "--dry-run", "--state-dir", str(self.state)])
        self.assertEqual(code, 0)
        db.assert_not_called()
        post.assert_not_called()

    def test_memo_request_has_fixed_destination_and_no_extra_columns(self):
        os.environ.update(JARVIS_SUPABASE_URL="https://example.invalid", JARVIS_SUPABASE_SERVICE_ROLE_KEY="secret")
        with mock.patch.object(r.urllib.request, "urlopen") as http:
            http.return_value.__enter__.return_value.status = 201
            row = r.trial.run_trial(NOW, {}, sample=True)["sync_meta_row"]
            self.assertEqual(r.write_memo(row), "sent")
            req = http.call_args.args[0]
            self.assertEqual(req.full_url, "https://example.invalid/rest/v1/sync_meta?on_conflict=key")
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(json.loads(req.data), row)
            self.assertIn("resolution=merge-duplicates", req.headers["Prefer"])
            http.reset_mock()
            self.assertEqual(r.write_memo({**row, "key": "another_key"}), "failed")
            http.assert_not_called()

    def test_http_failure_does_not_print_secret(self):
        os.environ.update(JARVIS_SUPABASE_URL="https://example.invalid", JARVIS_SUPABASE_SERVICE_ROLE_KEY="secret")
        output = io.StringIO()
        with mock.patch.object(r.urllib.request, "urlopen", side_effect=RuntimeError("secret")), redirect_stderr(output):
            self.assertEqual(r.write_memo(r.trial.run_trial(NOW, {}, sample=True)["sync_meta_row"]), "failed")
        self.assertNotIn("secret", output.getvalue())

    def test_slack_requires_exact_channel_and_receipt(self):
        receipt = self.state / "receipt.json"
        with mock.patch.object(r.subprocess, "run") as proc:
            self.assertEqual(r.post_slack("ops", "text", receipt, "green"), "failed")
            proc.assert_not_called()
            os.environ["SLACK_WEBHOOK_AI_TEAM_OPS"] = "secret"
            receipt.write_text(json.dumps({"status": "sent"}))
            self.assertEqual(r.post_slack("ops", "text", receipt, "green"), "sent")
            args = proc.call_args.args[0]
            self.assertIn("611", args)
            self.assertNotIn("secret", args)
            self.assertNotIn("--dry-run", args)
            proc.side_effect = r.subprocess.TimeoutExpired(args, 90)
            self.assertEqual(r.post_slack("ops", "text", receipt, "green"), "unknown")

    def test_load_env_is_silent_and_keeps_existing_values(self):
        env = self.state / "git-repos/.env.jarvis_private"
        env.parent.mkdir()
        env.write_text('export JARVIS_SUPABASE_URL="https://example.invalid"\nSLACK_WEBHOOK_AI_TEAM_OPS=secret\nUNRELATED=unused\n')
        os.environ["JARVIS_SUPABASE_URL"] = "existing"
        with mock.patch.object(r.Path, "home", return_value=self.state), redirect_stdout(io.StringIO()) as out:
            r.load_env()
        self.assertEqual(os.environ["JARVIS_SUPABASE_URL"], "existing")
        self.assertEqual(os.environ["SLACK_WEBHOOK_AI_TEAM_OPS"], "secret")
        self.assertNotIn("UNRELATED", os.environ)
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
