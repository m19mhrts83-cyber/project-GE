"""jarvis_todoist_conv_status_propose.py のテスト（子プロセス・ネットワーク・画面なし）。

子スクリプト（Todoist）は差し替え、状態ファイルは一時フォルダに置く。題はすべて架空。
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
import jarvis_todoist_conv_status_propose as m  # noqa: E402

SIGNALS = {
    "status_signals": {
        "partner_done": ["対応完了", "済みました"],
        "bulk_close": ["まとめて完了して"],
    }
}
LANE_OUT = """lane=apps project=架空 tasks=5
  [未着手] t1 見積の依頼
  [進行中] t2 画面の直し
  [オーナー確認] t3 表の確認
  [HOLD] t4 保留の件
  [完了] t5 済んだ件
"""


def _proc(rc=0, out="", err=""):
    return mock.Mock(returncode=rc, stdout=out, stderr=err)


class SettingTests(unittest.TestCase):
    def test_no_personal_path_in_code(self):
        self.assertNotIn("/Users/", Path(m.__file__).read_text(encoding="utf-8"))

    def test_python_setting_then_default_then_running(self):
        with tempfile.TemporaryDirectory() as t:
            py = Path(t) / "python"
            py.write_text("")
            with mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": str(py)}):
                self.assertEqual(m._py(), str(py))
            with mock.patch.object(m, "_setting", return_value=""), mock.patch.object(m, "DEFAULT_PY", py):
                self.assertEqual(m._py(), str(py))
        with mock.patch.object(m, "_setting", return_value="/nonexistent/python"):
            self.assertEqual(m._py(), sys.executable)


class MatchKindTests(unittest.TestCase):
    def test_signals_and_soft_variants(self):
        for text, kind in (
            ("まとめて完了してください", "bulk_close"),
            ("全部もう終わりで", "bulk_close"),
            ("工事は済みました", "partner_done"),
            ("作業が完了いたしました", "partner_done"),
            ("明日うかがいます", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(m._match_kind(text, SIGNALS), kind)

    def test_repo_signal_file(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML なし")
        signals = m._load_yaml()
        self.assertEqual(m._match_kind("全部終わりでいいよ", signals), "bulk_close")
        self.assertEqual(m._match_kind("対応完了の連絡がありました", signals), "partner_done")


class CommandTests(unittest.TestCase):
    """子スクリプトの呼び出しはすべて self.calls に控える。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.state = self.tmp / "state" / "conv.json"
        self.calls: list[list[str]] = []
        self.lane_proc = _proc(out=LANE_OUT)
        self.out, self.err = io.StringIO(), io.StringIO()

        def run(cmd, **_):
            self.assertEqual(cmd[:2], ["/fake/python", str(m.API)])
            self.calls.append(cmd[2:])
            return self.lane_proc if cmd[2] == "lane" else _proc()

        for p in (
            mock.patch.object(m, "STATE", self.state),
            mock.patch.object(m, "_load_yaml", return_value=SIGNALS),
            mock.patch.object(m, "_py", return_value="/fake/python"),
            mock.patch.object(m.subprocess, "run", side_effect=run),
            redirect_stdout(self.out),
            redirect_stderr(self.err),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def _main(self, *argv, stdin=""):
        with mock.patch.object(sys, "argv", ["prog", *argv]), mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            return m.main()

    def _saved(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def _writes(self):
        return [c for c in self.calls if c[0] != "lane"]

    def test_partner_done_proposes_open_tasks_only(self):
        self.assertEqual(self._main("--text", "対応完了です", "--lane", "apps"), 0)
        self.assertEqual(self.calls, [["lane", "--id", "apps"]])
        self.assertEqual(
            [(p["task_id"], p["kind"]) for p in self._saved()["last_proposals"]],
            [("t1", "owner_confirm"), ("t2", "owner_confirm")],
        )

    def test_bulk_close_proposes_owner_confirm_section_only(self):
        self.assertEqual(self._main("--text", "まとめて完了して", "--lane", "apps"), 0)
        self.assertEqual(
            [(p["task_id"], p["kind"]) for p in self._saved()["last_proposals"]], [("t3", "complete")]
        )
        self.assertEqual(self._writes(), [])

    def test_default_lanes(self):
        self._main("--text", "対応完了です")
        self.assertEqual([c[2] for c in self.calls], m.DEFAULT_LANES)

    def test_no_signal_reads_nothing(self):
        self.assertEqual(self._main("--text", "明日うかがいます"), 0)
        self.assertEqual(self.calls, [])
        self.assertEqual(self._saved()["last_proposals"], [])

    def test_lane_failure_gives_no_proposal(self):
        self.lane_proc = _proc(1, err="boom")
        self.assertEqual(self._main("--text", "対応完了です", "--lane", "apps"), 0)
        self.assertIn("boom", self.err.getvalue())
        self.assertIn("候補なし", self.out.getvalue())

    def test_apply_with_dry_run_does_not_write(self):
        self.assertEqual(
            self._main("--text", "対応完了です", "--lane", "apps", "--apply", "--select", "1", "--dry-run"), 0
        )
        self.assertEqual(self._writes(), [])

    def test_apply_owner_confirm_moves_and_comments_selected_only(self):
        self.assertEqual(self._main("--text", "対応完了です", "--lane", "apps", "--apply", "--select", "2,9"), 0)
        move, comment = self._writes()
        self.assertEqual(
            move, ["update-status", "--task-id", "t2", "--lane", "apps", "--status", "オーナー確認"]
        )
        self.assertEqual(comment[:3], ["comment", "--task-id", "t2"])
        self.assertIn("skip invalid select=9", self.err.getvalue())
        self.assertEqual([(a["n"], a["select"]) for a in self._saved()["applied"]], [(1, [2, 9])])

    def test_apply_bulk_close_completes(self):
        self.assertEqual(self._main("--text", "まとめて完了して", "--lane", "apps", "--apply", "--select", "1"), 0)
        (done,) = self._writes()
        self.assertEqual(done[:5], ["complete-task", "--lane", "apps", "--task-id", "t3"])

    def test_missing_input_returns_2(self):
        self.assertEqual(self._main(), 2)
        self.assertEqual(self._main("--text", "対応完了です", "--lane", "apps", "--apply"), 2)
        self.assertEqual(self._writes(), [])

    def test_text_from_file_and_stdin_and_json(self):
        f = self.tmp / "talk.txt"
        f.write_text("対応完了です\n", encoding="utf-8")
        self.assertEqual(self._main("--from-file", str(f), "--lane", "apps", "--json"), 0)
        last = self.out.getvalue().strip().splitlines()[-1]
        self.assertEqual(len(json.loads(last)["proposals"]), 2)
        self.assertEqual(self._main("--lane", "apps", stdin="まとめて完了して"), 0)
        self.assertEqual(self._saved()["last_text"], "まとめて完了して")


if __name__ == "__main__":
    unittest.main()
