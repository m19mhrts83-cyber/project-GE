"""314 週次レビュー 2026-12-26 の修正の確認。"""

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_bucho_bridge_lib as lib  # noqa: E402
import jarvis_bucho_inbox_poll as poll  # noqa: E402
import jarvis_grok_slack_report_apply as report  # noqa: E402
import jarvis_hawk_send_gate_311_apply as gate  # noqa: E402
import jarvis_hawk_todoist_tasks_apply as tasks  # noqa: E402
import jarvis_kurashift_mgmt_vendor_list as ml  # noqa: E402
import jarvis_owner_decisions_weekly as wk  # noqa: E402
import jarvis_s9_candidates_apply as s9  # noqa: E402
import jarvis_todoist_318_watch_send as ws  # noqa: E402
import jarvis_weekly_review_314 as wr  # noqa: E402

JST = timezone(timedelta(hours=9))
DAY = 86400


class StaleRequestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.box = Path(tmp.name)
        self.addCleanup(mock.patch.stopall)
        env = mock.patch.dict(os.environ)
        env.start()
        os.environ.pop("JARVIS_BUCHO_REQUEST_MAX_AGE_DAYS", None)
        os.environ.pop("JARVIS_SEND_GATE_311_HAWK_APPLY_DISABLE", None)

    def put(self, name, action, age_days):
        p = self.box / name
        p.write_text(f"---\naction: {action}\n---\n\n## create\n- lane: a\n  title: t\n", encoding="utf-8")
        at = time.time() - age_days * DAY
        os.utime(p, (at, at))
        return p

    def test_age_limit(self):
        self.assertTrue(lib.is_stale_request(self.put("old.md", "x", 15)))
        self.assertFalse(lib.is_stale_request(self.put("new.md", "x", 13)))
        with mock.patch.dict(os.environ, {"JARVIS_BUCHO_REQUEST_MAX_AGE_DAYS": "0"}):
            self.assertFalse(lib.is_stale_request(self.box / "old.md"))

    def sub(self, name):
        """受信箱は box そのもの、それ以外（archive 等）は box の下。"""
        p = self.box if name == "inbox_from_grok" else self.box / name
        if name == "archive":
            p.mkdir(exist_ok=True)
        return p

    def run_main(self, mod, argv):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), contextlib.redirect_stdout(out):
            rc = mod.main()
        return rc, json.loads(out.getvalue())

    def test_todoist_apply_skips_old_and_keeps_file(self):
        old = self.put("old.md", tasks.ACTION, 40)
        self.put("new.md", tasks.ACTION, 1)
        applied = []
        with mock.patch.object(tasks, "folder", return_value=self.box), \
                mock.patch.object(tasks, "LOCK_PATH", self.box / "l" / "lock"), \
                mock.patch.object(tasks, "LEDGER_PATH", self.box / "l" / "ledger.json"), \
                mock.patch.object(tasks, "apply_file",
                                  side_effect=lambda f, **k: applied.append(f.name) or {"ok": True}):
            rc, d = self.run_main(tasks, ["--dry-run"])
        self.assertEqual((rc, applied, d["stale"]), (0, ["new.md"], ["old.md"]))
        self.assertTrue(old.exists())

    def test_send_gate_skips_old_and_keeps_file(self):
        old = self.put("old.md", gate.ACTION, 40)
        with mock.patch.object(gate, "folder", return_value=self.box), \
                mock.patch.object(gate, "enqueue_request", side_effect=AssertionError("古い依頼を回した")):
            rc, d = self.run_main(gate, ["--apply", "--archive-done", "--json"])
        self.assertEqual((rc, d["count"], d["stale"]), (0, 0, ["old.md"]))
        self.assertTrue(old.exists())

    def test_slack_report_skips_old_and_keeps_file(self):
        old = self.put("old.md", report.ACTION, 40)
        new = self.put("new.md", report.ACTION, 1)
        posted = []
        with mock.patch.object(report, "folder", side_effect=lambda n: self.sub(n)), \
                mock.patch.object(report, "INBOX_STATE_PATH", self.box / "state" / "inbox.json"), \
                mock.patch.object(report, "post_slack",
                                  side_effect=lambda ch, text, **k: posted.append(text) or {"ok": True}):
            os.environ.pop("JARVIS_GROK_SLACK_REPORT_DISABLE", None)
            # 古い依頼の確認なので #report の出し分け（アイテム885）は旧の出し方にして投稿を数える
            with mock.patch.dict(os.environ, {report.QUIET_ENV: "0"}):
                rc, d = self.run_main(report, ["--apply", "--archive-done", "--json"])
        self.assertEqual((rc, d["count"], d["stale"], len(posted)), (0, 1, ["old.md"], 1))
        self.assertEqual(d["items"][0]["file"], "new.md")
        self.assertTrue(old.exists())
        self.assertFalse(new.exists())

    def test_s9_candidates_skips_old_and_keeps_file(self):
        inbox = self.sub("inbox")
        inbox.mkdir()
        for name, age in (("old.md", 40), ("new.md", 1)):
            p = inbox / name
            p.write_text(f"---\naction: {s9.ACTION}\n---\n\n## 1. ダミー{name[:3]}\n"
                         f"- 連絡経路: {name[:3]}@{name[:3]}.example.com\n", encoding="utf-8")
            at = time.time() - age * DAY
            os.utime(p, (at, at))
        added = []
        os.environ["JARVIS_GROK_SNAPSHOT"] = "0"
        os.environ.pop("JARVIS_S9_CANDIDATES_AUTO_APPLY", None)
        with mock.patch.object(s9, "folder", return_value=inbox), \
                mock.patch.object(s9, "STATE_DIR", self.box / "state"), \
                mock.patch.object(s9, "_post", side_effect=AssertionError("投稿しない")), \
                mock.patch.object(ml, "load_list", return_value={"vendors": []}), \
                mock.patch.object(ml, "merge_append",
                                  side_effect=lambda rows, **k: added.extend(rows) or {"added": len(rows)}):
            rc, d = self.run_main(s9, ["--apply", "--archive-done", "--json"])
        self.assertEqual((rc, d["files"], d["stale"]), (0, ["new.md"], ["old.md"]))
        self.assertEqual([r["name"] for r in added], ["ダミーnew"])
        self.assertTrue((inbox / "old.md").exists())
        self.assertFalse((inbox / "new.md").exists())

    def test_poll_passes_s9_stale(self):
        out = json.dumps({"ok": True, "files": [], "stale": ["old.md"]})
        with mock.patch.object(poll.subprocess, "run",
                               return_value=mock.Mock(returncode=0, stdout=out, stderr="")):
            r = poll.apply_s9_candidates()
        self.assertEqual((r["files"], r["stale"]), (0, ["old.md"]))

    def test_poll_shows_reason_from_child_json(self):
        parsed = {"ok": True, "reports": [{"ok": False, "results": [
            {"ok": True}, {"ok": False, "stderr": "ERROR: 許可されないラベル"}]}]}
        self.assertEqual(poll._fail_reason(parsed), "ERROR: 許可されないラベル")
        self.assertEqual(poll._fail_reason({"ok": True}), "")
        self.assertIn("1 件", poll._stale_note({"stale": ["a"]}))
        self.assertEqual(poll._stale_note({}), "")


