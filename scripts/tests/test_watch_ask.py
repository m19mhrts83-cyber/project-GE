"""判断 DM のボタン（watch_ask_post / watch_ask_inbox / watch_ask_lib）。"""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import watch_ask_inbox as inbox  # noqa: E402
import watch_ask_lib as lib  # noqa: E402
import watch_ask_post as post  # noqa: E402

NOW = 1795910400
ENV = {"WATCH_ASK_ACTION_TOKEN": "wa-key"}
# apps/jarvis-dashboard/tests/watchAskPick.test.mjs と同じ値（TS 側で照合できることを確かめている）
VECTOR_URL = (
    "https://jarvis-dashboard-amber.vercel.app/api/g/wa/wa-0123456789abcdef"
    "?b=001&i=test&c=1&l=%E6%8A%BC%E3%81%9B%E3%81%9F&s=612d1f90ec.1796515200"
)


class LinkTest(unittest.TestCase):
    def test_vector_matches_ts(self):
        self.assertEqual(lib.button_url("wa-0123456789abcdef", "001", "test", 1, "押せた", now=NOW, env=ENV), VECTOR_URL)

    def test_ttl_is_7_days(self):
        u = lib.button_url("wa-0123456789abcdef", "001", "test", 1, "x", now=NOW, env=ENV)
        self.assertTrue(u.endswith(f".{NOW + 7 * 86400}"))

    def test_no_key_no_url(self):
        self.assertEqual(lib.button_url("wa-0123456789abcdef", "001", "test", 1, "x", now=NOW, env={}), "")

    def test_load_private_env_keeps_existing(self):
        p = Path(self._tmp()) / "e"
        p.write_text('# c\nA=1\nexport B="two words"\nC=x # note\nA=9\n', encoding="utf-8")
        env = {"C": "keep"}
        lib.load_private_env(p, env)
        self.assertEqual(env, {"A": "1", "B": "two words", "C": "keep"})

    def _tmp(self):
        import tempfile

        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d))
        return d


class CardTest(unittest.TestCase):
    def card(self, **kw):
        base = dict(
            ask_id="wa-0123456789abcdef",
            bot_id="001",
            bot_name="大佐",
            item="test",
            question="ボタンの試し",
            options=["押せた", "押せない"],
            recommend=1,
            now=NOW,
            env=ENV,
        )
        base.update(kw)
        return post.build_card(**base)

    def test_default_has_no_buttons(self):
        c = self.card(env={})  # 鍵が無くても作れる
        self.assertEqual(c["title"], "【大佐・試し】ボタンの試し")
        self.assertEqual(c["subtitle"], "1 押せた⭐おすすめ\n2 押せない")
        self.assertEqual([b["type"] for b in c["blocks"]], ["text"])
        self.assertEqual(c["blocks"][0]["text"], "→ 番号か言葉で返信（音声でOK）")
        self.assertNotIn("links", json.dumps(c))

    def test_buttons_flag_adds_links(self):
        c = self.card(buttons=True)
        links = c["blocks"][0]["links"]
        self.assertEqual([x["label"] for x in links], ["1 押せた⭐", "2 押せない"])
        self.assertEqual(links[0]["url"], VECTOR_URL)
        self.assertIn("&c=2&", links[1]["url"])

    def test_item_number_tag(self):
        self.assertTrue(self.card(item="392")["title"].startswith("【大佐・アイテム392】"))

    def test_rejects(self):
        for kw in ({"options": ["a"]}, {"options": list("abcde")}, {"recommend": 3}, {"bot_id": "大佐"}, {"item": "試し"}):
            with self.assertRaises(ValueError):
                self.card(**kw)
        with self.assertRaises(RuntimeError):
            self.card(env={}, buttons=True)

    def test_masked_hides_signature(self):
        s = post.masked(self.card(buttons=True))
        self.assertNotIn("612d1f90ec", s)


class FakePicks:
    def __init__(self, rows):
        self.rows = rows
        self.marked = []

    def pending(self, bot):
        return [r for r in self.rows if r["bot"] == bot and r["ask_id"] not in self.marked]

    def mark_delivered(self, ask_id, note, at):
        if ask_id in self.marked:
            return None
        self.marked.append(ask_id)
        return next((r for r in self.rows if r["ask_id"] == ask_id), None)


