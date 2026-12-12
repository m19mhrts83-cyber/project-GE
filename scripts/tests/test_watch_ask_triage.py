"""答えが記録された時の、判断デスクの行の自動「回答済み」（紐付けが1つに決まる時だけ）。個人の値は使わない。"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "tests"))

import jarvis_orca_item_decisions_sync as sync  # noqa: E402
import watch_ask_inbox as inbox  # noqa: E402
import watch_ask_lib as lib  # noqa: E402
import watch_ask_post as post  # noqa: E402
import watch_ask_triage as tri  # noqa: E402
from test_watch_ask import CardTest, FakePicks, FakeRun  # noqa: E402

T1, T2 = "triage-aaa111", "triage-bbb222"
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


class FakeDb:
    """triage_items 1 表＋owner_decisions（トリガーが残す action=done の行）の代わり。"""

    def __init__(self, rows, fail=False):
        self.rows = {r["id"]: dict(r) for r in rows}
        self.log = {r["id"]: {"action": "done", "payload": {"v": 1}} for r in rows}
        self.fail = fail
        self.calls = []

    def get_triage(self, tid):
        self.calls.append(("get", tid))
        if self.fail:
            raise OSError("down")
        return self.rows.get(tid)

    def close_if_pending(self, tid, payload, at):
        self.calls.append(("close", tid))
        r = self.rows[tid]
        if r["status"] != "pending":
            return False
        r.update(status="done", payload=payload)
        return True

    def answered_log(self, tid, since, extra):
        self.calls.append(("log", tid))
        self.log[tid] = {"action": "answered", "payload": {**self.log[tid]["payload"], **extra}}
        return True


def pending(tid, status="pending"):
    return {"id": tid, "status": status, "payload": {"keep": "me"}}


class ResolveTest(unittest.TestCase):
    def test_only_exactly_one_resolves(self):
        self.assertIsNone(tri.resolve([]))
        self.assertIsNone(tri.resolve([T1, T2]))
        self.assertEqual(tri.resolve([T1]), T1)

    def test_valid_ids_drops_bad_and_dupes(self):
        self.assertEqual(tri.valid_ids([T1, T1, "x", "a b c d e f", T2]), [T1, T2])
        self.assertEqual(tri.valid_ids(None), [])

    def test_item_candidates_union_across_asks(self):
        asks = {
            "a": {"item": "10", "triage_ids": [T1]},
            "b": {"item": "10", "triage_ids": [T1]},
            "c": {"item": "11", "triage_ids": [T2]},
            "d": {"item": "10"},
        }
        self.assertEqual(tri.candidates_for_item(asks, "10"), [T1])
        asks["e"] = {"item": "10", "triage_ids": [T2]}
        self.assertEqual(tri.candidates_for_item(asks, "10"), [T1, T2])
        self.assertEqual(tri.candidates_for_item(asks, "99"), [])


class CloseTest(unittest.TestCase):
    def test_pending_becomes_done_with_answered_record(self):
        db = FakeDb([pending(T1)])
        res, _ = tri.close_answered(db, T1, via="button", item="10", now=NOW)
        self.assertEqual(res, "closed")
        row = db.rows[T1]
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["payload"]["keep"], "me")  # 既存の中身は消さない
        self.assertEqual(row["payload"]["loopware_action"]["action"], "answered")
        self.assertEqual(db.log[T1]["action"], "answered")  # 判断ログは answered（done とは別）
        self.assertEqual(db.log[T1]["payload"]["answered_via"], "button")

    def test_non_pending_is_left_alone(self):
        for st in ("sent", "skipped", "snoozed", "done"):
            db = FakeDb([pending(T1, st)])
            res, _ = tri.close_answered(db, T1, via="item", now=NOW)
            self.assertEqual(res, "not_pending")
            self.assertEqual(db.rows[T1]["status"], st)
            self.assertNotIn(("close", T1), db.calls)

    def test_missing_row_and_read_failure_do_not_close(self):
        self.assertEqual(tri.close_answered(FakeDb([]), T1, via="item", now=NOW)[0], "not_found")
        db = FakeDb([pending(T1)], fail=True)
        self.assertEqual(tri.close_answered(db, T1, via="item", now=NOW)[0], "error")
        self.assertEqual(db.rows[T1]["status"], "pending")

    def test_race_changed_between_read_and_write(self):
        db = FakeDb([pending(T1)])
        orig = db.get_triage

        def racy(tid):
            r = orig(tid)
            db.rows[tid]["status"] = "sent"  # 読んだ後に別の所で動いた
            return {**r}

        db.get_triage = racy
        self.assertEqual(tri.close_answered(db, T1, via="item", now=NOW)[0], "not_pending")
        self.assertEqual(db.rows[T1]["status"], "sent")

    def test_ambiguous_or_unlinked_never_touch_db(self):
        db = FakeDb([pending(T1), pending(T2)])
        self.assertEqual(tri.close_for_candidates([], via="item", db=db)[0], "no_link")
        self.assertEqual(tri.close_for_candidates([T1, T2], via="item", db=db)[0], "ambiguous")
        self.assertEqual(db.calls, [])
        self.assertEqual({r["status"] for r in db.rows.values()}, {"pending"})


class RestTest(unittest.TestCase):
    def test_close_only_patches_pending_rows(self):
        seen = []

        class Resp:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return self.body.encode()

        def opener(req, timeout=0):
            seen.append((req.get_method(), req.full_url, req.data))
            return Resp("[]")

        db = tri.TriageDb({"JARVIS_SUPABASE_URL": "https://x.example", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "k"}, opener)
        self.assertFalse(db.close_if_pending(T1, {}, "t"))  # 0 行＝閉じていない
        m, url, data = seen[0]
        self.assertEqual(m, "PATCH")
        self.assertIn("status=eq.pending", url)
        self.assertIn(f"id=eq.{T1}", url)
        self.assertEqual(json.loads(data)["status"], "done")
        self.assertNotIn("DELETE", [s[0] for s in seen])

    def test_no_env_does_not_close(self):
        res, _ = tri.close_for_candidates([T1], via="item", env={})
        self.assertEqual(res, "error")


def closer_spy(store):
    def closer(cands, *, via, item=None, db=None, env=None):
        store.append((list(cands), via, item))
        return tri.close_for_candidates(cands, via=via, item=item, db=store_db[0])

    return closer


store_db = [None]


class FlowBase(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d))
        self.dir = Path(d)
        self.ledger = lib.Ledger(self.dir / "sent.jsonl")
        self.db = FakeDb([pending(T1), pending(T2)])
        store_db[0] = self.db
        self.calls = []
        self.closer = closer_spy(self.calls)

    def send(self, ask_id, item, tids):
        card = CardTest.card(CardTest())
        self.ledger.append(post.sent_record(ask_id, "001", "ボット", item, card, ["Aで", "Bで"], 1, "slack:T1:D1:1.1", tids))


A1, A2, A3 = "wa-0123456789abcdef", "wa-1123456789abcdef", "wa-2123456789abcdef"


class ButtonFlowTest(FlowBase):
    ROW = {"ask_id": A1, "bot": "001", "item": "10", "choice": 1, "choice_label": "Aで", "picked_at": "t"}

    def deliver(self):
        cfg = inbox.load_config(self.dir / "none.json")
        cfg["set_in_progress"] = False
        cmd = lambda c, **kw: SimpleNamespace(returncode=0, stderr="", stdout="")  # noqa: E731
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = inbox.main(["deliver", "--bot", "001"], picks=FakePicks([dict(self.ROW)]), ledger=self.ledger, runner=FakeRun(),
                            cfg=cfg, fails_path=self.dir / "f.json", cmd_runner=cmd, closer=self.closer)
        return rc, buf.getvalue()

    def test_single_link_closes_desk_row(self):
        self.send(A1, "10", [T1])
        _, out = self.deliver()
        self.assertEqual(self.db.rows[T1]["status"], "done")
        self.assertEqual(self.db.log[T1]["action"], "answered")
        self.assertEqual(self.db.rows[T2]["status"], "pending")  # 無関係の行は触らない
        self.assertIn("回答済みにした", out)

    def test_no_link_leaves_everything(self):
        self.send(A1, "10", [])
        self.deliver()
        self.assertEqual({r["status"] for r in self.db.rows.values()}, {"pending"})
        self.assertEqual(self.db.calls, [])

    def test_two_links_leave_everything(self):
        self.send(A1, "10", [T1, T2])
        _, out = self.deliver()
        self.assertEqual({r["status"] for r in self.db.rows.values()}, {"pending"})
        self.assertIn("決まらず", out)

    def test_done_command_closes_once(self):
        self.send(A1, "10", [T1])
        picks = FakePicks([dict(self.ROW)])
        for _ in range(2):  # 2 回目は届け済み＝何もしない
            with redirect_stdout(io.StringIO()):
                inbox.main(["done", A1], picks=picks, ledger=self.ledger, runner=FakeRun(), closer=self.closer)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.db.rows[T1]["status"], "done")


class ReplyFlowTest(FlowBase):
    def mark(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = post.mark_main(argv, ledger=self.ledger, runner=FakeRun(), closer=self.closer)
        return rc, buf.getvalue()

    def test_sent_record_keeps_triage_ids_only_when_given(self):
        self.send(A1, "10", [T1])
        self.send(A2, "11", None)
        asks = self.ledger.asks()
        self.assertEqual(asks[A1]["triage_ids"], [T1])
        self.assertNotIn("triage_ids", asks[A2])

    def test_mark_answered_closes_single_link(self):
        self.send(A1, "10", [T1])
        rc, _ = self.mark(["mark-answered", "--ask-id", A1, "--choice", "2"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.db.rows[T1]["status"], "done")
        self.assertEqual(self.db.log[T1]["payload"]["answered_via"], "reply")

    def test_dry_run_and_already_do_not_close(self):
        self.send(A1, "10", [T1])
        self.mark(["mark-answered", "--ask-id", A1, "--choice", "1", "--dry-run"])
        self.assertEqual(self.db.rows[T1]["status"], "pending")
        self.mark(["mark-answered", "--ask-id", A1, "--choice", "1"])
        self.db.rows[T1]["status"] = "pending"  # デスクで戻された
        self.mark(["mark-answered", "--ask-id", A1, "--choice", "1"])  # もう印あり
        self.assertEqual(self.db.rows[T1]["status"], "pending")

    def test_mark_answered_two_links_or_none_leave_rows(self):
        self.send(A1, "10", [T1, T2])
        self.send(A2, "11", [])
        self.mark(["mark-answered", "--ask-id", A1, "--choice", "1"])
        self.mark(["mark-answered", "--ask-id", A2, "--text", "言葉"])
        self.assertEqual({r["status"] for r in self.db.rows.values()}, {"pending"})

    def test_post_rejects_bad_or_test_triage_id(self):
        for argv in (["--triage-id", "x"], ["--triage-id", T1, "--item", "test"]):
            base = ["--bot-id", "001", "--bot-name", "ボット", "--item", "10", "--question", "問い", "--option", "A", "--option", "B", "--dry-run"]
            if "--item" in argv:
                base[base.index("--item") + 1] = "test"
                argv = argv[:2]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(post.main(base + argv), 2)


class ItemSyncTest(FlowBase):
    def rows(self, *specs):
        return [{"action": a, "target_id": n} for a, n in specs]

    def run_close(self, rows):
        return sync.close_answered_desk_rows(rows, self.ledger.asks(), self.closer)

    def test_answer_on_single_linked_item_closes(self):
        self.send(A1, "10", [T1])
        out = self.run_close(self.rows(("answer", "10")))
        self.assertEqual([o[1] for o in out], ["closed"])
        self.assertEqual(self.db.rows[T1]["status"], "done")
        self.assertEqual(self.db.log[T1]["payload"]["item"], "10")

    def test_skip_and_comment_are_not_answers(self):
        self.send(A1, "10", [T1])
        self.assertEqual(self.run_close(self.rows(("skip", "10"), ("comment", "10"))), [])
        self.assertEqual(self.db.rows[T1]["status"], "pending")

    def test_item_with_two_candidate_rows_is_left(self):
        self.send(A1, "10", [T1])
        self.send(A2, "10", [T2])
        out = self.run_close(self.rows(("answer", "10")))
        self.assertEqual([o[1] for o in out], ["ambiguous"])
        self.assertEqual({r["status"] for r in self.db.rows.values()}, {"pending"})

    def test_unlinked_item_is_silent_and_untouched(self):
        self.send(A1, "10", [T1])
        self.assertEqual(self.run_close(self.rows(("answer", "99"))), [])
        self.assertEqual(self.db.calls, [])

    def test_two_answers_on_one_item_resolve_once(self):
        self.send(A1, "10", [T1])
        self.run_close(self.rows(("answer", "10"), ("answer", "10")))
        self.assertEqual(len(self.calls), 1)


class FakeSb:
    """owner_decisions だけ持つ supabase client の代わり（idem_key の既存確認と insert）。"""

    def __init__(self, have=()):
        self.have = set(have)
        self.inserted = []

    def table(self, name):
        return self

    def select(self, *a):
        return self

    def in_(self, col, keys):
        self._keys = keys
        return self

    def insert(self, rows):
        self.inserted.extend(rows)
        return self

    def execute(self):
        if hasattr(self, "_keys"):
            keys, self._keys = self._keys, None
            del self._keys
            return SimpleNamespace(data=[{"payload": {"idem_key": k}} for k in keys if k in self.have])
        return SimpleNamespace(data=[])


class SyncIntegrationTest(FlowBase):
    def rows(self):
        return [
            {"action": "answer", "target_id": "10", "payload": {"idem_key": "k1"}},
            {"action": "answer", "target_id": "10", "payload": {"idem_key": "k-old"}},
        ]

    def run_sync(self, apply, have=()):
        sb = FakeSb(have)
        orig = (sync.supabase_client, sync.collect, sync.load_state, sync.save_state)
        sync.supabase_client = lambda: sb
        sync.collect = lambda run, since_ms, workers=6: (self.rows(), 1)
        sync.load_state = lambda: {}
        sync.save_state = lambda st: None
        self.addCleanup(lambda: [setattr(sync, n, v) for n, v in zip(("supabase_client", "collect", "load_state", "save_state"), orig)])
        return sync.sync(since="2026-12-01", apply=apply, ledger=self.ledger, closer=self.closer)

    def test_dry_run_never_closes(self):
        self.send(A1, "10", [T1])
        self.run_sync(False)
        self.assertEqual(self.db.rows[T1]["status"], "pending")

    def test_apply_closes_only_for_newly_recorded_answers(self):
        self.send(A1, "10", [T1])
        res = self.run_sync(True, have={"k-old", "k1"})  # 既に記録済み＝新しい答えではない
        self.assertNotIn("desk_closed", res)
        self.assertEqual(self.db.rows[T1]["status"], "pending")
        res = self.run_sync(True, have={"k-old"})
        self.assertEqual(res["desk_closed"][0][1], "closed")
        self.assertEqual(self.db.rows[T1]["status"], "done")


if __name__ == "__main__":
    unittest.main()
