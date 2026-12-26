"""jarvis_todoist_313_digest.py のテスト（子プロセス・ネットワーク・画面なし）。

外部（子スクリプト・Slack・Todoist・判断ログ）はすべて差し替え、状態ファイルは一時フォルダに置く。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_owner_decision_log as decision_log  # noqa: E402
import jarvis_todoist_313_digest as d  # noqa: E402
import jarvis_todoist_313_slack_blocks as blocks  # noqa: E402

NO_CALL = AssertionError("呼ばれてはいけない")


def _proc(rc=0, out="", err=""):
    return mock.Mock(returncode=rc, stdout=out, stderr=err)


def _item(n, kind="need_owner", title="件名"):
    return {"n": n, "lane": "apps", "task_id": f"t{n}", "title": f"{title}{n}", "kind": kind}


class SettingTests(unittest.TestCase):
    def test_no_personal_values_in_code(self):
        src = Path(d.__file__).read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotIn("松野", src)

    def test_python_setting_then_default_then_running(self):
        with tempfile.TemporaryDirectory() as t:
            py = Path(t) / "python"
            py.write_text("")
            with mock.patch.object(d, "_setting", return_value=str(py)):
                self.assertEqual(d._py(), str(py))
            with mock.patch.object(d, "_setting", return_value=""), mock.patch.object(d, "DEFAULT_PY", py):
                self.assertEqual(d._py(), str(py))
        with mock.patch.object(d, "_setting", return_value="/nonexistent/python"):
            self.assertEqual(d._py(), sys.executable)

    def test_owner_name(self):
        with mock.patch.dict(os.environ, {"OWNER_NAME": "山田"}):
            self.assertEqual(d._owner_name(), "山田")
        with mock.patch.object(d, "_setting", return_value=""):
            self.assertEqual(d._owner_name(), "オーナー")


class PureFunctionTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(d._classify("画面の表確認"), "confirm_only")
        self.assertEqual(d._classify("表確認のあと方針を決める"), "need_owner")
        self.assertEqual(d._classify("対外送信の件"), "exclude")
        self.assertEqual(d._classify("なにか"), "need_owner")

    def test_parse_select_nums(self):
        for text in ("✅1,✅3", "閉じて ✅1 ✅3", "1,3"):
            self.assertEqual(d._parse_select_nums(text), {1, 3})

    def test_short_title(self):
        self.assertEqual(d._short_title("件名 [0123abcd] · 更新 2026-01-02T03:04"), "件名")
        long = d._short_title("あ" * 60)
        self.assertEqual(long, "あ" * 46 + "…")

    def test_format_slack(self):
        self.assertIn("対象なし", d._format_slack([]))
        text = d._format_slack([_item(1), _item(2, "confirm_only")])
        self.assertIn("要判断 *1件* ／ 確認のみ 1件", text)
        self.assertIn("*✅1.* <https://app.todoist.com/app/task/t1|件名1>  _(apps)_", text)


class CollectTests(unittest.TestCase):
    def test_lane_reads_only_owner_section(self):
        out = "[オーナー確認] a1 表確認する\n[進行中] a2 作業\n[オーナー確認] a3 振込実行\nほかの行\n"
        with mock.patch.object(d, "_py", return_value="/fake/python"), \
                mock.patch.object(d.subprocess, "run", return_value=_proc(out=out)) as run:
            items = d._collect_lane("apps")
        self.assertEqual(run.call_args[0][0][0], "/fake/python")
        self.assertEqual(run.call_args[0][0][2:], ["lane", "--id", "apps"])
        self.assertEqual([(i["task_id"], i["kind"]) for i in items], [("a1", "confirm_only")])

    def test_lane_failure_is_skipped(self):
        err = io.StringIO()
        with mock.patch.object(d.subprocess, "run", return_value=_proc(1, err="boom")), redirect_stderr(err):
            self.assertEqual(d._collect_lane("apps"), [])
        self.assertIn("lane skip apps", err.getvalue())

    def test_confirm_first_then_round_robin_and_cap(self):
        def lane(name):
            rows = [{"lane": name, "title": f"{name}{i}", "kind": "need_owner"} for i in range(4)]
            if name == "b":
                rows.append({"lane": name, "title": "確認", "kind": "confirm_only"})
            return rows

        with mock.patch.object(d, "_collect_lane", side_effect=lane):
            got = d._collect(["a", "b"])
        self.assertEqual([i["title"] for i in got], ["確認", "a0", "b0", "a1", "b1"])
        self.assertEqual([i["n"] for i in got], [1, 2, 3, 4, 5])


class CompleteTaskTests(unittest.TestCase):
    def _comment(self, kind):
        env = {"OWNER_NAME": "山田", "TODOIST_313_AUTHOR": "FRIDAY"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(d, "_py", return_value="/fake/python"), \
                mock.patch.object(decision_log, "log_owner_decision") as log, \
                mock.patch.object(d.subprocess, "run", return_value=_proc(out="ok")) as run:
            r = d._complete_task(_item(1, kind), dry_run=False, reason="select=1")
        self.assertTrue(r["ok"])
        log.assert_called_once()
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[0], "/fake/python")
        self.assertEqual(cmd[cmd.index("--task-id") + 1], "t1")
        return cmd[cmd.index("--comment") + 1]

    def test_comment_uses_owner_name(self):
        self.assertTrue(self._comment("need_owner").startswith("【FRIDAY】タスク完了したよ（山田確認OK）\n"))

    def test_confirm_only_comment(self):
        self.assertTrue(self._comment("confirm_only").startswith("【FRIDAY】タスク完了したよ（確認のみクローズ）\n"))

    def test_dry_run_and_failure(self):
        with mock.patch.object(d.subprocess, "run", side_effect=NO_CALL):
            self.assertTrue(d._complete_task(_item(1), dry_run=True, reason="x")["dry_run"])
            self.assertFalse(d._complete_task({"title": "x"}, dry_run=False, reason="x")["ok"])
        with mock.patch.object(d.subprocess, "run", return_value=_proc(1, err="boom")), \
                mock.patch.object(decision_log, "log_owner_decision", side_effect=NO_CALL):
            r = d._complete_task(_item(1), dry_run=False, reason="x")
        self.assertEqual((r["ok"], r["error"]), (False, "boom"))


class PostWebhookTests(unittest.TestCase):
    URL = "https://hooks.example.invalid/SECRET"

    def test_missing_webhook_returns_2(self):
        with mock.patch.dict(os.environ, {}, clear=True), redirect_stderr(io.StringIO()):
            self.assertEqual(d._post_webhook("x"), 2)

    def test_error_message_masks_webhook(self):
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"SLACK_WEBHOOK_AI_TEAM_HUB": self.URL}, clear=True), \
                mock.patch.object(d.captain, "deliver", side_effect=ValueError(f"bad {self.URL}")), \
                redirect_stderr(err):
            self.assertEqual(d._post_webhook("x", channel="hub"), 1)
        self.assertIn("***", err.getvalue())
        self.assertNotIn("SECRET", err.getvalue())

    def test_fallback_to_report_prefixes(self):
        with mock.patch.dict(os.environ, {"SLACK_WEBHOOK_AI_TEAM_REPORT": self.URL}, clear=True), \
                mock.patch.object(d.captain, "deliver", return_value=True) as deliver, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(d._post_webhook("本文"), 0)
        self.assertEqual(deliver.call_args[0][1]["text"], "【#consult】\n本文")


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state_path = Path(tmp.name) / "state.json"
        self.out = io.StringIO()
        self.run_mock = mock.Mock(side_effect=NO_CALL)
        self.post = mock.Mock(return_value=0)
        self.hub = mock.Mock(return_value=0)
        for p in (
            mock.patch.object(d, "STATE_PATH", self.state_path),
            mock.patch.object(d.subprocess, "run", self.run_mock),
            mock.patch.object(d.urllib.request, "urlopen", side_effect=NO_CALL),
            mock.patch.object(blocks, "post_slack", self.post),
            mock.patch.object(d, "_post_webhook", self.hub),
            mock.patch.dict(os.environ, {}, clear=True),
            redirect_stdout(self.out),
            redirect_stderr(io.StringIO()),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def _seed(self):
        self.state_path.write_text(
            json.dumps({"proposals": [_item(1), _item(2, "confirm_only")]}), encoding="utf-8"
        )

    def _state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def test_digest_dry_run_saves_state_without_post(self):
        with mock.patch.object(d, "_collect", return_value=[_item(1)]):
            self.assertEqual(d.main(["--dry-run"]), 0)
        self.post.assert_not_called()
        self.assertEqual([p["task_id"] for p in self._state()["proposals"]], ["t1"])

    def test_digest_posts_and_empty_skips(self):
        with mock.patch.object(d, "_collect", return_value=[_item(1)]):
            self.assertEqual(d.main([]), 0)
        self.post.assert_called_once()
        self.post.reset_mock()
        with mock.patch.object(d, "_collect", return_value=[]):
            self.assertEqual(d.main([]), 0)
        self.post.assert_not_called()

    def test_disable_env_stops_digest(self):
        os.environ["JARVIS_TODOIST_313_DIGEST_DISABLE"] = "1"
        with mock.patch.object(d, "_collect", side_effect=NO_CALL):
            self.assertEqual(d.main([]), 0)

    def test_apply_select_dry_run(self):
        self._seed()
        self.assertEqual(d.main(["--apply", "--select", "✅1", "--dry-run"]), 0)
        self.assertIn("id=t1", self.out.getvalue())
        self.assertNotIn("id=t2", self.out.getvalue())
        self.assertEqual(self._state()["closed_ids"], [])
        self.hub.assert_not_called()

    def test_apply_needs_explicit_number(self):
        self._seed()
        for argv in (["--apply"], ["--apply", "--select", "all"], ["--apply", "--select", "9"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                d.main(argv)

    def test_auto_close_confirm_closes_only_confirm(self):
        self._seed()
        self.run_mock.side_effect = None
        self.run_mock.return_value = _proc(out="ok")
        with mock.patch.object(decision_log, "log_owner_decision"):
            self.assertEqual(d.main(["--apply", "--auto-close-confirm"]), 0)
        self.assertEqual(self._state()["closed_ids"], ["t2"])
        self.assertEqual(self.hub.call_args.kwargs["channel"], "hub")
        self.assertIn("確認のみを閉じました 1件", self.hub.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
