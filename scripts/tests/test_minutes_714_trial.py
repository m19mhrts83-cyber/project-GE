"""714 議事録整理係の試運転（jarvis_minutes_714_trial.py）。架空データだけ・通信なし。"""
from __future__ import annotations

import io
import json
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_minutes_714_trial as trial  # noqa: E402

NOW = "2030-01-15T10:00:00+09:00"


class TrialTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = datetime.fromisoformat(NOW)
        # 通信・本番書き込みの口はどれも呼ばれないこと
        boom = AssertionError("external call in dry-run")
        for target, name in ((trial.curate, "_notion_req"), (trial.curate.subprocess, "run"),
                             (trial.mt, "enqueue"), (trial.mt, "dispatch"),
                             (trial.curate.voice_fix, "fetch_rows"), (trial, "read_decisions")):
            p = patch.object(target, name, side_effect=boom)
            p.start()
            self.addCleanup(p.stop)

    def run_sample(self, **kw):
        state, prepared, owner = trial.make_sample(self.root / "in", self.now)
        args = {"state_path": state, "prepared_dir": prepared, "owner_config": owner,
                "out": self.root / "out", "run_id": "r", "sample": True, **kw}
        return trial.run_trial(self.now, **args)

    def test_sample_stops_at_approval_and_writes_only_plans(self):
        r = self.run_sample()
        self.assertEqual(r["status"], "ok")
        self.assertEqual((r["scan"]["family"], r["scan"]["old_or_no_date"], r["scan"]["shown"]), (1, 1, 1))
        m = r["meetings"][0]
        self.assertEqual((m["status"], m["queued"], m["held"]), ("waiting_approval", 1, 1))
        files = sorted((self.root / "out").iterdir())
        self.assertEqual(len(files), 3)
        for f in files:
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        notion = next(f for f in files if f.name.endswith("_notion.dryrun.json"))
        self.assertFalse(json.loads(notion.read_text())["written"])

    def test_missing_owner_config_holds_everything(self):
        r = self.run_sample(owner_config=self.root / "none.json")
        self.assertEqual(r["status"], "partial")
        self.assertEqual((r["meetings"][0]["queued"], r["meetings"][0]["held"]), (0, 2))
        self.assertEqual(r["meetings"][0]["held_reasons"], ["policy_not_configured"])

    def test_without_prepared_minutes_waits_for_curation(self):
        r = self.run_sample(prepared_dir=self.root / "empty")
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["meetings"][0]["status"], "waiting_curate")

    def test_broken_state_is_failure_not_zero(self):
        bad = self.root / "bad.json"
        bad.write_text("{")
        r = self.run_sample(state_path=bad)
        self.assertEqual(r["status"], "failed")
        self.assertNotIn("scan", r)

    def test_stop_switch(self):
        with patch.dict("os.environ", {"JARVIS_MEETING_MINUTES_CURATE_DISABLE": "1"}):
            self.assertEqual(self.run_sample()["status"], "disabled")

    def test_limit_keeps_newer_first_within_same_score(self):
        state = {"proposals": [{"meeting_id": str(d), "created": f"2030-01-{d:02d}", "score": 3, "title": "架空"}
                               for d in range(10, 15)]}
        shown, counts = trial.pick(state, self.now, 14, 2)
        self.assertEqual([p["meeting_id"] for p in shown], ["14", "13"])
        self.assertEqual(counts["not_shown_by_limit"], 3)

    def test_cli_sample_and_status(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(trial.main(["trial", "--sample", "--now", NOW, "--state-dir", str(self.root / "s")]), 0)
            self.assertEqual(trial.main(["status", "--state-dir", str(self.root / "s")]), 0)
        self.assertIn("承認待ち 1 件", out.getvalue())


if __name__ == "__main__":
    unittest.main()
