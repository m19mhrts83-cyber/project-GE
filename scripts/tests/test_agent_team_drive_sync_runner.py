"""launchd/agent_team_drive_sync_runner.sh のテスト（外へはつながない・本物の Drive に触らない）。

偽の Python（受けた引数と環境変数の有無を書くだけ）と偽の .env で動かす。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "agent_team_drive_sync_runner.sh"
INSTALLER = REPO / "launchd" / "install_agent_team_drive_sync_launchd.sh"
# Mac は /bin/zsh、CI（Ubuntu）は apt の zsh
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("AGENT_TEAM_DRIVE_SYNC", "JARVIS_PRIVATE", "JARVIS_PYTHON", "DUMMY_WEBHOOK")


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class AgentTeamDriveSyncRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text("DUMMY_WEBHOOK_URL=dummy-secret-value\necho leaked-by-source\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        self.fake_py.write_text(
            "#!/bin/sh\n"
            f'echo "args=$*" > "{self.log}"\n'
            f'[ -n "$DUMMY_WEBHOOK_URL" ] && echo "key=set" >> "{self.log}"\n'
            f'echo "cwd=$(pwd)" >> "{self.log}"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        os.chmod(self.fake_py, 0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env.update({"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "AGENT_TEAM_DRIVE_SYNC_PYTHON": str(self.fake_py)})
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=30)

    def _lines(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def test_no_args_like_launchd(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = self._lines()
        self.assertTrue(lines[0].endswith("scripts/jarvis_agent_team_drive_sync.py"), lines[0])
        self.assertIn("key=set", lines)  # .env の中身が環境変数として渡る
        cwd = next(ln[len("cwd="):] for ln in lines if ln.startswith("cwd="))
        self.assertEqual(Path(cwd).resolve(), REPO.resolve())  # リポ直下で動く（従来どおり）
        # .env 読込時の出力はログに出さない（従来どおり）
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)

    def test_args_are_passed_through(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self._lines()[0].endswith("jarvis_agent_team_drive_sync.py --dry-run"))

    def test_runner_dry_run_does_not_start_python_nor_print_secret(self):
        p = self._run(AGENT_TEAM_DRIVE_SYNC_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertIn(str(self.fake_py), p.stdout)
        self.assertIn("読込済み", p.stdout)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)

    def test_missing_env_file_still_runs(self):
        p = self._run(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("key=set", self._lines())

    def test_legacy_jarvis_python_still_works(self):
        env = _base_env()
        env.update({"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "JARVIS_PYTHON": str(self.fake_py)})
        p = subprocess.run([ZSH, str(RUNNER)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.log.exists())

    def test_python_can_be_set_in_env_file(self):
        self.env_file.write_text(f"AGENT_TEAM_DRIVE_SYNC_PYTHON={self.fake_py}\n", encoding="utf-8")
        env = _base_env()
        env.update({"JARVIS_PRIVATE_ENV_FILE": str(self.env_file)})
        p = subprocess.run([ZSH, str(RUNNER)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.log.exists())

    def test_default_python_is_under_home(self):
        env = _base_env()
        env.update({"JARVIS_PRIVATE_ENV_FILE": str(self.d / "nope.env"), "HOME": str(self.d),
                    "AGENT_TEAM_DRIVE_SYNC_RUNNER_DRY_RUN": "1"})
        p = subprocess.run([ZSH, str(RUNNER)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"python: {self.d}/selenium_env/venv/bin/python", p.stdout)
        self.assertIn("無し", p.stdout)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/agent_team_drive_sync_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
