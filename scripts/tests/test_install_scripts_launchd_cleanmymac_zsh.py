#!/usr/bin/env python3
"""zsh の launchd 登録スクリプトが、登録の後の CleanMyMac の確認まで走るかを実行して確かめる。

zsh には BASH_SOURCE が無く、set -u では登録の直後に止まっていた。
本物の launchctl・~/Library/LaunchAgents は使わない（HOME は一時フォルダ、launchctl は何もしない偽物）。
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
NAMES = (
    "comm_hub_mail", "demand_persona_513", "freshness_watch", "gha_precise_kick", "kamiooya_video_weekly",
    "mac_onedrive_backup", "repair_summary_115", "schedule_watch", "vendor_outreach_daily_report",
    "weekly_pick_calendar",
)


@unittest.skipUnless(shutil.which("zsh"), "zsh が無い")
class InstallCleanMyMacZshTest(unittest.TestCase):
    def test_install_runs_cleanmymac_check(self):
        for name in NAMES:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                d = Path(tmp).resolve()
                repo, home, bin_dir = d / "repo", d / "home", d / "bin"
                for sub in (repo / "scripts", repo / "launchd", home / "Library" / "LaunchAgents", bin_dir):
                    sub.mkdir(parents=True)
                script = f"scripts/install_{name}_launchd.sh"
                for f in (script, "scripts/launchd_cleanmymac_check.sh"):
                    shutil.copy(REPO / f, repo / f)
                # 登録スクリプトは runner を chmod するだけで中身は実行しないので、空の身代わりを置く
                for f in [*REPO.glob("launchd/*_runner.sh"), *REPO.glob("scripts/mac_to_onedrive_backup*.sh")]:
                    (repo / f.relative_to(REPO)).write_text("", encoding="utf-8")
                (repo / "launchd" / "cleanmymac_excluded.txt").write_text("", encoding="utf-8")
                fake = bin_dir / "launchctl"
                fake.write_text("#!/bin/sh\n", encoding="utf-8")
                fake.chmod(0o755)
                r = subprocess.run(["zsh", "-f", str(repo / script)], capture_output=True, text=True, timeout=30,
                                   env={"HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}"})
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                self.assertIn("CleanMyMac の除外に未登録: com.matsunoma.jarvis.", r.stdout)


if __name__ == "__main__":
    unittest.main()
