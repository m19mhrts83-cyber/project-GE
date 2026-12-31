"""launchd/comm_hub_backup_runner.sh と、本体の --check・--dry-run のテスト。

台帳・Slack には触れない。偽の Python（受けた引数を書くだけ）・偽の .env・一時フォルダで動かす。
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
RUNNER = REPO / "launchd" / "comm_hub_backup_runner.sh"
INSTALLER = REPO / "launchd" / "install_comm_hub_backup_launchd.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-secret-value"

sys.path.insert(0, str(REPO / "scripts"))
import jarvis_comm_hub_backup as bk  # noqa: E402


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(f"DUMMY_TOKEN={SECRET}\n", encoding="utf-8")
        self.called = self.d / "called.log"
        self.logs = self.d / "logs"
        self.fake_py = self.d / "fake_python"
        self.fake_py.write_text(
            "#!/bin/sh\n"
            f'echo "$*" >> "{self.called}"\n'
            f'[ "$DUMMY_TOKEN" = "{SECRET}" ] || exit 99\n'
            "echo fake-output\n"
            'exit "${FAKE_RC:-0}"\n',
            encoding="utf-8",
        )
        self.fake_py.chmod(0o755)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "SLACK_"))}
        env.update(
            HOME=str(self.d),
            JARVIS_PRIVATE_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON_MAC=str(self.fake_py),
            JARVIS_COMM_HUB_BACKUP_LOG_DIR=str(self.logs),
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        if not self.called.exists():
            return []
        return [s.replace(f"{REPO}/scripts/", "") for s in self.called.read_text(encoding="utf-8").splitlines()]

    def _log(self, d: Path | None = None) -> str:
        files = list((d or self.logs).glob("backup_*.log"))
        self.assertEqual(len(files), 1)
        return files[0].read_text(encoding="utf-8")

    def test_no_args_runs_backup_and_logs(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), ["jarvis_comm_hub_backup.py"])
        log = self._log()
        self.assertTrue(log.startswith("# start "))
        self.assertTrue(log.endswith("# end exit=0\n"))
        self.assertNotIn(SECRET, log)

    def test_failure_code_is_passed_through(self):
        self.assertEqual(self._run(FAKE_RC="3").returncode, 3)
        self.assertTrue(self._log().endswith("# end exit=3\n"))

    def test_missing_python_fails_and_is_logged(self):
        self.assertNotEqual(self._run(JARVIS_PYTHON_MAC=str(self.d / "nope")).returncode, 0)
        self.assertNotIn("exit=0", self._log())

    def test_defaults_are_under_home(self):
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        (self.d / "git-repos").mkdir()
        shutil.copy2(self.env_file, self.d / "git-repos" / ".env.jarvis_private")
        p = self._run(JARVIS_PRIVATE_ENV_FILE="", JARVIS_PYTHON_MAC="", JARVIS_COMM_HUB_BACKUP_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._calls()), 1)
        self.assertIn("# end exit=0", self._log(self.d / "Library/Logs/jarvis_comm_hub_backup"))

    def test_settings_can_come_from_env_file(self):
        with self.env_file.open("a", encoding="utf-8") as f:
            f.write(f'JARVIS_PYTHON_MAC="{self.fake_py}"\nJARVIS_COMM_HUB_BACKUP_LOG_DIR="{self.logs}"\n')
        self.assertEqual(self._run(JARVIS_PYTHON_MAC="", JARVIS_COMM_HUB_BACKUP_LOG_DIR="").returncode, 0)
        self.assertIn("# end exit=0", self._log())

    def test_missing_env_file_stops_before_running(self):
        for args in ((), ("--check",), ("--dry-run",)):
            p = self._run(*args, JARVIS_PRIVATE_ENV_FILE=str(self.d / "none.env"))
            self.assertEqual(p.returncode, 2)
            self.assertIn("見つからない", p.stderr)
        self.assertEqual(self._calls(), [])

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text(f"BROKEN=abc leaked-fragment\nDUMMY_TOKEN={SECRET}\n", encoding="utf-8")
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertIn("読めない行がある", self._log())
        self.assertNotIn("leaked-fragment", self._log())
        p = self._run("--check")
        self.assertEqual(p.returncode, 1)
        self.assertNotIn("leaked-fragment", p.stdout + p.stderr)

    def test_old_logs_are_removed_but_others_kept(self):
        self.logs.mkdir()
        old, recent, other = (self.logs / n for n in ("backup_old.log", "backup_recent.log", "launchd.err.log"))
        for f in (old, recent, other):
            f.write_text("x", encoding="utf-8")
        past = time.time() - 40 * 86400
        os.utime(old, (past, past))
        os.utime(other, (past, past))
        self.assertEqual(self._run().returncode, 0)
        self.assertEqual((old.exists(), recent.exists(), other.exists()), (False, True, True))

    def test_check_and_dry_run_write_no_log(self):
        for arg in ("--check", "--dry-run"):
            p = self._run(arg)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("fake-output", p.stdout)
            self.assertNotIn(SECRET, p.stdout + p.stderr)
            self.assertEqual(self._run(arg, FAKE_RC="1").returncode, 1)
        self.assertEqual(
            self._calls(), ["jarvis_comm_hub_backup.py --check"] * 2 + ["jarvis_comm_hub_backup.py --dry-run"] * 2
        )
        self.assertFalse(self.logs.exists())

    def test_check_reports_missing_python(self):
        p = self._run("--check", JARVIS_PYTHON_MAC=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG Python", p.stdout)

    def test_unknown_arguments_never_run_production(self):
        for args in (("--chekc",), ("--dry-run", "--apply")):
            self.assertEqual(self._run(*args).returncode, 2)
        self.assertEqual(self._calls(), [])


class BackupModeTests(unittest.TestCase):
    def _main(self, arg: str, env: dict[str, str]) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
            bk.importlib.util, "find_spec", return_value=object()
        ), contextlib.redirect_stdout(out):
            rc = bk.main([arg])
        return rc, out.getvalue()

    def test_check_does_not_connect_nor_show_values(self):
        with mock.patch.object(bk.hub, "client", side_effect=AssertionError("つながない")):
            rc, out = self._main("--check", {k: SECRET for k in bk.REQUIRED_ENV})
            self.assertEqual(rc, 0, out)
            self.assertNotIn(SECRET, out)
            rc, out = self._main("--check", {k: SECRET for k in bk.REQUIRED_ENV[1:]})
            self.assertEqual(rc, 1)
            self.assertIn(f"NG 設定 {bk.REQUIRED_ENV[0]}", out)

    def test_dry_run_writes_and_posts_nothing(self):
        boom = AssertionError("書かない・出さない")
        with mock.patch.object(bk.hub, "client", return_value=object()), mock.patch.object(
            bk.hub, "read_heartbeat", return_value=None
        ), mock.patch.object(bk.hub, "ingest_intake", side_effect=boom), mock.patch.object(
            bk.hub, "link_pending", side_effect=boom
        ), mock.patch.object(bk.hub, "write_heartbeat", side_effect=boom), mock.patch.object(
            bk.hub, "post_slack", side_effect=boom
        ):
            rc, out = self._main("--dry-run", {})
        self.assertEqual(rc, 0)
        self.assertIn("link_pending", out)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/comm_hub_backup_runner.sh"', src)
        self.assertIn("<array><string>${RUNNER}</string></array>", src)


if __name__ == "__main__":
    unittest.main()
