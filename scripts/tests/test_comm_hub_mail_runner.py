"""launchd/comm_hub_mail_runner.sh のテスト（外へはつながない・本物の台帳や Gmail に触らない）。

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
RUNNER = REPO / "launchd" / "comm_hub_mail_runner.sh"
INSTALLER = REPO / "scripts" / "install_comm_hub_mail_launchd.sh"
# Mac は /bin/zsh、CI（Ubuntu）は apt の zsh
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("COMM_HUB_MAIL", "JARVIS_PRIVATE", "JARVIS_PYTHON", "JARVIS_COMM_HUB", "DUMMY_SECRET")


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class CommHubMailRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text("DUMMY_SECRET_KEY=dummy-secret-value\necho leaked-by-source\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        self.fake_py.write_text(
            "#!/bin/sh\n"
            f'echo "args=$*" >> "{self.log}"\n'
            f'[ -n "$DUMMY_SECRET_KEY" ] && echo "key=set" >> "{self.log}"\n'
            f'echo "cwd=$(pwd)" >> "{self.log}"\n'
            'exit "${FAKE_EXIT:-0}"\n',
            encoding="utf-8",
        )
        os.chmod(self.fake_py, 0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *, base: dict[str, str] | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env.update(base if base is not None else
                   {"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "COMM_HUB_MAIL_PYTHON": str(self.fake_py)})
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER)], env=env, capture_output=True, text=True, timeout=30)

    def _args(self) -> list[str]:
        return [ln[len("args="):] for ln in self.log.read_text(encoding="utf-8").splitlines() if ln.startswith("args=")]

    def test_default_commands_same_as_before(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self._args()
        self.assertEqual(len(args), 2)
        self.assertTrue(args[0].endswith("scripts/jarvis_comm_hub.py ingest-mail-triage --days 14 --apply"), args[0])
        self.assertTrue(
            args[1].endswith("scripts/jarvis_comm_hub.py ingest-mail-sent --account admin --account estate --days 3 --apply"),
            args[1],
        )
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertIn("key=set", lines)  # .env の中身が環境変数として渡る
        cwd = next(ln[len("cwd="):] for ln in lines if ln.startswith("cwd="))
        self.assertEqual(Path(cwd).resolve(), REPO.resolve())  # リポ直下で動く（従来どおり）
        self.assertIn("# start ", p.stdout)
        self.assertIn("# end ", p.stdout)
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)

    def test_soft_fail_keeps_going(self):
        p = self._run(FAKE_EXIT="3")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._args()), 2)
        self.assertIn("# comm hub soft-fail: ingest-triage", p.stdout)
        self.assertIn("# comm hub soft-fail: ingest-sent", p.stdout)
        self.assertIn("# end ", p.stdout)

    def test_disabled(self):
        p = self._run(JARVIS_COMM_HUB="0")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("disabled", p.stdout)
        self.assertFalse(self.log.exists())

    def test_settings_override(self):
        p = self._run(COMM_HUB_MAIL_SENT_ACCOUNTS="acc1 acc2 acc3", COMM_HUB_MAIL_TRIAGE_DAYS="7",
                      COMM_HUB_MAIL_SENT_DAYS="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self._args()
        self.assertTrue(args[0].endswith("ingest-mail-triage --days 7 --apply"), args[0])
        self.assertTrue(args[1].endswith("ingest-mail-sent --account acc1 --account acc2 --account acc3 --days 1 --apply"),
                        args[1])

    def test_settings_from_env_file(self):
        self.env_file.write_text(
            f"COMM_HUB_MAIL_PYTHON={self.fake_py}\nCOMM_HUB_MAIL_SENT_ACCOUNTS=only1\n", encoding="utf-8"
        )
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.env_file)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--account only1 --days 3", self._args()[1])

    def test_legacy_jarvis_python_still_works(self):
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "JARVIS_PYTHON": str(self.fake_py)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._args()), 2)

    def test_missing_env_file_still_runs(self):
        p = self._run(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("key=set", self.log.read_text(encoding="utf-8"))

    def test_missing_python_stops_clearly(self):
        p = self._run(COMM_HUB_MAIL_PYTHON=str(self.d / "no_python"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("Python が見つからない", p.stderr)
        self.assertFalse(self.log.exists())

    def test_bad_days_stops_clearly(self):
        p = self._run(COMM_HUB_MAIL_SENT_DAYS="3日")
        self.assertEqual(p.returncode, 1)
        self.assertIn("COMM_HUB_MAIL_SENT_DAYS", p.stderr)
        self.assertFalse(self.log.exists())

    def test_empty_accounts_stops_clearly(self):
        p = self._run(COMM_HUB_MAIL_SENT_ACCOUNTS="  ")
        self.assertEqual(p.returncode, 1)
        self.assertIn("COMM_HUB_MAIL_SENT_ACCOUNTS", p.stderr)
        self.assertFalse(self.log.exists())

    def test_dry_run_does_not_start_python_and_default_is_under_home(self):
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.d / "nope.env"), "HOME": str(self.d)},
                      COMM_HUB_MAIL_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertIn(f"triage: {self.d}/selenium_env/venv/bin/python ", p.stdout)
        self.assertIn("無し", p.stdout)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_no_mail_address_in_runner(self):
        self.assertNotRegex(RUNNER.read_text(encoding="utf-8"), r"[\w.+-]+@[\w-]+\.[\w.]+")

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/comm_hub_mail_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
