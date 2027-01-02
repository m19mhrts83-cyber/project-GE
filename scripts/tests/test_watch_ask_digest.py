"""判断 DM のまとめ通知（watch_ask_digest / watch_ask_post の積む・--now / watch_ask_lib の Queue）。"""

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
import watch_ask_lib as lib  # noqa: E402
import watch_ask_post as post  # noqa: E402

DAY = time.mktime((2026, 12, 19, 12, 0, 0, 0, 0, -1))
NIGHT = time.mktime((2026, 12, 19, 23, 30, 0, 0, 0, -1))
EARLY = time.mktime((2026, 12, 19, 6, 59, 0, 0, 0, -1))
SEVEN = time.mktime((2026, 12, 19, 7, 0, 0, 0, 0, -1))


class FakePicks:
    def __init__(self):
        self.rows = {}

    def insert(self, ask_id, bot, item, choice, label):
        if ask_id in self.rows:
            return False
        self.rows[ask_id] = (bot, item, choice, label)
        return True


class Runner:
    """subprocess.run の代わり。orca slack post / edit / react を記録する。"""

    def __init__(self, fail=False):
        self.calls = []
        self.texts = []
        self.fail = fail

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if "--text-file" in cmd:
            self.texts.append(Path(cmd[cmd.index("--text-file") + 1]).read_text(encoding="utf-8"))
        if self.fail:
            return SimpleNamespace(returncode=1, stdout="", stderr="This isn't a bot's chat.")
        out = json.dumps({"result": {"target": {"ref": "slack:T1:D1:1.2"}}}) if cmd[2] == "post" else "ok"
        return SimpleNamespace(returncode=0, stdout=out, stderr="")


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d))
        self.ledger = lib.Ledger(Path(d) / "sent.jsonl")
        self.queue = lib.Queue(Path(d) / "queue.jsonl")

    def add(self, item, q="問い", opts=("見つかった", "まだ"), bot="001", name="大佐", rec=1):
        """post.py の既定（積む）と同じ記録を作る。"""
        aid = lib.new_ask_id()
        card = {"title": f"【{name}・アイテム{item}】{q}"}
        self.ledger.append(post.sent_record(aid, bot, name, item, card, list(opts), rec, "", None, q, queued=True))
        self.queue.enqueue(aid, bot, item)
        return aid

    def send(self, now=DAY, runner=None, **kw):
        buf = io.StringIO()
        rc = dg.send(self.ledger, self.queue, runner or Runner(), now=now, to="user:U1", out=lambda s: buf.write(s + "\n"), **kw)
        return rc, buf.getvalue()