class InboxTest(unittest.TestCase):
    ROW = {"ask_id": "wa-0123456789abcdef", "bot": "001", "item": "test", "choice": 1, "choice_label": "押せた", "picked_at": "t"}

    def run_main(self, argv, picks):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = inbox.main(argv, picks=picks)
        return rc, buf.getvalue()

    def test_check_exit_codes(self):
        fp = FakePicks([self.ROW])
        self.assertEqual(self.run_main(["check", "--bot", "001"], fp)[0], 0)
        self.assertEqual(self.run_main(["check", "--bot", "300"], fp)[0], 1)

    def test_pending_then_done_once(self):
        fp = FakePicks([self.ROW])
        rc, out = self.run_main(["pending", "--bot", "001"], fp)
        row = json.loads(out.strip())
        self.assertIn("判断ボタンで受けました：1 押せた", row["comment"])
        self.assertEqual(self.run_main(["done", row["ask_id"], "--no-mark"], fp)[0], 0)
        self.assertEqual(self.run_main(["done", row["ask_id"], "--no-mark"], fp)[0], 1)
        self.assertEqual(self.run_main(["check", "--bot", "001"], fp)[0], 1)


class FakeRun:
    """orca slack の呼び出しを記録する（edit の文はファイルから読んで残す）。"""

    def __init__(self, fail=()):
        self.calls = []
        self.texts = []
        self.fail = set(fail)

    def __call__(self, cmd, **kw):
        import subprocess

        verb = cmd[2]
        self.calls.append(cmd)
        if "--text-file" in cmd:
            self.texts.append(Path(cmd[cmd.index("--text-file") + 1]).read_text(encoding="utf-8"))
        out = ""
        if verb == "post":
            out = json.dumps({"result": {"target": {"ref": "slack:T1:D1:1765000000.000100", "label": "DM"}}})
        return subprocess.CompletedProcess(cmd, 1 if verb in self.fail else 0, out, "denied" if verb in self.fail else "")


