"""判断の問いをアイテムと Slack で揃える（watch_ask_sync・アイテム567）。orca は呼ばない（差し替え）。"""

from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import watch_ask_digest as dg  # noqa: E402
import watch_ask_inbox as inbox  # noqa: E402
import watch_ask_lib as lib  # noqa: E402
import watch_ask_post as post  # noqa: E402
import watch_ask_sync as sync  # noqa: E402

DAY = time.mktime((2026, 12, 19, 12, 0, 0, 0, 0, -1))
POSTED_MS = int(time.time() * 1000) - 60_000  # 台帳の posted_at（今）より前に問いを出した
LATER = int(time.time() * 1000) + 3_600_000  # 台帳の posted_at より後（全体テストは import から1分超えて走るので余裕を1時間）


def item_data(status="needs_you", answer=None, answer_at=LATER, asked_at=POSTED_MS, options=("見つかった", "まだ"), moved_at=None):
    """orca bot item show --json の result の形。"""
    ev = [
        {"id": "e1", "kind": "commented", "actor": {"kind": "bot"}, "at": asked_at,
         "data": {"text": "q", "ask": {"questions": [{"prompt": "q", "options": [{"label": o} for o in options]}]}}},
    ]
    if answer is not None:
        ev.append({"id": "e2", "kind": "commented", "actor": {"kind": "owner"}, "at": answer_at, "data": {"text": answer, "answers": "e1"}})
        ev.append({"id": "e3", "kind": "status", "actor": {"kind": "owner"}, "at": answer_at, "data": {"from": "needs_you", "to": "in_progress", "cause": "answer"}})
    if moved_at is not None:
        ev.append({"id": "e4", "kind": "status", "actor": {"kind": "bot"}, "at": moved_at, "data": {"from": "needs_you", "to": status}})
    return {"item": {"number": 1, "status": status}, "events": ev}


class Reader:
    def __init__(self, by_item):
        self.by_item = by_item
        self.calls = []

    def __call__(self, item):
        self.calls.append(item)
        return self.by_item.get(item)


class SlackRunner:
    """orca slack post/edit/react と orca bot item comment/set を記録する。"""

    def __init__(self, fail_edit=False):
        self.calls = []
        self.texts = []
        self.fail_edit = fail_edit

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if "--text-file" in cmd:
            self.texts.append(Path(cmd[cmd.index("--text-file") + 1]).read_text(encoding="utf-8"))
        if self.fail_edit and cmd[:3] == ["orca", "slack", "edit"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="no")
        out = json.dumps({"result": {"target": {"ref": "slack:T1:D1:1.2"}}}) if cmd[:3] == ["orca", "slack", "post"] else "ok"
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    def slack(self, verb):
        return [c for c in self.calls if c[:3] == ["orca", "slack", verb]]


class Logs:
    def __init__(self):
        self.rows = []

    def __call__(self, kind, ask, **kw):
        self.rows.append((kind, ask.get("ask_id"), kw))
        return True

    def kinds(self):
        return [r[0] for r in self.rows]


class FakePicks:
    def __init__(self, rows=None):
        self.rows = {r["ask_id"]: r for r in rows or []}
        self.marked = []
        self.inserted = []

    def insert(self, ask_id, bot, item, choice, label):
        self.inserted.append((ask_id, choice))
        return True

    def pending(self, bot):
        return [r for a, r in self.rows.items() if r["bot"] == bot and a not in self.marked]

    def mark_delivered(self, ask_id, note, at):
        if ask_id in self.marked:
            return None
        self.marked.append(ask_id)
        return self.rows.get(ask_id)


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d))
        self.ledger = lib.Ledger(Path(d) / "sent.jsonl")
        self.queue = lib.Queue(Path(d) / "queue.jsonl")
        self.logs = Logs()

    def add(self, item, q="問い", opts=("見つかった", "まだ"), bot="001", name="大佐"):
        aid = lib.new_ask_id()
        card = {"title": f"【{name}・アイテム{item}】{q}"}
        self.ledger.append(post.sent_record(aid, bot, name, item, card, list(opts), 1, "", None, q, queued=True))
        self.queue.enqueue(aid, bot, item)
        return aid

    def digest(self, runner=None):
        buf = io.StringIO()
        dg.send(self.ledger, self.queue, runner or SlackRunner(), now=DAY, to="user:U1", out=lambda s: buf.write(s + "\n"))
        return buf.getvalue()

    def quiet(self):
        return lambda s: None


