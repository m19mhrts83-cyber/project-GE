#!/usr/bin/env python3
"""318 の聞く前の確認（jarvis_todoist_318_ask_once）のテスト。ネットワーク不要。"""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "tests"))

import jarvis_todoist_318_ask_once as ao  # noqa: E402
import jarvis_todoist_318_comment as cm  # noqa: E402
import jarvis_todoist_318_slot as sl  # noqa: E402
import jarvis_todoist_318_triage as tr  # noqa: E402
import jarvis_todoist_318_watch_ask as wa  # noqa: E402
import jarvis_todoist_318_watch_send as ws  # noqa: E402
import jarvis_todoist_webhook_handle as wh  # noqa: E402
from test_todoist_318_triage import NOW, task  # noqa: E402
from test_todoist_318_watch_ask import ASK, CFG_RAW, FakePicks, FlowBase  # noqa: E402


def comment(body: str, days_ago: float = 0, **kw):
    return {"content": body, "posted_at": (NOW - timedelta(days=days_ago)).isoformat(), **kw}


THEIRS = "【2026/11/23 質問予定】架空の確認を一度だけします。"
KEY_LINE = "質問台帳の鍵: work/general/done"


class PlanTest(unittest.TestCase):
    def state(self, *comments, days=7):
        return ao.live_plans(list(comments), NOW, days)

    def test_both_forms_are_found_and_own_is_separate(self):
        for body in ("【質問予定】架空", THEIRS, "【300 ラス隊長】【質問予定】架空", "前置き\n【質問予定】架空"):
            self.assertEqual(self.state(comment(body)), (True, False), body)
        self.assertEqual(self.state(comment(ao.plan_comment("wa-1", NOW))), (False, True))
        for body in ("質問予定は無し", "メモ: 「【質問予定】」の形", "【318】済みらしい"):
            self.assertEqual(self.state(comment(body)), (False, False), body)

    def test_answer_after_the_plan_ends_it(self):
        for body in ("【完了】本人回答（済み）・x", "【本人回答】（残す）・x", "【318】本人の答え（Slack DM・番号選択）: 2 残す"):
            self.assertEqual(self.state(comment(THEIRS, 2), comment(body, 1)), (False, False), body)
        self.assertEqual(self.state(comment("【本人回答】（残す）", 3), comment(THEIRS, 1)), (True, False))  # 前の答え
        self.assertEqual(self.state(comment(THEIRS, 2), comment("本人回答待ちです", 1)), (True, False))

    def test_expires_after_n_days_and_unreadable_time_stays_live(self):
        self.assertEqual(self.state(comment(THEIRS, 6.9)), (True, False))
        self.assertEqual(self.state(comment(THEIRS, 7.1)), (False, False))
        self.assertEqual(self.state(comment(THEIRS, 2), days=1), (False, False))
        self.assertEqual(self.state({"content": THEIRS}), (True, False))
        self.assertEqual(self.state(comment(THEIRS, is_deleted=True)), (False, False))

    def test_days_come_from_slot_config(self):
        cfg = sl.load_slot()["ask_once"]
        self.assertEqual(cfg["question_plan_days"], 7)
        self.assertFalse(cfg["ledger"]["live"])  # 台帳は試しの段階
        self.assertRaises(sl.SlotConfigError, sl._ask_once, {"question_plan_days": 0})

    def test_own_records_are_not_human_comments(self):
        for body in (ao.plan_comment("wa-1", NOW), ao.answer_line("残す", NOW.isoformat(), "wa-1"),
                     ao.previous_comment({"ask_id": 3, "answer_summary": "架空"})):
            self.assertTrue(wh.is_agent_comment(body), body)
            self.assertTrue(tr._ignored_comment({"content": body}), body)
        writer = cm.TodoistCommentWriter("dummy")
        self.assertRaises(ValueError, writer.post_comment, "a", "題を書き換える")

    def test_report_names_counts_and_reasons(self):
        line = ao.report_part({"plan": 2, "unreadable": 1}, {"no_key": 1, "unreadable": 2})
        self.assertIn("聞かなかった3件（ほかの担当の質問予定2・コメントが読めない1）", line)
        self.assertIn("鍵が書かれていない1件", line)
        self.assertIn("読めない2件", line)


