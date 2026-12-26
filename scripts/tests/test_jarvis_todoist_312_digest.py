"""jarvis_todoist_312_digest.py のテスト（子プロセス・ネットワーク・画面なし）。

外部（子スクリプト・Slack・Todoist）はすべて差し替え、状態ファイルは一時フォルダに置く。
"""
from __future__ import annotations

import argparse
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
import jarvis_todoist_312_digest as d  # noqa: E402


def _ns(**kw):
    base = dict(
        dry_run=False, skip_sb=False, skip_genmail=False, mine_only=False, limit=d.MAX_L1,
        post_empty=False, dismiss=None, apply=False, select=None, i_confirm_all=False,
        url_buttons=False, force_webhook=False,
    )
    base.update(kw)
    return argparse.Namespace(**base)


class TmpStateMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self._tmp.name) / "state.json"
        self._p = mock.patch.object(d, "STATE_PATH", self.state_path)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))


class PythonPathTests(unittest.TestCase):
    def test_no_home_absolute_path_in_code(self):
        src = Path(d.__file__).read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)

    def test_setting_wins_when_file_exists(self):
        with tempfile.TemporaryDirectory() as t:
            py = Path(t) / "python"
            py.write_text("")
            with mock.patch.object(d, "_setting", return_value=str(py)):
                self.assertEqual(d._py(), str(py))

    def test_missing_falls_back_to_running_python(self):
        with mock.patch.object(d, "_setting", return_value="/nonexistent/python"):
            self.assertEqual(d._py(), sys.executable)
        with mock.patch.object(d, "_setting", return_value=""), \
                mock.patch.object(d, "DEFAULT_PY", Path("/nonexistent/default")):
            self.assertEqual(d._py(), sys.executable)

    def test_setting_reads_env(self):
        with mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": "/x/py"}):
            self.assertEqual(d._setting("JARVIS_PYTHON_MAC"), "/x/py")


class PureFunctionTests(unittest.TestCase):
    def test_humanize_date(self):
        self.assertEqual(d._humanize_date("二千二十六年十月三十一日まで"), "2026/10/31まで")
        self.assertEqual(d._humanize_date("二千二十六年十月"), "2026年10月")

    def test_clean_and_short_title(self):
        self.assertEqual(d._clean_title("  見積を出す — 状況: 未着手。"), "見積を出す")
        t = d._short_title("あ" * 60)
        self.assertTrue(t.endswith("…"))
        self.assertLessEqual(len(t), 44)

    def test_merge_dedupes_skips_dismissed_and_limits(self):
        items = [{"title": "A"}, {"title": " a "}, {"title": ""}, {"title": "B"}, {"title": "C"}, {"title": "D"}]
        out = d._merge(items, max_items=2, dismissed={"b"})
        self.assertEqual([x["title"] for x in out], ["A", "C"])
        self.assertEqual([x["n"] for x in out], [1, 2])

    def test_active_dismissed_only_recent(self):
        now = datetime.now(d.JST)
        state = {"dismissed": [
            {"key": "new", "at": now.isoformat()},
            {"key": "old", "at": (now - timedelta(days=30)).isoformat()},
            {"key": "bad", "at": "not-a-date"},
        ]}
        self.assertEqual(d._active_dismissed(state), {"new"})

    def test_format_slack_empty_and_items(self):
        self.assertIn("候補なし", d._format_slack([]))
        txt = d._format_slack([{"n": 1, "title": "テスト", "project_url": "https://example.test/m"}])
        self.assertIn("*1.* テスト · <https://example.test/m|会議>", txt)

    def test_run_json_takes_last_object_after_logs(self):
        proc = mock.Mock(returncode=0, stdout='log line\n{"ok": true}\n', stderr="")
        with mock.patch.object(d.subprocess, "run", return_value=proc):
            self.assertEqual(d._run_json(["x"]), {"ok": True})
        bad = mock.Mock(returncode=3, stdout="", stderr="boom")
        with mock.patch.object(d.subprocess, "run", return_value=bad):
            with self.assertRaises(RuntimeError):
                d._run_json(["x"])


class CollectTests(unittest.TestCase):
    def test_genmail_uses_configured_python(self):
        seen = {}

        def fake(cmd):
            seen["cmd"] = cmd
            return {"proposals": [{"title": "T", "summary": "s", "fingerprint": "f"}]}

        with mock.patch.object(d, "_py", return_value="/fake/python"), \
                mock.patch.object(d, "_run_json", side_effect=fake):
            out = d._collect_genmail()
        self.assertEqual(seen["cmd"][0], "/fake/python")
        self.assertEqual(out[0]["origin"], "genmail")

    def test_genmail_failure_is_skipped(self):
        err = io.StringIO()
        with mock.patch.object(d, "_run_json", side_effect=RuntimeError("x")), redirect_stderr(err):
            self.assertEqual(d._collect_genmail(), [])
        self.assertIn("genmail_propose skip", err.getvalue())


