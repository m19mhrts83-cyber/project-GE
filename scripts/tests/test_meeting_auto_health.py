"""会議の配置欠落・未読込を一時HOMEと偽launchctlで確かめる。録音と送信は使わない。"""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import meeting_auto_health as health
import jarvis_freshness_watch as watch


class HealthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.runtime = self.home / health.RUNTIME_REL
        (self.runtime / "scripts").mkdir(parents=True)
        for name in health.SCRIPTS:
            (self.runtime / "scripts" / name).write_text("# test\n")
        python = self.home / ".venvs/speaker_id/bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
        self.plist = self.home / "Library/LaunchAgents" / f"{health.LABEL}.plist"
        self.plist.parent.mkdir(parents=True)
        self.data = {"Label": health.LABEL,
                     "ProgramArguments": ["/usr/bin/python3", str(self.runtime / "scripts" / health.SCRIPTS[0])],
                     "WorkingDirectory": str(self.runtime)}
        self.plist.write_bytes(plistlib.dumps(self.data))

    def runner(self, args, **kwargs):
        self.assertEqual(args, ["launchctl", "print", f"gui/{os.getuid()}/{health.LABEL}"])
        self.assertEqual(kwargs["timeout"], 15)
        # 短時間のジョブは not running が正常。直近に走っている必要はない。
        return subprocess.CompletedProcess(args, 0, stdout=f"state = not running\n{self.data['ProgramArguments'][1]}\nworking directory = {self.runtime}\n")

    def test_installed_idle_job_is_healthy(self):
        self.assertEqual(health.check(self.home, self.runner)[0], "ok")

    def test_each_missing_dependency_is_reported(self):
        for name in health.SCRIPTS:
            p = self.runtime / "scripts" / name
            p.unlink()
            self.assertIn(name, health.check(self.home, self.runner)[1])
            p.touch()
        (self.home / ".venvs/speaker_id/bin/python").unlink()
        self.assertIn("Python なし", health.check(self.home, self.runner)[1])

    def test_missing_and_invalid_plist(self):
        self.plist.unlink()
        self.assertEqual(health.check(self.home, self.runner)[0], "stale")
        self.plist.write_text("broken")
        self.assertEqual(health.check(self.home, self.runner)[0], "stale")

    def test_old_plist(self):
        self.data["WorkingDirectory"] = "/old-checkout"
        self.plist.write_bytes(plistlib.dumps(self.data))
        self.assertIn("固定先を指していない", health.check(self.home, self.runner)[1])

    def test_unloaded_or_old_loaded_job(self):
        self.assertIn("読み込まれていない", health.check(self.home, lambda *a, **k: subprocess.CompletedProcess([], 113, stdout=""))[1])
        self.assertIn("古い実行先", health.check(self.home, lambda *a, **k: subprocess.CompletedProcess([], 0, stdout="old"))[1])

    def test_unavailable_launchctl_is_unknown(self):
        def fail(*a, **kw):
            raise FileNotFoundError("private sentinel")
        self.assertEqual(health.check(self.home, fail), ("unknown", "launchd の読み込み状態を確認できない"))

    def test_daily_monitor_reports_and_recovers_without_duplicate(self):
        product = dict(id="meeting", kind="meeting_installation", label="会議の起動設定", owner="000 大佐", action="入れ直す")
        for status, why in (("stale", "台本なし"), ("ok", "読み込み確認")):
            with patch.object(health, "check", return_value=(status, why)):
                row = watch.evaluate({"products": [product]}, datetime.now(timezone.utc))[0]
            self.assertEqual(row["status"], status)
            new, recovered = watch.diff_state([row], {"meeting"} if status == "ok" else set())
            self.assertIn(why, watch.build_message(new, recovered))
            self.assertEqual(watch.diff_state([row], {"meeting"} if status == "stale" else set()), ([], []))


if __name__ == "__main__":
    unittest.main()