class SendTest(Base):
    def test_zero_sends_nothing(self):
        r = Runner()
        rc, out = self.send(runner=r)
        self.assertEqual(rc, 0)
        self.assertEqual(r.calls, [])
        self.assertIn("0 件", out)

    def test_one_digest_format(self):
        self.add("337", "調査票は見つかった？")
        self.add("498", "催促を送る？", ("送る", "待つ"), name="ペド", bot="500")
        r = Runner()
        rc, _ = self.send(runner=r)
        self.assertEqual(rc, 0)
        self.assertEqual(len(r.texts), 1)
        self.assertEqual(
            r.texts[0],
            "【判断まとめ 2件】\nA 大佐337 調査票は見つかった？\n  1見つかった⭐ 2まだ\nB ペド498 催促を送る？\n  1送る⭐ 2待つ\n→ 「A1 B2」で返信（音声OK・一部だけでも可）",
        )
        self.assertEqual(self.queue.pending(), [])
        self.assertEqual(sorted(dg.open_digested(self.ledger)), ["A", "B"])

    def test_limit_five_and_carry_oldest_first(self):
        ids = [self.add(str(100 + i)) for i in range(7)]
        r = Runner()
        _, out = self.send(runner=r)
        self.assertIn("繰り越し 2 件", out)
        self.assertIn("5件", r.texts[0])
        self.assertNotIn("大佐105", r.texts[0])
        self.assertEqual([q["ask_id"] for q in self.queue.pending()], ids[5:])
        # 次の回に残り 2 件（文字は開いている A〜E と重ならない）
        r2 = Runner()
        self.send(runner=r2)
        self.assertIn("F 大佐105", r2.texts[0])
        self.assertIn("G 大佐106", r2.texts[0])
        self.assertEqual(self.queue.pending(), [])

    def test_night_holds_and_seven_sends(self):
        self.add("1")
        r = Runner()
        for t in (NIGHT, EARLY):
            _, out = self.send(now=t, runner=r)
            self.assertIn("送らない", out)
        self.assertEqual(r.calls, [])
        self.assertEqual(len(self.queue.pending()), 1)
        self.send(now=SEVEN, runner=r)
        self.assertEqual(len(r.texts), 1)

    def test_same_item_keeps_newest_only(self):
        old = self.add("337", "古い問い")
        new = self.add("337", "新しい問い")
        r = Runner()
        self.send(runner=r)
        self.assertIn("新しい問い", r.texts[0])
        self.assertNotIn("古い問い", r.texts[0])
        self.assertIn("1件", r.texts[0])
        asks = self.ledger.asks()
        self.assertEqual(asks[old]["state"], "withdrawn")
        self.assertEqual(asks[new]["digest_id"] is not None, True)

    def test_answered_while_queued_is_skipped(self):
        a = self.add("1")
        self.add("2")
        res, _ = lib.apply_mark(self.ledger, self.ledger.asks()[a], "answered", choice=1, label="見つかった", via="reply", runner=Runner())
        self.assertEqual(res, "marked")
        r = Runner()
        self.send(runner=r)
        self.assertIn("1件", r.texts[0])
        self.assertNotIn("大佐1 ", r.texts[0])

    def test_failed_post_keeps_queue(self):
        self.add("1")
        rc, out = self.send(runner=Runner(fail=True))
        self.assertEqual(rc, 3)
        self.assertEqual(len(self.queue.pending()), 1)
        self.assertEqual(dg.open_digested(self.ledger), {})

    def test_test_item_title(self):
        self.add("test", "ボタンの試し")
        r = Runner()
        self.send(runner=r)
        self.assertTrue(r.texts[0].startswith("【判断まとめ 1件・試し】\nA 大佐試し ボタンの試し"))

    def test_test_items_are_not_deduped(self):
        self.add("test", "試し1")
        self.add("test", "試し2")
        r = Runner()
        self.send(runner=r)
        self.assertIn("2件・試し", r.texts[0].replace("【判断まとめ 2件・試し】", "2件・試し"))
        self.assertIn("A 大佐試し 試し1", r.texts[0])
        self.assertIn("B 大佐試し 試し2", r.texts[0])

    def test_precheck(self):
        out = []
        self.assertEqual(dg.precheck(self.ledger, self.queue, DAY, out.append), 1)
        self.add("1")
        self.assertEqual(dg.precheck(self.ledger, self.queue, DAY, out.append), 0)
        self.assertEqual(dg.precheck(self.ledger, self.queue, NIGHT, out.append), 1)

    def test_precheck_waits_when_letters_exhausted_and_wakes_after_reply(self):
        """返事で文字が空いた次の回に exit 0 になる（アイテム882・架空の待ち行列）。"""
        out = []
        for i in range(26):  # A〜Z を使い切る（5 問ずつ 6 通）
            self.add(str(1000 + i))
        for _ in range(6):
            self.send()
        self.assertEqual(len(dg.open_digested(self.ledger)), 26)
        self.add("2000")  # 27 件目が待ち行列に残る
        self.assertEqual(dg.precheck(self.ledger, self.queue, DAY, out.append), 1)  # 文字が無い→起こさない
        self.assertTrue(any("空きが無い" in o for o in out))
        dg.reply("A1", self.ledger, FakePicks(), Runner(), out=lambda s: None)  # 1 問答える→A が空く
        self.assertEqual(dg.precheck(self.ledger, self.queue, DAY, out.append), 0)
        self.assertEqual(dg.precheck(self.ledger, self.queue, NIGHT, out.append), 1)

    def test_precheck_ignores_superseded_and_does_not_write(self):
        self.add("5", "古い")
        self.add("5", "新しい")  # 同じアイテムは新しい方だけ数える
        before = self.queue.path.read_text(encoding="utf-8") if hasattr(self.queue, "path") else None
        out = []
        self.assertEqual(dg.precheck(self.ledger, self.queue, DAY, out.append), 0)
        self.assertIn("まとめ待ち 1 件", out[0])
        if before is not None:
            self.assertEqual(self.queue.path.read_text(encoding="utf-8"), before)


def at(h, m=0, day=19):
    return time.mktime((2026, 12, day, h, m, 0, 0, 0, -1))


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t))


