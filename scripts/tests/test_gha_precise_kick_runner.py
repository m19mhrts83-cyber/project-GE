"""launchd/gha_precise_kick_runner.sh のテスト（本物の gh・GitHub・launchctl には触れない・外部送信なし）。

ランナーをリポの形のまま一時ディレクトリへ写し（scripts/ は空）、偽の Python（呼ばれたスクリプト名・引数・
作業場所・PATH の先頭を書き、FAKE_EXIT の値で終わる）で動かす。本物の scripts/ は呼ばない。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "gha_precise_kick_runner.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("GHA_PRECISE_KICK", "JARVIS_GHA_PRECISE_KICK", "JARVIS_PYTHON", "FAKE_EXIT")


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


def _fake_python(path: Path, log: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        'name=$(basename "$1"); shift\n'
        f'echo "$name|$*|$(pwd)|${{PATH%%:*}}" >> "{log}"\n'
        'exit "${FAKE_EXIT:-0}"\n',
        encoding="utf-8",
    )
    os.chmod(path, 0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class GhaPreciseKickRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.root = (self.d / "repo").resolve()
        (self.root / "launchd").mkdir(parents=True)
        (self.root / "scripts").mkdir()
        self.runner = self.root / "launchd" / RUNNER.name
        shutil.copy2(RUNNER, self.runner)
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
        return subprocess.run([ZSH, str(self.runner), *args], cwd=str(cwd or self.d), env=env,
                              capture_output=True, text=True, timeout=30)

    def _calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [line.split("|") for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_no_home_absolute_path_in_runner(self) -> None:
        text = RUNNER.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)
        self.assertNotIn("@gmail", text)

    def test_runs_python_with_script_from_repo_root(self) -> None:
        r = self._run(GHA_PRECISE_KICK_PYTHON=str(self.fake_py))
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self._calls()
        self.assertEqual(len(calls), 1)
        name, args, cwd, path_head = calls[0]
        self.assertEqual(name, "jarvis_gha_precise_kick.py")
        self.assertEqual(args, "")
        self.assertEqual(Path(cwd).resolve(), self.root)
        self.assertEqual(path_head, f"{self.home}/bin")

    def test_args_are_passed_through(self) -> None:
        r = self._run("--dry-run", GHA_PRECISE_KICK_PYTHON=str(self.fake_py))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls()[0][1], "--dry-run")

    def test_exit_code_is_python_exit_code(self) -> None:
        r = self._run(GHA_PRECISE_KICK_PYTHON=str(self.fake_py), FAKE_EXIT="1")
        self.assertEqual(r.returncode, 1)

    def test_jarvis_python_is_fallback_name(self) -> None:
        r = self._run(JARVIS_PYTHON=str(self.fake_py))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._calls()), 1)

    def test_default_python_is_home_venv(self) -> None:
        venv_py = self.home / "selenium_env" / "venv" / "bin" / "python"
        venv_py.parent.mkdir(parents=True)
        _fake_python(venv_py, self.log)
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._calls()), 1)

    def test_gh_dir_is_configurable(self) -> None:
        r = self._run(GHA_PRECISE_KICK_PYTHON=str(self.fake_py), GHA_PRECISE_KICK_GH_DIR="/opt/gh-bin")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls()[0][3], "/opt/gh-bin")

    def test_runner_dry_run_calls_nothing(self) -> None:
        r = self._run("--dry-run", GHA_PRECISE_KICK_PYTHON=str(self.fake_py), GHA_PRECISE_KICK_RUNNER_DRY_RUN="1",
                      cwd=self.home)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls(), [])
        self.assertIn("dry-run", r.stdout)
        self.assertIn(f"python: {self.fake_py}", r.stdout)
        self.assertIn("jarvis_gha_precise_kick.py --dry-run", r.stdout)
        self.assertIn(f"gh_dir: {self.home}/bin", r.stdout)


if __name__ == "__main__":
    unittest.main()
