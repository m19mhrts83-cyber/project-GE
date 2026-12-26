"""100室の launchd 3本が定時の見張り（419）へ書く見た件数（架空の値のみ。表にも Slack にも触らない）。"""
import io
import os
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"))

import jarvis_heartbeat as hb  # noqa: E402
import jarvis_partner_night_pipeline as night  # noqa: E402
import jarvis_property_gate_degraded as gate  # noqa: E402
import line_export_inbox_to_yoritoori as inbox  # noqa: E402


class BeatIfScheduledTest(unittest.TestCase):
    def test_writes_only_when_env_job_matches(self):
        with mock.patch.object(hb, "main", return_value=0) as m:
            with mock.patch.dict(os.environ, {hb.ENV_JOB: "launchd:jarvis.line-export-poll"}):
                self.assertFalse(hb.beat_if_scheduled("launchd:jarvis.partner-111-night", "ok", 3))
                self.assertTrue(hb.beat_if_scheduled("launchd:jarvis.line-export-poll", "zero", 0, "x"))
            m.assert_called_once_with(
                ["--job", "launchd:jarvis.line-export-poll", "--result", "zero", "--seen", "0", "--note", "x"])

    def test_no_env_no_write(self):
        env = {k: v for k, v in os.environ.items() if k != hb.ENV_JOB}
        with mock.patch.object(hb, "main") as m, mock.patch.dict(os.environ, env, clear=True):
            self.assertFalse(hb.beat_if_scheduled("launchd:jarvis.property-gate-114", "ok", 1))
        m.assert_not_called()

    def test_failure_is_swallowed(self):
        err = io.StringIO()
        with mock.patch.object(hb, "main", side_effect=RuntimeError("boom")), \
                mock.patch.dict(os.environ, {hb.ENV_JOB: "launchd:jarvis.property-gate-114"}), redirect_stderr(err):
            self.assertFalse(hb.beat_if_scheduled("launchd:jarvis.property-gate-114", "ok", 1))
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1)

    def test_seen_without_network_is_dry(self):
        with mock.patch.dict(os.environ, {hb.ENV_JOB: "launchd:jarvis.partner-111-night"}), \
                mock.patch.object(hb, "write_beat") as w:
            hb.beat_if_scheduled("launchd:jarvis.partner-111-night", "zero", 0, "今夜は試行済み")
        beat = w.call_args[0][0]
        self.assertEqual((beat["result"], beat["seen"], beat["note"]), ("zero", 0, "今夜は試行済み"))


class NightTest(unittest.TestCase):
    def test_counts_are_appended_rows(self):
        self.assertEqual(night.night_beat(line_n=3, export_n=2, fails=[]), ("ok", 5))
        self.assertEqual(night.night_beat(line_n=0, export_n=0, fails=[]), ("zero", 0))
        self.assertEqual(night.night_beat(line_n=1, export_n=0, fails=["line exit=1"]), ("error", 1))

    def test_job_id_matches_watch_list(self):
        self.assertEqual(night.HEARTBEAT_JOB, "launchd:jarvis.partner-111-night")
        self.assertEqual(gate.HEARTBEAT_JOB, "launchd:jarvis.property-gate-114")
        self.assertEqual(inbox.HEARTBEAT_JOB, "launchd:jarvis.line-export-poll")


class GateTest(unittest.TestCase):
    def test_parse_scan_count(self):
        blob = 'lane=B x — y\n📎 log: /tmp/a\nKURASHIFT_RESULT:{"ok": true, "count": 4, "lanes": {}}\n'
        self.assertEqual(gate.parse_scan_count(blob), 4)
        self.assertEqual(gate.parse_scan_count('KURASHIFT_RESULT:{"ok": true, "count": 0}'), 0)

    def test_parse_scan_count_missing_or_broken(self):
        self.assertIsNone(gate.parse_scan_count("Traceback ...\n"))
        self.assertIsNone(gate.parse_scan_count("KURASHIFT_RESULT:{broken"))


class InboxTest(unittest.TestCase):
    def test_heartbeat_args(self):
        s = inbox.InboxRunStats(total=3, imported=2, skipped=1)
        self.assertEqual(inbox.heartbeat_args(s), ("ok", 3, None))
        self.assertEqual(inbox.heartbeat_args(inbox.InboxRunStats()), ("zero", 0, None))
        self.assertEqual(inbox.heartbeat_args(inbox.InboxRunStats(total=2, failed=1)), ("error", 2, "failed 1件"))

    def test_scripts_dir_points_to_repo_scripts(self):
        self.assertTrue((inbox._SCRIPTS_DIR / "jarvis_heartbeat.py").is_file())


if __name__ == "__main__":
    unittest.main()
