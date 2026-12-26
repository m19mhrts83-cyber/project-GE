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
from datetime import datetime, timedelta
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
        self.fail: set[tuple[str, str]] = set()  # (子コマンド, task_id) は失敗させる
        self.out, self.err = io.StringIO(), io.StringIO()

        def run(cmd, **_):
            self.assertEqual(cmd[:2], ["/fake/python", str(m.API)])
            self.calls.append(cmd[2:])
            if cmd[2] == "lane":
                return self.lane_proc
            return _proc(int((cmd[2], cmd[cmd.index("--task-id") + 1]) in self.fail))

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

    def _propose(self, text="対応完了です"):
        self.assertEqual(self._main("--text", text, "--lane", "apps"), 0)
        self.calls.clear()

    def _edit_state(self, **kw):
        self.state.write_text(json.dumps({**self._saved(), **kw}, ensure_ascii=False), encoding="utf-8")

    def _assert_stopped(self, *argv, says):
        """何も呼ばず、状態も変えずに 2 で止まる。"""
        before = self.state.read_bytes() if self.state.exists() else None
        self.assertEqual(self._main("--apply", *argv), 2)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.state.read_bytes() if self.state.exists() else None, before)
        self.assertIn(says, self.err.getvalue())

    def test_apply_uses_saved_task_id_without_reproposing(self):
        self._propose()
        # 見せた後に並びが変わっても、番号は見せた時のタスクに当たる
        self.lane_proc = _proc(out="  [未着手] t9 新しい件\n  [未着手] t1 見積の依頼\n")
        self.assertEqual(self._main("--apply", "--select", "1"), 0)
        self.assertEqual([(c[0], c[2]) for c in self.calls], [("update-status", "t1"), ("comment", "t1")])

    def test_apply_owner_confirm_moves_and_comments_selected_only(self):
        self._propose()
        self.assertEqual(self._main("--text", "対応完了です", "--lane", "apps", "--apply", "--select", "2,2"), 0)
        move, comment = self.calls
        self.assertEqual(
            move, ["update-status", "--task-id", "t2", "--lane", "apps", "--status", "オーナー確認"]
        )
        self.assertEqual(comment[:3], ["comment", "--task-id", "t2"])
        self.assertEqual([(a["n"], a["failed"], a["select"]) for a in self._saved()["applied"]], [(1, 0, [2])])

    def test_apply_bulk_close_completes(self):
        self._propose("まとめて完了して")
        self.assertEqual(self._main("--apply", "--select", "1"), 0)
        (done,) = self.calls
        self.assertEqual(done[:5], ["complete-task", "--lane", "apps", "--task-id", "t3"])

    def test_apply_with_dry_run_does_not_write(self):
        self._propose()
        before = self.state.read_bytes()
        self.assertEqual(self._main("--apply", "--select", "1", "--dry-run"), 0)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.state.read_bytes(), before)
        self.assertIn("対象（書き込まない）: [1] owner_confirm | apps | t1", self.out.getvalue())

    def test_apply_stops_without_saved_proposals(self):
        self._assert_stopped("--select", "1", says="保存した提案がありません")
        self._main("--text", "明日うかがいます")
        self._assert_stopped("--select", "1", says="保存した提案がありません")
        self.state.write_text("{壊れた", encoding="utf-8")
        self._assert_stopped("--select", "1", says="状態ファイルが読めない")

    def test_apply_stops_when_old_or_time_unknown(self):
        self._propose()
        old = datetime.now(m.JST) - timedelta(hours=m.MAX_AGE_HOURS, minutes=1)
        self._edit_state(last_at=old.isoformat(timespec="seconds"))
        self._assert_stopped("--select", "1", says="古い")
        for bad in ("", "2026-12-26T10:00:00"):  # 空・時差なし
            with self.subTest(last_at=bad):
                self._edit_state(last_at=bad)
                self._assert_stopped("--select", "1", says="時刻が読めません")

    def test_apply_within_limit_is_accepted(self):
        self._propose()
        at = datetime.now(m.JST) - timedelta(hours=m.MAX_AGE_HOURS - 1)
        self._edit_state(last_at=at.isoformat(timespec="seconds"))
        self.assertEqual(self._main("--apply", "--select", "1"), 0)

    def test_apply_stops_on_mismatch(self):
        self._propose()
        self._assert_stopped("--select", "1", "--text", "まとめて完了して", says="文と違います")
        self._assert_stopped("--select", "1", "--lane", "kanji", says="kanji 以外")

    def test_apply_stops_on_any_bad_number(self):
        self._propose()
        for sel in ("1,9", "0", "1,x", ","):
            with self.subTest(select=sel):
                self._assert_stopped("--select", sel, says="1〜2 の番号")

    def test_apply_failure_returns_1_and_continues(self):
        self._propose()
        self.fail = {("update-status", "t1")}
        self.assertEqual(self._main("--apply", "--select", "1,2"), 1)
        # 移せなかった t1 にはコメントしない。t2 は続ける
        self.assertEqual(
            [(c[0], c[2]) for c in self.calls],
            [("update-status", "t1"), ("update-status", "t2"), ("comment", "t2")],
        )
        self.assertIn("❌ 失敗: [1]", self.out.getvalue())
        self.assertIn("applied=1 失敗=1", self.out.getvalue())
        self.assertEqual(self._saved()["applied"][-1]["failed"], 1)

        # やり直しは失敗した分だけ
        self.calls.clear()
        self.fail = set()
        self.assertEqual(self._main("--apply", "--select", "1,2"), 0)
        self.assertEqual([(c[0], c[2]) for c in self.calls], [("update-status", "t1"), ("comment", "t1")])

    def test_comment_or_complete_failure_returns_1(self):
        self._propose()
        self.fail = {("comment", "t1")}
        self.assertEqual(self._main("--apply", "--select", "1"), 1)
        self.assertIn("移動は済み", self.out.getvalue())
        self._propose("まとめて完了して")
        self.fail = {("complete-task", "t3")}
        self.assertEqual(self._main("--apply", "--select", "1"), 1)
        self.assertIn("完了にできなかった", self.out.getvalue())
        self.assertNotIn("applied_at", self._saved()["last_proposals"][0])

    def test_missing_input_returns_2(self):
        self.assertEqual(self._main(), 2)
        self.assertEqual(self._main("--text", "対応完了です", "--lane", "apps", "--apply"), 2)
        self.assertEqual(self.calls, [])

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