class VerdictTest(Base):
    def test_answer_maps_to_option_number(self):
        aid = self.add("10")
        a = self.ledger.asks()[aid]
        v = sync.verdict(a, item_data(answer="まだ"))
        self.assertEqual((v["kind"], v["choice"]), ("answered", 2))

    def test_answer_before_post_is_ignored(self):
        aid = self.add("10")
        a = self.ledger.asks()[aid]
        v = sync.verdict(a, item_data(answer="まだ", answer_at=POSTED_MS - 3_600_000))
        self.assertEqual(v["kind"], "open")

    def test_free_text_is_unclear(self):
        aid = self.add("10")
        a = self.ledger.asks()[aid]
        v = sync.verdict(a, item_data(answer="明日もう一度見てから"))
        self.assertIsNone(v["choice"])
        self.assertEqual(sync.compare(1, v), "unclear")

    def test_closed_and_moved(self):
        aid = self.add("10")
        a = self.ledger.asks()[aid]
        self.assertEqual(sync.verdict(a, item_data(status="done"))["kind"], "closed")
        self.assertEqual(sync.verdict(a, item_data(status="in_progress", moved_at=LATER))["kind"], "moved")
        self.assertEqual(sync.verdict(a, item_data(status="in_progress"))["kind"], "open")  # 動きの記録が無ければ触らない
        self.assertEqual(sync.verdict(a, None)["kind"], "unknown")


class ItemToSlackTest(Base):
    def test_queued_answered_in_item_is_dropped_without_slack(self):
        aid = self.add("10")
        r = SlackRunner()
        rc = sync.precheck(self.ledger, Reader({"10": item_data(answer="見つかった")}), logger=self.logs, out=self.quiet())
        self.assertEqual(rc, 1)  # DM の編集は要らない＝AI を起こさない
        self.assertEqual(self.queue.pending(), [])
        a = self.ledger.asks()[aid]
        self.assertEqual((a["state"], a["last"]["via"]), ("answered", "item"))
        self.assertEqual(r.calls, [])
        self.assertEqual(self.logs.kinds(), ["item_to_slack"])

    def test_digest_send_skips_settled(self):
        self.add("10", q="一つ目")
        self.add("11", q="二つ目")
        r = SlackRunner()
        buf = io.StringIO()
        dg.send(self.ledger, self.queue, r, now=DAY, to="user:U1", out=lambda s: buf.write(s + "\n"),
                reader=Reader({"10": item_data(status="canceled"), "11": item_data()}), logger=self.logs)
        self.assertEqual(len(r.slack("post")), 1)
        self.assertIn("二つ目", r.texts[0])
        self.assertNotIn("一つ目", r.texts[0])
        self.assertIn("アイテムで済んだ 1 件は送らない", buf.getvalue())

    def test_sent_digest_line_gets_item_mark_by_edit(self):
        aid = self.add("10", q="調査票は？")
        self.add("11", q="催促は？")
        self.digest()
        reader = Reader({"10": item_data(answer="まだ"), "11": item_data()})
        self.assertEqual(sync.precheck(self.ledger, reader, logger=self.logs, out=self.quiet()), 0)  # 編集が要る＝起こす
        r = SlackRunner()
        self.assertEqual(sync.apply(self.ledger, reader, runner=r, logger=self.logs, out=self.quiet()), 0)
        self.assertEqual(len(r.slack("edit")), 1)
        self.assertEqual(r.slack("post"), [])  # 新しい投稿はしない
        self.assertIn("✅アイテムで回答済み：まだ", r.texts[0])
        self.assertIn("催促は？", r.texts[0])
        self.assertEqual(self.ledger.asks()[aid]["state"], "answered")
        # 2 回目は何もしない
        self.assertEqual(sync.precheck(self.ledger, reader, logger=self.logs, out=self.quiet()), 1)

    def test_apply_dry_run_changes_nothing(self):
        aid = self.add("10")
        self.digest()
        r = SlackRunner()
        sync.apply(self.ledger, Reader({"10": item_data(answer="まだ")}), runner=r, dry_run=True, logger=self.logs, out=self.quiet())
        self.assertEqual(r.calls, [])
        self.assertEqual(self.ledger.asks()[aid]["state"], "open")
        self.assertEqual(self.logs.rows, [])

    def test_edit_failure_still_records_once(self):
        aid = self.add("10")
        self.digest()
        reader = Reader({"10": item_data(answer="まだ")})
        sync.apply(self.ledger, reader, runner=SlackRunner(fail_edit=True), logger=self.logs, out=self.quiet())
        self.assertEqual(self.ledger.asks()[aid]["state"], "answered")
        self.assertEqual(sync.precheck(self.ledger, reader, logger=self.logs, out=self.quiet()), 1)  # 繰り返し起こさない