class ChooseTest(FlowBase):
    """候補を選ぶ時（slack_api の道は直接送るので、順番もここで見る）。"""

    def one(self, **kw):
        return [task("a", content=ASK, **kw)]

    def test_another_agents_live_plan_means_no_question(self):
        self.seeded["a"] = [comment(THEIRS)]
        run = self.run_once(self.one())
        self.assertEqual(self.asks(), [])
        self.assertEqual(run["watch_ask"]["not_asked"], {"plan": 1})
        self.assertIn("聞かなかった1件（ほかの担当の質問予定1）", wa.report_line(run["watch_ask"]))
        self.assertEqual(self.comments, [])

    def test_unreadable_comments_mean_no_question_this_time(self):
        self.deps.task_comments = mock.Mock(side_effect=OSError("down"))
        run = self.run_once(self.one())
        self.assertEqual(self.asks(), [])
        self.assertEqual(run["watch_ask"]["not_asked"], {"unreadable": 1})

    def test_plan_is_written_before_the_dm_and_write_failure_stops_it(self):
        order = []
        self.deps.comment = lambda tid, c: order.append("comment")
        post = self.dm.post
        self.dm.post = lambda *a, **k: (order.append("dm"), post(*a, **k))[1]
        self.run_once(self.one())
        self.assertEqual(order, ["comment", "dm"])

    def test_no_dm_when_the_plan_cannot_be_written(self):
        self.deps.comment = mock.Mock(side_effect=OSError("down"))
        run = self.run_once(self.one())
        self.assertEqual(self.asks(), [])
        self.assertEqual(run["watch_ask"]["not_asked"], {"plan_write": 1})

    def ledger(self, result):
        self.seeded["a"] = [comment(KEY_LINE, 30)]
        calls = []

        def lookup(cfg, key, tid):
            calls.append((cfg["live"], key, tid))
            if isinstance(result, Exception):
                raise result
            return result

        self.deps.ledger_lookup = lookup
        return calls

    def test_ledger_ask_ok(self):
        calls = self.ledger({"ok": True, "action": "ask_ok"})
        self.run_once(self.one())
        self.assertEqual(calls, [(False, ("work", "general", "done"), "a")])
        self.assertEqual(len(self.asks()), 1)

    def test_ledger_wait_and_unknown_key_mean_no_question(self):
        for result in ({"ok": True, "action": "wait", "kind": "asked"}, {"ok": False, "kind": "unknown_key"}):
            self.ledger(result)
            run = self.run_once(self.one())
            self.assertEqual(self.asks(), [], result)
            self.assertEqual(run["watch_ask"]["not_asked"], {"ledger_wait": 1})

    def test_ledger_previous_answer_is_noted_once_and_never_closes(self):
        self.ledger({"ok": True, "action": "use_previous", "ask_id": 12, "answer_summary": "架空の答え", "answer_ref": "r1"})
        self.deps.close_done = lambda tid, c: self.fail("閉じない")
        self.run_once(self.one())
        self.run_once(self.one(), now=NOW + timedelta(days=1))
        self.assertEqual(self.asks(), [])
        self.assertEqual(len(self.comments), 1)
        self.assertIn("質問ID 12", self.comments[0][1])
        self.assertEqual(self.closed, [])

    def test_ledger_unreadable_falls_back_to_the_plan_check(self):
        self.ledger(OSError("down"))
        run = self.run_once(self.one())
        self.assertEqual(len(self.asks()), 1)
        self.assertEqual(run["watch_ask"]["ledger"], {"unreadable": 1})
        self.assertIn("台帳を引けず", wa.report_line(run["watch_ask"]))

    def test_task_without_key_is_reported_and_not_looked_up(self):
        self.deps.ledger_lookup = lambda *a: self.fail("鍵が無いのに引かない")
        run = self.run_once(self.one())
        self.assertEqual(len(self.asks()), 1)
        self.assertEqual(run["watch_ask"]["ledger"], {"no_key": 1})


