"""116 の #consult 投稿の同時起動ガード（Slack・DB は偽物、値は架空）。"""
from __future__ import annotations

import fcntl
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]

# 別プロセスで本物の main() を走らせる（flock はプロセスをまたいで確かめる）
CHILD = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import jarvis_mail_action_slack_post as ma

tmp = Path(sys.argv[2])
ma.POST_LOCK_PATH = tmp / "post.lock"
ma.POST_LOCK_WAIT_SEC = float(sys.argv[3])
ma.DIGEST_DEDUPE_PATH = tmp / "digest.json"
row = {"id": "fake-1", "partner": "架空", "subject": "テスト", "original_body": "架空本文", "_score": 1}
ma.load_pending_from_supabase = lambda **k: ([dict(row)], {})
ma.load_reply_wait_from_supabase = lambda **k: ([], {})
ma._sb = lambda: None
ma._bot_token = lambda: "fake"

def fake_post(payload, **k):
    with open(tmp / "posts.log", "a") as f:
        f.write(("card" if k.get("thread_ts") else "digest") + "\\n")
    time.sleep(1.0)  # 指紋を記録する前に、もう1本が追いつく時間
    return 0, "C_FAKE", "1.0"

ma.post_slack = fake_post
sys.argv = ["ma", "--from-triage"]
raise SystemExit(ma.main())
"""


def _start(tmp_path: Path, wait: float) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "SLACK_"))}
    env["SLACK_SIGNING_SECRET"] = "fake"
    return subprocess.Popen(
        [sys.executable, "-c", CHILD, str(SCRIPTS), str(tmp_path), str(wait)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _posts(tmp_path: Path) -> list[str]:
    p = tmp_path / "posts.log"
    return p.read_text().split() if p.is_file() else []


class PostLockTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)

    def test_two_concurrent_runs_post_one_set(self):
        procs = [_start(self.tmp, 60), _start(self.tmp, 60)]
        for p in procs:
            _, err = p.communicate(timeout=90)
            self.assertEqual(p.returncode, 0, err)
        self.assertEqual(sorted(_posts(self.tmp)), ["card", "digest"])

    def test_gives_up_without_posting_when_lock_stays_busy(self):
        with open(self.tmp / "post.lock", "a+") as holder:
            fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
            p = _start(self.tmp, 0.5)
            _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertIn("mail_action_slack lock:", err)
        self.assertEqual(_posts(self.tmp), [])

    def test_callers_do_not_hold_the_same_lock(self):
        # 親が持つと子が取れず、毎回待ち切れで投稿されなくなる
        for name in ("jarvis_night_triage.py", "jarvis_morning_mac_refresh.py"):
            self.assertNotIn("mail_action_t3", (SCRIPTS / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
