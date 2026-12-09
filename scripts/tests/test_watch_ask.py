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

    def test_watch_text_first(self):
        c = self.card()
        self.assertEqual(c["title"], "【大佐・試し】ボタンの試し")
        self.assertEqual(c["subtitle"], "1 押せた⭐おすすめ\n2 押せない")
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
            self.card(env={})

    def test_masked_hides_signature(self):
        s = post.masked(self.card())
        self.assertNotIn("612d1f90ec", s)


class FakePicks:
    def __init__(self, rows):
        self.rows = rows
        self.marked = []

    def pending(self, bot):
        return [r for r in self.rows if r["bot"] == bot and r["ask_id"] not in self.marked]

    def mark_delivered(self, ask_id, note, at):
        if ask_id in self.marked:
            return False
        self.marked.append(ask_id)
        return True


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
        self.assertEqual(self.run_main(["done", row["ask_id"]], fp)[0], 0)
        self.assertEqual(self.run_main(["done", row["ask_id"]], fp)[0], 1)
        self.assertEqual(self.run_main(["check", "--bot", "001"], fp)[0], 1)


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
