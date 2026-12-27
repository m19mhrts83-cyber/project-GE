"""jarvis_westudy_forum_post_kick.py のテスト（合図・子プロセス・ネット・ブラウザなし）。

os.kill と subprocess.call は必ず差し替える。pid は一時フォルダに置き、番号はすべて架空。
"""
from __future__ import annotations

import io
import os
import signal
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_personal_config  # noqa: E402
import jarvis_westudy_forum_post_kick as m  # noqa: E402

PID = 424242


class KickTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.pid_file = self.tmp / "westudy_forum_post_watch.pid"
        self.settings = {"JARVIS_WESTUDY_FORUM_STATE_DIR": str(self.tmp)}
        self.out = io.StringIO()
        # 手元の .env.jarvis_private に左右されないよう、設定の読み元も差し替える
        patches = (
            mock.patch.object(
                jarvis_personal_config, "personal_value", side_effect=lambda k: self.settings.get(k, "")
            ),
            mock.patch.object(m.os, "kill"),
            mock.patch.object(m.subprocess, "call", return_value=0),
            redirect_stdout(self.out),
            redirect_stderr(io.StringIO()),
        )
        started = []
        for p in patches:
            started.append(p.__enter__())
            self.addCleanup(p.__exit__, None, None, None)
        self.kill, self.call = started[1], started[2]

    def _worker_cmd(self):
        self.call.assert_called_once()
        self.assertEqual(self.call.call_args.kwargs, {"cwd": str(m.REPO)})
        return self.call.call_args.args[0]

    # --- 動き ---
    def test_alive_watch_gets_sigusr1_only(self):
        self.pid_file.write_text(f"{PID}\n")
        self.assertEqual(m.main([]), 0)
        self.assertEqual(self.kill.call_args_list, [mock.call(PID, 0), mock.call(PID, signal.SIGUSR1)])
        self.call.assert_not_called()

    def test_dead_watch_runs_worker_and_returns_its_code(self):
        self.pid_file.write_text(str(PID))
        self.kill.side_effect = ProcessLookupError("架空")
        self.call.return_value = 3
        self.assertEqual(m.main([]), 3)
        self.kill.assert_called_once_with(PID, 0)
        self.assertEqual(self._worker_cmd()[1:], [str(m.WORKER), "--i-confirm-post", "--limit", "5"])

    def test_missing_or_bad_pid_never_signals(self):
        for text in (None, "", "0", "abc", "-1"):
            with self.subTest(text=text):
                self.call.reset_mock()
                if text is not None:
                    self.pid_file.write_text(text)
                self.assertEqual(m.main([]), 0)
                self.kill.assert_not_called()
                self._worker_cmd()

    def test_dry_run_neither_signals_nor_posts(self):
        self.pid_file.write_text(str(PID))
        self.assertEqual(m.main(["--dry-run"]), 0)
        self.kill.assert_called_once_with(PID, 0)  # 生存確認だけ
        self.kill.side_effect = ProcessLookupError("架空")
        self.assertEqual(m.main(["--dry-run"]), 0)
        self.assertNotIn(mock.call(PID, signal.SIGUSR1), self.kill.call_args_list)
        self.call.assert_not_called()

    def test_help_and_unknown_args_do_nothing(self):
        for argv, code in ((["--help"], 0), (["--dryrun"], 2)):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as cm:
                m.main(argv)
            self.assertEqual(cm.exception.code, code)
        self.kill.assert_not_called()
        self.call.assert_not_called()

    def test_worker_is_headless(self):
        m.main([])
        self.assertNotIn("--show", self._worker_cmd())

    # --- 設定 ---
    def test_no_home_path_in_code(self):
        self.assertNotIn("/Users/", Path(m.__file__).read_text(encoding="utf-8"))

    def test_pid_path_default_and_relative(self):
        self.settings.clear()
        self.assertEqual(m.pid_path(), m.REPO / ".jarvis_state" / "westudy_forum_post_watch.pid")
        self.settings["JARVIS_WESTUDY_FORUM_STATE_DIR"] = "fake_state"
        self.assertEqual(m.pid_path().parent, m.REPO / "fake_state")

    def test_python_order(self):
        with mock.patch.object(m.Path, "home", return_value=self.tmp):
            self.assertEqual(m.worker_python(), sys.executable)
            default = self.tmp / "selenium_env" / "venv" / "bin" / "python"
            default.parent.mkdir(parents=True)
            for key, path in (
                (None, default),
                ("JARVIS_PYTHON", self.tmp / "py_common"),
                ("JARVIS_WESTUDY_FORUM_PYTHON", self.tmp / "py_forum"),
            ):
                path.write_text("")
                if key:
                    self.settings[key] = str(path)
                with self.subTest(key=key):
                    self.assertEqual(m.worker_python(), str(path))
        self.settings["JARVIS_WESTUDY_FORUM_PYTHON"] = str(self.tmp / "none")
        self.assertEqual(m.worker_python(), sys.executable)

    def test_limit(self):
        for raw, want in (("", 5), ("2", 2), ("abc", 5)):
            with self.subTest(raw=raw):
                self.settings["JARVIS_WESTUDY_FORUM_DRAIN_LIMIT"] = raw
                self.assertEqual(m.drain_limit(), want)

    def test_env_vars_in_value_are_expanded(self):
        self.settings["JARVIS_WESTUDY_FORUM_STATE_DIR"] = "$FAKE_BASE/state"
        with mock.patch.dict(os.environ, {"FAKE_BASE": str(self.tmp)}):
            self.assertEqual(m.pid_path().parent, self.tmp / "state")

    def test_same_pid_path_as_watch(self):
        """watch と pid の場所がずれると二重に worker が動くので、同じ設定で一致を確かめる。"""
        with mock.patch.dict(os.environ, {"JARVIS_WESTUDY_FORUM_STATE_DIR": str(self.tmp)}):
            sys.modules.pop("jarvis_westudy_forum_post_watch", None)
            import jarvis_westudy_forum_post_watch as watch

            self.addCleanup(sys.modules.pop, "jarvis_westudy_forum_post_watch", None)
            self.assertEqual(m.pid_path(), watch.LOCK_PATH)


if __name__ == "__main__":
    unittest.main()
