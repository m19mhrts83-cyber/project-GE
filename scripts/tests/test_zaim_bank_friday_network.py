#!/usr/bin/env python3
"""Zaim 銀行連携の runner はネットがつながるまで待ち、つながらなければ見送って後でやり直す。

本物のネット・Zaim・launchctl には触れない（HOME と Python は偽物、接続先は file:// と閉じたポート）。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_screen_unlock_catchup as cu  # noqa: E402

ZSH = shutil.which("zsh")


@unittest.skipUnless(ZSH, "zsh がない")
class RunnerTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        (self.repo / "launchd").mkdir(parents=True)
        for name in ("zaim_bank_sync_friday_runner.sh", "lib_wait_network.sh"):
            shutil.copy(REPO / "launchd" / name, self.repo / "launchd" / name)
        py = self.root / "home" / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        self.calls = self.root / "calls.txt"
        py.write_text(f'#!/bin/sh\necho "$1" >>"{self.calls}"\n', encoding="utf-8")
        py.chmod(0o755)
        self.mark = self.repo / ".jarvis_state" / "zaim_bank_sync_friday_skip"
        self.log = self.root / "home" / "Library" / "Logs" / "jarvis_zaim" / "bank_sync.out.log"

    def run_runner(self, url: str) -> int:
        env = {
            "HOME": str(self.root / "home"),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "JARVIS_ZAIM_NET_CHECK_URL": url,
            "JARVIS_ZAIM_BANK_NET_WAIT_TRIES": "2",
            "JARVIS_NET_WAIT_STEP_SEC": "0",
        }
        runner = self.repo / "launchd" / "zaim_bank_sync_friday_runner.sh"
        return subprocess.run([ZSH, str(runner)], env=env, timeout=120, check=False).returncode

    def test_offline_skips_everything_and_marks_today(self) -> None:
        self.assertEqual(self.run_runner("http://127.0.0.1:1"), 0)
        self.assertFalse(self.calls.exists())
        self.assertEqual(self.mark.read_text().strip(), datetime.now().strftime("%Y-%m-%d"))
        self.assertIn("ネット未接続で見送り", self.log.read_text(encoding="utf-8"))

    def test_online_runs_and_clears_mark(self) -> None:
        self.mark.parent.mkdir(parents=True)
        self.mark.write_text("2000-01-01\n")
        self.assertEqual(self.run_runner("file:///dev/null"), 0)
        self.assertIn("jarvis_zaim_online_accounts.py", self.calls.read_text())
        self.assertFalse(self.mark.exists())


class CatchupTest(unittest.TestCase):
    def check(self, marked, expected_calls: int) -> None:
        with tempfile.TemporaryDirectory() as d:
            mark = Path(d) / "skip"
            if marked is not None:
                mark.write_text(marked + "\n")
            with mock.patch.object(cu, "ZAIM_BANK_SKIP_MARK", mark), mock.patch.object(
                cu.subprocess, "run", return_value=mock.Mock(returncode=0)
            ) as run, mock.patch.object(cu, "_log"):
                cu._maybe_zaim_bank()
        self.assertEqual(run.call_count, expected_calls)
        if expected_calls:
            self.assertEqual(run.call_args.args[0][:2], ["launchctl", "kickstart"])

    def test_only_today_is_retried(self) -> None:
        self.check(datetime.now(cu.JST).strftime("%Y-%m-%d"), 1)
        self.check("2000-01-01", 0)
        self.check(None, 0)


if __name__ == "__main__":
    unittest.main()