class CreateTaskTests(unittest.TestCase):
    def test_dry_run_builds_title_without_subprocess(self):
        with mock.patch.object(d.subprocess, "run", side_effect=AssertionError("no call")):
            r = d._create_task({"title": "見積を出す。", "lane": "ai_raimo"}, dry_run=True)
        self.assertEqual(r["title"], "[312][ai_raimo] 見積を出す")

    def test_real_create_calls_api_with_args(self):
        proc = mock.Mock(returncode=0, stdout='{"ok": true, "id": "123"}\n', stderr="")
        with mock.patch.object(d, "_py", return_value="/fake/python"), \
                mock.patch.object(d.subprocess, "run", return_value=proc) as run:
            r = d._create_task({"title": "T", "lane": "properties", "origin": "sb"}, dry_run=False)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[0], "/fake/python")
        self.assertIn("create-task", cmd)
        self.assertEqual(cmd[cmd.index("--lane") + 1], "ai_raimo")
        self.assertEqual(cmd[cmd.index("--label") + 1], "SecondBrain,quick")
        self.assertEqual(r["id"], "123")


class PostConsultTests(unittest.TestCase):
    def test_missing_webhook_returns_2(self):
        with mock.patch.dict(os.environ, {}, clear=True), redirect_stderr(io.StringIO()):
            self.assertEqual(d._post_consult("x"), 2)

    def test_error_message_masks_webhook(self):
        secret = "https://hooks.example.invalid/SECRET"
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"SLACK_WEBHOOK_AI_TEAM_CONSULT": secret}, clear=True), \
                mock.patch.object(d.captain, "deliver", side_effect=ValueError(f"bad url {secret}")), \
                redirect_stderr(err):
            self.assertEqual(d._post_consult("x"), 1)
        self.assertNotIn("SECRET", err.getvalue())

    def test_fallback_to_report_prefixes(self):
        sent = {}
        with mock.patch.dict(os.environ, {"SLACK_WEBHOOK_AI_TEAM_REPORT": "https://hooks.example.invalid/r"}, clear=True), \
                mock.patch.object(d.captain, "deliver", side_effect=lambda u, p, k: sent.update(p) or True), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(d._post_consult("本文"), 0)
        self.assertTrue(sent["text"].startswith("【#consult】"))


class CommandTests(TmpStateMixin, unittest.TestCase):
    def test_digest_dry_run_saves_state_and_does_not_post(self):
        with mock.patch.object(d, "_collect_sb", return_value=[{"title": "A", "origin": "sb"}]), \
                mock.patch.object(d, "_collect_genmail", return_value=[{"title": "B", "origin": "genmail"}]), \
                mock.patch.object(d, "_post_consult", side_effect=AssertionError("no post")), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(d.cmd_digest(_ns(dry_run=True)), 0)
        st = self.state()
        self.assertEqual([p["title"] for p in st["proposals"]], ["A", "B"])
        self.assertTrue(st["last_digest_at"])

    def test_digest_zero_candidates_skips_post(self):
        with mock.patch.object(d, "_collect_sb", return_value=[]), \
                mock.patch.object(d, "_collect_genmail", return_value=[]), \
                mock.patch.object(d, "_post_consult", side_effect=AssertionError("no post")), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(d.cmd_digest(_ns()), 0)

    def _seed(self):
        self.state_path.write_text(json.dumps({"proposals": [
            {"n": 1, "title": "A", "lane": "ai_raimo"},
            {"n": 2, "title": "B", "lane": "ai_raimo"},
        ]}), encoding="utf-8")

    def test_apply_select_dry_run(self):
        self._seed()
        out = io.StringIO()
        with mock.patch.object(d.subprocess, "run", side_effect=AssertionError("no call")), redirect_stdout(out):
            self.assertEqual(d.cmd_apply(_ns(apply=True, select="2", dry_run=True)), 0)
        self.assertIn("[312][ai_raimo] B", out.getvalue())
        self.assertNotIn("[312][ai_raimo] A", out.getvalue())

    def test_apply_all_requires_confirm(self):
        self._seed()
        with self.assertRaises(SystemExit):
            d.cmd_apply(_ns(apply=True, select="all"))

    def test_apply_records_created_ids(self):
        self._seed()
        with mock.patch.object(d, "_create_task", return_value={"ok": True, "id": "9", "lane": "x", "title": "t"}), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(d.cmd_apply(_ns(apply=True, select="1")), 0)
        self.assertEqual(self.state()["created_ids"], ["9"])

    def test_dismiss_moves_to_dismissed(self):
        self._seed()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(d.cmd_dismiss(_ns(dismiss="1")), 0)
        st = self.state()
        self.assertEqual([p["n"] for p in st["proposals"]], [2])
        self.assertEqual(st["dismissed"][0]["key"], "a")

    def test_main_disable_env_stops_digest(self):
        with mock.patch.dict(os.environ, {"JARVIS_TODOIST_312_DIGEST_DISABLE": "1"}), \
                mock.patch.object(d, "cmd_digest", side_effect=AssertionError("no digest")), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(d.main([]), 0)


if __name__ == "__main__":
    unittest.main()
