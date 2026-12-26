"""scripts/friday_todoist.sh のテスト（本物の Todoist・.env には触れない・外部送信なし）。

ラッパーをリポの形のまま一時ディレクトリへ写し（scripts/jarvis_todoist_api.py は空の置き物）、
偽の Python（呼ばれたスクリプト名・引数・作業場所・トークンの有無を書き、FAKE_EXIT の値で終わる）で動かす。
.env もテスト用のダミー値だけを置く。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WRAPPER = REPO / "scripts" / "friday_todoist.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("FRIDAY_TODOIST", "JARVIS_PRIVATE_ENV_FILE", "JARVIS_PYTHON", "TODOIST_API_TOKEN", "FAKE_EXIT")
DUMMY = "dummy-token-for-test-0123456789"


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


def _fake_python(path: Path, log: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        'name=$(basename "$1"); shift\n'
        'tok=unset; [ -n "$TODOIST_API_TOKEN" ] && tok=set\n'
        f'echo "$name|$*|$(pwd)|$tok" >> "{log}"\n'
        'exit "${FAKE_EXIT:-0}"\n',
        encoding="utf-8",
    )
    os.chmod(path, 0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class FridayTodoistWrapperTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.root = (self.d / "repo").resolve()
        (self.root / "scripts").mkdir(parents=True)
        self.wrapper = self.root / "scripts" / WRAPPER.name
        shutil.copy2(WRAPPER, self.wrapper)
        (self.root / "scripts" / "jarvis_todoist_api.py").write_text("# placeholder\n", encoding="utf-8")
        self.env_file = self.root / ".env.jarvis_private"
        self.env_file.write_text(f"TODOIST_API_TOKEN={DUMMY}\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        _fake_python(self.fake_py, self.log)
        self.home = self.d / "home"
        self.home.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env["HOME"] = str(self.home)
        env.update(extra)
        return subprocess.run([ZSH, str(self.wrapper), *args], cwd=str(cwd or self.d), env=env,
                              capture_output=True, text=True, timeout=30)

    def _calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [line.split("|") for line in self.log.read_text(encoding="utf-8").splitlines()]

    def _assert_no_secret(self, r: subprocess.CompletedProcess[str]) -> None:
        self.assertNotIn(DUMMY, r.stdout)
        self.assertNotIn(DUMMY, r.stderr)

    def test_no_home_absolute_path_or_personal_info(self) -> None:
        text = WRAPPER.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)
        self.assertNotIn("@gmail", text)
        self.assertNotIn("松野", text)

    def test_runs_cli_with_args_from_repo_root(self) -> None:
        r = self._run("lane", "--id", "apps", FRIDAY_TODOIST_PYTHON=str(self.fake_py))
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self._calls()
        self.assertEqual(len(calls), 1)
        name, args, cwd, tok = calls[0]
        self.assertEqual(name, "jarvis_todoist_api.py")
        self.assertEqual(args, "lane --id apps")
        self.assertEqual(Path(cwd).resolve(), self.root)
        self.assertEqual(tok, "set")
        self._assert_no_secret(r)

    def test_exit_code_is_python_exit_code(self) -> None:
        r = self._run("whoami", FRIDAY_TODOIST_PYTHON=str(self.fake_py), FAKE_EXIT="3")
        self.assertEqual(r.returncode, 3)

    def test_jarvis_python_is_fallback_name(self) -> None:
        r = self._run("whoami", JARVIS_PYTHON=str(self.fake_py))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._calls()), 1)

    def test_default_python_is_home_venv(self) -> None:
        venv_py = self.home / "selenium_env" / "venv" / "bin" / "python"
        venv_py.parent.mkdir(parents=True)
        _fake_python(venv_py, self.log)
        r = self._run("whoami")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._calls()), 1)

    def test_env_file_is_configurable(self) -> None:
        self.env_file.unlink()
        other = self.d / "employee.env"
        other.write_text(f"TODOIST_API_TOKEN={DUMMY}\n", encoding="utf-8")
        r = self._run("whoami", FRIDAY_TODOIST_PYTHON=str(self.fake_py), FRIDAY_TODOIST_ENV_FILE=str(other))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls()[0][3], "set")

    def test_jarvis_private_env_file_is_fallback(self) -> None:
        self.env_file.unlink()
        other = self.d / "master.env"
        other.write_text(f"TODOIST_API_TOKEN={DUMMY}\n", encoding="utf-8")
        r = self._run("whoami", FRIDAY_TODOIST_PYTHON=str(self.fake_py), JARVIS_PRIVATE_ENV_FILE=str(other))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_missing_env_file_fails_without_calling(self) -> None:
        self.env_file.unlink()
        r = self._run("whoami", FRIDAY_TODOIST_PYTHON=str(self.fake_py))
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing", r.stderr)
        self.assertEqual(self._calls(), [])

    def test_missing_token_fails_without_calling(self) -> None:
        self.env_file.write_text("OTHER=1\n", encoding="utf-8")
        r = self._run("whoami", FRIDAY_TODOIST_PYTHON=str(self.fake_py))
        self.assertEqual(r.returncode, 2)
        self.assertIn("TODOIST_API_TOKEN unset", r.stderr)
        self.assertEqual(self._calls(), [])

    def test_dry_run_calls_nothing_and_hides_token(self) -> None:
        r = self._run("whoami", FRIDAY_TODOIST_PYTHON=str(self.fake_py), FRIDAY_TODOIST_DRY_RUN="1", cwd=self.home)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls(), [])
        self.assertIn("dry-run", r.stdout)
        self.assertIn("token: set", r.stdout)
        self.assertIn(f"python: {self.fake_py}", r.stdout)
        self.assertIn("jarvis_todoist_api.py whoami", r.stdout)
        self._assert_no_secret(r)


if __name__ == "__main__":
    unittest.main()
