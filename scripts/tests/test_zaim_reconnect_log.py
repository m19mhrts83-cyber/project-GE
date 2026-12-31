#!/usr/bin/env python3
"""jarvis_zaim_reconnect.py: 再接続の結果が、止まっていた口座ごとに行動の記録へ残る（アイテム825）。架空の値だけ。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_zaim_reconnect as rc  # noqa: E402


class ReconnectLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "a.jsonl"
        os.environ["JARVIS_ZAIM_LINK_LOG"] = str(self.log)

    def tearDown(self):
        os.environ.pop("JARVIS_ZAIM_LINK_LOG", None)
        self.tmp.cleanup()

    def lines(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]

    def test_one_line_per_stale_account_without_names(self):
        rows = [{"id": "bank_a", "label": "架空銀行A", "match": "架空銀行A"}, {"label": "架空別口座", "match": "架空別口座"}]
        rc.log_relogin(rows, "otp_required", dry=False)
        got = self.lines()
        self.assertEqual([(e["action"], e["trigger"], e["result"]) for e in got], [("relogin", "request", "otp_required")] * 2)
        self.assertEqual(got[0]["key"], "bank_a")
        self.assertTrue(got[1]["key"].startswith("x_"))
        self.assertNotIn("架空", self.log.read_text(encoding="utf-8"))

    def test_dry_run_writes_nothing(self):
        rc.log_relogin([{"id": "bank_a"}], "pressed", dry=True)
        self.assertFalse(self.log.exists())

    def test_main_logs_after_manual_run(self):
        st = Path(self.tmp.name) / "state.json"
        st.write_text(json.dumps({"stale": [{"id": "bank_a", "label": "架空銀行A", "match": "架空銀行A"}]}), encoding="utf-8")
        with mock.patch.object(rc, "STATE", st), \
            mock.patch.object(rc, "run_capture", return_value=(3, "")), \
            mock.patch.object(rc, "run", return_value=0):
            code = rc.main(["--skip-check"])
        self.assertEqual(code, 3)
        (e,) = self.lines()
        self.assertEqual((e["key"], e["result"]), ("bank_a", "otp_required"))


if __name__ == "__main__":
    unittest.main()
