"""判断ボタンの受け取り deliver（AI なし・コメント→done・冪等・3回失敗）。"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "tests"))

import watch_ask_inbox as inbox  # noqa: E402
import watch_ask_lib as lib  # noqa: E402
from test_watch_ask import FakePicks  # noqa: E402

ROW = {"ask_id": "wa-0123456789abcdef", "bot": "300", "item": "337", "choice": 1, "choice_label": "進める", "picked_at": "t"}


class Cmd:
    """orca の代わり。results は返す (rc, 出力) を順に。"""

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        rc, out = self.results.pop(0) if self.results else (0, "")
        return SimpleNamespace(returncode=rc, stderr=out, stdout="")


class DeliverTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d))
        self.fails = Path(d) / "f.json"
        self.ledger = lib.Ledger(Path(d) / "sent.jsonl")
        self.cfg = inbox.load_config(Path(d) / "none.json")

    def go(self, picks, cmd):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = inbox.main(["deliver", "--bot", "300"], picks=picks, ledger=self.ledger, runner=Cmd([]), cfg=self.cfg, fails_path=self.fails, cmd_runner=cmd)
        return rc, buf.getvalue()

    def test_success_comments_sets_status_and_done(self):
        fp, cmd = FakePicks([ROW]), Cmd([(0, ""), (0, "")])
        rc, _ = self.go(fp, cmd)
        self.assertEqual(rc, 1)  # AI は起こさない
        self.assertEqual(fp.marked, [ROW["ask_id"]])
        self.assertEqual(cmd.calls[0][:5], ["orca", "bot", "item", "comment", "337"])
        self.assertIn("進める", cmd.calls[0][-1])
        self.assertIn("in-progress", cmd.calls[1])

    def test_failure_keeps_pending_then_wakes_ai_on_third(self):
        fp = FakePicks([ROW])
        for i in range(3):
            rc, _ = self.go(fp, Cmd([(1, "boom")]))
            self.assertEqual(rc, 0 if i == 2 else 1)
            self.assertEqual(fp.marked, [])  # done にしない
            self.assertEqual(len(fp.pending("300")), 1)

    def test_blocked_context_wakes_ai_without_counting(self):
        fp = FakePicks([ROW])
        rc, _ = self.go(fp, Cmd([(1, "Only a bot writes items, from one of its own chats.")]))
        self.assertEqual(rc, 0)
        self.assertEqual(fp.marked, [])
        self.assertFalse(self.fails.exists() and "n" in self.fails.read_text())

    def test_no_double_comment_when_done_failed_before(self):
        class Flaky(FakePicks):
            n = 0

            def mark_delivered(self, ask_id, note, at):
                Flaky.n += 1
                if Flaky.n == 1:
                    raise OSError("net")
                return super().mark_delivered(ask_id, note, at)

        fp, cmd = Flaky([ROW]), Cmd([(0, ""), (0, "")])
        self.go(fp, cmd)  # コメント成功→done 失敗
        self.assertEqual(fp.marked, [])
        n1 = len(cmd.calls)
        rc, _ = self.go(fp, cmd)  # 次の回は done だけ
        self.assertEqual(rc, 1)
        self.assertEqual(len(cmd.calls), n1)  # コメントを再送していない
        self.assertEqual(fp.marked, [ROW["ask_id"]])

    def test_test_item_only_done(self):
        fp, cmd = FakePicks([{**ROW, "item": "test"}]), Cmd([])
        rc, _ = self.go(fp, cmd)
        self.assertEqual((rc, cmd.calls), (1, []))
        self.assertEqual(len(fp.marked), 1)


if __name__ == "__main__":
    unittest.main()
