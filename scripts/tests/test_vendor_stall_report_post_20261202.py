#!/usr/bin/env python3
"""業者開拓 stall の #report 投稿停止（2026-12-02）の単体テスト（ネットワーク不要・架空データ）。

- 既定（環境変数なし／0）では #report への post_slack を呼ばず、状態も更新しない
- JARVIS_VENDOR_STALL_REPORT_POST=1 では従来どおり投稿し、状態を更新する
- 止めても #ops の赤の通知と状態の保存は従来どおり
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402

ENV = "JARVIS_VENDOR_STALL_REPORT_POST"


def fake_lane(lane, **kw):
    return {
        "lane": lane,
        "label": "架空レーン",
        "url": "https://example.com/ui",
        "stall_status": "healthy",
        "q": {"needs_refill": False, "queue_ready": 3, "pending_discovered": 3},
        "ops_needed": lane == "s2",
        "ops_reason": "架空の赤",
        "lst": {},
    }


def make_args():
    return argparse.Namespace(
        apply=True, dry_run=False, lane="s2", evening=True, daily_report=False,
        force_report=True, force_refill=False, skip_sync=True, skip_refill=True,
        ops_alert=True, json=False,
    )


class ReportPostSwitchTest(unittest.TestCase):
    def go(self, env_value):
        state = {"green_signal_until": "2099-01-01"}
        env = {k: v for k, v in os.environ.items() if k != ENV}
        if env_value is not None:
            env[ENV] = env_value
        posts = []

        def fake_post(*, channel, text, dry_run):
            posts.append(channel)
            return {"ok": True}

        saved = []
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(runner, "load_state", return_value=state), \
             mock.patch.object(runner, "save_state", side_effect=lambda s: saved.append(dict(s))), \
             mock.patch.object(runner, "run_lane", side_effect=fake_lane), \
             mock.patch.object(runner, "post_slack", side_effect=fake_post), \
             mock.patch.object(runner, "green_signal_active", return_value=True), \
             mock.patch.object(runner, "should_post_weekly_report", return_value=(True, "")), \
             mock.patch.object(runner, "build_green_signal", return_value="g"), \
             mock.patch.object(runner, "build_support_weekly_report", return_value="w"), \
             mock.patch.object(runner, "build_ops_alert", return_value="o"), \
             mock.patch.object(runner, "fetch_shared_ops_alerts", return_value={}), \
             mock.patch.object(runner, "shared_ops_alert_recent", return_value=False), \
             mock.patch.object(runner, "remember_shared_ops_alert"), \
             mock.patch.object(runner, "bridge_available", return_value=False), \
             mock.patch.object(runner, "S2_LIST", Path(__file__)), \
             redirect_stdout(out):
            runner.run(args=make_args())
        return posts, state, saved, out.getvalue()

    def test_default_no_report_post(self):
        for v in (None, "0"):
            posts, state, saved, out = self.go(v)
            self.assertNotIn("report", posts)
            self.assertIn("#report 投稿は停止中", out)
            self.assertNotIn("last_green_signal_day", state)
            self.assertNotIn("last_weekly_report_at", state)
            # #ops と状態保存は従来どおり
            self.assertIn("ops", posts)
            self.assertEqual(len(saved), 1)

    def test_enabled_posts_report(self):
        posts, state, saved, out = self.go("1")
        self.assertEqual(posts.count("report"), 2)
        self.assertIn("ops", posts)
        self.assertNotIn("停止中", out)
        self.assertIn("last_green_signal_day", state)
        self.assertIn("last_weekly_report_at", state)
        self.assertEqual(len(saved), 1)


if __name__ == "__main__":
    unittest.main()
