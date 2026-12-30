"""launchd/bucho_inbox_poll_runner.sh のテスト（外へはつながない・送信も更新もしない）。

偽の Python（受けた引数を書くだけ）・偽の .env・一時のログ置き場で動かす。
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "bucho_inbox_poll_runner.sh"
INSTALLER = REPO / "launchd" / "install_bucho_inbox_poll_launchd.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-secret-value"
ENV_LINES = (
    f"TODOIST_API_TOKEN={SECRET}\n"
    "JARVIS_SUPABASE_URL=https://example.invalid\n"
    f"JARVIS_SUPABASE_SERVICE_ROLE_KEY={SECRET}\n"
)
EXPECTED = [
    "jarvis_bucho_inbox_poll.py --push",
    "jarvis_kurashift_vendor_marks_apply.py --apply",
    "jarvis_kurashift_obsidian_pick_sync.py --apply",
    "jarvis_app_dev_todoist_sync.py --apply",
    "jarvis_todoist_calendar_sync.py --apply",
    "jarvis_todoist_webhook_handle.py",
    "jarvis_watch_todoist_sync.py --apply",
]

sys.path.insert(0, str(REPO / "scripts"))
import jarvis_bucho_bridge_lib as lib  # noqa: E402
import jarvis_bucho_inbox_poll as poll  # noqa: E402


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class BuchoInboxPollRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(ENV_LINES, encoding="utf-8")
        self.called = self.d / "called.log"
        self.logs = self.d / "logs"
        self.fake_py = self.d / "fake_python"
        self.fake_py.write_text(
            "#!/bin/sh\n"
            's="${1##*/}"; shift\n'
            f'echo "$s${{*:+ $*}}" >> "{self.called}"\n'
            f'[ "$TODOIST_API_TOKEN" = "{SECRET}" ] || exit 99\n'
            'case "$s" in "$FAKE_FAIL") exit 3;; esac\n'
            "exit 0\n",
            encoding="utf-8",
        )
        self.fake_py.chmod(0o755)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "BUCHO_", "TODOIST_"))}
        env.update(
            HOME=str(self.d),
            JARVIS_PRIVATE_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON_MAC=str(self.fake_py),
            BUCHO_INBOX_POLL_LOG_DIR=str(self.logs),
            FAKE_FAIL="none",
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def _log(self) -> str:
        files = list(self.logs.glob("inbox_poll_*.log"))
        self.assertEqual(len(files), 1)
        return files[0].read_text(encoding="utf-8")

    def test_no_args_runs_all_steps_in_order(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), EXPECTED)
        self.assertIn("# end exit=0", self._log())
        self.assertNotIn(SECRET, self._log())

    def test_first_step_failure_stops_with_its_code(self):
        p = self._run(FAKE_FAIL="jarvis_bucho_inbox_poll.py")
        self.assertEqual(p.returncode, 3)
        self.assertEqual(self._calls(), EXPECTED[:1])
        self.assertIn("# end exit=3", self._log())

    def test_later_failure_continues(self):
        p = self._run(FAKE_FAIL="jarvis_todoist_calendar_sync.py")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), EXPECTED)
        self.assertIn("jarvis_todoist_calendar_sync.py exit=3 (continue)", self._log())

    def test_default_python_and_log_dir_are_under_home(self):
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON_MAC="", BUCHO_INBOX_POLL_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), EXPECTED)
        self.assertEqual(len(list((self.d / "Library/Logs/jarvis_bucho_bridge").glob("inbox_poll_*.log"))), 1)

    def test_python_can_be_set_in_env_file(self):
        self.env_file.write_text(ENV_LINES + f'JARVIS_PYTHON_MAC="{self.fake_py}"\n', encoding="utf-8")
        self.assertEqual(self._run(JARVIS_PYTHON_MAC="").returncode, 0)
        self.assertEqual(self._calls(), EXPECTED)

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text("BROKEN=abc leaked-fragment\n" + ENV_LINES, encoding="utf-8")
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), EXPECTED)
        self.assertIn("読めない行がある", self._log())
        self.assertNotIn("leaked-fragment", self._log())

    def test_old_logs_are_deleted_by_keep_days(self):
        self.logs.mkdir()
        for name, days in (("inbox_poll_old.log", 20), ("inbox_poll_new.log", 3), ("launchd.err.log", 20)):
            f = self.logs / name
            f.write_text("x", encoding="utf-8")
            t = time.time() - days * 86400
            os.utime(f, (t, t))
        self.assertEqual(self._run().returncode, 0)
        names = {f.name for f in self.logs.iterdir()}
        self.assertNotIn("inbox_poll_old.log", names)
        self.assertLessEqual({"inbox_poll_new.log", "launchd.err.log"}, names)

    def test_check_runs_no_step_and_writes_no_log(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self._calls(), ["jarvis_bucho_inbox_poll.py --check"])
        self.assertFalse(self.logs.exists())
        for step in EXPECTED:
            self.assertIn(f"工程: {step}", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text(f"JARVIS_SUPABASE_URL={SECRET}\n", encoding="utf-8")
        p = self._run("--check", JARVIS_PYTHON_MAC=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  設定 TODOIST_API_TOKEN: 未設定", p.stdout)
        self.assertIn("OK  設定 JARVIS_SUPABASE_URL: あり", p.stdout)
        self.assertIn("NG  Python:", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_unknown_argument_never_runs_production(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self._calls(), [])


class PollCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _check(self) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"JARVIS_GROK_BRIDGE_ROOT": str(self.root)}), mock.patch.object(
            poll, "PY", Path(sys.executable)
        ), mock.patch.object(poll.subprocess, "run", side_effect=AssertionError("呼ばない")), mock.patch.object(
            sys, "argv", ["x", "--check"]
        ), contextlib.redirect_stdout(out):
            return poll.main(), out.getvalue()

    def test_missing_folders_are_reported_not_created(self):
        rc, out = self._check()
        self.assertEqual(rc, 1)
        self.assertIn("inbox_from_grok", out)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_ok_when_folders_exist(self):
        folders = lib.load_bridge_cfg()["folders"]
        for key in ("inbox_from_grok", "archive"):
            (self.root / folders[key]).mkdir(parents=True)
        rc, out = self._check()
        self.assertEqual(rc, 0, out)

    def test_bridge_root_defaults_to_yaml(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("JARVIS_GROK_BRIDGE_ROOT", None)
            self.assertEqual(lib.bridge_root({"local_root": str(self.root)}), self.root)

    def test_missing_root_does_not_print_path(self):
        self.root = self.root / "you@example.com"
        rc, out = self._check()
        self.assertEqual(rc, 1)
        self.assertNotIn("you@example.com", out)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/bucho_inbox_poll_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