class MarkTest(unittest.TestCase):
    REF = "slack:T1:D1:1765000000.000100"

    def setUp(self):
        import tempfile

        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d))
        self.ledger = lib.Ledger(Path(d) / "watch_ask" / "sent.jsonl")
        card = CardTest.card(CardTest())
        card["title"] = "【大佐・アイテム392】進め方は？"
        self.ledger.append(post.sent_record("wa-0123456789abcdef", "001", "大佐", "392", card, ["Aで", "Bで"], 1, self.REF))

    def run_mark(self, argv, run=None, now=None):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = post.mark_main(argv, ledger=self.ledger, runner=run or FakeRun(), now=now)
        return rc, buf.getvalue()

    def test_ref_of_json_and_text(self):
        self.assertEqual(post.ref_of(json.dumps({"result": {"target": {"ref": self.REF}}})), self.REF)
        self.assertEqual(post.ref_of(f"Posted: {self.REF}  DM with x"), self.REF)
        self.assertEqual(post.ref_of("Posted."), "")

    def test_post_keeps_ref(self):
        run = FakeRun()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc, ref = post.post("user:U1", {"title": "t"}, runner=run)
        self.assertEqual((rc, ref), (0, self.REF))
        self.assertIn("--json", run.calls[0])

    def test_marked_text(self):
        ask = self.ledger.find("wa-0123456789abcdef")
        t = lib.marked_text(ask, "answered", choice=2, label="Bで", via="button")
        self.assertEqual(t, "✅ 回答済み：2 Bで（ボタン）\n【大佐・アイテム392】進め方は？\n1 Aで⭐\n2 Bで ◀")
        w = lib.marked_text(ask, "withdrawn", reason="アイテムが閉じた")
        self.assertTrue(w.startswith("⏹ 取り下げ：アイテムが閉じた\n"))
        self.assertNotIn("http", t + w)  # ボタンの URL は載せない

    def test_mark_answered_by_item_edits_reacts_once(self):
        run = FakeRun()
        rc, out = self.run_mark(["mark-answered", "--bot-id", "001", "--item", "392", "--choice", "1"], run)
        self.assertEqual(rc, 0, out)
        self.assertEqual(run.calls[0][2:4], ["edit", self.REF])
        self.assertEqual(run.calls[1][2:], ["react", self.REF, ":white_check_mark:"])
        self.assertTrue(run.texts[0].startswith("✅ 回答済み：1 Aで（返信）"))
        self.assertEqual(self.ledger.find("wa-0123456789abcdef")["state"], "answered")
        # 二度目は直さない（ボタンが後から来ても同じ）
        run2 = FakeRun()
        rc, out = self.run_mark(["mark-answered", "--ask-id", "wa-0123456789abcdef", "--choice", "2"], run2)
        self.assertEqual(rc, 0)
        self.assertIn("もう印あり（answered：1 Aで）", out)
        self.assertEqual(run2.calls, [])

    def test_free_text_and_bad_choice(self):
        self.assertEqual(self.run_mark(["mark-answered", "--bot-id", "001", "--item", "392", "--choice", "3"])[0], 2)
        run = FakeRun()
        rc, _ = self.run_mark(["mark-answered", "--bot-id", "001", "--item", "392", "--text", "来週にして"], run)
        self.assertEqual(rc, 0)
        self.assertTrue(run.texts[0].startswith("✅ 回答済み：来週にして（返信）"))

    def test_edit_failure_leaves_open(self):
        rc, out = self.run_mark(["mark-answered", "--bot-id", "001", "--item", "392", "--choice", "1"], FakeRun(fail={"edit"}))
        self.assertEqual(rc, 3)
        self.assertIn("DM を直せなかった", out)
        self.assertEqual(self.ledger.find("wa-0123456789abcdef")["state"], "open")

    def test_react_failure_still_marked(self):
        rc, out = self.run_mark(["mark-answered", "--bot-id", "001", "--item", "392", "--choice", "1"], FakeRun(fail={"react"}))
        self.assertEqual(rc, 0)
        self.assertIn("リアクションは失敗", out)
        self.assertEqual(self.ledger.find("wa-0123456789abcdef")["state"], "answered")

    def test_unknown_and_args(self):
        self.assertEqual(self.run_mark(["mark-answered", "--bot-id", "001", "--item", "999", "--choice", "1"])[0], 1)
        self.assertEqual(self.run_mark(["mark-answered", "--item", "392", "--choice", "1"])[0], 2)
        self.assertEqual(self.run_mark(["withdraw", "--ask-id", "bad"])[0], 2)

    def test_withdraw_and_list(self):
        run = FakeRun()
        rc, _ = self.run_mark(["withdraw", "--bot-id", "001", "--item", "392", "--reason", "アイテムが閉じた"], run)
        self.assertEqual(rc, 0)
        self.assertEqual(run.calls[1][2:], ["react", self.REF, ":black_square_for_stop:"])
        self.assertEqual(self.run_mark(["list", "--bot-id", "001"])[1], "")
        self.assertIn("withdrawn", self.run_mark(["list", "--bot-id", "001", "--all"])[1])

    def test_expire_only_old(self):
        import time as _t

        self.assertIn("期限切れ 0 件", self.run_mark(["expire", "--bot-id", "001"], now=_t.time())[1])
        run = FakeRun()
        rc, out = self.run_mark(["expire", "--bot-id", "001"], run, now=_t.time() + 8 * 86400)
        self.assertEqual(rc, 0)
        self.assertIn("期限切れ 1 件", out)
        self.assertTrue(run.texts[0].startswith("⏹ 取り下げ：期限切れ"))

    def test_no_ref_is_reported(self):
        self.ledger.append({**self.ledger.find("wa-0123456789abcdef"), "ask_id": "wa-1111111111111111", "item": "500", "ref": "", "event": "sent"})
        rc, out = self.run_mark(["mark-answered", "--bot-id", "001", "--item", "500", "--choice", "1"])
        self.assertEqual(rc, 1)
        self.assertIn("参照が台帳に無い", out)

    def test_inbox_done_marks_dm(self):
        row = {"ask_id": "wa-0123456789abcdef", "bot": "001", "item": "392", "choice": 2, "choice_label": "Bで", "picked_at": "t"}
        run = FakeRun()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = inbox.main(["done", row["ask_id"]], picks=FakePicks([row]), ledger=self.ledger, runner=run)
        self.assertEqual(rc, 0)
        self.assertIn("DM の印: DM を直した", buf.getvalue())
        self.assertTrue(run.texts[0].startswith("✅ 回答済み：2 Bで（ボタン）"))

    def test_inbox_done_old_dm_without_ledger(self):
        row = {"ask_id": "wa-2222222222222222", "bot": "001", "item": "1", "choice": 1, "choice_label": "x", "picked_at": "t"}
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = inbox.main(["done", row["ask_id"]], picks=FakePicks([row]), ledger=self.ledger, runner=FakeRun())
        self.assertEqual(rc, 0)
        self.assertIn("台帳に無い DM", buf.getvalue())


class PicksRestTest(unittest.TestCase):
    def test_query_shape(self):
        seen = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout):
            seen.append((req.get_method(), req.full_url, req.data))
            return Resp(b"[]")

        p = lib.Picks({"JARVIS_SUPABASE_URL": "https://x.supabase.co", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "k"}, opener)
        p.pending("001")
        p.mark_delivered("wa-0123456789abcdef", "n", "2026-12-09T00:00:00+00:00")
        self.assertEqual(seen[0][0], "GET")
        self.assertIn("bot=eq.001", seen[0][1])
        self.assertIn("delivered_at=is.null", seen[0][1])
        self.assertEqual(seen[1][0], "PATCH")
        self.assertIn("delivered_at=is.null", seen[1][1])
        with self.assertRaises(ValueError):
            p.pending("1; drop")


if __name__ == "__main__":
    unittest.main()
