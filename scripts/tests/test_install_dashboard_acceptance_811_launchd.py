#!/usr/bin/env python3
"""811 の定時の登録スクリプトとランナーのテスト（本物の launchctl・LaunchAgents・GitHub は使わない）。"""
import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
INSTALL = Path("scripts/install_dashboard_acceptance_811_launchd.sh")
RUNNER = Path("launchd/dashboard_acceptance_811_runner.sh")
LABEL = "com.matsunoma.jarvis.dashboard-acceptance-811"


@unittest.skipUnless(shutil.which("zsh"), "zsh が無い")
class Launchd811Test(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        self.home, self.repo, self.calls = self.d / "home", self.d / "repo", self.d / "calls.log"
        for sub in (self.home, self.repo / "scripts", self.repo / "launchd", self.d / "bin"):
            sub.mkdir(parents=True)
        for f in (INSTALL, RUNNER, Path("scripts/launchd_cleanmymac_check.sh")):
            shutil.copy(REPO / f, self.repo / f)
        (self.repo / "launchd" / "cleanmymac_excluded.txt").write_text("", encoding="utf-8")
        for name in ("launchctl", "fake-python"):
            fake = self.d / "bin" / name
            fake.write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\n', encoding="utf-8")
            fake.chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": f"{self.d / 'bin'}:{os.environ['PATH']}",
                    "JARVIS_PYTHON": str(self.d / "bin" / "fake-python")}

    def sh(self, script):
        return subprocess.run(["zsh", "-f", str(self.repo / script)], env=self.env, capture_output=True, timeout=30)

    def test_install_writes_daily_plist(self):
        r = self.sh(INSTALL)
        self.assertEqual(r.returncode, 0, r.stderr)
        plist = plistlib.loads((self.home / "Library/LaunchAgents" / f"{LABEL}.plist").read_bytes())
        self.assertEqual(plist["ProgramArguments"], [str(self.repo / RUNNER)])
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 17, "Minute": 45})
        self.assertIn("bootstrap", self.calls.read_text(encoding="utf-8"))
        # 登録の後の CleanMyMac の確認まで走る（zsh に無い変数で止まらない）
        self.assertIn(f"CleanMyMac の除外に未登録: {LABEL}", r.stdout.decode("utf-8"))
        self.assertEqual(r.stderr.decode("utf-8"), "")

    def test_install_refuses_worktree(self):
        (self.repo / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
        self.assertEqual(self.sh(INSTALL).returncode, 3)
        self.assertFalse(self.calls.exists())

    def test_runner_calls_production_run(self):
        r = self.sh(RUNNER)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls.read_text(encoding="utf-8").strip(),
                         f"-u {self.repo}/scripts/jarvis_dashboard_acceptance_811.py run --trigger 定時（launchd）")


if __name__ == "__main__":
    unittest.main()
