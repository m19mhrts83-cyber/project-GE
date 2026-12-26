"""jarvis_ui_cycle_814_815.py のテスト（子プロセス・ネットワーク・画面なし。値は架空）。

子スクリプト（push・見張り・Slack 投稿）は差し替え、ログと控えは一時フォルダに置く。
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_ui_cycle_814_815 as c  # noqa: E402


def meta(age_h: float) -> dict:
    at = datetime.now(c.JST) - timedelta(hours=age_h)
    return {"last_dashboard_log": {"name": "push_x.log", "mtime": at.isoformat(timespec="seconds")}}


class PythonPathTests(unittest.TestCase):
    def test_no_home_absolute_path_in_code(self):
        src = Path(c.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(src, r"/(?:Users|home)/")

    def test_default_is_unchanged(self):
        self.assertEqual(c.DEFAULT_PY, Path.home() / "selenium_env/venv/bin/python")

    def test_order_setting_default_running(self):
        with tempfile.TemporaryDirectory() as t:
            own, default = Path(t) / "own", Path(t) / "default"
            own.write_text("")
            default.write_text("")
            with mock.patch.object(c, "DEFAULT_PY", default):
                with mock.patch.object(c, "_setting", return_value=str(own)):
                    self.assertEqual(c._py(), str(own))
                with mock.patch.object(c, "_setting", return_value=""):
                    self.assertEqual(c._py(), str(default))
                    default.unlink()
                    self.assertEqual(c._py(), sys.executable)

    def test_setting_reads_env(self):
        with mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": "/x/py"}):
            self.assertEqual(c._setting("JARVIS_PYTHON_MAC"), "/x/py")


class EvaluateTests(unittest.TestCase):
    def test_fresh_is_ok_and_silent(self):
        self.assertEqual(c.evaluate(meta(1), None), ("OK", ""))
        self.assertIsNone(c.build_ops_alert("815", meta(1), None))
        self.assertNotIn("今回 push", c.build_message("815", meta(1), None))

    def test_48h_boundary(self):
        self.assertEqual(c.evaluate(meta(47), None)[0], "OK")
        self.assertIn("48h超", c.evaluate(meta(49), None)[0])

    def test_missing_log_is_not_ok(self):
        self.assertIn("投影ログなし", c.evaluate({}, None)[0])

    def test_push_failure_is_reported(self):
        alert = c.build_ops_alert("815", meta(1), 3)
        self.assertIn("要フォロー（push失敗）", alert)
        self.assertIn("今回 push exit=3", alert)


class FetchTests(unittest.TestCase):
    def test_reads_newest_log_and_survives_broken_state(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            logs = root / "Library/Logs/jarvis_dashboard"
            logs.mkdir(parents=True)
            for name, ts in (("push_new.log", 2_000_000_000), ("push_old.log", 1_000_000_000)):
                (logs / name).write_text("")
                os.utime(logs / name, (ts, ts))
            (root / ".jarvis_state").mkdir()
            (root / ".jarvis_state/dashboard_push_last.json").write_text("{", encoding="utf-8")
            (root / ".jarvis_state/situation_watch_last.json").write_text(json.dumps({"a": 1}), encoding="utf-8")
            with mock.patch.object(c, "REPO", root), mock.patch.object(c.Path, "home", return_value=root):
                out = c.fetch_sync_meta()
        self.assertEqual(out["last_dashboard_log"]["name"], "push_new.log")
        self.assertEqual(out["dashboard_push_last.json"], {"error": "read_fail"})
        self.assertEqual(out["situation_watch_last.json"], {"a": 1})


class RunTests(unittest.TestCase):
    def test_timeout_and_missing_command_return_1(self):
        for err in (subprocess.TimeoutExpired("x", 1), FileNotFoundError("x")):
            with mock.patch.object(c.subprocess, "run", side_effect=err):
                self.assertEqual(c._run(["x"])[0], 1)

    def test_post_uses_configured_python(self):
        with mock.patch.object(c, "_py", return_value="/fake/python"), \
                mock.patch.object(c, "_run", return_value=(0, "ok")) as run, redirect_stdout(io.StringIO()):
            self.assertEqual(c.post_ops("本文"), 0)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[0], "/fake/python")
        self.assertEqual(Path(cmd[1]).name, "jarvis_slack_webhook_post.py")
        self.assertEqual(cmd[cmd.index("--channel") + 1], "ops")
        self.assertEqual(cmd[cmd.index("--agent") + 1], "815")
        self.assertEqual(cmd[cmd.index("--text") + 1], "本文")


class MainTests(unittest.TestCase):
    def call(self, *argv, age_h=1.0, runs=None, env=None):
        """main を動かし、(終了コード, 投稿した文, 残した記録, 動かした子の名前) を返す。"""
        posted, children = [], []

        def fake_run(cmd, **kw):
            name = Path(cmd[1]).name
            children.append(name)
            return (runs or {}).get(name, 0), ""

        clean = {k: v for k, v in os.environ.items() if k != "JARVIS_UI_CYCLE_DISABLE"}
        with tempfile.TemporaryDirectory() as t, \
                mock.patch.dict(os.environ, {**clean, **(env or {})}, clear=True), \
                mock.patch.object(c, "LOG815", Path(t) / "logs"), \
                mock.patch.object(c, "fetch_sync_meta", return_value=meta(age_h)), \
                mock.patch.object(c, "_run", side_effect=fake_run), \
                mock.patch.object(c, "post_ops", side_effect=lambda x: posted.append(x) or 0), \
                redirect_stdout(io.StringIO()):
            rc = c.main(list(argv))
            logs = [p.read_text(encoding="utf-8") for p in Path(t).glob("logs/*_ui_cycle.md")]
        return rc, posted, logs, children

    def test_ok_day_writes_log_but_does_not_post(self):
        rc, posted, logs, children = self.call("--agent", "815", "--post", "--push-rc", "0")
        self.assertEqual((rc, posted, children), (0, [], []))
        self.assertEqual(len(logs), 1)
        self.assertIn("判定: OK", logs[0])

    def test_problem_posts_only_with_post(self):
        self.assertEqual(self.call(age_h=60)[1], [])
        self.assertEqual(self.call("--post", "--dry-run", age_h=60)[1], [])
        posted = self.call("--post", age_h=60)[1]
        self.assertEqual(len(posted), 1)
        self.assertIn("48h超", posted[0])

    def test_force_post_sends_full_text_when_ok(self):
        posted = self.call("--post", "--force-post")[1]
        self.assertEqual(len(posted), 1)
        self.assertIn("判定: OK", posted[0])

    def test_push_rc_is_returned_when_not_posting(self):
        self.assertEqual(self.call("--push-rc", "3")[0], 3)

    def test_push_runs_watch_then_push(self):
        rc, _, logs, children = self.call("--push", runs={"jarvis_dashboard_push.py": 2})
        self.assertEqual(children, ["jarvis_situation_watch.py", "jarvis_dashboard_push.py"])
        self.assertEqual(rc, 2)
        self.assertIn("今回 push: exit=2", logs[0])

    def test_disable_switch_does_nothing(self):
        r = self.call("--push", "--post", age_h=60, env={"JARVIS_UI_CYCLE_DISABLE": "1"})
        self.assertEqual(r, (0, [], [], []))


if __name__ == "__main__":
    unittest.main()
