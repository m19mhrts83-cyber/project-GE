"""launchd/request_deck_export_runner.sh のテスト（本物の orca・Supabase には触れない・外部送信なし）。

偽の Python（受けた引数・環境変数の有無・作業場所・PATH を書き、FAKE_EXIT の終了コードで終わる）と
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
RUNNER = REPO / "launchd" / "request_deck_export_runner.sh"
INSTALLER = REPO / "launchd" / "install_request_deck_export_launchd.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("REQUEST_DECK", "ORCA_CLI_BIN_DIR", "JARVIS_PRIVATE", "JARVIS_PYTHON", "DUMMY_SECRET", "FAKE_EXIT")


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


def _fake_python(path: Path, log: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\n"
        f'echo "args=$*" >> "{log}"\n'
        f'[ -n "$DUMMY_SECRET_KEY" ] && echo "key=set" >> "{log}"\n'
        f'echo "cwd=$(pwd)" >> "{log}"\n'
        f'echo "path=$PATH" >> "{log}"\n'
        'exit "${FAKE_EXIT:-0}"\n',
        encoding="utf-8",
    )
    os.chmod(path, 0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class RequestDeckRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text("DUMMY_SECRET_KEY=dummy-secret-value\necho leaked-by-source\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        _fake_python(self.fake_py, self.log)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str, base: dict[str, str] | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env.update(base if base is not None else {
            "REQUEST_DECK_ENV_FILE": str(self.env_file),
            "REQUEST_DECK_PYTHON": str(self.fake_py),
        })
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=30)

    def _lines(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def _get(self, key: str) -> list[str]:
        return [ln[len(key) + 1:] for ln in self._lines() if ln.startswith(key + "=")]

    def test_default_command_same_as_before(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self._get("args")
        self.assertEqual(len(args), 1)
        self.assertTrue(args[0].endswith("scripts/request_deck_export.py"), args[0])
        self.assertIn("key=set", self._lines())
        self.assertEqual(Path(self._get("cwd")[0]).resolve(), REPO.resolve())
        self.assertTrue(self._get("path")[0].startswith("/Applications/Orca.app/Contents/Resources/bin:"))
        self.assertTrue(p.stdout.startswith("# "))
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)

    def test_args_are_passed_through(self):
        p = self._run("--dry-run", "--no-deals")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self._get("args")[0].endswith("request_deck_export.py --dry-run --no-deals"))

    def test_orca_bin_dir_configurable(self):
        p = self._run(ORCA_CLI_BIN_DIR=str(self.d / "orca_bin"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self._get("path")[0].startswith(f"{self.d}/orca_bin:"))

    def test_disable_stops_before_python(self):
        p = self._run(REQUEST_DECK_DISABLE="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("disabled", p.stdout)
        self.assertFalse(self.log.exists())

    def test_python_from_env_file(self):
        self.env_file.write_text(f"REQUEST_DECK_PYTHON={self.fake_py}\n", encoding="utf-8")
        p = self._run(base={"REQUEST_DECK_ENV_FILE": str(self.env_file)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._get("args")), 1)

    def test_legacy_jarvis_python_still_works(self):
        p = self._run(base={"REQUEST_DECK_ENV_FILE": str(self.env_file), "JARVIS_PYTHON": str(self.fake_py)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._get("args")), 1)

    def test_shared_env_file_name_works(self):
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "REQUEST_DECK_PYTHON": str(self.fake_py)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("key=set", self._lines())

    def test_default_python_is_under_home(self):
        _fake_python(self.d / "selenium_env" / "venv" / "bin" / "python", self.log)
        p = self._run(base={"REQUEST_DECK_ENV_FILE": str(self.d / "nope.env"), "HOME": str(self.d)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._get("args")), 1)

    def test_python_exit_code_is_kept(self):
        p = self._run(FAKE_EXIT="2")
        self.assertEqual(p.returncode, 2)

    def test_missing_env_file_still_runs(self):
        p = self._run(REQUEST_DECK_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("key=set", self._lines())

    def test_missing_python_falls_back_to_python3(self):
        p = self._run(REQUEST_DECK_PYTHON=str(self.d / "no_python"), REQUEST_DECK_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertRegex(p.stdout, r"cmd: \S*python3 \S*request_deck_export\.py")

    def test_dry_run_does_not_start_python(self):
        p = self._run(REQUEST_DECK_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertIn(f"cmd: {self.fake_py} ", p.stdout)
        self.assertIn("読込済み", p.stdout)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)

    def test_dry_run_reports_missing_env(self):
        p = self._run(REQUEST_DECK_ENV_FILE=str(self.d / "nope.env"), REQUEST_DECK_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("無し", p.stdout)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_no_mail_address_in_runner(self):
        self.assertNotRegex(RUNNER.read_text(encoding="utf-8"), r"[\w.+-]+@[\w-]+\.[\w.]+")

    def test_no_gui_automation_in_runner(self):
        body = RUNNER.read_text(encoding="utf-8").lower().split("set -euo pipefail", 1)[1]
        self.assertNotIn("osascript", body)
        self.assertNotIn("selenium", body.replace("selenium_env", ""))

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/request_deck_export_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
