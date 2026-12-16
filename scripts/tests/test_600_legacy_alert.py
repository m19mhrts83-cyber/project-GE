"""600室の旧い失敗通知の止め／戻し（JARVIS_600_LEGACY_FAIL_ALERT）。架空の値だけ・Slack には触れない。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_600_legacy_alert as la  # noqa: E402
import jarvis_614_ops as ops  # noqa: E402


class LegacyAlertTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JARVIS_614_EMERGENCY_DIR": self.tmp.name}, clear=False)
        self.env.start()
        os.environ.pop("JARVIS_600_LEGACY_FAIL_ALERT_STOP", None)
        os.environ.pop("JARVIS_614_OPS_ACTIVE", None)
        os.environ.pop("JARVIS_614_GLOBAL_STOP", None)
        self.calls = []

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _poster(self, text):
        self.calls.append(text)
        return 0

    def _notify(self, **kw):
        return ops.notify_ops(system="t", stage="n13", cause="架空の原因", next_action="確認",
                              run_id="r1", poster=self._poster, **kw)

    def test_default_still_sends_covered(self):
        self.assertTrue(la.legacy_enabled())
        with mock.patch.object(ops, "global_stop", return_value=False), \
                mock.patch.object(ops, "_pending_state", return_value={}), \
                mock.patch.object(ops, "_append_jsonl", return_value=True):
            r = self._notify(watch_covered=True)
        self.assertEqual(r["status"], "sent")
        self.assertEqual(len(self.calls), 1)

    def test_stop_switch_stops_covered(self):
        with mock.patch.dict(os.environ, {"JARVIS_600_LEGACY_FAIL_ALERT_STOP": "1"}):
            self.assertFalse(la.legacy_enabled())
            r = self._notify(watch_covered=True)
        self.assertEqual(r["status"], "watch_covered")
        self.assertEqual(self.calls, [])

    def test_uncovered_is_never_stopped(self):
        with mock.patch.dict(os.environ, {"JARVIS_600_LEGACY_FAIL_ALERT_STOP": "1"}), \
                mock.patch.object(ops, "global_stop", return_value=False), \
                mock.patch.object(ops, "_pending_state", return_value={}), \
                mock.patch.object(ops, "_append_jsonl", return_value=True):
            r = self._notify()
        self.assertEqual(r["status"], "sent")
        self.assertEqual(len(self.calls), 1)

    def test_card_benefit_covered_stages_match_watch(self):
        import jarvis_600_red_alert_precheck as pre
        import jarvis_card_benefit_monthly as cbm
        self.assertEqual(tuple(cbm._WATCH_COVERED_STAGES), tuple(pre.RELEVANT_STAGES))
        for s in ("display", "slack"):
            self.assertNotIn(s, cbm._WATCH_COVERED_STAGES)


if __name__ == "__main__":
    unittest.main()
