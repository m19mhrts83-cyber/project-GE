#!/usr/bin/env python3
"""Zaim 銀行連携の runner は、ふつうに起きていてネットがつながるまで同じ回の中で待つ。

本物のネット・Zaim・pmset には触れない（HOME・Python・pmset は偽物、接続先は file:// と閉じたポート）。
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ZSH = shutil.which("zsh")
FULL = "Current System Capabilities are: CPU Graphics Audio Network"
DARK = "Current System Capabilities are: CPU Network"
ONLINE = "file:///dev/null"
OFFLINE = "http://127.0.0.1:1"


@unittest.skipUnless(ZSH, "zsh がない")
class RunnerWaitTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        (self.repo / "launchd").mkdir(parents=True)
        for name in ("zaim_bank_sync_friday_runner.sh", "lib_wait_network.sh"):
            shutil.copy(REPO / "launchd" / name, self.repo / "launchd" / name)
        self.calls = self.root / "calls.txt"
        self.script(self.root / "home/selenium_env/venv/bin/python", f'echo "$1" >>"{self.calls}"')
        self.logs = self.root / "home/Library/Logs/jarvis_zaim"

    def script(self, path: Path, body: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def run_runner(self, url: str, pmset_body: str, max_sec: str = "0") -> str:
        env = {
            "HOME": str(self.root / "home"),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "JARVIS_PMSET_BIN": str(self.script(self.root / "pmset", pmset_body)),
            "JARVIS_ZAIM_NET_CHECK_URL": url,
            "JARVIS_ZAIM_BANK_WAIT_MAX_SEC": max_sec,
            "JARVIS_NET_WAIT_STEP_SEC": "0",
        }
        runner = self.repo / "launchd/zaim_bank_sync_friday_runner.sh"
        rc = subprocess.run([ZSH, str(runner)], env=env, timeout=120, check=False).returncode
        self.assertEqual(rc, 0)
        self.assertFalse((self.logs / "zaim_bank_sync_friday.lock").exists())
        return (self.logs / "bank_sync.out.log").read_text(encoding="utf-8")

    def test_awake_and_online_runs_at_once(self) -> None:
        log = self.run_runner(ONLINE, f'echo "{FULL}"')
        self.assertIn("jarvis_zaim_online_accounts.py", self.calls.read_text())
        self.assertNotIn("待つ", log)

    def test_offline_until_limit_does_nothing(self) -> None:
        log = self.run_runner(OFFLINE, f'echo "{FULL}"')
        self.assertFalse(self.calls.exists())
        self.assertIn("ネット未接続で見送り", log)

    def test_dark_wake_does_not_start_even_if_online(self) -> None:
        self.run_runner(ONLINE, f'echo "{DARK}"')
        self.assertFalse(self.calls.exists())

    def test_waits_then_starts_after_full_wake(self) -> None:
        flag = self.root / "woke"
        body = f'if [ -e "{flag}" ]; then echo "{FULL}"; else : >"{flag}"; echo "{DARK}"; fi'
        log = self.run_runner(ONLINE, body, max_sec="60")
        self.assertIn("待ち終わり", log)
        self.assertIn("jarvis_zaim_online_accounts.py", self.calls.read_text())

    def test_unreadable_pmset_does_not_block(self) -> None:
        self.run_runner(ONLINE, "exit 1")
        self.assertTrue(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