class HoldTest(Base):
    """同じ案件の2回目以降は朝・夜の回まで待つ（アイテム889）。架空のアイテム番号だけ。"""

    def shown(self, item, when, answered_at=None, bot="001", name="大佐"):
        """前の問いを、when にまとめ DM へ出した状態で台帳に作る（答えた時刻 answered_at があれば答え済み）。"""
        aid = self.add(item, "前の問い", bot=bot, name=name)
        self.queue.dequeue(aid, "sent")
        self.ledger.append({"ask_id": aid, "event": "digested", "digest_id": "dg-x", "letter": "A", "ref": "", "at": iso(when)})
        if answered_at is not None:
            self.ledger.append({"ask_id": aid, "event": "answered", "at": iso(answered_at), "via": "reply", "choice": 1, "label": "見つかった"})
        return aid

    def test_first_ask_of_the_day_goes_out(self):
        self.add("337")
        r = Runner()
        self.send(now=at(12), runner=r)
        self.assertEqual(len(r.texts), 1)

    def test_second_ask_same_item_same_day_waits(self):
        self.shown("337", at(9))
        new = self.add("337", "2回目の問い")
        r = Runner()
        _, out = self.send(now=at(12), runner=r)
        self.assertEqual(r.calls, [])
        self.assertIn("朝・夜", out)
        self.assertEqual([q["ask_id"] for q in self.queue.pending()], [new])  # 外さない
        self.assertEqual(self.ledger.asks()[new]["state"], "open")  # 取り下げない
        self.assertEqual(dg.precheck(self.ledger, self.queue, at(12), lambda s: None), 1)  # AI を起こさない

    def test_held_ask_goes_out_in_morning_and_evening_slots(self):
        self.shown("337", at(9))
        self.add("337", "2回目の問い")
        self.assertEqual(dg.precheck(self.ledger, self.queue, at(21, 0), lambda s: None), 0)
        r = Runner()
        self.send(now=at(21, 30), runner=r)
        self.assertIn("2回目の問い", r.texts[0])
        self.assertEqual(self.queue.pending(), [])

    def test_prior_ask_on_another_day_does_not_hold(self):
        self.shown("337", at(21, 0, day=18))
        self.add("337", "今日の1回目")
        r = Runner()
        self.send(now=at(12), runner=r)
        self.assertEqual(len(r.texts), 1)

    def test_conversation_in_progress_goes_out_at_once(self):
        self.shown("337", at(9), answered_at=at(11, 40))
        self.add("337", "答えた直後の続き")
        r = Runner()
        self.send(now=at(12), runner=r)
        self.assertEqual(len(r.texts), 1)

    def test_answered_long_ago_is_not_conversation(self):
        self.shown("337", at(8), answered_at=at(9))
        self.add("337", "数時間あとの問い")
        r = Runner()
        self.send(now=at(12), runner=r)
        self.assertEqual(r.calls, [])

    def test_other_item_and_test_item_are_not_held(self):
        self.shown("337", at(9))
        self.shown("test", at(9))
        self.add("498", bot="500", name="ペド")
        self.add("test", "試しの問い")
        r = Runner()
        self.send(now=at(12), runner=r)
        self.assertEqual(len(r.texts), 1)
        self.assertIn("ペド498", r.texts[0])
        self.assertIn("試し", r.texts[0])

    def test_held_does_not_block_others_in_same_digest(self):
        self.shown("337", at(9))
        held = self.add("337", "2回目")
        self.add("498", "別の案件", bot="500", name="ペド")
        r = Runner()
        self.send(now=at(12), runner=r)
        self.assertIn("別の案件", r.texts[0])
        self.assertNotIn("2回目", r.texts[0])
        self.assertIn("1件", r.texts[0])
        self.assertEqual([q["ask_id"] for q in self.queue.pending()], [held])

    def test_direct_now_post_counts_as_shown_but_itself_is_not_held(self):
        """--now で直接送った問いは待ち行列を通らない（期限のある物・急ぎ）。その日の「1回出した」には数える。"""
        aid = self.add("337", "急ぎ")
        self.queue.dequeue(aid, "direct")
        self.ledger.append({"ask_id": aid, "event": "digested", "digest_id": "dg-y", "letter": "A", "ref": "", "at": iso(at(9))})
        self.add("337", "そのあとの問い")
        r = Runner()
        self.send(now=at(12), runner=r)
        self.assertEqual(r.calls, [])