class SendTest(FlowBase):
    """orca_bot の道: 送る直前の確認・順番・重ねないこと・答えの1行。"""

    def setUp(self):
        super().setUp()
        self.cfg_path = self.state / "watch_orca_bot.yaml"
        self.cfg_path.write_text(CFG_RAW, encoding="utf-8")
        self.picks = FakePicks()
        self.deps.dm = None
        self.deps.picks = self.picks
        self.deps.sign = lambda *a: "https://dash.example/x"
        self.deps.new_ask_id = lambda: "wa-0000000000000001"
        self.order: list[str] = []
        p = mock.patch.object(sl, "task_eligible", lambda tid: True)
        p.start()
        self.addCleanup(p.stop)

    def tasks(self):
        return [task("a", content=ASK)]

    def write(self, tid, body):
        self.order.append("comment")
        self.comments.append((tid, body))

    def send(self, *, ok=True, comments=None, write=None, now=NOW + timedelta(minutes=10)):
        def post(to, card):
            self.order.append("dm")
            return (0, "slack:T0:D0::1.2") if ok else (1, "refused")

        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            rc = ws.cmd_send(self.state, post=post, now=now, sleep=lambda _s: None, read_place=lambda ref: (0, ""),
                             comments=comments or self.read_comments, comment=write or self.write,
                             lookup=lambda *a: self.fail("鍵が無いのに引かない"))
        self.out = out.getvalue()
        return rc

    def outbox(self):
        return json.loads((self.paths.root / wa.OUTBOX_NAME).read_text(encoding="utf-8"))

    def test_plan_comment_then_dm_and_retry_does_not_repeat_it(self):
        self.run_once(self.tasks())
        self.assertEqual(self.comments, [])  # 箱に入れただけでは書かない
        self.assertEqual(self.send(ok=False), 1)
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.order, ["comment", "dm", "dm"])
        self.assertEqual(len(self.comments), 1)
        self.assertIn("【質問予定】", self.comments[0][1])
        self.assertIn("wa-0000000000000001", self.comments[0][1])

    def test_no_dm_when_the_plan_cannot_be_written_then_retried(self):
        self.run_once(self.tasks())
        self.assertEqual(self.send(write=mock.Mock(side_effect=OSError("down"))), 1)
        self.assertEqual(self.order, [])
        self.assertEqual(self.outbox()["items"][0]["send_blocked"], "plan_write")
        self.assertEqual(self.send(), 0)
        self.assertNotIn("send_blocked", self.outbox()["items"][0])

    def test_another_plan_appearing_before_send_stops_it_and_is_reported_next_morning(self):
        self.run_once(self.tasks())
        self.seeded["a"] = [comment(THEIRS)]
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.order, [])
        self.assertIn("聞かなかった ほかの担当の質問予定1件", self.out)
        self.assertEqual(ws.unsent(self.outbox(), {}, NOW + timedelta(minutes=20), 20), [])
        run = self.run_once(self.tasks(), now=NOW + timedelta(days=1))
        self.assertEqual(run["watch_ask"]["sent_skips"], {"plan": 1})
        self.assertIn("前回の送る直前に聞かなかった1件", wa.report_line(run["watch_ask"]))

    def test_unreadable_at_send_keeps_the_item_for_later(self):
        self.run_once(self.tasks())
        self.assertEqual(self.send(comments=mock.Mock(side_effect=OSError("down"))), 1)
        self.assertEqual(self.order, [])
        self.assertEqual(len(ws.unsent(self.outbox(), {}, NOW + timedelta(minutes=20), 20)), 1)

    def sent_like_before(self):
        """質問予定のコメントが無かった回（12/30）に送った問い。"""
        self.run_once(self.tasks())
        self.send()
        self.comments.clear()

    def pick(self, no):
        self.picks.rows.append({"ask_id": "wa-0000000000000001", "bot": "318", "choice": no, "picked_at": NOW.isoformat()})

    def test_keep_is_one_line_and_done_is_left_to_the_closer(self):
        self.sent_like_before()
        self.pick(2)
        run = self.run_once(self.tasks(), now=NOW + timedelta(days=1))
        self.assertEqual(run["watch_ask"]["answered"], 1, run["errors"])
        self.assertEqual(self.comments, [("a", "【本人回答】（残す）・2026-11-23 14:00 JST・参照 wa-0000000000000001 slack:T0:D0::1.2")])

    def test_done_adds_no_comment(self):
        self.sent_like_before()
        self.pick(1)
        self.run_once(self.tasks(), now=NOW + timedelta(days=1), slot_cfg_path=self.auto_close_on())
        self.assertEqual(self.comments, [])  # 閉じる道（auto_close: true）では reflect が【完了】の1行を書く

    def test_done_is_not_closed_and_leaves_done_wait_when_auto_close_is_off(self):
        self.sent_like_before()
        self.pick(1)
        run = self.run_once(self.tasks(), now=NOW + timedelta(days=1))  # 本番の枠の決まり（auto_close: false）
        self.assertEqual(run["watch_ask"]["answered"], 1, run["errors"])
        row = next(r for r in self.sb.inserted if r["target_id"] == "a")
        self.assertEqual(row["action"], "close")
        self.assertNotIn("bulk", row["payload"])  # GHA reflect は bulk の行だけ閉じる → 閉じない
        self.assertTrue(row["payload"]["close_pending"])
        self.assertEqual(self.comments, [("a", "【本人回答】（済み）・2026-11-23 14:00 JST・参照 wa-0000000000000001 slack:T0:D0::1.2\n"
                                               "【318】【完了確認待ち】\n閉じていません。確かめて閉じるのは寿限無です")])

    def test_failed_answer_comment_is_retried_without_duplicate(self):
        self.sent_like_before()
        self.pick(2)
        good = self.deps.comment
        self.deps.comment = mock.Mock(side_effect=OSError("down"))
        self.run_once(self.tasks(), now=NOW + timedelta(days=1))
        self.assertEqual(self.comments, [])
        self.deps.comment = good
        self.run_once(self.tasks(), now=NOW + timedelta(days=2))
        self.run_once(self.tasks(), now=NOW + timedelta(days=3))
        self.assertEqual(len(self.comments), 1)

    def replies(self, *bodies):
        text = "\n".join(f"[Orca: 松野 wrote, x]\n<<<\n{b}\n>>>" for b in bodies)
        with redirect_stdout(io.StringIO()):
            ws.cmd_replies(self.state, read=lambda ref: (0, text), insert=self.insert, now=NOW + timedelta(hours=1),
                           read_place=lambda ref: (0, ""))

    def insert(self, row):
        self.picks.rows.append(row)
        return "ok"

    def test_reply_in_words_becomes_one_comment_the_next_morning(self):
        self.sent_like_before()
        self.replies("来週の会議で決める")
        self.run_once(self.tasks(), now=NOW + timedelta(days=1))
        self.run_once(self.tasks(), now=NOW + timedelta(days=2))
        self.assertEqual([c for _, c in self.comments],
                         ["【本人回答】（言葉の返事: 来週の会議で決める）・2026-11-23 15:00 JST・参照 wa-0000000000000001 slack:T0:D0::1.2"])

    def test_number_after_words_wins(self):
        self.sent_like_before()
        self.replies("ちょっと考える", "2")
        self.run_once(self.tasks(), now=NOW + timedelta(days=1))
        self.assertEqual(len(self.comments), 1)
        self.assertIn("【本人回答】（残す）", self.comments[0][1])


if __name__ == "__main__":
    unittest.main()
