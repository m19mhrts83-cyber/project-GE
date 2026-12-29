"""scripts/launchd_cleanmymac_check.sh: 控えの一覧にある・無いの両方を一時フォルダで見る。"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "launchd_cleanmymac_check.sh"


class CleanMyMacCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.agents = Path(tmp.name) / "LaunchAgents"
        self.agents.mkdir()
        self.listing = Path(tmp.name) / "excluded.txt"
        self.listing.write_text("# 控え\ncom.matsunoma.jarvis.known\n~/git-repos/scripts\n~/.local/share/jarvis/meeting\n", encoding="utf-8")

    def add(self, *names: str) -> None:
        for name in names:
            (self.agents / name).write_text("", encoding="utf-8")

    def run_check(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, CLEANMYMAC_AGENTS_DIR=str(self.agents), CLEANMYMAC_EXCLUDED_LIST=str(self.listing))
        return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True)

    def test_all_listed(self) -> None:
        self.add("com.matsunoma.jarvis.known.plist", "com.google.other.plist",
                 "com.jarvis.old.plist.disabled", "com.matsunoma.jarvis.old.plist.bak")
        result = self.run_check()
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_missing_is_reported(self) -> None:
        names = ["com.matsunoma.a", "com.matsuno.b", "com.jarvis.c", "co.workstyle.d"]
        self.add("com.matsunoma.jarvis.known.plist", *(f"{n}.plist" for n in names))
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        for name in names:
            self.assertIn(f"CleanMyMac の除外に未登録: {name}\n", result.stdout)
        self.assertNotIn("known", result.stdout)

    def test_single_label(self) -> None:
        self.add("com.matsunoma.jarvis.new.plist")
        self.assertEqual(self.run_check("com.matsunoma.jarvis.known").returncode, 0)
        result = self.run_check("com.matsunoma.jarvis.absent")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "CleanMyMac の除外に未登録: com.matsunoma.jarvis.absent\n")

    def test_prefix_is_not_a_match(self) -> None:
        self.assertEqual(self.run_check("com.matsunoma.jarvis.know").returncode, 1)

    def test_unreadable_list(self) -> None:
        self.listing.unlink()
        self.assertEqual(self.run_check().returncode, 2)

    def test_meeting_runtime_exclusion_is_separate(self) -> None:
        self.listing.write_text("com.matsunoma.jarvis.meeting-auto\n# ~/.local/share/jarvis/meeting\n")
        for args in ((), ("com.matsunoma.jarvis.meeting-auto",)):
            result = self.run_check(*args)
            self.assertEqual(result.returncode, 1)
            self.assertIn("未登録: ~/.local/share/jarvis/meeting", result.stdout)


if __name__ == "__main__":
    unittest.main()
