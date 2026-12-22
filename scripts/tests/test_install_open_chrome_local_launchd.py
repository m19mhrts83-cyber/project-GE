"""launchd/install_open_chrome_local_launchd.sh のテスト（--dry-run だけを使う）。

launchctl・pkill・curl は呼ばない。HOME を一時ディレクトリに差し替え、plist の中身を plistlib で読んで確かめる。
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "launchd" / "install_open_chrome_local_launchd.sh"
BASH = shutil.which("bash") or "/bin/bash"
DROP = ("OPEN_CHROME_LOCAL_", "JARVIS_PYTHON")


def _fake_exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(path, 0o755)
    return path


class InstallOpenChromeLocalDryRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name).resolve()
        self.home = self.d / "home"
        self.home.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(DROP) and k != "PY"}
        env["HOME"] = str(self.home)
        env.update(extra)
        return subprocess.run([BASH, str(SCRIPT), *args], env=env, text=True, capture_output=True, timeout=30)

    def _plist(self, *args: str, **extra: str) -> dict:
        out = self.d / "out.plist"
        r = self._run("--dry-run", "--plist-out", str(out), *args, **extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return plistlib.loads(out.read_bytes())

    def test_defaults_follow_home(self) -> None:
        py = _fake_exe(self.home / "selenium_env" / "venv" / "bin" / "python")
        p = self._plist()
        self.assertEqual(p["Label"], "com.matsunoma.jarvis.open-chrome-local")
        self.assertEqual(
            p["ProgramArguments"], [str(py), "-u", f"{REPO}/scripts/jarvis_open_chrome_local.py"]
        )
        self.assertEqual(p["WorkingDirectory"], str(REPO))
        self.assertTrue(p["RunAtLoad"])
        self.assertTrue(p["KeepAlive"])
        log = self.home / "Library" / "Logs" / "jarvis_open_chrome"
        self.assertEqual(p["StandardOutPath"], f"{log}/out.log")
        self.assertEqual(p["StandardErrorPath"], f"{log}/err.log")

    def test_dry_run_creates_nothing_under_home(self) -> None:
        self._plist()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_env_overrides(self) -> None:
        py = _fake_exe(self.d / "bin" / "mypython")
        logs = self.d / "logs & more"
        p = self._plist(
            OPEN_CHROME_LOCAL_PYTHON=str(py),
            OPEN_CHROME_LOCAL_LABEL="example.test.open-chrome",
            OPEN_CHROME_LOCAL_LOG_DIR=str(logs),
        )
        self.assertEqual(p["Label"], "example.test.open-chrome")
        self.assertEqual(p["ProgramArguments"][0], str(py))
        self.assertEqual(p["StandardOutPath"], f"{logs}/out.log")

    def test_legacy_py_env_still_works(self) -> None:
        py = _fake_exe(self.d / "legacy" / "python")
        _fake_exe(self.home / "selenium_env" / "venv" / "bin" / "python")
        p = self._plist(PY=str(py))
        self.assertEqual(p["ProgramArguments"][0], str(py))

    def test_falls_back_to_python3(self) -> None:
        p = self._plist()
        self.assertEqual(p["ProgramArguments"][0], shutil.which("python3", path=os.environ.get("PATH")))

    def test_bad_explicit_python_fails(self) -> None:
        r = self._run("--dry-run", OPEN_CHROME_LOCAL_PYTHON=str(self.d / "nope"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("実行できない", r.stderr)

    def test_stdout_mode_and_unknown_arg(self) -> None:
        r = self._run("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("<key>Label</key>", r.stdout)
        self.assertEqual(self._run("--bogus").returncode, 2)

    def test_help(self) -> None:
        r = self._run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--uninstall", r.stdout)

    def test_no_home_absolute_path_in_script(self) -> None:
        self.assertNotIn("/Users/", SCRIPT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
