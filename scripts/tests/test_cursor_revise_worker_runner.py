"""launchd/cursor_revise_worker_runner.sh のテスト（外へはつながない・送信も更新もしない）。

偽の Python（受けた引数を書くだけ）・偽の .env・一時の HOME で動かす。Cursor も Supabase も呼ばない。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "cursor_revise_worker_runner.sh"
INSTALLER = REPO / "launchd" / "install_cursor_revise_worker_launchd.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-secret-value"
ENV_LINES = "JARVIS_SUPABASE_URL=https://example.invalid\n" f"JARVIS_SUPABASE_SERVICE_ROLE_KEY={SECRET}\n"
EXPECTED = [
    "jarvis_triage_cursor_revise_worker.py",
    "jarvis_draft_revise_worker.py",
    "jarvis_card_cursor_ask_worker.py",
    "jarvis_ops_fail_local_worker.py",
    "jarvis_openchat_recover_worker.py",
]


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class CursorReviseWorkerRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(ENV_LINES, encoding="utf-8")
        self.called = self.d / "called.log"
        self.logs = self.d / "logs"
        self.fake_py = self.d / "fake_python"
        # -u の次がスクリプト。-c（--check の import 確かめ）は FAKE_IMPORT_RC で返す
        self.fake_py.write_text(
            "#!/bin/sh\n"
            '[ "$1" = "-c" ] && exit "${FAKE_IMPORT_RC:-0}"\n'
            '[ "$1" = "-u" ] && shift\n'
            's="${1##*/}"; shift\n'
            f'echo "$s${{*:+ $*}}" >> "{self.called}"\n'
            f'[ "$JARVIS_SUPABASE_SERVICE_ROLE_KEY" = "{SECRET}" ] || exit 99\n'
            'case "$s" in "$FAKE_FAIL") exit 3;; esac\n'
            "exit 0\n",
            encoding="utf-8",
        )
        self.fake_py.chmod(0o755)
        # Cursor Agent CLI の偽物（--check は有無だけを見る。呼ばれたら印を残す）
        self.agent_dir = self.d / ".local" / "bin"
        self.agent_dir.mkdir(parents=True)
        self.agent_called = self.d / "agent_called"
        agent = self.agent_dir / "agent"
        agent.write_text(f'#!/bin/sh\ntouch "{self.agent_called}"\n', encoding="utf-8")
        agent.chmod(0o755)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "FAKE_"))}
        env.update(
            HOME=str(self.d),
            PATH="/usr/bin:/bin",
            JARVIS_PRIVATE_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON_MAC=str(self.fake_py),
            JARVIS_NIGHT_TRIAGE_LOG_DIR=str(self.logs),
            FAKE_FAIL="none",
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def test_no_args_runs_all_workers_in_order(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), EXPECTED)
        self.assertTrue(self.logs.is_dir())

    def test_failure_continues_and_exits_zero(self):
        p = self._run(FAKE_FAIL="jarvis_draft_revise_worker.py")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), EXPECTED)

    def test_args_are_passed_to_every_worker(self):
        self.assertEqual(self._run("--dry-run").returncode, 0)
        self.assertEqual(self._calls(), [f"{w} --dry-run" for w in EXPECTED])

    def test_defaults_are_under_home(self):
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON_MAC="", JARVIS_NIGHT_TRIAGE_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), EXPECTED)
        self.assertTrue((self.d / "Library" / "Logs" / "jarvis_night_triage").is_dir())

    def test_python_can_be_set_in_env_file(self):
        self.env_file.write_text(ENV_LINES + f'JARVIS_PYTHON_MAC="{self.fake_py}"\n', encoding="utf-8")
        self.assertEqual(self._run(JARVIS_PYTHON_MAC="").returncode, 0)
        self.assertEqual(self._calls(), EXPECTED)

    def test_missing_env_file_stops_before_any_worker(self):
        p = self._run(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("秘密の .env が無い", p.stderr)
        self.assertEqual(self._calls(), [])

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text("BROKEN=abc leaked-fragment\n" + ENV_LINES, encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), EXPECTED)
        self.assertIn("読めない行がある", p.stderr)
        self.assertNotIn("leaked-fragment", p.stdout + p.stderr)

    def test_check_runs_nothing_and_prints_no_secret(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self._calls(), [])
        self.assertFalse(self.agent_called.exists())
        self.assertFalse(self.logs.exists())
        for w in EXPECTED:
            self.assertIn(f"OK  工程: {w}", p.stdout)
        self.assertIn(f"OK  Cursor Agent CLI: {self.agent_dir / 'agent'}", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text(f"JARVIS_SUPABASE_URL={SECRET}\n", encoding="utf-8")
        shutil.rmtree(self.agent_dir)
        p = self._run("--check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: 未設定", p.stdout)
        self.assertIn("OK  設定 JARVIS_SUPABASE_URL: あり", p.stdout)
        self.assertIn("NG  Cursor Agent CLI: 見つからない", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_reports_python_problems(self):
        p = self._run("--check", FAKE_IMPORT_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python に supabase が入っている", p.stdout)
        p = self._run("--check", JARVIS_PYTHON_MAC=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python:", p.stdout)

    def test_check_with_other_args_never_runs_production(self):
        p = self._run("--check", "--dry-run")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self._calls(), [])

    def test_help_runs_nothing(self):
        p = self._run("--help")
        self.assertEqual(p.returncode, 0)
        self.assertIn("使い方:", p.stdout)
        self.assertEqual(self._calls(), [])


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_workers_exist(self):
        for w in EXPECTED:
            self.assertTrue((REPO / "scripts" / w).is_file(), w)

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('"${REPO_DIR}/launchd/cursor_revise_worker_runner.sh"</string>', src)


if __name__ == "__main__":
    unittest.main()
