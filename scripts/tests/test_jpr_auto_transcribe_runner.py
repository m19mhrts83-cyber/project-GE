"""launchd/jpr_auto_transcribe_runner.sh のテスト（本物の書き起こし・外部送信はしない）。

偽の Python（受けた引数・環境変数の有無・作業場所を書き、FAKE_EXIT の終了コードで終わる）と
偽の .env で動かす。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "jpr_auto_transcribe_runner.sh"
INSTALLER = REPO / "launchd" / "install_jpr_auto_transcribe_launchd.sh"
# Mac は /bin/zsh、CI（Ubuntu）は apt の zsh
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("JPR_AUTO_TRANSCRIBE", "JARVIS_PRIVATE", "JARVIS_PYTHON", "DUMMY_SECRET", "FAKE_EXIT")


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class JprAutoTranscribeRunnerTests(unittest.TestCase):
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

    def _run(self, *args: str, base: dict[str, str] | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env.update(base if base is not None else {
            "JARVIS_PRIVATE_ENV_FILE": str(self.env_file),
            "JPR_AUTO_TRANSCRIBE_PYTHON": str(self.fake_py),
        })
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=30)

    def _lines(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def _args(self) -> list[str]:
        return [ln[len("args="):] for ln in self._lines() if ln.startswith("args=")]

    def test_default_command_same_as_before(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self._args()
        self.assertEqual(len(args), 1)
        # 引数なし＝Python 側の既定（--limit 3・--min-age-min 30）のまま
        self.assertTrue(args[0].endswith("scripts/jarvis_jpr_auto_transcribe.py"), args[0])
        lines = self._lines()
        self.assertIn("key=set", lines)  # .env の中身が環境変数として渡る
        cwd = next(ln[len("cwd="):] for ln in lines if ln.startswith("cwd="))
        self.assertEqual(Path(cwd).resolve(), REPO.resolve())  # リポ直下で動く（従来どおり）
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)

    def test_args_pass_through(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self._args()[0].endswith("jarvis_jpr_auto_transcribe.py --dry-run"), self._args()[0])

    def test_limit_and_min_age_from_env(self):
        p = self._run("--dry-run", JPR_AUTO_TRANSCRIBE_LIMIT="5", JPR_AUTO_TRANSCRIBE_MIN_AGE_MIN="12.5")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(
            self._args()[0].endswith("jarvis_jpr_auto_transcribe.py --limit 5 --min-age-min 12.5 --dry-run"),
            self._args()[0],
        )

    def test_limit_from_env_file(self):
        self.env_file.write_text(
            f"JPR_AUTO_TRANSCRIBE_PYTHON={self.fake_py}\nJPR_AUTO_TRANSCRIBE_LIMIT=1\n", encoding="utf-8"
        )
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.env_file)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self._args()[0].endswith("jarvis_jpr_auto_transcribe.py --limit 1"), self._args()[0])

    def test_bad_limit_stops_without_python(self):
        for key, val in (("JPR_AUTO_TRANSCRIBE_LIMIT", "three"), ("JPR_AUTO_TRANSCRIBE_MIN_AGE_MIN", "-1")):
            with self.subTest(key=key):
                p = self._run(**{key: val})
                self.assertEqual(p.returncode, 1)
                self.assertIn(key, p.stderr)
                self.assertFalse(self.log.exists())

    def test_python_exit_code_is_kept(self):
        p = self._run(FAKE_EXIT="1")
        self.assertEqual(p.returncode, 1)

    def test_legacy_jarvis_python_still_works(self):
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "JARVIS_PYTHON": str(self.fake_py)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._args()), 1)

    def test_missing_env_file_still_runs(self):
        p = self._run(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("key=set", self._lines())

    def test_missing_python_stops_clearly(self):
        p = self._run(JPR_AUTO_TRANSCRIBE_PYTHON=str(self.d / "no_python"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("Python が見つからない", p.stderr)
        self.assertFalse(self.log.exists())

    def test_dry_run_does_not_start_python_and_default_is_under_home(self):
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.d / "nope.env"), "HOME": str(self.d)},
                      JPR_AUTO_TRANSCRIBE_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertIn(f"cmd: {self.d}/selenium_env/venv/bin/python ", p.stdout)
        self.assertIn("jarvis_jpr_auto_transcribe.py", p.stdout)
        self.assertIn("無し", p.stdout)

    def test_dry_run_does_not_print_secret(self):
        p = self._run(JPR_AUTO_TRANSCRIBE_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("読込済み", p.stdout)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_no_mail_address_in_runner(self):
        self.assertNotRegex(RUNNER.read_text(encoding="utf-8"), r"[\w.+-]+@[\w-]+\.[\w.]+")

    def test_no_browser_in_runner(self):
        src = RUNNER.read_text(encoding="utf-8").lower()
        self.assertNotIn("webdriver", src)
        self.assertNotIn("osascript", src)

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/jpr_auto_transcribe_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
