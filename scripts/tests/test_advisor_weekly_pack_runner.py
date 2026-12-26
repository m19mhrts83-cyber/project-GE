"""launchd/advisor_weekly_pack_runner.sh のテスト（外へはつながない・outbox にも書かない）。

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
RUNNER = REPO / "launchd" / "advisor_weekly_pack_runner.sh"
INSTALLER = REPO / "launchd" / "install_advisor_weekly_pack_launchd.sh"
# Mac は /bin/zsh、CI（Ubuntu）は apt の zsh
ZSH = shutil.which("zsh") or "/bin/zsh"


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class AdvisorWeeklyPackRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text("GSK_API_KEY=dummy-secret-value\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        self.fake_py.write_text(
            "#!/bin/sh\n"
            f'echo "args=$*" > "{self.log}"\n'
            f'[ -n "$GSK_API_KEY" ] && echo "key=set" >> "{self.log}"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        os.chmod(self.fake_py, 0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ADVISOR_WEEKLY_PACK", "JARVIS_PRIVATE"))}
        env.update({"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "ADVISOR_WEEKLY_PACK_PYTHON": str(self.fake_py)})
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=30)

    def test_no_args_means_apply_like_launchd(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("args="))
        self.assertTrue(lines[0].endswith("scripts/jarvis_advisor_weekly_pack.py --apply"))
        self.assertIn("key=set", lines)  # .env の中身が環境変数として渡る

    def test_args_are_passed_through_without_apply(self):
        p = self._run("--dry-run", "--end", "2026-12-18")
        self.assertEqual(p.returncode, 0, p.stderr)
        first = self.log.read_text(encoding="utf-8").splitlines()[0]
        self.assertTrue(first.endswith("jarvis_advisor_weekly_pack.py --dry-run --end 2026-12-18"))
        self.assertNotIn("--apply", first)

    def test_runner_dry_run_does_not_start_python_nor_print_secret(self):
        p = self._run(ADVISOR_WEEKLY_PACK_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertIn(str(self.fake_py), p.stdout)
        self.assertIn("args:   --apply", p.stdout)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)

    def test_python_can_be_set_in_env_file(self):
        self.env_file.write_text(
            f"GSK_API_KEY=dummy-secret-value\nADVISOR_WEEKLY_PACK_PYTHON={self.fake_py}\n", encoding="utf-8"
        )
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ADVISOR_WEEKLY_PACK", "JARVIS_PRIVATE"))}
        env.update({"JARVIS_PRIVATE_ENV_FILE": str(self.env_file)})
        p = subprocess.run([ZSH, str(RUNNER)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.log.exists())

    def test_missing_env_file_stops(self):
        p = self._run(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("見つからない", p.stderr)
        self.assertFalse(self.log.exists())

    def test_missing_python_stops(self):
        p = self._run(ADVISOR_WEEKLY_PACK_PYTHON=str(self.d / "no_python"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("ADVISOR_WEEKLY_PACK_PYTHON", p.stderr)

    def test_default_python_is_under_home(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ADVISOR_WEEKLY_PACK", "JARVIS_PRIVATE"))}
        env.update({"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "HOME": str(self.d),
                    "ADVISOR_WEEKLY_PACK_RUNNER_DRY_RUN": "1"})
        p = subprocess.run([ZSH, str(RUNNER)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"python: {self.d}/selenium_env/venv/bin/python", p.stdout)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/advisor_weekly_pack_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
