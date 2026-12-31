#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""314/317 の Slack 投稿は判定色（--signal）を呼び出し側で明示する。実送信はしない。"""
from __future__ import annotations

import importlib.util
import sys
import unittest
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wr = _load("jarvis_weekly_review_314")
cd = _load("jarvis_comment_dispatch")


class Test314(unittest.TestCase):
    def test_regular_findings_yellow_none_green(self):
        self.assertEqual(wr.slack_signal({"flags": ["GHA 失敗: sample ×1"]}), "yellow")
        self.assertEqual(wr.slack_signal({"flags": []}), "green")

    def test_audit_failure_and_heavy_findings_stay_red(self):
        for flag in ("収集失敗: gha", "テスト失敗: test_sample.py", "依存不足: sample.yml"):
            self.assertEqual(wr.slack_signal({"flags": [flag]}), "red", flag)
        for facts in ({"fetch_error": "offline"}, {"tests": {"error": "offline"}},
                      {"collection_errors": ["launchd"]}):
            self.assertEqual(wr.slack_signal({"flags": [], **facts}), "red")

    def test_other_agents_red_does_not_mark_audit_failed(self):
        facts = {"flags": ["繰り返しエラー: sample"], "activity": ["・🔴 715: 失敗 2/2 回"]}
        self.assertEqual(wr.slack_signal(facts), "yellow")
        self.assertEqual(wr.slack_signal({**facts, "flags": []}), "green")

    def test_channel_and_short_text(self):
        base = {"flags": [], "commits": {"count": 3}, "activity": ["稼働: 5/5", "・x", "・y"]}
        self.assertEqual(wr.slack_channel(base), "hub")
        self.assertEqual(wr.slack_channel({**base, "flags": ["x"]}), "ops")
        self.assertEqual(wr.slack_channel({**base, "activity": ["🔴 314"]}), "report")
        self.assertLessEqual(len(wr.slack_text_short(base).splitlines()), 4)

    def test_post_uses_audit_signal_even_with_other_agent_red(self):
        from jarvis_slack_webhook_post import ensure_signal, existing_signal
        for flags, launch_error, expected in (([], False, "green"),
                                              (["GHA 失敗: sample ×1"], False, "yellow"),
                                              (["テスト失敗: sample"], False, "red"),
                                              ([], True, "red")):
            with self.subTest(expected=expected, launch_error=launch_error), ExitStack() as stack:
                out = stack.enter_context(tempfile.TemporaryDirectory())
                stack.enter_context(mock.patch.object(wr, "OUT_DIR", Path(out)))
                stack.enter_context(mock.patch.object(wr.sys, "argv", ["weekly", "--post"]))
                stack.enter_context(mock.patch.dict(wr.os.environ, {"JARVIS_WEEKLY_REVIEW_314_DISABLE": "0"}))
                for name, result in {
                    "_run": "", "collect_commits": {"count": 1}, "collect_gha": {},
                    "collect_tests": {}, "collect_workflow_deps": [], "collect_launchd_logs": [],
                    "build_flags": flags.copy(), "activity_lines": ["・🔴 715: 失敗 2/2 回"],
                    "cursor_fetch_flag": None, "stray_journal_flag": None, "render_md": "facts",
                }.items():
                    fn = stack.enter_context(mock.patch.object(wr, name, return_value=result))
                    if name == "collect_launchd_logs" and launch_error:
                        fn.side_effect = RuntimeError("offline")
                post = stack.enter_context(mock.patch.object(wr, "post_slack", return_value=True))
                stack.enter_context(mock.patch("builtins.print"))
                self.assertEqual(wr.main(), 0)
                cmd = post.call_args.args[0]
                level = cmd[cmd.index("--signal") + 1]
                self.assertEqual(level, expected)
                text = cmd[cmd.index("--text") + 1]
                channel = cmd[cmd.index("--channel") + 1]
                self.assertEqual(existing_signal(ensure_signal(text, channel, level)), expected)


class Test317(unittest.TestCase):
    def sig(self, **kw):
        base = dict(path="mac", fb_rc=0, wh_rc=0, notes=[], phase_b=[])
        base.update(kw)
        return cd.report_signal(**base)

    def test_green_when_done_only(self):
        self.assertEqual(self.sig(), "green")
        self.assertEqual(self.sig(phase_b=["local_ok", "cloud_ok:u"]), "green")

    def test_yellow_for_notes_and_failover(self):
        self.assertEqual(self.sig(notes=[{"kind": "要判断"}]), "yellow")
        self.assertEqual(self.sig(path="failover"), "yellow")

    def test_red_for_failure(self):
        for r in ("cloud_limit", "cloud_fail:x", "hook_fail:x", "queued_after_local:y", "hook_rc=1"):
            self.assertEqual(self.sig(phase_b=[r]), "red", r)
        self.assertEqual(self.sig(fb_rc=1), "red")
        self.assertEqual(self.sig(notes=[{"kind": "要判断"}], wh_rc=2), "red")

    def test_green_with_row_id_prefix(self):
        self.assertEqual(self.sig(phase_b=["12:local_ok", "13:cloud_ok:u"]), "green")
        self.assertEqual(self.sig(phase_b=["12:cloud_limit"]), "red")

    def test_channel_by_signal(self):
        with mock.patch.object(cd.subprocess, "run") as run:
            run.return_value.returncode = 0
            for signal, ch in (("green", "hub"), ("yellow", "report"), ("red", "report")):
                cd.post_slack_report("t", dry_run=False, signal=signal)
                cmd = run.call_args[0][0]
                self.assertEqual(cmd[cmd.index("--channel") + 1], ch, signal)

    def test_short_report_within_four_lines(self):
        notes = [
            {"row_id": i, "kind": "要判断", "task_title": f"ダミー{i}", "comment": f"案{i}にする？"}
            for i in range(1, 8)
        ]
        full = cd.build_report(path="mac", fb_rc=0, wh_rc=0, notes=notes, phase_b=[])
        short = cd.short_report(full).splitlines()
        self.assertLessEqual(len(short), 4)
        self.assertIn("未処理 7件", short[0])
        self.assertIn("続きはTodoist", short[-1])

    def test_post_passes_signal_arg(self):
        with mock.patch.object(cd.subprocess, "run") as run:
            run.return_value.returncode = 0
            cd.post_slack_report("t", dry_run=False, signal="yellow")
            cmd = run.call_args[0][0]
            self.assertEqual(cmd[cmd.index("--signal") + 1], "yellow")
            cd.post_slack_report("t", dry_run=False)
            self.assertNotIn("--signal", run.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
