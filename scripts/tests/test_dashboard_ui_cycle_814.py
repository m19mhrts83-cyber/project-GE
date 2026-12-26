#!/usr/bin/env python3
"""814 の本番の点検: 異常の時だけ #ops（Q2・Q3・Q4・Q6・Q8）（値は架空・送信なし・外部の読み書きなし）。"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_ui_cycle_814 as c  # noqa: E402
from jarvis_slack_webhook_post import ensure_signal  # noqa: E402

NOW = datetime(2030, 1, 10, 12, 35, tzinfo=c.trial.JST)
GOOD = '{"triage": 3}\n# push: ok\n# end exit=0\n'


def meta(**ages: float) -> dict[str, str]:
    return {s["key"]: (NOW - timedelta(hours=ages.get(s["id"], 1))).isoformat() for s in c.trial.SCREENS}


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.logs = self.dir / "push"
        self.logs.mkdir()
        self.state = self.dir / "state"
        for n in range(3):
            self.write_log(n)
        self.team = self.dir / "team.json"
        self.team.write_text(json.dumps({"checked_at": (NOW - timedelta(days=1)).isoformat()}), encoding="utf-8")

    def write_log(self, n: int, text: str = GOOD) -> Path:
        p = self.logs / f"push_{NOW - timedelta(days=n):%Y%m%d}_123005.log"
        p.write_text(text, encoding="utf-8")
        return p

    def run_main(self, *argv: str, ages: dict | None = None, data: object = "fresh",
                 post_rc: int = 0, post: object = None) -> tuple[int, list[str]]:
        """本物の main を、時刻・場所・読み取り・投稿だけ差し替えて回す。"""
        got = (meta(**(ages or {})), "ok") if data == "fresh" else (None, "読めない:URLError")
        with mock.patch.object(c, "LOG_DIR", self.dir / "report"), \
                mock.patch.object(c.trial, "DEFAULT_PUSH_LOG_DIR", self.logs), \
                mock.patch.object(c.trial, "AGENT_TEAM_STATE", self.team), \
                mock.patch.object(c.trial, "now_jst", return_value=NOW), \
                mock.patch.object(c.outer, "fetch_sync_meta", return_value=got), \
                mock.patch.object(c, "agent_team_on_main", return_value=None), \
                mock.patch.object(c, "post_ops", return_value=post_rc, side_effect=post) as posts, \
                mock.patch.dict(os.environ, {"JARVIS_UI_CYCLE_DISABLE": ""}), \
                redirect_stdout(io.StringIO()):
            rc = c.main(["--state-dir", str(self.state), *argv])
        return rc, [x.args[0] for x in posts.call_args_list]

    def known(self) -> dict:
        p = self.state / c.trial.KNOWN_HOLES_FILE
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


class UiCycle814Test(Base):
    def test_normal_day_posts_nothing_and_records(self) -> None:
        self.assertEqual(self.run_main("--post"), (0, []))
        latest = json.loads((self.state / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual((latest["mode"], latest["status"]), ("operate", "ok"))

    def test_running_log_is_not_a_hole(self) -> None:
        current = self.write_log(0, "# start\n")
        self.assertEqual(self.run_main("--post", "--current-log", str(current)), (0, []))

    def test_new_hole_posts_once_then_known_is_silent(self) -> None:
        self.write_log(1, "")
        _, posted = self.run_main("--post")
        self.assertIn("push ログ empty", posted[0])
        self.assertLessEqual(len(ensure_signal(posted[0], "ops").splitlines()), 5)
        self.assertEqual(self.run_main("--post"), (0, []))

    def test_failed_post_keeps_hole_new(self) -> None:
        self.write_log(1, "")
        rc, _ = self.run_main("--post", post_rc=1)
        self.assertEqual((rc, self.known()), (1, {}))
        self.assertEqual(len(self.run_main("--post")[1]), 1)

    def test_run_without_post_keeps_hole_new(self) -> None:
        self.write_log(1, "")
        self.assertEqual(self.run_main()[1], [])
        self.assertEqual(self.known(), {})

    def test_push_failure_is_said_once(self) -> None:
        current = self.write_log(0, "# start\n")
        rc, posted = self.run_main("--post", "--push-rc", "3", "--current-log", str(current))
        self.assertEqual(rc, 3)
        self.assertIn("今回 push exit=3", posted[0])
        self.assertNotIn("bad_exit", posted[0])
        current.write_text("# start\n# end exit=3\n", encoding="utf-8")
        self.assertEqual(self.run_main("--post"), (0, []))

    def test_screen_limits(self) -> None:
        self.assertIn("watch", self.run_main("--post", ages={"watch": 31})[1][0])
        self.assertEqual(self.run_main("--post", ages={"finance": 47})[1], [])
        self.assertEqual(len(self.run_main("--post", ages={"finance": 49})[1]), 1)

    def test_unreadable_screens_post(self) -> None:
        self.assertIn("読めない", self.run_main("--post", data=None)[1][0])

    def test_unreadable_push_log_folder_posts(self) -> None:
        self.logs = self.dir / "nope"
        self.assertIn("フォルダが読めない", self.run_main("--post")[1][0])

    def test_unreadable_agent_team_posts(self) -> None:
        self.team.write_text("{", encoding="utf-8")
        self.assertIn("agentTeamSyncState", self.run_main("--post")[1][0])

    def test_newer_main_copy_covers_a_lagging_checkout(self) -> None:
        self.team.write_text(json.dumps({"checked_at": (NOW - timedelta(days=30)).isoformat()}), encoding="utf-8")
        r = c.evaluate(NOW, 0, self.state, {}, log_dir=self.logs, agent_team_path=self.team,
                       fetch_meta=lambda _: (meta(), "ok"),
                       fallback=lambda: {"checked_at": (NOW - timedelta(days=1)).isoformat()})
        self.assertEqual(r["problems"], [])

    def test_post_timeout_returns_nonzero(self) -> None:
        with mock.patch.object(c.subprocess, "run", side_effect=c.subprocess.TimeoutExpired("post", 60)), \
                redirect_stderr(io.StringIO()):
            self.assertNotEqual(c.post_ops("x"), 0)

    def test_post_timeout_still_records(self) -> None:
        self.write_log(1, "")
        real = c.post_ops
        timeout = c.subprocess.TimeoutExpired("post", 60)
        with mock.patch.object(c.subprocess, "run", side_effect=timeout), redirect_stderr(io.StringIO()):
            rc, _ = self.run_main("--post", post=real)
        self.assertEqual((rc, self.known()), (1, {}))
        self.assertTrue((self.state / "latest.json").is_file())
        self.assertEqual(len(list((self.dir / "report").glob("*.md"))), 1)

    def test_write_failure_posts_the_error_type(self) -> None:
        with mock.patch.object(c.trial, "save_run", side_effect=PermissionError("/secret/path")):
            rc, posted = self.run_main("--post")
        self.assertEqual((rc, len(posted)), (1, 1))
        self.assertIn("記録の書き込みに失敗（PermissionError）", posted[0])
        self.assertNotIn("secret", posted[0])

    def test_alert_is_at_most_five_lines(self) -> None:
        old = {s["id"]: 99 for s in c.trial.SCREENS}
        _, posted = self.run_main("--post", "--push-rc", "1", ages=old)
        delivered = ensure_signal(posted[0], "ops")  # 投稿側が「判定:」の行を足した形
        self.assertEqual(len(delivered.splitlines()), 5)
        self.assertIn("ほか", posted[0])

    def test_broken_check_still_posts(self) -> None:
        with mock.patch.object(c, "evaluate", side_effect=KeyError("x")):
            rc, posted = self.run_main("--post")
        self.assertEqual(rc, 1)
        self.assertIn("点検そのものが失敗", posted[0])

    def test_dry_run_writes_and_posts_nothing(self) -> None:
        self.write_log(1, "")
        self.assertEqual(self.run_main("--dry-run", "--post"), (0, []))
        self.assertFalse(self.state.exists())
        self.assertFalse((self.dir / "report").exists())


if __name__ == "__main__":
    unittest.main()