class ParseTest(unittest.TestCase):
    ASKS = {"A": {"options": ["見つかった", "まだ"]}, "B": {"options": ["送る", "待つ", "保留"]}}

    def p(self, t):
        got, bad = dg.parse_reply(t, self.ASKS)
        return [(k, n) for k, n, _ in got], bad

    def test_variants(self):
        want = ([("A", 1), ("B", 2)], [])
        for t in ["A1 B2", "a1 b2", "A1B2", "A1、B2", "Aは1、Bは2", "Ａ１　Ｂ２", "エーいち ビーに", "エー1 ビー2", "A 1 B 2", "Aは一 Bは二", "A1番 B2番", "えーいち、びーに"]:
            self.assertEqual(self.p(t), want, t)

    def test_partial(self):
        self.assertEqual(self.p("B3"), ([("B", 3)], []))
        self.assertEqual(self.p("A2"), ([("A", 2)], []))

    def test_unknown_letter_and_range(self):
        got, bad = self.p("A1 C1 B9")
        self.assertEqual(got, [("A", 1)])
        self.assertEqual(len(bad), 2)

    def test_unreadable(self):
        self.assertEqual(self.p("わかりました"), ([], []))

    def test_particle_ni_not_number(self):
        self.assertEqual(self.p("Aについては後で"), ([], []))

    def test_label_word(self):
        self.assertEqual(self.p("Aは見つかった")[0], [("A", 1)])
        self.assertEqual(self.p("Bは待つ")[0], [("B", 2)])


class ReplyTest(Base):
    def run_reply(self, text, picks=None, runner=None):
        buf = io.StringIO()
        picks = picks or FakePicks()
        rc = dg.reply(text, self.ledger, picks, runner or Runner(), out=lambda s: buf.write(s + "\n"))
        return rc, buf.getvalue(), picks

    def digested(self):
        a = self.add("337", "調査票は見つかった？")
        b = self.add("498", "催促を送る？", ("送る", "待つ"), name="ペド", bot="500")
        self.send()
        return a, b

    def test_reply_routes_to_each_bot_and_checks_lines(self):
        a, b = self.digested()
        r = Runner()
        rc, out, picks = self.run_reply("A1 B2", runner=r)
        self.assertEqual(rc, 0)
        self.assertEqual(picks.rows[a], ("001", "337", 1, "見つかった"))
        self.assertEqual(picks.rows[b], ("500", "498", 2, "待つ"))
        edits = [c for c in r.calls if c[2] == "edit"]
        self.assertEqual(len(edits), 2)
        self.assertEqual(self.ledger.asks()[a]["state"], "answered")
        self.assertEqual(dg.open_digested(self.ledger), {})
        # 2 回目の編集で両方 ✅
        final = r.texts[-1]
        self.assertIn("✅ A 大佐337 調査票は見つかった？\n  → 1見つかった", final)
        self.assertIn("✅ B ペド498 催促を送る？\n  → 2待つ", final)
        self.assertNotIn("返信", final)

    def test_partial_reply_leaves_other_open(self):
        a, b = self.digested()
        r = Runner()
        rc, _, picks = self.run_reply("Bは1", runner=r)
        self.assertEqual(rc, 0)
        self.assertEqual(list(picks.rows), [b])
        self.assertEqual(sorted(dg.open_digested(self.ledger)), ["A"])
        self.assertIn("✅ B ペド498", r.texts[-1])
        self.assertIn("A 大佐337 調査票は見つかった？\n  1見つかった⭐ 2まだ", r.texts[-1])
        self.assertIn("→ 「A1」で返信", r.texts[-1])

    def test_unreadable_asks_back(self):
        self.digested()
        rc, out, picks = self.run_reply("うーん")
        self.assertEqual(rc, 4)
        self.assertIn("聞き返し:", out)
        self.assertEqual(picks.rows, {})

    def test_good_and_bad_mixed(self):
        a, _ = self.digested()
        rc, out, picks = self.run_reply("A1 Z2")
        self.assertEqual(rc, 4)
        self.assertEqual(list(picks.rows), [a])
        self.assertIn("Z はありません", out)

    def test_no_open_digest(self):
        rc, out, _ = self.run_reply("A1")
        self.assertEqual(rc, 1)

    def test_withdraw_marks_digest_line(self):
        a, b = self.digested()
        r = Runner()
        res, _ = lib.apply_mark(self.ledger, self.ledger.asks()[a], "withdrawn", reason="アイテムが閉じた", runner=r)
        self.assertEqual(res, "marked")
        self.assertIn("⏹ A 大佐337 調査票は見つかった？\n  取り下げ：アイテムが閉じた", r.texts[-1])
        self.assertIn("B ペド498", r.texts[-1])


