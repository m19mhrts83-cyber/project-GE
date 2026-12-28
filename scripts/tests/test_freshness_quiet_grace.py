"""Quiet streams receive bounded grace only with a recent heartbeat."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_freshness_watch as fw


class QuietGraceTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, tzinfo=timezone.utc)
        config = fw.yaml.safe_load(fw.CONFIG.read_text(encoding="utf-8"))
        self.product = next(p for p in config["products"] if p["id"] == "openchat_main")

    def evaluate(self, append_age, heartbeat_age, *, heartbeat_value=None, grace=True):
        def timestamp(age):
            return (self.now - timedelta(hours=age)).isoformat() if age is not None else None
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "status.json"
            path.write_text(json.dumps({"last_append_at": timestamp(append_age), "heartbeat_at": heartbeat_value or timestamp(heartbeat_age)}), encoding="utf-8")
            product = {**self.product, "file": str(path)}
            if not grace:
                product.pop("quiet_grace")
            return fw.evaluate({"products": [product]}, self.now)[0]

    def test_quiet_stream_and_boundary_with_live_heartbeat(self):
        for age in (12, 24, 24.3, 33, 48):
            with self.subTest(age=age):
                row = self.evaluate(age, 0.01)
                self.assertEqual(row["status"], "ok")
                self.assertEqual(row["effective_max_age_h"], 48)
        self.assertEqual(self.evaluate(48.001, 0.01)["status"], "stale")

    def test_stopped_heartbeat_retains_original_limit(self):
        for heartbeat_age in (24.001, 33, None, -0.01):
            with self.subTest(heartbeat_age=heartbeat_age):
                row = self.evaluate(24.3, heartbeat_age)
                self.assertEqual(row["status"], "stale")
                self.assertEqual(row["effective_max_age_h"], 24)
        self.assertEqual(self.evaluate(24, 33)["status"], "ok")
        self.assertEqual(self.evaluate(33, 24)["status"], "ok")

    def test_invalid_or_missing_heartbeat_cannot_grant_grace(self):
        self.assertEqual(self.evaluate(33, None, heartbeat_value="invalid")["status"], "stale")
        self.assertEqual(self.evaluate(None, 0.01)["status"], "unknown")

    def test_heartbeat_read_failure_does_not_hide_stale_content(self):
        def getter(product):
            if product["path"] == "heartbeat_at":
                raise OSError("SECRET_SENTINEL")
            return self.now - timedelta(hours=33), ""
        row = fw.evaluate({"products": [self.product]}, self.now, getter)[0]
        self.assertEqual(row["status"], "stale")
        self.assertNotIn("SECRET_SENTINEL", fw.build_message([row], []))

    def test_opt_in_only_and_transition_notifications(self):
        self.assertEqual(self.evaluate(33, 0.01, grace=False)["status"], "stale")
        quiet, stopped = self.evaluate(33, 0.01), self.evaluate(33, 25)
        self.assertEqual(fw.diff_state([quiet], set()), ([], []))
        self.assertEqual(fw.diff_state([stopped], set()), ([stopped], []))
        self.assertEqual(fw.diff_state([stopped], {stopped["id"]}), ([], []))
        self.assertEqual(fw.diff_state([quiet], {quiet["id"]}), ([], [quiet]))

    def test_alert_reports_effective_limit(self):
        self.assertIn("上限 48h", fw.build_message([self.evaluate(49, 0.01)], []))
        self.assertIn("上限 24h", fw.build_message([self.evaluate(33, 25)], []))

    def test_dry_run_neither_posts_nor_writes_state(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.json"
            row = self.evaluate(33, 0.01)
            with mock.patch.object(fw, "STATE", state), mock.patch.object(fw, "evaluate", return_value=[row]), mock.patch.object(fw.subprocess, "run") as run, mock.patch.object(sys, "argv", ["watch", "--dry-run"]), mock.patch.dict(fw.os.environ, {"JARVIS_FRESHNESS_WATCH_DISABLE": "0"}), mock.patch.object(fw, "personal_value", side_effect=lambda name: "test-account"):
                self.assertEqual(fw.main(), 0)
            run.assert_not_called()
            self.assertFalse(state.exists())


if __name__ == "__main__":
    unittest.main()
