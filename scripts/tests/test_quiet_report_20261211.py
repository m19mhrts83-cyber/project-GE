"""正常は黙る（2026-12-11 松野さん「報告を減らす枠組み」）。架空の値だけ・Slack には触れない。"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_points_rebate_slack_report as sr  # noqa: E402
import jarvis_quiet_report as quiet_report  # noqa: E402


class QuietTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": tmp.name})
        p.start()
        self.addCleanup(p.stop)

    def rows(self):
        p = quiet_report.path()
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []

    def test_record_keeps_text_out_of_stdout(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(quiet_report.record("t", "架空の本文 12345円"))
        self.assertEqual(self.rows()[0]["text"], "架空の本文 12345円")
        self.assertNotIn("12345", out.getvalue())

    def deliver(self, channel, **kw):
        with mock.patch.object(sr, "_post", return_value=0) as post, contextlib.redirect_stdout(io.StringIO()):
            sr._deliver(channel, "【614】架空", dry_run=False, archive_tag="teiki_checked", kind="teiki",
                        force=kw.get("force", False))
        return post

    def test_normal_report_is_kept_not_posted(self):
        self.deliver("report").assert_not_called()
        self.assertEqual(self.rows()[0]["source"], "614_teiki")

    def test_failure_and_forced_are_posted(self):
        self.deliver("ops").assert_called_once()
        self.deliver("report", force=True).assert_called_once()
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
