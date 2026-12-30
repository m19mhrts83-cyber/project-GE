#!/usr/bin/env python3
"""318 の「同時3件」の枠（2026-12-29 アイテム759）。ネットワーク・Slack・Todoist 不要のダミーデータ。"""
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
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jarvis_todoist_313_weekly as w313  # noqa: E402
import jarvis_todoist_318_slot as sl  # noqa: E402
import jarvis_todoist_318_triage as tr  # noqa: E402
import jarvis_todoist_318_watch_send as ws  # noqa: E402
from test_todoist_318_done_old import FakeSource  # noqa: E402
from test_todoist_318_triage import CRITERIA, NOW, SLOT, TODAY, UID, Base, FakeReader, task  # noqa: E402
from test_todoist_318_watch_ask import FlowBase  # noqa: E402

CFG = sl.load_slot()
RETREAT = CFG["retreat_label"]
ASK = "経営の方針を決める"  # 採用済みの②基準に当たる題


def outside(i: str, content: str = ASK, **kw) -> dict:
    kw.setdefault("labels", [])
    return task(i, content=content, **kw)


def day(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


class SlotJudgeTest(unittest.TestCase):
    def test_in_slot(self):
        self.assertTrue(sl.in_slot({"labels": [SLOT]}, CFG))
        self.assertTrue(sl.in_slot({"labels": [SLOT, RETREAT]}, CFG))
        self.assertFalse(sl.in_slot({"labels": [RETREAT]}, CFG))
        self.assertFalse(sl.in_slot({"labels": []}, CFG))
        off = {**CFG, "enabled": False}
        self.assertTrue(sl.in_slot({"labels": []}, off))
        self.assertFalse(sl.in_slot({"labels": [RETREAT]}, off))  # 絞り込みを切っても退避は拾わない

    def test_config_values(self):
        self.assertEqual((CFG["slot_label"], CFG["retreat_label"], CFG["auto_close"]), ("同時3件", "退避_20261229", False))
        self.assertEqual((CFG["notice"]["deadline_within_days"], CFG["notice"]["recurring_repeat_days"]), (3, 7))


class SlotRunTest(Base):
    def hist(self):
        return json.loads(self.paths.history.read_text(encoding="utf-8"))["tasks"]

    def bulk(self):
        return [c["id"] for c in json.loads(self.paths.bulk_queue.read_text(encoding="utf-8"))["cards"]]

    def weekly(self):
        return [x["id"] for x in json.loads(self.paths.weekly_handoff.read_text(encoding="utf-8"))["items"]]

    def live(self, tasks, **kw):
        kw.setdefault("publish", True)
        reader = FakeReader(tasks)
        run = self.run_once(reader, **kw)
        return run, reader

    def test_no_label_at_all_is_zero_slot_and_touches_nothing(self):
        ts = [outside("a"), outside("b", labels=[RETREAT], due=None, added_at="2026-01-01T00:00:00Z")]
        run, _ = self.live(ts, send_slack=True)
        self.assertEqual(run["result"], "success", run["errors"])
        self.assertEqual((run["counts"]["candidates"], run["counts"]["examined"], run["counts"]["picked_old_nodue"]), (0, 0, 0))
        self.assertEqual(run["writes"]["todoist"], 0)
        self.assertEqual(run["tasks"], [])
        self.assertEqual((self.bulk(), self.weekly()), ([], []))
        self.assertIn("枠0件", run["report_draft"])
        self.assertIn("枠0件", run["hub_report_draft"])

    def test_only_slot_tasks_are_picked_and_retreat_is_excluded(self):
        old = {"due": None, "added_at": "2026-01-01T00:00:00Z"}
        ts = [task("in"), outside("out"), task("old-in", **old),
              outside("old-retreat", labels=[RETREAT], **old), task("both", labels=[SLOT, RETREAT])]
        run, _ = self.live(ts)
        self.assertEqual(sorted(e["task_id"] for e in run["tasks"]), ["both", "in", "old-in"])
        self.assertIn("枠3件", run["report_draft"])

    def test_history_is_kept_outside_and_resumes_without_reasking_answered(self):
        a, b = task("a", content=ASK), task("b", content=ASK + "2")
        self.live([a, b])
        self.assertEqual(sorted(self.bulk()), ["a", "b"])
        out = {**a, "labels": []}
        run, _ = self.live([out, b])
        self.assertEqual(self.bulk(), ["b"])
        self.assertEqual(self.hist()["a"]["queue_state"], "pending")  # 消さない
        # 枠の外で答えた（/313/bulk）→ 取り込む。戻した後も聞き直さない
        self.sb.decisions = [{"id": "d1", "action": "defer", "target_id": "a",
                              "decided_at": (NOW + timedelta(hours=1)).isoformat()}]
        run, _ = self.live([out, b])
        self.assertEqual(run["counts"]["sweep_answered"], 1)
        self.assertEqual(self.hist()["a"]["queue_state"], "answered")
        run, _ = self.live([a, b])
        self.assertEqual(self.hist()["a"]["queue_state"], "answered")
        self.assertNotIn("a", self.bulk())

    def test_putting_the_label_on_is_not_a_content_change(self):
        t = task("a", content=ASK)
        self.live([t])
        run, _ = self.live([{**t, "labels": [SLOT, RETREAT]}])
        self.assertEqual(run["tasks"][0]["status"], "unchanged")

    def test_weekly_handoff_only_in_slot(self):
        self.paths.root.mkdir(parents=True)
        row = {"last_category": "3", "last_evaluated": NOW.isoformat()}
        self.paths.history.write_text(json.dumps({"tasks": {"a": row, "b": dict(row)}}), encoding="utf-8")
        mine = "窓口で書類を受け取り"  # ③（本人の操作）に当たる題
        self.live([task("a", content=mine, days_over=-30), outside("b", content=mine, days_over=-30)])
        self.assertEqual(self.weekly(), ["a"])

    def test_pending_comment_outside_is_held_not_dropped(self):
        self.paths.root.mkdir(parents=True)
        row = {"comment_318": {"state": "retry", "body": "【318】要判断", "run_id": "r1", "attempts": 1}}
        self.paths.history.write_text(json.dumps({"tasks": {"b": row}}), encoding="utf-8")
        posted = []

        class Writer:
            def __init__(self, _token):
                pass

            def post_comment(self, tid, body):
                posted.append(tid)
                return {"id": "c1"}

        ts = [outside("b")]
        self.live(ts, write_comments=True, writer_factory=Writer)
        self.assertEqual(posted, [])
        self.assertEqual(self.hist()["b"]["comment_318"]["state"], "retry")
        self.live([{**ts[0], "labels": [SLOT], "due": {"date": day(30)}}], write_comments=True, writer_factory=Writer)
        self.assertEqual(posted, ["b"])

    def test_work_material_only_for_slot_and_is_reissued_on_return(self):
        t = task("a", content="🤖 公開資料の下調べ")

        def items():
            return [x["task_id"] for x in json.loads(self.paths.work_packet.read_text(encoding="utf-8"))["items"]]

        self.live([t], execute_auto=True)
        self.assertEqual(items(), ["a"])
        self.live([{**t, "labels": []}], execute_auto=True)
        self.assertEqual(items(), [])
        self.assertEqual(self.hist()["a"]["work_318"]["state"], "parked")
        run, _ = self.live([t], execute_auto=True)
        self.assertEqual(run["tasks"][0]["changed_fields"], ["slot_return"])
        self.assertEqual(items(), ["a"])
        self.assertEqual(self.hist()["a"]["work_318"]["state"], "awaiting_ai")

    def test_result_for_task_that_left_the_slot_is_not_imported(self):
        t = task("a", content="🤖 公開資料の下調べ")
        self.live([t], execute_auto=True)
        item = json.loads(self.paths.work_packet.read_text(encoding="utf-8"))["items"][0]
        result = {"task_id": "a", "work_id": item["work_id"], "snapshot_id": item["snapshot_id"], "status": "done",
                  "summary": "できた", "artifacts": [], "actions_taken": ["draft"]}
        run, _ = self.live([{**t, "labels": []}], execute_auto=True, work_results=[result])
        self.assertEqual(run["work"]["results"][0]["outcome"], "discarded")
        self.assertIn("枠の外", run["work"]["results"][0]["reason"])
        self.assertFalse([e for e in run["tasks"] if e.get("comment_draft")])

    def test_broken_slot_config_fails_instead_of_falling_back(self):
        bad = self.state / "bad_slot.yaml"
        bad.write_text("enabled: yes-please\n", encoding="utf-8")
        run = self.run_once(FakeReader([task("a")]), slot_cfg_path=bad)
        self.assertEqual((run["result"], run["stop_code"]), ("failed", "slot_config"))

    def test_read_failure_is_still_failure(self):
        run = self.run_once(FakeReader([], fail_tasks=True))
        self.assertEqual((run["result"], run["stop_code"]), ("failed", "read_failed"))


class LookAllTest(Base):
    """アイテム763: 枠の中は期日・追加日・件数の上限に関係なく毎朝見る。見ても、変化なし・答え待ちは重ねない。"""

    AI = "🤖 公開資料の下調べ"

    def hist(self):
        return json.loads(self.paths.history.read_text(encoding="utf-8"))["tasks"]

    def by_id(self, run):
        return {e["task_id"]: e for e in run["tasks"] if e.get("status")}

    def items(self):
        return [x["task_id"] for x in json.loads(self.paths.work_packet.read_text(encoding="utf-8"))["items"]]

    def test_future_due_and_new_nodue_are_looked_at(self):
        ts = [task("future", days_over=-60), task("fresh", due=None, added_at=NOW.isoformat()),
              task("old", due=None, added_at="2026-01-01T00:00:00Z")]
        run = self.run_once(FakeReader(ts))
        self.assertEqual(sorted(self.by_id(run)), ["fresh", "future", "old"])
        self.assertEqual((run["slot"]["count"], run["slot"]["seen"]), (3, 3))
        self.assertEqual((run["counts"]["picked_old_stale"], run["counts"]["picked_old_nodue"]), (0, 0))
        for k in ("report_draft", "hub_report_draft"):
            self.assertIn("枠3件・見た3件", run[k])
            self.assertNotIn("見ていない", run[k])

    def test_unchanged_is_looked_at_but_nothing_is_repeated(self):
        t = task("a", content=self.AI, days_over=-60)
        posted = []

        class Writer:
            def __init__(self, _token):
                pass

            def post_comment(self, tid, body):
                posted.append(tid)
                return {"id": f"c{len(posted)}"}

        kw = {"execute_auto": True, "write_comments": True, "writer_factory": Writer}
        self.run_once(FakeReader([t]), **kw)
        self.assertEqual(self.items(), ["a"])
        work = self.hist()["a"]["work_318"]["work_id"]
        # 30日以上たっても、変化が無ければ分類し直し・作業のやり直し・コメントはしない
        for days in (1, 40):
            opts = tr.RunOptions(dry_run=False, sb=self.sb, poster=self.poster, **kw)
            run = tr.execute(self.paths, CRITERIA, self.env, lambda _t: FakeReader([t]), opts,
                             now_fn=lambda d=days: NOW + timedelta(days=d))
            self.assertEqual(self.by_id(run)["a"]["status"], "unchanged")
            self.assertEqual((run["slot"]["seen"], run["counts"]["work_started"], run["counts"]["processed"]), (1, 0, 0))
        self.assertEqual(self.hist()["a"]["work_318"]["work_id"], work)
        self.assertLessEqual(posted.count("a"), 1)

    def test_waiting_for_owner_and_recheck_period_are_not_asked_again(self):
        t = task("a", content=ASK, days_over=-60)
        first = self.run_once(FakeReader([t]))
        self.assertEqual(self.by_id(first)["a"]["category"], "2")
        since = self.hist()["a"]["pending_since"]
        run = self.run_once(FakeReader([t]))
        self.assertEqual((self.by_id(run)["a"]["status"], run["counts"]["cat2"]), ("unchanged", 0))
        self.assertEqual(self.hist()["a"]["pending_since"], since)
        self.sb.decisions = [{"id": "d1", "action": "defer", "target_id": "a",
                              "decided_at": (NOW + timedelta(hours=1)).isoformat()}]
        self.assertEqual(self.by_id(self.run_once(FakeReader([t])))["a"]["status"], "answered")
        run = self.run_once(FakeReader([t]))  # 待ち期間中（recheck_on が先）
        self.assertEqual((self.by_id(run)["a"]["status"], run["counts"]["queued"], run["counts"]["cat2"]),
                         ("unchanged", 0, 0))

    def test_no_cap_by_task_count(self):
        ts = [task(f"t{i}", days_over=-i) for i in range(19)]
        run = self.run_once(FakeReader(ts))
        self.assertEqual((run["slot"]["count"], run["slot"]["seen"], run["counts"]["carried_over"]), (19, 19, 0))

    def test_other_assignee_is_not_looked_at_and_is_counted(self):
        ts = [task("a"), task("other", responsible_uid="someone"), task("mine", responsible_uid=UID)]
        run = self.run_once(FakeReader(ts))
        self.assertEqual(sorted(self.by_id(run)), ["a", "mine"])
        self.assertEqual((run["slot"]["count"], run["slot"]["seen"], run["slot"]["other_assignee"]), (3, 2, 1))
        self.assertIn("枠3件・見た2件（見ていない: 担当が他の人1）", run["hub_report_draft"])

    def test_comment_read_cap_and_time_limit_are_reported(self):
        ts = [task(f"t{i}") for i in range(3)]
        run = self.run_once(FakeReader(ts), comment_cap=1)
        self.assertEqual((run["slot"]["seen"], run["slot"]["unseen_limit"], run["counts"]["carried_over"]), (1, 2, 2))
        self.assertIn("見ていない: 時間・コメント上限2", run["report_draft"])
        run = self.run_once(FakeReader(ts), max_minutes=0)
        self.assertEqual((run["slot"]["seen"], run["slot"]["unseen_limit"]), (0, 3))
        self.assertIn("時間上限", run["stop_reason"])

    def test_unreadable_comments_are_reported(self):
        run = self.run_once(FakeReader([task("a"), task("b")], fail_comments=("b",)))
        self.assertEqual((run["slot"]["seen"], run["slot"]["unreadable"]), (1, 1))
        self.assertIn("見ていない: コメントが読めず保留1", run["report_draft"])

    def test_filter_off_returns_to_the_old_candidate_rules(self):
        ts = [task("due"), task("future", days_over=-60), task("fresh", due=None, added_at=NOW.isoformat())]
        run = self.run_once(FakeReader(ts), slot_cfg_path=self.slot_off())
        self.assertEqual(sorted(self.by_id(run)), ["due"])
        self.assertNotIn("seen", run["slot"])
        self.assertIn("枠の絞り込みなし（対象3件）", run["report_draft"])

    def test_same_done_evidence_is_not_commented_twice(self):
        t = task("a", content="NURO光 請求書 支払い確認", days_over=-60, added_at="2026-11-01T00:00:00Z")
        posted = []

        class Writer:
            def __init__(self, _token):
                pass

            def post_comment(self, tid, body):
                posted.append(body)
                return {"id": f"c{len(posted)}"}

        src = [FakeSource("slack", [{"source": "slack", "url": "https://s/1", "when": "2026-11-20",
                                     "text": "NURO光 請求書 支払いました"}])]
        for days in (0, 1, 8, 16):
            opts = tr.RunOptions(dry_run=False, sb=self.sb, poster=self.poster, detect_done=True, done_sources=src,
                                 write_comments=True, writer_factory=Writer)
            tr.execute(self.paths, CRITERIA, self.env, lambda _t: FakeReader([t]), opts,
                       now_fn=lambda d=days: NOW + timedelta(days=d))
        self.assertEqual(sum("済みらしい" in b for b in posted), 1, posted)


class NoticeTest(Base):
    def targets(self):
        return [
            outside("dl", content="締切の話", due=None, deadline={"date": day(2)}),
            outside("far", due=None, deadline={"date": day(4)}),
            outside("rec", content="毎週の話", labels=[RETREAT], due={"date": day(3), "is_recurring": True}),
            task("mine", due=None, deadline={"date": day(1)}),  # 枠の中は知らせない
            outside("other", due=None, deadline={"date": day(1)}, responsible_uid="someone"),
        ]

    def run_live(self, tasks, now=NOW):
        opts = tr.RunOptions(dry_run=False, sb=self.sb, send_slack=True, poster=self.poster, watch_ask_send=True)
        return tr.execute(self.paths, CRITERIA, self.env, lambda _t: FakeReader(tasks), opts, now_fn=lambda: now)

    def send(self, now=NOW, rc=0):
        self.sent = getattr(self, "sent", [])

        def post_text(to, text):
            self.sent.append((to, text))
            return rc, "slack:T:C::1" if rc == 0 else "refused"

        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return ws.cmd_send(self.state, now=now, post_text=post_text, eligible=lambda tid: True,
                               post=lambda to, card: (1, "使わない"))

    def check(self, now=NOW):
        with mock.patch.object(ws, "_now", return_value=now), redirect_stdout(io.StringIO()):
            return ws.main(["--state-dir", str(self.state), "check"])

    def test_once_per_deadline_and_weekly_for_recurring(self):
        run = self.run_live(self.targets())
        self.assertEqual(run["slot"]["notice"], 2, run["errors"])
        self.assertEqual(run["writes"]["todoist"], 0)
        self.assertEqual(self.check(), 0)  # DM の問いが0件でも起きる
        self.assertEqual(self.send(), 0)
        to, text = self.sent[0]
        self.assertEqual(to, "slack:T0C80H2UJ2J:C0CA3M5SNNS:1798509963.803479")
        self.assertTrue(text.startswith("<@U0CQ1KGBSLQ> "), text)
        self.assertIn("締切の話｜締切", text)
        self.assertIn("毎週の話｜繰り返し", text)
        self.assertNotIn("/far", text)
        self.assertEqual(self.check(), 1)
        self.send()
        self.run_live(self.targets())  # 同じ日に318をもう一度回しても
        self.send()
        self.assertEqual(len(self.sent), 1)  # 二重に送らない
        next_day = self.run_live(self.targets(), now=NOW + timedelta(days=1))
        self.assertEqual(next_day["slot"]["notice"], 1)  # far が3日以内に入った分だけ
        week = NOW + timedelta(days=7)
        self.assertIn("rec", self.run_live_ids(self.targets(), week))

    def run_live_ids(self, tasks, now):
        self.run_live(tasks, now=now)
        return json.loads((self.paths.root / sl.NOTICE_NAME).read_text(encoding="utf-8"))["recurring"]

    def test_new_deadline_is_told_again(self):
        t = outside("dl", due=None, deadline={"date": day(1)})
        self.run_live([t])
        self.send()
        run = self.run_live([{**t, "deadline": {"date": day(3)}}], now=NOW + timedelta(days=1))
        self.assertEqual(run["slot"]["notice"], 1)

    def test_zero_rows_sends_nothing(self):
        self.run_live([task("a", days_over=-30)])
        self.assertEqual(self.check(), 1)
        self.send()
        self.assertEqual(self.sent, [])

    def test_failed_send_is_retried(self):
        self.run_live([outside("dl", due=None, deadline={"date": day(1)})])
        self.assertEqual(self.send(rc=1), 1)
        self.assertEqual(self.check(), 0)
        self.assertEqual(self.send(), 0)
        self.assertEqual(len(self.sent), 2)

    def test_title_cannot_ping(self):
        rows = [{"task_id": "x", "title": "<!here> 至急", "why": "締切", "recurring": False, "deadline": day(1)}]
        self.assertNotIn("<!here>", sl.notice_text(rows, CFG))


class SenderScopeTest(Base):
    def put_outbox(self):
        self.paths.root.mkdir(parents=True, exist_ok=True)
        item = {"ask_id": "wa-0000000000000001", "task_id": "a", "label": "A", "to": "user:U0000000",
                "card": {"title": "題", "blocks": []}, "created_at": NOW.isoformat()}
        (self.paths.root / "watch_outbox.json").write_text(json.dumps({"items": [item]}), encoding="utf-8")

    def send(self, eligible):
        posted = []
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc = ws.cmd_send(self.state, now=NOW, eligible=eligible, sleep=lambda _s: None,
                             read_place=lambda ref: (0, ""),
                             post=lambda to, card: posted.append(to) or (0, "slack:T0:D0::1.2"))
        return rc, posted

    def test_queued_question_outside_slot_is_not_sent(self):
        self.put_outbox()
        rc, posted = self.send(lambda tid: False)
        self.assertEqual((rc, posted), (0, []))
        outbox = json.loads((self.paths.root / "watch_outbox.json").read_text(encoding="utf-8"))
        self.assertEqual(ws.unsent(outbox, {}, NOW, 20), [])  # 事前チェックで起こし続けない
        self.assertFalse((self.paths.root / "watch_sent.json").exists())

    def test_todoist_read_failure_means_no_send_and_failure(self):
        self.put_outbox()

        def boom(_tid):
            raise OSError("down")

        self.assertEqual(self.send(boom), (1, []))

    def test_eligible_reads_labels_right_before_sending(self):
        with mock.patch.dict("os.environ", {"TODOIST_API_TOKEN_OWNER": "dummy"}):
            for t, want in (({"labels": [SLOT]}, True), ({"labels": []}, False), (None, False),
                            ({"labels": [SLOT], "checked": True}, False)):
                with mock.patch.object(sl, "fetch_task", return_value=t):
                    self.assertEqual(sl.task_eligible("a"), want, t)


class WatchAskSlotTest(FlowBase):
    """(c) DM で聞くのは枠の中だけ。答え待ちの間に枠を外れても答えは取り込む。"""

    def test_asks_only_slot_and_still_takes_the_answer_after_leaving(self):
        inside, out = task("a", content=ASK), outside("b")
        run = self.run_once([inside, out])
        self.assertEqual(run["result"], "success", run["errors"])
        self.assertEqual(run["counts"]["watch_sent"], 1)
        self.assertEqual(list(self.hist()), ["a"])
        self.dm.reply(self.asks()[0]["ts"], "1", "1797000001.000100")
        run = self.run_once([{**inside, "labels": []}, out], now=NOW + timedelta(days=1))
        self.assertEqual(run["counts"]["watch_answered"], 1, run["errors"])
        self.assertEqual([(r["target_id"], r["action"]) for r in self.sb.inserted], [("a", "close")])


class Weekly313SlotTest(Base):
    """318 の runner が呼ぶ金曜の片付け。枠の中だけ・閉じずに確認待ちを書く。"""

    PR = "https://github.com/o/r/pull/9"

    def setUp(self):
        super().setUp()
        self.comments: dict[str, list[dict]] = {}
        self.writes: list[tuple[str, str]] = []

    def run_weekly(self, tasks):
        def todoist(method, path, body=None):
            if method == "GET" and path.startswith("/tasks?"):
                return {"results": tasks}
            if method == "GET" and path.startswith("/comments"):
                return {"results": self.comments.get(path.split("task_id=")[1].split("&")[0], [])}
            self.writes.append((method, path))
            if path == "/comments":
                self.comments.setdefault(body["task_id"], []).append(
                    {"content": body["content"], "posted_at": NOW.isoformat()})
            return {}

        state = self.state / "weekly.json"
        out = io.StringIO()
        with mock.patch.object(w313, "todoist", todoist), mock.patch.dict("os.environ", {}, clear=True), \
                mock.patch.object(w313, "_github_token", return_value=""), \
                mock.patch.object(w313, "resolve_links",
                                  lambda keys, **kw: {k: {"done": True, "at": "2026-11-05T00:00:00Z"} for k in keys}), \
                mock.patch.object(w313, "load_state", lambda path=state: {"closed": []}), \
                mock.patch.object(w313, "save_state", lambda d, path=state: None), redirect_stdout(out):
            self.assertEqual(w313.run(apply=True, author="FRIDAY", now=NOW, notify=False), 0)
        return out.getvalue()

    def task313(self, tid, labels):
        return {"id": tid, "content": "作業", "description": self.PR, "labels": labels, "added_at": "2026-11-01T00:00:00Z"}

    def test_comment_only_in_slot_and_never_twice(self):
        ts = [self.task313("a", [SLOT]), self.task313("b", [])]
        out = self.run_weekly(ts)
        self.assertIn("枠1件", out)
        self.assertEqual(self.writes, [("POST", "/comments")])
        body = self.comments["a"][0]["content"]
        self.assertTrue(body.startswith("【FRIDAY】【完了確認待ち】"), body)
        self.run_weekly(ts)
        self.assertEqual(self.writes, [("POST", "/comments")])

    def test_zero_slot(self):
        out = self.run_weekly([self.task313("b", [])])
        self.assertIn("枠0件", out)
        self.assertEqual(self.writes, [])

    def test_out_of_slot_child_still_protects_parent(self):
        tasks = [self.task313("a", [SLOT]), {**self.task313("c", []), "parent_id": "a"}]
        p = w313.plan(tasks, {}, {("pr", "o/r#9"): {"done": True, "at": "2026-11-05T00:00:00Z"}},
                      cfg=w313.load_config(), now=NOW, exclude_ids=set(), week9_ids=set(), kept_ids=set(), scope_ids={"a"})
        self.assertEqual(p["a"], [])


if __name__ == "__main__":
    unittest.main()