class DoubleAnswerTest(Base):
    def test_item_first_conflict_on_reply(self):
        aid = self.add("10")
        self.digest()
        picks = FakePicks()
        r = SlackRunner()
        buf = io.StringIO()
        rc = dg.reply("A1", self.ledger, picks, r, out=lambda s: buf.write(s + "\n"),
                      reader=Reader({"10": item_data(answer="まだ", answer_at=LATER)}), logger=self.logs)
        self.assertEqual(rc, 0)
        self.assertEqual(picks.inserted, [])  # Slack の答えは使わない（上書きしない）
        self.assertIn("先にアイテムで「まだ」と回答済み", buf.getvalue())
        self.assertIn("知らせ:", buf.getvalue())
        self.assertTrue(any("⚠" in t for t in r.texts))
        self.assertEqual(r.slack("post"), [])
        self.assertIn("double_conflict", self.logs.kinds())
        self.assertEqual(self.ledger.asks()[aid]["last"]["via"], "item")

    def test_item_first_same_is_quiet(self):
        self.add("10")
        self.digest()
        buf = io.StringIO()
        r = SlackRunner()
        dg.reply("A2", self.ledger, FakePicks(), r, out=lambda s: buf.write(s + "\n"),
                 reader=Reader({"10": item_data(answer="まだ", answer_at=LATER)}), logger=self.logs)
        self.assertNotIn("知らせ:", buf.getvalue())
        self.assertFalse(any("⚠" in t for t in r.texts))
        self.assertIn("double_same", self.logs.kinds())

    def test_reply_to_letter_already_closed_by_item(self):
        self.add("10")
        self.add("11")
        self.digest()
        reader = Reader({"10": item_data(answer="まだ"), "11": item_data()})
        sync.apply(self.ledger, reader, runner=SlackRunner(), logger=self.logs, out=self.quiet())
        picks = FakePicks()
        buf = io.StringIO()
        rc = dg.reply("A1 B2", self.ledger, picks, SlackRunner(), out=lambda s: buf.write(s + "\n"), reader=reader, logger=self.logs)
        self.assertEqual(rc, 0)
        self.assertEqual(len(picks.inserted), 1)  # B だけ記録
        self.assertIn("A は先にアイテムで", buf.getvalue())
        self.assertIn("double_conflict", self.logs.kinds())

    def test_slack_first_then_item_conflict_marks_line(self):
        aid = self.add("10")
        self.digest()
        dg.reply("A1", self.ledger, FakePicks(), SlackRunner(), out=self.quiet(), reader=Reader({"10": item_data()}), logger=self.logs)
        later = int(time.time() * 1000) + 120_000
        reader = Reader({"10": item_data(status="in_progress", answer="まだ", answer_at=later)})
        self.assertEqual(sync.precheck(self.ledger, reader, logger=self.logs, out=self.quiet()), 0)
        r = SlackRunner()
        sync.apply(self.ledger, reader, runner=r, logger=self.logs, out=self.quiet())
        self.assertIn("⚠", r.texts[0])
        self.assertIn("先の「1見つかった」で進めています", r.texts[0])
        self.assertEqual(self.ledger.asks()[aid]["noted"], "conflict")
        self.assertEqual(sync.precheck(self.ledger, reader, logger=self.logs, out=self.quiet()), 1)

    def test_new_question_after_slack_answer_is_not_double(self):
        self.add("10")
        self.digest()
        dg.reply("A1", self.ledger, FakePicks(), SlackRunner(), out=self.quiet(), reader=Reader({"10": item_data()}), logger=self.logs)
        later = int(time.time() * 1000) + 120_000
        reader = Reader({"10": item_data(status="in_progress", answer="まだ", answer_at=later + 1, asked_at=later)})
        self.assertEqual(sync.plan(self.ledger, reader), [])