class ReplyCheckIntervalTest(unittest.TestCase):
    def test_due_only_after_interval(self):
        now = datetime(2026, 12, 26, 10, 0, tzinfo=JST)
        with tempfile.TemporaryDirectory() as d:
            st = Path(d)
            self.assertTrue(ws.replies_due(st, now, 12))  # 印が無ければ読みに行く
            ws.mark_replies_checked(st, now)
            self.assertFalse(ws.replies_due(st, now + timedelta(minutes=10), 12))
            self.assertTrue(ws.replies_due(st, now + timedelta(days=1), 12))
            (st / "todoist_318" / ws.REPLIES_CHECKED_NAME).write_text("{}", encoding="utf-8")
            self.assertTrue(ws.replies_due(st, now, 12))

    def test_check_sleeps_after_replies_were_read(self):
        with tempfile.TemporaryDirectory() as d:
            st = Path(d)
            now = datetime(2026, 12, 26, 10, 0, tzinfo=JST)
            mark = {"sent_at": now.isoformat(), "ref": "slack:T:D::1"}
            ws.wa_write(st, {"wa-0000000000000001": mark})
            args = ["--state-dir", str(st), "check"]
            with mock.patch.object(ws, "_now", return_value=now), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ws.main(args), 0)
                ws.cmd_replies(st, read=lambda ref: (0, ""), insert=lambda r: "ok", now=now,
                               read_place=lambda ref: (0, ""))
                self.assertEqual(ws.main(args), 1)


class WeeklyFactsTest(unittest.TestCase):
    def test_tests_do_not_get_private_env(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "env"
            f.write_text("A_KEY=1\nexport B_KEY='x y'\n# C_KEY=2\nPATH=/x\n", encoding="utf-8")
            got = wr.tests_env({"A_KEY": "1", "B_KEY": "x", "C_KEY": "2", "PATH": "/bin"}, f)
        self.assertEqual(got, {"C_KEY": "2", "PATH": "/bin"})

    def test_ai_call_false_positives(self):
        for ln in ("unset ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY",
                   '    """`claude -p` の起動行。',
                   '"source": "https://registry.npmjs.org/@anthropic-ai%2Fclaude-code/latest",'):
            self.assertFalse(wr.is_ai_call_line(ln), ln)
        self.assertTrue(wr.is_ai_call_line('cmd = f\'claude -p "{prompt}"\''))
        self.assertTrue(wr.is_ai_call_line("client = anthropic.Anthropic()"))


class MachineRowsTest(unittest.TestCase):
    def test_sync_marks_and_unseen_are_not_decisions(self):
        rows = [
            {"surface": "watch_ask_sync", "action": "item_closed"},
            {"surface": "ai_usage_watch", "action": "alert"},
            {"surface": "triage", "action": "unseen", "employee": "116"},
            {"surface": "ai_usage_watch", "action": "done"},
            {"surface": "triage", "action": "skipped", "employee": "116"},
        ]
        kept, machine = wk.split_machine(rows)
        self.assertEqual([r["action"] for r in kept], ["done", "skipped"])
        self.assertEqual(len(machine), 3)
        self.assertIn("未判断 1 件", wk.machine_note(machine, [])[0])


if __name__ == "__main__":
    unittest.main()
