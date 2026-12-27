#!/usr/bin/env python3
"""814 Q3=A: push が落ちた日も点検と #ops の知らせまで届く。

本物の runner と点検スクリプトを一時フォルダへ写して動かす。
push などの子と Slack 投稿は偽物なので、送信・外部の読み書きはしない。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ZSH = shutil.which("zsh")

# 点検と、点検が呼ぶ投稿（偽物）だけ本物の python で動かし、ほかの子は呼ばれた記録だけ残す
FAKE_PY = """#!/bin/sh
echo "$(basename "$1")" >> "$HOME/calls.txt"
case "$1" in
  *jarvis_ui_cycle_814.py|*jarvis_ui_cycle_814_815.py|*jarvis_slack_webhook_post.py) exec "{python}" "$@" ;;
  *jarvis_dashboard_push.py) sleep "${{FAKE_PUSH_SLEEP:-0}}"; exit "${{FAKE_PUSH_RC:-0}}" ;;
esac
exit 0
"""

FAKE_POST = """import sys
from pathlib import Path
with (Path(__file__).resolve().parents[1] / "posted.txt").open("a", encoding="utf-8") as f:
    f.write(sys.argv[sys.argv.index("--text") + 1] + "\\n")
"""

CYCLES = ["jarvis_ui_cycle_814.py", "jarvis_ui_cycle_814_815.py"]


class FakeSyncMeta(BaseHTTPRequestHandler):
    """手元だけの偽 sync_meta。全画面が1時間前（架空の値）。"""

    def do_GET(self) -> None:  # noqa: N802
        at = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        body = json.dumps([{"key": f"{i}_pushed_at", "updated_at": at}
                           for i in ("triage", "watch", "cards", "finance", "subscriptions")]).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@unittest.skipUnless(ZSH, "zsh が無い")
class RunnerPushFailureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSyncMeta)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def run_runner(self, push_rc: int, **extra: str) -> dict:
        tmp = tempfile.TemporaryDirectory(prefix="814_runner_")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        (root / "launchd").mkdir()
        (root / "scripts").mkdir()
        shutil.copy(REPO / "launchd/dashboard_push_runner.sh", root / "launchd")
        for name in CYCLES + ["jarvis_dashboard_trial_814.py", "jarvis_dashboard_outer_watch_814.py"]:
            shutil.copy(REPO / "scripts" / name, root / "scripts")
        (root / "scripts/jarvis_slack_webhook_post.py").write_text(FAKE_POST, encoding="utf-8")
        # 814 の点検が読む分: 前の2日の完走ログと /agent-team の同期の時刻（架空の値）
        push_logs = root / "Library/Logs/jarvis_dashboard"
        push_logs.mkdir(parents=True)
        for n in (1, 2):
            (push_logs / f"push_{datetime.now() - timedelta(days=n):%Y%m%d}_123005.log").write_text(
                "# end exit=0\n", encoding="utf-8")
        team = root / "apps/jarvis-dashboard/data/agentTeamSyncState.json"
        team.parent.mkdir(parents=True)
        team.write_text(json.dumps({"checked_at": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
        py = root / "selenium_env/venv/bin/python"
        py.parent.mkdir(parents=True)
        py.write_text(FAKE_PY.format(python=sys.executable), encoding="utf-8")
        py.chmod(0o755)
        env = {"HOME": str(root), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "FAKE_PUSH_RC": str(push_rc), "NO_PROXY": "127.0.0.1",
               "JARVIS_SUPABASE_URL": f"http://127.0.0.1:{self.server.server_port}",
               "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy", **extra}
        p = subprocess.run([ZSH, "-f", str(root / "launchd/dashboard_push_runner.sh")],
                           env=env, capture_output=True, text=True, timeout=120)
        today = f"{datetime.now():%Y%m%d}"
        logs = list(push_logs.glob(f"push_{today}_*.log"))
        self.assertEqual(len(logs), 1)
        posted = root / "posted.txt"
        reports = {n: list(root.glob(f"docs/**/{n}_*/logs/*_ui_cycle.md")) for n in ("814", "815")}
        return {
            "rc": p.returncode,
            "log": logs[0].read_text(encoding="utf-8"),
            "calls": (root / "calls.txt").read_text(encoding="utf-8").split(),
            "posted": posted.read_text(encoding="utf-8") if posted.is_file() else "",
            **{f"report{n}": f[0].read_text(encoding="utf-8") if f else "" for n, f in reports.items()},
        }

    def test_push_failure_still_checks_and_notifies(self) -> None:
        r = self.run_runner(3)
        self.assertEqual([c for c in r["calls"] if c in CYCLES], CYCLES)
        self.assertNotIn("jarvis_ai_usage_snapshot.py", r["calls"])
        self.assertIn("要フォロー（push失敗）", r["posted"])
        self.assertIn("今回 push exit=3", r["posted"])
        self.assertIn("【ops】814 Dash更新", r["posted"])
        self.assertIn("【ops】815 KURASHIFT更新", r["posted"])
        self.assertIn("今回 push: exit=3", r["report814"])
        self.assertIn("今回 push: exit=3", r["report815"])
        self.assertIn("# end exit=3", r["log"])
        self.assertEqual(r["rc"], 3)

    @unittest.skipUnless(Path("/usr/bin/timeout").exists(), "/usr/bin/timeout が無い")
    def test_hung_push_is_cut_and_checks_run(self) -> None:
        r = self.run_runner(0, FAKE_PUSH_SLEEP="60", DASH_PUSH_LIMIT_SEC="2")
        self.assertEqual([c for c in r["calls"] if c in CYCLES], CYCLES)
        self.assertIn("# time limit 2s: jarvis_dashboard_push.py", r["log"])
        self.assertIn("今回 push exit=124", r["posted"])
        self.assertIn("# end exit=124", r["log"])
        self.assertEqual(r["rc"], 124)

    def test_success_is_unchanged(self) -> None:
        r = self.run_runner(0)
        self.assertIn("jarvis_ai_usage_snapshot.py", r["calls"])
        self.assertEqual(r["calls"][-2:], CYCLES)
        self.assertEqual(r["posted"], "")
        for key in ("report814", "report815"):
            self.assertIn("判定: OK", r[key])
            self.assertNotIn("今回 push", r[key])
        self.assertIn("画面の鮮度: 5/5 件OK", r["report814"])
        self.assertNotIn("814", r["report815"])
        self.assertIn("# end exit=0", r["log"])
        self.assertEqual(r["rc"], 0)

    def test_stop_switch_still_stops_check(self) -> None:
        r = self.run_runner(3, JARVIS_UI_CYCLE_DISABLE="1")
        self.assertFalse(set(CYCLES) & set(r["calls"]))
        self.assertEqual(r["posted"], "")
        self.assertEqual(r["rc"], 3)


if __name__ == "__main__":
    unittest.main()