class PostQueueTest(Base):
    def run_post(self, *extra, runner=None):
        argv = ["--bot-id", "001", "--bot-name", "大佐", "--item", "337", "--question", "問い", "--option", "A案", "--option", "B案", "--recommend", "1", "--to", "user:U1", *extra]
        return argv

    def main(self, argv, env_ledger=True):
        import os

        os.environ["WATCH_ASK_LEDGER"] = str(self.ledger.path)
        self.addCleanup(lambda: os.environ.pop("WATCH_ASK_LEDGER", None))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = post.main(argv)
        return rc, buf.getvalue()

    def test_default_queues_without_sending(self):
        argv = self.run_post()
        argv.remove("--to")
        argv.remove("user:U1")
        called = []
        orig = post.post
        post.post = lambda *a, **k: called.append(a) or (0, "slack:x")
        self.addCleanup(lambda: setattr(post, "post", orig))
        rc, out = self.main(argv)
        self.assertEqual(rc, 0)
        self.assertEqual(called, [])
        self.assertIn("Queued", out)
        pend = lib.Queue(self.ledger.path.parent / "queue.jsonl").pending()
        self.assertEqual(len(pend), 1)
        ask = self.ledger.asks()[pend[0]["ask_id"]]
        self.assertTrue(ask["queued"])
        self.assertEqual(ask["question"], "問い")
        self.assertEqual(ask["state"], "open")

    def test_requeue_same_item_supersedes(self):
        argv = [x for x in self.run_post() if x not in ("--to", "user:U1")]
        self.main(argv)
        self.main(argv)
        q = lib.Queue(self.ledger.path.parent / "queue.jsonl")
        self.assertEqual(len(q.pending()), 1)
        self.assertEqual(sorted(a["state"] for a in self.ledger.asks().values()), ["open", "withdrawn"])

    def test_now_sends_one_message_immediately(self):
        called = []
        orig = post.post
        post.post = lambda to, card, runner=None: called.append((to, card)) or (0, "slack:T:D:1")
        self.addCleanup(lambda: setattr(post, "post", orig))
        argv = [x for x in self.run_post("--now") if x not in ("--to", "user:U1")]
        import os

        os.environ["MATSUNO_SLACK_USER_ID"] = "U9"
        self.addCleanup(lambda: os.environ.pop("MATSUNO_SLACK_USER_ID", None))
        rc, out = self.main(argv)
        self.assertEqual(rc, 0)
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][0], "user:U9")
        self.assertEqual(lib.Queue(self.ledger.path.parent / "queue.jsonl").pending(), [])
        ask = next(iter(self.ledger.asks().values()))
        self.assertEqual(ask["ref"], "slack:T:D:1")
        self.assertNotIn("queued", ask)

    def test_now_supersedes_older_queued(self):
        argv = [x for x in self.run_post() if x not in ("--to", "user:U1")]
        self.main(argv)
        orig = post.post
        post.post = lambda to, card, runner=None: (0, "slack:T:D:1")
        self.addCleanup(lambda: setattr(post, "post", orig))
        import os

        os.environ["MATSUNO_SLACK_USER_ID"] = "U9"
        self.addCleanup(lambda: os.environ.pop("MATSUNO_SLACK_USER_ID", None))
        self.main(argv + ["--now"])
        self.assertEqual(lib.Queue(self.ledger.path.parent / "queue.jsonl").pending(), [])

    def test_existing_commands_still_work_on_queued_ask(self):
        argv = [x for x in self.run_post() if x not in ("--to", "user:U1")]
        self.main(argv)
        rc, out = self.main(["list", "--bot-id", "001"])
        self.assertEqual(rc, 0)
        self.assertIn("問い", out)
        rc, out = self.main(["withdraw", "--bot-id", "001", "--item", "337", "--reason", "閉じた"])
        self.assertEqual(rc, 0)
        self.assertEqual(lib.Queue(self.ledger.path.parent / "queue.jsonl").pending(), [])
        self.assertEqual(next(iter(self.ledger.asks().values()))["state"], "withdrawn")

    def test_mark_answered_on_digested_edits_digest(self):
        a = self.add("337", "問い")
        self.send()
        r = Runner()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = post.mark_main(["mark-answered", "--bot-id", "001", "--item", "337", "--choice", "2"], ledger=self.ledger, runner=r, closer=lambda *a, **k: ("no_link", ""))
        self.assertEqual(rc, 0)
        self.assertIn("✅ A 大佐337 問い\n  → 2まだ", r.texts[-1])


if __name__ == "__main__":
    unittest.main()
