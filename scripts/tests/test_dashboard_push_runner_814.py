#!/usr/bin/env python3
"""814 Q3=A: push が落ちた日も点検と #ops の知らせまで届く。

本物の runner と点検スクリプトを一時フォルダへ写して動かす。
push などの子と Slack 投稿は偽物なので、送信・外部の読み書きはしない。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ZSH = shutil.which("zsh")

# 点検だけ本物の python で動かし、ほかの子は呼ばれた記録だけ残す
FAKE_PY = """#!/bin/sh
echo "$(basename "$1")" >> "$HOME/calls.txt"
case "$1" in
  *jarvis_ui_cycle_814_815.py) exec "{python}" "$@" ;;
  *jarvis_dashboard_push.py) exit "${{FAKE_PUSH_RC:-0}}" ;;
esac
exit 0
"""

FAKE_POST = """import sys
from pathlib import Path
with (Path(__file__).resolve().parents[1] / "posted.txt").open("a", encoding="utf-8") as f:
    f.write(sys.argv[sys.argv.index("--text") + 1] + "\\n")
"""


@unittest.skipUnless(ZSH, "zsh が無い")
class RunnerPushFailureTest(unittest.TestCase):
    def run_runner(self, push_rc: int, **extra: str) -> dict:
        tmp = tempfile.TemporaryDirectory(prefix="814_runner_")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        (root / "launchd").mkdir()
        (root / "scripts").mkdir()
        shutil.copy(REPO / "launchd/dashboard_push_runner.sh", root / "launchd")
        shutil.copy(REPO / "scripts/jarvis_ui_cycle_814_815.py", root / "scripts")
        (root / "scripts/jarvis_slack_webhook_post.py").write_text(FAKE_POST, encoding="utf-8")
        py = root / "selenium_env/venv/bin/python"
        py.parent.mkdir(parents=True)
        py.write_text(FAKE_PY.format(python=sys.executable), encoding="utf-8")
        py.chmod(0o755)
        env = {"HOME": str(root), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "FAKE_PUSH_RC": str(push_rc), **extra}
        p = subprocess.run([ZSH, "-f", str(root / "launchd/dashboard_push_runner.sh")],
                           env=env, capture_output=True, text=True, timeout=120)
        logs = list((root / "Library/Logs/jarvis_dashboard").glob("push_*.log"))
        self.assertEqual(len(logs), 1)
        posted = root / "posted.txt"
        reports = list(root.glob("docs/**/814_*/logs/*_ui_cycle.md"))
        return {
            "rc": p.returncode,
            "log": logs[0].read_text(encoding="utf-8"),
            "calls": (root / "calls.txt").read_text(encoding="utf-8").split(),
            "posted": posted.read_text(encoding="utf-8") if posted.is_file() else "",
            "report": reports[0].read_text(encoding="utf-8") if reports else "",
        }

    def test_push_failure_still_checks_and_notifies(self) -> None:
        r = self.run_runner(3)
        self.assertIn("jarvis_ui_cycle_814_815.py", r["calls"])
        self.assertNotIn("jarvis_ai_usage_snapshot.py", r["calls"])
        self.assertIn("要フォロー（push失敗）", r["posted"])
        self.assertIn("今回 push exit=3", r["posted"])
        self.assertIn("今回 push: exit=3", r["report"])
        self.assertIn("# end exit=3", r["log"])
        self.assertEqual(r["rc"], 3)

    def test_success_is_unchanged(self) -> None:
        r = self.run_runner(0)
        self.assertIn("jarvis_ai_usage_snapshot.py", r["calls"])
        self.assertEqual(r["calls"][-1], "jarvis_ui_cycle_814_815.py")
        self.assertEqual(r["posted"], "")
        self.assertIn("判定: OK", r["report"])
        self.assertNotIn("今回 push", r["report"])
        self.assertIn("# end exit=0", r["log"])
        self.assertEqual(r["rc"], 0)

    def test_stop_switch_still_stops_check(self) -> None:
        r = self.run_runner(3, JARVIS_UI_CYCLE_DISABLE="1")
        self.assertNotIn("jarvis_ui_cycle_814_815.py", r["calls"])
        self.assertEqual(r["posted"], "")
        self.assertEqual(r["rc"], 3)


if __name__ == "__main__":
    unittest.main()