class SlackToItemTest(Base):
    CFG = dict(inbox.DEFAULTS)

    def row(self, aid, choice=1, label="見つかった", item="10"):
        from datetime import datetime, timezone

        picked = datetime.fromtimestamp((LATER + 300_000) / 1000, tz=timezone.utc).isoformat(timespec="seconds")
        return {"ask_id": aid, "bot": "001", "item": item, "choice": choice, "choice_label": label, "picked_at": picked}

    def run_inbox(self, argv, picks, reader, cmd):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = inbox.main(argv, picks=picks, ledger=self.ledger, runner=SlackRunner(), cfg=self.CFG, cmd_runner=cmd, reader=reader, logger=self.logs, closer=lambda *a, **k: ("no_link", ""))
        return rc, buf.getvalue()

    def test_done_moves_needs_you_to_in_progress(self):
        aid = self.add("10")
        picks = FakePicks([self.row(aid)])
        cmd = SlackRunner()
        rc, out = self.run_inbox(["pending", "--bot", "001"], picks, Reader({"10": item_data()}), cmd)
        self.assertIn("Slack で答え: 1 見つかった", json.loads(out.splitlines()[0])["comment"])
        rc, out = self.run_inbox(["done", aid], picks, Reader({"10": item_data()}), cmd)
        self.assertEqual(rc, 0)
        self.assertIn(["orca", "bot", "item", "set", "10", "--status", "in-progress"], cmd.calls)
        self.assertIn("In progress", out)
        self.assertIn("slack_to_item", self.logs.kinds())
        self.assertEqual(sync.stats(self.ledger, out=self.quiet())["slack_to_item"], 1)

    def test_done_leaves_status_if_not_needs_you(self):
        aid = self.add("10")
        cmd = SlackRunner()
        self.run_inbox(["done", aid], FakePicks([self.row(aid)]), Reader({"10": item_data(status="in_progress")}), cmd)
        self.assertFalse(any(c[:4] == ["orca", "bot", "item", "set"] for c in cmd.calls))

    def test_pending_item_first_conflict_comments_and_hides(self):
        aid = self.add("10")
        picks = FakePicks([self.row(aid, 1, "見つかった")])
        cmd = SlackRunner()
        # アイテムの答え（LATER）が Slack（picked_at＝LATER＋5分）より前
        reader = Reader({"10": item_data(answer="まだ", answer_at=LATER)})
        rc, out = self.run_inbox(["pending", "--bot", "001"], picks, reader, cmd)
        self.assertEqual(out.strip(), "")  # ボットへは出さない
        comments = [c for c in cmd.calls if c[:4] == ["orca", "bot", "item", "comment"]]
        self.assertEqual(len(comments), 1)
        self.assertIn("先のアイテムの答え「まだ」を正", comments[0][-1])
        self.assertEqual(picks.marked, [aid])
        self.assertIn("double_conflict", self.logs.kinds())


class StatsTest(Base):
    def test_counts(self):
        self.add("10")
        sync.precheck(self.ledger, Reader({"10": item_data(answer="まだ")}), logger=self.logs, out=self.quiet())
        c = sync.stats(self.ledger, out=self.quiet())
        self.assertEqual(c["item_to_slack"], 1)

    def test_to_ms(self):
        self.assertEqual(sync.to_ms("2026-12-20T15:00:00+0900"), sync.to_ms("2026-12-20T06:00:00+00:00"))
        self.assertIsNone(sync.to_ms(""))


if __name__ == "__main__":
    unittest.main()
