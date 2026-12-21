"""317: 架空コメントと一時フォルダで読取・失敗・副作用の境界を確認。"""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_comment_trial_317 as m


class TrialTest(unittest.TestCase):
    def test_classifier_and_agent_filter_reused(self):
        r = m.analyze(m.SAMPLE)
        self.assertEqual((r["read"], r["ignored_agent"], r["human"]), (4, 1, 3))
        self.assertEqual(r["allowlist_candidates"], 2)
        self.assertEqual(r["kinds"], {"要実装": 1, "要判断": 1, "確認のみ": 1})

    def test_get_only(self):
        with patch.object(m.base, "_sb_creds", return_value=("unused", "unused")), \
             patch.object(m.base, "_sb_req", return_value=[]) as request:
            self.assertEqual(m.fetch_notes(), [])
        self.assertEqual(request.call_args.args[0], "GET")
        self.assertIn("processed_at=is.null", request.call_args.args[1])

    def test_missing_credentials_fail(self):
        with patch.object(m.base, "_sb_creds", return_value=None), \
             patch.object(m.base, "_sb_req") as request:
            with self.assertRaises(RuntimeError):
                m.fetch_notes()
            request.assert_not_called()

    def test_invalid_response_fail(self):
        with patch.object(m.base, "_sb_creds", return_value=("unused", "unused")), \
             patch.object(m.base, "_sb_req", return_value={"error": "bad"}):
            with self.assertRaises(ValueError):
                m.fetch_notes()

    def test_malformed_row_fail(self):
        for rows in ([None], [{}], [{"event_data": {"content": []}}]):
            with self.assertRaises(ValueError):
                m.analyze(rows)

    def test_fb_uses_existing_pending_semantics(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fb.json"
            p.write_text(json.dumps({"processed": {
                "a": {"ack_ts": "1"}, "b": {"mark_only": True},
                "c": {"ack_ts": "2", "done_at": "now"},
                "d": {"ack_ts": "3", "kind": "skip_bot"}, "e": {}}}))
            self.assertEqual(m.read_fb(p)["pending"], 2)

    def run_live(self, td, rows=None):
        with patch.object(m.base, "_disabled", return_value=False), \
             patch.object(m, "fetch_notes", return_value=rows or []), \
             patch.object(m, "read_fb", return_value={"status": "cache_only", "pending": 0}):
            return m.run_trial(state_dir=Path(td))

    def test_no_external_actions_or_production_state_mutations(self):
        with tempfile.TemporaryDirectory() as td, contextlib.ExitStack() as stack:
            guards = [stack.enter_context(patch.object(m.base, name, side_effect=AssertionError(name)))
                      for name in ("main", "run_py", "run_phase_b_hook", "push_heartbeat",
                                   "save_state", "post_slack_report", "post_slack_consult")]
            result = self.run_live(td, m.SAMPLE)
            self.assertEqual(result["external_writes"], 0)
            self.assertEqual(result["agent_runs"], 0)
            self.assertTrue(all(result["steps"][f"n{i:02d}"] == "not_run" for i in range(5, 10)))
            for guard in guards:
                guard.assert_not_called()

    def test_failure_is_not_zero_or_secret_leak(self):
        with tempfile.TemporaryDirectory() as td, patch.object(m.base, "_disabled", return_value=False), \
             patch.object(m, "fetch_notes", side_effect=RuntimeError("PRIVATE_DETAIL")), \
             patch.object(m, "read_fb", return_value={"status": "cache_only", "pending": 0}):
            result = m.run_trial(state_dir=Path(td))
            saved = (Path(td) / "latest.json").read_text()
            self.assertEqual(result["status"], "failed")
            self.assertNotIn("read", result["sources"]["todoist"])
            self.assertNotIn("PRIVATE_DETAIL", saved)

    def test_no_raw_content_or_identity_in_log(self):
        rows = [{"id": "PRIVATE_ID", "initiator": {"full_name": "PRIVATE_NAME"},
                 "event_data": {"content": "PRIVATE_COMMENT", "item": {"content": "PRIVATE_TITLE"}}}]
        with tempfile.TemporaryDirectory() as td:
            self.run_live(td, rows)
            self.assertNotIn("PRIVATE_", (Path(td) / "latest.json").read_text())

    def test_sample_cannot_overwrite_live_latest(self):
        with tempfile.TemporaryDirectory() as td, patch.object(m.base, "_disabled", return_value=False):
            p = Path(td) / "latest.json"
            p.write_text("previous")
            m.run_trial(sample=True, state_dir=Path(td))
            self.assertEqual(p.read_text(), "previous")

    def test_stop_does_not_read_or_write(self):
        with tempfile.TemporaryDirectory() as td, patch.object(m.base, "_disabled", return_value=True), \
             patch.object(m, "fetch_notes") as fetch:
            result = m.run_trial(state_dir=Path(td) / "absent")
            self.assertEqual(result["status"], "skipped_disabled")
            fetch.assert_not_called()
            self.assertFalse((Path(td) / "absent").exists())

    def test_limit_is_partial_not_complete_inventory(self):
        with tempfile.TemporaryDirectory() as td:
            result = self.run_live(td, [m.SAMPLE[0]] * m.LIMIT)
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["sources"]["todoist"]["limit_reached"])

    def test_missing_cache_is_partial(self):
        with tempfile.TemporaryDirectory() as td, patch.object(m.base, "_disabled", return_value=False), \
             patch.object(m, "fetch_notes", return_value=[]):
            result = m.run_trial(state_dir=Path(td), fb_path=Path(td) / "missing.json")
            self.assertEqual(result["status"], "partial")
            self.assertNotIn("pending", result["sources"]["slack"])

    def test_cli_rejects_apply(self):
        with patch.object(sys, "argv", ["trial", "trial", "--apply"]), \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as exc:
                m.main()
            self.assertEqual(exc.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
